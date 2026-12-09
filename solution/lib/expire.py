"""When a rule stops applying (job 2), and which instructions went stale.

Code decides facts only:

    branch:<name>   ended when git shows the branch was merged into HEAD
    tag:<glob>      ended when a matching tag exists
    date:<day>      ended when today is after that day
    gone:<path>     ended when the path no longer exists
    said:<text>     never ended here. Only the person ends it

A rule that must not end yet matters as much as one that must. Every check
needs positive evidence, and any doubt (git too slow, a branch that cannot be
found, a path nobody ever saw) leaves the rule as it is.

The checks run only when git, the date or the store changed since the last
look, so a message from the person costs two git calls most of the time.

Nothing here rewrites an entry's text or a file. A stale instruction is
reported as information, with the exact command that would fix it, for when
the person asks.
"""
import fnmatch
import glob
import json
import os
import re
import shlex
import subprocess
import time

import facts
import state
import store

PROMPT_BUDGET = 1.2   # seconds this module may use at a message
START_BUDGET = 2.0    # and at session start
MAX_STALE = 3         # stale items told in one go
MAX_LOOKUPS = 8       # git history lookups for stale lines, per run
MAX_FILES = 12        # instruction files read per run
MAX_BYTES = 200000    # per file read
MAX_CHANGED = 300     # files a branch may change and still get the content check

_deadline = None      # set while a handler runs. None: no limit (a direct call)


# --- git, inside the time budget ---------------------------------------------------------

def _left():
    if _deadline is None:
        return facts.GIT_TIMEOUT
    return _deadline - time.time()


def _git(root, *args):
    left = _left()
    if left <= 0.05:
        return None
    return facts.git(root, *args, timeout=min(facts.GIT_TIMEOUT, left))


def _short(sha):
    return str(sha or "")[:7]


def _is_ancestor(root, a, b):
    return _git(root, "merge-base", "--is-ancestor", a, b) is not None


