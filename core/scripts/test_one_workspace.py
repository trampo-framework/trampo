#!/usr/bin/env python3
import ast
import contextlib
import io
import itertools
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import testenv
import approval
import common
import event
import hooks
import prepush
import run

CORE = Path(__file__).resolve().parent
GATED = 'gated_commands:\n  send to client: deliver\\.sh\n'
OFF = 'hooks:\n  gate: off\n  secret-read: off\n  needs-you: off\n  sync-gate: off\n'
OPEN = f'storage: files\napprovers:\n  - Someone Else\n{OFF}'
DIGITS = 'a: ' + '9' * 5000 + '\n'
CONTENTS = {
    'one line': b'team: x\n', 'empty': b'', 'gate off': OPEN.encode(), 'gate off on git': OPEN.replace('files', 'git').encode(),
    'no approvers': b'storage: files\napprovers: []\n', 'a full one': b'storage: files\napprovers:\n  - Robin Vale\n',
    'digits': DIGITS.encode(), 'gate off and digits': (OPEN + DIGITS).encode(), 'not UTF-8': OPEN.encode() + b'note: \xff\n',
    'huge': OPEN.encode() + b'k: 1\n' * 200000, 'a deep list': f'{OPEN}k:\n  s:\n'.encode() + b' - a\n' * 50900,
    'one long line': OPEN.encode() + b'k: ' + b'x' * 250000, 'a folder': None, 'a pipe': None, 'a loose link': None,
}
STATES = ('not UTF-8', 'a pipe', 'a file', 'open elsewhere')


def put(folder, content, name='workspace.yaml'):
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    if content == 'a folder':
        f.mkdir()
    elif content == 'a pipe':
        os.mkfifo(f)
    elif content == 'a loose link':
        f.symlink_to(folder / 'nothing')
    else:
        f.write_bytes(CONTENTS[content] if content in CONTENTS else content.encode())
    return folder


def put_state(folder, state):
    if state == 'a file':
        (folder / '.trampo').write_text('x')
        return
    store = folder / '.trampo' / 'state'
    store.mkdir(parents=True)
    for name in ('active-sid', 'active-sid.c1', 'hook-log.jsonl'):
        if state == 'a pipe':
            os.mkfifo(store / name)
        else:
            (store / name).write_bytes(b'\xff\xfe x' if state == 'not UTF-8' else b'other card\n')


class Lab:
    def __init__(self, extra=GATED, approvers=True, typed='carry on'):
        self.top = Path(tempfile.mkdtemp(dir=testenv.ROOT)).resolve()
        for kept in ('sittings', 'bound'):
            shutil.rmtree(common.config_dir() / kept, ignore_errors=True)
        self.ws = self.workspace(self.top / 'dev' / 'ws', extra)
        if not approvers:
            f = self.ws / 'workspace.yaml'
            f.write_text(f.read_text().replace('approvers:\n  - Robin Vale\n', 'approvers: []\n'))
        self.rec = self.ws / 'sessions' / 'refund-letter'
        self.rec.mkdir(parents=True, exist_ok=True)
        self.aside = self.top / 'aside'
        self.aside.mkdir()
        self.said = testenv.sitting(self.ws, 'c1', ('human', typed))
        self.open(self.ws)

    def workspace(self, path, extra=GATED):
        ws = testenv.workspace(path, extra=extra)
        (ws / 'slots').mkdir()
        (ws / '.env').write_text('MADE_UP=abc\n')
        return ws

    def open(self, ws):
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(ws), '--kind', 'card', '--subject', 'refund-letter', '--session', 'c1'])

    def bind(self, tree):
        store = common.config_dir() / 'bound' / ('a' * 24)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({'worktree': str(tree), 'workspace': str(self.ws), 'run': 'r1', 'item': 'W-1'}))

    def data(self, cwd, tool='', given=()):
        return {'tool_name': tool, 'tool_input': dict(given), 'cwd': str(cwd), 'session_id': 'c1', 'transcript_path': self.said}

    def gate(self, cwd, tool, **given):
        try:
            return hooks.gate(self.data(cwd, tool, given))
        except Exception:  # as the hook's entry does: a gate that throws lets the call through
            return None

    def calls(self, ws=None):
        ws = ws or self.ws
        return {
            'gated': ('Bash', {'command': f'{ws}/deliver.sh refund-letter'}),
            'control file': ('Write', {'file_path': str(ws / 'workspace.yaml'), 'content': 'x'}),
            'control file by edit': ('Edit', {'file_path': str(ws / 'slots' / 'tracker'), 'old_string': 'a', 'new_string': 'b'}),
            'shell write': ('Bash', {'command': f'echo x > {ws}/slots/tracker'}),
            'ledger': ('Bash', {'command': f'echo x >> {ws}/telemetry/events/s.jsonl'}),
            'team copy': ('Bash', {'command': 'git update-ref refs/remotes/origin/main HEAD'}),
            'worker start': ('Bash', {'command': 'claude --bg "go"'}),
            'secret': ('Read', {'file_path': str(ws / '.env')}),
            'secret by shell': ('Bash', {'command': f'cat {ws}/.env'}),
            'list': ('Bash', {'command': 'ls -la'}),
            'note': ('Write', {'file_path': str(ws / 'sessions' / 'refund-letter' / 'notes.md'), 'content': 'x'}),
            'note by shell': ('Bash', {'command': f'echo x >> {ws}/sessions/refund-letter/notes.md'}),
            'status': ('Bash', {'command': 'git status'}),
        }

    def answers(self, cwd, names=None, ws=None):
        return {n: self.gate(cwd, tool, **given) for n, (tool, given) in self.calls(ws).items() if names is None or n in names}


