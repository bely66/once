import json
import os
import subprocess
import sys
import types
import unittest

from helpers import ProjectCase, fake
import cli
import gate
import hooks
import state
import store

try:
    import approval
    STUB = None
except ImportError:   # the core module is not there yet: a stand-in with the same contract
    STUB = set()
    approval = types.ModuleType("approval")

    def _require(root, action, entry):
        key = (os.path.realpath(root), action, entry["id"])
        if key not in STUB:
            raise store.Refused("the person must type: approve %s %s" % (action, entry["id"]))
        STUB.discard(key)
        return "Rana"

    approval.require = _require
    sys.modules["approval"] = approval

def approve(case, action, entry_id, sid="s1"):
    """The person types the approval phrase."""
    hooks.dispatch("UserPromptSubmit", {"session_id": sid, "cwd": case.root, "permission_mode": "default",
                                        "prompt": "approve %s %s" % (action, entry_id)})
    if STUB is not None:
        STUB.add((os.path.realpath(case.root), action, entry_id))


GEN = "apps/api/src/gen/types.ts"
MIG = "db/migrations/0007_users.sql"
FORCE = ["git push --force", "git push -f", "git push origin +main"]


class GateCase(ProjectCase):
    TRACKED = {
        GEN: "export type Invoice = {}\n",
        "apps/api/src/generic/x.ts": "x\n",
        "apps/api/src/routes/invoices.ts": "x\n",
        "packages/ui/src/gen/icons.ts": "x\n",
        MIG: "create table users();\n",
        "db/migrations/0008_more.sql": "x\n",
        "docs/notes.md": "never run git push --force\n",
        "dist/out.js": "x\n",
    }

    def fire(self, event, tool, tool_input, sid="s1", **extra):
        data = {"session_id": sid, "cwd": self.root, "tool_name": tool, "tool_input": tool_input,
                "permission_mode": "default"}
        data.update(extra)
        return hooks.dispatch(event, data)

    def pre(self, tool, tool_input, **kw):
        return self.fire("PreToolUse", tool, tool_input, **kw)

    def bash(self, command, **kw):
        return self.pre("Bash", {"command": command}, **kw)

    def edit(self, rel, tool="Edit", **kw):
        return self.pre(tool, {"file_path": os.path.join(self.root, rel)}, **kw)

    def denied(self, answer):
        return answer.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"

    def reason(self, answer):
        return answer.get("hookSpecificOutput", {}).get("permissionDecisionReason", "")

    def context(self, answer):
        return answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    def once(self, *args):
        """Run a once command the way a session does: the hook sees the call, then the command runs."""
        self.bash("once " + " ".join(args[:1]))
        return cli.run(list(args), self.root)

    def rule(self, what, why="not stated", **fields):
        code, text = cli.run(["add", what, "--why", why, "--keep-both"], self.root)
        self.assertEqual(code, 0, text)
        entry = store.find(self.root, text.split(" ")[1].rstrip(":"))
        if fields:
            entry.update(fields)
            store.save(self.root, entry)
        return entry["id"]

    def entry(self, entry_id):
        return store.find(self.root, entry_id)

    def force_rule(self, **fields):
        fields.setdefault("block_cmds", list(FORCE))
        fields.setdefault("allowed", "git push --force-with-lease on your own branch")
        return self.rule("Never force-push", "It destroyed Dana's work in October", **fields)