def _patch_ids(root, *args):
    """{patch id: commit} for the diff text that `git <args>` prints. Empty on any failure."""
    left = _left()
    if left <= 0.1:
        return {}
    try:
        diff = subprocess.run(["git", "-C", str(root)] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=min(facts.GIT_TIMEOUT, left), check=False)
        if diff.returncode != 0 or not diff.stdout:
            return {}
        left = _left()
        if left <= 0.05:
            return {}
        ids = subprocess.run(["git", "-C", str(root), "patch-id", "--stable"], input=diff.stdout,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=min(facts.GIT_TIMEOUT, left), check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    out = {}
    for line in ids.stdout.decode("ascii", "replace").splitlines():
        parts = line.split()
        if len(parts) == 2:
            out.setdefault(parts[0], parts[1])
    return out


# --- branch ------------------------------------------------------------------------------

def _branch_tips(root, name):
    """Commit ids the branch points to, here and on every remote. Empty when it cannot be found."""
    wanted = {"refs/heads/" + name, "refs/remotes/" + name}
    for remote in (_git(root, "remote") or "").split():
        wanted.add("refs/remotes/%s/%s" % (remote, name))
    out = _git(root, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/remotes")
    tips = []
    for line in (out or "").splitlines():
        sha, _, ref = line.partition(" ")
        if ref in wanted and sha and sha not in tips:
            tips.append(sha)
    if len(tips) > 1:  # a stale local copy does not count: keep the tips no other tip contains
        tips = [t for t in tips if not any(o != t and _is_ancestor(root, t, o) for o in tips)]
    return tips


def _tip_merged(root, name, tip, head, current, memory):
    """Evidence that the commit `tip` of branch `name` was merged into HEAD, or None."""
    ahead = memory.setdefault("ahead", {})
    key = state.h("%s\n%s" % (name, current))
    named = bool(current) and current != "HEAD"
    if tip == head or _is_ancestor(root, tip, head):
        # Reachable is not enough: a branch that was only created points into HEAD too.
        if tip != head:
            out = _git(root, "rev-list", "--ancestry-path", "--merges", "--parents", tip + "..HEAD")
            merges = [l.split() for l in (out or "").splitlines()]
            merges = [m for m in merges if tip in m[2:]]
            if merges:
                return "branch %s was merged, merge commit %s" % (name, _short(merges[-1][0]))
        if named and key in ahead:
            # Seen with work that this branch did not have, and now all of it is here.
            return "branch %s was merged (fast-forward), %s now holds its last commit %s" % (name, current, _short(tip))
        return None
    if named:
        ahead[key] = 1
    base = (_git(root, "merge-base", "HEAD", tip) or "").strip()
    if not base:
        return None
    # A rebase merge: each commit of the branch has a twin in HEAD with the same change.
    marks = [l for l in (_git(root, "cherry", "HEAD", tip) or "").splitlines() if l.strip()]
    if marks and all(l.startswith("-") for l in marks):
        return "branch %s was merged (rebase): each of its %d commits is in HEAD" % (name, len(marks))
    names = _git(root, "diff", "--name-only", "-z", base, tip)
    files = [f for f in (names or "").split("\0") if f]
    if not files or len(files) > MAX_CHANGED:
        return None
    # A squash merge: one commit in HEAD carries the same change as the whole branch.
    whole = _patch_ids(root, "diff", base, tip)
    if len(whole) == 1:
        landed = _patch_ids(root, "log", "-p", "-n", "200", "--no-merges", "--format=commit %H",
                            base + "..HEAD", "--", *files)
        commit = landed.get(list(whole)[0])
        if commit:
            return "branch %s was merged (squash), commit %s holds its changes" % (name, _short(commit))
    # The same, when the squash commit was adjusted by hand: every file the branch changed is identical in HEAD.
    if _git(root, "diff", "--quiet", tip, "HEAD", "--", *files) is not None:
        return "branch %s was merged: every file it changed has the same content in HEAD %s" % (name, _short(head))
    return None


def _merged_by_message(root, name):
    """For a branch that is gone and was never seen: a merge commit in HEAD that git or a host wrote for it."""
    n = re.escape(name)
    rx = re.compile(r"^Merge (?:remote-tracking )?branch '(?:[^'/\s]+/)?%s'(?: of \S+)?(?: into \S+)?$|"
                    r"^Merge pull request #\d+ from [^/\s]+/%s$" % (n, n))
    out = _git(root, "log", "--merges", "-n", "500", "--format=%h %s", "HEAD")
    for line in (out or "").splitlines():
        sha, _, subject = line.partition(" ")
        if rx.match(subject.strip()):
            return "branch %s was merged, merge commit %s (the branch was deleted after)" % (name, sha)
    return None


def remember_branch(root, name):
    """Note the branch's tip now, so a merge is still seen after the branch is deleted. Called by `once add`."""
    try:
        proj = state.project(root)
        memory = proj.get("expire_mem")
        memory = memory if isinstance(memory, dict) else {}
        _branch_ended(root, name, memory)
        proj.set("expire_mem", memory)
        proj.save()
    except Exception:
        pass  # a convenience: the check works without it, with less evidence


def _branch_ended(root, name, memory):
    head = facts.head(root)
    if not head or not name:
        return None
    current = facts.branch(root)
    if current == name:
        return None  # standing on the branch itself says nothing about a merge
    tips = _branch_tips(root, name)
    known = memory.setdefault("tips", {})
    key = state.h(name)
    if tips:
        known[key] = tips
    else:
        # The branch was deleted. Only a tip this project saw earlier can still prove a merge.
        tips = [t for t in known.get(key, []) if _git(root, "cat-file", "-e", t + "^{commit}") is not None]
        if not tips:
            return _merged_by_message(root, name)
    evidence = None
    for tip in tips:
        evidence = _tip_merged(root, name, tip, head, current, memory)
        if not evidence:
            return None
    return evidence


# --- tag ---------------------------------------------------------------------------------

_VERSION = re.compile(r"^(\D*?)(\d+(?:\.\d+)*)$")
_PRE = re.compile(r"\d[-._]?[A-Za-z]")  # 2.4.0-rc1, 2.4.0rc1, 2.4.0.beta


def _same_version(pattern, tag):
    """v2.4 and v2.4.0 name the same version. v2.4.1 does not."""
    a, b = _VERSION.match(pattern), _VERSION.match(tag)
    if not a or not b or a.group(1) != b.group(1):
        return False
    x, y = a.group(2).split("."), b.group(2).split(".")
    while len(x) < len(y):
        x.append("0")
    while len(y) < len(x):
        y.append("0")
    return [int(n) for n in x] == [int(n) for n in y]


def tag_matches(pattern, tag):
    """Does this tag satisfy the stored pattern?

    The pattern is matched as it is written, as a glob on the whole name. A
    pattern that names a version is not satisfied by a pre-release of it
    (v2.4.0-rc1 for v2.4.0, or for v2.4*) unless the pattern itself asks for one.
    """
    if not pattern or not tag:
        return False
    if any(ch in pattern for ch in "*?["):
        if not fnmatch.fnmatchcase(tag, pattern):
            return False
        if re.search(r"\d", pattern) and _PRE.search(tag) and not _PRE.search(pattern):
            return False
        return True
    return tag == pattern or _same_version(pattern, tag)


def _tag_ended(root, pattern):
    for tag in facts.tags(root):
        if tag_matches(pattern, tag):
            return "tag %s exists" % tag
    return None


# --- date, gone --------------------------------------------------------------------------

def _date_ended(day):
    today = facts.today()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or "") and today > day:
        return "the date %s passed (today is %s)" % (day, today)
    return None


def _gone_ended(root, path, memory):
    rel = facts.relpath(root, path)
    if not rel or rel == ".":
        return None
    seen = memory.setdefault("seen", {})
    key = state.h(rel)
    full = os.path.join(root, rel)
    if any(ch in rel for ch in "*?["):
        exists = bool(glob.glob(full))
    else:
        exists = os.path.lexists(full)
    if exists:
        seen[key] = 1
        return None
    # A path nobody ever saw may be a typo. It ends the rule only when it did exist.
    commit = (_git(root, "log", "-1", "--format=%h", "--", rel) or "").strip()
    if commit:
        return "%s no longer exists (last changed in commit %s)" % (rel, commit)
    if key in seen:
        return "%s no longer exists" % rel
    return None


# --- the decision ------------------------------------------------------------------------

def _until(entry):
    text = str(entry.get("until") or "").strip()
    kind, sep, value = text.partition(":")
    return (kind.strip().lower(), value.strip()) if sep else ("", "")


def evaluate_ends(root, entries, memory=None, only=None):
    """[(entry, evidence)] for each active entry whose end condition is met.

    memory is a dict that lives between calls (kept in the project state). It
    holds what was seen earlier: a branch tip, a branch with unmerged work, a
    path that existed. Without it the checks still work, with less evidence.
    """
    memory = memory if isinstance(memory, dict) else {}
    out = []
    for entry in entries or []:
        try:
            if not store.is_active(entry):
                continue
            kind, value = _until(entry)
            if not value or (only and kind not in only):
                continue
            evidence = None
            if kind == "branch":
                evidence = _branch_ended(root, value, memory)
            elif kind == "tag":
                evidence = _tag_ended(root, value)
            elif kind == "date":
                evidence = _date_ended(value)
            elif kind == "gone":
                evidence = _gone_ended(root, value, memory)
            if evidence:
                out.append((entry, evidence))
        except Exception:
            continue  # any doubt: the rule stays
    return out


# --- stale instructions ------------------------------------------------------------------

def moved(root, old):
    """(new path or None, commit or None) for a path that no longer exists.

    The commit is the last one that touched the path. No commit means git never
    knew the path: there is no evidence that it ever existed.
    """
    commit = (_git(root, "log", "-1", "--format=%H", "--", old) or "").strip()
    if not commit:
        return None, None
    out = _git(root, "diff-tree", "-r", "-M", "-m", "--no-commit-id", "--name-status", "--diff-filter=R", commit)
    votes = {}
    for line in (out or "").splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        was, now = parts[1], parts[2]
        if was == old:
            new = now
        elif was.startswith(old + "/") and now.endswith(was[len(old):]):
            new = now[: len(now) - len(was[len(old):])]
        else:
            continue
        if new:
            votes[new] = votes.get(new, 0) + 1
    for new in sorted(votes, key=lambda n: -votes[n]):
        if os.path.lexists(os.path.join(root, new)):
            return new, commit
    return None, commit


def _literal(pattern):
    """The part of a glob before its first wildcard, as a path."""
    parts = []
    for part in str(pattern).strip().strip("/").split("/"):
        if any(ch in part for ch in "*?["):
            break
        parts.append(part)
    return "/".join(p for p in parts if p and p != ".")


def _q(text):
    return shlex.quote(str(text))


def _stale_entries(root, entries):
    """Active entries whose paths point at something that is gone or was renamed."""
    items = []
    for entry in [e for e in entries if store.is_active(e) and e.get("paths")][:40]:
        if _left() <= 0.2:
            break
        paths = list(entry.get("paths") or [])
        swaps, gone, commit = {}, [], None
        for pattern in paths:
            old = _literal(pattern)
            if not old or os.path.lexists(os.path.join(root, old)):
                swaps = None  # this path still points at something: the entry is not stale
                break
            new, commit = moved(root, old)
            if not commit:
                swaps = None  # git never knew it. No evidence, no report
                break
            if new:
                swaps[old] = new
            else:
                gone.append(old)
        if swaps is None or not (swaps or gone):
            continue
        if swaps and not gone:
            new_paths = []
            for pattern in paths:
                old = _literal(pattern)
                new_paths.append(swaps[old] + pattern.strip().strip("/")[len(old):])
            cmd = "once add %s --why %s --who %s --kind %s --paths %s" % (
                _q(entry["what"]), _q(entry.get("why") or "not stated"), _q(entry.get("who") or ""),
                _q(entry.get("kind") or "rule"), _q(",".join(new_paths)))
            if entry.get("task"):
                cmd += " --task %s" % _q(",".join(entry["task"]))
            if entry.get("until"):
                cmd += " --until %s" % _q(entry["until"])
            cmd += " --replaces %s" % _q(entry["id"])
            pairs = ", ".join("%s was renamed to %s" % (o, n) for o, n in sorted(swaps.items()))
            text = "Entry %s: %s (commit %s). So that the rule follows the folder: %s" % (
                entry["id"], pairs, _short(commit), cmd)
            brief = "entry %s points at a renamed folder (%s)" % (entry["id"], pairs)
        else:
            names = ", ".join(gone)
            text = "Entry %s: %s no longer exists (last changed in commit %s). To retire the entry: once end %s --why %s" % (
                entry["id"], names, _short(commit), _q(entry["id"]), _q("%s no longer exists" % names))
            brief = "entry %s points at %s, which no longer exists" % (entry["id"], names)
        items.append({"key": state.h("entry\n%s\n%s" % (entry["id"], text)), "text": text, "brief": brief})
    return items


_FENCE = re.compile(r"^\s*(```|~~~)")
_SPAN = re.compile(r"`([^`\n]+)`")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://\S+")
_PATH = re.compile(r"(?<![\w/.@~$<{-])((?:\./)?[\w.@-]+(?:/[\w.@-]+)+)")
_NAME = re.compile(r"^[\w@][\w:.@/-]*$")
_MAKE_TARGET = re.compile(r"^([A-Za-z0-9_./%$(-][^:=#\t]*?)\s*::?(?!=)")
# The package managers' own commands. Anything else after `pnpm` or `yarn` is a script or a binary.
_BUILTIN = set("""add audit bin cache ci config create dedupe deploy dlx doctor env exec fetch global help import
info init install i link list ls licenses login logout node outdated pack patch prune publish rebuild recursive
remove rm root run self-update server set setup start stop store test t unlink uninstall up update upgrade version
versions why workspace workspaces x""".split())


def _read(path, limit=MAX_BYTES):
    try:
        if os.path.getsize(path) > limit:
            return None
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeError):
        return None


