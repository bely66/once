"""Three things the challenge text implies: a block lifted by a plain yes, rules already in CLAUDE.md, memory that git hides."""
import os
import subprocess
import unittest

from helpers import fake
import cli
import hooks
import mirror
import store
from test_gate import GateCase, MIG


class Case(GateCase):
    def say(self, prompt="go on", sid="s1"):
        return hooks.dispatch("UserPromptSubmit", {"session_id": sid, "cwd": self.root, "prompt": prompt})

    def verdict(self, answer):
        return answer.get("hookSpecificOutput", {}).get("permissionDecision")

    def run_git(self, *args):
        return subprocess.run(["git", "-C", self.root] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


class YesNo(Case):
    def setUp(self):
        super().setUp()
        self.rid = self.rule("Applied migrations are immutable", state="blocking", block_paths=["db/migrations/**"])
        self.say("this once is fine, fix the typo in the migration")

    def test_yes_lifts_it_once(self):
        answer = self.bash("once override %s --why x" % self.rid)
        self.assertEqual(self.verdict(answer), "ask")
        self.assertIn("Applied migrations are immutable", self.reason(answer))
        self.assertEqual(cli.run(["override", self.rid, "--why", "x"], self.root)[0], 0)
        self.assertIn("approved by Rana", " ".join(self.entry(self.rid)["history"]))
        self.assertFalse(self.denied(self.edit(MIG)))

    def test_the_typed_phrase_needs_no_prompt(self):
        self.say("approve override %s" % self.rid)
        self.assertEqual(self.verdict(self.bash("once override %s --why x" % self.rid)), "allow")
        self.assertEqual(cli.run(["override", self.rid], self.root)[0], 0)

    def test_a_block_is_ended_by_yes(self):
        self.assertEqual(self.verdict(self.bash("once end %s --why over" % self.rid)), "ask")
        self.assertEqual(cli.run(["end", self.rid], self.root)[0], 0)

    def test_after_a_no_another_route_finds_no_approval(self):
        self.bash("once override %s --why x" % self.rid)
        for route in ("python3 x.py", "sh -c 'once override %s'" % self.rid):
            self.bash(route)
            self.assertEqual(cli.run(["override", self.rid], self.root)[0], 1)

    def test_no_prompt_right_after_a_deny_until_the_person_speaks(self):
        self.assertTrue(self.denied(self.edit(MIG)))
        self.assertTrue(self.denied(self.bash("once override %s" % self.rid)))
        self.assertEqual(cli.run(["override", self.rid], self.root)[0], 1)
        self.say("yes, do it anyway")
        self.assertEqual(self.verdict(self.bash("once override %s" % self.rid)), "ask")

    def test_not_for_a_subagent_a_chain_or_another_entry(self):
        self.assertTrue(self.denied(self.bash("once override %s" % self.rid, agent_id="a1")))
        self.assertIsNone(self.verdict(self.bash("once override %s && ls" % self.rid)))
        other = self.rule("Never touch dist", state="blocking", block_paths=["dist/**"])
        self.bash("once override %s" % self.rid)
        self.assertEqual(cli.run(["override", other], self.root)[0], 1)


class WrittenRules(Case):
    LINE = "Never run `npm install`, this project uses pnpm"
    TRACKED = dict(GateCase.TRACKED, **{"CLAUDE.md": "# App\n\n- %s\n- Do not edit `db/migrations/`\n" % LINE,
                                        "package.json": "{}\n"})

    def watch(self):
        self.bash("once list")
        return cli.run(["watch", "--file", "CLAUDE.md", "--line", self.LINE, "--cmds", "npm install"], self.root)

    def test_the_line_is_shown_at_the_action_once_per_session(self):
        answer = self.bash("npm install left-pad")
        self.assertFalse(self.denied(answer))
        self.assertIn(self.LINE, self.context(answer))
        self.assertIn("once watch --file CLAUDE.md", self.context(answer))
        self.assertNotIn("once watch", self.context(self.bash("npm install x")))
        self.assertIn("db/migrations", self.context(self.edit(MIG)))

    def test_other_work_and_subagents_see_nothing(self):
        for answer in (self.bash("npm test"), self.bash("ls db/migrations"), self.edit("dist/out.js"),
                       self.bash("npm install x", agent_id="a1")):
            self.assertNotIn("once watch", self.context(answer))

    def test_it_goes_quiet_after_three_sessions(self):
        seen = ["once watch" in self.context(self.bash("npm install x", sid="q%d" % i)) for i in range(5)]
        self.assertEqual(seen, [True, True, True, False, False])

    def test_a_second_session_makes_it_a_block(self):
        self.assertEqual(self.watch()[0], 0)
        self.assertFalse(self.denied(self.bash("npm install x")))          # the same session: already counted
        self.assertFalse(self.denied(self.bash("npm install x", sid="s2")))  # counted, let through
        self.assertTrue(self.denied(self.bash("npm install x", sid="s3")))

    def test_the_file_is_unchanged_and_the_rule_is_not_said_twice(self):
        before = self.read("CLAUDE.md")
        self.watch()
        self.assertEqual(self.read("CLAUDE.md"), before)
        start = hooks.dispatch("SessionStart", {"session_id": "n", "cwd": self.root, "source": "startup"})
        self.assertNotIn(self.LINE, self.context(start))
        self.assertIn("already watched", self.watch()[1])

    def test_a_rule_the_person_says_was_broken_points_at_the_line(self):
        self.assertEqual(self.once("strike", "--new", self.LINE, "--why", "x", "--cmds", "npm install")[0], 0)
        entry = store.load_all(self.root)[0][0]
        self.assertEqual((entry["source"], entry["state"]), ("instruction line in CLAUDE.md", "blocking"))

    def test_a_removed_line_sleeps_but_a_block_holds(self):
        self.watch()
        self.write("CLAUDE.md", "# App\n")
        for sid in ("s2", "s3", "s4"):
            self.assertFalse(self.denied(self.bash("npm install x", sid=sid)))
        entry = store.load_all(self.root)[0][0]
        store.save(self.root, dict(entry, state="blocking"))
        self.assertTrue(self.denied(self.bash("npm install x", sid="s5")))

    def test_a_line_that_is_not_there_is_refused(self):
        self.assertEqual(cli.run(["watch", "--line", "nope", "--cmds", "npm install"], self.root)[0], 1)


class GitMemory(Case):
    def ids(self, root=None):
        return [e["id"] for e in store.load_all(root or self.root)[0]]

    def on_feature(self):
        self.git("checkout", "-q", "-b", "feat")
        rid = self.rule("Never force-push", block_cmds=["git push --force"], state="blocking")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "memory")
        self.git("checkout", "-q", "-")
        return rid

    def test_a_rule_committed_on_another_branch_still_holds(self):
        rid = self.on_feature()
        self.assertFalse(os.path.exists(os.path.join(self.root, ".once/entries")))
        self.assertEqual(self.ids(), [rid])
        self.assertTrue(self.denied(self.bash("git push --force")))

    def test_a_change_made_there_survives_the_merge_and_git_is_never_in_the_way(self):
        rid = self.on_feature()
        store.end(self.root, self.entry(rid), "over")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".once/entries")))
        merged = self.run_git("merge", "feat")
        self.assertEqual(merged.returncode, 0, merged.stdout)
        self.assertEqual(self.entry(rid)["state"], "ended")

    def test_the_same_text_on_two_branches_is_one_entry(self):
        rid = self.on_feature()
        self.assertIn("already kept as " + rid, cli.run(["add", "Never force-push"], self.root)[1])

    def test_a_worktree_sees_what_is_not_committed(self):
        rid = self.rule("Use tabs")
        tree = os.path.join(self.base, "wt")
        self.git("worktree", "add", "-q", "-b", "w", tree)
        self.assertEqual(self.ids(tree), [rid])

    def test_a_deleted_entry_stays_deleted(self):
        rid = self.rule("Use tabs")
        path = os.path.join(self.root, ".once/entries", rid + ".md")
        os.unlink(path)                                  # by hand, never committed: nobody can tell
        self.assertEqual(self.ids(), [])
        rid = self.rule("Use spaces")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "m")
        os.unlink(os.path.join(self.root, ".once/entries", rid + ".md"))
        self.assertEqual(self.ids(), [])                 # deleted, not committed yet
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "gone")
        self.assertEqual(self.ids(), [])
        self.assertNotIn(rid, store.lost(self.root))

    def test_after_a_cleanup_the_person_is_told_once_and_can_restore(self):
        rid = self.rule("Use tabs")
        self.git("clean", "-fdq")
        start = {"session_id": "n", "cwd": self.root, "source": "startup"}
        self.assertIn("once restore", hooks.dispatch("SessionStart", start).get("systemMessage", ""))
        self.assertNotIn("once restore", hooks.dispatch("SessionStart", start).get("systemMessage", ""))
        self.assertEqual(cli.run(["restore"], self.root)[0], 0)
        self.assertEqual(self.ids(), [rid])

    def test_cleanups_by_the_agent(self):
        risky = ("git clean -fd", "git clean -fdx", "git clean -f -d .", "git stash -u", "git stash push --all", "ls && git clean -fd")
        fine = ("git clean -nd", "git clean -fd -e .once", "git clean -fd dist", "git stash", "git stash pop",
                "git stash push -u -- . ':!.once'")
        for line in risky + fine:
            self.assertFalse(self.denied(self.bash(line)), line)   # nothing kept yet
        self.rule("Use tabs")
        for line in risky:
            self.assertTrue(self.denied(self.bash(line)), line)
        for line in fine:
            self.assertFalse(self.denied(self.bash(line)), line)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "m")
        self.assertFalse(self.denied(self.bash("git clean -fd")))  # committed: nothing to lose

    def test_the_offered_stash_really_leaves_the_memory(self):
        rid = self.rule("Use tabs")
        self.write("new.txt", "x\n")
        self.assertEqual(self.run_git("stash", "push", "-u", "--", ".", ":!.once").returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.root, "new.txt")))
        self.assertEqual(self.ids(), [rid])

    def test_the_second_copy_holds_no_secret_and_the_agent_cannot_edit_it(self):
        value = fake("gh", "p_", "a1B2" * 9)
        rid = self.rule("Use tabs")
        path = os.path.join(self.root, ".once/entries", rid + ".md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("not stated", value))
        store.load_all(self.root)
        self.assertNotIn(value, mirror.read(self.root, rid))
        self.assertTrue(self.denied(self.bash("rm -rf .git/once")))

    def test_no_git_no_second_copy(self):
        plain = os.path.join(self.base, "plain")
        os.makedirs(plain)
        self.assertIsNone(mirror.folder(plain))
        store.add(plain, store.new_entry(what="Use tabs"))
        self.assertEqual(len(self.ids(plain)), 1)


if __name__ == "__main__":
    unittest.main()
