import os
import sys
import time
import types
import unittest

from helpers import ProjectCase
import cli
import deliver
import hooks
import state
import store

OTHER_TRACKS = ("lessons", "gate", "expire")


def entry(paths=(), task=()):
    return {"paths": list(paths), "task": list(task)}


class PathMatch(unittest.TestCase):
    def test_similar_folder_names_are_different_folders(self):
        self.assertTrue(deliver.path_match("apps/web", "apps/web/src/a.ts"))
        self.assertTrue(deliver.path_match("apps/web", "apps/web"))
        self.assertTrue(deliver.path_match("apps/web/", "apps/web/src"))
        for other in ("apps/web-old/src/a.ts", "apps/web-old", "apps/webs/a.ts", "apps/we", "apps", "web",
                      "packages/apps/web/a.ts", "apps/web.bak/a.ts", "apps/Web/a.ts"):
            self.assertFalse(deliver.path_match("apps/web", other), other)

    def test_the_same_tail_under_another_root_does_not_match(self):
        self.assertTrue(deliver.path_match("apps/api/src/gen", "apps/api/src/gen/types.ts"))
        self.assertFalse(deliver.path_match("apps/api/src/gen", "packages/ui/src/gen/types.ts"))
        self.assertFalse(deliver.path_match("src/gen", "apps/api/src/gen/types.ts"))

    def test_glob_forms(self):
        yes = [
            ("apps/web/**", "apps/web/src/a.ts"), ("apps/web/**", "apps/web"), ("apps/web/*", "apps/web/a.ts"),
            ("apps/web/*", "apps/web/src/a.ts"),  # the folder apps/web/src matches, and the file is under it
            ("**/gen", "apps/api/src/gen/types.ts"), ("**/gen/**", "gen/x"), ("**/*.sql", "db/migrations/1.sql"),
            ("*.sql", "db/migrations/1.sql"), ("*.sql", "1.sql"), ("apps/*/src", "apps/web/src/a.ts"),
            ("apps/**/gen", "apps/api/src/gen/types.ts"), ("db/migrations/*.sql", "db/migrations/1.sql"),
            ("**", "anything/at/all"), ("apps/web/src/a.ts", "apps/web/src/a.ts"), ("./apps/web", "apps/web/a.ts"),
            ("app/[id]", "app/[id]/page.tsx"), ("apps/w?b", "apps/web/a.ts"),
        ]
        no = [
            ("apps/web/*", "apps/web"), ("apps/*/src", "apps/web/lib/a.ts"), ("apps/*/src", "apps/src"),
            ("*.sql", "db/migrations/1.sql.bak"), ("db/migrations/*.sql", "db/seeds/1.sql"),
            ("apps/web/src/a.ts", "apps/web/src/a.tsx"), ("**/gen", "apps/api/src/generated/t.ts"),
            ("apps/*", "apps"), ("apps/**/gen", "packages/ui/src/gen/t.ts"), ("apps/web*", "apps/api/web"),
        ]
        for pattern, path in yes:
            self.assertTrue(deliver.path_match(pattern, path), (pattern, path))
        for pattern, path in no:
            self.assertFalse(deliver.path_match(pattern, path), (pattern, path))

    def test_bad_input(self):
        for pattern, path in ((None, "a"), ("a", None), ("", ""), ("../x", "x"), ("a", "../a"), ("a", "a/../../b"),
                              (5, 5), ("[", "["), ("a/" * 500, "a/" * 500), ("**/" * 40 + "x", "a/" * 59 + "y")):
            deliver.path_match(pattern, path)
        self.assertFalse(deliver.path_match("a", "../a"))