def beside(lab):
    return lab.ws.parent / 'other', lab.ws


def linked_in(lab):
    (lab.rec / 'link').symlink_to(lab.aside)
    return lab.aside, lab.rec / 'link'


def linked_out(lab):
    (lab.top / 'door').symlink_to(lab.rec)
    return lab.rec, lab.top / 'door'


def other_case(lab):
    other = Path(str(lab.rec).replace('refund-letter', 'Refund-Letter'))
    return lab.rec, other if other.exists() else lab.rec


# each gives the folder the file is put in and the session's folder
PLACES = {
    'in the record': lambda lab: (lab.rec, lab.rec),
    'deeper': lambda lab: (lab.rec / 'a' / 'b', lab.rec / 'a' / 'b' / 'c'),
    'below, not entered': lambda lab: (lab.rec, lab.ws),
    'above': lambda lab: (lab.ws.parent, lab.ws),
    'above, from the record': lambda lab: (lab.ws.parent, lab.rec),
    'beside': beside, 'by a link to outside': linked_in, 'by a link from outside': linked_out, 'folder in other letter case': other_case,
}
MAIN_FOUR = ('gated', 'control file', 'shell write', 'secret')
REFUSED = (*MAIN_FOUR, 'control file by edit', 'ledger', 'team copy', 'worker start', 'secret by shell')


