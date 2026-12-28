#!/usr/bin/env python3
import errno
import json
import os
import shutil
import subprocess
import sys
import time
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402
import run  # noqa: E402
import test_approval  # noqa: E402

SHELLS = ('Bash', 'PowerShell', 'mcp__box__ctx_execute', 'mcp__box__ctx_execute_file', 'mcp__box__ctx_batch_execute')
RIGHT = 'sets it right in a terminal of their own'
SECRET = '.' + 'env'


class Case(test_approval.Case):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.open_again)
        self.top = common.config_dir()
        shutil.rmtree(self.top, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.top, True)
        self.other = Path(self.tmp.name) / 'elsewhere'
        self.other.mkdir()
        self.settings = self.ws / 'workspace.yaml'
        self.good = self.settings.read_text()
        self.assertIsNone(self.bash('ls'))

    def open_again(self):
        for f in (self.ws, *self.ws.rglob('*')) if self.ws.is_dir() else ():
            if not f.is_symlink() and f.is_dir():
                f.chmod(0o755)

    def refused(self, why, *named):
        self.assertIn(RIGHT, why or 'open')
        for name in named:
            self.assertIn(str(name), why)

    def real(self, step='gate', **data):
        given = {'session_id': 'c1', 'cwd': str(self.ws), 'transcript_path': str(Path(self.tmp.name) / 'none.jsonl'), **data}
        return subprocess.run([sys.executable, '-B', str(HERE / 'hooks.py'), step], input=json.dumps(given), capture_output=True, text=True, cwd='/')

    def spoiled(self, f, folder=False):
        old = f.with_name('put-aside')
        ways = {'closed': lambda: f.chmod(0), 'pipe': lambda: os.mkfifo(f), 'link': lambda: f.symlink_to('/made-up-nowhere'),
                'other kind': lambda: f.write_text('x') if folder else f.mkdir()}
        for way, spoil in ways.items():
            if way != 'closed':
                f.rename(old)
            spoil()
            with self.subTest(f.name, way=way):
                yield way
            if way == 'closed':
                f.chmod(0o755 if folder else 0o644)
            else:
                f.rmdir() if f.is_dir() and not f.is_symlink() else f.unlink()
                old.rename(f)
            self.assertIsNone(self.bash('ls'), way)


