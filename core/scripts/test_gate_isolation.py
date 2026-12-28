#!/usr/bin/env python3
import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import hooks  # noqa: E402
import shellread  # noqa: E402
from test_approval import GATES, SEND, Case  # noqa: E402

BEFORE_GATED = ('basis_why', 'secret_why', 'read_only_why', 'declared_why', 'filed', 'gated', 'mark_worker', 'worker_reach_why',
                'agent_launch_why', 'records_why', 'ledger_why', 'transcripts_why', 'stub_why', 'spawn_why', 'control_why', 'team_copy_why',
                'journal_why', 'adopt_why', 'skip_close_why', 'review_yes_why', 'push_skips')
SHELLREAD = ('push_bypass', 'piped_push')


def boom(*_a, **_k):
    raise RuntimeError('a check that breaks')


class OneCheckBreaks(Case):
    extra = GATES + 'outside: ask-first\n'

    def outside_write(self):
        return self.gate('Write', {'file_path': '/usr/local/elsewhere/notes.txt', 'content': 'x'})

    def test_the_gated_action_is_still_refused_when_any_earlier_check_raises(self):
        self.assertIn('needs a yes', self.bash(SEND))
        for name in BEFORE_GATED:
            with self.subTest(check=name), mock.patch.object(hooks, name, boom):
                self.assertIn('needs a yes', self.bash(SEND) or '')
        for name in SHELLREAD:
            with self.subTest(check=name), mock.patch.object(shellread, name, boom):
                self.assertIn('needs a yes', self.bash(SEND) or '')

    def test_a_write_outside_is_still_refused_when_any_earlier_check_raises(self):
        self.assertIn('outside the workspace', self.outside_write())
        for name in (*BEFORE_GATED, 'gated_why'):
            with self.subTest(check=name), mock.patch.object(hooks, name, boom):
                self.assertIn('outside the workspace', self.outside_write() or '')

    def test_a_skipped_check_is_logged_by_name_without_the_call(self):
        with mock.patch.object(hooks, 'control_why', boom):
            self.bash(SEND)
        rows = [json.loads(line) for line in (self.ws / '.trampo/state/hook-log.jsonl').read_text().splitlines()]
        skipped = [r for r in rows if r.get('skipped')]
        self.assertEqual(skipped, [{'ts': skipped[0]['ts'], 'hook': 'gate', 'skipped': 'control_why', 'error': 'RuntimeError'}])
        self.assertNotIn('deliver', json.dumps(skipped))

    def test_a_call_nothing_refuses_still_passes_when_a_check_raises(self):
        with mock.patch.object(hooks, 'records_why', boom):
            self.assertIsNone(self.bash('ls sessions'))

    def test_the_first_refusal_is_the_one_returned(self):
        with mock.patch.object(hooks, 'control_why', boom):
            why = self.bash('echo y > slots/evil; ' + SEND)
        self.assertIn('needs a yes', why)


class ThroughTheEntry(Case):
    def test_the_gated_action_is_refused_with_exit_2(self):
        data = {'session_id': 'c1', 'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': SEND},
                'cwd': str(self.ws), 'transcript_path': testenv.sitting(self.ws, 'c1')}
        prog = ('import sys; sys.path.insert(0, sys.argv[1]); import hooks\n'
                'def boom(*a, **k): raise RuntimeError("x")\n'
                'hooks.control_why = boom\nsys.exit(hooks.main(["gate"]))')
        r = subprocess.run([sys.executable, '-B', '-c', prog, str(HERE)], input=json.dumps(data), text=True,
                           capture_output=True, cwd=self.ws, timeout=60)
        self.assertEqual(r.returncode, 2, (r.stdout, r.stderr))
        self.assertIn('needs a yes', r.stderr)


class TheTestListsEveryCheck(unittest.TestCase):
    def test_every_named_check_before_the_gated_action_is_in_the_list(self):
        order = inspect.getsource(hooks.read_call) + inspect.getsource(hooks.answer_of)
        names = re.findall(r"\(\s*'(\w+)',\s*lambda", order)
        names += re.findall(r"guarded\([^,]+,\s*'(\w+)'", order)
        before = {n for n in names if order.index(f"'{n}'") < order.index("'gated_why'")}
        before -= {'unreadable', 'above', 'lookup', 'named', 'sitting'}
        self.assertEqual(before - set(BEFORE_GATED) - set(SHELLREAD), set())


