"""The hook dispatcher: one entry point for every hook event.

    python3 hooks.py <EventName>      (the event's JSON arrives on stdin)

It calls each handler listed for the event, joins what they return, and
prints one JSON answer. It fails open: a handler that raises, a module that
is missing, a slow git call or a bad input all end in "let the person's work
continue". It always exits 0.

A handler is a function `name(ctx)` in a track's module. It returns None or a
dict with any of these keys:

    context   text for the model (start text, a reminder, a rule that applies)
    deny      a reason. The tool call is denied. PreToolUse only
    ask       a question. The person gets a yes/no permission prompt. PreToolUse only,
              and only the core's own handler uses it
    allow     True. The tool call skips the permission prompt. PreToolUse only
    input     a dict that replaces the tool's input. Only with allow, and only
              the core's own handler uses it. PreToolUse only
    block     a reason. Claude answers again. Stop only. Sent in the form STOP_QUIET picks
    notice    one line for the person

No track edits this file. To add a handler, ask the core's author.
"""
import json
import os
import re
import shlex
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import facts  # noqa: E402
import state  # noqa: E402

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# event -> handlers, in order. "module:function". A missing module or function is skipped.
HANDLERS = {
    "SessionStart": [
        "hooks:core_session_start",
        "expire:on_session_start",
        "deliver:on_session_start",
    ],
    # A subagent gets the project's rules, and nothing that asks it to record one.
    "SubagentStart": [
        "deliver:on_subagent_start",
    ],
    "UserPromptSubmit": [
        "docs:on_prompt",
        "expire:on_prompt",
        "capture:on_prompt",
        "deliver:on_prompt",
    ],
    "PreToolUse": [
        "hooks:core_allow_own",
        "gate:on_pre_tool",
        "docs:on_pre_tool",
        "written:on_pre_tool",
        "deliver:on_pre_tool",
        "lessons:on_pre_tool",
    ],
    "PostToolUse": [
        "lessons:on_post_tool",
        "gate:on_post_tool",
        "docs:on_post_tool",
    ],
    "PostToolUseFailure": [
        "lessons:on_tool_failure",
        "gate:on_tool_failure",
        "docs:on_tool_failure",
    ],
    "Stop": [
        "lessons:on_stop",
        "docs:on_stop",
        "capture:on_stop",
    ],
    "SessionEnd": [
        "lessons:on_session_end",
    ],
}

# Seconds for all handlers of one event together. hooks.json has a longer timeout as the last guard.
BUDGET = {"SessionStart": 5.0}
DEFAULT_BUDGET = 3.0

# The host cuts injected text over 10,000 characters to a preview, with no signal.
# Count in UTF-16 units, the way the host does, and stay under with margin.
CONTEXT_LIMIT = 9000
# The start text (sheet, expire lines and entries, joined) is read at every start and grows with the
# store: it gets a smaller room. What does not fit is delivered on first use (deliver.py, start_left).
# The room is 1,500 tokens as well as 8,000 characters. A start text of 7,400 characters was measured
# at about 1,784 tokens (4.15 characters a token), so 5,700 characters is about 1,375 and never over.
EVENT_LIMIT = {"SessionStart": 5700}
PROBLEMS_ROOM = 500  # UTF-16 units of the start text for unreadable memory files


# How a handler's `block` is sent at Stop. True: as additionalContext with no decision, which
# also makes Claude answer again and shows the person "Stop hook says: <text>" and no problem
# status. False: the documented {"decision": "block", "reason": ...}.
STOP_QUIET = True


def u16len(text):
    return len(str(text).encode("utf-16-le")) // 2


class Ctx(object):
    """What a handler gets."""

    def __init__(self, event, data):
        self.event = event
        self.data = data if isinstance(data, dict) else {}
        cwd = self.data.get("cwd")
        self.cwd = cwd if isinstance(cwd, str) and cwd else os.getcwd()
        self.root = facts.project_root(self.cwd)
        self.session_id = self.data.get("session_id") or "no-session"
        self.permission_mode = self.data.get("permission_mode") or "default"
        self.agent_id = self.data.get("agent_id") or ""
        self.tool_name = self.data.get("tool_name") or ""
        self.tool_input = self.data.get("tool_input") if isinstance(self.data.get("tool_input"), dict) else {}
        self.st = state.session(self.root, self.session_id)
        self.proj = state.project(self.root)
        self.plugin_root = PLUGIN_ROOT
        self.context_used = 0  # UTF-16 units of context already taken by earlier handlers

    def context_left(self):
        return max(0, self.limit() - self.context_used)

    def limit(self):
        return EVENT_LIMIT.get(self.event, CONTEXT_LIMIT)

    def today(self):
        return facts.today()

    def person(self):
        return facts.person(self.root)


