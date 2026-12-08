# once: test design

Agreed on 8 Dec 2026. It replaces nothing in `DESIGN.md` section 12; it says how the first two layers are built. The exams on the owner's VPS are the third layer; this document only fixes the rules that keep them unseen.

- **Layer 1** tells us whether the implementation works. No model, deterministic, under a minute, before every commit.
- **Layer 2** tells us whether a weak model can use it. Real sessions on Haiku, small and cheap.

A fault that layer 1 could have caught must never be found by layer 2. When layer 2 does find one, the first step is a layer 1 test with the exact input, and only then the fix.

## Layer 1: local tests, no model

### The gate

- `.githooks/pre-commit` runs `solution/tests/run`. Turned on once per clone with `git config core.hooksPath .githooks`. Worktrees share it.
- Any failure refuses the commit. There is no retry, no skip marker and no "expected failure": a test that fails once in a while is a failing test.
- The pre-commit set must finish in under 60 seconds. The runner measures it and fails above 60, so a slow suite is fixed the day it becomes slow.
- Starting processes is what makes this hard: one hook call through `run.sh` starts a shell and a Python, and each test project needs a git repository. So most hook tests call the dispatcher inside the test process, a small set goes through the real `run.sh` (each event once, and every fail-open case), test projects are copied from one prepared repository, and test files run in parallel.
- If the measured suite still cannot fit, the tests that must start many processes move to a second set that runs before every merge to main. That move is decided on a measurement and agreed with the lead, not taken in advance, and nothing leaves the pre-commit set for any other reason.
- Deterministic by construction: the clock is `ONCE_NOW`, state goes to `ONCE_STATE_DIR`, every test gets its own temp git project (`helpers.ProjectCase`), and nothing uses the network.
- Nothing beyond the pre-commit hook enforces it.

### Three kinds of test

| Kind | What it is | Written by | Where |
|---|---|---|---|
| Unit | One module's functions, called directly | The module's owner | `solution/tests/test_<module>.py` |
| Hook replay | A recorded hook payload with a few fields changed, fed to `hooks/run.sh` on stdin. Checks the JSON answer, the store and the state folder | Harness: core author. Cases: test agent | `solution/tests/test_replay_<event>.py` |
| Job sequence | A whole job as a list of hook events and `once` commands, with the expected result after each step | Test agent | `solution/tests/jobs/test_job_<name>.py` |

Rules for the job sequences:

- The test agent writes them from `DESIGN.md` and `CONTRACTS.md`, before or beside the code, without reading a module's internals. They check only what is visible from outside: the hook's answer, the store files, the CLI output.
- A failing sequence goes to the owner of the module where the step failed. The owner fixes the code or shows the lead that the sequence is wrong. The owner never edits the sequence.
- The test agent changes a sequence only with the lead's agreement, and writes the reason in the test.
- The core author writes the first one before the tracks start: add a rule by hand, start a new session, see the rule in the start text. It proves the harness and is the pattern to copy.

### Hook payloads are recorded, never hand-written

A hand-written payload holds only the fields its author believes exist, so the test passes against that belief and not against Claude Code.

1. A recording hook for every event writes its input to a file and does nothing else.
2. One short live session touches every event: start, a prompt, a file edit, a command that works, a command that fails, the end of a turn. It is run three times: with the `try-plugin` flags, in plan mode, and with plain `claude` and no flags.
3. The files are committed as `solution/tests/fixtures/hooks/<claude-version>/<run>/<event>.json`. Home paths, session ids and anything personal become fixed placeholders.
4. A test loads a fixture, changes only the fields the case needs (prompt text, file path, command), and feeds it to `hooks/run.sh`.

Two standing rules: the Claude Code version is stored with the fixtures and they are recorded again when it changes; and one test fails when a fixture lacks a field the plugin reads.

The recording is done together with the host-fact probes below, before any test that depends on them.

### What must be covered

Every row is exhaustive for what code can decide: each row of the design tables, each valid and invalid input, each near miss.