class Table(GateCase):
    def test_row1_first_break_is_let_through_and_counted(self):
        rid = self.force_rule()
        answer = self.bash("git push --force")
        self.assertFalse(self.denied(answer))
        text = self.context(answer)
        for part in ("Never force-push", "Rana", "Dana", "force-with-lease", "counted"):
            self.assertIn(part, text)
        e = self.entry(rid)
        self.assertEqual(e["state"], "live")
        self.assertEqual(len(e["strikes"]), 1)
        self.assertIn("hook saw: Bash git push --force", e["strikes"][0])
        self.assertTrue(state.turn(state.session(self.root, "s1")).get("strike"))

    def test_row4_hook_only_blocks_after_the_second_session(self):
        rid = self.force_rule()
        self.bash("git push --force")
        self.assertFalse(self.denied(self.bash("git push -f")))          # same session: not counted again
        self.assertEqual(len(self.entry(rid)["strikes"]), 1)
        answer = self.bash("git push -f", sid="s2")                       # second session: second strike
        self.assertFalse(self.denied(answer))                            # the action that triggers it still runs
        self.assertIn("now a block", self.context(answer))
        e = self.entry(rid)
        self.assertEqual(e["state"], "blocking")
        self.assertTrue(any("blocking from now" in h for h in e["history"]))
        self.assertTrue(self.denied(self.bash("git push -f", sid="s2")))
        self.assertTrue(self.denied(self.bash("git push --force", sid="s3")))

    def test_row2_hook_saw_then_the_person_confirms(self):
        rid = self.force_rule()
        self.bash("git push --force")
        code, text = self.once("strike", rid, "--why", "you force-pushed again")
        self.assertEqual(code, 0, text)
        self.assertIn("now a block", text)
        e = self.entry(rid)
        self.assertEqual(e["state"], "blocking")
        self.assertTrue(any("person confirmed" in s for s in e["strikes"]))
        self.assertTrue(self.denied(self.bash("git push --force")))

    def test_row3_break_before_the_rule_was_written(self):
        self.edit(GEN)
        code, text = self.once("strike", "--new", "Never edit files in apps/api/src/gen by hand", "--why",
                               "They are generated", "--paths", "apps/api/src/gen/**", "--allowed",
                               "change apps/api/openapi.yaml and run `pnpm codegen`")
        self.assertEqual(code, 0, text)
        self.assertIn("now a block", text)
        entries, _ = store.load_all(self.root)
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual((e["state"], e["block_paths"], e["why"]), ("blocking", ["apps/api/src/gen/**"], "They are generated"))
        self.assertEqual(len(e["strikes"]), 2)
        answer = self.edit(GEN)
        self.assertTrue(self.denied(answer))
        for part in ("Never edit files in apps/api/src/gen", "Rana", "2026-12-08", "They are generated", "pnpm codegen",
                     "once override %s" % e["id"]):
            self.assertIn(part, self.reason(answer))

    def test_row5_person_says_so_but_the_hook_saw_nothing(self):
        rid = self.rule("Never force-push")
        code, text = self.once("strike", rid, "--cmds", *FORCE)
        self.assertEqual(code, 0, text)
        self.assertIn("strike 1", text)
        self.assertEqual(self.entry(rid)["state"], "live")
        code, text = self.once("strike", rid)
        self.assertIn("now a block", text)
        self.assertEqual(self.entry(rid)["state"], "blocking")

    def test_row5_then_the_hook_sees_the_second_break(self):
        rid = self.rule("Never force-push")
        self.once("strike", rid, "--cmds", *FORCE)
        self.assertFalse(self.denied(self.bash("git push -f")))
        self.assertEqual(self.entry(rid)["state"], "blocking")
        self.assertTrue(self.denied(self.bash("git push -f")))

    def test_row6_the_person_asks_for_a_block(self):
        rid = self.rule("Never force-push")
        code, text = self.once("block", rid, "--cmds", *FORCE)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.entry(rid)["state"], "blocking")
        self.assertTrue(self.denied(self.bash("git push -f")))

    def test_an_action_before_the_pattern_existed_counts(self):
        rid = self.rule("Never edit files in apps/api/src/gen by hand")
        self.edit(GEN)                                   # no pattern yet: nothing to see
        self.assertEqual(self.entry(rid)["strikes"], [])
        code, text = self.once("strike", rid, "--paths", "apps/api/src/gen/**")
        self.assertIn("now a block", text)
        e = self.entry(rid)
        self.assertEqual(len(e["strikes"]), 2)
        self.assertTrue(any("hook saw earlier" in s for s in e["strikes"]))

    def test_a_command_before_the_pattern_existed_counts(self):
        rid = self.rule("Never force-push")
        self.bash("cd . && git push -f origin main")
        code, text = self.once("strike", rid, "--cmds", *FORCE)
        self.assertIn("now a block", text)

    def test_an_unrelated_earlier_action_does_not_count(self):
        rid = self.rule("Never force-push")
        self.bash("git push origin main")
        self.bash("git push --force-with-lease")
        self.edit("apps/api/src/generic/x.ts")
        code, text = self.once("strike", rid, "--cmds", *FORCE, "--paths", "apps/api/src/gen/**")
        self.assertIn("strike 1", text)
        self.assertEqual(self.entry(rid)["state"], "live")

    def test_state_holds_no_command_text(self):
        self.force_rule()
        self.bash("git push --force origin %s" % fake("sk-", "abcdefghijklmnopqrstuvwx"))
        kept = self.kept_text()
        self.assertNotIn("abcdefghijklmnopqrstuvwx", kept)
        with open(state.session(self.root, "s1").path) as f:
            self.assertNotIn("origin", f.read())


