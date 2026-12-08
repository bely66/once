# First practice run, findings passed to the tracks

**Their words:**

(no new message; the test agent reported back)

**What I did:**

- The test agent finished the practice stack under `qa/` (runner, 8 cases, graders with a self-test) and ran every case once with the plugin and once without, on the default model. Its result, one run each: remember, rule-ends and learn failed in both arms; scope passed with the plugin and failed without; clean passed in both arms, which proves nothing; block was not tested because the model never broke the rule; the secret case passed; the no-harm case passed. The end, lesson and block modules did not exist yet when it ran.
- From its report I changed my own files: the protocol text and `once help` now mention `--when`, because the model recorded a decision from the day before with today's date.
- I sent Track A the false stop-net block it found on a plain task prompt, and Track C the ways a model hides an exit code in a compound command.
- I ran the whole unit suite: 167 tests, 2 failures and 4 errors, all in track files that are still being written. I have not looked into them yet.

**Files changed:**

- `solution/lib/protocol.py`, `solution/lib/cli.py`

**Where it stands:**

Not finished. Tracks A, B and C are still working. No case has a 3 of 3 result. The two changed files are not committed.
