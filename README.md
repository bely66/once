# once: a project memory for Claude Code

`once` is a Claude Code plugin. It keeps what you agree while you work, with who said it and why, and brings it back in later sessions only where it applies. It ends a rule when its condition is met, and it blocks an action when a written rule keeps getting broken.

It is an entry for the "Never say it twice" challenge. The plugin is in `solution/`.

## Install

You need macOS or Linux, git, and `python3` 3.9 or later on the path. The plugin uses the Python standard library only.

In Claude Code, from this repo's marketplace:

```
/plugin marketplace add <owner>/<repo>
/plugin install once@once
```

Or load it from a checkout, without installing:

```bash
claude --plugin-dir /full/path/to/this-repo/solution
```

If `python3` is missing, every hook exits quietly and Claude Code works as if the plugin were not there.

## What it does

| Job | How |
|---|---|
| Remember what was agreed, and why | Claude records a decision with `once add`, with who said it, the day and the reason as said. Later sessions get it at the start, or when the work reaches its folder or task |
| Know when a rule stops applying | A rule can end on a fact that code checks: a branch merged, a tag present, a date passed, a path gone. A line in `CLAUDE.md` that names a missing path or script is reported |
| Apply a rule only where it belongs | A rule can carry path globs and task words. It is delivered when a message or a tool call touches them, and left out elsewhere |
| Learn from what went wrong | When a command fails and later works after a set-up step, Claude is asked for one lesson, with the commands that fixed it |
| Keep the instructions clean | `once doc replace / remove / add / undo` changes one exact line of an instruction file. It refuses duplicates and leaves protected blocks alone |
| Stop a rule being broken again | A rule becomes a block after a break the person confirms, or after a second break the hook saw. A block denies the action in every permission mode |

The model decides what a rule is. Code decides facts only: it matches paths and commands, checks git and dates, counts and blocks. It never makes a rule from a keyword.

### Blocks

- A rule is never denied on its first violation. The first break is let through and counted.
- The deny message names the rule, who said it, why, and the allowed way.
- Only the person can lift, end or replace a block. They get a yes/no prompt for that one command, or they type `approve <action> <id>` in their message. An approval is good for one action on one entry.
- Restoring a blocked file to its committed version (`git checkout -- <file>`, `git restore <file>`) is allowed.

### Secrets

Nothing is written without a secret scan, and the scan runs again when entries are loaded.

- Known key shapes, passwords in URLs, `Authorization` headers, `-u user:password`, `--password` flags, and a value after a cue word such as `password is` or `pw:` are masked. The entry keeps the sentence and the name, never the value.
- A value from the project's `.env` files is replaced by its variable name. Values under 8 characters and plain lowercase words are not treated as secrets.
- A value with no pattern that looks like a password, or any letters-and-digits token next to log-in wording, is refused. `--not-secret` is the escape.
- Email addresses and home-folder paths are removed too, because entries are committed.

## What it writes, and where

| Where | What | In git |
|---|---|---|
| `.once/entries/<id>.md` | One readable file per decision, rule or lesson | Yes, yours to commit |
| `.once/.gitignore` | One line that ignores `.once/local/` | Yes |
| `.once/local/` | One-time overrides and the undo record for `once doc` | No, ignored |
| `.git/once/` | A second copy of each entry written in this clone, so a rule is not lost on a branch switch or a cleanup. Already masked | No. Git never commits or pushes it |
| `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `.claude/rules/*.md` | Only one-line edits through `once doc`, when the person says a line is outdated | Yes |
| `$TMPDIR/once-<hash>/` | Session state: hashes, counters, flags, approvals, an error log. No prompt text and no command text | Outside the project |
| `$CLAUDE_ENV_FILE` | One line that puts the plugin's `bin/` on the path, at session start | Outside the project |

The plugin writes nowhere else. It makes no network call and no model call. It runs `git` to read facts about the project.

`ONCE_NOW=YYYY-MM-DD` overrides the clock, and `ONCE_STATE_DIR` moves the state folder. Both exist for tests.

## Commands

Claude runs these. You can run them too, from the project folder, when the plugin's `bin/` is on your path.

```
once add "<text>" --why "<reason>" [--who <name>] [--when <date>] [--paths <glob>] [--task <word>] [--until <condition>]
once list [--all]
once show <id>
once end <id> --why "<what happened>"
once forget <id>
once strike <id> [--paths <glob>] [--cmds "<command>"] [--allowed "<what to do instead>"]
once block <id>
once override <id>
once unblock <id>
once watch --file <file> --line "<exact line>" --cmds "<command>"
once restore
once doc replace --file <file> --old "<exact line>" --new "<line>"
once help
```

`--until` takes `branch:<name>`, `tag:<name>`, `date:<YYYY-MM-DD>`, `gone:<path>` or `said:<text>`.

A command answers in one line. Exit 0 means done. Exit 1 means refused, with the reason and the exact command to run instead.

## Hooks

One dispatcher handles every event. It always exits 0, and a handler that fails or runs out of time is skipped.

| Event | What the plugin does |
|---|---|
| SessionStart | Adds a short protocol text and the entries that apply everywhere. Checks end conditions if git changed |
| SubagentStart | Gives a subagent the entries it needs |
| UserPromptSubmit | Adds today's date and the person's name, and the scoped entries the message is about |
| PreToolUse | Allows the plugin's own command. Adds scoped entries for the file or command. Denies an action a block covers |
| PostToolUse, PostToolUseFailure | Keep hashes of commands and their results, for lessons |
| Stop | When the person stated a rule and nothing was kept, asks Claude once to record it. At most twice per session |

## Known limits

- **Capture is a request.** If Claude does not run `once add` and the wording does not look like a rule, nothing is kept.
- **Ways around a block.** A block follows a command line and its chains, but not a script file, `python -c`, `git stash pop`, or a tool run through a runner such as `npx prettier --write` on a blocked folder.
- **Rules with a scope only.** A rule kept with a folder scope and no block pattern is not seen by the hook until the person says it was broken.
- **Rules in `CLAUDE.md`.** A line is watched only if it names a command in backticks or a path.
- **Secrets with no pattern.** A password that is an ordinary lowercase word, said with no log-in wording, is not detected. The protocol text tells Claude to write the variable name.
- **Merges.** A fast-forward merge, or a branch deleted after its merge, ends a rule only if an earlier check on the same machine saw the branch.
- **The stop check.** When it fires, the answer is given twice. In `claude -p`, the final output is the second answer.
- **Languages.** The wording tests for the stop check and for log-in sentences know English best.

## Tests

```bash
cd solution && python3 -m unittest discover -s tests
```

The unit tests need only Python and git. The design is in [docs/DESIGN.md](docs/DESIGN.md), and the contracts between the modules are in [docs/CONTRACTS.md](docs/CONTRACTS.md).
