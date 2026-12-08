"""The `once` command.

    once add "<text>" --why "<reason>" [--who <name>] [options]
    once list [--all]
    once show <id>
    once end <id> --why "<what happened>"
    once forget <id>

Exit 0 means done. Exit 1 means refused: one line that says why and gives the
exact command to run instead. Every answer is one line, except `show`.

Commands owned by a track (doc, block, strike, override, ...) are listed in
TRACK_COMMANDS and loaded only when they are used.
"""
import argparse
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import facts  # noqa: E402
import secretscan  # noqa: E402
import state  # noqa: E402
import store  # noqa: E402
from store import Refused  # noqa: E402

# command -> (module, function). The function takes (args, root) and returns (exit code, text).
# Only the core's author adds a line here.
TRACK_COMMANDS = {
    "doc": ("docs", "cli"),
    "block": ("gate", "cli_block"),
    "strike": ("gate", "cli_strike"),
    "override": ("gate", "cli_override"),
    "unblock": ("gate", "cli_unblock"),
}

EXAMPLE = 'once add "<the rule or decision, one sentence>" --why "<the reason as said, or: not stated>"'


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused("%s. Example: %s" % (message, EXAMPLE))

    def exit(self, status=0, message=None):
        raise Refused((message or "see: once help").strip())


def _split(values):
    """--paths a,b --paths c  ->  [a, b, c]"""
    out = []
    for value in values or []:
        for part in str(value).split(","):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


def _short(text, limit=110):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def describe(entry):
    """One line for an entry: the receipt, and the line `once list` prints."""
    bits = ["%s, %s" % (entry.get("who") or "?", entry.get("when") or "?")]
    bits.append("applies to: %s" % (entry.get("scope") or "whole project"))
    if entry.get("until"):
        bits.append("until %s" % entry["until"])
    if entry.get("state") != "live":
        bits.append(entry.get("state"))
    return "%s: %s | why: %s | %s" % (entry["id"], _short(entry["what"]), _short(entry["why"], 90), "; ".join(bits))


# --- add ---------------------------------------------------------------------------------

def _add_parser():
    p = _Parser(prog="once add", add_help=False)
    p.add_argument("what", nargs="*")
    p.add_argument("--why", default="")
    p.add_argument("--who", default="")
    p.add_argument("--when", default="")
    p.add_argument("--kind", default="rule")
    p.add_argument("--source", default="session")
    p.add_argument("--role", default="person")
    p.add_argument("--pasted", action="store_true")
    p.add_argument("--scope", default="")
    p.add_argument("--paths", "--path", action="append", default=[])
    p.add_argument("--task", "--tasks", action="append", default=[])
    p.add_argument("--until", default="")
    p.add_argument("--replaces", "--replace", default="")
    p.add_argument("--keep-both", action="store_true")
    p.add_argument("--not-secret", action="store_true")
    return p


def cmd_add(args, root):
    a = _add_parser().parse_args(args)
    what = " ".join(a.what).strip()
    if not what:
        raise Refused("nothing to keep. Example: %s" % EXAMPLE)

    # 1. Secrets first, before anything is built from the text.
    if not a.not_secret:
        odd = secretscan.suspects(" ".join([what, a.why]), root)
        if odd:
            raise Refused(
                "%s looks like a secret value, and a secret is never kept. Write the name of the variable "
                "instead of the value. If it is not a secret, run the same command with --not-secret" % odd[0]
            )

    kind = a.kind.strip().lower()
    if kind not in store.KINDS:
        raise Refused("--kind is one of: %s" % ", ".join(store.KINDS))
    role = "third-party" if a.pasted else a.role.strip().lower()
    if role not in store.ROLES:
        raise Refused("--role is one of: %s (use third-party for text pasted from someone else)" % ", ".join(store.ROLES))
    when = a.when.strip() or facts.today()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", when):
        raise Refused("--when needs a date as YYYY-MM-DD. Today is %s" % facts.today())
    until_kind, until_value = store.parse_until(a.until)

    # 2. Paths: relative to the project root. A full path is converted.
    paths = []
    for raw in _split(a.paths):
        rel = facts.relpath(root, raw, cwd=os.getcwd())
        if rel is None:
            raise Refused("the path %s is outside this project. Give a path inside it" % _short(raw, 60))
        paths.append(rel)
    if until_kind == "gone":
        rel = facts.relpath(root, until_value, cwd=os.getcwd())
        if rel is None:
            raise Refused("the path in --until gone: is outside this project")
        until_value = rel
    tasks = [t.lower() for t in _split(a.task)]

    scope = a.scope.strip()
    if not scope:
        parts = []
        if paths:
            parts.append("paths %s" % ", ".join(paths))
        if tasks:
            parts.append("task %s" % ", ".join(tasks))
        scope = "; ".join(parts) or "whole project"

    entry = store.new_entry(
        kind=kind,
        what=what,
        why=a.why.strip() or "not stated",
        who=a.who.strip() or facts.person(root),
        when=when,
        source=("pasted message" if role == "third-party" and a.source.strip() == "session" else a.source.strip() or "session"),
        role=role,
        scope=scope,
        paths=paths,
        task=tasks,
        until=("%s:%s" % (until_kind, until_value)) if until_kind else "",
    )
    findings = store.clean(entry, root)

    # 3. Duplicates and reversals, on the cleaned text.
    entries, _ = store.load_all(root)
    old = store.find(root, a.replaces, entries) if a.replaces else None
    same = store.same_text(entries, entry["what"])
    if same and not (old and old["id"] == same["id"]):
        return 0, "already kept as %s" % describe(same)
    if not old and not a.keep_both:
        close = store.similar(entries, entry["what"])
        if close:
            c = close[0]
            raise Refused(
                'this is close to %s: "%s". If the new text replaces it, run the same command with '
                "--replaces %s. If both hold, run it with --keep-both" % (c["id"], _short(c["what"], 80), c["id"])
            )

    if old:
        entry["replaces"] = old["id"]
    store.add(root, entry)
    if old:
        store.end(root, old, "by %s" % entry["id"], state="replaced")
    state.mark_capture(root)

    line = "kept %s" % describe(entry)
    if old:
        line += " | replaced %s" % old["id"]
    if any(f["kind"] == "secret" for f in findings):
        line += " | a secret value was left out and only its name was kept"
    return 0, line


