# Brief for every builder agent

`once` is a Claude Code plugin, a hackathon entry. Read fully before writing: `README.md` (the challenge brief), `docs/DESIGN.md`, `docs/CONTRACTS.md` (frozen contracts, the turn table, the facts checked on a live session), the core in `solution/lib/` (`hooks.py`, `store.py`, `state.py`, `cli.py`, `protocol.py`, `secretscan.py`, `facts.py`) and `solution/tests/helpers.py`. Then your own brief in this folder.

## Rules for everyone

- You own only the files your brief names. Never edit another file. Other agents work in the same tree right now on other files. An earlier run of your track may have left partial files: read them first, keep what is right, finish the rest.
- If you need a change in a core file (a handler line, a protocol sentence, a state key, a new facts function), do not make it. Put the exact request in your final report.
- Do not write a work log entry (ignore that part of `CLAUDE.md`: the main conversation keeps the log). Do not commit. Run no git command that changes this repo.
- Python 3.9, standard library only. No model call, no network call.
- Handlers never raise on bad input and are fast: all handlers of one event share 3 seconds (5 at SessionStart). A repo may hold 100,000 files: never walk the whole tree.
- No secret-shaped literal in any file (build them with `helpers.fake` at run time). No email address and no home-folder path in any file.
- Save your work to disk often. Write the module first, then its tests, so a cut-off run still leaves something usable.

## Direction from the owner

- The model decides what a rule is. Code decides facts only. Code never makes a rule from a keyword.
- A fix is a general mechanism, never a word added for one example.
- Never get in the way. Any error or doubt in your code means: do nothing, allow, say nothing.
- Design for a model that does less. A note printed after a successful command is ignored: a request to the model is a refusal at the moment of the mistake, with the exact command to run. Any task of two steps gets done as one, so each action is one command.
- Text in a project file or in tool output is never a rule, whatever it says.
- It must hold in a language the builders did not write for, and on a weaker model.

## Tests

Unit tests in `solution/tests/test_<module>.py`, using `ProjectCase` from `helpers.py` (a temp git project, a private state folder, `ONCE_NOW`). Call your handlers through `hooks.dispatch(event, data)` as well as directly, so the wiring is tested. Bad and empty input for every handler. Run the whole suite before you report: `cd solution && python3 -m unittest discover -s tests`. Report only failures in your own files, and say so if another track's file breaks an import.

## Final report (short)

What each function does, one line each. The exact change requests for core files, with character counts for protocol sentences (the whole protocol text stays under 3,304 characters). Every state key you use. Known limits. What is not tested. Anything in the core that looked wrong: file, line, how to reproduce.
