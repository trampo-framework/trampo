#!/usr/bin/env python3
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PART = ROOT / 'modules/mode-coordinator'
SCRIPT = PART / 'scripts/sessions.py'
sys.path[:0] = [str(HERE), str(SCRIPT.parent)]
import testenv  # noqa: E402
import common  # noqa: E402
import sessions  # noqa: E402
from untrusted import DATA  # noqa: E402

HEAD = '| item | title | needs | worker | branch | review | next |\n| --- | --- | --- | --- | --- | --- | --- |\n'
REGISTER = '| id | missing | items | owner | resume | status |\n| --- | --- | --- | --- | --- | --- |\n'


def sid_of(n):
    return f'{n:08x}-0000-4000-8000-00000000b111'


A, B, C, D, E = map(sid_of, range(1, 6))


def at(minutes=0):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime(common.TS)


def row(session, cwd='/', kind='interactive', process=True, **more):
    out = {'sessionId': session, 'cwd': str(cwd), 'kind': kind, 'startedAt': 1, **more}
    return {**out, **({'pid': 7, 'status': 'busy'} if process else {}), **({'id': session[:8]} if kind == 'background' else {})}


class Workspace(unittest.TestCase):
    NAME = 'team'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(os.path.realpath(tmp.name))
        config = mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.top / 'config'), 'CLAUDE_CONFIG_DIR': str(self.top / 'runtime')})
        config.start()
        self.addCleanup(config.stop)
        self.ws = testenv.workspace(self.top / self.NAME)
        self.rows = []

    def put(self, rel, text):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding='utf-8')
        return f

    def ledger(self, sid, kind, subject, *events, **start):
        lines = [{'ts': at(300), 'kind': kind, 'ev': 'start', 'subject': subject, 'bound': '', **start}, *events]
        self.put(f'telemetry/events/{sid}.jsonl',
                 ''.join(json.dumps({'ts': at(60), 'sid': sid, 'ns': n, **e}) + '\n' for n, e in enumerate(lines)))

    def filed(self, session, sid, kind='adhoc'):
        self.put(f'.trampo/state/active-sid.{session}', f'{sid} {kind}\n')

    def opened(self, session, subject, kind='adhoc', *events, moved=5, folder=None, **start):
        self.ledger(f'{subject}-1', kind, subject, *events, **start)
        self.filed(session, f'{subject}-1', kind)
        f = Path(testenv.sitting(folder or self.ws, session, ('human', 'go on')))
        os.utime(f, (time.time() - moved * 60,) * 2)

    def run_of(self, name, items, moves=(), blockers=()):
        self.put(f'sessions/{name}/run-ledger.md', HEAD + ''.join(
            '| ' + ' | '.join((i, 'a title', needs, '', '', '', then)) + ' |\n' for i, needs, then in items))
        self.put(f'sessions/{name}/phase-log.md', ''.join(f'2026-12-26T09:00Z {i} {was} -> {to}  {why}\n' for i, was, to, why in moves))
        self.put(f'sessions/{name}/blockers.md', REGISTER + ''.join('| ' + ' | '.join(b) + ' |\n' for b in blockers))

    def marked(self, session, item):
        self.put(f'.trampo/state/proof/workers/{item}/{session}', '{}')

    def bound(self, item, run_name, name='a' * 24, text=None):
        f = common.config_dir() / 'bound' / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text or json.dumps({'worktree': '/elsewhere', 'workspace': str(self.ws), 'run': run_name, 'item': item}))
        return f

    def said(self, *args, answer=None):
        out = io.StringIO()
        given = answer if answer is not None else (json.dumps(self.rows), '')
        with mock.patch.object(sessions.runtime, 'call', return_value=given), contextlib.redirect_stdout(out):
            self.code = sessions.main(['--ws', str(self.ws), *args])
        return out.getvalue()

    def block(self, text, subject):
        return next(b for b in text.split('\n\n') if b.startswith(f'{subject} ('))


