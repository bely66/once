"""Recall: bring an entry back where it belongs, and leave it out elsewhere.

Three moments, one matcher:

    on_session_start   whole-project entries and lessons, blocking ones first, then the newest
    on_subagent_start  the same entries for a subagent, in a smaller room, with the allowed way of
                       each blocking rule. Never the protocol text: a subagent does not record
    on_prompt          the one reminder line, scoped entries the person's message names, and the
                       whole-project entries that did not fit in the start text
    on_pre_tool        scoped entries for the file being written or the command being run, and an
                       entry that did not fit in the start text when the work is about it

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
_OUTSIDE = re.compile(r"(?:^|[\s\"'`(\[<=])(?:~[\w.-]*|\.\.)?/[^\s/]+/[^\s]")  # /etc/x/y, ~/notes/x, ../other/x
MAX_TEXT = 20000     # characters of a prompt or a command that are looked at
MAX_TOKENS = 300
TAIL_ROOM = 200      # UTF-16 units kept free for the closing lines
SCOPES_ROOM = 400    # UTF-16 units for the list of folders and tasks that have a rule
SUB_ROOM = 2000      # UTF-16 units of start text for one subagent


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


# "run the tests", "make sure the tests pass": the folder's name is said, but nothing is to be written
# there. "add a test", "fix the failing tests": work on the tests themselves. A word counts as said
# only to be run or checked when, in every place it appears, the nearest verb before it (up to four
# words back) is one of running or looking, or a word of passing or failing follows it (up to three).
_WRITE_VERBS = {"add", "write", "create", "rename", "move", "delete", "remove", "edit", "change", "update", "fix",
                "refactor", "rewrite", "split", "extend", "cover", "modify", "adjust", "clean", "organize",
                "reorganize", "restructure", "convert", "port", "migrate", "implement", "replace", "merge",
                "generate", "scaffold", "drop", "simplify", "parametrize", "new"}
_RUN_VERBS = {"run", "rerun", "runs", "running", "ran", "execute", "executes", "executing", "check", "checking",
              "see", "read", "look", "list", "show", "view", "open", "try", "launch", "start", "trigger", "watch",
              "wait", "pytest"}
_RUN_AFTER = {"pass", "passes", "passing", "passed", "fail", "fails", "failing", "failed", "green", "red", "broke",
              "broken", "break", "breaks", "breaking", "flaky", "run", "runs", "ran", "running", "output", "suite",
              "result", "results", "log", "logs", "succeed", "succeeds"}


def idle_words(text):
    """The words of a message said only to run, check or talk about the result of something."""
    text = unicodedata.normalize("NFKD", str(text or "")[:MAX_TEXT]).lower()
    order = re.findall(r"\w+", text, re.UNICODE)[: MAX_TOKENS * 4]
    idle, busy = set(), set()
    for i, word in enumerate(order):
        verdict = None
        for before in reversed(order[max(0, i - 4):i]):
            if before in _WRITE_VERBS:
                verdict = False
                break
            if before in _RUN_VERBS:
                verdict = True
                break
        if verdict is None:
            verdict = any(after in _RUN_AFTER for after in order[i + 1:i + 4])
        (idle if verdict else busy).add(word)
    return idle - busy


def prompt_paths(ctx, prompt, idle=()):
    """The project paths a message names. A bare folder name said only to run it ("run the tests") is not one."""
    paths = []
    bases = _bases(ctx)
    for raw in str(prompt or "")[:MAX_TEXT].split()[:MAX_TOKENS]:
        token = raw.lstrip("\"'`([{<,;:!?@").rstrip("\"'`)]}>,;:!?.")
        if idle and "/" not in token and "\\" not in token and token.lower() in idle:
            if any(os.path.isdir(os.path.join(base, token)) for base in bases):
                continue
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
    quiet = False      # this part of the command runs a test suite or searches: the paths it names are not work there
    for i, token in enumerate(tokens):
        if _is_operator(token):
            if ">" in token or token.startswith("<"):
                prev = token  # a redirection: the next word is a file, and the same command goes on
                continue
            at_start, prev, quiet = True, "", False
            continue
        if _is_operator(prev) and ">" in prev:
            keep(_token_path(ctx, token, [cur]))  # output written there, whatever the command is
            prev = token
            continue
        if at_start and "=" not in token:
            quiet = _runs_or_searches(tokens, i)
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
            if not quiet:
                keep(_token_path(ctx, candidate, [cur]))
        at_start, prev = (at_start and "=" in token and not token.startswith("-")), token
    return paths, words_of(_unquoted(command)), own, reads_store


_RUNNERS = {"pytest", "py.test", "tox", "nox", "jest", "vitest", "mocha", "ava", "rspec", "phpunit", "ward"}
_RUNNER_MODULES = {"pytest", "unittest", "tox", "nox"}
_SEARCHERS = {"grep", "egrep", "fgrep", "rg", "ag", "ack"}


def _runs_or_searches(tokens, i):
    """Does the command starting at tokens[i] only run a test suite or search files?

    `pytest tests/`, `python -m pytest tests/ -q`, `grep -rn foo tests/`: the folder is read, nothing is
    written there, so a rule for that folder is not about this work. Output redirected into the folder
    still counts (the caller handles it).
    """
    words = []
    for token in tokens[i:i + 12]:
        if _is_operator(token):
            break
        words.append(token)
    if not words:
        return False
    rest = words[:]
    first = os.path.basename(rest[0])
    if first in ("npx", "bunx", "uvx", "pnpx") and len(rest) > 1:
        rest = rest[1:]
    elif first in ("uv", "poetry", "pipenv", "pdm", "hatch", "rye") and len(rest) > 2 and rest[1] == "run":
        rest = rest[2:]
    prog = os.path.basename(rest[0])
    nxt = rest[1] if len(rest) > 1 else ""
    if prog in _RUNNERS or prog in _SEARCHERS:
        return True
    if re.match(r"python[\d.]*$", prog) and nxt == "-m" and len(rest) > 2 and rest[2] in _RUNNER_MODULES:
        return True
    if prog in ("go", "cargo") and nxt == "test":
        return True
    if prog == "git" and nxt in ("grep", "log", "blame"):
        return True
    if prog == "find":
        return not any(t in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint") for t in tokens[i:i + 60])
    return False


# --- which entries, in which order ------------------------------------------------------------

def _active(root):
    import written
    entries, _ = store.load_all(root)
    # A watched line of CLAUDE.md is loaded by the host: delivering it too would say it twice.
    return [e for e in entries if store.is_active(e) and not written.in_file(root, e) and not written.asleep(root, e)]


def _mtime(root, entry):
    try:
        return os.path.getmtime(os.path.join(root, entry.get("_file") or ""))
    except OSError:
        return 0


def _ordered(root, entries):
    """Blocking entries first, then the newest."""
    newest = sorted(entries, key=lambda e: (e.get("when", ""), _mtime(root, e), e.get("id", "")), reverse=True)
    return sorted(newest, key=lambda e: e.get("state") != "blocking")


def _one_line(text, limit=0):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if not limit or len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _line(entry):
    """One entry as it is delivered: the rule in full (the store holds at most 600 characters), who, when, why."""
    bits = ["%s, %s" % (entry.get("who") or "?", entry.get("when") or "?")]
    bits.append("applies to: %s" % (_one_line(entry.get("scope"), 120) or "whole project"))
    if entry.get("until"):
        bits.append("until %s" % _one_line(entry["until"], 120))
    if entry.get("role") == "third-party":
        bits.append("passed on by the person, not decided by them (%s)" % _one_line(entry.get("source"), 120))
    if entry.get("state") != "live":
        bits.append(str(entry.get("state")))
    return "- %s: %s | why: %s | %s" % (entry["id"], _one_line(entry.get("what"), 700), _one_line(entry.get("why"), 200),
                                        "; ".join(bits))


def _sub_line(entry):
    """The line a subagent gets: the same, and for a blocking rule what to do instead."""
    line = _line(entry)
    if entry.get("state") == "blocking":
        line += " | this action is denied. Instead: %s" % (
            _one_line(entry.get("allowed"), 300) or "not stated, so leave it and say so in your answer")
    return line


def _fit(lines, candidates, room, line_of=None):
    """Add entry lines while they fit. Returns the entries that were added."""
    line_of = line_of or _line
    shown = []
    used = u16len("\n".join(lines))
    for entry in candidates:
        line = line_of(entry)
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


# --- a rule that did not fit in the start text ---------------------------------------------------
# A whole-project entry has no path and no task word, so the only thing that can say "the work is
# about this rule" is its own text: it is relevant when it shares a word with the message, the
# command or the file path. Words of four letters or more (three in other scripts), compared by
# stem with a length bound like task words, and never a word that a quarter of the store uses
# ("with", "every", the project's name). A wrong hit costs nothing: the rule holds for the whole
# project anyway. A miss costs nothing either at a message: what is left follows there, newest first.

MIN_WORD = 4
COMMON_SHARE = 4     # a word used by more than 1 in 4 entries says nothing about one of them
COMMON_FROM = 8      # ...once the store has this many entries


def _content_words(text):
    out = set()
    for word in words_of(text):
        if word.isdigit():
            continue
        if len(word) >= MIN_WORD or (len(word) == MIN_WORD - 1 and not word.isascii()):
            out.add(word)
    return out


def _stems(word):
    """The word and its forms cut by up to five letters, never under four."""
    return {word[:k] for k in range(max(MIN_WORD, len(word) - 5), len(word) + 1)} if len(word) >= MIN_WORD else {word}


class _Work(object):
    """The words of the message, command or path, indexed once so that 300 rules stay cheap."""

    def __init__(self, words):
        self.words = set(w for w in (words or []) if isinstance(w, str) and not w.isdigit()
                         and (len(w) >= MIN_WORD or (len(w) == MIN_WORD - 1 and not w.isascii())))
        self.short = set(w for w in (words or []) if isinstance(w, str) and len(w) == MIN_WORD - 1 and not w.isdigit())
        self.stems = set()
        for word in list(self.words)[:MAX_TOKENS * 4]:
            self.stems |= _stems(word)

    def has(self, word):
        if word in self.stems or word in self.short or (len(word) >= 7 and word[:-1] in self.stems):
            return True
        return len(word) > MIN_WORD and not self.words.isdisjoint(_stems(word))

    def count(self, rule_words):
        return sum(1 for word in rule_words if self.has(word))

    def about(self, rule_words):
        for word in rule_words:
            if word in self.stems or (len(word) >= 7 and word[:-1] in self.stems):
                return True
            if len(word) > MIN_WORD and not self.words.isdisjoint(_stems(word)):
                return True
        return False


def _common_words(entries):
    if len(entries) < COMMON_FROM:
        return set()
    seen = {}
    for entry in entries:
        for word in _content_words(entry.get("what")):
            seen[word] = seen.get(word, 0) + 1
    return {word for word, n in seen.items() if n * COMMON_SHARE > len(entries)}


def _named_in_words(entry, work, common):
    """A message that names no path can still be about a scoped entry: it says the folder's name.

    True when a word of the message is the name of the entry's own folder or file (the last part
    of one of its paths: `pricing` for apps/web/src/pages/pricing/**), or when two different
    words of the rule's text are in the message. One shared word of the text is not enough here:
    a scoped rule that comes up everywhere is the failure its scope exists to prevent.
    """
    for pattern in entry.get("paths") or []:
        names = [p for p in (_parts(pattern) or []) if not _GLOB.search(p)]
        if names and work.count(w for w in words_of(names[-1]) if len(w) >= MIN_WORD - 1 and not w.isdigit()):
            return True
    return work.count(_content_words(entry.get("what")) - common) >= 2


def note_own(ctx, command):
    """Remember, as hashes, the texts of a `once` command this session runs.

    The entry it makes is then not delivered back to the session that wrote it. Per session, so
    another session working at the same time still gets the entry.
    """
    try:
        tokens = shlex.split(str(command or "")[:MAX_TEXT])
    except ValueError:
        return
    kept = ctx.st.get("own_texts")
    kept = kept if isinstance(kept, list) else []
    for token in tokens[1:40]:
        text = store.normalize(token)
        if token.startswith("-") or " " not in text:
            continue
        mark = state.h(text)
        if mark not in kept:
            kept.append(mark)
    ctx.st.set("own_texts", kept[-200:])


def _own(ctx, entry, own_texts):
    return bool(own_texts) and state.h(store.normalize(entry.get("what"))) in own_texts


def _later_block(ctx, paths, words, room, fill=False, by_words=True, idle=()):
    """The text for the entries that were not delivered yet and belong to this moment, or ''.

    A scoped entry belongs when its path or task matches. An entry that did not fit in the start
    text belongs when its text shares a word with the work. With `fill` (a message of the person)
    the rest of what did not fit follows as far as the room allows. Blocking entries go first,
    then the ones that belong, then the newest.
    """
    key = _delivered_key(ctx)
    active = _active(ctx.root)
    own_texts = set(x for x in (ctx.st.get("own_texts") or []) if isinstance(x, str))
    waiting = [e for e in active if not ctx.st.has(key, _token_for(ctx, e)) and not _own(ctx, e, own_texts)]
    if not waiting:
        return ""
    # Only what the start text of this session left out. An entry made during the session is not
    # brought back to the model that just wrote it.
    left_over = set(x for x in (ctx.st.get("start_left") or []) if isinstance(x, str))
    if ctx.agent_id:
        # A subagent has its own start text, so also its own list of what that text left out.
        mark = ctx.agent_id + ":"
        left_over |= set(x[len(mark):] for x in (ctx.st.get("sub_left") or []) if isinstance(x, str) and x.startswith(mark))
    work = _Work(set(words or []) | words_of(" ".join(paths or [])))
    common = _common_words(active) if work.words else set()
    # A folder named only to run it ("run the tests") does not bring the folder's rule.
    named_work = _Work(set(words or []) - set(idle)) if idle else work
    belongs, rest = [], []
    for entry in _ordered(ctx.root, waiting):
        hit = False
        if is_scoped(entry) and (paths or words):
            hit = match_scoped(entry, paths, words)
            if not hit and fill and by_words and not paths and not ctx.agent_id:
                # The message names no path. Its words may still name the entry's folder.
                hit = _named_in_words(entry, named_work, common)
        if not hit and entry.get("id") in left_over:
            hit = bool(work.words) and work.about(_content_words(entry.get("what")) - common)
            if not hit:
                if fill and not ctx.agent_id:
                    rest.append(entry)
                continue
        if hit:
            belongs.append(entry)
    chosen = belongs + rest
    if not chosen:
        return ""
    chosen.sort(key=lambda e: e.get("state") != "blocking")  # stable: the order above is kept inside each group
    if ctx.agent_id:
        # A subagent is told the rule and nothing else: no request to name who decided.
        lines = ["once: kept for this project and not shown to you yet. Apply what fits:"]
    else:
        lines = ["once: kept earlier and not shown yet in this session. Apply what fits, and say who decided and why:"]
    shown = _fit(lines, chosen, room - 110, _sub_line if ctx.agent_id else None)
    if not shown:
        return ""
    if len(shown) < len(chosen):
        more = len(chosen) - len(shown)
        lines.append("(%d more not shown. %sRun: once list)" % (more, "They follow with the next messages. " if fill else ""))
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
    ctx.st.set("sub_left", [])
    ctx.st.set("start_left", [])
    ctx.st.set("own_texts", [])
    active = _active(ctx.root)
    if not active:
        text = "## Entries\nNothing is kept for this project yet."
        return {"context": text} if u16len(text) <= ctx.context_left() else None
    here = [_rel(ctx, ctx.cwd, ctx.root)]  # a session started in a subfolder is already there
    full, scoped = [], []
    for entry in _ordered(ctx.root, active):
        if not is_scoped(entry) or entry.get("kind") == "lesson" or match_scoped(entry, here, []):
            full.append(entry)
        else:
            scoped.append(entry)
    # Lessons first: how to set up and run things here is read before the first command, and the
    # room cuts the end of the list, never a lesson. Then blocking rules, then the newest (stable sort).
    full.sort(key=lambda e: e.get("kind") != "lesson")
    later = len(scoped)
    room = ctx.context_left()
    lines = ["## Entries"]
    shown = _fit(lines, full, room - TAIL_ROOM)
    left = len(full) - len(shown)
    if left:
        lines.append("(%d more not shown. Run: once list)" % left)
    if later:
        # Where they apply, not what they say: a model that knows a folder has a rule looks before
        # it edits there, and the rule itself stays out of sessions that never go there.
        lines.append(
            "(%d %s to specific folders or tasks and %s shown when the work gets there%s)"
            % (later, "more apply" if shown or left else ("applies" if later == 1 else "apply"),
               "is" if later == 1 else "are", _scopes(scoped, min(SCOPES_ROOM, room - u16len("\n".join(lines)) - 160)))
        )
    text = "\n".join(lines)
    if u16len(text) > room:
        ctx.st.set("start_left", [e["id"] for e in full])  # no room for the section at all: all of it waits
        return None
    ctx.st.set("delivered", sorted(e["id"] for e in shown))
    ctx.st.set("start_left", [e["id"] for e in full[len(shown):]])
    return {"context": text}


def _scopes(entries, room):
    """': apps/web/**; task commit; and 3 more.' for the scoped entries, as far as the room allows."""
    names = []
    for entry in entries:
        for path in entry.get("paths") or []:
            name = _one_line(path, 80)
            if name and name not in names:
                names.append(name)
        for task in entry.get("task") or []:
            name = "task " + _one_line(task, 40)
            if name not in names:
                names.append(name)
    out, used = [], 2
    for name in names:
        cost = u16len(name) + 2
        if used + cost > room - 20:
            break
        out.append(name)
        used += cost
    if not out:
        return "."
    more = len(names) - len(out)
    return ": " + "; ".join(out) + ("; and %d more." % more if more else ".")


def _project_wide(entry):
    """What a start text lists in full: an entry for the whole project, or a lesson."""
    return not is_scoped(entry) or entry.get("kind") == "lesson"


def on_subagent_start(ctx):
    """The project's rules for a subagent that starts: blocking ones first, in at most SUB_ROOM units."""
    try:
        return _subagent_start(ctx)
    except Exception as err:
        _pass_timeout(err)
        _log(ctx, "deliver.on_subagent_start %s" % type(err).__name__)
        return None


def _subagent_start(ctx):
    if not ctx.agent_id:
        return None
    # Every blocking rule, so the subagent knows what is denied before it tries, then what the
    # main session gets in full at its start: whole-project entries and lessons.
    wanted = [e for e in _ordered(ctx.root, _active(ctx.root)) if e.get("state") == "blocking" or _project_wide(e)]
    if not wanted:
        return None
    room = min(SUB_ROOM, ctx.context_left())
    lines = ["## Entries", "Kept for this project in earlier sessions. Apply the ones that fit your task."]
    shown = _fit(lines, wanted, room - 90, _sub_line)
    if not shown:
        return None
    left = len(wanted) - len(shown)
    if left:
        lines.append("(%d more not shown. Each is shown when your work gets to it.)" % left)
    text = "\n".join(lines)
    if u16len(text) > room:
        return None
    for entry in shown:
        ctx.st.add("delivered_sub", _token_for(ctx, entry))
    for entry in wanted[len(shown):]:
        ctx.st.add("sub_left", _token_for(ctx, entry))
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
                said = words_of(re.sub(r"\S+://\S+", " ", prompt[:MAX_TEXT]))  # a link is not a word of the message
                # A message that names a path, inside the project or outside it, has said where the
                # work is: its other words do not move a folder rule there.
                elsewhere = bool(_OUTSIDE.search(prompt[:MAX_TEXT]))
                idle = idle_words(re.sub(r"\S+://\S+", " ", prompt[:MAX_TEXT]))
                block = _later_block(ctx, prompt_paths(ctx, prompt, idle), said, room, fill=True, by_words=not elsewhere,
                                     idle=idle)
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
            note_own(ctx, command)
            return None
    else:
        return None
    text = _later_block(ctx, paths, words, ctx.context_left())
    return {"context": text} if text else None
