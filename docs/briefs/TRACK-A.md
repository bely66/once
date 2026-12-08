# Track A: capture and recall (jobs 1 and 3)

Files you own: `solution/lib/capture.py`, `solution/lib/deliver.py`, `solution/tests/test_capture.py`, `solution/tests/test_deliver.py`. Design sections 4, 6, 10. About 300 characters of protocol text are yours to request.

## Build

1. `deliver.on_session_start(ctx)`: the "## Entries" part of the start text. Once this function exists the core stops listing entries (see `hooks.core_session_start`). Blocking entries first, then the newest. Whole-project entries and lessons are listed in full. A scoped entry (paths or task) is not dumped into every session: one line says how many more apply to specific folders or tasks and are shown when the work gets there. Respect `ctx.context_left()` (UTF-16 units, `hooks.u16len`). Record as delivered (`ctx.st` key `delivered`) only what you returned. If some did not fit, say how many and `once list`. Ended, replaced and forgotten entries are never mentioned. A lesson with a path still shows at session start.
2. `deliver.on_prompt(ctx)`: when the person's prompt names paths or task words, add the scoped entries that match, once per session each. A folder rule is not delivered when the prompt names only paths outside that folder. Also add one short line with today's date and the person's name (`ctx.today()`, `ctx.person()`).
3. `deliver.on_pre_tool(ctx)`: at tool time, deliver the scoped entries for the path being touched (Edit, Write, MultiEdit, NotebookEdit `file_path`; a Bash command that names a path or does `cd` into a folder), once per session per entry, through `context` (PreToolUse `additionalContext` reaches the model). This is how a rule arrives when the session moves into a folder halfway, or reaches it through a shell command, or works inside a subagent. Task-scoped entries arrive at their moment: task word `commit` on a `git commit` command. Match task words against the words of the command and of the prompt: a general mechanism, no list per example.
4. `deliver.match_scoped(entry, paths, words) -> bool`, used by all three. Match on path parts, never prefixes: `apps/web` does not match `apps/web-old`; `apps/api/src/gen` does not match `packages/ui/src/gen`. Entry paths may hold `**` and `*`; a bare folder covers everything under it. Tool paths arrive absolute: convert with `facts.relpath`. A path outside the project (the plan file under the home folder) matches nothing and never raises. A session may start in a subfolder: `ctx.root` is the git root, `ctx.cwd` the subfolder.
5. `capture.on_prompt(ctx)`: only when `hooks.is_person_prompt(ctx.data)`. Sets the turn flags `cue`, `correction`, `question` in `state.turn(ctx.st)`. The flags only decide whether the stop net may ask the model if something was missed. Keep the test broad and structural (a statement and not only a question; normative or decision wording) and let the model make the call. Never store the prompt text: hashes only (`state.h`).
6. `capture.on_stop(ctx)`: the stop net of design section 6. It fires only when nothing was kept in the turn (`state.capture_since`). First match wins:
   - cue net: `cue` or `correction` is set. Not when the message was only questions, not when the turn read the store to answer a question (`read_store`), not when a strike was counted this turn (`strike`).
   - fix net: `lessons.stop_request(ctx)`, when that module and function exist, returns the ask text or None.
   - quiet net: the turn had zero tool calls, was not a question, and the quiet net has not fired before in this session.
   Limits: never when `ctx.data["stop_hook_active"]` is true; one continuation per turn (turn flag `continued`); never inside a subagent. The block reason asks whether the person stated a rule, decision or correction worth keeping, gives the exact command (`cli.EXAMPLE`), and says: if nothing is worth keeping, repeat the previous answer unchanged and say nothing about this check. Short.
   Plan mode (`ctx.permission_mode == "plan"`): do not block. Read `ctx.data["last_assistant_message"]`, find each `once add ...` line (it may sit in a fenced code block, with a leading `$ ` or a bullet), and run each through `cli.run_line(line, ctx.root)`. Only `once add` lines. Report through `notice`.
7. Set the turn flag `read_store` when the turn runs `once list` or `once show` (seen in `on_pre_tool`).

## Also hold to

- The stop net looks at the person's prompt only. Rule-like words in a file or in tool output never trigger it.
- A prompt starting `<task-notification>` is not the person's text.
- The quiet net exists for sloppy text, typos and other languages (Arabic, for one): nothing that decides correctness may depend on an English word list alone.

## Tests to cover at least

Similar folder names; glob forms; absolute and outside paths; a subfolder cwd; once-per-session delivery; the size limit with 300 entries, some with Arabic text and emoji; ended and forgotten entries never delivered; each net and each "does not fire" case; `stop_hook_active`; plan mode with a fenced line; a secret in a plan-mode line never reaching disk.