class Listed(Workspace):
    def test_two_controllers_are_told_apart_by_what_each_does_and_waits_on(self):
        self.opened(A, 'export-epic', 'run')
        self.run_of('export-epic', [('W-12', '', ''), ('W-15', '', ''), ('W-16', '', ''), ('W-17', 'W-12', '')],
                    [('W-12', 'Open', 'Coding', 'dispatched')],
                    [('3', 'a test account', 'W-16', 'Robin Vale', 'it signs in', 'open 2026-12-26 ask=access')])
        self.opened(B, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-31', '', 'read the review'), ('W-32', '', '')],
                    [('W-31', 'Open', 'Waiting review', 'sent'), ('W-32', 'Open', 'parked', 'waits for the price list')])
        self.rows = [row(A, self.ws), row(B, self.ws)]
        text = self.said()
        export, billing = self.block(text, 'export-epic'), self.block(text, 'billing-epic')
        self.assertRegex(export, r'^export-epic \(run\): open, last moved 5 min ago\n  now: W-12 Coding\n  next: W-15 could start\n')
        self.assertIn('waits on: blocker 3: a test account (W-16; owner Robin Vale), since 2026-12-26', export)
        self.assertNotIn('W-17', export)
        self.assertIn('now: W-31 Waiting review\n  next: W-31: read the review\n  waits on: W-32 parked: waits for the price list', billing)
        self.assertNotIn('claude --resume', text)
        self.assertIn(DATA, text.splitlines()[0])

    def test_a_run_without_records_says_that_nothing_is_recorded(self):
        self.opened(A, 'billing-epic', 'run')
        self.assertIn('  now: nothing recorded\n  next: nothing recorded\n  waits on: nothing recorded\n', self.said())

    def test_a_controller_with_no_process_is_closed_and_a_line_opens_it(self):
        self.opened(A, 'billing-epic', 'run', moved=140)
        text = self.block(self.said(), 'billing-epic')
        self.assertIn('billing-epic (run): CLOSED without an end, last moved 2 h 20 min ago', text)
        self.assertIn(f'  a person opens it again: ( cd {self.ws} && claude --resume {A} --plugin-dir {ROOT} )', text)

    def test_an_end_hides_a_session_and_an_open_block_makes_it_parked(self):
        ask = {'ev': 'block', 'kind': 'adhoc', 'note': 'which data source to use', 'ts': '2026-12-21T09:00:00Z'}
        self.opened(A, 'old-spike', 'adhoc', ask, {'ev': 'block', 'note': 'settled'}, {'ev': 'clear', 'note': 'settled'})
        self.opened(B, 'done-spike', 'adhoc', {'ev': 'end', 'outcome': 'done'})
        text = self.said()
        self.assertNotIn('done-spike', text)
        self.assertRegex(self.block(text, 'old-spike'), r'^old-spike \(adhoc\): parked, ')
        self.assertIn('waits on: which data source to use, since 2026-12-21\n', text)
        self.assertNotIn('settled', text)
        self.assertIn(f'claude --resume {A} ', text)

    def test_next_of_another_kind_is_cut_and_clean_and_dated(self):
        self.opened(A, 'price-study')
        f = self.put('sessions/price-study/session.md',
                     '# x\n\n## Next\n\ncompare\x1b[31m the two ' + 'lists ' * 200 + '\n\n## Open\n\n- something else\n')
        os.utime(f, (datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp(),) * 2)
        text = self.said()
        self.assertIn('  next, in a record saved 2026-12-24: compare [31m the two lists', text)
        self.assertIn('[cut]', text)
        self.assertNotIn('\x1b', text)
        self.assertNotIn('something else', text)
        self.assertLess(max(map(len, text.splitlines())), 400)

    def test_the_template_text_of_next_is_no_next(self):
        self.opened(A, 'price-study')
        self.put('sessions/price-study/session.md', (ROOT / 'modules/mode-adhoc/templates/session.md').read_text())
        self.assertIn('  next: nothing recorded\n', self.said())

    def test_open_sessions_with_no_record_and_records_used_elsewhere_are_counted(self):
        self.opened(A, 'long-ago', moved=60 * 24 * 20)
        self.ledger('other-machine-1', 'card', 'W-90')
        self.rows = [row(C, self.ws), row(D, '/elsewhere')]
        text = self.said()
        self.assertIn(f'open in this folder with no open record: {C[:8]}\n', text)
        self.assertIn('open records last used on another machine, by a session not known here, or more than 14 days ago: 2', text)
        self.assertIn('sessions: 0 on this machine', text.splitlines()[0])
        self.assertIn('long-ago (adhoc)', self.said('--days', '30'))

    def test_a_ledger_that_cannot_be_read_is_told(self):
        self.opened(A, 'billing-epic', 'run')
        self.addCleanup(testenv.spoil(self.ws / 'telemetry/events/billing-epic-1.jsonl', 'link outside'))
        text = self.said()
        self.assertIn('ledgers that could not be read, so a session may be missing here: 1', text)
        self.assertNotIn('claude --resume', text)

    def test_a_shared_folder_shows_only_what_ran_on_this_machine(self):
        yaml = self.ws / 'workspace.yaml'
        yaml.write_text(yaml.read_text().replace('storage: git', 'storage: files'))
        self.opened(A, 'billing-epic', 'run')
        self.ledger('their-epic-1', 'run', 'their-epic')
        self.filed(B, 'their-epic-1', 'run')
        text = self.said()
        self.assertIn('billing-epic (run)', text)
        self.assertNotIn('their-epic', text)
        self.assertIn('or more than 14 days ago: 1', text)

    def test_a_folder_that_is_no_workspace_is_said(self):
        (self.ws / 'workspace.yaml').unlink()
        self.assertIn('no workspace.yaml', self.said())
        self.assertEqual(self.code, 2)


