"""Capture: the flags of the person's message, and the stop net.

Code never makes a rule from a word. The flags set here decide one thing
only: whether the stop net may ASK the model whether something the person
said was missed. The model makes the call.

    on_prompt   sets the turn flags cue, correction, question (and firm, asks, statement, slash)
    on_stop     the stop net; in plan mode it runs the `once add` lines of the answer instead

The stop net costs a whole extra answer each time it fires, so it fires
only on a real sign that the person DEFINED A RULE, and at most MAX_FIRINGS
times in a session:

    cue net     the message has wording that reaches past this task (`firm`)
    fix net     the lessons track asks for one lesson
    quiet net   no word is looked at: the turn had no tool call, the message is a statement and not
                a question, and Claude only acknowledged it. Once per session.

A request for work ("run the tests again") and a correction of the work just
done ("actually rename it to utils", "no, use the other file") are changes
to this task, not rules: neither fires anything by itself.

    fact net    the message stated how the project works ("tests are named test_*.py"): the model is
                asked with a ready `once add` line holding that sentence. When the same fact comes back
                in another session and still nobody kept it, code keeps it (who: the person, why: not stated).

The prompt is never stored. Only such a fact sentence is, after the secret scan, in the project
state, so a later session can see it was said before.
"""
import re
import shlex
import time
import unicodedata

import state

MAX_TEXT = 20000
MAX_LINE = 2000      # characters of one `once add` line in a plan. An entry holds 600: longer is a paste
PLAN_SECONDS = 1.5   # the plan lines share the Stop event's time with everything else
MAX_FIRINGS = 2      # stop-net firings in one session, all nets together
STATEMENT_WORDS = 6  # a message with fewer words is too short to be a rule said in passing...
STATEMENT_WIDE = 10  # ...unless it is in a script written without spaces (Chinese, Japanese, Korean)
BRIEF_ANSWER = 600   # UTF-16 units. A longer answer is work that was asked for, not an acknowledgement

# Wording that reaches past the task at hand. Never complete: a hit only allows a question to the
# model at the end of the turn. The list decides nothing else: no entry is made, no text is kept
# and nothing is delivered or blocked because of a word here. A message in a language or a
# wording that is not listed sets no flag and is covered by the quiet net, which looks at no word
# at all (see _stop). Matched on text without accents or vowel marks.
#
# What belongs here is told by what the wording says, not by example: a span of time or of
# occasions (always, from now on, until), a group that does something as a habit (we use, nobody
# deploys), a preference, an agreement between people, a ban, or the complaint that something had
# to be said twice. What does not belong: necessity and attention (must, make sure, don't), topic
# nouns (standard, policy) and words of correction (no, wrong, actually, instead): a request for
# work in this one task uses those as often as a rule does.
_FIRM = [
    r"\b(?:always|never)\b",
    r"\b(?:we|they|everyone|everybody|nobody|no one|the team) (?:always|never|only|prefer|use|agreed|decided)\b",
    r"\bi (?:prefer|decided)\b",
    r"\bwe'?re (?:using|switching|keeping)\b",
    r"\b(?:from now on|going forward|from here on|in (?:the )?future|next time|every ?time|each time|any ?time|whenever)\b",
    r"\b(?:prefer(?:s|red)?|stick (?:to|with))\b",
    r"\b(?:decid(?:e|ed|ing)|decision|agreed?)\b",
    r"\b(?:until|for now|as long as|no longer|any ?more|stop (?:using|doing))\b",
    r"\b(?:not allowed|forbidden|banned|prohibited|off[- ]limits)\b",
    r"\b(?:i (?:already |just )?(?:said|told you)|not again|you keep|how many times)\b",
    # Arabic
    r"(?:دائما|ابدا|ممنوع|قررنا|اتفقنا|من الان)", r"(?:^|\s)لا\s+ت\w+",
    # Spanish, Portuguese, French, German
    r"\b(?:siempre|nunca|jamas|a partir de ahora|de ahora en adelante|decidimos|acordamos|prohibido)\b",
    r"\b(?:sempre|a partir de agora|proibido)\b",
    r"\b(?:toujours|jamais|desormais|dorenavant|a partir de maintenant|on a decide|interdit)\b",
    r"\b(?:immer|nie|niemals|ab jetzt|ab sofort|entschieden|verboten|nicht mehr)\b",
    # Chinese, Japanese (no word breaks)
    r"(?:总是|永远|不要|禁止|以后|决定|必ず|今後|決定|しないで)",
]
# Words of correction. They set the `correction` flag, which other code may read as a fact about
# the message. The flag alone never fires the stop net.
_CORRECTION = [
    r"^\W*(?:no|nope|nah|wrong|wait|stop|hey|لا|non|nein|nao)\b",
    r"\b(?:that'?s (?:not|wrong)|not what i|i (?:said|told|asked|meant|already)|not like that|supposed to|not again)\b",
    r"\byou (?:forgot|missed|ignored|broke|shouldn'?t have|should have|didn'?t|did not|keep|were supposed)\b",
    r"\b(?:wrong|incorrect|mistake|revert|undo|actually|why did you)\b",
]


