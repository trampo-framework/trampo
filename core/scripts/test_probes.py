#!/usr/bin/env python3
"""Readiness probes: each tool an item declares runs once, before dispatch, under the sandbox its worker gets."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import run  # noqa: E402
from test_run import DispatchWorld  # noqa: E402

RUNNER = '''#!/usr/bin/env python3
import shutil, subprocess, sys
shutil.copy(sys.argv[1], sys.argv[3])
sys.exit(subprocess.run(['sh', '-c', sys.argv[2]]).returncode)
'''



TOKEN = 'ghp_' + 'abcdefghijklmnopqrstuvwxyz0123456789ab'

class Probes(DispatchWorld):
    def setUp(self):
        super().setUp()
        self.seen = Path(self.tmp.name) / 'seen-settings.json'
        fake = Path(self.tmp.name) / 'fake-runner'
        fake.write_text(RUNNER)
        fake.chmod(0o755)
        self.runner(str(fake), '{settings}', '{command}', str(self.seen))

    def runner(self, *argv):
        cfg = self.ws / 'workspace.yaml'
        head = cfg.read_text().split('run:\n')[0]
        cfg.write_text(head + 'run:\n  probe_runner:\n' + ''.join(f"    - '{a}'\n" for a in argv))

    def declare(self, *lines, hosts='- W-1: none\n'):
        self.ready(hosts=hosts)
        f = self.ws / 'sessions/export/readiness.md'
        f.write_text(f.read_text() + '\n## Probes\n' + ''.join(f'- {line}\n' for line in lines))

    def probe(self, status=0):
        return self.cmd('probe', 'W-1', '--worktree', str(self.tree), status=status)

    def test_nothing_runs_when_the_item_declares_no_probe(self):
        self.declare('W-2: true')
        said = self.probe()
        self.assertIn('no probes declared for W-1', said)
        self.assertFalse(self.seen.exists())

    def test_nothing_runs_from_a_heading_that_is_not_exactly_probes(self):
        self.declare('W-1: true')
        f = self.ws / 'sessions/export/readiness.md'
        f.write_text(f.read_text().replace('## Probes', '## Probes (results)'))
        self.assertIn('no probes declared for W-1', self.probe())
        self.assertFalse(self.seen.exists())

    def test_a_passing_probe_passes_and_a_failing_one_comes_back_as_one_numbered_ask_with_its_fix(self):
        self.declare('W-1: true', 'W-1: echo "Could not resolve host: registry.example.com" >&2; exit 6',
                     "W-1: echo 'touch: /opt/cache/x: Operation not permitted' >&2; exit 1")
        said = self.probe(status=1)
        self.assertIn('pass: true', said)
        self.assertRegex(said, r'(?m)^1\. .*exited 6')
        self.assertRegex(said, r'(?m)^2\. .*exited 1')
        self.assertIn('run: allowed_domains', said)
        self.assertIn('run: writable_dirs', said)
        self.assertIn('before any dispatch', said)

    def test_the_probe_runs_under_the_sandbox_the_items_worker_gets(self):
        self.declare('W-1: true', hosts='- W-1: none\n')
        self.probe()
        tree = Path(run.os.path.realpath(self.tree))
        box = run.settings(self.ws, 'W-1', tree, [])['sandbox']
        self.assertEqual(json.loads(self.seen.read_text()), run.probe_settings(box))
        self.assertEqual(json.loads(self.seen.read_text())['filesystem'], box['filesystem'])

    def test_the_settings_file_holds_every_key_the_sandbox_runtime_requires(self):
        self.declare('W-1: true')
        self.probe()
        got = json.loads(self.seen.read_text())
        for part, keys in (('network', ('allowedDomains', 'deniedDomains')), ('filesystem', ('denyRead', 'allowWrite', 'denyWrite'))):
            for key in keys:
                self.assertIsInstance(got[part][key], list, f'{part}.{key}')

    def test_a_runner_that_refuses_its_settings_could_not_run_the_tool(self):
        refuse = Path(self.tmp.name) / 'refusing-runner'
        refuse.write_text('#!/bin/sh\necho "network.deniedDomains: Required. Refusing to run" >&2\nexit 1\n')
        refuse.chmod(0o755)
        self.runner(str(refuse), '{settings}', '{command}')
        self.declare('W-1: true')
        said = self.probe(status=1)
        self.assertIn('could not run', said)
        self.assertNotIn('failed,', said)

    def test_a_host_dispatch_refuses_is_refused_to_the_probe_with_the_same_words_and_nothing_runs(self):
        self.declare('W-1: true', hosts='- W-1: db.prod.example.com\n')
        said = self.probe(status=1)
        self.assertIn('db.prod.example.com is not under run: allowed_domains', said)
        self.assertFalse(self.seen.exists())
        self.assertIn('db.prod.example.com is not under run: allowed_domains', self.go(status=1))

    def test_a_run_named_after_an_item_is_refused_to_the_probe_as_to_dispatch(self):
        self.declare('W-1: true')
        said = self.cmd('probe', 'W-1', '--worktree', str(self.tree), status=1, run_name='W-1')
        self.assertIn('named after', said)
        self.assertFalse(self.seen.exists())

    def test_a_secret_in_a_path_the_fix_names_is_masked(self):
        self.declare(f"W-1: echo 'touch: /tmp/{TOKEN}/x: Operation not permitted' >&2; exit 1")
        said = self.probe(status=1)
        self.assertNotIn(TOKEN, said)
        self.assertIn('run: writable_dirs', said)

    def test_the_probe_gets_the_workers_environment_and_not_the_controllers(self):
        self.declare('W-1: test -z "$CONTROLLER_TOKEN" && test -n "$XDG_CACHE_HOME" && test -n "$PIP_CACHE_DIR" '
                     '&& test "$TRAMPO_WORKER" = W-1')
        with mock.patch.dict(run.os.environ, {'CONTROLLER_TOKEN': 'held-by-the-controller'}):
            said = self.probe()
        self.assertIn('pass:', said)

    def test_the_probe_is_denied_what_the_team_and_dispatch_hide_from_the_worker(self):
        conf = self.ws / '.claude' / 'settings.json'
        conf.parent.mkdir(exist_ok=True)
        conf.write_text(json.dumps({'env': {'GITHUB_TOKEN': 'x', 'TIDE_KEY': 'x', 'TIDE': 'high', 'DEPTH': 3}, 'sandbox': {
            'network': {'deniedDomains': ['example.invalid']},
            'credentials': {'envVars': [{'name': 'TIDE_KEY', 'mode': 'deny'}], 'files': [{'path': '/keys/tide', 'mode': 'deny'}]}}}))
        self.declare('W-1: test -z "$GITHUB_TOKEN$TIDE_KEY" && test "$TIDE$DEPTH" = high3')
        self.assertIn('pass:', self.probe())
        seen = json.loads(self.seen.read_text())
        self.assertEqual(seen['network']['deniedDomains'], ['example.invalid'])
        self.assertIn('/keys/tide', seen['filesystem']['denyRead'])

    def test_a_runner_that_is_not_there_proves_nothing(self):
        self.runner('no-such-probe-runner', '{settings}', '{command}')
        self.declare('W-1: true')
        said = self.probe(status=1)
        self.assertIn('could not run', said)
        self.assertNotIn('pass:', said)

    def test_a_probe_that_hangs_is_stopped_and_fails(self):
        self.declare('W-1: sleep 5')
        with mock.patch.object(run, 'PROBE_SECONDS', 1):
            said = self.probe(status=1)
        self.assertIn('timed out', said)

    def test_a_secret_the_probe_prints_is_masked(self):
        self.declare('W-1: echo "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789" >&2; exit 3')
        said = self.probe(status=1)
        self.assertNotIn('abcdefghijklmnopqrstuvwxyz0123456789', said)
        self.assertIn('exited 3', said)

    def test_a_runner_that_names_no_command_is_refused(self):
        self.runner('sh', '{settings}')
        self.declare('W-1: true')
        self.assertIn('{command}', self.probe(status=1))


if __name__ == '__main__':
    unittest.main()
