#!/usr/bin/env python3
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import claims  # noqa: E402
import outward  # noqa: E402
import replay  # noqa: E402

TEAM = 'run:\n  test_env: staging\n  ports: 21000-21029\n'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws', extra=TEAM)
        self.addCleanup(lambda: outward.unlock(self.ws, lambda lock: True))
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'start')


class Browser(Base):
    def test_two_replays_cannot_share_a_browser_session_name(self):
        self.assertIsNone(claims.browser(self.ws, 'replay-W-1', 'W-1', 'agent a'))
        held = claims.browser(self.ws, 'replay-W-1', 'W-2', 'agent a')
        self.assertEqual((held or {}).get('item'), 'W-1')
        self.assertIsNone(claims.browser(self.ws, 'replay-W-2', 'W-2', 'agent a'))

    def test_a_browser_name_is_a_plain_name(self):
        for bad in ('../x', '--all', 'a b', ''):
            with self.assertRaises(ValueError):
                claims.browser(self.ws, bad, 'W-1', 'agent a')


def kinds(ws, item):
    return sorted(r['kind'] for _, r in claims.shared(ws) if r.get('item') == item)


class Start(Base):
    def go(self, item, **kw):
        kw.setdefault('envs', ['staging'])
        kw.setdefault('browser', f'replay-{item}')
        return replay.start(self.ws, item, 'agent a', **kw)

    def test_a_replay_that_writes_no_repository_takes_the_environment_claim_and_no_work_area(self):
        plan, notes = self.go('W-1')
        self.assertEqual(plan['envs'], ['staging'])
        self.assertEqual(kinds(self.ws, 'W-1'), ['browser', 'env', 'ports'])

    def test_a_replay_that_writes_a_repository_takes_its_work_area_too(self):
        self.assertTrue(self.go('W-1', repo='app', paths=['src'])[0])
        self.assertEqual(kinds(self.ws, 'W-1'), ['area', 'browser', 'env', 'ports'])

    def test_each_replay_gets_its_own_block_of_ports(self):
        first, second = self.go('W-1', envs=[])[0], self.go('W-2', envs=[])[0]
        self.assertEqual((first['ports'], second['ports']), ((21000, 21009), (21010, 21019)))

    def test_a_replay_waits_for_an_environment_another_replay_holds_and_holds_nothing_meanwhile(self):
        self.assertTrue(self.go('W-1')[0])
        plan, notes = self.go('W-2')
        self.assertIsNone(plan)
        self.assertIn('staging', notes[0])
        self.assertIn('W-1', notes[0])
        self.assertEqual(kinds(self.ws, 'W-2'), [])

    def test_a_replay_waits_for_a_browser_session_name_another_replay_holds(self):
        self.assertTrue(self.go('W-1', envs=[])[0])
        plan, notes = self.go('W-2', envs=[], browser='replay-W-1')
        self.assertIsNone(plan)
        self.assertIn('replay-W-1', notes[0])
        self.assertEqual(kinds(self.ws, 'W-2'), [])

    def test_no_port_range_in_the_team_settings_refuses_the_start(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('  ports: 21000-21029\n', ''))
        plan, notes = self.go('W-1')
        self.assertIsNone(plan)
        self.assertIn('ports', notes[0])
        self.assertEqual(kinds(self.ws, 'W-1'), [])

    def test_a_replay_closes_only_the_browser_session_it_opened(self):
        self.go('W-1', envs=[])
        self.go('W-2', envs=[])
        self.assertTrue(replay.may_close(self.ws, 'replay-W-1', 'W-1'))
        self.assertFalse(replay.may_close(self.ws, 'replay-W-1', 'W-2'))
        self.assertFalse(replay.may_close(self.ws, 'replay-W-9', 'W-1'))


BLOCK = (21000, 21009)
CWD = '/work/replay-W-1'
SEEN = [(101, 'node', 21003, '/elsewhere'), (102, 'vite', 5173, CWD), (103, 'python', 8000, f'{CWD}/app'),
        (104, 'postgres', 5432, '/var/db'), (105, 'chrome', 21009, '/home/x')]


