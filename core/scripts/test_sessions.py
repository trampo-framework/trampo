#!/usr/bin/env python3
import json
import os
import random
import shlex
import shutil
import sys
import time
import types
import subprocess
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import claims  # noqa: E402
import outward  # noqa: E402
import run  # noqa: E402
import runtime  # noqa: E402
from test_agent import World  # noqa: E402

def full(n):
    return f'{n:08x}-0000-4000-8000-0000000000a1'


def worker(n, state, **more):
    return {'id': full(n)[:8], 'sessionId': full(n), 'name': f'w{n}', 'state': state, 'kind': 'background', 'cwd': '/x',
            'startedAt': 1, **more}


def person(n, **more):
    return {'pid': 7, 'sessionId': full(n), 'name': 'me', 'status': 'busy', 'kind': 'interactive', 'cwd': '/x', 'startedAt': 1, **more}


class StandIn(World):
    def setUp(self):
        super().setUp()
        self.fake = Path(self.tmp.name) / 'fake'
        (self.fake / 'bin').mkdir(parents=True)
        (self.fake / 'list.json').write_text('[]')
        script = self.fake / 'bin' / 'claude'
        script.write_text(f'#!/bin/sh\nd={self.fake}\necho "$1 $2" >> $d/calls\ncase "$1" in\n'
                          f'  agents) [ -f $d/unreadable ] && exit 1; cat $d/list.json ;;\n'
                          f'  logs|stop) [ ${{#2}} = 8 ] || {{ echo "No session matching $2" >&2; exit 1; }} ;;\n  *) exit 1 ;;\nesac\n'
                          f'case "$1" in\n  logs) cat "$d/log-$2" ;;\n  stop) echo "$2" >> $d/stopped ;;\nesac\n')
        script.chmod(0o755)
        patch = mock.patch.dict(os.environ, {'PATH': f'{self.fake / "bin"}:{os.environ["PATH"]}'})
        patch.start()
        self.addCleanup(patch.stop)
        self.top = Path(self.tmp.name)
        (self.bot / 'agents/card-agent.yaml').write_text('kind: card\nassignee: Tin Agent\ncap: 1\ninterval: 15\nlaunch: agents/launch.sh\n' + self.trees)
        (self.bot / 'agents/launch.sh').write_text(
            f'#!/bin/sh\n[ "$1" = -- ] && shift\necho "$1 resume=${{TRAMPO_RESUME:-}} said=${{TRAMPO_INTERRUPTED:-}}" >> {self.top}/launched\n'
            f'[ -n "${{TRAMPO_RESUME:-}}" ] && [ -f {self.top}/resume-fails ] && {{ cat {self.top}/resume-fails >&2; exit 1; }}\n'
            f'cat {self.top}/prints 2>/dev/null || echo "Background session aaaaaaaa started"\n')

    def listing(self, *rows):
        (self.fake / 'list.json').write_text(json.dumps([
            {'id': r[0][:8], 'sessionId': r[0], 'name': r[1], 'state': r[2], 'kind': 'background', 'cwd': '/x', 'startedAt': 1}
            for r in rows]))

    def raw(self, *rows):
        (self.fake / 'list.json').write_text(json.dumps(rows))

    def say(self, session, text):
        (self.fake / f'log-{session[:8]}').write_text(text)

    def calls(self):
        f = self.fake / 'calls'
        return f.read_text().splitlines() if f.exists() else []

    def stopped(self):
        f = self.fake / 'stopped'
        return f.read_text().split() if f.exists() else []

    def blockers(self):
        import records
        f = records.folder(self.bot, 'card-agent') / 'blockers.md'
        return f.read_text() if f.exists() else ''

    def ledger(self):
        return [e for e in __import__('common').load_events(self.bot)[0] if e.get('ev') == 'block']

    def start_one(self):
        (self.top / 'prints').write_text(f'Background session {full(1)[:8]} started\n')
        self.assertEqual(self.tick(), 'launched')
        item = self.items[0]
        return item


class Adapter(StandIn):
    def test_the_list_gives_each_session_its_id_name_and_state(self):
        self.listing((full(1), 'worker-a', 'busy'), (full(2), 'worker-b', 'waiting'))
        rows, why = runtime.sessions()
        self.assertEqual([(r['session'], r['name'], r['state']) for r in rows],
                         [(full(1), 'worker-a', 'busy'), (full(2), 'worker-b', 'waiting')])
        self.assertEqual(why, '')

    def test_a_persons_open_session_is_kept_as_a_persons_row_in_both_readings_of_the_list(self):
        (self.fake / 'list.json').write_text(json.dumps([
            {'pid': 7, 'sessionId': full(9), 'name': 'me', 'status': 'busy', 'kind': 'interactive', 'cwd': '/x', 'startedAt': 1000},
            {'pid': 8, 'id': full(1)[:8], 'sessionId': full(1), 'name': 'w', 'status': 'busy', 'state': 'working', 'kind': 'background',
             'cwd': '/x', 'startedAt': 2000},
            {'id': full(2)[:8], 'sessionId': full(2), 'state': 'failed', 'kind': 'background', 'cwd': '/x'}]))
        self.assertEqual([(r['session'], r['kind'], r['state'], r['process'], r['started'], r['name'], r['cwd']) for r in runtime.listing()[0]],
                         [(full(9), 'interactive', '', True, 1, 'me', '/x'), (full(1), 'background', 'working', True, 2, 'w', '/x'),
                          (full(2), 'background', 'failed', False, float('inf'), '', '/x')])
        self.assertEqual([(r['session'], r['who'], r['state'], r['process']) for r in runtime.sessions()[0]],
                         [(full(9), 'person', '', True), (full(1), 'agent', 'working', True), (full(2), 'agent', 'failed', False)])

    def test_a_row_that_could_hide_whose_session_it_is_leaves_the_whole_list_unread(self):
        for bad in ({**person(9), 'sessionId': None}, {**person(9), 'sessionId': 7}, worker(1, None), worker(1, 4), 'text',
                    {**worker(1, 'done'), 'sessionId': None, 'id': None}, {'sessionId': full(3), 'kind': 'cloud'}):
            with self.subTest(bad):
                self.raw(worker(2, 'working'), bad)
                self.assertIsNone(runtime.sessions()[0])

    def test_an_agent_may_act_only_on_a_session_the_list_shows_as_nobody_elses(self):
        cleared = {**worker(1, 'working'), 'sessionId': full(8)}
        for want, rows, ident in (
                ('yes', [worker(1, 'working', pid=3)], full(1)), ('yes', [worker(1, 'done', pid=3)], full(1)),
                ('yes', [worker(1, 'failed'), person(9)], full(1)), ('yes', [person(9)], full(1)), ('yes', [], full(1)),
                ('no', [person(1)], full(1)), ('no', [person(1)], full(1)[:8]), ('no', [worker(1, 'failed'), person(1)], full(1)),
                ('no', [worker(1, 'failed'), person(1)], full(1)[:8]), ('no', [person(1), {**worker(1, 'done'), 'kind': 'cloud'}], full(1)),
                ('no', [cleared, person(1)], full(1)[:8]), ('no', [cleared, person(8)], full(1)),
                ('yes', [worker(1, 'failed')], full(1)[:8]), ('unsure', [person(9)], full(1)[:8]), ('unsure', [], 'deadbeef01'),
                ('unsure', [person(9)], 'launched'), ('unsure', [person(9)], ''), ('unsure', [person(1)], f' {full(1)}'),
                ('unsure', [], full(1).upper().replace('A1', 'B2')), ('unsure', [], 7),
                ('unsure', [worker(1, 'done'), worker(1, 'failed')], full(1)), ('unsure', [worker(1, 'paused')], full(1)),
                ('unsure', [{**worker(1, 'done'), 'kind': 'cloud'}], full(1)), ('unsure', [{**worker(1, 'done'), 'kind': None}], full(1)),
                ('unsure', [worker(1, 'failed', pid=3)], full(1)), ('unsure', [cleared], full(1)), ('unsure', [worker(1, 'done')], None)):
            with self.subTest(want=want, rows=rows, ident=ident):
                self.raw(*rows)
                self.assertEqual(runtime.may_act(runtime.sessions()[0], ident)[0], want)
        self.assertEqual(runtime.may_act(None, full(1))[0], 'unsure')

    def test_a_list_that_cannot_be_read_is_none_with_a_reason_and_not_an_empty_list(self):
        (self.fake / 'unreadable').write_text('')
        rows, why = runtime.sessions()
        self.assertIsNone(rows)
        self.assertIn('failed', why)
        (self.fake / 'unreadable').unlink()
        (self.fake / 'list.json').write_text('not json')
        self.assertIsNone(runtime.sessions()[0])
        (self.fake / 'list.json').write_text('{"a": 1}')
        self.assertIsNone(runtime.sessions()[0])

    def test_a_runtime_other_than_claude_says_it_has_no_list(self):
        rows, why = runtime.sessions('other')
        self.assertIsNone(rows)
        self.assertIn('no list of background sessions', why)
        self.assertEqual(self.calls(), [])

    def test_the_runtimes_commands_get_the_id_of_the_row_and_without_one_the_start_of_the_full_id(self):
        cleared = {**worker(1, 'working'), 'sessionId': full(8)}
        self.raw(cleared, person(9))
        for rows in (runtime.sessions()[0], runtime.listing()[0]):
            self.assertEqual([runtime.short(r['session'], r) for r in rows], [full(1)[:8], full(9)[:8]])
        self.assertEqual([runtime.short(full(2)), runtime.short(full(2)[:8])], [full(2)[:8]] * 2)
        self.say(full(1), 'here')
        self.assertEqual([runtime.log(i)[0] for i in (full(1), full(1)[:8])], [None, 'here'])
        self.assertEqual([runtime.stop(i)[0] for i in (full(1), full(1)[:8])], [False, True])

    def test_a_recorded_id_names_one_session_by_full_id_short_id_or_prefix_and_never_by_a_guess(self):
        self.listing((full(1), 'a', 'busy'), (full(2), 'b', 'busy'), ('0000000f-0000-4000-8000-0000000000a1', 'c', 'busy'),
                     ('0000000f-0000-4000-8000-0000000000a2', 'd', 'busy'))
        rows = runtime.sessions()[0]
        self.assertEqual(runtime.find(rows, full(1))['name'], 'a')
        self.assertEqual(runtime.find(rows, full(2)[:8])['name'], 'b')
        self.assertIsNone(runtime.find(rows, '0000000f'))
        self.assertIsNone(runtime.find(rows, 'gone'))