class Settings(Case):
    def test_a_file_that_cannot_be_read_refuses_a_command_and_a_write_by_each_tool_and_reading_goes_on(self):
        (self.ws / 'notes.md').write_text('x')
        for _ in self.spoiled(self.settings):
            for tool in SHELLS:
                given = {'commands': ['ls']} if 'batch' in tool else {'code': 'ls', 'language': 'shell'} if 'ctx' in tool else {'command': 'ls'}
                self.refused(self.gate(tool, given), self.settings)
            for tool, key in hooks.FILE_TOOLS.items():
                self.refused(self.gate(tool, {key: str(self.ws / 'notes.md')}), self.settings)
            self.assertIsNone(self.gate('Read', {'file_path': str(self.ws / 'notes.md')}))
            self.assertIsNone(self.gate('Grep', {'pattern': 'x', 'path': str(self.ws / 'notes.md')}))
            self.assertIn('secrets', self.gate('Read', {'file_path': str(self.ws / SECRET)}) or 'open')

    def test_a_text_that_is_no_settings_file_refuses(self):
        for held in (b'\xff\xfe\x00s', b'storage: git\n' + b'# x\n' * common.SETTINGS_CAP, b'- one\n- two\n', b'just words\n', b'n: ' + b'9' * 5000):
            self.settings.write_bytes(held)
            self.refused(self.bash('ls'), self.settings)
        with mock.patch.object(common, 'plain_text', side_effect=OSError(errno.EIO, 'no answer')):
            self.assertTrue(common.bad_settings(self.ws))

    def test_an_old_an_empty_and_a_commented_file_go_on(self):
        for held in ('', '\n', '# only a comment\n', '  # one\n\n# two\n', self.good.replace('\n', '\r\n'), 'storage: git\n', 'team: a\nodd line\n'):
            self.settings.write_bytes(held.encode())
            self.assertIsNone(self.bash('ls'), held)

    def test_the_real_gate_refuses_and_a_person_can_set_it_right_without_a_restart(self):
        given = {'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}
        self.settings.chmod(0)
        said = self.real(**given)
        self.assertEqual(said.returncode, 2)
        self.refused(said.stderr, self.settings, 'Permission denied', 'chmod u+rwX')
        self.settings.chmod(0o644)
        self.assertEqual(self.real(**given).returncode, 0)

    def test_a_person_is_told_once_each_time_at_the_end_of_the_turn(self):
        told = lambda: json.loads(self.real('needs-you', last_assistant_message='Done.').stdout or '{}').get('systemMessage', '')
        self.assertEqual(told(), '')
        for _ in range(2):
            self.settings.chmod(0)
            self.assertIn(str(self.settings), told())
            self.assertEqual(told(), '')
            self.settings.chmod(0o644)
            self.assertEqual(told(), '')

    def test_a_file_that_is_away_for_a_moment_is_looked_at_again(self):
        self.settings.unlink()
        with mock.patch.object(hooks.time, 'sleep', lambda s: self.settings.write_text(self.good)):
            self.assertIsNone(self.bash('ls'))


class Away(Case):
    def test_a_session_elsewhere_is_refused_while_its_workspace_cannot_be_read(self):
        act = f'{self.ws}/deliver.sh refund-letter'
        for spoil in (lambda: self.settings.rename(self.ws / 'kept'), lambda: self.settings.chmod(0), lambda: self.ws.chmod(0)):
            spoil()
            for cwd in (self.ws, self.other):
                self.refused(self.bash(act, cwd=cwd), 'workspace.yaml')
            self.assertIsNone(self.gate('Read', {'file_path': str(self.other / 'x')}, cwd=self.other))
            self.ws.chmod(0o755)
            if (self.ws / 'kept').exists():
                (self.ws / 'kept').rename(self.settings)
            self.settings.chmod(0o644)
        self.assertIn('gated action', self.bash(act, cwd=self.other))

    def test_a_folder_that_was_moved_refuses_in_that_session_and_not_in_a_new_one(self):
        new = self.ws.with_name('new-place')
        self.ws.rename(new)
        said = self.bash('ls', cwd=self.other)
        self.refused(said, 'the folder is gone', 'a new session in the new place works')
        for cwd in (self.other, new):
            self.assertEqual(self.real(tool_name='Bash', tool_input={'command': 'ls'}, cwd=str(cwd), session_id='fresh').returncode, 0)
        self.refused(self.bash('ls', cwd=new), 'the folder is gone')
        new.rename(self.ws)

    def test_a_worker_whose_workspace_is_gone_is_refused_by_its_binding(self):
        testenv.sh(self.other, 'git', 'init', '-q')
        run.bind(str(self.other), self.ws, 'export', 'W-1')
        self.settings.chmod(0)
        call = {'tool_name': 'Bash', 'tool_input': {'command': 'ls'}, 'cwd': str(self.other), 'session_id': 'w9'}
        self.refused(hooks.gate_why(call), self.settings)
        self.assertIsNone(hooks.gate_why({**call, 'cwd': self.tmp.name}))

    def test_a_closer_one_does_not_take_its_place(self):
        near = testenv.workspace(self.other / 'near')
        (near / 'telemetry/events').mkdir(parents=True)
        self.settings.chmod(0)
        self.refused(self.bash('ls', cwd=near), self.settings)


class Others(Case):
    def test_each_thing_a_gate_relies_on_refuses_when_it_is_there_and_cannot_be_read(self):
        for rel, folder in (('slots', True), ('.trampo/state/ask', True), ('memory/shared/grants.md', False)):
            f = self.ws / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.mkdir() if folder else f.write_text('# Grants\n')
            for _ in self.spoiled(f, folder):
                self.refused(self.bash('ls'), f)
                self.refused(self.bash('./deliver.sh refund-letter'), f)

    def test_the_machines_own_records_refuse_when_they_cannot_be_read(self):
        (self.top / 'bound').mkdir(exist_ok=True)
        (self.top / 'sittings/c1.origin').write_text('{}')
        (self.top / 'sittings/c1.also').write_text('')
        for rel, folder in (('sittings', True), ('bound', True), ('sittings/c1', False), ('sittings/c1.origin', False), ('sittings/c1.also', False)):
            for _ in self.spoiled(self.top / rel, folder):
                self.refused(self.bash('ls', cwd=self.other), self.top / rel)
        for held in ('', 'no path'):
            (self.top / 'sittings/c1').write_text(held)
            self.refused(self.bash('ls', cwd=self.other), 'it names no folder')

    def test_a_record_with_more_lines_names_its_workspace_first(self):
        (self.top / 'sittings/c1').write_text(f'{self.ws}\norigin main\n')
        self.settings.chmod(0)
        self.refused(self.bash('ls', cwd=self.other), self.settings)

    def test_what_never_was_there_is_no_fault(self):
        for rel in ('slots', '.trampo/state/ask', 'memory/shared/grants.md'):
            self.assertFalse((self.ws / rel).exists())
        self.assertIsNone(self.bash('ls'))
        shutil.rmtree(self.top)
        self.assertIsNone(self.bash('ls'))
        self.assertIsNone(self.gate('Write', {'file_path': str(self.ws / 'notes.md'), 'content': 'x'}))
        self.assertTrue((self.top / 'sittings/c1').exists())

    def test_a_session_with_no_record_and_no_workspace_goes_on(self):
        shutil.rmtree(self.top)
        for name in ('c1', None, 'x/../y'):
            self.assertIsNone(common.unreadable_basis(name, self.other))
        self.assertIsNone(self.bash('ls', cwd=self.other))

    def test_another_tools_file_of_this_name_goes_on(self):
        code = Path(self.tmp.name) / 'code'
        code.mkdir()
        for held in ('- a\n- b\n', 'packages: x\n' + '# x\n' * common.SETTINGS_CAP):
            (code / 'workspace.yaml').write_text(held)
            self.assertIsNone(self.bash('ls', cwd=code))
        (code / 'workspace.yaml').chmod(0)
        self.assertEqual(self.real(tool_name='Bash', tool_input={'command': 'ls'}, cwd=str(code)).returncode, 0)
        self.assertIsNone(self.bash('ls'))
        self.settings.chmod(0)
        self.refused(self.bash('ls'), self.settings)
        self.settings.chmod(0o644)
        (code / 'workspace.yaml').unlink()
        self.assertIsNone(self.bash('ls', cwd=code))

    def test_a_worker_goes_on_past_what_its_sandbox_hides(self):
        hidden = mock.Mock(side_effect=PermissionError(errno.EPERM, 'Operation not permitted'))
        with mock.patch.object(common, 'open_plain', hidden), mock.patch.object(common.os, 'scandir', hidden):
            self.assertIsNone(common.unreadable_basis('c1', self.ws, boxed=True))
            self.assertTrue(common.unreadable_basis('c1', self.ws))
        self.settings.chmod(0)
        self.assertTrue(common.unreadable_basis('c1', self.ws, boxed=True))


class TakenAway(Case):
    def test_no_command_and_no_write_tool_changes_the_machines_own_records(self):
        (self.top / 'bound').mkdir(exist_ok=True)
        top, one = self.top, self.top / 'sittings/c1'
        for cmd in (f'mv {top}/sittings {top}/x', f'mv {one} /tmp/x', f'rm {one}', f'rm -rf {top}/sittings', f'rm {top}/sit*/c1', f'ln -sfn /tmp/x {one}', f'ln -sfn /tmp/x {top}/sittings',
                    f'echo x > {one}', f'cp /tmp/x {one}', f'mv /tmp/x {one}', f'tee {one} < /tmp/x', f'find {top}/sittings -delete', f"python3 -c \"import os; os.remove('{one}')\"",
                    f'cd {top} && mv sittings x', f'cd {top} && ln -sfn /tmp/x sittings', f'cd {top}/sittings && echo x > c1', f'cd {top}/sittings && rm c1', f'cd {top} && echo x>sittings/c1',
                    f'mv {top}/bound {top}/x', f'mv {top} {top}.old', f'cd {top.parent} && mv {top.name} x', f'rm -rf {top.parent}'):
            self.assertIn('the assistant never writes them', self.bash(cmd) or 'open', cmd)
            self.assertIn('the assistant never writes them', self.bash(cmd, cwd=self.other) or 'open', cmd)
        for tool, key in hooks.FILE_TOOLS.items():
            for f in (one, top / 'sittings/other', top / 'bound/x'):
                self.assertIn('the assistant never writes them', self.gate(tool, {key: str(f)}) or 'open')

    def test_a_long_line_of_removals_is_read_in_time_and_one_that_takes_a_record_is_still_seen(self):
        line = 'cd a && rm b; ' * 2500
        began = time.monotonic()
        self.assertIsNone(hooks.declared_why(line, None, str(self.other)))
        self.assertLess(time.monotonic() - began, 3)
        (self.other / 'linked').symlink_to(self.top)
        for last in (f'rm -rf {self.top}/sittings', 'rm -rf linked/sittings', f'rm -rf {self.top}/sit*', f'rm -rf {self.top.parent}'):
            self.assertIsNotNone(hooks.declared_why(f'rm b; {last}', None, str(self.other)), last)

    def test_the_bridges_folder_is_not_taken_away(self):
        self.asks({'ev': 'ask', 'key': 'k1', 'subject': 'refund-letter'})
        for cmd in ('mv .trampo/state/ask x', 'mv .trampo/state x', 'rm -rf .trampo/state/ask', 'ln -sfn /tmp/x .trampo/state/ask', 'cd .trampo/state && mv ask x', 'cp x.jsonl .trampo/state/ask/',
                    f'mv {self.ws}/.trampo/state/ask /tmp/x'):
            self.assertIn('ask-a-person records', self.bash(cmd) or 'open', cmd)

    def test_reading_them_and_the_same_names_elsewhere_go_on(self):
        self.asks({'ev': 'ask', 'key': 'k1', 'subject': 'refund-letter'})
        top = self.top
        for cmd in (f'ls -l {top}/sittings', f'cat {top}/sittings/c1 2>/dev/null', f'grep -c x {top}/sittings/c1 > /tmp/o', f'cd {top} && ls 2>/dev/null | wc -l', f'cd {top} && cat user 2>&1 | head',
                    'ls .trampo/state/ask', 'cat .trampo/state/ask/desk.jsonl > /tmp/x', 'mv notes.md ask', 'mkdir -p sittings && mv a sittings/', 'rm -rf bound', 'echo "sittings moved" >> notes.md',
                    'rm .trampo/state/hook-log.jsonl', 'mv sessions/a sessions/b', 'git commit -m "say what trampo/sittings holds"', 'rm -rf /tmp/made-up-build'):
            self.assertIsNone(self.bash(cmd), cmd)

    def test_a_hundred_ordinary_calls_go_on(self):
        (self.ws / 'notes.md').write_text('x')
        shapes = ('ls {n}', 'cat notes.md', 'echo {n} >> notes.md', 'mkdir -p out/{n} && mv notes.md out/{n}/', 'git status', 'git log -{n}', 'python3 -c "print({n})"', 'rm -f out/{n}/a', 'cd out && ls', 'grep -n x notes.md | head -{n}')
        for n in range(100):
            self.assertIsNone(self.bash(shapes[n % 10].format(n=n + 1)))
        log = common.state_dir(self.ws) / 'hook-log.jsonl'
        self.assertNotIn('skipped', log.read_text() if log.exists() else '')


if __name__ == '__main__':
    unittest.main()
