"""Read a Bash command line as facts: which simple commands it runs, where, and what they write.

Pure text work. No file is read, nothing is run, nothing raises.

    parse(command)        -> [Simple]   every simple command, in order
    norm(words)           -> Norm       program, positional words, flags
    pattern(text)         -> Norm       a block pattern, read the same way
    match(pattern, norm)  -> bool
    writes(simple)        -> [(kind, path, sources)]   the write routes of one command
    path_match(glob, path)-> bool       on path parts

What parse() goes through: `&&`, `||`, `;`, `|`, `&`, newlines, subshells,
`$( )`, backticks, `sh -c '...'`, `bash -c "..."`, `eval`, leading
assignments (`FOO=1 cmd`), `cd x && ...` (the folder is followed), git's
global options (`git -C dir -c a=b push`), and the wrappers `sudo`, `env`,
`command`, `exec`, `nohup`, `time`, `nice`, `timeout`, `xargs` and a few more.
Text inside quotes is data: `echo 'git push --force'` is one `echo` command.
A here-document body is data too.

What a pattern means
--------------------
A pattern is a command line, such as `git push --force`. It matches a simple
command when:

- the program is the same (`/usr/bin/git` is `git`);
- the pattern's first plain word (the subcommand) is the command's first plain
  word, and the pattern's other plain words appear after it in the same order
  (other words may sit in between);
- every flag in the pattern is in the command.

The matcher is exact. `-f` and `--force` are two patterns, and so is
`git push origin +main`: every spelling is given as a pattern of its own.
Two things are not spellings and are read the same: the order of flags, and
single letters joined in one cluster (`-rf`, `-fr`, `-r -f`).
A `*` alone stands for one or more words. A `*` or `?` inside a word is a
glob on that word (`+*`).

Two exceptions to "exact", both from the tools' own documentation:
- a subcommand's built-in aliases are the same word (`npm pub` is `npm publish`,
  `npm i` is `npm install`), both ways; see _ALIAS_GROUPS;
- a dry run (`--dry-run`, `--dryrun`, and `-n` where the tool means that, such as
  `git push -n`) is not the command it rehearses, unless the pattern is a dry run too.

Known limits: a script file, `python3 -c`, `find -exec`, `xargs` input and a
path held in a variable are not followed.
"""
import fnmatch
import os
import re

MAX_COMMAND = 20000   # characters read from one command
MAX_DEPTH = 4         # sh -c inside $( ) inside ...
MAX_SIMPLE = 200      # simple commands kept from one command line


class Word(str):
    """One shell word. `dyn` is True when it holds an expansion ($VAR, $( ), a backtick)."""
    dyn = False


class Simple(object):
    """One simple command.

    words      program and arguments, without assignments, wrappers and git's global options
    cwd        the folder it runs in: "" for the starting folder, a path, or None when unknown
    redirects  [(operator, target)] for the redirects that write a file
    sep        the operator before it: "", "&&", "||", ";", "|", "&", newline
    sub        True when it comes from a substitution or a nested shell string
    """
    __slots__ = ("words", "cwd", "redirects", "sep", "sub")

    def __init__(self, words, cwd, redirects, sep, sub):
        self.words = list(words)
        self.cwd = cwd
        self.redirects = list(redirects)
        self.sep = sep
        self.sub = sub

    @property
    def prog(self):
        return os.path.basename(self.words[0]) if self.words else ""


class Norm(object):
    """The normalised form of a simple command or of a pattern."""
    __slots__ = ("prog", "pos", "flags", "atoms", "values")

    def __init__(self, prog, pos, flags, atoms, values):
        self.prog = prog      # program name, no folder
        self.pos = pos        # plain words, in order
        self.flags = flags    # flag words as written
        self.atoms = atoms    # set: every flag as written, each letter of a cluster, the name of --name=value
        self.values = values  # the value part of --name=value


# --- the lexer -----------------------------------------------------------------------------

_WRITE_REDIRECTS = (">", ">>", ">|", "&>", "&>>", ">&", "<>")
_REDIRECT_OPS = ("<<<", "<<-", "<<", "<>", "<&", "<", ">>", ">&", ">|", ">")


def _close(text, i):
    """text[i] is "(". The index of its closing ")", or len(text)."""
    depth, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            i = n if j < 0 else j + 1
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def _backtick(text, i):
    """text[i] is a backtick. The index of the closing one, or len(text)."""
    n = len(text)
    i += 1
    while i < n and text[i] != "`":
        i += 2 if text[i] == "\\" else 1
    return min(i, n)


