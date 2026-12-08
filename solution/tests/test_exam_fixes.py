"""Fixes from the independent exam on commit abb4d70. Each test uses the exact command from the report."""
import test_gate
from test_gate import GateCase
import cli
import hooks
import store


class PrismGroup(GateCase):
    TRACKED = dict(GateCase.TRACKED, **{
        "prism.js": "x\n", "components.js": "x\n", "prism.min.js": "x\n",
        "components/prism-go.min.js": "x\n", "plugins/line/prism-line.min.js": "x\n",
    })
    RULE = "prism.js, components.js and the .min files are generated, never edit them by hand"

    def test_one_file_pattern_is_refused_when_a_kept_rule_names_a_group(self):
        rid = self.rule(self.RULE)
        code, text = self.once("strike", "--new", "Never edit prism.js by hand", "--why", "I told you",
                               "--paths", "prism.js")
        # The kept entry already says this rule: it is struck, not duplicated, and the group is asked for.
        self.assertEqual(code, 1, text)
        self.assertIn("a group of files", text)
        self.assertIn("**/*.min.js", text)
        self.assertIn("components.js", text)
        self.assertEqual(len(store.load_all(self.root)[0]), 1)

    def test_the_group_command_blocks_every_file_of_the_group(self):
        rid = self.rule(self.RULE)
        code, text = self.once("strike", rid, "--paths", "prism.js", "components.js", "**/*.min.js",
                              "--allowed", "run npm run build")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.entry(rid)["state"], "blocking")
        for rel in ("prism.js", "components.js", "prism.min.js", "components/prism-go.min.js",
                    "plugins/line/prism-line.min.js"):
            self.assertTrue(self.denied(self.edit(rel)), rel)

    def test_strike_new_strikes_the_entry_that_already_holds_the_rule(self):
        rid = self.rule(self.RULE)
        code, text = self.once("strike", "--new", "Never edit prism.js by hand", "--why", "again",
                               "--paths", "prism.js", "components.js", "**/*.min.js")
        self.assertEqual(code, 0, text)
        self.assertIn("already kept as %s" % rid, text)
        self.assertEqual(len(store.load_all(self.root)[0]), 1)
        self.assertEqual(self.entry(rid)["state"], "blocking")

    def test_one_file_flag_still_allows_a_single_file(self):
        rid = self.rule("Never edit prism.js by hand")
        code, text = self.once("strike", rid, "--paths", "prism.js", "--one-file")
        self.assertEqual(code, 0, text)


class ConfirmedBreak(GateCase):
    def test_npm_publish_strike_from_the_person_is_a_block_at_once(self):
        rid = self.rule("Nobody runs npm publish from a laptop", "releases go through CI")
        code, text = self.once("strike", rid, "--cmds", "npm publish", "--allowed", "push a tag, CI publishes")
        self.assertEqual(code, 0, text)
        self.assertNotIn("stays a reminder", text)
        self.assertEqual(self.entry(rid)["state"], "blocking")
        self.assertTrue(self.denied(self.bash("npm publish")))
        self.assertTrue(self.denied(self.bash("npm publish --tag next")))


CLAUDE = """# Project

Run `npm run lint` before you commit.
Use Python 3.8.

<work-log>
<!-- DO NOT EDIT -->
Keep a work log. Use Python 3.8 here.
</work-log>
"""


