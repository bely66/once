"""The gate: a rule that keeps getting broken becomes a block.

    on_pre_tool(ctx)    PreToolUse: remind, count a break, or deny
    on_post_tool(ctx)   PostToolUse: use up a one-time override once its action worked
    cli_strike / cli_block / cli_override / cli_unblock    the `once` commands

When a rule becomes a block
---------------------------
A rule is never denied on its first break. Every break is one line in the
entry's `strikes`. A rule with a pattern becomes `blocking` at two strikes:

    the hook saw a break            one strike, at most one per session and entry
    the person said it was broken   one strike (`once strike`)
    `once strike` gives a pattern that an action of this session already matches
                                    one more strike: the hook saw it, before the pattern existed
    `once strike --new`             two strikes: broken before it was written down, then stated
    `once block`                    blocking at once

The action that makes the second strike still runs. The deny holds from the
next attempt, in every permission mode and inside subagents. `once unblock`
puts the rule back to live and starts the count again.

Only facts are decided here: a path, a command word, a count. What the rule
is, and which patterns express it, comes from the model through the command.
Any error or doubt means: allow, say nothing.

Session state keys (hashes and ids only, never text):
    gate_recent   the last actions of this session, each a list of short hashes
    gate_struck   ids of the entries the hook already counted in this session
    gate_ov       ids of blocking entries whose one-time override is in use
Project state key:
    gate_sid      the session that last ran a `once` command, so the command can read that session's hashes
"""
import argparse
import json
import os
import re
import shlex
import tempfile

import cmdparse
import facts
import secretscan
import state
import store
from store import Refused

FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
RECENT_ACTIONS = 40     # actions remembered per session
ACTION_FEATURES = 40    # hashes kept per action

def own_message(entry_id="<id>"):
    return (
        "once: files in .once/ are this project's memory and are changed only through the `once` command, never "
        "by hand. Only the person lifts a block. When they say a blocked action is fine this one time, run: "
        "once override %s, and they confirm with yes or no (or type: approve override %s). To change a rule: once add \"<new text>\" --replaces "
        "<id>. To end one: once end <id> --why \"...\"." % (entry_id, entry_id)
    )


OWN_MESSAGE = own_message()


# --- the action about to run -------------------------------------------------------------------

class Action(object):
    """What a tool call is about to do, as facts."""

    def __init__(self, tool):
        self.tool = tool
        self.writes = []    # (kind, relative path, from a shell word)
        self.cmds = []      # (Norm, base folder or None, Simple)
        self.restores = []  # relative paths git puts back as committed. Only the store itself is guarded from this
        self.once = False   # the call runs the plugin's own command


def _short(text, limit=100):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _base(ctx, cwd):
    if cwd is None:
        return None
    if cwd == "":
        return ctx.cwd
    return cwd if os.path.isabs(cwd) else os.path.join(ctx.cwd, cwd)


def _rel(ctx, base, word):
    """A path as written, relative to the project root. None when unknown or outside the project."""
    word = str(word or "")
    if not word or "$" in word or "\x01" in word or "\x00" in word:
        return None
    if base is None and not (os.path.isabs(word) or word.startswith("~")):
        return None
    return facts.relpath(ctx.root, word, cwd=base or ctx.root)


def _under(rel, name):
    return ("/".join([rel, name]) if rel != "." else name)


def _action(ctx):
    tool = ctx.tool_name
    if tool in FILE_TOOLS:
        target = ctx.tool_input.get("file_path") or ctx.tool_input.get("notebook_path")
        if not isinstance(target, str) or not target.strip():
            return None
        act = Action(tool)
        rel = _rel(ctx, ctx.cwd, target)
        if rel:
            act.writes.append(("w", rel, False))
        return act
    if tool != "Bash":
        return None
    command = ctx.tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    act = Action(tool)
    for simple in cmdparse.parse(command):
        base = _base(ctx, simple.cwd)
        n = cmdparse.of(simple)
        if n is not None:
            if n.prog == "once":
                act.once = True
            else:
                act.cmds.append((n, base, simple))
        for kind, path, sources in cmdparse.writes(simple):
            rel = _rel(ctx, base, path)
            if not rel:
                continue
            full = os.path.join(ctx.root, rel)
            if kind == "into":
                if os.path.isdir(full):
                    for src in sources or []:
                        act.writes.append(("w", _under(rel, os.path.basename(str(src).rstrip("/"))), True))
                else:
                    act.writes.append(("w", rel, True))
            elif kind == "co":
                if os.path.lexists(full):
                    continue   # the first word is a file: every word is put back as committed
                for src in sources or []:
                    src_rel = _rel(ctx, base, src)
                    if src_rel:
                        act.writes.append(("w", src_rel, True))
            elif kind == "restore":
                act.restores.append(rel)   # putting the committed version back is not a write to a protected file
            elif kind == "w":
                if not os.path.isdir(full):   # a redirect onto a folder writes nothing: `echo a -> some/folder`
                    act.writes.append(("w", rel, True))
            elif kind == "tree":
                act.writes.append(("w", rel, True))
            else:
                act.writes.append((kind, rel, True))
    return act


