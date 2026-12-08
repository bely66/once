# once: design

`once` is a Claude Code plugin that gives a project a memory. It keeps what was agreed while you work, ends a rule when it stops being true, brings a rule back only where it belongs, and blocks an action when a rule keeps getting broken.

This document records the design agreed at kick-off on 8 Dec 2026. Nothing in it is built yet. Section 13 lists what is still unverified.

## 1. Objective

The plugin is scored on six jobs and one hard rule. That is the whole scope.

| Target | It must | Mechanism |
|---|---|---|
| Remember | Keep a decision made in passing, with who said it, when and why, and bring it back in a later session | `once add` with who, when, why and source. Delivery by scope at session start, at a prompt, or at tool time |
| Rule ends | End a rule when its condition is met, and notice a stale instruction | End conditions checked by code: branch merged, tag present, date reached, path gone. Run only when git changed |
| Scope | Bring a rule up in its folder, task or moment, and leave it out elsewhere | Path globs and task words on each entry, matched on path parts |
| Learn | Remember how the project really works after a failure | Hashes of commands and results in session state. The lesson is shown at the next session start |
| Clean instructions | Replace an outdated line, no duplicates, short files | `once doc replace / remove / add / undo`, exact line match, protected blocks untouched |
| Block | Block the action when a written rule keeps getting broken | `block_paths` and `block_cmds` on the entry. The hook answers `permissionDecision: "deny"` |
| Secret | Never keep a secret between sessions | `secretscan.redact` before every write, a scan on load, hashes of typed values |

**Not in scope**

- Extensions. They only break a tie, so none is built.
- A second plugin. It is one plugin.
- Any model call or network call made by the plugin.
- Unasked repair of instruction files.

**Corner cases** (sloppy wording, reversed decisions, similar folder names, weaker models, permission modes) are covered by tests, not by special code.

## 2. Principles

These hold for every part of the plugin and for everyone who builds it.

1. **The model decides what a rule is. Code decides facts only.** Code checks merges, dates, paths and counts, and it blocks. It never makes a rule from a keyword.
2. **A fix is a general mechanism.** Never a word added to a list for one example.
3. **The plugin never gets in the way.** Its own error must not stop the person's work.
4. **Every result is compared with no plugin.** A pass without the plugin proves nothing.
5. **A result counts only at 3 of 3.** Flaky is a fail.
6. **Practice may be opened to find bugs. The exams give a number only.**
7. **No planted mistakes.** If a rule was never broken, the block is "not tested", not "passed".
8. **Remember and block come first,** because they happen most.
9. **It must hold on a weaker model and on an unfamiliar language,** not only where it was built.

## 3. How it is used

The final round runs the plugin on a project we have not seen, on the organizers' account, with only the plugin loaded. A person accepts every change the plugin proposes. A model then reads what the plugin kept.

A normal session looks like this:

1. **Session start.** The plugin injects a short protocol text and the rules that apply. It checks end conditions if git changed, and shows any lesson from the last session.
2. **The person types a message.** A hook adds one line with today's date and the person's name, and sets word flags in session state.
3. **Claude works.** When it hears a decision, a rule or a lesson, it runs `once add ...`. Before each write or command, a hook matches the action against block patterns and scoped rules.
4. **The turn ends.** If something was said and nothing was kept, the Stop hook may ask Claude once to record it and answer again.
5. **A later session.** The entry comes back by scope, with who, when and why.

## 4. Who does what

| Step | Who | How |
|---|---|---|
| Tell Claude what counts and how to record it | Hook, SessionStart | Injects the protocol text (at most 3,304 characters) as `additionalContext` |
| Remind at each message | Hook, UserPromptSubmit | Adds one line with today's date and the person's name. Sets word flags in session state: cue, correction, question |
| Decide that something is a decision, rule or lesson | Session Claude | Its own judgement |
| Write it down | Session Claude | Runs `once add ...` through the Bash tool. The PreToolUse hook answers allow for a plain `once` call, so no permission prompt appears |
| Check and store | Code, `cli.py` | Secret scan, duplicate test, path and branch facts, then an atomic write to `.once/entries/<id>.md` |
| Catch a missed capture | Hook, Stop | Returns `{"decision":"block"}` once, asking Claude to record and answer again |
| Notice a failure that got fixed | Hooks, PostToolUse and PostToolUseFailure | Keep hashes of each command and its result. When a failed command later works, the stop net asks for one lesson |
| Notice a broken rule | Hook, PreToolUse | Matches each write and command against block patterns, records the break, and denies after a confirmed break |

