import json
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import ProjectCase
import cli
import expire
import facts
import hooks
import state
import store

TOLD = "ended on a fact"
INFO = "for information only"


class Base(ProjectCase):
    def rule(self, until="", text="Leave the pricing page alone", *more):
        args = ["add", text, "--why", "Dana's team is rewriting it", "--keep-both"] + list(more)
        if until:
            args += ["--until", until]
        now = os.environ.get("ONCE_NOW")
        os.environ["ONCE_NOW"] = "2025-01-01"   # made long ago, so a date in the past is a rule that has run out since
        try:
            code, out = cli.run(args, self.root)
        finally:
            os.environ["ONCE_NOW"] = now
        self.assertEqual(code, 0, out)
        return [e for e in store.load_all(self.root)[0] if e["what"] == text][-1]

    def ended(self, memory=None):
        entries, _ = store.load_all(self.root)
        return expire.evaluate_ends(self.root, entries, memory)

    def sha(self, ref="HEAD"):
        return subprocess.check_output(["git", "-C", self.root, "rev-parse", ref]).decode().strip()

    def commit(self, files, message="work"):
        for rel, content in files.items():
            self.write(rel, content)
            self.git("add", "--", rel)
        self.git("commit", "-q", "-m", message)

    def branch_with_work(self, name, commits=2):
        self.main = facts.branch(self.root)
        self.git("checkout", "-q", "-b", name)
        for n in range(commits):
            self.commit({"%s-%d.txt" % (name, n): "work %d\n" % n, "shared.txt": "base\n%s %d\n" % (name, n)},
                        "%s %d" % (name, n))
        self.git("checkout", "-q", self.main)