def _touches_store(act):
    """None, or the id of the entry file the action would change ("<id>" when it is not one entry file)."""
    found = None
    for rel in [w[1] for w in act.writes] + act.restores:
        pp = cmdparse.parts(rel)
        if pp and pp[:2] == [".git", "once"]:   # the second copy (mirror.py)
            found = "<id>"
        if pp and pp[0] == ".once":
            if len(pp) == 3 and pp[1] == "entries" and pp[2].endswith(".md") and not cmdparse.has_glob(pp[2]):
                return pp[2][:-3]
            found = "<id>"
    return found


def _cleanup(ctx, act):
    """A deny text when a git cleanup would remove entries that are not committed yet. Else None."""
    for n, base, simple in act.cmds:
        if n.prog != "git" or not n.pos or any(".once" in str(w) for w in simple.words):
            continue
        sub, rest = n.pos[0], n.pos[1:]
        if sub == "clean":
            risky = ("-f" in n.atoms or "--force" in n.atoms) and not ("-n" in n.atoms or "--dry-run" in n.atoms)
            risky = risky and (not rest or any(p.rstrip("/") in (".", "*") for p in rest))
            instead = "add: -e .once"
        elif sub == "stash":
            risky = (not rest or rest[0] in ("push", "save")) and bool(
                n.atoms & {"-u", "--include-untracked", "-a", "--all"}) and "--" not in simple.words
            instead = "use: git stash push -u -- . ':!.once'"
        else:
            continue
        if not risky or (base is not None and facts.relpath(ctx.root, base) is None):
            continue
        if (facts.git(ctx.root, "ls-files", "--others", "--", ".once/entries") or "").strip():
            return ("once: this would also remove the project's memory in .once/, which is not committed yet. "
                    "Run the same command and leave it out: %s" % instead)
    return None


# --- does an entry's pattern match the action? ---------------------------------------------------

def _exists(root, rel, shell):
    """A write counts when the file is there. Making a new file is not a change to a protected one."""
    if os.path.lexists(os.path.join(root, rel)):
        return True
    return shell and ("*" in rel or "?" in rel)   # a shell glob stands for files that are there


def _path_hit(root, globs, write):
    kind, rel, shell = write
    if not _exists(root, rel, shell):
        return None
    globby = shell and ("*" in rel or "?" in rel) and not os.path.lexists(os.path.join(root, rel))
    rp = cmdparse.parts(rel)
    for glob in globs:
        if cmdparse.path_match(glob, rel):
            return glob
        if globby and not cmdparse.has_glob(glob) and cmdparse.path_match(rel, glob):
            return glob
        if kind == "rm" and rp is not None:   # removing a folder removes the protected files under it
            lit, _ = cmdparse.literal_prefix(glob)
            if lit and len(rp) < len(lit) and lit[:len(rp)] == rp and os.path.lexists(os.path.join(root, *lit)):
                return glob
    return None


def _patterns(texts):
    out = []
    for text in texts or []:
        p = cmdparse.pattern(text)
        if p is not None:
            out.append((text, p))
    return out


def _allowed_way(entry):
    """Commands named in the rule's allowed way. They are never blocked, when run exactly as written."""
    text = str(entry.get("allowed") or "")
    out = []
    for piece in re.findall(r"`([^`]+)`", text) + [text]:
        p = cmdparse.pattern(piece)
        if p is not None:
            out.append(p)
    return out


def _in_scope(ctx, globs, base, n):
    """block_cmds of a rule with paths apply only there: the command runs in such a folder or names such a path."""
    if base is not None:
        folder = facts.relpath(ctx.root, base)
        if folder is not None:
            fp = cmdparse.parts(folder) or []
            probe = "/".join(fp + ["_"])
            for glob in globs:
                if fp and cmdparse.path_match(glob, folder):
                    return True
                if cmdparse.path_match(glob, probe):
                    return True
                lit, _ = cmdparse.literal_prefix(glob)
                if lit and fp[:len(lit)] == lit:
                    return True
    for word in (n.pos + n.values)[:16]:
        rel = _rel(ctx, base, word)
        if rel and rel != "." and any(cmdparse.path_match(glob, rel) for glob in globs):
            return True
    return False


def _hit(ctx, entry, act):
    """A short label of what matched, or None."""
    globs = entry.get("block_paths") or []
    if globs:
        for write in act.writes:
            if _path_hit(ctx.root, globs, write):
                return "%s %s" % (act.tool, write[1])
    blocked = _patterns(entry.get("block_cmds"))
    if blocked and act.cmds:
        allow = _patterns(entry.get("allow_cmds"))
        own_way = _allowed_way(entry)
        scope = entry.get("paths") or []
        for n, base, _ in act.cmds:
            if any(cmdparse.match(p, n) for _, p in allow):
                continue
            if any(cmdparse.same(p, n) for p in own_way):
                continue
            for _, p in blocked:
                if cmdparse.match(p, n):
                    if scope and not _in_scope(ctx, scope, base, n):
                        continue
                    return "%s %s" % (act.tool, _short(" ".join([n.prog] + n.pos[:4] + n.flags[:4]), 80))
    return None


