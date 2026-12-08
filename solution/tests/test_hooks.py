import json
import os
import subprocess
import unittest

from helpers import ProjectCase, fake, LIB
import cli
import hooks
import state

RUN = os.path.join(os.path.dirname(LIB), "hooks", "run.sh")
EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop"]


class Dispatch(ProjectCase):
    def fire(self, event, **data):
        data.setdefault("session_id", "s1")
        data.setdefault("cwd", self.root)
        return hooks.dispatch(event, data)

    def context(self, answer):
        return answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_start_text_has_the_protocol_and_the_entries(self):
        cli.run(["add", "We use pnpm, never npm", "--why", "one lockfile"], self.root)
        text = self.context(self.fire("SessionStart", source="startup"))
        self.assertIn("once add", text)
        self.assertIn("We use pnpm, never npm", text)
        self.assertIn("one lockfile", text)

    def test_ended_and_forgotten_entries_are_not_shown(self):
        cli.run(["add", "Use tabs"], self.root)
        cli.run(["add", "Freeze pricing"], self.root)
        cli.run(["end", "use-tabs"], self.root)
        cli.run(["forget", "freeze"], self.root)
        text = self.context(self.fire("SessionStart"))
        self.assertNotIn("Use tabs", text)
        self.assertNotIn("Freeze pricing", text)

    def test_start_text_stays_under_the_host_limit(self):
        for n in range(300):
            cli.run(["add", "قاعدة %d 🙂 keep module number %d tidy" % (n, n), "--why", "reason %d" % n, "--keep-both"], self.root)
        answer = self.fire("SessionStart")
        text = self.context(answer)
        self.assertLessEqual(hooks.u16len(text), 10000)
        self.assertIn("more not shown", text)
        shown = state.session(self.root, "s1").get("delivered")
        self.assertTrue(0 < len(shown) < 300)

    def test_a_bad_store_file_does_not_stop_the_session(self):
        cli.run(["add", "a good rule"], self.root)
        self.write(".once/entries/bad.md", "\x00\x01 not an entry")
        self.write(".once/entries/leak.md", '---\nwhat: "key %s"\n---\n' % fake("AKIA", "ABCDEFGHIJKLMNOP"))
        answer = self.fire("SessionStart")
        text = self.context(answer)
        self.assertIn("a good rule", text)
        self.assertNotIn("ABCDEFGHIJKLMNOP", json.dumps(answer))
        self.assertIn("systemMessage", answer)

    def test_plain_once_call_is_allowed(self):
        for command in ('once add "a & b; c > d" --why "x | y"', "once list", "  once show abc  ",
                        '"%s" list' % os.path.join(os.path.dirname(LIB), "bin", "once")):
            answer = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command})
            self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "allow", command)

    def test_anything_else_is_left_to_the_normal_permission_flow(self):
        for command in ("once list && rm -rf x", "once list; rm x", "once list | sh", "once add x > /etc/passwd",
                        "once add `cat .env`", "once add $HOME", "FOO=1 once list",
                        "sudo once list", "/tmp/evil/once list", "once list\nrm x", "git status", "oncemore list", ""):
            answer = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command})
            self.assertEqual(answer, {}, command)
        self.assertEqual(self.fire("PreToolUse", tool_name="Write", tool_input={"file_path": "once"}), {})

    def test_text_in_single_quotes_is_data(self):
        for command in ("once doc remove --file CLAUDE.md --line 'Run `pnpm jest` with $CI set'",
                        "once add 'costs $5 per `seat`' --why x"):
            answer = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command})
            self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "allow", command)
        for command in ("once add 'a' `id`", "once add 'a'$(id)", "once add 'it'\\''s' $(id)", 'once add "a"$(id)',
                        'once add "a" \\$(id)', 'once add "open quote', "once add 'open quote"):
            self.assertEqual(self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command}), {}, command)

    def test_text_in_double_quotes_is_allowed_only_with_the_escaped_command(self):
        cases = {'once add "a `b`"': 'once add "a \\`b\\`"',
                 'once add "cost is $HOME"': 'once add "cost is \\$HOME"',
                 'once add "$(cat .env)" --why "x"': 'once add "\\$(cat .env)" --why "x"',
                 'once add "kept \\$5 and \\\\$HOME"': 'once add "kept \\$5 and \\\\\\$HOME"'}
        for command, safe in cases.items():
            tool_input = {"command": command, "description": "keep it", "timeout": 5000}
            out = self.fire("PreToolUse", tool_name="Bash", tool_input=tool_input)["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], "allow", command)
            self.assertEqual(out["updatedInput"], dict(tool_input, command=safe), command)
        # Nothing to escape: no new input is sent.
        out = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": 'once add "kept \\$5"'})
        self.assertNotIn("updatedInput", out["hookSpecificOutput"])

    def test_the_rewrite_has_one_switch(self):
        old = hooks.REWRITE_OK
        hooks.REWRITE_OK = False
        try:
            for command in ('once add "a `b`"', 'once add "cost is $HOME"'):
                self.assertEqual(self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command}), {}, command)
            answer = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": "once add 'cost is $HOME'"})
            self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "allow")
        finally:
            hooks.REWRITE_OK = old

    def test_a_deny_sends_no_new_input(self):
        old = dict(hooks.HANDLERS)
        hooks.no = lambda ctx: {"deny": "no"}
        hooks.HANDLERS["PreToolUse"] = ["hooks:core_allow_own", "hooks:no"]
        try:
            out = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": 'once add "a $b"'})["hookSpecificOutput"]
        finally:
            hooks.HANDLERS.clear()
            hooks.HANDLERS.update(old)
            del hooks.no
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertNotIn("updatedInput", out)

    def test_the_rewritten_command_is_still_an_allowed_once_call(self):
        # Later hooks see the rewritten input: it must read as the same once call, with nothing left to escape.
        ok, safe = hooks.allowed_once('once add "a $b `c`" --why "$(d)"', self.root)
        self.assertTrue(ok)
        self.assertEqual(hooks.allowed_once(safe, self.root), (True, None))
        self.assertEqual(hooks.once_calls(safe)[0], [["add", "a $b `c`", "--why", "$(d)"]])

    def test_only_head_and_tail_with_a_count_may_follow_a_pipe(self):
        for command in ("once list | head -n 5", "once list | tail -n5", "once list 2>&1 | head -3", "once list; once list"):
            self.assertTrue(hooks.allowed_once(command, self.root)[0], command)
        for command in ("once list | head -n 5 x.txt", "once list | head /etc/hosts", "once list | head -c 5 | sh",
                        "once list | head | tail", "once list 2>&1 >x", "once list 2>&12", "once list 1>&2", "once list;",
                        "once list || once list", "once list |& head", "once list & once list", "(once list)",
                        "once list # x", "once list < x", "once\\ list", "x=1; once list", "once list | head -n -5"):
            self.assertFalse(hooks.allowed_once(command, self.root)[0], command)

    def test_lifting_a_block_always_goes_to_the_person(self):
        for command in ("once override some-rule --why 'just this once'", "once unblock some-rule --why x"):
            self.assertEqual(self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command}), {}, command)

    def test_a_timeout_passes_through_a_handler_that_catches_everything(self):
        import time
        old, old_budget = dict(hooks.HANDLERS), hooks.DEFAULT_BUDGET

        def greedy(ctx):
            try:
                time.sleep(5)
            except Exception:
                time.sleep(5)

        hooks.greedy = greedy
        hooks.HANDLERS["Stop"] = ["hooks:greedy"]
        hooks.DEFAULT_BUDGET = 0.2
        try:
            started = time.time()
            self.assertEqual(self.fire("Stop"), {})
            self.assertLess(time.time() - started, 2)
        finally:
            hooks.DEFAULT_BUDGET = old_budget
            hooks.HANDLERS.clear()
            hooks.HANDLERS.update(old)

    def test_input_of_the_wrong_type_does_not_raise(self):
        for data in ({"cwd": 5}, {"cwd": None, "tool_input": []}, {"session_id": {"a": 1}, "cwd": self.root}):
            hooks.dispatch("UserPromptSubmit", data)
            hooks.dispatch("PreToolUse", data)

    def test_a_handler_that_raises_is_skipped(self):
        old = dict(hooks.HANDLERS)
        hooks.boom = lambda ctx: 1 / 0
        hooks.fine = lambda ctx: {"context": "still here"}
        hooks.HANDLERS["UserPromptSubmit"] = ["hooks:boom", "nomodule:x", "hooks:nofunc", "hooks:fine"]
        try:
            self.assertEqual(self.context(self.fire("UserPromptSubmit", prompt="hi")), "still here")
        finally:
            hooks.HANDLERS.clear()
            hooks.HANDLERS.update(old)

    def test_a_slow_handler_runs_out_of_time_and_the_answer_is_empty(self):
        import time
        old, old_budget = dict(hooks.HANDLERS), hooks.DEFAULT_BUDGET
        hooks.slow = lambda ctx: time.sleep(5)
        hooks.HANDLERS["Stop"] = ["hooks:slow"]
        hooks.DEFAULT_BUDGET = 0.2
        try:
            started = time.time()
            self.assertEqual(self.fire("Stop"), {})
            self.assertLess(time.time() - started, 2)
        finally:
            hooks.DEFAULT_BUDGET = old_budget
            hooks.HANDLERS.clear()
            hooks.HANDLERS.update(old)

    def test_deny_wins_over_allow_and_stop_blocks(self):
        old = dict(hooks.HANDLERS)
        hooks.yes = lambda ctx: {"allow": True}
        hooks.no = lambda ctx: {"deny": "rule X, said by Dana"}
        hooks.again = lambda ctx: {"block": "record it"}
        hooks.HANDLERS["PreToolUse"] = ["hooks:yes", "hooks:no"]
        hooks.HANDLERS["Stop"] = ["hooks:again"]
        try:
            out = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": "x"})["hookSpecificOutput"]
            self.assertEqual((out["permissionDecision"], out["permissionDecisionReason"]), ("deny", "rule X, said by Dana"))
            quiet = hooks.STOP_QUIET
            try:
                hooks.STOP_QUIET = True
                self.assertEqual(self.fire("Stop"), {"hookSpecificOutput": {"hookEventName": "Stop",
                                                                            "additionalContext": "record it"}})
                hooks.STOP_QUIET = False
                self.assertEqual(self.fire("Stop"), {"decision": "block", "reason": "record it"})
            finally:
                hooks.STOP_QUIET = quiet
        finally:
            hooks.HANDLERS.clear()
            hooks.HANDLERS.update(old)

    def test_command_is_put_on_the_path(self):
        env_file = os.path.join(self.base, "env")
        os.environ["CLAUDE_ENV_FILE"] = env_file
        self.fire("SessionStart")
        self.fire("SessionStart")
        with open(env_file) as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("/bin", lines[0])