class Leftovers(unittest.TestCase):
    def found(self, seen=SEEN):
        return replay.listeners(BLOCK, CWD, lambda: seen)

    def test_it_lists_what_listens_in_the_port_block_or_the_working_directory_and_nothing_else(self):
        self.assertEqual([p['pid'] for p in self.found()], [101, 102, 103, 105])

    def test_each_is_named_by_process_port_and_why_it_is_listed(self):
        by = {p['pid']: replay.named(p) for p in self.found()}
        self.assertIn('node', by[101])
        self.assertIn('21003', by[101])
        self.assertIn('port block', by[101])
        self.assertIn('working directory', by[102])
        self.assertIn('outside its port block', by[102])
        self.assertNotIn('outside its port block', by[101])

    def test_a_listener_is_named_before_it_is_stopped_and_only_listed_ones_are_stopped(self):
        trail = []
        failed = replay.stop(self.found(), lambda line: trail.append(('said', line)), lambda pid, sig: trail.append(('kill', pid)))
        self.assertEqual(failed, [])
        self.assertEqual([t[0] for t in trail], ['said', 'kill'] * 4)
        self.assertEqual([t[1] for t in trail if t[0] == 'kill'], [101, 102, 103, 105])
        for said, kill in zip(trail[::2], trail[1::2]):
            self.assertIn(str(kill[1]), said[1])

    def test_a_kill_the_sandbox_refuses_is_reported_for_the_controller_and_the_rest_go_on(self):
        def kill(pid, sig):
            if pid == 102:
                raise PermissionError('denied')
        said = []
        failed = replay.stop(self.found(), said.append, kill)
        self.assertEqual([p['pid'] for p in failed], [102])
        self.assertEqual(len(said), 4)

    def test_a_real_listener_is_found_by_its_port_and_by_its_working_directory(self):
        import shutil
        import socket
        import subprocess
        import time
        if not shutil.which('lsof'):
            self.skipTest('lsof is not installed')
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as top:
            proc = subprocess.Popen([sys.executable, '-B', '-c', 'import socket,time\ns=socket.socket();'
                                     f's.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);s.bind(("127.0.0.1",{port}));s.listen();time.sleep(30)'],
                                    cwd=top)
            self.addCleanup(lambda: (proc.kill(), proc.wait()))
            for _ in range(50):
                if [p for p in replay.listeners((port, port), '/nowhere') if p['pid'] == proc.pid]:
                    break
                time.sleep(0.1)
            by_port = [p for p in replay.listeners((port, port), '/nowhere') if p['pid'] == proc.pid]
            by_dir = [p for p in replay.listeners((1, 1), os.path.realpath(top)) if p['pid'] == proc.pid]
        self.assertEqual([p['port'] for p in by_port], [port])
        self.assertEqual([p['port'] for p in by_dir], [port])


class Close(Base):
    def run_cli(self, *args):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = replay.main(['--ws', str(self.ws), *args])
        return code, out.getvalue()

    def test_the_close_step_lists_the_items_listeners_by_its_own_port_block_and_names_each(self):
        plan = replay.start(self.ws, 'W-1', 'agent a', [], 'replay-W-1')[0]
        first = plan['ports'][0]
        seen = [(7, 'node', first + 2, '/x'), (8, 'node', first + 12, '/x')]
        with mock.patch.object(replay, 'snapshot', lambda: seen), mock.patch.object(replay.os, 'kill') as kill:
            code, said = self.run_cli('leftovers', 'W-1', '--cwd', '/tmp/none')
        self.assertEqual(code, 0)
        self.assertIn('process 7 (node)', said)
        self.assertNotIn('process 8', said)
        kill.assert_not_called()

    def test_stop_names_a_process_and_then_stops_it(self):
        plan = replay.start(self.ws, 'W-1', 'agent a', [], 'replay-W-1')[0]
        seen = [(7, 'node', plan['ports'][0], '/x')]
        with mock.patch.object(replay, 'snapshot', lambda: seen), mock.patch.object(replay.os, 'kill') as kill:
            code, said = self.run_cli('leftovers', 'W-1', '--cwd', '/tmp/none', '--stop')
        self.assertEqual(code, 0)
        self.assertLess(said.index('process 7'), said.index('stopped'))
        kill.assert_called_once()

    def test_an_item_with_no_port_block_has_nothing_to_list_by_port(self):
        with mock.patch.object(replay, 'snapshot', lambda: [(7, 'node', 21000, '/x')]):
            code, said = self.run_cli('leftovers', 'W-1', '--cwd', '/tmp/none')
        self.assertEqual(code, 0)
        self.assertNotIn('process 7', said)
        self.assertIn('no port block', said)


