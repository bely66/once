import os
import unittest

from helpers import ProjectCase
import facts


class Facts(ProjectCase):
    def test_root_from_a_subfolder(self):
        os.makedirs(os.path.join(self.root, "a/b"))
        self.assertEqual(facts.project_root(os.path.join(self.root, "a/b")), self.root)

    def test_clock_override(self):
        self.assertEqual(facts.today(), "2026-12-08")
        os.environ["ONCE_NOW"] = "not a date"
        self.assertRegex(facts.today(), r"^\d{4}-\d{2}-\d{2}$")

    def test_person_is_a_name(self):
        self.assertEqual(facts.person(self.root), "Rana")

    def test_relpath(self):
        os.makedirs(os.path.join(self.root, "apps/web"))
        os.makedirs(os.path.join(self.root, "apps/web-old"))
        self.assertEqual(facts.relpath(self.root, os.path.join(self.root, "apps/web/src/**")), "apps/web/src/**")
        self.assertEqual(facts.relpath(self.root, "apps/web/"), "apps/web")
        self.assertEqual(facts.relpath(self.root, "./x.ts", cwd=os.path.join(self.root, "apps/web")), "apps/web/x.ts")
        self.assertEqual(facts.relpath(self.root, self.root), ".")
        self.assertIsNone(facts.relpath(self.root, "../other"))
        self.assertIsNone(facts.relpath(self.root, self.root + "-old/x"))
        self.assertIsNone(facts.relpath(self.root, "/etc/hosts"))

    def test_merged_branches_and_tags(self):
        self.git("checkout", "-q", "-b", "redesign")
        self.write("a.txt", "a")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "a")
        self.git("checkout", "-q", "-")
        before = facts.git_fingerprint(self.root)
        self.assertNotIn("redesign", facts.merged_branches(self.root))
        self.git("merge", "-q", "--no-ff", "redesign", "-m", "merge")
        self.git("tag", "v2.4.0")
        self.assertIn("redesign", facts.merged_branches(self.root))
        self.assertEqual(facts.tags(self.root), ["v2.4.0"])
        self.assertNotEqual(facts.git_fingerprint(self.root), before)

    def test_no_git_gives_empty_answers(self):
        folder = os.path.join(self.base, "plain")
        os.makedirs(folder)
        self.assertEqual(facts.project_root(folder), folder)
        self.assertEqual((facts.tags(folder), facts.merged_branches(folder), facts.tracked_files(folder)), ([], [], []))
        self.assertEqual(facts.person(folder) and True, True)


if __name__ == "__main__":
    unittest.main()
