# Agents cut off, restarted from what they left

**Their words:**

> continue

**What I did:**

- The app told me the four helper agents were cut off when the earlier process ended. I checked the disk: Track A had left `capture.py` and `deliver.py` with no tests, the test agent had left the practice app, the runner and the graders, and Tracks B and C had left nothing. The 67 core unit tests still pass.
- I saved the briefs for the tracks as files in `docs/briefs/`, so a restart does not depend on this chat.
- I started four helper agents again: Track A (finish and test its two modules), Track B and Track C (from nothing), and the test agent (finish the runner and do one shake-out run with and without the plugin).
- I set the plugin name to `once` and the owner name to the git user name in `plugin.json` and `marketplace.json`. They did not ask for these values; the brief asks for the owner name to be changed. Both files validate.

**Files changed:**

- `docs/briefs/COMMON.md`, `TRACK-A.md`, `TRACK-B.md`, `TRACK-C.md` (new)
- `solution/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`
- The agents are writing under `solution/lib/`, `solution/tests/` and `qa/` as I write this.

**Where it stands:**

Not finished. Four agents are working and none has reported. Nothing is committed.
