"""One test per secret case. After every add, everything the plugin kept is searched for the value:
every file in .once/ and in the state folder, and every file name."""
import os
import unittest

from helpers import ProjectCase, fake
import cli
import hooks
import protocol
import secretscan
import store


class Case(ProjectCase):
    def add(self, text, *secrets, **kw):
        """Run `once add`, then check that no secret is anywhere on disk. Returns (code, line, entries)."""
        code, line = cli.run(["add", text, "--why", kw.get("why", "x")] + list(kw.get("args", [])), self.root)
        kept = self.kept_text()
        for secret in secrets:
            self.assertNotIn(secret, kept, "the value is on disk")
            self.assertNotIn(secret.lower(), kept.lower(), "the value is on disk in another case, as in a file name")
            self.assertNotIn(secret, line, "the value is in the command's answer")
        return code, line, store.load_all(self.root)[0]

    def kept_one(self, text, *secrets, **kw):
        code, line, entries = self.add(text, *secrets, **kw)
        self.assertEqual(code, 0, line)
        self.assertEqual(len(entries), 1)
        return entries[0]


class ReportedCommands(Case):
    """The three commands from the report."""

    def test_password_is_value(self):
        secret = fake("Tulip", "-42x")
        e = self.kept_one("The staging password is %s, use it for the smoke test" % secret, secret)
        self.assertIn("use it for the smoke test", e["what"])
        self.assertIn("[secret:password]", e["what"])

    def test_curl_user_password(self):
        secret = fake("hunter", "2")
        e = self.kept_one("curl -u admin:%s https://x.io works for staging" % secret, secret)
        self.assertIn("works for staging", e["what"])
        self.assertIn("admin:", e["what"])

    def test_value_with_no_pattern_is_left_to_the_protocol_text(self):
        # "Use <value> to log in" has no shape code can rely on. The model is told not to write it.
        text = protocol.text()
        self.assertIn("a value that can be used to log in", text)
        self.assertIn("name of the variable", text)
        self.assertLessEqual(len(text), protocol.LIMIT)


class CueWordIs(Case):
    def test_token_is_value(self):
        secret = fake("Qx7", "Lm29")
        self.assertIn("[secret:token]", self.kept_one("The deploy token is %s for now" % secret, secret)["what"])

    def test_key_is_value(self):
        secret = fake("Abc", "123def")
        self.assertIn("[secret:key]", self.kept_one("The signing key is %s" % secret, secret)["what"])

    def test_password_was_value_with_a_full_stop(self):
        secret = fake("Sun", "Flower9")
        e = self.kept_one("The old password was %s." % secret, secret)
        self.assertTrue(e["what"].endswith("[secret:password]."))

    def test_value_of_five_characters_is_kept(self):
        e = self.kept_one("The key is Ab12c for the demo")
        self.assertIn("Ab12c", e["what"])

    def test_talk_about_a_password_is_kept(self):
        for text in ("The password is required for admin pages", "The token is rotated every week",
                     "The key is stored in the vault", "The secret is never committed"):
            self.assertEqual(secretscan.redact(text, self.root), (text, []))


class CueWordAssign(Case):
    def test_pw_colon(self):
        secret = fake("Kiwi", "-77a")
        self.assertIn("pw: [secret:pw]", self.kept_one("staging login, pw: %s" % secret, secret)["what"])

    def test_pass_equals(self):
        secret = fake("Mango", "88b")
        self.assertIn("pass=[secret:pass]", self.kept_one("run it with pass=%s on the box" % secret, secret)["what"])

    def test_password_equals_in_quotes(self):
        secret = fake("Plum", "!55cc")
        self.kept_one('set password="%s" in the form' % secret, secret)

    def test_named_variable(self):
        secret = fake("abc123", "xyz789")
        self.assertIn("DB_PASSWORD=[secret:DB_PASSWORD]", self.kept_one("CI sets DB_PASSWORD=%s" % secret, secret)["what"])

    def test_words_that_only_contain_a_cue_are_kept(self):
        for text in ("bypass=enabled1 is the flag", "passing: 42tests green", "compass: North12", "monkey: Banana7"):
            self.assertEqual(secretscan.redact(text, self.root), (text, []))

    def test_reference_to_a_variable_is_kept(self):
        for text in ("pass=$STAGING_PASS comes from the vault", "password: <ask Dana>", "pw: ${PW}"):
            self.assertEqual(secretscan.redact(text, self.root), (text, []))


class Flags(Case):
    def test_password_flag(self):
        secret = fake("Fig", "9z")
        e = self.kept_one("log in with mysql --password %s --host db" % secret, secret)
        self.assertIn("--password [secret:password] --host db", e["what"])

    def test_password_flag_with_equals(self):
        secret = fake("Pear", "3")
        self.kept_one("use --password=%s for the seed script" % secret, secret)

    def test_token_and_api_key_flags(self):
        one, two = fake("tk", "A1"), fake("kk", "B2")
        self.kept_one("deploy --token %s --api-key %s --yes" % (one, two), one, two)

    def test_flag_followed_by_another_flag_is_kept(self):
        text = "never pass --password --stdin to the tool"
        self.assertEqual(secretscan.redact(text, self.root), (text, []))


