"""`once doc`: one-line edits of the project's instruction files (job 5).

    once doc replace --file <path> --old "<exact line>" --new "<line>"
    once doc remove  --file <path> --line "<exact line>"
    once doc add     --file <path> --line "<line>" [--after "<exact line>"]
    once doc undo
    once doc check   [--file <path>]

An outdated line is replaced, so a second line that contradicts it is never
added. Each edit changes one line and nothing else: the other lines, the line
endings and the final newline stay byte for byte. A protected block is never
touched. Every edit can be undone once.

A line is found by exact match. Only the whitespace around it and a leading
list bullet are ignored. `--at <line number>` picks one of several equal lines.
"""
import argparse
import difflib
import hashlib
import json
import os
import re
import shlex
import tempfile

import facts
import secretscan
import state
import store
from store import Refused

ROOT_NAMES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
SKIP_DIRS = (".git", ".once", "node_modules")
MAX_BYTES = 1000000
USAGE = 'once doc replace --file CLAUDE.md --old "<the exact line>" --new "<the new line>"'

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+")
_BULLET = re.compile(r"^(\s*)((?:[-*+]|\d+[.)])\s+)?")
_OPEN = re.compile(r"^\s*<([A-Za-z][\w.-]*)>\s*$")
_LOCK = re.compile(r"^\s*<!--.*\bDO NOT EDIT\b.*-->\s*$", re.IGNORECASE)
_FENCE = re.compile(r"^\s*(```|~~~)")


# --- lines -------------------------------------------------------------------------------

def split_lines(text):
    """The text as lines, each with its own line ending. Joined again, they are the text."""
    return _LINE.findall(text)


def _body(line):
    return line.rstrip("\r\n")


def _eol(line):
    return line[len(_body(line)):]


def norm(line):
    """A line as it is compared: no whitespace around it, no leading list bullet."""
    text = str(line).replace("﻿", "").strip()
    return _BULLET.sub("", text, count=1).strip()


def _lead(line):
    """(indentation, bullet) of a line as it is in the file."""
    m = _BULLET.match(_body(line).replace("﻿", ""))
    bom = "﻿" if line.startswith("﻿") else ""
    return bom + m.group(1), m.group(2) or ""


def _has_bullet(text):
    return bool(_BULLET.match(text.strip()).group(2))


def protected_lines(lines):
    """Indexes of the lines inside a protected block, its two tag lines included.

    A protected block is a tagged region whose first inner line is an HTML
    comment that says DO NOT EDIT. A block that is never closed runs to the end.
    """
    out, i = set(), 0
    while i < len(lines):
        m = _OPEN.match(_body(lines[i]))
        if m:
            j = i + 1
            while j < len(lines) and not _body(lines[j]).strip():
                j += 1
            if j < len(lines) and _LOCK.match(_body(lines[j])):
                close = "</%s>" % m.group(1)
                end = len(lines) - 1
                for k in range(j, len(lines)):
                    if _body(lines[k]).strip() == close:
                        end = k
                        break
                out.update(range(i, end + 1))
                i = end + 1
                continue
        i += 1
    return out


# --- which files -------------------------------------------------------------------------

def is_instruction_file(rel):
    parts = rel.split("/")
    if any(p in SKIP_DIRS for p in parts):
        return False
    if len(parts) == 1:
        return parts[0] in ROOT_NAMES
    if parts[:2] == [".claude", "rules"]:
        return parts[-1].endswith(".md")
    return parts[-1] == "CLAUDE.md"


def instruction_files(root):
    """The instruction files of this project, root files first. Never walks the tree."""
    found = [name for name in ROOT_NAMES if os.path.isfile(os.path.join(root, name))]
    rules = os.path.join(root, ".claude", "rules")
    try:
        found += sorted(".claude/rules/" + n for n in os.listdir(rules)
                        if n.endswith(".md") and os.path.isfile(os.path.join(rules, n)))
    except OSError:
        pass
    out = facts.git(root, "ls-files", "-z", "--", "*/CLAUDE.md", ".claude/rules/*.md")
    for rel in sorted(p for p in (out or "").split("\0") if p):
        if rel not in found and is_instruction_file(rel) and os.path.isfile(os.path.join(root, rel)):
            found.append(rel)
    return found


def _resolve(root, path):
    """The file as a path relative to the root, or Refused."""
    if not str(path or "").strip():
        path = "CLAUDE.md"
    rel = facts.relpath(root, path, cwd=os.getcwd())
    inside = False
    if rel and rel != ".":
        real = os.path.realpath(os.path.join(root, rel))
        inside = real.startswith(os.path.realpath(root) + os.sep)
    if not inside:
        raise Refused("that file is outside this project. `once doc` edits only this project's instruction files, "
                      "for example: once doc check --file CLAUDE.md")
    if not is_instruction_file(rel):
        raise Refused("%s is not an instruction file. `once doc` edits only CLAUDE.md, CLAUDE.local.md, AGENTS.md, "
                      "a CLAUDE.md in a subfolder and .claude/rules/*.md. Edit other files the usual way" % _show(root, rel, 80))
    return rel


def _load(root, rel, must_exist=True):
    """(text, lines). text is None when the file does not exist."""
    full = os.path.join(root, rel)
    if not os.path.exists(full):
        if must_exist:
            raise Refused("%s does not exist. To see the instruction files: once doc check" % rel)
        return None, []
    if os.path.isdir(full) or os.path.getsize(full) > MAX_BYTES:
        raise Refused("%s is too large or not a file. Nothing was changed" % rel)
    try:
        with open(full, "rb") as f:
            text = f.read().decode("utf-8")
    except (OSError, UnicodeError):
        raise Refused("%s cannot be read as UTF-8 text. Nothing was changed" % rel)
    return text, split_lines(text)


