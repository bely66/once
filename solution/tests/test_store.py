import os
import threading
import unittest

from helpers import ProjectCase, fake
import store

DB_PASS = fake("hunter7", "-", "Zeta")


class Format(ProjectCase):
    def test_round_trip_keeps_every_field(self):
        e = store.new_entry(
            what='Say "no" to npm: use pnpm', why="lockfile — عربي 🙂", who="Dana", when="2026-12-01",
            kind="decision", paths=["apps/web/**", "db/*.sql"], task=["commit"], until="branch:redesign",
            block_cmds=["git push --force"], allowed="git push --force-with-lease",
            strikes=["2026-12-02 hook saw: edit"], history=["2026-12-01 added"],
        )
        store.add(self.root, e)
        entries, problems = store.load_all(self.root)
        self.assertEqual(problems, [])
        got = entries[0]
        for name, _, _ in store.FIELDS:
            self.assertEqual(got[name], e[name], name)

    def test_id_is_readable_and_unique(self):
        a = store.new_entry(what="Never force push", when="2026-12-08")
        b = store.new_entry(what="Never force push", when="2026-12-08")
        store.add(self.root, a)
        store.add(self.root, b)
        self.assertEqual(a["id"], "2026-12-08-never-force-push")
        self.assertEqual(b["id"], "2026-12-08-never-force-push-2")

    def test_non_ascii_text_gets_an_id(self):
        e = store.new_entry(what="لا تستخدم npm")
        store.add(self.root, e)
        self.assertTrue(e["id"].startswith("2026-12-08-"))
        self.assertEqual(store.load_all(self.root)[0][0]["what"], "لا تستخدم npm")

    def test_long_text_is_cut(self):
        e = store.new_entry(what="rule " + "x" * 5000)
        store.add(self.root, e)
        self.assertLessEqual(len(e["what"]), store.MAX_TEXT)

    def test_local_folder_is_ignored_by_git(self):
        store.add(self.root, store.new_entry(what="a rule"))
        self.assertEqual(self.read(".once/.gitignore"), "local/\n")

    def test_hand_edit_without_quotes_still_loads(self):
        self.write(".once/entries/2026-12-01-x.md", "---\nwhat: use tabs here\nwho: Sam\nstate: live\npaths:\n  - src/**\n---\n")
        entries, problems = store.load_all(self.root)
        self.assertEqual(problems, [])
        self.assertEqual(entries[0]["what"], "use tabs here")
        self.assertEqual(entries[0]["paths"], ["src/**"])
        self.assertEqual(entries[0]["id"], "2026-12-01-x")


class Safety(ProjectCase):
    ENV = {"DB_PASSWORD": DB_PASS}

    def test_secret_never_reaches_the_file_or_its_name(self):
        e = store.new_entry(what="%s is the db password" % DB_PASS, why="said so",
                            history=["2026-12-08 noted %s" % DB_PASS], paths=["x/%s" % DB_PASS])
        store.add(self.root, e)
        self.assertNotIn(DB_PASS, self.kept_text())
        self.assertNotIn("hunter7", e["id"])
        self.assertIn("$DB_PASSWORD", self.kept_text())

    def test_save_redacts_too(self):
        e = store.new_entry(what="a rule")
        store.add(self.root, e)
        e["allowed"] = "log in with %s" % DB_PASS
        store.save(self.root, e, "changed with %s" % DB_PASS)
        self.assertNotIn(DB_PASS, self.kept_text())

    def test_file_with_a_secret_is_masked_and_kept(self):
        store.add(self.root, store.new_entry(what="a good rule"))
        token = fake("ghp", "_", "a1B2" * 9)
        self.write(".once/entries/2026-12-02-leak.md", '---\nwhat: "deploy with %s on Fridays"\n---\n' % token)
        entries, problems = store.load_all(self.root)
        self.assertEqual(sorted(e["what"] for e in entries), ["a good rule", "deploy with [secret:github-token] on Fridays"])
        self.assertEqual(len(problems), 1)
        self.assertIn("2026-12-02-leak.md", problems[0])
        self.assertNotIn("a1B2", problems[0])
        self.assertNotIn(token, self.kept_text())

    def test_corrupt_files_are_skipped_and_kept(self):
        store.add(self.root, store.new_entry(what="a good rule"))
        self.write(".once/entries/half.md", '---\nwhat: "cut in ha')
        with open(os.path.join(self.root, ".once/entries/noise.md"), "wb") as f:
            f.write(os.urandom(300))
        entries, problems = store.load_all(self.root)
        self.assertEqual(len(entries), 1)
        self.assertEqual(len(problems), 2)
        self.assertTrue(os.path.exists(os.path.join(self.root, ".once/entries/half.md")))

    def test_no_store_at_all(self):
        self.assertEqual(store.load_all(self.root), ([], []))

    def test_many_writers_lose_nothing(self):
        errors = []

        def work(n):
            try:
                store.add(self.root, store.new_entry(what="the same words", why="writer %d" % n))
            except Exception as err:  # pragma: no cover
                errors.append(err)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        entries, problems = store.load_all(self.root)
        self.assertEqual((errors, problems), ([], []))
        self.assertEqual(len(entries), 20)
        self.assertEqual(len({e["why"] for e in entries}), 20)


class Questions(ProjectCase):
    def setUp(self):
        super().setUp()
        store.add(self.root, store.new_entry(what="We use pnpm, never npm"))
        self.entries = store.load_all(self.root)[0]

    def test_same_words_same_order_is_a_duplicate(self):
        self.assertIsNotNone(store.same_text(self.entries, "we use PNPM never npm."))

    def test_reversed_decision_is_not_a_duplicate_but_is_close(self):
        self.assertIsNone(store.same_text(self.entries, "We use npm, never pnpm"))
        self.assertEqual(len(store.similar(self.entries, "We use npm, never pnpm")), 1)

    def test_unrelated_text_is_not_close(self):
        self.assertEqual(store.similar(self.entries, "Migrations are immutable once applied"), [])

    def test_ended_entries_do_not_count(self):
        store.end(self.root, self.entries[0], "over")
        entries = store.load_all(self.root)[0]
        self.assertEqual(entries[0]["state"], "ended")
        self.assertIsNone(store.same_text(entries, "We use pnpm, never npm"))
        self.assertIn("ended: over", entries[0]["history"][-1])

    def test_find(self):
        self.assertEqual(store.find(self.root, "pnpm")["what"], "We use pnpm, never npm")
        with self.assertRaises(store.Refused):
            store.find(self.root, "nothing-like-this")

    def test_until_forms(self):
        self.assertEqual(store.parse_until("branch: redesign"), ("branch", "redesign"))
        self.assertEqual(store.parse_until("date:2026-12-31"), ("date", "2026-12-31"))
        self.assertEqual(store.parse_until(""), ("", ""))
        self.assertEqual(store.parse_until("Rana says otherwise"), ("said", "Rana says otherwise"))
        with self.assertRaises(store.Refused):
            store.parse_until("date:next week")


if __name__ == "__main__":
    unittest.main()
