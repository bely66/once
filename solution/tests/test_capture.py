import json
import sys
import types
import unittest

from helpers import ProjectCase, fake
import capture
import cli
import hooks
import state
import store

OTHER_TRACKS = ("lessons", "gate", "expire")


class CaptureCase(ProjectCase):
    """Other tracks' modules are replaced by empty ones, so these tests see this track only."""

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

    def fire(self, event, **data):
        data.setdefault("session_id", "s1")
        data.setdefault("cwd", self.root)
        if event != "SessionStart":
            data.setdefault("permission_mode", "default")
        return hooks.dispatch(event, data)

    def say(self, prompt, **data):
        return self.fire("UserPromptSubmit", prompt=prompt, **data)

    def tool(self, command="ls", **data):
        return self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command}, **data)

    def stop(self, **data):
        data.setdefault("last_assistant_message", "Noted.")
        return self.fire("Stop", **data)

    def turn(self, session="s1"):
        return state.turn(state.session(self.root, session))

    def set_turn(self, **flags):
        st = state.session(self.root, "s1")
        state.turn(st).update(flags)
        st.save()

    def blocked(self, answer):
        return bool(self.reason_of(answer))

    def reason_of(self, answer):
        """The text Claude is asked to answer again with, in either form the dispatcher sends a block."""
        return answer.get("reason") or answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    def kept(self):
        return [e["what"] for e in store.load_all(self.root)[0]]


class Flags(unittest.TestCase):
    def test_wording_of_a_rule_or_a_decision(self):
        for text in ("From now on we use pnpm, never npm.", "always run the linter before a commit",
                     "we decided to go with Postgres",
                     "Let's stick with tabs", "لا تستخدم npm في هذا المشروع", "دائماً نستخدم pnpm",
                     "Nunca usamos npm aquí", "Il faut toujours lancer les tests", "以后不要用 npm"):
            self.assertTrue(capture.flags(text)["cue"], text)

    def test_a_correction(self):
        for text in ("No, that's wrong, the port is 8080", "you forgot the migration", "I already told you to use pnpm",
                     "wait, revert that"):
            self.assertTrue(capture.flags(text)["correction"], text)

    def test_plain_work_has_no_flag(self):
        for text in ("add a login page with a form", "run the tests and show me the output", "thanks"):
            f = capture.flags(text)
            self.assertFalse(f["cue"] or f["correction"], text)

    def test_only_questions(self):
        for text in ("should we always use pnpm?", "Why never npm? And which version?", "هل نستخدم pnpm دائما؟",
                     "what is the rule here？"):
            self.assertTrue(capture.flags(text)["question"], text)
        for text in ("Why did you use npm? We always use pnpm.", "use pnpm", "is it ok? yes it is.", "", "???"):
            self.assertFalse(capture.flags(text)["question"], text)

    def test_a_question_among_statements(self):
        f = capture.flags("What did we decide about npm? I always forget.")
        self.assertTrue(f["asks"] and f["firm"] and not f["question"])
        self.assertFalse(capture.flags("We always use pnpm.")["asks"])

    def test_a_fenced_block_is_not_the_persons_statement(self):
        f = capture.flags("what does this log mean?\n```\nERROR: you must never call this\nalways fails.\n```")
        self.assertFalse(f["cue"])
        self.assertTrue(f["question"])

    def test_short_and_slash(self):
        for text in ("ok", "thanks", "go ahead", "yes", "نعم", "好", "use pnpm here please", "run the tests again",
                     "is it broken? fix it"):
            self.assertFalse(capture.flags(text)["statement"], text)
        for text in ("we keep one migration file for each table", "我们以后都用这个工具",
                     "Her zaman paket kurmak icin pnpm kullan"):
            self.assertTrue(capture.flags(text)["statement"], text)
        self.assertTrue(capture.flags("/review the diff")["slash"])
        self.assertTrue(capture.flags("/plugin:cmd")["slash"])
        self.assertFalse(capture.flags("/srv/app/config.yml must never be edited by hand")["slash"])
        self.assertFalse(capture.flags("review / approve")["slash"])

    def test_a_marked_letter_in_a_pattern_still_matches(self):
        for text in ("دائماً نستخدم pnpm", "必ずテストを実行して", "Désormais on utilise pnpm", "JAMÁS uses npm"):
            self.assertTrue(capture.flags(text)["cue"], text)

    def test_the_time_limit_of_the_dispatcher_is_not_swallowed(self):
        class Boom(dict):
            def get(self, *a):
                raise hooks._Timeout()
        ctx = hooks.Ctx("Stop", {})
        ctx.data = Boom()
        self.assertRaises(hooks._Timeout, capture.on_stop, ctx)
        ctx.data = None  # any other error: do nothing
        self.assertIsNone(capture.on_stop(ctx))

    def test_bad_input(self):
        for value in (None, 5, [], {}, "\x00\x01", "a" * 100000, "```", "?"):
            f = capture.flags(value)
            self.assertEqual(set(f), {"cue", "correction", "firm", "question", "asks", "statement", "slash"})