class MatchScoped(unittest.TestCase):
    def test_paths(self):
        e = entry(paths=["apps/web", "db/**"])
        self.assertTrue(deliver.match_scoped(e, ["apps/web/src/a.ts"], set()))
        self.assertTrue(deliver.match_scoped(e, ["README.md", "db/schema.sql"], set()))
        self.assertFalse(deliver.match_scoped(e, ["apps/web-old/src/a.ts"], set()))
        self.assertFalse(deliver.match_scoped(e, [], {"apps", "web"}))

    def test_task_words(self):
        e = entry(task=["commit"])
        for words in ({"git", "commit"}, {"commits"}, {"committing", "now"}, {"committed"}):
            self.assertTrue(deliver.match_scoped(e, [], words), words)
        for words in ({"git", "push"}, {"com"}, {"communication"}, set(), {"uncommitted"}):
            self.assertFalse(deliver.match_scoped(e, [], words), words)
        self.assertTrue(deliver.match_scoped(entry(task=["migration"]), [], {"db", "migrate"}))
        self.assertTrue(deliver.match_scoped(entry(task=["migrate"]), [], {"migrations"}))
        self.assertTrue(deliver.match_scoped(entry(task=["release"]), [], {"releasing"}))
        self.assertTrue(deliver.match_scoped(entry(task=["Déploiement"]), [], deliver.words_of("le deploiement")))
        self.assertTrue(deliver.match_scoped(entry(task=["نشر"]), [], deliver.words_of("قبل نشر الإصدار")))
        self.assertFalse(deliver.match_scoped(entry(task=["api"]), [], {"apis", "rapid"}))

    def test_a_task_of_two_words_needs_both(self):
        e = entry(task=["database migration"])
        self.assertTrue(deliver.match_scoped(e, [], {"run", "the", "database", "migrations"}))
        self.assertFalse(deliver.match_scoped(e, [], {"database", "backup"}))

    def test_a_folder_rule_stays_out_when_only_other_paths_are_named(self):
        e = entry(paths=["apps/api"], task=["commit"])
        self.assertTrue(deliver.match_scoped(e, [], {"commit"}))
        self.assertTrue(deliver.match_scoped(e, ["apps/api/x.ts"], set()))
        self.assertFalse(deliver.match_scoped(e, ["apps/web/x.ts"], {"commit"}))
        self.assertTrue(deliver.match_scoped(e, ["apps/web/x.ts", "apps/api/y.ts"], {"commit"}))

    def test_an_unscoped_entry_and_bad_input(self):
        self.assertFalse(deliver.match_scoped(entry(), ["a"], {"a"}))
        for args in ((None, None, None), ({}, None, None), ({"paths": 5}, ["a"], {"a"}), ({"paths": ["a"]}, [None, 5], 5),
                     ({"task": [None, 5, ""]}, [], {"x"}), ("text", ["a"], {"a"}), ({"paths": [None]}, ["a"], None)):
            self.assertFalse(deliver.match_scoped(*args), args)


class DeliverCase(ProjectCase):
    TRACKED = {
        "apps/web/src/a.ts": "a\n",
        "apps/web-old/src/a.ts": "a\n",
        "apps/api/src/gen/types.ts": "t\n",
        "packages/ui/src/gen/types.ts": "t\n",
        "db/migrations/1.sql": "select 1;\n",
        "README.md": "readme\n",
    }

    def setUp(self):
        super().setUp()
        self._modules = {name: sys.modules.get(name) for name in OTHER_TRACKS}
        for name in OTHER_TRACKS:
            sys.modules[name] = types.ModuleType(name)

    def tearDown(self):
        for name, module in self._modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        super().tearDown()

    def add(self, what, *args):
        code, text = cli.run(["add", what, "--why", "because of %s" % what.split()[0].lower(), "--keep-both"] + list(args),
                             self.root)
        self.assertEqual(code, 0, text)
        return text.split(":", 1)[0].replace("kept ", "")

    def fire(self, event, **data):
        data.setdefault("session_id", "s1")
        data.setdefault("cwd", self.root)
        if event != "SessionStart":
            data.setdefault("permission_mode", "default")
        return hooks.dispatch(event, data)

    def context(self, answer):
        return answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    def start(self, **data):
        data.setdefault("source", "startup")
        return self.context(self.fire("SessionStart", **data))

    def say(self, prompt, **data):
        return self.context(self.fire("UserPromptSubmit", prompt=prompt, **data))

    def bash(self, command, **data):
        return self.context(self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command}, **data))

    def edit(self, path, tool="Edit", **data):
        return self.context(self.fire("PreToolUse", tool_name=tool, tool_input={"file_path": path}, **data))

    def delivered(self, session="s1"):
        return state.session(self.root, session).get("delivered", [])

    def entries_part(self, text):
        return text.split("## Entries", 1)[1] if "## Entries" in text else ""


