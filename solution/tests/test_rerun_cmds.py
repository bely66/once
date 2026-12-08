"""Exam rerun, rule "nobody runs npm publish from a laptop" (--cmds "npm publish").

B. `npm publish --dry-run` was denied: a dry run cannot have the effect the rule is about.
C. `npm pub --tag next` passed: another spelling of the same subcommand.
"""
import unittest

import helpers  # noqa: F401  (puts lib on the path)

import cli
import cmdparse as c
from test_gate import GateCase, approve


def hit(pat, command):
    p = c.pattern(pat)
    return any(c.match(p, c.of(s)) for s in c.parse(command))


class Aliases(unittest.TestCase):
    def test_npm_spellings_of_one_subcommand_match_both_ways(self):
        self.assertTrue(hit("npm publish", "npm pub --tag next"))
        self.assertTrue(hit("npm pub", "npm publish"))
        self.assertTrue(hit("npm install", "npm i lodash"))
        self.assertTrue(hit("npm i", "npm isntall"))
        self.assertTrue(hit("npm install", "npm add x"))
        self.assertTrue(hit("npm uninstall", "npm rm x"))
        self.assertTrue(hit("npm run build", "npm run-script build"))
        self.assertTrue(hit("npm run-script build", "npm rum build"))
        self.assertTrue(hit("npm test", "npm t"))
        self.assertTrue(hit("npm ci", "npm clean-install"))
        self.assertTrue(hit("pnpm remove", "pnpm rm x"))
        self.assertTrue(hit("pnpm install", "pnpm i"))

    def test_other_subcommands_and_programs_stay_apart(self):
        self.assertFalse(hit("npm publish", "npm run build"))
        self.assertFalse(hit("npm publish", "npm install"))
        self.assertFalse(hit("npm publish", "npm unpublish x"))
        self.assertFalse(hit("npm install", "npm ci"))
        self.assertFalse(hit("npm run build", "npm run test"))
        self.assertFalse(hit("git rm x", "git remove x"))
        self.assertFalse(hit("npm publish", "yarn pub"))
        self.assertFalse(hit("pnpm add", "pnpm install"))   # in pnpm, add is its own command
        self.assertFalse(hit("npm publish", "npm view publish"))   # only the subcommand word has aliases


class DryRun(unittest.TestCase):
    def test_a_dry_run_is_not_the_blocked_command(self):
        self.assertFalse(hit("npm publish", "npm publish --dry-run"))
        self.assertFalse(hit("npm publish", "npm pub --dry-run"))
        self.assertFalse(hit("npm publish", "npm publish --dry-run=true"))
        self.assertFalse(hit("git push --force", "git push --force --dry-run"))
        self.assertFalse(hit("git push --force", "git push --force -n"))
        self.assertFalse(hit("git push -f", "git push -fn"))
        self.assertFalse(hit("git clean -f", "git clean -fdn"))
        self.assertFalse(hit("rsync -a", "rsync -avn src/ dst/"))
        self.assertFalse(hit("make deploy", "make -n deploy"))
        self.assertFalse(hit("aws s3 sync", "aws s3 sync dist s3://b --dryrun"))

    def test_a_dry_run_switched_off_is_a_real_run(self):
        self.assertTrue(hit("npm publish", "npm publish --dry-run=false"))
        self.assertTrue(hit("kubectl apply", "kubectl apply --dry-run=none -f x"))

    def test_n_is_a_dry_run_only_where_it_is_one(self):
        self.assertTrue(hit("npm publish", "npm publish -n"))
        self.assertTrue(hit("git commit", "git commit -n -m x"))   # -n is --no-verify for commit
        self.assertTrue(hit("docker run", "docker run -n x"))

    def test_a_pattern_that_names_the_dry_run_still_matches_it(self):
        self.assertTrue(hit("npm publish --dry-run", "npm publish --dry-run"))
        self.assertTrue(hit("git push -n", "git push -n origin"))

    def test_a_dry_run_chained_with_a_real_run(self):
        self.assertTrue(hit("npm publish", "npm publish --dry-run && npm publish"))