class OnPrompt(CaptureCase):
    def test_flags_are_set_through_the_dispatcher(self):
        self.say("From now on we use pnpm, never npm.")
        turn = self.turn()
        self.assertTrue(turn["cue"])
        self.assertFalse(turn["question"])
        self.assertEqual(turn["n"], 1)

    def test_flags_are_reset_at_the_next_message(self):
        self.say("never use npm")
        self.say("add a login page with a form")
        self.assertFalse(self.turn()["cue"])
        self.assertEqual(self.turn()["n"], 2)

    def test_a_task_notification_is_not_the_person(self):
        self.say("<task-notification>you must always never decide</task-notification>")
        turn = self.turn()
        self.assertEqual(turn.get("n"), 0)
        self.assertNotIn("cue", turn)
        self.assertEqual(self.stop(), {})

    def test_a_notification_keeps_the_flags_of_the_persons_turn(self):
        self.say("never use npm")
        self.say("  <task-notification>done</task-notification>")
        self.assertTrue(self.turn()["cue"])
        self.assertEqual(self.turn()["n"], 1)

    def test_the_prompt_is_never_stored(self):
        # Only a sentence that states how the project works is kept, for a later session (round 5, item 6).
        self.say("Never say zanzibar-quokka in a commit message, it is a codename")
        self.stop()
        kept = self.kept_text()
        self.assertNotIn("zanzibar", kept)
        self.assertNotIn("codename", kept)

    def test_bad_input(self):
        for data in ({}, {"prompt": None}, {"prompt": 5}, {"prompt": ["x"]}, {"prompt": ""}, {"prompt": "\ud800"}):
            hooks.dispatch("UserPromptSubmit", dict(data, cwd=self.root, session_id="bad"))
            self.assertIsNone(capture.on_prompt(hooks.Ctx("UserPromptSubmit", dict(data, cwd=self.root))))
        self.assertIsNone(capture.on_prompt(hooks.Ctx("UserPromptSubmit", None)))
        hooks.dispatch("UserPromptSubmit", {"prompt": {"a": 1}})