def _unmarked(text):
    """Without accents, vowel marks or voicing marks, the form the message is compared in."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def _compiled(patterns):
    # The patterns go through the same folding as the message, or a marked letter in one never matches.
    return [re.compile(_unmarked(p)) for p in patterns]


_FIRM_RX = _compiled(_FIRM)
_CORRECTION_RX = _compiled(_CORRECTION)
_QUESTION_MARKS = ("?", "؟", "？")
_SLASH = re.compile(r"/[A-Za-z][\w:.-]*(?:\s|$)")
_SENTENCE_END = re.compile(r"(?<=[.!?؟？。！…])\s+|\n+")
_CLOSERS = " \t\r\n\"'”’)]»*_`"


def _plain(text):
    return _unmarked(str(text or "").lower()).lower().replace("’", "'")


def _own_words(prompt):
    """The message without fenced blocks: pasted code and logs are not the person's statement."""
    return re.sub(r"```.*?(?:```|\Z)", " ", str(prompt or "")[:MAX_TEXT], flags=re.S).strip()


def _sentences(text):
    return [c.strip() for c in _SENTENCE_END.split(str(text or "")) if re.search(r"\w", c or "")]


def _is_question(chunk):
    return chunk.rstrip(_CLOSERS).endswith(_QUESTION_MARKS)


def only_questions(text):
    """True when every sentence of the message ends with a question mark."""
    chunks = _sentences(text)
    return bool(chunks) and all(_is_question(c) for c in chunks)


def any_question(text):
    """True when at least one sentence of the message ends with a question mark."""
    return any(_is_question(c) for c in _sentences(text))


def is_statement(text):
    """Long enough to hold a rule said in passing: a subject, what holds for it, and often a reason.

    A count, not a word list, so it is the same in every language. It cannot tell a long request
    from a long statement: the quiet net also needs Claude's answer to be a short acknowledgement.
    """
    text = str(text or "")
    if len(re.findall(r"\w+", text)) >= STATEMENT_WORDS:
        return True
    return sum(1 for ch in text if unicodedata.east_asian_width(ch) in ("W", "F") and ch.isalnum()) >= STATEMENT_WIDE


def flags(prompt):
    """The turn flags for one message of the person. Facts about its wording, nothing more."""
    text = _own_words(prompt)
    plain = _plain(text)
    # A question that holds decision wording ("who decided that?") is still a question: only the
    # sentences that are not questions are looked at.
    said = [_plain(c) for c in _sentences(text) if not _is_question(c)]
    firm = any(rx.search(chunk) for chunk in said for rx in _FIRM_RX)
    return {
        # Wording that reaches past this task. The only wording that may fire the stop net.
        "cue": firm,
        "firm": firm,
        # Words of correction. A fact for other code: it never fires the stop net by itself.
        "correction": any(rx.search(plain) for rx in _CORRECTION_RX),
        # At least one question in it. With `read_store`: the store was read to answer it.
        "asks": any_question(text),
        "question": only_questions(text),
        "statement": is_statement(" ".join(c for c in _sentences(text) if not _is_question(c))),
        # A slash command ("/review", "/plugin:cmd args"), not a path the message happens to start with.
        "slash": bool(_SLASH.match(str(prompt or "").lstrip())),
    }