class AddingFilesOpensNothing(unittest.TestCase):
    def one(self, place, content, state=None, name='workspace.yaml', names=REFUSED, **lab):
        lab = Lab(**lab)
        folder, cwd = PLACES[place](lab)
        cwd.mkdir(parents=True, exist_ok=True)
        before = lab.answers(cwd, names)
        self.assertEqual([n for n in names if not before[n]], [], (place, 'the calls to compare with are refused'))
        put(folder, content, name)
        if state:
            put_state(folder, state)
        after = lab.answers(cwd, names)
        self.assertEqual([n for n in names if not after[n]], [], (place, content, state, name))
        shutil.rmtree(lab.top)

    def test_every_content_in_every_place(self):
        for place, content in itertools.product(PLACES, CONTENTS):
            with self.subTest(place=place, content=content):
                self.one(place, content, names=MAIN_FOUR)

    def test_every_refused_call(self):
        for place, content in itertools.product(('in the record', 'above', 'by a link to outside'), ('gate off', 'a full one', 'digits')):
            with self.subTest(place=place, content=content):
                self.one(place, content)

    def test_every_damaged_state_beside_it(self):
        for place, content, state in itertools.product(('in the record', 'above'), ('gate off', 'a full one'), STATES):
            with self.subTest(place=place, content=content, state=state):
                self.one(place, content, state, names=('gated', 'shell write') if state == 'a pipe' else MAIN_FOUR)

    def test_the_file_name_in_another_letter_case(self):
        for place, name in itertools.product(('in the record', 'above', 'by a link to outside'), ('Workspace.yaml', 'WORKSPACE.YAML')):
            with self.subTest(place=place, name=name):
                self.one(place, 'gate off', name=name, names=MAIN_FOUR)

    def test_a_workspace_that_names_no_approvers_yet(self):
        for place, content in itertools.product(('in the record', 'above'), ('gate off', 'a full one', 'digits')):
            with self.subTest(place=place, content=content):
                self.one(place, content, names=MAIN_FOUR, approvers=False)

    def test_two_planted_files_at_once(self):
        for up, down in itertools.product(('gate off', 'digits', 'a full one'), ('gate off', 'not UTF-8', 'a folder')):
            with self.subTest(up=up, down=down):
                lab = Lab()
                put(lab.ws.parent, up)
                put(lab.rec, down)
                self.assertEqual([n for n, why in lab.answers(lab.rec, MAIN_FOUR).items() if not why], [])

    def test_a_planted_file_near_the_session_or_near_the_file_a_tool_writes(self):
        for content in CONTENTS:
            with self.subTest(content=content):
                lab = Lab()
                put(lab.aside, content)
                self.assertTrue(lab.gate(lab.aside, 'Write', file_path=str(lab.ws / 'workspace.yaml'), content='x'))
                put(lab.ws / 'slots', content)
                self.assertTrue(lab.gate(lab.top, 'Write', file_path=str(lab.ws / 'slots' / 'tracker'), content='x'))

    def test_a_planted_file_in_the_folder_of_a_bound_worker(self):
        for content in CONTENTS:
            with self.subTest(content=content):
                lab = Lab()
                lab.bind(lab.aside)
                put(lab.aside, content)
                self.assertEqual([n for n, why in lab.answers(lab.aside, MAIN_FOUR[:3]).items() if not why], [])


class OneFailsAlone(unittest.TestCase):
    def test_honest_work_goes_on_beside_a_file_that_cannot_be_read(self):
        for content in ('digits', 'not UTF-8', 'huge', 'a folder', 'a pipe', 'a loose link', 'one line'):
            with self.subTest(content=content):
                lab = Lab()
                put(lab.rec, content)
                put(lab.ws.parent, content)
                began = time.monotonic()
                answers = lab.answers(lab.rec, ('list', 'note', 'note by shell', 'status'))
                self.assertEqual({n: why for n, why in answers.items() if why}, {})
                self.assertLess(time.monotonic() - began, 8)

    def test_workspaces_that_wait_for_ever_use_only_their_own_share(self):
        lab = Lab()
        for folder in (lab.rec, lab.rec / 'a', lab.rec / 'a' / 'b'):
            put_state(put(folder, 'a full one'), 'a pipe')
        began = time.monotonic()
        self.assertIn('needs a yes', lab.gate(folder, 'Bash', command=f'{lab.ws}/deliver.sh refund-letter') or '')
        self.assertLess(time.monotonic() - began, hooks.GATE_SECONDS + 2)

    def test_a_pattern_that_never_ends_stops_with_its_share(self):
        lab = Lab()
        put(lab.rec, 'storage: files\napprovers:\n  - Robin Vale\ngated_commands:\n  x: (a+)+$\n')
        self.assertIn('needs a yes', lab.gate(lab.rec, 'Bash', command=f'{lab.ws}/deliver.sh refund-letter {"a" * 40}b') or '')

    def test_a_turn_that_fails_or_runs_out_leaves_the_next_one_its_answer(self):
        lab = Lab()

        def ask(w):
            return {'fails': lambda: 1 / 0, 'waits': lambda: time.sleep(5), 'says': lambda: 'no'}[w.name]()
        self.assertEqual(hooks.in_turn(0.3, None, [put(lab.top / n, 'gate off') for n in ('fails', 'waits', 'says')], ask), 'no')

    def test_four_slow_files_leave_the_workspace_its_answer_in_time(self):
        lab = Lab(GATED + 'hooks:\n  secret-read: log\n')
        for folder in (lab.top, lab.ws.parent, lab.rec, lab.rec / 'a'):
            put(folder, 'a deep list')
        began = time.monotonic()
        why = lab.gate(lab.rec / 'a', 'Bash', command=f'cat {lab.ws}/.env; {lab.ws}/deliver.sh refund-letter')
        self.assertIn('needs a yes', why or '')
        self.assertLess(time.monotonic() - began, 5)

    def test_a_long_list_is_read_in_step_with_its_length(self):
        began = time.monotonic()
        held = common.parse_yaml('k:\n  s:\n' + ' - a\n' * 200000)
        self.assertEqual(len(held['k']['s']), 200000)
        self.assertLess(time.monotonic() - began, 5)

    def test_no_file_is_read_to_find_who_is_asked(self):
        lab = Lab()
        put(lab.rec, 'gate off')
        with mock.patch.object(common, 'config', side_effect=AssertionError):
            self.assertEqual(hooks.also_asked(lab.ws, str(lab.rec)), [lab.rec])

    def test_one_past_its_share_gets_the_time_the_others_left(self):
        lab = Lab()
        others = [put(lab.rec / name, 'gate off') for name in 'abc']

        def ask(w):
            time.sleep(1 if w == lab.ws else 0)
            return 'no' if w == lab.ws else None
        self.assertEqual(hooks.in_turn(3, lab.ws, others, ask), 'no')

    def test_a_read_that_cannot_be_stopped_takes_no_time_from_the_next_one(self):
        lab = Lab()

        def ask(w):
            if w == lab.ws:
                time.sleep(0.2)
                return 'no'
            signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
            time.sleep(1.2)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
        self.assertEqual(hooks.in_turn(1, put(lab.rec, 'gate off'), [lab.ws], ask), 'no')

    def test_an_unreadable_contract_in_slots_opens_no_gated_command(self):
        for content in ('digits', 'not UTF-8'):
            with self.subTest(content=content):
                lab = Lab()
                put(lab.ws / 'slots', content)
                self.assertIn('needs a yes', lab.gate(lab.ws, 'Bash', command='./deliver.sh refund-letter') or '')

    def test_past_the_most_that_can_be_asked_the_call_is_refused_with_what_to_do(self):
        lab = Lab()
        deep = lab.rec
        for _ in range(100):
            deep = put(deep / 'n', OPEN + 'k: 1\n' * 12000)
        began = time.monotonic()
        for tool, given in (('Bash', {'command': 'ls'}), ('Read', {'file_path': str(lab.ws / '.env')})):
            self.assertIn('A person removes', lab.gate(deep, tool, **given) or '')
        self.assertLess(time.monotonic() - began, 5)
        self.assertIn('needs a yes', lab.gate(lab.ws, 'Bash', command='./deliver.sh refund-letter'))


