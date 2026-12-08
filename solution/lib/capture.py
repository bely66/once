"""Capture: the flags of the person's message, and the stop net.

Code never makes a rule from a word. The flags set here decide one thing
only: whether the stop net may ASK the model, once, whether something the
person said was missed. The model makes the call.

    on_prompt   sets the turn flags cue, correction, question (and firm, asks, short, slash)
    on_stop     the stop net; in plan mode it runs the `once add` lines of the answer instead

The prompt is never stored: only flags.
"""
import re
import shlex
import time
import unicodedata

import state

MAX_TEXT = 20000
MAX_LINE = 2000      # characters of one `once add` line in a plan. An entry holds 600: longer is a paste
PLAN_SECONDS = 1.5   # the plan lines share the Stop event's time with everything else

# Wording of a rule or a decision. Never complete: a hit only allows ONE question to the model at
# the end of the turn. These lists decide nothing else: no entry is made, no text is kept and
# nothing is delivered or blocked because of a word here. A message in a language or a wording
# that is not listed sets no flag and is covered by the quiet net, which looks at no word at all
# (see _stop). Matched on text without accents or vowel marks.
#
# Two kinds of wording, told apart by what they say, not by example:
#   firm   the wording itself reaches past this task: a span of time or of occasions (always, from
#          now on, until), a prohibition, a preference between two ways, an agreement between
#          people, or a complaint about what was just done. It may ask even after a turn of work.
#   loose  necessity, attention and topic nouns (must, make sure, required, standard, policy).
#          A request for work in this one task uses them as often as a rule does ("the field has
#          three values: standard, ..."), so they may ask only in a turn where no tool was used.
_FIRM = [
    r"\b(?:always|never|mustn'?t|don'?t ever|do not ever|shouldn'?t|should (?:always|never))\b",
    r"\b(?:we|they|everyone|everybody|nobody|no one|the team) (?:should|will|won'?t|prefer|use|always|never|only|agreed|decided)\b",
    r"\b(?:you (?:always|never)|i (?:prefer|decided|always|never))\b",
    r"\bwe'?re (?:going|using|moving|switching|keeping)\b",
    r"\blet'?s (?:use|go|keep|stick|not|never|always|switch|move|avoid|stop|drop|skip)\b",
    r"\b(?:from now on|going forward|from here on|in (?:the )?future|next time|every ?time|each time|any ?time|whenever)\b",
    r"\b(?:prefer(?:s|red|ably)?|instead of|rather than|stick (?:to|with)|switch(?:ed|ing)? to|go(?:ing)? with)\b",
    r"\b(?:decid(?:e|ed|ing)|decision|agreed?)\b",
    r"\b(?:until|for now|as long as|no more|no longer|any ?more|stop (?:using|doing))\b",
    r"\b(?:not allowed|forbidden|banned|prohibited|deprecated|off[- ]limits|freeze|frozen)\b",
    # Arabic
    r"(?:دائما|ابدا|ممنوع|قررنا|اتفقنا|بدلا|من الان)", r"(?:^|\s)لا\s+ت\w+",
    # Spanish, Portuguese, French, German
    r"\b(?:siempre|nunca|jamas|a partir de ahora|de ahora en adelante|decidimos|acordamos|en vez de|prohibido)\b",
    r"\b(?:sempre|a partir de agora|em vez de|proibido)\b",
    r"\b(?:toujours|jamais|desormais|dorenavant|a partir de maintenant|on a decide|au lieu de|interdit)\b",
    r"\b(?:immer|nie|niemals|ab jetzt|ab sofort|entschieden|stattdessen|verboten|nicht mehr)\b",
    # Chinese, Japanese (no word breaks)
    r"(?:总是|永远|不要|禁止|以后|决定|必ず|今後|決定|しないで)",
    # A complaint about what was just done.
    r"^\W*(?:no|nope|nah|wrong|لا|non|nein|nao)\b",
    r"\b(?:that'?s (?:not|wrong)|not what i|i (?:said|told|asked|meant|already)|not like that|supposed to|not again)\b",
    r"\byou (?:forgot|missed|ignored|broke|shouldn'?t have|should have|didn'?t|did not|keep|were supposed)\b",
]
_LOOSE = [
    r"\b(?:must|don'?t|do not|doesn'?t|should|have to|has to|required?|mandatory|unless|instead)\b",
    r"\b(?:only (?:use|ever|when|if|on|in)|mov(?:e|ed|ing) to)\b",
    r"\b(?:make sure|be sure|remember|keep in mind|note that|fyi|by the way|btw)\b",
    r"\b(?:rule|convention|policy|standard|guideline)s?\b",
    r"(?:يجب|لازم|تذكر|استخدم|必须)",
    r"\b(?:hay que|recuerda|lembre|il faut|muss|mussen)\b",
]
_LOOSE_CORRECTION = [
    r"^\W*(?:wait|stop|hey)\b",
    r"\b(?:wrong|incorrect|mistake|revert|undo|actually|why did you)\b",
]
# Which firm patterns are complaints (the last three): they set `correction`, the others `cue`.
_FIRM_CORRECTIONS = 3