# --- the count ------------------------------------------------------------------------------------

_UNBLOCKED = re.compile(r"^\d{4}-\d{2}-\d{2} unblocked\b")


def strike_count(entry):
    """Strikes since the rule was last unblocked."""
    n = 0
    for line in entry.get("strikes") or []:
        if _UNBLOCKED.match(str(line)):
            n = 0
        else:
            n += 1
    return n


def has_pattern(entry):
    return bool(entry.get("block_paths") or entry.get("block_cmds"))


def _apply_table(entry):
    """Live, with a pattern, two strikes: blocking. Returns True when the state changed."""
    if entry.get("state") == "live" and has_pattern(entry) and strike_count(entry) >= 2:
        entry["state"] = "blocking"
        return True
    return False


def _about(entry):
    text = '"%s" Said by %s on %s. Why: %s.' % (
        _short(entry.get("what"), 240), entry.get("who") or "the person", entry.get("when") or "?",
        _short(entry.get("why") or "not stated", 200))
    if entry.get("until"):
        text += " It holds until %s." % entry["until"]
    return text


def _deny_text(entry):
    allowed = _short(entry.get("allowed"), 300) or "not stated, ask the person"
    return (
        "once: blocked by a rule of this project. Rule: %s Allowed way: %s. Use that, or tell the person. "
        "Only if the person then says it is fine this one time, run: once override %s. They lift it by typing exactly: approve override %s"
        % (_about(entry), allowed, entry["id"], entry["id"])
    )


def _remind_text(entry, counted, became):
    text = "once: this action breaks a rule of this project. Rule: %s" % _about(entry)
    if entry.get("allowed"):
        text += " Allowed way: %s." % _short(entry["allowed"], 300)
    if became:
        text += " It was let through this time. The rule is now a block: the next attempt will be denied."
    elif counted:
        text += " It was let through and counted as a break. The next break makes the rule a block."
    else:
        text += " It was let through."
    return text


# --- one-time overrides, in .once/local/ ----------------------------------------------------------

def _overrides_path(root):
    return os.path.join(store.local_dir(root), "overrides.json")


def _read_overrides(root):
    try:
        with open(_overrides_path(root), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_overrides(root, data):
    folder = store.local_dir(root)
    os.makedirs(folder, exist_ok=True)
    ignore = os.path.join(store.once_dir(root), ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w", encoding="utf-8") as f:
            f.write("local/\n")
    text, _ = secretscan.redact(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), root)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text or "{}")
        os.replace(tmp, _overrides_path(root))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --- what this session already did, as hashes ----------------------------------------------------

def _hh(text):
    return state.h(text)[:10]


def _cmd_features(n):
    out = [_hh("P|" + n.prog)]
    if cmdparse.dry_run(n):
        out.append(_hh("D|" + n.prog))
    if n.pos:
        out.append(_hh("S|%s|%s" % (n.prog, n.pos[0])))
    for word in n.pos[:12]:
        out.append(_hh("W|%s|%s" % (n.prog, word)))
    for atom in sorted(n.atoms)[:16]:
        out.append(_hh("F|%s|%s" % (n.prog, atom)))
    return out


def _suffixes(name):
    """`types.gen.ts` -> [".gen.ts", ".ts"]"""
    out = []
    start = 1
    while len(out) < 3:
        k = name.find(".", start)
        if k < 0:
            break
        out.append(name[k:])
        start = k + 1
    return out


def _write_features(rel, kind):
    pp = cmdparse.parts(rel) or []
    if not pp:
        return []
    out = [_hh("p|" + "/".join(pp))]
    if kind == "rm":
        out.append(_hh("d|" + "/".join(pp)))
    exts = _suffixes(pp[-1])
    for k in range(len(pp) - 1, -1, -1):
        folder = "/".join(pp[:k])
        out.append(_hh("d|" + folder))
        for ext in exts:
            out.append(_hh("x|%s|%s" % (folder, ext)))
    return out


def _remember(ctx, act):
    recent = ctx.st.get("gate_recent")
    if not isinstance(recent, list):
        recent = []
    for n, _, _ in act.cmds[:12]:
        recent.append(_cmd_features(n)[:ACTION_FEATURES])
    for kind, rel, shell in act.writes[:12]:
        if _exists(ctx.root, rel, shell):
            feats = _write_features(rel, kind)[:ACTION_FEATURES]
            if feats:
                recent.append(feats)
    ctx.st.set("gate_recent", recent[-RECENT_ACTIONS:])


