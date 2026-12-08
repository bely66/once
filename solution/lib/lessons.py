"""Lessons: notice a command that failed and later worked, and ask for one lesson.

    on_tool_failure(ctx)   PostToolUseFailure: a Bash line exited non-zero
    on_post_tool(ctx)      PostToolUse: a Bash line exited zero, or a file was edited
    stop_request(ctx)      called by the stop net: the ask for one lesson, or None

Each simple command of a line is judged on its own, because the model often
hides the exit code: `pnpm test | tail`, `pnpm test || true`,
`cat x; pnpm test; echo "exit=$?"`. The identity of a command is the simple
command and its folder (`pnpm test`), whatever is chained around it.

How a simple command is judged (judge()):
- the last list of the line has the line's exit code;
- a list followed by `echo "...$?"` has the number that echo printed;
- `a && b` with status 0: both worked. `a || b` with a non-zero status: both failed;
- a command whose status is hidden (`| tail`, `|| true`) is judged from the output,
  and only when it is the one such command of the line: a clear error line means it failed;
- anything else is unknown. Unknown is never a failure and never the success of a failed command.

A lesson is due when a command that failed with a real error later works in
the same session, at least one other command that is not a plain read ran in
between, and no file was edited in between (an edit is a code change, not a
set-up fix). No lesson for a flaky run (nothing in between), a typo (the
corrected command is another command), or a machine fault (network, disk,
memory, an interrupt). When it is not certain, nothing is asked.

Session state keys (hashes only, never a command or its output):
    les_log     the session's events in order: ["f", hash], ["ok", hash], ["u", hash], ["e"]
    les_due     lessons to ask for: {"h": hash of the failed command, "steps": [hashes, in order]}
    les_asked   hashes already asked for
The command texts for the ask are read back from the session transcript at
that moment, matched by hash, and redacted. They are never stored.
"""
import json
import os
import re
import shlex

import cmdparse
import facts
import secretscan
import state
import store

FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
LOG_LIMIT = 80
TRANSCRIPT_TAIL = 3 * 1024 * 1024   # bytes read from the end of the transcript
SOURCE = "failed command, key %s"
_LETTERS = str.maketrans("0123456789abcdef", "ghijklmnopabcdef")


def _mark(h):
    """The command's hash in letters only, so the secret scan does not take it for a value."""
    return str(h).translate(_LETTERS)

_MASKS = {"echo", "printf", "true", ":", "exit"}

# Faults of the machine, not of the project. Error names the tools print, whatever the language of the session.
_MACHINE = re.compile(
    r"could not resolve host|temporary failure in name resolution|network is unreachable|ENOTFOUND|EAI_AGAIN|"
    r"ETIMEDOUT|ENETUNREACH|getaddrinfo|timed out|no space left on device|ENOSPC|disk quota exceeded|"
    r"cannot allocate memory|out of memory|ENOMEM|operation was aborted|interrupted",
    re.IGNORECASE,
)
_SIGNALS = (130, 137, 143)   # interrupted, killed, terminated

# A line that says the command failed. Anchored at the start of a line, to stay conservative.
_ERROR_LINES = re.compile(
    r"^(?:Traceback \(most recent call last\):"
    r"|npm ERR!|npm error\b"
    r"|fatal: "
    r"|panic: "
    r"|FAIL\b"
    r"|(?:error|Error|ERROR)(?:\[[A-Z]?\d+\])?[: ]"
    r"|[A-Za-z_.]*(?:Error|Exception): "
    r"|make(?:\[\d+\])?: \*\*\* .*Error \d+"
    r"|.*\b(?:exit|exited with) (?:code|status) [1-9]\d*\b"
    r"|.*: command not found\s*$)",
    re.MULTILINE,
)


def _hh(text):
    return state.h(text)[:10]


# --- judging one line -------------------------------------------------------------------------------

def _lists(simples):
    """Top-level structure: lists split at `;`, newline and `&`. A list is [(operator, [simple, piped...])]."""
    lists, cur = [], []
    for s in simples:
        if s.sub or not s.words:
            continue
        if not cur or s.sep in ("", ";", "\n", "&", ";;"):
            if cur:
                lists.append(cur)
            cur = [(s.sep, [s])]
        elif s.sep == "|":
            cur[-1][1].append(s)
        else:
            cur.append((s.sep, [s]))
    if cur:
        lists.append(cur)
    return lists