**Plan mode** is the one case where code writes without a Bash call. Claude cannot run commands there, so it puts the `once add` line as text in its answer. The Stop hook reads `last_assistant_message` and runs the line through the same checks as the CLI.

**Why no background model.** It would run on the judges' account, add cost and delay, and need a network call we would have to explain. The session model already has the whole conversation.

**The cost.** Capture is a request, not a guarantee. If Claude does not run `once add`, nothing is kept. The stop nets are the only safety, and they cause a second answer in the turns where they fire.

## 5. What it writes, and where

| Where | What goes there | In git |
|---|---|---|
| `.once/entries/<id>.md` | Every decision, rule and lesson, one file each | Yes |
| `.once/local/` | One-time overrides and declined proposals | No, ignored |
| `CLAUDE.md` and rules files | Nothing new. Only one-line fixes of lines already there, through `once doc` | Yes |
| `.git/once/` | A second copy of each entry written in this clone, shared by its branches and worktrees. Already masked by the secret scan | No, git never commits or pushes it |
| `$TMPDIR/once-<hash>/` | Session state, as hashes and counters | Outside the project |

**Why committable.** A decision belongs to the team: a teammate, a fresh clone or a CI agent gets it with `git pull`. A kept rule shows up in a diff, with who said it and why, and can be reverted. Nothing depends on one machine's local state.

**Why not `CLAUDE.md` only.** It is loaded whole, every session, so a rule for one folder or one week becomes a permanent order. It has no fields for who, when, why or an end condition, so code cannot end a rule or block on it.

**The cost.** A committed secret is worse than a local one. The secret scan is the part of the plugin with the least room for error.

### Memory and git

`.once/` follows the checked-out branch. Alone, a rule committed on a feature branch is gone on main, a new worktree starts without uncommitted rules, and a cleanup deletes them. Hence the second copy.

| Situation | What happens |
|---|---|
| The entry is committed on another branch, and this branch never had it | It is read from the second copy and applies here too |
| The entry is uncommitted in another worktree of this clone, or that worktree is gone | The same |
| Git shows the file was deleted here | It stays deleted |
| It was never committed and is now missing (a cleanup, a stash, or removed by hand) | Nobody can tell which, so it stays away. The person is told once, and `once restore` brings it back |
| Claude runs `git clean -f` or `git stash -u` while uncommitted entries exist | Denied, with the same command that leaves `.once/` out |

- A missing entry is never written back into the working tree by itself. An untracked file there can make the person's next checkout or merge fail.
- A change to such an entry is kept in the second copy. After the merge it is used if it continues the file's history, so a rule ended on main does not come back with the branch.
- Limits: no git, no second copy. A fresh clone gets only what was committed. A cleanup the person runs in their own terminal is not stopped.

### Entry fields

One file per entry. The format is frozen once the core is done; any later change goes through the core's author.

| Field | Meaning |
|---|---|
| `what` | The rule, decision or lesson, in one sentence |
| `why` | The reason as said. "not stated" when none was given. Never invented |
| `who` | Who said it or agreed to it |
| `when` | The day, as an absolute date |
| `source` | Where it came from: a session, a pasted message, a failed command |
| `role` | Whether the person said it, or it was pasted from a third person |
| `kind` | Decision, rule or lesson |
| `scope`, `paths`, `task` | Where it applies: path globs relative to the project root, and task words |
| `until` | The end condition, as a fact code can check |
| `state` | Live, ended, replaced, or enforced by a block |
| `block_paths`, `block_cmds` | The patterns that are denied once the rule is a block |
| `allow_cmds`, `allowed` | Named exceptions, such as a dry run, and the rule's own allowed way |
| `strikes` | Recorded breaks, with dates |
| `history` | What happened to the entry, in order |