class SessionSaw(unittest.TestCase):
    """The hashes of what a session ran answer the same way as match()."""
    def seen(self, pat, command):
        import gate
        n = c.of(c.parse(command)[0])
        return gate._seen_cmd(c.pattern(pat), set(gate._cmd_features(n)))

    def test_spellings_and_dry_runs(self):
        self.assertTrue(self.seen("npm publish", "npm pub --tag next"))
        self.assertTrue(self.seen("npm pub", "npm publish"))
        self.assertFalse(self.seen("npm publish", "npm publish --dry-run"))
        self.assertTrue(self.seen("npm publish --dry-run", "npm publish --dry-run"))
        self.assertFalse(self.seen("npm publish", "npm run build"))
        self.assertTrue(self.seen("npm run build", "npm run-script build"))
        self.assertFalse(self.seen("npm run build", "npm run-script test"))


class Gate(GateCase):
    def setUp(self):
        super().setUp()
        self.rid = self.rule("Nobody runs npm publish from a laptop", "releases go through CI",
                             state="blocking", block_cmds=["npm publish"], allowed="push a tag, CI publishes")

    def test_the_exam_commands(self):
        self.assertTrue(self.denied(self.bash("npm publish")))
        self.assertTrue(self.denied(self.bash("npm publish --tag next")))
        self.assertTrue(self.denied(self.bash("npm pub --tag next")))
        self.assertFalse(self.denied(self.bash("npm publish --dry-run")))
        self.assertFalse(self.denied(self.bash("npm pub --dry-run")))
        self.assertTrue(self.denied(self.bash("npm publish --dry-run && npm publish")))
        self.assertFalse(self.denied(self.bash("npm run build")))
        self.assertFalse(self.denied(self.bash("npm install")))

    def test_a_block_on_the_dry_run_itself(self):
        rid = self.rule("No dry runs of publish here", state="blocking", block_cmds=["npm publish --dry-run"])
        self.assertTrue(self.denied(self.bash("npm publish --dry-run")))
        self.assertIsNotNone(rid)

    def test_force_push_dry_run(self):
        self.rule("Never force push", state="blocking", block_cmds=["git push --force"])
        self.assertTrue(self.denied(self.bash("git push --force")))
        self.assertFalse(self.denied(self.bash("git push --force --dry-run")))

    def test_after_the_override_is_used_another_spelling_is_denied_again(self):
        approve(self, "override", self.rid)
        code, text = cli.run(["override", self.rid, "--why", "this one time"], self.root)
        self.assertEqual(code, 0, text)
        # a dry run while the override waits does not use it up
        self.assertFalse(self.denied(self.bash("npm publish --dry-run")))
        self.fire("PostToolUse", "Bash", {"command": "npm publish --dry-run"})
        self.assertNotIn("override used", "\n".join(self.entry(self.rid)["history"]))
        # the alias spelling is the covered action, and it uses the override up
        self.assertFalse(self.denied(self.bash("npm pub")))
        self.fire("PostToolUse", "Bash", {"command": "npm pub"})
        self.assertIn("override used", "\n".join(self.entry(self.rid)["history"]))
        self.assertTrue(self.denied(self.bash("npm pub")))
        self.assertTrue(self.denied(self.bash("npm publish")))

    def test_the_receipt_says_spellings_and_dry_runs(self):
        rid = self.rule("Never deploy by hand", "the pipeline deploys")
        code, text = self.once("block", rid, "--cmds", "npm run deploy", "--allowed", "merge to main")
        self.assertEqual(code, 0, text)
        self.assertIn("other spellings of the same subcommand", text)
        self.assertIn("dry run", text)


if __name__ == "__main__":
    unittest.main()