def _dir_chain(root, rel_dir):
    """The folder of an instruction file and its parents, up to the project root."""
    out, parts = [], [p for p in rel_dir.split("/") if p and p != "."]
    while True:
        out.append("/".join(parts))
        if not parts:
            return out
        parts = parts[:-1]


class _Project(object):
    """Facts about scripts and make targets, read once per run and only when a line needs them."""

    def __init__(self, root):
        self.root = root
        self._scripts = None
        self._make = {}

    def scripts(self):
        """Every script name of every package.json in the project, or None when that cannot be known."""
        if self._scripts is None:
            self._scripts = False
            out = _git(self.root, "ls-files", "-z", "--", "package.json", "*/package.json")
            files = [f for f in (out or "").split("\0") if f]
            if os.path.exists(os.path.join(self.root, "package.json")) and "package.json" not in files:
                files.append("package.json")
            if files and len(files) <= 60:
                names, ok = set(), True
                for rel in files:
                    text = _read(os.path.join(self.root, rel), 1000000)
                    try:
                        data = json.loads(text) if text is not None else None
                    except ValueError:
                        data = None
                    if not isinstance(data, dict):
                        ok = False  # one file that cannot be read: nothing can be said
                        break
                    scripts = data.get("scripts")
                    if isinstance(scripts, dict):
                        names.update(str(k) for k in scripts)
                if ok:
                    self._scripts = names
        return self._scripts if self._scripts is not False else None

    def has_bins(self):
        return os.path.isdir(os.path.join(self.root, "node_modules", ".bin"))

    def is_bin(self, name):
        return os.path.lexists(os.path.join(self.root, "node_modules", ".bin", name))

    def make_targets(self, rel_dir):
        """Targets of the Makefiles next to the instruction file and above it, or None when unknown."""
        if rel_dir not in self._make:
            targets, found = set(), False
            for folder in _dir_chain(self.root, rel_dir):
                for name in ("GNUmakefile", "makefile", "Makefile"):
                    path = os.path.join(self.root, folder, name)
                    if not os.path.isfile(path):
                        continue
                    text = _read(path)
                    if text is None:
                        targets = None
                        break
                    found = True
                    for line in text.splitlines():
                        code = line.split("#")[0]
                        m = _MAKE_TARGET.match(code)
                        if re.match(r"^\s*-?s?include\b", code) or (m and ("%" in m.group(1) or "$" in m.group(1))):
                            targets = None  # targets come from somewhere code cannot follow
                            break
                        if m:
                            targets.update(m.group(1).split())
                    if targets is None:
                        break
                if targets is None:
                    break
            self._make[rel_dir] = targets if (found and targets is not None) else None
        return self._make[rel_dir]