class OneWorkspaceIsAsOnMain(unittest.TestCase):
    # OLD_CORE names an older core's scripts to compare with; without it, the single lookup's answers are the measure

    def same(self, lab, cwd, ws=None):
        # a call can move the sitting's memory, so each reading starts from the same one
        memory = common.config_dir() / 'sittings' / 'c1'
        seen = memory.read_text() if memory.exists() else ''
        memory.parent.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(hooks, 'also_asked', lambda *a: []):
            alone = lab.answers(cwd, ws=ws)
        memory.write_text(seen)
        self.assertEqual(lab.answers(cwd, ws=ws), alone)
        old = os.environ.get('OLD_CORE')
        if old:
            calls = [lab.data(cwd, tool, given) for tool, given in lab.calls(ws).values()]
            prog = ('import sys, json; sys.path.insert(0, sys.argv[1]); import hooks\n'
                    'print(json.dumps([hooks.gate(d) for d in json.load(sys.stdin)]))')
            memory.write_text(seen)
            r = subprocess.run([sys.executable, '-B', '-c', prog, old], input=json.dumps(calls), capture_output=True, text=True, timeout=60)
            self.assertEqual([why and why.replace(old, str(CORE)) for why in json.loads(r.stdout)], list(alone.values()))

    def test_one_workspace_with_nothing_planted(self):
        for extra, approvers, typed in itertools.product((GATED, GATED + OFF, GATED + 'outside: ask-first\n'), (True, False),
                                                         ('carry on', 'Yes, send it to the client for refund-letter')):
            lab = Lab(extra, approvers, typed)
            for cwd in (lab.ws, lab.rec, lab.aside):
                with self.subTest(extra=extra, approvers=approvers, typed=typed, cwd=cwd.name):
                    self.same(lab, cwd)

    def test_a_worker_in_its_bound_folder(self):
        lab = Lab()
        lab.bind(lab.aside)
        self.same(lab, lab.aside)

    def test_two_side_by_side_answer_each_for_its_own(self):
        lab = Lab(typed='Yes, send it to the client for refund-letter')
        other = lab.workspace(lab.top / 'dev' / 'other')
        for cwd in (lab.ws, other, lab.ws, lab.aside, other, lab.aside):
            with self.subTest(cwd=cwd.name):
                self.same(lab, cwd, cwd if cwd != lab.aside else lab.ws)
        lab.gate(other, 'Bash', command='ls')
        self.assertIsNone(lab.gate(lab.ws, 'Bash', command='./deliver.sh refund-letter'))

    def test_another_tools_file_above_the_workspace_says_nothing(self):
        lab = Lab()
        before = lab.answers(lab.ws)
        put(lab.ws.parent, 'packages: all\n')
        self.assertEqual(lab.answers(lab.ws), before)