def _seen_cmd(p, feats):
    if _hh("P|" + p.prog) not in feats:
        return False
    if _hh("D|" + p.prog) in feats and not cmdparse.dry_run(p):
        return False   # the action was a dry run of the command
    literal = [w for w in p.pos if not ("*" in w or "?" in w)]
    sub = p.pos[0] if p.pos and p.pos[0] in literal else None
    if sub is not None:
        names = [w for w in cmdparse.spellings(p.prog, sub) if _hh("S|%s|%s" % (p.prog, w)) in feats]
        if not names:
            return False
        literal = [w for w in literal if w != sub] if p.pos.count(sub) == 1 else literal
    if any(_hh("W|%s|%s" % (p.prog, w)) not in feats for w in literal):
        return False
    for flag in p.flags:
        if _hh("F|%s|%s" % (p.prog, flag)) in feats:
            continue
        letters = cmdparse._letters(flag)
        if letters and all(_hh("F|%s|%s" % (p.prog, l)) in feats for l in letters):
            continue
        return False
    return True


def _seen_path(glob, feats):
    lit, rest = cmdparse.literal_prefix(glob)
    folder = "/".join(lit)
    wild = lambda items: all(r in ("*", "**") for r in items)  # noqa: E731
    if not rest:
        return bool(lit) and (_hh("p|" + folder) in feats or _hh("d|" + folder) in feats)
    if wild(rest):
        return bool(lit) and _hh("d|" + folder) in feats
    m = re.fullmatch(r"\*(\.[A-Za-z0-9_.-]+)", rest[-1])
    if m and wild(rest[:-1]):
        return _hh("x|%s|%s" % (folder, m.group(1))) in feats
    return False   # a shape that hashes cannot answer: not seen


def session_saw(root, entry):
    """Did the session that is running the command already do an action this entry's patterns match?

    True at most once per session and entry. The answer comes from hashes only.
    """
    try:
        sid = state.project(root).get("gate_sid")
        if not sid:
            return False
        st = state.session(root, sid)
        if st.has("gate_struck", entry["id"]):
            return False
        blocked = [p for _, p in _patterns(entry.get("block_cmds"))]
        allow = [p for _, p in _patterns(entry.get("allow_cmds"))]
        globs = entry.get("block_paths") or []
        scoped = bool(entry.get("paths"))
        for feats in st.get("gate_recent") or []:
            feats = set(feats)
            hit = any(_seen_path(g, feats) for g in globs)
            if not hit and not scoped and not any(_seen_cmd(p, feats) for p in allow):
                hit = any(_seen_cmd(p, feats) for p in blocked)
            if hit:
                st.add("gate_struck", entry["id"])
                st.save()
                return True
    except Exception:
        pass
    return False


# --- the hooks --------------------------------------------------------------------------------------

def on_pre_tool(ctx):
    try:
        return _pre_tool(ctx)
    except Exception as err:
        state.log(ctx.root, "gate.on_pre_tool %s" % type(err).__name__)
        return None


def _active_with_pattern(root):
    import written
    entries, _ = store.load_all(root)
    return [e for e in entries if store.is_active(e) and has_pattern(e) and not written.asleep(root, e)]


def _once_data(ctx):
    """True for a Bash line the core runs as the plugin's own command, with its quoted text made inert.

    The core escapes backticks and `$( )` inside such a call before it runs, so a rule that quotes a
    forbidden command is text to store, not a command to judge.
    """
    if ctx.tool_name != "Bash":
        return False
    try:
        import hooks
        answer = hooks.allowed_once(ctx.tool_input.get("command"), ctx.root)
        return bool(answer[0]) if isinstance(answer, tuple) else bool(answer)
    except Exception:
        return False


def _pre_tool(ctx):
    if _once_data(ctx):
        ctx.proj.set("gate_sid", ctx.session_id)
        ctx.proj.save()
        return None
    act = _action(ctx)
    if act is None:
        return None
    if act.once:
        ctx.proj.set("gate_sid", ctx.session_id)
        ctx.proj.save()
    own = _touches_store(act)
    if own:
        return {"deny": own_message(own)}
    if not act.writes and not act.cmds:
        return None
    cleanup = _cleanup(ctx, act)
    if cleanup:
        return {"deny": cleanup}
    _remember(ctx, act)

    hits = []
    for entry in _active_with_pattern(ctx.root):
        label = _hit(ctx, entry, act)
        if label:
            hits.append((entry, label))
    if not hits:
        return None

    overrides = None
    lifted = []
    for entry, label in hits:
        if entry["state"] != "blocking":
            continue
        if overrides is None:
            overrides = _read_overrides(ctx.root)
        if entry["id"] in overrides:
            lifted.append(entry["id"])
        else:
            denied = state.turn(ctx.st).setdefault("gate_denied", [])
            if entry["id"] not in denied:
                denied.append(entry["id"])
            return {"deny": _deny_text(entry)}   # nothing is counted for an action that does not run

    notes = []
    if lifted:
        pending = ctx.st.get("gate_ov")
        pending = pending if isinstance(pending, list) else []
        ctx.st.set("gate_ov", sorted(set(pending + lifted)))
        notes.append("once: the person's one-time override covers this action (%s). The block holds again after it."
                     % ", ".join(lifted))
    for entry, label in hits:
        if entry["state"] != "live":
            continue
        counted = became = False
        if ctx.st.add("gate_struck", entry["id"]):
            counted = True
            entry["strikes"] = list(entry.get("strikes") or []) + ["%s hook saw: %s" % (ctx.today(), label)]
            became = _apply_table(entry)
            store.save(ctx.root, entry, "blocking from now: a second break, seen by the hook" if became else None)
            state.turn(ctx.st)["strike"] = True
        notes.append(_remind_text(entry, counted, became))
    return {"context": "\n".join(notes)} if notes else None


