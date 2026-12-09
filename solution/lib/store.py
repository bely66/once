"""The store: one file per entry, in .once/entries/<id>.md.

An entry file is a small header of `field: value` lines between two `---`
lines, then a readable body. The header is the truth. The body is written
from it each time and is never read back.

Header values are JSON: a string in double quotes, or a list in square
brackets. `strikes` and `history` are lists with one `  - "..."` line per
item, so two branches that each add a line merge cleanly.

This format is frozen. A change to it goes through the core's author.
"""
import json
import os
import re
import tempfile
import unicodedata
import hashlib

import facts
import mirror
import secretscan

FORMAT = 1

# Field order in the file. (name, kind, default)
FIELDS = [
    ("id", "str", ""),
    ("kind", "str", "rule"),          # decision | rule | lesson
    ("state", "str", "live"),         # live | blocking | ended | replaced | forgotten
    ("what", "str", ""),              # the rule, decision or lesson, one sentence
    ("why", "str", "not stated"),     # the reason as said. Never invented
    ("who", "str", ""),               # who said it or agreed to it
    ("when", "str", ""),              # YYYY-MM-DD
    ("source", "str", "session"),     # session | pasted message | failed command | ...
    ("role", "str", "person"),        # person | third-party
    ("scope", "str", "whole project"),  # where it applies, in plain words
    ("paths", "list", []),            # globs, relative to the project root
    ("task", "list", []),             # task words: "commit", "migration", ...
    ("until", "str", ""),             # branch:<name> | tag:<glob> | date:<YYYY-MM-DD> | gone:<path> | said:<text>
    ("block_paths", "list", []),      # globs that are denied while state is blocking
    ("block_cmds", "list", []),       # command patterns that are denied while state is blocking
    ("allow_cmds", "list", []),       # named exceptions, such as a dry run
    ("allowed", "str", ""),           # the allowed way, shown in the deny message
    ("replaces", "str", ""),          # id of the entry this one replaced
    ("strikes", "lines", []),         # one line per recorded break
    ("history", "lines", []),         # one line per event, oldest first
]
KINDS = ("decision", "rule", "lesson")
STATES = ("live", "blocking", "ended", "replaced", "forgotten")
ACTIVE = ("live", "blocking")
ROLES = ("person", "third-party")
UNTIL_KINDS = ("branch", "tag", "date", "gone", "said")

_TEXT_FIELDS = [name for name, kind, _ in FIELDS if kind == "str"]
_LIST_FIELDS = [name for name, kind, _ in FIELDS if kind in ("list", "lines")]
_KIND = {name: kind for name, kind, _ in FIELDS}
MAX_TEXT = 600  # characters, for what and why. A paste is never stored.


class Refused(Exception):
    """The store will not do this. The message is one line for the model."""


def once_dir(root):
    return os.path.join(root, ".once")


def entries_dir(root):
    return os.path.join(root, ".once", "entries")


def local_dir(root):
    return os.path.join(root, ".once", "local")


def new_entry(**fields):
    entry = {name: (list(default) if isinstance(default, list) else default) for name, _, default in FIELDS}
    for key, value in fields.items():
        if key not in entry:
            raise Refused("unknown field: %s" % key)
        entry[key] = value
    return entry


def is_active(entry):
    return entry.get("state") in ACTIVE and not entry.get("_problem")


# --- text ------------------------------------------------------------------------

def _one_line(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def normalize(text):
    """Words in order, lowercase, no punctuation. Two texts are the same entry only when this matches."""
    text = unicodedata.normalize("NFKC", str(text or "")).lower()
    return " ".join(re.findall(r"\w+", text, re.UNICODE))


def words(text):
    return set(normalize(text).split())


def slug(text, limit=6):
    """A short, readable, ASCII id part. Built from text that is already redacted."""
    ascii_text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    parts = re.findall(r"[a-z0-9]+", ascii_text.lower())[:limit]
    name = "-".join(parts)[:48].strip("-")
    if len(name) < 3:
        name = "entry-" + hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:8]
    return name


# --- file format -------------------------------------------------------------------