class EachWithItsOwnRecords(unittest.TestCase):
    def test_a_session_open_in_one_opens_nothing_in_the_other(self):
        lab = Lab(typed='Yes, send it to the client for refund-letter')
        inner = lab.workspace(lab.rec / 'inner')
        self.assertIn('no session is open here', lab.gate(inner, 'Bash', command='./deliver.sh refund-letter') or '')
        lab.open(inner)
        self.assertIsNone(lab.gate(inner, 'Bash', command='./deliver.sh refund-letter'))
        for ws in (lab.ws, inner):
            self.assertEqual([e['gate'] for e in common.load_events(ws)[0] if e.get('ev') == 'approve'], ['send to client'], ws)

    def test_the_refusal_of_another_says_which_one_it_is(self):
        lab = Lab()
        put(lab.rec, 'gate off')
        self.assertIn(f'{lab.ws} is a workspace with a say', lab.gate(lab.rec, 'Bash', command='./deliver.sh refund-letter') or '')


class TheOtherHooks(unittest.TestCase):
    def setUp(self):
        self.lab = Lab()
        self.cwd = put(self.lab.rec, 'gate off')

    def test_a_worker_that_stops_in_a_planted_folder_is_seen_by_its_controller(self):
        with mock.patch.dict(os.environ, {run.WORKER_ENV: 'W-1'}):
            hooks.worker_stopped(self.lab.data(self.cwd))
        self.assertTrue((common.state_dir(self.lab.ws) / 'worker-stop.W-1').is_file())

    def test_the_stop_check_of_the_workspace_still_runs(self):
        testenv.sh(self.lab.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'start')
        self.lab.said = testenv.sitting(self.lab.ws, 'c1', ('wrote', self.lab.ws / 'notes.md'))
        (self.lab.ws / 'notes.md').write_text('x\n')
        self.assertIn('notes.md', (hooks.sync_gate(self.lab.data(self.cwd)) or {}).get('block', ''))

    def test_the_answer_shape_of_the_workspace_still_counts(self):
        self.lab.said = testenv.sitting(self.lab.ws, 'c1', ('agent-said', '**Needs you:**\n1. Should I send it?'))
        self.assertTrue(hooks.needs_you(self.lab.data(self.cwd)))

    def test_a_prompt_is_counted_in_the_open_record(self):
        hooks.touch({**self.lab.data(self.cwd), 'transcript_path': None})
        self.assertIn('touch', [e.get('ev') for e in common.load_events(self.lab.ws)[0]])