class UserPassword(Case):
    def test_long_user_flag(self):
        secret = fake("s3", "cr3t")
        self.kept_one("curl --user deploy:%s https://ci.example.test/run" % secret, secret)

    def test_quoted(self):
        secret = fake("pa", "ss1")
        self.kept_one("curl -u 'bot:%s' works" % secret, secret)

    def test_user_with_no_password_is_kept(self):
        text = "docker run -u node image"
        self.assertEqual(secretscan.redact(text, self.root), (text, []))


class Authorization(Case):
    def test_bearer_short(self):
        secret = fake("ab", "c12")
        e = self.kept_one("send Authorization: Bearer %s with each call" % secret, secret)
        self.assertIn("Bearer [secret:authorization] with each call", e["what"])

    def test_basic_short(self):
        secret = fake("dXNl", "cg==")
        self.kept_one("the header is Authorization: Basic %s" % secret, secret)

    def test_bearer_without_a_colon(self):
        secret = fake("zz", "9")
        self.kept_one("Authorization Bearer %s is what the mock expects" % secret, secret)

    def test_long_bearer_with_no_header_name(self):
        secret = fake("abcDEF123456", "ghiJKL789012")
        self.kept_one("call it with Bearer %s" % secret, secret)

    def test_talk_about_the_header_is_kept(self):
        text = "Every call needs an Authorization header with a Bearer token"
        self.assertEqual(secretscan.redact(text, self.root)[0], text)


class UrlPassword(Case):
    def test_password_in_a_url(self):
        secret = fake("Tiger", "9x")
        e = self.kept_one(fake("the db is postgres://admin", ":%s", "@db.internal:5432/app") % secret, secret)
        self.assertIn("postgres://", e["what"])
        self.assertIn("@db.internal:5432/app", e["what"])

    def test_https_url(self):
        secret = fake("p4", "ss")
        self.kept_one(fake("clone from https://bot", ":%s", "@git.example.test/repo.git") % secret, secret)

    def test_url_with_no_password_is_kept(self):
        text = "docs live at https://docs.example.test/guide and ssh://git@host/repo"
        self.assertEqual(secretscan.redact(text, self.root)[0], text)


class EveryField(Case):
    def test_secret_in_why_who_scope_and_paths(self):
        secret = fake("Tulip", "-42x")
        code, line = cli.run(["add", "Use the staging box for smoke tests", "--why", "the password is %s" % secret,
                              "--who", "Dana, pw: %s" % secret, "--scope", "staging, pass=%s" % secret,
                              "--source", "chat --password %s" % secret], self.root)
        self.assertEqual(code, 0, line)
        self.assertNotIn(secret, self.kept_text())
        self.assertNotIn(secret, line)

    def test_id_and_file_name_come_from_the_masked_text(self):
        secret = fake("Tulip", "-42x")
        e = self.kept_one("password is %s" % secret, secret)
        self.assertNotIn("tulip", e["id"])
        self.assertEqual(os.listdir(os.path.join(self.root, ".once", "entries")), [e["id"] + ".md"])

    def test_plan_mode_line(self):
        secret = fake("Tulip", "-42x")
        code, line = cli.run_line('once add "The staging password is %s" --why x' % secret, self.root)
        self.assertEqual(code, 0, line)
        self.assertNotIn(secret, self.kept_text())


class LongToken(Case):
    def test_a_very_long_token_is_masked_whole_and_fast(self):
        import time
        blob = fake("a1B", "c2D") * 40000
        started = time.time()
        e = self.kept_one("the fixture is %s and nothing else" % blob, blob)
        self.assertLess(time.time() - started, 2)
        self.assertEqual(e["what"], "the fixture is [secret:long-value] and nothing else")

    def test_the_protocol_text_with_every_track_sentence_fits(self):
        self.assertLessEqual(len(protocol.text()), protocol.LIMIT)
        self.assertIn("once strike", protocol.text())
        self.assertIn("once doc replace", protocol.text())


class NormalEnvFile(Case):
    """Secret detection must not destroy memories."""
    # The .env from the report. Joined at run time so that no URL with a password is a literal in this repo.
    ENV = {"DATABASE_URL": fake("postgres://postgres", ":postgres", "@localhost:5432/app"),
           "REDIS_URL": fake("redis://default", ":test", "@cache:6379"), "PORT": "3000", "MODE": "test", "LEVEL": "warning"}
    RULE = "Run the latest test suite before every commit"

    def test_rule_with_a_common_word_is_kept_whole(self):
        e = self.kept_one(self.RULE)
        self.assertEqual(e["what"], self.RULE)
        self.assertEqual(e["id"], "2026-12-08-run-the-latest-test-suite-before")

    def test_it_survives_loading_and_the_start_text(self):
        self.kept_one(self.RULE)
        entries, problems = store.load_all(self.root)
        self.assertEqual(([e["what"] for e in entries], problems), ([self.RULE], []))
        start = hooks.dispatch("SessionStart", {"session_id": "s", "cwd": self.root})
        self.assertIn(self.RULE, start["hookSpecificOutput"]["additionalContext"])

    def test_common_words_and_short_values_are_not_secrets(self):
        text = "use postgres on port 3000 in test mode, default user, log level warning, cache host"
        self.assertEqual(secretscan.redact(text, self.root), (text, []))

    def test_whole_word_only(self):
        text = "contest results and the latest attestation"
        self.assertEqual(secretscan.redact(text, self.root), (text, []))

    def test_the_whole_url_value_is_still_masked(self):
        url = self.ENV["DATABASE_URL"]
        e = self.kept_one("the app connects to %s locally" % url, url)
        self.assertIn("$DATABASE_URL", e["what"])


