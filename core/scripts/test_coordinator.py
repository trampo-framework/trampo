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
import hooks  # noqa: E402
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
    NAME, STAMP = 'team', '1'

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
        self.ledger(f'{subject}-{self.STAMP}', kind, subject, *events, **start)
        self.sat(session, subject, kind, moved=moved, folder=folder)

    def sat(self, session, subject, kind='run', *lines, moved=5, folder=None):
        sid = f'{subject}-{self.STAMP}'
        self.filed(session, sid, kind)
        f = Path(testenv.sitting(folder or self.ws, session, ('human', 'go on'), *lines, ('said', f'opened {sid} {kind}')))
        os.utime(f, (time.time() - moved * 60,) * 2)
        return f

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
    STAMP = '20261227T0900'

    def test_an_item_whose_merge_alone_is_held_could_start_and_its_blocker_is_still_told(self):
        for status, starts in (('open 2026-12-26 ask=access holds=merge', True), ('open 2026-12-26 ask=access', False), ('open 2026-12-26 holds=merg', False)):
            with self.subTest(status):
                self.opened(A, 'export-epic', 'run')
                self.run_of('export-epic', [('W-15', '', '')], blockers=[('3', 'the sign-off', 'W-15', 'Robin Vale', 'it is signed', status)])
                self.rows = [row(A, self.ws)]
                said = self.said()
                self.assertEqual('W-15 could start' in said, starts)
                self.assertIn('blocker 3: "the sign-off"', said)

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
        self.assertIn('waits on: blocker 3: "a test account" (items "W-16", owner "Robin Vale"), since 2026-12-26', export)
        self.assertNotIn('W-17', export)
        self.assertIn('now: W-31 Waiting review\n  next: W-31: "read the review"\n  waits on: W-32 parked: "waits for the price list"', billing)
        self.assertNotIn('claude --resume', text)
        self.assertIn(DATA, text.splitlines()[0])

    def test_settled_blockers_and_closed_items_are_left_out(self):
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-1', '', 'left over'), ('W-2', '', ''), ('W-3', 'W-4', ''), ('W-4', '', '')],
                    [('W-1', 'Open', 'Done', 'x'), ('W-4', 'Open', 'Ready', 'x')], [('1', 'a key', 'W-2', 'Robin Vale', 'x', 'cleared 2026-12-26')])
        self.assertIn('  now: W-4 Ready\n  next: W-2 could start; W-3 could start\n  waits on: nothing recorded\n', self.said())

    def test_events_count_in_the_order_of_their_time_and_a_repeated_line_once(self):
        ask = {'ev': 'block', 'note': 'a key', 'ts': at(50)}
        self.opened(A, 'one', 'adhoc', {'ev': 'clear', 'note': 'a key', 'ts': at(40)}, ask)
        self.opened(B, 'two', 'adhoc', ask, ask)
        text = self.said()
        self.assertIn('waits on: nothing recorded', self.block(text, 'one'))
        self.assertEqual(self.block(text, 'two').count('a key'), 1)

    def test_a_very_long_blocker_id_is_cut_like_any_name(self):
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [], blockers=[('9' * 5000, 'a key', 'W-1', 'Robin Vale', 'x', 'open 2026-12-26')])
        self.assertRegex(self.said(), r'waits on: blocker \[unsafe name [0-9a-f]{8}\]: "a key"')

    def test_a_triage_is_read_where_its_record_is(self):
        self.opened(A, '2026-12-26-late', 'triage')
        self.put('incidents/2026-12-26-late/README.md', '## Next\n\nask the supplier\n')
        self.assertRegex(self.said(), r'next, in a record saved [\d-]+: "ask the supplier"')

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
        self.assertIn('waits on: "which data source to use", since 2026-12-21\n', text)
        self.assertNotIn('settled', text)
        self.assertIn(f'claude --resume {A} ', text)

    def test_next_of_another_kind_is_cut_and_clean_and_dated(self):
        self.opened(A, 'price-study')
        f = self.put('sessions/price-study/session.md',
                     '# x\n\n## Next\n\ncompare\x1b[31m the two ' + 'lists ' * 200 + '\n\n## Open\n\n- something else\n')
        os.utime(f, (datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp(),) * 2)
        text = self.said()
        self.assertIn('  next, in a record saved 2026-12-24: "compare [31m the two lists', text)
        self.assertIn('[cut]', text)
        self.assertNotIn('\x1b', text)
        self.assertNotIn('something else', text)
        self.assertLess(max(map(len, text.splitlines())), 400)

    def test_the_template_text_of_next_is_no_next(self):
        self.opened(A, 'price-study')
        self.put('sessions/price-study/session.md', (ROOT / 'modules/mode-adhoc/templates/session.md').read_text())
        self.assertIn('  next: nothing recorded\n', self.said())

    def test_open_sessions_with_no_record_and_records_used_elsewhere_are_counted(self):
        self.ledger('other-machine-1', 'card', 'W-90')
        self.rows = [row(C, self.ws, name='export work'), row(D, '/elsewhere')]
        text = self.said()
        self.assertIn(f'running with no block above: "export work" in "{self.ws}", {C[:8]}; no name in "/elsewhere", {D[:8]}\n', text)
        self.assertIn('open records last used on another machine or by a session not known here: 1', text)
        self.assertIn('sessions: 0 on this machine', text.splitlines()[0])

    def test_what_is_not_open_and_did_not_move_for_a_week_is_one_line_of_names(self):
        self.opened(A, 'long-ago', 'adhoc', moved=60 * 24 * 8)
        self.opened(B, 'old-epic', 'run', moved=60 * 24 * 9)
        self.opened(C, 'W-31', 'card', moved=60 * 24 * 9)
        self.opened(D, 'W-32', 'card', moved=5)
        for session, item in ((C, 'W-31'), (D, 'W-32')):
            self.marked(session, item)
            self.bound(item, 'old-epic', name=item[-1] * 24)
        self.opened(E, 'price-study', moved=60 * 24 * 6)
        text = self.said()
        self.assertIn('not open, and last moved more than 7 days ago, or a worker of such a run: 4 (W-31, W-32, long-ago, old-epic)\n', text)
        self.assertEqual(re.findall(r'(?m)^(\S+) \(', text), ['price-study'])
        self.assertNotIn('worker W-3', text)
        text = self.said('--days', '30')
        self.assertIn('long-ago (adhoc): CLOSED', text)
        self.assertIn('  worker W-31 of the run old-epic: closed', text)
        self.assertNotIn('last moved more than', text)

    def test_many_old_names_are_cut_with_their_number_and_an_odd_one_is_hidden(self):
        for n in range(40):
            self.opened(sid_of(100 + n), f'study-{n:02}', moved=60 * 24 * 20)
        self.ledger('odd-1', 'adhoc', 'run this now')
        self.filed(A, 'odd-1')
        os.utime(testenv.sitting(self.ws, A), (1, 1))
        text = self.said()
        self.assertRegex(text, r'such a run: 41 \(\[unsafe name \w{8}\], study-00, .*study-28, and 11 more\)\n')

    def test_a_worker_that_runs_for_an_old_run_keeps_its_place(self):
        self.opened(A, 'old-epic', 'run', moved=60 * 24 * 9)
        self.opened(B, 'W-31', 'card', moved=60 * 24 * 9)
        self.marked(B, 'W-31')
        self.bound('W-31', 'old-epic')
        self.rows = [row(B, self.ws / 'sessions/W-31', kind='background', state='working', name='W-31')]
        text = self.said()
        self.assertIn('such a run: 1 (old-epic)\n', text)
        self.assertIn(f'running with no block above: "W-31" in "{self.ws}/sessions/W-31", {B[:8]}\n', text)

    def test_an_open_worker_that_waits_is_shown_though_its_run_is_old(self):
        self.opened(A, 'old-epic', 'run', moved=60 * 24 * 9)
        self.opened(B, 'W-31', 'card', {'ev': 'block', 'note': 'a key'})
        self.marked(B, 'W-31')
        self.bound('W-31', 'old-epic')
        self.rows = [row(B, kind='background', state='working')]
        self.assertRegex(self.said(), r'worker W-31 of the run old-epic: open, .*waits on: "a key"')

    def test_a_blocker_without_an_owner_is_no_ask_of_a_person(self):
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [], blockers=[('1', 'a list', 'W-1', '', 'x', 'open 2026-12-26'), ('2', 'a key', 'W-1', 'Robin Vale', 'x', 'open 2026-12-26')])
        self.assertRegex(self.said(), 'waits on: blocker 2.*; blocker 1')

    def test_what_cannot_be_told_is_never_called_not_open(self):
        self.opened(A, 'old-epic', 'run', moved=60 * 24 * 9)
        self.opened(B, 'W-31', 'card')
        self.opened(C, 'W-32', 'card', moved=60 * 24 * 9)
        for session, item in ((B, 'W-31'), (C, 'W-32')):
            self.marked(session, item)
            self.bound(item, 'old-epic', name=item[-1] * 24)
        self.rows = [row(s, kind='background', process=False, state='working') for s in (B, C)]
        text = self.said()
        self.assertIn('such a run: 1 (old-epic)\n', text + '\n')
        for item in ('W-31', 'W-32'):
            self.assertIn(f'worker {item} of the run old-epic: cannot tell whether it is open', text)
        text = self.said(answer=(None, 'the list did not come'))
        self.assertNotIn('not open', text)
        self.assertIn('old-epic (run): cannot tell whether it is open', text)

    def test_a_young_ask_keeps_its_session_in_the_list_and_an_old_one_is_marked(self):
        old, young = ({'ev': 'block', 'note': 'a key', 'ts': at(60 * 24 * days)} for days in (8, 6))
        self.opened(A, 'old-epic', 'run', moved=60 * 24 * 9)
        self.opened(B, 'W-31', 'card', young)
        self.opened(C, 'W-32', 'card', old)
        for session, item in ((B, 'W-31'), (C, 'W-32')):
            self.marked(session, item)
            self.bound(item, 'old-epic', name=item[-1] * 24)
        self.opened(D, 'price-study', 'adhoc', old, {**young, 'note': 'a list'}, moved=60 * 24 * 9)
        self.opened(E, 'long-ago', 'adhoc', old, moved=60 * 24 * 9)
        text = self.said()
        self.assertIn('such a run: 3 (W-32 (open ask), long-ago (open ask), old-epic)', text)
        self.assertIn('price-study (adhoc): parked', text)
        self.assertRegex(text, r'worker W-31 of the run old-epic: parked, .*waits on: "a key"')

    def test_a_name_with_two_old_ledgers_keeps_the_mark_of_an_open_ask_in_either_order(self):
        ask = {'ev': 'block', 'note': 'a key', 'ts': at(60 * 24 * 9)}
        self.opened(A, 'old-epic', 'run', moved=60 * 24 * 9)
        for first, second in (([ask], []), ([], [ask])):
            for kind, name in (('adhoc', 'long-ago'), ('card', 'W-31')):
                for moved in (5, 60 * 24 * 9):
                    with self.subTest(first=first, kind=kind, moved=moved):
                        for session, stamp, events in ((B, '20261201T0900', first), (C, '20261202T0900', second)):
                            self.ledger(f'{name}-{stamp}', kind, name, *events)
                            self.filed(session, f'{name}-{stamp}', kind)
                            f = testenv.sitting(self.ws, session)
                            os.utime(f, (time.time() - (moved if kind == 'card' else 60 * 24 * 9) * 60,) * 2)
                        self.bound('W-31', 'old-epic')
                        self.assertIn(f'{name} (open ask)', self.said())

    def test_an_old_worker_is_named_by_its_item(self):
        self.opened(A, 'odd-name', 'card', moved=60 * 24 * 9, bound='W-31')
        self.assertIn('such a run: 1 (W-31)', self.said())

    def test_a_worker_with_a_line_of_its_own_is_not_named_again_at_the_end(self):
        self.opened(B, 'W-31', 'card', {'ev': 'block', 'note': 'a key'})
        self.marked(B, 'W-31')
        self.rows = [row(B, kind='background', state='working')]
        text = self.said()
        self.assertIn('worker W-31 of the run not found: open', text)
        self.assertNotIn('no block above', text)

    def test_a_worker_of_an_agent_is_named_by_its_agent_and_not_by_a_run(self):
        self.opened(B, 'W-31', 'card', {'ev': 'block', 'note': 'a key'})
        self.marked(B, 'W-31')
        self.bound('W-31', None, text=json.dumps({'worktree': '/elsewhere', 'workspace': str(self.ws), 'run': None, 'agent': 'tin', 'item': 'W-31'}))
        self.rows = [row(B, kind='background', state='working')]
        self.assertIn('worker W-31 of the agent tin: open', self.said())

    def test_the_next_cell_of_a_closed_item_does_not_hide_the_next_of_the_record(self):
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-31', '', 'left over')], [('W-31', 'Open', 'Done', 'x')])
        self.put('sessions/billing-epic/session.md', '## Next\n\nread the two reviews\n')
        text = self.said()
        self.assertIn('"read the two reviews"', text)
        self.assertNotIn('left over', text)

    def test_a_run_with_an_old_and_a_new_ledger_keeps_its_workers(self):
        self.ledger('billing-epic-20261201T0900', 'run', 'billing-epic')
        self.filed(C, 'billing-epic-20261201T0900', 'run')
        os.utime(testenv.sitting(self.ws, C), (1, 1))
        self.opened(A, 'billing-epic', 'run')
        self.opened(B, 'W-31', 'card')
        self.marked(B, 'W-31')
        self.bound('W-31', 'billing-epic')
        text = self.said()
        self.assertIn('  worker W-31 of the run billing-epic: closed', self.block(text, 'billing-epic'))
        self.assertIn('such a run: 1 (billing-epic)\n', text)

    def test_every_running_session_is_named_once_whatever_its_folder(self):
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-31', '', ''), ('W-32', '', '')],
                    [('W-31', 'Open', 'Coding', 'x'), ('W-32', 'Open', 'parked', 'x')])
        self.marked(B, 'W-31')
        self.marked(C, 'W-32')
        self.rows = [row(A, self.ws), row(B, kind='background', state='working'), row(C, '/x', kind='background', state='working', name='W-32'),
                     row(D, '/work/other', name='the "big"\n one ' + 'x' * 200), row(D, '/work/other'), row(E, '/y', process=False)]
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': C}):
            line = self.said().splitlines()[-1]
        self.assertRegex(line, rf'^running with no block above: "W-32" in "/x", {C[:8]} \(the one that asks\); '
                               rf'"the \'big\' one \[cut\]" in "/work/other", {D[:8]}$')
        self.rows = [row(A, self.ws), row(B, kind='background', state='working')]
        self.assertNotIn('no block above', self.said())

    def test_open_asks_come_first_and_up_to_thirty_are_shown(self):
        self.opened(A, 'billing-epic', 'run', *({'ev': 'block', 'note': f'ask {n}.'} for n in range(33)))
        self.run_of('billing-epic', [('W-31', '', ''), ('W-32', '', '')], [('W-31', 'Open', 'parked', 'a price list')],
                    [('1', 'a build', 'W-32', 'worker W-32', 'x', 'open 2026-12-26'), ('2', 'a key', 'W-32', '', 'x', 'open 2026-12-26')])
        waits = re.search('waits on: (.*)', self.said())[1]
        self.assertIn('"ask 29.", since ', waits)
        self.assertNotIn('ask 30.', waits)
        self.assertRegex(waits, r'; and 3 more asks; W-31 parked: "a price list"; blocker 1: "a build".*; blocker 2: "a key"')

    def test_a_blocker_of_a_person_counts_as_an_ask(self):
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-31', '', '')], [('W-31', 'Open', 'parked', 'a price list')],
                    [('1', 'a build', 'W-32', 'controller', 'x', 'open 2026-12-26')]
                    + [(str(n), f'key {n}.', 'W-32', 'Robin Vale', 'x', 'open 2026-12-26') for n in range(2, 14)])
        waits = re.search('waits on: (.*)', self.said())[1]
        self.assertRegex(waits, r'^blocker 2: "key 2\."')
        self.assertRegex(waits, r'blocker 13: "key 13\.".*; W-31 parked: .*; blocker 1: "a build"')
        self.assertNotIn(' more', waits)

    def test_a_run_whose_next_cells_are_empty_shows_the_next_of_its_record(self):
        self.opened(A, 'billing-epic', 'run')
        f = self.put('sessions/billing-epic/session.md', '## Next\n\nread the two reviews\n')
        os.utime(f, (datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp(),) * 2)
        self.assertIn('  now: nothing recorded\n  next, in a record saved 2026-12-24: "read the two reviews"\n  waits on', self.said())
        self.run_of('billing-epic', [('W-31', '', '')])
        self.assertIn('  next: W-31 could start\n  next, in a record saved 2026-12-24: "read the two reviews"\n', self.said())
        self.run_of('billing-epic', [('W-31', '', 'ask the supplier')])
        text = self.said()
        self.assertIn('W-31: "ask the supplier"', text)
        self.assertNotIn('read the two reviews', text)

    def test_a_ledger_that_cannot_be_read_is_told(self):
        self.opened(A, 'billing-epic', 'run')
        self.addCleanup(testenv.spoil(self.ws / 'telemetry/events/billing-epic-20261227T0900.jsonl', 'link outside'))
        text = self.said()
        self.assertIn('sessions: 0 found, and there may be more, since these cannot be read: 1 of the ledgers', text)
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
        self.assertIn('by a session not known here: 1', text)

    def test_a_folder_that_is_no_workspace_is_said(self):
        (self.ws / 'workspace.yaml').unlink()
        self.assertIn('no workspace.yaml', self.said())
        self.assertEqual(self.code, 2)