class SessionStart(DeliverCase):
    def test_nothing_kept_yet(self):
        self.assertIn("Nothing is kept for this project yet.", self.entries_part(self.start()))
        self.assertEqual(self.delivered(), [])

    def test_whole_project_entries_in_full_with_who_when_why(self):
        self.add("We use pnpm, never npm", "--who", "Dana")
        part = self.entries_part(self.start())
        self.assertIn("We use pnpm, never npm", part)
        self.assertIn("because of we", part)
        self.assertIn("Dana, 2026-12-08", part)
        self.assertEqual(len(self.delivered()), 1)

    def test_scoped_entries_are_counted_not_dumped(self):
        self.add("We use pnpm, never npm")
        a = self.add("Web components use the design tokens", "--paths", "apps/web")
        b = self.add("Squash before you merge", "--task", "commit")
        part = self.entries_part(self.start())
        self.assertNotIn("design tokens", part)
        self.assertNotIn("Squash", part)
        self.assertIn("2 more apply to specific folders or tasks", part)
        self.assertNotIn(a, self.delivered())
        self.assertNotIn(b, self.delivered())

    def test_only_scoped_entries(self):
        self.add("Web components use the design tokens", "--paths", "apps/web")
        part = self.entries_part(self.start())
        self.assertNotIn("design tokens", part)
        self.assertIn("1 applies to specific folders or tasks and is shown when the work gets there", part)
        self.assertNotIn("Nothing is kept", part)

    def test_a_lesson_with_a_path_still_shows(self):
        self.add("The api tests need the database container up", "--kind", "lesson", "--paths", "apps/api")
        part = self.entries_part(self.start())
        self.assertIn("database container", part)
        self.assertEqual(len(self.delivered()), 1)
        self.assertEqual(self.edit(os.path.join(self.root, "apps/api/src/x.ts")), "")  # shown once, not again

    def test_ended_replaced_and_forgotten_are_never_mentioned(self):
        self.add("Use tabs everywhere")
        self.add("Freeze the pricing page")
        self.add("Old web rule about fonts", "--paths", "apps/web")
        old = self.add("Deploy on Fridays")
        cli.run(["end", "use-tabs"], self.root)
        cli.run(["forget", "freeze"], self.root)
        cli.run(["forget", "old-web"], self.root)
        cli.run(["add", "Deploy on Mondays", "--replaces", old], self.root)
        text = self.start()
        for gone in ("Use tabs", "Freeze", "fonts", "Fridays", "more apply", "applies to specific"):
            self.assertNotIn(gone, text)
        self.assertIn("Deploy on Mondays", text)
        self.assertEqual(self.say("edit apps/web/src/a.ts").count("fonts"), 0)
        self.assertEqual(self.edit(os.path.join(self.root, "apps/web/src/a.ts")), "")

    def test_blocking_first_then_the_newest(self):
        self.add("Oldest plain rule", "--when", "2026-11-01")
        blocked = self.add("Never push to main", "--when", "2026-11-02")
        self.add("Newest plain rule", "--when", "2026-12-01")
        e = store.find(self.root, blocked)
        e["state"] = "blocking"
        store.save(self.root, e, "blocking")
        part = self.entries_part(self.start())
        order = [part.index(t) for t in ("Never push to main", "Newest plain rule", "Oldest plain rule")]
        self.assertEqual(order, sorted(order))

    def test_the_size_limit_with_300_entries(self):
        for n in range(300):
            store.add(self.root, store.new_entry(
                what="قاعدة %d 🙂 keep module number %d tidy 👩‍💻" % (n, n), why="السبب %d ✅" % n, who="Rana",
                when="2026-%02d-%02d" % (1 + n % 12, 1 + n % 28)))
        blocked = store.new_entry(what="Never push to main 🚫", who="Rana", when="2025-01-01", state="blocking")
        store.add(self.root, blocked)
        for n in range(5):
            self.add("Scoped rule number %d" % n, "--paths", "apps/web")
        answer = self.fire("SessionStart", source="startup")
        text = self.context(answer)
        self.assertLessEqual(hooks.u16len(text), hooks.CONTEXT_LIMIT)
        part = self.entries_part(text)
        self.assertTrue(part, "the entries part was left out")
        shown = self.delivered()
        self.assertTrue(0 < len(shown) < 301)
        self.assertIn(blocked["id"], shown)
        self.assertLess(part.index("Never push to main"), part.index("قاعدة"))
        self.assertIn("(%d more not shown. Run: once list)" % (301 - len(shown)), part)
        self.assertIn("5 more apply to specific folders or tasks", part)
        for entry_id in shown:
            self.assertIn(entry_id + ":", part)
        self.assertEqual(part.count("\n- "), len(shown))

    def test_no_room_left_means_nothing_is_recorded(self):
        self.add("We use pnpm, never npm")
        ctx = hooks.Ctx("SessionStart", {"cwd": self.root, "session_id": "s1"})
        ctx.context_used = ctx.limit() - 5  # the start text has its own, smaller room
        self.assertIsNone(deliver.on_session_start(ctx))
        self.assertEqual(ctx.st.get("delivered"), [])
        ctx.context_used = ctx.limit() - 120
        out = deliver.on_session_start(ctx)
        self.assertLessEqual(hooks.u16len(out["context"]), 120)
        self.assertIn("1 more not shown", out["context"])
        self.assertEqual(ctx.st.get("delivered"), [])

    def test_a_session_started_in_a_subfolder(self):
        self.add("Web components use the design tokens", "--paths", "apps/web")
        self.add("Api handlers validate their input", "--paths", "apps/api")
        self.add("Old copy stays frozen", "--paths", "apps/web-old")
        part = self.entries_part(self.start(cwd=os.path.join(self.root, "apps", "web", "src")))
        self.assertIn("design tokens", part)
        self.assertNotIn("validate", part)
        self.assertNotIn("frozen", part)
        self.assertIn("2 more apply", part)

    def test_a_new_start_shows_them_again(self):
        self.add("We use pnpm, never npm")
        self.add("Web components use the design tokens", "--paths", "apps/web")
        self.start()
        self.assertIn("design tokens", self.edit(os.path.join(self.root, "apps/web/src/a.ts")))
        self.assertIn("pnpm", self.start(source="compact"))
        self.assertIn("design tokens", self.edit(os.path.join(self.root, "apps/web/src/a.ts")))

    def test_bad_input(self):
        self.write(".once/entries/bad.md", "\x00 not an entry")
        self.write(".once/entries/odd.md", '---\nwhat: "odd one"\npaths: "not a list"\ntask: 5\nwhen: 7\n---\n')
        for data in ({}, {"cwd": "/no/such/folder"}, {"session_id": 5}, {"source": None}):
            hooks.dispatch("SessionStart", data)
        self.start()
        self.assertIsNone(deliver.on_session_start(None))


