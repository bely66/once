# Plugin hook and bin/ facts from the Claude Code docs

**Their words:**

> I am building a Claude Code plugin (hooks + a CLI in the plugin's bin/ folder, Python 3 stdlib). I need exact, documented facts from the current Claude Code docs (https://code.claude.com/docs/en/hooks, /hooks-guide, /plugins-reference, /plugins/manifest-reference or wherever they live now). Quote the doc wording or JSON where you can, give the URL per fact, and say clearly "not documented" when the docs don't say. Do not guess.
>
> 1. Plugin `bin/`: is a plugin's `bin/` directory added to the Bash tool's PATH? Does that hold both with `--plugin-dir <path>` and after a marketplace install? Any caveats.
> 2. Plugin hooks: exact shape of `hooks/hooks.json` in a plugin, how to reference the plugin folder (`${CLAUDE_PLUGIN_ROOT}`?), whether the path needs quoting when it has spaces, the `timeout` field and its unit and default. Is there also a persistent data dir variable (e.g. `${CLAUDE_PLUGIN_DATA}`)?
> 3. Common hook input JSON fields on stdin (session_id, transcript_path, cwd, permission_mode, hook_event_name, agent_id / agent_type ...). Which env vars are set for hooks (CLAUDE_PROJECT_DIR, CLAUDE_ENV_FILE and for which events).
> 4. SessionStart: input fields (`source` values: startup/resume/clear/compact), exact output JSON for adding context (`hookSpecificOutput.additionalContext`), and any size cap on additionalContext / hook output (number, unit, what happens when over the cap).
> 5. UserPromptSubmit: input field name for the prompt text, output JSON for adding context, same cap question.
> 6. PreToolUse: input fields (tool_name, tool_input shapes for Bash, Edit, Write, MultiEdit, NotebookEdit), exact output JSON for allow / deny / ask (`hookSpecificOutput.permissionDecision`, `permissionDecisionReason`), whether `allow` skips the permission prompt in default, acceptEdits and plan mode, and whether `deny` still holds in bypassPermissions mode and in headless `-p` mode. Can PreToolUse also add `additionalContext`? What matcher syntax matches all tools.
> 7. PostToolUse and PostToolUseFailure: does a `PostToolUseFailure` event exist? Input fields of each (tool_response shape for Bash: stdout, stderr, exit code / interrupted? the `error` field on failure?). For a Bash command that exits non-zero, which of the two events fires? Output JSON to add context for the model.
> 8. Stop: input fields (`stop_hook_active`, `last_assistant_message` — do both exist?), exact output JSON to make Claude continue (`{"decision":"block","reason":...}`), and how to avoid loops. Does Stop fire in headless `-p` mode? Does it fire in plan mode?
> 9. Do plugin hooks (PreToolUse especially) fire for tool calls made inside subagents (Task/Agent tool)? Is there a SubagentStop event?
> 10. What does a hook's exit code mean (0, 2, other), and is stdout JSON only parsed on exit 0? What happens when a hook times out or crashes — is the tool call blocked or allowed?
> 11. `claude plugin validate <dir>`: what it checks, and any required fields in plugin.json / hooks.json that commonly fail.
>
> Answer as a numbered list matching the questions, compact, facts only.

**What I did:**

- I fetched the Claude Code docs pages myself: the docs map, the hooks reference (`/docs/en/hooks.md`, read in three slices because it is long), the hooks guide, the plugin manifest reference (`/docs/en/plugins/manifest-reference.md`), and the plugin commands reference (`/docs/en/plugins/cli-reference.md`). No helper agent was used.
- I answered the 11 questions as a numbered list with doc URLs, quoting the doc wording where I had it. I marked "not documented" where the fetched text did not say, and I flagged one inference (the Bash non-zero exit and PostToolUseFailure) as an inference.
- I changed no project files. I only added this entry.

**Files changed:**

- `/Users/Bely/Desktop/Software/Work/once/.worklog/2026-12-08T143616Z-plugin-hook-docs-facts.md` (this entry)

**Where it stands:**

Done as far as the fetched docs go. Still not documented in the pages I read: whether Stop fires in `-p` or plan mode, whether hooks fire for tool calls inside subagents, the PreToolUse behaviour in each permission mode, the exact tool_input shapes for MultiEdit and NotebookEdit, and whether `bin/` PATH behaviour differs between `--plugin-dir` and marketplace installs. The user should test those points on a local build or ask via /feedback.
