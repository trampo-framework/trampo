#!/usr/bin/env python3
"""A worker and a read worker cannot read the workspace's secret files, however a command spells them: the sandbox
denies the open, and a Read rule denies Claude's own file tools."""
import re
import sys
import tempfile
import unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import hooks  # noqa: E402
import instructions  # noqa: E402
import outward  # noqa: E402
import reader  # noqa: E402
import run  # noqa: E402

DIRS = ('', 'a/', 'a/b/', '.claude/', 'x/.claude/', '.claude/agents/', '.pi/', '.pi/agent/', 'config/')
NAMES = ('.env', '.env.local', '.env.production', '.env.test.local', '.env.example', '.env.sample', '.env-x', '.envrc', 'env',
         'a.env', '.env.', 'settings.json', 'settings.local.json', 'worker.settings.json', 'x.settings.json', 'settings.jsonc',
         'settings.json.bak', 'README.md', '.ENV', '.Env.local', 'Settings.json')
# `.env.*` also takes an empty suffix, a name no tool writes
OVER = ('.env.',)


def glob_re(g):
    """A deny glob as the sandbox and the Read rule read it: `**/` is any number of folders, `*` and `?` stay inside one,
    and a backslash takes the next character as it is."""
    out, i = '', 0
    while i < len(g):
        if g.startswith('**/', i):
            out, i = out + '(?:[^/]+/)*', i + 3
        elif g[i] == '\\':
            out, i = out + re.escape(g[i + 1]), i + 2
        else:
            out, i = out + {'*': '[^/]*', '?': '[^/]'}.get(g[i], re.escape(g[i])), i + 1
    return re.compile(out)


def denied(path, globs, allows=()):
    """Whether the sandbox denies reading `path`: an `allowRead` entry re-opens a path inside a `denyRead` glob."""
    return any(glob_re(g).fullmatch(path) for g in globs) and not any(glob_re(a).fullmatch(path) for a in allows)


class Globs(unittest.TestCase):
    def test_the_globs_deny_what_the_hook_calls_secret_across_a_generated_sample(self):
        root = '/w/tree'
        globs, allows = common.secret_globs(root), common.example_globs(root)
        for rel in (d + n for d in DIRS for n in NAMES):
            name = rel.rsplit('/', 1)[-1]
            hook, glob = bool(hooks.secret_path(f'{root}/{rel}')), denied(f'{root}/{rel}', globs, allows)
            if name != name.lower():
                self.assertFalse(glob, rel)
            elif name in OVER:
                self.assertEqual((hook, glob), (False, True), rel)
            else:
                self.assertEqual(hook, glob, rel)

    def test_the_hooks_own_examples_are_all_denied(self):
        for name in (*hooks.SECRET_EXAMPLES, *hooks.SETTINGS_EXAMPLES):
            if hooks.secret_path(f'/w/{name}'):
                self.assertTrue(denied(f'/w/{name}', common.secret_globs('/w')), name)

    def test_every_glob_starts_at_an_absolute_root_so_linux_reads_it(self):
        for g in common.secret_globs('/w/tree'):
            self.assertTrue(g.startswith('/w/tree/'), g)

    def test_a_read_rule_takes_the_roots_glob_characters_as_they_are(self):
        root = '/br[1]/t*?/x\\y'
        rules = common.secret_reads(root)
        self.assertEqual(rules[0], 'Read(//br\\[1\\]/t\\*\\?/x\\\\y/.env)')
        self.assertIn('Read(//br\\[1\\]/t\\*\\?/x\\\\y/**/.env.*)', rules)
        self.assertTrue(denied(f'{root}/.e' 'nv', [rules[0][6:-1]]))
        self.assertFalse(denied('/br1/t*?/x\\y/.env', [rules[0][6:-1]]))

    def test_the_example_files_the_hook_leaves_readable_are_readable_in_the_sandbox(self):
        for rel in ('.env.example', 'a/b/.env.sample'):
            self.assertFalse(hooks.secret_path(f'/w/{rel}'), rel)
            self.assertFalse(denied(f'/w/{rel}', common.secret_globs('/w'), common.example_globs('/w')), rel)
        self.assertTrue(denied('/w/.env.local', common.secret_globs('/w'), common.example_globs('/w')))
        self.assertEqual(common.example_globs('/w'), ['/w/.env.example', '/w/.env.sample', '/w/**/.env.example', '/w/**/.env.sample'])


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.ws = testenv.workspace(top / 'ws')
        self.tree = top / 'tree'
        self.tree.mkdir()

    def tearDown(self):
        self.tmp.cleanup()


class Worker(Case):
    def test_a_workers_sandbox_denies_reading_secret_files_in_its_tree_and_the_workspace(self):
        box = run.sandbox(self.ws, 'W-1', self.tree)['filesystem']
        ws, tree = str(self.ws.resolve()), str(self.tree)
        roots = list(dict.fromkeys([tree, str(self.tree.resolve()), ws]))
        self.assertEqual(box['denyRead'], [g for r in roots for g in common.secret_globs(r)])
        self.assertEqual(box['allowRead'], [g for r in roots for g in common.example_globs(r)])
        self.assertIn(f'{tree}/.env', box['denyRead'])
        self.assertIn(f'{ws}/**/.env.*', box['denyRead'])

    def test_a_workers_file_tools_are_denied_the_same_files(self):
        out = run.settings(self.ws, 'W-1', self.tree)
        ws, tree = str(self.ws.resolve()), str(self.tree)
        rules = [r for root in dict.fromkeys([tree, str(self.tree.resolve()), ws]) for r in common.secret_reads(root)]
        self.assertEqual(out['permissions']['deny'], [*outward.denied(self.ws), *rules, *instructions.edit_rules(ws)])
        self.assertIn(f'Read(/{tree}/.env)', rules)

    def test_the_team_credential_folders_stay_denied_alongside(self):
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + 'run:\n  credential_dirs:\n    - ~/.cloud-keys\n')
        box = run.sandbox(self.ws, 'W-1', self.tree)['filesystem']
        self.assertEqual(box['denyRead'][0], '~/.cloud-keys')

    def test_the_settings_are_the_same_each_time_they_are_built(self):
        (self.tree / '.env').write_text('A=1\n')
        first = run.settings(self.ws, 'W-1', self.tree)
        (self.tree / 'b').mkdir()
        (self.tree / 'b' / '.env.local').write_text('B=1\n')
        self.assertEqual(first, run.settings(self.ws, 'W-1', self.tree))


class Reader(Case):
    def test_a_read_worker_is_denied_the_workspaces_secret_files_in_both_layers(self):
        own = self.ws / 'sessions' / 'R-1'
        out = reader.settings(self.ws, own)
        ws = str(self.ws.resolve())
        self.assertEqual(out['sandbox']['filesystem']['denyRead'], common.secret_globs(ws))
        self.assertEqual(out['sandbox']['filesystem']['allowRead'], common.example_globs(ws))
        self.assertEqual(out['permissions']['deny'], [*reader.denied(self.ws), *common.secret_reads(ws)])


if __name__ == '__main__':
    unittest.main()
