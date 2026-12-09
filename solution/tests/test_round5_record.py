"""Round 5 exam items 1, 5 and 6: what `once add` records, and what the stop net keeps.

Item 1: free text in --until that names a branch or a tag becomes branch:<name> or tag:<name>.
Item 5: an entry says where it applies when the rule text itself names it.
Item 6: a project fact said plainly is asked about with a ready command, and kept when said again.
"""
import os
import subprocess

from helpers import ProjectCase, fake
from test_capture import CaptureCase
import capture
import cli
import expire
import hooks
import state
import store


def entry_of(root, what):
    return [e for e in store.load_all(root)[0] if e["what"] == what][-1]


# --- item 1 ---------------------------------------------------------------------------------

class UntilNamesABranch(ProjectCase):
    TRACKED = {"shared.txt": "base\n", "other.txt": "one\n"}

    def add(self, *argv):
        return cli.run(["add"] + list(argv), self.root)

    def branch_with_work(self, name):
        main = subprocess.check_output(["git", "-C", self.root, "rev-parse", "--abbrev-ref", "HEAD"]).decode().strip()
        self.git("checkout", "-q", "-b", name)
        self.write(name + ".txt", "work\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "work on " + name)
        self.git("checkout", "-q", main)
        return main

    def test_said_text_with_an_existing_branch_is_turned_into_branch(self):
        self.branch_with_work("tutorial-refresh")
        code, text = self.add("Do not edit the tutorial", "--until", "said:tutorial-refresh is merged")
        self.assertEqual(code, 0, text)
        self.assertEqual(entry_of(self.root, "Do not edit the tutorial")["until"], "branch:tutorial-refresh")
        self.assertIn("until branch:tutorial-refresh", text)

    def test_free_text_without_the_prefix_and_with_the_word_branch(self):
        self.branch_with_work("tutorial-refresh")
        code, text = self.add("Do not edit the tutorial", "--until", "the tutorial-refresh branch is merged")
        self.assertEqual(code, 0, text)
        self.assertEqual(entry_of(self.root, "Do not edit the tutorial")["until"], "branch:tutorial-refresh")

    def test_a_remote_branch_counts(self):
        self.git("update-ref", "refs/remotes/origin/feature/search", "HEAD")
        code, text = self.add("Keep the old search", "--until", "feature/search lands")
        self.assertEqual(code, 0, text)
        self.assertEqual(entry_of(self.root, "Keep the old search")["until"], "branch:feature/search")

    def test_an_existing_tag(self):
        self.git("tag", "v3.2.0")
        code, text = self.add("No new features", "--until", "v3.2.0 is released")
        self.assertEqual(code, 0, text)
        self.assertEqual(entry_of(self.root, "No new features")["until"], "tag:v3.2.0")

    def test_branch_form_with_words_after_the_name(self):
        code, text = self.add("Do not edit the tutorial", "--until", "branch:tutorial-refresh is merged")
        self.assertEqual(code, 0, text)
        self.assertEqual(entry_of(self.root, "Do not edit the tutorial")["until"], "branch:tutorial-refresh")

    def test_a_name_that_does_not_exist_yet_is_refused_with_the_forms(self):
        for until, name in (("said:tutorial-refresh is merged", "tutorial-refresh"), ("3.2 ships", "3.2"),
                            ("feature/x is merged", "feature/x")):
            code, text = self.add("Do not edit the tutorial", "--until", until)
            self.assertEqual(code, 1, until)
            self.assertIn("--until branch:%s" % name, text)
            self.assertIn("--until tag:%s" % name, text)
            self.assertIn("--until-said", text)
        self.assertEqual(store.load_all(self.root)[0], [])

    def test_until_said_keeps_it_as_written(self):
        code, text = self.add("Do not edit the tutorial", "--until", "said:tutorial-refresh is merged", "--until-said")
        self.assertEqual(code, 0, text)
        self.assertEqual(entry_of(self.root, "Do not edit the tutorial")["until"], "said:tutorial-refresh is merged")

    def test_plain_said_text_and_the_current_branch_stay_said(self):
        code, text = self.add("Keep the banner", "--until", "the person says the launch is over")
        self.assertEqual(code, 0, text)
        self.assertEqual(entry_of(self.root, "Keep the banner")["until"], "said:the person says the launch is over")
        current = subprocess.check_output(["git", "-C", self.root, "rev-parse", "--abbrev-ref", "HEAD"]).decode().strip()
        code, text = self.add("Keep the footer", "--until", "the fix lands in %s" % current)
        self.assertEqual(code, 0, text)
        self.assertTrue(entry_of(self.root, "Keep the footer")["until"].startswith("said:"))

    def ended(self, memory=None):
        return expire.evaluate_ends(self.root, store.load_all(self.root)[0], memory)

    def test_converted_rule_ends_after_a_normal_merge(self):
        self.branch_with_work("tutorial-refresh")
        self.assertEqual(self.add("Do not edit the tutorial", "--until", "tutorial-refresh is merged")[0], 0)
        self.assertEqual(self.ended(), [])
        self.git("merge", "-q", "--no-ff", "-m", "merge it", "tutorial-refresh")
        self.assertEqual(len(self.ended()), 1)

    def test_converted_rule_ends_after_a_squash_merge(self):
        self.branch_with_work("tutorial-refresh")
        self.assertEqual(self.add("Do not edit the tutorial", "--until", "tutorial-refresh is merged")[0], 0)
        self.git("merge", "-q", "--squash", "tutorial-refresh")
        self.git("commit", "-q", "-m", "tutorial refresh, squashed")
        (_, evidence), = self.ended()
        self.assertIn("tutorial-refresh was merged", evidence)  # one commit: squash and rebase look the same

    def test_deleted_after_merge_ends_with_the_tip_seen_by_once_add(self):
        self.branch_with_work("tutorial-refresh")
        self.assertEqual(self.add("Do not edit the tutorial", "--until", "tutorial-refresh is merged")[0], 0)
        self.git("merge", "-q", "--no-ff", "-m", "merge it", "tutorial-refresh")
        self.git("branch", "-d", "tutorial-refresh")
        # No hook ran between the add and the delete: the tip was remembered by the add itself.
        hooks.dispatch("UserPromptSubmit", {"prompt": "carry on", "session_id": "s1", "cwd": self.root})
        self.assertEqual(entry_of(self.root, "Do not edit the tutorial")["state"], "ended")

    def test_deleted_after_a_default_merge_message_ends_with_no_memory(self):
        self.assertEqual(self.add("Do not edit the tutorial", "--until", "branch:tutorial-refresh")[0], 0)
        self.branch_with_work("tutorial-refresh")
        self.git("merge", "-q", "--no-ff", "--no-edit", "tutorial-refresh")
        self.git("branch", "-d", "tutorial-refresh")
        (_, evidence), = self.ended({})
        self.assertIn("tutorial-refresh", evidence)

    def test_deleted_without_a_merge_stays(self):
        self.assertEqual(self.add("Do not edit the tutorial", "--until", "branch:tutorial-refresh")[0], 0)
        self.branch_with_work("tutorial-refresh")
        self.git("branch", "-D", "tutorial-refresh")
        self.assertEqual(self.ended({}), [])


# --- item 5 ---------------------------------------------------------------------------------

class ScopeFromTheText(ProjectCase):
    def add(self, *argv):
        return cli.run(["add"] + list(argv), self.root)

    def test_new_deprecations(self):
        what = "From now on name 3.2 in new deprecations"
        code, text = self.add(what, "--why", "not stated")
        self.assertEqual(code, 0, text)
        self.assertIn("applies to: new deprecations", text)
        entry = entry_of(self.root, what)
        self.assertEqual(entry["scope"], "new deprecations")
        self.assertIn("applies to: new deprecations", cli.run(["list"], self.root)[1])
        self.assertIn("**Applies to:** new deprecations", cli.run(["show", entry["id"]], self.root)[1])
        context = hooks.dispatch("SessionStart", {"session_id": "s1", "cwd": self.root, "source": "startup"})
        self.assertIn("new deprecations", context.get("hookSpecificOutput", {}).get("additionalContext", ""))

    def test_other_clear_limiters(self):
        for what, scope in (("Use 4 spaces for Python files", "Python files"),
                            ("Never mock the database in tests", "tests"),
                            ("When writing migrations, keep one file per table", "When writing migrations"),
                            ("Log a warning for new endpoints", "new endpoints")):
            code, text = self.add(what, "--keep-both")
            self.assertEqual(code, 0, text)
            self.assertEqual(entry_of(self.root, what)["scope"], scope, what)

    def test_no_limiter_stays_whole_project(self):
        for what in ("Use tabs", "Write dates in ISO format", "We use pnpm, never npm"):
            self.assertEqual(self.add(what, "--keep-both")[0], 0, what)
            self.assertEqual(entry_of(self.root, what)["scope"], "whole project", what)

    def test_given_scope_paths_or_task_win(self):
        self.add("Name 3.2 in new deprecations", "--scope", "the deprecation helper")
        self.assertEqual(entry_of(self.root, "Name 3.2 in new deprecations")["scope"], "the deprecation helper")
        self.add("Never mock the database in tests", "--paths", "api/**")
        self.assertEqual(entry_of(self.root, "Never mock the database in tests")["scope"], "paths api/**")

    def test_a_limiter_that_cannot_be_read_is_asked_about_once(self):
        what = "Use decimals only in the billing module"
        code, text = self.add(what)
        self.assertEqual(code, 1)
        self.assertIn('--scope "', text)
        self.assertIn('--scope "whole project"', text)
        self.assertEqual(store.load_all(self.root)[0], [])
        code, text = self.add(what)
        self.assertEqual(code, 0, text)   # asked once: the same command again is kept
        code, text = self.add("Use floats only in the charts", "--scope", "the charts")
        self.assertEqual(code, 0, text)
        self.assertEqual(entry_of(self.root, "Use floats only in the charts")["scope"], "the charts")


# --- item 6 ---------------------------------------------------------------------------------

WORDINGS = ("test files here are named test_<thing>.py",
            "we name tests test_*.py, not *_test.py",
            "remember, tests go in files starting with test_")
LONG_ANSWER = "I looked at the folder and the layout. " * 30


class TheSentencesAreRules(ProjectCase):
    def test_not_refused_as_a_question_or_joke(self):
        for n, text in enumerate(WORDINGS + ("tests are named test_<x>.py", "we call test files test_<x>.py",
                                             "test files should be called test_<x>.py")):
            self.assertFalse(cli.kind_of_text_is_not_a_rule(text, "rule"), text)
            code, out = cli.run(["add", text, "--keep-both"], self.root)
            self.assertEqual(code, 0, out)

    def test_each_wording_is_a_candidate(self):
        for text in WORDINGS + ("tests are named test_<x>.py", "we call test files test_<x>.py",
                                "From now on we use pnpm, never npm."):
            self.assertTrue(capture.candidate(text), text)

    def test_not_a_candidate(self):
        for text in ("what if test files were named test_x.py?", "just this once, name the file test_x.py",
                     "lol we name tests banana_*.py", "run the tests and show me the output",
                     "Remember to update the policy page; it should only show when the user is logged in.",
                     "The form must have a required email field. Don't change the tests.",
                     "the staging database lives on the second cluster", "fix the login bug", ""):
            self.assertFalse(capture.candidate(text), text)


class StopAsksWithTheSentence(CaptureCase):
    def session(self, sid, text, answer=LONG_ANSWER):
        self.say(text, session_id=sid)
        self.tool("ls", session_id=sid)
        self.tool("cat setup.cfg", session_id=sid)
        return self.stop(session_id=sid, last_assistant_message=answer)

    def test_a_plain_fact_is_asked_with_a_ready_command(self):
        for n, text in enumerate(WORDINGS):
            os.environ["ONCE_STATE_DIR"] = os.path.join(self.base, "state-%d" % n)  # each wording on its own
            os.makedirs(os.environ["ONCE_STATE_DIR"])
            answer = self.session("s%d" % n, text)
            self.assertTrue(self.blocked(answer), text)
            self.assertIn('once add "%s" --why "not stated" --who "Rana"' % text, self.reason_of(answer))

    def test_said_again_in_another_session_is_kept_by_the_code(self):
        self.assertTrue(self.blocked(self.session("s1", WORDINGS[0])))
        self.assertEqual(store.load_all(self.root)[0], [])   # the model did not keep it
        answer = self.session("s2", WORDINGS[1])
        self.assertFalse(self.blocked(answer))
        (entry,) = store.load_all(self.root)[0]
        self.assertEqual(entry["what"], WORDINGS[1])
        self.assertEqual((entry["who"], entry["why"]), ("Rana", "not stated"))
        self.assertIn("2 sessions", entry["source"])
        self.assertIn(entry["id"], answer.get("systemMessage", ""))
        # The third wording is the same fact again: nothing more to ask or keep.
        self.assertFalse(self.blocked(self.session("s3", WORDINGS[2])))
        self.assertEqual(len(store.load_all(self.root)[0]), 1)

    def test_said_again_in_the_same_session_is_not_kept_by_the_code(self):
        self.assertTrue(self.blocked(self.session("s1", WORDINGS[0])))
        self.session("s1", WORDINGS[1])
        self.assertEqual(store.load_all(self.root)[0], [])

    def test_nothing_when_the_model_kept_it(self):
        self.say(WORDINGS[0])
        self.tool("ls")
        cli.run(["add", WORDINGS[0], "--why", "not stated"], self.root)
        self.assertEqual(self.stop(last_assistant_message=LONG_ANSWER), {})
        answer = self.session("s2", WORDINGS[1])
        self.assertFalse(self.blocked(answer))
        self.assertEqual(len(store.load_all(self.root)[0]), 1)

    def test_a_question_or_a_one_task_instruction_is_never_kept(self):
        for n, text in enumerate(("what if test files were named test_x.py?", "just this once, name the file test_x.py")):
            self.session("q%d" % n, text)
        self.assertEqual(store.load_all(self.root)[0], [])
        self.assertNotIn("test_x", self.kept_text())

    def test_a_secret_is_never_kept_in_the_state(self):
        key = fake("AKIA", "ABCDEFGHIJKLMNOP")
        self.session("s1", "we name the deploy key %s in the config" % key)
        self.session("s2", "remember, we name the deploy key %s in the config" % key)
        self.assertNotIn(key, self.kept_text())


if __name__ == "__main__":
    import unittest
    unittest.main()
