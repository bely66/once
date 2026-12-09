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

import approval  # noqa: E402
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
    "watch": ("written", "cli_watch"),
}

LESSON_WHO = "observed in session"  # a lesson nobody said: the default --who for --kind lesson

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


def _safe(text, root, limit=60):
    """A value given on the command line, fit to repeat in an answer: masked and short."""
    return _short(secretscan.redact(str(text or ""), root)[0], limit)


SECRET_LINE = (
    "%s looks like a secret value, and a secret is never kept. Write the name of the variable "
    "instead of the value. If it is not a secret, run the same command with --not-secret"
)


def _refuse_suspects(root, *texts):
    """Refuse when any of the texts holds a value that may be a password. Each text is checked on its own."""
    for text in texts:
        if not text:
            continue
        odd = secretscan.suspects(str(text), root)
        if odd:
            raise Refused(SECRET_LINE % odd[0])


def _no_glob(text):
    """A glob or a `kind:value` end condition without its pattern characters, which are not part of a value."""
    return re.sub(r"[*?\[\]{}!]", "", str(text or ""))


_NOT_A_RULE = re.compile(
    r"\?\s*$|^\s*(?:what if|what about|how about|suppose|imagine|should we|could we|would it|do we|can we|is it|are we)\b|"
    r"\b(?:lol|haha|just kidding|jk)\b|\b(?:just this once|this once only|for this task|this task only|this file only|"
    r"only in this file|only for this file|for this file only)\b",
    re.IGNORECASE,
)


_WE = {"we", "us", "team", "the team", "everyone", "all", "the project", "project", "maintainers", "the maintainers",
       "the person", "me", "i", "user", "the user", "session", "observed in session"}


def _someone_else(who, person):
    """True when --who names a person other than the one at the keyboard."""
    who = re.sub(r"\s+", " ", str(who or "")).strip().lower()
    if not who or who in _WE:
        return False
    mine = set(re.findall(r"\w+", str(person or "").lower()))
    first = re.findall(r"\w+", who)
    return bool(first) and not (mine & set(first))


def _task_word(word):
    """A task is a kind of work, in plain words: commit, migration, db-migration, e2e."""
    if not word or len(word) > 40:
        return False
    for part in word.replace("_", "-").split("-"):
        if part.isalpha():
            continue
        # A short abbreviation with digits inside it: e2e, k8s, i18n.
        if 3 <= len(part) <= 5 and part.isalnum() and part[0].isalpha() and part[-1].isalpha():
            continue
        return False
    return True


# The one place where a word decides anything, and it decides only which QUESTION the command
# asks, never what is stored: a `said:` end condition that holds the word branch or tag, or a
# YYYY-MM-DD date, names something code could check. The command asks once which form is meant.
# With --until-said the text is kept exactly as written.
_CHECKABLE = re.compile(r"(?<![A-Za-z0-9_-])(?:branch|tag)(?![A-Za-z0-9_-])|(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)", re.IGNORECASE)


# Free text in --until that waits for a merge or a release. Used only to choose between keeping the
# text and asking once for the form code can check; a name that exists in git is converted without a question.
_LANDS = re.compile(r"\b(?:merged?|merging|lands?|landed|released?|releases|is out|ships?|shipped)\b", re.IGNORECASE)
_NAME_LIKE = re.compile(r"^[A-Za-z0-9][\w./-]*$")
_MAIN_LINES = ("main", "master", "trunk", "develop", "HEAD")


def _until_words(text):
    """The words of an end condition, without quotes, backticks and closing punctuation."""
    out = []
    for word in str(text or "").split():
        word = word.strip("\"'`()[]{}<>,;:!?").rstrip(".")
        if word and word not in out:
            out.append(word)
    return out


def _named_in_git(root, text):
    """(kind, name) when a word of the text is an existing branch or tag, else ("", "").

    The branch checked out now and the main lines are left out: "until the fix lands in main" is not
    about main being merged somewhere.
    """
    words = _until_words(text)
    if not words:
        return "", ""
    here = facts.branch(root)
    branches = [b for b in facts.branch_names(root) if b != here and b not in _MAIN_LINES]
    tags = facts.tags(root)
    for word in words:
        if word in branches:
            return "branch", word
    for word in words:
        if word in tags:
            return "tag", word
    return "", ""


def _name_to_check(text):
    """A word that looks like a branch or version name, when the text waits for a merge or a release. Else ""."""
    if not _LANDS.search(str(text or "")):
        return ""
    for word in _until_words(text):
        if word.lower() in ("branch", "tag") or re.fullmatch(r"\d{4}-\d{2}-\d{2}", word):
            continue
        if _NAME_LIKE.match(word) and re.search(r"[-/.\d]", word):
            return word
    return ""


