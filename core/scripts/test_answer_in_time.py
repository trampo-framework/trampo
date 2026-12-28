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
AFTER_THE_END = '''
def late(*given):
    done = REAPED(*given)
    if os.getpid() == PARENT:
        time.sleep(60)
    return done
PARENT, REAPED, os.waitpid = os.getpid(), os.waitpid, late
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
    f.write('#!/bin/sh\\necho $$ >> "$0.pids"\\nexec sleep 7\\n')
os.chmod(folder + '/git', 0o755)
os.environ['PATH'] = folder + os.pathsep + os.environ['PATH']
'''.replace('{tmp!r}', repr(testenv.ROOT))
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
        for name, hangs in (('stopped', STOPPED), ('killed', KILLED), ('import', SLOW_IMPORT), ('no fork', NO_FORK), ('slow git', SLOW_GIT), ('alarm after the end', AFTER_THE_END)):
            with self.subTest(name):
                before = len(self.logged())
                code, out, err = self.fire('gate', hangs)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
                self.assertIn('Run the same call again', err)
                self.assertEqual(self.logged()[before:], [('gate', 'Bash', 'refused')])

    def test_what_the_check_started_ends_with_it(self):
        self.fire('gate', SLOW_GIT)
        started = [int(n) for f in Path(testenv.ROOT).glob('*/git.pids') for n in f.read_text().split()]
        self.assertTrue(started)
        for pid in started:
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def test_a_very_large_call_is_refused_without_parsing_it(self):
        code, _, err = self.fire('gate', STOPPED + '\nintime.MOST_PARSED = 10\nintime.json = None', tool='Read', given={'file_path': 'a.md'})
        self.assertEqual(code, 2, err)
        self.assertIn('Run the same call again', err)

    def test_the_refusal_names_a_command_that_finds_the_cause(self):
        shared = self.ws.parent / 'shared.git'
        (self.ws / '.git').rename(shared)
        (shared / 'worktrees/ws').mkdir(parents=True)
        (self.ws / '.git').write_text(f'gitdir: {shared}/worktrees/ws\n')
        causes = [shared / 'refs/heads/main', self.ws / '.trampo/state/x', common.config_dir() / 'sittings/zz']
        for cause in causes:
            cause.parent.mkdir(parents=True, exist_ok=True)
            os.mkfifo(cause)
            self.addCleanup(cause.unlink)
        big = self.ws / 'big'
        with big.open('wb') as f:
            f.truncate(11 * 2 ** 20)
        err = self.fire('gate', STOPPED)[2]
        listed = subprocess.run(err[err.index('find '):], shell=True, capture_output=True, text=True, timeout=20)
        self.assertEqual((sorted(listed.stdout.split()), listed.stderr), (sorted(map(os.path.realpath, [*causes, big])), ''))

    def test_the_command_finds_the_cause_behind_a_link_and_above_the_workspace(self):
        top = self.ws.parent / 'top'
        self.ws.rename(top)
        below = top / 'below'
        below.mkdir()
        (top / 'workspace.yaml').rename(below / 'workspace.yaml')
        self.ws.symlink_to(below)
        cause, big = top / '.git/refs/heads/held', below / 'big'
        os.mkfifo(cause)
        with big.open('wb') as f:
            f.truncate(11 * 2 ** 20)
        err = self.fire('gate', STOPPED)[2]
        listed = subprocess.run(err[err.index('find '):], shell=True, capture_output=True, text=True, timeout=20)
        self.assertEqual((sorted(listed.stdout.split()), listed.stderr), (sorted(map(str, (cause, big))), ''))

    def test_a_very_large_file_in_place_of_the_git_folder_does_not_hold_the_answer(self):
        (self.ws / '.git').rename(self.ws.parent / 'moved')
        with (self.ws / '.git').open('wb') as f:
            f.truncate(2 ** 30)
        code, _, err = self.fire('gate', STOPPED)
        self.assertEqual((code, 'find ' in err), (2, True))

    def test_a_subject_written_after_the_first_look_is_seen(self):
        self.assertEqual(common.first_subject(self.ws, 'later'), '')
        common.append(self.ws, 'later', {'ev': 'start', 'kind': 'card', 'subject': 'W-1'})
        self.assertEqual(common.first_subject(self.ws, 'later'), 'W-1')

    def test_a_pipe_in_place_of_a_note_holds_nothing_up(self):
        self.data['last_assistant_message'] = '**Drafted.**\n\n**Needs you:**\n1. Should I send it?\n'
        for place in (common.state_dir(self.ws) / 'unchecked.c1', common.state_dir(self.ws) / 'hook-log.jsonl', common.config_dir() / 'sittings/c1',
                      common.config_dir() / 'pinned/c1', common.config_dir() / 'areas'):
            with self.subTest(place.name):
                place.parent.mkdir(parents=True, exist_ok=True)
                place.unlink(missing_ok=True)
                os.mkfifo(place)
                self.addCleanup(place.unlink, missing_ok=True)
                self.assertEqual(json.loads(self.fire('needs-you', seconds=8)[1])['decision'], 'block')
                self.assertEqual(self.fire('gate', seconds=8)[0], 2 if place.parent.name == 'sittings' else 0)
                place.unlink(missing_ok=True)

    def test_the_block_stands_when_the_message_can_not_be_had(self):
        self.data['last_assistant_message'] = '**Drafted.**\n\n**Needs you:**\n1. Should I send it?\n'
        for told in ('time.sleep(60)', '1 / 0'):
            said = json.loads(self.fire('needs-you', f'intime.told = lambda data: {told}', seconds=5)[1])
            self.assertEqual((said['decision'], 'systemMessage' in said), ('block', False))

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

    def test_the_subject_is_found_wherever_it_stands(self):
        start = self.ledger.read_bytes()
        for before, after in ((0, 3), (3, 0), (2, 2)):
            self.ledger.write_bytes(b'')
            self.fill({'ev': 'touch', 'kind': 'card'}, before)
            with self.ledger.open('ab') as f:
                f.write(start)
            self.fill({'ev': 'touch', 'kind': 'card'}, after)
            said, count = self.parsed(lambda: hooks.subject_of(self.ws, self.sid))
            self.assertEqual(said, 'refund-letter')
            self.assertLess(count, 10)

    def test_a_line_whose_id_was_taken_by_another_kind_counts_as_it_did(self):
        approve = {'sid': self.sid, 'ts': '2026-02-01T00:00:00Z', 'ev': 'approve', 'gate': event.MERGE_GATE, 'key': 'R-1', 'by': 'Robin Vale', 'head': 'abc', 'event_id': 'e1'}
        spend = {**approve, 'ev': 'spend', 'approval': 'e1', 'event_id': 'e2'}
        note = lambda name: {'sid': self.sid, 'ts': '1', 'ev': 'note', 'event_id': name}
        for rows, given in (([approve], 1), ([note('e1'), approve], 0), ([approve, spend], 0), ([approve, note('e2'), spend], 1), ([note('a b'), {**approve, 'event_id': 'a b'}], 0)):
            with self.subTest(rows=[r['ev'] for r in rows]):
                self.ledger.write_text(''.join(json.dumps(r) + '\n' for r in rows))
                self.assertEqual(bool(event.merge_yes(self.ws, 'R-1')), bool(given))
        self.ledger.write_text(json.dumps(note('s')) + '\n' + json.dumps({'sid': self.sid, 'ts': '2', 'ev': 'start', 'subject': 'x', 'event_id': 's'}) + '\n')
        self.assertEqual(hooks.subject_of(self.ws, self.sid), '')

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

    def test_its_own_ledger_counts_after_many_others(self):
        for n in range(9):
            (self.ledger.with_name(f'card-1{n}.jsonl')).write_text(json.dumps({'sid': f'card-1{n}', 'ts': '1', 'subject': 'other'}) + '\n')
        self.ledger.rename(self.ledger.with_name('card-1x copy.jsonl'))
        self.assertEqual(hooks.subject_of(self.ws, self.sid), 'refund-letter')

    def test_a_file_removed_after_its_write_has_no_approver(self):
        (self.ws / 'constitution.md').write_text('rules\n')
        common.append(self.ws, self.sid, {'ev': 'approve', 'by': 'Robin Vale', 'proposal': 'p', 'text_sha': 'x', 'via': 'typed'})
        common.append(self.ws, self.sid, {'ev': 'write', 'path': 'constitution.md', 'text': 'rules\n', 'approval': 'p', 'approval_sha': 'x'})
        common.append(self.ws, self.sid, {'ev': 'remove', 'path': 'constitution.md'})
        with mock.patch.object(approval, 'proof_problem', return_value=None):
            self.assertIsNone(approval.approver(self.ws, 'constitution.md'))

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
