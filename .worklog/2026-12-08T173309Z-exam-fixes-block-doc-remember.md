# Exam feedback on abb4d70: fixes

**Their words:**
[pasted: exam feedback on commit abb4d70, scores, 10 failures and an addendum of 19 handling rules, about 90 lines]

**What I did:**
I read the gate, doc, lesson and CLI code. I changed `strike` so a person's correction blocks at once, and so a one-file pattern is refused when the rule, the person's words or a CLAUDE.md line names a group. `strike --new` now strikes an existing entry on the same rule. I added a hook that denies any edit reaching a protected block and points hand edits of instruction files to `once doc replace`. I added a hook that names a stale CLAUDE.md line when the person mentions its command. `--until` free text is kept as `said:<text>`, and `--when` now takes "last thursday" and similar, computed in code. I found and fixed a bug where "ModuleNotFoundError" was taken for a network fault (ENOTFOUND matched case-insensitively), so no lesson was asked for. The lesson ask now also comes at the moment the fix works. I added sheet lines and made the deny message show the exact approval line. I wrote unit tests in `solution/tests/test_exam_fixes.py` from the exact commands in the report. I did not run the exams, and I did not look at the Flask transcript (item 3).

**Files changed:** solution/lib/gate.py, docs.py, hooks.py, lessons.py, store.py, cli.py, facts.py, protocol.py; solution/tests/test_exam_fixes.py and four existing tests updated.

**Where it stands:** done for items 1, 2, 4, 6, 7, 8, 10, 14, 15, 16 and the date part of 5; 9 checked (no hook waits). Not done: 3, 5 (other failed checks), 6 to 9 of the addendum beyond what existed, 11 beyond free text. Exams need to be run again by them.