def _lex(text):
    """Tokens in order: ("w", Word), ("op", text), ("r", redirect operator), ("s", inner command text)."""
    toks = []
    buf = []
    state = {"has": False, "dyn": False}
    heredocs = []
    n = len(text)
    i = 0

    def flush():
        if state["has"]:
            word = Word("".join(buf))
            word.dyn = state["dyn"]
            if toks and toks[-1][0] == "r" and toks[-1][1] in ("<<", "<<-"):
                heredocs.append(str(word))
            toks.append(("w", word))
        del buf[:]
        state["has"] = False
        state["dyn"] = False

    def inner(body):
        toks.append(("s", body))
        buf.append("\x01")
        state["has"] = True
        state["dyn"] = True

    while i < n:
        c = text[i]
        if c == "\\":
            if i + 1 < n and text[i + 1] == "\n":
                i += 2
                continue
            if i + 1 < n:
                buf.append(text[i + 1])
            state["has"] = True
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                j = n
            buf.append(text[i + 1:j])
            state["has"] = True
            i = j + 1
        elif c == '"':
            state["has"] = True
            i += 1
            while i < n and text[i] != '"':
                d = text[i]
                if d == "\\" and i + 1 < n:
                    if text[i + 1] in '"\\$`':
                        buf.append(text[i + 1])
                    elif text[i + 1] != "\n":
                        buf.append(d + text[i + 1])
                    i += 2
                elif d == "$" and text.startswith("$(", i) and not text.startswith("$((", i):
                    j = _close(text, i + 1)
                    inner(text[i + 2:j])
                    i = j + 1
                elif d == "`":
                    j = _backtick(text, i)
                    inner(text[i + 1:j])
                    i = j + 1
                else:
                    if d == "$":
                        state["dyn"] = True
                    buf.append(d)
                    i += 1
            i += 1
        elif c == "`":
            j = _backtick(text, i)
            inner(text[i + 1:j])
            i = j + 1
        elif c == "$":
            if text.startswith("$((", i):
                j = _close(text, i + 1)
                buf.append(text[i:j + 1])
                state["has"] = state["dyn"] = True
                i = j + 1
            elif text.startswith("$(", i):
                j = _close(text, i + 1)
                inner(text[i + 2:j])
                i = j + 1
            elif text.startswith("${", i):
                j = text.find("}", i)
                if j < 0:
                    j = n - 1
                buf.append(text[i:j + 1])
                state["has"] = state["dyn"] = True
                i = j + 1
            elif text.startswith("$'", i):
                j = i + 2
                while j < n and text[j] != "'":
                    j += 2 if text[j] == "\\" else 1
                buf.append(text[i + 2:j])
                state["has"] = True
                i = j + 1
            else:
                buf.append("$")
                state["has"] = state["dyn"] = True
                i += 1
        elif c in " \t\r":
            flush()
            i += 1
        elif c == "\n":
            flush()
            i += 1
            for delim in heredocs:   # a here-document body is data: skip it
                while i < n:
                    j = text.find("\n", i)
                    if j < 0:
                        j = n
                    line = text[i:j]
                    i = min(j + 1, n)
                    if line.strip() == delim:
                        break
            del heredocs[:]
            toks.append(("op", "\n"))
        elif c == "#" and not state["has"]:
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c in "<>":
            if text[i + 1:i + 2] == "(":   # process substitution
                j = _close(text, i + 1)
                inner(text[i + 2:j])
                i = j + 1
                continue
            if state["has"] and "".join(buf).isdigit():   # 2>file: the digit is the descriptor
                del buf[:]
                state["has"] = False
            else:
                flush()
            for op in _REDIRECT_OPS:
                if text.startswith(op, i):
                    toks.append(("r", op))
                    i += len(op)
                    break
        elif c == "&":
            flush()
            if text.startswith("&>>", i):
                toks.append(("r", "&>>"))
                i += 3
            elif text.startswith("&>", i):
                toks.append(("r", "&>"))
                i += 2
            elif text.startswith("&&", i):
                toks.append(("op", "&&"))
                i += 2
            else:
                toks.append(("op", "&"))
                i += 1
        elif c in ";|()":
            flush()
            two = text[i:i + 2]
            if two in ("||", ";;", "|&"):
                toks.append(("op", "|" if two == "|&" else two))
                i += 2
            else:
                toks.append(("op", c))
                i += 1
        else:
            buf.append(c)
            state["has"] = True
            i += 1
    flush()
    return toks