def on_tool_failure(ctx):
    """A command that was let through by an override ran and failed. It still ran, so the override is used up.

    A failed file edit changed nothing, so it keeps the override.
    """
    if ctx.tool_name != "Bash":
        return None
    return on_post_tool(ctx)


def on_post_tool(ctx):
    """The action ran and worked: a one-time override that covered it is used up now."""
    try:
        pending = ctx.st.get("gate_ov")
        if not pending or not isinstance(pending, list):
            return None
        act = _action(ctx)
        if act is None or not (act.writes or act.cmds):
            return None
        overrides = _read_overrides(ctx.root)
        entries = {e["id"]: e for e in _active_with_pattern(ctx.root)}
        left = []
        for entry_id in pending:
            entry = entries.get(entry_id)
            if entry is None or entry_id not in overrides:
                continue   # the rule ended or the override is gone: nothing is pending
            label = _hit(ctx, entry, act)
            if not label:
                left.append(entry_id)
                continue
            who = (overrides.pop(entry_id) or {}).get("approved_by") or "the person"
            _write_overrides(ctx.root, overrides)
            store.save(ctx.root, entry, "override used (approved by %s): %s. The block holds again" % (who, label))
        ctx.st.set("gate_ov", left)
    except Exception as err:
        state.log(ctx.root, "gate.on_post_tool %s" % type(err).__name__)
    return None


# --- the commands -----------------------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    form = ""

    def error(self, message):
        raise Refused("%s. Form: %s" % (message, self.form))

    def exit(self, status=0, message=None):
        raise Refused((message or self.form).strip())


_FLAGS_HINT = (
    '--paths "<glob of the protected files>"  or  --cmds "<the forbidden command>" "<every other spelling of it, '
    'each as its own pattern>" --allowed "<what to do instead>"'
)


def _pattern_parser(name):
    p = _Parser(prog="once " + name, add_help=False)
    p.form = 'once %s <id> %s --why "<what the person said>"' % (name, _FLAGS_HINT)
    p.add_argument("id", nargs="?", default="")
    p.add_argument("--new", nargs="+", default=None)
    p.add_argument("--paths", "--path", nargs="+", action="append", default=[])
    p.add_argument("--cmds", "--cmd", nargs="+", action="append", default=[])
    p.add_argument("--allow-cmds", "--allow-cmd", nargs="+", action="append", default=[])
    p.add_argument("--allowed", default="")
    p.add_argument("--why", default="")
    p.add_argument("--who", default="")
    p.add_argument("--one-file", action="store_true")
    p.add_argument("--whole-program", action="store_true")
    p.add_argument("--replaces", "--replace", default="")
    p.add_argument("--keep-both", action="store_true")
    p.add_argument("--not-secret", action="store_true")
    p.add_argument("--pasted", action="store_true")
    return p


def _flat(groups, commas=False):
    out = []
    for group in groups or []:
        for value in group:
            for part in (str(value).split(",") if commas else [str(value)]):
                part = part.strip()
                if part and part not in out:
                    out.append(part)
    return out


def _line(name, args, swap=None, extra=""):
    """The command as it was run, as one line to run again. `swap` replaces one argument."""
    shown = []
    for a in args:
        a = str(a)
        if swap and a == swap[0]:
            a = swap[1]
        shown.append(shlex.quote(a))
    return ("once %s %s %s" % (name, " ".join(shown), extra)).strip()


_FILE_TOKEN = re.compile(r"[\w./*-]*\w\.[A-Za-z][A-Za-z0-9]{0,4}\b")
_GROUP_WORDS = re.compile(r"\.min\b|\bgenerated\b|\bevery\b|\ball (?:the |of the )?(?:\w+ )?files\b|\bfolder\b|"
                          r"\bdirector(?:y|ies)\b|\*", re.IGNORECASE)


