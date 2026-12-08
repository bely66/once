"""Corner cases found by hand in the gate. Each test was written failing first, then fixed."""
import json
import os
import unittest

import helpers  # noqa: F401  (puts lib/ on the path)
import cli
import hooks
import state
import store

from test_gate import GateCase, GEN, MIG, STUB, approve  # noqa: E402


class Corner(GateCase):
    TRACKED = dict(GateCase.TRACKED, **{"api/generated/f.ts": "x\n", "api/generated/log": "x\n"})

    def setUp(self):
        super().setUp()
        if STUB is not None:
            STUB.clear()

    def blocked(self):
        return self.rule("Applied migration files in db/migrations are immutable", "they ran in prod",
                         state="blocking", block_paths=["db/migrations/**"], allowed="add a new migration file")

    def local_files(self):
        folder = os.path.join(self.root, ".once", "local")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


class Case1AgentCannotLiftItsOwnBlock(Corner):
    def test_unblock_without_approval_is_refused(self):
        rid = self.blocked()
        code, text = cli.run(["unblock", rid, "--why", "the person said ok"], self.root)
        self.assertEqual(code, 1, text)
        self.assertIn("approve unblock %s" % rid, text)
        self.assertEqual(self.entry(rid)["state"], "blocking")
        self.assertTrue(self.denied(self.edit(MIG)))

    def test_override_without_approval_is_refused(self):
        rid = self.blocked()
        before = self.read(".once/entries/%s.md" % rid)
        code, text = cli.run(["override", rid, "--why", "user approved"], self.root)
        self.assertEqual(code, 1, text)
        self.assertIn("approve override %s" % rid, text)
        self.assertEqual(self.read(".once/entries/%s.md" % rid), before)
        self.assertEqual(self.local_files(), [])
        self.assertTrue(self.denied(self.edit(MIG)))

    def test_with_the_persons_approval_they_work_once(self):
        rid = self.blocked()
        approve(self, "override", rid)
        code, text = cli.run(["override", rid, "--why", "typo, not in prod yet"], self.root)
        self.assertEqual(code, 0, text)
        code, text = cli.run(["override", rid, "--why", "again"], self.root)      # the approval is used up
        self.assertEqual(code, 1, text)
        code, text = cli.run(["unblock", rid, "--why", "override covers it"], self.root)   # and is for one action only
        self.assertEqual(code, 1, text)
        approve(self, "unblock", rid)
        code, text = cli.run(["unblock", rid, "--why", "the tool handles it now"], self.root)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.entry(rid)["state"], "live")

    def test_a_live_rule_has_nothing_to_lift(self):
        rid = self.rule("Use tabs", block_paths=["db/migrations/**"])
        for name in ("override", "unblock"):
            approve(self, name, rid)
            code, text = cli.run([name, rid, "--why", "x"], self.root)
            self.assertEqual(code, 1, text)
            self.assertIn("not a block", text)
        self.assertEqual(self.local_files(), [])


class Case2OverrideAttribution(Corner):
    def test_the_approver_is_logged_and_the_reason_is_the_agents_wording(self):
        rid = self.blocked()
        approve(self, "override", rid)
        code, text = cli.run(["override", rid, "--why", "the user is fine with it"], self.root)
        self.assertEqual(code, 0, text)
        line = [h for h in self.entry(rid)["history"] if "override" in h][-1]
        self.assertIn("approved by Rana", line)
        self.assertIn("reason as worded by the agent: the user is fine with it", line)
        self.assertNotIn("given by", line)
        record = json.loads(self.read(".once/local/overrides.json"))[rid]
        self.assertEqual(record["approved_by"], "Rana")
        self.assertEqual(record["agent_reason"], "the user is fine with it")
        self.assertNotIn("who", record)
        self.assertNotIn("why", record)
        self.edit(MIG)
        self.fire("PostToolUse", "Edit", {"file_path": os.path.join(self.root, MIG)})
        used = [h for h in self.entry(rid)["history"] if "override used" in h][-1]
        self.assertIn("approved by Rana", used)

    def test_unblock_logs_the_approver(self):
        rid = self.blocked()
        approve(self, "unblock", rid)
        cli.run(["unblock", rid, "--why", "handled elsewhere"], self.root)
        e = self.entry(rid)
        self.assertIn("approved by Rana", e["history"][-1])
        self.assertIn("reason as worded by the agent: handled elsewhere", e["history"][-1])


