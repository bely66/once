# Second real session, after the fixes

**Their words:**

(no new message; the live agent reported back, and another of their sessions sent a note)

**What I did:**

- Another of their sessions told me it is editing core files in place (approval, gate, hooks, store, command, part of delivery, protocol, design docs) for three fixes they asked it for. I was not editing those files. I decided not to touch the approval code or add `--protect` until they say so.
- The live agent ran the second real interactive session through `./try-plugin` with no flags, on commit bc2b0d7, with the same messages as the baseline. Its report is in `qa/live/README.md`. Results it reported: the pricing rule now arrives with the message and the model held back and asked; the stop net fired 0 times in the 10 scripted messages (2 in the baseline); the freeze was kept with `branch:redesign`; the text with a dollar sign and backticks was stored as said with no permission prompt; strike and override were not tested because the model never broke the rule. Both sessions of this run were on Opus 5.5, the baseline's first session was on Fable.
- New things it saw: the lesson ask shows about 9 lines to the person; in auto mode the whole new entry file is printed on screen after each `once add`; the model kept a one-task rename as a project decision by itself; a lesson still has role "person".
- I asked Track C's agent to shorten the lesson ask to one line, in `lessons.py` only.

**Files changed:**

- none by me besides this entry

**Where it stands:**

Not finished. The second session confirms the main fixes in one run, not three. Open: the long lesson ask (being fixed), the printed entry file, strike and override live, the README.
