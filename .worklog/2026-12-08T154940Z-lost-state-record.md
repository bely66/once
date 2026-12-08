# Looked into the lost delivery record: a race in the session state

**Their words:**

> Look into it don't edit

**What I did:**

- I read `solution/lib/state.py` and the dispatcher. Each hook process loads the whole session state file when it starts and writes the whole file back when it ends. The write is atomic, but nothing stops two hooks from loading the same old copy.
- I reproduced it outside the repo, in the scratch folder, by calling the real `hooks/run.sh`. SubagentStart alone keeps its delivery record. SubagentStart fired at the same moment as the main session's PostToolUse and Stop lost the record in 30 of 30 trials, while still answering with the rules. Stop finished about 0.01 s later and wrote its older copy over it.
- I checked whether it is only about subagents. It is not: two PreToolUse hooks fired at the same moment, as for two tool calls made in parallel, left the turn's tool counter at 1 instead of 2 in 20 of 20 trials.
- I listed the state keys the handlers write, to see what else can be lost.
- I edited nothing in the repo, as they asked. I did not test a fix.

**Files changed:**

- this entry

**Where it stands:**

Done as an investigation. The cause is confirmed by reproduction, not fixed. Waiting for them on who fixes it.