def _is_mask(simple):
    return simple.prog in _MASKS


def _printed_status(lst, output):
    """For a list that is `echo "...$?"`: the number it printed, or None."""
    if len(lst) != 1 or len(lst[0][1]) != 1:
        return None
    s = lst[0][1][0]
    if s.prog not in ("echo", "printf"):
        return None
    for word in s.words[1:]:
        word = str(word)
        k = word.find("$?")
        if k < 0:
            continue
        before = re.split(r"[\s]", word[:k])[-1]
        if "$" in before or "\x01" in before:
            return None
        if before:
            found = re.findall(re.escape(before) + r"(\d{1,3})(?!\d)", output)
        else:
            found = re.findall(r"^\s*(\d{1,3})\s*$", output, re.MULTILINE)
        return int(found[-1]) if found else None
    return None


def _real(code, output):
    """Is this failure a real error of the project? Not when a signal, a machine fault, or no output at all."""
    if code in _SIGNALS:
        return False
    if not output.strip():
        return False
    return not _MACHINE.search(output)


def judge(command, failed, code, output):
    """[(simple, status)] for the commands of a line that are not plain reads, in order.

    status: "f" failed with a real error, "ok" worked, "u" unknown.
    `failed` says which event fired, `code` is the line's exit code when known.
    """
    output = str(output or "")
    simples = cmdparse.parse(command)
    lists = _lists(simples)
    line_status = (code if code else 1) if failed else 0
    found = []    # (simple, "f" | "ok" | "u" | "h", code)
    for i, lst in enumerate(lists):
        if i == len(lists) - 1:
            status = line_status
        else:
            status = _printed_status(lists[i + 1], output)
        mains = [(op, group[0], len(group) > 1) for op, group in lst]
        ops = set(op for op, _, _ in mains[1:])
        piped = any(p for _, _, p in mains)
        if len(mains) == 1:
            s = mains[0][1]
            if piped:
                found.append((s, "h", None))
            elif status is None:
                found.append((s, "u", None))
            else:
                found.append((s, "ok" if status == 0 else "f", status))
        elif ops == {"||"} and not piped:
            if status is None:
                found += [(s, "u", None) for _, s, _ in mains]
            elif status != 0:
                found += [(s, "f", status) for _, s, _ in mains]
            elif all(_is_mask(s) for _, s, _ in mains[1:]):
                found.append((mains[0][1], "h", None))
            else:
                found += [(s, "u", None) for _, s, _ in mains]
        elif ops == {"&&"} and not piped:
            if status == 0:
                found += [(s, "ok", 0) for _, s, _ in mains]
            else:
                work = [s for _, s, _ in mains if not cmdparse.is_read(s)]
                if status is not None and len(work) == 1:
                    found.append((work[0], "f", status))
                else:
                    found += [(s, "u", None) for _, s, _ in mains]
        else:
            found += [(s, "u", None) for _, s, _ in mains]

    found = [(s, st, c) for s, st, c in found if not _is_mask(s) and not cmdparse.is_read(s)]
    hidden = [k for k, (_, st, _) in enumerate(found) if st == "h"]
    out = []
    for k, (s, st, c) in enumerate(found):
        if st == "h":
            if len(hidden) == 1 and len(found) == 1 and _ERROR_LINES.search(output):
                st = "f"
            elif len(hidden) == 1 and len(found) == 1 and not failed:
                st = "ok"
            else:
                st = "u"
        if st == "f" and not _real(c, output):
            st = "u"
        out.append((s, st))
    return out


# --- the session log ----------------------------------------------------------------------------------

def _folder(ctx, simple):
    if simple.cwd is None:
        return "?"
    base = ctx.cwd if simple.cwd == "" else (simple.cwd if os.path.isabs(simple.cwd) else os.path.join(ctx.cwd, simple.cwd))
    return facts.relpath(ctx.root, base) or "?"