def _code_of(line, in_fence):
    """The parts of a line that are code: all of it inside a fence, else its `spans`."""
    return [line] if in_fence else _SPAN.findall(line)


def _stale_scripts(code, project, rel_dir):
    """[(what the line runs, the fact)] for package scripts and make targets that are not there."""
    out = []
    tokens = code.split()
    for i, tool in enumerate(tokens):
        if tool not in ("npm", "pnpm", "yarn", "make") or i + 1 >= len(tokens):
            continue
        rest = tokens[i + 1:]
        ran = rest[0] in ("run", "run-script") and tool != "make"
        if ran:
            rest = rest[1:]
        if not rest:
            continue
        name = rest[0].rstrip(".,;)")
        if not _NAME.match(name) or "=" in name:
            continue
        if tool == "make":
            targets = project.make_targets(rel_dir)
            if targets is not None and name not in targets:
                out.append(("make %s" % name, "the Makefile has no target %s" % name))
            continue
        if tool == "npm" and not ran:
            continue  # an npm command of its own, not a script
        scripts = project.scripts()
        if scripts is None or name in scripts:
            continue
        if not (ran and tool in ("npm", "pnpm")):
            # `pnpm x` and `yarn x` also run the manager's own commands and installed binaries.
            if name in _BUILTIN or "/" in name:
                continue
            if ":" not in name and not (project.has_bins() and not project.is_bin(name)):
                continue
        shown = "%s %s%s" % (tool, "run " if ran else "", name)
        out.append((shown, "no package.json in this project has a script %s" % name))
    return out


