"""Lessons: notice a command that failed and later worked, and keep one lesson.

    on_tool_failure(ctx)   PostToolUseFailure: a Bash line exited non-zero
    on_post_tool(ctx)      PostToolUse: a Bash line exited zero, or a file was edited.
                           When a lesson is due, the code writes it to the store at once (_keep), the way
                           `once add --kind lesson` does, and tells the model in one line. A model is never
                           relied on to run an ask. The ask is left only for when the commands cannot be read back.
    on_stop(ctx)           Stop, and on_session_end(ctx) SessionEnd: keep what is still due
    stop_request(ctx)      called by the stop net: the ask for one lesson, or None
    on_pre_tool(ctx)       PreToolUse: in a later session, the set-up steps of a kept lesson come first

Each simple command of a line is judged on its own, because the model often
hides the exit code: `pnpm test | tail`, `pnpm test || true`,
`cat x; pnpm test; echo "exit=$?"`. The identity of a command is the simple
command and its folder (`pnpm test`), whatever is chained around it. A test,
check or build command is identified by its program and purpose (_family):
`pytest`, `python -m pytest -q`, `.venv/bin/pytest tests` and `uv run pytest` are
one command; `npm test`, `npm t` and `npm run test` are one command.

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
set-up fix). With an edit in between, only known set-up steps (an install, a
virtual env, services, a .env from its example: _setup) make the lesson. No lesson for a flaky run (nothing in between), a typo (the
corrected command is another command), or a machine fault (network, disk,
memory, an interrupt). When it is not certain, nothing is asked.

Session state keys (hashes only, never a command or its output):
    les_log     the session's events in order: ["f", hash], ["ok", hash], ["u", hash], ["e"];
                a set-up step has a third item "s", a failure its exit code when known
    les_reminded  hashes of the lessons whose steps were asked for first in this session
    les_due     lessons to ask for: {"h": hash of the failed command, "steps": [hashes, in order]}
    les_asked   hashes already asked for
The command texts, and the error line kept as the lesson's why, are read back from the
session transcript at that moment, matched by hash, and redacted. They are never in the
session state. An error line the secret scan flags is not kept: the why is "not stated".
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
    r"could not resolve host|temporary failure in name resolution|network is unreachable|\bENOTFOUND\b|\bEAI_AGAIN\b|"
    r"\bETIMEDOUT\b|\bENETUNREACH\b|getaddrinfo|timed out|no space left on device|\bENOSPC\b|disk quota exceeded|"
    r"cannot allocate memory|out of memory|\bENOMEM\b|operation was aborted|interrupted",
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
    r"|.*: command not found\s*$"
    r"|.*\bcommand not found: \S+\s*$"                                   # zsh
    r"|(?:\(eval\)|\S*sh)(?::(?: line)? ?\d+)?: \S+: (?:not found|[Nn]o such file or directory)\s*$"   # sh, bash
    r"|(?:\(eval\)|\S*sh)(?::(?: line)? ?\d+)?: no such file or directory: \S+\s*$)",                 # zsh
    re.MULTILINE,
)
# A line worth keeping as the reason of a lesson, when no line above is in the output.
_ERROR_HINT = re.compile(r"(?:Error|Exception)\b|No module named|not found|No such file|ECONNREFUSED|\bfailed\b", re.IGNORECASE)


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


def _activate(simple):
    """`source .venv/bin/activate` or `. venv/bin/activate`: a read for the shell, a set-up step for a lesson."""
    words = [str(w) for w in simple.words]
    return simple.prog in ("source", ".") and len(words) == 2 and os.path.basename(words[1]).startswith("activate")


def judge(command, failed, code, output):
    """[(simple, status)] for the commands of a line that are not plain reads, in order.

    status: "f" failed with a real error, "ok" worked, "u" unknown.
    `failed` says which event fired, `code` is the line's exit code when known.
    """
    return [(s, st) for s, st, _ in _judge(command, failed, code, output)]


def _judge(command, failed, code, output):
    """judge(), with the exit code of each failed command when it is known: [(simple, status, code)]."""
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
        elif ops == {"&&"} and status == 0 and not any(p for _, _, p in mains[:-1]):
            # `a && b | tail` with status 0: `a` worked, and `b` ran with its status hidden by the pipe
            found += [(s, "ok", 0) for _, s, _ in mains[:-1]]
            found.append((mains[-1][1], "h", None))
        else:
            found += [(s, "u", None) for _, s, _ in mains]

    # An activation is kept: a lesson needs it among its steps. It is never counted as the work of the line.
    found = [(s, st, c) for s, st, c in found if not _is_mask(s) and (_activate(s) or not cmdparse.is_read(s))]
    work = [k for k, (s, _, _) in enumerate(found) if not _activate(s)]
    hidden = [k for k, (_, st, _) in enumerate(found) if st == "h"]
    out = []
    for k, (s, st, c) in enumerate(found):
        if st == "h":
            if len(hidden) == 1 and len(work) == 1 and _ERROR_LINES.search(output):
                st = "f"
            elif len(hidden) == 1 and len(work) == 1 and not failed:
                st = "ok"
            elif (len(hidden) == 1 and not failed and all(x == "ok" for j, (_, x, _) in enumerate(found) if j != k)
                    and not _ERROR_LINES.search(output)):
                st = "ok"     # the others of the line worked, and the output has no error line
            else:
                st = "u"
        if st == "f" and not _real(c, output):
            st = "u"
        if st == "f" and _activate(s):
            st = "u"
        out.append((s, st, c if st == "f" else None))
    return out


# --- the session log ----------------------------------------------------------------------------------

def _folder(ctx, simple):
    if simple.cwd is None:
        return "?"
    base = ctx.cwd if simple.cwd == "" else (simple.cwd if os.path.isabs(simple.cwd) else os.path.join(ctx.cwd, simple.cwd))
    return facts.relpath(ctx.root, base) or "?"


def _text(simple):
    return " ".join([simple.prog] + [str(w) for w in simple.words[1:]])


# Programs that run a project's tests, checks or build. The same program for the same purpose is the
# same command, whatever the flags, the paths and the way it is reached (`.venv/bin/`, `python -m`, `uv run`).
_PY = re.compile(r"^python(?:\d+(?:\.\d+)*)?$")
_RUNNERS = {"pytest", "unittest", "tox", "nox", "mypy", "ruff", "flake8", "pylint", "behave", "jest", "vitest",
            "mocha", "ava", "tsc", "eslint", "rspec", "phpunit", "playwright", "cypress"}
_VIA = {"uv": "run", "poetry": "run", "pipenv": "run", "pdm": "run", "hatch": "run", "rye": "run",
        "bundle": "exec", "npx": None, "pnpx": None, "bunx": None}
_PMS = {"npm", "pnpm", "yarn", "bun"}
_PM_ALIAS = {"t": "test", "tst": "test", "run-script": "run"}
_PM_INSTALL = {"install", "i", "ci", "add", "isntall"}
_SUBS = {"cargo": {"test", "build", "check", "run", "nextest"}, "go": {"test", "build", "vet", "run"},
         "dotnet": {"test", "build"}, "mvn": {"test", "verify", "package"}, "gradle": {"test", "build", "check"},
         "./gradlew": {"test", "build", "check"}, "rake": {"test", "spec"}, "mix": {"test"}, "swift": {"test", "build"}}


def _family(words):
    """The program and purpose of a test, check or build command, or None for any other command."""
    words = [str(w) for w in words]
    for _ in range(3):
        if not words:
            return None
        prog = os.path.basename(words[0])
        if prog in _VIA and (_VIA[prog] is None or (len(words) > 1 and words[1] == _VIA[prog])):
            words = words[1:] if _VIA[prog] is None else words[2:]
            while words and words[0].startswith("-"):
                words = words[1:]
            continue
        if _PY.match(prog) and len(words) > 2 and words[1] == "-m":
            words = words[2:]
            continue
        break
    if not words:
        return None
    prog = os.path.basename(words[0])
    prog = "pytest" if prog == "py.test" else prog
    if prog in _RUNNERS:
        return prog
    plain = [w for w in words[1:] if not w.startswith("-") and "=" not in w]
    if prog in _PMS:
        if not plain:
            return None
        sub = _PM_ALIAS.get(plain[0], plain[0])
        if sub == "run":
            sub = _PM_ALIAS.get(plain[1], plain[1]) if len(plain) > 1 else None
        if not sub or sub in _PM_INSTALL or sub == "--":
            return None
        return "%s %s" % (prog, sub)
    if prog == "make":
        return "make %s" % (plain[0] if plain else "")
    sub = _SUBS.get(words[0]) or _SUBS.get(prog)
    if sub and plain and plain[0] in sub:
        return "%s %s" % (prog, plain[0])
    return None


def _ident(simple):
    """What makes two commands the same command: the family of a test or build command, else the text."""
    return _family(simple.words) or _text(simple)


# Set-up steps: they install or prepare what the project needs. One of them makes a lesson, even with
# a file edit in between, because an edit cannot install a package.
_SETUP_SUBS = {
    "pip": {"install"}, "pip3": {"install"}, "uv": {"sync", "venv", "pip"}, "poetry": {"install"},
    "pipenv": {"install", "sync"}, "pdm": {"install", "sync"}, "conda": {"install", "create", "env"},
    "mamba": {"install", "create", "env"}, "npm": {"install", "i", "ci"}, "pnpm": {"install", "i"},
    "yarn": {"install"}, "bun": {"install", "i"}, "bundle": {"install"}, "composer": {"install"},
    "apt": {"install"}, "apt-get": {"install"}, "brew": {"install", "bundle"}, "cargo": {"fetch"},
    "go": {"mod"}, "make": {"install", "setup", "deps", "bootstrap", "init", "dev"}, "docker": {"compose"},
    "docker-compose": {"up"}, "rustup": {"install", "target", "component"}, "nvm": {"install", "use"},
    "pyenv": {"install"}, "asdf": {"install"}, "mise": {"install"},
}


def _setup(simple):
    """True when the command is a known set-up step: an install, a virtual env, services, a .env from its example."""
    words = [str(w) for w in simple.words]
    if not words:
        return False
    if _activate(simple):
        return True
    prog = os.path.basename(words[0])
    plain = [w for w in words[1:] if not w.startswith("-")]
    if _PY.match(prog) and len(words) > 2 and words[1] == "-m":
        return words[2] in ("venv", "virtualenv") or (words[2] == "pip" and "install" in words[3:])
    if prog in ("virtualenv", "pre-commit"):
        return True
    if prog in ("yarn", "pnpm") and not plain:
        return True                      # `yarn` alone installs
    if prog == "docker":
        return plain[:2] == ["compose", "up"]
    if prog == "cp" and len(plain) == 2:
        return os.path.basename(plain[1]).startswith(".env") and re.search(r"example|sample|template|dist", plain[0]) is not None
    return bool(plain) and plain[0] in _SETUP_SUBS.get(prog, ())


def _key(ctx, simple):
    return _hh("%s|%s" % (_folder(ctx, simple), _ident(simple)))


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
    """`h` just worked. Is a lesson due for it? Looks back to its failure, stopping at an earlier success.

    With a file edit in between, only the set-up steps count: an edit is a code change, an install is not.
    """
    steps, setup, edited, at_failure, code = [], set(), False, None, None
    for event in reversed(log):
        kind = event[0]
        if kind == "e":
            edited = True
            continue
        if kind == "ok" and event[1] == h:
            break
        if kind == "f" and event[1] == h:
            at_failure = [s for s in steps if s in setup] if edited else list(steps)   # the steps after this failure
            if len(event) > 2 and isinstance(event[2], int) and not isinstance(event[2], bool):
                code = event[2]
        elif kind in ("ok", "u") and event[1] != h:
            steps.append(event[1])
            if len(event) > 2 and event[2] == "s":
                setup.add(event[1])
    if not at_failure:
        return None
    ordered = []
    for s in reversed(at_failure):    # in the order they ran; a step run again keeps its first place
        if s not in ordered:
            ordered.append(s)
    if ctx.st.has("les_asked", h):
        return None
    due = ctx.st.get("les_due")
    due = due if isinstance(due, list) else []
    if any(d.get("h") == h for d in due):
        return None
    item = {"h": h, "steps": ordered[:8], "code": code}
    due.append(item)
    ctx.st.set("les_due", due[-10:])
    return item


def _record(ctx, command, failed, code, output):
    """Returns the lesson that just became due, or None."""
    new = None
    log = _log(ctx)
    for simple, status, at in _judge(command, failed, code, output):
        if simple.prog == "once":
            continue
        if status != "f" and _edits_tracked(ctx, simple):
            log.append(["e"])
            continue
        h = _key(ctx, simple)
        if status == "ok":
            new = _check_due(ctx, log, h) or new
        if status == "f":
            log.append([status, h, at] if isinstance(at, int) and at > 0 else [status, h])   # a number, never output
        else:
            log.append([status, h, "s"] if _setup(simple) else [status, h])
    ctx.st.set("les_log", log[-LOG_LIMIT:])
    return new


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
        new = _record(ctx, command, False, 0, output)
        if new and not ctx.agent_id:
            # Kept by the code at the moment the fix works: a model does not run an ask, and a run may end any time.
            done, entry = _keep(ctx, new)
            if done == "kept":
                return {"context": _told(entry)}
            if done or _has_lesson(ctx.root, new["h"]):
                return None
            return {"context": _ask(ctx, new["h"], [x for x in new.get("steps") or [] if isinstance(x, str)])}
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
                _line_texts(ctx, command, wanted, found)
    except Exception:
        return {}
    return found


def _line_texts(ctx, command, wanted, found):
    """Add to `found` the redacted text of each wanted simple command of one line. The first one seen is kept."""
    for simple in cmdparse.parse(command):
        if simple.sub or not simple.words:
            continue
        h = _key(ctx, simple)
        if h in wanted and h not in found:
            text = _shown(ctx, simple)
            if text:
                found[h] = text


def _shown(ctx, simple):
    """The command as typed, fit to keep: redacted, short, with no secret. None when it is not."""
    first = str(simple.words[0])
    first = first if first.startswith(("./", ".venv/", "venv/", "node_modules/")) else simple.prog
    text = " ".join(shlex.quote(str(w)) for w in [first] + list(simple.words[1:]))
    clean, findings = secretscan.redact(text, ctx.root)
    if not findings and not secretscan.suspects(text, ctx.root) and len(clean) <= 200:
        return clean
    return None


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
            if not isinstance(h, str) or not h or ctx.st.has("les_asked", h):
                continue
            if _keep(ctx, item)[0]:
                continue          # kept by the code, or a lesson for it is already kept: nothing to ask
            ctx.st.add("les_asked", h)
            if _has_lesson(ctx.root, h):
                continue
            return _ask(ctx, h, [s for s in item.get("steps") or [] if isinstance(s, str)])
    except Exception as err:
        state.log(ctx.root, "lessons.stop_request %s" % type(err).__name__)
    return None


def _keep_due(ctx, name):
    """Keep every lesson that is still due, with no word to the model. The net for a fix that worked
    when the write at that moment did not happen (a time-out, say)."""
    try:
        if ctx.agent_id:
            return None
        due = ctx.st.get("les_due")
        if not due or not isinstance(due, list):
            return None
        left = []
        for item in due:
            h = item.get("h") if isinstance(item, dict) else None
            if not isinstance(h, str) or not h or ctx.st.has("les_asked", h):
                continue
            if not _keep(ctx, item)[0]:
                left.append(item)     # the stop net can still ask for it
        ctx.st.set("les_due", left)
    except Exception as err:
        state.log(ctx.root, "lessons.%s %s" % (name, type(err).__name__))
    return None


def on_stop(ctx):
    """Stop: runs before the stop net, whatever the net decides."""
    return _keep_due(ctx, "on_stop")


def on_session_end(ctx):
    return _keep_due(ctx, "on_session_end")


# --- keeping a lesson without the model -----------------------------------------------------------------

WHO = "observed in session"   # the same as `once add --kind lesson` with no --who
STEP_LIMIT = 6
WHY_LIMIT = 200


def _family_lesson(root, h, idents):
    """True when an active lesson is about this command: the same key, or the same command family in its text."""
    try:
        entries = store.load_all(root)[0]
    except Exception:
        return False
    mark = "key " + _mark(h)
    for entry in entries:
        if not store.is_active(entry) or entry.get("kind") != "lesson":
            continue
        if mark in str(entry.get("source") or "") or any(mark in str(x) for x in entry.get("history") or []):
            return True
        plan = _plan(entry)
        if plan and plan[2] & idents:
            return True
    return False


def _error_line(text):
    """The line of a failed command's output that says what went wrong, or None."""
    lines = [re.sub(r"\s+", " ", x).strip() for x in str(text or "").splitlines()]
    lines = [x for x in lines if x and not re.match(r"^(?:Error: )?Exit code \d+$", x)]
    for pattern in (_ERROR_LINES, _ERROR_HINT):
        for line in lines:
            if pattern.search(line):
                return line[:WHY_LIMIT]
    return None