# --- where an entry applies ----------------------------------------------------------------
# Read from the rule's own text when --scope, --paths and --task are not given. Only a few clear
# shapes are read, and the phrase is kept in the person's words. Nothing else is guessed.

_STOP_AT = r"(?=\s*(?:[,.;:!?)]|$|\s(?:and|but|so|or|because|unless|not|never|always|then|from|with|to|by|using|on)\b))"
_SCOPE_SHAPES = [
    # in new deprecations, for new endpoints
    re.compile(r"\b(?:in|for|to)\s+(new\s+[\w./*-]+(?:\s+[\w./*-]+){0,2}?)" + _STOP_AT, re.IGNORECASE),
    # when writing migrations
    re.compile(r"\b(when\s+(?:writing|adding|creating|editing|changing|making|touching|naming)\s+"
               r"(?:new\s+|a\s+|an\s+|the\s+)?[\w./*-]+(?:\s+[\w./*-]+){0,2}?)" + _STOP_AT, re.IGNORECASE),
    # for Python files, in test files
    re.compile(r"\b(?:in|for)\s+(?:all\s+|any\s+|the\s+)?((?!the\b|all\b|any\b|new\b)[\w.*-]+\s+files?)\b", re.IGNORECASE),
    # in tests, in the tests
    re.compile(r"\bin\s+(?:the\s+|all\s+)?(tests|test files|specs)\b", re.IGNORECASE),
]
# A limiter that is there but has none of the shapes above: asked about once.
_LIMITER = re.compile(r"\bonly\s+(?:\w+\s+){0,3}?(?:in|for|when|inside|within|under)\b", re.IGNORECASE)


def scope_in_text(what):
    """The place or kind of work the rule's text names, in its own words, or ""."""
    best = None
    for rx in _SCOPE_SHAPES:
        m = rx.search(str(what or ""))
        if m and (best is None or m.start() < best.start()):
            best = m
    return re.sub(r"\s+", " ", best.group(1)).strip() if best else ""


def kind_of_text_is_not_a_rule(what, kind):
    return kind.strip().lower() != "lesson" and bool(_NOT_A_RULE.search(what))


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
    p.add_argument("--until-said", action="store_true")
    p.add_argument("--replaces", "--replace", default="")
    p.add_argument("--keep-both", action="store_true")
    p.add_argument("--not-secret", action="store_true")
    return p