def render(entry):
    lines = ["---", "once: %d" % FORMAT]
    for name, kind, _ in FIELDS:
        value = entry.get(name)
        if kind == "str":
            lines.append("%s: %s" % (name, json.dumps(_one_line(value), ensure_ascii=False)))
        elif kind == "list":
            lines.append("%s: %s" % (name, json.dumps([_one_line(v) for v in (value or [])], ensure_ascii=False)))
        else:
            lines.append("%s:" % name)
            for item in value or []:
                lines.append("  - %s" % json.dumps(_one_line(item), ensure_ascii=False))
    lines.append("---")
    lines.append("")
    lines.append("# %s" % _one_line(entry.get("what")))
    lines.append("")
    # The eight answers, always, so an entry read alone says what, who, when, why, where from, where, in force or not, until when.
    state_ = entry.get("state")
    in_force = {"live": "yes", "blocking": "yes, and actions that break it are denied"}.get(
        state_, "no, it is %s" % _one_line(state_))
    until = _one_line(entry.get("until")) or "no end condition"
    lines.append("- **What:** %s" % _one_line(entry.get("what")))
    lines.append("- **Who decided:** %s" % (_one_line(entry.get("who")) or "not stated"))
    lines.append("- **When:** %s" % (_one_line(entry.get("when")) or "not stated"))
    lines.append("- **Why:** %s" % (_one_line(entry.get("why")) or "not stated"))
    lines.append("- **Came from:** %s (%s)" % (_one_line(entry.get("source")) or "not stated", _one_line(entry.get("role")) or "person"))
    lines.append("- **Applies to:** %s" % (_one_line(entry.get("scope")) or "whole project"))
    lines.append("- **In force:** %s" % in_force)
    lines.append("- **Ends when:** %s" % until)
    lines.append("")
    return "\n".join(lines)


def parse(text):
    """Header text to an entry. Raises ValueError when the header cannot be read."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("no header")
    entry = new_entry()
    current = None
    closed = False
    for line in lines[1:]:
        if line.strip() == "---":
            closed = True
            break
        if line.startswith("  - ") or line.startswith("- "):
            if current is None:
                raise ValueError("list item with no field")
            item = line.split("- ", 1)[1].strip()
            entry[current].append(_value(item, "str"))
            continue
        if not line.strip():
            continue
        if ":" not in line:
            raise ValueError("bad line")
        key, raw = line.split(":", 1)
        key, raw = key.strip(), raw.strip()
        current = None
        if key == "once":
            continue
        if key not in _KIND:
            continue  # a field from a newer version: keep going
        kind = _KIND[key]
        if kind == "lines" or (kind == "list" and raw == ""):
            entry[key] = []
            current = key
        else:
            entry[key] = _value(raw, kind)
    if not closed:
        raise ValueError("header not closed")
    if not entry["what"]:
        raise ValueError("no what")
    return entry


def _value(raw, kind):
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw.strip("\"'")  # a hand edit without quotes
    if kind == "list":
        if isinstance(value, list):
            return [str(v) for v in value]
        return [str(value)] if value else []
    return "" if value is None else str(value)


# --- read ----------------------------------------------------------------------------

def load_all(root):
    """Every entry, oldest first, and a list of problems.

    A file that cannot be read is not used: its entry is left out and one
    problem line names the file. A file that holds a secret is masked and kept.
    """
    entries, problems = [], []
    folder = entries_dir(root)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".md"))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(folder, name)
        rel = ".once/entries/" + name
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
            entry = parse(text)
        except (OSError, ValueError, UnicodeError) as err:
            problems.append("%s cannot be read (%s) and is not used. The file is left as it is." % (rel, err))
            continue
        entry["id"] = name[:-3]
        entry["_file"] = rel
        # A file a person edited by hand may hold a secret. The entry is never
        # dropped: the value is masked, here and in the file, and the rest is kept.
        if secretscan.has_secret(text, root) or secretscan.has_secret(name, root):
            rel = _mask_file(root, folder, name, entry)
            problems.append(
                "%s held a secret value. The value was masked and the rest of the entry is kept. Rotate the key." % rel
            )
        if mirror.ahead(root, entry["id"]):
            entry = _later(root, entry)
        entries.append(entry)
    # Entries of another branch or worktree of this clone. They are read, never written into this tree.
    for entry_id in mirror.shown(root, [n[:-3] for n in names]):
        try:
            entry = parse(mirror.read(root, entry_id))
        except ValueError:
            continue
        entry.update(id=entry_id, _file="", _mirror=True)
        if secretscan.has_secret(render(entry), root):
            clean(entry, root)
            mirror.put(root, entry_id, render(entry), ahead=True)
        entries.append(entry)
    entries.sort(key=lambda e: (e.get("when", ""), e.get("id", "")))
    return entries, problems


def _later(root, entry):
    """The entry as it was changed while another branch was checked out, when it continues this file's history."""
    try:
        other = parse(mirror.read(root, entry["id"]))
    except ValueError:
        return entry
    for name in ("history", "strikes"):
        mine = entry.get(name) or []
        if other[name][:len(mine)] != mine:
            return entry   # the file went its own way: the file wins
    other.update(id=entry["id"], _file=entry["_file"])
    clean(other, root)
    return other


