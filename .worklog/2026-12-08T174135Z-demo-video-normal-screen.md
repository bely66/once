# Demo video: switching to the normal Claude Code screen

**Their words:**

> yes switch and i the demo could run now with this version and the remaining improvements shouldn't be a blocker so prep the 3 minutes video now

> how can i accept it

**What I did:**

- I rewrote the recorder to play Claude Code's normal screen, and added three scenes to the script about a rule that is blocked. I removed the printer the first version used.
- I made the demo folder `~/harbor` and tried the recorder. It stopped where Claude Code asks whether to trust that folder, which is theirs to answer. A try to open that question in their Terminal panel failed because the shell there was slow to start.
- I checked that the normal screen is drawn correctly, and started a test of the new block scenes. It had not finished when I wrote this.
- They asked how to accept the trust question; I told them the steps.

**Files changed:** `demo/record`, `demo/scenes.yaml`; `demo/show.py` removed. Nothing is committed.

**Where it stands:** Blocked on them answering the trust question. The new video is not recorded yet.