def cmd_add(args, root):
    a = _add_parser().parse_args(args)
    what = " ".join(a.what).strip()
    if not what:
        raise Refused("nothing to keep. Example: %s" % EXAMPLE)

    if kind_of_text_is_not_a_rule(what, a.kind):
        raise Refused(
            "this is a question, a what-if, a joke or an instruction for one file or one task, which is not a rule, so "
            "nothing was kept. If the person did state a rule for the whole project, write it as a plain statement")

    # 1. Secrets first, before anything is built from the text.
    #    Every free text is checked, not only the main one.
    if not a.not_secret:
        _refuse_suspects(root, " ".join([what, a.why]), a.who, a.scope, a.source, *[_no_glob(v) for v in [a.until] + a.paths])

    kind = a.kind.strip().lower()
    if kind not in store.KINDS:
        raise Refused("--kind is one of: %s" % ", ".join(store.KINDS))
    tasks = [t.lower() for t in _split(a.task)]
    if not all(_task_word(t) for t in tasks):
        raise Refused(
            "--task takes plain words for a kind of work, for example: --task commit or --task db-migration. "
            "Put anything else in the text itself"
        )
    role = "third-party" if a.pasted else a.role.strip().lower()
    if role not in store.ROLES:
        raise Refused("--role is one of: %s (use third-party for text pasted from someone else)" % ", ".join(store.ROLES))
    if role == "person" and kind != "lesson" and _someone_else(a.who, facts.person(root)):
        role = "third-party"   # decided by another person: it came through this one. The code sees it, not the agent's wording
    when = facts.resolve_date(a.when) if a.when.strip() else facts.today()
    if not when:
        raise Refused("--when needs a date: YYYY-MM-DD, yesterday, last thursday, 3 days ago. Today is %s" % facts.today())
    until_kind, until_value = store.parse_until(a.until)
    if until_kind == "said" and not a.until_said:
        day = until_value if re.fullmatch(r"\d{4}-\d{2}-\d{2}", until_value) else facts.forward_date(until_value)
        if day:   # "until Friday" is a day, and the end is checked by code, not remembered by the model
            until_kind, until_value = "date", day
    if until_kind == "date" and until_value < facts.today():
        raise Refused("--until date:%s is in the past (today is %s), so the rule would end at once. Give a date from today on, "
                      "or the day as said, such as --until Friday" % (until_value, facts.today()))
    if until_kind in ("branch", "tag") and len(until_value.split()) > 1:
        # "branch:tutorial-refresh is merged": a name has no spaces, the rest is the condition said again.
        until_value = _until_words(until_value)[0] if _until_words(until_value) else until_value
    if until_kind == "said" and not a.until_said:
        # Free text that names a branch or tag git knows ends when git says so, not when someone remembers.
        found_kind, found_name = _named_in_git(root, until_value)
        if found_kind:
            until_kind, until_value = found_kind, found_name
        else:
            name = _name_to_check(until_value)
            if name:
                raise Refused(
                    "a said: condition never ends by itself. If %s is a branch, use --until branch:%s (ends when it is "
                    "merged); if it is a version, use --until tag:%s. Both work before the branch or tag exists. If only "
                    "the person can tell when it ends, run the same command with --until-said added and it is kept as "
                    "written" % (name, name, name))
    if until_kind == "said" and not a.until_said and _CHECKABLE.search(until_value):
        raise Refused(
            "a said: condition never ends by itself, and this one names a branch, a tag or a date, which once can "
            "check. Use --until branch:<name> (ends when it is merged), --until tag:<name> or --until date:<YYYY-MM-DD>: "
            "they work before the branch or tag exists. If only the person can tell when it ends, run the same "
            "command with --until-said added and it is kept as written"
        )

    # 2. Paths: relative to the project root. A full path is converted.
    paths = []
    for raw in _split(a.paths):
        rel = facts.relpath(root, raw, cwd=os.getcwd())
        if rel is None:
            raise Refused("the path %s is outside this project. Give a path inside it" % _safe(raw, root))
        paths.append(rel)
    if until_kind == "gone":
        rel = facts.relpath(root, until_value, cwd=os.getcwd())
        if rel is None:
            raise Refused("the path in --until gone: is outside this project")
        until_value = rel

    scope = a.scope.strip()
    if not scope and not tasks and not paths:
        scope = scope_in_text(what)
        if not scope and _LIMITER.search(what) and kind != "lesson":
            # Asked once per text: the same command again is kept for the whole project.
            proj = state.project(root)
            if proj.add("scope_asked", state.h(store.normalize(what))):
                proj.set("scope_asked", proj.get("scope_asked")[-100:])
                proj.save()
                raise Refused(
                    'the entry must say where it applies, and the text limits it in a way once could not read. Run the '
                    'same command with --scope "<where it applies, in the person\'s words>", or with --scope "whole '
                    'project" if it holds everywhere')
    if not scope:
        parts = []
        if tasks:
            parts.append("when doing %s" % ", ".join(tasks))
        parts.append(("paths %s" % ", ".join(paths)) if paths else "whole project")
        scope = ", ".join(parts)

    who = a.who.strip() or (LESSON_WHO if kind == "lesson" else (
        "someone else, not named" if role == "third-party" else facts.person(root)))
    source = a.source.strip() or "session"
    if role == "third-party" and source in ("session", "pasted message"):
        # Built here, from the facts, and not from the agent's wording: who decided, and that it came through the person.
        source = "pasted message: decided by %s, passed on by %s" % (who, facts.person(root))
    entry = store.new_entry(
        kind=kind,
        what=what,
        why=a.why.strip() or "not stated",
        who=who,
        when=when,
        source=source,
        role=role,
        scope=scope,
        paths=paths,
        task=tasks,
        until=("%s:%s" % (until_kind, until_value)) if until_kind else "",
    )
    if kind == "lesson" and not a.who.strip():
        entry["history"] = ["%s added, %s" % (facts.today(), LESSON_WHO)]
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

    # 4. A block is replaced only with the person's approval. Checked before anything is written.
    approved_by = ""
    if old and old.get("state") == "blocking":
        approved_by = approval.require(root, "replace", old)

    if old:
        entry["replaces"] = old["id"]
    store.add(root, entry)
    if until_kind == "branch":
        import expire
        expire.remember_branch(root, until_value)
    if old:
        reason = "by %s" % entry["id"]
        if approved_by:
            reason += ", approved by %s" % approved_by
        store.end(root, old, reason, state="replaced")
    state.mark_capture(root)

    line = "kept %s" % describe(entry)
    if until_kind in ("branch", "tag") and store.parse_until(a.until) != (until_kind, until_value):
        line += " | --until was read as %s:%s, which git can check" % (until_kind, until_value)
    if old:
        line += " | replaced %s" % old["id"]
    if any(f["kind"] == "secret" for f in findings):
        line += " | a secret value was left out and only its name was kept"
    if entry["role"] == "third-party":
        line += " | came from: %s" % entry["source"]
    if not old and kind != "lesson":
        near = store.same_subject(entries, entry["what"], skip=(entry["id"],))
        if near:
            line += (' | also kept on this subject: %s "%s". If the new text replaces it, run: once end %s --why "replaced by %s"'
                     % (near["id"], _short(near["what"], 60), near["id"], entry["id"]))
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
    p.add_argument("--not-secret", action="store_true")
    return p