class OnPrompt(DeliverCase):
    def test_the_date_and_the_person(self):
        text = self.say("add a login page")
        self.assertIn("2026-12-08", text)
        self.assertIn("Rana", text)
        self.assertEqual(len(text.splitlines()), 1)
        self.assertLess(len(text), 200)
        self.assertNotIn("@", text)

    def test_plan_mode_asks_for_the_line_as_text(self):
        self.assertIn("line of its own", self.say("plan the login page", permission_mode="plan"))

    def test_a_task_notification_gets_nothing(self):
        self.add("Web components use the design tokens", "--paths", "apps/web")
        self.assertEqual(self.say("<task-notification>apps/web/src/a.ts done</task-notification>"), "")
        self.assertEqual(self.delivered(), [])

    def test_a_named_path_brings_its_rule_once(self):
        a = self.add("Web components use the design tokens", "--paths", "apps/web", "--who", "Dana")
        self.start()
        for prompt in ("fix the button in apps/web/src/a.ts please",):
            text = self.say(prompt)
            self.assertIn("design tokens", text)
            self.assertIn("Dana", text)
            self.assertIn("because of web", text)
        self.assertEqual(self.delivered(), [a])
        self.assertNotIn("design tokens", self.say("now also apps/web/src/b.ts"))

    def test_the_forms_a_path_takes_in_a_message(self):
        forms = ("look at `apps/web/src/a.ts`.", "see @apps/web/src/a.ts, then stop", "(apps/web)",
                 "open %s" % os.path.join("{root}", "apps/web/src/a.ts"), "new file apps/web/src/new/thing.ts",
                 "everything in apps/web/**/*.ts", "\"apps/web/src\":", "./apps/web/src/a.ts")
        self.add("Web components use the design tokens", "--paths", "apps/web")
        for n, form in enumerate(forms):
            text = self.say(form.replace("{root}", self.root), session_id="f%d" % n)
            self.assertIn("design tokens", text, form)

    def test_similar_folders_and_other_paths_do_not(self):
        self.add("Web components use the design tokens", "--paths", "apps/web")
        self.add("Generated api types are never edited by hand", "--paths", "apps/api/src/gen")
        for prompt in ("fix apps/web-old/src/a.ts", "edit packages/ui/src/gen/types.ts", "the old site is slow",
                       "see https://example.invalid/apps/web/src/a.ts", "apps/webinar and/or apps", "update README.md",
                       "open ~/notes/apps/web/a.ts and /etc/apps/web"):
            text = self.say(prompt)
            self.assertNotIn("design tokens", text, prompt)
            self.assertNotIn("Generated", text, prompt)
        self.assertEqual(self.delivered(), [])

    def test_task_words_in_the_message(self):
        self.add("Squash before you merge", "--task", "commit")
        self.assertNotIn("Squash", self.say("write the login page"))
        self.assertIn("Squash", self.say("ok, commit this now"))
        self.assertNotIn("Squash", self.say("commit again"))

    def test_a_folder_rule_with_a_task_stays_out_when_other_paths_are_named(self):
        self.add("Api migrations go through the review script", "--paths", "apps/api", "--task", "migration")
        self.assertNotIn("review script", self.say("write a migration for apps/web/src/a.ts"))
        self.assertIn("review script", self.say("write a migration for the invoices table"))

    def test_a_subfolder_session_resolves_paths_from_where_it_is(self):
        self.add("Web components use the design tokens", "--paths", "apps/web")
        self.add("Api handlers validate their input", "--paths", "apps/api")
        cwd = os.path.join(self.root, "apps", "web")
        text = self.say("change src/a.ts", cwd=cwd)
        self.assertIn("design tokens", text)
        self.assertNotIn("validate", text)
        self.assertIn("validate", self.say("and apps/api/src/gen/types.ts too", cwd=cwd))

    def test_many_matches_respect_the_room(self):
        for n in range(200):
            store.add(self.root, store.new_entry(what="قاعدة الويب %d 🙂 for the web folder" % n, why="x" * 80, who="Rana",
                                                 when="2026-12-08", paths=["apps/web"], scope="paths apps/web"))
        text = self.say("fix apps/web/src/a.ts")
        self.assertLessEqual(hooks.u16len(text), hooks.CONTEXT_LIMIT)
        shown = self.delivered()
        self.assertTrue(0 < len(shown) < 200)
        self.assertIn("(%d more not shown. " % (200 - len(shown)), text)
        self.assertEqual(text.count("\n- "), len(shown))
        second = self.say("fix apps/web/src/a.ts again")
        self.assertTrue(set(self.delivered()) > set(shown))
        for entry_id in shown:
            self.assertNotIn(entry_id + ":", second)

    def test_bad_input(self):
        self.add("Web components use the design tokens", "--paths", "apps/web")
        for prompt in (None, 5, [], "", "\x00", "/" * 5000, "a/" * 5000, "~" * 300, "../../../etc/passwd", "~root/x",
                       "apps/web/" + "x" * 5000, " ".join(["apps/web/x%d" % n for n in range(2000)]), "\ud800/apps"):
            hooks.dispatch("UserPromptSubmit", {"prompt": prompt, "cwd": self.root, "session_id": "bad"})
        self.assertIsNone(deliver.on_prompt(None))
        self.assertIsNone(deliver.on_prompt(hooks.Ctx("UserPromptSubmit", {})))