class Waiting(StandIn):
    def test_a_worker_waiting_on_a_prompt_is_stopped_and_its_item_parked_with_the_question_in_one_step(self):
        item = self.start_one()
        self.listing((full(1), 'worker', 'waiting'))
        self.say(full(1), 'working\nDo you want to delete the staging database? (y/n)\n')
        launched = self.sent()
        word, notes = agent.tick(self.bot, 'card-agent')
        self.assertEqual(self.stopped(), [full(1)[:8]])
        self.assertLess(self.calls().index(f'logs {full(1)[:8]}'), self.calls().index(f'stop {full(1)[:8]}'))
        self.assertNotIn(item, agent.load(self.bot, 'card-agent', 'pool'))
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'waits'))
        text = self.blockers()
        self.assertIn('Do you want to delete the staging database? (y/n)', text)
        self.assertIn('cause=prompt', text)
        line = [e for e in self.ledger() if e.get('cause') == 'prompt']
        self.assertEqual(len(line), 1)
        self.assertIn('Do you want to delete the staging database', line[0]['ask'])
        self.assertTrue(any('brief' in n and item in n for n in notes), notes)
        agent.tick(self.bot, 'card-agent')
        self.assertEqual([i for i in self.sent() if i == item], [item])
        self.assertEqual(launched.count(item), 1)

    def test_a_blocked_worker_is_not_parked_and_its_last_turn_is_read_first(self):
        item = self.start_one()
        self.listing((full(1), 'worker', 'blocked'))
        self.say(full(1), 'the rate limit resets in 10 minutes\n')
        word, notes = agent.tick(self.bot, 'card-agent')
        self.assertIn(f'logs {full(1)[:8]}', self.calls())
        self.assertEqual(self.stopped(), [])
        self.assertEqual(self.ledger(), [])
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'pool'))
        self.assertTrue(any('blocked' in n and 'rate limit resets' in n for n in notes), notes)

    def test_a_list_that_cannot_be_read_parks_and_stops_nothing_and_says_so(self):
        item = self.start_one()
        self.listing((full(1), 'worker', 'waiting'))
        (self.fake / 'unreadable').write_text('')
        word, notes = agent.tick(self.bot, 'card-agent')
        self.assertEqual(self.stopped(), [])
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'pool'))
        self.assertEqual(self.ledger(), [])
        self.assertTrue(any('session list' in n and 'not read' in n for n in notes), notes)

    def test_a_runtime_other_than_claude_leaves_every_worker_alone_and_says_it_has_no_list(self):
        item = self.start_one()
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'run:\n  runtime: other\n')
        word, notes = agent.tick(self.bot, 'card-agent')
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'pool'))
        self.assertTrue(any('no list of background sessions' in n for n in notes), notes)


class Recorded(StandIn):
    def pool(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'run:\n  pool: 3\n  items: 3\n')

    def test_a_workers_claim_records_its_full_session_id_after_the_start(self):
        self.pool()
        self.listing((full(1), 'worker', 'busy'))
        item = self.start_one()
        mine = [r for _, r in claims.shared(self.bot) if r.get('kind') == 'worker' and r.get('item') == item]
        self.assertEqual([r.get('session') for r in mine], [full(1)])

    def test_a_session_the_list_cannot_name_is_kept_here_as_printed_and_the_claim_names_none(self):
        self.pool()
        (self.fake / 'unreadable').write_text('')
        item = self.start_one()
        mine = [r for _, r in claims.shared(self.bot) if r.get('item') == item and r.get('kind') == 'worker']
        self.assertEqual([r.get('session') for r in mine], [None])
        self.assertEqual(agent.load(self.bot, 'card-agent', 'sessions')[item]['session'], full(1)[:8])


class RecoveryWorld(StandIn):
    def pool(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'run:\n  pool: 3\n  items: 3\n')

    def setUp(self):
        super().setUp()
        self.pool()
        self.a, self.b, self.c = self.items
        for item in self.items:
            claims.take(self.bot, 'worker', f'item:{item}', item, 'agent card-agent')
            run.slot_rows(self.lead, 'tracker', 'move', item, 'in', 'progress')

    def recover(self, now=None):
        return agent.recover(self.bot, 'card-agent', now or time.time())