def _write(root, rel, text):
    full = os.path.join(root, rel)
    folder = os.path.dirname(full)
    os.makedirs(folder, exist_ok=True)
    mode = None
    try:
        mode = os.stat(full).st_mode & 0o7777
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".once-", suffix="~")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, full)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --- what is said back -------------------------------------------------------------------

def _show(root, text, limit=70):
    """A line as it may be printed: one line, short, with no secret in it."""
    clean, _ = secretscan.redact(re.sub(r"\s+", " ", str(text or "")).strip(), root)
    clean = clean or ""
    return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"


def _q(text):
    return shlex.quote(str(text))


def _arg(root, text):
    """A line as an argument in a suggested command. A line with a secret in it is not printed."""
    if secretscan.scan(str(text), root):
        return '"<the exact line>"'
    return _q(text)


def _new_text(root, text, flag, not_secret):
    """The text of a new line, checked. A secret is refused before anything else happens."""
    text = str(text or "")
    if "\n" in text.strip() or "\r" in text.strip():
        raise Refused("%s takes one line. Run the command once for each line" % flag)
    clean, findings = secretscan.redact(text.strip(), root)
    if any(f["kind"] == "secret" for f in findings):
        raise Refused("the new line holds a secret value, and a secret is never written to an instruction file. "
                      "Write the name of the variable instead of the value, then run the same command again")
    if not not_secret:
        odd = secretscan.suspects(clean, root)
        if odd:
            raise Refused("%s looks like a secret value, and a secret is never written to an instruction file. Write the "
                          "name of the variable instead. If it is not a secret, run the same command with --not-secret" % odd[0])
    clean = (clean or "").strip()
    if not norm(clean) or re.fullmatch(r"[-*+]|\d+[.)]", norm(clean)):
        raise Refused("%s is empty. To take a line out: once doc remove --file <path> --line \"<the exact line>\"" % flag)
    if _PLACEHOLDER.search(clean) or re.fullmatch(r"<[^<>]*>", norm(clean)):
        raise Refused("%s is still the example text. Write the real line, with the command that works. Nothing was changed" % flag)
    return clean


_PLACEHOLDER = re.compile(r"<(?:the|a) (?:exact |new |real )?line\b[^<>]*>", re.IGNORECASE)


def _loose(text):
    """A line as it is compared when no line matches exactly: no backticks, no bold, one space."""
    text = norm(text).replace("`", "").replace("**", "")
    return re.sub(r"\s+", " ", text).strip()


def _hits(lines, wanted):
    """(indexes of the lines that match `wanted`, True when the match was loose).

    Exact first. Then loose: the same line without backticks, or a part of a line. A part that is in
    lines outside a protected block and in lines inside one matches only the lines outside it.
    """
    key = norm(wanted)
    hits = [i for i, line in enumerate(lines) if key and norm(line) == key]
    if hits:
        return hits, False
    key = _loose(wanted)
    if len(key) < 4 or not re.search(r"\w", key):
        return [], False
    hits = [i for i, line in enumerate(lines) if _loose(line) == key]
    if not hits:
        hits = [i for i, line in enumerate(lines) if key in _loose(line)]
        locked = protected_lines(lines)
        hits = [i for i in hits if i not in locked] or hits
    return hits, True


def _find(root, rel, lines, wanted, at, verb, tail):
    """The index of the one line that matches `wanted`. Refused for none, for several, and inside a protected block."""
    key = norm(wanted)
    if not key:
        raise Refused("the line to find is empty. Example: %s" % USAGE)
    hits, loose = _hits(lines, wanted)
    if loose and len(hits) > 1 and not at:
        raise Refused("%d lines of %s hold \"%s\". Run the one you mean: %s" % (
            len(hits), rel, _show(root, key, 40), " | ".join(
                "line %d: once doc %s --file %s %s" % (i + 1, verb, _q(rel), tail % _arg(root, norm(lines[i])))
                for i in hits[:5])))
    if at:
        if at - 1 not in hits:
            where = ("it is at line %s" % ", ".join(str(i + 1) for i in hits)) if hits else "no line matches it"
            raise Refused("line %d of %s is not that line (%s). To see the file's problems: once doc check --file %s"
                          % (at, rel, where, _q(rel)))
        hits = [at - 1]
    if not hits:
        raise Refused(_none_message(root, rel, lines, wanted, verb, tail))
    if len(hits) > 1:
        raise Refused("%d lines of %s match (lines %s). Pick one by its number: once doc %s --file %s %s --at %d" % (
            len(hits), rel, ", ".join(str(i + 1) for i in hits), verb, _q(rel), tail % _arg(root, norm(wanted)), hits[-1] + 1))
    if hits[0] in protected_lines(lines):
        raise Refused("line %d of %s is inside a protected block (DO NOT EDIT). It stays as it is. Nothing was changed"
                      % (hits[0] + 1, rel))
    return hits[0]


def _none_message(root, rel, lines, wanted, verb, tail):
    key = norm(wanted)
    pool = {}
    for i, line in enumerate(lines[:5000]):
        if norm(line) and len(line) < 2000:
            pool.setdefault(norm(line), i)
    close = difflib.get_close_matches(key, list(pool), n=1, cutoff=0.6) if len(key) < 2000 else []
    if close and not secretscan.scan(close[0], root):
        return ("no line of %s matches exactly. The closest is line %d. If that is the line: once doc %s --file %s %s"
                % (rel, pool[close[0]] + 1, verb, _q(rel), tail % _q(close[0])))
    return ("no line of %s matches \"%s\" (it may already be changed). To see the file's problems: once doc check --file %s"
            % (rel, _show(root, key, 50), _q(rel)))


# --- undo --------------------------------------------------------------------------------