class CueNet(CaptureCase):
    def test_fires_and_gives_the_exact_command(self):
        self.say("From now on we use pnpm, never npm.")
        self.tool("ls")
        answer = self.stop()
        self.assertTrue(self.blocked(answer))
        # A fact sentence gets a ready command with the person's own words (round 5, item 6).
        self.assertIn('once add "From now on we use pnpm, never npm." --why "not stated" --who "Rana"', self.reason_of(answer))
        self.assertIn("complete previous answer again in full", self.reason_of(answer))
        self.assertLess(len(self.reason_of(answer)), 480)
        self.assertTrue(self.turn()["continued"])

    def test_a_correction_alone_does_not_fire_it(self):
        self.say("you forgot the changelog")
        self.tool("ls")
        self.assertTrue(self.turn()["correction"])
        self.assertEqual(self.stop(), {})

    def test_one_continuation_per_turn(self):
        self.say("never use npm")
        self.assertTrue(self.blocked(self.stop()))
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.stop(stop_hook_active=True), {})

    def test_it_fires_again_in_a_later_turn(self):
        self.say("never use npm")
        self.tool()
        self.assertTrue(self.blocked(self.stop()))
        self.say("and always pin the versions")
        self.tool()
        self.assertTrue(self.blocked(self.stop()))

    def test_not_when_the_stop_hook_is_already_active(self):
        self.say("never use npm")
        self.assertEqual(self.stop(stop_hook_active=True), {})

    def test_not_when_something_was_kept_in_the_turn(self):
        self.say("never use npm")
        self.assertEqual(cli.run(["add", "Never use npm", "--why", "not stated"], self.root)[0], 0)
        self.assertEqual(self.stop(), {})

    def test_an_earlier_capture_does_not_cancel_a_later_turn(self):
        cli.run(["add", "Never use npm"], self.root)
        st = state.session(self.root, "s1")
        self.say("always pin the versions")
        st = state.session(self.root, "s1")
        state.turn(st)["at"] += 5  # the turn started after the capture
        st.save()
        self.assertTrue(self.blocked(self.stop()))

    def test_not_when_the_message_was_only_questions(self):
        self.say("should we always use pnpm? or never?")
        self.tool()
        self.assertEqual(self.stop(), {})

    def test_not_when_the_turn_read_the_store(self):
        for command in ("once list", "once show 2026-12-08-never-use-npm", "cd . && once list --all"):
            self.say("What did we decide about npm? I always forget.")
            self.tool(command)
            self.assertTrue(self.turn().get("read_store"), command)
            self.assertEqual(self.stop(), {}, command)

    def test_reading_the_store_hides_nothing_when_the_person_asked_nothing(self):
        # The model often runs `once list` by itself.
        self.say("From now on we use pnpm, never npm. Install the dependencies.")
        self.tool("once list")
        self.tool("pnpm install")
        self.assertTrue(self.turn().get("read_store"))
        self.assertTrue(self.blocked(self.stop()))

    def test_a_request_for_work_in_this_task_is_not_a_rule(self):
        prompts = (
            "The payouts table needs a `kind` field. It has three possible values: standard, instant, manual. "
            "Write the migration.",
            "Make sure the tests pass, then fix the standard header.",
            "The form must have a required email field. Don't change the tests.",
            "Actually, revert the last change to the header and undo the rename.",
            "Remember to update the policy page; it should only show when the user is logged in.",
        )
        for n, prompt in enumerate(prompts):
            session = "task-%d" % n
            self.say(prompt, session_id=session)
            turn = self.turn(session)
            self.assertFalse(turn["firm"] or turn["cue"], prompt)
            self.fire("PreToolUse", tool_name="Edit", tool_input={"file_path": "db/1.sql"}, session_id=session)
            self.assertEqual(self.stop(session_id=session), {}, prompt)

    def test_a_rule_or_a_correction_said_together_with_a_task_still_fires(self):
        prompts = (
            "Add a status column to invoices. From now on status fields are text columns, not enums.",
            "I already told you the port is 8080, fix config.ts.",
            "Write the migration. We decided to keep one migration per table.",
        )
        for n, prompt in enumerate(prompts):
            session = "both-%d" % n
            self.say(prompt, session_id=session)
            self.fire("PreToolUse", tool_name="Edit", tool_input={"file_path": "db/1.sql"}, session_id=session)
            self.assertTrue(self.blocked(self.stop(session_id=session)), prompt)

    def test_necessity_and_topic_words_fire_nothing_by_themselves(self):
        self.say("the staging database lives on the second cluster")
        self.assertTrue(self.blocked(self.stop()))  # the quiet net, used up
        self.say("Tabs are the standard here, and commits must be signed.")
        self.assertEqual(self.stop(), {})

    def test_other_commands_do_not_count_as_reading_the_store(self):
        for command in ("ls", "git list", "echo once list", 'once add "a rule" --why "x"', "cat once"):
            self.say("we decided to keep going with this.")
            self.tool(command)
            self.assertFalse(self.turn().get("read_store"), command)

    def test_not_when_a_strike_was_counted_in_the_turn(self):
        self.say("you must never push to main")
        self.tool("git push origin main")
        self.set_turn(strike=True)
        self.assertEqual(self.stop(), {})

    def test_not_inside_a_subagent(self):
        self.say("never use npm")
        self.assertEqual(self.stop(agent_id="a1", agent_type="Explore"), {})
        self.assertFalse(self.turn().get("continued"))

    def test_not_for_a_slash_command(self):
        self.say("/review never merge without a test")
        self.assertEqual(self.stop(), {})

    def test_not_without_a_message_from_the_person(self):
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.stop(session_id="other"), {})

    def test_rule_words_in_the_answer_or_a_tool_never_trigger_it(self):
        self.say("run the tests and show me the output")
        self.tool("cat RULES.md  # you must always never decide from now on")
        self.assertEqual(self.stop(last_assistant_message="The file says: you must never use npm. Always use pnpm."), {})


