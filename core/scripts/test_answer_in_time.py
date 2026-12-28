#!/usr/bin/env python3
import hashlib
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
import claims  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402

DRIVER = '''
import os, runpy, signal, sys, time
sys.path.insert(0, {here!r})
import common, intime
intime.ANSWER_BY, intime.LOG_SECONDS = dict.fromkeys(intime.ANSWER_BY, {seconds}), 3
{more}
sys.argv = ['hooks.py', {step!r}]
runpy.run_path({here!r} + '/hooks.py', run_name='__main__')
'''
STOPPED = '''
FORKS, FORK = [], os.fork
def fork():
    FORKS.append(1)
    return FORK()
os.fork = fork
def hangs(found):
    return lambda *given: os.getpid() != PARENT and len(FORKS) == 1 and os.kill(os.getpid(), signal.SIGSTOP) or found(*given)
PARENT, common.find_workspace, common.workspaces_above = os.getpid(), hangs(common.find_workspace), hangs(common.workspaces_above)
'''
HOLDS_THE_LOG = '''
def held(data):
    signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGALRM])
    time.sleep(20)
intime.place = held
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
                own = place.parent.name in ('sittings', 'pinned')
                code, _, err = self.fire('gate', seconds=8)
                self.assertEqual((code, str(place) in err), (2, True) if own else (0, False), err)
                place.unlink(missing_ok=True)

    def test_the_block_stands_when_the_message_can_not_be_had(self):
        self.data['last_assistant_message'] = '**Drafted.**\n\n**Needs you:**\n1. Should I send it?\n'
        for told in ('time.sleep(60)', '1 / 0'):
            said = json.loads(self.fire('needs-you', f'intime.told = lambda data: {told}', seconds=5)[1])
            self.assertEqual((said['decision'], 'systemMessage' in said), ('block', False))

    def test_the_answer_does_not_wait_for_a_log_line_that_hangs(self):
        code, _, err = self.fire('gate', STOPPED + HOLDS_THE_LOG)
        self.assertEqual(code, 2)
        self.assertIn('Run the same call again', err)
        self.assertEqual(self.fire('needs-you', STOPPED + HOLDS_THE_LOG)[0], 0)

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


class SmallRecords(Case):
    CASES = (('sittings/zz', lambda: common.sitting_workspace('zz')), ('pinned/zz', lambda: common.pinned_file('zz')), ('areas', common.areas))

    def record(self, name, data):
        f = common.config_dir() / name
        f.parent.mkdir(parents=True, exist_ok=True)
        self.addCleanup(f.unlink, missing_ok=True)
        f.unlink(missing_ok=True)
        f.write_bytes(data)
        return f

    def test_an_honest_record_is_read_and_a_longer_one_counts_as_none(self):
        pinned = Path(self.data['transcript_path'])
        for (name, read), held, said, none in zip(self.CASES, (self.ws, pinned, self.ws), (self.ws, pinned, [str(self.ws)]), (None, None, [])):
            with self.subTest(name):
                self.record(name, f'{held}\n'.encode())
                self.assertEqual(read(), said)
                self.record(name, f'{held}\n'.encode() + b'\n' * common.RECORD_CAP)
                self.assertEqual(read(), none)
                self.record(name, b'\xff\xfe')
                self.assertEqual(read(), none)

    def test_a_person_may_keep_such_a_record_behind_a_link(self):
        kept = self.ws.parent / 'kept'
        kept.write_text('/srv\n')
        self.record('areas', b'').unlink()
        (common.config_dir() / 'areas').symlink_to(kept)
        self.assertEqual(common.areas(), ['/srv'])

    def test_the_user_and_the_machine_are_records_too(self):
        ws = testenv.workspace(self.ws.parent / 'shared', storage='files')
        self.record('user', b'Robin Vale\n')
        self.assertEqual(common.identity(ws), 'Robin Vale')
        self.record('user', b'Robin Vale\n' + b'\n' * common.RECORD_CAP)
        self.assertEqual(common.identity(ws), '')
        self.record('machine', b'ab12')
        self.assertEqual(claims.copy_of(ws), claims.copy_of(ws))
        self.record('machine', b'ab12' + b'\n' * common.RECORD_CAP)
        name = str(common.config_dir() / 'machine')
        with self.assertRaises(SystemExit) as said:
            claims.copy_of(ws)
        self.assertIn(f'{name} can not be used: it is larger than such a record can be', str(said.exception))
        r = subprocess.run([sys.executable, '-B', str(HERE / 'replay.py'), '--ws', str(ws), 'leftovers', 'W-1', '--cwd', str(ws)],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, name in r.stderr, 'Traceback' in r.stderr), (1, True, False), r.stderr)
        self.record('machine', b'\xff')
        self.assertRaisesRegex(SystemExit, 'it is no text', claims.copy_of, ws)

    def test_a_machine_record_too_long_ends_no_hook_of_a_worker(self):
        self.record('machine', b'ab12' + b'\n' * common.RECORD_CAP)
        with mock.patch.object(hooks, 'worker_of', return_value=([self.ws], 'W-1')):
            why = hooks.gate_why({**self.data, 'tool_name': 'Bash', 'tool_use_id': 't1', 'tool_input': {'command': 'sh deliver.sh other'}})
        self.assertIn('gated action', why)



class OwnRecord(Case):
    WRITES = (('Bash', {'command': 'ls'}), ('PowerShell', {'command': 'ls'}), ('Write', {'file_path': 'a.md', 'content': 'x'}))
    READS = (('Read', {'file_path': 'a.md'}), ('Grep', {'pattern': 'x', 'path': 'a.md'}))
    LONG = b'\n' * common.RECORD_CAP + b'x'

    def setUp(self):
        super().setUp()
        self.away = self.ws.parent / 'code' / 'app'
        self.away.mkdir(parents=True)
        (self.away.parent / '.git').mkdir()
        self.places = [common.config_dir() / name for name in ('sittings/c1', 'pinned/c1', self.binding(self.away.parent))]
        for place in self.places:
            place.parent.mkdir(parents=True, exist_ok=True)
            self.addCleanup(self.clear, place)

    def binding(self, tree):
        return 'bound/' + hashlib.sha256(str(tree).encode()).hexdigest()[:24]

    def clear(self, place):
        place.rmdir() if place.is_dir() and not place.is_symlink() else place.unlink(missing_ok=True)

    def ask(self, tool='Bash', given=None, **over):
        self.data = {**self.data, 'cwd': str(self.away), **over}
        return self.fire('gate', tool=tool, given=given or {'command': 'ls'}, seconds=8)

    def test_a_record_that_no_hook_wrote_refuses_a_command_and_a_write_and_no_read(self):
        kept = self.ws.parent / 'kept'
        kept.write_text(str(self.ws))
        shapes = {'long': lambda f: f.write_bytes(self.LONG), 'pipe': os.mkfifo, 'folder': Path.mkdir, 'link': lambda f: f.symlink_to(kept),
                  'link to nothing': lambda f: f.symlink_to(kept.with_name('gone')), 'device': lambda f: f.symlink_to('/dev/zero')}
        for place in self.places:
            for shape, make in shapes.items():
                self.clear(place)
                make(place)
                for tool, given in self.WRITES if shape == 'long' else self.WRITES[:1]:
                    with self.subTest(place=place.parent.name, shape=shape, tool=tool):
                        code, out, err = self.ask(tool, given)
                        self.assertEqual((code, out, str(place) in err, 'terminal of their own' in err), (2, '', True, True), err)
                for tool, given in self.READS if shape in ('long', 'pipe') else ():
                    with self.subTest(place=place.parent.name, shape=shape, tool=tool):
                        self.assertEqual(self.ask(tool, given), (0, '', ''))
                self.assertTrue(os.path.lexists(place))
            self.clear(place)
            self.assertEqual(self.ask(), (0, '', ''))

    def test_from_inside_the_workspace_too(self):
        for place in self.places[:2]:
            place.unlink(missing_ok=True)
            place.write_bytes(self.LONG)
            self.assertEqual(self.ask(cwd=str(self.ws))[0], 2)
            place.unlink()
            self.assertEqual(self.ask(cwd=str(self.ws)), (0, '', ''))
            self.assertTrue(place.is_file())

    def test_a_folder_name_that_is_no_text_hides_nothing(self):
        for name, code in (('\ud800', 2), ('\udcff', 0), ('a\0b', 2)):
            cwd = str(self.ws.parent / name)
            self.assertEqual(self.ask(cwd=cwd)[0], code)
            self.places[0].write_bytes(self.LONG)
            self.assertEqual(self.ask(cwd=cwd)[0], 2)
            self.places[0].unlink()

    def test_a_binding_counts_only_for_the_checkout_the_call_is_made_in(self):
        inner = self.away / 'inner'
        inner.mkdir()
        (inner / '.git').write_text('gitdir: /nowhere/worktrees/inner\n')
        plain = self.ws.parent / 'plain'
        plain.mkdir()
        top = self.places[2]
        above = [common.config_dir() / self.binding(tree) for tree in ('/', Path.home().resolve(), self.ws.parent)]
        for place in above:
            self.addCleanup(self.clear, place)
            place.write_bytes(self.LONG)
        for cwd in (self.away, self.away.parent, inner, plain, self.ws):
            self.assertEqual(self.ask(cwd=str(cwd)), (0, '', ''), cwd)
        top.write_bytes(self.LONG)
        for cwd, code in ((self.away, 2), (self.away.parent, 2), (inner, 0), (plain, 0), (self.ws, 0)):
            self.assertEqual(self.ask(cwd=str(cwd))[0], code, cwd)

    def test_no_other_step_writes_over_it(self):
        self.places[1].write_bytes(self.LONG)
        for step in ('post-tool', 'needs-you'):
            self.fire(step, seconds=8)
        self.assertEqual(self.places[1].read_bytes(), self.LONG)

    def test_a_shut_or_broken_record_of_ordinary_size_refuses_only_where_it_names_the_workspace(self):
        for place in self.places:
            refused = place.parent.name == 'sittings'
            for data, mode in ((b'{"worktree": ', 0o600), (b'\xff\xfe', 0o600), (b'', 0o600), (b'x' * common.RECORD_CAP, 0o600), (b'x', 0)):
                with self.subTest(place=place.parent.name, size=len(data), mode=mode):
                    self.clear(place)
                    place.write_bytes(data)
                    place.chmod(mode)
                    code, _, err = self.ask()
                    self.assertEqual((code, str(place) in err), (2, True) if refused else (0, False), err)
            self.clear(place)
            self.assertEqual(self.ask(), (0, '', ''))
        self.places[0].parent.chmod(0)
        self.addCleanup(self.places[0].parent.chmod, 0o755)
        self.assertEqual(self.ask()[0], 2)

    def test_the_record_of_another_session_or_worker_stops_nobody(self):
        for name in ('sittings/c2', 'pinned/c2', self.binding(self.ws.parent / 'code' / 'other'), self.binding(self.away / 'below')):
            place = common.config_dir() / name
            self.addCleanup(self.clear, place)
            place.write_bytes(self.LONG)
        self.assertEqual(self.ask(), (0, '', ''))
        self.assertEqual(self.ask(cwd=str(self.ws)), (0, '', ''))
        self.places[0].write_bytes(self.LONG)
        self.assertEqual(self.ask(session_id='c9'), (0, '', ''))

    def test_a_pipe_where_the_check_reads_an_agent_is_refused_in_time_and_elsewhere_answered_at_once(self):
        with (self.ws / 'workspace.yaml').open('a') as f:
            f.write("  assign: 'assign <agents>'\n")
        for name, code, late in (('agents/monitor.yaml', 2, True), ('slots/mail.yaml', 0, False), ('memory/shared/grants.md', 2, False),
                                 ('proposals/2026-01-01-x.md', 0, False)):
            place = self.ws / name
            with self.subTest(name):
                place.parent.mkdir(parents=True, exist_ok=True)
                place.unlink(missing_ok=True)
                os.mkfifo(place)
                got, _, err = self.fire('gate', seconds=4)
                self.assertEqual((got, 'ran out of time' in err), (code, late), err)
                place.unlink()
                place.write_text('')
                self.assertEqual(self.fire('gate', seconds=8), (0, '', ''))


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
        approve = {'sid': self.sid, 'ts': '2026-02-01T00:00:00Z', 'ev': 'approve', 'gate': event.MERGE_GATE, 'key': 'R-1', 'by': 'Robin Vale', 'head': 'a' * 40, 'event_id': 'e1',
                   **testenv.typed_yes(self.ws, f'Yes, merge R-1 at {"a" * 40}.')}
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
        yes = testenv.typed_yes(self.ws, 'Yes, merge R-1.')
        self.fill({'ev': 'touch', 'kind': 'card'}, 1)
        with self.ledger.open('a') as f:
            f.write('{"ev": "\\u0061pprove", "sid": "card-1", "gate": "merge", "key": "R-1", "by": "Robin Vale", ' + json.dumps(yes)[1:] + '\n')
        common.append(self.ws, self.sid, {'ev': 'approve', 'gate': 'merge', 'key': 'R-1', 'by': 'Robin Vale', 'why': 'a\u2028b', **yes})
        common.append(self.ws, self.sid, {'ev': 'approve', 'gate': 'merge', 'key': 'R-1', 'by': 'Robin Vale', **yes})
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
