import json
import os
import unittest

from helpers import ProjectCase, fake
import hooks
import lessons
import state
import store

ERR = "Error: connect ECONNREFUSED 127.0.0.1:5432\n    at TCPConnectWrap.afterConnect\n ELIFECYCLE  Test failed."


class LessonCase(ProjectCase):
    TRACKED = {"src/app.ts": "x\n", "scripts/db-up.sh": "docker compose up -d db\n", "scripts/test.sh": "x\n"}

    def setUp(self):
        super().setUp()
        self.ran = []

    def data(self, tool, tool_input, **extra):
        out = {"session_id": "s1", "cwd": self.root, "tool_name": tool, "tool_input": tool_input,
               "permission_mode": "default", "transcript_path": self.transcript()}
        out.update(extra)
        return out

    def transcript(self):
        path = os.path.join(self.base, "transcript.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for command in self.ran:
                f.write(json.dumps({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": command}}]}}) + "\n")
        return path

    def failed(self, command, output=ERR, code=1, **extra):
        self.ran.append(command)
        return hooks.dispatch("PostToolUseFailure", self.data(
            "Bash", {"command": command}, error="Exit code %d\n%s" % (code, output), **extra))

    def ok(self, command, stdout="", stderr="", **extra):
        self.ran.append(command)
        return hooks.dispatch("PostToolUse", self.data("Bash", {"command": command}, tool_response={
            "stdout": stdout, "stderr": stderr, "interrupted": False, "isImage": False, "noOutputExpected": False}, **extra))

    def edit(self, rel, tool="Edit"):
        return hooks.dispatch("PostToolUse", self.data(tool, {"file_path": os.path.join(self.root, rel)}, tool_response={}))

    def ask(self, **extra):
        ctx = hooks.Ctx("Stop", self.data("", {}, **extra))
        text = lessons.stop_request(ctx)
        ctx.st.save()      # the dispatcher saves the session state after the handlers ran
        return text

    def lesson(self):
        """The text of the one lesson the code kept by itself, or None."""
        kept = [e for e in store.load_all(self.root)[0] if store.is_active(e) and e.get("kind") == "lesson"]
        self.assertLessEqual(len(kept), 1)
        return kept[0]["what"] if kept else None


class Due(LessonCase):
    def test_fail_then_a_set_up_step_then_it_works(self):
        self.failed("pnpm test")
        self.ok("pnpm db:up", "db started")
        told = self.ok("pnpm test", "12 passed")["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(self.lesson(), "Before pnpm test, run in this order: pnpm db:up")   # kept by the code
        entry = store.load_all(self.root)[0][0]
        self.assertEqual(entry["who"], "observed in session")
        self.assertIn("failed command, key ", entry["source"])
        self.assertIn(entry["id"], told)
        self.assertNotIn("once add", told)
        self.assertIsNone(self.ask())            # nothing left to ask

    def test_a_kept_lesson_stops_a_second_one(self):
        self.failed("pnpm test")
        self.ok("pnpm db:up")
        self.ok("pnpm test")
        entry = store.load_all(self.root)[0][0]
        self.assertEqual(entry["kind"], "lesson")
        self.assertIn("pnpm db:up", entry["what"])
        # a later session hits the same failure and the same fix: the lesson is already kept
        for call in (lambda: self.failed("pnpm test", session_id="s2"), lambda: self.ok("pnpm db:up", session_id="s2"),
                     lambda: self.ok("pnpm test", session_id="s2")):
            call()
        self.assertIsNone(self.ask(session_id="s2"))

    def test_two_set_up_steps_are_given_in_order(self):
        self.failed("pnpm test")
        self.ok("cat package.json", "{}")
        self.ok("docker compose up -d db")
        self.failed("pnpm test")
        self.ok("pnpm db:migrate")
        self.ok("pnpm test")
        text = self.lesson()
        self.assertIn("run in this order: docker compose up -d db, then pnpm db:migrate", text)
        self.assertNotIn("package.json", text)

    def test_the_ask_is_one_short_line(self):
        self.failed("pnpm test")
        for step in ("docker compose up -d db", "pnpm db:migrate", "pnpm db:seed"):
            self.ok(step)
        text = self.ok("pnpm test")["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 300)
        self.assertEqual(self.lesson(), "Before pnpm test, run in this order: docker compose up -d db, then "
                                        "pnpm db:migrate, then pnpm db:seed")

    def test_a_long_fix_stays_short(self):
        self.failed("pnpm test")
        for n in range(6):
            self.ok("pnpm run prepare-the-environment-step-number-%d --with-a-long-flag" % n)
        text = self.ok("pnpm test")["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 300)
        self.assertIn("prepare-the-environment", self.lesson())
        self.ran = []
        nowhere = {"transcript_path": "/nonexistent"}       # the steps cannot be read back: the ask is the fallback
        self.failed("pnpm lint", **nowhere)
        self.ok("pnpm a", **nowhere)
        self.ok("pnpm lint", **nowhere)
        generic = self.ask(**nowhere)
        self.assertNotIn("\n", generic)
        self.assertLessEqual(len(generic), 300)

    def test_a_read_is_never_a_fix_step(self):
        self.failed("pnpm test")
        self.ok("ls -a .dev")
        self.ok("ls -a .dev 2>/dev/null")
        self.ok("cat package.json 2>&1 | head -5")
        self.ok("git status 2> /dev/null; ls >/dev/null 2>&1")
        self.ok("pnpm db:up")
        self.ok("pnpm test")
        text = self.lesson()
        self.assertEqual("Before pnpm test, run in this order: pnpm db:up", text)
        self.assertNotIn("ls -a", text)
        self.assertNotIn("git status", text)

    def test_only_reads_in_between_is_a_flaky_run(self):
        self.failed("pnpm test")
        self.ok("ls -a .dev 2>/dev/null")
        self.ok("pnpm test")
        self.assertIsNone(self.ask())

    def test_without_a_transcript_the_ask_is_generic(self):
        nowhere = {"transcript_path": "/nonexistent/t.jsonl"}
        self.failed("pnpm test", **nowhere)
        self.ok("pnpm db:up", **nowhere)
        self.ok("pnpm test", **nowhere)
        self.assertIsNone(self.lesson())
        text = self.ask(**nowhere)
        self.assertIn('once add --kind lesson "<the commands that fixed it, in order>"', text)
        self.assertNotIn("pnpm", text)

    def test_piped_through_tail(self):
        self.ok("pnpm test 2>&1 | tail -5", ERR)          # arrives as a success, with no exit code
        self.ok("pnpm db:up")
        self.ok("pnpm test 2>&1 | tail -5", "Tests  12 passed")
        text = self.lesson()
        self.assertEqual("Before pnpm test, run in this order: pnpm db:up", text)

    def test_exit_code_hidden_by_an_echo(self):
        self.ok('cat scripts/db-up.sh; pnpm test; echo "exit=$?"', "docker compose up -d db\n%s\nexit=1" % ERR)
        self.ok("pnpm db:up")
        self.ok("pnpm test", "12 passed")
        text = self.lesson()
        self.assertEqual("Before pnpm test, run in this order: pnpm db:up", text)

    def test_exit_code_hidden_by_a_fallback_and_an_echo(self):
        self.ok('pnpm test 2>&1 || sh scripts/test.sh; echo "exit=$?"', "%s\nexit=2" % ERR)
        self.ok("pnpm db:up")
        self.ok('pnpm test; echo "exit=$?"', "12 passed\nexit=0")
        text = self.lesson()
        self.assertEqual("Before pnpm test, run in this order: pnpm db:up", text)

    def test_a_fix_inside_one_line(self):
        self.failed("pnpm test")
        self.ok("pnpm db:up && pnpm test", "ok")
        self.assertIn("pnpm db:up", self.lesson())


class NotDue(LessonCase):
    def test_flaky(self):
        self.failed("pnpm test")
        self.ok("pnpm test")
        self.assertIsNone(self.ask())
        self.failed("pnpm test")
        self.ok("cat package.json")
        self.ok("git status")
        self.ok("pnpm test")
        self.assertIsNone(self.ask())

    def test_an_edit_in_between_is_a_code_change(self):
        for tool in ("Edit", "Write", "MultiEdit"):
            self.failed("pnpm test")
            self.ok("pnpm db:up")
            self.edit("src/app.ts", tool=tool)
            self.ok("pnpm test")
            self.assertIsNone(self.ask(), tool)
        self.failed("pnpm lint")
        self.ok("sed -i s/a/b/ src/app.ts")        # a shell edit of a tracked file is a code change too
        self.ok("pnpm lint")
        self.assertIsNone(self.ask())

    def test_a_typo(self):
        self.failed("pnmp test", "zsh: command not found: pnmp", code=127)
        self.ok("pnpm install")
        self.ok("pnpm test")
        self.assertIsNone(self.ask())

    def test_a_machine_fault(self):
        for output in ("curl: (6) Could not resolve host: registry.example.test", "ENOSPC: no space left on device, write",
                       "npm ERR! code ETIMEDOUT", ""):
            self.failed("pnpm install", output)
            self.ok("pnpm store prune")
            self.ok("pnpm install")
            self.assertIsNone(self.ask(), output)
        self.failed("pnpm build", "Killed", code=137)
        self.ok("pnpm clean")
        self.ok("pnpm build")
        self.assertIsNone(self.ask())

    def test_an_uncertain_failure_is_no_failure(self):
        self.ok("pnpm test | tail -3", "Tests  11 passed, 1 skipped")
        self.ok("pnpm db:up")
        self.ok("pnpm test | tail -3", "Tests  12 passed")
        self.assertIsNone(self.ask())
        self.ok('pnpm db:up; pnpm test; echo "exit=$?"', "%s\nexit=0" % ERR)   # the echo says it worked
        self.ok("pnpm seed")
        self.ok("pnpm test")
        self.assertIsNone(self.ask())
        self.ok("cat docs.md | tail -3", "Error: this is a line in a document")   # a read cannot fail a build
        self.ok("pnpm seed")
        self.ok("cat docs.md | tail -3", "fine")
        self.assertIsNone(self.ask())
        self.ok("pnpm a | tail; pnpm b | tail", ERR)       # two hidden commands: which one failed is not known
        self.ok("pnpm seed")
        self.ok("pnpm a")
        self.assertIsNone(self.ask())

    def test_a_subagent_is_not_asked(self):
        self.failed("pnpm test")
        self.ok("pnpm db:up")
        self.ok("pnpm test")
        self.assertIsNone(self.ask(agent_id="a1"))
        self.assertTrue(self.lesson())


class Safety(LessonCase):
    def test_a_secret_in_the_output_or_the_command_reaches_nothing(self):
        secret = fake("sk-ant-", "abcdefghijklmnopqrstuvwxyz0123")
        self.failed("pnpm test", "Error: bad key %s\npassword=%s" % (secret, fake("Hunter", "2!xyz99")))
        self.ok("export API_KEY=%s && pnpm db:up --token %s" % (secret, secret))
        self.ok("pnpm test")
        text = self.ask()
        self.assertTrue(text)
        self.assertNotIn(secret, text)
        self.assertNotIn("Hunter", text)
        self.assertIn('"<the commands that fixed it, in order>"', text)     # a command with a secret is not echoed back
        kept = self.kept_text()
        self.assertNotIn(secret, kept)
        self.assertNotIn("Hunter", kept)
        with open(state.session(self.root, "s1").path) as f:
            raw = f.read()
        self.assertNotIn("pnpm", raw)
        self.assertNotIn("Error", raw)

    def test_bad_and_empty_input(self):
        for data in ({}, None, "junk", {"tool_name": "Bash"}, {"tool_name": "Bash", "tool_input": {"command": None}},
                     {"tool_name": "Bash", "tool_input": {"command": "x"}, "error": None},
                     {"tool_name": "Bash", "tool_input": {"command": "x"}, "error": {"a": 1}},
                     {"tool_name": "Bash", "tool_input": {"command": "x"}, "tool_response": "text"},
                     {"tool_name": "Bash", "tool_input": {"command": "'((("}, "tool_response": {"stdout": None}},
                     {"tool_name": "Edit", "tool_input": None}, {"tool_name": "Read", "tool_input": {"file_path": "x"}}):
            for event in ("PostToolUse", "PostToolUseFailure"):
                self.assertEqual(hooks.dispatch(event, data), {})
        ctx = hooks.Ctx("Stop", {"cwd": self.root})
        self.assertIsNone(lessons.stop_request(ctx))
        ctx.st.set("les_due", "junk")
        self.assertIsNone(lessons.stop_request(ctx))
        ctx.st.set("les_due", [None, {"h": 5}, {}])
        self.assertIsNone(lessons.stop_request(ctx))
        self.assertEqual(lessons.judge(None, True, None, None), [])

    def test_an_interrupted_or_timed_out_command_is_not_a_failure(self):
        self.ran.append("pnpm test")
        hooks.dispatch("PostToolUseFailure", self.data("Bash", {"command": "pnpm test"}, error="Command timed out after 2m"))
        hooks.dispatch("PostToolUseFailure", self.data("Bash", {"command": "pnpm test"}, error="Exit code 1\n" + ERR, is_interrupt=True))
        self.ok("pnpm db:up")
        self.ok("pnpm test")
        self.assertIsNone(self.ask())


class Judge(unittest.TestCase):
    def st(self, command, failed, code, output):
        return [(" ".join(s.words), status) for s, status in lessons.judge(command, failed, code, output)]

    def test_shapes(self):
        self.assertEqual(self.st("pnpm test", True, 1, ERR), [("pnpm test", "f")])
        self.assertEqual(self.st("pnpm test", False, 0, ""), [("pnpm test", "ok")])
        self.assertEqual(self.st("cd apps && pnpm test", True, 1, ERR), [("pnpm test", "f")])
        self.assertEqual(self.st("pnpm a && pnpm b", True, 1, ERR), [("pnpm a", "u"), ("pnpm b", "u")])
        self.assertEqual(self.st("pnpm a && pnpm b", False, 0, ""), [("pnpm a", "ok"), ("pnpm b", "ok")])
        self.assertEqual(self.st("pnpm a; pnpm b", False, 0, ERR), [("pnpm a", "u"), ("pnpm b", "ok")])
        self.assertEqual(self.st("pnpm test || true", False, 0, ERR), [("pnpm test", "f")])
        self.assertEqual(self.st("pnpm test || true", False, 0, "fine"), [("pnpm test", "ok")])
        self.assertEqual(self.st("pnpm test | tail -5", True, 1, "fine"), [("pnpm test", "u")])
        self.assertEqual(self.st('pnpm test; echo "exit=$?"', False, 0, "exit=0"), [("pnpm test", "ok")])
        self.assertEqual(self.st('pnpm test; echo "exit=$?"', False, 0, "boom\nexit=3"), [("pnpm test", "f")])
        self.assertEqual(self.st('pnpm test; echo $?', False, 0, "boom\n1\n"), [("pnpm test", "f")])
        self.assertEqual(self.st('pnpm test; echo "exit=$?"', False, 0, "no number"), [("pnpm test", "u")])
        self.assertEqual(self.st('pnpm a || pnpm b; echo "rc=$?"', False, 0, "x\nrc=0"), [("pnpm a", "u"), ("pnpm b", "u")])
        self.assertEqual(self.st("grep -q x f", True, 1, ""), [])


if __name__ == "__main__":
    unittest.main()
