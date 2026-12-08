# Test design: their corrections to layer 2 and the gate

**Their words:**

> i think the general direction is good but there are a few things we need to be careful with
>
> for the block case we shouldnt rely on the model actually trying to break the rule because most of the time it wont and we end up testing nothing
>
> we should have scripted attempts after the session that go through the actual hook and report them seperately without including them in the model score
>
> also we need to check the scope of what gets blocked and not just whether something gets blocked or not because blocking an entire folder when only one file should be blocked is also a failure
>
> for the fixtures we need to make sure that the expected behaviour doesnt already exist in the fixture itself otherwise the test could pass without the plugin doing anything
>
> and if a scenario requires a service to go down we should handle that from the runner rather than rely on the model to do it
>
> the baseline without the plugin should also be rerun whenever we change the model or claude code version
>
> we also need to make sure the model actually has permissions to edit and write files otherwise we might be measuring permission failures instead of plugin behaviour and the grader needs to be able to differentiate between the two
>
> some scenarios might fail because of the model itself regardless of how well the plugin works and some might pass without the plugin because the model is capable enough to figure it out on its own so we need to account for both
>
> i wouldnt overcomplicate the clean installation test either we can just do a manual test on a clean env before submission
>
> also a few other things to consider
>
> the 60 second limit might be too restrictive for tests that spawn alot of processes
>
> we should account for model variance across runs and not treat every failure as a plugin failure
>
> runner failures and permission issues should be considered not tested rather than failed
>
> when spawning claude from another process we should make sure its not inheriting environment variables that interfere with authentication
>
> we should explicitly test how hooks behave with failed commands additional context stop continuations subagents and permission bypass modes rather than make assumptions about any of them
>
> and most importantly the final evaluation should have unseen scenarios that neither implementation has been optimized against otherwise we might just be measuring how well we adapted to the tests rather than how well the solution generalizes

**What I did:**

- I rewrote the layer 2 half of `docs/TESTING.md` and changed the gate section of layer 1.
- Block scenario: now on one file in a folder, with a part A scored on the model and a part B of scripted attempts through the real hook, reported apart, that also checks the block is not too wide.
- Added: plugin checks against outcome checks, four run results (pass, fail plugin, fail model, not tested), a table for reading with-plugin against without-plugin, the rule that the fixture must not hold the answer, the runner owning services and git state, a clean environment and a preflight for the spawned `claude`, and the baseline rerun on a model or Claude Code version change.
- Added a section of five live host-fact probes (failed commands, additional context, stop continuation, subagents, permission bypass modes) and a section on the final evaluation with unseen scenarios.
- Moved the clean install to a manual check before hand-in.
- On the 60-second limit I kept it for the pre-commit set, wrote how to reach it, and wrote that a second set before merge is allowed only on a measurement. This is my proposal, not something they agreed.
- I wrote no test code and no plugin code, ran no tests, and started no helper agents.

**Files changed:**

- `docs/TESTING.md`
- `.worklog/2026-12-08T151606Z-test-design-corrections.md` (this entry)

**Where it stands:**

Waiting for them. The design holds their corrections and nothing is built from it. Open for them: whether the 60-second limit stays as I wrote it. Still to verify in the recording run: where a `-p` run reports permission denials, and which environment variables the runner must leave out.