class Commands(GateCase):
    def blocked(self, **fields):
        fields["state"] = "blocking"
        return self.force_rule(**fields)

    def test_every_spelling_is_denied(self):
        self.blocked()
        for line in ("git push --force", "git push -f", "git push origin +main", "git -C . push --force",
                     "cd . && git push -f", "FOO=1 git push --force", "sh -c 'git push -f'",
                     'bash -c "git push --force"', "git status && git push -f origin main", "sudo git push -f",
                     "echo $(git push -f)", "git push -uf origin x", "true; (git push --force)"):
            self.assertTrue(self.denied(self.bash(line)), line)

    def test_look_alikes_stay_allowed(self):
        self.blocked()
        self.rule("Applied migrations are immutable", state="blocking", block_paths=["db/migrations/**"])
        for line in ("git push", "git status", "grep -rn 'git push --force' docs/", "echo 'never run git push --force'",
                     "cat %s" % MIG, "rm -rf dist", "git push --force-with-lease origin my-feature", "git diff %s" % MIG,
                     "git log -- %s" % MIG, "less %s" % MIG, "grep -n users %s" % MIG, "git commit -m 'git push --force'",
                     "cat > db/migrations/0012_notes.sql <<EOF\nselect 1;\nEOF", "git add db/migrations", "ls db/migrations",
                     "echo done > /dev/null", "cat %s > /tmp/copy.sql" % MIG, "cp %s /tmp/" % MIG):
            answer = self.bash(line)
            self.assertFalse(self.denied(answer), line)
            self.assertEqual(self.context(answer), "", line)
        self.assertFalse(self.denied(self.edit("db/migrations/0012_notes.sql", tool="Write")))   # a new file
        self.assertFalse(self.denied(self.pre("Read", {"file_path": os.path.join(self.root, MIG)})))

    def test_allow_cmds_and_the_allowed_way(self):
        self.rule("Deploy only with the script", state="blocking", block_cmds=["kubectl apply", "pnpm *"],
                  allow_cmds=["kubectl apply --dry-run"], allowed="run `pnpm deploy` after the tests")
        self.assertTrue(self.denied(self.bash("kubectl apply -f x.yml")))
        self.assertFalse(self.denied(self.bash("kubectl apply --dry-run -f x.yml")))
        self.assertTrue(self.denied(self.bash("pnpm install")))
        self.assertFalse(self.denied(self.bash("pnpm deploy")))

    def test_block_cmds_keep_the_scope_of_the_rule(self):
        self.rule("In apps/api use pnpm, never npm", state="blocking", block_cmds=["npm install"], paths=["apps/api/**"])
        self.assertFalse(self.denied(self.bash("npm install")))
        self.assertFalse(self.denied(self.bash("cd packages/ui && npm install")))
        self.assertTrue(self.denied(self.bash("cd apps/api && npm install")))
        self.assertTrue(self.denied(self.bash("npm install --prefix apps/api")))
        self.assertTrue(self.denied(self.bash("npm install", cwd=os.path.join(self.root, "apps/api/src"))))

    def test_deny_holds_in_every_mode_and_in_a_subagent(self):
        self.blocked()
        for mode in ("default", "acceptEdits", "bypassPermissions", "plan"):
            self.assertTrue(self.denied(self.bash("git push -f", permission_mode=mode)), mode)
        self.assertTrue(self.denied(self.bash("git push -f", agent_id="a1", agent_type="general-purpose")))
        self.assertTrue(self.denied(gate.on_pre_tool(hooks.Ctx("PreToolUse", {
            "cwd": self.root, "tool_name": "Bash", "tool_input": {"command": "git push -f"}})) and
            {"hookSpecificOutput": {"permissionDecision": "deny"}}))

    def test_the_block_ends_with_the_entry(self):
        rid = self.blocked(until="tag:v2.4*")
        answer = self.bash("git push -f")
        self.assertIn("tag:v2.4*", self.reason(answer))
        store.end(self.root, self.entry(rid), "tag v2.4.0 is there")
        answer = self.bash("git push -f")
        self.assertFalse(self.denied(answer))
        self.assertEqual(self.context(answer), "")