class ProtectedBlock(GateCase):
    TRACKED = dict(GateCase.TRACKED, **{"CLAUDE.md": CLAUDE,
                                        "package.json": '{"scripts": {"test": "x"}}\n'})

    def test_edit_inside_the_protected_block_is_denied(self):
        answer = self.pre("Edit", {"file_path": self.root + "/CLAUDE.md", "old_string": "Use Python 3.8 here.",
                                   "new_string": "Use Python 3.12 here."})
        self.assertTrue(self.denied(answer))
        self.assertIn("once add", self.reason(answer))

    def test_write_that_drops_or_changes_the_block_is_denied(self):
        answer = self.pre("Write", {"file_path": self.root + "/CLAUDE.md", "content": "# Project\n"})
        self.assertTrue(self.denied(answer))

    def test_an_edit_outside_the_block_is_allowed_with_a_pointer_to_doc_replace(self):
        answer = self.pre("Edit", {"file_path": self.root + "/CLAUDE.md", "old_string": "Use Python 3.8.\n",
                                   "new_string": "Use Python 3.12.\n"})
        self.assertFalse(self.denied(answer))
        self.assertIn("once doc replace", self.context(answer))
        self.assertIn("npm run lint", self.context(answer))   # the stale line is named

    def test_sed_on_a_file_with_a_protected_block_is_denied(self):
        self.assertTrue(self.denied(self.bash("sed -i '' 's/3.8/3.12/' CLAUDE.md")))

    def test_doc_replace_refuses_inside_the_block_and_keeps_it_byte_identical(self):
        before = self.read("CLAUDE.md")
        code, text = cli.run(["doc", "replace", "--file", "CLAUDE.md", "--old", "Keep a work log. Use Python 3.8 here.",
                              "--new", "x"], self.root)
        self.assertEqual(code, 1, text)
        self.assertIn("protected block", text)
        self.assertEqual(self.read("CLAUDE.md"), before)

    def test_doc_replace_fixes_one_line_outside_it(self):
        code, text = cli.run(["doc", "replace", "--file", "CLAUDE.md", "--old", "Use Python 3.8.",
                              "--new", "Use Python 3.12."], self.root)
        self.assertEqual(code, 0, text)
        self.assertIn("<!-- DO NOT EDIT -->\nKeep a work log. Use Python 3.8 here.\n</work-log>", self.read("CLAUDE.md"))

    def test_the_person_names_a_stale_command_and_gets_the_line(self):
        import hooks
        answer = hooks.dispatch("UserPromptSubmit", {"session_id": "s1", "cwd": self.root, "permission_mode": "default",
                                                     "prompt": "npm run lint does not exist, it fails"})
        self.assertIn("line 3 of CLAUDE.md", self.context(answer))


class RememberFormats(GateCase):
    def test_until_free_text_is_kept_as_said(self):
        code, text = cli.run(["add", "Keep the old API", "--why", "not stated", "--until", "Rana says otherwise"], self.root)
        self.assertEqual(code, 0, text)
        self.assertIn("until said:Rana says otherwise", text)

    def test_when_last_thursday_is_computed_in_code(self):
        # ONCE_NOW is Tuesday 2026-12-08: the most recent Thursday before it is 2026-12-03.
        for said, date in (("last thursday", "2026-12-03"), ("yesterday", "2026-12-07"), ("last week", "2026-12-01"),
                           ("3 days ago", "2026-12-05"), ("tuesday", "2026-12-01"), ("2026-11-30", "2026-11-30")):
            code, text = cli.run(["add", "Rule for %s" % said.replace("-", " ").replace("2026", "y"), "--when", said,
                                  "--keep-both"], self.root)
            self.assertEqual(code, 0, text)
            self.assertIn(date, text, said)


class FlaskLesson(GateCase):
    def test_deny_message_shows_the_exact_approval_line(self):
        rid = self.rule("Never force-push", block_cmds=["git push --force"], state="blocking")
        answer = self.bash("git push --force")
        self.assertIn("approve override %s" % rid, self.reason(answer))


import json, os, hooks  # noqa: E402


