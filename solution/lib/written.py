"""Rules the project already wrote down, in CLAUDE.md and the other instruction files.

    on_pre_tool(ctx)   PreToolUse: an instruction line names this very command or path. Show it to the model
    cli_watch          once watch: the model says the action broke the line. Counts one break

Code decides one fact: a command or a path in the line is the one in the tool
call. Whether the line forbids it, or asks for it, is the model's to say.

A watched line is an entry that points at the line (`source`). The rule's text
stays where the person wrote it: the entry is not delivered, because the host
already loads the file. While the line is not in the file, a watched rule is
asleep. A block stays: otherwise editing the file would lift it.
"""
import os
import re
import shlex

import cmdparse
import docs
import expire
import facts
import gate
import state
import store
from store import Refused

SOURCE = "instruction line in "
MAX_BYTES = 200000
PER_CALL = 2       # lines shown at one tool call
MAX_SHOWN = 3      # sessions a line is shown in, with no break counted. After that it is taken as no rule against it


def _lines(root, rel):
    """(line number, text) of a file's lines, without fenced blocks."""
    try:
        with open(os.path.join(root, rel), "r", encoding="utf-8", errors="replace") as f:
            text = f.read(MAX_BYTES)
    except OSError:
        return []
    out, fenced = [], False
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(r"^\s*(```|~~~)", line):
            fenced = not fenced
        elif not fenced and line.strip():
            out.append((n, line))
    return out


def _same(text):
    return " ".join(docs.norm(text).split())


def find_line(root, text):
    """The instruction file that holds this line, or ""."""
    want = _same(text)
    for rel in docs.instruction_files(root):
        if any(_same(line) == want for _, line in _lines(root, rel)):
            return rel
    return ""


def file_of(entry):
    source = str(entry.get("source") or "")
    return source[len(SOURCE):] if source.startswith(SOURCE) else ""


def in_file(root, entry):
    """True for an entry that points at a line which is in its file now."""
    rel = file_of(entry)
    if not rel:
        return False
    want = _same(entry.get("what"))
    return any(_same(line) == want for _, line in _lines(root, rel))


def asleep(root, entry):
    return bool(file_of(entry)) and entry.get("state") == "live" and not in_file(root, entry)


# --- the hook ---------------------------------------------------------------------------------

def _about(ctx, rel_file, line, act):
    """The flag and pattern to watch, when the line names what the action does. Else None."""
    spans = re.findall(r"`([^`\n]+)`", line)
    for span in spans:
        p = cmdparse.pattern(span)
        if p is None or cmdparse.whole_tool(p):
            continue
        if any(cmdparse.match(p, n) for n, _, _ in act.cmds):
            return "--cmds", span
    bases = [os.path.dirname(rel_file), ""] if rel_file.endswith("CLAUDE.md") else [""]
    for word in spans + expire._PATH.findall(expire._URL.sub(" ", line)):
        word = word.strip().rstrip(".,;:")
        if not word or " " in word or word.startswith(("-", "/", "~")) or not re.search(r"[/.]", word):
            continue
        for base in bases:
            glob = os.path.normpath(os.path.join(base, word)).replace(os.sep, "/")
            if glob.startswith("..") or set(glob) <= set("./*"):
                continue
            if os.path.isdir(os.path.join(ctx.root, glob)):
                glob += "/**"
            if any(gate._path_hit(ctx.root, [glob], w) for w in act.writes):
                return "--paths", glob
    return None


