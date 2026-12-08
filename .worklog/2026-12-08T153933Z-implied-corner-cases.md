**Their words:**

> any other corner cases or implied things like these that we should think about covering

**What I did:** I compared the challenge README with the design, the 154-case list and the plugin code, and tried a few cases with the real `once` command and hooks in throwaway projects. I listed the gaps: the exact approval phrase for lifting a block, rules already in CLAUDE.md, memory lost through git, answers the person gives without typing a message, rules said from a subfolder without git, and a different temp folder. I also ran the unit tests twice: the second run gave 17 failures and 2 errors of 484, while files were being changed by something other than me. I ran `./check`: 1 FAIL, the README is still the brief.

**Files changed:** none

**Where it stands:** done as a question; waiting for them to choose what to fix.