class Recovery(RecoveryWorld):
    def test_each_worker_claim_is_sorted_into_resume_finished_live_or_unknown(self):
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({self.a: agent.stamp(time.time()), self.b: agent.stamp(time.time()),
                                                                 self.c: agent.stamp(time.time())}))
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({self.a: {'session': full(1)}, self.b: {'session': full(2)}}))
        claims.update(self.bot, 'worker', f'item:{self.a}', self.a, session=full(1))
        claims.update(self.bot, 'worker', f'item:{self.b}', self.b, session=full(2))
        self.listing((full(1), 'a', 'busy'), (full(2), 'b', 'done'))
        outcome = agent.recovery_plan(self.bot, 'card-agent')
        self.assertEqual({k: v[0] for k, v in outcome.items()}, {self.a: 'live', self.b: 'finished', self.c: 'unknown'})
        self.listing((full(1), 'a', 'stopped'), (full(2), 'b', 'busy'))
        self.assertEqual(agent.recovery_plan(self.bot, 'card-agent')[self.a][0], 'resume')
        self.listing()
        self.assertEqual(agent.recovery_plan(self.bot, 'card-agent')[self.a][0], 'resume')

    def test_every_live_state_is_sorted_live_so_recovery_never_starts_a_second_session(self):
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({self.a: agent.stamp(time.time())}))
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({self.a: {'session': full(1)}}))
        claims.update(self.bot, 'worker', f'item:{self.a}', self.a, session=full(1))
        for state in ('working', 'busy', 'idle', 'waiting', 'blocked'):
            self.raw(worker(1, state, pid=os.getpid()))
            self.assertEqual(agent.recovery_plan(self.bot, 'card-agent')[self.a][0], 'live', state)

    def test_an_unreadable_list_makes_recovery_refuse_and_change_nothing(self):
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({self.a: {'session': full(1)}}))
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({self.a: agent.stamp(time.time())}))
        (self.fake / 'unreadable').write_text('')
        before = (self.sent(), agent.load(self.bot, 'card-agent', 'pool'), agent.load(self.bot, 'card-agent', 'sessions'))
        word, notes = self.recover()
        self.assertEqual(word, 'refused')
        self.assertTrue(any('session list' in n and 'not read' in n for n in notes), notes)
        self.assertEqual((self.sent(), agent.load(self.bot, 'card-agent', 'pool'), agent.load(self.bot, 'card-agent', 'sessions')), before)
        self.assertEqual(self.stopped(), [])
        (self.fake / 'unreadable').unlink()
        self.listing((full(1), 'a', 'stopped'))
        self.assertEqual(self.recover()[0], 'recovered')

    def test_a_resume_held_by_an_old_python3_keeps_its_place_and_its_conversation_for_a_later_tick(self):
        claims.update(self.bot, 'worker', f'item:{self.a}', self.a, session=full(1))
        pool = {self.a: agent.stamp(time.time())}
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({self.a: {'session': full(1)}}))
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps(pool))
        self.listing((full(1), 'a', 'stopped'))
        (self.top / 'prints').write_text(f'Background session {full(9)[:8]} started\n')
        with testenv.python3_says(self.top / 'bin', 'echo Python 3.9.6'):
            notes = self.recover()[1]
            self.assertTrue(any(agent.NO_PYTHON in n for n in notes), notes)
            self.recover()
        self.assertEqual(self.sent(), [])
        self.assertEqual(agent.load(self.bot, 'card-agent', 'pool'), pool)
        self.assertEqual(agent.load(self.bot, 'card-agent', 'sessions')[self.a]['session'], full(1))
        self.recover()
        self.assertIn(f'resume={full(1)}', self.launched.read_text())

    def test_a_resume_records_the_new_id_and_stops_the_session_it_replaced(self):
        item = self.a
        claims.update(self.bot, 'worker', f'item:{item}', item, session=full(1))
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({item: {'session': full(1)}}))
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({item: agent.stamp(time.time())}))
        self.say(full(1), 'running the unit tests for the export route\n')
        self.listing((full(1), 'a', 'stopped'))
        (self.top / 'prints').write_text(f'Background session {full(9)[:8]} started\n')
        real = runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.listing((full(1), 'a', 'idle'), (full(9), 'a-again', 'busy'))
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            word, notes = self.recover()
        self.assertEqual(word, 'recovered')
        last = self.launched.read_text().splitlines()[-1]
        self.assertIn(f'{item} resume={full(1)} said=interrupted: running the unit tests for the export route', last)
        self.assertEqual(self.stopped(), [full(1)[:8]])
        mine = [r for _, r in claims.shared(self.bot) if r.get('kind') == 'worker' and r.get('item') == item]
        self.assertEqual([r.get('session') for r in mine], [full(9)])
        self.assertEqual(agent.load(self.bot, 'card-agent', 'sessions')[item]['session'], full(9))

    def test_a_resume_stops_a_replaced_session_that_is_waiting_on_a_prompt(self):
        item = self.a
        claims.update(self.bot, 'worker', f'item:{item}', item, session=full(1))
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({item: {'session': full(1)}}))
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({item: agent.stamp(time.time())}))
        self.say(full(1), 'running the unit tests for the export route\n')
        self.listing((full(1), 'a', 'stopped'))
        (self.top / 'prints').write_text(f'Background session {full(9)[:8]} started\n')
        real = runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.listing((full(1), 'a', 'waiting'), (full(9), 'a-again', 'busy'))
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            word, notes = self.recover()
        self.assertEqual(word, 'recovered')
        self.assertEqual(self.stopped(), [full(1)[:8]])


class Recovery2(RecoveryWorld):
    def test_a_resume_that_keeps_the_same_session_id_is_not_stopped(self):
        item = self.a
        claims.update(self.bot, 'worker', f'item:{item}', item, session=full(1))
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({item: {'session': full(1)}}))
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({item: agent.stamp(time.time())}))
        self.listing((full(1), 'a', 'stopped'))
        (self.top / 'prints').write_text(f'Background session {full(1)[:8]} started\n')
        real = runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.listing((full(1), 'a', 'busy'))
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            self.recover()
        self.assertEqual(self.stopped(), [])

    def test_a_failed_resume_starts_a_new_worker_from_the_items_records_and_records_its_id(self):
        item = self.a
        claims.update(self.bot, 'worker', f'item:{item}', item, session=full(1))
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({item: {'session': full(1)}}))
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({item: agent.stamp(time.time())}))
        self.listing((full(1), 'a', 'stopped'))
        (self.top / 'resume-fails').write_text('')
        (self.top / 'prints').write_text(f'Background session {full(7)[:8]} started\n')
        real = runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.listing((full(1), 'a', 'stopped'), (full(7), 'fresh', 'busy'))
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            word, notes = self.recover()
        tail = self.sent()
        self.assertTrue(any(l.startswith(f'{item} resume={full(1)}') for l in self.launched.read_text().splitlines()))
        self.assertTrue(self.launched.read_text().splitlines()[-1].startswith(f'{item} resume= said='))
        mine = [r for _, r in claims.shared(self.bot) if r.get('kind') == 'worker' and r.get('item') == item]
        self.assertEqual([r.get('session') for r in mine], [full(7)])
        self.assertTrue(any('new worker' in n and item in n for n in notes), notes)

    def test_an_unknown_claim_is_judged_from_the_items_records(self):
        done, open_ = self.a, self.b
        (self.bot / 'sessions' / done).mkdir(parents=True, exist_ok=True)
        (self.bot / 'sessions' / done / 'report.md').write_text('Commit: abc1234\n')
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({done: agent.stamp(time.time()), open_: agent.stamp(time.time())}))
        self.listing()
        plan = agent.recovery_plan(self.bot, 'card-agent')
        self.assertEqual((plan[done][0], plan[open_][0]), ('unknown', 'unknown'))
        self.assertEqual((plan[done][1], plan[open_][1]), ('finished', 'new'))