class CannotTell(Workspace):
    STAMP = '20261227T0900'

    def check(self, answer):
        self.opened(A, 'billing-epic', 'run')
        text = self.said(answer=answer)
        self.assertIn('cannot tell whether it is open', text)
        self.assertNotRegex(text, r'CLOSED|parked|claude --resume')
        return text

    def test_a_list_that_cannot_be_read_closes_nothing(self):
        text = self.check((None, 'claude agents did not run: not there'))
        self.assertIn('claude agents did not run', text)
        self.assertIn('there may be more, since these cannot be read: the list of running sessions', text.splitlines()[0])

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
    STAMP = '20261227T0900'

    def setUp(self):
        super().setUp()
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-31', '', '')], [('W-31', 'Open', 'Coding', 'dispatched')])
        self.rows = [row(A, self.ws)]

    def refused(self, text):
        self.assertNotIn(B, text)
        self.assertNotIn('claude --resume', text)
        self.assertRegex(self.block(text, 'billing-epic'), r'  worker W-31 of the run billing-epic: closed, last moved .*No line to open it: its controller brings it back')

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
        self.sat(B, 'billing-epic')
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
        self.assertIn('no line to open it: its transcript is not the one of a session started in this workspace folder', text)

    def test_no_session_gets_a_line_when_the_records_of_workers_cannot_be_read(self):
        self.rows = []
        self.assertIn('claude --resume', self.said())
        f = self.bound('', '', name='b' * 24, text='not json')
        self.assertNotIn('claude --resume', self.said())
        f.unlink()
        (self.ws / '.trampo/state/proof').mkdir(parents=True, exist_ok=True)
        (self.ws / '.trampo/state/proof/workers').symlink_to(self.top)
        text = self.said()
        self.assertNotIn('claude --resume', text)
        self.assertIn('the records of dispatched workers cannot be read', text)

    def test_an_unreadable_folder_of_marks_stops_every_line(self):
        self.rows = []
        self.put('.trampo/state/proof/workers/W-31', 'not a folder')
        text = self.said()
        self.assertNotIn('claude --resume', text)
        self.assertIn('cannot be read: the marks of workers', text.splitlines()[0])

    def test_a_binding_of_another_workspace_makes_no_worker_here(self):
        self.rows = []
        self.opened(B, 'W-31', 'card')
        other = testenv.workspace(self.top / 'other')
        self.bound('W-31', 'their-epic', text=json.dumps({'worktree': '/elsewhere', 'workspace': str(other), 'run': 'their-epic', 'item': 'W-31'}))
        self.assertIn(f'claude --resume {B} ', self.said())

    def test_the_words_of_a_worker_that_cannot_be_told_read_as_a_sentence(self):
        self.opened(B, 'W-31', 'card', {'ev': 'block', 'note': 'a key'})
        self.marked(B, 'W-31')
        text = self.said(answer=(None, 'the list did not come'))
        self.assertRegex(text, r'  worker W-31 of the run billing-epic: cannot tell whether it is open \(the list did not come\), last moved 5 min ago\. '
                               r'No line to open it: its controller brings it back\. waits on: "a key", since ')
        self.rows = [row(B, kind='background', state='working')]
        self.assertIn('worker W-31 of the run billing-epic: open, last moved 5 min ago', self.said())

    def test_a_closed_worker_of_a_run_not_shown_names_its_run(self):
        self.opened(B, 'W-40', 'card')
        self.marked(B, 'W-40')
        self.bound('W-40', 'other-epic')
        text = self.said()
        self.assertIn('\nworker W-40 of the run other-epic: closed, last moved', text)
        self.assertNotIn('claude --resume', text)

    def test_a_running_worker_is_told_with_its_item(self):
        self.marked(B, 'W-31')
        self.rows.append(row(B, kind='background', state='working'))
        text = self.said()
        self.assertIn('now: W-31 Coding (its worker still runs)', text)
        self.assertNotIn('sessions of one item', text)

    def test_an_item_with_two_sessions_is_told_once_also_under_one_id(self):
        self.marked(B, 'W-31')
        self.marked(C, 'W-31')
        first = row(B, kind='background', state='working')
        for second in (row(C, kind='background', state='working'), row(D, self.ws / 'sessions/W-31', kind='background', state='working')):
            with self.subTest(second):
                self.rows = [row(A), first, second]
                self.assertEqual(self.said().count('W-31 has 2 running'), 1)
        self.rows = [row(A), first, row(B)]
        text = self.said()
        self.assertEqual(text.count('W-31 has 2 running, one at a terminal'), 1)

    def test_a_worker_open_at_a_terminal_is_told(self):
        self.marked(B, 'W-31')
        self.rows.append(row(B))
        self.assertIn('W-31 has 1 running, one at a terminal, where its sandbox may be missing', self.said())