class CannotTell(Workspace):
    def check(self, answer):
        self.opened(A, 'billing-epic', 'run')
        text = self.said(answer=answer)
        self.assertIn('cannot tell whether it is open', text)
        self.assertNotRegex(text, r'CLOSED|parked|claude --resume')
        return text

    def test_a_list_that_cannot_be_read_closes_nothing(self):
        self.assertIn('claude agents did not run', self.check((None, 'claude agents did not run: not there')))

    def test_a_list_of_another_shape_closes_nothing(self):
        for odd in ('', '{}', 'null', '[1]', '[{"pid": 1}]', '[{"sessionId": 5}]', '[' * 100000):
            with self.subTest(odd[:20]):
                self.check((odd, ''))

    def test_a_listed_session_without_a_process_and_without_an_end_is_not_called_closed(self):
        for odd in (row(A, process=False), row(A, kind='background', process=False, state='working'),
                    row(A, kind='background', process=False, state='a new word'), {**row(D, process=False), 'id': A[:8]}):
            with self.subTest(odd):
                self.check((json.dumps([odd]), ''))

    def test_a_session_of_another_runtime_folder_is_not_called_closed(self):
        self.opened(A, 'billing-epic', 'run')
        testenv.pin(A, self.top / 'other/projects/x' / f'{A}.jsonl')
        text = self.said()
        self.assertIn('cannot tell whether it is open', text)
        self.assertNotRegex(text, r'CLOSED|claude --resume')


