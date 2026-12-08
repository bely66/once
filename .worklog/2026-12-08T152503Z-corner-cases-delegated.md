# Tracks committed; 15 corner cases split across four agents

**Their words:**

> Yes, apply and commit

> [pasted: a list of 15 corner cases they found while testing, about 150 lines. They want a failing test before each fix. Blocking (Track C): the agent can remove its own block through unblock, override, end, forget and add --replaces, and needs the person's explicit approval in their last message; override attribution; restoring a file with git checkout/restore must not be blocked; an arrow in plain text read as a write; verify row 4 of the block table over two sessions with PostToolUse; three known limits to document only. Secrets (core): not every field is scanned (--task, --until and others); a log-in value with no pattern should be refused. Delivery (Track A): rules that do not fit the start text are lost; test with 60 rules and never cut the protocol text. Stop net (Track A): it fires too often, keep the valid case, at most 2 per session, do not lose the original answer. Own commands (core): the auto-allow rule is too strict for dollar signs, backticks and a few chains. Live validation: run one real session with ./try-plugin and no extra flags.]

> make sure you're using parallel agent to not exhaust the main thread context

**What I did:**

- I applied the core changes the tracks had asked for (time limit, long tokens, single-quoted text, override and unblock always go to the person, protocol sentences, help text), added tests, ran the whole suite (366 tests, passing) and committed the core changes and the three tracks' files to main.
- I wrote `solution/tests/test_corner_cases.py` for the core cases (1, 7, 8, 14) and ran it: 18 of 28 tests fail, as intended before the fix.
- I sent Track C's agent cases 1 to 6 and Track A's agent cases 9 to 13, each with the instruction to write and show the failing test before fixing.
- After their message about parallel agents, I started a core agent to make my failing tests pass (the approval record, scanning every field, the log-in rule, the wider auto-allow rule), and a live-validation agent for the real `./try-plugin` session, which first checks on a live session whether a hook may rewrite a command.
- I flagged nothing to them yet about one risk: with the approval phrase, a person who says "this one time, do it" in their own words gets a refusal that tells them what to type. I will say so in my reply.

**Files changed:**

- `solution/lib/hooks.py`, `secretscan.py`, `protocol.py`, `cli.py`, `docs/CONTRACTS.md`, `solution/tests/test_hooks.py`, `test_secret_cases.py` (committed)
- `solution/tests/test_corner_cases.py` (new, failing on purpose, not committed)
- The four agents are writing under `solution/` and `qa/live/` as I write this.

**Where it stands:**

Not finished. Four agents are working on the 15 cases. None has reported. The fixes are not committed.