def sid(n):
    return f'{n:08x}-0000-4000-8000-00000000000a'


def row(n, state, name='worker'):
    return {'id': sid(n)[:8], 'session': sid(n), 'name': name, 'state': state, 'who': 'agent', 'process': False}


class Liveness(Base):
    def hold(self, item='W-1', n=1, session=True, ident=None):
        claims.take(self.ws, 'worker', f'item:{item}', item, 'agent a')
        if session:
            claims.update(self.ws, 'worker', f'item:{item}', item, session=ident or sid(n))
        self.assertIsNone(outward.take(self.ws, 'staging', item, 'agent a'))
        self.assertIsNone(claims.browser(self.ws, f'replay-{item}', item, 'agent a'))

    def held(self):
        return sorted((r['kind'], r['key']) for _, r in claims.shared(self.ws) if r['kind'] != 'worker')

    def sweep(self, rows, dry=False):
        return outward.free_gone(self.ws, rows, dry)

    def test_a_lock_whose_holder_runs_still_counts_in_every_live_state(self):
        for state in ('busy', 'idle', 'waiting', 'blocked'):
            with self.subTest(state):
                self.hold()
                self.assertEqual(self.sweep([row(1, state)]), ([], []))
                self.assertEqual(len(self.held()), 2)
                outward.release(self.ws, item='W-1')
                claims.release(self.ws, item='W-1')

    def test_a_lock_whose_holder_ended_is_freed_in_both_halves_and_with_its_other_claims(self):
        for state in ('done', 'stopped', 'exited', 'failed', 'errored', 'killed'):
            with self.subTest(state):
                self.hold()
                lines, unclear = self.sweep([row(1, state)])
                self.assertEqual(unclear, [])
                self.assertIn('staging', ' '.join(lines))
                self.assertEqual(self.held(), [])
                self.assertIsNone(outward.machine_lock('staging'))
                claims.release(self.ws, item='W-1')

    def test_a_lock_whose_holder_is_absent_from_a_list_that_was_read_is_freed(self):
        self.hold()
        self.sweep([row(2, 'busy')])
        self.assertEqual(self.held(), [])

    def test_a_dry_sweep_says_what_it_would_free_and_frees_nothing(self):
        self.hold()
        lines = self.sweep([row(1, 'stopped')], dry=True)[0]
        self.assertIn('would be', ' '.join(lines))
        self.assertEqual(len(self.held()), 2)

    def test_an_unclear_holder_is_reported_and_its_lock_is_never_broken(self):
        twin = {**row(1, 'stopped'), 'session': sid(1)[:8] + '-0000-4000-8000-00000000000f', 'id': ''}
        for why, rows, session, ident in (('an unknown state word', [row(1, 'lost')], True, None),
                                          ('two sessions the id could name', [{**row(1, 'busy'), 'id': ''}, twin], True, sid(1)[:8]),
                                          ('no session recorded', [row(1, 'stopped')], False, None)):
            with self.subTest(why):
                self.hold(session=session, ident=ident)
                lines, unclear = self.sweep(rows)
                self.assertEqual(lines, [])
                self.assertEqual(len(unclear), 2, unclear)
                self.assertEqual(len(self.held()), 2)
                outward.release(self.ws, item='W-1')
                claims.release(self.ws, item='W-1')

    def test_a_list_that_could_not_be_read_changes_nothing(self):
        self.hold()
        self.assertEqual(self.sweep(None), ([], []))
        self.assertEqual(len(self.held()), 2)

    def test_a_claim_from_another_copy_is_not_gone_just_because_this_machines_list_lacks_its_session(self):
        rec = {'kind': 'env', 'key': 'staging', 'item': 'W-1', 'copy': 'someone-elses', 'holder': 'agent a', 'session': sid(1)}
        self.assertEqual(claims.holder_state(self.ws, rec, [row(2, 'busy')]), 'unclear')
        self.assertEqual(claims.holder_state(self.ws, rec, [row(1, 'stopped')]), 'gone')
        self.assertEqual(claims.holder_state(self.ws, rec, [row(1, 'busy')]), 'live')

    def test_the_agents_claims_sweep_frees_a_gone_holders_lock(self):
        import agent
        self.hold()
        with mock.patch.object(agent, 'listed', lambda ws: ([row(1, 'killed')], '')), \
                mock.patch.object(agent, 'closed', lambda ws, item: False):
            lines, stale = agent.swept(self.ws, {}, 1000.0, False)
        self.assertIn('staging', ' '.join(lines))
        self.assertEqual(self.held(), [])