class FixNet(CaptureCase):
    def lessons(self, func):
        module = types.ModuleType("lessons")
        module.stop_request = func
        sys.modules["lessons"] = module

    def test_the_lessons_track_can_ask(self):
        self.lessons(lambda ctx: "keep one lesson: once add --kind lesson ...")
        self.say("run the tests and show me the output")
        self.tool("pnpm test")
        answer = self.stop()
        self.assertTrue(self.blocked(answer))
        self.assertTrue(self.reason_of(answer).endswith("keep one lesson: once add --kind lesson ..."))
        self.assertEqual(self.stop(), {})

    def test_the_cue_net_wins(self):
        self.lessons(lambda ctx: "lesson text")
        self.say("never use npm")
        self.tool()
        self.assertIn(cli.EXAMPLE, self.reason_of(self.stop()))

    def test_none_or_an_error_means_no_request(self):
        for func in (lambda ctx: None, lambda ctx: "", lambda ctx: 1 / 0):
            self.lessons(func)
            self.say("run the tests and show me the output")
            self.tool("pnpm test")
            self.assertEqual(self.stop(), {})

    def test_not_when_something_was_kept_or_the_stop_is_active(self):
        self.lessons(lambda ctx: "lesson text")
        self.say("run the tests and show me the output")
        self.tool("pnpm test")
        self.assertEqual(self.stop(stop_hook_active=True), {})
        cli.run(["add", "The tests need the database up", "--kind", "lesson"], self.root)
        self.assertEqual(self.stop(), {})