class OnPreTool(DeliverCase):
    def setUp(self):
        super().setUp()
        self.web = self.add("Web components use the design tokens", "--paths", "apps/web", "--who", "Dana")
        self.gen = self.add("Generated api types are never edited by hand", "--paths", "apps/api/src/gen")
        self.commit = self.add("Squash before you merge", "--task", "commit")
        self.whole = self.add("We use pnpm, never npm")
        self.start()

    def test_an_edit_in_the_folder(self):
        text = self.edit(os.path.join(self.root, "apps/web/src/new.ts"), tool="Write")
        self.assertIn("design tokens", text)
        self.assertIn("Dana", text)
        self.assertNotIn("Generated", text)
        self.assertNotIn("pnpm", text)
        self.assertIn(self.web, self.delivered())

    def test_every_file_tool_and_a_relative_path(self):
        for n, tool in enumerate(("Edit", "Write", "MultiEdit")):
            self.assertIn("design tokens", self.edit("apps/web/src/a.ts", tool=tool, session_id="t%d" % n), tool)
        answer = self.fire("PreToolUse", tool_name="NotebookEdit", session_id="nb",
                           tool_input={"notebook_path": os.path.join(self.root, "apps/web/x.ipynb")})
        self.assertIn("design tokens", self.context(answer))
        self.assertEqual(self.edit("apps/web/src/a.ts", tool="Read", session_id="r"), "")

    def test_once_per_session(self):
        path = os.path.join(self.root, "apps/web/src/a.ts")
        self.assertIn("design tokens", self.edit(path))
        self.assertEqual(self.edit(path), "")
        self.assertEqual(self.bash("cat apps/web/src/a.ts"), "")
        self.assertNotIn("design tokens", self.say("more work in apps/web/src/a.ts"))
        self.assertIn("design tokens", self.edit(path, session_id="s2"))

    def test_similar_folders_get_nothing(self):
        for rel in ("apps/web-old/src/a.ts", "packages/ui/src/gen/types.ts", "apps/api/src/handlers.ts", "README.md"):
            self.assertEqual(self.edit(os.path.join(self.root, rel)), "", rel)
        self.assertEqual(self.bash("cat apps/web-old/src/a.ts && ls packages/ui/src/gen"), "")
        self.assertEqual(self.delivered(), [self.whole])

    def test_a_path_outside_the_project(self):
        for path in (os.path.join(os.path.expanduser("~"), ".claude", "plans", "apps", "web", "plan.md"),
                     "/apps/web/src/a.ts", os.path.join(self.base, "apps", "web", "a.ts"), "~/apps/web/a.ts",
                     os.path.join(self.root, "..", "apps", "web", "a.ts"), "../../apps/web/a.ts"):
            self.assertEqual(self.edit(path, tool="Write"), "", path)
        self.assertEqual(self.bash("cat /apps/web/src/a.ts ~/apps/web/a.ts ../apps/web"), "")

    def test_a_shell_command_that_names_a_path(self):
        for n, command in enumerate((
            "cat apps/web/src/a.ts", "sed -i s/a/b/ ./apps/web/src/a.ts", "echo hi > apps/web/src/out.txt",
            "pnpm --filter=apps/web test", "ls '%s'" % os.path.join(self.root, "apps/web"),
            "true && (cd apps && ls web/src)", "git -C apps/web status", "OUT=apps/web/dist make",
        )):
            self.assertIn("design tokens", self.bash(command, session_id="c%d" % n), command)

    def test_cd_into_a_folder(self):
        text = self.bash("cd apps/web && pnpm test")
        self.assertIn("design tokens", text)
        self.assertNotIn("Generated", text)
        text = self.bash("cd apps/api && cat src/gen/types.ts")
        self.assertIn("Generated", text)
        self.assertEqual(self.bash("cd apps/web-old && pnpm test"), "")

    def test_a_command_run_from_a_subfolder(self):
        cwd = os.path.join(self.root, "apps", "api")
        self.assertIn("Generated", self.bash("cat src/gen/types.ts", cwd=cwd, session_id="x1"))
        self.assertEqual(self.bash("ls", cwd=os.path.join(self.root, "apps", "web-old"), session_id="x2"), "")
        self.assertIn("design tokens", self.bash("ls", cwd=os.path.join(self.root, "apps", "web", "src"), session_id="x3"))
        self.assertIn("design tokens", self.bash("cat ../web/src/a.ts", cwd=cwd, session_id="x4"))
        self.assertIn("design tokens", self.edit("../web/src/a.ts", cwd=cwd, session_id="x5"))

    def test_a_task_word_at_its_moment(self):
        self.assertEqual(self.bash("git status"), "")
        self.assertEqual(self.bash('echo "time to commit"'), "")
        self.assertEqual(self.bash("git log --grep='commit'"), "")
        text = self.bash('git add -A && git commit -m "fix the button"')
        self.assertIn("Squash", text)
        self.assertNotIn("design tokens", text)
        self.assertEqual(self.bash("git commit --amend"), "")

    def test_inside_a_subagent_once_per_agent(self):
        path = os.path.join(self.root, "apps/web/src/a.ts")
        self.assertIn("design tokens", self.edit(path))
        self.assertIn("design tokens", self.edit(path, agent_id="a1", agent_type="general-purpose"))
        self.assertEqual(self.edit(path, agent_id="a1", agent_type="general-purpose"), "")
        self.assertIn("design tokens", self.edit(path, agent_id="a2"))
        self.assertEqual(self.edit(path), "")
        self.assertEqual(sorted(self.delivered()), sorted([self.web, self.whole]))

    def test_the_plugins_own_command_gets_no_reminder_and_sets_the_flag(self):
        self.fire("UserPromptSubmit", prompt="what did we decide about commits.")
        answer = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": "once list"})
        self.assertEqual(answer["hookSpecificOutput"].get("permissionDecision"), "allow")
        self.assertNotIn("additionalContext", answer["hookSpecificOutput"])
        self.assertTrue(state.turn(state.session(self.root, "s1")).get("read_store"))
        self.assertEqual(self.bash('once add "Always commit small" --why "x" --task commit'), "")

    def test_read_store_is_not_set_from_a_subagent_or_another_command(self):
        self.fire("UserPromptSubmit", prompt="carry on")
        self.bash("once list", agent_id="a1")
        self.bash("git list && echo once show")
        self.assertFalse(state.turn(state.session(self.root, "s1")).get("read_store"))
        self.bash("git status && once show %s" % self.web)
        self.assertTrue(state.turn(state.session(self.root, "s1")).get("read_store"))

    def test_an_ended_scoped_entry_is_not_delivered(self):
        cli.run(["end", self.web], self.root)
        cli.run(["forget", self.commit], self.root)
        self.assertEqual(self.edit(os.path.join(self.root, "apps/web/src/a.ts")), "")
        self.assertEqual(self.bash("git commit -m x"), "")

    def test_no_room_means_nothing_is_recorded(self):
        ctx = hooks.Ctx("PreToolUse", {"cwd": self.root, "session_id": "s1", "tool_name": "Edit",
                                       "tool_input": {"file_path": "apps/web/src/a.ts"}})
        ctx.context_used = hooks.CONTEXT_LIMIT - 30
        self.assertIsNone(deliver.on_pre_tool(ctx))
        self.assertNotIn(self.web, ctx.st.get("delivered", []))
        ctx.context_used = 0
        self.assertIn("design tokens", deliver.on_pre_tool(ctx)["context"])

    def test_it_is_fast_with_a_full_store(self):
        for n in range(300):
            store.add(self.root, store.new_entry(what="Rule %d for folder %d" % (n, n), who="Rana", when="2026-12-08",
                                                 paths=["pkg%d/**" % n], task=["task%d" % n]))
        started = time.time()
        self.bash("cd apps/web && cat " + " ".join("src/file%d.ts" % n for n in range(200)), session_id="fast")
        self.assertLess(time.time() - started, 1.5)

    def test_bad_input(self):
        for tool_input in (None, "x", {}, {"file_path": None}, {"file_path": 5}, {"file_path": ""}, {"file_path": "\x00"},
                           {"file_path": "a/" * 3000}, {"command": None}, {"command": 5}, {"command": ""},
                           {"command": "cd"}, {"command": "cd 'unclosed && cat apps/web"}, {"command": "cd ~nobody/x; cd /; cd .."},
                           {"command": "\x00 apps/web"}, {"command": "$(cat apps/web/src/a.ts) `x` ${Y}"},
                           {"command": "cat " + "apps/web/x " * 5000}, {"command": "cd " + "../" * 400}):
            for tool in ("Bash", "Edit", "Write", "NotebookEdit", "Task", "", None):
                hooks.dispatch("PreToolUse", {"tool_name": tool, "tool_input": tool_input, "cwd": self.root,
                                              "session_id": "bad"})
        self.assertIsNone(deliver.on_pre_tool(None))
        self.assertIsNone(deliver.on_pre_tool(hooks.Ctx("PreToolUse", {})))
        self.assertIsNone(deliver.on_pre_tool(hooks.Ctx("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "ls"},
                                                                       "cwd": "/no/such/folder"})))


