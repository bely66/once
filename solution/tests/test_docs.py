import json
import os
import time
import unittest

from helpers import ProjectCase, fake
import cli
import docs
import hooks
import state
import store

CLAUDE = (
    "# Harbor\n"
    "\n"
    "## Commands\n"
    "\n"
    "- Run unit tests with `npm run test:unit`.\n"
    "  - Lint with `pnpm lint`.\n"
    "* Deploys go through scripts/deploy.sh\n"
    "Plain line with no bullet\n"
    "\n"
    "<work-log>\n"
    "<!-- DO NOT EDIT -->\n"
    "Keep a work log in `.worklog/` as you go.\n"
    "- Only ever add a new file.\n"
    "</work-log>\n"
    "\n"
    "## Notes\n"
    "- Twice\n"
    "- Other\n"
    "- Twice\n"
)


class DocCase(ProjectCase):
    TRACKED = {"CLAUDE.md": CLAUDE, "README.md": "# readme\n- a line\n", "package.json": '{"scripts": {"test": "vitest"}}'}

    def doc(self, *args):
        return cli.run(["doc"] + list(args), self.root)

    def ok(self, *args):
        code, out = self.doc(*args)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        return out

    def refused(self, *args):
        code, out = self.doc(*args)
        self.assertEqual(code, 1, out)
        self.assertTrue(out.startswith("refused: "), out)
        self.assertEqual(len(out.splitlines()), 1, out)
        return out

    def raw(self, rel="CLAUDE.md"):
        with open(os.path.join(self.root, rel), "rb") as f:
            return f.read()

    def put(self, rel, data):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)


