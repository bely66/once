**Their words:**

> Yes add the fix to these three and make sure to communicate that in the design

> Tool loaded.

**What I did:** I built three fixes. (1) Lifting a block is now a yes/no prompt, with the typed phrase as fallback; no prompt in the turn where the block just denied something. (2) When an action matches a line in CLAUDE.md, Claude is shown the line, and `once watch` starts counting breaks without copying the rule. (3) A second copy of the memory in `.git/once/` keeps rules across branches and worktrees, `git clean -f` and `git stash -u` by Claude are denied while entries are uncommitted, and `once restore` was added. I wrote the design into DESIGN.md and CONTRACTS.md. Live Haiku runs showed a bug (the typed phrase still raised the prompt), which I fixed and reran. The full suite then passed: 518 tests, 95 seconds. I sent one heads-up to another session of theirs about the files I was editing. A yes clicked in an interactive session, and Claude running `once watch` by itself, were not tried live.

**Files changed:** solution/lib/ (mirror.py and written.py new; approval.py, cli.py, deliver.py, gate.py, hooks.py, protocol.py, store.py), solution/tests/ (test_implied_cases.py new; helpers.py, test_corner_cases.py, test_gate_corner_cases.py), docs/DESIGN.md, docs/CONTRACTS.md, docs/TESTING.md

**Where it stands:** done, not committed.
