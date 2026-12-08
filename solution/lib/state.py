"""Session state: hashes, counters and flags, outside the project.

    $TMPDIR/once-<hash of the project root>/
        project.json            facts shared by every session of this project
        <session id>.json       one session

Nothing here is needed for the memory to work: the folder can be deleted at
any time. It never holds the person's text. Use h() for anything that came
from a prompt, a command or its output.

A state file is read whole and written whole. Hooks run at the same moment
(two tool calls in parallel, a subagent starting while the main turn ends),
so whoever reads and then writes holds lock(root) from the read to the write.
Without it the last one to finish erases what the others recorded.
"""
import hashlib
import json
import os
import re
import tempfile
import time

try:
    import fcntl
except ImportError:  # no such module on this system: no lock, the old behaviour
    fcntl = None

LOCK_WAIT = 2.0   # seconds to wait for another hook. After that, carry on without the lock
_held = {}        # lock file path -> [open file, depth], for this process


def h(text):
    """A short hash. The way to remember a command or a typed value without keeping it."""
    return hashlib.sha256(str(text).encode("utf-8", "replace")).hexdigest()[:16]


def state_dir(root):
    base = os.environ.get("ONCE_STATE_DIR") or tempfile.gettempdir()
    path = os.path.join(base, "once-" + h(os.path.realpath(root)))
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
    except OSError:
        pass
    return path


def lock(root):
    """Hold this project's state for one read-change-write. Returns a token for unlock(), or None.

    It never raises and never waits longer than LOCK_WAIT: with no lock the caller carries on,
    as before. A second lock() in the same process only counts. The system frees the lock when
    the process ends, so a hook that dies cannot leave it held.
    """
    if fcntl is None:
        return None
    try:
        path = os.path.join(state_dir(root), "lock")
        if path in _held:
            _held[path][1] += 1
            return path
        f = open(path, "a")
        deadline = time.time() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() >= deadline:
                    f.close()
                    return None
                time.sleep(0.005)
        _held[path] = [f, 1]
        return path
    except Exception:
        return None


def unlock(token):
    try:
        held = _held.get(token)
        if not held:
            return
        held[1] -= 1
        if held[1] <= 0:
            del _held[token]
            try:
                fcntl.flock(held[0].fileno(), fcntl.LOCK_UN)
            finally:
                held[0].close()
    except Exception:
        pass


def _safe_name(session_id):
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", str(session_id or "no-session"))[:80]
    return name or "no-session"


class State(object):
    """A small dict saved as one JSON file. A file that cannot be read starts empty."""

    def __init__(self, path):
        self.path = path
        self.data = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.data = data
        except (OSError, ValueError):
            self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def incr(self, key, by=1):
        self.data[key] = int(self.data.get(key, 0)) + by
        return self.data[key]

    def add(self, key, item):
        """Add an item to a list kept as a set. Returns True when it is new."""
        items = self.data.setdefault(key, [])
        if item in items:
            return False
        items.append(item)
        return True

    def has(self, key, item):
        return item in self.data.get(key, [])

    def save(self):
        try:
            folder = os.path.dirname(self.path)
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            os.replace(tmp, self.path)
        except OSError:
            pass  # state is a convenience. Losing it must not stop anything


def session(root, session_id):
    return State(os.path.join(state_dir(root), _safe_name(session_id) + ".json"))


def project(root):
    return State(os.path.join(state_dir(root), "project.json"))


# --- the turn ---------------------------------------------------------------------------
# A turn starts at the person's message and ends at Stop. Flags set in a turn
# are cleared when the next one starts.

def start_turn(st):
    st.set("turn", {"n": int(st.get("turn", {}).get("n", 0)) + 1, "at": time.time()})


def turn(st):
    return st.data.setdefault("turn", {"n": 0, "at": 0})


def mark_capture(root):
    """Called by the CLI each time it keeps something, so the stop net knows."""
    try:
        with open(os.path.join(state_dir(root), "capture.stamp"), "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass


def capture_since(root, when):
    """True when the CLI kept something after `when` (a time.time() value)."""
    try:
        return os.path.getmtime(os.path.join(state_dir(root), "capture.stamp")) >= when
    except OSError:
        return False


def log(root, text):
    """One line in the plugin's own debug log. Pass facts only: an event name, an error type."""
    try:
        path = os.path.join(state_dir(root), "errors.log")
        if os.path.exists(path) and os.path.getsize(path) > 200000:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), str(text)[:300]))
    except OSError:
        pass