class _Timeout(BaseException):
    """The time budget ran out. Not an Exception, so no handler's own `except Exception` can swallow it."""


def _on_alarm(signum, frame):
    raise _Timeout()


def _resolve(spec):
    module_name, func_name = spec.split(":", 1)
    if module_name == "hooks":
        return globals().get(func_name)
    try:
        module = __import__(module_name)
    except ImportError:
        return None
    return getattr(module, func_name, None)


def dispatch(event, data):
    """Run the handlers for one event. Returns the JSON answer as a dict (may be empty)."""
    ctx = Ctx(event, data)
    # Hooks run at the same moment. Hold the state from this read to the save below, and read it
    # again now that it is ours, or the last hook to finish erases what the others recorded.
    held = state.lock(ctx.root)
    if held:
        ctx.st = state.session(ctx.root, ctx.session_id)
        ctx.proj = state.project(ctx.root)
    contexts, notices = [], []
    deny = block = ask = None
    allow = False
    new_input = None
    try:
        signal.signal(signal.SIGALRM, _on_alarm)
        signal.setitimer(signal.ITIMER_REAL, BUDGET.get(event, DEFAULT_BUDGET))
    except (AttributeError, ValueError, OSError):
        pass
    try:
        _keep_turn(ctx)
        for spec in HANDLERS.get(event, []):
            try:
                func = _resolve(spec)
                if func is None:
                    continue
                result = func(ctx)
            except _Timeout:
                raise
            except Exception as err:
                state.log(ctx.root, "%s %s %s" % (event, spec, type(err).__name__))
                continue
            if not isinstance(result, dict):
                continue
            text = result.get("context")
            if text:
                text = str(text).strip()
                if u16len(text) <= ctx.context_left():
                    contexts.append(text)
                    ctx.context_used += u16len(text) + 2
                else:
                    state.log(ctx.root, "%s %s context over the limit, left out" % (event, spec))
            if result.get("deny") and deny is None:
                deny = str(result["deny"])
            if result.get("ask") and ask is None:
                ask = str(result["ask"])
            if result.get("ask") or result.get("allow"):
                allow = True
                if isinstance(result.get("input"), dict) and new_input is None:
                    new_input = result["input"]
            if result.get("block") and block is None:
                block = str(result["block"])
            if result.get("notice"):
                notices.append(str(result["notice"]))
    except _Timeout:
        state.log(ctx.root, "%s ran out of time" % event)
    finally:
        try:
            signal.setitimer(signal.ITIMER_REAL, 0)
        except (AttributeError, ValueError, OSError):
            pass
    try:
        ctx.st.save()
    except Exception:
        pass
    state.unlock(held)
    return _answer(event, "\n\n".join(contexts), deny, allow, block, notices, new_input, ask)


def is_person_prompt(data):
    """False for a prompt the host wrote itself, such as a background task notification."""
    prompt = str((data or {}).get("prompt") or "").lstrip()
    return bool(prompt) and not prompt.startswith("<task-notification>")


def _keep_turn(ctx):
    """Turn bookkeeping every track reads: when the turn started and how many tool calls it had."""
    if ctx.event == "UserPromptSubmit" and is_person_prompt(ctx.data):
        state.start_turn(ctx.st)
        try:
            import approval
            approval.note_prompt(ctx)  # what the person approved lasts for this one message
        except Exception:
            pass
    elif ctx.event == "PreToolUse" and not ctx.agent_id:
        turn = state.turn(ctx.st)
        turn["tools"] = int(turn.get("tools", 0)) + 1
    if ctx.event == "PreToolUse" and ctx.tool_name == "Bash":
        import approval
        approval.drop_asked(ctx)


def _answer(event, context, deny, allow, block, notices, new_input=None, ask=None):
    out = {}
    specific = {}
    if event == "PreToolUse":
        if deny:
            specific["permissionDecision"] = "deny"
            specific["permissionDecisionReason"] = deny
        elif allow:
            specific["permissionDecision"] = "ask" if ask else "allow"
            specific["permissionDecisionReason"] = "once: " + ask if ask else "once: the plugin's own command"
            if new_input:
                specific["updatedInput"] = new_input  # never sent with a deny, never without an allow
    if event == "Stop":
        if block and STOP_QUIET:
            specific["additionalContext"] = block
        elif block:
            out["decision"] = "block"
            out["reason"] = block
    elif context:
        specific["additionalContext"] = context
    if specific:
        specific["hookEventName"] = event
        out["hookSpecificOutput"] = specific
    if notices:
        out["systemMessage"] = "once: " + " | ".join(notices)
    return out


