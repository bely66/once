# Host-fact probes on Haiku

**Their words:**

> Yes, run probes

**What I did:**

- I built a throwaway recording plugin and a small runner in the scratch folder, outside the repo. Its hooks write their input to a file; three probe modes add a marker as context, block Stop once, or answer allow and deny on named commands.
- I ran 10 Haiku sessions with `claude -p`, started with a clean environment: failed commands with injected context, Stop continuation in default and in plan mode, a subagent, and allow and deny in six permission modes. One preflight call came first. Total cost reported by the runs: about $0.11.
- I copied the 89 recorded payloads into `solution/tests/fixtures/hooks/2.1.339/`, with the home path, the scratch path and the session ids replaced, and checked that no personal value is left in them. They had agreed to leave this part for later; I did it now because the scratch folder can be cleared.
- When I went to write the answers into `docs/CONTRACTS.md`, I found a section already there, "Checked on a live session", written by a test agent in another session, with most of the same facts. I did not know about it before the run. I left it as it was and added a second block under it: what my run confirms and what it adds.
- I updated three open points in `docs/TESTING.md` as checked, added two new ones (rules inside a subagent, plan-mode cost), and listed all six permission modes.
- I ran the existing unit tests once to see the state: 410 tests in 65 seconds, 23 failures and 1 error. Other sessions have uncommitted changes in `solution/lib/` and `solution/tests/`; I did not touch them and did not look into the failures.
- The two plan-mode sessions wrote two plan files under the person's own `.claude/plans/` folder. That is Claude Code's behaviour in plan mode. I did not delete them.

**Files changed:**

- `solution/tests/fixtures/hooks/2.1.339/` (new, 89 files)
- `docs/CONTRACTS.md`
- `docs/TESTING.md`
- `.worklog/2026-12-08T152717Z-host-fact-probes.md` (this entry)

**Where it stands:**

Done for the five probes, one run each. Not tested: a hook allow or deny in plan mode, because the model tried no command there. Waiting for them on one design point the probes raised: a subagent does not get the rules delivered at session start.
