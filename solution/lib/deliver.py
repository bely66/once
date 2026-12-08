"""Recall: bring an entry back where it belongs, and leave it out elsewhere.

Three moments, one matcher:

    on_session_start   whole-project entries and lessons, blocking ones first, then the newest
    on_prompt          the one reminder line, and scoped entries the person's message names
    on_pre_tool        scoped entries for the file being written or the command being run

`match_scoped(entry, paths, words)` is the only place that decides whether a
scoped entry applies. It compares path PARTS, never prefixes, so `apps/web`
and `apps/web-old` are different folders.

An entry is delivered once per session (`delivered` in the session state),
and only what was actually returned is recorded. Nothing here raises: any
doubt means nothing is delivered.
"""
import fnmatch
import os
import re
import shlex
import unicodedata

import facts
import state
import store

FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_OPERATORS = set("();<>|&")
_GLOB = re.compile(r"[*?\[]")
MAX_TEXT = 20000     # characters of a prompt or a command that are looked at
MAX_TOKENS = 300
TAIL_ROOM = 200      # UTF-16 units kept free for the closing lines


def u16len(text):
    return len(str(text).encode("utf-16-le")) // 2


# --- words --------------------------------------------------------------------------------

def words_of(text):
    """Lowercase words of a text, without accents or vowel marks, as a set."""
    text = unicodedata.normalize("NFKD", str(text or "")[:MAX_TEXT]).lower()
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return set(re.findall(r"\w+", text, re.UNICODE))


def _word_hit(task_word, word):
    """A task word and a word of the work are the same word, or forms of it (commit, commits, committing)."""
    if task_word == word:
        return True
    short, long_ = sorted((task_word, word), key=len)
    if len(short) < 4 or len(long_) - len(short) > 4:
        return False
    if long_.startswith(short):
        return True
    # release / releasing, migrate / migration: the last letter changes.
    return len(short) >= 7 and long_[: len(short) - 1] == short[:-1]


def _task_hit(task, wordset):
    needed = words_of(task)
    if not needed or not wordset:
        return False
    return all(any(_word_hit(t, w) for w in wordset) for t in needed)


# --- paths --------------------------------------------------------------------------------

def _parts(path):
    parts = [p for p in str(path or "").replace("\\", "/").strip().split("/") if p and p != "."]
    if ".." in parts:
        return None
    return parts[:60]


def path_match(pattern, path):
    """True when `path` (relative to the project root) is the pattern's file or folder, or under it.

    Whole path parts are compared. `*` stays inside one part, `**` covers any
    number of parts, and a pattern with no slash but a glob (`*.sql`) matches
    at any depth. A bare folder covers everything under it.
    """
    pp, tp = _parts(pattern), _parts(path)
    if not pp or not tp:
        return False
    if len(pp) == 1 and pp[0] != "**" and _GLOB.search(pp[0]):
        pp = ["**"] + pp
    seen = {}

    def walk(i, j):
        key = (i, j)
        if key in seen:
            return seen[key]
        if i == len(pp):
            hit = True  # the pattern is used up: the path is that file or folder, or under it
        elif pp[i] == "**":
            hit = any(walk(i + 1, k) for k in range(j, len(tp) + 1))
        elif j == len(tp):
            hit = False
        else:
            # The literal name first: a folder named `[id]` is a name, not a character class.
            hit = (tp[j] == pp[i] or fnmatch.fnmatchcase(tp[j], pp[i])) and walk(i + 1, j + 1)
        seen[key] = hit
        return hit

    return walk(0, 0)


def _pass_timeout(err):
    """The dispatcher's time limit is an exception too: it must reach the dispatcher, not stop here."""
    if type(err).__name__ == "_Timeout":
        raise err


def _log(ctx, text):
    try:
        state.log(ctx.root, text)
    except Exception:
        pass


def is_scoped(entry):
    return bool(entry.get("paths") or entry.get("task"))


def match_scoped(entry, paths, words):
    """Does this scoped entry apply to work on these paths, described by these words?

    paths: paths relative to the project root. words: lowercase words of the
    prompt or the command. An entry with no paths and no task is not scoped
    and gives False: it is delivered at session start instead.
    When the entry has paths and the work names only other paths, a task
    word alone does not bring it up.
    """
    try:
        entry_paths = entry.get("paths") or []
        entry_tasks = entry.get("task") or []
        paths = [p for p in (paths or []) if p]
        if entry_paths and any(path_match(pattern, p) for pattern in entry_paths for p in paths):
            return True
        if entry_tasks and not (entry_paths and paths):
            wordset = set(words or [])
            return any(_task_hit(task, wordset) for task in entry_tasks)
    except Exception as err:
        _pass_timeout(err)
    return False


def _rel(ctx, token, base):
    """A path as written, turned into one relative to the project root. None when it is outside."""
    try:
        rel = facts.relpath(ctx.root, token, cwd=base)
    except Exception as err:
        _pass_timeout(err)
        return None
    if not rel or rel == ".":
        return None
    return rel