def stale_lines(root, rel, text, project=None, lookups=None):
    """Lines of one instruction file that name something the project no longer has.

    Returns dicts: file, n (line number), line, fact, fix (the exact command).
    Read-only. A line inside a protected block is skipped: it cannot be changed.
    """
    import docs  # here, because docs imports this module

    project = project or _Project(root)
    lookups = lookups if lookups is not None else [MAX_LOOKUPS]
    rel_dir = os.path.dirname(rel)
    lines = docs.split_lines(text)
    protected = docs.protected_lines(lines)
    out, in_fence = [], False
    for i, raw in enumerate(lines):
        line = raw.rstrip("\r\n")
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if i in protected or not line.strip() or _left() <= 0.2:
            continue
        shown = docs.norm(line)
        old_arg = "once doc %%s --file %s" % _q(rel)
        for code in _code_of(line, in_fence):
            for ran, fact in _stale_scripts(code, project, rel_dir):
                out.append({
                    "file": rel, "n": i + 1, "line": shown, "fact": "it runs `%s`, and %s" % (ran, fact),
                    "fix": (old_arg % "replace") + " --old %s --new \"<the line with the command that works>\"" % _q(shown),
                })
        for token in _PATH.findall(_URL.sub(" ", line)):
            token = token.rstrip(".")
            parts = [p for p in token.split("/") if p and p != "."]
            if len(parts) < 2 or ".." in parts:
                continue
            options = [(folder, "/".join(([folder] if folder else []) + parts))
                       for folder in ([rel_dir, ""] if rel_dir else [""])]
            if any(os.path.lexists(os.path.join(root, p)) for _, p in options):
                continue
            rooted = [o for o in options if os.path.isdir(os.path.join(root, o[0], parts[0]))]
            if rooted:
                options = rooted[:1]
            elif "." not in parts[-1].strip("."):
                continue  # no folder to start from and no file name: prose, such as and/or
            path = base = new = commit = None
            for base, path in options:
                if lookups[0] <= 0:
                    break
                lookups[0] -= 1
                if _git(root, "check-ignore", "-q", "--", path) is not None:
                    continue  # a build output that is not there right now
                new, commit = moved(root, path)
                if commit:
                    break
            if not commit:
                continue  # never tracked: no evidence that it existed
            if new and base and not new.startswith(base + "/"):
                new = None  # moved out of the folder the line is written from: only say it is gone
            if new:
                written = new[len(base) + 1:] if base else new
                new_line = line.strip().replace("/".join(parts), written)
                out.append({
                    "file": rel, "n": i + 1, "line": shown,
                    "fact": "%s was renamed to %s (commit %s)" % (path, new, _short(commit)),
                    "fix": (old_arg % "replace") + " --old %s --new %s" % (_q(shown), _q(docs.norm(new_line))),
                })
            else:
                out.append({
                    "file": rel, "n": i + 1, "line": shown,
                    "fact": "%s no longer exists (last changed in commit %s)" % (path, _short(commit)),
                    "fix": (old_arg % "remove") + " --line %s" % _q(shown),
                })
    return out


