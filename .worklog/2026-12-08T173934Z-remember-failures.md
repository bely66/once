# Remaining remember failures

**Their words:**
Yes, do them

**What I did:**
I probed `once add` first: one rule said in three wordings became three entries. I changed the same-rule check to compare the words that carry the meaning, so the rewordings are refused with the id, `--replaces` and `--keep-both`. A new rule on the same subject now ends with a hint that names the old entry and the `once end` command. A decision passed on from someone else gets its source built in code ("decided by X, passed on by <person>"), a missing name becomes "someone else, not named", and delivered lines say it came through the person. Scope is now written in plain words ("when doing X, whole project"). Tests for each are in `solution/tests/test_exam_fixes.py`. I did not run the exams.

**Files changed:** solution/lib/store.py, cli.py, deliver.py; solution/tests/test_exam_fixes.py, test_cli.py.

**Where it stands:** done and the suite passes (545 tests). I could not reproduce "the Friday rule stayed in force" from the report, so I only tested that an ended entry is no longer listed. Exams need to be run again by them.