def _undo_path(root):
    return os.path.join(store.local_dir(root), "doc-undo.json")


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _save_undo(root, rel, before, after, what):
    """Keep the file as it was. Returns False when it cannot be kept (it holds a secret)."""
    folder = store.local_dir(root)
    os.makedirs(folder, exist_ok=True)
    ignore = os.path.join(store.once_dir(root), ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w", encoding="utf-8") as f:
            f.write("local/\n")
    record = {"file": rel, "what": _show(root, what, 120), "when": facts.today(), "after": _hash(after)}
    ok = before is None or not secretscan.has_secret(before, root)
    if ok:
        record["existed"] = before is not None
        record["before"] = before or ""
    else:
        record["unavailable"] = True
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(record, f)
    os.replace(tmp, _undo_path(root))
    return ok


def _finish(root, rel, before, lines, what):
    after = "".join(lines)
    could_undo = _save_undo(root, rel, before, after, what)
    _write(root, rel, after)
    state.mark_capture(root)
    if could_undo:
        return 0, "%s | undo: once doc undo" % what
    return 0, "%s | undo is not available for this edit: the file holds a secret, so its old content was not kept" % what


def cmd_undo(args, root):
    try:
        with open(_undo_path(root), "r", encoding="utf-8") as f:
            record = json.load(f)
        rel = record["file"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused("there is no edit to undo. `once doc undo` takes back the last `once doc` edit only")
    if record.get("unavailable"):
        raise Refused("undo is not available for the last edit of %s: the file held a secret, so its old content "
                      "was not kept. Nothing was changed" % rel)
    if not is_instruction_file(str(rel)):
        raise Refused("the undo record is not usable. Nothing was changed")
    text, _ = _load(root, rel, must_exist=False)
    if text is None or _hash(text) != record.get("after"):
        raise Refused("%s changed after the edit, so undo would lose those changes. Nothing was changed. "
                      "To see the file's problems: once doc check --file %s" % (rel, _q(rel)))
    if record.get("existed"):
        _write(root, rel, record.get("before") or "")
    else:
        os.unlink(os.path.join(root, rel))
    os.unlink(_undo_path(root))
    state.mark_capture(root)
    return 0, "undone in %s: %s. The file is as it was before" % (rel, record.get("what") or "the last edit")


# --- the edits ---------------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused("%s. Example: %s" % (message, USAGE))

    def exit(self, status=0, message=None):
        raise Refused((message or "see: once doc").strip())


def _parser(verb, *flags):
    p = _Parser(prog="once doc " + verb, add_help=False, allow_abbrev=False)
    p.add_argument("--file", default="")
    p.add_argument("--at", type=int, default=0)
    p.add_argument("--not-secret", action="store_true")
    for flag in flags:
        p.add_argument(flag, default=None)
    return p


def cmd_replace(args, root):
    a = _parser("replace", "--old", "--new").parse_args(args)
    if a.old is None or a.new is None:
        raise Refused("replace needs --old and --new. Example: %s" % USAGE)
    new = _new_text(root, a.new, "--new", a.not_secret)
    rel = _resolve(root, a.file)
    before, lines = _load(root, rel)
    if norm(a.old) == norm(new):
        raise Refused("--old and --new are the same line. Nothing was changed")
    there = [i for i, line in enumerate(lines) if norm(line) == norm(new)]
    old_there = any(i not in there for i in _hits(lines, a.old)[0])
    if there and not old_there:
        return 0, "already done: line %d of %s is \"%s\"" % (there[0] + 1, rel, _show(root, new))
    if there:
        raise Refused("the new line is already in %s at line %d. To take the outdated line out: once doc remove --file %s --line %s"
                      % (rel, there[0] + 1, _q(rel), _arg(root, norm(a.old))))
    i = _find(root, rel, lines, a.old, a.at, "replace", "--old %%s --new %s" % _q(new).replace("%", "%%"))
    indent, bullet = _lead(lines[i])
    body = indent + bullet + norm(new) if bullet else indent + new  # the file's own indentation and bullet
    old_shown = _show(root, norm(lines[i]))
    lines[i] = body + _eol(lines[i])
    return _finish(root, rel, before, lines,
                   "replaced line %d of %s: \"%s\" is now \"%s\"" % (i + 1, rel, old_shown, _show(root, new)))


def cmd_remove(args, root):
    a = _parser("remove", "--line").parse_args(args)
    if a.line is None:
        raise Refused('remove needs --line. Example: once doc remove --file CLAUDE.md --line "<the exact line>"')
    rel = _resolve(root, a.file)
    before, lines = _load(root, rel)
    i = _find(root, rel, lines, a.line, a.at, "remove", "--line %s")
    shown = _show(root, norm(lines[i]))
    last_had_eol = bool(_eol(lines[-1]))
    del lines[i]
    if lines and not last_had_eol and i == len(lines):
        lines[-1] = _body(lines[-1])  # the file had no final newline: it still has none
    return _finish(root, rel, before, lines, "removed line %d of %s: \"%s\"" % (i + 1, rel, shown))


def cmd_add(args, root):
    a = _parser("add", "--line", "--after").parse_args(args)
    if a.line is None:
        raise Refused('add needs --line. Example: once doc add --file CLAUDE.md --line "<the line>"')
    new = _new_text(root, a.line, "--line", a.not_secret)
    rel = _resolve(root, a.file)
    before, lines = _load(root, rel, must_exist=False)
    for n, line in enumerate(lines):
        if norm(line) == norm(new):
            raise Refused("that line is already in %s at line %d: \"%s\". Nothing was added. To change it: "
                          "once doc replace --file %s --old %s --new \"<the new line>\""
                          % (rel, n + 1, _show(root, norm(line)), _q(rel), _arg(root, norm(line))))
    locked = protected_lines(lines)
    eol = next((_eol(l) for l in lines if _eol(l)), "\n")
    if a.after is not None:
        anchor = _find_anchor(root, rel, lines, a.after, a.at, new)
        at = anchor + 1
        # After a heading, a blank line and then text: the new line goes with the text.
        if (_body(lines[anchor]).lstrip().startswith("#") and at + 1 < len(lines)
                and not _body(lines[at]).strip() and _body(lines[at + 1]).strip()):
            at += 1
        model = lines[anchor]
        if not _lead(model)[1] and at < len(lines) and _lead(lines[at])[1]:
            model = lines[at]
    else:
        at = len(lines)
        model = next((l for l in reversed(lines) if _body(l).strip()), "")
    if 0 < at < len(lines) and at in locked and (at - 1) in locked and not _is_close(lines, at - 1):
        raise Refused("that place in %s is inside a protected block (DO NOT EDIT). Nothing was added. To add the line "
                      "at the end instead: once doc add --file %s --line %s" % (rel, _q(rel), _q(new)))
    if at == len(lines) and lines and (len(lines) - 1) in locked and not _is_close(lines, len(lines) - 1):
        raise Refused("%s ends inside a protected block (DO NOT EDIT) that is never closed. Nothing was added" % rel)
    indent, bullet = _lead(model) if model else ("", "")
    indent = indent.replace("﻿", "")
    body = indent + new if _has_bullet(new) else indent + bullet + new
    if at == len(lines):
        if lines and not _eol(lines[-1]):
            lines[-1] = lines[-1] + eol   # the file had no final newline: it still has none
            lines.append(body)
        else:
            lines.append(body + eol)
    else:
        lines.insert(at, body + eol)
    return _finish(root, rel, before, lines, "added line %d to %s: \"%s\"" % (at + 1, rel, _show(root, new)))


def _is_close(lines, i):
    return bool(re.match(r"^\s*</[A-Za-z][\w.-]*>\s*$", _body(lines[i])))


def _find_anchor(root, rel, lines, wanted, at, new):
    key = norm(wanted)
    hits = [i for i, line in enumerate(lines) if key and norm(line) == key]
    if at and at - 1 in hits:
        hits = [at - 1]
    tail = "--line %s --after %%s" % _q(new).replace("%", "%%")
    if not hits:
        raise Refused(_none_message(root, rel, lines, wanted, "add", tail))
    if len(hits) > 1:
        raise Refused("%d lines of %s match --after (lines %s). Pick one by its number: once doc add --file %s %s --at %d" % (
            len(hits), rel, ", ".join(str(i + 1) for i in hits), _q(rel), tail % _arg(root, key), hits[-1] + 1))
    return hits[0]


# --- check -------------------------------------------------------------------------------

def cmd_check(args, root):
    """Read-only: duplicate lines and stale lines, each with the command that fixes it."""
    import expire  # here, because expire imports this module for the same reason

    a = _parser("check").parse_args(args)
    files = [_resolve(root, a.file)] if a.file.strip() else instruction_files(root)[:20]
    if not files:
        return 0, "no instruction file in this project yet"
    out = []
    for rel in files:
        try:
            text, lines = _load(root, rel)
        except Refused:
            if a.file.strip():
                raise
            continue
        locked = protected_lines(lines)
        seen, in_fence = {}, False
        for i, line in enumerate(lines):
            if _FENCE.match(line):
                in_fence = not in_fence
                continue
            key = norm(line)
            if in_fence or i in locked or len(key) < 4 or not re.search(r"\w", key):
                continue
            seen.setdefault(key, []).append(i)
        for key, where in seen.items():
            if len(where) > 1:
                out.append("%s: lines %s are the same: \"%s\" | to drop the last one: once doc remove --file %s --line %s --at %d" % (
                    rel, ", ".join(str(i + 1) for i in where), _show(root, key, 60), _q(rel), _arg(root, key), where[-1] + 1))
        try:
            stale = expire.stale_lines(root, rel, text)
        except Exception:
            stale = []
        for found in stale:
            out.append("%s: line %d may be outdated: %s | to fix it: %s" % (rel, found["n"], found["fact"], found["fix"]))
    if not out:
        return 0, "nothing to clean in %s" % ", ".join(files)
    clean = []
    for line in out[:40]:
        text, findings = secretscan.redact(line, root)
        if not any(f["kind"] == "secret" for f in findings):
            clean.append(text)
    return 0, "\n".join(clean) if clean else "nothing to clean in %s" % ", ".join(files)


# --- hooks: a hand edit of an instruction file, and a stale command the person mentions -------------

def _segments(text):
    """The protected blocks of a text, each as its exact bytes."""
    lines = split_lines(text)
    locked = protected_lines(lines)
    out, run = [], []
    for i, line in enumerate(lines):
        if i in locked:
            run.append(line)
        elif run:
            out.append("".join(run))
            run = []
    if run:
        out.append("".join(run))
    return out


def _after_edit(ctx, text):
    """The file text the tool call would leave, or None when it cannot be told."""
    tool, inp = ctx.tool_name, ctx.tool_input
    if tool == "Write":
        content = inp.get("content")
        return content if isinstance(content, str) else None
    edits = inp.get("edits") if tool == "MultiEdit" else [inp]
    if not isinstance(edits, list):
        return None
    for e in edits:
        old, new = (e or {}).get("old_string"), (e or {}).get("new_string")
        if not isinstance(old, str) or not isinstance(new, str) or not old or old not in text:
            return None   # the tool will refuse this one itself
        text = text.replace(old, new) if (e or {}).get("replace_all") else text.replace(old, new, 1)
    return text


PROTECTED_MESSAGE = (
    "once: that change reaches a protected block (DO NOT EDIT) in %s. The block stays byte for byte as it is, even when a "
    "line inside it is outdated. Nothing was changed. Put the new fact in the store: "
    'once add "<the fact>" --why "<the reason as said>" --paths %s'
)


def on_pre_tool(ctx):
    """A hand edit of an instruction file: never inside a protected block, and not a way to keep a fact."""
    tool = ctx.tool_name
    try:
        if tool in ("Edit", "Write", "MultiEdit"):
            target = ctx.tool_input.get("file_path")
            if not isinstance(target, str) or not target.strip():
                return None
            rel = facts.relpath(ctx.root, target, cwd=ctx.cwd)
            if not rel or not is_instruction_file(rel):
                return None
            try:
                with open(os.path.join(ctx.root, rel), "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
                    text = f.read(MAX_BYTES)
            except OSError:
                return None
            after = _after_edit(ctx, text)
            if after is not None and _segments(after) != _segments(text):
                return {"deny": PROTECTED_MESSAGE % (rel, shlex.quote(rel))}
            second = _second_line(ctx, rel, text, after)
            if second:
                return {"deny": second}
            return {"context": (
                "once: %s is an instruction file. Do not edit it to remember something: that goes in the store (once add). "
                "If the person said a line in it is wrong or outdated, change only that line: "
                'once doc replace --file %s --old "<the exact line>" --new "<the new line>", then record the fact.'
                % (rel, shlex.quote(rel)) + _stale_note(ctx.root, rel, text))}
        if tool == "Bash":
            second = _shell_second_line(ctx, ctx.tool_input.get("command"))
            if second:
                return {"deny": second}
            import gate
            act = gate._action(ctx)
            for write in (act.writes if act else []):
                rel = write[1]
                if is_instruction_file(rel) and os.path.isfile(os.path.join(ctx.root, rel)):
                    with open(os.path.join(ctx.root, rel), "r", encoding="utf-8", errors="replace") as f:
                        if protected_lines(split_lines(f.read(MAX_BYTES))):
                            return {"deny": PROTECTED_MESSAGE % (rel, shlex.quote(rel)) +
                                    ". To change another line of it: once doc replace --file %s --old \"<line>\" "
                                    "--new \"<line>\"" % shlex.quote(rel)}
    except Exception:
        return None
    return None


def _stale_note(root, rel, text):
    try:
        import expire
        found = expire.stale_lines(root, rel, text)[:3]
    except Exception:
        return ""
    return "".join(" Line %d is outdated: %s. To fix it: %s" % (f["n"], f["fact"], f["fix"]) for f in found)


_COMPLAINT = re.compile(r"outdated|out of date|wrong|stale|\bdead\b|does not exist|doesn't exist|doesnt exist|not exist|"
                        r"no longer|not true|isn't true|broken|incorrect|obsolete|\bfail(?:s|ed|ing)?\b|no such|missing|"
                        r"not found|not work|n't work|can't find|cannot find|instead|renamed|removed|anymore|any more",
                        re.IGNORECASE)
_ABOUT_FILE = re.compile(r"claude\.md|agents\.md|instruction|rules file|\bthe line\b|\bthat line\b|\bthis line\b", re.IGNORECASE)


def _scripts(root):
    """The package scripts and make targets that exist, so a dead line can be given a command that works."""
    out = []
    try:
        with open(os.path.join(root, "package.json"), "r", encoding="utf-8") as f:
            scripts = json.load(f).get("scripts")
        if isinstance(scripts, dict):
            out += ["npm run %s" % k for k in list(scripts)[:12]]
    except (OSError, ValueError, AttributeError):
        pass
    try:
        with open(os.path.join(root, "Makefile"), "r", encoding="utf-8", errors="replace") as f:
            out += ["make %s" % t for t in re.findall(r"^([A-Za-z][\w.-]*):(?!=)", f.read(MAX_BYTES), re.MULTILINE)[:12]]
    except OSError:
        pass
    return out


def _dead_lines(root, files=None):
    """Stale lines of the instruction files: dicts with file, n, cmd, fact, fix."""
    import expire
    out = []
    for rel in (files or instruction_files(root))[:6]:
        try:
            text, _ = _load(root, rel)
            for f in expire.stale_lines(root, rel, text):
                m = re.search(r"it runs `([^`]+)`", f["fact"])
                out.append(dict(f, cmd=m.group(1) if m else ""))
        except Exception:
            continue
    return out


# --- a dead line: found from what the person says or from a command that fails, then held until it is fixed -------
#
# A dead line is kept in session state as {file, old, new, cmd, tool, name, said, fires}: `old` is the line as
# `once doc` matches it, `new` the line to put there when the code can tell it (else ""). Each hook that sees one
# gives the model the whole command, with the real old line from the file. Stop holds the turn at most twice
# for a line the person said is wrong, while it is still in the file.

_TOOL = re.compile(r"(?<![\w/.-])((?:npm|pnpm|yarn|bun) run|npm|pnpm|yarn|bun|make|just)[ \t]+([A-Za-z0-9][\w:.\-]*\w|[A-Za-z0-9])")
_SPAN = re.compile(r"`([^`\n]{4,200})`")
_VERSION = re.compile(r"(?<![\w.])\d+(?:\.\d+)+(?![\w])(?!\.\d)")
_NAMED_VERSION = re.compile(r"(?<![\w'’])([A-Za-z][\w+#-]*)[ \t]+v?(\d+(?:\.\d+)*)(?![\w])(?!\.\d)")
_CUE = re.compile(r"\b(?:now|need|needs|should|must|use|it's|its|is|upgraded?|moved|switched|bump(?:ed)?|requires?)\b",
                  re.IGNORECASE)
_NOT_A_NAME = {"need", "needs", "is", "to", "at", "on", "use", "be", "now", "version", "we", "it", "its", "and", "or", "than",
               "from", "with", "of", "the", "a", "an", "are", "was", "more", "less", "least", "about", "v", "on", "in",
               "only", "just", "have", "has", "run", "make", "requires", "require", "upgrade", "line", "lines", "not",
               "but", "for", "into", "onto", "under", "over", "above", "below", "since", "until", "say", "says", "said"}
_MISSING = re.compile(r"missing script|no rule to make target|command not found|not found|unknown command|unknown script|"
                      r"no such|does not exist|unknown target|is not a task", re.IGNORECASE)
_NEW_HOLE = '"<the line with the command that works>"'
MAX_FIRES = 2


def _files(root):
    """[(rel, lines, protected indexes)] of the instruction files."""
    out = []
    for rel in instruction_files(root)[:6]:
        try:
            _, lines = _load(root, rel)
        except Refused:
            continue
        out.append((rel, lines, protected_lines(lines)))
    return out


def _line_cmds(body):
    """The commands a line names: [{cmd, tool, name}]. A `span` that is no package or make command has no tool."""
    out, seen = [], set()
    for m in _TOOL.finditer(body):
        out.append({"cmd": m.group(0), "tool": m.group(1), "name": m.group(2)})
        seen.add(m.group(0))
    for m in _SPAN.finditer(body):
        span = m.group(1).strip()
        if len(span) >= 4 and not any(s in span for s in seen):
            out.append({"cmd": span, "tool": "", "name": ""})
    return out


def _named(cmd, text):
    return bool(re.search(r"(?<![\w:./-])" + re.escape(cmd) + r"(?![\w:/-])", text or ""))


def _related(a, b):
    """Two script or target names for the same job: docs and build:docs, typecheck and type-check."""
    a, b = str(a).lower(), str(b).lower()
    if a == b:
        return False
    ja, jb = re.sub(r"[^a-z0-9]", "", a), re.sub(r"[^a-z0-9]", "", b)
    if ja == jb:
        return True
    ta = set(t for t in re.split(r"[^a-z0-9]+", a) if len(t) >= 3)
    tb = set(t for t in re.split(r"[^a-z0-9]+", b) if len(t) >= 3)
    if ta & tb:
        return True
    short, long_ = sorted((ja, jb), key=len)
    return len(short) >= 4 and short in long_


def _existing(root, tool):
    """The package scripts or make targets a command of this tool can run here."""
    family = tool.split()[0]
    prefix = "make " if family == "make" else "npm run "
    return [s[len(prefix):] for s in _scripts(root) if s.startswith(prefix)]


def _replacement(root, c, text):
    """The command that should take the dead one's place: named in `text`, or the one related script here."""
    if not c.get("tool"):
        return ""
    family = c["tool"].split()[0]
    for m in _TOOL.finditer(text or ""):
        if m.group(1).split()[0] == family and m.group(2) != c["name"]:
            return "%s %s" % (c["tool"], m.group(2))
    near = [n for n in _existing(root, c["tool"]) if _related(n, c["name"])]
    return "%s %s" % (c["tool"], near[0]) if len(near) == 1 else ""


def _item(root, rel, lines, i, c, text, said):
    old = norm(lines[i])
    new = _replacement(root, c, text)
    return {"file": rel, "old": old, "new": old.replace(c["cmd"], new, 1) if new else "", "cmd": c["cmd"],
            "tool": c["tool"], "name": c["name"], "said": said, "fires": 0}


def _version_items(root, files, prompt):
    """The person gives a new version ("we need 3.9 now"): the one line with the old version, and the line with the new."""
    if not (_COMPLAINT.search(prompt) or _CUE.search(prompt)):
        return []
    wanted = []
    for m in _NAMED_VERSION.finditer(prompt):
        if m.group(1).lower() not in _NOT_A_NAME and len(m.group(1)) > 1:
            wanted.append((m.group(1), m.group(2)))
    wanted += [("", m.group(0)) for m in _VERSION.finditer(prompt)]   # no name: matched by its shape
    written = set()
    for _, lines, locked in files:
        for i, line in enumerate(lines):
            if i not in locked:
                written.update(re.findall(r"\d+(?:\.\d+)+", _body(line)))
    words = set(w.lower() for w in re.findall(r"[A-Za-z][\w+#-]{2,}", prompt))
    for word, ver in wanted[:6]:
        if not word and ver in written:
            continue   # the old version the person quotes, not the new one
        cands = []
        for rel, lines, locked in files:
            for i, line in enumerate(lines):
                body = _body(line)
                if i in locked or not body.strip():
                    continue
                if word:
                    found = [v for v in re.finditer(r"(?<![\w])%s[ \t]+v?(\d+(?:\.\d+)*)(?![\w])(?!\.\d)" % re.escape(word),
                                                    body, re.IGNORECASE)]
                    olds = [v.group(1) for v in found]
                else:
                    olds = [v.group(0) for v in _VERSION.finditer(body) if v.group(0).count(".") == ver.count(".")]
                if not olds or ver in olds or ver in re.findall(r"\d+(?:\.\d+)*", body):
                    continue
                cands.append((rel, lines, i, olds[0]))
        if len(cands) > 1:   # the line that shares a word with the message, then the one with the same major version
            cands = [c for c in cands if words & set(w.lower() for w in re.findall(r"[A-Za-z][\w+#-]{2,}",
                                                                                     _body(c[1][c[2]])))] or cands
        if len(cands) > 1:
            cands = [c for c in cands if c[3].split(".")[0] == ver.split(".")[0]] or cands
        if len(cands) != 1:
            continue
        rel, lines, i, old_ver = cands[0]
        old = norm(lines[i])
        new = re.sub(r"(?<![\w.])%s(?![\w])(?!\.\d)" % re.escape(old_ver), ver, old, count=1)
        if new != old:
            return [{"file": rel, "old": old, "new": new, "cmd": "", "tool": "", "name": "", "said": True, "fires": 0}]
    return []


def _stale_items(root, files, prompt):
    """The person says a line of an instruction file is wrong without naming its command: the dead ones that fit."""
    dead = []
    for rel, lines, locked in files:
        for i, line in enumerate(lines):
            if i in locked:
                continue
            for c in _line_cmds(_body(line)):
                if c["tool"] and (" run" in c["tool"] or c["tool"] == "make"):
                    have = _existing(root, c["tool"])
                    if have and c["name"] not in have:
                        dead.append((rel, lines, i, c))
                        break
    if not dead:
        return []
    asked = [m for m in _TOOL.finditer(prompt)]
    pick = [d for d in dead if any(m.group(1).split()[0] == d[3]["tool"].split()[0] and _related(m.group(2), d[3]["name"])
                                   for m in asked)]
    if not pick:
        words = set(w.lower() for w in re.findall(r"[A-Za-z][\w-]{2,}", prompt))
        pick = [d for d in dead if words & set(t for t in re.split(r"[^a-z0-9]+", d[3]["name"].lower()) if len(t) >= 3)]
    return [_item(root, rel, lines, i, c, prompt, True) for rel, lines, i, c in (pick or dead)[:3]]


def _said(root, prompt):
    """The dead lines the person's message points at."""
    files = _files(root)
    found = []
    if _COMPLAINT.search(prompt):
        for rel, lines, locked in files:
            for i, line in enumerate(lines):
                if i in locked:
                    continue
                for c in _line_cmds(_body(line)):
                    if _named(c["cmd"], prompt):
                        found.append(_item(root, rel, lines, i, c, prompt, True))
                        break
    if not found:
        found = _version_items(root, files, prompt)
    if not found and _COMPLAINT.search(prompt) and _ABOUT_FILE.search(prompt):
        found = _stale_items(root, files, prompt)
    return found[:3]


def _pending(ctx):
    items = ctx.st.get("doc_dead")
    if not isinstance(items, list):
        return []
    return [x for x in items if isinstance(x, dict) and isinstance(x.get("file"), str) and isinstance(x.get("old"), str)]


def _remember(ctx, found):
    items = _pending(ctx)
    for f in found:
        same = next((x for x in items if x["file"] == f["file"] and x["old"] == f["old"]), None)
        if same is None:
            items.append(f)
            continue
        same["said"] = bool(same.get("said") or f.get("said"))
        if f.get("new"):
            same["new"] = f["new"]
    ctx.st.set("doc_dead", items[-6:])


def _where(root, item):
    """(line index of the dead line, line index of its new line), each None when not in the file."""
    try:
        _, lines = _load(root, item["file"])
    except Refused:
        return None, None
    locked = protected_lines(lines)
    old = next((i for i, l in enumerate(lines) if i not in locked and norm(l) == item["old"]), None)
    new = next((i for i, l in enumerate(lines) if item.get("new") and norm(l) == item["new"]), None)
    return old, new


def _command(root, item, new_at=None, new=None):
    """The whole command that fixes the dead line: replace it, or take it out when the new line is already there."""
    rel = _q(item["file"])
    if new_at is not None:
        return "once doc remove --file %s --line %s" % (rel, _arg(root, item["old"]))
    new = new or item.get("new")
    return "once doc replace --file %s --old %s --new %s" % (rel, _arg(root, item["old"]), _q(new) if new else _NEW_HOLE)


def _have(root, items):
    """What to say when the new line is not known: the commands that exist here."""
    if all(x.get("new") for x in items):
        return ""
    have = _scripts(root)
    return (" Commands that exist here: %s. Put the one that works in --new." % ", ".join(have[:10])) if have else ""


def on_prompt(ctx):
    """The person says an instruction line is wrong: the model gets the one command that fixes it, in this turn."""
    prompt = str(ctx.data.get("prompt") or "")
    if not prompt or len(prompt) > 4000:
        return None
    try:
        found = _said(ctx.root, prompt)
        if not found:
            return None
        _remember(ctx, found)
        lines = ["once: the person says an instruction line is wrong. In this turn, before you answer, change that line "
                 "and only that line, with the command below (this goes before any note that says to change nothing). "
                 "Do not edit the file by hand and do not add a second line. Then record the fact with once add.%s"
                 % _have(ctx.root, found)]
        for f in found:
            at = _where(ctx.root, f)[0]
            lines.append("line %d of %s, \"%s\": %s" % ((at or 0) + 1, f["file"], _show(ctx.root, f["old"], 60),
                                                       _command(ctx.root, f)))
        return {"context": "\n".join(lines)}
    except Exception:
        return None


def stop_request(ctx):
    """Kept for the stop net of capture.py. The dead line is held by on_stop here, so this asks nothing."""
    return None


def _repeat():
    try:
        import capture
        return capture.REPEAT
    except Exception:
        return "Check by once, not an error: give your complete previous answer again in full."


def on_stop(ctx):
    """The person said a line is wrong, and it is still in the file: hold the turn, at most twice for that line."""
    try:
        if ctx.agent_id or ctx.permission_mode == "plan":
            return None
        items = _pending(ctx)
        if not items:
            return None
        keep, ask = [], None
        for item in items:
            old_at, new_at = _where(ctx.root, item)
            if old_at is None:
                continue   # fixed, or taken out
            keep.append(item)
            fires = item.get("fires") if isinstance(item.get("fires"), int) else MAX_FIRES
            if ask is None and item.get("said") and fires < MAX_FIRES:
                item["fires"] = fires + 1
                ask = ("the person said line %d of %s is wrong, and it is still there. Change only that line.%s Run now: %s"
                       % (old_at + 1, item["file"], _have(ctx.root, [item]), _command(ctx.root, item, new_at)))
        ctx.st.set("doc_dead", keep)
        if not ask:
            return None
        state.turn(ctx.st)["continued"] = True   # the stop net of capture.py does not ask again at this stop
        return {"block": "%s Before that: %s" % (_repeat(), ask)}
    except Exception:
        return None


def on_tool_failure(ctx):
    """A command that an instruction line names fails because the project does not have it: that line is dead."""
    try:
        if ctx.tool_name != "Bash":
            return None
        command, error = ctx.tool_input.get("command"), ctx.data.get("error")
        if not isinstance(command, str) or not isinstance(error, str) or not _MISSING.search(error):
            return None
        found = []
        for rel, lines, locked in _files(ctx.root):
            for i, line in enumerate(lines):
                if i in locked:
                    continue
                for c in _line_cmds(_body(line)):
                    if c["tool"] and _named(c["cmd"], command) and c["name"] in error:
                        found.append(_item(ctx.root, rel, lines, i, c, "", False))
                        break
        if not found:
            return None
        found = found[:2]
        _remember(ctx, found)
        return {"context": "\n".join(
            "once: `%s` failed, and line %d of %s says to run it. Fix that line, and only that line.%s Run: %s"
            % (f["cmd"], _where(ctx.root, f)[0] + 1, f["file"], _have(ctx.root, [f]), _command(ctx.root, f)) for f in found)}
    except Exception:
        return None


def on_post_tool(ctx):
    """After an edit or a command: forget a dead line that is gone, and say what is left to do with one that is not."""
    try:
        if ctx.tool_name not in ("Edit", "Write", "MultiEdit", "Bash"):
            return None
        items = _pending(ctx)
        if not items:
            return None
        command = ctx.tool_input.get("command") if ctx.tool_name == "Bash" else ""
        keep, notes = [], []
        for item in items:
            old_at, new_at = _where(ctx.root, item)
            if old_at is None:
                continue
            keep.append(item)
            if new_at is not None:
                notes.append("once: %s now holds the old line %d and the new line %d. Take the old one out: %s"
                             % (item["file"], old_at + 1, new_at + 1, _command(ctx.root, item, new_at)))
            elif not item.get("new") and item.get("tool") and isinstance(command, str):
                family = item["tool"].split()[0]
                for m in _TOOL.finditer(command):
                    if m.group(1).split()[0] == family and _related(m.group(2), item["name"]):
                        item["new"] = item["old"].replace(item["cmd"], "%s %s" % (item["tool"], m.group(2)), 1)
                        notes.append("once: `%s %s` works, so line %d of %s should say it. Change only that line: %s"
                                     % (item["tool"], m.group(2), old_at + 1, item["file"], _command(ctx.root, item)))
                        break
        ctx.st.set("doc_dead", keep)
        return {"context": "\n".join(notes)} if notes else None
    except Exception:
        return None


def _second_line(ctx, rel, before, after):
    """The deny text for an edit that keeps a dead line and adds another line like it, or None."""
    items = [x for x in _pending(ctx) if x["file"] == rel]
    if not items or after is None:
        return None
    lines = split_lines(after)
    locked = protected_lines(lines)
    count = {}
    for line in split_lines(before):
        count[norm(line)] = count.get(norm(line), 0) + 1
    added = []
    for line in lines:
        key = norm(line)
        if count.get(key):
            count[key] -= 1
        elif key:
            added.append(key)
    for item in items:
        at = next((i for i, l in enumerate(lines) if i not in locked and norm(l) == item["old"]), None)
        if at is None:
            continue
        like = [a for a in added if a == item.get("new") or difflib.SequenceMatcher(None, a, item["old"]).ratio() >= 0.5]
        if like:
            return ("once: line %d of %s is the outdated line, and this edit keeps it and adds another. Replace it "
                    "instead, and change nothing else: %s" % (at + 1, rel, _command(ctx.root, item, new=item.get("new") or like[0])))
    return None


def _shell_second_line(ctx, command):
    """The deny text for `once doc add` or an append (>>, tee -a) to a file that still holds a dead line, or None."""
    items = _pending(ctx)
    if not items or not isinstance(command, str):
        return None
    targets = []
    try:
        import hooks
        found = hooks.once_calls(command)
    except Exception:
        found = None
    for args in (found[0] if found else []):
        if args[:2] == ["doc", "add"]:
            try:
                a = _parser("add", "--line", "--after").parse_args(args[2:])
            except Refused:
                continue
            targets.append((a.file or "CLAUDE.md", a.line))
    for m in re.finditer(r"(?:>>|\btee\s+(?:-a|--append)\s+)\s*['\"]?([^\s'\";|&<>]+)", command):
        targets.append((m.group(1), None))
    for path, line in targets:
        rel = facts.relpath(ctx.root, path, cwd=ctx.cwd)
        for item in items:
            if item["file"] != rel:
                continue
            at = _where(ctx.root, item)[0]
            if at is not None:
                return ("once: line %d of %s is the outdated line. Adding a line leaves it there. Replace it instead, "
                        "and change nothing else: %s" % (at + 1, rel, _command(ctx.root, item, new=item.get("new") or line)))
    return None


COMMANDS = {"replace": cmd_replace, "remove": cmd_remove, "add": cmd_add, "undo": cmd_undo, "check": cmd_check}


def cli(args, root):
    """`once doc ...`. Returns (exit code, text). Raises store.Refused to refuse."""
    args = list(args or [])
    if not args or args[0] not in COMMANDS:
        raise Refused("`once doc` needs one of: replace, remove, add, undo, check. Example: %s" % USAGE)
    return COMMANDS[args[0]](args[1:], root)
