# Rules delivered to subagents

**Their words:**

> [pasted: instructions for subagent delivery, about 30 lines. Subagents should know the rules without the responsibility of recording new ones; register SubagentStart in hooks.json and handle the delivery in deliver.py. Six numbered parts: 1 what we inject (only project wide rules and lessons, the session-start format, no protocol text), 2 blocking rules (always first, with the allowed way), 3 context size (under around 2000 characters, the rest stays undelivered for that subagent and is injected on its first matching tool call), 4 delivery tracking (by subagent id, separate from the main agent), 5 responsibilities (a subagent never receives a credit line request, the stop net, or a lesson request), 6 tests (0, 3 and 40 project rules, ended rules not injected, masked secrets stay masked, blocking rules first)]

While I was working they also sent:

> are the tests available for the tracks to run them after they're done, and also would we be able to test this as we tested the main plugin in claude?

**What I did:**

- I registered SubagentStart in `solution/hooks/hooks.json` and added it to the handler list in `solution/lib/hooks.py`.
- In `solution/lib/deliver.py` I wrote `on_subagent_start`: every blocking entry first, then whole-project entries and lessons, in the start-text format, under 2,000 units, with the allowed way on each blocking line, and no protocol text. What does not fit is kept per subagent and comes at its first matching tool call. Delivery is tracked per subagent.
- I took the "say who decided and why" request out of the text a subagent gets at a tool call. The stop net and the lesson request already returned nothing for a subagent; I added a test for that and did not change them.
- I added 13 tests in `solution/tests/test_deliver.py`, class `SubagentStart`, covering their six cases plus tracking, the recorded payload, the hook file, and bad input. All 13 pass.
- I chose one thing they did not spell out: a blocking rule is injected even when it is scoped to a folder, because they asked for the subagent to know what is blocked before it tries.
- Another session was editing `deliver.py` and its tests at the same time. A helper I used was removed under me and the leftover logic changed twice; I adapted with small edits. One of that session's tests broke from my change (a subagent getting the main session's leftover rule) and I fixed it.
- I ran one live Haiku session with the real plugin on a temp project with two rules and one blocking rule. The subagent listed all three, gave the allowed way for the blocked one, and answered NO to having been told to run `once add`. Cost about $0.004.
- In that live run the session state showed no delivery record for the subagent afterwards. I think a hook of the main session saved the state file at the same moment and overwrote it, but I did not verify that. I did not change `state.py`.
- I ran the full unit suite: 468 tests in 93 seconds, 16 failures and 1 error. After my last fix, the failures I saw in the files I touched are in tests another session is adding (`test_capture`, `LiveSession`, `LiveStopNet`, and `test_many_matches_respect_the_room`). I did not look into them and cannot rule out every interaction.
- I documented the subagent contract in `docs/CONTRACTS.md`.

**Files changed:**

- `solution/hooks/hooks.json`
- `solution/lib/hooks.py`
- `solution/lib/deliver.py`
- `solution/tests/test_deliver.py`
- `docs/CONTRACTS.md`
- `.worklog/2026-12-08T153847Z-rules-for-subagents.md` (this entry)

**Where it stands:**

Done for the delivery and its tests, with one live run. Not finished: the per-subagent delivery record was lost in the live run, the full suite has failures from work in progress in other sessions, and the suite takes 93 seconds against the 60-second limit. Nothing is committed.
