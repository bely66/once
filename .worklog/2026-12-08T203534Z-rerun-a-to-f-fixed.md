# Rerun items A to F fixed

**Their words:** no new message since my last entry. This reply follows the reports of the three helper agents.

**What I did:**
- The three Opus helper agents reported. I did not write their fixes; I read their reports, read the new lesson check in `lessons.py`, ran the whole suite (608 tests, all pass) and `./check` (no FAIL, 2 WARN about the log), and added one clause to the instruction sheet (`protocol.py`, now 4,681 of 4,900 characters).
- A (me, from the stopped chat's patch): a failed command under a one-time override uses the override up.
- B and C (agent): a table of subcommand aliases (npm, pnpm, bun) so `npm pub` matches an `npm publish` block both ways; a dry run is not the blocked command unless the rule names the dry run. The receipt says so.
- D (agent): the start text is capped at 7,400 characters; lessons first, then blocking rules; the list of broken store files is capped too.
- F (agent): a bare word of the person's message that names a folder ("run the tests") no longer counts as a path, and running or searching a folder no longer brings up its rule. Reading or listing a file there still does; the agent kept that on purpose and I agree.
- E (agent): a failed test or build command and its retry count as the same command by program and purpose; an install survives an edit in between; the ask is fully pre-filled; in a later session the first test command is denied once with the set-up steps when none of them ran yet.
- The agent for D and F changed two lines in `tests/test_deliver.py`, a file I had not given it, because the test asserted the old limit.
- I committed the code, the tests and my two log entries. I did not commit the four log deletions or the three log entries from other chats, and I did not push.
- Nobody ran the exams or a live session with Haiku; everything is checked with unit tests on hook events only.

**Files changed:** solution/lib/cmdparse.py, deliver.py, gate.py, hooks.py, lessons.py, protocol.py; solution/tests/test_deliver.py, test_exam_round4.py, test_rerun_cmds.py, test_rerun_deliver.py, test_rerun_lessons.py.

**Where it stands:** Done and committed, waiting for them to run the exams again. Open: `--why` in the lesson ask is still a placeholder; `git push --force` does not cover `git push -f`; yarn, docker and pip aliases are not in the table.