def _result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(x.get("text") or "") for x in content if isinstance(x, dict))
    return ""


def _failure_text(ctx, h):
    """The output of the first call in the transcript that ran command `h` and printed an error line."""
    path = ctx.data.get("transcript_path")
    if not isinstance(path, str) or not os.path.isfile(path):
        return None
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > TRANSCRIPT_TAIL:
            f.seek(size - TRANSCRIPT_TAIL)
            f.readline()
        lines = f.read().decode("utf-8", "replace").splitlines()
    uses, results = {}, []
    for line in lines:
        if '"tool_use"' not in line and '"tool_result"' not in line:
            continue
        try:
            node = json.loads(line)
        except ValueError:
            continue
        content = (node.get("message") or {}).get("content") if isinstance(node, dict) else None
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use" and part.get("name") == "Bash" and isinstance(part.get("input"), dict):
                command = part["input"].get("command")
                if isinstance(command, str):
                    uses[part.get("id")] = command
            elif part.get("type") == "tool_result":
                results.append((part.get("tool_use_id"), _result_text(part.get("content"))))
    for use_id, text in results:
        command = uses.get(use_id)
        if not command:
            continue
        if not any(_key(ctx, s) == h for s in cmdparse.parse(command) if s.words and not s.sub):
            continue
        line = _error_line(text)
        if line:
            return line
    return None


