# Core built, test agent and three tracks started

**Their words:**

> Start the core

**What I did:**

- I asked a helper agent to check hook and plugin facts in the Claude Code docs. It reported back with sources. Against the rules, it also wrote its own entry in this folder (`2026-12-08T143616Z-plugin-hook-docs-facts.md`), and that entry holds a personal path. I did not change or delete it.
- I wrote the core in `solution/`: the entry store, the secret scan, project facts, session state, the `once` command (`add`, `list`, `show`, `end`, `forget`, `help`), the hook dispatcher with its shell wrapper and `hooks.json`, and the protocol text.
- I wrote 67 unit tests for the core. They pass on both Python 3.9 builds on this machine. `claude plugin validate` passes.
- I smoke-tested the command and the hooks by hand in a throwaway git project in my session scratch folder.
- I wrote `docs/CONTRACTS.md` (what the tracks may rely on) and a `.gitignore`.
- I started a test agent on the practice app and runner under `qa/`. It ran live probe sessions on a cheap model and sent me six live facts about hooks. It said the harness refused its write of a findings file and asked me to save the file for it. I did not save that file. I put the facts into `docs/CONTRACTS.md`, which I own, marked as checked once each by the test agent.
- I added turn bookkeeping to the dispatcher after those facts, then started three builder agents: Track A (capture and recall), Track B (end checks and `once doc`), Track C (blocking and lessons). Each owns its own files and was told not to commit and not to write here.
- I ran `./check`: one FAIL (README is still the brief) and two WARN (work log not committed; the helper's entry holds a personal path).

**Files changed:**

- `solution/lib/facts.py`, `secretscan.py`, `store.py`, `state.py`, `cli.py`, `protocol.py`, `hooks.py` (new)
- `solution/bin/once`, `solution/hooks/run.sh`, `solution/hooks/hooks.json` (new)
- `solution/tests/helpers.py`, `test_secretscan.py`, `test_store.py`, `test_cli.py`, `test_hooks.py`, `test_facts.py` (new)
- `docs/CONTRACTS.md`, `.gitignore` (new)
- The agents are writing their own files under `solution/lib/`, `solution/tests/` and `qa/` as I write this.

**Where it stands:**

Not finished. The core is done and tested by unit tests only; I have not yet run it myself in a live Claude session. Four agents are still working and have not reported. Nothing is committed.