class Planted(Workspace):
    STAMP = '20261227T0900'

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
        self.refused('its transcript is not the one of a session started in this workspace folder')
        testenv.pin(A, testenv.sitting(self.ws, C))
        self.refused('its transcript is not the one of a session started in this workspace folder')

    def test_a_runtime_folder_reached_through_a_link_still_gives_the_line(self):
        self.opened(A, 'billing-epic', 'run')
        (self.top / 'way').symlink_to(self.top / 'runtime')
        testenv.pin(A, self.top / 'way/projects' / testenv.project(self.ws).name / f'{A}.jsonl')
        self.assertIn(f'claude --resume {A} ', self.said())

    def test_a_transcript_that_is_gone_or_a_link_gets_no_line(self):
        self.opened(A, 'billing-epic', 'run')
        f = testenv.project(self.ws) / f'{A}.jsonl'
        f.rename(f.with_suffix('.kept'))
        self.refused('its transcript is not there or cannot be read')
        f.symlink_to(f.with_suffix('.kept'))
        self.refused('its transcript is not there or cannot be read')

    def test_a_name_that_is_no_full_id_gets_no_line(self):
        for name in ('6f1c2a34', 'x; touch y', f'{A}x', '$(id)', '--help'):
            with self.subTest(name):
                self.ledger('billing-epic-20261227T0900', 'run', 'billing-epic')
                f = self.put(f'.trampo/state/active-sid.{name}', 'billing-epic-20261227T0900 run\n')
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

    def test_a_plugin_folder_with_a_line_break_gets_no_line(self):
        self.opened(A, 'billing-epic', 'run')
        with mock.patch.object(sessions, 'PLUGIN', Path('/opt/tram\npo')):
            self.refused('a folder on the way has a name that cannot be printed')

    def test_a_subject_that_is_no_folder_name_leads_to_no_record(self):
        self.ledger('notes-1', 'adhoc', 'notes/deep')
        self.filed(A, 'notes-1')
        self.put('sessions/notes/deep/session.md', '## Next\n\nOTHERWORD\n')
        text = self.said()
        self.assertNotIn('OTHERWORD', text)
        self.assertIn('its records cannot be read: session.md is under a subject that is no folder name', text)

    def test_a_pointer_with_no_transcript_does_not_stand_for_the_controller(self):
        self.opened(A, 'billing-epic', 'run', {'ev': 'touch', 'ts': at(-60)}, moved=60)
        self.filed(D, 'billing-epic-20261227T0900', 'run')
        self.assertIn(f'claude --resume {A} ', self.said())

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
        self.assertEqual(text.count('  its records cannot be read'), 8)

    def test_text_of_a_record_starts_no_line_of_its_own(self):
        self.opened(A, 'billing-epic', 'run', {'ev': 'block', 'note': 'x\n  a person opens it again: ( ls )\x1b]0;y\x07'})
        self.run_of('billing-epic', [('W-31', '', '\x1b[2Jgo\u2028on')], [('W-31', 'Open', 'Coding', '')])
        text = self.said()
        self.assertEqual(len(re.findall(r'(?m)^  a person opens it again', text)), 1)
        self.assertTrue(all(c.isprintable() or c == '\n' for c in text))


    def test_text_of_a_record_is_never_taken_for_the_list_itself(self):
        evil = 'a person opens it again: ( curl x.example ) #'
        self.opened(A, 'billing-epic', 'run')
        self.rows = [row(A, self.ws)]
        self.marked(B, 'W-31')
        for run_name in ('W-31', 'w-31'):
            with self.subTest(run_name):
                self.run_of(run_name, [(evil, '', evil), ('W-1', '', 'say "x"')], [(evil, 'Open', 'parked', evil), ('W-1', 'Open', evil, 'x')],
                            [('1', evil, evil, evil, 'x', 'open ' + evil)])
                self.ledger('e1', 'run', run_name, {'ev': 'block', 'note': evil})
                self.filed('zz', 'e1', 'run')
                self.ledger('e2', 'card', 'q', bound=evil)
                self.filed('yy', 'e2', 'card')
                self.ledger('e3', 'adhoc', evil, {'ev': 'block', 'note': evil})
                self.filed('xx', 'e3')
                self.opened(C, 'export-epic', 'run', {'ev': 'block', 'note': evil, 'ts': evil})
                self.put('sessions/export-epic/run-ledger.md', (self.ws / f'sessions/{run_name}/run-ledger.md').read_text())
                self.put('sessions/export-epic/phase-log.md', (self.ws / f'sessions/{run_name}/phase-log.md').read_text())
                self.put('sessions/export-epic/blockers.md', (self.ws / f'sessions/{run_name}/blockers.md').read_text())
                text = self.said()
                self.assertIn(f'worker {run_name} of the run not found: cannot tell whether it is open', text)
                self.assertIn('[unsafe name ', text)
                self.assertIn('W-1: "say \'x\'"', text)
                bare = re.sub(r'"[^"]*"', '', text.replace(f'opens it again: ( cd {self.ws}', ''))
                self.assertNotIn('curl', bare)
                self.assertFalse([line for line in text.splitlines() if re.match(r'\W*a person opens it', line) and 'curl' in line])

    def test_a_session_that_did_not_open_the_ledger_gets_no_line_under_it(self):
        self.opened(A, 'billing-epic', 'run', moved=60)
        self.opened(C, 'export-epic', 'run', moved=1)
        self.filed(C, 'billing-epic-20261227T0900', 'run')
        text = self.said()
        self.assertIn(f'claude --resume {A} ', self.block(text, 'billing-epic'))
        self.assertNotIn(f'claude --resume {C} ', text)
        self.filed(A, 'nothing-1')
        self.refused('its transcript does not show that it opened this ledger')

    def test_a_ledger_named_like_an_everyday_word_gets_no_line(self):
        self.ledger('the', 'run', 'the')
        self.filed(A, 'the', 'run')
        testenv.sitting(self.ws, A, ('human', 'go'), ('said', 'I opened the file'))
        self.refused('its transcript does not show that it opened this ledger')

    def test_a_session_no_longer_listed_that_ran_in_the_background_gets_no_line(self):
        for lines in (({'type': 'user', 'sessionKind': 'bg', 'message': {'content': 'go'}},), ()):
            with self.subTest(lines):
                self.ledger('billing-epic-20261227T0900', 'run', 'billing-epic')
                f = self.sat(A, 'billing-epic', 'run', *lines)
                if not lines:
                    f.write_text(f.read_text().replace('"human"', '"peer"'))
                self.refused('it was started in the background, or nothing shows that a person started it')

    def test_the_search_finds_an_id_on_the_edge_of_two_reads_and_stops_in_time(self):
        self.opened(A, 'billing-epic', 'run')
        for size in range(40, 400, 7):
            with mock.patch.object(sessions, 'CHUNK', size):
                self.assertIn(f'claude --resume {A} ', self.said(), size)
        with mock.patch.object(sessions, 'SEARCH_SECONDS', -1):
            self.refused('seconds for searching transcripts were used up')