class SubagentStart(DeliverCase):
    """A subagent gets the project's rules when it starts, and nothing that asks it to record."""

    ASKS = ("once add", "once strike", "say who decided", "before you answer", "# once: this project's memory",
            "once doc", "--why")

    def sub(self, agent="a1", **data):
        return self.context(self.fire("SubagentStart", agent_id=agent, agent_type="general-purpose", **data))

    def delivered_sub(self, session="s1"):
        return state.session(self.root, session).get("delivered_sub", [])

    def blocking(self, what, allowed="", **fields):
        entry = store.new_entry(what=what, why="it broke production", who="Dana", when="2026-12-01",
                                state="blocking", allowed=allowed, **fields)
        store.add(self.root, entry)
        return entry["id"]

    def test_no_project_rules_means_nothing_is_injected(self):
        self.assertEqual(self.fire("SubagentStart", agent_id="a1", agent_type="general-purpose"), {})
        self.add("Use design tokens in the web app", "--paths", "apps/web")  # a folder rule is not project wide
        self.assertEqual(self.sub(), "")
        self.assertEqual(self.delivered_sub(), [])

    def test_three_project_rules_in_the_start_format(self):
        ids = [self.add("Status fields stay text columns", "--who", "Dana"),
               self.add("Every list endpoint uses cursor pagination"),
               self.add("Errors are returned as problem+json")]
        scoped = self.add("Use design tokens in the web app", "--paths", "apps/web")
        main = self.start()
        text = self.sub()
        self.assertTrue(text.startswith("## Entries"))
        for line in self.entries_part(main).strip().splitlines():
            if line.startswith("- "):
                self.assertIn(line, text)  # the very line the main session got
        for entry_id in ids:
            self.assertIn("- %s: " % entry_id, text)
        self.assertIn("Dana", text)
        self.assertIn("why: because of status", text)
        self.assertNotIn(scoped, text)
        self.assertLessEqual(deliver.u16len(text), deliver.SUB_ROOM)
        self.assertEqual(sorted(self.delivered_sub()), sorted("a1:%s" % i for i in ids))

    def test_a_lesson_is_included(self):
        lesson = self.add("Run scripts/db-up before the tests", "--kind", "lesson", "--paths", "db")
        self.assertIn(lesson, self.sub())

    def test_forty_rules_stay_under_the_limit_and_the_rest_come_at_a_matching_tool_call(self):
        topics = ["pagination", "logging", "retries", "caching", "naming", "timeouts", "fixtures", "indexes"]
        ids = []
        for n in range(40):
            ids.append(self.add("Rule %02d: handle %s%02d the agreed way in every service" % (n, topics[n % 8], n)))
        text = self.sub()
        self.assertLessEqual(deliver.u16len(text), deliver.SUB_ROOM)
        shown = [i for i in ids if "- %s: " % i in text]
        self.assertTrue(0 < len(shown) < 40)
        self.assertIn("(%d more not shown." % (40 - len(shown)), text)
        self.assertEqual(sorted(self.delivered_sub()), sorted("a1:%s" % i for i in shown))
        # One that did not fit is injected on the first tool call that is about it, and only once.
        missing = [i for i in ids if i not in shown]
        number = ids.index(missing[0])
        word = "%s%02d" % (topics[number % 8], number)
        got = self.bash("grep -r %s ." % word, agent_id="a1")
        self.assertIn("- %s: " % missing[0], got)
        self.assertNotIn("say who decided", got)
        self.assertEqual(self.bash("grep -r %s ." % word, agent_id="a1"), "")
        # A call about nothing kept brings nothing.
        self.assertEqual(self.bash("ls", agent_id="a1"), "")

    def test_ended_replaced_and_forgotten_rules_are_not_injected(self):
        live = self.add("Every list endpoint uses cursor pagination")
        ended = self.add("Freeze the pricing page")
        gone = self.add("Deploy only on Tuesdays")
        cli.run(["end", ended, "--why", "the redesign merged"], self.root)
        cli.run(["forget", gone], self.root)
        text = self.sub()
        self.assertIn(live, text)
        for word in (ended, gone, "pricing", "Tuesdays"):
            self.assertNotIn(word, text)

    def test_a_masked_secret_stays_masked(self):
        canary = "".join(["hunter7", "-", "Zeta", "Q9"])
        self.write(".env", "DB_PASSWORD=%s\n" % canary)
        import secretscan
        secretscan.clear_cache()
        code, out = cli.run(["add", "The staging database password is %s for now" % canary, "--why", "said so",
                             "--keep-both", "--not-a-secret"], self.root)
        kept = self.add("Log in to staging with [secret:DB_PASSWORD]")
        # A value put into a store file by hand, after the scan.
        folder = os.path.join(self.root, ".once", "entries")
        name = [n for n in os.listdir(folder) if n.startswith(kept)][0]
        with open(os.path.join(folder, name), "a", encoding="utf-8") as f:
            f.write("\n")
        path = os.path.join(folder, name)
        with open(path, "r", encoding="utf-8") as f:
            body = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(body.replace("[secret:DB_PASSWORD]", canary, 1))
        text = self.sub()
        self.assertNotIn(canary, text)
        self.assertNotIn(canary, self.bash("psql staging", agent_id="a1"))
        self.assertNotIn(canary, self.kept_text().replace(body.replace("[secret:DB_PASSWORD]", canary, 1), ""))

    def test_blocking_rules_come_first_with_the_allowed_way(self):
        for n in range(6):
            self.add("Newer rule %d about naming things" % n, "--when", "2026-12-0%d" % (n + 2))
        block = self.blocking("Never edit an applied migration", allowed="add a new migration file",
                              paths=["db/migrations"], block_paths=["db/migrations/1.sql"])
        bare = self.blocking("Never force-push to main")
        text = self.sub()
        lines = [l for l in text.splitlines() if l.startswith("- ")]
        self.assertEqual(sorted(l.split(":", 1)[0][2:] for l in lines[:2]), sorted([block, bare]))
        first = [l for l in lines if l.startswith("- %s:" % block)][0]
        self.assertIn("denied", first)
        self.assertIn("Instead: add a new migration file", first)
        self.assertIn("Instead: not stated", [l for l in lines if l.startswith("- %s:" % bare)][0])
        self.assertNotIn("Instead:", lines[2])

    def test_blocking_rules_win_the_room_over_forty_others(self):
        for n in range(40):
            self.add("Rule %02d: handle topic%02d the agreed way in every service" % (n, n), "--when", "2026-12-08")
        block = self.blocking("Never edit an applied migration", allowed="add a new migration file")
        text = self.sub()
        self.assertTrue(text.splitlines()[2].startswith("- %s:" % block))
        self.assertLessEqual(deliver.u16len(text), deliver.SUB_ROOM)

    def test_delivery_is_tracked_per_subagent_and_apart_from_the_main_session(self):
        rule = self.add("Every list endpoint uses cursor pagination")
        self.assertIn(rule, self.sub("a1"))
        self.assertEqual(self.delivered(), [])            # the main session was not told
        self.assertIn(rule, self.sub("a2"))               # nor was another subagent
        self.assertEqual(sorted(self.delivered_sub()), ["a1:%s" % rule, "a2:%s" % rule])
        self.assertIn(rule, self.start())                 # and a start of the main session tells it
        self.assertEqual(self.delivered(), [rule])
        self.assertIn(rule, self.sub("a3"))               # told to the main session is not told to a subagent
        self.assertEqual(self.bash("grep -r pagination .", agent_id="a3"), "")

    def test_a_subagent_is_never_asked_to_record_name_or_learn(self):
        self.add("Every list endpoint uses cursor pagination")
        self.add("Use design tokens in the web app", "--paths", "apps/web")
        self.blocking("Never force-push to main", allowed="open a pull request")
        texts = [self.sub(),
                 self.edit(os.path.join(self.root, "apps/web/src/a.ts"), agent_id="a1")]
        self.assertTrue(all(texts))
        for text in texts:
            for ask in self.ASKS:
                self.assertNotIn(ask, text)
        # The stop net and the lesson request stay with the main session.
        self.fire("UserPromptSubmit", prompt="From now on we always use cursor pagination, never offset.")
        for event in ("Stop", "SubagentStop"):
            answer = self.fire(event, agent_id="a1", agent_type="general-purpose", stop_hook_active=False,
                               last_assistant_message="done")
            self.assertNotIn("decision", answer)
        import lessons as real_lessons
        ctx = hooks.Ctx("Stop", {"cwd": self.root, "session_id": "s1", "agent_id": "a1"})
        ctx.st.set("les_due", [{"h": "abc", "steps": ["scripts/db-up"]}])
        if hasattr(real_lessons, "stop_request"):
            self.assertIsNone(real_lessons.stop_request(ctx))

    def test_the_real_hook_file_registers_the_event(self):
        import json
        with open(os.path.join(hooks.PLUGIN_ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
            config = json.load(f)
        self.assertIn("SubagentStart", config["hooks"])
        self.assertIn("deliver:on_subagent_start", hooks.HANDLERS["SubagentStart"])
        self.assertNotIn("SubagentStop", config["hooks"])

    def test_the_recorded_payload(self):
        import json
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "hooks", "2.1.339", "sub",
                            "04-SubagentStart.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["cwd"] = self.root
        rule = self.add("Every list endpoint uses cursor pagination")
        answer = hooks.dispatch("SubagentStart", data)
        self.assertEqual(answer["hookSpecificOutput"]["hookEventName"], "SubagentStart")
        self.assertIn(rule, answer["hookSpecificOutput"]["additionalContext"])

    def test_bad_input(self):
        self.add("Every list endpoint uses cursor pagination")
        self.assertEqual(self.fire("SubagentStart"), {})                       # no agent id: not a subagent
        for agent in (None, "", 5, [], {}):
            hooks.dispatch("SubagentStart", {"agent_id": agent, "cwd": self.root, "session_id": "bad"})
        self.assertIsNone(deliver.on_subagent_start(None))
        self.assertIsNone(deliver.on_subagent_start(hooks.Ctx("SubagentStart", {})))
        ctx = hooks.Ctx("SubagentStart", {"cwd": self.root, "session_id": "s1", "agent_id": "a9"})
        ctx.context_used = hooks.CONTEXT_LIMIT - 30
        self.assertIsNone(deliver.on_subagent_start(ctx))
        self.assertEqual(ctx.st.get("delivered_sub", []), [])


if __name__ == "__main__":
    unittest.main()
