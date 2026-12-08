"""A second copy of the memory, where branches and cleanups do not reach it.

    <the repo's common git folder>/once/<id>.md     the entry, as it was last written
                                       <id>.json    which working copy wrote it

The copy in .once/entries/ is the one the team shares through git. It follows
the checked-out branch, so a rule committed on one branch is gone on another,
and a new worktree starts without what is not committed. This copy is shared by
every branch and worktree of one clone. Git never commits or pushes it.

A missing entry is read from here, and never written back into the working
tree by itself: an untracked file there can make the person's next checkout or
merge fail. Only text that went through the secret scan is copied here.

Deleting a file is a decision, so an entry comes back only on evidence that
nobody deleted it here (see _missing). With no evidence it stays away, and
`once restore` brings it back on request.

Nothing here raises. With no git there is no second copy.
"""
import json
import os
import tempfile

import facts


def folder(root):
    """The mirror's folder, or None when the project is not a git project. No git call."""
    try:
        path = os.path.join(root, ".git")
        if os.path.isfile(path):   # a worktree or a submodule
            with open(path, "r", encoding="utf-8") as f:
                text = f.read().strip()
            if not text.startswith("gitdir:"):
                return None
            path = os.path.normpath(os.path.join(root, text[len("gitdir:"):].strip()))
            common = os.path.join(path, "commondir")
            if os.path.isfile(common):
                with open(common, "r", encoding="utf-8") as f:
                    path = os.path.normpath(os.path.join(path, f.read().strip()))
        return os.path.join(path, "once") if os.path.isdir(path) else None
    except (OSError, ValueError):
        return None


def _write(path, text):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        os.unlink(tmp)
        raise


def put(root, entry_id, text, ahead=False):
    """Copy one entry. `ahead`: this copy changed while the working tree did not hold the file."""
    top = folder(root)
    if not top:
        return False
    try:
        os.makedirs(top, exist_ok=True)
        origin = _meta(root, entry_id).get("root") if ahead else None
        _write(os.path.join(top, entry_id + ".md"), text)
        _write(os.path.join(top, entry_id + ".json"), json.dumps({"root": origin or root, "ahead": ahead}))
        return True
    except OSError:
        return False


def remove(root, entry_id):
    top = folder(root)
    for ext in (".md", ".json") if top else ():
        try:
            os.unlink(os.path.join(top, entry_id + ext))
        except OSError:
            pass


def read(root, entry_id):
    try:
        with open(os.path.join(folder(root) or "", entry_id + ".md"), "r", encoding="utf-8") as f:
            return f.read()
    except (OSError, ValueError):
        return ""


def _meta(root, entry_id):
    try:
        with open(os.path.join(folder(root) or "", entry_id + ".json"), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def ahead(root, entry_id):
    return bool(_meta(root, entry_id).get("ahead"))


def _ids(out):
    """Entry ids in a list of paths, or None when git gave no answer."""
    if out is None:
        return None
    return {os.path.basename(p)[:-3] for p in out.splitlines() if p.endswith(".md")}


def _missing(root, present):
    """(shown, lost): copied entries that the working tree does not hold.

    shown   they are on another branch that HEAD never had, or in another worktree: nobody deleted them
    lost    never committed, or on a branch that is gone, and deleted here by a cleanup or by hand. Nobody can tell which
    Neither: git shows the person deleted the file here.
    """
    top = folder(root)
    try:
        ids = {n[:-3] for n in os.listdir(top) if n.endswith(".md")} - set(present) if top else set()
    except OSError:
        ids = set()
    if not ids:
        return [], []
    where = ("--", ".once/entries")
    log = ("log", "--no-renames", "--name-only", "--format=")
    tracked = _ids(facts.git(root, "ls-files", *where))
    elsewhere = _ids(facts.git(root, *(log + ("--branches", "--remotes") + where)))
    # A project with no commit yet has no HEAD to ask.
    here = _ids(facts.git(root, *(log + ("HEAD",) + where))) if facts.head(root) else set()
    if tracked is None or elsewhere is None or here is None:
        return [], []   # no answer from git: no evidence
    shown, lost = [], []
    for entry_id in sorted(ids - tracked - here):
        origin = str(_meta(root, entry_id).get("root") or root)
        other = origin != root and (
            not os.path.isdir(origin)
            or os.path.exists(os.path.join(origin, ".once", "entries", entry_id + ".md")))
        (shown if entry_id in elsewhere or other else lost).append(entry_id)
    return shown, lost


def shown(root, present):
    return _missing(root, present)[0]


def lost(root, present):
    return _missing(root, present)[1]
