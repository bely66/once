"""The Flask reproduction: tests fail because nothing is installed, the set-up fixes it, a lesson is kept,
and the next session runs the set-up before the tests."""
import os

from test_lessons import LessonCase
import cli
import hooks
import lessons
import store

NO_FLASK = ("ImportError while loading conftest '/x/tests/conftest.py'.\n"
            "tests/conftest.py:7: in <module>\n    from flask import Flask\n"
            "E   ModuleNotFoundError: No module named 'flask'")
NOT_FOUND = "(eval):1: command not found: pytest"
SETUP = "python -m venv .venv && .venv/bin/pip install -e . && .venv/bin/pip install -r requirements/tests.txt"


class FlaskCase(LessonCase):
    TRACKED = {"src/flask/app.py": "x\n", "tests/test_app.py": "x\n", "requirements/tests.txt": "pytest\n"}

    def pre(self, command, **extra):
        return hooks.dispatch("PreToolUse", self.data("Bash", {"command": command}, **extra))

    def keep(self, answer):
        """Run the pre-filled line the model was given, the way a small model would."""
        text = answer["hookSpecificOutput"]["additionalContext"]
        line = text[text.index("once add"):].split("\n")[0]
        code, out = cli.run_line(line.replace("<the real error, one line>", "No module named flask"), self.root)
        self.assertEqual(code, 0, out)
        return line

    def lessons_kept(self):
        return [e for e in store.load_all(self.root)[0] if store.is_active(e) and e.get("kind") == "lesson"]

    def reminder(self, answer):
        out = answer.get("hookSpecificOutput") or {}
        return (out.get("permissionDecisionReason") or "") + (out.get("additionalContext") or "")


class Reproduction(FlaskCase):
    def run_session_one(self, fail, code, output, retry):
        self.failed(fail, output, code=code)
        self.ok(SETUP, "Successfully installed flask")
        answer = self.ok(retry, "42 passed in 1.2s")
        self.assertIn("once add --kind lesson", self.reminder(answer), "the ask comes when the fix works")
        line = self.keep(answer)
        self.assertNotIn("<the commands", line)                # fully pre-filled
        self.assertIn("python -m venv .venv", line)
        self.assertIn("pip install -e .", line)
        self.assertIn("pip install -r requirements/tests.txt", line)
        self.assertEqual(len(self.lessons_kept()), 1)
        self.assertIsNone(self.ask())                          # Stop does not ask again

    def run_session_two(self):
        start = hooks.dispatch("SessionStart", {"session_id": "s2", "cwd": self.root, "source": "startup"})
        self.assertIn("python -m venv .venv", start["hookSpecificOutput"]["additionalContext"])
        self.ran = []
        first = self.pre("pytest", session_id="s2")
        said = self.reminder(first)
        self.assertIn("python -m venv .venv", said)
        self.assertIn("requirements/tests.txt", said)
        self.assertIn(self.lessons_kept()[0]["id"], said)
        again = self.pre("pytest", session_id="s2")            # never in the way twice
        self.assertNotIn("permissionDecision", again.get("hookSpecificOutput") or {})
        self.assertNotIn("venv", self.reminder(again))

    def test_python_m_pytest_no_module(self):
        self.run_session_one("python -m pytest", 1, NO_FLASK, ".venv/bin/python -m pytest tests/ -q")
        self.run_session_two()

    def test_pytest_not_found(self):
        self.run_session_one("pytest", 127, NOT_FOUND, "source .venv/bin/activate && pytest -x 2>&1 | tail -20")
        self.run_session_two()

    def test_install_and_retry_in_one_line(self):
        self.failed("pytest", NOT_FOUND, code=127)
        answer = self.ok("pip install -e . && pip install pytest && pytest tests/ -q", "3 passed")
        self.assertIn("pip install -e .", self.reminder(answer))
        self.keep(answer)
        self.assertEqual(len(self.lessons_kept()), 1)

    def test_an_edit_in_between_does_not_cancel_an_install(self):
        self.failed("python -m pytest", NO_FLASK)
        self.edit("src/flask/app.py")                          # the task also asked for a code change
        self.ok(SETUP)
        answer = self.ok("python -m pytest tests", "42 passed")
        self.assertIn("pip install -e .", self.reminder(answer))

    def test_steps_already_run_in_session_two_mean_no_reminder(self):
        self.failed("python -m pytest", NO_FLASK)
        self.ok(SETUP)
        self.keep(self.ok("python -m pytest", "42 passed"))
        self.ran = []
        self.ok(SETUP, session_id="s3")
        self.assertEqual(self.reminder(self.pre("pytest -q", session_id="s3")), "")
        self.assertEqual(self.reminder(self.pre(".venv/bin/pip install -e . && pytest", session_id="s4")), "")

    def test_a_subagent_is_not_held_up(self):
        self.failed("python -m pytest", NO_FLASK)
        self.ok(SETUP)
        self.keep(self.ok("python -m pytest", "42 passed"))
        self.assertEqual(self.reminder(self.pre("pytest", session_id="s5", agent_id="a1")), "")

    def test_a_lesson_written_by_hand_is_followed_too(self):
        store.add(self.root, store.new_entry(kind="lesson", what="Before npm test: run npm ci, then npm run build",
                                             why="dist was missing", who="observed in session"))
        said = self.reminder(self.pre("npm run test -- --watch=false", session_id="s6"))
        self.assertIn("npm ci", said)
        self.assertEqual(self.reminder(self.pre("pnpm test", session_id="s6")), "")


class Guards(FlaskCase):
    def test_flaky_rerun(self):
        self.failed("python -m pytest", NO_FLASK)
        self.ok("python -m pytest -x")
        self.assertIsNone(self.ask())

    def test_a_real_code_fix(self):
        self.failed("python -m pytest", "E   AssertionError: assert 1 == 2\nFAILED tests/test_app.py::test_x")
        self.edit("src/flask/app.py")
        self.ok("python -m pytest tests/test_app.py")
        self.assertIsNone(self.ask())
        self.failed("pytest", "E   AssertionError")
        self.ok("ruff check src")
        self.edit("src/flask/app.py", tool="Write")
        self.ok("pytest")
        self.assertIsNone(self.ask())

    def test_a_typo(self):
        self.failed("pytets", "(eval):1: command not found: pytets", code=127)
        self.ok("pip install pytest")
        self.ok("pytest")
        self.assertIsNone(self.ask())

    def test_another_program_is_not_the_same_command(self):
        self.failed("python -m pytest", NO_FLASK)
        self.ok(SETUP)
        self.ok("python -m mypy src")
        self.ok("python app.py")
        self.assertIsNone(self.ask())

    def test_families(self):
        def ident(command):
            return [lessons._ident(s) for s in lessons.cmdparse.parse(command) if s.words][-1]
        same = [("pytest", ".venv/bin/pytest tests -q"), ("pytest", "python3 -m pytest -x"),
                ("python -m pytest", "uv run pytest"), ("npm test", "npm t"), ("npm test", "npm run test -- --ci"),
                ("make test", "make -j4 test"), ("pnpm test", "pnpm run test")]
        for a, b in same:
            self.assertEqual(ident(a), ident(b), (a, b))
        differ = [("pytest", "pytets"), ("npm test", "pnpm test"), ("npm test", "npm run build"),
                  ("python -m pytest", "python -m mypy"), ("make test", "make build"), ("python a.py", "python b.py")]
        for a, b in differ:
            self.assertNotEqual(ident(a), ident(b), (a, b))


if __name__ == "__main__":
    import unittest
    unittest.main()