def _mask_file(root, folder, name, entry):
    """Mask the secret in an entry that was loaded from disk, and in its file. Returns the file's path.

    The entry in memory is always masked. The file is rewritten when it can be;
    when its name holds the value too, the entry moves to a new name.
    """
    clean(entry, root)
    entry["history"] = list(entry.get("history") or []) + ["%s a secret value in this file was masked" % facts.today()]
    old_path = os.path.join(folder, name)
    try:
        if secretscan.has_secret(name, root):
            entry["id"] = ""
            base = "%s-%s" % (entry.get("when") or facts.today(), slug(entry["what"]))
            entry_id, n = base, 1
            while os.path.exists(os.path.join(folder, entry_id + ".md")):
                n += 1
                entry_id = "%s-%d" % (base, n)
            entry["id"] = entry_id
            _atomic_write(os.path.join(folder, entry_id + ".md"), render(entry))
            os.unlink(old_path)
            mirror.remove(root, name[:-3])
        else:
            _atomic_write(old_path, render(entry))
        mirror.put(root, entry["id"], render(entry))
    except OSError:
        pass  # a read-only project: the masked entry is still the one in use
    entry["_file"] = ".once/entries/%s.md" % entry["id"] if entry["id"] else ".once/entries/" + name
    return entry["_file"]


def find(root, ref, entries=None):
    """One entry by id, or by a unique part of its id. Raises Refused otherwise."""
    if entries is None:
        entries, _ = load_all(root)
    ref = str(ref or "").strip()
    if ref.endswith(".md"):
        ref = os.path.basename(ref)[:-3]
    exact = [e for e in entries if e["id"] == ref]
    if exact:
        return exact[0]
    part = [e for e in entries if ref and ref in e["id"]]
    if len(part) == 1:
        return part[0]
    if not part:
        raise Refused("no entry with id %s. Run: once list" % _shown(ref, root))
    raise Refused("%s matches %d entries: %s" % (_shown(ref, root), len(part), ", ".join(e["id"] for e in part[:5])))


def _shown(ref, root):
    """What was typed as an id, fit to repeat in an answer: masked and short."""
    return secretscan.redact(_one_line(ref), root)[0][:80]


# --- write ---------------------------------------------------------------------------

def clean(entry, root):
    """Redact every text in the entry, in place. Returns the findings."""
    findings = []
    for name in _TEXT_FIELDS:
        if name == "id":
            continue  # built by add() from text that is already clean
        entry[name], found = secretscan.redact(_one_line(entry.get(name)), root)
        findings += found
    for name in _LIST_FIELDS:
        items = []
        for item in entry.get(name) or []:
            text, found = secretscan.redact(_one_line(item), root)
            findings += found
            items.append(text)
        entry[name] = items
    for name in ("what", "why"):
        if len(entry[name]) > MAX_TEXT:
            entry[name] = entry[name][: MAX_TEXT - 1].rstrip() + "…"
    return findings


def _prepare(root):
    folder = entries_dir(root)
    os.makedirs(folder, exist_ok=True)
    ignore = os.path.join(once_dir(root), ".gitignore")
    if not os.path.exists(ignore):
        _atomic_write(ignore, "local/\n")
    return folder


def _atomic_write(path, text):
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".md~")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def add(root, entry):
    """Write a new entry. Sets its id. Returns the findings of the secret scan."""
    findings = clean(entry, root)  # before the id and the file name are built
    if not entry["what"]:
        raise Refused("nothing to keep: the text is empty")
    if not entry.get("when"):
        entry["when"] = facts.today()
    if not entry["history"]:
        entry["history"] = ["%s added, said by %s" % (facts.today(), entry.get("who") or "the person")]
    folder = _prepare(root)
    base = "%s-%s" % (entry["when"], slug(entry["what"]))
    taken = mirror.shown(root, [n[:-3] for n in os.listdir(folder)])
    for n in range(1, 100):
        entry_id = base if n == 1 else "%s-%d" % (base, n)
        if entry_id in taken:
            continue
        path = os.path.join(folder, entry_id + ".md")
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)  # two sessions never share an id
        except FileExistsError:
            continue
        os.close(fd)
        entry["id"] = entry_id
        entry["_file"] = ".once/entries/%s.md" % entry_id
        try:
            _atomic_write(path, render(entry))
        except Exception:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        mirror.put(root, entry_id, render(entry))
        return findings
    raise Refused("too many entries with the same first words today")