class Branch(Base):
    TRACKED = {"shared.txt": "base\n", "other.txt": "one\n"}

    def test_merge_commit_ends_the_rule_and_names_the_commit(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.assertEqual(self.ended(), [])
        self.git("merge", "-q", "--no-ff", "-m", "merge it", "redesign")
        (entry, evidence), = self.ended()
        self.assertEqual(entry["until"], "branch:redesign")
        self.assertIn("merge commit %s" % self.sha()[:7], evidence)

    def test_merge_seen_later_under_newer_commits(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.git("merge", "-q", "--no-ff", "-m", "merge it", "redesign")
        merge = self.sha()
        self.commit({"other.txt": "two\n"}, "later")
        (_, evidence), = self.ended()
        self.assertIn(merge[:7], evidence)

    def test_squash_merge_ends_the_rule(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.commit({"other.txt": "two\n"}, "main moved on")
        self.git("merge", "-q", "--squash", "redesign")
        self.git("commit", "-q", "-m", "redesign, squashed")
        squash = self.sha()
        self.commit({"other.txt": "three\n"}, "later")
        (_, evidence), = self.ended()
        self.assertIn("squash", evidence)
        self.assertIn(squash[:7], evidence)

    def test_squash_merge_then_the_same_file_changed_again(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.git("merge", "-q", "--squash", "redesign")
        self.git("commit", "-q", "-m", "redesign, squashed")
        self.commit({"redesign-0.txt": "work 0\nand more\n"}, "later, same file")
        self.assertEqual(len(self.ended()), 1)

    def test_rebase_merge_ends_the_rule(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.commit({"other.txt": "two\n"}, "main moved on")
        first, second = self.sha("redesign~1"), self.sha("redesign")
        self.git("cherry-pick", first, second)  # what a rebase merge leaves: new commits, same changes
        (_, evidence), = self.ended()
        self.assertIn("rebase", evidence)

    def test_half_of_the_branch_in_head_is_not_a_merge(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.git("cherry-pick", self.sha("redesign~1"))
        self.assertEqual(self.ended(), [])

    def test_fast_forward_needs_to_have_seen_the_branch_ahead(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        memory = {}
        self.assertEqual(self.ended(memory), [])
        self.git("merge", "-q", "--ff-only", "redesign")
        self.assertEqual(self.ended({}), [], "no evidence without the earlier look")
        (_, evidence), = self.ended(memory)
        self.assertIn("fast-forward", evidence)

    def test_not_merged_stays(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.commit({"other.txt": "two\n"}, "unrelated")
        self.assertEqual(self.ended(), [])

    def test_a_branch_that_only_exists_stays(self):
        self.rule("branch:redesign")
        self.git("branch", "redesign")
        memory = {}
        self.assertEqual(self.ended(memory), [])
        self.commit({"other.txt": "two\n"}, "main moves, the branch stays behind")
        self.assertEqual(self.ended(memory), [])

    def test_standing_on_the_branch_stays(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        memory = {}
        self.ended(memory)
        self.git("checkout", "-q", "redesign")
        self.assertEqual(self.ended(memory), [])
        self.git("checkout", "-q", "-b", "redesign-v2")
        self.assertEqual(self.ended(memory), [], "a branch stacked on it is not a merge")

    def test_near_miss_another_branch_merged(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.branch_with_work("redesign-header")
        self.git("merge", "-q", "--no-ff", "-m", "merge header", "redesign-header")
        self.assertEqual(self.ended(), [])
        self.rule("branch:header", "Another rule")
        self.assertEqual(self.ended(), [], "a part of a name is not the name")

    def test_branch_that_cannot_be_found_stays(self):
        self.rule("branch:redesign")
        self.assertEqual(self.ended(), [])

    def test_deleted_branch_with_no_evidence_stays(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        memory = {}
        self.assertEqual(self.ended(memory), [])
        self.git("branch", "-D", "redesign")
        self.assertEqual(self.ended(memory), [])
        self.assertEqual(self.ended({}), [])

    def test_deleted_after_a_merge_ends_only_with_a_tip_seen_before(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        memory = {}
        self.assertEqual(self.ended(memory), [])
        self.git("merge", "-q", "--no-ff", "-m", "merge it", "redesign")
        self.git("branch", "-d", "redesign")
        self.assertEqual(self.ended({}), [], "nothing to go on")
        (_, evidence), = self.ended(memory)
        self.assertIn("merge commit", evidence)

    def test_remote_branch_counts(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        tip = self.sha("redesign")
        self.git("remote", "add", "origin", os.path.join(self.base, "nowhere.git"))
        self.git("update-ref", "refs/remotes/origin/redesign", tip)
        self.git("branch", "-D", "redesign")
        self.assertEqual(self.ended(), [])
        self.git("merge", "-q", "--no-ff", "-m", "merge it", "origin/redesign")
        self.assertEqual(len(self.ended()), 1)

    def test_remote_ahead_of_a_merged_local_copy_stays(self):
        self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.git("merge", "-q", "--no-ff", "-m", "merge it", "redesign")
        self.git("checkout", "-q", "redesign")
        self.commit({"redesign-9.txt": "more\n"}, "more work")
        more = self.sha()
        self.git("checkout", "-q", self.main)
        self.git("remote", "add", "origin", os.path.join(self.base, "nowhere.git"))
        self.git("update-ref", "refs/remotes/origin/redesign", more)
        self.git("branch", "-f", "redesign", "HEAD^2")  # the local copy is the old, merged tip
        self.assertEqual(self.ended(), [])


class TagDateGone(Base):
    TRACKED = {"legacy/client.py": "x = 1\n"}

    def test_release_candidate_does_not_satisfy_the_exact_tag(self):
        self.rule("tag:v2.4.0")
        self.git("tag", "v2.4.0-rc1")
        self.git("tag", "v2.4.1")
        self.git("tag", "xv2.4.0")
        self.assertEqual(self.ended(), [])
        self.git("tag", "v2.4.0")
        (_, evidence), = self.ended()
        self.assertEqual(evidence, "tag v2.4.0 exists")

    def test_tag_glob(self):
        self.rule("tag:v2.4*")
        self.git("tag", "v2.3.9")
        self.git("tag", "v2.4.0-rc1")
        self.assertEqual(self.ended(), [])
        self.git("tag", "v2.4.1")
        (_, evidence), = self.ended()
        self.assertIn("v2.4.1", evidence)

    def test_tag_patterns_say_what_they_say(self):
        yes = [("v2.4.0", "v2.4.0"), ("v2.4", "v2.4.0"), ("v2.4.0", "v2.4"), ("v2.4.0-rc*", "v2.4.0-rc1"),
               ("v2.4.0-rc1", "v2.4.0-rc1"), ("release-*", "release-2026-12"), ("*-prod", "deploy-7-prod"),
               ("v2.*", "v2.5.0"), ("v?.0.0", "v3.0.0")]
        no = [("v2.4.0", "v2.4.0-rc1"), ("v2.4.0", "v2.4.0rc1"), ("v2.4", "v2.4.1"), ("v2.4", "v2.40"),
              ("v2.4*", "v2.4.0-beta.2"), ("v2.*", "v2.5.0.rc1"), ("v2.4.0", "V2.4.0"), ("v2.4.0", "release-v2.4.0"),
              ("", "v1"), ("v2.4.0", "")]
        for pattern, tag in yes:
            self.assertTrue(expire.tag_matches(pattern, tag), (pattern, tag))
        for pattern, tag in no:
            self.assertFalse(expire.tag_matches(pattern, tag), (pattern, tag))

    def test_date_holds_through_the_day_itself(self):
        self.rule("date:2026-12-12")
        for day in ("2026-12-08", "2026-12-12"):
            os.environ["ONCE_NOW"] = day
            self.assertEqual(self.ended(), [], day)
        os.environ["ONCE_NOW"] = "2026-12-13"
        (_, evidence), = self.ended()
        self.assertIn("2026-12-12", evidence)
        self.assertIn("2026-12-13", evidence)

    def test_gone_path(self):
        self.rule("gone:legacy/client.py")
        self.assertEqual(self.ended(), [])
        os.remove(os.path.join(self.root, "legacy/client.py"))
        (_, evidence), = self.ended()
        self.assertIn("legacy/client.py no longer exists", evidence)

    def test_gone_folder_after_a_commit(self):
        self.rule("gone:legacy")
        self.git("rm", "-q", "-r", "legacy")
        self.git("commit", "-q", "-m", "remove legacy")
        (_, evidence), = self.ended()
        self.assertIn(self.sha()[:7], evidence)

    def test_gone_path_that_never_existed_stays(self):
        self.rule("gone:legasy/client.py")
        self.assertEqual(self.ended({}), [])

    def test_gone_untracked_path_needs_to_have_been_seen(self):
        self.write("tmp/flag", "x")
        self.rule("gone:tmp/flag")
        memory = {}
        self.assertEqual(self.ended(memory), [])
        os.remove(os.path.join(self.root, "tmp/flag"))
        self.assertEqual(len(self.ended(memory)), 1)

    def test_said_and_no_condition_never_end(self):
        self.rule("said:legal signed off")
        self.rule("", "A rule with no end")
        os.environ["ONCE_NOW"] = "2099-01-01"
        self.git("tag", "legal")
        self.assertEqual(self.ended(), [])

    def test_ended_entries_and_bad_input_are_left_alone(self):
        entry = self.rule("date:2026-01-01")
        store.end(self.root, entry, "the person said so")
        self.assertEqual(self.ended(), [])
        self.assertEqual(expire.evaluate_ends(self.root, None), [])
        self.assertEqual(expire.evaluate_ends(self.root, [{}, {"state": "live", "until": 7}, {"state": "live", "until": "date:x"},
                                                          {"state": "live", "until": "branch:"}, "text"]), [])
        self.assertEqual(expire.evaluate_ends("/nonexistent-folder", [{"state": "live", "until": "branch:x"},
                                                                    {"state": "live", "until": "tag:x"},
                                                                    {"state": "live", "until": "gone:x"}]), [])


class Handlers(Base):
    TRACKED = {
        "apps/api/src/handlers/invoices.ts": "export const a = 1\n",
        "apps/api/src/handlers/credits.ts": "export const b = 2\n",
        "apps/web/index.ts": "export {}\n",
        "legacy/client.py": "x = 1\n",
    }

    def fire(self, event="UserPromptSubmit", session="s1", **data):
        data.setdefault("session_id", session)
        data.setdefault("cwd", self.root)
        if event == "UserPromptSubmit":
            data.setdefault("prompt", "carry on")
        return hooks.dispatch(event, data)

    def context(self, answer):
        return answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    def entry(self, part):
        return store.find(self.root, part)

    def test_tag_made_mid_session_ends_the_rule_and_is_said_once(self):
        entry = self.rule("tag:v2.4.0", "No dependency upgrades")
        self.assertNotIn(TOLD, self.context(self.fire("SessionStart")))
        self.git("tag", "v2.4.0-rc1")
        self.assertNotIn(TOLD, self.context(self.fire()))
        self.assertEqual(self.entry(entry["id"])["state"], "live")
        self.git("tag", "v2.4.0")
        answer = self.fire()
        text = self.context(answer)
        self.assertIn(TOLD, text)
        self.assertIn(entry["id"], text)
        self.assertIn("tag v2.4.0 exists", text)
        self.assertIn("tag v2.4.0 exists", answer.get("systemMessage", ""))
        after = self.entry(entry["id"])
        self.assertEqual(after["state"], "ended")
        self.assertIn("2026-12-08 ended: tag v2.4.0 exists", after["history"][-1])
        for answer in (self.fire(), self.fire("SessionStart", session="s2"), self.fire(session="s2")):
            self.assertNotIn(TOLD, self.context(answer))
            self.assertNotIn("tag v2.4.0", answer.get("systemMessage", ""))

    def test_merge_between_sessions_is_seen_at_session_start(self):
        entry = self.rule("branch:redesign")
        self.branch_with_work("redesign")
        self.fire("SessionStart")
        self.git("merge", "-q", "--no-ff", "-m", "merge it", "redesign")
        text = self.context(self.fire("SessionStart", session="s2"))
        self.assertIn(TOLD, text)
        self.assertIn("merge commit %s" % self.sha()[:7], text)
        self.assertEqual(self.entry(entry["id"])["state"], "ended")

    def test_date_passing_is_seen_with_no_git_change(self):
        entry = self.rule("date:2026-12-12", "Deploy freeze")
        self.fire()
        os.environ["ONCE_NOW"] = "2026-12-12"
        self.assertNotIn(TOLD, self.context(self.fire()))
        os.environ["ONCE_NOW"] = "2026-12-13"
        self.assertIn("the date 2026-12-12 passed", self.context(self.fire()))
        self.assertIn("2026-12-13 ended", self.entry(entry["id"])["history"][-1])

    def test_nothing_is_checked_when_nothing_changed(self):
        self.rule("tag:v9")
        self.fire()
        calls = []
        real = expire.evaluate_ends
        expire.evaluate_ends = lambda *a, **k: calls.append(1) or real(*a, **k)
        try:
            self.fire()
            self.fire("SessionStart", session="s2")
            self.assertEqual(calls, [])
            self.git("tag", "v8")
            self.fire()
            self.assertEqual(calls, [1])
            self.fire()
            self.assertEqual(calls, [1])
            self.rule("tag:v10", "A new rule is looked at once")
            self.fire()
            self.assertEqual(calls, [1, 1])
        finally:
            expire.evaluate_ends = real

    def test_silent_when_the_person_ended_it(self):
        entry = self.rule("tag:v2.4.0")
        self.fire()
        cli.run(["end", entry["id"], "--why", "shipped"], self.root)
        self.git("tag", "v2.4.0")
        answer = self.fire()
        self.assertNotIn(TOLD, self.context(answer))
        self.assertNotIn("v2.4.0", answer.get("systemMessage", ""))
        self.assertNotIn("tag v2.4.0 exists", " ".join(self.entry(entry["id"])["history"]))

    def test_a_blocking_entry_stops_blocking(self):
        entry = self.rule("tag:v2.4.0", "No deploys")
        entry["state"] = "blocking"
        entry["block_cmds"] = ["deploy"]
        store.save(self.root, entry, "blocking")
        self.fire()
        self.assertTrue(store.is_active(self.entry(entry["id"])))
        self.git("tag", "v2.4.0")
        self.assertIn(TOLD, self.context(self.fire()))
        after = self.entry(entry["id"])
        self.assertEqual(after["state"], "ended")
        self.assertFalse(store.is_active(after))

    def test_a_path_that_goes_away_is_seen_with_no_git_change(self):
        entry = self.rule("gone:legacy/client.py")
        self.fire()
        self.fire()
        os.remove(os.path.join(self.root, "legacy/client.py"))
        self.assertIn("legacy/client.py no longer exists", self.context(self.fire()))
        self.assertEqual(self.entry(entry["id"])["state"], "ended")

    def test_renamed_folder_is_reported_with_the_command_and_nothing_is_rewritten(self):
        entry = self.rule("", "Every handler validates its input", "--paths", "apps/api/src/handlers/**")
        self.assertNotIn(INFO, self.context(self.fire()))
        before = self.read(".once/entries/%s.md" % entry["id"])
        self.git("mv", "apps/api/src/handlers", "apps/api/src/routes")
        self.git("commit", "-q", "-m", "rename handlers to routes")
        answer = self.fire()
        text = self.context(answer)
        self.assertIn(INFO, text)
        self.assertIn("apps/api/src/handlers was renamed to apps/api/src/routes (commit %s)" % self.sha()[:7], text)
        self.assertIn("renamed", answer.get("systemMessage", ""))
        self.assertEqual(self.read(".once/entries/%s.md" % entry["id"]), before)
        line = [l for l in text.splitlines() if entry["id"] in l][0]
        command = line.split("So that the rule follows the folder: ", 1)[1]
        self.assertTrue(hooks.is_plain_once(command), command)
        code, out = cli.run_line(command, self.root)
        self.assertEqual(code, 0, out)
        active = [e for e in store.load_all(self.root)[0] if store.is_active(e)]
        self.assertEqual([e["paths"] for e in active], [["apps/api/src/routes/**"]])
        self.assertEqual(active[0]["what"], "Every handler validates its input")
        # said once
        self.commit({"apps/web/index.ts": "export const c = 3\n"}, "later")
        self.assertNotIn("was renamed", self.context(self.fire()))

    def test_gone_target_is_reported_as_stale(self):
        entry = self.rule("", "All auth calls go through the legacy client", "--paths", "legacy/**")
        self.fire()
        self.git("rm", "-q", "-r", "legacy")
        self.git("commit", "-q", "-m", "remove legacy")
        text = self.context(self.fire())
        self.assertIn(INFO, text)
        self.assertIn("legacy no longer exists", text)
        self.assertIn("once end %s --why" % entry["id"], text)
        self.assertEqual(self.entry(entry["id"])["state"], "live")

    def test_paths_that_exist_or_never_existed_are_not_reported(self):
        self.rule("", "Web rule", "--paths", "apps/web/**")
        self.rule("", "Future rule", "--paths", "apps/mobile/**")
        self.rule("", "Wide rule", "--paths", "**/*.sql")
        self.commit({"apps/web/index.ts": "export const c = 3\n"}, "later")
        self.assertNotIn(INFO, self.context(self.fire()))

    def test_bad_and_empty_input(self):
        for event in ("SessionStart", "UserPromptSubmit"):
            for data in ({}, None, [], "x", {"cwd": 5}, {"session_id": {"a": 1}, "prompt": None}):
                try:
                    hooks.dispatch(event, data)
                except Exception as err:  # the dispatcher's own limits are not this module's
                    self.assertNotIn("expire", repr(err))
        for event in ("SessionStart", "UserPromptSubmit"):
            ctx = hooks.Ctx(event, None)
            self.assertIsNone(expire.on_session_start(ctx))
            self.assertIsNone(expire.on_prompt(ctx))

    def test_direct_calls_and_a_broken_store_or_state(self):
        self.rule("date:2026-01-01", "Old freeze")
        self.write(".once/entries/bad.md", "not an entry")
        ctx = hooks.Ctx("SessionStart", {"cwd": self.root, "session_id": "s9"})
        ctx.proj.set("expire_mem", "garbage")
        ctx.proj.set("expire_told", {"not": "a list"})
        result = expire.on_session_start(ctx)
        self.assertIn(TOLD, result["context"])
        self.assertIn("notice", result)
        self.assertIsNone(expire.on_prompt(hooks.Ctx("UserPromptSubmit", {"cwd": self.root, "session_id": "s9"})))

    def test_no_room_left_says_nothing_but_still_ends(self):
        entry = self.rule("date:2026-01-01", "Old freeze")
        ctx = hooks.Ctx("UserPromptSubmit", {"cwd": self.root, "session_id": "s9"})
        ctx.context_used = hooks.CONTEXT_LIMIT
        result = expire.on_prompt(ctx)
        self.assertNotIn("context", result or {})
        self.assertEqual(self.entry(entry["id"])["state"], "ended")

    def test_state_holds_no_text(self):
        self.rule("branch:redesign", "Leave the pricing page alone", "--paths", "legacy/**")
        self.rule("gone:legacy/client.py", "Keep the legacy client")
        self.branch_with_work("redesign")
        self.fire()
        kept = ""
        for folder, _, files in os.walk(os.environ["ONCE_STATE_DIR"]):
            for name in files:
                with open(os.path.join(folder, name), "r", encoding="utf-8", errors="replace") as f:
                    kept += f.read()
        for word in ("pricing", "redesign", "legacy", "Dana"):
            self.assertNotIn(word, kept)


class NoGit(unittest.TestCase):
    def test_a_folder_with_no_git(self):
        base = os.path.realpath(tempfile.mkdtemp(prefix="once-test-"))
        old = dict(os.environ)
        try:
            os.environ["ONCE_STATE_DIR"] = os.path.join(base, "state")
            os.environ["ONCE_NOW"] = "2026-12-08"
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
            root = os.path.join(base, "proj")
            os.makedirs(root)
            _now = os.environ.get("ONCE_NOW")
            os.environ["ONCE_NOW"] = "2025-01-01"
            cli.run(["add", "Freeze", "--until", "date:2026-12-01"], root)
            if _now is None:
                os.environ.pop("ONCE_NOW", None)
            else:
                os.environ["ONCE_NOW"] = _now
            cli.run(["add", "Wait for the branch", "--until", "branch:redesign"], root)
            cli.run(["add", "Wait for the tag", "--until", "tag:v1"], root)
            ctx = hooks.Ctx("UserPromptSubmit", {"cwd": root, "session_id": "s"})
            result = expire.on_prompt(ctx)
            self.assertIn("the date 2026-12-01 passed", result["context"])
            states = sorted(e["state"] for e in store.load_all(root)[0])
            self.assertEqual(states, ["ended", "live", "live"])
        finally:
            os.environ.clear()
            os.environ.update(old)
            shutil.rmtree(base, ignore_errors=True)


class StaleLines(Base):
    TRACKED = {
        "CLAUDE.md": (
            "# Harbor\n"
            "\n"
            "- Run unit tests with `npm run test:unit`.\n"
            "- Lint with `pnpm lint` and build with `pnpm build`.\n"
            "- Handlers live in apps/api/src/handlers and are thin.\n"
            "- Make sure to read docs/never-there.md and/or ask.\n"
            "- Seed with `pnpm db:seed`, format with `make fmt`, release with `make release`.\n"
            "- See https://example.invalid/apps/api/gone for more. Install with `pnpm install`.\n"
            "\n"
            "```\n"
            "yarn typecheck\n"
            "npm run build\n"
            "```\n"
            "\n"
            "<work-log>\n"
            "<!-- DO NOT EDIT -->\n"
            "Run `npm run protected:thing` and look at apps/api/src/handlers.\n"
            "</work-log>\n"
        ),
        "package.json": json.dumps({"scripts": {"lint": "eslint .", "build": "tsc", "test": "vitest"}}),
        "apps/web/package.json": json.dumps({"scripts": {"typecheck": "tsc --noEmit"}}),
        "Makefile": "FLAGS := -x\n.PHONY: fmt\nfmt: deps\n\tgofmt -w .\ndeps:\n\ttrue\n",
        "apps/api/src/handlers/invoices.ts": "export const a = 1\n",
        "apps/api/CLAUDE.md": "Types are generated into src/gen, never edit them.\nHandlers: src/handlers\n",
        "apps/api/src/gen/types.ts": "export type T = 1\n",
        "docs/keep.md": "x\n",
    }

    def stale(self, rel="CLAUDE.md"):
        return expire.stale_lines(self.root, rel, self.read(rel))

    def test_scripts_and_targets_that_are_not_there(self):
        facts_found = sorted((f["n"], f["fact"]) for f in self.stale())
        self.assertEqual(facts_found, [
            (3, "it runs `npm run test:unit`, and no package.json in this project has a script test:unit"),
            (7, "it runs `make release`, and the Makefile has no target release"),
            (7, "it runs `pnpm db:seed`, and no package.json in this project has a script db:seed"),
        ])
        fix = [f["fix"] for f in self.stale() if f["n"] == 3][0]
        self.assertTrue(fix.startswith("once doc replace --file CLAUDE.md --old 'Run unit tests with `npm run test:unit`.' --new "))

    def test_renamed_and_removed_paths_in_lines(self):
        self.git("mv", "apps/api/src/handlers", "apps/api/src/routes")
        self.git("rm", "-q", "docs/keep.md")
        self.write("CLAUDE.md", self.read("CLAUDE.md") + "- Docs are in docs/keep.md\n")
        self.git("commit", "-q", "-m", "moves")
        found = {f["n"]: f for f in self.stale() if "test:unit" not in f["fact"] and "it runs" not in f["fact"]}
        self.assertEqual(sorted(found), [5, 19])
        self.assertIn("apps/api/src/handlers was renamed to apps/api/src/routes", found[5]["fact"])
        self.assertTrue(found[5]["fix"].endswith("--new 'Handlers live in apps/api/src/routes and are thin.'"), found[5]["fix"])
        self.assertIn("docs/keep.md no longer exists", found[19]["fact"])
        self.assertEqual(found[19]["fix"], "once doc remove --file CLAUDE.md --line 'Docs are in docs/keep.md'")
        sub = self.stale("apps/api/CLAUDE.md")
        self.assertEqual([f["n"] for f in sub], [2])
        self.assertTrue(sub[0]["fix"].endswith("--old 'Handlers: src/handlers' --new 'Handlers: src/routes'"), sub[0]["fix"])

    def test_reported_at_a_message_as_information_and_the_file_is_untouched(self):
        before = self.read("CLAUDE.md")
        answer = hooks.dispatch("UserPromptSubmit", {"session_id": "s1", "cwd": self.root, "prompt": "Run the unit tests."})
        text = answer.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertIn(INFO, text)
        self.assertIn("CLAUDE.md line 3", text)
        self.assertIn("once doc replace --file CLAUDE.md", text)
        self.assertIn("If the person says the line is outdated", text)
        self.assertNotIn("protected:thing", text)
        self.assertLessEqual(text.count("If the person says"), expire.MAX_STALE)
        self.assertEqual(self.read("CLAUDE.md"), before)
        again = hooks.dispatch("UserPromptSubmit", {"session_id": "s1", "cwd": self.root, "prompt": "And again."})
        self.assertNotIn("CLAUDE.md line 3", again.get("hookSpecificOutput", {}).get("additionalContext", ""))

    def test_an_unknown_makefile_or_package_says_nothing(self):
        self.write("Makefile", "include other.mk\nfmt:\n\ttrue\n")
        self.write("apps/web/package.json", "{ not json")
        self.assertEqual(self.stale(), [])


if __name__ == "__main__":
    unittest.main()
