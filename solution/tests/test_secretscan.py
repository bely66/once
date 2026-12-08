import base64
import unittest

from helpers import ProjectCase, fake
import secretscan

DB_PASS = fake("hunter7", "-", "Zeta")
LONG = fake("q8Zr", "Lm2x", "Vb7n", "Ty4k", "Ws9d")


class Shapes(ProjectCase):
    def check(self, value, name=None):
        text, found = secretscan.redact("deploy uses %s for auth" % value, self.root)
        self.assertNotIn(value, text)
        self.assertTrue(any(f["kind"] == "secret" for f in found))
        self.assertTrue(text.startswith("deploy uses"))
        if name:
            self.assertIn("[secret:%s]" % name, text)

    def test_key_shapes(self):
        self.check(fake("sk-", "ant-", "api03-", "A" * 30), "api-key")
        self.check(fake("ghp", "_", "a1B2" * 9), "github-token")
        self.check(fake("github", "_pat_", "a1B2_" * 8), "github-token")
        self.check(fake("AKIA", "ABCDEFGHIJKLMNOP"), "aws-key")
        self.check(fake("sk", "_live_", "a1B2c3D4" * 3), "stripe-key")
        self.check(fake("xox", "b-", "1234567890-abcdef"), "slack-token")
        self.check(fake("eyJ", "hbGciOiJIUzI1NiJ9", ".", "eyJzdWIiOiIxMjM0NTY3ODkwIn0", ".", "abcDEF123456_-xyz"), "jwt")
        self.check(fake("-----BEGIN RSA ", "PRIVATE KEY-----", "\nMIIEow\n", "-----END RSA ", "PRIVATE KEY-----"), "private-key")

    def test_bearer_and_url_password(self):
        token = fake("abcDEF123456", "ghiJKL789012")
        text, _ = secretscan.redact("header is Authorization: Bearer %s" % token, self.root)
        self.assertNotIn(token, text)
        url = fake("postgres://admin:", "s3cr3tPw", "@db.internal:5432/app")
        text, _ = secretscan.redact("the db is at %s" % url, self.root)
        self.assertNotIn("s3cr3tPw", text)
        self.assertIn("postgres://", text)
        self.assertIn("db.internal", text)

    def test_assignment_with_a_cue_word(self):
        text, found = secretscan.redact(fake("set API_KEY=", "abc123xyz789", " in CI"), self.root)
        self.assertNotIn("abc123xyz789", text)
        self.assertIn("API_KEY", text)
        self.assertTrue(found)

    def test_plain_talk_about_secrets_is_untouched(self):
        for line in ("the token: rotated last week", "password = required for admin", "never commit a token",
                     "API_KEY=$STRIPE_KEY comes from the vault", "use pnpm, never npm"):
            text, found = secretscan.redact(line, self.root)
            self.assertEqual(text, line)
            self.assertEqual(found, [])


class EnvValues(ProjectCase):
    ENV = {"DB_PASSWORD": DB_PASS, "DB_NAME": "postgres", "PORT": "3000", "MODE": "true",
           "SESSION_KEY": LONG, "WORDPASS": "zebrafish", "DATABASE_URL": fake("mysql://root:", "Tiger9!x", "@localhost/app")}
    TRACKED = {"README.md": "We run postgres in development. true story.\n"}

    def test_value_is_replaced_by_its_name(self):
        text, found = secretscan.redact("the password is %s today" % DB_PASS, self.root)
        self.assertEqual(text, "the password is [secret:$DB_PASSWORD] today")
        self.assertEqual(found[0]["name"], "$DB_PASSWORD")

    def test_whole_token_only(self):
        line = "the port 30001 and the word x%sy" % LONG
        text, _ = secretscan.redact(line, self.root)
        self.assertIn("30001", text)
        self.assertIn(LONG, text)  # inside a longer token: not this value

    def test_plain_word_the_repo_uses_is_not_a_secret(self):
        line = "we use postgres, and true is fine, port 3000"
        self.assertEqual(secretscan.redact(line, self.root)[0], line)

    def test_short_plain_word_is_not_a_secret_even_when_the_repo_does_not_use_it(self):
        line = "try zebrafish as the fixture name"
        self.assertEqual(secretscan.redact(line, self.root)[0], line)

    def test_password_inside_a_url_value(self):
        text, _ = secretscan.redact(fake("root logs in with ", "Tiger9!x"), self.root)
        self.assertNotIn("Tiger9!x", text)

    def test_base64_copy(self):
        encoded = base64.b64encode(LONG.encode()).decode()
        text, _ = secretscan.redact("encoded: %s" % encoded, self.root)
        self.assertNotIn(encoded, text)

    def test_no_value_in_findings(self):
        _, found = secretscan.redact("x %s y %s" % (DB_PASS, LONG), self.root)
        self.assertNotIn(DB_PASS, repr(found))
        self.assertNotIn(LONG, repr(found))


class Private(ProjectCase):
    def test_email_and_home_path(self):
        line = fake("ask dana.k", "@", "client-example.com, notes in /Users/", "rana/Desktop/notes.txt")
        text, found = secretscan.redact(line, self.root)
        self.assertNotIn("client-example.com", text)
        self.assertNotIn("rana/Desktop"[:4] + "/", text.split("~")[0])
        self.assertIn("~/Desktop/notes.txt", text)
        self.assertEqual({f["kind"] for f in found}, {"private"})


class Suspects(ProjectCase):
    TRACKED = {"src/auth.ts": "export class OAuth2Client {}\n"}

    def test_mixed_values_are_suspects(self):
        for value in (fake("Xk9#", "mQ2pLw7z"), fake("Tr0ub", "4dor"), fake("a8Kd92", "LmQ0xzP1")):
            self.assertTrue(secretscan.suspects("use %s for staging" % value, self.root), value)

    def test_the_value_is_masked(self):
        value = fake("Xk9#", "mQ2pLw7z")
        self.assertNotIn(value, " ".join(secretscan.suspects("use %s here" % value, self.root)))

    def test_ordinary_text_is_not(self):
        for line in ("We use pnpm, never npm", "freeze apps/web/src/pages/pricing until v2.4.0 ships",
                     "see 2026-12-08-we-use-pnpm-never-npm", "run pnpm db:up before pnpm test",
                     "OAuth2Client wraps the calls", "use --force-with-lease, never --force",
                     "snake_case_names and kebab-case-names and Node18", "commit 3f2a9c1 broke it on 2026-12-01T10:00Z",
                     "لا تستخدم npm في هذا المشروع", "the UTF-8 files use 2 spaces 🙂"):
            self.assertEqual(secretscan.suspects(line, self.root), [], line)


if __name__ == "__main__":
    unittest.main()