def _token_path(ctx, token, bases):
    """The project path a word names, or None. A word with no slash counts only when it exists."""
    token = str(token or "")
    if not token or len(token) > 400 or "://" in token or "$" in token or "`" in token or "\0" in token:
        return None
    if token in (".", "..", "/", "~"):
        return None
    try:
        if os.path.isabs(token) or token.startswith("~"):
            return _rel(ctx, token, bases[0])
        for base in bases:
            if os.path.exists(os.path.join(base, token)):
                return _rel(ctx, token, base)
    except (OSError, ValueError):
        return None
    if "/" in token:
        # A file that does not exist yet counts when its first folder does: `apps/web/new.ts` is a
        # path, `and/or` and `origin/main` are not.
        first = token.replace("\\", "/").split("/", 1)[0]
        for base in bases:
            if first and first not in (".", "..") and os.path.exists(os.path.join(base, first)):
                return _rel(ctx, token, base)
            if first in (".", ".."):
                return _rel(ctx, token, base)
    return None


def _bases(ctx):
    return [ctx.cwd] if os.path.realpath(ctx.cwd) == os.path.realpath(ctx.root) else [ctx.cwd, ctx.root]


def prompt_paths(ctx, prompt):
    paths = []
    bases = _bases(ctx)
    for raw in str(prompt or "")[:MAX_TEXT].split()[:MAX_TOKENS]:
        token = raw.lstrip("\"'`([{<,;:!?@").rstrip("\"'`)]}>,;:!?.")
        rel = _token_path(ctx, token, bases)
        if rel and rel not in paths:
            paths.append(rel)
    return paths


def _tokens(command):
    command = str(command or "")[:MAX_TEXT]
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)[: MAX_TOKENS * 2]
    except ValueError:
        return command.split()[: MAX_TOKENS * 2]


def _is_operator(token):
    return bool(token) and all(ch in _OPERATORS for ch in token)


def _unquoted(command):
    """The command without its quoted texts: a commit message is not the action."""
    command = str(command or "")[:MAX_TEXT]
    command = re.sub(r"\"(?:\\.|[^\"\\])*\"|'[^']*'", " ", command)
    return command


def command_facts(ctx, command):
    """(paths, words, own, reads_store) for a shell command.

    paths: the folder the command runs in (when it is not the project root),
    each folder it `cd`s into and each path it names. own: the command is the
    plugin's own. reads_store: it runs `once list` or `once show`.
    """
    tokens = _tokens(command)
    paths = []

    def keep(rel):
        if rel and rel not in paths:
            paths.append(rel)

    keep(_rel(ctx, ctx.cwd, ctx.root))
    cur = ctx.cwd
    own = reads_store = False
    at_start, prev = True, ""
    for i, token in enumerate(tokens):
        if _is_operator(token):
            at_start, prev = True, ""
            continue
        if at_start and os.path.basename(token) == "once":
            if i == 0:
                own = True
            if i + 1 < len(tokens) and tokens[i + 1] in ("list", "show"):
                reads_store = True
        if prev in ("cd", "pushd") and not token.startswith("-"):
            keep(_rel(ctx, token, cur))
            try:
                target = os.path.expanduser(token) if token.startswith("~") else token
                cur = os.path.normpath(os.path.join(cur, target))
            except (OSError, ValueError):
                pass
        else:
            candidate = token
            if "=" in token and not token.startswith("/"):
                candidate = token.split("=", 1)[1]  # --file=path, NAME=path
            elif token.startswith("-"):
                candidate = ""
            keep(_token_path(ctx, candidate, [cur]))
        at_start, prev = False, token
    return paths, words_of(_unquoted(command)), own, reads_store


# --- which entries, in which order ------------------------------------------------------------

def _active(root):
    entries, _ = store.load_all(root)
    return [e for e in entries if store.is_active(e)]


def _mtime(root, entry):
    try:
        return os.path.getmtime(os.path.join(root, entry.get("_file") or ""))
    except OSError:
        return 0


def _ordered(root, entries):
    """Blocking entries first, then the newest."""
    newest = sorted(entries, key=lambda e: (e.get("when", ""), _mtime(root, e), e.get("id", "")), reverse=True)
    return sorted(newest, key=lambda e: e.get("state") != "blocking")


def _line(entry):
    import cli
    return "- " + cli.describe(entry)


def _fit(lines, candidates, room):
    """Add entry lines while they fit. Returns the entries that were added."""
    shown = []
    used = u16len("\n".join(lines))
    for entry in candidates:
        line = _line(entry)
        cost = u16len(line) + 1
        if used + cost > room:
            break
        lines.append(line)
        used += cost
        shown.append(entry)
    return shown


def _token_for(ctx, entry):
    return entry["id"] if not ctx.agent_id else "%s:%s" % (ctx.agent_id, entry["id"])


def _delivered_key(ctx):
    return "delivered" if not ctx.agent_id else "delivered_sub"