# --- the core's own handlers ---------------------------------------------------------------

def core_session_start(ctx):
    """The protocol text, the command on the path, and any problem with the store."""
    import protocol
    import store

    _put_command_on_path(ctx)
    parts = [protocol.text().strip()]
    entries, problems = store.load_all(ctx.root)
    notice = None
    if problems:
        lines = ["Problems with the memory files:"]
        for n, problem in enumerate(problems):
            line = "- " + problem
            if u16len("\n".join(lines + [line])) > PROBLEMS_ROOM - 40:
                lines.append("(%d more. Run: once list)" % (len(problems) - n))
                break
            lines.append(line)
        parts.append("\n".join(lines))
        notice = problems[0] if len(problems) == 1 else "%d memory files are not used. Run: once list" % len(problems)
    if _resolve("deliver:on_session_start") is None:
        parts.append(_basic_delivery(ctx, entries, u16len("\n\n".join(parts))))
    lost = [i for i in store.lost(ctx.root) if not ctx.proj.has("lost_told", i)]
    if lost:
        for entry_id in lost:
            ctx.proj.add("lost_told", entry_id)
        ctx.proj.save()
        notice = "%d kept entries are no longer in .once/. To bring them back, say: run once restore" % len(lost)
        parts.append("%d kept entries are no longer in .once/ (a cleanup, a stash, or removed by hand). Run `once restore` only "
                     "when the person asks for them back." % len(lost))
    result = {"context": "\n\n".join(p for p in parts if p)}
    if notice:
        result["notice"] = notice
    return result


def _basic_delivery(ctx, entries, used):
    """Every active entry, blocking ones first, then the newest, as far as the limit allows.

    The delivery track replaces this. Only entries that were shown count as delivered.
    """
    import cli
    import store

    active = [e for e in entries if store.is_active(e)]
    if not active:
        return "## Entries\nNothing is kept for this project yet."
    active.sort(key=lambda e: (e["state"] != "blocking", ), )
    blocking = [e for e in active if e["state"] == "blocking"]
    rest = [e for e in active if e["state"] != "blocking"]
    rest.reverse()  # newest first
    lines, shown = ["## Entries"], []
    room = ctx.limit() - used - 200
    for entry in blocking + rest:
        line = "- " + cli.describe(entry)
        if u16len("\n".join(lines + [line])) > room:
            break
        lines.append(line)
        shown.append(entry["id"])
    left = len(active) - len(shown)
    if left:
        lines.append("(%d more not shown. Run: once list)" % left)
    ctx.st.set("delivered", sorted(set(ctx.st.get("delivered", []) + shown)))
    return "\n".join(lines)


def _put_command_on_path(ctx):
    """Make `once` a bare command even where the host did not add the plugin's bin/ to the path."""
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return
    bin_dir = os.path.join(PLUGIN_ROOT, "bin")
    line = "export PATH=%s:\"$PATH\"\n" % shlex.quote(bin_dir)
    try:
        existing = ""
        if os.path.exists(env_file):
            with open(env_file, "r", encoding="utf-8", errors="replace") as f:
                existing = f.read()
        if line not in existing:
            with open(env_file, "a", encoding="utf-8") as f:
                f.write(line)
    except OSError:
        pass


# Commands that lift a block. Only the person may run them, so they always go
# through the normal permission prompt.
PERSON_ONLY = ("override", "unblock")

# The one switch for the rewrite. A `$` or a backtick inside double quotes would
# be expanded by the shell, so such a command is allowed only together with a
# rewritten command in which they are escaped (hookSpecificOutput.updatedInput).
# Checked on Claude Code 2.1.339: allow + updatedInput runs the rewritten command.
# Set this to False on a host that does not honour updatedInput: then such a
# command is simply not allowed here and takes the normal permission flow.
REWRITE_OK = True

_FILTERS = ("head", "tail")  # the only programs a once call may be piped into
_COUNT = re.compile(r"-n?\d{1,6}")