def _why(ctx, h, code):
    """The real error line, with no secret in it. Else the exit code. Else "not stated"."""
    try:
        line = _failure_text(ctx, h)
    except Exception:
        line = None
    if line:
        clean, findings = secretscan.redact(line, ctx.root)
        if findings or secretscan.suspects(line, ctx.root):
            return "not stated"      # never keep a secret from an error line
        return clean
    if isinstance(code, int) and code > 0:
        return "it failed with exit code %d" % code
    return "not stated"


def _keep(ctx, item):
    """Write the lesson for a due item to the store, the way `once add --kind lesson` does.

    Returns ("kept", entry), ("had", None) when a lesson for the same command is already kept,
    or (None, None) when it cannot be written: the commands are not known or hold a secret.
    """
    try:
        h = item.get("h")
        steps = [s for s in item.get("steps") or [] if isinstance(s, str)]
        if not isinstance(h, str) or not h or not steps or ctx.agent_id:
            return None, None
        texts = _texts(ctx, [h] + steps)
        command = ctx.tool_input.get("command") if ctx.tool_name == "Bash" else None
        worked = None
        if isinstance(command, str):
            _line_texts(ctx, command, set([h] + steps), texts)   # this line may not be in the transcript yet
            for simple in cmdparse.parse(command):
                if simple.words and not simple.sub and _key(ctx, simple) == h:
                    worked = _shown(ctx, simple)
        failed = texts.get(h)
        if not failed or any(s not in texts for s in steps):
            return None, None
        idents = set(_ident(s) for s in cmdparse.parse(failed) if s.words and not s.sub)
        if _family_lesson(ctx.root, h, idents):
            ctx.st.add("les_asked", h)
            return "had", None
        chosen = [texts[s] for s in steps]     # with an edit in between, only the set-up steps are here (_check_due)
        what = "Before %s, run in this order: %s" % (failed, ", then ".join(chosen[-STEP_LIMIT:]))
        if worked and worked.split(" ")[0] != failed.split(" ")[0]:
            what += ". It then worked as: %s" % worked     # `.venv/bin/pytest`, where `pytest` was not found
        if secretscan.suspects(what, ctx.root):
            return None, None
        entries = store.load_all(ctx.root)[0]
        if store.same_text(entries, what):
            ctx.st.add("les_asked", h)
            return "had", None
        today = facts.today()
        entry = store.new_entry(kind="lesson", what=what, why=_why(ctx, h, item.get("code")), who=WHO, when=today,
                                source=SOURCE % _mark(h), role="person", scope="whole project",
                                history=["%s added, %s" % (today, WHO)])
        store.add(ctx.root, entry)
        ctx.st.add("les_asked", h)
        return "kept", entry
    except Exception as err:
        state.log(ctx.root, "lessons.keep %s" % type(err).__name__)
        return None, None