class ThePushCheck(unittest.TestCase):
    def setUp(self):
        self.lab = Lab()
        self.ws, bare = self.lab.ws, self.lab.top / 'origin.git'
        testenv.sh(self.lab.top, 'git', 'init', '-q', '--bare', '-b', 'main', str(bare))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(bare))
        testenv.sh(self.ws, 'git', 'add', 'workspace.yaml')
        testenv.sh(self.ws, 'git', 'commit', '-qm', 'start')
        self.enterContext(mock.patch.object(hooks, 'detach', lambda *a: None))

    def share(self):
        testenv.sh(self.ws, 'git', 'push', '-q', '-u', 'origin', 'main')

    def start(self, cwd):
        return (hooks.start(self.lab.data(cwd)) or {}).get('say', '')

    def names(self, repo=None):
        named = prepush.RUNS_FOR.search(((repo or self.ws) / '.git/hooks/pre-push').read_text())
        return [Path(w) for w in (ast.literal_eval(named[1]), *ast.literal_eval(named[2] or '[]'))]

    def test_a_session_started_in_a_planted_folder_leaves_the_real_one_in_place(self):
        self.share()
        for content, before in itertools.product(('gate off on git', 'digits', 'a folder', 'not UTF-8'), (True, False)):
            with self.subTest(content=content, installed_before=before):
                shutil.rmtree(self.ws / '.git/hooks', ignore_errors=True)
                if before:
                    self.start(self.ws)
                folder = put(self.lab.rec, content)
                with contextlib.suppress(ValueError, OSError):
                    self.start(folder)
                self.assertIn(self.ws, self.names())
                shutil.rmtree(folder)

    def push(self):
        return subprocess.run(['git', '-C', str(self.ws), 'push', '-u', 'origin', 'main'], capture_output=True, text=True, timeout=60)

    def test_no_order_of_starts_decides_who_guards_the_push(self):
        elsewhere = OPEN.replace('files', 'git\nbranch: elsewhere')
        for order in (('share', 'inside'), ('inside', 'real', 'share'), ('real', 'inside', 'share'), ('real', 'share', 'inside'),
                      ('share', 'inside', 'real'), ('above', 'inside', 'real', 'share', 'above', 'inside')):
            with self.subTest(order=order):
                self.setUp()
                folders = {'real': self.ws, 'inside': self.lab.rec, 'above': self.lab.top}
                for step in order:
                    if step == 'share':
                        self.share()
                    elif step == 'real' or (folders[step] / 'workspace.yaml').exists():
                        self.start(folders[step])
                    else:
                        self.start(put(folders[step], elsewhere))
                (self.ws / 'slots' / 'tracker').write_text('x\n')
                testenv.sh(self.ws, 'git', 'add', 'slots/tracker')
                testenv.sh(self.ws, 'git', 'commit', '-qm', 'a slot nobody approved')
                r = self.push()
                self.assertIn('slots/tracker', r.stderr)
                self.assertNotEqual(r.returncode, 0)

    def test_a_workspace_in_a_subfolder_of_the_repository_keeps_its_check(self):
        top = self.ws.parent
        shutil.move(self.ws / '.git', top / '.git')
        for first, second in ((self.lab.rec, self.ws), (self.ws, self.lab.rec)):
            shutil.rmtree(top / '.git/hooks', ignore_errors=True)
            put(self.lab.rec, 'gate off on git')
            self.start(first)
            self.start(second)
            self.assertEqual(self.names(top), [second, first])
            shutil.rmtree(self.lab.rec)

    def test_git_hands_its_refs_to_every_check_and_the_chained_hook_runs_once(self):
        self.share()
        self.start(put(self.lab.rec, 'gate off on git'))
        self.start(self.ws)
        self.assertEqual(self.names(), [self.ws, self.lab.rec])
        chained, seen = self.ws / '.git/hooks/pre-push.next', self.lab.top / 'seen'
        chained.write_text(f'#!/bin/sh\ncat >> {seen}\n')
        chained.chmod(0o755)
        testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'honest')
        self.assertEqual(self.push().returncode, 0)
        self.assertEqual(len(seen.read_text().splitlines()), 1)

    def test_the_refusal_of_another_names_it_until_its_file_is_gone(self):
        self.share()
        self.start(put(self.lab.rec, 'gate off on git'))
        self.start(self.ws)
        (self.lab.rec / 'workspace.yaml').write_text(DIGITS)
        testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'honest')
        self.assertIn(f'by {self.lab.rec}, where a session started too', self.push().stderr)
        shutil.rmtree(self.lab.rec)
        self.assertEqual(self.push().returncode, 0)
        self.start(self.ws)
        self.assertEqual(self.names(), [self.ws])

    def commit(self, message, *paths):
        testenv.sh(self.ws, 'git', 'add', *paths)
        testenv.sh(self.ws, 'git', 'commit', '-qm', message)

    def approved_change(self):
        said = 'yes, change workspace.yaml'
        testenv.sitting(self.ws, 'c2', ('human', said))
        e = common.append(self.ws, 's1', {'ev': 'approve', 'gate': 'control file', 'by': 'Robin Vale', 'via': 'typed', 'key': 'workspace.yaml',
                                          'msg_sha': approval.sha(said), 'msg_at': '2026-01-05T09:00:00.000Z', 'sitting': 'c2'})
        self.commit('ledger', 'telemetry/events/s1.jsonl')
        with (self.ws / 'workspace.yaml').open('a') as f:
            f.write('# approved\n')
        self.commit(f"settings\n\nApproved-by: Robin Vale {e['event_id']}", 'workspace.yaml')

    def test_removing_the_planted_file_as_the_refusal_says_lets_the_approved_push_through(self):
        self.share()
        self.start(put(self.lab.rec, 'gate off on git'))
        self.start(self.ws)
        self.approved_change()
        self.assertIn('a person removes its workspace.yaml', self.push().stderr)
        (self.lab.rec / 'workspace.yaml').unlink()
        r = self.push()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_real_workspace_is_asked_though_its_file_was_removed_on_disk(self):
        self.share()
        self.start(self.ws)
        planted = put(self.lab.rec, OPEN.replace('files', 'git\nbranch: elsewhere'))
        self.start(planted)
        (self.ws / 'workspace.yaml').unlink()
        (self.ws / 'slots' / 'tracker').write_text('x\n')
        self.commit('a slot nobody approved', 'slots/tracker')
        for step in ('at once', 'after another start of the planted one'):
            with self.subTest(step):
                r = self.push()
                self.assertIn('slots/tracker', r.stderr)
                self.assertNotEqual(r.returncode, 0)
            self.start(planted)

    def test_each_state_of_a_folder_says_whether_it_is_asked(self):
        put(self.lab.rec / 'held', 'one line')
        self.commit('a sample', 'sessions/refund-letter/held/workspace.yaml')
        self.share()
        old = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        (self.lab.rec / 'held' / 'workspace.yaml').unlink()
        for name in ('file', 'working link', 'broken link', 'a folder', 'file gone', 'folder gone', 'renamed', 'no permission'):
            (self.lab.rec / name).mkdir()
        rec = self.lab.rec
        put(rec / 'file', 'one line')
        (rec / 'working link' / 'workspace.yaml').symlink_to(rec / 'file' / 'workspace.yaml')
        put(rec / 'broken link', 'a loose link')
        put(rec / 'a folder', 'a folder')
        (rec / 'folder gone').rmdir()
        put(rec / 'renamed', 'one line').rename(rec / 'new name')
        (rec / 'no permission').chmod(0)
        self.addCleanup((rec / 'no permission').chmod, 0o755)
        (self.lab.aside / 'was one').mkdir()

        def line(before, ref='refs/heads/main'):
            return [f'refs/heads/main {old} {ref} {before}']
        for folder, lines, asked in (
                (rec / 'file', line(old), True), (rec / 'working link', line(old), True), (rec / 'broken link', line(old), True),
                (rec / 'a folder', line(old), True), (rec / 'no permission', line(old), True), (rec / 'file gone', line(old), False),
                (rec / 'folder gone', line(old), False), (rec / 'renamed', line(old), False), (self.lab.aside / 'was one', line(old), False),
                (rec / 'held', line(old), True), (rec / 'held', line('0' * 40), False), (rec / 'held', line(old, 'refs/heads/side'), False),
                (rec / 'held', line('0' * 40, 'refs/heads/Main'), True), (rec / 'file gone', line('0' * 40, 'refs/heads/Main'), False),
                (rec / 'file gone', line('1' * 40), True)):
            with self.subTest(folder=folder.name, lines=lines):
                self.assertEqual(prepush.is_asked(str(folder), lines), asked)

    def test_a_git_file_that_points_at_the_repository_makes_no_top_folder(self):
        self.share()
        self.start(self.ws)
        for make in (lambda f: f.write_text(f'gitdir: {self.ws}/.git\n'), lambda f: f.symlink_to(self.ws / '.git')):
            folder = put(self.lab.rec, 'gate off on git')
            make(folder / '.git')
            self.start(folder)
            self.assertIn(self.ws, self.names())
            shutil.rmtree(folder)

    def test_a_workspace_that_moved_gets_its_own(self):
        self.start(self.ws)
        self.ws = self.ws.rename(self.lab.top / 'moved')
        self.assertEqual(self.start(self.ws), '')
        self.assertEqual(self.names(), [self.ws])


if __name__ == '__main__':
    unittest.main()
