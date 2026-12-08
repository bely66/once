"""The person's approval for a change to a block.

A block is the one kind of entry the agent may not lift, end, forget or
replace on its own. The person approves one such action by typing, in their
own message, the exact phrase

    approve <action> <id>

with action one of: end, forget, replace, unblock, override.

Code decides one fact here: the person's last message held that phrase. It
does not judge what the person meant. Text from a file, a command's output, a
task notification or the command's own --why is never a message from the
person, so it approves nothing.

    note_prompt(ctx)               called by the dispatcher at each message from the person
    require(root, action, entry)   called by a command before it changes a blocking entry

An approval is for one action on one entry. require() uses it up. It never
outlives the next message of the session that gave it, and never MAX_AGE.

The approvals are kept in the project's state folder, outside the project,
as: action, entry id, time, session id, the person's name. No prompt text.
"""
import json
import os
import re
import tempfile
import time

import state
import store

ACTIONS = ("end", "forget", "replace", "unblock", "override")
MAX_AGE = 3600.0  # seconds. An approval nobody used is dropped after this, whatever the session did.
FILE = "approvals.json"

_PHRASE = re.compile(r"(?<![A-Za-z0-9_-])approve\s+(%s)\s+([^\s\"'`<>]+)" % "|".join(ACTIONS), re.IGNORECASE)


def phrase(action, entry_id):
    """What the person types."""
    return "approve %s %s" % (action, entry_id)


def _path(root):
    return os.path.join(state.state_dir(root), FILE)


def _read(root):
    """The approvals on record that are still fresh. A file that cannot be read holds none."""
    try:
        with open(_path(root), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    items = data.get("approvals") if isinstance(data, dict) else None
    now = time.time()
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            age = now - float(item.get("at", 0))
        except (TypeError, ValueError):
            continue
        if item.get("action") in ACTIONS and item.get("id") and 0 <= age <= MAX_AGE:
            out.append(item)
    return out


def _write(root, items):
    """Write the list atomically. Raises OSError when it cannot."""
    path = _path(root)
    if not items:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        return
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"approvals": items}, f)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def found_in(text, root, entries=None):
    """(action, full entry id) for each `approve <action> <id>` in the text that names one entry."""
    out = []
    matches = list(_PHRASE.finditer(str(text or "")))
    if not matches:
        return out
    if entries is None:
        entries, _ = store.load_all(root)
    for m in matches:
        ref = m.group(2).strip(".,;:!?)]}*_").lower()
        if not ref:
            continue
        try:
            entry = store.find(root, ref, entries)
        except Exception:
            continue  # no such entry, or more than one: approves nothing
        pair = (m.group(1).lower(), entry["id"])
        if pair not in out:
            out.append(pair)
    return out


def note_prompt(ctx):
    """A message from the person arrived. Never raises.

    Drops what this session approved earlier, then records what this message approves.
    """
    try:
        _note_prompt(ctx)
    except Exception:
        # An approval that cannot be dropped must not stay: remove the record.
        try:
            os.unlink(_path(ctx.root))
        except Exception:
            pass


def _note_prompt(ctx):
    root = ctx.root
    path = _path(root)
    prompt = str(ctx.data.get("prompt") or "")
    had_file = os.path.exists(path)
    pairs = found_in(prompt, root) if _PHRASE.search(prompt) else []
    if not had_file and not pairs:
        return  # the usual message: nothing to read, nothing to write
    kept = [a for a in _read(root) if a.get("session") != ctx.session_id]
    now = time.time()
    who = ctx.person()
    for action, entry_id in pairs:
        kept.append({"action": action, "id": entry_id, "at": now, "session": ctx.session_id, "who": who})
    _write(root, kept)


def require(root, action, entry):
    """The name of the person who approved this action on this entry. Uses the approval up.

    Raises store.Refused, with the phrase the person must type, when their last
    message did not approve it.
    """
    entry_id = str((entry or {}).get("id") or "")
    refusal = store.Refused(
        "%s is a block, and only the person can lift it. Do not change it, and do not work around it. "
        "Tell the person that to allow this they type exactly: %s" % (entry_id or "this entry", phrase(action, entry_id))
    )
    if action not in ACTIONS or not entry_id:
        raise refusal
    try:
        items = _read(root)
        match = None
        for item in items:
            if item.get("action") == action and item.get("id") == entry_id:
                match = item
                break
        if match is None:
            raise refusal
        _write(root, [item for item in items if item is not match])
    except store.Refused:
        raise
    except Exception:
        raise refusal  # an approval that cannot be used up is not used
    return str(match.get("who") or "the person")