def _told(entry):
    """One line for the model: the lesson is kept, and there is nothing to run."""
    what = str(entry.get("what") or "")
    what = what if len(what) <= 180 else what[:179].rstrip() + "…"
    return "once: kept this fix as lesson %s (no command needed): %s" % (entry.get("id"), what)


# --- the next session: the set-up first ---------------------------------------------------------------

_LESSON_TEXT = re.compile(r"^\s*Before (.+?)\s*[,:]\s*run(?: these)?(?: in this order)?\s*:?\s+(.+?)\.?\s*$", re.IGNORECASE | re.DOTALL)
REMIND_LIMIT = 600


_WORKED = re.compile(r"\.\s+It then worked as:\s*(.+?)\s*$", re.DOTALL)


def _plan(entry):
    """(failed command, [steps], {identities of the failed command}) from a lesson's text, or None."""
    m = _LESSON_TEXT.match(str(entry.get("what") or ""))
    if not m:
        return None
    rest = _WORKED.split(m.group(2))[0]
    steps = [s.strip() for s in re.split(r",\s*then\s+|;\s*then\s+|,\s+and then\s+|\s+then\s+", rest) if s.strip()]
    idents = set(_ident(s) for s in cmdparse.parse(m.group(1).strip()) if s.words and not s.sub)
    return (m.group(1).strip(), steps, idents) if steps and idents else None