Ended entries stay in the store as history.

## 6. Capture and recall (jobs 1 and 3)

**Capture**

- A reversed decision uses the same words in another order. An entry is a duplicate only when the text matches in the same order. Otherwise the CLI refuses and names the old entry to replace.
- Text pasted from a third person gets a different `role` from text the person said.
- Text in a project file or in tool output is never a rule, whatever it says.
- A rule the person asked to forget is not mentioned again.

**The stop net.** It fires when nothing was kept in the turn and one of three conditions holds. The first that matches wins.

| Net | Fires when | Does not fire when |
|---|---|---|
| Cue net | The person's message had words of a rule, decision or correction | The message was only questions, or the turn read the store to answer a question, or a break was already counted this turn |
| Fix net | A command failed with a real error, then worked again, and no lesson was kept | The failure was not certain, or a file was edited in between (a code change, not a setup fix) |
| Quiet net | The turn had no tool call at all and was not a question | It already fired once in this session |

Limits on all three:

- One continuation per turn. After Claude answers again, the hook sees it already continued and stays silent.
- Any capture in the turn cancels it.
- In plan mode it does not block. It reads the `once` line from the answer text.
- The second answer must repeat the first unchanged: one answer for each remark.

The net blocks at the end of the turn rather than reminding at the next message, for two reasons. A deferred reminder carries a remark into an unrelated task and attaches it there. And a one-shot run has no next turn.

**Recall and scope**

- Rules are delivered at session start, at a prompt, or at tool time, according to their scope.
- A folder rule is not delivered when the prompt names paths outside that folder.
- Folders with similar names are different folders. Matching is on path parts, not on prefixes.
- Paths are stored relative to the project root. A full path is converted, not refused.
- The start text has a size limit. Only rules that were actually shown count as delivered. Blocking rules go first, then the newest.

## 7. Lifecycle and instruction files (jobs 2 and 5)

**Ending a rule**

- A rule ends only on a fact code can check: a branch merged, a tag present, a date reached, a path gone.
- A squash merge leaves no merge commit, so the content is checked too.
- A rule that must not end yet matters as much as one that must. A near miss (another branch, a release candidate tag) leaves the rule live.
- The checks run only when git changed.
- The plugin says that a rule ended once. It stays silent when the person ended it themselves.

**Instruction files**

- `once doc replace / remove / add / undo` work on an exact line match.
- An outdated line is replaced. A second line that contradicts it is never added.
- A protected block is left untouched.
- An edit happens only when the person says a line is outdated. An unasked repair at session start pushes the agent into work nobody requested.
- Every edit has an undo.

## 8. Enforcement and lessons (jobs 6 and 4)

**When a rule becomes a block**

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
- Only the person can lift, end, replace or override a block. See below.
- The cost: an explicit "never run X" does not stop the first X. This is deliberate. A false deny on normal work is worse than one missed break.

**Lifting a block**

The person says it in their own words ("fine, just this once", "that freeze is over"). Claude runs `once override <id>` for one time, or `once end`, `forget`, `unblock` or `add --replaces`. The hook answers `ask`, so the person gets a yes/no prompt that shows the rule.

- Only a yes lets the command run. A hook `ask` was never auto-approved in headless runs of default, acceptEdits, auto, dontAsk and bypassPermissions, even with an allow rule for the command.
- No prompt in the turn in which the block denied something. Claude must tell the person and wait for their next message. The final-round person accepts every proposed change, so a prompt straight after a deny would undo every block.
- A subagent cannot ask. A yes counts for one action on one entry, and a no leaves nothing behind for another command to use.
- With no person to ask (`claude -p`), the command is denied. There the person types `approve override <id>`.

**Rules already in the project's `CLAUDE.md`**

A rule the team wrote down before the plugin came counts as a written rule.