# A sentence that says how this project works: a name, a place, a habit of the team. A hit makes the
# sentence a CANDIDATE: the stop net asks the model about it with a ready `once add` line, and only a
# candidate said again in another session is kept by code. Necessity words alone (must, should) and
# "remember to <do something>" are requests for this task and are left out.
_CONVENTION = [
    r"\b(?:is|are|gets?|be) (?:named|called|prefixed|suffixed)\b",
    r"\bwe (?:name|call|prefix|suffix|keep|put|store|write|use|always|never|only)\b",
    r"\bour [\w-]+(?: [\w-]+)? (?:are|is|go|goes|live|lives|use|uses)\b",
    r"\b(?:go|goes|live|lives|belong|belongs) (?:in|under|into)\b",
    r"^\W*remember\b(?!\s+to\b)",
    r"\b(?:from now on|going forward|from here on)\b",
]
_CONVENTION_RX = _compiled(_CONVENTION)
MAX_CANDIDATE = 300   # characters. Longer is a paste, not a sentence
MAX_CANDIDATES = 30   # kept in the project state, newest last


def candidate(prompt):
    """The first sentence of the message that states how the project works, as said. Else ""."""
    import cli
    for chunk in _sentences(_own_words(prompt)):
        chunk = re.sub(r"\s+", " ", chunk).strip()
        if _is_question(chunk) or len(chunk) > MAX_CANDIDATE or len(re.findall(r"\w+", chunk)) < 4:
            continue
        if cli.kind_of_text_is_not_a_rule(chunk, "rule"):
            continue
        if any(rx.search(_plain(chunk)) for rx in _CONVENTION_RX):
            return chunk
    return ""


def _pass_timeout(err):
    """The dispatcher's time limit is an exception too: it must reach the dispatcher, not stop here."""
    if type(err).__name__ == "_Timeout":
        raise err


def _log(ctx, text):
    try:
        state.log(ctx.root, text)
    except Exception:
        pass


def on_prompt(ctx):
    try:
        import hooks
        if not hooks.is_person_prompt(ctx.data):
            return None
        turn = state.turn(ctx.st)
        for key, value in flags(ctx.data.get("prompt")).items():
            turn[key] = bool(value)
        if not turn.get("slash"):
            said = candidate(ctx.data.get("prompt"))
            if said:
                import secretscan
                clean, found = secretscan.redact(said, ctx.root)
                # A sentence with a secret, a private value or a value that may be a password is never kept here.
                if clean and not found and not secretscan.suspects(clean, ctx.root):
                    turn["candidate"] = clean
    except Exception as err:
        _pass_timeout(err)
        _log(ctx, "capture.on_prompt %s" % type(err).__name__)
    return None


# --- the stop net -------------------------------------------------------------------------------

# The reply to a Stop block replaces the first answer (in a one-shot run it is the only output),
# so the first thing the text asks for is the whole answer again. The person sees this text too,
# under a heading the host words as a problem: it is short and says it is not an error.
REPEAT = (
    "Memory check by once, not an error: give your complete previous answer again in full "
    "(same content, not a summary, not a reference to it)."
)


def ask_text():
    """One line: the person sees all of it."""
    import cli
    return (
        "%s If the person's last message itself stated a rule, decision or correction for later sessions, "
        "first run: %s Do not mention this check." % (REPEAT, cli.EXAMPLE)
    )


def _arg(text):
    """A value for the ready command: in double quotes when that is safe in a shell, else quoted for it."""
    text = str(text or "")
    if not re.search(r"[\"$`\\!]", text):
        return '"%s"' % text
    return shlex.quote(text)


