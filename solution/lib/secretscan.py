"""Secret scan. Nothing is written to disk without passing through redact().

Three layers, in this order:

1. Shapes: values that look like a key or token whatever the project is
   (an API key prefix, a private key block, a URL with a password, a JWT).
2. This project's own values: every value in an .env file here, matched as a
   whole token, never as a substring. The variable name replaces the value.
3. Suspects: a value that looks like a password and that the repo's tracked
   files do not contain. redact() does not change these. The caller refuses
   them and offers an escape flag.

Personal details (an email address, a home-folder path) are removed too,
because the store is committed.

redact() never raises and never prints a matched value.
"""
import base64
import math
import os
import re

import facts

MARK = "[secret:%s]"

# --- layer 1: shapes ---------------------------------------------------------

_SHAPES = [
    ("private-key", r"-----BEGIN(?: [A-Z]+)* PRIVATE KEY-----[\s\S]*?(?:-----END(?: [A-Z]+)* PRIVATE KEY-----|\Z)"),
    ("api-key", r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}"),
    ("stripe-key", r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"),
    ("github-token", r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}"),
    ("github-token", r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    ("gitlab-token", r"\bglpat-[A-Za-z0-9_-]{20,}"),
    ("npm-token", r"\bnpm_[A-Za-z0-9]{30,}"),
    ("aws-key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("slack-token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("google-key", r"\bAIza[0-9A-Za-z_-]{35}"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    ("bearer-token", r"(?<=[Bb]earer )[A-Za-z0-9._~+/-]{20,}=*"),
]
_SHAPES = [(name, re.compile(rx)) for name, rx in _SHAPES]

# A URL with a user name and a password: the scheme and the host stay, the credentials go.
_URL_CRED = re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")

# --- layer 1b: a cue word next to a value ---------------------------------------
# A long cue may sit inside a longer name (DB_PASSWORD, apiToken). A short cue
# (pw, pass, key) counts only as a whole name, or as the last part of one.
_LONG_CUE = r"password|passwd|passphrase|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key"
_SHORT_CUE = r"pw|pass|key"
_CUE_NAME = (
    r"(?:[A-Za-z0-9_.-]*(?:%s)[A-Za-z0-9_]*|(?:[A-Za-z0-9]+[_.-])*(?:%s))" % (_LONG_CUE, _SHORT_CUE)
)

# password = value, API_KEY: value, pw: value, pass=value
_ASSIGN = re.compile(r"(?<![A-Za-z0-9_-])(%s)(\s*[:=]\s*[\"'`]?)([^\s\"'`,;]{6,})" % _CUE_NAME, re.IGNORECASE)

# "the password is value", "the token was value": a value of 6 or more characters
_IS = re.compile(
    r"\b(%s|%s)(\s+(?:is|was|are|were)\s+[\"'`]?)([^\s\"'`,;]{6,})" % (_LONG_CUE, _SHORT_CUE), re.IGNORECASE
)

# "the password Plum-55k-x is rotated", "token abc123def": a cue word, then directly a value.
# With no "is" or ":" between, only an unusual token counts: letters and digits mixed.
_NEXT = re.compile(
    r"(?<![A-Za-z0-9_$-])(%s|%s)(\s+[\"'`]?)([^\s\"'`,;]{6,})" % (_LONG_CUE, _SHORT_CUE), re.IGNORECASE
)

# --password value, --token=value, --api-key value: any length
_FLAG = re.compile(
    r"(--[A-Za-z-]*(?:%s|pass|pw)[A-Za-z-]*)([ =]+[\"'`]?)([^\s\"'`]+)" % _LONG_CUE.replace("[_-]?", "-?"),
    re.IGNORECASE,
)

# curl -u user:password, --user user:password
_USERPASS = re.compile(r"((?:^|\s)(?:-u|--user)[ =]+[\"'`]?[^\s:\"'`]+:)([^\s\"'`]+)")

# Authorization: Bearer value, Authorization Basic value: any length
_AUTH = re.compile(r"(authorization\b[\"'`]?\s*[:=]?\s*[\"'`]?(?:bearer|basic)\s+)([^\s\"'`]+)", re.IGNORECASE)

# Lowercase words, alone or joined by - or _: "rotated", "user_id", "not-stated". Talk, not a value.
_WORDLIKE = re.compile(r"[a-z]+(?:[_-][a-z]+)*")

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_HOME = re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)[^/\\\s\"']+")

# --- layer 2: this project's .env values -------------------------------------

_ENV_NAME = re.compile(r"^\.env(\..+)?$")
_SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "target", ".venv", "venv", "__pycache__", ".once"}
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*=\s*(.*)$")
_MAX_ENV_FILES = 40
_MAX_ENV_BYTES = 256 * 1024
_WORD = r"A-Za-z0-9_"

_env_cache = {}
_tracked_word_cache = {}


def _env_files(root, depth=3):
    found = []
    root = str(root)
    base = root.rstrip(os.sep).count(os.sep)
    try:
        for folder, dirs, files in os.walk(root):
            if folder.count(os.sep) - base >= depth:
                dirs[:] = []
            else:
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
            for name in files:
                if _ENV_NAME.match(name):
                    found.append(os.path.join(folder, name))
                    if len(found) >= _MAX_ENV_FILES:
                        return found
    except OSError:
        pass
    return found


def _parse_env(text):
    pairs = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = _ENV_LINE.match(line)
        if not m:
            continue
        key, raw = m.group(1), m.group(2).strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
            value = raw[1:-1]
        else:
            value = re.split(r"\s+#", raw, 1)[0].strip()
        if value:
            pairs.append((key, value))
    return pairs


def _is_tracked_word(root, word):
    """True when the repo's tracked files use this plain word."""
    key = (str(root), word)
    if key not in _tracked_word_cache:
        hit = facts.git(root, "grep", "-q", "-w", "-F", "-e", word)
        _tracked_word_cache[key] = hit is not None
    return _tracked_word_cache[key]


MIN_ENV_VALUE = 8  # characters. A shorter value is too likely to be an ordinary word or number.


def _not_a_secret(root, value):
    if len(value) < MIN_ENV_VALUE:
        return True
    # A plain lowercase word is a word, not a key: a database named "postgres",
    # the word "development". A long one counts as a word only when the repo's
    # tracked files already use it.
    if re.fullmatch(r"[a-z]+", value):
        return len(value) < 12 or _is_tracked_word(root, value)
    return False


def env_values(root):
    """(variable name, value) for every value in this project's .env files that may be a secret.

    Includes the password inside a URL value, and base64 copies of each value.
    Longest first, so a long value is replaced before a shorter one inside it.
    """
    key = str(root)
    if key in _env_cache:
        return _env_cache[key]
    seen, pairs = set(), []

    def keep(name, value):
        if value in seen or _not_a_secret(root, value):
            return
        seen.add(value)
        pairs.append((name, value))

    for path in _env_files(root):
        try:
            if os.path.getsize(path) > _MAX_ENV_BYTES:
                continue
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for name, value in _parse_env(text):
            keep(name, value)
            m = re.match(r"[a-z][a-z0-9+.-]*://[^/\s:@]+:([^/\s@]+)@", value)
            if m:
                keep(name, m.group(1))
            if len(value) >= 8:
                raw = value.encode("utf-8")
                for enc in (base64.b64encode(raw), base64.urlsafe_b64encode(raw)):
                    text64 = enc.decode("ascii")
                    keep(name, text64)
                    keep(name, text64.rstrip("="))
    pairs.sort(key=lambda p: -len(p[1]))
    _env_cache[key] = pairs
    return pairs


def clear_cache():
    _env_cache.clear()
    _tracked_word_cache.clear()


# --- the one function ---------------------------------------------------------

def redact(text, root):
    """Return (clean text, findings).

    findings is a list of {"kind": "secret" | "private", "name": ...}. It never
    holds the matched value. Call this before an id or a file name is built
    from the text, not after.
    """
    if not text:
        return text, []
    try:
        return _redact(str(text), root)
    except Exception:
        # A scan that cannot run must not let text through unchecked.
        return MARK % "unscanned", [{"kind": "secret", "name": "unscanned"}]


MAX_TOKEN = 400  # characters with no space. Longer is a blob (a key, an encoded file), never prose.
_LONG_TOKEN = re.compile(r"\S{%d,}" % (MAX_TOKEN + 1))


def _redact(text, root):
    findings = []

    def note(kind, name):
        findings.append({"kind": kind, "name": name})

    # A private key block spans lines, so it goes first. Then any very long
    # token is masked whole: it is never something to remember, and it would
    # make the patterns below slow.
    text, n = _SHAPES[0][1].subn(MARK % _SHAPES[0][0], text)
    if n:
        note("secret", _SHAPES[0][0])
    text, n = _LONG_TOKEN.subn(MARK % "long-value", text)
    if n:
        note("secret", "long-value")

    # Layer 2 first: the variable name is the most useful replacement.
    for name, value in env_values(root):
        if value not in text:
            continue
        pattern = re.compile(r"(?<![%s])%s(?![%s])" % (_WORD, re.escape(value), _WORD))
        text, n = pattern.subn(lambda m, name=name: MARK % ("$" + name), text)
        if n:
            note("secret", "$" + name)

    for name, rx in _SHAPES:
        text, n = rx.subn(MARK % name, text)
        if n:
            note("secret", name)

    def url_cred(m):
        note("secret", "url-password")
        return m.group(1) + MARK % "url-password" + "@"

    text = _URL_CRED.sub(url_cred, text)

    # Marks already placed contain the word "secret": set them aside while the cue words are matched.
    marks = []

    def aside(m):
        marks.append(m.group(0))
        return "\x00%d\x00" % (len(marks) - 1)

    text = text.replace("\x00", "")
    text = re.sub(r"\[secret:[^\]]*\]", aside, text)

    def is_reference(value):
        return value.startswith("\x00") or value.startswith("$") or value.startswith("<")

    def tail(value):
        """Split a value from the sentence punctuation that follows it."""
        core = value.rstrip(".!?)]}:")
        return core, value[len(core):]

    def any_value(label):
        def sub(m):
            value, rest = tail(m.group(m.lastindex))
            if not value or is_reference(value):
                return m.group(0)
            note("secret", label)
            return m.group(0)[: m.start(m.lastindex) - m.start(0)] + MARK % label + rest
        return sub

    text = _AUTH.sub(any_value("authorization"), text)
    text = _USERPASS.sub(any_value("user-password"), text)

    def flag(m):
        value, rest = tail(m.group(3))
        if not value or is_reference(value) or value.startswith("-"):
            return m.group(0)
        note("secret", m.group(1).lstrip("-"))
        return m.group(1) + m.group(2) + MARK % m.group(1).lstrip("-") + rest

    text = _FLAG.sub(flag, text)

    def cue(m):
        name, sep = m.group(1), m.group(2)
        value, rest = tail(m.group(3))
        if len(value) < 6 or is_reference(value) or _WORDLIKE.fullmatch(value):
            return m.group(0)  # "token: rotated", "the password is required", "API_KEY=$VAR"
        note("secret", name)
        return name + sep + MARK % name + rest

    text = _ASSIGN.sub(cue, text)
    text = _IS.sub(cue, text)

    def cue_next(m):
        value, rest = tail(m.group(3))
        if len(value) < 6 or is_reference(value) or not _mixed(value) or _plain_token(value):
            return m.group(0)  # "the token format", "password policy", "key v2.4.0", "token src/auth2.ts"
        note("secret", m.group(1))
        return m.group(1) + m.group(2) + MARK % m.group(1) + rest

    text = _NEXT.sub(cue_next, text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: marks[int(m.group(1))], text)

    def email(m):
        note("private", "email")
        return "[email]"

    text = _EMAIL.sub(email, text)

    def home(m):
        note("private", "home-path")
        return "~"

    text = _HOME.sub(home, text)
    return text, findings


def scan(text, root):
    """Findings only. Used on load, for files a person may have edited by hand."""
    return redact(text, root)[1]


def has_secret(text, root):
    return any(f["kind"] == "secret" for f in scan(text, root))


# --- layer 3: suspects ---------------------------------------------------------

_SPLIT = re.compile(r"[\s\"'`=,;()\[\]{}<>]+")
_PLAIN_PUNCT = set("_-./:\\")
_VERSIONISH = re.compile(r"v?\d[\d.\-_:TZ+]*[a-z]{0,4}\d*", re.IGNORECASE)
_HEX = re.compile(r"[0-9a-f]{7,40}")
_PLACEHOLDER = re.compile(r"<[^<>\s]+>|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?")

# Wording about getting in somewhere: log in, login, logged in, sign in, signing in,
# authenticate, connect. In such a text a made-up token is most likely what gets you in.
_LOGIN = re.compile(
    r"\b(?:log(?:s|ged|ging)?[\s-]?(?:in|on)(?:to)?|sign(?:s|ed|ing)?[\s-]?(?:in|on)(?:to)?"
    r"|authenticat\w*|connect\w*)\b",
    re.IGNORECASE,
)
MIN_LOGIN_VALUE = 6  # characters


def _mixed(token):
    """Letters and digits in one token."""
    return any(c.isdigit() for c in token) and any(c.isalpha() for c in token)


def _plain_token(token):
    """A path, a version or a date: never a value to hide."""
    return "/" in token or "\\" in token or token.startswith("~") or bool(_VERSIONISH.fullmatch(token))


def _entropy(token):
    counts = {}
    for ch in token:
        counts[ch] = counts.get(ch, 0) + 1
    total = float(len(token))
    return -sum(c / total * math.log(c / total, 2) for c in counts.values())


def _transitions(token):
    """How many times the token switches between a letter and a digit."""
    n, last = 0, ""
    for ch in token:
        kind = "d" if ch.isdigit() else ("a" if ch.isalpha() else "")
        if kind and last and kind != last:
            n += 1
        if kind:
            last = kind
    return n


def _looks_like_value(token):
    """A generated or mixed value, as opposed to a word, a name or an id made of words."""
    if len(token) < 8:
        return False
    # Pieces that are each a plain word or a plain number: a date, an entry id, a snake_case name.
    pieces = [p for p in re.split(r"[-_.:]", token) if p]
    if all(p.isalpha() or p.isdigit() for p in pieces):
        return False
    lower = any(c.islower() for c in token)
    upper = any(c.isupper() for c in token)
    digit = any(c.isdigit() for c in token)
    symbol = any(not c.isalnum() and c not in _PLAIN_PUNCT for c in token)
    if symbol and sum((lower, upper, digit)) >= 2:
        return True
    if digit and (lower or upper) and _transitions(token) >= 3:
        return True
    return len(token) >= 16 and digit and (lower or upper) and _entropy(token) >= 3.5


def suspects(text, root):
    """Masked forms of values that may be a password with no cue word.

    A token is a suspect when it looks like a generated or mixed value and the
    repo's tracked files do not contain it. Paths, versions, dates, commit
    ids and words the repo already uses are not suspects.
    """
    out = []
    try:
        clean = redact(text, root)[0]
        clean = re.sub(r"\[secret:[^\]]*\]|\[email\]", " ", clean or "")
        clean = _PLACEHOLDER.sub(" ", clean)
        login = bool(_LOGIN.search(clean))
        for token in _SPLIT.split(clean):
            token = token.strip(".,:!?")
            if not token or token.startswith("-") or token.startswith("$"):
                continue
            if _plain_token(token):
                continue
            if not (_looks_like_value(token) or (login and len(token) >= MIN_LOGIN_VALUE and _mixed(token))):
                continue
            if _HEX.fullmatch(token) and facts.git(root, "cat-file", "-e", token) is not None:
                continue
            if facts.git(root, "grep", "-q", "-F", "-e", token) is not None:
                continue
            masked = token[:2] + "..." + " (%d characters)" % len(token)
            if masked not in out:
                out.append(masked)
    except Exception:
        return out
    return out