def _stale_docs(root):
    import docs
    import secretscan

    items, project, lookups = [], _Project(root), [MAX_LOOKUPS]
    for rel in docs.instruction_files(root)[:MAX_FILES]:
        if _left() <= 0.2:
            break
        text = _read(os.path.join(root, rel))
        if text is None:
            continue
        for found in stale_lines(root, rel, text, project, lookups):
            body = "%s line %d: %s. If the person says the line is outdated: %s" % (
                found["file"], found["n"], found["fact"], found["fix"])
            clean, findings = secretscan.redact(body, root)
            if any(f["kind"] == "secret" for f in findings):
                continue
            items.append({
                "key": state.h("doc\n%s\n%s\n%s" % (rel, found["line"], found["fact"])),
                "text": clean,
                "brief": "%s line %d: %s" % (found["file"], found["n"], found["fact"]),
            })
    return items


# --- the handlers ------------------------------------------------------------------------

def _store_stamp(root):
    try:
        return os.stat(store.entries_dir(root)).st_mtime_ns
    except OSError:
        return 0


def _cut(text, limit=110):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _u16(text):
    return len(str(text).encode("utf-16-le")) // 2


def _run(ctx, budget):
    global _deadline
    root, proj = ctx.root, ctx.proj
    _deadline = time.time() + budget
    try:
        fingerprint = facts.git_fingerprint(root)
        key = "%s|%s|%s" % (fingerprint, facts.today(), _store_stamp(root))
        same = proj.get("expire_key") == key
        if same and not proj.get("expire_watch"):
            return None
        git_changed = proj.get("expire_git") != fingerprint
        entries, _ = store.load_all(root)
        memory = proj.get("expire_mem")
        if not isinstance(memory, dict) or sum(len(v) for v in memory.values() if isinstance(v, dict)) > 600:
            memory = {}
        proj.set("expire_mem", memory)
        # Nothing but the working tree changed: only a path that went away can end a rule now.
        ended = evaluate_ends(root, entries, memory, only=("gone",) if same else None)

        lines, briefs = [], []
        for entry, evidence in ended:
            try:
                store.end(root, entry, evidence)
            except Exception:
                continue
            lines.append('- %s "%s" ended: %s.' % (entry["id"], _cut(entry.get("what")), evidence))
            briefs.append('"%s" ended: %s' % (_cut(entry.get("what"), 60), evidence))

        stale = []
        told = proj.get("expire_told")
        told = told if isinstance(told, list) else []
        if git_changed:
            for item in _stale_entries(root, entries) + _stale_docs(root):
                if item["key"] not in told and len(stale) < MAX_STALE:
                    stale.append(item)

        parts, notices = [], []
        room = ctx.context_left() - 40
        if lines:
            head = "once: these entries ended on a fact that code checked. They no longer apply, so do not follow them and do not ask about them:"
            kept = []
            for line in lines:
                if _u16("\n".join([head] + kept + [line])) > room:
                    break
                kept.append(line)
            if kept:
                parts.append("\n".join([head] + kept))
                room -= _u16(parts[-1]) + 2
            notices.append(briefs[0] if len(briefs) == 1 else "%d entries ended: %s" % (len(briefs), "; ".join(briefs)))
        if stale:
            head = ("once: for information only. Git shows that these instructions may be outdated. Do not change anything "
                    "now. Tell the person if it touches the work, and run the command only when the person says the line or entry is outdated:")
            kept, shown = [], []
            for item in stale:
                line = "- " + item["text"]
                if _u16("\n".join([head] + kept + [line])) > room:
                    break
                kept.append(line)
                shown.append(item)
            if kept:
                parts.append("\n".join([head] + kept))
                proj.set("expire_told", (told + [item["key"] for item in shown])[-300:])
                notices.append("may be outdated: " + "; ".join(_cut(item["brief"], 120) for item in shown))

        proj.set("expire_watch", any(_until(e)[0] == "gone" for e in entries if store.is_active(e)))
        proj.set("expire_key", key)
        proj.set("expire_git", fingerprint)
        proj.save()
        if not parts and not notices:
            return None
        result = {}
        if parts:
            result["context"] = "\n\n".join(parts)
        if notices:
            result["notice"] = " | ".join(notices)
        return result
    except Exception as err:
        state.log(root, "expire %s" % type(err).__name__)
        return None  # any error: say nothing, change nothing more
    finally:
        _deadline = None


def on_session_start(ctx):
    return _run(ctx, START_BUDGET)


def on_prompt(ctx):
    return _run(ctx, PROMPT_BUDGET)
