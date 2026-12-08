# Lesson ask cut to one line

**Their words:**

(no new message; Track C's agent reported back)

**What I did:**

- Track C's agent wrote two failing tests and then cut the lesson ask in `lessons.py` to one line of at most 300 characters, listing at most the last three steps.
- I ran the lesson tests myself: they pass. The agent reported the whole suite at 517 tests passing; that count includes tests another of their sessions added, which I did not run or check here.
- I committed only `lessons.py`, its test file and my work log entries. The tree holds uncommitted edits from their other session in other files; I left those alone.
- The shortened ask has not been seen in a live session.

**Files changed:**

- `solution/lib/lessons.py`, `solution/tests/test_lessons.py` (by Track C's agent)

**Where it stands:**

Done for this fix, committed, not pushed. Open: the README, strike and override in a live session, the `--protect` question.
