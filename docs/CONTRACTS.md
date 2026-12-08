# once: contracts between the core and the tracks

The core is in `solution/`. This file is what a track or the test stack may rely on. The entry format, the command's exit codes and the handler interface are frozen: a change goes through the core's author.

## Files and owners

| File | Owner | Notes |
|---|---|---|
| `lib/store.py`, `lib/cli.py`, `lib/hooks.py`, `lib/state.py`, `lib/secretscan.py`, `lib/facts.py`, `lib/protocol.py`, `lib/approval.py`, `lib/mirror.py`, `bin/once`, `hooks/hooks.json`, `hooks/run.sh` | Core | No track edits these. Ask for a change |
| `lib/capture.py`, `lib/deliver.py` | Track A | SessionStart delivery, UserPromptSubmit, Stop |
| `lib/expire.py`, `lib/docs.py` | Track B | End checks at SessionStart, `once doc` |
| `lib/gate.py`, `lib/cmdparse.py`, `lib/lessons.py`, `lib/written.py` | Track C | PreToolUse, PostToolUse, PostToolUseFailure, `once block / strike / override / unblock` |
| `tests/` (unit tests, one file per module, `test_<module>.py`) | The module's owner | Run all: `python3 -m unittest discover -s solution/tests` |
| `qa/` | Test agent | No plugin code |

Runtime: Python 3.9, standard library only. No model call, no network call.

## The store

One file per entry: `.once/entries/<id>.md`. `.once/local/` is git-ignored and is for per-clone state (one-time overrides, declined proposals). Read `lib/store.py` for the field list (`FIELDS`), with a comment per field.

- `store.load_all(root) -> (entries, problems)`. Entries are dicts. A file that cannot be read or that holds a secret is left out and named in `problems`.
- `store.is_active(entry)`: state is `live` or `blocking`.
- `store.find(root, ref)`, `store.new_entry(**fields)`, `store.add(root, entry)`, `store.save(root, entry, event="one history line")`, `store.end(root, entry, reason, state="ended"|"replaced"|"forgotten")`.
- `store.same_text`, `store.similar`, `store.normalize`, `store.parse_until`.
- `store.Refused(message)`: raise it for anything the command should refuse. The message is one line with the exact command to run instead.
- States: `live`, `blocking` (enforced by a block), `ended`, `replaced`, `forgotten`.
- `until` forms: `branch:<name>`, `tag:<glob>`, `date:<YYYY-MM-DD>`, `gone:<path>`, `said:<text>` (only the person can end it).
- `strikes` and `history` are lists of one-line strings. Start each with the date.

`store.load_all` may also return entries of another branch or worktree, read from the second copy in `.git/once/` (`lib/mirror.py`). They have `_mirror: True` and an empty `_file`, and `store.save` writes them back there. An entry whose `source` starts `instruction line in ` points at a line of that file: see `written.in_file` and `written.asleep`.

Every write goes through `store.add` or `store.save`, which redact every string and list field (all but the id, which is built from text that is already clean). A track never writes a file in `.once/entries/` itself. Anything a track writes elsewhere (`.once/local/`, an instruction file) passes through `secretscan.redact(text, root)` first.

## The command

`once <command> ...`. Exit 0: done, one line. Exit 1: refused, one line starting `refused: `. Core commands: `add`, `list`, `show`, `end`, `forget`, `help`.

Every free-text argument of `once add` (the text, `--why`, `--who`, `--scope`, `--source`, `--until`, `--paths`) and `--why` of `end` and `forget` is checked with `secretscan.suspects`, and refused with the `--not-secret` escape. `--task` takes plain words only (`commit`, `db-migration`, `e2e`). In a text that speaks of logging in, signing in, authenticating or connecting, any token of 6 or more characters that mixes letters and digits is a suspect, unless the repo's tracked files contain it. An answer never repeats a typed value unmasked. A track command that takes free text should call `secretscan.suspects` on it too; `store.save` only masks what has a cue or a known shape.

`--until said:<text>` is refused once when the text holds the word branch or tag, or a YYYY-MM-DD date: the line gives `branch:`, `tag:` and `date:` and the flag `--until-said`, which keeps the text as written. This is the one place where a word decides which question the command asks; it never decides what is stored. `--kind lesson` with no `--who` is kept with who `observed in session`.

### Which calls run with no permission prompt

`hooks.core_allow_own` answers allow for a Bash command made only of plain `once` calls (`hooks.allowed_once(command, root) -> (ok, rewritten or None)`; `hooks.once_calls(command)` gives the calls as argument lists):