class Pending(Liveness):
    def hand(self, item='W-1', proof='# Proof\n\nit works\nStatus: final\n'):
        d = self.ws / 'sessions' / item
        d.mkdir(parents=True, exist_ok=True)
        (d / 'proof.md').write_text(proof)

    def test_an_ended_holder_with_a_handover_not_yet_delivered_keeps_its_lock_in_both_halves_until_the_tick_delivers(self):
        self.hold()
        self.hand()
        self.assertEqual(self.sweep([row(1, 'done')]), ([], []))
        self.assertEqual(self.sweep([row(2, 'busy')]), ([], []))
        self.assertEqual(len(self.held()), 2)
        self.assertIsNotNone(outward.machine_lock('staging'))
        word = outward.deliver(self.ws, 'W-1', 'agent a', lambda *a: ([], ''))[0]
        self.assertEqual(word, 'ready')

    def test_an_ended_holder_that_left_only_an_interim_proof_handed_nothing_over_and_is_freed(self):
        self.hold()
        self.hand(proof='# Proof\n\nstaging not read yet\n')
        self.sweep([row(1, 'done')])
        self.assertEqual(self.held(), [])

    def test_an_ended_holder_with_nothing_handed_over_is_freed(self):
        self.hold()
        self.sweep([row(1, 'done')])
        self.assertEqual(self.held(), [])

    def test_an_ended_holder_whose_handover_was_delivered_is_freed(self):
        self.hold()
        self.hand()
        outward.deliver(self.ws, 'W-1', 'agent a', lambda *a: ([], ''))
        self.hold()
        self.sweep([row(1, 'done')])
        self.assertEqual(self.held(), [])

    def test_a_handover_that_cannot_be_read_makes_the_holder_unclear_and_breaks_nothing(self):
        self.hold()
        d = self.ws / 'sessions' / 'W-1'
        d.mkdir(parents=True)
        os.symlink(self.ws / 'workspace.yaml', d / 'proof.md')
        lines, unclear = self.sweep([row(1, 'done')])
        self.assertEqual(lines, [])
        self.assertEqual(len(unclear), 2)
        self.assertEqual(len(self.held()), 2)