class Alive(StandIn):
    def setUp(self):
        super().setUp()
        (self.watch / 'agents/agents-monitor.yaml').write_text('kind: monitor\nwatches:\n  - card-agent\nstuck_hours: 8\n')

    def found(self):
        return [t for _, t, _ in agent.findings(self.watch, 'agents-monitor', time.time())]

    def test_a_session_with_the_agents_name_is_no_sign_that_the_agent_ticks(self):
        for row in ({**worker(5, 'busy'), 'name': 'card-agent'}, {**worker(5, 'working'), 'name': 'card-agent', 'cwd': '/another'},
                    {**person(5), 'name': 'card-agent'}):
            with self.subTest(row):
                self.raw(row)
                self.assertTrue(any('no tick within' in t for t in self.found()))
        agent.mark(self.watch, 'card-agent', 'beat', 'now')
        self.assertFalse(any('no tick within' in t for t in self.found()))


class PersonsSession(RecoveryWorld):
    def start_one(self):
        claims.release(self.bot, holder='agent card-agent')
        return super().start_one()

    def opened(self, item, n=1):
        claims.update(self.bot, 'worker', f'item:{item}', item, session=full(n))
        for suffix, value in (('sessions', {item: {'session': full(n)}}), ('pool', {item: agent.stamp(time.time())}),
                              ('launched', {item: agent.stamp(time.time())})):
            agent.mark(self.bot, 'card-agent', suffix, json.dumps(value))

    def told(self):
        return ' '.join(n['text'] for f in agent.kept(self.bot).glob('agent-*.notices') for n in json.loads(f.read_text()).values()) + \
            ' '.join(agent.load(self.bot, 'card-agent', 'told'))

    def stopper(self):
        (self.bot / 'agents/stop.sh').write_text(f'#!/bin/sh\necho "$2" >> {self.top}/ended\n')
        (self.bot / 'agents/stop.sh').chmod(0o755)
        yaml = self.bot / 'agents/card-agent.yaml'
        yaml.write_text(yaml.read_text() + 'stop: agents/stop.sh\n')

    def test_recovery_resumes_a_dead_worker_while_a_person_has_another_session_open(self):
        self.opened(self.a)
        self.raw(worker(1, 'failed'), person(9))
        self.assertEqual(self.recover()[0], 'recovered')
        self.assertIn(f'resume={full(1)}', self.launched.read_text())

    def test_recovery_starts_nothing_beside_a_worker_a_person_resumed_and_tells_a_person(self):
        self.opened(self.a)
        for rows in ([worker(1, 'failed'), person(1)], [person(1)]):
            self.raw(*rows)
            notes = self.recover()[1]
            self.assertTrue(any('a person has its session open' in n for n in notes), notes)
        self.assertEqual((self.sent(), self.stopped()), ([], []))
        self.assertIn(self.a, agent.load(self.bot, 'card-agent', 'pool'))
        self.assertIn(f'left:resumed:{self.a}', self.told())

    def test_a_session_a_person_opens_while_its_resume_runs_gets_no_new_worker_and_no_stop(self):
        self.opened(self.a)
        (self.top / 'resume-fails').write_text('')
        self.raw(worker(1, 'failed'))
        real = runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.raw(worker(1, 'failed'), person(1))
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            notes = self.recover()[1]
        self.assertEqual(len(self.launched.read_text().splitlines()), 1)
        self.assertTrue(any('was not resumed' in n for n in notes), notes)
        self.assertIn(self.a, agent.load(self.bot, 'card-agent', 'pool'))

    def test_a_tick_stops_no_session_a_person_has_at_a_permission_prompt(self):
        item = self.start_one()
        for rows in ([person(1, state='waiting', status='waiting')], [worker(1, 'waiting'), person(1, status='waiting')]):
            self.raw(*rows)
            notes = agent.tick(self.bot, 'card-agent')[1]
            self.assertTrue(any('a person has its session open' in n for n in notes), notes)
        self.assertEqual(self.stopped(), [])
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'pool'))

    def test_the_stop_program_is_not_run_for_a_session_a_person_has_open(self):
        self.stopper()
        item = self.start_one()
        self.raw(person(1))
        with mock.patch.object(agent, 'slot_rows', lambda ws, slot, verb, *a: []):
            notes = agent.tick(self.bot, 'card-agent')[1]
        self.assertFalse((self.top / 'ended').exists())
        self.assertTrue(any('not stopped' in n and item in n for n in notes), notes)
        cfg = agent.spec(self.bot, 'card-agent')
        agent.let_go(self.bot, 'card-agent', cfg, [item], time.time())
        self.assertFalse((self.top / 'ended').exists())
        self.raw(worker(1, 'done'), person(9))
        agent.let_go(self.bot, 'card-agent', cfg, [], time.time())
        self.assertEqual((self.top / 'ended').read_text().split(), [item])

    def held_then_free(self):
        self.stopper()
        yaml = (self.bot / 'agents/card-agent.yaml').read_text()
        (self.bot / 'agents/other.yaml').write_text(yaml.replace('Tin Agent', 'Other Agent'))
        item = self.start_one()
        run.slot_rows(self.lead, 'tracker', 'assign', item, 'Other Agent')
        self.raw(person(1))
        agent.tick(self.bot, 'card-agent')
        self.assertIsNone(run.collides(self.bot, item, agent='other'))
        self.assertFalse((self.top / 'ended').exists())
        return item

    def test_a_stop_that_waited_runs_when_nobody_else_started_a_worker_on_the_item(self):
        item = self.held_then_free()
        self.raw(worker(1, 'done'))
        agent.tick(self.bot, 'card-agent')
        self.assertEqual((self.top / 'ended').read_text().split(), [item])

    def test_a_stop_that_waited_never_ends_the_worker_another_agent_started_also_after_that_one_left_its_place(self):
        item, now = self.held_then_free(), agent.stamp(time.time())
        for suffix, value in (('launched', {item: now}), ('opened', {item: full(2)}), ('retry', {item: 'stop'}), ('sessions', '{')):
            with self.subTest(suffix):
                agent.mark(self.bot, 'other', suffix, value if value == '{' else json.dumps({**value}))
                agent.mark(self.bot, 'card-agent', 'retry', json.dumps({item: 'stop'}))
                self.raw(worker(1, 'done'), person(2))
                agent.tick(self.bot, 'card-agent')
                agent.tick(self.bot, 'card-agent')
                self.assertFalse((self.top / 'ended').exists())
                self.assertEqual(self.told().count(f'{item}: its worker ended and was not stopped'), 1)
                agent.mark(self.bot, 'other', suffix, '{}')

    def test_a_stop_that_waited_runs_beside_another_items_run_record_that_cannot_be_read(self):
        item = self.held_then_free()
        for name, spoil in (('folder', lambda f: f.mkdir()), ('not text', lambda f: f.write_bytes(b'\xff\xfe'))):
            with self.subTest(name):
                ledger = self.bot / 'sessions' / f"W-{name.replace(' ', '-')}" / 'run-ledger.md'
                ledger.parent.mkdir(parents=True)
                spoil(ledger)
                agent.mark(self.bot, 'card-agent', 'retry', json.dumps({item: 'stop'}))
                self.raw(worker(1, 'done'))
                agent.tick(self.bot, 'card-agent')
                self.assertEqual((self.top / 'ended').read_text().split() if (self.top / 'ended').exists() else [], [item])
                self.assertIn('cannot be read', run.collides(self.bot, item, agent='other') or '')
                (self.top / 'ended').unlink()
                shutil.rmtree(ledger.parent)

    def test_a_stop_that_waited_is_not_run_after_a_run_started_on_the_item(self):
        item = self.held_then_free()
        folder = self.bot / 'sessions/old'
        folder.mkdir(parents=True)
        (folder / 'run-ledger.md').write_text(f'| {item} | a title | | | | | |\n')
        (folder / 'phase-log.md').write_text(f'2026-01-05T10:00Z {item} Open -> Coding  started\n2026-01-06T10:00Z {item} Coding -> Merged  merged\n')
        self.raw(worker(1, 'done'))
        agent.tick(self.bot, 'card-agent')
        self.assertFalse((self.top / 'ended').exists())
        self.assertIn(f'{item}: its worker ended and was not stopped', self.told())

    def test_no_new_worker_starts_on_an_item_whose_last_session_a_person_has_open(self):
        item = self.start_one()
        cfg, sent = agent.spec(self.bot, 'card-agent'), len(self.sent())
        agent.mark(self.bot, 'card-agent', 'sessions', '{}')
        self.raw(person(1))
        ok, why = agent.start(self.bot, cfg, {}, item, time.time(), lane='item')
        self.assertFalse(ok)
        self.assertIn('a person has its session open', why)
        self.assertEqual(len(self.sent()), sent)

    def test_a_launcher_that_prints_no_session_id_gets_no_second_worker_beside_a_persons_session(self):
        (self.top / 'prints').write_text('launched\n')
        claims.release(self.bot, holder='agent card-agent')
        self.assertEqual(self.tick(), 'launched')
        item, sent = self.items[0], len(self.sent())
        self.assertNotIn('launched', [r.get('session') for _, r in claims.shared(self.bot)])
        self.raw(person(9))
        for old in ('launched', None, ' ', 'deadbeef'):
            agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({item: {'session': old}}))
            agent.mark(self.bot, 'card-agent', 'opened', json.dumps({item: old} if old else {}))
            for _ in range(2):
                notes = self.recover()[1]
                self.assertTrue(any(('only a short id was recorded' if old == 'deadbeef' else agent.UNSURE) in n for n in notes), (old, notes))
        self.assertEqual(len(self.sent()), sent)
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'pool'))
        self.raw(worker(9, 'working'))
        self.recover()
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'pool'))
        agent.mark(self.bot, 'card-agent', 'opened', '{}')
        agent.mark(self.bot, 'card-agent', 'sessions', '{}')
        self.recover()
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'pool'))

    def test_a_launch_that_hangs_is_told_once_a_day_and_no_worker_follows_it_beside_a_persons_session(self):
        claims.release(self.bot, holder='agent card-agent')
        first, second = self.items[:2]
        now = time.time()

        def told():
            return [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if 'launch program' in n['text']]
        with self.hanging('launch', first) as calls:
            self.assertEqual(self.tick(now), 'launched')
            self.assertEqual([l.split()[0] for l in self.launched.read_text().splitlines()], [second])
            self.assertEqual(agent.load(self.bot, 'card-agent', 'opened')[first], '')
            run.slot_rows(self.lead, 'tracker', 'move', second, 'ready for release')
            self.raw(person(9))
            self.tick(now + 60)
            self.assertEqual(calls, [120])
            self.raw(worker(9, 'working'))
            run.slot_rows(self.lead, 'tracker', 'move', self.items[2], 'ready for release')
            self.tick(now + 120)
            self.assertEqual((calls, len(told())), ([120, 120], 1))
            self.tick(now + 5 * 86400)
            self.tick(now + 5 * 86400 + 60)
        self.assertEqual(len(told()), 2)
        self.assertIn(f'{first}: its launch program ran past its limit of 120 seconds', told()[0])
        self.assertIn('may have opened a session', told()[0])
        self.assertIn('not its current worker', told()[0])

    def test_a_worker_held_back_from_recovery_is_tried_again_at_the_next_tick(self):
        self.opened(self.a)
        self.raw(worker(1, 'failed'), person(1))
        self.recover()
        self.raw(worker(1, 'failed'))
        self.assertEqual(self.recover()[0], 'recovered')
        self.assertIn(f'resume={full(1)}', self.launched.read_text())
        self.recover()
        self.assertEqual(len(self.launched.read_text().splitlines()), 1)

    def test_a_stop_held_back_by_one_unread_list_runs_at_the_next_tick(self):
        self.stopper()
        item = self.start_one()
        self.raw(worker(1, 'working'))
        (self.fake / 'unreadable').write_text('')
        with mock.patch.object(agent, 'slot_rows', lambda ws, slot, verb, *a: []):
            agent.tick(self.bot, 'card-agent')
            self.assertFalse((self.top / 'ended').exists())
            (self.fake / 'unreadable').unlink()
            agent.tick(self.bot, 'card-agent')
            agent.tick(self.bot, 'card-agent')
        self.assertEqual((self.top / 'ended').read_text().split(), [item])

    def test_a_worker_whose_prompt_was_answered_before_the_stop_works_on(self):
        item, real = self.start_one(), runtime.log
        self.raw(worker(1, 'waiting'))

        def log(*a):
            self.raw(worker(1, 'working'))
            return real(*a)
        with mock.patch.object(runtime, 'log', log):
            agent.tick(self.bot, 'card-agent')
        self.assertEqual(self.stopped(), [])
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'pool'))

    def test_a_resume_that_reports_failure_while_its_session_works_starts_no_second_worker(self):
        self.opened(self.a)
        (self.top / 'resume-fails').write_text('')
        self.raw(worker(1, 'failed'))
        real = runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.raw(worker(1, 'working'))
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            self.recover()
        self.assertEqual(len(self.launched.read_text().splitlines()), 1)
        self.assertIn(self.a, agent.load(self.bot, 'card-agent', 'pool'))

    def test_the_let_go_command_settles_a_cleared_session_and_the_items_next_worker_starts(self):
        item = self.start_one()
        self.raw({**worker(1, 'working'), 'sessionId': full(8)})
        self.assertIn('command in the research line', ' '.join(self.recover()[1]))
        research = ' '.join(n.get('research', '') for f in agent.kept(self.bot).glob('agent-*.notices') for n in json.loads(f.read_text()).values())
        self.assertIn(f'let-go card-agent {item}', research)
        self.raw(person(1))
        self.assertEqual(agent.main(['--ws', str(self.bot), 'let-go', 'card-agent', item]), 1)
        self.raw({**worker(1, 'working'), 'sessionId': full(8)})
        sent = self.sent().count(item)
        self.assertEqual(agent.main(['--ws', str(self.bot), 'let-go', 'card-agent', item]), 0)
        self.assertEqual(self.tick(), 'launched')
        self.assertEqual((self.sent().count(item), self.stopped()), (sent + 1, []))

    def test_the_recorded_start_of_a_done_item_is_forgotten(self):
        item = self.start_one()
        self.tick()
        self.assertIn(item, agent.load(self.bot, 'card-agent', 'opened'))
        run.slot_rows(self.lead, 'tracker', 'move', item, 'done')
        self.tick()
        self.assertNotIn(item, agent.load(self.bot, 'card-agent', 'opened'))

    def test_a_gone_holders_claim_stays_when_a_person_opens_its_session_before_the_release(self):
        rec = {'kind': 'env', 'key': 'staging', 'item': self.a, 'copy': claims.copy_of(self.bot), 'session': full(1)}
        self.raw(worker(1, 'failed'))
        rows = runtime.sessions()[0]
        self.raw(worker(1, 'failed'), person(1))
        with mock.patch.object(claims, 'shared', lambda ws: [('x.json', rec)]), mock.patch.object(claims, 'drop') as drop:
            self.assertEqual(outward.free_gone(self.bot, rows)[0], [])
        drop.assert_not_called()

    def records(self, item):
        return (agent.load(self.bot, 'card-agent', 'opened').get(item),
                next((r.get('session') for _, r in claims.shared(self.bot) if r.get('kind') == 'worker' and r.get('item') == item), None))

    def test_every_record_of_a_unit_names_its_last_launch_or_nothing(self):
        cfg = agent.spec(self.bot, 'card-agent')
        for printed, fails, rows, want in ((full(9), False, [worker(9, 'working')], full(9)), (full(9), False, [], full(9)), ('launched', False, [], None), ('launched', True, [], None),
                                           (full(9), True, [worker(1, 'working')], full(1)), (full(9), True, [person(1)], full(1))):
            with self.subTest(printed=printed, fails=fails):
                self.opened(self.a)
                agent.record(self.bot, 'card-agent', self.a, full(1))
                self.raw(worker(1, 'failed'))
                seen = []

                def launch(*a, **k):
                    seen.append(self.records(self.a))
                    self.raw(*rows)
                    return subprocess.CompletedProcess([], int(fails), printed, '')
                fake = types.SimpleNamespace(**{**vars(subprocess), 'run': launch})
                pool = agent.load(self.bot, 'card-agent', 'pool')
                with mock.patch.object(agent, 'subprocess', fake), mock.patch.object(agent, 'last_turn', lambda *a: ''), \
                        mock.patch.object(agent, 'credentials_unproven', lambda ws: []):
                    agent.resumed(self.bot, 'card-agent', cfg, self.a, full(1), pool, time.time())
                self.assertEqual(seen[0], ('', None))
                self.assertEqual(self.records(self.a), (want or '', want if rows else None))

    def after_a_failed_resume(self, first, second):
        for f in agent.kept(self.bot).glob('agent-*'):
            f.unlink()
        self.launched.unlink(missing_ok=True)
        self.opened(self.a)
        (self.top / 'resume-fails').write_text('no such session')
        (self.top / 'prints').write_text(full(7))
        rows = {'working': [worker(1, 'working')], 'failed': [worker(1, 'failed')], 'gone': [], 'unreadable': ['unread']}
        self.raw(worker(1, 'failed'))
        reads, real = [second, first], runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.raw(*rows[reads.pop() if len(reads) > 1 else reads[0]])
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            word, notes = self.recover()
        self.assertEqual(word, 'recovered')
        return '\n'.join(notes), self.launched.read_text().splitlines()

    def test_a_failed_resume_always_says_what_happens_next_whatever_the_next_two_reads_of_the_list_say(self):
        states, fresh = ('working', 'failed', 'gone', 'unreadable'), []
        for first in states:
            for second in states:
                with self.subTest(first=first, second=second):
                    said, launches = self.after_a_failed_resume(first, second)
                    self.assertTrue(said.startswith(f'{self.a}: '), said)
                    if len(launches) > 1:
                        fresh.append((first, second))
                        self.assertIn('a new worker started from its records', said)
                        self.assertEqual(agent.load(self.bot, 'card-agent', agent.PROGRAMS), {f'resume {self.a}': 'no such session'})
                        cfg = agent.spec(self.bot, 'card-agent')
                        (self.top / 'resume-fails').unlink()
                        with mock.patch.object(agent, 'last_turn', lambda *a: ''):
                            agent.resumed(self.bot, 'card-agent', cfg, self.a, full(1), agent.load(self.bot, 'card-agent', 'pool'), time.time())
                        self.assertEqual(agent.load(self.bot, 'card-agent', agent.PROGRAMS),
                                         {} if second != 'working' else {f'resume {self.a}': 'no such session'})
                    elif first not in ('failed', 'gone') and second != 'working':
                        (self.top / 'resume-fails').unlink()
                        self.raw(worker(1, 'failed'))
                        self.recover()
                        self.assertIn(f'{self.a} resume={full(1)}', self.launched.read_text().splitlines()[-1])
                        self.assertEqual(len(self.launched.read_text().splitlines()), 2)
        self.assertEqual(fresh, [(a, b) for a in ('failed', 'gone') for b in ('working', 'failed', 'gone')])

    def test_a_resume_that_fails_twice_parks_the_item_and_tells_a_person(self):
        self.opened(self.a)
        (self.top / 'resume-fails').write_text('')
        reads, real, now = [], runtime.sessions, int(time.time())
        self.raw(worker(1, 'failed'))

        def listed(rt='claude'):
            launches = len(self.launched.read_text().splitlines()) if self.launched.exists() else 0
            if launches > len(reads):
                reads.append(launches)
                self.raw(worker(1, 'working'))
            else:
                self.raw(worker(1, 'failed'))
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            for n in range(9):
                self.recover(now + n * agent.DAY / 3)
        self.assertEqual(len(reads), 2)
        sent = [n for f in agent.kept(self.bot).glob('agent-*.notices') for n in json.loads(f.read_text()).values()]
        self.assertEqual(len(sent), 2, sent)
        self.assertIn('The next tick tries again', sent[0]['text'])
        self.assertIn('its resume failed twice, so it is parked', sent[1]['text'])
        self.assertEqual(agent.load(self.bot, 'card-agent', 'waits'), {self.a: f'failed:{self.a}'})
        self.assertIn('; the launch program failed with exit 1 and said nothing', sent[0]['research'])

    def test_a_resume_that_printed_no_id_is_not_resumed_again_beside_a_person(self):
        self.opened(self.a)
        (self.top / 'prints').write_text('launched\n')
        self.raw(worker(1, 'failed'), person(9))
        self.recover()
        self.assertEqual(len(self.launched.read_text().splitlines()), 1)
        self.raw(person(5))
        self.recover()
        agent.tick(self.bot, 'card-agent')
        self.assertEqual(sum(l.startswith(self.a) for l in self.launched.read_text().splitlines()), 1)

    def test_a_worker_held_back_by_a_controller_start_is_resumed_by_a_tick_without_a_controller(self):
        for blocked in ([worker(1, 'failed'), person(1)], ['unread']):
            with self.subTest(blocked):
                for f in agent.kept(self.bot).glob('agent-*'):
                    f.unlink()
                self.launched.unlink(missing_ok=True)
                self.opened(self.a)
                run.slot_rows(self.lead, 'tracker', 'move', self.a, 'in', 'progress')
                self.raw(*blocked)
                self.recover()
                self.raw(worker(1, 'failed'))
                agent.tick(self.bot, 'card-agent')
                self.assertIn(f'{self.a} resume={full(1)}', self.launched.read_text())

    def test_the_command_in_each_notice_settles_what_the_notice_is_about(self):
        self.stopper()
        cfg, now, item = agent.spec(self.bot, 'card-agent'), time.time(), self.a
        cleared = {**worker(1, 'working'), 'sessionId': full(8)}
        stop = lambda: agent.let_go(self.bot, 'card-agent', cfg, [item], now)
        for old in ('launched', full(1)):
            for name, act in (('stop', stop), ('recover', lambda: self.recover()),
                              ('next', lambda: agent.start(self.bot, cfg, {}, item, now)),
                              ('prompt', lambda: agent.prompts(self.bot, 'card-agent', cfg, {item: 'x'}, {}, now)),
                              ('ended', lambda: (agent.settle(self.bot, 'card-agent', cfg, {}, now), stop()))):
                if (name, old) == ('prompt', 'launched'):
                    continue
                with self.subTest(act=name, old=old):
                    for f in agent.kept(self.bot).glob('agent-*'):
                        f.unlink()
                    self.opened(item)
                    agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({item: {'session': old}}))
                    self.raw(cleared, person(9))
                    act()
                    said = [n['research'].split('`')[1] for f in agent.kept(self.bot).glob('agent-*.notices')
                            for n in json.loads(f.read_text()).values() if 'command in the research line' in n['text'] or agent.UNSURE in n['text']]
                    self.assertEqual(len(said), 1)
                    self.assertEqual(agent.main(shlex.split(said[0])[3:]), 0, said)
                    self.assertFalse(agent.begun(self.bot, 'card-agent', item))

    def test_a_replaced_session_that_works_again_is_named_with_the_command_that_stops_it(self):
        self.opened(self.a)
        (self.top / 'prints').write_text(full(9))
        self.raw(worker(1, 'failed'))
        real = runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.raw(worker(1, 'working'), worker(9, 'working'))
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            self.recover()
        said = [n['research'].split('`')[1] for f in agent.kept(self.bot).glob('agent-*.notices') for n in json.loads(f.read_text()).values()]
        self.assertEqual((said, self.stopped()), ([f'claude stop {full(1)[:8]}'], []))
        subprocess.run(said[0].split(), check=True)
        self.assertEqual(self.stopped(), [full(1)[:8]])

    def after_a_resume(self, prints, *rows):
        for f in agent.kept(self.bot).glob('agent-*'):
            f.unlink()
        self.launched.unlink(missing_ok=True)
        self.opened(self.a)
        (self.top / 'prints').write_text(prints)
        self.raw(worker(1, 'failed'))
        real = runtime.sessions

        def listed(rt='claude'):
            if self.launched.exists():
                self.raw(*rows)
            return real(rt)
        with mock.patch.object(runtime, 'sessions', listed):
            notes = self.recover()[1]
        return notes, [(n['text'], n['research']) for f in agent.kept(self.bot).glob('agent-*.notices') for n in json.loads(f.read_text()).values()]

    def test_no_stop_line_names_the_id_the_resumed_worker_goes_on_under(self):
        cleared = {**worker(1, 'working', pid=3), 'sessionId': full(8)}
        for prints, rows in ((full(1)[:8], [cleared]), ('launched', [cleared]), (full(8), [cleared]),
                             (full(1), [worker(1, 'stopped', pid=3)]), (full(8), [worker(1, 'idle', pid=3), cleared])):
            with self.subTest(prints=prints, rows=rows):
                notes, told = self.after_a_resume(prints, *rows)
                self.assertEqual((len(told), self.stopped()), (1, []), notes)
                self.assertNotIn('claude stop', str(told))
                self.assertIn('no command is given', told[0][0])
                self.assertNotIn('let-go', told[0][1])
        told = self.after_a_resume(full(9), cleared, worker(9, 'busy', pid=4))[1]
        self.assertIn(f'`claude stop {full(1)[:8]}`', told[0][1])

    def test_a_replaced_session_that_was_not_stopped_is_told_with_what_the_stop_answered(self):
        rows = worker(1, 'idle', pid=3), worker(9, 'busy', pid=4)
        with mock.patch.object(runtime, 'stop', lambda *a: (False, 'claude stop failed: no answer')):
            notes, told = self.after_a_resume(full(9), *rows)
        self.assertNotIn('was stopped', str(notes))
        self.assertIn('claude stop failed: no answer', str(notes))
        self.assertIn('claude stop failed: no answer', told[0][0])
        self.assertIn(f'`claude stop {full(1)[:8]}`', told[0][1])
        notes, told = self.after_a_resume(full(9), *rows)
        self.assertIn('the replaced session was stopped', str(notes))
        self.assertEqual((told, self.stopped()), ([], [full(1)[:8]]))

    def test_a_claim_is_not_released_while_a_person_has_its_holders_session_open(self):
        rec = {'kind': 'env', 'key': 'staging', 'item': self.a, 'copy': claims.copy_of(self.bot), 'session': full(1)}
        for want, rows in (('unclear', [worker(1, 'failed'), person(1)]), ('unclear', [person(1)]), ('gone', [worker(1, 'failed'), person(9)]),
                           ('live', [worker(1, 'working'), person(9)])):
            self.raw(*rows)
            self.assertEqual(claims.holder_state(self.bot, rec, runtime.sessions()[0], []), want)


