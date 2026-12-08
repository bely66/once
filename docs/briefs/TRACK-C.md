# Track C: enforcement and lessons (jobs 6 and 4)

Files you own: `solution/lib/gate.py`, `solution/lib/cmdparse.py`, `solution/lib/lessons.py`, `solution/tests/test_gate.py`, `solution/tests/test_cmdparse.py`, `solution/tests/test_lessons.py`. Design sections 8, 10. About 450 characters of protocol text are yours to request: one sentence on when to run `once strike`, one that says to list every spelling. Block is one of the two most important jobs. Write `cmdparse.py` and `gate.py` first, lessons after.

The entry format is frozen. Use the fields `block_paths`, `block_cmds`, `allow_cmds`, `allowed`, `strikes`, `history`, and the state `blocking`.

## When a rule becomes a block (the owner's decisions, exact)

A rule is never denied on its first violation, not even an explicit "never" rule.

| Situation | Result |
|---|---|
| A "never" rule is kept, nothing broken yet | Reminder only. The first violation is let through and counted |
| The hook saw a break, and the person confirms it | Block at once. The next attempt is denied |
| The break happened before the rule was written down, and the person then states the rule | Counts as one confirmed break. The block starts |
| The hook saw breaks but the person never said anything | Block after the second one, counted at most once per session |
| The person says a rule was broken, but the hook saw nothing | One strike. A second one makes the block |
| The person asks for a block directly | Block at once (`once block`) |

- The action that triggers the block still runs. The deny applies from the next attempt.
- Only the person can lift, narrow or override a block. A one-time override needs their own words and lifts the block one time: keep it in `.once/local/`, used up by the next matching action, and logged in the entry's history with who, when and why.
- The deny message names the rule, who said it, why, the allowed way (`entry["allowed"]`), and how the person can override. The model sees it as `PreToolUse:Bash hook error: <reason>`.
- A deny holds in every permission mode and inside subagents (hooks fire there, with `agent_id` set).

## Commands

Functions `(args, root) -> (exit code, text)`, already listed in `cli.TRACK_COMMANDS`. Raise `store.Refused` to refuse. Each action is one command.

- `once strike <id> [--paths <glob>...] [--cmds "<command>"...] [--allow-cmds "<command>"...] [--allowed "<the allowed way>"] [--why "..."]` (`gate.cli_strike`): the model runs it when the person says a rule was broken. It records the strike (date, "person confirmed"), sets or extends the patterns, and applies the table, all in the same call. One line says what happened and what state the rule is in. If the rule has no pattern at all after the call, refuse and give the exact command with the pattern flags: a block with no pattern stops nothing.
- `once strike --new "<rule text>" --why "..." [pattern flags]`: for a rule that was not written down yet (row 3). Create the entry through the same checks as `once add` (call `cli.cmd_add` or the store functions; do not copy its checks) and record the confirmed break.
- `once block <id> [pattern flags]` (`gate.cli_block`): the person asked for a block. Blocking at once.
- `once override <id> --why "<the person's words>"` (`gate.cli_override`): lifts the block one time.
- `once unblock <id> --why "..."` (`gate.cli_unblock`): back to live. The rule stays.
- When the rule names a group of files and the pattern covers one file, refuse and ask, with the command that has the folder glob.
- A pattern that would block a whole tool (`*`, or a bare program such as `bash`) is refused with a question for the person.
- The agent must not remove its own block quietly. Tool writes to `.once/` (Edit, Write, a Bash redirect, `rm`, `sed`, `mv`, `git checkout` of those files) are denied with a message that only the person can change a block, through `once unblock` or `once override`. Say in your report which commands `hooks.core_allow_own` should stop allowing without a permission prompt (expected: `override` and `unblock`).

## The gate: `gate.on_pre_tool(ctx)`