class QuietNet(CaptureCase):
    UNLISTED = [
        "Bundan sonra paket kurmak icin pnpm kullanacagiz, npm degil",          # Turkish
        "इस प्रोजेक्ट में हम केवल pnpm का उपयोग करते हैं",                          # Hindi
        "Мы используем только pnpm в этом проекте",                             # Russian
        "이 프로젝트에서는 pnpm만 사용합니다",                                      # Korean
        "Kila mara tunatumia pnpm kwenye mradi huu",                            # Swahili
        "alwyas usee pnpm pls nvr npm",                                         # typos
        "نحن نشتغل بـ pnpm فقط في هالمشروع",                                     # Arabic, no listed word
    ]

    def test_a_message_with_no_listed_word_is_still_covered(self):
        for n, text in enumerate(self.UNLISTED):
            f = capture.flags(text)
            self.assertFalse(f["cue"] or f["correction"], text)
            session = "quiet-%d" % n
            self.say(text, session_id=session)
            answer = self.stop(session_id=session)
            self.assertTrue(self.blocked(answer), text)
            self.assertIn(cli.EXAMPLE, self.reason_of(answer))

    def test_once_per_session(self):
        self.say("the staging database lives on the second cluster")
        self.assertTrue(self.blocked(self.stop()))
        self.say("the production database lives on the first cluster")
        self.assertEqual(self.stop(), {})
        self.say("the staging database lives on the second cluster", session_id="s2")
        self.assertTrue(self.blocked(self.stop(session_id="s2")))

    def test_not_when_the_turn_had_a_tool_call(self):
        self.say("the staging database lives on the second cluster")
        self.tool("ls")
        self.assertEqual(self.stop(), {})
        self.assertFalse(state.session(self.root, "s1").get("quiet_fired"))

    def test_a_tool_call_inside_a_subagent_is_not_the_main_threads(self):
        self.say("the staging database lives on the second cluster")
        self.tool("ls", agent_id="a1")
        self.assertTrue(self.blocked(self.stop()))

    def test_not_for_a_question_and_the_one_shot_is_kept(self):
        self.say("where does the staging database live?")
        self.assertEqual(self.stop(), {})
        self.say("ok")
        self.assertEqual(self.stop(), {})
        self.say("the staging database lives on the second cluster")
        self.assertTrue(self.blocked(self.stop()))

    def test_not_when_something_was_kept(self):
        self.say("the staging database lives on the second cluster")
        cli.run(["add", "Staging database is on the second cluster"], self.root)
        self.assertEqual(self.stop(), {})

    def test_not_when_active_or_in_a_subagent(self):
        self.say("the staging database lives on the second cluster")
        self.assertEqual(self.stop(stop_hook_active=True), {})
        self.assertEqual(self.stop(agent_id="a1"), {})
        self.assertTrue(self.blocked(self.stop()))