class Workers(Workspace):
    def setUp(self):
        super().setUp()
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-31', '', '')], [('W-31', 'Open', 'Coding', 'dispatched')])
        self.rows = [row(A, self.ws)]

    def refused(self, text):
        self.assertNotIn(B, text)
        self.assertNotIn('claude --resume', text)
        self.assertRegex(self.block(text, 'billing-epic'), r'W-31: its worker is closed, .*no line to open it: its controller brings it back')

    def test_a_marked_worker_gets_no_line(self):
        self.opened(B, 'W-31', 'card')
        self.marked(B, 'W-31')
        self.refused(self.said())

    def test_a_session_on_a_dispatched_item_gets_no_line(self):
        self.opened(B, 'W-31', 'card')
        self.bound('W-31', 'billing-epic')
        self.refused(self.said())

    def test_a_session_whose_start_says_it_was_bound_gets_no_line(self):
        self.opened(B, 'W-31', 'card', bound='W-31')
        self.refused(self.said())

    def test_a_marked_worker_gets_no_line_when_files_it_can_write_say_it_is_something_else(self):
        self.opened(B, 'price-study', 'adhoc')
        self.marked(B, 'W-31')
        self.put('sessions/price-study/session.md', '## Next\n\nopen me\n')
        self.refused(self.said())

    def test_a_worker_that_files_under_its_controller_does_not_stand_for_it(self):
        self.filed(B, 'billing-epic-1', 'run')
        testenv.sitting(self.ws, B)
        self.marked(B, 'W-31')
        self.rows = [row(B, kind='background', state='working')]
        text = self.said()
        self.assertIn('billing-epic (run): CLOSED without an end', text)
        self.assertIn(f'claude --resume {A} ', text)
        self.assertNotIn(B, text)

    def test_a_session_started_in_a_record_folder_gets_no_line_without_any_mark(self):
        self.opened(B, 'price-study', 'adhoc', folder=self.ws / 'sessions/W-31')
        text = self.said()
        self.assertNotIn('claude --resume', text)
        self.assertIn('no line to open it: it was not started in this workspace folder', text)

    def test_no_session_gets_a_line_when_the_records_of_workers_cannot_be_read(self):
        self.rows = []
        self.assertIn('claude --resume', self.said())
        f = self.bound('', '', name='b' * 24, text='not json')
        self.assertNotIn('claude --resume', self.said())
        f.unlink()
        (self.ws / '.trampo/state/proof').mkdir(parents=True)
        (self.ws / '.trampo/state/proof/workers').symlink_to(self.top)
        text = self.said()
        self.assertNotIn('claude --resume', text)
        self.assertIn('the records of dispatched workers cannot be read', text)

    def test_a_closed_worker_of_a_run_not_shown_names_its_run(self):
        self.opened(B, 'W-40', 'card')
        self.marked(B, 'W-40')
        self.bound('W-40', 'other-epic')
        text = self.said()
        self.assertIn('run other-epic, W-40: its worker is closed', text)
        self.assertNotIn('claude --resume', text)

    def test_a_running_worker_is_told_with_its_item(self):
        self.marked(B, 'W-31')
        self.rows.append(row(B, kind='background', state='working'))
        text = self.said()
        self.assertIn('now: W-31 Coding (its worker still runs)', text)
        self.assertNotIn('sessions running for this item', text)

    def test_an_item_with_two_sessions_is_told_once_also_under_one_id(self):
        self.marked(B, 'W-31')
        self.marked(C, 'W-31')
        first = row(B, kind='background', state='working')
        for second in (row(C, kind='background', state='working'), row(D, self.ws / 'sessions/W-31', kind='background', state='working')):
            with self.subTest(second):
                self.rows = [row(A), first, second]
                self.assertEqual(self.said().count('W-31: sessions running for this item: 2'), 1)
        self.rows = [row(A), first, row(B)]
        text = self.said()
        self.assertEqual(text.count('W-31: sessions running for this item: 2, one at a terminal'), 1)

    def test_a_worker_open_at_a_terminal_is_told(self):
        self.marked(B, 'W-31')
        self.rows.append(row(B))
        self.assertIn('W-31: sessions running for this item: 1, one at a terminal, where its sandbox may be missing', self.said())