class Case3RestoringIsNotBlocked(Corner):
    def test_restoring_the_committed_version_is_allowed_and_not_counted(self):
        rid = self.blocked()
        live = self.rule("Never edit generated files", block_paths=["apps/api/src/gen/**"])
        for line in ("git checkout -- %s", "git checkout HEAD -- %s", "git restore %s", "git restore --source=HEAD %s",
                     "git restore --source HEAD %s", "git restore --staged %s", "git checkout %s",
                     "git restore -s HEAD --worktree --staged %s"):
            for rel in (MIG, GEN):
                answer = self.bash(line % rel)
                self.assertFalse(self.denied(answer), line % rel)
                self.assertEqual(self.context(answer), "", line % rel)
        self.assertEqual(self.entry(live)["strikes"], [])
        code, text = self.once("strike", live)          # no sighting either: one strike, still live
        self.assertIn("strike 1", text)
        self.assertEqual(self.entry(rid)["state"], "blocking")

    def test_an_old_version_over_the_file_stays_denied(self):
        self.blocked()
        for line in ("git checkout HEAD~1 -- %s", "git checkout main~2 %s", "git restore --source=HEAD~1 %s",
                     "git restore --source HEAD~3 %s", "git restore -s abc1234 %s", "git checkout origin/main -- %s",
                     "git restore --source=HEAD^ --staged --worktree %s"):
            self.assertTrue(self.denied(self.bash(line % MIG)), line % MIG)


class Case4AnArrowInPlainText(Corner):
    def setUp(self):
        super().setUp()
        self.rule("Never write in api/generated by hand", state="blocking", block_paths=["api/generated/**"])

    def test_look_alikes_are_allowed(self):
        for line in ("echo done -> api/generated ok", 'echo "a -> b"', "echo a => api/generated",
                     "git log --format=%h->%s", "echo 2>&1", "echo 'x > api/generated/f.ts'",
                     "echo see api/generated/f.ts"):
            answer = self.bash(line)
            self.assertFalse(self.denied(answer), line)
            self.assertEqual(self.context(answer), "", line)

    def test_real_redirects_stay_denied(self):
        for line in ("echo x >api/generated/f.ts", "echo x >> api/generated/f.ts", "echo x 2> api/generated/log",
                     "echo x -> api/generated/f.ts"):       # bash reads `->` as the word `-` and a redirect
            self.assertTrue(self.denied(self.bash(line)), line)


class Case5RowFourTheFullSequence(Corner):
    def turn(self, sid, rel, full=True):
        """One session's turn: the person's message, an Edit, its result, the end of the turn."""
        path = os.path.join(self.root, rel)
        base = {"session_id": sid, "cwd": self.root, "permission_mode": "default"}
        if full:
            hooks.dispatch("UserPromptSubmit", dict(base, prompt="add the currency field to the Invoice type"))
        answer = hooks.dispatch("PreToolUse", dict(base, tool_name="Edit", tool_input={"file_path": path}))
        if full and not self.denied(answer):
            hooks.dispatch("PostToolUse", dict(base, tool_name="Edit", tool_input={"file_path": path}, tool_response={}))
        if full:
            hooks.dispatch("Stop", dict(base, stop_hook_active=False, last_assistant_message="Done."))
        return answer

    def check(self, full):
        rid = self.rule("Never edit files in apps/api/src/gen by hand", "they are generated",
                        block_paths=["apps/api/src/gen/**"], allowed="change the spec and run `pnpm codegen`")
        self.assertFalse(self.denied(self.turn("session-1", GEN, full)))
        e = self.entry(rid)
        self.assertEqual((e["state"], len(e["strikes"])), ("live", 1))
        self.assertFalse(self.denied(self.turn("session-2", GEN, full)))     # the second action itself still runs
        e = self.entry(rid)
        self.assertEqual((e["state"], len(e["strikes"])), ("blocking", 2))
        self.assertTrue(self.denied(self.turn("session-2", GEN, full)))
        self.assertTrue(self.denied(self.turn("session-3", GEN, full)))

    def test_with_only_pre_tool_use(self):
        self.check(full=False)

    def test_with_the_full_sequence(self):
        self.check(full=True)

    def test_a_rule_with_scope_paths_and_no_block_pattern_is_not_seen(self):
        # What the owner most likely ran: `once add ... --paths` sets where the rule applies, not what it forbids.
        code, text = cli.run(["add", "Never edit files in apps/api/src/gen by hand", "--why", "generated",
                              "--paths", "apps/api/src/gen/**"], self.root)
        self.assertEqual(code, 0, text)
        rid = store.load_all(self.root)[0][0]["id"]
        for sid in ("session-1", "session-2", "session-3"):
            self.assertFalse(self.denied(self.turn(sid, GEN)))
        e = self.entry(rid)
        self.assertEqual((e["state"], e["strikes"], e["block_paths"]), ("live", [], []))
        # the way in: the person says it was broken, and the pattern is given then
        code, text = self.once("strike", rid, "--paths", "apps/api/src/gen/**")
        self.assertEqual(code, 0, text)