def _group_globs(rel, texts):
    """When the texts name a group of files and not only `rel`: the globs for the group. Else []."""
    base = rel.rsplit("/", 1)[-1].lower()
    ext = base.rsplit(".", 1)[-1] if "." in base else ""
    others = []
    for text in texts:
        for tok in re.findall(r"[\w./-]*\*[\w./*-]*", text):
            tok = tok.rstrip(".,;")
            if tok.strip("*/") and tok not in others:
                others.append(tok)
        text = re.sub(r"[\w./-]*\*[\w./*-]*", " ", text)
        for tok in _FILE_TOKEN.findall(text):
            tok = tok.strip("./")
            low = tok.lower()
            if tok and low != base and low.rsplit("/", 1)[-1] != base and tok not in others:
                others.append(tok)
    group_word = any(_GROUP_WORDS.search(t) for t in texts)
    min_word = any(re.search(r"\.min\b", t, re.IGNORECASE) for t in texts)
    if not others and not group_word:
        return []
    globs = [rel]
    for tok in others:
        g = tok if cmdparse.has_glob(tok) or "/" in tok else "**/" + tok
        if g not in globs:
            globs.append(g)
    if min_word and ext and not any(".min." in g for g in globs):
        globs.append("**/*.min.%s" % ext)
    folder = "/".join(rel.split("/")[:-1])
    if len(globs) == 1:   # only a group word: the folder is the group
        globs = [folder + "/**" if folder else "**/*." + ext] if ext or folder else []
    return globs


def check_paths(root, raws, rule_text, one_file, name, args, context=""):
    """Globs for block_paths, relative to the project root. Refuses a glob that is too wide or too narrow."""
    out = []
    text = str(rule_text or "").lower()
    group_texts = None
    for raw in raws:
        rel = facts.relpath(root, raw, cwd=os.getcwd())
        if rel is None:
            raise Refused("the path %s is outside this project. Give a path inside it" % _short(raw, 60))
        pp = cmdparse.parts(rel)
        if not pp or all(p in ("*", "**") for p in pp):
            raise Refused(
                "the pattern %s covers every file, so it would block every write in the project. Ask the person "
                "which files or folder the rule protects, then run the command with that glob" % _short(raw, 40))
        if pp[0] == ".once":
            raise Refused("files in .once/ are already protected. Give the files the rule is about")
        if not one_file and not cmdparse.has_glob(rel) and len(raws) == 1:
            if group_texts is None:
                group_texts = [str(rule_text or "")]
            globs = _group_globs(rel, group_texts)
            if len(globs) > 1 or (globs and globs[0] != rel):
                shown = " ".join(shlex.quote(g) for g in globs)
                swapped = [str(x) for x in args]
                new_args, skip = [], False
                for x in swapped:
                    if x == str(raw):
                        new_args.append(shown)
                    else:
                        new_args.append(shlex.quote(x))
                cmd = ("once %s %s" % (name, " ".join(new_args))).strip()
                raise Refused(
                    "%s is one file, and the rule is about a group of files. Record the group: %s   "
                    "If it covers only this file, run the same command with --one-file" % (rel, cmd))
        if not one_file and len(pp) > 1 and not cmdparse.has_glob(rel) and os.path.isfile(os.path.join(root, rel)):
            base = pp[-1].lower()
            stem = base.split(".")[0]
            if base not in text and not (len(stem) >= 4 and stem in text):
                folder = "/".join(pp[:-1]) + "/**"
                raise Refused(
                    "%s is one file, and the rule does not name it. If the rule covers every file in that folder, "
                    "run: %s   If it covers this file only, run: %s"
                    % (rel, _line(name, args, swap=(raw, folder)), _line(name, args, extra="--one-file")))
        if rel not in out:
            out.append(rel)
    return out


def check_cmds(raws, whole_program, name, args):
    """Command patterns for block_cmds. Refuses a pattern that would stop a whole tool."""
    out = []
    for raw in raws:
        p = cmdparse.pattern(raw)
        if p is None:
            raise Refused('the pattern "%s" holds no command. Give the command as it is typed, such as '
                          '--cmds "git push --force"' % _short(raw, 40))
        if p.prog == "once":
            raise Refused("the once command itself is never blocked. Give the command the rule is about")
        if set(p.prog) <= set("*?"):
            raise Refused("a pattern of * would block every command. Ask the person which command the rule "
                          "forbids, then give that command")
        if cmdparse.whole_tool(p) and not whole_program:
            raise Refused(
                'the pattern "%s" would block every `%s` command. Ask the person: every `%s` command, or one of '
                'them? For one, give it in full, such as --cmds "%s <subcommand>". For every one, once the person '
                "said so, run: %s" % (_short(raw, 40), p.prog, p.prog, p.prog, _line(name, args, extra="--whole-program")))
        if raw not in out:
            out.append(raw)
    return out