class Park(Base):
    ASK = ('The lock on staging blocks the replay: wait for it?\nRisk: a wrong wait idles the lane.\n'
           'Flagged: the lock is cited, not checked.\na) wait: the lock frees.\nb) skip: the replay moves on.\n'
           'Recommended: a, it is held.\n')

    def holds(self, item='W-2'):
        self.assertIsNone(outward.take(self.ws, 'staging', item, 'agent a'))
        claims.take(self.ws, 'worker', f'item:{item}', item, 'agent a')
        claims.update(self.ws, 'worker', f'item:{item}', item, session=sid(2))

    def test_a_reason_that_cites_no_lock_is_not_checked(self):
        self.assertEqual(outward.park_check(self.ws, 'the build is red', 'W-1', []), ('', []))

    def test_a_reason_that_cites_a_lock_nobody_holds_is_refused_and_says_to_check_it_again(self):
        why, _ = outward.park_check(self.ws, 'blocked by the lock on staging', 'W-1', [])
        self.assertIn('no one holds the lock on staging', why)
        self.assertIn('runbook', why)

    def test_a_lock_held_by_a_running_holder_is_a_reason_to_park(self):
        self.holds()
        self.assertEqual(outward.park_check(self.ws, 'blocked by the staging lock', 'W-1', [row(2, 'busy')]), ('', []))

    def test_a_lock_the_item_holds_itself_is_no_reason_to_park(self):
        self.holds('W-1')
        why, _ = outward.park_check(self.ws, 'the lock on staging', 'W-1', [row(2, 'busy')])
        self.assertIn('holds the lock on staging itself', why)

    def test_a_lock_whose_holder_is_gone_is_refused_as_free(self):
        self.holds()
        why, _ = outward.park_check(self.ws, 'the lock on staging', 'W-1', [row(2, 'stopped')])
        self.assertIn('gone or ended', why)

    def test_a_lock_whose_holder_is_unclear_may_be_cited_and_the_note_says_so(self):
        self.holds()
        why, notes = outward.park_check(self.ws, 'the lock on staging', 'W-1', [row(2, 'lost')])
        self.assertEqual(why, '')
        self.assertIn('unclear', notes[0])

    def test_a_lock_cited_without_naming_an_environment_is_the_teams_test_environment(self):
        why, _ = outward.park_check(self.ws, 'waiting for the lock', 'W-1', [])
        self.assertIn('no one holds the lock on staging', why)

    def test_a_workers_question_that_cites_a_lock_nobody_holds_is_not_asked(self):
        import agent
        d = self.ws / 'sessions' / 'W-1'
        d.mkdir(parents=True)
        (d / 'ask.md').write_text(self.ASK)
        with mock.patch.object(agent, 'listed', lambda ws: ([], '')):
            word, value, notes = outward.deliver(self.ws, 'W-1', 'run export', lambda *a: ([], ''))
        self.assertEqual(word, 'failed')
        self.assertIn('no one holds the lock on staging', notes[0])
        self.assertIn('no one holds the lock', (d / 'outward.md').read_text())


ROOT = HERE.parent.parent


def words(rel):
    return ' '.join((ROOT / rel).read_text().split())


class Rules(unittest.TestCase):
    CARD = 'modules/mode-card/seeds/modes/card.md'
    AGENTS = 'modules/mode-agents/seeds/modes/agents.md'
    BRIEF = 'modules/runbooks/templates/replay-brief.md'
    MODE = 'modules/runbooks/seeds/modes/runbooks.md'
    SECURITY = 'core/findings/security.md'
    PINS = {CARD: ['a dependency bump adds no test that only checks a version number',
                   'only a test for a changed behaviour the existing tests do not cover',
                   'reading the shipped code and diffing the two versions', 'Version age is not evidence',
                   'Before parking on a test-environment dependency, check it again and read its runbook',
                   'A park reason that cites a lock names a lock that is held'],
            AGENTS: ['`runbooks.py callpath`', 'every flow on the bump\'s call path was replayed from a clean test environment',
                     'listed as not proven', 'an override is recorded with who and why'],
            BRIEF: ['Workers do not start servers by hand', 'names it, and the controller starts it',
                    'nothing binds a default port', 'Use one named browser session', 'Close only the session you opened',
                    'List the browser sessions before the real run', 'replay.py --ws . leftovers',
                    'no runbook for a flow on the path, write one'],
            MODE: ['`replay.start`', 'takes the environment claim only', 'A flow with no runbook is written by the replay'],
            SECURITY: ['reading the shipped code of both versions', 'its age is not evidence']}

    def test_each_rule_is_said_where_it_applies_and_once(self):
        for rel, phrases in self.PINS.items():
            text = words(rel)
            for phrase in phrases:
                self.assertEqual(text.count(phrase), 1, f'{rel}: {phrase}')

    def test_the_new_text_has_no_dash_and_no_ticket_key_shape(self):
        for rel in self.PINS:
            text = (ROOT / rel).read_text()
            self.assertEqual([c for c in text if c in '–—'], [], rel)


if __name__ == '__main__':
    unittest.main()