def _worked_as(entry):
    m = _WORKED.search(str(entry.get("what") or ""))
    return m.group(1).rstrip(".") if m else None


def _step_keys(ctx, steps):
    """Keys of the steps that show the set-up ran. An activation alone does not: in a fresh clone there is no venv."""
    simples = [s for step in steps for s in cmdparse.parse(step) if s.words and not s.sub]
    real = [s for s in simples if not _activate(s) and not cmdparse.is_read(s)]
    return set(_key(ctx, s) for s in (real or [s for s in simples if _activate(s)]))


def on_pre_tool(ctx):
    """PreToolUse: a command a kept lesson is about, while none of its set-up steps ran in this session.

    The first such call of a session is denied, once per lesson, with the steps in the reason: a model
    that read the lesson at the start can still run the tests first. A second try always runs, so a
    session where the set-up is already done loses one call at most.
    """
    try:
        if ctx.tool_name != "Bash" or ctx.agent_id:
            return None
        command = ctx.tool_input.get("command")
        if not isinstance(command, str) or not command.strip():
            return None
        simples = [s for s in cmdparse.parse(command) if s.words and not s.sub]
        if not simples:
            return None
        idents = [_ident(s) for s in simples]
        entries = [e for e in store.load_all(ctx.root)[0] if store.is_active(e) and e.get("kind") == "lesson"]
        if not entries:
            return None
        ran = set(e[1] for e in _log(ctx) if isinstance(e, list) and len(e) > 1 and e[0] in ("ok", "u"))
        for entry in entries:
            plan = _plan(entry)
            if not plan:
                continue
            failed, steps, wanted = plan
            hit = next((k for k, x in enumerate(idents) if x in wanted), None)
            if hit is None:
                continue
            mark = _hh("reminded|" + str(entry.get("id")))
            if ctx.st.has("les_reminded", mark):
                continue
            keys = _step_keys(ctx, steps)
            if not keys:
                continue
            before = set(_key(ctx, s) for s in simples[:hit])
            if keys & (ran | before):
                continue   # a step already ran: the set-up is under way or done
            ctx.st.add("les_reminded", mark)
            worked = _worked_as(entry)
            reason = ("once: before %s, this project needs: %s (lesson %s, kept %s). Run %s first%s. "
                      "If it is already set up, run your command again." % (
                          failed, ", then ".join(steps), entry.get("id"), entry.get("when") or "earlier",
                          "them" if len(steps) > 1 else "it", ", then %s" % worked if worked else ""))
            clean, findings = secretscan.redact(reason, ctx.root)
            return {"deny": clean[:REMIND_LIMIT]}
    except Exception as err:
        state.log(ctx.root, "lessons.on_pre_tool %s" % type(err).__name__)
    return None