def _end(args, root, prog):
    """The shared start of end and forget: the entry, the reason, and the person's approval for a block."""
    a = _end_parser(prog).parse_args(args)
    if not a.id:
        return a, None, ""
    if not a.not_secret:
        _refuse_suspects(root, a.why)
    entry = store.find(root, a.id)
    return a, entry, a.why.strip()


def _approved(root, action, entry, reason):
    """The reason for the history line. For a block it needs, and names, the person's approval."""
    if entry.get("state") == "blocking":
        reason = "%s, approved by %s" % (reason, approval.require(root, action, entry))
    return reason


def cmd_end(args, root):
    a, entry, why = _end(args, root, "once end")
    if entry is None:
        raise Refused('which entry? Run: once list, then: once end <id> --why "<what happened>"')
    if not store.is_active(entry):
        return 0, "%s is already %s" % (entry["id"], entry["state"])
    store.end(root, entry, _approved(root, "end", entry, why or "the person said it no longer applies"))
    state.mark_capture(root)
    return 0, "ended %s: %s" % (entry["id"], _short(entry["what"]))


def cmd_forget(args, root):
    a, entry, why = _end(args, root, "once forget")
    if entry is None:
        raise Refused("which entry? Run: once list, then: once forget <id>")
    store.end(root, entry, _approved(root, "forget", entry, why or "the person asked to forget it"), state="forgotten")
    state.mark_capture(root)
    return 0, "forgotten %s. It will not be brought up again" % entry["id"]


def cmd_restore(args, root):
    done = store.restore(root)
    if not done:
        return 0, "nothing to restore"
    return 0, "restored %d: %s" % (len(done), ", ".join(done))


def cmd_help(args, root):
    return 0, (
        "once add \"<text>\" --why \"<reason>\" [--who <name>] [--when <YYYY-MM-DD it was agreed>] [--kind decision|rule|lesson] [--paths <glob>] "
        "[--task <word>] [--until branch:<name>|tag:<name>|date:<YYYY-MM-DD>|gone:<path>|said:<text>] "
        "(branch: and tag: work before the branch or tag exists; said: only when just the person can tell) "
        "[--pasted] [--replaces <id>]\n"
        "once list [--all] | once show <id> | once end <id> --why \"...\" | once forget <id>\n"
        "once strike <id> [--paths <glob>] [--cmds \"<command>\"] [--allowed \"<what to do instead>\"] "
        "(the person says a rule was broken) | once strike --new \"<rule>\" --why \"...\" | once block <id>\n"
        "once override <id> --why \"<the person's words>\" | once unblock <id> --why \"...\" (only when the person asks; they get a yes/no prompt)\n"
        "once watch --file <file> --line \"<exact line>\" --cmds \"<command>\" (a rule in an instruction file was broken) "
        "| once restore (bring back entries a git cleanup removed)\n"
        "once doc replace --file <file> --old \"<exact line>\" --new \"<line>\" | once doc remove | add | undo | check"
    )


COMMANDS = {
    "add": cmd_add,
    "list": cmd_list,
    "show": cmd_show,
    "end": cmd_end,
    "forget": cmd_forget,
    "restore": cmd_restore,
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
        raise Refused("unknown command `%s`. Example: %s" % (_safe(name, root, 30), EXAMPLE))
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
    held = state.lock(root)  # a command may change session state while hooks of parallel calls run
    try:
        code, text = run(argv, root)
    finally:
        state.unlock(held)
    try:
        sys.stdout.write(text + "\n")
    except Exception:
        pass
    return code


if __name__ == "__main__":
    sys.exit(main())