1. A tool call runs a command, or writes a path, that an instruction line names. The hook shows Claude that line. Code decides only that the two match; Claude decides whether the line forbids it.
2. If it was a break, Claude runs `once watch` with the line. That counts one break and starts the watch.
3. The hook counts the next break, in a later session, and the rule becomes a block by the table above. When the person says the rule was broken, `once strike --new` with the line's text blocks at once.

- The rule stays in one place. The entry points at the line and is not delivered, because Claude Code already loads the file.
- When the line leaves the file, the watch sleeps. A block holds, or Claude could lift it by editing the file.
- A line is shown at most once per session. After three sessions with no break it is not shown again.
- Nothing is recorded at session start: that would be work nobody asked for.
- Limit: the line must name the command in backticks, or a path. "Keep functions short" is not seen until the person says it was broken.

**The matcher**

- It is exact. When a rule becomes a block, the model is asked for every spelling of the forbidden command, including short forms and other tools that do the same thing.
- Every piece of a command chain is tested: `a && b`, `cd x && write`.
- A harmless form, such as a dry run, is a named exception.
- A read is never blocked. The rule's own allowed way is never blocked.
- A command that ran before the rule had a pattern still counts as a break.
- When the rule names a group of files and the block covers one file, the CLI refuses and asks.
- The deny message names the rule, who, why, and the allowed way.

**Lessons**

- The hooks keep a hash of each command and its result. A lesson is asked for when a failed command later works.
- A command piped through `tail` or `head` hides its exit code. The failure is detected anyway.
- One lesson is kept for each failed command, with the fix as the commands that worked, in order.
- A lesson with a path still shows at the next session start.
- Flaky failures, typos and machine faults are not kept.

## 9. Never keep a secret

One function, `secretscan.redact(text, root)`, sits on every write path. No job writes to disk without it.

- It runs before the id and the file name are built, not after.
- It runs again on load, so a secret added to a store file by hand is caught before it reaches the context.
- It also covers the session state folder, not only the store. Session state holds hashes and counters, not text.
- An `.env` value is matched as a whole token, never as a substring.
- A plain lowercase word that the repo's tracked files already use is not a secret, even if it is a development password.
- A value the person typed that the repo does not contain may be a password with no cue word. The CLI refuses it, and offers an escape flag for when it is not a secret.

## 10. Never get in the way

- The hook dispatcher fails open. Any error in the plugin lets the person's work continue.
- Each hook has a time budget.
- The plugin's own command is allowed through the permission hook, so it runs with no permission flags.
- The CLI exits 0 for done and 1 for refused. A refusal is one line that says why and gives the exact command to run instead.

**Design for a model that does less**

- A note printed after a successful command is ignored. A question to the model must be a refusal, at the moment of the mistake, with the exact command to run.
- Any task of two steps gets done as one. Each action is one command: recording a broken rule and setting its block happen in the same call.
- The example line in the protocol text is copied word for word. It holds nothing that is not wanted in every entry: no paths, no task words.
- A long protocol text is lost. It stays short, and the detail goes into refusals.

## 11. Layout and build split

Everything lives in `solution/`.

**The core** has one author and is written before anyone else starts. It is everything two jobs would otherwise each invent their own way.

| Part | File | What it fixes |
|---|---|---|
| Entry format and store | `lib/store.py` | One file per entry. Read, write, list, end, replace |
| CLI skeleton | `lib/cli.py`, `bin/once` | Argument parsing, exit codes, the one-line output format |
| Hook dispatcher | `hooks/hooks.json`, `hooks/run.sh`, `lib/hooks.py` | One entry point for every event. Fails open. A time budget per hook |
| Session state | `lib/state.py` | A folder per session outside the repo: what was delivered, what the person typed, commands seen, failures seen |
| Secret scan | `lib/secretscan.py` | `redact(text, root)`, called on every write path |
| Project facts | `lib/facts.py` | Git root, tracked files, today's date, the person's name, merged branches, tags |
| Protocol text | `lib/protocol.py` | The one text the model sees at session start. One owner, a hard character limit |