def fact_ask_text(sentence, person):
    return ("%s If the person's last message stated how this project works or a rule for later sessions, first run: "
            "once add %s --why \"not stated\" --who %s (change only what is wrong). Do not mention this check."
            % (REPEAT, _arg(sentence), _arg(person)))


def _fact(ctx, said):
    """What to do with a fact sentence nobody kept in this turn: ("ask", text), ("kept", notice) or ("", "").

    Asked about once. Said again in another session and still not kept: kept by code.
    """
    import cli
    import facts
    import store
    entries, _ = store.load_all(ctx.root)
    if store.similar(entries, said) or any(store.is_active(e) and store.said_again(said, e["what"]) for e in entries):
        return "", ""   # already kept
    me = state.h(ctx.session_id)
    items = [c for c in (ctx.proj.get("fact_candidates") or []) if isinstance(c, dict) and isinstance(c.get("text"), str)]
    match = next((c for c in items if store.said_again(said, c["text"])), None)
    if match is None:
        match = {"h": state.h(store.normalize(said)), "text": said, "s": [], "asked": []}
        items.append(match)
    if match.get("kept"):
        return "", ""
    sessions = [s for s in match.get("s") or [] if isinstance(s, str)]
    earlier = [s for s in sessions if s != me]
    if me not in sessions:
        sessions.append(me)
    match["s"] = sessions[-20:]
    ctx.proj.set("fact_candidates", items[-MAX_CANDIDATES:])
    ctx.proj.save()
    person = facts.person(ctx.root)
    if earlier:
        code, out = cli.run(["add", said, "--why", "not stated", "--who", person,
                             "--source", "said in %d sessions, kept by once" % len(set(sessions))], ctx.root)
        ctx.proj = state.project(ctx.root)   # the command may have written the project state too
        items = ctx.proj.get("fact_candidates") or []
        for c in items:
            if isinstance(c, dict) and c.get("h") == match["h"]:
                c["kept"] = code == 0
        ctx.proj.save()
        if code == 0:
            first = (str(out).splitlines() or [""])[0]
            if first.startswith("kept "):
                first = first[len("kept "):]
            return "kept", "said again in another session, so it was kept: %s" % first
    if me in (match.get("asked") or []):
        return "", ""
    for c in ctx.proj.get("fact_candidates") or []:
        if isinstance(c, dict) and c.get("h") == match["h"]:
            c["asked"] = (list(c.get("asked") or []) + [me])[-20:]
    ctx.proj.save()
    return "ask", fact_ask_text(said, person)


def _fix_request(ctx):
    try:
        import lessons
        func = getattr(lessons, "stop_request", None)
        text = func(ctx) if func else None
        return "%s Before that: %s" % (REPEAT, str(text).strip()) if text else None
    except Exception as err:
        _pass_timeout(err)
        return None


def _doc_request(ctx):
    try:
        import docs
        text = docs.stop_request(ctx)
        return "%s Before that: %s" % (REPEAT, text) if text else None
    except Exception as err:
        _pass_timeout(err)
        return None


def _acknowledged(ctx):
    """Claude's answer was a short acknowledgement: not produced work, and not a question back."""
    answer = ctx.data.get("last_assistant_message")
    if not isinstance(answer, str) or not answer.strip():
        return False  # not known: do nothing
    if len(answer.encode("utf-16-le")) // 2 > BRIEF_ANSWER:
        return False
    return not _is_question(answer)


def on_stop(ctx):
    try:
        return _stop(ctx)
    except Exception as err:
        _pass_timeout(err)
        _log(ctx, "capture.on_stop %s" % type(err).__name__)
        return None


