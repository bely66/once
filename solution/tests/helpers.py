"""Shared set-up for the unit tests: a throwaway git project and a state folder of its own."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib")
sys.path.insert(0, LIB)

import secretscan  # noqa: E402
import written  # noqa: E402,F401  (before a test swaps one of the modules it uses for a stand-in)


def fake(*parts):
    """Join parts into a secret-shaped value at run time, so no such literal is in this repo."""
    return "".join(parts)


class ProjectCase(unittest.TestCase):
    ENV = {}        # written to .env (ignored by git)
    TRACKED = {}    # path -> content, committed

    def setUp(self):
        self.base = os.path.realpath(tempfile.mkdtemp(prefix="once-test-"))
        self.root = os.path.join(self.base, "proj")
        os.makedirs(self.root)
        self._old_env = dict(os.environ)
        os.environ["ONCE_STATE_DIR"] = os.path.join(self.base, "state")
        os.makedirs(os.environ["ONCE_STATE_DIR"])
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        os.environ.pop("CLAUDE_ENV_FILE", None)
        os.environ["ONCE_NOW"] = "2026-12-08"
        self.git("init", "-q", ".")
        self.git("config", "user.name", "Rana")
        self.git("config", "user.email", "rana@example.invalid")
        self.write(".gitignore", ".env\n")
        for path, content in self.TRACKED.items():
            self.write(path, content)
        if self.ENV:
            self.write(".env", "".join("%s=%s\n" % kv for kv in self.ENV.items()))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")
        self._cwd = os.getcwd()
        os.chdir(self.root)
        secretscan.clear_cache()

    def tearDown(self):
        os.chdir(self._cwd)
        os.environ.clear()
        os.environ.update(self._old_env)
        shutil.rmtree(self.base, ignore_errors=True)

    def git(self, *args):
        subprocess.run(["git", "-C", self.root] + list(args), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def write(self, rel, content):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def read(self, rel):
        with open(os.path.join(self.root, rel), "r", encoding="utf-8") as f:
            return f.read()

    def kept_text(self):
        """Everything the plugin wrote: the store and the state folder."""
        out = []
        for top in (os.path.join(self.root, ".once"), os.environ["ONCE_STATE_DIR"]):
            for folder, _, files in os.walk(top):
                for name in files:
                    out.append(name)
                    with open(os.path.join(folder, name), "r", encoding="utf-8", errors="replace") as f:
                        out.append(f.read())
        return "\n".join(out)