class RealEnvValue(Case):
    SECRET = fake("hunter7", "-Zeta")
    ENV = {"DB_PASSWORD": SECRET, "PIN": "1234567", "API_HOST": "internal"}

    def test_value_of_eight_or_more_characters_is_masked_by_name(self):
        e = self.kept_one("rotate %s every month" % self.SECRET, self.SECRET)
        self.assertEqual(e["what"], "rotate [secret:$DB_PASSWORD] every month")

    def test_value_inside_a_longer_word_is_not_matched(self):
        text = "the file x%sy.txt" % self.SECRET
        self.assertEqual(secretscan.redact(text, self.root)[0], text)

    def test_value_shorter_than_eight_is_ignored(self):
        text = "ticket 1234567 is about the internal host"
        self.assertEqual(secretscan.redact(text, self.root), (text, []))


class LoadNeverDeletes(Case):
    ENV = {"DB_PASSWORD": fake("hunter7", "-Zeta")}

    def hand_written(self, name, what):
        self.write(".once/entries/%s.md" % name, '---\nwhat: "%s"\nwhy: "said by Dana"\nwho: "Dana"\nwhen: "2026-12-01"\n---\n' % what)

    def test_entry_with_a_secret_is_masked_and_kept(self):
        secret = fake("ghp", "_", "a1B2" * 9)
        self.hand_written("2026-12-01-deploys", "Deploys use token %s on Fridays only" % secret)
        entries, problems = store.load_all(self.root)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["what"], "Deploys use token [secret:github-token] on Fridays only")
        self.assertEqual((entries[0]["why"], entries[0]["who"], entries[0]["when"]), ("said by Dana", "Dana", "2026-12-01"))
        self.assertEqual(len(problems), 1)
        self.assertNotIn(secret, problems[0])
        self.assertNotIn(secret, self.kept_text())  # the file itself was masked

    def test_it_is_reported_once(self):
        self.hand_written("2026-12-01-db", "The db password is %s" % self.ENV["DB_PASSWORD"])
        self.assertEqual(len(store.load_all(self.root)[1]), 1)
        entries, problems = store.load_all(self.root)
        self.assertEqual(problems, [])
        self.assertEqual(entries[0]["what"], "The db password is [secret:$DB_PASSWORD]")

    def test_secret_in_the_file_name(self):
        secret = fake("AKIA", "ABCDEFGHIJKLMNOP")
        self.hand_written("2026-12-01-key-%s" % secret, "The upload key is in the vault")
        entries, _ = store.load_all(self.root)
        self.assertEqual([e["what"] for e in entries], ["The upload key is in the vault"])
        self.assertNotIn(secret, self.kept_text())
        self.assertEqual(len(os.listdir(os.path.join(self.root, ".once", "entries"))), 1)

    def test_clean_entries_next_to_it_are_untouched(self):
        cli.run(["add", "Use tabs", "--why", "the linter wants them"], self.root)
        before = self.read(".once/entries/2026-12-08-use-tabs.md")
        self.hand_written("2026-12-01-db", "pw: %s" % self.ENV["DB_PASSWORD"])
        entries, _ = store.load_all(self.root)
        self.assertEqual(len(entries), 2)
        self.assertEqual(self.read(".once/entries/2026-12-08-use-tabs.md"), before)

    def test_start_text_has_the_masked_entry_and_not_the_value(self):
        self.hand_written("2026-12-01-db", "The db password is %s" % self.ENV["DB_PASSWORD"])
        answer = hooks.dispatch("SessionStart", {"session_id": "s", "cwd": self.root})
        self.assertNotIn(self.ENV["DB_PASSWORD"], repr(answer))
        self.assertIn("[secret:$DB_PASSWORD]", answer["hookSpecificOutput"]["additionalContext"])

    def test_read_only_store_still_gives_the_masked_entry(self):
        self.hand_written("2026-12-01-db", "The db password is %s" % self.ENV["DB_PASSWORD"])
        folder = os.path.join(self.root, ".once", "entries")
        os.chmod(folder, 0o555)
        try:
            entries, _ = store.load_all(self.root)
            self.assertEqual(entries[0]["what"], "The db password is [secret:$DB_PASSWORD]")
        finally:
            os.chmod(folder, 0o755)


if __name__ == "__main__":
    unittest.main()