def _scan(command):
    """Read a command line the way a shell would, as far as the plain cases go.

    Returns (tokens, rewritten) or None. A token is ("word", text), ("op", ";" | "&&" | "|")
    or ("redirect", "2>&1"). None means: something here is not plain, do not allow.
    `rewritten` is the same command with every `$` and backtick inside double
    quotes escaped, or None when there was none.

    Not plain, outside quotes: `$`, a backtick, a backslash, a line break, `#`,
    `&`, `||`, `(`, `)`, `<`, any `>` other than `2>&1`, a control character.
    """
    tokens, out = [], []
    word, in_word, bare = [], False, True   # bare: the word so far has no quoted part
    changed = False
    i, n = 0, len(command)

    def end_word():
        if in_word:
            tokens.append(("word", "".join(word)))

    while i < n:
        ch = command[i]
        if ch in " \t":
            end_word()
            word, in_word, bare = [], False, True
            out.append(ch)
            i += 1
        elif ch == "'":
            j = command.find("'", i + 1)
            if j < 0:
                return None
            word.append(command[i + 1:j])
            in_word, bare = True, False
            out.append(command[i:j + 1])
            i = j + 1
        elif ch == '"':
            out.append(ch)
            i += 1
            while True:
                if i >= n:
                    return None  # an open quote
                c = command[i]
                if c == '"':
                    out.append(c)
                    i += 1
                    break
                if c == "\\":
                    if i + 1 >= n:
                        return None
                    nxt = command[i + 1]
                    # Inside double quotes a backslash escapes only these. Before anything else it stays.
                    if nxt in '$`"\\':
                        word.append(nxt)
                    elif nxt != "\n":
                        word.append(c + nxt)
                    out.append(c + nxt)
                    i += 2
                    continue
                if c in "$`":
                    if not REWRITE_OK:
                        return None
                    out.append("\\")
                    changed = True
                word.append(c)
                out.append(c)
                i += 1
            in_word, bare = True, False
        elif ch == ";":
            end_word()
            word, in_word, bare = [], False, True
            tokens.append(("op", ";"))
            out.append(ch)
            i += 1
        elif ch == "&":
            if command[i:i + 2] != "&&" or command[i:i + 3] == "&&&":
                return None
            end_word()
            word, in_word, bare = [], False, True
            tokens.append(("op", "&&"))
            out.append("&&")
            i += 2
        elif ch == "|":
            if command[i:i + 2] in ("||", "|&"):
                return None
            end_word()
            word, in_word, bare = [], False, True
            tokens.append(("op", "|"))
            out.append(ch)
            i += 1
        elif ch == ">":
            # Only `2>&1`, as a word of its own.
            if not (in_word and bare and word == ["2"] and command[i:i + 3] == ">&1"):
                return None
            if i + 3 < n and command[i + 3] not in " \t;|&":
                return None
            tokens.append(("redirect", "2>&1"))
            word, in_word, bare = [], False, True
            out.append(">&1")
            i += 3
        elif ch in "$`\\\n\r#()<" or ord(ch) < 32 or ord(ch) == 127:
            return None
        else:
            word.append(ch)
            in_word = True
            out.append(ch)
            i += 1
    end_word()
    return tokens, ("".join(out) if changed else None)


def _is_once(first):
    if first == "once":
        return True
    if os.path.basename(first) == "once":
        try:
            return os.path.realpath(first) == os.path.realpath(os.path.join(PLUGIN_ROOT, "bin", "once"))
        except OSError:
            return False
    return False


def _is_filter(words):
    """head or tail, with at most a count: head, head -20, tail -n 5, tail -n5."""
    if not words or words[0] not in _FILTERS:
        return False
    rest = words[1:]
    if not rest:
        return True
    if len(rest) == 1:
        return bool(_COUNT.fullmatch(rest[0]))
    return len(rest) == 2 and rest[0] == "-n" and rest[1].isdigit() and len(rest[1]) <= 6


def _split_ops(tokens, ops):
    parts, current = [], []
    for token in tokens:
        if token[0] == "op" and token[1] in ops:
            parts.append(current)
            current = []
        else:
            current.append(token)
    parts.append(current)
    return parts