def save(root, entry, event=None):
    """Write an entry that already has an id. `event` adds one history line."""
    if not entry.get("id"):
        raise Refused("entry has no id")
    if event:
        entry["history"] = list(entry.get("history") or []) + ["%s %s" % (facts.today(), _one_line(event))]
    findings = clean(entry, root)
    path = os.path.join(entries_dir(root), entry["id"] + ".md")
    if entry.get("_mirror") and not os.path.exists(path):
        if not mirror.put(root, entry["id"], render(entry), ahead=True):
            raise Refused("the entry is on another branch and its copy could not be written. Nothing was changed")
        return findings
    _prepare(root)
    _atomic_write(path, render(entry))
    mirror.put(root, entry["id"], render(entry))
    return findings


def end(root, entry, reason, state="ended"):
    """End an entry. It stays in the store as history and is no longer delivered or enforced."""
    if state not in ("ended", "replaced", "forgotten"):
        raise Refused("bad end state: %s" % state)
    entry["state"] = state
    return save(root, entry, "%s: %s" % (state, reason))


def lost(root):
    """Ids of entries that went missing, with no sign of whether a cleanup or the person removed them."""
    try:
        names = [n[:-3] for n in os.listdir(entries_dir(root)) if n.endswith(".md")]
    except OSError:
        names = []
    return mirror.lost(root, names)


def restore(root):
    """Write the lost entries back into .once/entries/. Returns their ids."""
    done = []
    for entry_id in lost(root):
        try:
            entry = parse(mirror.read(root, entry_id))
        except ValueError:
            continue
        entry["id"] = entry_id
        save(root, entry, "restored with once restore")
        done.append(entry_id)
    return done


# --- questions the tracks ask ----------------------------------------------------------

def same_text(entries, what):
    """The active entry whose text matches in the same order, or None."""
    target = normalize(what)
    for entry in entries:
        if is_active(entry) and normalize(entry["what"]) == target:
            return entry
    return None


_STOP = set("a an the and or of to in on for with is are be we you it its this that should must shall will "
            "always use using please every each all any when then so as at by from into our their".split())


def _stem(word):
    for tail in ("ing", "ed", "es", "s"):
        if word.endswith(tail) and len(word) - len(tail) >= 3:
            word = word[: -len(tail)]
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def content_words(text):
    """The words that carry the meaning: no filler, light stemming. A hyphen or an underscore splits a word."""
    out = set()
    for w in normalize(text).replace("_", " ").split():
        if w not in _STOP and len(w) > 1:
            out.add(_stem(w))
    return out


def _score(a, b):
    """How much two texts say the same: the words as written, or the words that carry the meaning."""
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return 0.0
    best = len(wa & wb) / float(len(wa | wb))
    ca, cb = content_words(a), content_words(b)
    shared = len(ca & cb)
    if shared >= 2 and shared >= 0.5 * min(len(ca), len(cb)) and shared >= 0.28 * len(ca | cb):
        best = max(best, 0.7)   # two meaning words, half of the shorter text and a fair part of both: the same rule, said another way
    return best


def said_again(a, b):
    """True when two sentences state the same thing in other words: close, or sharing a fair part of their meaning words."""
    if _score(a, b) >= 0.7:
        return True
    ca, cb = content_words(a), content_words(b)
    shared = len(ca & cb)
    return shared >= 2 and shared >= 0.4 * min(len(ca), len(cb))


def similar(entries, what, threshold=0.7):
    """Active entries that say much the same as `what`, closest first.

    A reversed decision uses the same words in another order, so this is a
    reason to ask, never a reason to drop the new text.
    """
    scored = []
    for entry in entries:
        if is_active(entry):
            score = _score(what, entry["what"])
            if score >= threshold:
                scored.append((score, entry))
    scored.sort(key=lambda pair: -pair[0])
    return [entry for _, entry in scored]


def same_subject(entries, what, skip=()):
    """The active entry that shares a meaning word with `what` (a longer one), for a hint. Closest first, or None."""
    mine = set(w for w in content_words(what) if len(w) >= 5)
    best, top = None, 0
    for entry in entries:
        if not is_active(entry) or entry.get("id") in skip or entry.get("kind") == "lesson":
            continue
        n = len(mine & content_words(entry["what"]))
        if n > top:
            best, top = entry, n
    return best


def parse_until(text):
    """(kind, value) for an end condition, or raises Refused with the forms that work."""
    text = _one_line(text)
    if not text:
        return ("", "")
    if ":" in text:
        kind, value = text.split(":", 1)
        kind, value = kind.strip().lower(), value.strip()
        if kind in UNTIL_KINDS and value:
            if kind == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise Refused("--until date needs YYYY-MM-DD, for example: --until date:%s" % facts.today())
            return (kind, value)
    # Free text is what the person said it waits for: kept as said:<text>. A rule is never lost over a format.
    return ("said", text)