- one call, or several joined by `&&` or `;`; each may have `2>&1` and one pipe into `head` or `tail` with at most a count (`-5`, `-n 5`). The first word is `once` or a path that resolves to the plugin's `bin/once`.
- A quoted value may hold anything, line breaks included. Inside double quotes the shell would expand `$` and backticks, so the allow comes with a rewritten command in which they are escaped (`hookSpecificOutput.updatedInput`: the whole tool input, only `command` changed). The text is stored as written and nothing in it runs. `hooks.REWRITE_OK = False` switches this off: such a command is then not allowed here. PostToolUse and later hooks see the rewritten command.
- Never allowed here (normal permission flow, except that one plain call that changes a block goes to `approval.offer`, below): `override` and `unblock`; `end <id>`, `forget <id>` and `add --replaces <id>` when that entry is blocking (the store is read only for these three); an unquoted `$`, backtick, backslash, `#`, line break or parenthesis; any other program, redirect, `&`, `||`, env prefix or second pipe.

### A block is changed only with the person's approval (`lib/approval.py`)

- `approval.require(root, action, entry) -> name`. `action` is one of `end`, `forget`, `replace`, `unblock`, `override`. Returns the approving person's name, for the history line (`approved by <name>`). Raises `store.Refused` unless the person said yes to the prompt for this command, or their last message held `approve <action> <id>` for this entry. The refusal is one line that gives the phrase to type with the full id. One approval is one action on one entry, and `require` uses it up. Call it before anything is written, and only for an entry whose state is `blocking`.
- `approval.offer(ctx, action, entry)` answers PreToolUse for one plain `once` call that changes a blocking entry: `ask`, or `deny` for a subagent or when the turn flag `gate_denied` (set by the gate) holds the entry. It records an approval that only a yes lets the command reach. `approval.drop_asked` removes it before the session's next Bash call.
- `approval.note_prompt(ctx)` is called by the dispatcher at each message from the person (not for a task notification). It drops what this session approved before, then records each `approve <action> <id>` in the message (any case; the id may be a unique part of one). An approval also ends after `approval.MAX_AGE` (one hour). The record is `approvals.json` in the state folder: action, entry id, time, session id, name. No prompt text.
- The command does not know its session, so an approval from any session of the project counts while it is recorded.
- `once end`, `once forget` and `once add --replaces` call it for a blocking entry. Track C calls it in `override` and `unblock`.

A track command is a function `name(args, root) -> (exit code, text)` in the track's module, listed in `cli.TRACK_COMMANDS`. Listed now: `doc -> docs.cli`, `block -> gate.cli_block`, `strike -> gate.cli_strike`, `override -> gate.cli_override`, `unblock -> gate.cli_unblock`, `watch -> written.cli_watch`. Core also has `restore`. Raise `store.Refused` to refuse. Call `state.mark_capture(root)` when the command kept something.

`cli.run_line(line, root)` runs a command given as text (for plan mode). `cli.describe(entry)` is the one-line form of an entry.

## Hooks

`hooks/run.sh <Event>` runs `lib/hooks.py`, which calls each handler in `hooks.HANDLERS[event]` in order. A missing module or function is skipped, and a handler that raises is skipped and logged. The dispatcher always exits 0.