class Edits(DocCase):
    def test_replace_changes_one_line_and_keeps_its_bullet(self):
        out = self.ok("replace", "--file", "CLAUDE.md", "--old", "Run unit tests with `npm run test:unit`.",
                      "--new", "Run unit tests with `pnpm test`.")
        self.assertIn("CLAUDE.md", out)
        self.assertIn("undo: once doc undo", out)
        self.assertEqual(self.read("CLAUDE.md"), CLAUDE.replace("`npm run test:unit`", "`pnpm test`"))
        self.assertEqual(self.read("CLAUDE.md").count("pnpm test"), 1)
        self.assertNotIn("npm run test:unit", self.read("CLAUDE.md"))

    def test_replace_keeps_indentation_and_ignores_a_bullet_in_the_arguments(self):
        self.ok("replace", "--file", "CLAUDE.md", "--old", "   - Lint with `pnpm lint`.  ", "--new", "- Lint with `pnpm check`.")
        self.assertEqual(self.read("CLAUDE.md"), CLAUDE.replace("  - Lint with `pnpm lint`.", "  - Lint with `pnpm check`."))
        self.ok("replace", "--old", "Plain line with no bullet", "--new", "Plain line, changed")  # --file defaults to CLAUDE.md
        self.assertIn("\nPlain line, changed\n", self.read("CLAUDE.md"))
        self.ok("replace", "--old", "Deploys go through scripts/deploy.sh", "--new", "Deploys go through CI")
        self.assertIn("\n* Deploys go through CI\n", self.read("CLAUDE.md"))

    def test_round_trip_is_byte_exact(self):
        start = self.raw()
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")
        self.ok("undo")
        self.assertEqual(self.raw(), start)
        self.ok("remove", "--file", "CLAUDE.md", "--line", "Plain line with no bullet")
        self.assertEqual(self.raw(), start.replace(b"Plain line with no bullet\n", b""))
        self.ok("undo")
        self.assertEqual(self.raw(), start)
        self.ok("add", "--file", "CLAUDE.md", "--line", "Use pnpm, never npm", "--after", "## Commands")
        self.assertEqual(self.raw(), start.replace(b"## Commands\n\n", b"## Commands\n\n- Use pnpm, never npm\n"))
        self.ok("undo")
        self.assertEqual(self.raw(), start)
        self.ok("add", "--file", "CLAUDE.md", "--line", "Last line")
        self.assertEqual(self.raw(), start + b"- Last line\n")
        self.ok("remove", "--file", "CLAUDE.md", "--line", "Last line")
        self.assertEqual(self.raw(), start)
        self.ok("add", "--file", "CLAUDE.md", "--line", "Nested", "--after", "Lint with `pnpm lint`.")
        self.assertEqual(self.raw(), start.replace(b"  - Lint with `pnpm lint`.\n", b"  - Lint with `pnpm lint`.\n  - Nested\n"))
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Nested", "--new", "Nested, changed")
        self.ok("remove", "--file", "CLAUDE.md", "--line", "Nested, changed")
        self.assertEqual(self.raw(), start)

    def test_crlf_file(self):
        start = CLAUDE.replace("\n", "\r\n").encode("utf-8")
        self.put("CLAUDE.md", start)
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")
        self.assertEqual(self.raw(), start.replace(b"- Other\r\n", b"- Another\r\n"))
        self.ok("add", "--file", "CLAUDE.md", "--line", "Added")
        self.assertTrue(self.raw().endswith(b"- Twice\r\n- Added\r\n"))
        self.ok("remove", "--file", "CLAUDE.md", "--line", "Added")
        self.ok("remove", "--file", "CLAUDE.md", "--line", "Another")
        self.assertEqual(self.raw(), start.replace(b"- Other\r\n", b""))
        self.assertNotIn(b"\n", self.raw().replace(b"\r\n", b""))

    def test_file_with_no_final_newline(self):
        start = b"# Rules\n- one\n- two"
        self.put("AGENTS.md", start)
        self.ok("replace", "--file", "AGENTS.md", "--old", "two", "--new", "2")
        self.assertEqual(self.raw("AGENTS.md"), b"# Rules\n- one\n- 2")
        self.ok("undo")
        self.ok("add", "--file", "AGENTS.md", "--line", "three")
        self.assertEqual(self.raw("AGENTS.md"), b"# Rules\n- one\n- two\n- three")
        self.ok("remove", "--file", "AGENTS.md", "--line", "three")
        self.assertEqual(self.raw("AGENTS.md"), start)
        self.ok("remove", "--file", "AGENTS.md", "--line", "one")
        self.assertEqual(self.raw("AGENTS.md"), b"# Rules\n- two")

    def test_mixed_endings_bom_and_other_scripts_survive(self):
        start = "﻿- قاعدة أولى\r\n- 第二条 🙂\n- third\r- last".encode("utf-8")
        self.put(".claude/rules/api.md", start)
        self.ok("replace", "--file", ".claude/rules/api.md", "--old", "第二条 🙂", "--new", "第二条，已更新")
        self.assertEqual(self.raw(".claude/rules/api.md"), start.replace("第二条 🙂".encode("utf-8"), "第二条，已更新".encode("utf-8")))
        self.ok("replace", "--file", ".claude/rules/api.md", "--old", "قاعدة أولى", "--new", "قاعدة جديدة")
        self.assertTrue(self.raw(".claude/rules/api.md").startswith("﻿- قاعدة جديدة\r\n".encode("utf-8")))

    def test_add_refuses_a_line_that_is_already_there(self):
        start = self.raw()
        out = self.refused("add", "--file", "CLAUDE.md", "--line", "*   Lint with `pnpm lint`.  ")
        self.assertIn("line 6", out)
        self.assertIn("Lint with `pnpm lint`.", out)
        self.assertEqual(self.raw(), start)

    def test_add_makes_a_missing_instruction_file_and_undo_takes_it_away(self):
        self.ok("add", "--file", "apps/api/CLAUDE.md", "--line", "Handlers are thin")
        self.assertEqual(self.raw("apps/api/CLAUDE.md"), b"Handlers are thin\n")
        self.ok("undo")
        self.assertFalse(os.path.exists(os.path.join(self.root, "apps/api/CLAUDE.md")))

    def test_zero_matches_refused_with_the_closest_line(self):
        start = self.raw()
        out = self.refused("replace", "--file", "CLAUDE.md", "--old", "Run the unit tests with `npm run test:unit`",
                           "--new", "Run unit tests with `pnpm test`.")
        self.assertIn("no line of CLAUDE.md matches exactly", out)
        self.assertIn("line 5", out)
        command = out.split("If that is the line: ", 1)[1]
        self.assertEqual(self.raw(), start)
        code, _ = cli.run_line(command, self.root)
        self.assertEqual(code, 0)
        self.assertIn("- Run unit tests with `pnpm test`.\n", self.read("CLAUDE.md"))
        out = self.refused("remove", "--file", "CLAUDE.md", "--line", "zzz qqq xxx")
        self.assertIn("no line of CLAUDE.md matches", out)
        self.assertIn("once doc check --file CLAUDE.md", out)
        self.refused("replace", "--file", "CLAUDE.md", "--old", "run unit tests with `PNPM TEST`.", "--new", "x y z")

    def test_multiple_matches_refused_and_at_picks_one(self):
        start = self.raw()
        out = self.refused("remove", "--file", "CLAUDE.md", "--line", "Twice")
        self.assertIn("lines 17, 19", out)
        self.assertEqual(self.raw(), start)
        command = out.split("Pick one by its number: ", 1)[1]
        self.assertTrue(hooks.is_plain_once(command), command)
        self.assertTrue(command.endswith("--at 19"), command)
        code, _ = cli.run_line(command, self.root)
        self.assertEqual(code, 0)
        self.assertEqual(self.read("CLAUDE.md"), CLAUDE[: -len("- Twice\n")])
        out = self.refused("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "x y", "--at", "3")
        self.assertIn("line 18", out)

    def test_protected_block_is_never_touched(self):
        start = self.raw()
        for args in (
            ("replace", "--old", "Keep a work log in `.worklog/` as you go.", "--new", "No log"),
            ("remove", "--line", "Only ever add a new file."),
            ("remove", "--line", "<!-- DO NOT EDIT -->"),
            ("remove", "--line", "<work-log>"),
            ("remove", "--line", "</work-log>"),
            ("add", "--line", "A new log rule", "--after", "Only ever add a new file."),
            ("add", "--line", "A new log rule", "--after", "<work-log>"),
        ):
            out = self.refused(*(args[:1] + ("--file", "CLAUDE.md") + args[1:]))
            self.assertIn("protected block", out)
            self.assertEqual(self.raw(), start)
        self.ok("add", "--file", "CLAUDE.md", "--line", "After the block", "--after", "</work-log>")
        self.assertIn("</work-log>\nAfter the block\n", self.read("CLAUDE.md"))
        self.assertIn("<work-log>\n<!-- DO NOT EDIT -->\nKeep a work log in `.worklog/` as you go.\n- Only ever add a new file.\n</work-log>\n",
                      self.read("CLAUDE.md"))

    def test_unclosed_protected_block_runs_to_the_end(self):
        self.put("AGENTS.md", b"# A\n<locked>\n\n<!-- do not edit: generated -->\n- inside\n")
        self.assertIn("protected block", self.refused("add", "--file", "AGENTS.md", "--line", "more"))
        self.assertIn("protected block", self.refused("remove", "--file", "AGENTS.md", "--line", "inside"))
        self.ok("add", "--file", "AGENTS.md", "--line", "Before it", "--after", "# A")
        self.assertEqual(self.raw("AGENTS.md"), b"# A\nBefore it\n<locked>\n\n<!-- do not edit: generated -->\n- inside\n")

    def test_a_tag_with_no_do_not_edit_comment_is_not_protected(self):
        self.put("AGENTS.md", b"<notes>\n- inside\n</notes>\n<!-- DO NOT EDIT -->\n- outside\n")
        self.ok("replace", "--file", "AGENTS.md", "--old", "inside", "--new", "changed")
        self.ok("remove", "--file", "AGENTS.md", "--line", "outside")

    def test_only_instruction_files_inside_the_project(self):
        outside = os.path.join(self.base, "CLAUDE.md")
        with open(outside, "w") as f:
            f.write("- a line\n")
        os.symlink(outside, os.path.join(self.root, "AGENTS.md"))
        os.makedirs(os.path.join(self.root, "node_modules/pkg"))
        self.write("node_modules/pkg/CLAUDE.md", "- a line\n")
        self.write(".once/CLAUDE.md", "- a line\n")
        for path in (outside, "../CLAUDE.md", "AGENTS.md", "README.md", "package.json", "docs/CLAUDE.txt",
                     ".claude/rules/x.txt", ".claude/settings.json", ".git/CLAUDE.md", "node_modules/pkg/CLAUDE.md",
                     ".once/CLAUDE.md", "apps/AGENTS.md", "~/CLAUDE.md", "/etc/hosts"):
            for args in (("replace", "--old", "a line", "--new", "b line"), ("remove", "--line", "a line"),
                         ("add", "--line", "c line"), ("check",)):
                out = self.refused(*(args[:1] + ("--file", path) + args[1:]))
                self.assertTrue("outside this project" in out or "not an instruction file" in out, out)
        with open(outside) as f:
            self.assertEqual(f.read(), "- a line\n")
        self.assertEqual(self.read("README.md"), "# readme\n- a line\n")
        self.ok("add", "--file", os.path.join(self.root, "apps/web/CLAUDE.md"), "--line", "A full path inside is fine")
        self.ok("add", "--file", ".claude/rules/deep/api.md", "--line", "Nested rules files are fine")
        self.ok("add", "--file", "CLAUDE.local.md", "--line", "Local file is fine")

    def test_a_secret_is_refused_and_never_reaches_the_disk(self):
        start = self.raw()
        secret = fake("ghp_", "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8")
        for args in (
            ("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Use the token %s for CI" % secret),
            ("add", "--file", "CLAUDE.md", "--line", "Use the token %s for CI" % secret),
            ("add", "--file", "CLAUDE.md", "--line", "db password = %s" % fake("hunter", "2", "Xy", "!9")),
            ("replace", "--file", "nope/CLAUDE.md", "--old", "x", "--new", secret),
        ):
            out = self.refused(*args)
            self.assertIn("secret", out)
            self.assertNotIn(secret, out)
            self.assertNotIn(fake("hunter", "2"), out)
            self.assertEqual(self.raw(), start)
        self.assertNotIn(secret, self.kept_text())
        self.assertNotIn(fake("hunter", "2"), self.kept_text())

    def test_a_value_that_only_looks_like_a_secret_has_an_escape(self):
        odd = fake("Zq7", "pL2", "mX9", "vB4", "kT6", "wR1")
        out = self.refused("add", "--file", "CLAUDE.md", "--line", "The fixture id is %s" % odd)
        self.assertIn("--not-secret", out)
        self.assertNotIn(odd, out)
        self.ok("add", "--file", "CLAUDE.md", "--line", "The fixture id is %s" % odd, "--not-secret")

    def test_undo_is_not_kept_when_the_file_holds_a_secret(self):
        secret = fake("ghp_", "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8")
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")  # an older undo record
        self.put("CLAUDE.md", self.raw() + ("- token %s\n" % secret).encode("utf-8"))
        out = self.ok("remove", "--file", "CLAUDE.md", "--line", "token %s" % secret)
        self.assertIn("undo is not available", out)
        self.assertNotIn(secret, out)
        self.assertNotIn(secret, self.read("CLAUDE.md"))
        self.assertNotIn(secret, self.kept_text())
        after = self.raw()
        self.assertIn("not available", self.refused("undo"))
        self.assertEqual(self.raw(), after)

    def test_a_secret_already_in_the_file_is_not_echoed(self):
        secret = fake("ghp_", "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8")
        self.put("AGENTS.md", ("- token %s\n- token %s\n- token %sX\n" % (secret, secret, secret)).encode("utf-8"))
        for args in (("remove", "--file", "AGENTS.md", "--line", "token %s" % secret),
                     ("remove", "--file", "AGENTS.md", "--line", "token %sY" % secret),
                     ("add", "--file", "AGENTS.md", "--line", "fine", "--after", "token %s" % secret)):
            self.assertNotIn(secret, self.refused(*args))
        code, out = self.doc("check", "--file", "AGENTS.md")
        self.assertEqual(code, 0)
        self.assertNotIn(secret, out)

    def test_undo_restores_only_an_unchanged_file(self):
        start = self.raw()
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")
        self.put("CLAUDE.md", self.raw() + b"- typed by hand\n")
        changed = self.raw()
        out = self.refused("undo")
        self.assertIn("changed after the edit", out)
        self.assertEqual(self.raw(), changed)
        self.put("CLAUDE.md", changed[: -len(b"- typed by hand\n")])
        self.ok("undo")
        self.assertEqual(self.raw(), start)
        self.assertIn("no edit to undo", self.refused("undo"))

    def test_undo_takes_back_the_last_edit_only(self):
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")
        middle = self.raw()
        self.ok("add", "--file", "AGENTS.md", "--line", "A rule")
        out = self.ok("undo")
        self.assertIn("AGENTS.md", out)
        self.assertFalse(os.path.exists(os.path.join(self.root, "AGENTS.md")))
        self.refused("undo")
        self.assertEqual(self.raw(), middle)

    def test_undo_record_is_local_and_ignored_by_git(self):
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")
        self.assertTrue(os.path.exists(os.path.join(self.root, ".once/local/doc-undo.json")))
        self.assertEqual(self.read(".once/.gitignore"), "local/\n")
        self.write(".once/local/doc-undo.json", "{ not json")
        self.refused("undo")
        self.write(".once/local/doc-undo.json", json.dumps({"file": "README.md", "existed": True, "before": "gone", "after": "x"}))
        self.refused("undo")
        self.assertEqual(self.read("README.md"), "# readme\n- a line\n")

    def test_replace_twice_is_already_done(self):
        args = ("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")
        self.ok(*args)
        once = self.raw()
        out = self.ok(*args)
        self.assertIn("already done", out)
        self.assertEqual(self.raw(), once)
        self.ok("undo")  # the first edit can still be undone
        self.assertEqual(self.read("CLAUDE.md"), CLAUDE)

    def test_replace_never_leaves_two_lines_that_say_the_same(self):
        start = self.raw()
        out = self.refused("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Plain line with no bullet")
        self.assertIn("once doc remove --file CLAUDE.md --line Other", out)
        self.assertEqual(self.raw(), start)
        self.refused("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "- Other")

    def test_an_edit_counts_as_kept(self):
        before = time.time() - 1
        self.assertFalse(state.capture_since(self.root, before))
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")
        self.assertTrue(state.capture_since(self.root, before))

    def test_bad_and_empty_input(self):
        start = self.raw()
        for args in ((), ("nope",), ("replace",), ("replace", "--old", "Other"), ("replace", "--new", "x y"),
                     ("replace", "--old", "", "--new", "x y"), ("replace", "--old", "Other", "--new", ""),
                     ("replace", "--old", "Other", "--new", "  -  "), ("replace", "--old", "Other", "--new", "two\nlines"),
                     ("replace", "--old", "Other", "--new", "Other"), ("remove",), ("remove", "--line", ""),
                     ("remove", "--line"), ("add",), ("add", "--line", " "), ("add", "--line", "x y", "--after", ""),
                     ("add", "--line", "x y", "--after", "not there at all"), ("add", "--line", "x y", "--after", "Twice"),
                     ("replace", "--old", "Other", "--new", "x y", "--at", "zero"), ("replace", "--bogus", "1"),
                     ("remove", "--file", "", "--line", "nothing like this"), ("check", "--file", "nope/CLAUDE.md"),
                     ("replace", "--file", "apps/CLAUDE.md", "--old", "a", "--new", "b c")):
            self.refused(*args)
            self.assertEqual(self.raw(), start)
        with self.assertRaises(store.Refused):
            docs.cli(None, self.root)
        self.put("AGENTS.md", b"\xff\xfe not utf-8 \xff")
        self.assertIn("UTF-8", self.refused("replace", "--file", "AGENTS.md", "--old", "a", "--new", "b c"))
        self.assertEqual(self.raw("AGENTS.md"), b"\xff\xfe not utf-8 \xff")

    def test_file_mode_is_kept(self):
        os.chmod(os.path.join(self.root, "CLAUDE.md"), 0o600)
        self.ok("replace", "--file", "CLAUDE.md", "--old", "Other", "--new", "Another")
        self.assertEqual(os.stat(os.path.join(self.root, "CLAUDE.md")).st_mode & 0o777, 0o600)
        self.assertEqual([n for n in os.listdir(self.root) if n.startswith(".once-")], [])


class Check(DocCase):
    def test_check_lists_duplicates_and_stale_lines_and_changes_nothing(self):
        self.write(".claude/rules/api.md", "- Fine\n")
        start = self.raw()
        code, out = self.doc("check")
        self.assertEqual(code, 0)
        self.assertIn("CLAUDE.md: lines 17, 19 are the same", out)
        self.assertIn("once doc remove --file CLAUDE.md --line Twice --at 19", out)
        self.assertIn("CLAUDE.md: line 5 may be outdated", out)
        self.assertIn("no package.json in this project has a script test:unit", out)
        self.assertNotIn("api.md", out)
        self.assertEqual(self.raw(), start)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".once")))
        code, out = self.doc("check", "--file", ".claude/rules/api.md")
        self.assertEqual((code, out), (0, "nothing to clean in .claude/rules/api.md"))

    def test_check_commands_work_as_printed(self):
        code, out = self.doc("check", "--file", "CLAUDE.md")
        line = [l for l in out.splitlines() if "are the same" in l][0]
        command = line.split("to drop the last one: ", 1)[1]
        self.assertEqual(cli.run_line(command, self.root)[0], 0)
        code, out = self.doc("check", "--file", "CLAUDE.md")
        self.assertNotIn("are the same", out)

    def test_check_with_no_instruction_file(self):
        os.remove(os.path.join(self.root, "CLAUDE.md"))
        self.assertEqual(self.doc("check"), (0, "no instruction file in this project yet"))

    def test_instruction_files_are_found_without_a_walk(self):
        self.write("apps/api/CLAUDE.md", "- a\n")
        self.write("apps/api/notes.md", "- a\n")
        self.write(".claude/rules/api.md", "- a\n")
        self.write("node_modules/pkg/CLAUDE.md", "- a\n")
        self.git("add", "-f", "--", "apps", ".claude", "node_modules")
        self.assertEqual(docs.instruction_files(self.root), ["CLAUDE.md", ".claude/rules/api.md", "apps/api/CLAUDE.md"])


if __name__ == "__main__":
    unittest.main()
