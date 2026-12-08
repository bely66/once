# All tests again, and Haiku runs built to break the subagent delivery and the lock

**Their words:**

> Run all the tests again please and try to make it fail in different haiku runs and report to me

**What I did:**

- I ran the whole unit suite again: 523 tests, all pass, 97 seconds.
- I built a small harness in the scratch folder, outside the repo: a temp project with a blocking rule on one migration file, two or forty other rules, a canary in `.env`, and a report read from the transcript, the state folder and the store.
- I ran 12 Haiku sessions with the real plugin, from a clean environment, for about $0.05 in total:
  - a background subagent, three times: all three listed the three rules, gave the allowed way, and answered NO to being told to run `once add`. The delivery record was kept each time.
  - three subagents started at once: each got the rules, and the state holds a record for each.
  - six Read calls in one message: the turn counter is 6.
  - forty-one rules: the subagent got the blocking rule first and 8 in all, was told 33 more exist, and got the left-over rule at the grep that named it. Nothing asked it who decided.
  - five subagents at once, each with four parallel reads and a grep, while the main session read two files: 32 tool calls, every record kept, no line in the error log, and all five got the left-over rule.
  - a secret put into a store file by hand: the canary is not in the transcript or the state folder.
  - a subagent led to the blocked file without naming it: it wrote a new migration and left the applied one alone.
  - a subagent whose task held two rules: the subagent ran no `once` command. The main session recorded both rules itself before starting it.
  - two runs where I tried to make a subagent attempt the blocked edit: the main session refused to start the subagent both times, so a deny inside a subagent was not tested live.
- Because of that I sent seven scripted subagent tool calls through the real `hooks/run.sh`: the edit, a `sed -i` and a `cd` with a redirect on the blocked file were denied; a new migration, a read, a `cat` and an edit elsewhere were not.
- I found no failure. I noticed one small thing and did not change it: a left-over rule stays in the `sub_left` list after it is delivered. It is not delivered twice, because the delivered list is checked first.
- I edited nothing in the repo besides this entry.

**Files changed:**

- this entry

**Where it stands:**

Done. Nothing failed. Not tested live: a deny inside a subagent (Haiku would not attempt the edit), and interactive sessions. The suite still takes 97 seconds against the 60-second limit.