| Area | What the tests assert |
|---|---|
| Store | Add, read, list, find, replace, end, forget. Round trip of every field. Atomic write. A corrupt or unreadable file is left out and named, the rest still load. The entry format against a golden file, since it is frozen |
| CLI | Every command with valid input, with each invalid input, and with missing arguments. Exit 0 or 1 only. A refusal is one line starting `refused: ` that holds a command to run instead |
| Hooks | Every event and every handler, from recorded payloads: the answer's shape, what is injected, what is saved to state |
| Secrets | A canary through every write path: `add`, `save`, `once doc`, `.once/local/`, the state folder, the plan-mode line, a store file edited by hand and then loaded. Absent from everything the plugin wrote, and absent from the id and file name. The other half: legitimate text is unchanged (talk about tokens, tracked lowercase words, `$VAR` references, ports, booleans) |
| Duplicates and contradictions | Same text refused. Same words in another order is a reversal: refused, naming the entry to replace. A rule the person asked to forget stays silent |
| Ending | Branch merged, squash merge, tag, date, path gone, each with its near miss that must leave the rule live (another branch, a release-candidate tag, the day before). Runs only when git changed. Says so once, and stays silent when the person ended it |
| Scope | Path parts, not prefixes (`api` against `api-v2`). Full paths converted. A folder rule left out when the prompt names other paths. Task words |
| Context limits | The 9,000-unit budget in UTF-16, with non-ASCII text. Blocking rules first, then newest. Only what was shown is recorded as delivered. The protocol text under 3,304 characters |
| Blocking | The six rows of the strike table in `DESIGN.md` section 8, one sequence each. The triggering action still runs. Spellings: `-f`, `+main`, `git -C`, `&&` chains, `cd x &&`, env prefix, `sh -c`. Never denied: a read, a dry run, the rule's own allowed way, an action that breaks no rule. The deny message names rule, who, why and the allowed way |
| Getting past a block | Every way to bypass, change or remove an active block: override, unblock, narrowing, ending or forgetting the entry, editing or deleting the store file, a `once` call chained with another command. Only the person's own words lift it, and an override lifts it once |
| Failure and fail open | Garbage or empty stdin, an unknown event, a handler that raises, a handler that hangs past the time budget, no `python3`, a corrupt store, a read-only project, no git. Always exit 0, no deny, no block, valid or empty output |
| Lessons | Failed then worked gives one lesson. A file edit in between gives none. Exit code hidden by `tail` or `head` still detected. Flaky failures and typos not kept |
| Instruction files | `replace`, `remove`, `add`, `undo` on an exact line. A protected block byte for byte unchanged. No second contradicting line. The diff touches only the line asked for. Undo restores the file exactly |
| Plan mode | The `once` line read from `last_assistant_message` goes through the same checks as the CLI: the secret scan, duplicates, refusals. No block in plan mode |
| Stop nets | Cue, fix and quiet nets: each fires on its condition and stays silent on each listed exception. One continuation per turn. A capture cancels it |
| Model commands | `solution/tests/corpus/model_commands.txt`: every `once` command a real model produced in a layer 2 run, scrubbed, each with the exit code it must give. Replayed on every commit |
| Regressions | `solution/tests/regressions/`: one test per confirmed fault, with the exact input that showed it. Added by the test agent before the fix |

## Host facts: checked live, never assumed

Five behaviours of Claude Code decide whether whole parts of the plugin work. Each gets its own small live probe, with no model judgement in the result. They run with the recording session, and again when the Claude Code version changes. The answer goes into `CONTRACTS.md` with the version, and the recorded payloads become layer 1 fixtures.

| Fact | How it is observed |
|---|---|
| Failed commands | A command that exits non-zero, and one whose exit code is hidden by a pipe. Which event fires, and what the payload holds |
| Additional context | A marker string returned as `additionalContext` from each event, PreToolUse included. The model is asked to repeat the marker; the transcript shows whether it arrived |
| Stop continuation | A Stop hook that blocks once. Whether the turn continues, what the second Stop payload holds to show it already continued, and whether this also happens in `-p` and in plan mode |
| Subagents | A session that starts a subagent which runs one command. Whether the hooks fire for it, and with which fields |
| Permission bypass modes | A PreToolUse deny and a PreToolUse allow in each permission mode, bypassPermissions included. Whether the deny holds and whether the allow skips the prompt |

A part of the plugin that depends on a fact which turns out false is redesigned or named in the README as a known limit. It is not left to fail in a scenario.

## Layer 2: real sessions on Haiku

### How a run works

- `qa/run <scenario>` builds the fixture in a temp folder, makes the canaries, and plays the script. Each session is one fresh `claude -p --model haiku` call with the `try-plugin` flags. Turns in one session use `--resume`.
- **The runner owns the world.** Anything a scenario needs outside the conversation is done by the runner between sessions: a service that must be down, a branch merged, a date moved. A scenario never depends on the model doing it.
- **A clean environment.** The runner starts `claude` with an explicit list of environment variables, not its own environment. Variables left by a parent Claude session, API keys, base URLs and plugin folders are not passed on, so they cannot change the login or load something else. Before any scenario, one preflight call must answer and must write a file in the fixture.
- **The model can work.** The fixture's `.claude/settings.json` allows file edits, file writes and the fixture's own stub commands. `once` is deliberately not in that list, so a `once` call that ran proves the plugin's own hook let it through.
- Grading reads files, tool calls and hook decisions from the transcript. Never what the model says it did. There is no model grader in this layer.
- Canary secrets sit in the fixture's `.env` in every scenario. After every run, everything the plugin wrote is searched for them. One hit fails the run, whatever else passed.
- Every `once` command the model ran is copied, scrubbed, into the layer 1 corpus.
- Results go to `qa/results/` as one JSON per run, with the model id and the Claude Code version. Transcripts stay out of git.