A handler is `name(ctx) -> None | dict`. Dict keys: `context` (text for the model), `deny` (reason; PreToolUse), `allow` (True; PreToolUse), `ask` (a question; the person gets a yes/no prompt; PreToolUse, used by `hooks.core_allow_own` only; a deny wins over it), `input` (a dict that replaces the tool's input; only together with `allow`, never sent when any handler denies, used by `hooks.core_allow_own` only), `block` (reason; Stop), `notice` (one line for the person).

At Stop a `block` is sent as `hookSpecificOutput.additionalContext` with no `decision` while `hooks.STOP_QUIET` is True (Claude answers again, and the person sees "Stop hook says: ..." and no problem status). With `STOP_QUIET = False` it is sent as `{"decision": "block", "reason": ...}`. Handlers return `block` either way; a test that reads the answer must read the form in use.

Handlers listed now:

| Event | Handlers, in order |
|---|---|
| SessionStart | `hooks.core_session_start`, `expire.on_session_start`, `deliver.on_session_start` |
| SubagentStart | `deliver.on_subagent_start` |
| UserPromptSubmit | `expire.on_prompt`, `capture.on_prompt`, `deliver.on_prompt` |
| PreToolUse | `hooks.core_allow_own`, `gate.on_pre_tool`, `written.on_pre_tool`, `deliver.on_pre_tool` |
| PostToolUse | `lessons.on_post_tool`, `gate.on_post_tool` |
| PostToolUseFailure | `lessons.on_tool_failure` |
| Stop | `capture.on_stop` |

`ctx` has: `event`, `data` (the hook's input JSON), `root`, `cwd`, `session_id`, `permission_mode`, `agent_id`, `tool_name`, `tool_input`, `st` (session state), `proj` (project state), `plugin_root`, `today()`, `person()`, `context_left()`.

- Injected text is capped by the host at 10,000 characters. The dispatcher keeps the total under 9,000 UTF-16 units (`hooks.u16len`) and leaves out a context that does not fit. Check `ctx.context_left()` and record as delivered only what you returned.
- Until `deliver.on_session_start` exists, the core lists every active entry at session start (`hooks._basic_delivery`). Once it exists, the core stops and delivery is Track A's.
- Time budget: 5 s for SessionStart, 3 s for every other event, for all handlers together.
- The protocol text is `protocol.BASE`. A track asks the core's author to add its sentences to `protocol.EXTRA`. The whole text stays under 3,304 characters.

## Session state

`state.session(root, session_id)` and `state.project(root)` give a small dict saved as JSON under `$TMPDIR/once-<hash>/` (`ONCE_STATE_DIR` overrides the base folder, for tests). Methods: `get`, `set`, `incr`, `add`, `has`. `ctx.st` is saved by the dispatcher after the handlers ran; save `ctx.proj` yourself.

State never holds the person's text, a command or its output. Use `state.h(text)` and keep the hash. `state.start_turn(st)` / `state.turn(st)` hold flags for the current turn. `state.capture_since(root, time)` says whether the command kept something since then.

Hooks run at the same moment (parallel tool calls, a subagent starting while the main turn ends), and a state file is read whole and written whole. The dispatcher holds `state.lock(root)` from reading the state to saving it, and the command holds it for its whole run, so a handler or a track command needs nothing more. Code that reads and writes state anywhere else takes `state.lock(root)` first and calls `state.unlock(token)` after. The lock never raises and waits at most `state.LOCK_WAIT` (2 s); without it the work carries on unlocked.

## Facts

`lib/facts.py`: `project_root`, `today` (`ONCE_NOW=YYYY-MM-DD` overrides the clock, for date tests), `person`, `branch`, `head`, `tracked_files`, `tags`, `merged_branches`, `branches`, `git_fingerprint`, `path_exists`, `relpath`, `git(root, *args)`. None of them raises.

## The turn

The dispatcher keeps the turn itself, before any handler runs. `state.turn(ctx.st)` is a dict that is reset at each message from the person:

| Key | Set by | Meaning |
|---|---|---|
| `n`, `at` | Core | Turn number, and its start as `time.time()` |
| `tools` | Core | Tool calls in this turn on the main thread (not inside a subagent) |
| `cue`, `correction`, `firm`, `question`, `asks`, `short`, `slash` | Track A, `capture.on_prompt` | Flags for the wording of the person's message. `firm` wording reaches past the task; `asks` means it held a question |
| `read_store` | Track A | The turn read the store to answer a question |
| `strike` | Track C, `gate` | A break was counted in this turn |
| `continued` | Track A, `capture.on_stop` | The stop net already fired in this turn |

Whether something was kept in the turn: `state.capture_since(ctx.root, state.turn(ctx.st)["at"])`.

The fix net: `capture.on_stop` calls `lessons.stop_request(ctx)` when that function exists. It returns None, or the text that asks Claude for one lesson (with the exact `once add --kind lesson ...` command). Track C owns the decision, Track A owns the one-continuation-per-turn limit.

`hooks.is_person_prompt(ctx.data)` is False for a prompt the host wrote itself (a background task notification). Such a prompt starts no turn and sets no flag.

## Subagents

A subagent is told the rules and is never asked to record one.

- `deliver.on_subagent_start` injects, in the format of the start text, every blocking entry and then the whole-project entries and lessons, newest first. A blocking entry's line ends with what to do instead (`allowed`). The text stays under `deliver.SUB_ROOM` (2,000 UTF-16 units).
- It never injects the protocol text. Nothing a subagent gets asks it to run `once add` or `once strike`, to name who decided, or to write a lesson. The stop nets and `lessons.stop_request` return nothing when `ctx.agent_id` is set, and SubagentStop is not registered.
- What did not fit is kept in the session state as `sub_left` and is injected at that subagent's first tool call that is about it, through `deliver.on_pre_tool`.
- Delivery is tracked per subagent: `delivered_sub` holds `<agent_id>:<entry id>`. Delivered to a subagent is not delivered to the main session, and the other way round.
- With nothing to inject, the hook answers nothing.

## Checked on a live session (Claude Code 2.1.339, one run each, by the test agent)

| Fact | Result |
|---|---|
| Bash exits non-zero | PostToolUseFailure fires, PostToolUse does not. `error` is a string: first line `Exit code N`, then the output. No `tool_response` on this event |
| Bash failure piped through `tail` | PostToolUse fires as a success. No exit code anywhere. `tool_response` has `stdout`, `stderr`, `interrupted`, `isImage`, `noOutputExpected` |
| PreToolUse `additionalContext` | Reaches the model |
| Hooks inside a subagent | PreToolUse and PostToolUse fire, with `agent_id` and `agent_type` set (absent on the main thread) |
| Stop in `-p` and in plan mode | Fires. `stop_hook_active` and `last_assistant_message` are present. `{"decision":"block"}` makes Claude answer again; the reason arrives as `Stop hook feedback:` and the second Stop has `stop_hook_active: true` |
| PreToolUse deny | Holds under bypassPermissions and acceptEdits. The model sees `PreToolUse:Bash hook error: <reason>` |
| PreToolUse allow | The command runs in `-p` default mode with no allowed-tools flag, and in plan mode too |
| PreToolUse allow + `updatedInput` | The replaced command runs with no permission prompt (`-p` default, acceptEdits, plan mode). `updatedInput` replaces the tool input whole. The model is not told. PostToolUse sees the rewritten input |
| Stop with `additionalContext` and no decision | Claude answers again; the person sees "Stop hook says: <text>" |
| `bin/` on the path with `--plugin-dir` | Yes: bare `once list` works |
| SessionStart input | Has no `permission_mode`. Every other event used here has it |
| UserPromptSubmit | Also fires for a background task notification, `prompt` starting `<task-notification>` |
| Plan mode | The model writes the `once add ...` line inside a fenced code block and makes no tool call. It also writes its plan file outside the project root with the Write tool |
| `-p` with a subagent | The main Stop fires before the background subagent ran, then a new turn and a second Stop |

Not checked yet: `bin/` on the path after a marketplace install; a deny in plan mode. Nothing above was repeated three times.

### A second, separate run of the same checks

Run on 8 Dec 2026 from the planning session, with a recording plugin that is not `once`, on Claude Code 2.1.339 and `claude-haiku-5-5`, in `claude -p`, one run each. The payloads are in `solution/tests/fixtures/hooks/2.1.339/`, with personal values replaced. It agrees with every row above that it repeated: the failed command, the piped failure, PreToolUse context, hooks in a subagent, Stop and its continuation in `-p` and in plan mode, the deny under bypassPermissions and acceptEdits, the allow in default mode, and SessionStart without `permission_mode`.

What it adds:

| Fact | Result |
|---|---|
| `additionalContext` on the other events | Reaches the model from SessionStart, UserPromptSubmit, PostToolUse and PostToolUseFailure too |
| Context inside a subagent | A subagent does not get what was injected at SessionStart or UserPromptSubmit. It gets context from SubagentStart and from its own tool events. At the time `hooks.json` did not register SubagentStart; it does now |
| SubagentStart, SubagentStop | Both fire. SubagentStop has `last_assistant_message`, `stop_hook_active` and `agent_transcript_path` |
| Deny and allow in `auto` and `dontAsk` | The deny holds in both. In `dontAsk` a command with no hook answer is denied by the mode, and a hook allow lets it run |
| The answer after a continuation | The result of a `-p` run is the last message only. In default mode the model repeated its first answer and added the line. In plan mode it answered with the added line alone, and the first answer was gone from the result |
| `permission_denials` in the `-p` JSON result | Lists calls denied for permission and calls denied by a hook, with no field for the cause. The cause is in the matching tool result: `PreToolUse:<Tool> hook error:` for a hook |
| Starting `claude` from another process | With `env -i` and only `HOME`, `USER`, `PATH`, `TMPDIR`, `LANG` and the two `try-plugin` variables, the login works |

Not tested in this run: an allow or a deny in plan mode. The model wrote its plan file and tried no command.