def _text(simple):
    return " ".join([simple.prog] + [str(w) for w in simple.words[1:]])


def _key(ctx, simple):
    return _hh("%s|%s" % (_folder(ctx, simple), _text(simple)))


def _edits_tracked(ctx, simple):
    """True when the command writes a file that git tracks: a code change, not a set-up step."""
    try:
        targets = cmdparse.writes(simple)
        if not targets or simple.cwd is None:
            return False
        base = ctx.cwd if simple.cwd == "" else (simple.cwd if os.path.isabs(simple.cwd) else os.path.join(ctx.cwd, simple.cwd))
        for _, path, _ in targets[:6]:
            if "$" in path or "\x01" in path:
                continue
            rel = facts.relpath(ctx.root, path, cwd=base)
            if rel and rel != "." and facts.git(ctx.root, "ls-files", "--error-unmatch", "--", rel) is not None:
                return True
    except Exception:
        pass
    return False


def _log(ctx):
    log = ctx.st.get("les_log")
    return log if isinstance(log, list) else []


def _check_due(ctx, log, h):
    """`h` just worked. Is a lesson due for it? Looks back to its failure, stopping at an edit or an earlier success."""
    steps, at_failure = [], None
    for event in reversed(log):
        kind = event[0]
        if kind == "e":
            break
        if kind == "ok" and event[1] == h:
            break
        if kind == "f" and event[1] == h:
            at_failure = list(steps)   # the steps that ran after this failure
        elif kind in ("ok", "u") and event[1] != h:
            if event[1] not in steps:
                steps.append(event[1])
    if not at_failure:
        return
    if ctx.st.has("les_asked", h):
        return
    due = ctx.st.get("les_due")
    due = due if isinstance(due, list) else []
    if any(d.get("h") == h for d in due):
        return
    due.append({"h": h, "steps": list(reversed(at_failure))[:8]})
    ctx.st.set("les_due", due[-10:])


def _record(ctx, command, failed, code, output):
    log = _log(ctx)
    for simple, status in judge(command, failed, code, output):
        if simple.prog == "once":
            continue
        if status != "f" and _edits_tracked(ctx, simple):
            log.append(["e"])
            continue
        h = _key(ctx, simple)
        if status == "ok":
            _check_due(ctx, log, h)
        log.append([status, h])
    ctx.st.set("les_log", log[-LOG_LIMIT:])


def on_tool_failure(ctx):
    try:
        if ctx.tool_name != "Bash":
            return None
        command = ctx.tool_input.get("command")
        if not isinstance(command, str) or not command.strip():
            return None
        if ctx.data.get("is_interrupt") or ctx.data.get("interrupted"):
            return None
        error = ctx.data.get("error")
        error = error if isinstance(error, str) else ""
        m = re.match(r"\s*Exit code (\d+)", error)
        if not m:
            return None   # a timeout, a refusal, an unknown shape: not certain
        _record(ctx, command, True, int(m.group(1)), error.split("\n", 1)[1] if "\n" in error else "")
    except Exception as err:
        state.log(ctx.root, "lessons.on_tool_failure %s" % type(err).__name__)
    return None


def on_post_tool(ctx):
    try:
        if ctx.tool_name in FILE_TOOLS:
            log = _log(ctx)
            if not log or log[-1] != ["e"]:
                log.append(["e"])
                ctx.st.set("les_log", log[-LOG_LIMIT:])
            return None
        if ctx.tool_name != "Bash":
            return None
        command = ctx.tool_input.get("command")
        if not isinstance(command, str) or not command.strip():
            return None
        response = ctx.data.get("tool_response")
        if isinstance(response, dict):
            if response.get("interrupted"):
                return None
            output = "%s\n%s" % (response.get("stdout") or "", response.get("stderr") or "")
        else:
            output = response if isinstance(response, str) else ""
        _record(ctx, command, False, 0, output)
    except Exception as err:
        state.log(ctx.root, "lessons.on_post_tool %s" % type(err).__name__)
    return None


# --- the ask --------------------------------------------------------------------------------------------

