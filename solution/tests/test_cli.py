import os
import subprocess
import unittest

from helpers import ProjectCase, fake, LIB
import cli
import protocol
import store

DB_PASS = fake("hunter7", "-", "Zeta")
ONCE = os.path.join(os.path.dirname(LIB), "bin", "once")


class Add(ProjectCase):
    ENV = {"DB_PASSWORD": DB_PASS}

    def run_once(self, *argv):
        return cli.run(list(argv), self.root)

    def test_the_protocol_example_works_as_written(self):
        code, text = cli.run_line(cli.EXAMPLE, self.root)
        self.assertEqual(code, 0, text)
        self.assertIn(cli.EXAMPLE, protocol.text())

    def test_receipt_is_one_line_with_who_when_why(self):
        code, text = self.run_once("add", "Freeze the pricing page", "--why", "redesign in flight", "--who", "Dana")
        self.assertEqual(code, 0)
        self.assertEqual(text.count("\n"), 0)
        for part in ("kept 2026-12-08-freeze-the-pricing-page", "redesign in flight", "Dana, 2026-12-08"):
            self.assertIn(part, text)

    def test_defaults_never_invent(self):
        self.run_once("add", "Use tabs")
        e = store.load_all(self.root)[0][0]
        self.assertEqual((e["why"], e["who"], e["when"], e["scope"]), ("not stated", "Rana", "2026-12-08", "whole project"))

    def test_same_text_twice_keeps_one(self):
        self.run_once("add", "Use tabs")
        code, text = self.run_once("add", "use tabs.")
        self.assertEqual(code, 0)
        self.assertTrue(text.startswith("already kept"))
        self.assertEqual(len(store.load_all(self.root)[0]), 1)

    def test_reversal_is_refused_with_the_command_to_run(self):
        self.run_once("add", "We use pnpm, never npm")
        code, text = self.run_once("add", "We use npm, never pnpm")
        self.assertEqual(code, 1)
        self.assertIn("--replaces 2026-12-08-we-use-pnpm-never-npm", text)
        code, text = self.run_once("add", "We use npm, never pnpm", "--replaces", "2026-12-08-we-use-pnpm-never-npm")
        self.assertEqual(code, 0, text)
        states = {e["what"]: e["state"] for e in store.load_all(self.root)[0]}
        self.assertEqual(states, {"We use pnpm, never npm": "replaced", "We use npm, never pnpm": "live"})

    def test_full_path_is_converted_and_outside_path_refused(self):
        code, text = self.run_once("add", "Freeze pricing", "--paths", os.path.join(self.root, "apps/web/**"))
        self.assertEqual(code, 0, text)
        self.assertEqual(store.load_all(self.root)[0][0]["paths"], ["apps/web/**"])
        code, text = self.run_once("add", "Other", "--paths", "/etc/hosts")
        self.assertEqual(code, 1)
        self.assertNotIn(self.base, self.kept_text())

    def test_pasted_text_has_another_role(self):
        self.run_once("add", "No new dependencies without an OK", "--who", "Marta", "--pasted")
        e = store.load_all(self.root)[0][0]
        self.assertEqual((e["role"], e["source"], e["who"]), ("third-party", "pasted message: decided by Marta, passed on by Rana", "Marta"))

    def test_env_value_is_replaced_and_the_rest_is_kept(self):
        code, text = self.run_once("add", "The db password %s changes monthly" % DB_PASS, "--why", "audit")
        self.assertEqual(code, 0, text)
        self.assertNotIn(DB_PASS, text)
        self.assertNotIn(DB_PASS, self.kept_text())
        self.assertIn("$DB_PASSWORD", self.kept_text())

    def test_unknown_value_is_refused_then_allowed_with_the_flag(self):
        value = fake("Xk9#", "mQ2pLw7z")
        code, text = self.run_once("add", "log in with %s" % value)
        self.assertEqual(code, 1)
        self.assertNotIn(value, text)
        self.assertIn("--not-secret", text)
        self.assertNotIn(value, self.kept_text())
        code, _ = self.run_once("add", "log in with %s" % value, "--not-secret")
        self.assertEqual(code, 0)

    def test_bad_input_is_refused_in_one_line_and_changes_nothing(self):
        for argv in (["add"], ["add", "x", "--why"], ["add", "x", "--kind", "law"],
                     ["add", "x", "--when", "someday"], ["end"], ["show", "nope"], ["frobnicate"], ["doc", "undo"]):
            code, text = cli.run(argv, self.root)
            self.assertEqual(code, 1, argv)
            self.assertTrue(text.startswith("refused: "), text)
            self.assertEqual(text.count("\n"), 0)
        self.assertEqual(store.load_all(self.root)[0], [])

    def test_end_and_forget(self):
        self.run_once("add", "Use tabs")
        self.run_once("add", "Freeze pricing")
        self.assertEqual(self.run_once("end", "use-tabs", "--why", "linter owns it")[0], 0)
        self.assertEqual(self.run_once("forget", "freeze")[0], 0)
        self.assertEqual(self.run_once("list")[1], "nothing kept yet")
        self.assertEqual(len(self.run_once("list", "--all")[1].splitlines()), 2)

    def test_the_real_command_from_a_subfolder(self):
        os.makedirs(os.path.join(self.root, "apps/web"))
        out = subprocess.run([ONCE, "add", "Use tabs here", "--paths", "."], cwd=os.path.join(self.root, "apps/web"),
                             stdout=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertEqual(store.load_all(self.root)[0][0]["paths"], ["apps/web"])
        out = subprocess.run([ONCE, "nope"], cwd=self.root, stdout=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(out.returncode, 1)


class Protocol(unittest.TestCase):
    def test_under_the_limit(self):
        self.assertLessEqual(len(protocol.text()), protocol.LIMIT)

    def test_example_has_no_path_and_no_task_word(self):
        self.assertNotIn("--paths", cli.EXAMPLE)
        self.assertNotIn("--task", cli.EXAMPLE)
        self.assertNotIn("--until", cli.EXAMPLE)


if __name__ == "__main__":
    unittest.main()