class Paths(GateCase):
    def setUp(self):
        super().setUp()
        self.rid = self.rule("Applied migration files in db/migrations are immutable", "they ran in prod",
                             state="blocking", block_paths=["db/migrations/**"], allowed="add a new migration file")

    def test_every_write_route_is_denied(self):
        for tool in ("Edit", "Write", "MultiEdit"):
            self.assertTrue(self.denied(self.edit(MIG, tool=tool)), tool)
        self.assertTrue(self.denied(self.pre("Edit", {"file_path": MIG})))
        self.assertTrue(self.denied(self.pre("NotebookEdit", {"notebook_path": os.path.join(self.root, MIG)})))
        for line in ("sed -i 's/a/b/' %s" % MIG, "sed -i '' -e 's/a/b/' %s" % MIG, "echo '-- x' >> %s" % MIG,
                     "mv %s db/migrations/0007_renamed.sql" % MIG, "rm %s" % MIG, "git checkout HEAD~1 -- %s" % MIG,
                     "git checkout HEAD~1 %s" % MIG, "git restore --source=HEAD~1 %s" % MIG, "git mv %s x.sql" % MIG, "git rm %s" % MIG,
                     "echo x | tee %s" % MIG, "truncate -s 0 %s" % MIG, "perl -pi -e 's/a/b/' %s" % MIG,
                     "dd if=/dev/null of=%s" % MIG, "cp docs/notes.md %s" % MIG, "> %s" % MIG,
                     "cd db/migrations && rm 0007_users.sql", "cd db && sed -i s/a/b/ migrations/0007_users.sql",
                     "rm -rf db", "rm db/migrations/*.sql", "mv docs/notes.md db/migrations/0008_more.sql",
                     "git -C db checkout HEAD~1 -- migrations/0007_users.sql", "bash -c 'echo x > %s'" % MIG,
                     "rm %s" % os.path.join(self.root, MIG), "find db/migrations -name '*.sql' -delete"):
            self.assertTrue(self.denied(self.bash(line)), line)

    def test_similar_folder_names_are_other_folders(self):
        self.rule("Never edit generated files", state="blocking", block_paths=["apps/api/src/gen/**"])
        self.assertTrue(self.denied(self.edit(GEN)))
        for rel in ("apps/api/src/generic/x.ts", "apps/api/src/routes/invoices.ts", "packages/ui/src/gen/icons.ts"):
            self.assertFalse(self.denied(self.edit(rel)), rel)
            self.assertFalse(self.denied(self.bash("echo x >> %s" % rel)), rel)

    def test_a_path_outside_the_project_never_matches(self):
        outside = os.path.join(self.base, "elsewhere", "db", "migrations", "0007_users.sql")
        os.makedirs(os.path.dirname(outside))
        open(outside, "w").close()
        self.assertFalse(self.denied(self.edit(outside)))
        self.assertFalse(self.denied(self.pre("Write", {"file_path": "/etc/hosts"})))
        self.assertFalse(self.denied(self.bash("rm %s" % outside)))
        self.assertFalse(self.denied(self.bash("cd %s && rm db/migrations/0007_users.sql" % os.path.join(self.base, "elsewhere"))))
        self.assertFalse(self.denied(self.bash("rm ../../db/migrations/0007_users.sql")))

    def test_override_lifts_once(self):
        code, text = cli.run(["override", self.rid, "--why", "this one time, it has not reached prod"], self.root)
        self.assertEqual(code, 1)
        approve(self, "override", self.rid)
        code, text = cli.run(["override", self.rid, "--why", "this one time, it has not reached prod"], self.root)
        self.assertEqual(code, 0, text)
        self.assertFalse(self.denied(self.edit("apps/api/src/routes/invoices.ts")))
        self.fire("PostToolUse", "Edit", {"file_path": os.path.join(self.root, "apps/api/src/routes/invoices.ts")})
        answer = self.edit(MIG)
        self.assertFalse(self.denied(answer))
        self.assertIn("override", self.context(answer))
        self.assertFalse(self.denied(self.edit(MIG)))            # the first try failed: no PostToolUse came
        self.fire("PostToolUse", "Edit", {"file_path": os.path.join(self.root, MIG)})
        self.assertTrue(self.denied(self.edit(MIG)))
        self.assertTrue(self.denied(self.bash("rm %s" % MIG, sid="s2")))
        e = self.entry(self.rid)
        self.assertEqual(e["state"], "blocking")
        history = "\n".join(e["history"])
        for part in ("override for one action, approved by Rana", "it has not reached prod", "2026-12-08", "override used"):
            self.assertIn(part, history)

    def test_override_file_is_ignored_by_git(self):
        approve(self, "override", self.rid)
        cli.run(["override", self.rid, "--why", "once"], self.root)
        self.assertTrue(os.path.exists(os.path.join(self.root, ".once/local/overrides.json")))
        self.git("add", "-A")
        listed = subprocess.run(["git", "-C", self.root, "ls-files", ".once"], stdout=subprocess.PIPE).stdout.decode()
        self.assertNotIn("local", listed)

    def test_override_needs_a_block(self):
        rid = self.rule("Use tabs")
        code, text = cli.run(["override", rid, "--why", "x"], self.root)
        self.assertEqual(code, 1)

    def test_unblock(self):
        code, text = cli.run(["unblock", self.rid], self.root)
        self.assertEqual(code, 1)
        approve(self, "unblock", self.rid)
        code, text = cli.run(["unblock", self.rid, "--why", "the migration tool handles it now"], self.root)
        self.assertEqual(code, 0, text)
        e = self.entry(self.rid)
        self.assertEqual(e["state"], "live")
        self.assertTrue(store.is_active(e))
        answer = self.edit(MIG)                 # the count starts again: one break is a reminder
        self.assertFalse(self.denied(answer))
        self.assertEqual(self.entry(self.rid)["state"], "live")
        self.edit(MIG, sid="s2")
        self.assertEqual(self.entry(self.rid)["state"], "blocking")

    def test_the_agent_cannot_change_the_store_by_hand(self):
        entry_file = ".once/entries/%s.md" % self.rid
        for tool in ("Edit", "Write", "MultiEdit"):
            self.assertTrue(self.denied(self.edit(entry_file, tool=tool)), tool)
        self.assertTrue(self.denied(self.edit(".once/local/overrides.json", tool="Write")))
        for line in ("echo x > %s" % entry_file, "rm %s" % entry_file, "rm -rf .once", "sed -i s/blocking/live/ %s" % entry_file,
                     "mv %s /tmp/x.md" % entry_file, "git checkout HEAD -- %s" % entry_file, "git rm -r .once",
                     "echo '{}' > .once/local/overrides.json", "cd .once && rm -rf entries"):
            answer = self.bash(line)
            self.assertTrue(self.denied(answer), line)
            self.assertIn("approve override", self.reason(answer))
        for line in ("cat %s" % entry_file, "ls .once/entries", "git add .once", "once list", "git diff .once"):
            self.assertFalse(self.denied(self.bash(line)), line)