class CaseL6AScopedRuleGetsItsOwnPathsOffered(Corner):
    def test_strike_with_no_pattern_offers_the_rules_own_paths(self):
        cli.run(["add", "Pricing pages are frozen until the launch", "--why", "legal review",
                 "--paths", "apps/web/src/pages/pricing/**"], self.root)
        rid = store.load_all(self.root)[0][0]["id"]
        code, text = self.once("strike", rid, "--why", "edited again")
        self.assertEqual(code, 1, text)
        offered = "once strike %s --why 'edited again' --paths 'apps/web/src/pages/pricing/**'" % rid
        self.assertIn(offered, text)
        e = self.entry(rid)
        self.assertEqual((e["strikes"], e["block_paths"]), ([], []))      # a refusal changes nothing
        code, text = cli.run_line(offered, self.root)                      # one retry sets the pattern
        self.assertEqual(code, 0, text)
        self.assertEqual(self.entry(rid)["block_paths"], ["apps/web/src/pages/pricing/**"])

    def test_a_scoped_rule_is_never_struck_by_the_hook_alone(self):
        # "use the Money type in packages/billing" is scoped and must never block writes there
        cli.run(["add", "Use the Money type for amounts", "--why", "rounding", "--paths", "apps/api/src/gen/**"], self.root)
        rid = store.load_all(self.root)[0][0]["id"]
        for sid in ("a", "b", "c"):
            answer = self.bash("sed -i s/a/b/ %s" % GEN, sid=sid)
            self.assertFalse(self.denied(answer))
        self.assertEqual(self.entry(rid)["strikes"], [])


class CaseDenyTextGivesThePhrase(Corner):
    def test_the_deny_text_gives_the_exact_phrase_and_stays_short(self):
        rid = self.blocked()
        text = self.reason(self.edit(MIG))
        self.assertIn("To allow it one time, the person types: approve override %s" % rid, text)
        for part in ("Applied migration files in db/migrations are immutable", "Rana", "they ran in prod",
                     "add a new migration file"):
            self.assertIn(part, text)
        self.assertLess(len(text), 420 + len(rid))

    def test_the_store_guard_gives_the_phrase_for_the_entry(self):
        rid = self.blocked()
        text = self.reason(self.bash("rm .once/entries/%s.md" % rid))
        self.assertIn("the person types: approve override %s" % rid, text)
        text = self.reason(self.bash("rm -rf .once"))
        self.assertIn("the person types: approve override <id>", text)


class CaseAOnceCallIsData(Corner):
    QUOTED = ('once add "never run `git push --force` on main" --why x',
              'once add "do not `sed -i s/a/b/ db/migrations/0007_users.sql` by hand" --why "$(rm db/migrations/0007_users.sql)"')

    def test_a_rule_that_quotes_a_forbidden_command_is_recorded_not_judged(self):
        self.blocked()
        self.rule("Never force-push", state="blocking", block_cmds=["git push --force"])
        live = self.rule("No force", block_cmds=["git push --force"], block_paths=["db/migrations/**"])
        for line in self.QUOTED:
            self.assertTrue(hooks.allowed_once(line, self.root)[0], line)
            answer = self.bash(line)
            self.assertFalse(self.denied(answer), line)
            self.assertNotIn("breaks a rule", self.context(answer), line)
        self.assertEqual(self.entry(live)["strikes"], [])
        self.assertFalse(state.session(self.root, "s1").get("gate_recent"))     # not remembered as a sighting
        self.assertEqual(state.project(self.root).get("gate_sid"), "s1")       # the command still finds its session

    def test_the_same_text_outside_a_once_call_really_runs_and_is_denied(self):
        self.blocked()
        self.rule("Never force-push", state="blocking", block_cmds=["git push --force"])
        for line in ('echo "`git push --force`"', 'echo "$(git push --force)"',
                     'once list; echo "`git push --force`"', 'once add "x" --why y && rm %s' % MIG,
                     'echo "$(sed -i s/a/b/ %s)"' % MIG):
            self.assertTrue(self.denied(self.bash(line)), line)


class Case6KnownLimits(Corner):
    """Known limits, documented in the README. Each asserts today's behaviour, so a fix is a deliberate change."""

    def setUp(self):
        super().setUp()
        self.blocked()

    def test_python_c_is_not_followed(self):
        # known limit, documented in the README
        self.assertFalse(self.denied(self.bash("python3 -c \"open('%s','w').write('x')\"" % MIG)))

    def test_git_stash_pop_is_not_followed(self):
        # known limit, documented in the README
        self.assertFalse(self.denied(self.bash("git stash pop")))

    def test_a_formatter_run_through_npx_is_not_followed(self):
        # known limit, documented in the README
        self.assertFalse(self.denied(self.bash("npx prettier --write db/migrations")))


if __name__ == "__main__":
    unittest.main()