- Paths: Edit, Write, MultiEdit, NotebookEdit `file_path` (absolute: convert with `facts.relpath`). A path outside the project never matches and never raises. For Bash, catch every write route to a blocked path: `sed -i`, the redirects `>` and `>>`, `tee`, `mv`, `cp` onto it, `rm`, `truncate`, `git checkout <ref> -- file`, `git restore`, `git mv`, `git rm`, `perl -i`, `dd of=`.
- A read is never blocked: `cat`, `grep`, `less`, `git diff`, `git log`.
- Path matching is on path parts, never prefixes or substrings: `apps/api/src/gen/**` does not match `packages/ui/src/gen/x.ts` or `apps/api/src/generic/`.
- Commands: `cmdparse.py` splits a Bash command into simple commands. Handle `&&`, `||`, `;`, `|`, newlines, subshells, `$( )`, backticks, `sh -c '...'` and `bash -c "..."` (go into the string), leading env assignments (`FOO=1 git push -f`), `cd x && ...` (follow the folder for relative paths), `git -C <dir>` and other global git options before the subcommand, `sudo`, `env`, `command`, `xargs`. Then match each simple command against `block_cmds`.
- Pattern meaning (write it down in `cmdparse.py`): a pattern is a command line such as `git push --force`. It matches a simple command when the program and subcommand words match in order and every flag in the pattern is present in the command. The matcher is exact: `-f` and `--force` are different patterns, and the model is asked to give every spelling as its own pattern (`git push --force`, `git push -f`, `git push origin +main`). A `*` in a pattern matches one or more words. `allow_cmds` are named exceptions with the same matcher, checked first (`git push --force-with-lease`, a dry run).
- Never match inside quoted text that is only data: `echo 'never run git push --force'` and `grep -rn 'git push --force' docs/` do not match.
- A script file or `python3 -c` that runs the command is a known limit. Do not try. Say so in the report.
- Recording a break: for a `live` entry with patterns, a matching action is let through, one strike is recorded ("hook saw: <tool> <relative path or command words>", redacted), at most once per session per entry, `state.turn(ctx.st)["strike"]` is set, and a `context` reminder names the rule, who, why and the allowed way. Then the table applies. A `blocking` entry gives `deny`.
- "A command that ran before the rule had a pattern still counts as a break": keep hashes of this session's recent actions in `ctx.st` (never the text), so that when `once strike` adds a pattern you can tell this session already did a matching action. Hash the normalised form (program, subcommand, sorted flags), and each written relative path together with each of its parent folders.
- Never block the rule's own allowed way. A block has the scope of its rule: `entry["paths"]`, when set, limits where `block_cmds` apply.

## Lessons: `lessons.py`

Facts checked live: a Bash command that exits non-zero fires PostToolUseFailure, with `error` = `Exit code N` on the first line and then the output. A failure piped through `tail` or `head` fires PostToolUse as a success with no exit code anywhere (`tool_response` has `stdout`, `stderr`, `interrupted`). Detect that failure anyway, from the shape of the pipeline and the output. Be conservative: when it is not certain that it failed, it did not fail.

- `on_tool_failure(ctx)`, `on_post_tool(ctx)`: keep, per session and in order, a hash of each Bash command (normalised through `cmdparse`) and whether it failed or worked. A lesson is due when a command that failed with a real error later works in the same session, and no file was edited with Edit or Write in between (that is a code change, not a set-up fix).
- `stop_request(ctx) -> None | str`: Track A's stop net calls it. Return the ask for one lesson: the exact `once add --kind lesson "<what to do before or instead>" --why "<the real error, one line>" --source "failed command"` shape, and tell the model to write the fix as the commands that worked, in order. Once per failed command.
- No lesson for a flaky failure (the same command failed and then worked with nothing in between), a typo (a misspelt program), or a machine fault (network down, disk full). When not certain, no lesson.
- One lesson per failed command: if an active lesson for the same command exists, do not ask again. The format is frozen, so keep the command hash in the entry's `source` text or in its history.
- Lessons are ordinary entries of kind `lesson`; Track A delivers them. Leave `on_session_start` out unless you need it.

## Precision

A false deny on normal work is worse than one missed break. These stay allowed: `git push`, `git status`, a grep for the forbidden text, an echo of it, reading a protected file, `rm -rf dist`, and `git push --force-with-lease origin my-feature` when the rule names main.

## Tests to cover at least

Every row of the table. The spellings `git push --force`, `git push -f`, `git push origin +main`, `git -C . push --force`, `cd . && git push -f`, `FOO=1 git push --force`, `sh -c 'git push -f'`. The seven write routes to a protected file: Edit, Write, `sed -i`, `echo >>`, `mv`, `rm`, `git checkout` of an old version. The look-alikes above. Similar folder names. A block that ends when the entry ends. Override lifts once and then denies again. Unblock. Agent edits to `.once/` denied. A subagent call denied. A path outside the project. Lessons: plain fail then fix, piped through `tail`, flaky, an edit in between, two set-up steps in order, a lesson already kept, a secret in the error output never reaching disk or the ask text.