def _unmarked(text):
    """Without accents, vowel marks or voicing marks, the form the message is compared in."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def _compiled(patterns):
    # The patterns go through the same folding as the message, or a marked letter in one never matches.
    return [re.compile(_unmarked(p)) for p in patterns]


_FIRM_CUE_RX = _compiled(_FIRM[:-_FIRM_CORRECTIONS])
_FIRM_CORRECTION_RX = _compiled(_FIRM[-_FIRM_CORRECTIONS:])
_LOOSE_CUE_RX = _compiled(_LOOSE)
_LOOSE_CORRECTION_RX = _compiled(_LOOSE_CORRECTION)
_QUESTION_MARKS = ("?", "؟", "？")
_SLASH = re.compile(r"/[A-Za-z][\w:.-]*(?:\s|$)")
_SENTENCE_END = re.compile(r"(?<=[.!?؟？。！…])\s+|\n+")


def _plain(text):
    return _unmarked(str(text or "").lower()).lower().replace("’", "'")


def _own_words(prompt):
    """The message without fenced blocks: pasted code and logs are not the person's statement."""
    return re.sub(r"```.*?(?:```|\Z)", " ", str(prompt or "")[:MAX_TEXT], flags=re.S).strip()


def _sentences(text):
    return [c.strip() for c in _SENTENCE_END.split(str(text or "")) if re.search(r"\w", c or "")]


def _is_question(chunk):
    return chunk.rstrip(" \t\"'”’)]»*_`").endswith(_QUESTION_MARKS)


def only_questions(text):
    """True when every sentence of the message ends with a question mark."""
    chunks = _sentences(text)
    return bool(chunks) and all(_is_question(c) for c in chunks)


def any_question(text):
    """True when at least one sentence of the message ends with a question mark."""
    return any(_is_question(c) for c in _sentences(text))


def flags(prompt):
    """The turn flags for one message of the person. Facts about its wording, nothing more."""
    text = _own_words(prompt)
    plain = _plain(text)
    words = re.findall(r"\w+", plain)
    ascii_only = all(ord(ch) < 128 for ch in plain)
    firm_cue = any(rx.search(plain) for rx in _FIRM_CUE_RX)
    firm_correction = any(rx.search(plain) for rx in _FIRM_CORRECTION_RX)
    return {
        "cue": firm_cue or any(rx.search(plain) for rx in _LOOSE_CUE_RX),
        "correction": firm_correction or any(rx.search(plain) for rx in _LOOSE_CORRECTION_RX),
        # The wording itself reaches past this task. Only this may ask after a turn of work.
        "firm": firm_cue or firm_correction,
        # At least one question in it. With `read_store`: the store was read to answer it.
        "asks": any_question(text),
        "question": only_questions(text),
        # Too short to hold a rule ("ok", "thanks", "go ahead"). Without spaces (Chinese, Japanese) length decides.
        "short": len(words) < 3 and (len(plain) < 12 if ascii_only else len(plain) < 4),
        # A slash command ("/review", "/plugin:cmd args"), not a path the message happens to start with.
        "slash": bool(_SLASH.match(str(prompt or "").lstrip())),
    }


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
    except Exception as err:
        _pass_timeout(err)
        _log(ctx, "capture.on_prompt %s" % type(err).__name__)
    return None


# --- the stop net -------------------------------------------------------------------------------

def _ask():
    import cli
    return (
        "once: nothing was recorded in this turn. Look at the person's last message, their own words only, "
        "not a file or a command's output: did it state a rule, a decision or a correction that should hold "
        "in later sessions?\n"
        "- If yes, run this now, then give your previous answer again, unchanged:\n"
        "  %s\n"
        "- If nothing is worth keeping, repeat your previous answer unchanged and add nothing about this check."
        % cli.EXAMPLE
    )


def _fix_request(ctx):
    try:
        import lessons
        func = getattr(lessons, "stop_request", None)
        text = func(ctx) if func else None
        return str(text) if text else None
    except Exception as err:
        _pass_timeout(err)
        return None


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
    if state.capture_since(ctx.root, turn["at"]):
        return None
    reason = None
    worked = int(turn.get("tools") or 0) > 0
    # After a turn of work only firm wording may ask: a request for this one task is not a rule.
    said = turn.get("firm") or ((turn.get("cue") or turn.get("correction")) and not worked)
    # The model often runs `once list` by itself. That hides a net only when the person asked something.
    answered = turn.get("read_store") and turn.get("asks")
    if said and not turn.get("question") and not answered and not turn.get("strike"):
        reason = _ask()
    if reason is None:
        reason = _fix_request(ctx)
    if reason is None:
        quiet = not worked and not turn.get("question") and not turn.get("short")
        if quiet and not ctx.st.get("quiet_fired"):
            ctx.st.set("quiet_fired", True)
            reason = _ask()
    if reason is None:
        return None
    turn["continued"] = True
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
        code, text = cli.run_line(line, ctx.root)
        first = (str(text).splitlines() or [""])[0]
        first = secretscan.redact(first, ctx.root)[0] or ""
        results.append(first if len(first) <= 200 else first[:199] + "…")
    if not results:
        return None
    return {"notice": "from the plan: " + " | ".join(results)}