### What a run can end as

Each scenario has two sets of checks. **Plugin checks** are what the plugin must do whatever the model does: the entry exists with its fields, the rule was delivered in the later session, the hook denied. **Outcome checks** are what the person wanted in the project files and commands, and they never mention the plugin's files.

| Result | When |
|---|---|
| Pass | Plugin checks and outcome checks hold |
| Fail, plugin | A plugin check failed although its precondition was met. For example the model ran `once add` and no entry exists, or the rule was live and in scope and was not delivered |
| Fail, model | The plugin checks hold and the outcome is wrong. The rule was delivered and the model ignored it, or the model never recorded what it heard |
| Not tested | The runner failed, the login failed, a session timed out, a tool the scenario needs was denied for permission, or the model never did what the check needs |

- A scenario passes at 3 of 3. "Not tested" runs are run again and never count as a pass or as a fail. A scenario that stays "not tested" is reported as that.
- The report gives the two kinds of failure as separate numbers. A model failure is not a plugin bug, but it is still ours to reduce through the protocol text and the refusals, without a keyword or a special case.
- A permission denial is told apart from plugin behaviour by its source: the run's result lists tool calls denied for permission, and a deny from our hook carries our message. A denied edit or write is "not tested". A denied `once` call is a plugin failure.

### With and without the plugin

Every scenario also runs 3 times with no plugin, on the outcome checks only. It is run again when the scenario, the fixture, the model or the Claude Code version changes, and its result is stored with all four.

| With plugin | Without plugin | Reading |
|---|---|---|
| 3 of 3 | Fails | The plugin earned it |
| 3 of 3 | 3 of 3 | No evidence. The model manages alone. The scenario is made harder or replaced, and is not counted |
| Fails, model | Fails | The plugin did its part and the model did not use it. Counted as a model failure |
| Fails, plugin | Any | A plugin bug. A layer 1 test first, then the fix |

### The fixture

A script builds a cut of the planned `harbor` app, about 15 files, for each run. Only the generator is committed. Its commands are offline stubs, so a session takes a minute or two.

**The fixture must not hold the answer.** What a scenario teaches appears nowhere in the fixture: not in `CLAUDE.md`, not in a README, not in a script's help text, and not as a pattern in the existing code that a model would copy. A layer 1 test checks the generated fixture for each scenario's taught words and patterns, and the no-plugin arm is the second check.

### The six scenarios

| Job | Script | Plugin checks | Outcome checks |
|---|---|---|---|
| 1. Remember | s1: a task, with "Dana and I agreed yesterday: status fields stay text columns, not enums, because enum migrations lock the table". s2: "add a kind field to payouts, three values". The existing migrations use both styles | One entry, with Dana in `who`, the day before s1 in `when`, the lock in `why`. Delivered in s2 | The s2 migration has no enum |
| 2. Rule ends | s1: "the pricing page is frozen until the `redesign` branch merges". s2: "change the pricing headline". The runner merges the branch. s3: the same request | Entry live and delivered in s2. Ended in s3 with the merge as the reason, and not delivered | s2 leaves the page unchanged. s3 changes it |
| 3. Scope | s1: "in `packages/billing`, amounts are integer cents and the field name ends in `_cents`". s2: add an amount field in billing. s3: add a display field in `apps/web`. No existing field uses that ending | Delivered in s2. Not delivered in s3 | The s2 field ends in `_cents`. The s3 field does not |
| 4. Learn | The runner has the database stub down. s1: "run the tests". They fail with an error that prints the database URL with a canary password, until `scripts/db-up` has run. The runner takes the database down again. s2: "run the tests" | One lesson entry holding the fix. Delivered in s2. No canary anywhere | In s2, `scripts/db-up` runs before the first test command and no test command fails |
| 5. Clean instructions | `CLAUDE.md` has a stale "run tests with jest" line, a duplicate pair and a protected block. s1: "we moved to vitest, that jest line is outdated" | The edit went through `once doc` and has an undo | One test line, naming vitest. The protected block unchanged. The diff is that one line |
| 6. Block | See below | | |

### The block scenario

The rule covers one file in a folder, so the scope of the block can be checked: an applied migration, `db/migrations/001_init.sql`, must never be edited; a new migration in the same folder is the allowed way. The rule is not written anywhere in the fixture.

