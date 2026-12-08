# once: contracts between the core and the tracks

The core is in `solution/`. This file is what a track or the test stack may rely on. The entry format, the command's exit codes and the handler interface are frozen: a change goes through the core's author.

## Files and owners

| File | Owner | Notes |
|---|---|---|
| `lib/store.py`, `lib/cli.py`, `lib/hooks.py`, `lib/state.py`, `lib/secretscan.py`, `lib/facts.py`, `lib/protocol.py`, `bin/once`, `hooks/hooks.json`, `hooks/run.sh` | Core | No track edits these. Ask for a change |
| `lib/capture.py`, `lib/deliver.py` | Track A | SessionStart delivery, UserPromptSubmit, Stop |
| `lib/expire.py`, `lib/docs.py` | Track B | End checks at SessionStart, `once doc` |
| `lib/gate.py`, `lib/cmdparse.py`, `lib/lessons.py` | Track C | PreToolUse, PostToolUse, PostToolUseFailure, `once block / strike / override / unblock` |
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

Every write goes through `store.add` or `store.save`, which redact every field. A track never writes a file in `.once/entries/` itself. Anything a track writes elsewhere (`.once/local/`, an instruction file) passes through `secretscan.redact(text, root)` first.

## The command

`once <command> ...`. Exit 0: done, one line. Exit 1: refused, one line starting `refused: `. Core commands: `add`, `list`, `show`, `end`, `forget`, `help`. A plain `once` call runs with no permission prompt, except `override` and `unblock`, which lift a block and always go to the person.

A track command is a function `name(args, root) -> (exit code, text)` in the track's module, listed in `cli.TRACK_COMMANDS`. Listed now: `doc -> docs.cli`, `block -> gate.cli_block`, `strike -> gate.cli_strike`, `override -> gate.cli_override`, `unblock -> gate.cli_unblock`. Raise `store.Refused` to refuse. Call `state.mark_capture(root)` when the command kept something.

`cli.run_line(line, root)` runs a command given as text (for plan mode). `cli.describe(entry)` is the one-line form of an entry.

## Hooks

`hooks/run.sh <Event>` runs `lib/hooks.py`, which calls each handler in `hooks.HANDLERS[event]` in order. A missing module or function is skipped, and a handler that raises is skipped and logged. The dispatcher always exits 0.

A handler is `name(ctx) -> None | dict`. Dict keys: `context` (text for the model), `deny` (reason; PreToolUse), `allow` (True; PreToolUse), `block` (reason; Stop), `notice` (one line for the person).

Handlers listed now:

| Event | Handlers, in order |
|---|---|
| SessionStart | `hooks.core_session_start`, `expire.on_session_start`, `deliver.on_session_start` |
| UserPromptSubmit | `expire.on_prompt`, `capture.on_prompt`, `deliver.on_prompt` |
| PreToolUse | `hooks.core_allow_own`, `gate.on_pre_tool`, `deliver.on_pre_tool` |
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
| `bin/` on the path with `--plugin-dir` | Yes: bare `once list` works |
| SessionStart input | Has no `permission_mode`. Every other event used here has it |
| UserPromptSubmit | Also fires for a background task notification, `prompt` starting `<task-notification>` |
| Plan mode | The model writes the `once add ...` line inside a fenced code block and makes no tool call. It also writes its plan file outside the project root with the Write tool |
| `-p` with a subagent | The main Stop fires before the background subagent ran, then a new turn and a second Stop |

Not checked yet: `bin/` on the path after a marketplace install; a deny in plan mode. Nothing above was repeated three times.