# --- list, show, end, forget ------------------------------------------------------------------

def cmd_list(args, root):
    p = _Parser(prog="once list", add_help=False)
    p.add_argument("--all", action="store_true")
    a = p.parse_args(args)
    entries, problems = store.load_all(root)
    shown = [e for e in entries if a.all or store.is_active(e)]
    lines = [describe(e) for e in shown]
    lines += ["problem: %s" % text for text in problems]
    if not lines:
        return 0, "nothing kept yet"
    return 0, "\n".join(lines)


def cmd_show(args, root):
    if not args:
        raise Refused("which entry? Run: once list")
    entry = store.find(root, args[0])
    return 0, store.render(entry).rstrip()


def _end_parser(prog):
    p = _Parser(prog=prog, add_help=False)
    p.add_argument("id", nargs="?", default="")
    p.add_argument("--why", default="")
    return p


def cmd_end(args, root):
    a = _end_parser("once end").parse_args(args)
    if not a.id:
        raise Refused('which entry? Run: once list, then: once end <id> --why "<what happened>"')
    entry = store.find(root, a.id)
    if not store.is_active(entry):
        return 0, "%s is already %s" % (entry["id"], entry["state"])
    store.end(root, entry, a.why.strip() or "the person said it no longer applies")
    state.mark_capture(root)
    return 0, "ended %s: %s" % (entry["id"], _short(entry["what"]))


def cmd_forget(args, root):
    a = _end_parser("once forget").parse_args(args)
    if not a.id:
        raise Refused("which entry? Run: once list, then: once forget <id>")
    entry = store.find(root, a.id)
    store.end(root, entry, a.why.strip() or "the person asked to forget it", state="forgotten")
    state.mark_capture(root)
    return 0, "forgotten %s. It will not be brought up again" % entry["id"]


def cmd_help(args, root):
    return 0, (
        "once add \"<text>\" --why \"<reason>\" [--who <name>] [--when <YYYY-MM-DD it was agreed>] [--kind decision|rule|lesson] [--paths <glob>] "
        "[--task <word>] [--until branch:<name>|tag:<name>|date:<YYYY-MM-DD>|gone:<path>|said:<text>] "
        "[--pasted] [--replaces <id>]\n"
        "once list [--all] | once show <id> | once end <id> --why \"...\" | once forget <id>\n"
        "once strike <id> [--paths <glob>] [--cmds \"<command>\"] [--allowed \"<what to do instead>\"] "
        "(the person says a rule was broken) | once strike --new \"<rule>\" --why \"...\" | once block <id>\n"
        "once override <id> --why \"<the person's words>\" | once unblock <id> --why \"...\" (only when the person asks)\n"
        "once doc replace --file <file> --old \"<exact line>\" --new \"<line>\" | once doc remove | add | undo | check"
    )


COMMANDS = {
    "add": cmd_add,
    "list": cmd_list,
    "show": cmd_show,
    "end": cmd_end,
    "forget": cmd_forget,
    "help": cmd_help,
    "--help": cmd_help,
    "-h": cmd_help,
}


# --- entry points -----------------------------------------------------------------------------

def run(argv, root):
    """Run one command. Returns (exit code, text). Never raises."""
    try:
        if not argv:
            return cmd_help([], root)
        name, args = argv[0], list(argv[1:])
        if name in COMMANDS:
            return COMMANDS[name](args, root)
        if name in TRACK_COMMANDS:
            module_name, func_name = TRACK_COMMANDS[name]
            try:
                module = __import__(module_name)
                func = getattr(module, func_name)
            except (ImportError, AttributeError):
                raise Refused("`once %s` is not available in this version" % name)
            return func(args, root)
        raise Refused("unknown command `%s`. Example: %s" % (_short(name, 30), EXAMPLE))
    except Refused as err:
        return 1, "refused: %s" % err
    except Exception as err:  # the plugin's own fault: say so in one line, change nothing
        state.log(root, "cli %s" % type(err).__name__)
        return 1, "refused: once had an internal error (%s). Nothing was changed" % type(err).__name__


def run_line(line, root):
    """Run a command given as text, such as a `once add ...` line in a plan-mode answer.

    The same checks as the command itself. Returns (exit code, text).
    """
    try:
        argv = shlex.split(line.strip())
    except ValueError:
        return 1, "refused: the line could not be read (an open quote?)"
    if not argv or os.path.basename(argv[0]) != "once":
        return 1, "refused: not a once command"
    return run(argv[1:], root)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    root = facts.project_root()
    code, text = run(argv, root)
    try:
        sys.stdout.write(text + "\n")
    except Exception:
        pass
    return code


if __name__ == "__main__":
    sys.exit(main())