def once_calls(command):
    """The once calls in a command line, each as its list of arguments, and the rewritten line.

    Returns (calls, rewritten) when the whole line is made of plain `once` calls
    and nothing else: one call, or several joined by `&&` or `;`, each with an
    optional `2>&1` and an optional pipe into head or tail. Returns None for
    anything else. Says nothing about which once command it is.
    """
    command = str(command or "").strip()
    if not command:
        return None
    scanned = _scan(command)
    if scanned is None:
        return None
    tokens, rewritten = scanned
    calls = []
    for part in _split_ops(tokens, (";", "&&")):
        stages = _split_ops(part, ("|",))
        if len(stages) > 2:
            return None
        words = [t[1] for t in stages[0] if t[0] == "word"]
        if not words or stages[0][0][0] != "word" or not _is_once(words[0]):
            return None
        if len(stages) == 2 and not _is_filter([t[1] for t in stages[1] if t[0] == "word"]):
            return None
        calls.append(words[1:])
    return calls, rewritten


def _on_a_block(args, root):
    """True when this once call would end, forget or replace a blocking entry, or when that cannot be told.

    The store is read only for `end`, `forget` and `add --replaces`. The command
    line is read with the command's own parser, so both see the same id.
    """
    name = args[0] if args else ""
    if name not in ("end", "forget", "add"):
        return False
    import cli
    import store
    try:
        if name == "add":
            ref = cli._add_parser().parse_args(args[1:]).replaces
        else:
            ref = cli._end_parser("once " + name).parse_args(args[1:]).id
    except store.Refused:
        return False  # the command refuses this line itself, before it reads anything
    if not str(ref or "").strip():
        return False
    if root is None:
        return True
    try:
        return store.find(root, ref).get("state") == "blocking"
    except store.Refused:
        return False  # no such entry, or more than one: the command refuses with the list to pick from
    except Exception:
        return True


def allowed_once(command, root=None):
    """(True, rewritten or None) when the line may run with no permission prompt, else (False, None).

    Allowed: plain once calls (see once_calls), none of which lifts a block
    (override, unblock) or ends, forgets or replaces a blocking entry. With no
    root the store cannot be read, and a call that names an entry to end,
    forget or replace is not allowed.
    """
    try:
        found = once_calls(command)
        if found is None:
            return False, None
        calls, rewritten = found
        for args in calls:
            if args and args[0] in PERSON_ONLY:
                return False, None
            if _on_a_block(args, root):
                return False, None
        return True, rewritten
    except Exception:
        return False, None


def block_change(command, root):
    """(action, entry, rewritten) for one plain once call that changes a blocking entry. Else None."""
    import cli
    import gate
    import store
    found = once_calls(command)
    if found is None or len(found[0]) != 1 or not found[0][0]:
        return None
    name, args = found[0][0][0], found[0][0][1:]
    try:
        if name == "add":
            name, ref = "replace", cli._add_parser().parse_args(args).replaces
        elif name in ("end", "forget"):
            ref = cli._end_parser("once " + name).parse_args(args).id
        elif name in PERSON_ONLY:
            ref = gate._id_why_parser(name).parse_args(args).id
        else:
            return None
        if not str(ref or "").strip():
            return None
        entry = store.find(root, ref)
    except store.Refused:
        return None
    return (name, entry, found[1]) if entry.get("state") == "blocking" else None


def is_plain_once(command, root=None):
    """True when the line is made of plain `once` calls that need no permission prompt.

    Kept for the tracks' tests. Give the project root, so the entry a call
    ends, forgets or replaces can be looked up.
    """
    if root is None:
        try:
            root = facts.project_root()
        except Exception:
            root = None
    return allowed_once(command, root)[0]


def core_allow_own(ctx):
    if ctx.tool_name != "Bash":
        return None
    command = ctx.tool_input.get("command")
    if not isinstance(command, str) or "once" not in command:
        return None
    ok, rewritten = allowed_once(command, ctx.root)
    result = {"allow": True}
    if not ok:
        change = block_change(command, ctx.root)
        if change is None:
            return None
        import approval
        action, entry, rewritten = change
        result = approval.offer(ctx, action, entry)
        if "deny" in result:
            return result
    if rewritten and rewritten != command:
        # updatedInput replaces the whole tool input: copy it and change only the command.
        result["input"] = dict(ctx.tool_input, command=rewritten)
    return result


# --- entry point ------------------------------------------------------------------------------

def main(argv):
    try:
        event = argv[1] if len(argv) > 1 else ""
        raw = sys.stdin.read()
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            data = {}
        if not event:
            event = data.get("hook_event_name", "") if isinstance(data, dict) else ""
        answer = dispatch(event, data)
        if answer:
            sys.stdout.write(json.dumps(answer))
    except BaseException:  # nothing the plugin does may stop the person's work
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
