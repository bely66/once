"""Round 5: the exam case "Learn is 0 of 3".

A fresh Flask clone: `pytest` fails with "command not found", the agent makes a venv and installs, the tests
run. The model never runs `once add --kind lesson`. The code keeps the lesson itself, at the moment the
command works, and the next session runs the set-up before the first test command.
"""
import json
import os

from helpers import fake
from test_lessons import LessonCase
import hooks
import lessons
import state
import store

ZSH = "(eval):1: command not found: pytest"
BASH = "bash: line 1: pytest: command not found"
DASH = "/bin/sh: 1: pytest: not found"
PASSED = "........\n42 passed in 1.20s"


class FreshClone(LessonCase):
    TRACKED = {"pyproject.toml": "[project]\nname = 'Flask'\n", "src/flask/__init__.py": "x\n",
               "tests/conftest.py": "import flask\n", "tests/test_basic.py": "x\n", "requirements/tests.txt": "pytest\n"}

    def setUp(self):
        super().setUp()
        self.events = []    # (id, command, output, is_error), as the host writes them to the transcript

    def transcript(self):
        """The real shape: a tool_use per call, and a tool_result for each call that already finished."""
        path = os.path.join(self.base, "transcript.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for n, (command, output, is_error, done) in enumerate(self.events):
                use_id = "toolu_%02d" % n
                f.write(json.dumps({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": use_id, "name": "Bash", "input": {"command": command}}]}}) + "\n")
                if done:
                    f.write(json.dumps({"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": use_id, "content": output, "is_error": is_error}]}}) + "\n")
        return path

    def _call(self, event, command, output, is_error, payload):
        self.events.append((command, output, is_error, False))
        data = self.data("Bash", {"command": command}, **payload)
        self.events[-1] = (command, output, is_error, True)
        return hooks.dispatch(event, data)

    def failed(self, command, output=ZSH, code=127, **extra):
        payload = dict(extra, error="Exit code %d\n%s" % (code, output))
        return self._call("PostToolUseFailure", command, "Exit code %d\n%s" % (code, output), True, payload)

    def ok(self, command, stdout="", stderr="", **extra):
        payload = dict(extra, tool_response={"stdout": stdout, "stderr": stderr, "interrupted": False,
                                             "isImage": False, "noOutputExpected": False})
        return self._call("PostToolUse", command, (stdout + "\n" + stderr).strip(), False, payload)

    def stop(self, **extra):
        return hooks.dispatch("Stop", self.data("", {}, **extra))

    def pre(self, command, **extra):
        return hooks.dispatch("PreToolUse", self.data("Bash", {"command": command}, **extra))

    def kept(self):
        return [e for e in store.load_all(self.root)[0] if store.is_active(e) and e.get("kind") == "lesson"]

    @staticmethod
    def said(answer):
        out = (answer or {}).get("hookSpecificOutput") or {}
        return (out.get("permissionDecisionReason") or "") + (out.get("additionalContext") or "")

    def assert_lesson(self, *steps):
        kept = self.kept()
        self.assertEqual(len(kept), 1, [e.get("what") for e in kept])
        entry = kept[0]
        self.assertEqual(entry["kind"], "lesson")
        self.assertEqual(entry["who"], "observed in session")
        self.assertRegex(entry["what"], r"^Before pytest( -q)?, run in this order: ")
        at = 0
        for step in steps:
            k = entry["what"].find(step, at)
            self.assertGreaterEqual(k, 0, (step, entry["what"]))
            at = k + len(step)
        return entry

    def session_two(self, first="pytest", sid="s2"):
        """New session: the lesson is in the start text, and the first test command is held back with the steps."""
        start = hooks.dispatch("SessionStart", {"session_id": sid, "cwd": self.root, "source": "startup"})
        entry = self.kept()[0]
        self.assertIn(entry["what"][:60], start["hookSpecificOutput"]["additionalContext"])
        self.events = []
        answer = self.pre(first, session_id=sid)
        out = answer.get("hookSpecificOutput") or {}
        self.assertEqual(out.get("permissionDecision"), "deny", answer)
        self.assertIn("python3 -m venv .venv", out["permissionDecisionReason"])
        self.assertIn("pip install", out["permissionDecisionReason"])
        self.assertIn(entry["id"], out["permissionDecisionReason"])
        again = self.pre(first, session_id=sid)
        self.assertNotEqual((again.get("hookSpecificOutput") or {}).get("permissionDecision"), "deny")


class KeptWithoutTheModel(FreshClone):
    """The exact exam case, with every shape of the failure and of the retry a model types."""

    def test_exam_case(self):
        self.failed("pytest", ZSH)
        self.ok("python3 -m venv .venv", "")
        self.ok("source .venv/bin/activate && pip install -e . -r requirements/tests.txt", "Successfully installed flask")
        answer = self.ok("source .venv/bin/activate && pytest", PASSED)
        entry = self.assert_lesson("python3 -m venv .venv", "pip install -e . -r requirements/tests.txt")
        self.assertIn("source .venv/bin/activate", entry["what"])
        self.assertIn("command not found: pytest", entry["why"])
        self.assertIn(entry["id"], self.said(answer))           # the model is told, in one line, with the id
        self.assertNotIn("\n", self.said(answer))
        self.assertNotIn("once add", self.said(answer))         # nothing left for the model to run
        self.stop()
        self.assertEqual(len(self.kept()), 1)
        self.session_two()

    def check_failure_shape(self, fail):
        fail(self)
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e . -r requirements/tests.txt", "ok")
        self.ok(".venv/bin/pytest -q", PASSED)
        entry = self.assert_lesson("python3 -m venv .venv", ".venv/bin/pip install -e .")
        self.assertIn("not found", entry["why"])

    def check_retry_shape(self, lines, steps):
        self.failed("pytest", ZSH)
        for line in lines:
            answer = self.ok(line, PASSED if "pytest" in line else "Successfully installed")
        entry = self.assert_lesson(*steps)
        self.assertIn(entry["id"], self.said(answer))
        self.session_two()

    def test_the_working_form_is_kept_when_it_differs(self):
        self.failed("pytest", ZSH)
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e .", "ok")
        self.ok(".venv/bin/pytest", PASSED)
        self.assertIn(".venv/bin/pytest", self.kept()[0]["what"])
        self.session_two()

    def test_session_two_in_a_new_clone_with_activate_is_still_held(self):
        """The venv is not there in a fresh clone: `source .venv/bin/activate && pytest` is no set-up."""
        self.failed("pytest", ZSH)
        self.ok("python3 -m venv .venv")
        self.ok("source .venv/bin/activate && pip install -e .")
        self.ok("source .venv/bin/activate && pytest", PASSED)
        self.session_two("source .venv/bin/activate && pytest")

    def test_no_duplicate_for_the_same_family(self):
        self.failed("pytest", ZSH)
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e .")
        self.ok(".venv/bin/pytest", PASSED)
        self.failed("python -m pytest", ZSH, session_id="s2")
        self.ok("python3 -m venv .venv && .venv/bin/pip install -r requirements/tests.txt", session_id="s2")
        answer = self.ok("python -m pytest", PASSED, session_id="s2")
        self.assertEqual(len(self.kept()), 1)
        self.assertNotIn("once add", self.said(answer))

    def test_a_lesson_by_hand_for_the_family_is_not_doubled(self):
        store.add(self.root, store.new_entry(kind="lesson", what="Before pytest: run make dev", why="x",
                                             who="observed in session"))
        self.failed("pytest", ZSH)
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e .")
        self.ok(".venv/bin/pytest", PASSED)
        self.assertEqual(len(self.kept()), 1)

    def test_the_stop_hook_keeps_it_when_the_moment_was_missed(self):
        self.failed("pytest", ZSH)
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e .")
        real = lessons._keep
        lessons._keep = lambda *a, **k: (None, None)          # the write at the moment failed (a timeout, say)
        try:
            self.ok(".venv/bin/pytest", PASSED)
        finally:
            lessons._keep = real
        self.assertEqual(self.kept(), [])
        self.stop(stop_hook_active=True)                   # the capture net does not even run
        self.assert_lesson("python3 -m venv .venv", ".venv/bin/pip install -e .")

    def test_session_end_keeps_it_too(self):
        self.failed("pytest", ZSH)
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e .")
        real = lessons._keep
        lessons._keep = lambda *a, **k: (None, None)
        try:
            self.ok(".venv/bin/pytest", PASSED)
        finally:
            lessons._keep = real
        hooks.dispatch("SessionEnd", self.data("", {}, reason="exit"))
        self.assert_lesson("python3 -m venv .venv")

    def test_a_secret_in_the_error_line_is_not_kept(self):
        secret = fake("sk-ant-", "abcdefghijklmnopqrstuvwxyz0123")
        self.failed("pytest", "Error: bad token %s\n%s" % (secret, ZSH))
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e .")
        self.ok(".venv/bin/pytest", PASSED)
        entry = self.kept()[0]
        self.assertEqual(entry["why"], "not stated")
        self.assertNotIn(secret, self.kept_text())
        with open(state.session(self.root, "s1").path) as f:
            self.assertNotIn("not found", f.read())       # the session state still holds no output

    def test_without_a_result_in_the_transcript_the_exit_code_is_the_why(self):
        self.failed("pytest", ZSH)
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e .")
        self.events = [(c, "", False, False) for c, _, _, _ in self.events]   # results not written yet
        self.ok(".venv/bin/pytest", PASSED)
        self.assertIn("127", self.kept()[0]["why"])

    def test_still_no_lesson_for_a_typo_a_flaky_run_or_a_code_fix(self):
        self.failed("pytets", "(eval):1: command not found: pytets")
        self.ok("pip install pytest")
        self.ok("pytest", PASSED)
        self.failed("pytest", "E   AssertionError", code=1)
        self.ok("pytest", PASSED)
        self.failed("pytest", "E   AssertionError", code=1)
        self.ok("ruff check src")
        self.edit("src/flask/__init__.py")
        self.ok("pytest", PASSED)
        self.assertEqual(self.kept(), [])

    def test_a_subagent_keeps_nothing(self):
        self.failed("pytest", ZSH, agent_id="a1")
        self.ok("python3 -m venv .venv && .venv/bin/pip install -e .", agent_id="a1")
        self.ok(".venv/bin/pytest", PASSED, agent_id="a1")
        self.assertEqual(self.kept(), [])


FAILURES = {
    "failure_event_zsh": lambda t: t.failed("pytest", ZSH),
    "failure_event_bash": lambda t: t.failed("pytest", BASH),
    "failure_event_sh": lambda t: t.failed("pytest", DASH),
    "hidden_by_tail_zsh": lambda t: t.ok("pytest 2>&1 | tail -20", ZSH),
    "hidden_by_tail_sh": lambda t: t.ok("pytest 2>&1 | tail -20", DASH),
    "stderr_only": lambda t: t.ok("pytest -q | tail -5", "", ZSH),
    "echo_of_the_status": lambda t: t.ok('pytest; echo "exit=$?"', ZSH + "\nexit=127"),
}
RETRIES = {
    "one_chained_line": (["python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/pytest"],
                         ["python3 -m venv .venv", ".venv/bin/pip install -e ."]),
    "activate_in_the_same_line": (["python3 -m venv .venv",
                                   "source .venv/bin/activate && pip install -e . && pytest -q 2>&1 | tail -5"],
                                  ["python3 -m venv .venv", "source .venv/bin/activate", "pip install -e ."]),
    "semicolons": (["python3 -m venv .venv", ". .venv/bin/activate; pip install -r requirements/tests.txt; pytest -q"],
                   ["python3 -m venv .venv", ". .venv/bin/activate", "pip install -r requirements/tests.txt"]),
    "python_m_pytest": (["python3 -m venv .venv", ".venv/bin/pip install -e .", ".venv/bin/python -m pytest"],
                        ["python3 -m venv .venv", ".venv/bin/pip install -e ."]),
    "all_in_one_with_activate": (
        ["python3 -m venv .venv && . .venv/bin/activate && pip install -e . -r requirements/tests.txt && pytest -q"],
        ["python3 -m venv .venv", ". .venv/bin/activate", "pip install -e . -r requirements/tests.txt"]),
}
for _name, _fail in FAILURES.items():
    setattr(KeptWithoutTheModel, "test_failure_" + _name, lambda self, f=_fail: self.check_failure_shape(f))
for _name, (_lines, _steps) in RETRIES.items():
    setattr(KeptWithoutTheModel, "test_retry_" + _name, lambda self, l=_lines, s=_steps: self.check_retry_shape(l, s))


if __name__ == "__main__":
    import unittest
    unittest.main()
