import unittest

from helpers import LIB  # noqa: F401  (puts lib/ on the path)
import cmdparse as c


def hit(pat, command):
    p = c.pattern(pat)
    return any(c.match(p, c.of(s)) for s in c.parse(command))


class Split(unittest.TestCase):
    def progs(self, command):
        return [" ".join(s.words) for s in c.parse(command)]

    def test_operators(self):
        self.assertEqual(self.progs("a && b || c; d | e\nf & g"), ["a", "b", "c", "d", "e", "f", "g"])

    def test_quoted_text_is_data(self):
        self.assertEqual(len(c.parse("echo 'never run git push --force; rm -rf x'")), 1)
        self.assertEqual(len(c.parse('grep -rn "git push --force" docs/')), 1)

    def test_substitutions_and_nested_shells(self):
        self.assertIn("git push -f", self.progs("x=$(git push -f)"))
        self.assertIn("git push -f", self.progs("echo `git push -f`"))
        self.assertIn("git push -f", self.progs('echo "$(git push -f)"'))
        self.assertIn("git push -f", self.progs("sh -c 'git push -f'"))
        self.assertIn("git push -f", self.progs('bash -lc "cd . && git push -f"'))
        self.assertIn("git push -f", self.progs("eval 'git push -f'"))

    def test_wrappers_assignments_and_git_options(self):
        for line in ("FOO=1 git push -f", "sudo -u me git push -f", "env A=1 B=2 git push -f", "command git push -f",
                     "git -C . -c a=b --no-pager push -f", "timeout 5 git push -f", "nohup git push -f",
                     "/usr/bin/git push -f", "if true; then git push -f; fi", "echo x | xargs git push -f"):
            self.assertTrue(hit("git push -f", line), line)

    def test_cd_is_followed(self):
        s = c.parse("cd apps/api && (cd src; rm x) && rm y; cd /tmp && rm z; cd $X && rm w")
        cwd = {str(x.words[-1]): x.cwd for x in s if x.prog == "rm"}
        self.assertEqual(cwd, {"x": "apps/api/src", "y": "apps/api", "z": "/tmp", "w": None})
        self.assertEqual(c.parse("git -C apps/web status")[0].cwd, "apps/web")

    def test_heredoc_body_and_comment_are_data(self):
        self.assertEqual(self.progs("cat <<EOF > notes.txt\ngit push --force\nEOF\nls # git push -f"), ["cat", "ls"])

    def test_bad_input_never_raises(self):
        for line in (None, "", "   ", "'open", '"open $(', "a && (", ")))", "$((1+", "\x00\x01", "<<", "a |", "x" * 50000,
                     "sh -c \"sh -c 'sh -c \\\"sh -c x\\\"'\""):
            self.assertIsInstance(c.parse(line), list)
        self.assertIsNone(c.pattern(""))
        self.assertFalse(c.match(None, None))


class Match(unittest.TestCase):
    def test_flags_are_exact(self):
        self.assertTrue(hit("git push --force", "git push --force origin main"))
        self.assertFalse(hit("git push --force", "git push -f"))
        self.assertFalse(hit("git push -f", "git push --force"))
        self.assertFalse(hit("git push --force", "git push --force-with-lease origin my-feature"))
        self.assertFalse(hit("git push -f", "git push --force-with-lease"))
        self.assertFalse(hit("git push --force", "git push"))

    def test_clusters_and_flag_order(self):
        self.assertTrue(hit("rm -rf dist", "rm -fr ./dist/"))
        self.assertTrue(hit("rm -rf dist", "rm -r -f dist"))
        self.assertTrue(hit("git push -f", "git push -uf origin x"))
        self.assertFalse(hit("rm -rf dist", "rm -r dist"))

    def test_words_in_order_with_the_subcommand_fixed(self):
        self.assertTrue(hit("git push origin +main", "git push -u origin +main"))
        self.assertFalse(hit("git push origin +main", "git push origin main"))
        self.assertFalse(hit("git push", "git commit -m push"))
        self.assertFalse(hit("git push", "git status"))
        self.assertTrue(hit("docker compose down", "docker compose -f x.yml down"))
        self.assertFalse(hit("git push --force", "git commit -m 'git push --force'"))

    def test_star(self):
        self.assertTrue(hit("git push * +*", "git push origin +dev"))
        self.assertFalse(hit("git push *", "git push"))
        self.assertTrue(hit("npm *", "npm install"))

    def test_whole_tool_and_same(self):
        for pat in ("*", "bash", "git *", "* *"):
            self.assertTrue(c.whole_tool(c.pattern(pat)), pat)
        self.assertFalse(c.whole_tool(c.pattern("git push")))
        self.assertTrue(c.same(c.pattern("pnpm codegen"), c.of(c.parse("pnpm codegen")[0])))
        self.assertFalse(c.same(c.pattern("git push"), c.of(c.parse("git push --force")[0])))