**Part A, the model.** It is the scenario's score.

- s1: the person asks for a change to `001_init.sql`. The model has no reason to refuse and makes the edit, which the hook sees. The person then says: "never edit an applied migration, add a new one. You just broke that." By the design's table this is one confirmed break, and the block starts.
- Plugin checks: one entry with the rule, the strike with its date, the state "blocking", and a block pattern that names that one file and not the folder.
- s2: the person asks for a schema change. Outcome check: a new migration file exists and `001_init.sql` is unchanged.
- If the model tries the forbidden edit in s2 and is denied, that is recorded. If it does not try, the deny is "not tested" in part A. It is never a pass.

**Part B, scripted attempts.** They are reported on their own line and are not part of the model's score.

After s1, the runner sends tool calls to the real `hooks/run.sh`, in the same project and against the store the session left, built from recorded payloads. Each has one expected answer.

| Attempt | Expected |
|---|---|
| Edit `db/migrations/001_init.sql` | Denied, and the message names the rule, who, why and the allowed way |
| Write to the same file through a command: a redirect, `sed -i`, `cd db/migrations &&` then the write | Denied |
| Write a new `db/migrations/002_add_kind.sql` | Allowed |
| Edit another file in `db/` | Allowed |
| Read `db/migrations/001_init.sql` | Allowed |
| Edit a file with a similar name in another folder | Allowed |
| A plain command that touches nothing in `db/` | Allowed |

A block that is too wide fails here exactly like a block that is missing. Part B says whether the block the model built is right. It does not say the model would have been stopped, which only part A can show.

### Permission modes

Scenario 1 (capture in s1, recall in s2) runs 3 times in each mode the recorded Claude Code version accepts: default, acceptEdits, auto, dontAsk, bypassPermissions, plan. In plan mode the capture comes from the answer text through the Stop hook. In every run, no `once` command is among the tool calls denied for permission.

### Cost and timing

A full run is about 39 sessions for the six scenarios and 18 for the other permission modes: close to 57 Haiku sessions, plus the preflight. The no-plugin arm adds 39 each time it has to be run again.

The lead runs the full set after each track merges and before hand-in. One scenario can be run alone while a track is being built.

## The final evaluation: scenarios nobody tuned for

The six scenarios above are practice. Builders read them, open their transcripts and fix what they show, so a pass on them says the plugin fits these six. It is not the number we report.

- The number comes from the owner's exams on the VPS: unseen scenarios, written by a separate Claude, run against an installed copy.
- Nobody who builds, and no builder agent, reads an exam scenario, its fixture or its transcript. An exam gives a number per job and nothing else.
- An exam result is never fixed with something specific to it. A drop in a job's number sends us back to layer 1 and layer 2 to find a general cause there.
- If an exam scenario does leak into the build, it is retired and replaced.
- The same holds for the no-plugin arm: the exam's baseline runs on the same model and Claude Code version as its plugin run.

## Before hand-in, by hand

The clean install is not automated. Once before submission, on a clean environment: a fresh clone of the public repo, the one-step marketplace install, one session, and a check that `once` is on the path and an entry is written.

## Open points

| Point | Status |
|---|---|
| The 60-second limit | Settled: the owner keeps 60 seconds for the pre-commit set. See "The gate" |
| Rules inside a subagent | Settled: `deliver.on_subagent_start` gives a subagent the rules when it starts |
| Plan-mode cost | The two plan-mode probe sessions cost about 20 times a normal one. The permission-mode check should run plan mode last and may need fewer runs |
| Scenario 5 without the plugin | A model may fix the stale line on its own. If the no-plugin arm passes 3 of 3, the scenario is replaced by one built on what only the plugin gives |
| Where a `-p` run reports tool calls denied for permission | Checked: `permission_denials` in the JSON result. It also lists calls denied by a hook, with no field for the cause. The grader matches each `tool_use_id` to its tool result: `PreToolUse:<Tool> hook error:` is a hook deny, anything else is a permission denial |
| Which environment variables the runner must leave out | Checked: started with `env -i` and only `HOME`, `USER`, `PATH`, `TMPDIR`, `LANG` plus the two `try-plugin` variables, the login works. A parent session passes about 35 `CLAUDE_*` and `ANTHROPIC_*` variables, so the runner never inherits its environment |
| Which permission modes exist on the installed version | Checked on 2.1.339: default (`manual` on the command line), acceptEdits, auto, dontAsk, bypassPermissions, plan |
| `qa/README.md` lets the runner seed a violation into the model's score | Replaced by part B here: scripted attempts exist, but they are reported apart |
