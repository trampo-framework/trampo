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
import approval  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402

DRIVER = '''
import os, runpy, signal, sys, time
sys.path.insert(0, {here!r})
import common, intime
intime.ANSWER_BY = dict.fromkeys(intime.ANSWER_BY, {seconds})
{more}
sys.argv = ['hooks.py', {step!r}]
runpy.run_path({here!r} + '/hooks.py', run_name='__main__')
'''
STOPPED = '''
def hangs(found):
    return lambda *given: os.getpid() != PARENT and os.kill(os.getpid(), signal.SIGSTOP) or found(*given)
PARENT, common.find_workspace, common.workspaces_above = os.getpid(), hangs(common.find_workspace), hangs(common.workspaces_above)
'''
KILLED = STOPPED.replace('SIGSTOP', 'SIGKILL')
SLOW_IMPORT = '''
class Slow:
    def find_spec(self, name, *_):
        if name == 'approval':
            time.sleep(60)
sys.meta_path.insert(0, Slow())
'''
NO_FORK = '''
def fork():
    raise BlockingIOError()
os.fork = fork
common.workspaces_above = lambda *_: time.sleep(60)
'''
SLOW_GIT = '''
import tempfile
folder = tempfile.mkdtemp(dir={tmp!r})
with open(folder + '/git', 'w') as f:
    f.write('#!/bin/sh\\nexec sleep 7\\n')
os.chmod(folder + '/git', 0o755)
os.environ['PATH'] = folder + os.pathsep + os.environ['PATH']
'''.format(tmp=testenv.ROOT)
LETS_THROUGH = "\nintime.AT_THE_LIMIT = 'let through'"


