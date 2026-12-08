# Track B: lifecycle and instruction files (jobs 2 and 5)

Files you own: `solution/lib/expire.py`, `solution/lib/docs.py`, `solution/tests/test_expire.py`, `solution/tests/test_docs.py`. Design sections 7, 10. About 250 characters of protocol text are yours to request. You may call `facts.git(root, ...)` for git questions the core does not answer yet.

## expire.py

`evaluate_ends(root, entries) -> list of (entry, evidence)`. For each active entry with `until`, decide on facts only:

- `branch:<name>`: ended when the branch is merged into the current HEAD. Check `facts.merged_branches` (local and remote names, `origin/<name>` too). A squash merge leaves no merge commit, so check the content too: the branch's changes are already in HEAD. Pick a method and test it on real temp repos for a merge, a squash merge, a rebase merge, and not merged. A branch that only exists, another branch being merged, or a branch deleted with no evidence of a merge does not end the rule. If the branch cannot be found at all, the rule stays.
- `tag:<glob>`: ended when a matching tag exists. A release candidate (`v2.4.0-rc1`) does not satisfy `tag:v2.4.0`. Be exact about what the stored pattern says.
- `date:<YYYY-MM-DD>`: ended when `facts.today()` is after that day. The rule holds through the day itself.
- `gone:<path>`: ended when the path no longer exists.
- `said:<text>`: never ended by code.

A rule that must not end yet matters as much as one that must.

`on_session_start(ctx)` and `on_prompt(ctx)` (both are wired): run `evaluate_ends` only when `facts.git_fingerprint(root)` or the date differs from the value kept in `ctx.proj` (save it yourself). So it is cheap, and a merge or tag made mid-session is seen at the next message. End each entry with `store.end(root, entry, "<evidence>")`; the evidence names the fact (the merge commit, the tag, the date). An ended blocking entry stops blocking because its state is no longer active. Return `context` that tells the model, one line per entry, that the rule ended and why, and a `notice` for the person. Say it once, never again in later sessions. Stay silent when the person ended it themselves.

Stale instructions, checked only when git changed, and bounded:

- An active entry whose `paths` match nothing in the tracked files any more. If git shows the folder was renamed (cheap, bounded evidence from `git log --diff-filter=R` or `git diff -M`), report old to new, so the rule can follow the folder. If the target is gone, report it as stale.
- A line in an instruction file (`CLAUDE.md` at the root and in subfolders that have one, `.claude/rules/*.md`) that names a path that no longer exists, or a package script (`pnpm <x>`, `npm run <x>`, `yarn <x>`, `make <x>`) that `package.json` or the Makefile no longer has.

Never rewrite an entry or a file here. Return a short `context` that names the entry or line, the evidence, and the exact command that would fix it. The owner's rule: edit only when the person says a line is outdated, because an unasked repair at session start pushes the agent into work nobody requested. So word it as information for when the person asks, never as an instruction to fix now. A few items at most.

## docs.py: `once doc`

`cli(args, root) -> (exit code, text)`. Raise `store.Refused(message)` to refuse: one line, with the exact command to run instead.

- `once doc replace --file <path> --old "<exact line>" --new "<line>"`
- `once doc remove --file <path> --line "<exact line>"`
- `once doc add --file <path> --line "<line>" [--after "<exact line>"]`
- `once doc undo`
- `once doc check [--file <path>]`: read-only, lists duplicate lines and stale lines.

Rules:

- Exact line match. When comparing, ignore only leading and trailing whitespace and a leading list bullet. On write, keep the file's own indentation and bullet.
- If the old line matches no line, or more than one, refuse and say which.
- Minimal diff: no other line changes. Line endings and the final newline are preserved.
- Never touch a protected block: a tagged region whose first inner line is an HTML comment saying DO NOT EDIT (this repo's `CLAUDE.md` has one). Refuse edits inside it.
- `add` refuses a line that already exists (compare normalised) and names the existing line.
- Only instruction files inside the project: `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `.claude/rules/**/*.md`, and `CLAUDE.md` in subfolders. Refuse other files and paths outside the project.
- Every new text passes through `secretscan.redact` first. A secret is refused.
- Every edit saves an undo record in `.once/local/` (the previous content of the file). If that content holds a secret, do not store it: say undo is not available for this edit. `once doc undo` restores the last edit only if the file did not change since (compare a hash), otherwise it refuses.
- Answer in one line: what changed, in which file, and `undo: once doc undo`. Call `state.mark_capture(root)` after an edit.
- Idempotent: the same replace run twice ends in the same file and a clear "already done".

## Tests to cover at least

Merge, squash merge, rebase, a near-miss branch, a deleted branch, tag exact against rc, tag glob, the date boundary, a gone path, `said` never ends, said once only, the fingerprint skip, a blocking entry that ends, renamed-folder evidence. For doc: a replace, remove, add and undo round trip that is byte-exact; a CRLF file; a file with no final newline; duplicate refused; zero and multiple matches refused; protected block refused; file outside the project refused; a secret in `--new` refused and not on disk; undo after a manual change refused; idempotence.