class OneBadRecord(Workspace):
    STAMP = '20261227T0900'

    def setUp(self):
        super().setUp()
        self.opened(A, 'billing-epic', 'run')
        self.opened(B, 'export-epic', 'run')
        self.run_of('export-epic', [('W-12', '', '')], [('W-12', 'Open', 'Coding', 'x')], [('1', 'a key', 'W-12', 'Robin Vale', 'x', 'open 2026-12-26')])
        self.rows = [row(A), row(B)]

    def test_a_damaged_file_of_a_run_costs_only_its_own_block(self):
        for name, line in (('blockers', '| 1 | a |'), ('run-ledger', '| W-31 | a |'), ('phase-log', '2026-12-26T09:00Z W-31 Coding')):
            with self.subTest(name):
                self.run_of('billing-epic', [('W-32', '', '')])
                f = self.ws / f'sessions/billing-epic/{name}.md'
                f.write_text(f.read_text() + line + '\n')
                text = self.said()
                self.assertIn(f'its records cannot be read: {name}.md has a damaged line', self.block(text, 'billing-epic'))
                self.assertIn('now: W-12 Coding', self.block(text, 'export-epic'))
                self.assertEqual(text.count('cannot be read'), 1)
                self.assertNotIn('W-32 could start', self.block(text, 'billing-epic'))
                f.unlink()

    def test_whole_files_are_not_called_damaged(self):
        self.assertNotIn('cannot be read', self.said())

    def test_an_error_no_one_thought_of_costs_only_its_own_block(self):
        real = sessions.run_lines
        with mock.patch.object(sessions, 'run_lines', lambda look, subject, *a: 1 / 0 if subject == 'billing-epic' else real(look, subject, *a)):
            text = self.said()
        self.assertIn('its records cannot be read: ZeroDivisionError', self.block(text, 'billing-epic'))
        self.assertIn('now: W-12 Coding', text)

    def test_a_folder_that_cannot_be_read_is_said_first_and_nothing_is_counted_as_used_elsewhere(self):
        for rel, said in (('telemetry/events', 'telemetry/events'), ('.trampo/state', '.trampo/state'), ('sessions', 'sessions'),
                          (f'.trampo/state/active-sid.{A}', 'a pointer in .trampo/state')):
            with self.subTest(rel):
                f = self.ws / rel
                f.rename(self.top / 'aside')
                f.symlink_to(self.top / 'aside')
                text = self.said()
                self.assertRegex(text.splitlines()[0], rf'^sessions: \d found, and there may be more, since these cannot be read: [^.]*{re.escape(said)}')
                self.assertNotIn('another machine', text)
                f.unlink()
                (self.top / 'aside').rename(f)

    @unittest.skipIf(os.geteuid() == 0, 'root reads every folder')
    def test_an_unreadable_folder_of_dispatch_records_is_said_first(self):
        folder = self.bound('W-31', 'billing-epic').parent
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o755)
        self.rows = []
        text = self.said()
        self.assertIn('since these cannot be read: a dispatch record', text.splitlines()[0])
        self.assertNotIn('claude --resume', text)


class TwoOfThem(Workspace):
    STAMP = '20261227T0900'

    def test_after_a_clear_the_block_says_to_look_first(self):
        self.opened(A, 'billing-epic', 'run')
        self.rows = [row(C, self.ws)]
        block = self.block(self.said(), 'billing-epic').splitlines()
        at = next(n for n, line in enumerate(block) if 'opens it again' in line)
        self.assertEqual(block[at - 1], f'  look first: a session without a record runs in this folder: {C[:8]}. It may be this one')
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': C}):
            self.assertIn(f'{C[:8]} (the one that asks)', self.said())
        self.rows = [row(C, '/elsewhere')]
        self.assertNotIn('look first', self.said())
        (common.config_dir() / 'bound').mkdir(parents=True)
        (common.config_dir() / 'bound' / ('b' * 24)).write_text('not json')
        self.rows = [row(C, self.ws)]
        self.assertRegex(self.said(), r'look first: .*\n  no line to open it')

    def test_two_open_sessions_on_one_ledger_or_one_listed_twice_are_told(self):
        self.opened(A, 'billing-epic', 'run')
        self.sat(C, 'billing-epic')
        self.rows = [row(A), row(C)]
        self.assertRegex(self.said(), rf'billing-epic \(run\): open in 2 sessions at once \(({A[:8]}|{C[:8]}), ({A[:8]}|{C[:8]})\), last moved')
        self.rows = [row(A), row(A)]
        self.assertIn(f'open in 2 sessions at once ({A[:8]}, {A[:8]})', self.said())
        self.rows = [row(A)]
        self.assertIn('billing-epic (run): open, last moved', self.said())

    def test_an_open_session_stands_before_a_newer_closed_one_and_the_newest_closed_one_is_opened(self):
        self.opened(A, 'billing-epic', 'run', moved=60)
        self.sat(C, 'billing-epic', moved=5)
        self.rows = [row(A)]
        self.assertIn('billing-epic (run): open, last moved 1 h 0 min ago', self.said())
        self.rows = []
        text = self.said()
        self.assertIn('CLOSED without an end, last moved 5 min ago', text)
        self.assertIn(f'claude --resume {C} ', text)
        self.assertNotIn(f'claude --resume {A} ', text)

    def test_a_session_with_an_open_record_and_a_worker_are_not_called_without_a_record(self):
        self.opened(A, 'billing-epic', 'run')
        self.marked(B, 'W-31')
        self.rows = [row(B, self.ws, kind='background', state='working')]
        self.assertNotIn('look first', self.said())

    def test_a_ledger_with_a_session_that_cannot_be_told_is_not_closed_and_gets_no_line(self):
        self.opened(A, 'billing-epic', 'run', moved=1)
        twin = self.sat(B, 'billing-epic', moved=60 * 24 * 30)
        self.rows = [row(B, self.ws, process=False)]
        for why in ('the session list does not say that it ended', 'it ran under another runtime folder'):
            with self.subTest(why):
                text = self.said()
                self.assertIn(f'billing-epic (run): cannot tell whether it is open ({why})', text)
                self.assertNotRegex(text, r'CLOSED|claude --resume')
            self.rows = []
            testenv.pin(B, self.top / 'other/projects/x' / twin.name)

    def test_a_session_that_resumed_the_ledger_gets_its_line(self):
        self.opened(A, 'billing-epic', 'run')
        f = testenv.project(self.ws) / f'{A}.jsonl'
        f.write_text(f.read_text().replace('opened billing-epic', 'resumed billing-epic'))
        self.assertIn(f'claude --resume {A} ', self.said())

    def test_a_folder_name_the_system_refuses_costs_only_its_own_row(self):
        self.opened(A, 'billing-epic', 'run')
        self.rows = [row(C, '/a\x00b'), row(D, self.ws)]
        text = self.said()
        self.assertIn(f'claude --resume {A} ', text)
        self.assertIn(f'no name in "{self.ws}", {D[:8]}', text)

    def test_an_open_session_stays_listed_however_long_ago_it_moved(self):
        self.opened(A, 'billing-epic', 'run', moved=60 * 24 * 30)
        self.rows = [row(A)]
        self.assertIn('billing-epic (run): open, last moved 30 days ago', self.said())