# --- from tokens to simple commands ----------------------------------------------------------

_KEYWORDS = {"{", "}", "!", "then", "do", "else", "elif", "if", "while", "until", "time", "fi", "done"}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash"}

# wrapper -> (options that take a value, plain words to skip after the options)
_WRAPPERS = {
    "sudo": ({"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "-r", "-t", "--user", "--group", "--chdir"}, 0),
    "doas": ({"-u", "-C"}, 0),
    "env": ({"-u", "-C", "--unset", "--chdir"}, 0),
    "command": (set(), 0),
    "builtin": (set(), 0),
    "exec": ({"-a"}, 0),
    "nohup": (set(), 0),
    "setsid": (set(), 0),
    "nice": ({"-n", "--adjustment"}, 0),
    "ionice": ({"-c", "-n", "-p"}, 0),
    "timeout": ({"-s", "-k", "--signal", "--kill-after"}, 1),
    "gtimeout": ({"-s", "-k", "--signal", "--kill-after"}, 1),
    "stdbuf": ({"-i", "-o", "-e"}, 0),
    "caffeinate": ({"-t", "-w"}, 0),
    "chronic": (set(), 0),
    "noglob": (set(), 0),
    "nocorrect": (set(), 0),
    "watch": ({"-n", "--interval"}, 0),
    "xargs": ({"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a", "-J", "-R", "-S"}, 0),
}
_GIT_VALUED = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--exec-path"}


def _skip_options(args, valued, plain=0):
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if a.startswith("-") and len(a) > 1:
            i += 2 if a in valued else 1
            continue
        break
    return args[i + plain:]


def _join(cwd, target):
    """The folder after `cd target` from cwd. None when it cannot be known."""
    if target is None or getattr(target, "dyn", False) or target in ("", "-"):
        return None
    target = str(target)
    if target.startswith("~"):
        target = os.path.expanduser(target)
        if target.startswith("~"):
            return None
    if os.path.isabs(target):
        return os.path.normpath(target)
    if cwd is None:
        return None
    joined = os.path.normpath(os.path.join(cwd, target))
    return "" if joined == "." else joined


def _unwrap(words, redirects, cwd, sep, depth, out, sub):
    """Add the simple command(s) these words stand for to `out`. Returns the folder for what follows."""
    words = list(words)
    for _ in range(16):
        while words and str(words[0]) in _KEYWORDS:
            words.pop(0)
        while words and _ASSIGN.match(words[0]):
            words.pop(0)
        if not words:
            break
        prog = os.path.basename(words[0])
        if prog == "command" and len(words) > 1 and words[1] in ("-v", "-V"):
            break   # a lookup, not a run
        if prog in _WRAPPERS:
            valued, plain = _WRAPPERS[prog]
            words = _skip_options(words[1:], valued, plain)
            continue
        break
    if not words:
        if redirects:   # `> file` alone empties the file
            out.append(Simple([], cwd, redirects, sep, sub))
        return cwd
    prog = os.path.basename(words[0])
    args = words[1:]

    if prog in _SHELLS:
        for k, a in enumerate(args):
            if a.startswith("-") and not a.startswith("--") and a[1:].isalpha() and "c" in a[1:]:
                if k + 1 < len(args) and depth < MAX_DEPTH:
                    if redirects:
                        out.append(Simple([], cwd, redirects, sep, sub))
                    _parse(str(args[k + 1]), cwd, depth + 1, out, True)
                    return cwd
                break
            if not a.startswith("-"):
                break
    if prog == "eval" and args and depth < MAX_DEPTH:
        if redirects:
            out.append(Simple([], cwd, redirects, sep, sub))
        _parse(" ".join(str(a) for a in args), cwd, depth + 1, out, True)
        return cwd

    here = cwd
    after = cwd
    if prog in ("cd", "pushd"):
        plain = [a for a in args if not (a.startswith("-") and len(a) > 1)]
        after = _join(cwd, plain[0] if plain else None)
    elif prog == "git":
        rest = list(args)
        while rest and rest[0].startswith("-") and len(rest[0]) > 1:
            opt = rest.pop(0)
            if opt in _GIT_VALUED and rest:
                value = rest.pop(0)
                if opt == "-C":
                    here = _join(here, value)
        words = [words[0]] + rest
    out.append(Simple(words, here, redirects, sep, sub))
    return after


def _parse(text, cwd, depth, out, sub):
    toks = _lex(text)
    stack = []
    words, redirects = [], []
    box = {"sep": "", "expect": None, "cwd": cwd}

    def finish(next_sep):
        if words or redirects:
            box["cwd"] = _unwrap(words, redirects, box["cwd"], box["sep"], depth, out, sub)
        del words[:]
        del redirects[:]
        box["sep"] = next_sep

    for kind, val in toks:
        if len(out) > MAX_SIMPLE:
            break
        if kind == "w":
            op = box["expect"]
            if op is None:
                words.append(val)
                continue
            box["expect"] = None
            if op in _WRITE_REDIRECTS and not (op == ">&" and (val.isdigit() or val == "-")):
                redirects.append((op, val))
        elif kind == "r":
            box["expect"] = val
        elif kind == "s":
            if depth < MAX_DEPTH:
                _parse(val, box["cwd"], depth + 1, out, True)
        else:
            box["expect"] = None
            if val == "(":
                finish(box["sep"])
                stack.append(box["cwd"])
            elif val == ")":
                finish(";")
                if stack:
                    box["cwd"] = stack.pop()
            else:
                finish(val)
    finish("")


def parse(command, cwd=""):
    """Every simple command in a command line, in order. Never raises: a line that cannot be read gives []."""
    out = []
    try:
        _parse(str(command or "")[:MAX_COMMAND], cwd, 0, out, False)
    except Exception:
        return []
    return out[:MAX_SIMPLE]


# --- the normalised form and the matcher ---------------------------------------------------------

def _plain(word):
    """`./dist/` and `dist` are the same word."""
    word = str(word)
    while word.startswith("./") and len(word) > 2:
        word = word[2:]
    if len(word) > 1 and word.endswith("/"):
        word = word.rstrip("/") or "/"
    return word


def _letters(flag):
    """`-rf` -> ["-r", "-f"]. Only for one dash followed by letters."""
    if flag.startswith("-") and not flag.startswith("--") and len(flag) > 2 and flag[1:].isalpha():
        return ["-" + ch for ch in flag[1:]]
    return []


def norm(words):
    """Program, plain words and flags of a simple command. None when there is no program."""
    words = [str(w) for w in (words or [])]
    if not words or not words[0]:
        return None
    prog = os.path.basename(words[0]) or words[0]
    pos, flags, atoms, values = [], [], set(), []
    only_plain = False
    for word in words[1:]:
        if only_plain:
            pos.append(_plain(word))
        elif word == "--":
            only_plain = True
        elif word.startswith("-") and len(word) > 1:
            flags.append(word)
            atoms.add(word)
            atoms.update(_letters(word))
            if word.startswith("--") and "=" in word:
                name, value = word.split("=", 1)
                atoms.add(name)
                values.append(value)
        else:
            pos.append(_plain(word))
    return Norm(prog, pos, flags, atoms, values)


def of(simple):
    return norm(simple.words)


def pattern(text):
    """A pattern as written by the model, read the same way as a command. None when it holds no command."""
    for simple in parse(text):
        n = norm(simple.words)
        if n is not None:
            return n
    return None


def whole_tool(p):
    """True for a pattern that would stop every use of a program: `*`, `bash`, `git *`."""
    if p is None:
        return True
    if set(p.prog) <= set("*?"):
        return True
    return not p.flags and all(w == "*" for w in p.pos)


def _glob(word):
    return "*" in word or "?" in word


def _same_word(pat, word):
    if _glob(pat):
        return fnmatch.fnmatchcase(word, pat)
    return pat == word


def _flag_in(flag, atoms):
    if flag in atoms:
        return True
    letters = _letters(flag)
    return bool(letters) and all(l in atoms for l in letters)


# Built-in spellings of one subcommand, taken from the tools' own alias lists. Only aliases that
# mean the same command; a wrong one would block an innocent command. git has no built-in aliases.
_ALIAS_GROUPS = {
    "npm": [
        ("publish", "pub", "publ", "publi"),
        ("install", "i", "add", "in", "ins", "inst", "insta", "instal", "isnt", "isnta", "isntal", "isntall"),
        ("uninstall", "un", "unlink", "remove", "rm", "r"),
        ("run-script", "run", "rum", "urn"),
        ("test", "t", "tst"),
        ("ci", "clean-install", "ic", "install-clean", "isntall-clean"),
    ],
    "pnpm": [
        ("install", "i"),
        ("remove", "rm", "uninstall", "un"),
        ("run", "run-script"),
        ("test", "t", "tst"),
        ("update", "up", "upgrade"),
    ],
    "bun": [
        ("install", "i"),
        ("remove", "rm"),
    ],
}
_ALIAS = {prog: {word: group[0] for group in groups for word in group} for prog, groups in _ALIAS_GROUPS.items()}

# A dry run shows what a command would do and does nothing. `--dry-run` and `--dryrun` mean that for
# every tool; a short `-n` only where the tool says so (for `git commit` it is --no-verify).
_DRY_LONG = ("--dry-run", "--dryrun")
_DRY_OFF = ("false", "0", "no", "none", "off")
_DRY_SHORT = {
    ("git", "push"): ("-n",), ("git", "clean"): ("-n",), ("git", "add"): ("-n",), ("git", "rm"): ("-n",),
    ("git", "mv"): ("-n",), ("rsync", None): ("-n",),
    ("make", None): ("-n", "--just-print", "--recon"), ("gmake", None): ("-n", "--just-print", "--recon"),
}


def spellings(prog, word):
    """Every spelling of the subcommand `word` of `prog`, itself first."""
    canon = _ALIAS.get(prog, {}).get(word)
    if canon is None:
        return [word]
    return [word] + [w for w, k in sorted(_ALIAS[prog].items()) if k == canon and w != word]


def _same_sub(prog, pat, word):
    if _same_word(pat, word):
        return True
    names = _ALIAS.get(prog, {})
    return not _glob(pat) and pat in names and names.get(word) == names[pat]


def dry_run(n):
    """True when the command is a dry run: it only shows what it would do."""
    if n is None:
        return False
    for flag in n.flags:
        name, _, value = flag.partition("=")
        if name in _DRY_LONG and value.strip().lower() not in _DRY_OFF:
            return True
    short = _DRY_SHORT.get((n.prog, n.pos[0] if n.pos else None)) or _DRY_SHORT.get((n.prog, None)) or ()
    return any(f in n.atoms for f in short)


def match(p, c):
    """Does pattern p match the simple command c (both Norm)?

    Other spellings of the subcommand match (`npm pub` is `npm publish`). A dry run of the command
    does not match, unless the pattern itself is a dry run.
    """
    if p is None or c is None:
        return False
    if not _same_word(p.prog, c.prog):
        return False
    if not all(_flag_in(f, c.atoms) for f in p.flags):
        return False
    pp, cp = p.pos, c.pos

    def walk(i, j, first):
        if i == len(pp):
            return True
        if pp[i] == "*":   # one or more words: one here, more through the gap rule
            return j < len(cp) and walk(i + 1, j + 1, False)
        if first:
            return j < len(cp) and _same_sub(c.prog, pp[i], cp[j]) and walk(i + 1, j + 1, False)
        return any(_same_word(pp[i], cp[k]) and walk(i + 1, k + 1, False) for k in range(j, len(cp)))

    if not walk(0, 0, True):
        return False
    return not dry_run(c) or dry_run(p)


def same(a, b):
    """The same command exactly: program, plain words in order, and the same set of flags."""
    if a is None or b is None:
        return False
    return a.prog == b.prog and a.pos == b.pos and set(a.flags) == set(b.flags)


# --- write routes ----------------------------------------------------------------------------------

# Programs that only read. Used for "a read is never a break" and "a read is not a fix".
READS = {
    "ls", "cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "ag", "pwd", "echo", "printf",
    "which", "type", "whereis", "wc", "file", "stat", "env", "printenv", "tree", "date", "whoami", "id", "ps",
    "df", "du", "diff", "cmp", "sort", "uniq", "cut", "awk", "jq", "yq", "true", "false", ":", "test", "[",
    "basename", "dirname", "realpath", "readlink", "uname", "hostname", "sleep", "cd", "pushd", "popd", "export",
    "set", "unset", "source", ".", "history", "man", "column", "nl", "tr", "xxd", "od", "strings", "md5", "md5sum",
    "sha256sum", "shasum", "bat", "fd", "lsof", "top", "uptime", "tac", "rev", "seq", "command", "hash",
}
GIT_READS = {
    "status", "log", "diff", "show", "blame", "grep", "ls-files", "ls-tree", "rev-parse", "describe", "shortlog",
    "reflog", "cat-file", "ls-remote", "whatchanged", "name-rev", "rev-list", "merge-base", "for-each-ref",
    "show-ref", "check-ignore", "var", "version", "help",
}
# Programs that only pass their input on: the end of a pipeline that hides an exit code.
FILTERS = {
    "tail", "head", "grep", "egrep", "fgrep", "rg", "tee", "cat", "less", "more", "sed", "awk", "cut", "sort",
    "uniq", "wc", "tr", "column", "nl", "jq", "xargs", "tac", "rev", "ts", "bat",
}


def writes(simple):
    """The files one simple command writes, as written on the command line.

    Returns [(kind, path, sources)]:
        "w"     the file is written or changed in place (never a folder)
        "tree"  git writes another version over the file, or over every file of the folder
        "co"    `git checkout a b ...` with no `--`: `a` is a ref (then `sources` are written over)
                or a file (then every word is put back as committed)
        "restore"  git puts the committed version back (HEAD or the index): how a wrong edit is undone
        "rm"    the file or folder is removed, with everything under it
        "into"  the path is a destination: the file itself, or a folder that receives `sources`
    """
    out = [("w", str(target), None) for _, target in simple.redirects if not getattr(target, "dyn", False)]
    words = [w for w in simple.words if not getattr(w, "dyn", False)]
    n = norm(words)
    if n is None:
        return out
    prog = n.prog
    pos = [p for p in n.pos if p]

    def inplace(before):
        """A one-dash cluster with `i` in it, after only the letters in `before`: -i, -i.bak, -pi, -Ei."""
        rx = re.compile(r"^-[%s]*i" % before)
        return any(rx.match(f) for f in n.flags if not f.startswith("--"))

    def letter(ch):
        return any(f.startswith("-") and not f.startswith("--") and ch in f[1:] for f in n.flags)

    if prog == "tee":
        out += [("w", p, None) for p in pos]
    elif prog in ("sed", "gsed"):
        if inplace("nEres") or any(f.startswith("--in-place") for f in n.flags):
            out += [("w", p, None) for p in pos[1:]]
    elif prog == "perl":
        if inplace("pnlaew0"):
            out += [("w", p, None) for p in pos[1:]]
    elif prog in ("mv", "gmv"):
        if len(pos) >= 2:
            out += [("rm", p, None) for p in pos[:-1]]
            out.append(("into", pos[-1], pos[:-1]))
    elif prog in ("cp", "gcp", "rsync", "install"):
        if len(pos) >= 2:
            out.append(("into", pos[-1], pos[:-1]))
    elif prog == "ln":
        if len(pos) >= 2 and letter("f"):
            out.append(("into", pos[-1], pos[:-1]))
    elif prog in ("rm", "rmdir", "unlink", "shred", "trash", "grm"):
        out += [("rm", p, None) for p in pos]
    elif prog in ("truncate", "gtruncate"):
        out += [("w", p, None) for p in pos]
    elif prog == "dd":
        out += [("w", p[3:], None) for p in pos if p.startswith("of=") and len(p) > 3]
    elif prog == "find":
        if "-delete" in n.atoms:
            out += [("rm", p, None) for p in pos]
    elif prog == "git" and pos:
        sub, rest = pos[0], pos[1:]
        raw = [str(w) for w in words]
        tail = [_plain(w) for w in raw[raw.index("--") + 1:]] if "--" in raw else None
        if sub == "checkout":
            if tail is not None:
                named = [w for w in raw[:raw.index("--")] if not w.startswith("-")][2:]
                ref = named[0] if named else None
                kind = "restore" if ref in (None, "HEAD", "@") else "tree"
                out += [(kind, p, None) for p in tail]
            elif len(rest) == 1 or (rest and rest[0] in ("HEAD", "@")):
                out += [("restore", p, None) for p in rest if p not in ("HEAD", "@")]
            elif len(rest) >= 2:
                out.append(("co", rest[0], rest[1:]))
        elif sub == "restore":
            source = None
            for k, w in enumerate(raw):
                if w in ("-s", "--source") and k + 1 < len(raw):
                    source = raw[k + 1]
                elif w.startswith("--source="):
                    source = w.split("=", 1)[1]
            index_only = ("--staged" in n.atoms or "-S" in n.atoms) and not ("--worktree" in n.atoms or "-W" in n.atoms)
            named = tail if tail is not None else [p for p in rest if source is None or p != _plain(source)]
            kind = "restore" if (index_only or source in (None, "HEAD", "@")) else "tree"
            out += [(kind, p, None) for p in named]
        elif sub == "mv":
            if len(rest) >= 2:
                out += [("rm", p, None) for p in rest[:-1]]
                out.append(("into", rest[-1], rest[:-1]))
        elif sub == "rm":
            if "--cached" not in n.atoms:
                out += [("rm", p, None) for p in rest]
    return out


def is_read(simple):
    """True when the command certainly changes nothing: a known read with no write route.

    A redirect to a device (`2>/dev/null`) writes no file, so `ls x 2>/dev/null` is still a read.
    """
    if any(not str(target).startswith("/dev/") for _, target in simple.redirects):
        return False
    n = norm(simple.words)
    if n is None:
        return True
    if any(not str(path).startswith("/dev/") for _, path, _ in writes(simple)):
        return False
    if n.prog == "git":
        return bool(n.pos) and n.pos[0] in GIT_READS
    if n.prog == "find":
        return not any(a in n.atoms for a in ("-delete", "-exec", "-execdir", "-ok"))
    return n.prog in READS


# --- paths ---------------------------------------------------------------------------------------

def parts(path):
    """Path parts of a relative path. None when it climbs out with `..`."""
    out = [p for p in str(path or "").replace("\\", "/").strip().split("/") if p and p != "."]
    if ".." in out:
        return None
    return out[:60]


def has_glob(text):
    return any(ch in str(text) for ch in "*?[")


def literal_prefix(glob):
    """The leading parts of a glob that hold no glob character, and the rest."""
    pp = parts(glob) or []
    k = 0
    while k < len(pp) and not has_glob(pp[k]):
        k += 1
    return pp[:k], pp[k:]


def path_match(glob, path):
    """True when `path` is the glob's file or folder, or under it. Both are relative to the project root.

    Whole path parts are compared, never prefixes or substrings: `apps/api/src/gen/**`
    does not match `packages/ui/src/gen/x.ts` or `apps/api/src/generic/x.ts`.
    `*` stays inside one part, `**` covers any number of parts, a bare folder covers
    what is under it, and one part with a glob (`*.sql`) matches at any depth.
    """
    pp, tp = parts(glob), parts(path)
    if not pp or tp is None:
        return False
    if len(pp) == 1 and pp[0] != "**" and has_glob(pp[0]):
        pp = ["**"] + pp
    seen = {}

    def walk(i, j):
        key = (i, j)
        if key in seen:
            return seen[key]
        if i == len(pp):
            hit = True
        elif pp[i] == "**":
            hit = any(walk(i + 1, k) for k in range(j, len(tp) + 1))
        elif j == len(tp):
            hit = False
        else:
            hit = fnmatch.fnmatchcase(tp[j], pp[i]) and walk(i + 1, j + 1)
        seen[key] = hit
        return hit

    return walk(0, 0)


# --- one key for a command, whatever is piped after it ---------------------------------------------

def masked(simples):
    """True when the exit code of the line is not the exit code of its main command (`a | tail`, `a || true`, `a; b`)."""
    top = [s for s in simples if not s.sub]
    return any(s.sep in ("|", "||", ";", "\n", "&") for s in top[1:])


def key(command):
    """The text that identifies a command: its simple commands, without the filters piped after them.

    `pnpm test`, `pnpm test 2>&1 | tail -20` and `pnpm test || true` give the same key.
    Returns "" when the line holds no command.
    """
    lines = []
    for s in parse(command):
        if s.sub or not s.words:
            continue
        prog = s.prog
        if s.sep == "|" and prog in FILTERS:
            continue
        if s.sep in ("||", ";", "\n") and prog in ("true", ":", "echo", "exit"):
            continue
        lines.append("%s|%s" % (s.cwd if s.cwd is not None else "?", " ".join([prog] + [str(w) for w in s.words[1:]])))
    return "\n".join(lines)