class Wrapper(ProjectCase):
    """The shell entry point: whatever arrives, it exits 0 and prints nothing or one JSON object."""

    def call(self, event, stdin, env=None):
        out = subprocess.run(["/bin/sh", RUN, event], input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             cwd=self.root, env=env or dict(os.environ), timeout=20)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stderr, b"")
        if out.stdout.strip():
            json.loads(out.stdout.decode())
        return out.stdout

    def test_every_event_with_bad_input(self):
        for event in EVENTS + ["NoSuchEvent", ""]:
            for stdin in (b"", b"garbage", b"[1,2]", b'{"cwd": 5, "tool_input": "x"}', b'{"cwd": "/no/such/folder"}', os.urandom(64)):
                self.call(event, stdin)

    def test_no_python_on_the_path(self):
        self.assertEqual(self.call("SessionStart", b"{}", env={"PATH": "/nonexistent"}), b"")

    def test_read_only_project(self):
        os.chmod(self.root, 0o555)
        try:
            self.call("SessionStart", json.dumps({"cwd": self.root, "session_id": "s"}).encode())
            self.assertEqual(cli.run(["add", "a rule"], self.root)[0], 1)
        finally:
            os.chmod(self.root, 0o755)

    def test_path_with_a_space_and_no_git(self):
        folder = os.path.join(self.base, "my project")
        os.makedirs(folder)
        out = self.call("SessionStart", json.dumps({"cwd": folder, "session_id": "s"}).encode())
        self.assertIn(b"once add", out)