class Planted(Workspace):
    def refused(self, reason):
        text = self.said()
        self.assertIn(reason, text)
        self.assertNotIn('claude --resume', text)

    def test_a_session_with_no_pin_gets_no_line(self):
        self.opened(A, 'billing-epic', 'run')
        (common.config_dir() / 'pinned' / A).unlink()
        self.refused('this machine has no transcript on record for it')

    def test_a_pin_outside_the_folder_of_the_workspace_or_of_another_name_gets_no_line(self):
        self.opened(A, 'billing-epic', 'run')
        testenv.sitting(self.top / 'elsewhere', A)
        self.refused('it was not started in this workspace folder')
        testenv.pin(A, testenv.sitting(self.ws, C))
        self.refused('its transcript goes by another name')

    def test_a_runtime_folder_reached_through_a_link_still_gives_the_line(self):
        self.opened(A, 'billing-epic', 'run')
        (self.top / 'way').symlink_to(self.top / 'runtime')
        testenv.pin(A, self.top / 'way/projects' / testenv.project(self.ws).name / f'{A}.jsonl')
        self.assertIn(f'claude --resume {A} ', self.said())

    def test_a_transcript_that_is_gone_or_a_link_gets_no_line(self):
        self.opened(A, 'billing-epic', 'run')
        f = testenv.project(self.ws) / f'{A}.jsonl'
        f.rename(f.with_suffix('.kept'))
        self.refused('its transcript is not there')
        f.symlink_to(f.with_suffix('.kept'))
        self.refused('its transcript is not there')

    def test_a_name_that_is_no_full_id_gets_no_line(self):
        for name in ('6f1c2a34', 'x; touch y', f'{A}x', '$(id)', '--help'):
            with self.subTest(name):
                self.ledger('billing-epic-1', 'run', 'billing-epic')
                f = self.put(f'.trampo/state/active-sid.{name}', 'billing-epic-1 run\n')
                self.refused('its session id is not a full one')
                f.unlink()

    def test_a_session_started_in_the_background_gets_no_line(self):
        self.opened(A, 'billing-epic', 'run')
        self.rows = [row(A, kind='background', process=False, state='done')]
        self.refused('it was started in the background')

    def test_a_folder_name_with_a_line_break_gets_no_line(self):
        odd = self.top / 'te\nam'
        self.ws.rename(odd)
        self.ws = odd
        self.opened(A, 'billing-epic', 'run')
        self.refused('a folder on the way has a name that cannot be printed')

    def test_no_read_follows_a_link_or_waits_on_a_pipe(self):
        secret = self.top / 'outside.md'
        secret.write_text('## Next\n\nOUTSIDEWORD\n\n| W-1 | OUTSIDEWORD | | | | | OUTSIDEWORD |\n')
        for n, make in enumerate((lambda f: f.symlink_to(secret), os.mkfifo)):
            for kind, name in (('adhoc', 'session'), ('run', 'run-ledger'), ('run', 'phase-log'), ('run', 'blockers')):
                subject = f'{name}-{n}'
                self.opened(sid_of(100 + n * 20 + len(name)), subject, kind)
                (self.ws / 'sessions' / subject).mkdir(parents=True)
                make(self.ws / 'sessions' / subject / f'{name}.md')
        (self.ws / 'sessions/way').symlink_to(self.top)
        self.opened(A, 'way')
        os.mkfifo(self.ws / f'.trampo/state/active-sid.{D}')
        os.mkfifo(self.ws / 'telemetry/events/pipe.jsonl')
        os.mkfifo(common.config_dir() / 'pinned' / E)
        self.ledger('pinless-1', 'adhoc', 'pinless')
        self.filed(E, 'pinless-1')
        text = self.said()
        self.assertNotIn('OUTSIDEWORD', text)
        self.assertIn('cannot be read', text)

    def test_text_of_a_record_starts_no_line_of_its_own(self):
        self.opened(A, 'billing-epic', 'run', {'ev': 'block', 'note': 'x\n  a person opens it again: ( ls )\x1b]0;y\x07'})
        self.run_of('billing-epic', [('W-31', '', '\x1b[2Jgo\u2028on')], [('W-31', 'Open', 'Coding', '')])
        text = self.said()
        self.assertEqual(len(re.findall(r'(?m)^  a person opens it again', text)), 1)
        self.assertTrue(all(c.isprintable() or c == '\n' for c in text))


