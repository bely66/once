"""Fixes from the rerun on commit 715405d. Each test is the exact case from the report."""
import os

import helpers  # noqa: F401  (puts lib on the path)

import cli
import gate
import hooks
import state
import store
from test_gate import GateCase, approve


class A_CommandOverride(GateCase):
    def setUp(self):
        super().setUp()
        self.rid = self.rule("Nobody runs npm publish from a laptop", "releases go through CI",
                             state="blocking", block_cmds=["npm publish"], allowed="push a tag, CI publishes")

    def test_after_the_override_is_used_the_next_matching_command_is_denied(self):
        approve(self, "override", self.rid)
        code, text = cli.run(["override", self.rid, "--why", "this one time"], self.root)
        self.assertEqual(code, 0, text)
        answer = self.bash("npm publish")
        self.assertFalse(self.denied(answer))
        self.fire("PostToolUse", "Bash", {"command": "npm publish"})
        self.assertTrue(self.denied(self.bash("npm publish")))
        self.assertTrue(self.denied(self.bash("npm publish --tag next")))
        self.assertIn("override used", "\n".join(self.entry(self.rid)["history"]))

    def test_the_override_is_used_up_even_when_no_post_hook_comes_for_a_later_command(self):
        approve(self, "override", self.rid)
        cli.run(["override", self.rid, "--why", "this one time"], self.root)
        self.assertFalse(self.denied(self.bash("npm publish")))
        # the next command in the same session, after the covered one ran, is judged afresh
        self.fire("PostToolUse", "Bash", {"command": "npm publish"}, tool_response={"stdout": "ok"})
        self.assertTrue(self.denied(self.bash("npm publish")))

    def test_a_command_that_failed_still_used_the_override(self):
        # npm publish with no login fails: the host sends PostToolUseFailure, not PostToolUse
        approve(self, "override", self.rid)
        cli.run(["override", self.rid, "--why", "this one time"], self.root)
        self.assertFalse(self.denied(self.bash("npm publish")))
        self.fire("PostToolUseFailure", "Bash", {"command": "npm publish"}, error="exit 1")
        again = self.bash("npm publish")
        self.assertTrue(self.denied(again), self.context(again))
        self.assertIn("override used", "\n".join(self.entry(self.rid)["history"]))

    def test_a_failed_edit_does_not_use_the_override(self):
        rid = self.rule("Never edit generated files", state="blocking", block_paths=["apps/api/src/gen/**"])
        approve(self, "override", rid)
        cli.run(["override", rid, "--why", "once"], self.root)
        self.assertFalse(self.denied(self.edit("apps/api/src/gen/types.ts")))
        self.fire("PostToolUseFailure", "Edit", {"file_path": os.path.join(self.root, "apps/api/src/gen/types.ts")})
        self.assertFalse(self.denied(self.edit("apps/api/src/gen/types.ts")))