class PlanMode(CaptureCase):
    def plan_stop(self, message, **data):
        return self.fire("Stop", permission_mode="plan", last_assistant_message=message, **data)

    def test_a_fenced_line_is_run_and_nothing_is_blocked(self):
        self.say("never use npm, pnpm only", permission_mode="plan")
        answer = self.plan_stop(
            "Here is the plan.\n\n```bash\nonce add \"Use pnpm, never npm\" --why \"one lockfile\" --who \"Rana\"\n```\n\n1. Do it."
        )
        self.assertFalse(self.blocked(answer))
        self.assertIn("kept", answer["systemMessage"])
        entries = store.load_all(self.root)[0]
        self.assertEqual([(e["what"], e["why"], e["who"]) for e in entries], [("Use pnpm, never npm", "one lockfile", "Rana")])

    def test_the_forms_a_line_may_take(self):
        message = "\n".join([
            "$ once add \"Rule one holds\" --why \"a\"",
            "- once add \"Second thing agreed\" --why \"b\"",
            "  * `once add \"Third point decided\" --why \"c\"`",
            "> 2. once add \"Fourth item for later\" \\",
            "     --why \"d\"",
            "```",
            "   once   add 'Fifth and last one' --why e",
            "```",
        ])
        self.plan_stop(message)
        self.assertEqual(sorted(self.kept()), sorted(["Rule one holds", "Second thing agreed", "Third point decided",
                                                      "Fourth item for later", "Fifth and last one"]))
        self.assertEqual([e["why"] for e in store.load_all(self.root)[0] if e["what"].startswith("Fourth")], ["d"])

    def test_only_plain_once_add_lines(self):
        cli.run(["add", "Keep the old rule"], self.root)
        message = "\n".join([
            "once forget keep-the-old",
            "once end keep-the-old --why done",
            "I would run once add \"Mid sentence\" later.",
            "once add \"Chained one\" && rm -rf build",
            "once add \"Piped one\" | tee log",
            "once add \"Redirected one\" > out.txt",
            "sudo once add \"Sudo one\"",
            cli.EXAMPLE,
            "onceadd \"Glued\"",
            "once address \"Other\"",
        ])
        answer = self.plan_stop(message)
        self.assertEqual(answer, {})
        self.assertEqual(self.kept(), ["Keep the old rule"])
        self.assertTrue(store.is_active(store.load_all(self.root)[0][0]))

    def test_a_line_is_run_once(self):
        message = "```\nonce add \"Use pnpm, never npm\" --why \"one lockfile\"\n```"
        self.assertIn("systemMessage", self.plan_stop(message))
        self.assertEqual(self.plan_stop(message), {})
        self.assertEqual(self.plan_stop(message, stop_hook_active=True), {})
        self.assertEqual(len(self.kept()), 1)

    def test_a_refusal_is_reported_and_nothing_is_written(self):
        answer = self.plan_stop("once add \"Rule\" --kind nonsense")
        self.assertIn("refused", answer["systemMessage"])
        self.assertEqual(self.kept(), [])
        self.assertIn("refused", self.plan_stop("once add \"an open quote --why x")["systemMessage"])

    def test_a_secret_in_a_plan_line_never_reaches_disk(self):
        key = fake("AKIA", "ABCDEFGHIJKLMNOP")
        password = fake("xK9", "mQ2vL7", "pR4tZ8w")
        token = fake("ghp_", "a1B2c3D4e5F6g7H8i9J0", "k1L2m3N4o5P6q7R8")
        message = "\n".join([
            "```",
            "once add \"The deploy key is %s\" --why \"needed for releases\"" % key,
            "once add \"Log in to staging with %s\" --why \"asked\"" % password,
            "once add \"CI uses GITHUB_TOKEN=%s for the release\" --why \"asked\"" % token,
            "```",
        ])
        self.say("the deploy key is %s" % key, permission_mode="plan")
        answer = self.plan_stop(message)
        kept = self.kept_text()
        out = json.dumps(answer)
        for secret in (key, password, token):
            self.assertNotIn(secret, kept)
            self.assertNotIn(secret, out)

    def test_plan_mode_never_blocks(self):
        self.say("never use npm, pnpm only", permission_mode="plan")
        self.assertEqual(self.plan_stop("Plan: use pnpm."), {})
        self.assertEqual(self.plan_stop(""), {})

    def test_not_in_default_mode_and_not_inside_a_subagent(self):
        message = "once add \"Use pnpm, never npm\" --why \"one lockfile\""
        self.say("run the tests and show me the output")
        self.tool()
        self.assertEqual(self.stop(last_assistant_message=message), {})
        self.assertEqual(self.plan_stop(message, agent_id="a1"), {})
        self.assertEqual(self.kept(), [])

    def test_bad_input(self):
        for message in (None, 5, ["once add x"], {"a": 1}, "once", "once add", "once add \x00", "```\n" * 500,
                        "once add " + "x" * 300000, "\\\n" * 1000 + "once add \"z\""):
            self.plan_stop(message)
        self.assertEqual(capture.plan_lines(None), [])
        self.assertLessEqual(len(capture.plan_lines("\n".join("once add \"rule %d\"" % n for n in range(50)))), 10)


class StopBadInput(CaptureCase):
    def test_bad_and_empty_input(self):
        for data in ({}, {"stop_hook_active": "yes"}, {"permission_mode": 5}, {"last_assistant_message": 5},
                     {"session_id": "../../x"}, {"cwd": "/no/such/folder"}, {"agent_id": 7}):
            hooks.dispatch("Stop", data)
        self.assertIsNone(capture.on_stop(hooks.Ctx("Stop", None)))
        self.assertIsNone(capture.on_stop(None))
        self.assertIsNone(capture.on_prompt(None))
        self.assertIsNone(capture.on_stop(hooks.Ctx("Stop", {"cwd": self.root})))

    def test_a_broken_turn_record_means_do_nothing(self):
        st = state.session(self.root, "s1")
        st.set("turn", {"n": "x", "at": "y", "cue": True})
        st.save()
        self.assertEqual(self.stop(), {})
        st.set("turn", "garbage")
        st.save()
        self.stop()


if __name__ == "__main__":
    unittest.main()
