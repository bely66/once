"""Project facts. Code decides facts and nothing else.

Every function here answers a question that git or the clock can settle:
where the project root is, which files are tracked, what day it is, who the
person is, which branches are merged, which tags exist.

No function raises. A git call that fails or takes too long gives an empty
answer, so the plugin never stops the person's work.
"""
import datetime
import hashlib
import os
import subprocess

GIT_TIMEOUT = 2.0  # seconds, per git call


def git(root, *args, timeout=GIT_TIMEOUT):
    """Run one git command in root. Returns stdout as text, or None on any failure."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root)] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.decode("utf-8", "replace")


def project_root(cwd=None):
    """The folder the store lives in: the git root, or the start folder when there is no git.

    CLAUDE_PROJECT_DIR wins when it is set, because a hook or a command may run
    from a subfolder.
    """
    start = os.environ.get("CLAUDE_PROJECT_DIR") or cwd or os.getcwd()
    start = os.path.realpath(start)
    top = git(start, "rev-parse", "--show-toplevel")
    if top and top.strip():
        return os.path.realpath(top.strip())
    return start


def is_git(root):
    return git(root, "rev-parse", "--git-dir") is not None


def today():
    """Today's date as YYYY-MM-DD.

    ONCE_NOW=YYYY-MM-DD overrides the clock. It exists for date tests only.
    """
    fake = os.environ.get("ONCE_NOW", "").strip()
    if fake:
        try:
            return datetime.date.fromisoformat(fake[:10]).isoformat()
        except ValueError:
            pass
    return datetime.date.today().isoformat()


def person(root):
    """The name of the person at the keyboard, from git. Never an email address."""
    name = git(root, "config", "user.name")
    if name and name.strip():
        return name.strip()
    return "the person"


def branch(root):
    name = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    return name.strip() if name else ""


def head(root):
    sha = git(root, "rev-parse", "HEAD")
    return sha.strip() if sha else ""


def tracked_files(root):
    """Tracked paths, relative to root. Empty when not a git project."""
    out = git(root, "ls-files", "-z", timeout=5.0)
    if not out:
        return []
    return [p for p in out.split("\0") if p]


def tags(root):
    out = git(root, "tag", "--list")
    return [t.strip() for t in out.splitlines() if t.strip()] if out else []


def merged_branches(root, into="HEAD"):
    """Local and remote branches whose tip is reachable from `into`.

    A squash merge leaves no such branch: the caller must check the content too.
    """
    names = []
    for extra in ([], ["-r"]):
        out = git(root, "branch", *extra, "--merged", into, "--format=%(refname:short)")
        if out:
            names += [n.strip() for n in out.splitlines() if n.strip()]
    return names


def branches(root):
    """Every local and remote branch name."""
    out = git(root, "branch", "-a", "--format=%(refname:short)")
    return [n.strip() for n in out.splitlines() if n.strip()] if out else []


def git_fingerprint(root):
    """One short value that changes when a commit, branch or tag changes.

    End conditions are checked only when this differs from the last one seen.
    """
    refs = git(root, "for-each-ref", "--format=%(objectname) %(refname)") or ""
    text = head(root) + "\n" + refs
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def path_exists(root, rel):
    return os.path.exists(os.path.join(root, rel))


def relpath(root, path, cwd=None):
    """Turn a path into one relative to the project root, with forward slashes.

    A full path inside the project is converted, not refused. A path that
    leaves the project gives None. Glob characters are kept as they are.
    """
    if path is None:
        return None
    p = str(path).strip()
    if not p:
        return None
    p = os.path.expanduser(p) if p.startswith("~") else p
    if not os.path.isabs(p):
        base = cwd or root
        p = os.path.join(base, p)
    p = os.path.normpath(p)
    real_root = os.path.realpath(root)
    # Resolve symlinks only on the part that exists, so a glob tail survives.
    head_part, tail = p, []
    while head_part and not os.path.exists(head_part):
        head_part, last = os.path.split(head_part)
        if not last:
            break
        tail.insert(0, last)
    resolved = os.path.join(os.path.realpath(head_part), *tail) if head_part else p
    for candidate in (resolved, p):
        try:
            rel = os.path.relpath(candidate, real_root)
        except ValueError:
            continue
        if rel == ".":
            return "."
        if not rel.startswith(".." + os.sep) and rel != "..":
            return rel.replace(os.sep, "/")
    return None