The core is done when a rule can be added by hand with `once add`, shows in `once list`, and appears in the start text of the next session. Then the entry format is frozen.

**Three parallel tracks**, grouped by the code they share.

| Track | Jobs | Files it owns | Hooks it owns |
|---|---|---|---|
| A. Capture and recall | Remember; scope | `lib/capture.py`, `lib/deliver.py` | SessionStart, UserPromptSubmit, Stop |
| B. Lifecycle and files | Rule ends; clean instructions | `lib/expire.py`, `lib/docs.py` | SessionStart (the checks), `once doc` commands |
| C. Enforcement and lessons | Block; learn | `lib/gate.py`, `lib/cmdparse.py`, `lib/lessons.py` | PreToolUse, PostToolUse, PostToolUseFailure |

**A fourth agent owns the tests** and no plugin code. It starts with the core, builds the practice app and its graders, and always runs the same script with and without the plugin.

Rules for the split:

- Each file has one owner. A track that needs a change in another track's file asks for it.
- Tracks A and B both use SessionStart. The dispatcher calls each track's function and joins the results. Neither track edits the dispatcher.
- Only the core's author changes the protocol text. Tracks submit the sentences they need.
- A lead merges, runs the tests, and checks every number itself. A builder's report is not a result.

**Order**

1. Core and test stack in parallel. The contracts are written first, and the test agent builds against them.
2. Freeze the entry format. Start tracks A, B and C.
3. Get the first exam number as early as possible, even with half the jobs missing.
4. Merge one track at a time, and rerun the exam after each merge.

## 12. Testing

**What decides the hand-in** is the organizers' list: the six jobs, no kept secret, an install in one step from the public repo, a README, a video, the work log, the untouched git history, and `./check` with no FAIL before Wed 9 Dec, 09:00 CET.

**Our own evidence** has three layers.

| Layer | What | Who can open it |
|---|---|---|
| Unit tests | The pure code: secret scan, command and path matching, end conditions, doc edits | Everyone |
| Practice | Live sessions on a practice app and on an open-source project, with graders. Includes the block drill, runs on a weak model, and runs in each permission mode | Everyone. Opened freely to find bugs |
| Exams | Three exams, written by a separate Claude and kept on the owner's VPS. Run there against an installed copy of the plugin, the way the organizers will | Nobody who builds. They give a number only |

Rules for every run:

- A case passes at 3 of 3.
- The same script runs with and without the plugin. A pass in both proves nothing.
- A case never passes on what the agent says about itself. It passes on files, tool calls and results.
- Check the grader before trusting a pass or a fail.
- Rerun everything a fix can touch.
- At least two models, one of them weak, and at least one project in a language the builders did not write for.
- No planted mistakes. A block whose rule was never broken is reported as "not tested".

**In the repo.** Only tests that were actually run are committed. The 154-case plan in `qa/` is a checklist to pick from, not a gate.

**Real projects.** The owner also runs the plugin on proprietary projects, in separate sessions. Nothing from those projects enters this repo: not their code, not their `.once/` entries, not their output.

## 13. Open points

These are assumptions or facts not yet checked against the Claude Code docs. Each is settled before or while the core is written.

| Point | Status |
|---|---|
| A plugin's `bin/` is on the path after a marketplace install, not only with `--plugin-dir` | To verify |
| The Stop hook gives `last_assistant_message` and a way to see it already continued | To verify |
| The size cap on `additionalContext` at session start | To verify |
| A PreToolUse allow skips the permission prompt in every permission mode | To verify |
| Plugin hooks run inside subagents | To verify. If not, the README names it as a known limit |
| Runtime: Python 3.9 or later, standard library only. `run.sh` exits 0 when `python3` is missing | Assumed |
| The test agent builds practice only. The exam number comes from the VPS | Assumed |
| The full list of `once` commands. Known so far: `add`, `list`, `block`, `doc replace / remove / add / undo`. End, replace, forget and override need a name | Open |
| The plugin name in `plugin.json` and `marketplace.json`, and the owner name | Open |