def _scoped_block(ctx, paths, words, room):
    """The text for the scoped entries that match and were not delivered yet, or ''."""
    if not paths and not words:
        return ""
    key = _delivered_key(ctx)
    matched = []
    for entry in _ordered(ctx.root, _active(ctx.root)):
        if not is_scoped(entry) or ctx.st.has(key, _token_for(ctx, entry)):
            continue
        if match_scoped(entry, paths, words):
            matched.append(entry)
    if not matched:
        return ""
    lines = ["once: kept earlier for this part of the project. Apply what fits, and say who decided and why:"]
    shown = _fit(lines, matched, room - 60)
    if not shown:
        return ""
    if len(shown) < len(matched):
        lines.append("(%d more not shown. Run: once list)" % (len(matched) - len(shown)))
    text = "\n".join(lines)
    if u16len(text) > room:
        return ""
    for entry in shown:
        ctx.st.add(key, _token_for(ctx, entry))
    return text


# --- handlers ---------------------------------------------------------------------------------

def on_session_start(ctx):
    """The '## Entries' part of the start text."""
    try:
        return _session_start(ctx)
    except Exception as err:
        _pass_timeout(err)
        _log(ctx, "deliver.on_session_start %s" % type(err).__name__)
        return None


def _session_start(ctx):
    # A new start, a resume, a clear or a compaction: what was shown before may be gone from the context.
    ctx.st.set("delivered", [])
    ctx.st.set("delivered_sub", [])
    active = _active(ctx.root)
    if not active:
        text = "## Entries\nNothing is kept for this project yet."
        return {"context": text} if u16len(text) <= ctx.context_left() else None
    here = [_rel(ctx, ctx.cwd, ctx.root)]  # a session started in a subfolder is already there
    full, later = [], 0
    for entry in _ordered(ctx.root, active):
        if not is_scoped(entry) or entry.get("kind") == "lesson" or match_scoped(entry, here, []):
            full.append(entry)
        else:
            later += 1
    room = ctx.context_left()
    lines = ["## Entries"]
    shown = _fit(lines, full, room - TAIL_ROOM)
    left = len(full) - len(shown)
    if left:
        lines.append("(%d more not shown. Run: once list)" % left)
    if later:
        lines.append(
            "(%d %s to specific folders or tasks and %s shown when the work gets there.)"
            % (later, "more apply" if shown or left else ("applies" if later == 1 else "apply"),
               "is" if later == 1 else "are")
        )
    text = "\n".join(lines)
    if u16len(text) > room:
        return None
    ctx.st.set("delivered", sorted(e["id"] for e in shown))
    return {"context": text}


def _reminder(ctx):
    person = re.sub(r"\s+", " ", str(ctx.person() or "the person")).strip()[:60]
    line = "once: today is %s; the person is %s. " % (ctx.today(), person)
    if ctx.permission_mode == "plan":
        return line + "If they state a rule or a decision, write the full `once add ...` line on a line of its own in your answer."
    return line + "If they state a rule, a decision or a correction, run `once add` before you answer."


def on_prompt(ctx):
    """One reminder line, and the scoped entries the person's message names."""
    try:
        import hooks
        if not hooks.is_person_prompt(ctx.data):
            return None
        prompt = str(ctx.data.get("prompt") or "")
        line = _reminder(ctx)
        room = ctx.context_left() - u16len(line) - 2
        block = ""
        if room > 0:
            try:
                block = _scoped_block(ctx, prompt_paths(ctx, prompt), words_of(prompt), room)
            except Exception as err:
                _pass_timeout(err)
                _log(ctx, "deliver.on_prompt %s" % type(err).__name__)
        return {"context": line + ("\n" + block if block else "")}
    except Exception as err:
        _pass_timeout(err)
        _log(ctx, "deliver.on_prompt %s" % type(err).__name__)
        return None


def on_pre_tool(ctx):
    """The scoped entries for the file being written or the command being run."""
    try:
        return _pre_tool(ctx)
    except Exception as err:
        _pass_timeout(err)
        _log(ctx, "deliver.on_pre_tool %s" % type(err).__name__)
        return None


def _pre_tool(ctx):
    paths, words = [], set()
    if ctx.tool_name in FILE_TOOLS:
        target = ctx.tool_input.get("file_path") or ctx.tool_input.get("notebook_path")
        if not isinstance(target, str):
            return None
        rel = _rel(ctx, target, ctx.cwd)
        if rel:
            paths.append(rel)
    elif ctx.tool_name == "Bash":
        command = ctx.tool_input.get("command")
        if not isinstance(command, str) or not command.strip():
            return None
        paths, words, own, reads_store = command_facts(ctx, command)
        if reads_store and not ctx.agent_id:
            state.turn(ctx.st)["read_store"] = True
        if own:
            return None
    else:
        return None
    text = _scoped_block(ctx, paths, words, ctx.context_left())
    return {"context": text} if text else None