class AnyList(StandIn):
    CASES = int(os.environ.get('TRAMPO_LIST_CASES') or 300)

    def setUp(self):
        super().setUp()
        self.yaml = self.bot / 'agents/card-agent.yaml'
        self.yaml.write_text(self.yaml.read_text().replace('cap: 1', 'cap: 2') + 'stop: agents/stop.sh\n')
        (self.bot / 'agents/stop.sh').write_text('')
        self.reads, self.last, self.acts = [], [], []
        self.recorded = {self.items[0]: full(1), self.items[1]: full(2)}
        self.mine = [{'id': i, 'state': 'in progress'} for i in self.items]

        def call(verb, *args):
            if verb == 'agents':
                self.last = self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]
                return json.dumps(self.last), ''
            if verb == 'stop':
                self.acts.append(('stop', args[0], self.last))
            return '', ''

        def program(cmd, *a, env=None, **k):
            if not str(cmd[0]).startswith(str(self.bot / 'agents')):
                return subprocess.run(cmd, *a, env=env, **k)
            self.acts.append((Path(cmd[0]).stem, (env or {}).get('TRAMPO_RESUME') or self.recorded[cmd[-1]], self.last))
            code, printed = self.launch(cmd[-1]) if cmd[0].endswith('launch.sh') else (0, '')
            return subprocess.CompletedProcess(cmd, code, printed, '')
        for where, name, what in (
                (runtime, 'call', call), (agent, 'subprocess', types.SimpleNamespace(**{**vars(subprocess), 'run': program})), (agent, 'tell', lambda *a, **k: True),
                (agent, 'diary', lambda *a, **k: self.top / 'day'), (agent, 'credentials_unproven', lambda ws: []),
                (agent, 'bound_tree', lambda *a: None), (agent.records, 'write', lambda *a: []),
                (claims, 'update', lambda *a, **k: None), (claims, 'shared', lambda ws: self.held), (outward, 'undelivered', lambda *a: False),
                (outward, 'unlock', lambda *a: None), (claims, 'drop', self.dropped), (claims, 'copy_of', lambda ws: 'here')):
            patch = mock.patch.object(where, name, what)
            patch.start()
            self.addCleanup(patch.stop)

    def launch(self, item):
        return int(self.rnd.random() > .7), full(7)

    def dropped(self, ws, names, message):
        self.acts += [('release', rec['session'], self.last) for name, rec in self.held if name in names]

    def some_row(self, plain):
        n, state = self.rnd.randint(1, 4), self.rnd.choice(('working', *runtime.LIVE, *runtime.ENDED))
        row = worker(n, state, name=self.rnd.choice(('card-agent', 'me', self.items[0])), startedAt=self.rnd.randint(1, 9))
        if plain:
            return row
        row.update(self.rnd.choice(({}, {'pid': 3, 'status': 'idle'}, {'state': 'paused'}, {'kind': 'cloud'}, {'sessionId': full(8)})))
        odd = self.rnd.random()
        if odd < .4:
            return person(n, status=self.rnd.choice(('busy', 'waiting')))
        if odd < .45:
            row.pop(self.rnd.choice(sorted(row)))
        return row

    def run_one(self, reads):
        self.reads, self.acts, now = list(reads), [], time.time()
        self.held = [(f'{n}.json', {'kind': 'env', 'key': f'e{n}', 'item': i, 'copy': 'here', 'session': s})
                     for n, (i, s) in enumerate(self.recorded.items())]
        for f in agent.kept(self.bot).glob('agent-*'):
            f.unlink()
        for suffix, value in (('pool', dict.fromkeys(self.recorded, agent.stamp(now))),
                              ('launched', dict.fromkeys(self.recorded, agent.stamp(now))), ('opened', self.recorded),
                              ('sessions', {i: {'session': s} for i, s in self.recorded.items()})):
            agent.mark(self.bot, 'card-agent', suffix, json.dumps(value))
        cfg, part = agent.spec(self.bot, 'card-agent'), self.rnd.randrange(5)
        if part == 0:
            agent.recover(self.bot, 'card-agent', now, self.mine)
        elif part == 1:
            agent.prompts(self.bot, 'card-agent', cfg, agent.load(self.bot, 'card-agent', 'pool'), {}, now)
        elif part == 2:
            outward.free_gone(self.bot, agent.listed(self.bot)[0])
        elif part == 3:
            agent.let_go(self.bot, 'card-agent', cfg, list(self.recorded), now)
        else:
            agent.start(self.bot, cfg, {}, self.items[0], now)
        return part, [(verb, session) for verb, session, _ in self.acts]

    def test_no_act_names_a_session_that_has_a_persons_row_or_that_no_start_recorded(self):
        self.rnd, done, acted = random.Random(211), 0, set()
        for _ in range(self.CASES):
            self.recorded = {i: self.rnd.choice((full(n), full(n), full(n)[:8], 'launched', '', ' ', 'deadbeef', f' {full(n)}'))
                             for n, i in enumerate(self.items[:2], 1)}
            first = [self.some_row(False) for _ in range(self.rnd.randint(0, 4))] if self.rnd.random() < .4 else [
                *(worker(n, self.rnd.choice(('waiting', 'failed'))) for n in (1, 2)), *(person(n) for n in (1, 2, 9) if self.rnd.random() < .3)]
            reads = [first] + [[{**r, 'state': self.rnd.choice(('working', 'waiting', 'failed', 'done'))} if 'state' in r and self.rnd.random() < .5
                                else r for r in first] if self.rnd.random() < .5 else
                               [self.some_row(False) for _ in range(self.rnd.randint(0, 4))] for _ in range(self.rnd.randint(0, 3))]
            part, acts = self.run_one(reads)
            acted |= {part} if acts else set()
            for verb, session, rows in self.acts:
                done += 1
                people = [r['sessionId'] for r in rows if r.get('kind') == 'interactive']
                if not runtime.is_id(session):
                    self.assertFalse([r for r in rows if r.get('kind') != 'background'], (verb, session, rows))
                    continue
                self.assertTrue(any(session.startswith(s[:8]) for s in self.recorded.values() if s.strip()), (verb, session, rows))
                self.assertFalse([p for p in people if p.startswith(session[:8])], (verb, session, rows))
                if len(session) < 36:
                    self.assertTrue([r for r in rows if session in (r.get('id'), str(r.get('sessionId'))[:8])], (verb, session, rows))
                if part == 1 and verb == 'stop':
                    self.assertEqual([r['state'] for r in rows if r.get('id') == session], ['waiting'])
        self.assertGreater(done, self.CASES // 5)
        self.assertEqual(acted, set(range(5)))

    def test_no_controller_start_acts_on_a_unit_while_a_person_has_the_session_its_last_launch_opened(self):
        self.rnd, acts = random.Random(213), 0
        item = self.items[0]
        for case in range(self.CASES):
            opened, self.recorded, self.acts, self.held = [full(1)], {item: full(1)}, [], []

            def launch(unit):
                nonlocal acts
                shown = {s['sessionId'] for s in self.last if s['kind'] == 'interactive'}
                self.assertNotIn(opened[-1], shown, (case, opened, self.last))
                acts += 1
                if self.rnd.random() < .7:
                    opened.append(full(len(opened) + 20))
                code = int(self.rnd.random() < .3)
                return code, opened[-1] if self.rnd.random() < .4 else opened[-1][:8] if self.rnd.random() < .3 else 'launched'
            self.launch = launch
            for f in agent.kept(self.bot).glob('agent-*'):
                f.unlink()
            for suffix, value in (('sessions', {item: {'session': full(1)}}), ('pool', {item: agent.stamp(time.time())})):
                agent.mark(self.bot, 'card-agent', suffix, json.dumps(value))
            for controller in self.rnd.choices(('c1', 'c2', 'c3', None), k=4):
                rows = lambda: [person(int(s[:8], 16)) if self.rnd.random() < .5 else
                                worker(int(s[:8], 16), self.rnd.choice(('failed', 'failed', 'working', 'done'))) for s in opened[-2:]]
                self.reads = [rows()] if self.rnd.random() < .9 else [[{}]]
                if controller:
                    agent.recover(self.bot, 'card-agent', None, self.mine)
                pool = agent.load(self.bot, 'card-agent', 'pool')
                if item not in pool and agent.start(self.bot, agent.spec(self.bot, 'card-agent'), pool, item, time.time())[0]:
                    agent.mark(self.bot, 'card-agent', 'pool', json.dumps(pool))
        self.assertGreater(acts, self.CASES // 3)

    def test_with_no_person_in_the_list_each_reader_answers_as_it_did_before(self):
        self.rnd = random.Random(212)
        for _ in range(self.CASES):
            rows = list({r['sessionId']: r for r in (self.some_row(True) for _ in range(self.rnd.randint(0, 4)))}.values())
            rows = [r for r in rows if r['state'] != 'working']
            state = {r['sessionId'][:8]: r['state'] for r in rows}
            part, acts = self.run_one([rows])
            for item, session in self.recorded.items():
                was = state.get(session[:8])
                mine = [verb for verb, s in acts if s[:8] == session[:8]]
                want = {0: ['launch'] * (was not in (*runtime.LIVE, 'done')), 1: ['stop'] * (was == 'waiting'),
                        2: ['release'] * (was not in runtime.LIVE), 3: ['stop'], 4: ['launch'] * (item == self.items[0])}[part]
                self.assertEqual(sorted(set(mine)), want, (part, rows, acts))


if __name__ == '__main__':
    unittest.main()