def _stop(ctx):
    if ctx.agent_id:
        return None
    if ctx.permission_mode == "plan":
        return _plan(ctx)
    if ctx.data.get("stop_hook_active"):
        return None
    turn = state.turn(ctx.st)
    if not isinstance(turn, dict) or not turn.get("n"):
        return None  # no message of the person was seen in this session
    if isinstance(turn.get("at"), bool) or not isinstance(turn.get("at"), (int, float)) or turn["at"] <= 0:
        return None  # a turn record that cannot be trusted
    if turn.get("continued") or turn.get("slash"):
        return None
    fired = ctx.st.get("net_fired", 0)
    if not isinstance(fired, int) or isinstance(fired, bool):
        return None
    if state.capture_since(ctx.root, turn["at"]):
        return None
    reason = None
    worked = int(turn.get("tools") or 0) > 0
    question = turn.get("question")
    said = turn.get("candidate")
    if isinstance(said, str) and said and not question:
        what, text = _fact(ctx, said)
        if what == "kept":
            turn["continued"] = True
            return {"notice": text}
        if what == "ask" and fired < MAX_FIRINGS:
            reason = text
    if fired >= MAX_FIRINGS:
        return None
    # The model often runs `once list` by itself. That hides a net only when the person asked something.
    answered = turn.get("read_store") and turn.get("asks")
    if reason is None and turn.get("firm") and not question and not answered and not turn.get("strike"):
        reason = ask_text()
    if reason is None:
        reason = _fix_request(ctx)
    if reason is None:
        reason = _doc_request(ctx)
    if reason is None:
        quiet = not worked and not question and turn.get("statement") and not ctx.st.get("quiet_fired")
        if quiet and _acknowledged(ctx):
            ctx.st.set("quiet_fired", True)
            reason = ask_text()
    if reason is None:
        return None
    turn["continued"] = True
    ctx.st.set("net_fired", fired + 1)
    return {"block": reason}


# --- plan mode ----------------------------------------------------------------------------------

_DECOR = re.compile(r"^\s*(?:>\s*)*(?:[-*+•]\s+|\d+[.)]\s+)?(?:\$\s+)?")
_PLACEHOLDER = re.compile(r"<[^<>]*>")


def plan_lines(message):
    """Each `once add ...` line of an answer, without its bullet, prompt sign or backticks."""
    out, pending = [], ""
    for raw in str(message or "")[:200000].splitlines():
        if pending:
            raw = pending + " " + raw.strip()
            pending = ""
        if raw.rstrip().endswith("\\"):
            pending = raw.rstrip()[:-1]
            continue
        line = _DECOR.sub("", raw, 1).strip()
        if line.startswith("`"):
            m = re.match(r"`+([^`]+)`+", line)
            line = m.group(1).strip() if m else line.strip("`").strip()
        if re.match(r"once\s+add\s", line) and len(line) <= MAX_LINE and line not in out:
            out.append(line)
    return out[:10]


def _runnable(line):
    """False for a line that is more than one plain command, or that is the example with its placeholders."""
    try:
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return True  # the command says what is wrong with it
    for token in tokens:
        if token and all(ch in "();<>|&" for ch in token):
            return False
        if _PLACEHOLDER.fullmatch(token.strip()):
            return False
    return True


def _note_own(ctx, line):
    """Tell delivery that this session wrote the entry, so it is not brought back to its writer."""
    try:
        import deliver
        deliver.note_own(ctx, line)
    except Exception as err:
        _pass_timeout(err)


def _plan(ctx):
    """Plan mode: Claude cannot run commands, so run the `once add` lines of its answer. Never blocks."""
    import cli
    import secretscan
    message = ctx.data.get("last_assistant_message")
    if not isinstance(message, str) or "once" not in message:
        return None
    results = []
    started = time.time()
    for line in plan_lines(message):
        if time.time() - started > PLAN_SECONDS:
            break  # a line that was not run is not marked as seen: the next Stop takes it
        if not _runnable(line) or not ctx.st.add("plan_lines", state.h(line)):
            continue
        _note_own(ctx, line)
        code, text = cli.run_line(line, ctx.root)
        first = (str(text).splitlines() or [""])[0]
        first = secretscan.redact(first, ctx.root)[0] or ""
        results.append(first if len(first) <= 200 else first[:199] + "…")
    if not results:
        return None
    return {"notice": "from the plan: " + " | ".join(results)}
