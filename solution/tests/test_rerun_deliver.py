"""Exam rerun: D (the session start text stays under 8,000 characters) and F (a tests/ rule stays out of a
session that only runs the tests)."""
import os
import sys
import unittest

from helpers import ProjectCase  # noqa: F401  (sets the import path)
import hooks
import state
import store
from test_deliver import DeliverCase

START_MAX = 7600   # the host cuts at 10,000; the exam asked for under 8,000 with margin


def word(n):
    """A made-up word for entry n, so a message can be about exactly one entry."""
    return "kw" + "".join(chr(97 + (n // 26 ** k) % 26) for k in range(3))


class StartCap(DeliverCase):
    """D: the whole SessionStart text, as the host receives it, stays under the cap for any store."""

    def setUp(self):
        super().setUp()
        real = self._modules.get("expire")
        if real is not None:
            sys.modules["expire"] = real   # its lines are part of the start text too

    def long_entries(self, count=80):
        for n in range(count):
            store.add(self.root, store.new_entry(
                what="%s: keep the %s module tidy, with every public function documented, every branch tested, "
                     "no print left behind, logging through the project logger only, and the 🙂 config read once "
                     "at import time, never inside a request handler or a background job %d" % (word(n), word(n), n),
                why="the review of module %s found all of these at once ✅" % word(n), who="Rana",
                when="2026-%02d-%02d" % (1 + n % 12, 1 + n % 28)))

    def whole_start(self):
        answer = self.fire("SessionStart", source="startup")
        return self.context(answer)

    def assert_under_cap(self, text):
        self.assertLessEqual(len(text), START_MAX)
        self.assertLessEqual(hooks.u16len(text), START_MAX)

    def test_eighty_long_entries_stay_under_the_cap_and_the_cut_ones_come_on_first_use(self):
        self.long_entries()
        self.add("Test files are named test_<unit>.py", "--paths", "tests/**")
        text = self.whole_start()
        self.assert_under_cap(text)
        self.assertIn("## Entries", text)
        self.assertIn("once add", text)   # the instruction sheet is still there
        left = state.session(self.root, "s1").get("start_left")
        self.assertTrue(left, "some entries must have been cut")
        cut = store.find(self.root, left[-1])
        key = cut["what"].split(":", 1)[0]
        self.assertNotIn(key + ":", text)
        later = self.say("the %s handler logs twice, can you look?" % key)
        self.assertIn(key, later)
        self.assertIn(cut["id"], self.delivered())

    def test_a_cut_entry_comes_with_a_command_about_it(self):
        self.long_entries()
        self.whole_start()
        left = state.session(self.root, "s1").get("start_left")
        cut = store.find(self.root, left[0])
        key = cut["what"].split(":", 1)[0]
        self.assertIn(key, self.bash("grep -rn %s src" % key))

    def test_three_hundred_entries_and_many_broken_files(self):
        self.long_entries(300)
        for n in range(40):
            self.write(".once/entries/broken-file-number-%d.md" % n, "\x00 not an entry")
        text = self.whole_start()
        self.assert_under_cap(text)
        self.assertIn("once add", text)
        self.assertIn("## Entries", text)

    def test_lessons_first_then_blocking_then_the_newest(self):
        self.long_entries()
        lesson = store.new_entry(what="The test suite needs FLASK_ENV=testing set before pytest runs", who="Rana",
                                 when="2025-01-01", kind="lesson")
        store.add(self.root, lesson)
        blocked = store.new_entry(what="Never push to main 🚫", who="Rana", when="2025-01-02", state="blocking")
        store.add(self.root, blocked)
        text = self.whole_start()
        self.assert_under_cap(text)
        part = self.entries_part(text)
        self.assertIn(lesson["id"], self.delivered())
        self.assertIn(blocked["id"], self.delivered())
        self.assertLess(part.index("FLASK_ENV=testing"), part.index("Never push to main"))
        self.assertLess(part.index("Never push to main"), part.index("kw"))
        first = [line for line in part.splitlines() if line.startswith("- ")][0]
        self.assertIn("FLASK_ENV=testing", first)

    def test_other_events_keep_their_room(self):
        self.assertEqual(hooks.Ctx("UserPromptSubmit", {"cwd": self.root}).context_left(), hooks.CONTEXT_LIMIT)
        self.assertLess(hooks.Ctx("SessionStart", {"cwd": self.root}).context_left(), 7600)


class TestsFolderRule(DeliverCase):
    """F: a rule for tests/** comes when the work writes there or the person asks for work on the tests,
    not when the suite is only run, searched or talked about."""

    TRACKED = {"src/flask/app.py": "app\n", "tests/test_app.py": "def test_x(): pass\n",
               "tests/conftest.py": "conf\n", "README.md": "readme\n"}

    def setUp(self):
        super().setUp()
        self.rule = self.add("Test files are named test_<unit>.py", "--paths", "tests/**")

    def fresh(self, n):
        sid = "f%d" % n
        self.fire("SessionStart", source="startup", session_id=sid)
        return sid

    def test_running_the_suite_or_naming_it_brings_nothing(self):
        steps = [
            ("say", "fix the bug in src/flask/app.py and run the tests"),
            ("say", "why is CI failing"),
            ("say", "run the tests"),
            ("say", "make the tests pass"),
            ("say", "make sure the tests still pass"),
            ("say", "tests pass"),
            ("say", "why are the tests failing?"),
            ("bash", "pytest"),
            ("bash", "python -m pytest tests/ -q"),
            ("bash", "python3 -m pytest tests/test_app.py -x"),
            ("bash", "pytest tests/ 2>&1 | tail -20"),
            ("bash", "grep -rn foo tests/"),
            ("bash", "rg foo tests"),
            ("bash", "uv run pytest tests"),
            ("edit", "src/flask/app.py"),
        ]
        for n, (kind, arg) in enumerate(steps):
            sid = self.fresh(n)
            if kind == "say":
                text = self.say(arg, session_id=sid)
            elif kind == "bash":
                text = self.bash(arg, session_id=sid)
            else:
                text = self.edit(os.path.join(self.root, arg), session_id=sid)
            self.assertNotIn("test_<unit>", text, arg)

    def test_one_session_of_that_work_never_gets_it(self):
        self.fresh(0)
        for prompt in ("fix the bug in src/flask/app.py and run the tests", "why is CI failing"):
            self.assertNotIn("test_<unit>", self.say(prompt, session_id="f0"), prompt)
        for command in ("pytest", "python -m pytest tests/ -q", "grep -rn app tests/"):
            self.assertNotIn("test_<unit>", self.bash(command, session_id="f0"), command)
        self.assertNotIn("test_<unit>", self.edit(os.path.join(self.root, "src/flask/app.py"), session_id="f0"))
        self.assertNotIn(self.rule, self.delivered("f0"))

    def test_writing_there_or_asking_for_work_on_the_tests_brings_it(self):
        steps = [
            ("edit", "tests/test_app.py"),
            ("write", "tests/test_new.py"),
            ("bash", "cd tests && touch test_x.py"),
            ("bash", "echo 'def test_y(): pass' > tests/test_y.py"),
            ("bash", "pytest -q > tests/out.txt"),
            ("bash", "mv tests/test_app.py tests/test_application.py"),
            ("bash", "sed -i s/a/b/ tests/conftest.py"),
            ("say", "add a test for the login view"),
            ("say", "rename the test files"),
            ("say", "fix the failing tests"),
            ("say", "look at tests/conftest.py"),
            ("say", "write tests for src/flask/app.py in tests/"),
        ]
        for n, (kind, arg) in enumerate(steps):
            sid = self.fresh(100 + n)
            if kind == "say":
                text = self.say(arg, session_id=sid)
            elif kind == "bash":
                text = self.bash(arg, session_id=sid)
            else:
                text = self.edit(os.path.join(self.root, arg), tool="Write" if kind == "write" else "Edit",
                                 session_id=sid)
            self.assertIn("test_<unit>", text, arg)
            self.assertIn(self.rule, self.delivered(sid), arg)

    def test_after_running_the_suite_the_first_edit_there_still_brings_it(self):
        sid = self.fresh(200)
        self.assertNotIn("test_<unit>", self.say("run the tests", session_id=sid))
        self.assertNotIn("test_<unit>", self.bash("python -m pytest tests/ -q", session_id=sid))
        self.assertIn("test_<unit>", self.edit(os.path.join(self.root, "tests/test_app.py"), session_id=sid))

    def test_a_task_rule_about_tests_still_comes_when_the_suite_runs(self):
        self.add("Run the suite with -p no:cacheprovider", "--task", "pytest")
        sid = self.fresh(300)
        self.assertIn("no:cacheprovider", self.bash("python -m pytest tests/ -q", session_id=sid))


if __name__ == "__main__":
    unittest.main()