def on_pre_tool(ctx):
    if ctx.agent_id:
        return None   # a subagent is never asked to record
    act = gate._action(ctx)
    if act is None or act.once:
        return None
    act.cmds = [c for c in act.cmds if not cmdparse.is_read(c[2])]
    if not act.cmds and not act.writes:
        return None
    linked = None
    notes = []
    counts = ctx.proj.get("written_shown")
    counts = dict(counts) if isinstance(counts, dict) else {}
    for rel in docs.instruction_files(ctx.root):
        if any(w[1] == rel for w in act.writes):
            continue   # editing the instruction file itself
        for number, line in _lines(ctx.root, rel):
            if len(notes) >= PER_CALL:
                break
            mark = state.h(rel + "|" + _same(line))
            if ctx.st.has("written_seen", mark) or int(counts.get(mark, 0)) >= MAX_SHOWN:
                continue
            about = _about(ctx, rel, line, act)
            if about is None:
                continue
            if linked is None:
                linked = {_same(e["what"]) for e in store.load_all(ctx.root)[0] if store.is_active(e)}
            if _same(line) in linked:
                continue   # already kept: the gate watches it
            ctx.st.add("written_seen", mark)
            counts[mark] = int(counts.get(mark, 0)) + 1
            text = docs.norm(line)
            notes.append(
                "once: %s line %d is about what you are doing: %s\nIf this follows the line, or the person just asked "
                "for it, ignore this note. If it breaks the line, do it the line's way, and run: once watch --file %s "
                "--line %s %s %s" % (rel, number, text, shlex.quote(rel), shlex.quote(text), about[0],
                                     shlex.quote(about[1])))
    if not notes:
        return None
    ctx.proj.set("written_shown", dict(list(counts.items())[-200:]))
    ctx.proj.save()
    return {"context": "\n".join(notes)}


# --- the command --------------------------------------------------------------------------------

def link(root, entry):
    """Point the entry at the instruction line it repeats, if there is one. Does not save."""
    rel = find_line(root, entry.get("what"))
    if rel:
        entry["source"] = SOURCE + rel
    return rel


def cli_watch(args, root):
    """once watch --file F --line L --cmds/--paths: a rule in an instruction file was broken once."""
    p = gate._Parser(prog="once watch", add_help=False)
    p.form = 'once watch --file CLAUDE.md --line "<the exact line>" --cmds "<the forbidden command>" (or --paths "<glob>")'
    p.add_argument("--file", default="CLAUDE.md")
    p.add_argument("--line", default="")
    p.add_argument("--paths", "--path", nargs="+", action="append", default=[])
    p.add_argument("--cmds", "--cmd", nargs="+", action="append", default=[])
    p.add_argument("--allow-cmds", nargs="+", action="append", default=[])
    p.add_argument("--allowed", default="")
    a = p.parse_args(args)
    rel = facts.relpath(root, a.file)
    if not a.line.strip() or not rel or not docs.is_instruction_file(rel):
        raise Refused("give the instruction file and the line. Form: %s" % p.form)
    want = _same(a.line)
    if not any(_same(line) == want for _, line in _lines(root, rel)):
        raise Refused("%s has no such line. Copy the line exactly as it is in the file" % rel)
    same = [e for e in store.load_all(root)[0] if store.is_active(e) and _same(e["what"]) == want]
    if same:
        return 0, "already watched as %s" % same[0]["id"]
    paths = gate.check_paths(root, gate._flat(a.paths, commas=True), a.line, True, "watch", args)
    cmds = gate.check_cmds(gate._flat(a.cmds), False, "watch", args)
    allow = gate.check_cmds(gate._flat(a.allow_cmds), True, "watch", args)
    if not paths and not cmds:
        raise Refused("give the command or the files the line is about. Form: %s" % p.form)
    entry = store.new_entry(what=want, who="written in " + rel, source=SOURCE + rel, kind="rule")
    gate._set_patterns(entry, paths, cmds, allow, a.allowed)
    entry["strikes"] = ["%s broken once: the agent saw it at the action" % facts.today()]
    entry["history"] = ["%s watched: a line of %s was broken" % (facts.today(), rel)]
    store.clean(entry, root)
    if entry["what"] != want:
        raise Refused("that line is too long or holds a secret value, so it cannot be watched")
    store.add(root, entry)
    sid = state.project(root).get("gate_sid")
    if sid:   # this session's break is the one just counted
        st = state.session(root, sid)
        st.add("gate_struck", entry["id"])
        st.save()
    state.mark_capture(root)
    return 0, ("watching the line in %s as %s: %s. One break counted; a break in a later session makes it a block"
               % (rel, entry["id"], gate._summary(entry)))