def _summary(entry):
    bits = []
    if entry.get("block_paths"):
        bits.append("writes to %s" % ", ".join(entry["block_paths"]))
    if entry.get("block_cmds"):
        cmds = entry["block_cmds"]
        pats = [p for p in (cmdparse.pattern(c) for c in cmds) if p is not None]
        notes = []
        if any(p.pos and len(cmdparse.spellings(p.prog, p.pos[0])) > 1 for p in pats):
            notes.append("other spellings of the same subcommand too")
        if not any(cmdparse.dry_run(p) for p in pats):
            notes.append("a dry run stays allowed")
        bits.append("the commands %s%s" % (", ".join("`%s`" % c for c in cmds),
                                           " (%s)" % "; ".join(notes) if notes else ""))
    return " and ".join(bits)


def _set_patterns(entry, paths, cmds, allow, allowed):
    for field, values in (("block_paths", paths), ("block_cmds", cmds), ("allow_cmds", allow)):
        current = list(entry.get(field) or [])
        for value in values:
            if value not in current:
                current.append(value)
        entry[field] = current
    if allowed.strip():
        entry["allowed"] = allowed.strip()


def _new_rule(a, text, root):
    """Create the entry through `once add`, with all its checks. Returns (entry, True when it is new)."""
    import cli
    add_args = [text, "--why", a.why, "--kind", "rule"]
    if a.who:
        add_args += ["--who", a.who]
    if a.replaces:
        add_args += ["--replaces", a.replaces]
    for flag, on in (("--keep-both", a.keep_both), ("--not-secret", a.not_secret), ("--pasted", a.pasted)):
        if on:
            add_args.append(flag)
    _, line = cli.cmd_add(add_args, root)
    m = re.match(r"(kept|already kept as) ([^\s:]+):", line)
    if not m:
        raise Refused("the rule could not be kept: %s" % _short(line, 160))
    return store.find(root, m.group(2)), m.group(1) == "kept"


def _existing_for(root, new_text, paths, cmds):
    """A kept rule that is the same rule: a permanent one that says the same thing, or forbids the same command.

    Never a temporary rule (one with an end condition) and never a rule that only shares a word or a file name.
    When unsure: None, and the new rule is created. Rules are never merged.
    """
    entries = [e for e in store.load_all(root)[0]
               if store.is_active(e) and e.get("kind") != "lesson" and not e.get("until")]
    close = store.similar(entries, new_text, threshold=0.7)
    if close:
        return close[0]
    for e in entries:
        if cmds and all(c in (e.get("block_cmds") or []) for c in cmds):
            return e
    return None


def _strike_or_block(args, root, name):
    a = _pattern_parser(name).parse_args(args)
    new_text = " ".join(a.new).strip() if a.new is not None else ""
    if a.new is None and not a.id:
        raise Refused("which rule? Run: once list   then: %s. For a rule that is not written down yet: "
                      'once %s --new "<the rule, one sentence>" --why "<the reason as said>" %s'
                      % (_pattern_parser(name).form, name, _FLAGS_HINT))
    if a.new is not None and not new_text:
        raise Refused('--new needs the rule text: once %s --new "<the rule, one sentence>" --why "..." %s'
                      % (name, _FLAGS_HINT))
    entry = None
    if a.new is None:
        entry = store.find(root, a.id)
        if not store.is_active(entry):
            raise Refused("%s is %s, and a rule that is over is not blocked. If it holds again, record it: "
                          'once %s --new "<the rule>" --why "..." %s' % (entry["id"], entry["state"], name, _FLAGS_HINT))

    reused = ""
    if entry is None and not a.keep_both:
        found = _existing_for(root, new_text, _flat(a.paths, commas=True), _flat(a.cmds))
        if found is not None:
            entry, reused = found, found["id"]
            a.new = None
    rule_text = new_text or entry["what"]
    if reused:
        rule_text = entry["what"] + " " + new_text
    paths = check_paths(root, _flat(a.paths, commas=True), rule_text, a.one_file, name, args)
    cmds = check_cmds(_flat(a.cmds), a.whole_program, name, args)
    allow = check_cmds(_flat(a.allow_cmds), True, name, args)
    if not (paths or cmds or (entry is not None and has_pattern(entry))):
        tail = ""
        if a.new is not None:
            tail = ' To keep it as a plain rule: once add %s --why "<the reason as said>"' % shlex.quote(new_text)
        own = [p for p in (entry.get("paths") or [])] if entry is not None else []
        if own:
            # The rule has a scope. Whether it forbids writing there is the model's call, so it is offered, not assumed.
            raise Refused(
                "a block needs a pattern, or it stops nothing. If the rule means the files it applies to must not "
                "be changed, run: %s   If it forbids a command instead, run: %s"
                % (_line(name, args, extra="--paths " + " ".join(shlex.quote(p) for p in own)),
                   _line(name, args, extra='--cmds "<the forbidden command>" "<every other spelling of it>" '
                                           '--allowed "<what to do instead>"')))
        raise Refused(
            "a block needs a pattern, or it stops nothing. Run it again with the files or the command: %s"
            "   If no file and no command expresses this rule, it stays a reminder.%s"
            % (_line(name, args, extra=_FLAGS_HINT), tail))

    today = facts.today()
    fresh = False
    if entry is None:
        entry, fresh = _new_rule(a, new_text, root)
        import written
        written.link(root, entry)   # a rule that CLAUDE.md already holds is not a second copy of it
    was = entry["state"]
    _set_patterns(entry, paths, cmds, allow, a.allowed)
    why = _short(a.why, 160)
    strikes = list(entry.get("strikes") or [])
    if name == "block":
        entry["state"] = "blocking"
        event = "blocking from now: the person asked for a block"
    else:
        if fresh:
            strikes.append("%s broken before the rule was written down" % today)
            strikes.append("%s person confirmed: stated the rule after the break" % today)
        else:
            strikes.append("%s person confirmed%s" % (today, ": " + why if why else ""))
            entry["strikes"] = strikes
            if was == "live" and session_saw(root, entry):
                strikes.append("%s hook saw earlier in this session: an action the pattern matches" % today)
        entry["strikes"] = strikes
        became = _apply_table(entry)
        if not became and entry["state"] == "live" and has_pattern(entry):
            # The person's own correction is a confirmed break, whether or not the hook saw the first one.
            entry["state"] = became = "blocking"
        event = "strike by the person" + ("; blocking from now" if became else "")
    store.save(root, entry, event)
    state.mark_capture(root)

    watched = _summary(entry)
    if reused:
        watched += " (the rule was already kept as %s, so that entry was struck, not a new one)" % reused
    if entry["state"] == "blocking":
        head = "%s is %s a block" % (entry["id"], "already" if was == "blocking" else "now")
        return 0, ("%s: %s will be denied from the next attempt. Allowed way: %s"
                   % (head, watched, _short(entry.get("allowed"), 160) or "none given"))
    return 0, ("strike %d recorded on %s. It stays a reminder for now, and it is watched: %s. One more break "
               "makes it a block" % (strike_count(entry), entry["id"], watched))


