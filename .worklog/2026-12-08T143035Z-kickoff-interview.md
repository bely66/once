# Kick-off interview: use, scope, testing, build split

**Their words:**

> given what u know about this project interview me based on what u understand so we can start iterating on building this and the testing strategy we should take to build this as a resilient tool
>
> Should be an initial interview top down, clearly understand how it will be use, and the objective to avoid building unnecessary things, and making sure we focus on the most important pieces and the 6 jobs they require let's go
>
> u only work inside this repo, don't access any folders outside of here

Answers they gave to my interview questions (three rounds, four questions each):

- Time budget: "through the night but we will use multi agent systems to speed things up and i have some principles in mind that we should respect initially and things should go well
make sure the interview questions are clear and specific"
- Objective: target = six jobs + never-keep-a-secret + corner cases, no extensions, one plugin; a table of mechanism per job, about 15 lines
- Capture: the session's own Claude notices and writes, hooks nudge, no model call and no network call; a who-does-what table per hook and the cost of the design, about 20 lines
- Store: committable files in `.once/entries/<id>.md`, ignored `.once/local/`, session state in the temp folder, CLAUDE.md only gets one-line fixes; reasons and cost, about 25 lines
- Starting point: "Design only, write from zero"
- Test sandbox: "i will run these on properietary projects i have so probably will run them in another claude session using the plugin, and if u want to create ur own tests and open source runs too, that would be great, but i wanna test it on real projects and i want none to be committed here by mistake"
- Test bar: the organizers' hard requirements, their own nine rules (model decides rules and code decides facts, general mechanisms only, never get in the way, compare with no plugin, 3 of 3, practice vs exams, no planted mistakes, remember and block first, weaker model and unfamiliar language), and what is not a requirement, about 35 lines
- Block rule: block after the first confirmed break, never at once; a table of six situations and three details, about 20 lines
- Exams: "i have the exams somewhere else written with a separate claude on a my vps, and whenever the plugin is done i will install it and run the exams independently as the organizers will"
- Stop net: fires only on a flag, at most once per turn; cue net, fix net, quiet net, their limits, and why it blocks instead of reminding next turn, about 20 lines
- qa/ folder: "Commit only what we run (Recommended)"
- Build split:  core written alone first, then three parallel tracks (capture and recall; lifecycle and files; enforcement and lessons) plus a fourth agent that owns tests; file ownership per part, rules for the split, direction for all builders, and the order of work, about 130 lines

**What I did:**

- I read the challenge brief, `check`, `try-plugin`, the plugin manifest, and the untracked `qa/` plan (README, scorecard, two case files).
- I interviewed them in three rounds of four questions and read their answers.
- I summarised what was agreed and listed the points I still see as open or in tension.
- I wrote no plugin code and started no helper agents.
- They told me the exams exist on their VPS, written with a separate Claude. I have not seen them.

**Files changed:**

- `.worklog/2026-12-08T143035Z-kickoff-interview.md` (this entry)

**Where it stands:**

Waiting for them. The interview is done and the design is agreed. I asked for a go-ahead to start the core, and flagged a few open points (the test agent's closed exam vs their VPS exams, seeded mistakes in `qa/`, facts about Claude Code hooks I want to check in the docs before writing the core).