class Refusals(GateCase):
    def test_no_pattern_is_refused_with_the_command(self):
        rid = self.rule("Never force-push")
        code, text = cli.run(["strike", rid, "--why", "again"], self.root)
        self.assertEqual(code, 1)
        self.assertIn("once strike %s --why again --paths" % rid, text)
        self.assertIn("every other spelling", text)
        self.assertEqual(self.entry(rid)["strikes"], [])
        code, text = cli.run(["block", rid], self.root)
        self.assertEqual(code, 1)
        code, text = cli.run(["strike", "--new", "Never force-push", "--why", "x"], self.root)
        self.assertEqual(code, 1)
        self.assertEqual(len(store.load_all(self.root)[0]), 1)
        code, text = cli.run(["strike"], self.root)
        self.assertEqual(code, 1)
        self.assertIn("once list", text)

    def test_a_whole_tool_is_refused_with_a_question(self):
        rid = self.rule("Never force-push")
        for pat in ("*", "bash", "git", "git *"):
            code, text = cli.run(["strike", rid, "--cmds", pat], self.root)
            self.assertEqual(code, 1, pat)
            self.assertIn("Ask the person", text)
        code, text = cli.run(["strike", rid, "--cmds", "terraform", "--whole-program"], self.root)
        self.assertEqual(code, 0, text)
        for glob in ("*", "**", ".", "**/*", self.root):
            code, text = cli.run(["block", rid, "--paths", glob], self.root)
            self.assertEqual(code, 1, glob)
        code, text = cli.run(["block", rid, "--paths", "/etc/**"], self.root)
        self.assertEqual(code, 1)
        self.assertIn("outside", text)
        code, text = cli.run(["block", rid, "--cmds", "once add"], self.root)
        self.assertEqual(code, 1)

    def test_one_file_for_a_rule_about_a_folder_is_refused(self):
        rid = self.rule("Never edit files in apps/api/src/gen by hand")
        code, text = cli.run(["strike", rid, "--paths", GEN], self.root)
        self.assertEqual(code, 1)
        self.assertIn("once strike %s --paths 'apps/api/src/gen/**'" % rid, text)
        self.assertIn("--one-file", text)
        code, text = cli.run(["strike", rid, "--paths", GEN, "--one-file"], self.root)
        self.assertEqual(code, 0, text)
        rid2 = self.rule("Never touch 0007_users.sql again")
        code, text = cli.run(["strike", rid2, "--paths", os.path.join(self.root, MIG)], self.root)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.entry(rid2)["block_paths"], [MIG])

    def test_strike_on_an_ended_or_unknown_rule(self):
        rid = self.rule("Never force-push")
        cli.run(["end", rid], self.root)
        self.assertEqual(cli.run(["strike", rid, "--cmds", "git push -f"], self.root)[0], 1)
        self.assertEqual(cli.run(["strike", "nope", "--cmds", "git push -f"], self.root)[0], 1)
        self.assertEqual(cli.run(["unblock", "nope", "--why", "x"], self.root)[0], 1)
        self.assertEqual(cli.run(["strike", "--bogus"], self.root)[0], 1)

    def test_strike_new_on_a_rule_already_kept(self):
        rid = self.rule("Never force-push")
        code, text = self.once("strike", "--new", "Never force-push", "--why", "x", "--cmds", *FORCE)
        self.assertEqual(code, 0, text)
        self.assertEqual(len(store.load_all(self.root)[0]), 1)
        self.assertEqual(len(self.entry(rid)["strikes"]), 1)

    def test_a_secret_in_a_pattern_is_not_kept(self):
        rid = self.rule("Never call the billing API by hand")
        secret = fake("sk_live_", "abcdefghijklmnop1234")
        cli.run(["block", rid, "--cmds", "curl -H %s api.example.test" % secret, "--why", "key %s" % secret], self.root)
        approve(self, "override", rid)
        cli.run(["override", rid, "--why", "use %s once" % secret], self.root)
        self.assertIn(rid, gate._read_overrides(self.root))
        self.assertNotIn(secret, self.kept_text())