ASK_LIMIT = 300   # characters. The person sees the whole text, so it is one short line
_HEAD = "once: a set-up fix worked. To keep it, run: "
_WHY = '--why "<the real error, one line>"'


def _ask(ctx, h, steps):
    """One line: a few words, then the command, pre-filled with the commands that worked, in order."""
    texts = _texts(ctx, [h] + steps)
    command = ctx.tool_input.get("command") if ctx.tool_name == "Bash" else None
    if isinstance(command, str) and any(x not in texts for x in [h] + steps):
        try:
            _line_texts(ctx, command, set([h] + steps), texts)   # the line of this event: it may not be in the transcript yet
        except Exception:
            pass
    source = "--source %s" % shlex.quote(SOURCE % _mark(h))
    failed = texts.get(h)
    known = [texts[s] for s in steps if s in texts]
    if failed and steps and len(known) == len(steps):
        what = "Before %s, run in this order: %s" % (failed, ", then ".join(known[-3:]))   # at most three steps
        line = "%sonce add --kind lesson %s %s %s" % (_HEAD, shlex.quote(what), _WHY, source)
        if len(line) <= ASK_LIMIT:
            return line
    return '%sonce add --kind lesson "<the commands that fixed it, in order>" %s %s' % (_HEAD, _WHY, source)
