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
    allow     True. The tool call skips the permission prompt. PreToolUse only
    block     a reason. Claude answers again. Stop only
    notice    one line for the person

No track edits this file. To add a handler, ask the core's author.
"""
import json
import os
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
    "UserPromptSubmit": [
        "expire:on_prompt",
        "capture:on_prompt",
        "deliver:on_prompt",
    ],
    "PreToolUse": [
        "hooks:core_allow_own",
        "gate:on_pre_tool",
        "deliver:on_pre_tool",
    ],
    "PostToolUse": [
        "lessons:on_post_tool",
        "gate:on_post_tool",
    ],
    "PostToolUseFailure": [
        "lessons:on_tool_failure",
    ],
    "Stop": [
        "capture:on_stop",
    ],
}

# Seconds for all handlers of one event together. hooks.json has a longer timeout as the last guard.
BUDGET = {"SessionStart": 5.0}
DEFAULT_BUDGET = 3.0

# The host cuts injected text over 10,000 characters to a preview, with no signal.
# Count in UTF-16 units, the way the host does, and stay under with margin.
CONTEXT_LIMIT = 9000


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
        return max(0, CONTEXT_LIMIT - self.context_used)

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
    contexts, notices = [], []
    deny = block = None
    allow = False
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
            if result.get("allow"):
                allow = True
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
    return _answer(event, "\n\n".join(contexts), deny, allow, block, notices)


def is_person_prompt(data):
    """False for a prompt the host wrote itself, such as a background task notification."""
    prompt = str((data or {}).get("prompt") or "").lstrip()
    return bool(prompt) and not prompt.startswith("<task-notification>")


def _keep_turn(ctx):
    """Turn bookkeeping every track reads: when the turn started and how many tool calls it had."""
    if ctx.event == "UserPromptSubmit" and is_person_prompt(ctx.data):
        state.start_turn(ctx.st)
    elif ctx.event == "PreToolUse" and not ctx.agent_id:
        turn = state.turn(ctx.st)
        turn["tools"] = int(turn.get("tools", 0)) + 1


def _answer(event, context, deny, allow, block, notices):
    out = {}
    specific = {}
    if event == "PreToolUse":
        if deny:
            specific["permissionDecision"] = "deny"
            specific["permissionDecisionReason"] = deny
        elif allow:
            specific["permissionDecision"] = "allow"
            specific["permissionDecisionReason"] = "once: the plugin's own command"
    if event == "Stop":
        if block:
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
        parts.append("Problems with the memory files:\n" + "\n".join("- " + p for p in problems))
        notice = problems[0] if len(problems) == 1 else "%d memory files are not used. Run: once list" % len(problems)
    if _resolve("deliver:on_session_start") is None:
        parts.append(_basic_delivery(ctx, entries, u16len("\n\n".join(parts))))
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
    room = CONTEXT_LIMIT - used - 200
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


def _expands(command):
    """True when the shell would expand something in the command: a `$` or a backtick outside single quotes."""
    quote = ""
    i = 0
    while i < len(command):
        ch = command[i]
        if quote == "'":
            if ch == "'":
                quote = ""
        elif ch == "\\" and i + 1 < len(command):
            i += 1  # an escaped character, outside single quotes
            if command[i] in "$`" and quote == '"':
                pass  # \$ and \` inside double quotes are literal
        elif ch in "$`":
            return True
        elif quote == '"':
            if ch == '"':
                quote = ""
        elif ch in "'\"":
            quote = ch
        i += 1
    return False


def is_plain_once(command):
    """True for a single `once ...` command with nothing chained, piped, redirected or expanded.

    Only such a call is allowed without a permission prompt. Text inside single
    quotes is data: a backtick or a `$` there is fine. A command that lifts a
    block is never allowed here.
    """
    command = str(command or "").strip()
    if not command or "\n" in command or _expands(command):
        return False
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return False
    if not tokens:
        return False
    for token in tokens:
        if token and all(ch in "();<>|&" for ch in token):
            return False
    if len(tokens) > 1 and tokens[1] in PERSON_ONLY:
        return False
    first = tokens[0]
    if first == "once":
        return True
    if os.path.basename(first) == "once":
        try:
            return os.path.realpath(first) == os.path.realpath(os.path.join(PLUGIN_ROOT, "bin", "once"))
        except OSError:
            return False
    return False


def core_allow_own(ctx):
    if ctx.tool_name == "Bash" and is_plain_once(ctx.tool_input.get("command")):
        return {"allow": True}
    return None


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
