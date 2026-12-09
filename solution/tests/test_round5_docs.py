"""Round 5 exam: dead lines stayed in CLAUDE.md (`npm run docs`, "Python 3.8 and newer" after the person says 3.9,
`make typecheck`). The line must be replaced once with the working command, and nothing else changed."""
import os

from helpers import ProjectCase
import cli
import hooks

CLAUDE = (
    "# Shop\n"
    "\n"
    "## Commands\n"
    "- Build the docs: `npm run docs`\n"
    "- Type check with make typecheck\n"
    "- Tests: `npm test`\n"
    "\n"
    "## Setup\n"
    "- Python 3.8 and newer.\n"
    "\n"
    "<rules>\n"
    "<!-- DO NOT EDIT -->\n"
    "Keep Python 3.8 in the CI image.\n"
    "</rules>\n"
)
PACKAGE = '{"scripts": {"test": "jest", "build:docs": "typedoc"}}\n'
MAKEFILE = "test:\n\tpytest\nlint:\n\truff .\ntypes:\n\tmypy .\n"


class Round5(ProjectCase):
    TRACKED = {"CLAUDE.md": CLAUDE, "package.json": PACKAGE, "Makefile": MAKEFILE}
    SID = "r5"

    def hook(self, event, **data):
        data.setdefault("session_id", self.SID)
        data.setdefault("cwd", self.root)
        data.setdefault("permission_mode", "default")
        return hooks.dispatch(event, data)

    def prompt(self, text):
        return self.context(self.hook("UserPromptSubmit", prompt=text))

    def stop(self, **kw):
        out = self.hook("Stop", last_assistant_message="Done.", **kw)
        return out.get("hookSpecificOutput", {}).get("additionalContext", "") or out.get("reason", "")

    def context(self, answer):
        return answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    def pre(self, tool, inp):
        return self.hook("PreToolUse", tool_name=tool, tool_input=inp)

    def denied(self, answer):
        return answer.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"

    def reason(self, answer):
        return answer.get("hookSpecificOutput", {}).get("permissionDecisionReason", "")

    def ready(self, text):
        """The ready `once doc ...` command in a hook text, as one line."""
        lines = [l for l in text.splitlines() if "once doc replace" in l or "once doc remove" in l]
        self.assertTrue(lines, text)
        start = lines[0].index("once doc ")
        command = lines[0][start:]
        for end in (" | ", "  ("):
            command = command.split(end, 1)[0]
        return command.strip()

    def run_ready(self, text):
        command = self.ready(text)
        self.assertNotIn("<the line", command)
        self.assertTrue(hooks.is_plain_once(command, self.root), command)
        code, out = cli.run_line(command, self.root)
        self.assertEqual(code, 0, out)
        return out

    def expect(self, old, new):
        self.assertEqual(self.read("CLAUDE.md"), CLAUDE.replace(old, new, 1))