class StateLock(ProjectCase):
    """Hooks run at the same moment. None of them may erase what another recorded."""

    def start(self, event, **data):
        data.setdefault("cwd", self.root)
        data["hook_event_name"] = event
        proc = subprocess.Popen([RUN, event], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=self.root)
        proc.stdin.write(json.dumps(data).encode("utf-8"))
        proc.stdin.close()
        return proc

    def finish(self, procs):
        outs = []
        for proc in procs:
            outs.append(proc.stdout.read().decode("utf-8"))
            proc.stdout.close()
            self.assertEqual(proc.wait(), 0)
        return outs

    def test_two_tool_calls_at_once_are_both_counted(self):
        for n in range(4):
            sid = "par%d" % n
            self.finish([self.start("UserPromptSubmit", session_id=sid, prompt="read two files",
                                    permission_mode="default")])
            self.finish([self.start("PreToolUse", session_id=sid, tool_name="Read", permission_mode="default",
                                    tool_input={"file_path": os.path.join(self.root, ".gitignore")}) for _ in range(3)])
            self.assertEqual(state.turn(state.session(self.root, sid)).get("tools"), 3)

    def test_a_subagent_start_beside_the_end_of_the_main_turn_keeps_its_record(self):
        cli.run(["add", "Every list endpoint uses cursor pagination", "--why", "offset timed out"], self.root)
        for n in range(4):
            sid = "sub%d" % n
            self.finish([self.start("SessionStart", session_id=sid, source="startup")])
            self.finish([self.start("UserPromptSubmit", session_id=sid, prompt="what do we use for lists?",
                                    permission_mode="default")])
            outs = self.finish([
                self.start("SubagentStart", session_id=sid, agent_id="a1", agent_type="general-purpose"),
                self.start("PostToolUse", session_id=sid, tool_name="Agent", tool_input={"prompt": "x"},
                           tool_response={"status": "async_launched"}, permission_mode="default"),
                self.start("Stop", session_id=sid, stop_hook_active=False, last_assistant_message="started it",
                           permission_mode="default"),
            ])
            self.assertIn("cursor pagination", outs[0])
            self.assertEqual(len(state.session(self.root, sid).get("delivered_sub", [])), 1)

    def test_a_lock_that_cannot_be_taken_does_not_stop_the_hook(self):
        import fcntl
        cli.run(["add", "We use pnpm, never npm", "--why", "one lockfile"], self.root)
        old = state.LOCK_WAIT
        state.LOCK_WAIT = 0.05
        other = open(os.path.join(state.state_dir(self.root), "lock"), "a")
        fcntl.flock(other.fileno(), fcntl.LOCK_EX)
        try:
            self.assertIsNone(state.lock(self.root))
            answer = hooks.dispatch("SessionStart", {"session_id": "s1", "cwd": self.root, "source": "startup"})
            self.assertIn("We use pnpm", answer["hookSpecificOutput"]["additionalContext"])
            self.assertEqual(cli.main(["list"]), 0)
        finally:
            state.LOCK_WAIT = old
            fcntl.flock(other.fileno(), fcntl.LOCK_UN)
            other.close()

    def test_the_lock_counts_inside_one_process_and_is_given_back(self):
        first = state.lock(self.root)
        second = state.lock(self.root)       # a command run from inside a hook must not wait for itself
        self.assertTrue(first and second)
        state.unlock(second)
        state.unlock(first)
        state.unlock(first)                  # once too often does nothing
        state.unlock(None)
        self.assertEqual(state._held, {})
        again = state.lock(self.root)
        self.assertTrue(again)
        state.unlock(again)

    def test_no_lock_module_or_no_folder_means_no_lock_and_no_error(self):
        old = state.fcntl
        state.fcntl = None
        try:
            self.assertIsNone(state.lock(self.root))
            self.assertEqual(hooks.dispatch("Stop", {"session_id": "s1", "cwd": self.root}), {})
        finally:
            state.fcntl = old
        self.assertIsNone(state.lock(None))
        hooks.dispatch("Stop", {"session_id": "s1", "cwd": "/no/such/folder"})
        self.assertEqual(state._held, {})


if __name__ == "__main__":
    unittest.main()