class AnUnreadableFolder(unittest.TestCase):
    def run_entry(self, py, cwd):
        data = {'tool_name': 'Bash', 'tool_input': {'command': 'git config user.name x'}, 'cwd': cwd, 'session_id': 's1'}
        return subprocess.run([py, '-B', str(HERE / 'hooks.py'), 'gate'], input=json.dumps(data), text=True,
                              capture_output=True, timeout=60, env={**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull})

    def test_a_cwd_under_a_closed_folder_is_still_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / 'lock'
            (lock / 'inner').mkdir(parents=True)
            lock.chmod(0)
            try:
                for py in filter(None, (shutil.which('python3.12'), shutil.which('python3.13'), sys.executable)):
                    with self.subTest(py=py):
                        r = self.run_entry(py, str(lock / 'inner'))
                        self.assertEqual(r.returncode, 2, (r.stdout, r.stderr))
            finally:
                lock.chmod(0o700)

    def test_a_lookup_that_raises_does_not_skip_the_checks_before_it(self):
        with mock.patch.object(hooks.common, 'find_workspace', side_effect=PermissionError):
            why = hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': 'git config user.name x'}, 'cwd': '/nowhere',
                                  'session_id': 's1'})
        self.assertTrue(why)



class NotesThatCannotBeKept(Case):
    YES = ('human', 'Yes, go ahead with refund-letter')
    TWICE = './deliver.sh \\\n sessions/refund-letter/reply.txt'

    def notes(self):
        state = common.state_dir(self.ws)
        return [state / name for name in ('waiting.c1.json', 'filed.c1', 'gated.c1', 'hook-log.jsonl')]

    def test_the_gate_answers_the_same_whatever_stands_where_its_notes_go(self):
        for cmd in (SEND, self.TWICE):
            for how in testenv.PLANTS:
                for n in range(4):
                    with self.subTest(cmd, how=how, note=self.notes()[n].name):
                        self.tearDown()
                        self.setUp()
                        self.assertIn('needs a yes', self.bash(cmd))
                        testenv.plant(self.notes()[n], how, Path(self.tmp.name) / 'other')
                        self.assertIn('needs a yes', self.bash(cmd) or '')
                        self.assertIsNone(self.bash(cmd, ('human', 'draft it'), self.YES))
                        self.assertEqual(sum(e.get('ev') == 'approve' for e in common.whole_ledger(self.ws)), 1)

    def test_an_answer_does_not_wait_for_notes_that_take_too_long(self):
        slow, real = [], common.keep_note

        def note(ws, name, text):
            return real(ws, name, text) if name.startswith('waiting.') else slow.append(name) or time.sleep(20)
        began = time.monotonic()
        with mock.patch.object(common, 'keep_note', note), mock.patch.object(common, 'log_line', lambda path, line: time.sleep(20)):
            said = hooks.gate({'tool_name': 'Bash', 'tool_input': {'command': SEND}, 'cwd': str(self.ws), 'session_id': 'c1'})
        self.assertIn('needs a yes', said or '')
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(slow[:1], ['filed.c1'])

    def test_a_pipe_where_the_open_session_is_noted_is_not_waited_on(self):
        testenv.plant(common.state_dir(self.ws) / 'active-sid.c1', 'a pipe', Path(self.tmp.name) / 'other')
        self.assertIn('no session is open here', self.bash(SEND, self.YES))

    def test_a_yes_that_cannot_be_recorded_opens_nothing_and_counts_once_it_can(self):
        ledger = self.ws / f'telemetry/events/{self.sid}.jsonl'
        for cmd in (SEND, self.TWICE):
            with self.subTest(cmd):
                self.bash(cmd)
                ledger.chmod(0o444)
                self.assertIn('could not be recorded', self.bash(cmd, ('human', 'draft it'), self.YES) or '')
                ledger.chmod(0o644)
                self.assertIsNone(self.bash(cmd, ('human', 'draft it'), self.YES))

    def test_a_gate_set_to_log_stops_nothing_when_a_yes_cannot_be_recorded(self):
        self.put('workspace.yaml', (self.ws / 'workspace.yaml').read_text() + 'hooks:\n  gate: log\n')
        testenv.sh(self.ws, 'git', 'add', 'workspace.yaml')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'log')
        (self.ws / f'telemetry/events/{self.sid}.jsonl').chmod(0o444)
        for cmd in (SEND, self.TWICE):
            self.assertIsNone(self.bash(cmd, self.YES))


if __name__ == '__main__':
    unittest.main()