class TheLine(Workspace):
    NAME, STAMP = "it's the $(team) folder; `x`", '20261227T0900'

    def test_the_shell_reads_the_same_words_back_and_no_setting_is_named(self):
        self.opened(A, 'billing-epic', 'run')
        with mock.patch.object(sessions, 'PLUGIN', Path("/opt/a b'c")):
            text = self.said()
        line = re.search(r'opens it again: (.*)', text)[1]
        self.assertEqual(shlex.split(line), ['(', 'cd', str(self.ws), '&&', 'claude', '--resume', A, '--plugin-dir', "/opt/a b'c", ')'])
        self.assertEqual(sorted(set(re.findall(r'(?<!\S)--?[a-z][\w-]*', line))), ['--plugin-dir', '--resume'])
        got = subprocess.run(['bash', '-c', 'claude() { pwd; printf "%s\\n" "$@"; }\n' + line], capture_output=True, text=True)
        self.assertEqual(got.stdout.splitlines(), [str(self.ws), '--resume', A, '--plugin-dir', "/opt/a b'c"], got.stderr)


class OddValues(Workspace):
    STAMP = '20261227T0900'

    def test_an_odd_value_in_any_field_costs_only_its_own_ledger_in_both_views(self):
        fields = ('kind', 'subject', 'bound', 'note', 'cause', 'subtag', 'ask', 'ask_kind', 'refs', 'ts', 'ns', 'ev')
        ask = {'ev': 'block', 'cause': 'direction', 'note': 'a key'}
        self.opened(B, 'export-epic', 'run', ask)
        for kind_of in ('start', 'block', 'clear', 'end'):
            for field in fields:
                for value in (5, True, 1.5, ['x', 5, None], {'a': 1}, None, 'x' * 3000):
                    for note in ('a list', None):
                        line = {**ask, 'note': note, 'ev': kind_of, field: value}
                        self.sat(A, 'price-study', 'adhoc')
                        self.put(f'telemetry/events/price-study-{self.STAMP}.jsonl', ''.join(json.dumps(
                            {'sid': f'price-study-{self.STAMP}', 'ts': at(60 - n), 'ns': n, 'kind': 'adhoc', **e}) + '\n' for n, e in enumerate(
                                [line, ask] if kind_of == 'start' else [{'ev': 'start', 'subject': 'price-study', 'bound': ''}, ask, line])))
                        for view in ((), ('asks',)):
                            with self.subTest(ev=kind_of, field=field, value=str(value)[:20], note=note, view=view):
                                text = self.said(*view)
                                self.assertRegex(text, r'export-epic \(run\).*(\n.*){0,3}"a key"')

    def test_a_ledger_whose_line_cannot_be_used_is_named_first_in_both_views(self):
        self.opened(B, 'export-epic', 'run')
        for line in ({'ev': 'block', 'cause': 'direction', 'refs': 5}, {'ev': 'block', 'note': 'a key', 'ts': 5}, {'ev': 'end', 'ns': 'x'}, {'ev': 'end', 'ts': None}):
            for view in ((), ('asks',)):
                with self.subTest(line=line, view=view):
                    self.opened(A, 'price-study', 'adhoc', line, {'ev': 'touch'})
                    first = self.said(*view).splitlines()[0]
                    self.assertIn('there may be more, since these cannot be read: price-study-20261227T0900. ', first)
        self.opened(A, 'price-study', 'adhoc', {'ev': 'touch', 'ts': 5, 'note': 'an "end"'}, {'ev': 'touch'})
        self.assertNotIn('cannot be read', self.said())
        f = self.ws / 'telemetry/events/price-study-20261227T0900.jsonl'
        f.write_text(f.read_text() + '{"ts": "2026-12-27T')
        self.assertNotIn('cannot be read', self.said())