class Case(unittest.TestCase):
    storage = 'git'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = testenv.workspace(Path(os.path.realpath(tmp.name)) / 'ws', storage=self.storage, extra='gated_commands:\n  send: deliver\\.sh\n')
        self.sid = common.append(self.ws, 'card-1', {'ev': 'start', 'kind': 'card', 'subject': 'refund-letter'})['sid']
        common.keep_note(self.ws, 'active-sid.c1', 'card-1 card')
        self.ledger = self.ws / 'telemetry/events/card-1.jsonl'
        self.data = {'cwd': str(self.ws), 'session_id': 'c1', 'transcript_path': testenv.sitting(self.ws, 'c1', ('human', 'get it ready'))}

    def fire(self, step, more='', tool='Bash', given=None, seconds=1.0):
        data = {**self.data, 'tool_name': tool, 'tool_use_id': 't1', 'tool_input': given or {'command': 'ls'}}
        began = time.monotonic()
        r = subprocess.run([sys.executable, '-B', '-c', DRIVER.format(here=str(HERE), seconds=seconds, step=step, more=more)],
                           input=json.dumps(data), capture_output=True, text=True, timeout=30)
        self.assertLess(time.monotonic() - began, seconds + 5)
        return r.returncode, r.stdout, r.stderr

    def logged(self):
        f = common.state_dir(self.ws) / 'hook-log.jsonl'
        rows = [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []
        return [(r['hook'], r.get('tool'), r['answer']) for r in rows if r.get('error') == 'OutOfTime']


class AtTheLimit(Case):
    def test_a_check_that_hangs_refuses_in_one_line_and_logs_it(self):
        for name, hangs in (('stopped', STOPPED), ('killed', KILLED), ('import', SLOW_IMPORT), ('no fork', NO_FORK), ('slow git', SLOW_GIT)):
            with self.subTest(name):
                before = len(self.logged())
                code, out, err = self.fire('gate', hangs)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
                self.assertIn('Run the same call again', err)
                self.assertEqual(self.logged()[before:], [('gate', 'Bash', 'refused')])

    def test_the_constant_lets_the_call_through_and_logs_it(self):
        self.assertEqual(self.fire('gate', STOPPED + LETS_THROUGH), (0, '', ''))
        self.assertEqual(self.logged(), [('gate', 'Bash', 'let through')])

    def test_only_a_tool_that_reads_goes_through(self):
        for tool, code in (('Read', 0), ('Grep', 0), ('Write', 2), ('PowerShell', 2), ('mcp__x__ctx_execute', 2), ('Another', 2)):
            with self.subTest(tool):
                self.assertEqual(self.fire('gate', STOPPED, tool=tool, given={'file_path': 'notes.md'})[0], code)

    def test_a_stop_check_that_hangs_ends_the_turn_and_logs_it(self):
        for step in ('needs-you', 'sync-gate'):
            with self.subTest(step):
                self.assertEqual(self.fire(step, STOPPED), (0, '', ''))
                self.assertEqual(self.logged()[-1][0], step)

    def test_a_check_in_time_answers_as_it_did(self):
        self.assertEqual(self.fire('gate', seconds=12), (0, '', ''))
        code, out, err = self.fire('gate', given={'command': 'echo x > constitution.md'}, seconds=12)
        self.assertEqual((code, out), (2, ''))
        self.assertIn('control file', err)
        self.data['last_assistant_message'] = '**Drafted.**\n\n**Needs you:**\n1. Should I send it?\n'
        self.assertEqual(json.loads(self.fire('needs-you', seconds=8)[1])['decision'], 'block')
        self.assertEqual(self.logged(), [])

    def test_the_person_is_told_once_at_the_end_of_the_turn(self):
        self.fire('gate', STOPPED)
        self.fire('gate', STOPPED)
        self.fire('gate', STOPPED + LETS_THROUGH)
        self.fire('sync-gate', STOPPED)
        self.data['last_assistant_message'] = '**Drafted.**\n\n**Needs you:**\n1. Should I send it?\n'
        said = json.loads(self.fire('needs-you', seconds=8)[1])
        self.assertEqual(said['decision'], 'block')
        self.assertIn('2 calls refused, 1 call let through unchecked, 1 end-of-turn check left out', said['systemMessage'])
        self.assertNotIn('systemMessage', json.loads(self.fire('needs-you', seconds=8)[1]))

    def test_the_limits_stay_inside_those_of_the_runtime(self):
        import intime
        wired = json.loads((HERE.parent / 'hooks' / 'hooks.json').read_text())['hooks']
        for step, seconds in intime.ANSWER_BY.items():
            limit = next(h['timeout'] for entries in wired.values() for e in entries for h in e['hooks'] if h['command'].endswith(f'hooks.py {step}'))
            self.assertLess(seconds + intime.LOG_SECONDS, limit)


class ReadsWhatItNeeds(Case):
    def fill(self, line, megabytes):
        text = json.dumps({'ts': '2099-12-27T01:00:00Z', 'ns': 1, 'sid': self.sid, 'who': 'Robin Vale', **line}) + '\n'
        with self.ledger.open('a') as f:
            f.write(text * (megabytes * 2 ** 20 // len(text)))

    def parsed(self, call):
        with mock.patch.object(common, 'ledger_event', side_effect=common.ledger_event) as read:
            said = call()
        return said, read.call_count

    def test_an_ordinary_call_does_not_read_a_ledger_that_grew(self):
        self.fill({'ev': 'touch', 'kind': 'card'}, 6)
        why, count = self.parsed(lambda: hooks.gate_why({**self.data, 'tool_name': 'Bash', 'tool_use_id': 't1', 'tool_input': {'command': 'ls'}}))
        self.assertIsNone(why)
        self.assertLess(count, 20)

    def test_a_ledger_of_subjects_is_read_from_its_start_only(self):
        self.fill({'ev': 'touch', 'subject': 'other'}, 2 * common.SUBJECT_BYTES // 2 ** 20)
        said, count = self.parsed(lambda: hooks.subject_of(self.ws, self.sid))
        self.assertEqual(said, 'refund-letter')
        self.assertLess(count, common.SUBJECT_BYTES // 60)

    def test_the_subject_is_the_first_by_time_and_of_this_session_only(self):
        rows = [{'ts': '2026-01-02T00:00:00Z', 'ns': 1, 'sid': 'card-2', 'subject': 'late'}, {'ts': '2025-01-01T00:00:00Z', 'ns': 1, 'sid': 'another', 'subject': 'other'},
                {'ts': '2026-01-01T00:00:00Z', 'ns': 1, 'sid': 'card-2', 'subject': 'early'}]
        (self.ws / 'telemetry/events/card-2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        self.assertEqual(hooks.subject_of(self.ws, 'card-2'), 'early')
        self.assertEqual(hooks.subject_of(self.ws, 'nobody'), '')

    def test_an_approval_is_found_among_lines_that_are_not_read(self):
        self.fill({'ev': 'touch', 'kind': 'card'}, 1)
        with self.ledger.open('a') as f:
            f.write('{"ev": "\\u0061pprove", "sid": "card-1", "gate": "merge", "key": "R-1", "by": "Robin Vale"}\n')
        common.append(self.ws, self.sid, {'ev': 'approve', 'gate': 'merge', 'key': 'R-1', 'by': 'Robin Vale', 'why': 'a\u2028b'})
        common.append(self.ws, self.sid, {'ev': 'approve', 'gate': 'merge', 'key': 'R-1', 'by': 'Robin Vale'})
        said, count = self.parsed(lambda: event.approvals_of(self.ws, 'merge', 'R-1'))
        self.assertEqual(said, [e for e in common.load_events(self.ws)[0] if e.get('ev') == 'approve'])
        self.assertLess(count, 10)


class ReadsWhatItNeedsInFiles(ReadsWhatItNeeds):
    storage = 'files'

    def test_a_control_file_keeps_its_approver(self):
        self.fill({'ev': 'touch', 'kind': 'card'}, 1)
        (self.ws / 'constitution.md').write_text('rules\n')
        common.append(self.ws, self.sid, {'ev': 'approve', 'by': 'Robin Vale', 'proposal': 'p', 'text_sha': 'x', 'via': 'typed'})
        common.append(self.ws, self.sid, {'ev': 'write', 'path': 'constitution.md', 'text': 'rules\n', 'approval': 'p', 'approval_sha': 'x'})
        with mock.patch.object(approval, 'proof_problem', return_value=None):
            said, count = self.parsed(lambda: approval.approver(self.ws, 'constitution.md'))
        self.assertEqual(said, 'Robin Vale')
        self.assertLess(count, 10)


if __name__ == '__main__':
    unittest.main()
