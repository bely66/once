"""Corner cases found by hand in delivery and in the stop net (owner's cases 9 to 13)."""
import re

from test_capture import CaptureCase
from test_deliver import DeliverCase
import capture
import cli
import hooks
import protocol
import state
import store

ACK = "Understood, I will keep to that."
LONG_ANSWER = "Here is how it works.\n" + "\n".join("%d. A step of the explanation, with its detail." % n for n in range(40))


def long_text(n, size=600):
    """A rule text of exactly `size` characters, different for each n, ending in a marker."""
    head = "Rule %d: the nightly export job number %d writes its report to the shared drive" % (n, n)
    tail = " END-%d." % n
    filler = " and keeps one copy per day"
    body = head
    while len(body) + len(filler) + len(tail) <= size:
        body += filler
    return body + "." * (size - len(body) - len(tail)) + tail


class LeftOver(DeliverCase):
    """Case 9: a rule that did not fit in the start text is not lost."""

    def fill(self, count=30, size=230):
        ids = []
        for n in range(count):
            what = "Rule %d: module number %d keeps its public names stable" % (n, n)
            what += " and documents every change in the changelog of the module" * 4
            e = store.new_entry(what=what[:size], why="reason %d" % n, who="Rana", when="2026-%02d-%02d" % (1 + n // 28, 1 + n % 28))
            store.add(self.root, e)
            ids.append(e["id"])
        return ids

    def old_rule(self, what):
        e = store.new_entry(what=what, why="the auditors asked", who="Dana", when="2025-01-01")
        store.add(self.root, e)
        return e["id"]

    def test_a_rule_that_did_not_fit_stays_undelivered(self):
        old = self.old_rule("Invoices are exported through the ledger gateway, never straight from the database")
        ids = self.fill()
        part = self.entries_part(self.start())
        shown = self.delivered()
        self.assertTrue(0 < len(shown) < 31)
        self.assertNotIn(old, shown)
        self.assertNotIn("ledger gateway", part)
        self.assertIn("(%d more not shown" % (31 - len(shown)), part)
        self.assertIn(ids[-1], shown)  # the newest is in

    def test_it_comes_with_the_first_message_that_is_about_it(self):
        old = self.old_rule("Invoices are exported through the ledger gateway, never straight from the database")
        self.fill()
        self.start()
        text = self.say("please change how the invoices export works")
        self.assertIn("ledger gateway", text)
        self.assertIn("Dana", text)
        self.assertIn(old, self.delivered())
        self.assertNotIn("ledger gateway", self.say("and the invoices export again"))

    def test_it_comes_with_the_first_tool_call_that_is_about_it(self):
        old = self.old_rule("Invoices are exported through the ledger gateway, never straight from the database")
        self.fill(count=120)  # more than the first messages can carry
        self.start()
        self.assertNotIn(old, self.delivered())
        self.assertNotIn("ledger gateway", self.bash("git status"))
        self.assertIn("ledger gateway", self.bash("pnpm run export:invoices -- --dry"))
        self.assertIn(old, self.delivered())
        self.assertEqual(self.bash("pnpm run export:invoices"), "")

    def test_a_file_path_is_enough(self):
        self.old_rule("Invoices are exported through the ledger gateway, never straight from the database")
        self.fill(count=120)
        self.start()
        self.assertEqual(self.edit("README.md"), "")
        self.assertIn("ledger gateway", self.edit("apps/api/src/invoices/export.ts", tool="Write"))

    def test_a_tool_call_does_not_bring_the_unrelated_ones(self):
        self.old_rule("Invoices are exported through the ledger gateway, never straight from the database")
        self.fill(count=120)
        self.start()
        before = len(self.delivered())
        self.assertEqual(self.bash("ls -la"), "")
        self.assertEqual(self.edit("apps/web/src/a.ts"), "")
        self.assertEqual(len(self.delivered()), before)

    def test_the_rest_follows_on_the_next_messages_newest_first_and_never_twice(self):
        self.old_rule("Invoices are exported through the ledger gateway, never straight from the database")
        ids = self.fill(count=60)
        self.start()
        first = list(self.delivered())
        left = [i for i in ids if i not in first]
        self.assertTrue(left)
        seen = set(first)
        for n in range(8):
            text = self.say("carry on with step %d" % n)
            self.assertLessEqual(hooks.u16len(text), hooks.CONTEXT_LIMIT)
            now = set(self.delivered())
            for entry_id in now - seen:
                self.assertIn(entry_id + ":", text)
            for entry_id in seen:
                self.assertNotIn(entry_id + ":", text)
            if n == 0:
                new = [i for i in reversed(ids) if i in now - seen]
                self.assertEqual(new, [i for i in reversed(left)][: len(new)])  # the newest of the rest
            seen = now
        self.assertEqual(len(seen), 61)
        self.assertEqual(len(self.say("one more message").splitlines()), 1)

    def test_the_newest_rules_go_first_and_blocking_before_all(self):
        ids = self.fill(count=60)
        blocked = store.new_entry(what="Never push to the main branch", who="Rana", when="2024-01-01", state="blocking")
        store.add(self.root, blocked)
        part = self.entries_part(self.start())
        shown = self.delivered()
        self.assertIn(blocked["id"], shown)
        rest = [i for i in shown if i != blocked["id"]]
        self.assertEqual(sorted(rest), sorted(ids[-len(rest):]))  # exactly the newest ones
        order = [part.index(i + ":") for i in [blocked["id"]] + list(reversed(ids[-len(rest):]))]
        self.assertEqual(order, sorted(order))

    def test_a_subagent_gets_a_left_over_rule_at_its_tool_call(self):
        self.old_rule("Invoices are exported through the ledger gateway, never straight from the database")
        self.fill(count=120)
        self.start()
        self.assertIn("ledger gateway", self.bash("pnpm run export:invoices", agent_id="a1"))
        self.assertEqual(self.bash("pnpm run export:invoices", agent_id="a1"), "")

    def test_ended_left_over_rules_never_come(self):
        old = self.old_rule("Invoices are exported through the ledger gateway, never straight from the database")
        self.fill()
        self.start()
        cli.run(["forget", old], self.root)
        self.assertNotIn("ledger gateway", self.say("please change how the invoices export works"))


class StartTextSize(DeliverCase):
    """Case 10: the protocol text is never given up to fit more rules."""

    def fill(self, count, size):
        for n in range(count):
            what = long_text(n, size) if size else "Rule %d: keep module number %d tidy 🙂 قاعدة" % (n, n)
            store.add(self.root, store.new_entry(what=what, why="reason %d for it" % n, who="Rana",
                                                 when="2026-%02d-%02d" % (1 + n // 28 % 12, 1 + n % 28)))

    def check(self, count, size):
        self.fill(count, size)
        answer = self.fire("SessionStart", source="startup")
        text = self.context(answer)
        label = "%d rules of %d" % (count, size)
        self.assertIn(protocol.text().strip(), text, label)
        self.assertIn("## Entries", text, label)
        self.assertLessEqual(hooks.u16len(text), hooks.CONTEXT_LIMIT, label)
        shown = self.delivered()
        part = self.entries_part(text)
        self.assertTrue(shown, label)
        for entry_id in shown:
            self.assertIn(entry_id + ":", part, label)
        self.assertEqual(part.count("\n- "), len(shown), label)
        if len(shown) < count:
            self.assertIn("(%d more not shown" % (count - len(shown)), part, label)
        return part, shown

    def test_30_rules(self):
        self.check(30, 0)

    def test_60_rules(self):
        self.check(60, 0)

    def test_300_rules(self):
        self.check(300, 0)

    def test_30_long_rules(self):
        self.check(30, 600)

    def test_60_long_rules(self):
        self.check(60, 600)

    def test_300_long_rules(self):
        self.check(300, 600)

    def test_a_long_rule_is_shown_whole(self):
        # The start text has room for about 1,500 tokens in all, so not every long rule fits.
        # One that is shown is shown whole, never cut in the middle.
        part, shown = self.check(3, 600)
        self.assertGreaterEqual(len(shown), 1)
        whole = [n for n in range(3) if long_text(n) in part]
        self.assertEqual(len(whole), len(shown))

    def test_the_first_message_after_a_full_start_text_still_fits(self):
        self.fill(60, 600)
        self.start()
        before = len(self.delivered())
        for n in range(3):
            text = self.say("carry on with step %d" % n)
            self.assertLessEqual(hooks.u16len(text), hooks.CONTEXT_LIMIT)
            self.assertIn("2026-12-08", text.splitlines()[0])
        self.assertGreater(len(self.delivered()), before)

    def test_other_handlers_took_most_of_the_room(self):
        import deliver
        self.fill(30, 600)
        for used in (hooks.CONTEXT_LIMIT, hooks.CONTEXT_LIMIT - 1, hooks.CONTEXT_LIMIT - 40, hooks.CONTEXT_LIMIT - 300,
                     hooks.CONTEXT_LIMIT - 900):
            ctx = hooks.Ctx("SessionStart", {"cwd": self.root, "session_id": "tight"})
            ctx.context_used = used
            out = deliver.on_session_start(ctx)
            if out is not None:
                self.assertLessEqual(hooks.u16len(out["context"]), ctx.context_left())
                for entry_id in ctx.st.get("delivered"):
                    self.assertIn(entry_id + ":", out["context"])
            else:
                self.assertEqual(ctx.st.get("delivered"), [])


TASKS = ["run the tests again", "fix the test it broke", "actually rename it to utils"]
MORE_TASKS = [
    "no, use the other file", "wait, undo that", "rename it back", "wrong file, open the other", "try it once more",
    "hmm, revert the last change", "add a test for that", "make the button blue", "you missed the second file", "stop, the build is broken",
    "ok now push it", "remove the debug lines", "شغل الاختبارات مرة ثانية", "corrige le test", "テストをもう一度",
]
# Six words or more: only the tool calls, a long answer or a question back keep the quiet net away (a known limit).
LONGER_TASKS = [
    "wrong file, open the other one",
    "now do the same for the api", "that's not right, the port is 8080",
    "rename the helper module to utils and update every import that points at it",
    "No, that's wrong. The port is 8080, fix it in config.ts and restart the server",
    "the payouts table needs a kind field with three values, write the migration for it",
    "you forgot the changelog entry for this release, add it under the unreleased heading",
    "explain how the login flow works and which files are part of it, step by step please",
]
RULES = [
    "From now on we use pnpm",
    "From now on we use pnpm, never npm, because the lockfile must stay the same for everyone.",
    "We always squash before a merge; Dana wants one commit per change in the history.",
    "In apps/api we never edit the generated types by hand, they are rebuilt from the schema.",
    "Nobody deploys on Fridays until the release branch is merged.",
    "Add the column. From now on migrations are immutable once applied.",
    "Write the migration for it. We decided that status fields are text columns, not enums.",
    "I already told you to use pnpm, not npm.",
    "دائماً نستخدم pnpm في هذا المشروع وليس npm",
]


class StopNetCase(CaptureCase):
    def turn_with_tools(self, prompt, session, answer=ACK):
        self.say(prompt, session_id=session)
        self.fire("PreToolUse", tool_name="Bash", tool_input={"command": "pnpm test"}, session_id=session)
        self.fire("PreToolUse", tool_name="Edit", tool_input={"file_path": "src/a.ts"}, session_id=session)
        return self.fire("Stop", session_id=session, last_assistant_message=answer)

    def turn_without_tools(self, prompt, session, answer=ACK):
        self.say(prompt, session_id=session)
        return self.fire("Stop", session_id=session, last_assistant_message=answer)


class TaskRequests(StopNetCase):
    """Case 11: a request for work, or a correction of the work just done, is not a rule."""

    def test_the_three_prompts_in_a_turn_with_tool_calls(self):
        for n, prompt in enumerate(TASKS):
            self.assertEqual(self.turn_with_tools(prompt, "t%d" % n), {}, prompt)

    def test_the_three_prompts_in_a_turn_with_no_tool_call(self):
        for n, prompt in enumerate(TASKS):
            self.assertEqual(self.turn_without_tools(prompt, "n%d" % n), {}, prompt)

    def test_other_requests_and_corrections_with_tool_calls(self):
        for n, prompt in enumerate(MORE_TASKS + LONGER_TASKS):
            self.assertEqual(self.turn_with_tools(prompt, "mt%d" % n), {}, prompt)

    def test_other_requests_and_corrections_with_no_tool_call(self):
        for n, prompt in enumerate(MORE_TASKS):
            self.assertEqual(self.turn_without_tools(prompt, "mn%d" % n), {}, prompt)

    def test_a_longer_request_answered_at_length_or_with_a_question(self):
        for n, prompt in enumerate(LONGER_TASKS):
            self.assertEqual(self.turn_without_tools(prompt, "la%d" % n, answer=LONG_ANSWER), {}, prompt)
            self.assertEqual(self.turn_without_tools(prompt, "lq%d" % n, answer="Which file do you mean?"), {}, prompt)

    def test_the_correction_flag_alone_never_fires(self):
        for n, prompt in enumerate(("no, use the other file", "actually rename it to utils", "that's wrong", "you missed one")):
            self.say(prompt, session_id="c%d" % n)
            turn = state.turn(state.session(self.root, "c%d" % n))
            self.assertTrue(turn["correction"], prompt)
            self.assertFalse(turn["firm"], prompt)
            self.assertEqual(self.fire("Stop", session_id="c%d" % n, last_assistant_message=ACK), {}, prompt)

    def test_the_quiet_net_needs_a_statement_and_a_short_acknowledgement(self):
        said = "the staging database lives on the second cluster of the old provider"
        self.assertTrue(self.blocked(self.turn_without_tools(said, "q1")))
        self.assertEqual(self.turn_without_tools(said, "q2", answer=LONG_ANSWER), {})
        self.assertEqual(self.turn_without_tools(said, "q3", answer="Do you mean the EU cluster?"), {})
        self.assertEqual(self.turn_without_tools(said, "q4", answer=None), {})
        self.assertEqual(self.turn_without_tools(said, "q5", answer=""), {})
        self.assertEqual(self.turn_with_tools(said, "q6"), {})

    def test_at_most_two_firings_in_a_session(self):
        fired = 0
        for n in range(6):
            answer = self.turn_with_tools("From now on rule number %d holds: we always pin version %d" % (n, n), "cap")
            fired += 1 if self.blocked(answer) else 0
        self.assertEqual(fired, 2)
        self.assertTrue(self.blocked(self.turn_with_tools("From now on we use pnpm", "another-session")))

    def test_the_two_firings_are_shared_by_all_nets(self):
        import sys
        import types
        module = types.ModuleType("lessons")
        module.stop_request = lambda ctx: "keep one lesson: once add --kind lesson ..."
        sys.modules["lessons"] = module
        self.assertTrue(self.blocked(self.turn_without_tools("the staging database lives on the second cluster of the old provider", "mix")))
        self.assertTrue(self.blocked(self.turn_with_tools("run the tests again", "mix")))  # the fix net
        self.assertEqual(self.turn_with_tools("run the tests again", "mix"), {})
        self.assertEqual(self.turn_with_tools("From now on we use pnpm", "mix"), {})


class RealRules(StopNetCase):
    """Case 12: a rule that was not recorded still gets the question."""

    def test_in_a_turn_with_tool_calls(self):
        for n, prompt in enumerate(RULES):
            answer = self.turn_with_tools(prompt, "rt%d" % n)
            if not self.blocked(answer):
                # The same rule in other words, in a later session: the code kept it itself.
                self.assertTrue(store.load_all(self.root)[0], prompt)
                continue
            self.assertIn("once add ", self.reason_of(answer))   # the example, or the person's own sentence filled in

    def test_in_a_turn_with_no_tool_call(self):
        for n, prompt in enumerate(RULES):
            self.assertTrue(self.blocked(self.turn_without_tools(prompt, "rn%d" % n)), prompt)
            # Said again in another session and still not kept: asked again, or kept by the code itself.
            again = self.turn_without_tools(prompt, "rl%d" % n, answer=LONG_ANSWER)
            self.assertTrue(self.blocked(again) or store.load_all(self.root)[0], prompt)

    def test_not_when_it_was_recorded(self):
        self.say("From now on we use pnpm")
        cli.run(["add", "We use pnpm", "--why", "not stated"], self.root)
        self.assertEqual(self.fire("Stop", last_assistant_message=ACK), {})

    def test_a_rule_in_another_language_with_no_listed_word(self):
        for n, prompt in enumerate(("Bundan sonra paket kurmak icin pnpm kullanacagiz, npm degil",
                                    "이 프로젝트에서는 pnpm만 사용합니다", "Мы используем только pnpm в этом проекте")):
            self.assertTrue(self.blocked(self.turn_without_tools(prompt, "ol%d" % n)), prompt)


class ReasonText(StopNetCase):
    """Case 13: the second answer replaces the first, so it must be the whole first answer."""

    def reason(self):
        return self.reason_of(self.turn_with_tools("From now on we use pnpm", "why"))

    def test_the_whole_answer_again_comes_first(self):
        reason = self.reason()
        first = re.split(r"(?<=[.])\s", reason, 1)[0].lower()  # the opening sentence
        self.assertLess(len(first), 160)
        for part in ("complete", "previous answer", "again", "in full"):
            self.assertIn(part, first)
        low = reason.lower()
        self.assertIn("not a summary", low)
        self.assertIn("not a reference", low)
        self.assertLess(low.index("previous answer"), low.index("once add"))
        self.assertLess(low.index("in full"), low.index("the person's last message"))

    def test_it_gives_the_exact_command_and_asks_for_silence_about_the_check(self):
        reason = self.reason()
        self.assertIn('once add "From now on we use pnpm" --why "not stated"', reason)   # ready to run
        self.assertIn("do not mention this check", reason.lower())
        self.assertLess(hooks.u16len(reason), 480)

    def test_nothing_in_it_invites_a_short_reply(self):
        low = self.reason().lower()
        for phrase in ("nothing", "say only", "just say", "just reply", "briefly", "short", "unchanged and", "no need",
                       "one line", "one word", "acknowledge", "confirm that", "simply"):
            self.assertNotIn(phrase, low, phrase)

    def test_the_fix_net_carries_the_same_instruction(self):
        import sys
        import types
        module = types.ModuleType("lessons")
        module.stop_request = lambda ctx: "keep one lesson: once add --kind lesson ..."
        sys.modules["lessons"] = module
        reason = self.reason_of(self.turn_with_tools("run the tests again", "fix"))
        self.assertIn("keep one lesson: once add --kind lesson ...", reason)
        low = reason.lower()
        self.assertIn("complete previous answer", low)
        self.assertLess(low.index("previous answer"), low.index("keep one lesson"))

    def test_the_text_is_the_one_in_the_module(self):
        self.assertEqual(self.reason(), capture.fact_ask_text("From now on we use pnpm", "Rana"))
        self.assertIn(cli.EXAMPLE, capture.ask_text())


class LiveSession(DeliverCase):
    """L1 and L2: found in a real interactive session."""

    TRACKED = dict(DeliverCase.TRACKED, **{"apps/web/src/pages/pricing/index.tsx": "price\n",
                                           "apps/web/src/pages/about/index.tsx": "about\n"})

    def pricing(self):
        return self.add("Prices on this page are copied from the billing sheet, never typed by hand", "--who", "Dana",
                        "--paths", "apps/web/src/pages/pricing/**")

    def test_L1_a_scoped_rule_arrives_with_the_message_that_names_its_folder_in_words(self):
        rule = self.pricing()
        self.add("Api handlers validate their input", "--paths", "apps/api")
        self.start()
        text = self.say("there's a typo on the pricing page ... can you fix it?")
        self.assertIn("billing sheet", text)
        self.assertIn("Dana", text)
        self.assertNotIn("validate", text)
        self.assertIn(rule, self.delivered())
        self.assertEqual(self.bash("sed -i s/teh/the/ apps/web/src/pages/pricing/index.tsx"), "")  # already there

    def test_L1_two_words_of_the_rule_itself_are_enough(self):
        self.add("Invoice totals are rounded with the ledger helper", "--paths", "packages/ui/src/gen")
        self.start()
        self.assertNotIn("ledger helper", self.say("add a helper for dates"))
        self.assertIn("ledger helper", self.say("the invoice totals look wrong on the summary"))

    def test_L1_a_named_path_elsewhere_keeps_the_rule_out(self):
        self.pricing()
        self.add("Web components use the design tokens", "--paths", "apps/web")
        self.start()
        for prompt in ("fix the pricing import in apps/api/src/gen/types.ts", "update README.md with the pricing",
                       "open ~/notes/apps/web/a.ts and /etc/apps/web", "compare with ../other-repo/apps/web/pricing/x.ts",
                       "fix apps/web-old/src/a.ts", "see https://example.invalid/apps/web/pricing for the wording"):
            text = self.say(prompt)
            self.assertNotIn("billing sheet", text, prompt)
            self.assertNotIn("design tokens", text, prompt)

    def test_L1_unrelated_words_bring_nothing(self):
        self.pricing()
        self.start()
        for prompt in ("add a login form with two fields", "the about page needs a new heading", "run the tests again"):
            self.assertNotIn("billing sheet", self.say(prompt), prompt)

    def test_L1_the_start_text_names_the_scopes_not_the_rules(self):
        self.pricing()
        self.add("Squash before you merge", "--task", "commit")
        self.add("We use pnpm, never npm")
        part = self.entries_part(self.start())
        self.assertIn("2 more apply to specific folders or tasks", part)
        self.assertIn("apps/web/src/pages/pricing/**", part)
        self.assertIn("commit", part)
        self.assertNotIn("billing sheet", part)
        self.assertNotIn("Squash", part)

    def test_L1_many_scopes_stay_short(self):
        for n in range(80):
            self.add("Rule for package number %d" % n, "--paths", "packages/pkg-%d/src/**" % n)
        text = self.start()
        self.assertLessEqual(hooks.u16len(text), hooks.CONTEXT_LIMIT)
        part = self.entries_part(text)
        self.assertIn("80 apply to specific folders or tasks", part)
        self.assertLess(hooks.u16len(part), 900)

    def test_L2_an_entry_made_in_this_session_is_not_brought_back(self):
        self.add("We use pnpm, never npm")
        self.start()
        self.say("From now on every page under pricing gets a review by Dana. And tabs, never spaces.")
        for command in ('once add "Every page under pricing gets a review by Dana" --why "not stated" --paths "apps/web/src/pages/pricing/**"',
                        'once add "Tabs, never spaces" --why "not stated"'):
            answer = self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command})
            self.assertEqual(answer["hookSpecificOutput"].get("permissionDecision"), "allow")
            self.assertEqual(cli.run_line(command, self.root)[0], 0)
        for text in (self.say("fix the typo on the pricing page"), self.say("carry on"),
                     self.edit("apps/web/src/pages/pricing/index.tsx")):
            self.assertNotIn("review by Dana", text)
            self.assertNotIn("Tabs", text)

    def test_L2_an_entry_another_session_made_is_delivered(self):
        self.start()
        self.start(session_id="other")
        command = 'once add "Every page under pricing gets a review by Dana" --why "x" --paths "apps/web/src/pages/pricing/**"'
        self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command}, session_id="other")
        cli.run_line(command, self.root)
        self.assertIn("review by Dana", self.edit("apps/web/src/pages/pricing/index.tsx"))
        self.assertEqual(self.edit("apps/web/src/pages/pricing/index.tsx", session_id="other"), "")

    def test_L2_a_new_start_shows_it_again_and_no_text_is_kept(self):
        self.start()
        command = 'once add "Zanzibar quokka naming holds for every module" --why "x"'
        self.fire("PreToolUse", tool_name="Bash", tool_input={"command": command})
        cli.run_line(command, self.root)
        import os
        kept = ""
        for folder, _, files in os.walk(os.environ["ONCE_STATE_DIR"]):
            for name in files:
                with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
                    kept += f.read()
        self.assertNotIn("quokka", kept.lower())
        self.assertIn("Zanzibar quokka", self.start(source="compact"))


class LiveStopNet(StopNetCase):
    """L3 and L4."""

    def test_L3_decision_words_inside_a_question_do_not_fire(self):
        prompts = ("undo it then. different question: which package manager do we use here, and who decided that?",
                   "ok. what did we decide about tabs?", "Run the linter. Do we always squash before a merge?",
                   "rename it back, and remind me: is npm forbidden here or was that never agreed?")
        for n, prompt in enumerate(prompts):
            self.assertFalse(capture.flags(prompt)["firm"], prompt)
            self.assertEqual(self.turn_with_tools(prompt, "q%d" % n), {}, prompt)
            self.assertEqual(self.turn_without_tools(prompt, "p%d" % n), {}, prompt)

    def test_L3_a_rule_next_to_a_question_still_fires(self):
        for n, prompt in enumerate(("Why did you use npm? We always use pnpm.",
                                    "From now on we use pnpm. Which version is installed?")):
            self.assertTrue(self.blocked(self.turn_with_tools(prompt, "r%d" % n)), prompt)

    def test_L4_the_reason_is_short_and_does_not_read_as_an_error(self):
        reason = self.reason_of(self.turn_with_tools("From now on we use pnpm", "why"))
        self.assertLess(hooks.u16len(reason), 400)
        self.assertEqual(len(reason.splitlines()), 1)
        self.assertIn("not an error", reason.splitlines()[0].lower())
        low = reason.lower()
        for word in ("problem", "fail", "missing", "violat", "warning", "must", "you did not", "was not recorded"):
            self.assertNotIn(word, low, word)
