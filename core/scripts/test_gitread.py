#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import common  # noqa: E402
import reader  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.top = Path(self.tmp.name)
        self.repo = self.top / 'code'
        self.repo.mkdir()
        for args in (('init', '-q', '-b', 'main'), ('config', 'user.name', 'Robin Vale'), ('config', 'user.email', 'a@example.invalid')):
            testenv.sh(self.repo, 'git', *args)
        (self.repo / 'app.py').write_text('print(1)\n')
        testenv.sh(self.repo, 'git', 'add', 'app.py')
        testenv.sh(self.repo, 'git', 'commit', '-q', '-m', 'first')
        self.index = self.repo / '.git' / 'index'
        self.stale()

    def stale(self):
        # the file's stat data no longer matches the index's, so a refresh would rewrite the index
        (self.repo / 'app.py').write_text('print(1)\n')
        os.utime(self.repo / 'app.py', (time.time() + 5, time.time() + 5))
        os.utime(self.index, (time.time() - 100, time.time() - 100))
        self.before = self.state()

    def tearDown(self):
        self.tmp.cleanup()

    def state(self):
        return self.index.read_bytes(), self.index.stat().st_mtime_ns, (self.repo / 'app.py').read_bytes()

    def test_the_setup_is_one_where_a_plain_git_status_does_rewrite_the_index(self):
        subprocess.run(['git', '-C', str(self.repo), 'status', '--porcelain'], capture_output=True, env={**os.environ, 'GIT_OPTIONAL_LOCKS': '1'})
        self.assertNotEqual(self.state(), self.before)

    def test_every_git_read_the_core_makes_leaves_the_index_untouched(self):
        for args in (('status', '--porcelain'), ('status', '--porcelain=v1', '-z', '--untracked-files=all', '--', 'app.py'),
                     ('diff', '--name-only'), ('diff', '--stat'), ('diff',), ('diff', '--quiet'), ('log', '-1', '--format=%H'), ('rev-parse', 'HEAD')):
            with self.subTest(args=args), mock.patch.dict(os.environ):
                for key in [k for k in os.environ if k.startswith(('GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY', 'GIT_CONFIG_VALUE', 'GIT_OPTIONAL'))]:
                    del os.environ[key]
                self.stale()
                common.git(self.repo, *args)
                self.assertEqual(self.state(), self.before)

    def test_a_program_the_tick_starts_inherits_the_setting_so_its_own_git_read_leaves_the_index_untouched(self):
        (self.top / 'slots').mkdir()
        adapter = self.top / 'slots' / 'findings'
        adapter.write_text(f'#!/bin/sh\ngit -C {self.repo} status --porcelain >/dev/null\ngit -C {self.repo} diff --stat >/dev/null\n'
                           'echo \'{"source": "app", "covers": "app", "read_at": null}\'\n')
        adapter.chmod(0o755)
        text, why = agent.answered(self.top, 'findings', 'sources')
        self.assertTrue(text, why)
        self.assertEqual(self.state(), self.before)

    def test_a_read_worker_starts_with_the_setting_in_its_own_environment(self):
        ws = testenv.workspace(self.top / 'ws')
        worker = reader.settings(ws, self.top / 'own')['env']
        self.assertEqual((worker['GIT_OPTIONAL_LOCKS'], worker['GIT_CONFIG_KEY_0'], worker['GIT_CONFIG_VALUE_0']),
                         ('0', 'diff.autoRefreshIndex', 'false'))

    def test_a_setting_the_person_already_holds_is_kept_and_ours_is_added_after_it(self):
        held = common.read_only_git({'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.editor', 'GIT_CONFIG_VALUE_0': 'true',
                                     'GIT_OPTIONAL_LOCKS': '1'})
        self.assertEqual((held['GIT_CONFIG_COUNT'], held['GIT_CONFIG_KEY_0'], held['GIT_CONFIG_KEY_1'], held['GIT_OPTIONAL_LOCKS']),
                         ('2', 'core.editor', 'diff.autoRefreshIndex', '1'))
        self.assertEqual(common.read_only_git(held), held)


class NothingAfterTheCall(unittest.TestCase):
    # git starts maintenance in the background, and it would write into a repository while a test compares it

    def test_no_git_call_of_a_test_starts_maintenance_whatever_settings_the_test_gives(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, origin, conf = testenv.workspace(Path(tmp) / 'ws'), Path(tmp) / 'origin.git', Path(tmp) / 'gitconfig'
            conf.write_text('[color]\n\tui = never\n')
            testenv.sh(tmp, 'git', 'init', '-q', '--bare', '-b', 'main', str(origin))
            own = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'color.ui', 'GIT_CONFIG_VALUE_0': 'never'}
            for n, given in enumerate(({}, {'GIT_CONFIG_GLOBAL': str(conf)}, own)):
                trace = Path(tmp) / f'trace-{n}'
                with self.subTest(given=given), mock.patch.dict(os.environ, {**given, 'GIT_TRACE': str(trace)}):
                    testenv.sh(ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'x')
                    testenv.sh(ws, 'git', 'push', '-q', str(origin), 'main')
                    testenv.sh(ws, 'git', 'fetch', '-q', str(origin), 'main')
                    self.assertIn('receive-pack', trace.read_text())
                    self.assertNotRegex(trace.read_text(), r'git (?:maintenance|gc)\b')

    def test_the_settings_a_machines_git_ships_with_reach_no_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            read = testenv.sh(tmp, 'git', 'config', '--list', '--show-origin').splitlines()
        self.assertEqual([line for line in read if line.startswith('file:')], [f'file:{testenv.ROOT}/gitconfig\tmaintenance.auto=false'])


if __name__ == '__main__':
    unittest.main()