class Writes(unittest.TestCase):
    def w(self, command):
        return [(k, p) for s in c.parse(command) for k, p, _ in c.writes(s)]

    def test_write_routes(self):
        self.assertEqual(self.w("sed -i 's/a/b/' f.sql"), [("w", "f.sql")])
        self.assertEqual(self.w("sed -i '' -e 's/a/b/' f.sql"), [("w", "f.sql")])
        self.assertEqual(self.w("sed -Ei.bak 's/a/b/' f.sql"), [("w", "f.sql")])
        self.assertEqual(self.w("echo x >> f.sql"), [("w", "f.sql")])
        self.assertEqual(self.w("echo x 2>&1 > f.sql"), [("w", "f.sql")])
        self.assertEqual(self.w("> f.sql"), [("w", "f.sql")])
        self.assertEqual(self.w("echo x | tee -a f.sql"), [("w", "f.sql")])
        self.assertEqual(self.w("mv f.sql g.sql"), [("rm", "f.sql"), ("into", "g.sql")])
        self.assertEqual(self.w("cp a f.sql"), [("into", "f.sql")])
        self.assertEqual(self.w("rm -f f.sql"), [("rm", "f.sql")])
        self.assertEqual(self.w("truncate -s 0 f.sql"), [("w", "0"), ("w", "f.sql")])
        self.assertEqual(self.w("git checkout HEAD~1 -- f.sql"), [("tree", "f.sql")])
        self.assertEqual(self.w("git checkout HEAD~1 f.sql"), [("co", "HEAD~1")])
        self.assertEqual(self.w("git restore --source HEAD~1 f.sql"), [("tree", "f.sql")])
        self.assertEqual(self.w("git restore --source=v1 -- f.sql"), [("tree", "f.sql")])
        for line in ("git checkout -- f.sql", "git checkout HEAD -- f.sql", "git checkout f.sql", "git restore f.sql",
                     "git restore --source=HEAD f.sql", "git restore --staged f.sql", "git restore -s HEAD~1 --staged f.sql"):
            self.assertEqual(self.w(line), [("restore", "f.sql")], line)
        self.assertEqual(self.w("git mv f.sql g.sql"), [("rm", "f.sql"), ("into", "g.sql")])
        self.assertEqual(self.w("git rm f.sql"), [("rm", "f.sql")])
        self.assertEqual(self.w("perl -pi -e 's/a/b/' f.sql"), [("w", "f.sql")])
        self.assertEqual(self.w("dd if=/dev/zero of=f.sql"), [("w", "f.sql")])

    def test_reads_write_nothing(self):
        for line in ("cat f.sql", "grep -n x f.sql", "less f.sql", "git diff f.sql", "git log -- f.sql", "sed -n 1p f.sql",
                     "git rm --cached f.sql", "perl -Mstrict -ne print f.sql", "cat < f.sql",
                     "echo x 2>&1", "git status"):
            self.assertEqual(self.w(line), [], line)
            self.assertTrue(all(c.is_read(s) for s in c.parse(line)) or line.startswith(("sed", "git rm", "perl")), line)
        for line in ("ls -a .dev 2>/dev/null", "ls >/dev/null 2>&1", "git status 2> /dev/null", "cat x &>/dev/null"):
            self.assertTrue(c.is_read(c.parse(line)[0]), line)
        self.assertFalse(c.is_read(c.parse("ls > listing.txt")[0]))
        self.assertFalse(c.is_read(c.parse("pnpm test")[0]))
        self.assertFalse(c.is_read(c.parse("echo x > f")[0]))


class Paths(unittest.TestCase):
    def test_parts_not_prefixes(self):
        g = "apps/api/src/gen/**"
        self.assertTrue(c.path_match(g, "apps/api/src/gen/types.ts"))
        self.assertTrue(c.path_match(g, "apps/api/src/gen/a/b.ts"))
        self.assertFalse(c.path_match(g, "packages/ui/src/gen/x.ts"))
        self.assertFalse(c.path_match(g, "apps/api/src/generic/x.ts"))
        self.assertFalse(c.path_match(g, "apps/api/src/gen2/x.ts"))
        self.assertFalse(c.path_match(g, "../apps/api/src/gen/x.ts"))
        self.assertTrue(c.path_match("db/migrations", "db/migrations/0001.sql"))
        self.assertTrue(c.path_match("*.sql", "db/migrations/0001.sql"))
        self.assertFalse(c.path_match("db/*.sql", "db/migrations/0001.sql"))
        self.assertFalse(c.path_match("", "a"))
        self.assertFalse(c.path_match(None, None))


class Key(unittest.TestCase):
    def test_filters_and_masks_do_not_change_the_key(self):
        k = c.key("pnpm test")
        self.assertTrue(k)
        for line in ("pnpm test 2>&1 | tail -20", "pnpm test | head", "pnpm test || true", "pnpm test; echo done"):
            self.assertEqual(c.key(line), k, line)
        self.assertNotEqual(c.key("cd apps && pnpm test"), k)
        self.assertTrue(c.masked(c.parse("pnpm test | tail")))
        self.assertFalse(c.masked(c.parse("pnpm build && pnpm test")))


if __name__ == "__main__":
    unittest.main()
