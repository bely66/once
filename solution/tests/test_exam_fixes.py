"""Fixes from the independent exam on commit abb4d70. Each test uses the exact command from the report."""
import test_gate
from test_gate import GateCase
import cli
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