def _bash_commands(node, out, depth=0):
    if depth > 8:
        return
    if isinstance(node, dict):
        if node.get("name") == "Bash" and isinstance(node.get("input"), dict):
            command = node["input"].get("command")
            if isinstance(command, str):
                out.append((command, node["input"]))
        for value in node.values():
            if isinstance(value, (dict, list)):
                _bash_commands(value, out, depth + 1)
    elif isinstance(node, list):
        for value in node:
            _bash_commands(value, out, depth + 1)


def _texts(ctx, wanted):
    """hash -> the command as it was typed, read from the session transcript. Empty when it cannot be read."""
    found = {}
    try:
        path = ctx.data.get("transcript_path")
        if not isinstance(path, str) or not os.path.isfile(path):
            return found
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > TRANSCRIPT_TAIL:
                f.seek(size - TRANSCRIPT_TAIL)
                f.readline()
            lines = f.read().decode("utf-8", "replace").splitlines()
        wanted = set(wanted)
        for line in lines:
            if '"Bash"' not in line:
                continue
            try:
                node = json.loads(line)
            except ValueError:
                continue
            commands = []
            _bash_commands(node, commands)
            for command, _ in commands:
                for simple in cmdparse.parse(command):
                    if simple.sub or not simple.words:
                        continue
                    h = _key(ctx, simple)
                    if h in wanted and h not in found:
                        text = " ".join(shlex.quote(str(w)) for w in [simple.prog] + list(simple.words[1:]))
                        clean, findings = secretscan.redact(text, ctx.root)
                        if not findings and not secretscan.suspects(text, ctx.root) and len(clean) <= 200:
                            found[h] = clean
    except Exception:
        return {}
    return found


def _has_lesson(root, h):
    try:
        entries, _ = store.load_all(root)
    except Exception:
        return False
    mark = "key " + _mark(h)
    for entry in entries:
        if not store.is_active(entry) or entry.get("kind") != "lesson":
            continue
        if mark in str(entry.get("source") or "") or any(mark in str(x) for x in entry.get("history") or []):
            return True
    return False


def stop_request(ctx):
    """The ask for one lesson, or None. Once per failed command."""
    try:
        if ctx.agent_id:
            return None
        due = ctx.st.get("les_due")
        if not due or not isinstance(due, list):
            return None
        while due:
            item = due.pop(0)
            ctx.st.set("les_due", due)
            h = item.get("h") if isinstance(item, dict) else None
            if not isinstance(h, str) or not h or not ctx.st.add("les_asked", h):
                continue
            if _has_lesson(ctx.root, h):
                continue
            return _ask(ctx, h, [s for s in item.get("steps") or [] if isinstance(s, str)])
    except Exception as err:
        state.log(ctx.root, "lessons.stop_request %s" % type(err).__name__)
    return None


def _ask(ctx, h, steps):
    texts = _texts(ctx, [h] + steps)
    source = SOURCE % _mark(h)
    failed = texts.get(h)
    known = [texts[s] for s in steps if s in texts]
    if failed and steps and len(known) == len(steps):
        order = ", then ".join(known)
        what = "Before %s, run in this order: %s" % (failed, order)
        head = ("once: `%s` failed in this session and then worked, with no file edit in between. These commands "
                "ran in between, in this order: %s." % (failed, " -> ".join("`%s`" % k for k in known)))
        command = "once add --kind lesson %s --why \"<the real error, one line>\" --source %s" % (
            shlex.quote(what), shlex.quote(source))
    else:
        head = ("once: a command failed in this session and then worked, with no file edit in between, after %d "
                "other command%s ran." % (len(steps), "" if len(steps) == 1 else "s"))
        command = ("once add --kind lesson \"<what to do before or instead: the commands that worked, in the order "
                   "they ran>\" --why \"<the real error, one line>\" --source %s" % shlex.quote(source))
    return (
        "%s\n"
        "- If those commands are what fixed it (a set-up step this project needs), record one lesson now, with the "
        "fix as the commands that worked, in order. Then give your previous answer again, unchanged:\n"
        "  %s\n"
        "- Never put a password, key or token in it. Write the name of the variable.\n"
        "- If it was not a set-up fix (a typo, a flaky run, a network or machine fault), record nothing and repeat "
        "your previous answer unchanged." % (head, command)
    )