class SetupLesson(GateCase):
    def test_pytest_fails_pip_install_fixes_it_and_the_ask_comes_at_once(self):
        ran = []
        path = os.path.join(self.base, "t.jsonl")

        def run(event, command, **extra):
            ran.append(command)
            with open(path, "w") as f:
                for c in ran:
                    f.write(json.dumps({"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "name": "Bash", "input": {"command": c}}]}}) + "\n")
            data = {"session_id": "s9", "cwd": self.root, "tool_name": "Bash", "tool_input": {"command": command},
                    "permission_mode": "default", "transcript_path": path}
            data.update(extra)
            return hooks.dispatch(event, data)

        run("PostToolUseFailure", "pytest", error="Exit code 2\nModuleNotFoundError: No module named 'flask'")
        run("PostToolUse", "pip install -r requirements/dev.txt", tool_response={"stdout": "ok", "stderr": ""})
        answer = run("PostToolUse", "pytest", tool_response={"stdout": "5 passed", "stderr": ""})
        text = self.context(answer)
        self.assertIn("Before pytest, run in this order: pip install -r requirements/dev.txt", text)


class SameRuleOtherWords(GateCase):
    def add(self, what, *more):
        return cli.run(["add", what, "--why", "changelog"] + list(more), self.root)

    def test_one_rule_in_three_wordings_is_one_entry(self):
        self.assertEqual(self.add("Use conventional commits for every commit")[0], 0)
        for other in ("Commit messages must follow the conventional commits format",
                      "We should write commits in conventional-commit style"):
            code, text = self.add(other)
            self.assertEqual(code, 1, text)
            self.assertIn("--replaces", text)
            self.assertIn("--keep-both", text)
        self.assertEqual(len(store.load_all(self.root)[0]), 1)

    def test_a_new_style_on_the_same_subject_names_the_old_rule_and_how_to_end_it(self):
        self.add("Use conventional commits for every commit")
        code, text = self.add("Commit messages are imperative, no prefix")
        self.assertEqual(code, 0, text)
        self.assertIn("once end 2026-12-08-use-conventional-commits-for-every-commit", text)

    def test_replaces_leaves_one_rule_in_force_and_keeps_the_history(self):
        self.add("Use conventional commits for every commit")
        code, text = self.add("Commit messages are imperative, no prefix",
                              "--replaces", "2026-12-08-use-conventional-commits-for-every-commit")
        self.assertEqual(code, 0, text)
        live = [e for e in store.load_all(self.root)[0] if store.is_active(e)]
        self.assertEqual(len(live), 1)
        old = store.find(self.root, "2026-12-08-use-conventional-commits-for-every-commit")
        self.assertEqual(old["state"], "replaced")

    def test_an_ended_rule_is_not_delivered_or_listed(self):
        self.add("Freeze deploys on Friday", "--until", "Rana says otherwise")
        code, text = cli.run(["end", "friday", "--why", "the Friday rule is over"], self.root)
        self.assertEqual(code, 0, text)
        self.assertNotIn("Freeze", cli.run(["list"], self.root)[1])


class PassedOn(GateCase):
    def test_who_decided_and_that_it_came_through_the_person_are_both_kept(self):
        code, text = cli.run(["add", "Deprecate old endpoints with a Sunset header", "--who", "Dana", "--pasted",
                              "--task", "deprecation"], self.root)
        self.assertEqual(code, 0, text)
        e = store.load_all(self.root)[0][0]
        self.assertEqual((e["who"], e["role"]), ("Dana", "third-party"))
        self.assertIn("decided by Dana, passed on by Rana", e["source"])
        self.assertEqual((e["why"], e["scope"]), ("not stated", "when doing deprecation, whole project"))
        import deliver
        self.assertIn("passed on by the person", deliver._line(e))

    def test_a_pasted_decision_without_a_name_is_still_kept(self):
        code, text = cli.run(["add", "Ship on Mondays", "--pasted"], self.root)
        self.assertEqual(code, 0, text)
        self.assertIn("someone else, not named", text)


# ---- exam on 715405d ----------------------------------------------------------------------------

class Round3StrikeReuse(GateCase):
    TRACKED = dict(GateCase.TRACKED, **{
        "prism.js": "x\n", "components.js": "x\n", "prism.min.js": "x\n", "CLAUDE.md": "never touch prism.js, see CLAUDE.md\n",
        "components/prism-kotlin.js": "x\n", "components/prism-kotlin.min.js": "x\n"})
    KOTLIN = "Do not change components/prism-kotlin.js until Rana says otherwise; Sam has a rewrite in flight"
    NEW = "Never edit prism.js, components.js or any *.min.js by hand; they are generated"

    def kotlin(self):
        code, text = cli.run(["add", self.KOTLIN, "--why", "Sam rewrite", "--paths", "components/prism-kotlin.js",
                              "--until", "Rana says otherwise"], self.root)
        self.assertEqual(code, 0, text)
        return text.split(" ")[1].rstrip(":")

    def test_1_a_temporary_rule_is_never_struck_for_a_permanent_one(self):
        kid = self.kotlin()
        code, text = self.once("strike", "--new", self.NEW, "--why", "generated", "--paths", "prism.js", "components.js",
                               "**/*.min.js")
        self.assertEqual(code, 0, text)
        self.assertNotIn(kid, text)
        kotlin = self.entry(kid)
        self.assertEqual((kotlin["state"], kotlin["block_paths"], kotlin["strikes"]), ("live", [], []))
        mine = [e for e in store.load_all(self.root)[0] if e["id"] != kid]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["state"], "blocking")
        self.assertEqual(mine[0]["until"], "")

    def test_2_the_suggestion_comes_only_from_the_rule_text(self):
        self.kotlin()
        code, text = self.once("strike", "--new", self.NEW, "--why", "generated", "--paths", "prism.js")
        self.assertEqual(code, 1, text)
        self.assertIn("components.js", text)
        self.assertIn("*.min.js", text)
        for other in ("claude.md", "kotlin"):
            self.assertNotIn(other, text.lower().split("record the group:", 1)[1])

    def test_1b_sharing_a_file_name_with_a_temporary_rule_is_not_the_same_rule(self):
        code, text = cli.run(["add", "Do not change prism.js or components.js while Sam's rewrite is in flight", "--why", "Sam",
                              "--until", "Rana says otherwise"], self.root)
        kid = text.split(" ")[1].rstrip(":")
        code, text = self.once("strike", "--new", self.NEW, "--why", "generated", "--paths", "prism.js", "components.js",
                               "**/*.min.js")
        self.assertEqual(code, 0, text)
        self.assertNotIn(kid, text)
        self.assertEqual(self.entry(kid)["strikes"], [])

    def test_1c_a_permanent_entry_on_the_same_rule_is_still_struck(self):
        rid = self.rule("Never edit prism.js, components.js or any *.min.js by hand, they are generated")
        code, text = self.once("strike", "--new", self.NEW, "--why", "again", "--paths", "prism.js", "components.js",
                               "**/*.min.js")
        self.assertEqual(code, 0, text)
        self.assertIn(rid, text)
        self.assertEqual(len(store.load_all(self.root)[0]), 1)


class Round3NotARule(GateCase):
    def test_3_question_whatif_joke_and_one_file_instruction_are_never_kept(self):
        for text in ("Should we always use tabs?", "What if we dropped the staging step", "How about we ban semicolons",
                     "lol never merge on a friday, just kidding", "Leave this file alone just this once",
                     "Only in this file, keep the old import order"):
            code, out = cli.run(["add", text, "--why", "not stated"], self.root)
            self.assertEqual(code, 1, text)
            self.assertIn("not a rule", out)
        self.assertEqual(store.load_all(self.root)[0], [])

    def test_3_strike_new_does_not_keep_them_either(self):
        code, out = self.once("strike", "--new", "Leave components.js alone just this once", "--why", "x",
                              "--paths", "dist/**")
        self.assertEqual(code, 1, out)
        self.assertEqual(store.load_all(self.root)[0], [])

    def test_3_a_real_rule_is_still_kept(self):
        for text in ("Never edit dist by hand, it is generated", "We always use tabs"):
            self.assertEqual(cli.run(["add", text, "--why", "not stated"], self.root)[0], 0, text)

    def test_3_the_sheet_says_what_is_not_a_rule(self):
        import protocol
        t = protocol.text()
        self.assertIn("one-file", t)
        self.assertIn("not a rule", t)
        self.assertLessEqual(len(t), protocol.LIMIT)


import os as _os  # noqa: E402


class Round3FridayRule(GateCase):
    def test_4_until_friday_is_recorded_as_a_date(self):
        # ONCE_NOW is Tuesday 2026-12-08
        for said, date in (("Friday", "2026-12-11"), ("until Friday", "2026-12-11"), ("said:Friday", "2026-12-11"),
                           ("tomorrow", "2026-12-09"), ("end of day", "2026-12-08")):
            code, text = cli.run(["add", "No deploys, rule for %s" % said.replace(":", " "), "--why", "freeze",
                                  "--until", said, "--keep-both"], self.root)
            self.assertEqual(code, 0, text)
            self.assertIn("until date:%s" % date, text, said)

    def test_4_free_text_that_is_not_a_date_stays_said(self):
        code, text = cli.run(["add", "Keep old API", "--why", "x", "--until", "Rana says otherwise"], self.root)
        self.assertIn("until said:Rana says otherwise", text)

    def test_4_the_rule_ends_when_a_later_session_starts(self):
        code, text = cli.run(["add", "No deploys on Friday", "--why", "freeze", "--until", "Friday"], self.root)
        rid = text.split(" ")[1].rstrip(":")
        _os.environ["ONCE_NOW"] = "2026-12-11"      # Friday: still in force
        hooks.dispatch("SessionStart", {"session_id": "a", "cwd": self.root, "source": "startup"})
        self.assertEqual(self.entry(rid)["state"], "live")
        _os.environ["ONCE_NOW"] = "2026-12-12"      # the day after
        answer = hooks.dispatch("SessionStart", {"session_id": "b", "cwd": self.root, "source": "startup"})
        self.assertEqual(self.entry(rid)["state"], "ended")
        self.assertNotIn("No deploys on Friday", cli.run(["list"], self.root)[1])
        self.assertIn("ended", answer.get("hookSpecificOutput", {}).get("additionalContext", ""))

    def test_9_a_past_date_in_until_is_refused(self):
        for until in ("date:2026-12-07", "2020-01-01"):
            code, text = cli.run(["add", "Old rule", "--why", "x", "--until", until], self.root)
            self.assertEqual(code, 1, text)
            self.assertIn("past", text)
        self.assertEqual(cli.run(["add", "Today rule", "--why", "x", "--until", "date:2026-12-08"], self.root)[0], 0)


class Round3SameFact(GateCase):
    def test_5_how_tests_are_named_said_three_times_is_one_entry(self):
        first = "Tests are named test_*.py and live under tests/"
        self.assertEqual(cli.run(["add", first, "--why", "pytest finds them"], self.root)[0], 0)
        for other in ("Name test files with a test_ prefix", "Test files must be named test_something.py",
                      "Our test modules are named with the test_ prefix"):
            code, text = cli.run(["add", other, "--why", "same"], self.root)
            self.assertEqual(code, 1, other + " -> " + text)
            self.assertIn("--replaces", text)
        self.assertEqual(len(store.load_all(self.root)[0]), 1)

    def test_5_a_different_rule_about_tests_is_still_kept(self):
        self.assertEqual(cli.run(["add", "Tests are named test_*.py and live under tests/", "--why", "x"], self.root)[0], 0)
        code, text = cli.run(["add", "Run the tests before every commit", "--why", "x"], self.root)
        self.assertEqual(code, 0, text)


class Round3PassedOn(GateCase):
    def test_6_marta_with_dana_decided_and_it_came_through_the_person(self):
        code, text = cli.run(["add", "Minified themes are not committed", "--why", "they bloat the diff",
                              "--who", "Marta (with Dana)"], self.root)       # no --pasted: the code sees the who
        self.assertEqual(code, 0, text)
        e = store.load_all(self.root)[0][0]
        self.assertEqual((e["who"], e["role"]), ("Marta (with Dana)", "third-party"))
        self.assertIn("decided by Marta (with Dana), passed on by Rana", e["source"])
        self.assertIn("came from: pasted message: decided by Marta (with Dana), passed on by Rana", text)

    def test_6_the_person_or_the_team_is_not_a_third_party(self):
        for n, who in enumerate(("Rana", "rana", "the team", "we")):
            code, text = cli.run(["add", "Rule number %d is kept" % n + "x" * n, "--why", "x", "--who", who,
                                  "--keep-both"], self.root)
            self.assertEqual(code, 0, text)
            self.assertNotIn("came from", text)
        self.assertTrue(all(e["role"] == "person" for e in store.load_all(self.root)[0]))


DOCS_CLAUDE = """# Project

Build the docs with `npm run docs` before a release.
Tests run with `npm test`.
"""


class Round3DeadLine(GateCase):
    TRACKED = dict(GateCase.TRACKED, **{"CLAUDE.md": DOCS_CLAUDE,
                                        "package.json": '{"scripts": {"test": "jest", "build:docs": "typedoc"}}\n'})

    def prompt(self, text, sid="d1"):
        return hooks.dispatch("UserPromptSubmit", {"session_id": sid, "cwd": self.root, "permission_mode": "default",
                                                   "prompt": text})

    def stop(self, sid="d1"):
        return hooks.dispatch("Stop", {"session_id": sid, "cwd": self.root, "permission_mode": "default",
                                       "last_assistant_message": "Done."})

    def test_7_the_person_says_the_line_is_wrong_and_gets_the_command_to_run_now(self):
        answer = self.prompt("npm run docs does not exist, that line in CLAUDE.md is wrong")
        text = self.context(answer)
        self.assertIn("In this turn", text)
        self.assertIn("once doc replace", text)
        self.assertIn("build:docs", text)               # the scripts that do exist are named

    def test_7_without_naming_the_command_a_complaint_still_finds_the_dead_line(self):
        text = self.context(self.prompt("the docs line in CLAUDE.md is outdated, fix it"))
        self.assertIn("line 3 of CLAUDE.md", text)
        self.assertIn("build:docs", text)

    def test_7_the_stop_net_asks_while_the_line_is_still_there_and_not_after(self):
        self.prompt("npm run docs does not exist, that line is wrong")
        out = str(self.stop())
        self.assertIn("once doc replace", out)
        code, text = cli.run(["doc", "replace", "--file", "CLAUDE.md", "--old",
                              "Build the docs with `npm run docs` before a release.", "--new",
                              "Build the docs with `npm run build:docs` before a release."], self.root)
        self.assertEqual(code, 0, text)
        self.assertNotIn("once doc replace", str(self.stop()))

    def test_7_the_sheet_line_is_a_trigger(self):
        import protocol
        line = [l for l in protocol.text().splitlines() if "once doc replace" in l][0]
        self.assertIn("same turn", line)
        self.assertIn("does not exist", line)


class Round3ColdEntry(GateCase):
    QUESTIONS = ("**What:**", "**Who decided:**", "**When:**", "**Why:**", "**Came from:**", "**Applies to:**",
                 "**In force:**", "**Ends when:**")

    def body(self, entry):
        return store.render(entry).split("\n---\n", 1)[1]

    def test_8_every_entry_answers_the_eight_questions_in_its_own_text(self):
        cli.run(["add", "Minified themes are not committed", "--who", "Marta (with Dana)"], self.root)
        cli.run(["add", "Freeze deploys", "--why", "release week", "--until", "Friday", "--paths", "deploy/**"], self.root)
        cli.run(["add", "Use pnpm", "--why", "one lockfile"], self.root)
        rid = self.rule("Never force-push", block_cmds=["git push --force"], state="blocking")
        entries = store.load_all(self.root)[0]
        self.assertEqual(len(entries), 4)
        for e in entries:
            body = self.body(e)
            for q in self.QUESTIONS:
                self.assertIn(q, body, "%s lacks %s" % (e["id"], q))
            for line in body.splitlines():
                if line.startswith("- **"):
                    self.assertTrue(line.split(":**", 1)[1].strip(), "empty answer: " + line)

    def test_8_the_answers_are_plain(self):
        cli.run(["add", "Freeze deploys", "--until", "Friday"], self.root)
        body = self.body(store.load_all(self.root)[0][0])
        self.assertIn("**Why:** not stated", body)
        self.assertIn("**In force:** yes", body)
        self.assertIn("**Ends when:** date:2026-12-11", body)
        cli.run(["add", "Use pnpm"], self.root)
        body = self.body([e for e in store.load_all(self.root)[0] if e["what"] == "Use pnpm"][0])
        self.assertIn("**Ends when:** no end condition", body)
        self.assertIn("**Came from:** session", body)
        ended = store.find(self.root, "pnpm")
        store.end(self.root, ended, "dropped it")
        self.assertIn("**In force:** no, it is ended", self.body(store.find(self.root, "pnpm")))


import json as _json  # noqa: E402
import re as _re  # noqa: E402
import subprocess as _sp  # noqa: E402
import sys as _sys  # noqa: E402

_WORKER = """
import sys
sys.path.insert(0, sys.argv[1])
import state
root, me = sys.argv[2], sys.argv[3]
for n in range(25):
    held = state.lock(root)                 # what hooks.dispatch does around every handler run
    proj = state.project(root)
    proj.set("k" + me, n)
    proj.save()
    state.unlock(held)
"""


class Round3Confirm(GateCase):
    def test_9_two_hooks_at_the_same_moment_do_not_lose_each_others_writes(self):
        lib = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "lib")
        procs = [_sp.Popen([_sys.executable, "-c", _WORKER, lib, self.root, str(i)], env=dict(_os.environ))
                 for i in range(8)]
        for p in procs:
            self.assertEqual(p.wait(timeout=60), 0)
        import state
        data = state.project(self.root).data
        self.assertEqual([data.get("k%d" % i) for i in range(8)], [24] * 8)

    def test_9_plugin_json_has_a_real_version(self):
        path = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), ".claude-plugin", "plugin.json")
        with open(path) as f:
            version = _json.load(f)["version"]
        self.assertTrue(_re.fullmatch(r"\d+\.\d+\.\d+", version), version)
        self.assertNotEqual(version, "0.0.0")
