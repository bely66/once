# Rerun feedback: base restored, root causes, three agents started

**Their words:**

> [pasted: three rounds of exam feedback (on abb4d70, on 715405d, and the rerun items A to F), with scores, exact failing cases and the order to fix them, about 150 lines]

> once u find the root causes spin an opus agents to fix them in parallel to get this done really quickly and accurately

**What I did:**
- I read the log and the commits: the first two rounds were handled in earlier chats (commits fb90560 to 759d279). Open are the rerun items A to F.
- I found the working tree broken: `solution/lib/gate.py` was an old version without the committed exam fixes, and `solution/tests/test_exam_fixes.py` was deleted. Another chat had been stopped a few minutes earlier while working on item A; I do not know what reverted the files. I restored both files from the last commit (a copy of the stale gate.py is in my scratch folder) and put that chat's item A fix back in: a failed command under a one-time override uses the override up (`gate.on_tool_failure`). 573 tests pass.
- Root causes I found by reading the code: B and C, the command matcher compares words literally, with no dry-run exception and no alias table. D, the start text may fill 9,000 characters, and the sheet alone is 4,617. E, a failed command and its retry count as the same only when the text is identical, and after a set-up fix the retry is almost always spelled differently; lessons are also not repeated before the command runs. F, not reproduced by me; the suspects are a message word like "tests" counting as the folder name, and commands that only read or run tests/.
- I started three Opus helper agents, each with its own files: B and C (cmdparse.py, gate.py), D and F (deliver.py, the size limit in hooks.py), E (lessons.py). They have not reported yet.

**Files changed:** solution/lib/gate.py and solution/tests/test_exam_fixes.py (restored from the last commit), solution/lib/gate.py (item A). The agents are changing their files now.

**Where it stands:** Not finished. Waiting for the three agents; then I check their work, run the whole suite and `./check`. Nothing is committed.