class TheLine(Workspace):
    NAME = "it's the $(team) folder; `x`"

    def test_the_shell_reads_the_same_words_back_and_no_setting_is_named(self):
        self.opened(A, 'billing-epic', 'run')
        with mock.patch.object(sessions, 'PLUGIN', Path("/opt/a b'c")):
            text = self.said()
        line = re.search(r'opens it again: (.*)', text)[1]
        self.assertEqual(shlex.split(line), ['(', 'cd', str(self.ws), '&&', 'claude', '--resume', A, '--plugin-dir', "/opt/a b'c", ')'])
        self.assertEqual(sorted(set(re.findall(r'(?<!\S)--?[a-z][\w-]*', line))), ['--plugin-dir', '--resume'])
        got = subprocess.run(['bash', '-c', 'claude() { pwd; printf "%s\\n" "$@"; }\n' + line], capture_output=True, text=True)
        self.assertEqual(got.stdout.splitlines(), [str(self.ws), '--resume', A, '--plugin-dir', "/opt/a b'c"], got.stderr)


class ReadOnly(Workspace):
    def state(self):
        return {str(f): (f.lstat().st_mtime_ns, f.lstat().st_mode, f.read_bytes() if f.is_file() else None)
                for f in sorted(self.top.rglob('*')) if 'bin' not in f.relative_to(self.top).parts}

    def test_nothing_changes_in_the_workspace_or_the_config_folder_and_no_slot_is_called(self):
        slots = self.ws / 'slots'
        slots.mkdir()
        for name in ('ask', 'tracker', 'code-host'):
            (slots / name).write_text(f'#!/bin/sh\ntouch "{self.top}/called"\n')
            (slots / name).chmod(0o755)
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-31', '', ''), ('W-32', '', '')],
                    [('W-31', 'Open', 'Merged', 'x'), ('W-32', 'Open', 'Coding', 'x')])
        self.opened(B, 'W-32', 'card')
        self.marked(B, 'W-32')
        self.bound('W-32', 'billing-epic')
        self.opened(C, 'price-study')
        folder = self.top / 'bin'
        folder.mkdir()
        (folder / 'claude').write_text(f'#!/bin/sh\necho "$*" >> "{folder}/calls"\necho \'{json.dumps([row(C, self.ws)])}\'\n')
        (folder / 'claude').chmod(0o755)
        before = self.state()
        self.assertFalse((common.config_dir() / 'machine').exists())
        r = subprocess.run([sys.executable, '-B', str(SCRIPT), '--ws', str(self.ws)], capture_output=True, text=True, timeout=60,
                           env={**os.environ, 'PATH': f"{folder}{os.pathsep}{os.environ['PATH']}"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('billing-epic (run): CLOSED', r.stdout)
        self.assertIn('price-study (adhoc): open', r.stdout)
        self.assertEqual(self.state(), before)
        self.assertEqual((folder / 'calls').read_text(), 'agents --json --all\n')

    def test_hundreds_of_sessions_with_long_ledgers_are_listed_in_time(self):
        touches = [{'ev': 'touch', 'kind': 'adhoc', 'cause': 'untagged', 'note': 'x' * 100}] * 1000
        for n in range(300):
            self.opened(sid_of(1000 + n), f'study-{n}', 'adhoc', *touches)
        began = time.monotonic()
        text = self.said()
        took = time.monotonic() - began
        self.assertIn('sessions: 300 on this machine', text)
        self.assertLess(took, 6, 'about 2 seconds is the aim, and a busy machine takes longer')


class Said(unittest.TestCase):
    def test_the_rule_that_a_coordinator_does_no_work_comes_first(self):
        seed = (PART / 'seeds/modes/coordinator.md').read_text()
        first = ' '.join(seed.split('\n\n')[1].split())
        self.assertIn('A coordinator does no work itself.', first)
        skill = ' '.join((PART / 'skills/coordinator/SKILL.md').read_text().split())
        for text in (first, skill):
            self.assertIn('coordinates, unblocks and delegates', text)
            self.assertIn('hands every piece of work to a controller', text)

    def test_the_part_names_no_command_that_records_or_starts(self):
        for f in PART.rglob('*.md'):
            self.assertNotRegex(f.read_text(), r'claude --bg|core/scripts/run\.py', f.name)


if __name__ == '__main__':
    unittest.main()