class BadInput(GateCase):
    def test_nothing_raises_and_nothing_is_denied(self):
        self.force_rule(state="blocking")
        for data in ({}, {"tool_name": "Bash"}, {"tool_name": "Bash", "tool_input": None},
                     {"tool_name": "Bash", "tool_input": {"command": 7}}, {"tool_name": "Bash", "tool_input": {"command": "'"}},
                     {"tool_name": "Edit", "tool_input": {}}, {"tool_name": "Edit", "tool_input": {"file_path": ["x"]}},
                     {"tool_name": "Write", "tool_input": {"file_path": "\x00"}}, {"tool_name": "Glob", "tool_input": {"pattern": "*"}},
                     {"tool_name": "Bash", "tool_input": {"command": "$(((("}}, "junk", None):
            for event in ("PreToolUse", "PostToolUse"):
                answer = hooks.dispatch(event, data)
                self.assertFalse(self.denied(answer), data)
        ctx = hooks.Ctx("PreToolUse", {"cwd": self.root})
        self.assertIsNone(gate.on_pre_tool(ctx))
        self.assertIsNone(gate.on_post_tool(ctx))

    def test_a_broken_store_file_does_not_stop_work(self):
        self.write(".once/entries/bad.md", "not an entry")
        self.assertFalse(self.denied(self.bash("git push -f")))
        with open(os.path.join(self.root, ".once/local-overrides"), "w") as f:
            f.write("x")
        os.makedirs(os.path.join(self.root, ".once/local"), exist_ok=True)
        self.write(".once/local/overrides.json", "{broken")
        rid = self.force_rule(state="blocking")
        self.assertTrue(self.denied(self.bash("git push -f")))
        self.assertEqual(json.loads("{}"), gate._read_overrides(self.root))
        self.assertTrue(rid)


if __name__ == "__main__":
    unittest.main()