def cli_strike(args, root):
    """once strike <id> | --new "<rule>"  [pattern flags]: the person said a rule was broken."""
    return _strike_or_block(args, root, "strike")


def cli_block(args, root):
    """once block <id> [pattern flags]: the person asked for a block."""
    return _strike_or_block(args, root, "block")


def _id_why_parser(name):
    p = _Parser(prog="once " + name, add_help=False)
    p.form = 'once %s <id> --why "<the reason, in your words>"' % name
    p.add_argument("id", nargs="?", default="")
    p.add_argument("--why", default="")
    return p


def _blocking_entry(args, root, name):
    parser = _id_why_parser(name)
    a = parser.parse_args(args)
    if not a.id:
        raise Refused("which rule? Run: once list   then: %s" % parser.form)
    entry = store.find(root, a.id)
    if entry.get("state") != "blocking":
        raise Refused("%s is not a block (it is %s), so there is nothing to lift" % (entry["id"], entry.get("state")))
    return entry, _short(a.why, 200) or "not stated"


def _approved_by(root, action, entry):
    """Only the person lifts a block. The core checks that they typed the approval, and says who they are.

    Raises Refused, with what the person must type, when they did not. Nothing is written before this passes.
    """
    try:
        import approval
    except ImportError:
        raise Refused("lifting a block needs the person's approval, and this version of once cannot check it. "
                      "Nothing changed")
    return str(approval.require(root, action, entry) or "the person")


def cli_override(args, root):
    """once override <id> --why "...": lift the block for one action. Needs the person's typed approval."""
    entry, why = _blocking_entry(args, root, "override")
    who = _approved_by(root, "override", entry)
    today = facts.today()
    store.save(root, entry, "override for one action, approved by %s; reason as worded by the agent: %s" % (who, why))
    overrides = _read_overrides(root)
    overrides[entry["id"]] = {"approved_by": who, "when": today, "agent_reason": why}
    _write_overrides(root, overrides)
    state.mark_capture(root)
    return 0, ("the block on %s is lifted for the next one action it matches, then it holds again. Logged: "
               "approved by %s, %s" % (entry["id"], who, today))


def cli_unblock(args, root):
    """once unblock <id> --why "...": back to live. The rule stays. Needs the person's typed approval."""
    entry, why = _blocking_entry(args, root, "unblock")
    who = _approved_by(root, "unblock", entry)
    entry["state"] = "live"
    entry["strikes"] = list(entry.get("strikes") or []) + ["%s unblocked, approved by %s" % (facts.today(), who)]
    store.save(root, entry, "unblocked, approved by %s; reason as worded by the agent: %s. Back to live, the count "
                            "starts again" % (who, why))
    overrides = _read_overrides(root)
    if entry["id"] in overrides:
        overrides.pop(entry["id"])
        _write_overrides(root, overrides)
    state.mark_capture(root)
    return 0, ("%s is a reminder again, not a block. The rule stays and is still watched: two more breaks make "
               "it a block again" % entry["id"])