class PersonSaysTheLineIsWrong(Round5):
    def test_a_npm_run_docs_does_not_exist(self):
        text = self.prompt("npm run docs doesn't exist")
        self.assertIn("once doc replace", text)
        self.run_ready(text)
        self.expect("- Build the docs: `npm run docs`\n", "- Build the docs: `npm run build:docs`\n")
        self.assertEqual(self.stop(), "")

    def test_a_the_person_names_the_new_command(self):
        text = self.prompt("the CLAUDE.md line about docs is outdated, it's npm run build:docs")
        self.assertNotIn("typecheck", self.ready(text))   # only the line the person means
        self.run_ready(text)
        self.expect("`npm run docs`", "`npm run build:docs`")

    def test_b_python_version_from_the_message(self):
        text = self.prompt("that's wrong, we need 3.9 now")
        self.assertIn("Python 3.9 and newer.", self.ready(text))
        self.run_ready(text)
        self.expect("- Python 3.8 and newer.\n", "- Python 3.9 and newer.\n")
        self.assertIn("Keep Python 3.8 in the CI image.", self.read("CLAUDE.md"))   # the protected block stays
        self.assertEqual(cli.run(["doc", "undo"], self.root)[0], 0)
        self.assertEqual(self.read("CLAUDE.md"), CLAUDE)

    def test_b_python_named(self):
        text = self.prompt("The Python line in CLAUDE.md is outdated, it is Python 3.9 now.")
        self.run_ready(text)
        self.expect("Python 3.8 and newer.", "Python 3.9 and newer.")

    def test_c_make_typecheck_without_backticks(self):
        text = self.prompt("make typecheck fails, there is no such target")
        self.assertIn("once doc replace", text)
        self.assertIn("Type check with make typecheck", text)    # the real old line, filled in
        self.assertIn("make types", text)                        # the targets that exist
        self.assertNotIn("npm run docs", self.ready(text))

    def test_c_the_person_names_the_target(self):
        text = self.prompt("make typecheck fails, there is no such target. It's make types now")
        self.run_ready(text)
        self.expect("make typecheck", "make types")

    def test_c_a_related_target_is_the_answer(self):
        self.write("Makefile", "test:\n\tpytest\ntype-check:\n\tmypy .\n")
        text = self.prompt("make typecheck fails, there is no such target")
        self.run_ready(text)
        self.expect("make typecheck", "make type-check")

    def test_nothing_said_nothing_done(self):
        for text in ("please add a test for the cart", "we need 3 more tests now", "run the tests with python 3.9"):
            self.assertNotIn("the person says an instruction line is wrong", self.prompt(text))
        self.assertNotIn("once doc", self.stop())


class TheStopHook(Round5):
    def test_holds_the_turn_twice_then_lets_go(self):
        self.prompt("that's wrong, we need 3.9 now")
        first = self.stop()
        self.assertIn("Python 3.9 and newer.", self.ready(first))
        self.assertIn("Python 3.9 and newer.", self.ready(self.stop(stop_hook_active=True)))
        self.assertEqual(self.stop(stop_hook_active=True), "")

    def test_holds_even_when_a_fact_was_recorded(self):
        self.prompt("npm run docs doesn't exist")
        cli.run(["add", "Docs are built with npm run build:docs", "--why", "said"], self.root)
        text = self.stop()
        self.assertIn("npm run build:docs", self.ready(text))
        self.run_ready(text)
        self.expect("`npm run docs`", "`npm run build:docs`")

    def test_lets_go_when_the_line_is_fixed(self):
        text = self.prompt("make typecheck fails, there is no such target. It's make types now")
        self.run_ready(text)
        self.assertEqual(self.stop(), "")


class HandEdits(Round5):
    def edit(self, old, new):
        return self.pre("Edit", {"file_path": os.path.join(self.root, "CLAUDE.md"), "old_string": old, "new_string": new})

    def test_an_edit_that_adds_a_second_line_is_denied_with_the_ready_command(self):
        self.prompt("that's wrong, we need 3.9 now")
        answer = self.edit("- Python 3.8 and newer.\n", "- Python 3.8 and newer.\n- Python 3.9 and newer.\n")
        self.assertTrue(self.denied(answer))
        self.run_ready(self.reason(answer))
        self.expect("Python 3.8 and newer.", "Python 3.9 and newer.")

    def test_an_edit_that_replaces_the_line_is_fine(self):
        self.prompt("that's wrong, we need 3.9 now")
        answer = self.edit("- Python 3.8 and newer.", "- Python 3.9 and newer.")
        self.assertFalse(self.denied(answer))
        self.write("CLAUDE.md", CLAUDE.replace("3.8 and newer", "3.9 and newer"))
        self.hook("PostToolUse", tool_name="Edit", tool_input={"file_path": os.path.join(self.root, "CLAUDE.md")})
        self.assertEqual(self.stop(), "")

    def test_an_append_from_the_shell_is_denied(self):
        self.prompt("npm run docs doesn't exist")
        answer = self.pre("Bash", {"command": "echo '- Build the docs: `npm run build:docs`' >> CLAUDE.md"})
        self.assertTrue(self.denied(answer))
        self.assertIn("once doc replace", self.reason(answer))

    def test_doc_add_is_denied_while_the_line_is_there(self):
        self.prompt("that's wrong, we need 3.9 now")
        answer = self.pre("Bash", {"command": "once doc add --file CLAUDE.md --line 'Python 3.9 and newer.'"})
        self.assertTrue(self.denied(answer))
        self.run_ready(self.reason(answer))
        self.expect("Python 3.8 and newer.", "Python 3.9 and newer.")

    def test_both_lines_left_by_the_shell_gives_the_remove_command(self):
        self.prompt("that's wrong, we need 3.9 now")
        self.write("CLAUDE.md", CLAUDE.replace("- Python 3.8 and newer.\n", "- Python 3.8 and newer.\n- Python 3.9 and newer.\n"))
        text = self.context(self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "python3 fix.py"},
                                      tool_response={"stdout": "", "stderr": ""}))
        self.assertIn("once doc remove", text)
        self.run_ready(text)
        self.expect("Python 3.8 and newer.", "Python 3.9 and newer.")


