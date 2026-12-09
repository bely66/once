"""Exam on 48a0c51, item 4: the session start text stays under 1,500 tokens, as well as under 8,000 characters."""
import unittest

from helpers import ProjectCase  # noqa: F401  (sets the import path)
import hooks
from test_rerun_deliver import StartCap

# The exam measured about 1,784 tokens for a start text at the old cap of 7,400 characters:
# about 4.15 characters a token. Count with 3.9, so the estimate errs on the high side.
CHARS_A_TOKEN = 3.9
TOKEN_CAP = 1500


def tokens(text):
    return len(text) / CHARS_A_TOKEN


class StartTokens(StartCap):
    def test_a_full_store_starts_under_1500_tokens(self):
        self.long_entries()
        text = self.whole_start()
        self.assertLessEqual(tokens(text), TOKEN_CAP)
        self.assertLessEqual(hooks.u16len(text) / CHARS_A_TOKEN, TOKEN_CAP)
        self.assertIn("## Entries", text)   # entries still come, the newest ones
        self.assertIn("once add", text)     # and the instruction sheet

    def test_three_hundred_entries_and_broken_files_too(self):
        self.long_entries(300)
        self.assertLessEqual(tokens(self.whole_start()), TOKEN_CAP)

    def test_the_cap_itself_is_under_1500_tokens(self):
        self.assertLessEqual(hooks.EVENT_LIMIT["SessionStart"] / CHARS_A_TOKEN, TOKEN_CAP)


del StartCap   # only run its tests where it is defined

if __name__ == "__main__":
    unittest.main()
