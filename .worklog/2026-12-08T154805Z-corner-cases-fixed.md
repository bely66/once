# The 15 corner cases: fixed by four agents, checked, committed

**Their words:**

(no new message since the list of corner cases and the note about parallel agents; the helper agents reported back)

**What I did:**

- The core agent made my failing core tests pass: an approval record for lifting or removing a block, a scan of every field, the log-in rule, the wider auto-allow rule with a rewritten command for double quotes, a refusal for a `said:` end condition that names a branch, tag or date, and a switch for a quieter stop form.
- Track C's agent wrote a failing test and a fix for override and unblock approval, attribution, restoring a file, the arrow look-alike, a lesson that listed a read as a fix step, the approval phrase in the deny text, and a rule that quotes a forbidden command. Its two-session test of row 4 passed without a change. It added tests that record three known limits. It also found that its own lesson tests had not been asserting anything, and fixed that.
- Track A's agent wrote a failing test and a fix for left-over rules, the stop net firing too often, the two-per-session limit, the repeated-answer wording, and four findings from the real session.
- The live agent ran one real interactive session through `./try-plugin` with no flags (baseline, before the fixes) and three probes on a live session: a hook may rewrite a command; a Stop hook can continue a turn in a quieter form; that form continued 8 of 8 times on the default model.
- I routed each live finding to the agent that owns the code. I ran the whole suite myself: 492 tests, passing. I ran `./check`: the secret check passes.
- I saw changes in the tree that none of my agents reported: a `SubagentStart` hook with a handler in `deliver.py`, a `demo/` folder, `docs/TESTING.md` and work log entries from other chats. I did not write them. The suite passes with the `SubagentStart` change, and it sits in files I was committing, so it is in the commit. I left `demo/`, `docs/TESTING.md`, `qa/` and the other entries alone.
- I committed `solution/` and `docs/CONTRACTS.md` to main and told the live agent to start the second real session.

**Files changed:**

- `solution/lib/approval.py` (new), `cli.py`, `hooks.py`, `secretscan.py`, `store.py`, `capture.py`, `deliver.py`, `gate.py`, `cmdparse.py`, `lessons.py`, `solution/hooks/hooks.json`
- `solution/tests/test_corner_cases.py`, `test_gate_corner_cases.py`, `test_track_a_corner_cases.py` (new), `solution/tests/fixtures/` (new, not mine), and the older test files the agents updated
- `docs/CONTRACTS.md`

**Where it stands:**

Not finished. The fixes are committed, not pushed. None of them has run in a live session yet: the second real session is starting now. Case 6 (known limits in the README) waits for the README. `once add --protect` waits for their decision.