class AFailedCommand(Round5):
    def test_a_missing_script_names_the_dead_line(self):
        text = self.context(self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "npm run docs"},
                                      error='Exit code 1\nnpm ERR! Missing script: "docs"'))
        self.assertIn("line 4 of CLAUDE.md", text)
        self.run_ready(text)
        self.expect("`npm run docs`", "`npm run build:docs`")

    def test_no_rule_to_make_target(self):
        text = self.context(self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "make typecheck"},
                                      error="Exit code 2\nmake: *** No rule to make target 'typecheck'.  Stop."))
        self.assertIn("Type check with make typecheck", text)

    def test_a_related_command_that_then_works_gives_the_new_line(self):
        self.write("package.json", '{"scripts": {"build:docs": "typedoc", "docs:serve": "serve"}}\n')
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "npm run docs"},
                  error='Exit code 1\nnpm ERR! Missing script: "docs"')
        text = self.context(self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "npm run build:docs"},
                                      tool_response={"stdout": "ok", "stderr": ""}))
        self.run_ready(text)
        self.expect("`npm run docs`", "`npm run build:docs`")


class TolerantOld(Round5):
    def doc(self, *args):
        return cli.run(["doc"] + list(args), self.root)

    def test_backticks_dropped(self):
        code, out = self.doc("replace", "--old", "Build the docs: npm run docs", "--new", "Build the docs: `npm run build:docs`")
        self.assertEqual(code, 0, out)
        self.expect("`npm run docs`", "`npm run build:docs`")

    def test_a_part_that_names_one_line(self):
        code, out = self.doc("replace", "--old", "npm run docs", "--new", "Build the docs: `npm run build:docs`")
        self.assertEqual(code, 0, out)
        self.expect("`npm run docs`", "`npm run build:docs`")

    def test_a_part_outside_the_protected_block(self):
        code, out = self.doc("replace", "--old", "Python 3.8", "--new", "Python 3.9 and newer.")
        self.assertEqual(code, 0, out)
        self.expect("Python 3.8 and newer.", "Python 3.9 and newer.")

    def test_a_part_that_names_several_lines_is_refused_with_the_commands(self):
        code, out = self.doc("remove", "--line", "npm ")
        self.assertEqual(code, 1, out)
        start = CLAUDE.replace("- Tests:", "- Site docs: `npm run docs:site`\n- Tests:")
        self.write("CLAUDE.md", start)
        code, out = self.doc("replace", "--old", "npm run docs", "--new", "x y z")
        self.assertEqual(code, 1, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("--old 'Build the docs: `npm run docs`'", out)
        self.assertIn("--old 'Site docs: `npm run docs:site`'", out)
        self.assertEqual(self.read("CLAUDE.md"), start)
        command = out.split("line 4: ", 1)[1].split(" | ", 1)[0]
        self.assertEqual(cli.run_line(command, self.root)[0], 0)
        self.assertIn("\n- x y z\n", self.read("CLAUDE.md"))

    def test_the_placeholder_is_never_written(self):
        code, out = self.doc("replace", "--old", "Build the docs: `npm run docs`",
                             "--new", "<the line with the command that works>")
        self.assertEqual(code, 1, out)
        self.assertEqual(self.read("CLAUDE.md"), CLAUDE)


if __name__ == "__main__":
    import unittest
    unittest.main()