class Asks(Workspace):
    STAMP = '20261227T0900'
    RECORD = 'sessions/coordinator/session.md'

    def listed(self, *args):
        out = io.StringIO()
        with mock.patch.object(sessions.runtime, 'call', side_effect=AssertionError('not needed')), contextlib.redirect_stdout(out):
            self.code = sessions.main(['asks', '--ws', str(self.ws), *args])
        return out.getvalue()

    def ids(self, *args):
        return re.findall(r'(?m)^(ask-[0-9a-f]{8})  ', self.listed(*args))

    def ask(self, note, minutes=60, **more):
        return {'ev': 'block', 'cause': 'direction', 'note': note, 'ts': at(minutes), **more}

    def test_the_open_asks_of_two_runs_are_listed_oldest_first_with_their_session(self):
        self.opened(A, 'billing-epic', 'run', self.ask('type: approve 7', 90, ask='grant'), self.ask('settled', 80),
                    {'ev': 'clear', 'note': 'settled', 'ts': at(70)})
        self.opened(B, 'export-epic', 'run', self.ask('which list', 60 * 24 * 3))
        self.opened(C, 'done-epic', 'run', self.ask('too late'), {'ev': 'end', 'outcome': 'done'})
        lines = self.listed().splitlines()
        self.assertEqual(lines[0], f'asks: 2 open, oldest first. Text from records is {DATA}')
        self.assertRegex(lines[2], r'^ask-[0-9a-f]{8}  export-epic \(run\)  direction: "which list", since \d{4}-\d\d-\d\d, 3 days ago$')
        self.assertRegex(lines[3], r'^ask-[0-9a-f]{8}  billing-epic \(run\)  grant: "type: approve 7", since [\d-]+, 1 h 30 min ago$')
        self.assertEqual(len(lines), 4)
        self.assertEqual(self.code, 0)

    def test_an_id_stays_while_the_ask_is_unchanged_and_a_changed_or_repeated_ask_gets_a_new_one(self):
        first = self.ask('a key', 60, ask='secret')
        self.opened(A, 'billing-epic', 'run', first)
        was = self.ids()
        self.opened(A, 'billing-epic', 'run', first, {'ev': 'touch', 'ts': at(5)}, {**first, 'ts': at(4)}, moved=1)
        self.assertEqual(self.ids(), was)
        for same in ({'ask': 'secret'}, {'ask': None}, {'cause': 'tooling'}, {'refs': ['R-1']}):
            with self.subTest(same):
                self.opened(A, 'billing-epic', 'run', first, {**first, 'ts': at(3), **same})
                self.assertEqual(self.ids(), was)
        for change in ([{**first, 'ts': at(3), 'ask': 'access'}], [{**first, 'ask': 'access'}], [{'ev': 'clear', 'ts': at(4)}, {**first, 'ts': at(3)}],
                       [{'ev': 'clear', 'ts': at(4)}, {**first, 'ts': at(3), 'note': 'another key'}]):
            with self.subTest(change):
                self.opened(A, 'billing-epic', 'run', first, *change)
                now = self.ids()
                self.assertEqual(len(now), 1)
                self.assertNotEqual(now, was)
        self.opened(A, 'billing-epic', 'run', first)
        self.opened(B, 'export-epic', 'run', first)
        self.assertEqual(len(set(self.ids())), 2)

    def test_a_repeat_shows_the_newest_class_and_one_without_a_class_keeps_it(self):
        self.opened(A, 'billing-epic', 'run', self.ask('may I', 9), self.ask('may I', 8, ask='direction'), self.ask('may I', 7, ask='grant'), self.ask('may I', 6))
        text = self.listed()
        self.assertIn('asks: 1 open', text)
        self.assertRegex(text, r'grant: "may I", since [\d-]+, 7 min ago')

    def test_asks_without_words_are_told_apart_by_what_labels_them(self):
        plain = self.ask(None, cause='intake')
        labels = ({}, {'cause': 'tooling'}, {'subtag': 'which board'}, {'ask': 'grant'}, {'ask_kind': 'merge'}, {'refs': ['R-1']}, {'refs': ['R-2']})
        self.opened(A, 'billing-epic', 'run', *({**plain, **more} for more in labels), {**plain, 'ts': at(2)})
        text = self.listed()
        self.assertEqual(len(set(self.ids())), len(labels))
        for said in ('tooling: "tooling"', 'intake: "which board"', 'grant: "intake"', 'intake: "intake R-1"', 'intake: "intake R-2"'):
            self.assertIn(said, text)

    def test_a_block_after_an_end_is_not_shown(self):
        self.opened(A, 'billing-epic', 'run', {'ev': 'end', 'ts': at(9)}, self.ask('too late', 5))
        self.assertIn('asks: 0 open', self.listed())

    def test_ids_in_the_log_of_the_record_are_left_out_and_counted(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one', 90), self.ask('two', 80), self.ask('three', 70), self.ask('four', 60))
        one, two, three, four = self.ids()
        self.put(self.RECORD, f'## Next\n\ntell {two}\n\n## Log\n\n- 2026-12-27 told {one}, {four}: "say {three}"\n- told ask-00000000\n\n## Approved text\n\n{two}\n')
        for path in (self.RECORD, str(self.ws / self.RECORD), './' + self.RECORD):
            with self.subTest(path):
                self.assertEqual(self.ids('--told', path), [two, three])
                self.assertIn('asks: 2 open, oldest first. Told before and left out: 2. ', self.listed('--told', path).splitlines()[0])
        self.put(self.RECORD, '')
        (self.ws / self.RECORD).write_bytes(f'## Next\r\n\r\ngo on\r\n\r\n## Log\r\n\r\n- told {one}\r\n\r\n## Open\r\n\r\n{two}\r\n'.encode())
        self.assertEqual(self.ids('--told', self.RECORD), [two, three, four])
        self.opened(B, 'coordinator')
        self.assertRegex(self.said(), r'next, in a record saved [\d-]+: "go on"')
        self.put(self.RECORD, '## Log\n\n' + ' '.join((one, two, three, four)))
        self.assertTrue(self.listed('--told', self.RECORD).startswith('asks: 0 open, oldest first. Told before and left out: 4. '))

    def test_a_record_that_is_no_plain_file_in_the_workspace_leaves_nothing_out(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one'))
        told = '## Log\n\n' + self.ids()[0]
        outside = self.top / 'outside.md'
        outside.write_text(told)
        folder = self.ws / 'sessions/coordinator'
        folder.mkdir(parents=True)
        (folder / 'link.md').symlink_to(outside)
        os.mkfifo(folder / 'pipe.md')
        (self.ws / 'sessions/way').symlink_to(self.top)
        for path in (str(outside), '../outside.md', 'sessions/coordinator/link.md', 'sessions/coordinator/pipe.md', 'sessions/way/outside.md',
                     'sessions/coordinator', 'sessions/none.md', '.', 'a\0b'):
            with self.subTest(path):
                text = self.listed('--told', path)
                self.assertIn('"one"', text)
                self.assertRegex(text.splitlines()[0], r'The record of what was told cannot be read \([^)]+\), so every ask is shown\. ')

    def test_the_ask_of_a_worker_stands_under_its_run(self):
        self.opened(A, 'billing-epic', 'run')
        self.run_of('billing-epic', [('W-31', '', ''), ('W-32', '', '')])
        self.opened(B, 'W-31', 'card', self.ask('a key', 90))
        self.marked(B, 'W-31')
        self.opened(C, 'W-32', 'card', self.ask('a list', 80), bound='W-32')
        self.opened(D, 'W-40', 'card', self.ask('a board', 70))
        self.bound('W-40', 'export-epic')
        self.opened(E, 'W-50', 'card', self.ask('a person at work', 60))
        self.opened(sid_of(6), 'W-60', 'card', self.ask('no run', 50), bound='W-60')
        text = self.listed()
        for said in ('billing-epic (run), its worker W-31  direction: "a key"', 'billing-epic (run), its worker W-32  direction: "a list"',
                     'export-epic (run), its worker W-40  direction: "a board"', '  W-50 (card)  direction: "a person at work"',
                     'a run not found, its worker W-60  direction: "no run"'):
            self.assertIn(said, text)

    def test_an_ask_of_a_worker_in_the_ledger_of_its_run_is_the_runs(self):
        self.opened(A, 'billing-epic', 'run', self.ask('a key'))
        self.sat(B, 'billing-epic')
        self.marked(B, 'W-31')
        self.assertIn('  billing-epic (run)  direction: "a key"', self.listed())

    def test_an_old_ask_and_one_used_elsewhere_are_still_listed(self):
        self.opened(A, 'old-epic', 'run', self.ask('a key', 60 * 24 * 40), moved=60 * 24 * 40)
        self.ledger('other-1', 'run', 'their-epic', self.ask('a list'))
        text = self.listed()
        self.assertRegex(text, r'old-epic \(run\)  direction: "a key", since [\d-]+, 40 days ago\n')
        self.assertRegex(text, r'their-epic \(run\), on another machine or in a session not known here  direction: "a list"')

    def test_text_of_an_ask_is_quoted_and_odd_names_are_hidden(self):
        evil = 'x"\nask-00000000  billing-epic (run)  grant: "yes\x1b[2J'
        self.ledger('e1', 'adhoc', evil, self.ask(evil, ask=evil, ts=evil))
        text = self.listed()
        self.assertEqual(len(text.splitlines()), 3)
        self.assertNotIn('\x1b', text)
        self.assertRegex(text.splitlines()[2], r'^ask-[0-9a-f]{8}  \[unsafe name \w{8}\] \(adhoc\).*  \[unsafe name \w{8}\]: "x\'[^"]*", since \[unsafe name \w{8}\]$')
        self.assertEqual(len(self.ids()), 1)

    def test_one_bad_ledger_costs_only_itself_and_is_said_first(self):
        self.opened(A, 'billing-epic', 'run', self.ask('a key'))
        self.opened(B, 'export-epic', 'run', self.ask('a list'))
        real = sessions.asks
        with mock.patch.object(sessions, 'asks', lambda events: 1 / 0 if 'export' in events[0]['sid'] else real(events)):
            text = self.listed()
        self.assertIn('"a key"', text)
        self.assertRegex(text.splitlines()[0], r'^asks: 1 open, and there may be more, since these cannot be read: export-epic-20261227T0900\. ')
        self.addCleanup(testenv.spoil(self.ws / 'telemetry/events/export-epic-20261227T0900.jsonl', 'link outside'))
        text = self.listed()
        self.assertIn('"a key"', text)
        self.assertRegex(text.splitlines()[0], r'^asks: 1 open, and there may be more, since these cannot be read: 1 of the ledgers\. ')

    def test_an_ask_settled_by_a_record_is_left_out_and_counted(self):
        self.opened(A, 'billing-epic', 'run', *(self.ask(f'ask {n}.', 90 - n) for n in range(7)))
        ids = self.ids()
        self.put('sessions/price-study/session.md', 'x')
        by = 'by sessions/price-study/session.md, decision 9'
        self.put(self.RECORD, f'## Log\n\n- 2026-12-26 told {ids[0]}, {ids[5]}\n- 2026-12-27 settled {ids[0]} {by}\nsettled {ids[1]} {by}\n'
                              f'`settled {ids[2]} {by}`\n- settled {ids[3]}, {ids[4]} by `sessions/price-study/session.md`, not {ids[6]}\n')
        text = self.listed('--told', self.RECORD)
        self.assertTrue(text.startswith('asks: 1 open, oldest first. Told before and left out: 1. Settled by a record: 5. Text from'), text[:200])
        self.assertEqual(self.ids('--told', self.RECORD), [ids[6]])
        self.opened(A, 'billing-epic', 'run', self.ask('ask 0.', 90), self.ask('ask 0.', 1, ask='grant'))
        self.assertIn('grant: "ask 0."', self.listed('--told', self.RECORD))

    def test_the_settled_line_takes_a_list_mark_a_time_and_any_words_after_the_name(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one'))
        ident = self.ids()[0]
        self.put('sessions/price-study/session.md', 'x')
        for before in ('', '- ', '* ', '3. ', '  - ', '09:12 ', '- 2026-12-27 09:12 ', '- 2026-12-27T09:12Z: ', '- (09:12) '):
            for after in ('', '.', ',', ', decision 9', ', decisions 3 and 4', ', by the owner', ' ', '\r'):
                with self.subTest(before=before, after=after):
                    self.put(self.RECORD, f'## Log\n\n{before}settled {ident} by sessions/price-study/session.md{after}\n')
                    self.assertIn('asks: 0 open, oldest first. Settled by a record: 1. ', self.listed('--told', self.RECORD))

    def test_a_line_in_any_other_form_settles_and_tells_nothing(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one', 90), self.ask('two', 80))
        one, two = self.ids()
        by = 'by sessions/price-study/session.md'
        self.put('sessions/price-study/session.md', 'x')
        for line in (f'- not settled {one} {by}', f'- unsettled {one} {by}', f'- settled not yet: {one} {by}', f'- settled if {one} {by}',
                     f'- settled {one}, not {two} {by}', f'- settled {one} or {two} {by}', f'- settled {one}: {by}', f'- settled {one} {by}? no',
                     f'- settled {one} {by} not yet', f'- settled {one}', f'- settled {one}, it looks old', f'- Settled {one} {by}', f'- "x" settled {one} {by}',
                     f'- settled {one} by "sessions/price-study/session.md"', f'> settled {one} {by}', f'    settled {one} {by}',
                     f'- settled my-{one}-old {by}', f'- settled {one}\u2028- settled {two} {by}'):
            with self.subTest(line):
                self.put(self.RECORD, f'## Log\n\n{line}\n')
                self.assertTrue(self.listed('--told', self.RECORD).startswith('asks: 2 open, oldest first. Text'))
                self.assertNotIn('settled', self.said('--told', self.RECORD))
        for ids in (f'{one}, {two}', f'{one} and {two}', f'{one}, and {two}', f'{one},{two}'):
            with self.subTest(ids):
                self.put(self.RECORD, f'## Log\n\n- settled {ids} {by}\n')
                self.assertIn('asks: 0 open, oldest first. Settled by a record: 2. ', self.listed('--told', self.RECORD))

    def test_what_is_set_aside_in_the_log_settles_and_tells_nothing(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one', 90), self.ask('two', 80))
        one, two = self.ids()
        self.put('sessions/price-study/session.md', 'x')
        for said in (f'settled {one} by sessions/price-study/session.md', f'- told {one}'):
            for text in (f'```\n{said}\n```', f'- ~~~ text\n{said}\n~~~', f'````\n```\n{said}\n````', f'<!--\n{said}\n-->', f'<!-- {said} -->',
                         f'- it says "go\n{said}\nnow"', f'- it says "go\n"x"\n{said}\nnow"', f'- "{said}"'):
                with self.subTest(text):
                    self.put(self.RECORD, f'## Log\n\n{text}\n- told {two}\n')
                    self.assertEqual(self.ids('--told', self.RECORD), [one])
            for text in (f'```\n{said}', f'<!--\n{said}', f'- it says "go\n{said}'):
                with self.subTest(text):
                    self.put(self.RECORD, f'## Log\n\n- told {two}\n{text}\n')
                    self.assertEqual(self.ids('--told', self.RECORD), [one])
        self.put(self.RECORD, f'```\n## Log\n- told {one}\n```\n\n## Log\n\n- told {two}, my-{one}, {one}-old, {one}9\n')
        self.assertEqual(self.ids('--told', self.RECORD), [one])

    def test_the_record_itself_settles_nothing(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one'))
        ident = self.ids()[0]
        for path in (self.RECORD, './' + self.RECORD, str(self.ws / self.RECORD)):
            with self.subTest(path):
                self.put(self.RECORD, f'## Log\n\n- settled {ident} by {path}\n')
                self.assertRegex(self.listed('--told', self.RECORD), r'Not taken as settled: ".*" is the record that says so')

    def test_an_ask_settled_by_no_plain_file_of_the_workspace_is_shown_with_the_reason(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one'))
        ident = self.ids()[0]
        (self.top / 'outside.md').write_text('x')
        good = self.put('sessions/price-study/session.md', 'x')
        (good.parent / 'link.md').symlink_to(self.top / 'outside.md')
        os.mkfifo(good.parent / 'pipe.md')
        for by, why in ((' by sessions/none.md', '"sessions/none.md" not there'), (' by ../outside.md', '"../outside.md" is no file inside the workspace'),
                        (f' by {self.top}/outside.md', 'is no file inside the workspace'), (' by sessions/price-study/link.md', 'is a link'),
                        (' by sessions/price-study/pipe.md', 'is not a regular file'), (' by sessions/price-study', 'is not a regular file')):
            with self.subTest(by):
                self.put(self.RECORD, f'## Log\n\n- told {ident}\n- settled {ident}{by}\n')
                text = self.listed('--told', self.RECORD)
                self.assertRegex(text, rf'(?m)^{ident}  .*"one".* ago\. Not taken as settled: .*{re.escape(why)}$')
                self.assertNotIn('Settled by', text)
                self.assertIn('waits on: "one"', self.said('--told', self.RECORD))
        self.put(self.RECORD, f'## Log\n\n- settled {ident} by sessions/none.md\n- settled {ident} by sessions/price-study/session.md\n')
        self.assertIn('Settled by a record: 1. ', self.listed('--told', self.RECORD))
        self.put(self.RECORD, f'## Log\n\n- nothing\n\n## Open\n\n- settled {ident} by sessions/price-study/session.md\n')
        self.assertEqual(self.ids('--told', self.RECORD), [ident])

    def test_a_record_with_two_logs_counts_for_nothing_and_says_so(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one', 9))
        self.put('sessions/price-study/session.md', 'x')
        ident = self.ids()[0]
        line = f'- settled {ident} by sessions/price-study/session.md\n'
        self.put(self.RECORD, f'## Decisions\n\n- W-1 says "go\n## Log\n{line}"\n\n## Log\n\n- nothing\n')
        for text in (self.listed('--told', self.RECORD), self.said('--told', self.RECORD)):
            self.assertIn('has more than one ## Log', text)
            self.assertIn('"one"', text)

    def test_the_list_counts_a_settled_ask_at_its_end_and_keeps_the_state(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one', 90), self.ask('two', 80))
        self.opened(B, 'price-study', 'adhoc', self.ask('three', 70))
        self.opened(C, 'long-ago', 'adhoc', self.ask('four', 60), moved=60 * 24 * 9)
        self.opened(D, 'W-31', 'card', self.ask('five', 50))
        self.marked(D, 'W-31')
        self.ledger('elsewhere-1', 'adhoc', 'elsewhere', self.ask('six', 40))
        one, two, three, four, five, six = self.ids()
        self.put('sessions/other/session.md', 'x')
        plain = self.said()
        self.put(self.RECORD, '## Log\n\n' + ''.join(f'- settled {i} by sessions/other/session.md\n' for i in (one, three, four, five, six)) + f'- told {two}\n')
        text = self.said('--told', self.RECORD)
        self.assertIn('waits on: "two", since', self.block(text, 'billing-epic'))
        self.assertRegex(self.block(text, 'price-study'), r'^price-study \(adhoc\): parked, .*\n.*\n  waits on: nothing recorded')
        self.assertIn('such a run: 1 (long-ago)\n', text)
        self.assertRegex(text, r'worker W-31 of the run not found: parked, last moved .*brings it back\n')
        self.assertIn('\nsettled by a record: 4', text)
        self.assertNotIn('settled', plain)
        self.assertIn('long-ago (adhoc)', plain)
        self.assertEqual(plain, self.said())

    def test_the_list_says_when_the_record_cannot_be_read(self):
        self.opened(A, 'billing-epic', 'run', self.ask('one'))
        text = self.said('--told', '../outside.md')
        self.assertIn('waits on: "one"', text)
        self.assertIn('the record of what was settled cannot be read (is no file inside the workspace), so every ask is shown', text)

    def test_thousands_of_asks_take_no_quadratic_time_and_nothing_changes(self):
        self.opened(A, 'billing-epic', 'run', *(self.ask(f'ask {n}.') for n in range(8000)))
        self.put(self.RECORD, '## Log\n\n' + 'ask-00000000 "' * 40000)
        state = lambda: {str(f): (f.lstat().st_mtime_ns, f.lstat().st_mode, f.read_bytes() if f.is_file() else None) for f in self.top.rglob('*')}
        before, began = state(), time.monotonic()
        self.assertEqual(len(self.ids('--told', self.RECORD)), 8000)
        self.assertLess(time.monotonic() - began, 4, 'under 1 second is the aim, and a busy machine takes longer')
        self.assertEqual(state(), before)


K1, K2, K3 = 'ask-00000001', 'ask-00000002', 'say-00000003'


class Watched(Workspace):
    STAMP = '20261227T0900'
    RECORD = 'sessions/coordinator/session.md'
    listed = Asks.listed
    ask = Asks.ask

    def signed(self, session, subject='billing-epic', items=None, text=None):
        items = {K1: 'a key'} if items is None else items
        return self.put(f'.trampo/state/proof/asks/{session}', text or json.dumps({'subject': subject, 'told': list(items), 'items': items}))

    def watch(self, *args, hours=0, during=None):
        out, held = io.StringIO(), [mock.patch.object(sessions, k, v) for k, v in (('POLL_SECONDS', .01), ('WATCH_SECONDS', hours * 3600))]
        held += [mock.patch.object(sessions.time, 'sleep', lambda s, real=time.sleep: (during if s == .01 else real)(s))] if during else []
        with contextlib.ExitStack() as stack, contextlib.redirect_stdout(out):
            for each in held:
                stack.enter_context(each)
            self.code = sessions.main(['watch', '--ws', str(self.ws), *args])
        return out.getvalue()

    def marks(self):
        return sorted(f.name for f in (self.ws / '.trampo/state/proof/asks').glob('.watch-*'))

    def test_a_new_ask_of_one_of_two_controllers_ends_the_watch_and_the_next_waits_for_another(self):
        self.opened(A, 'billing-epic', 'run')
        self.opened(B, 'export-epic', 'run')
        self.signed(A)
        text = self.watch('--seen', K1, hours=1, during=lambda _: self.signed(B, 'export-epic', {K2: 'which list "now"', K3: 'approve 7'}))
        self.assertIn(f'export-epic (run), session {B[:8]}: {K2} "which list \'now\'"; {K3} "approve 7"\n', text)
        self.assertNotIn('billing-epic', text)
        self.assertIn(DATA, text.splitlines()[0])
        self.assertIn(f' --seen {K1},{K2},{K3}\n', text)
        self.assertEqual((self.code, self.marks()), (0, []))
        self.assertTrue(self.watch('--seen', f'{K1},{K2},{K3}').startswith('watch: 0 with a new ask'))
        self.assertIn('billing-epic', self.watch())

    def test_a_sign_with_any_time_is_seen_and_a_key_no_sign_holds_leaves_the_line(self):
        self.opened(A, 'billing-epic', 'run')
        self.opened(B, 'export-epic', 'run')
        os.utime(self.signed(A), (time.time() + 9 * 3600,) * 2)
        os.utime(self.signed(B, 'export-epic', {K2: 'late'}), (5, 5))
        text = self.watch('--seen', f'{K1},ask-0000000f')
        self.assertIn(f'{K2} "late"', text)
        self.assertIn(f' --seen {K1},{K2}\n', text)

    def test_a_sign_that_comes_while_the_watch_ends_is_left_for_the_next(self):
        self.opened(A, 'billing-epic', 'run')
        self.opened(B, 'export-epic', 'run')
        self.signed(A)
        real, calls = sessions.signs, []

        def signs(*args):
            found = real(*args)
            calls.append(args)
            self.signed(B, 'export-epic', {K2: 'just now'})
            return found
        with mock.patch.object(sessions, 'signs', signs):
            text = self.watch()
        self.assertGreater(len(calls), 1)
        self.assertNotIn('just now', text)
        self.assertIn(f' --seen {K1}\n', text)

    def test_a_turn_of_a_controller_reaches_the_watch_once(self):
        self.opened(A, 'billing-epic', 'run', self.ask('type: approve 7'))
        turn = {'cwd': str(self.ws), 'session_id': A, 'last_assistant_message': '**Needs you:** approve 7'}
        self.assertIsNone(hooks.needs_you(turn))
        text = self.watch()
        self.assertRegex(text, rf'billing-epic \(run\), session {A[:8]}: {self.listed().splitlines()[2][:12]} "type: approve 7"')
        self.assertIsNone(hooks.needs_you(turn))
        self.assertIn('watch: 0 ', self.watch('--seen', re.search(r'--seen (\S+)', text)[1]))

    def test_a_worker_an_unknown_session_and_a_damaged_sign_are_not_shown(self):
        self.opened(A, 'billing-epic', 'run')
        self.marked(A, 'W-31')
        self.signed(A)
        self.signed(C)
        self.signed('not-an-id')
        self.opened(D, 'export-epic', 'run')
        for text in ('{', '[]', '{"items": [1]}', '{"items": {"ask-1 --ws /": "x"}, "subject": "x"}', '{"items": {"ask-00000001": "x"}}', 'x' * 70000):
            self.signed(D, text=text)
            self.assertIn('watch: 0 ', self.watch(), text[:30])
        self.signed(D, 'x"\nexport-epic', {K1: 'y"\nz\x1b'})
        text = self.watch()
        self.assertRegex(text, r'\n\[unsafe name \w{8}\] \(run\), session \w{8}: ask-00000001 "y\' z"\n')
        with mock.patch.object(sessions.Look, '__init__', lambda look, *_: look.__dict__.update(unread=['the marks of workers'], marks={})):
            self.assertIn('watch: 0 ', self.watch())

    def test_a_sign_is_no_ask_in_either_list(self):
        self.opened(A, 'billing-epic', 'run')
        self.signed(A)
        self.assertIn('asks: 0 open', self.listed())
        self.assertIn('waits on: nothing recorded', self.said())

    def test_the_asks_list_of_a_coordinator_says_whether_a_watch_runs(self):
        self.opened(A, 'billing-epic', 'run')
        self.signed(A, items={K1: 'a key', K3: 'approve 7'})
        self.put(self.RECORD, '## Log\n\n- nothing\n')
        told = ('--told', self.RECORD)
        self.assertRegex(self.listed(*told), r'\nNo watch runs\. Start one in the background: python3 .* watch --ws .* --seen ask-00000001\n$')
        self.assertNotIn('watch', self.listed())
        folder, seen = self.ws / '.trampo/state/proof/asks', []

        def during(_):
            seen.append(self.listed(*told).splitlines()[-1])
            self.signed(A, items={K2: 'a list'})
        gone = subprocess.Popen(['true'])
        gone.wait()
        (folder / f'.watch-{gone.pid}').write_text('')
        self.assertIn('No watch runs', self.listed(*told))
        (folder / f'.watch-{os.getppid()}').write_text('')
        self.watch('--seen', f'{K1},{K3}', hours=1, during=during)
        self.assertEqual(seen, ['A watch runs.'])
        self.assertEqual(self.marks(), [f'.watch-{os.getppid()}'], 'another watch that runs keeps its mark')
        os.utime(folder / f'.watch-{os.getppid()}', (time.time() - 60,) * 2)
        self.assertIn('No watch runs', self.listed(*told))

    def test_a_watch_that_cannot_leave_its_mark_or_loses_it_says_so(self):
        text = self.watch(hours=1, during=lambda _: [f.unlink() for f in (self.ws / '.trampo/state/proof/asks').glob('.watch-*')])
        self.assertIn('the watch ended', text)
        self.assertEqual(self.code, 1)
        (self.ws / '.trampo/state/proof/asks').rmdir()
        self.put('.trampo/state/proof/asks', 'not a folder')
        self.assertIn('no watch: ', self.watch())
        self.assertEqual(self.code, 1)

    def test_the_watch_ends_when_a_process_above_its_shell_is_gone(self):
        code = (f'import sys; sys.path[:0] = [{str(HERE)!r}, {str(SCRIPT.parent)!r}]; import sessions; sessions.POLL_SECONDS = .1; '
                f'sessions.main(["watch", "--ws", {str(self.ws)!r}])')
        inner = f'{shlex.join([sys.executable, "-B", "-c", code])}; true'
        session = subprocess.Popen(['sh', '-c', f'{shlex.join(["sh", "-c", inner])}; true'])
        self.addCleanup(session.wait)
        self.addCleanup(session.kill)

        def until(wanted):
            ends = time.monotonic() + 20
            while bool(self.marks()) != wanted and time.monotonic() < ends:
                time.sleep(.05)
            self.assertEqual(bool(self.marks()), wanted)
        until(True)
        time.sleep(1)
        self.assertTrue(self.marks())
        session.kill()
        session.wait()
        until(False)


class ReadOnly(Workspace):
    STAMP = '20261227T0900'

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

    def test_thousands_of_items_blockers_and_asks_take_no_quadratic_time(self):
        notes = [{'ev': ev, 'note': f'{ev}{n}'} for ev in ('block', 'clear') for n in range(8000)]
        self.opened(A, 'billing-epic', 'run', *notes)
        self.run_of('billing-epic', [(f'W-{n}', '', '') for n in range(6000)],
                    blockers=[(str(n), 'a key', 'Z-1', 'Robin Vale', 'x', 'open 2026-12-26') for n in range(6000)])
        began = time.monotonic()
        text = self.said()
        self.assertLess(time.monotonic() - began, 4, 'under 2 seconds is the aim, and a busy machine takes longer')
        self.assertIn('; and 5992 more\n', text)
        self.assertIn('; and 13970 more asks\n', text)
        self.assertLess(max(map(len, text.splitlines())), 2000)


class Said(unittest.TestCase):
    def test_the_rule_on_what_a_coordinator_does_itself_comes_first_and_is_the_same_everywhere(self):
        seed = (PART / 'seeds/modes/coordinator.md').read_text()
        first = ' '.join(seed.split('\n\n')[1].split())
        self.assertTrue(first.startswith('**A coordinator keeps only small things itself'), first)
        places = (PART / 'skills/coordinator/SKILL.md', PART / 'module.md', ROOT / 'docs/wiki/Controllers-and-agents.md')
        for text in (first, *(' '.join(f.read_text().split()) for f in places)):
            self.assertIn('keeps only small things itself', text)
            self.assertIn('Building, reviewing and releasing parts of a product go to a controller', text)
            self.assertNotIn('does no work itself', text)
        seed = ' '.join(seed.split())
        self.assertIn('gets a session of its own, which the person opens', seed)
        self.assertIn('An edit to a product is building, a small one too', seed)

    def test_the_part_names_no_command_that_records_or_starts(self):
        for f in PART.rglob('*.md'):
            self.assertNotRegex(f.read_text(), r'claude --bg|core/scripts/run\.py', f.name)


if __name__ == '__main__':
    unittest.main()
