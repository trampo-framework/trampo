#!/usr/bin/env python3
import contextlib
import fcntl
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import colours  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import hooks  # noqa: E402
import run  # noqa: E402
import runtime  # noqa: E402
import review_agent  # noqa: E402
from test_agent import FindingsAgentWorld, ReviewAgentWorld  # noqa: E402
from test_sessions import StandIn, full, person, worker  # noqa: E402

LOOP = HERE.parent.parent / 'modules/mode-agents/loop/agent-loop.sh'
SLEEP = 'sleep 300'
UNSURE = ('W-1: nobody can tell if its worker still runs, so no second one starts. Check the session list. If it is gone, run the let-go '
          'command that `questions card-agent` shows.')


class Killed(BaseException):
    pass


class Restart(StandIn):
    def setUp(self):
        super().setUp()
        fake = self.fake / 'bin' / 'claude'
        fake.write_text(fake.read_text().replace('\n', f'\n[ "$1" = agents ] && [ -f {self.top}/hang-list ] && {{ touch {self.top}/inside; {SLEEP}; }}\n', 1))
        (self.bot / 'agents/launch.sh').write_text(
            f'#!/bin/sh\n[ "$1" = -- ] && shift\necho "$1 resume=${{TRAMPO_RESUME:-}}" >> {self.top}/launched\n'
            f'[ -f {self.top}/hang ] && {{ touch {self.top}/inside; {SLEEP}; }}\n'
            f'[ -f {self.top}/no-start ] && exit 1\n'
            f'n=$(($(wc -l < {self.top}/launched)))\n{SLEEP} > /dev/null 2>&1 &\necho $! >> {self.top}/pids\n'
            f'id=$(printf %08x $n)\n'
            f'printf \'[{{"id":"%s","sessionId":"%s-0000-4000-8000-0000000000a1","name":"w","state":"working","kind":"background","pid":%s}}]\' $id $id $! '
            f'> {self.fake}/list.json\n'
            f'cat {self.top}/prints 2>/dev/null || echo "Background session $id started"\n')
        self.env = {k: v for k, v in os.environ.items() if k not in ('TRAMPO_CONTROLLER', 'TRAMPO_SESSION_ID', 'CLAUDE_CODE_SESSION_ID')}

    def workers(self):
        f = self.top / 'pids'
        return [int(p) for p in f.read_text().split()] if f.exists() else []

    def tearDown(self):
        for pid in self.workers():
            self.kill(pid)
        super().tearDown()

    def kill(self, pid):
        said = subprocess.run(['ps', '-o', 'args=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
        if said == SLEEP:
            os.kill(pid, signal.SIGKILL)
            until = time.time() + 10
            while self.stat(pid) not in ('', 'Z') and time.time() < until:
                time.sleep(0.02)

    def stat(self, pid):
        return subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()[:1]

    def begin(self, ws=None, name='card-agent', **env):
        return subprocess.Popen([str(LOOP), str(ws or self.bot), 'run', name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                env={**self.env, **env}, start_new_session=True)

    def timer(self, ws=None, name='card-agent', **env):
        p = self.begin(ws, name, **env)
        said = p.communicate(timeout=120)[0]
        self.assertEqual(p.returncode, 0, said)
        return said

    def killed_hard(self, at, ws=None, name='card-agent'):
        (self.top / at).touch()
        p = self.begin(ws, name)
        until = time.time() + 60
        while not (self.top / 'inside').exists():
            self.assertLess(time.time(), until)
            time.sleep(0.02)
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        (self.top / at).unlink()
        (self.top / 'inside').unlink()

    def launches(self):
        return self.launched.read_text().splitlines() if self.launched.exists() else []

    def notices(self, words):
        return [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if words in n['text']]

    def row(self, n=1, **more):
        self.raw({'id': full(n)[:8], 'sessionId': full(n), 'name': 'w', 'kind': 'background', **more})

    def recorded_as(self, **more):
        held = agent.load(self.bot, 'card-agent', 'sessions')
        agent.mark(self.bot, 'card-agent', 'sessions', json.dumps({u: {**r, **more} for u, r in held.items()}))

    def capped(self, n):
        yaml = self.bot / 'agents/card-agent.yaml'
        yaml.write_text(re.sub('cap: .*', f'cap: {n}', yaml.read_text()))

    def let_go(self):
        self.assertEqual(agent.main(['--ws', str(self.bot), 'let-go', 'card-agent', self.items[0]]), 0)


class Tick(Restart):
    def test_a_tick_killed_while_it_starts_a_worker_leaves_the_next_one_free_and_starts_no_second_worker(self):
        self.killed_hard('hang')
        self.assertIn(UNSURE, self.timer())
        self.timer()
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(len(self.notices(UNSURE)), 1)
        self.let_go()
        self.assertIn('worker started', self.timer())
        self.assertEqual(len(self.launches()), 2)

    def test_a_tick_killed_beside_a_living_worker_leaves_the_next_one_free(self):
        self.timer()
        self.killed_hard('hang-list')
        self.timer()
        self.assertEqual(agent.mark(self.bot, 'card-agent', 'last').read_text(), 'capped')
        self.assertEqual(len(self.launches()), 1)

    def test_an_older_lock_folder_stops_the_agent_until_a_person_removes_it_and_is_told_once(self):
        old = agent.mark(self.bot, 'card-agent', 'lock')
        old.mkdir(parents=True)
        for _ in range(2):
            said = self.timer()
            self.assertIn(f'then type `rmdir {old.resolve()}`', said)
            self.assertIn('`ps -A -ww -o args`', said)
        self.assertEqual((self.launches(), len(self.notices('the lock folder of version 0.24.0'))), ([], 1))
        old.rmdir()
        self.assertIn('worker started', self.timer())
        old.mkdir()
        self.timer()
        self.assertEqual(len(self.notices('the lock folder of version 0.24.0')), 2)

    def test_a_lock_file_that_is_no_plain_file_starts_nothing_and_is_told_and_what_a_link_names_stays_as_it_is(self):
        lock, other = agent.mark(self.bot, 'card-agent', 'ticking'), self.top / 'other'
        for n, how in enumerate(testenv.PLANTS, 1):
            with self.subTest(how):
                testenv.plant(lock, how, other)
                if how in ('a link', 'a hard link'):
                    other.write_text('kept')
                self.assertIn('its lock file cannot be used', self.timer())
                self.assertEqual(self.launches(), [])
                self.assertGreaterEqual(len(self.notices('its lock file cannot be used')), 1)
                self.assertEqual(other.read_text() if other.exists() else 'kept', 'kept')
        self.assertEqual(len(self.notices('its lock file cannot be used')), 1)

    def test_a_disk_without_locks_starts_nothing(self):
        locks = types.SimpleNamespace(**{**vars(fcntl), 'flock': mock.Mock(side_effect=OSError(45, 'not supported'))})
        with mock.patch.object(agent, 'fcntl', locks):
            for _ in range(2):
                agent.main(['--ws', str(self.bot), 'run', 'card-agent'])
        self.assertEqual((self.launches(), len(self.notices('its lock file cannot be used'))), ([], 1))

    def test_a_recovery_by_hand_waits_for_the_lock_and_a_trial_run_does_not(self):
        out = io.StringIO()
        with agent.alone(self.bot, 'card-agent'), agent.alone(self.watch, 'agents-monitor'), contextlib.redirect_stdout(out):
            agent.main(['--ws', str(self.bot), 'recover', 'card-agent'])
            agent.main(['--ws', str(self.watch), 'monitor', 'agents-monitor', '--dry-run'])
        self.assertIn('card-agent: another tick of it is running', out.getvalue())
        self.assertIn('would tell', out.getvalue())


class Worker(Restart):
    def die(self, n=1, **row):
        self.kill(self.workers()[-1])
        self.row(n, **(row or {'state': 'failed'}))

    def test_a_killed_worker_is_resumed_once_also_by_two_ticks_at_the_same_moment(self):
        self.timer()
        self.die()
        for p in [self.begin(), self.begin()]:
            said = p.communicate(timeout=120)[0]
            self.assertEqual(p.returncode, 0, said)
        self.timer()
        item = self.items[0]
        self.assertEqual(self.launches(), [f'{item} resume=', f'{item} resume={full(1)}'])

    def test_a_worker_that_dies_again_parks_its_item_until_a_person_lets_it_go(self):
        self.timer()
        self.die()
        self.timer()
        self.die(2)
        for _ in range(3):
            self.timer()
        self.assertEqual(len(self.launches()), 2)
        self.assertEqual(len(self.notices('died again after it was resumed once, so it is parked')), 1)
        printed = next(n['research'].split('`')[1] for n in agent.load(self.bot, 'card-agent', 'notices').values() if 'parked' in n['text'])
        self.assertEqual(subprocess.run(['/bin/sh', '-c', printed], cwd='/', env=self.env, capture_output=True).returncode, 0, printed)
        self.assertIn('worker started', self.timer())
        self.assertEqual(self.launches()[2:], [f'{self.items[0]} resume='])
        self.die(3)
        self.timer()
        self.assertEqual(self.launches()[3:], [f'{self.items[0]} resume={full(3)}'])

    def test_a_dead_worker_that_left_its_word_is_not_resumed(self):
        self.timer()
        agent.say(self.bot, 'card-agent', 'handover', self.items[0])
        self.die()
        self.timer()
        self.assertFalse([l for l in self.launches() if not l.endswith('resume=')])

    def taken(self, how):
        item = self.items[0]
        if how == 'red':
            colours.write(self.bot, item, 'in', 'red', 'person', 'r1')
        elif how in ('done', 'in review'):
            run.slot_rows(self.lead, 'tracker', 'move', item, *how.split())
        else:
            run.slot_rows(self.lead, 'tracker', 'assign', item, 'Robin Vale')

    def test_a_dead_or_parked_item_a_person_took_over_starts_nothing_and_frees_its_place_with_one_line(self):
        for how in ('red', 'done', 'in review', 'reassigned'):
            for deaths in (1, 2):
                with self.subTest(how=how, deaths=deaths):
                    self.tearDown()
                    self.setUp()
                    (self.bot / 'agents/stop.sh').write_text('#!/bin/sh\nexit 1\n')
                    self.timer()
                    self.die()
                    if deaths == 2:
                        self.timer()
                        self.die(2)
                        self.timer()
                        self.assertIn(self.items[0], agent.load(self.bot, 'card-agent', 'waits'))
                    had, told = len(self.launches()), len(self.notices(self.items[0]))
                    self.taken(how)
                    for _ in range(2):
                        self.timer()
                    self.assertEqual(self.launches()[had:], [f'{self.items[1]} resume='])
                    self.assertEqual(len(self.notices(self.items[0])), told + 1)
                    self.assertIn({'red': 'Red', 'reassigned': 'no longer listed for this agent'}.get(how, f'the item is {how} now'), self.notices(self.items[0])[-1])
                    self.assertNotIn(self.items[0], {**agent.load(self.bot, 'card-agent', 'waits'), **agent.load(self.bot, 'card-agent', 'pool')})

    def test_a_dead_worker_waits_for_the_agents_hours_and_for_the_end_of_a_pause(self):
        self.timer()
        self.die()
        with mock.patch.object(agent.hours, 'open_now', lambda ws, key, now=None: key != 'agent_hours'):
            agent.tick(self.bot, 'card-agent')
        agent.mark(self.bot, 'card-agent', 'pause', 'x')
        self.assertEqual(agent.recover(self.bot, 'card-agent')[0], 'paused')
        self.assertEqual((len(self.launches()), list(agent.load(self.bot, 'card-agent', 'pool'))), (1, self.items[:1]))
        agent.mark(self.bot, 'card-agent', 'pause').unlink()
        self.timer()
        self.assertEqual(len(self.launches()), 2)

    def test_a_dead_worker_is_resumed_only_where_its_place_is_under_the_cap(self):
        for cap, resumed in ((0, 0), (1, 1), (2, 2)):
            with self.subTest(cap):
                self.tearDown()
                self.setUp()
                self.capped(2)
                self.timer()
                for pid in self.workers():
                    self.kill(pid)
                self.raw(worker(1, 'failed'), worker(2, 'failed'))
                self.capped(cap)
                for _ in range(1 if cap == 2 else 2):
                    self.timer()
                self.assertEqual(self.launches()[2:], [f'{i} resume={full(n)}' for n, i in enumerate(self.items[:resumed], 1)])
                self.assertEqual((sorted(agent.load(self.bot, 'card-agent', 'pool')), agent.load(self.bot, 'card-agent', 'waits')), (self.items[:2], {}))

    def test_a_parked_item_a_person_moves_back_to_open_starts_afresh(self):
        self.timer()
        self.die()
        self.timer()
        self.die(2)
        self.timer()
        run.slot_rows(self.lead, 'tracker', 'move', self.items[0], 'open')
        self.timer()
        self.assertEqual(self.launches()[2:], [f'{self.items[0]} resume='])

    def test_the_worker_after_an_answer_starts_with_a_clean_slate(self):
        self.timer()
        self.die()
        self.timer()
        q = self.bot / 'q.md'
        q.write_text('Which format?\n a) csv\n b) json\n')
        key = run.slot_rows(self.bot, 'ask', 'ask', self.items[0], str(q))[0]['key']
        agent.wait(self.bot, 'card-agent', self.items[0], key)
        self.die(2, state='done')
        self.timer()
        run.slot_rows(self.lead, 'ask', 'sim-answer', key, 'a')
        self.assertIn('worker started', self.timer())
        self.die(3)
        self.timer()
        self.assertEqual(self.launches()[-1], f'{self.items[0]} resume={full(3)}')

    def test_a_mark_an_earlier_version_left_for_its_recovery_is_dropped(self):
        agent.mark(self.bot, 'card-agent', 'retry', json.dumps({'W-9': 'recover'}))
        self.timer()
        self.assertEqual(agent.load(self.bot, 'card-agent', 'retry'), {})

    def test_an_item_is_parked_only_once_a_person_was_told(self):
        self.timer()
        self.die()
        self.timer()
        self.die(2)
        slot = self.bot / 'slots/ask'
        slot.rename(slot.with_suffix('.away'))
        self.timer()
        self.assertEqual(agent.load(self.bot, 'card-agent', 'waits'), {})
        slot.with_suffix('.away').rename(slot)
        self.timer()
        self.assertEqual((list(agent.load(self.bot, 'card-agent', 'waits')), len(self.launches())), (self.items[:1], 2))

    def test_an_earlier_worker_that_runs_again_beside_the_later_one_is_told_once_with_both_and_nothing_starts(self):
        self.timer()
        self.die()
        self.timer()
        later, old = self.workers()[-1], subprocess.Popen(SLEEP.split())
        try:
            self.raw(worker(1, 'working', pid=old.pid), worker(2, 'working', pid=later))
            self.timer()
            self.raw(worker(1, 'working', pid=old.pid), worker(2, 'failed'))
            self.timer()
        finally:
            old.kill()
            old.wait()
        self.assertEqual((len(self.launches()), len(self.notices('runs again beside the later one'))), (2, 1))
        told = str(agent.load(self.bot, 'card-agent', 'notices'))
        for n in (1, 2):
            self.assertIn(f'claude stop {full(n)[:8]}', told)
        self.recorded_as(session=None)
        agent.mark(self.bot, 'card-agent', 'opened', '{}')
        with mock.patch.object(runtime, 'lives', lambda *a: True):
            said = agent.recovery_plan(self.bot, 'card-agent')[self.items[0]]
        self.assertEqual(said[0], 'two')
        self.assertNotIn('stop unknown', said[1])
        self.assertIn('the session list has to show which it is', said[1])
        self.recorded_as(session=full(2))
        self.raw(worker(1, 'working', pid=old.pid), worker(2, 'working', pid=later))
        self.timer()
        self.assertEqual(agent.recovery_plan(self.bot, 'card-agent')[self.items[0]][0], 'live')


class Transcripts:
    def said(self, at, kind='text', **more):
        return {'type': 'assistant', 'timestamp': agent.stamp(at), 'message': {'content': [{'type': kind}]}, **more}

    def limit(self, at, reset):
        return self.said(at, isApiErrorMessage=True, error='rate_limit', quotaLimits={'resetsAt': int(reset)})

    def talk(self, n, *lines):
        f = Path(self.tmp.name) / f'{full(n)}.jsonl'
        f.write_text(''.join(json.dumps(line) + '\n' for line in lines))
        common.pin_transcript(full(n), str(f))
        return f


class Limit(Transcripts, Restart):
    STATES = 'blocked', 'done', 'failed', 'working'

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(agent, 'SETTLE_SECONDS', 0)
        patch.start()
        self.addCleanup(patch.stop)
        self.t = int(time.time())

    def again(self):
        self.tearDown()
        self.setUp()

    def go(self):
        return agent.tick(self.bot, 'card-agent')[1]

    def halt(self, n, *lines, state='blocked'):
        self.kill(self.workers()[-1])
        self.talk(n, *lines)
        held = json.loads((self.fake / 'list.json').read_text())
        self.row(n, state=state, **({'pid': held[0]['pid']} if state == 'working' and held else {}))

    def stopped(self, *lines, state='blocked'):
        self.go()
        self.capped(3)
        self.halt(1, self.said(self.t - 7200, 'tool_use'), *lines, state=state)

    def pending(self, **more):
        self.stopped(self.limit(self.t - 60, self.t + 900), **more)

    def over(self, **more):
        self.stopped(self.limit(self.t - 3600, self.t - 60), **more)

    def said_by(self, verb):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            agent.main(['--ws', str(self.bot), verb, 'card-agent'])
        return out.getvalue()

    def pool(self):
        return sorted(agent.load(self.bot, 'card-agent', 'pool'))

    def waits(self):
        return agent.load(self.bot, 'card-agent', 'waits')

    def test_the_hooks_pin_the_transcript_of_an_agents_worker(self):
        for step in ('gate', 'touch'):
            with self.subTest(step):
                f = Path(self.tmp.name) / f'{step}.jsonl'
                f.write_text(json.dumps(self.limit(self.t - 60, self.t + 900)) + '\n')
                call = {'session_id': f'{step}-1', 'transcript_path': str(f), 'cwd': str(self.bot), 'tool_name': 'Read', 'prompt': 'go on',
                        'tool_input': {'file_path': str(self.bot / 'workspace.yaml')}}
                subprocess.run([sys.executable, '-B', hooks.__file__, step], input=json.dumps(call), text=True, capture_output=True, cwd=self.bot,
                               env={**self.env, 'TRAMPO_AGENT': 'card-agent', 'TRAMPO_WORKER': '1'})
                self.assertEqual(common.limit_stop(f'{step}-1'), (self.t - 60, self.t + 900, 1))

    def test_until_the_reset_the_worker_keeps_its_place_and_nothing_starts_and_nobody_is_told(self):
        for state in self.STATES:
            with self.subTest(state):
                self.again()
                self.pending(state=state)
                for _ in range(2):
                    notes = self.go()
                    self.assertEqual([n for n in notes if agent.stamp(self.t + 900) in n], notes)
                    self.assertEqual(len(notes), 1)
                self.assertEqual((self.launches()[1:], self.pool(), self.waits()), ([], self.items[:1], {}))
                self.assertEqual([self.states()[i] for i in self.items], ['in progress', 'open', 'open'])
                self.assertEqual(self.notices(''), [])

    def test_the_monitor_calls_a_worker_stuck_only_when_its_reset_is_long_past(self):
        (self.bot / 'agents/agents-monitor.yaml').write_text('kind: monitor\nwatches:\n  - card-agent\nstuck_hours: 8\n')
        for reset, stuck in ((self.t + 86400, False), (self.t - 60, True)):
            with self.subTest(stuck=stuck):
                self.go()
                self.talk(1, self.limit(self.t - 120, reset))
                found = agent.findings(self.bot, 'agents-monitor', self.t + 9 * 3600, fetch=False)
                self.assertEqual(f'stuck:{self.items[0]}' in [key for _, _, key in found], stuck)

    def test_a_dead_worker_beside_a_limit_waits_for_the_reset_too(self):
        self.capped(2)
        self.go()
        self.talk(1, self.limit(self.t - 60, self.t + 900))
        for pid in self.workers():
            self.kill(pid)
        self.raw(worker(1, 'blocked'), worker(2, 'failed'))
        self.go()
        self.assertEqual((len(self.launches()), self.pool()), (2, self.items[:2]))
        self.talk(1, self.limit(self.t - 60, self.t + 900), {'type': 'user'})
        self.go()
        self.assertEqual(self.launches()[2:], [f'{self.items[1]} resume={full(2)}'])

    def test_after_the_reset_the_worker_goes_on_in_its_conversation_and_new_items_start(self):
        for state in self.STATES:
            with self.subTest(state):
                self.again()
                self.over(state=state)
                self.go()
                first, *others = self.launches()[1:]
                self.assertEqual(first, f'{self.items[0]} resume={full(1)}')
                self.assertEqual(others, [f'{i} resume=' for i in self.items[1:]])
                self.assertEqual(self.notices(''), [])

    def test_the_pause_of_everything_holds_a_worker_whose_limit_has_reset_until_it_ends(self):
        self.addCleanup(run.pause_file().unlink, missing_ok=True)
        self.over()
        agent.pause_all(self.bot, 'pause')
        for verb in 'run', 'recover':
            self.assertIn('paused', self.said_by(verb))
        self.assertEqual((self.launches()[1:], self.pool()), ([], self.items[:1]))
        agent.pause_all(self.bot, 'resume')
        self.said_by('run')
        self.assertEqual(self.launches()[1], f'{self.items[0]} resume={full(1)}')

    def test_going_on_after_a_limit_leaves_the_one_resume_after_a_death(self):
        self.over()
        self.capped(1)
        self.go()
        self.halt(2, self.said(self.t, 'tool_use'), state='failed')
        self.go()
        self.assertEqual(self.launches()[1:], [f'{self.items[0]} resume={full(n)}' for n in (1, 2)])
        self.halt(3, self.said(self.t, 'tool_use'), self.limit(self.t - 50, self.t - 40))
        self.go()
        self.assertEqual(self.launches()[3:], [f'{self.items[0]} resume={full(3)}'])
        self.halt(4, self.said(self.t, 'tool_use'), state='failed')
        self.go()
        self.assertEqual((len(self.launches()), len(self.notices('died again'))), (4, 1))

    def test_three_limits_in_a_row_park_the_item_after_the_last_reset_also_over_new_transcripts(self):
        for work, history in ((False, False), (False, True), (True, False)):
            with self.subTest(work=work, history=history):
                self.again()
                ends = [self.limit(self.t - 900 + n, self.t - 800 + n) for n in range(3)]
                self.stopped(ends[0])
                self.capped(1)
                self.go()
                self.halt(2, *ends[:history], *[self.said(self.t - 850, 'tool_use')] * work, ends[1])
                self.go()
                self.halt(3, *(ends[:2] if history else []), self.limit(self.t - 9, self.t + 900))
                self.capped(3)
                self.go()
                self.assertEqual((len(self.launches()), self.pool(), self.waits(), self.notices('')), (3, self.items[:1], {}, []))
                self.capped(1)
                self.halt(3, *(ends[:2] if history else []), ends[2])
                self.go()
                self.assertEqual(len(self.launches()), 4 if work else 3)
                self.assertEqual(len(self.notices('a usage limit stopped its worker 3 times in a row')), 0 if work else 1)
                self.assertEqual(list(self.waits()), [] if work else self.items[:1])

    def test_the_notice_of_a_parked_worker_names_the_stop_command_before_the_let_go_while_its_session_is_listed(self):
        for listed in (True, False):
            with self.subTest(listed=listed):
                self.again()
                self.stopped(*(self.limit(self.t - 900 + n, self.t - 800 + n) for n in range(3)))
                self.capped(1)
                if not listed:
                    self.raw(worker(9, 'done'))
                self.go()
                said = [n['research'].split('`')[1::2] for n in agent.load(self.bot, 'card-agent', 'notices').values() if 'parked' in n['text']]
                stop = [f'claude stop {full(1)[:8]}'] if listed else []
                self.assertEqual(said, [[*stop, agent.let_go_line(self.bot, 'card-agent', self.items[0])]])

    def test_a_known_limit_holds_while_the_session_list_cannot_be_read(self):
        for how, holds in (('pending', True), ('over', False), ('goes on', False), ('unread', False)):
            with self.subTest(how):
                self.again()
                self.over() if how == 'over' else self.pending()
                if how == 'goes on':
                    self.talk(1, self.limit(self.t - 60, self.t + 900), {'type': 'user'})
                elif how == 'unread':
                    (Path(self.tmp.name) / f'{full(1)}.jsonl').unlink()
                (self.fake / 'unreadable').touch()
                notes = self.go()
                self.assertEqual(self.launches()[1:], [] if holds else [f'{i} resume=' for i in self.items[1:]])
                self.assertEqual(len([n for n in notes if agent.stamp(self.t + 900) in n]), holds)
                self.assertEqual([self.states()[i] for i in self.items[1:]], ['open' if holds else 'in progress'] * 2)

    def test_a_worker_that_did_not_go_on_when_sent_on_counts_as_dead_and_is_not_sent_on_for_ever(self):
        self.over()
        self.capped(1)
        self.go()
        for _ in range(5):
            self.recorded_as(session=full(1))
            agent.mark(self.bot, 'card-agent', 'opened', json.dumps({self.items[0]: full(1)}))
            self.row(state='blocked')
            self.go()
        self.assertEqual((len(self.launches()), len(self.notices('died again'))), (4, 1))

    def test_a_resume_that_fails_beside_the_old_process_starts_no_fresh_worker(self):
        for state in ('done', 'blocked'):
            with self.subTest(state):
                self.again()
                self.over()
                self.capped(1)
                self.row(state=state, pid=os.getpid())
                (self.top / 'no-start').touch()
                for _ in range(3):
                    self.go()
                self.assertEqual(self.launches()[1:], [f'{self.items[0]} resume={full(1)}'] * 2)
                self.assertEqual(len(self.notices('a usage limit stopped its worker and its resume failed twice')), 1)

    def test_a_limit_that_no_longer_holds_the_worker_changes_nothing(self):
        def goes_on():
            self.talk(1, self.limit(self.t - 60, self.t + 900), {'type': 'user'})

        def unread():
            (Path(self.tmp.name) / f'{full(1)}.jsonl').unlink()

        def hands_over(word):
            agent.say(self.bot, 'card-agent', 'handover', self.items[0])
            patch = mock.patch.object(agent.outward, 'deliver', lambda *a: (word, '', []))
            patch.start()
            self.addCleanup(patch.stop)
        ways = {'goes on': goes_on, 'unread': unread, 'person': lambda: self.raw(person(1)), 'stopped': lambda: self.row(state='stopped'),
                'handed over': lambda: hands_over('posted'), 'handover held': lambda: hands_over('waiting')}
        for how, change in ways.items():
            with self.subTest(how):
                self.again()
                self.pending()
                change()
                notes = self.go()
                self.assertFalse([n for n in notes if 'usage limit' in n], notes)
                self.assertTrue({f'{i} resume=' for i in self.items[1:]} <= set(self.launches()))
                self.assertEqual(f'{self.items[0]} resume={full(1)}' in self.launches(), how == 'stopped')
                self.assertEqual(len(self.notices('its worker is blocked')), how in ('goes on', 'unread'))

    def test_after_the_reset_it_goes_on_only_where_a_dead_worker_would(self):
        def close():
            patch = mock.patch.object(agent.hours, 'open_now', lambda ws, key, now=None: key != 'agent_hours')
            patch.start()
            self.addCleanup(patch.stop)
        ways = {'hours': (close, True), 'cap': (lambda: self.capped(0), True),
                'red': (lambda: colours.write(self.bot, self.items[0], 'in', 'red', 'person', 'r1'), False),
                'assignee': (lambda: run.slot_rows(self.lead, 'tracker', 'assign', self.items[0], 'Robin Vale'), False)}
        for how, (change, keeps) in ways.items():
            with self.subTest(how):
                self.again()
                self.over()
                change()
                self.go()
                self.assertNotIn(f'{self.items[0]} resume={full(1)}', self.launches())
                self.assertEqual(self.items[0] in self.pool(), keeps)
                self.assertEqual(self.notices('its worker is blocked'), [])
                mock.patch.stopall()


class Hours(Transcripts, Restart):
    MONITOR = 'kind: monitor\nwatches:\n  - card-agent\nstuck_hours: 8\n'

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(agent, 'SETTLE_SECONDS', 0)
        patch.start()
        self.addCleanup(patch.stop)
        self.t = int(time.time())
        self.allow(8)

    def again(self):
        self.tearDown()
        self.setUp()

    def allow(self, hours):
        yaml = self.bot / 'agents/card-agent.yaml'
        kept = re.sub('worker_hours: .*\n', '', yaml.read_text())
        yaml.write_text(kept if hours is None else f'{kept}worker_hours: {hours}\n')

    def at(self, hours, worked=True):
        now, held = self.t + hours * 3600, self.held('sessions')
        for r in held.values() if worked else ():
            skipped = now - 900 - agent.when(r.get('looked') or r['at'])
            if skipped > 0:
                r.update(ran=r.get('ran', 0) + skipped, looked=agent.stamp(now - 900))
        if held:
            agent.mark(self.bot, 'card-agent', 'sessions', json.dumps(held))
        return agent.tick(self.bot, 'card-agent', now)[1]

    def typed_let_go(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = agent.main(['--ws', str(self.bot), 'let-go', 'card-agent', self.items[0]])
        return code, out.getvalue()

    def fails(self):
        f = self.fake / 'bin/claude'
        f.write_text(f.read_text().replace('\n', '\n[ "$1" = stop ] && exit 1\n', 1))

    def no_id(self):
        self.recorded_as(session=None)
        agent.mark(self.bot, 'card-agent', 'opened', '{}')

    def held(self, suffix):
        return agent.load(self.bot, 'card-agent', suffix)

    def ended(self):
        f = self.fake / 'stopped'
        return f.read_text().split() if f.exists() else []

    def research(self, words):
        return [n['research'] for n in self.held('notices').values() if words in n['text']]

    def stuck(self, hours):
        (self.bot / 'agents/agents-monitor.yaml').write_text(self.MONITOR)
        return f'stuck:{self.items[0]}' in [k for _, _, k in agent.findings(self.bot, 'agents-monitor', self.t + hours * 3600, fetch=False)]

    def goes_on(self):
        self.assertEqual((self.ended(), list(self.held('pool')), self.held('waits'), self.notices('hours')), ([], self.items[:1], {}, []))

    def parked(self, times=1):
        self.assertEqual((list(self.held('waits')), self.held('pool'), len(self.notices('so it is parked'))), (self.items[:1], {}, times))

    def test_a_worker_over_its_hours_is_stopped_and_its_item_parked_and_a_person_told_once_until_let_go(self):
        self.at(0)
        self.at(9)
        self.assertEqual(self.ended(), [full(1)[:8]])
        self.row(state='stopped')
        self.at(9.3)
        self.parked()
        self.assertIn('ran for 9 hours, over its limit of 8 hours, and was stopped, so it is parked', self.notices('parked')[0])
        said = self.research('parked')[0]
        self.assertIn(f'sessions/{self.items[0]}', said)
        self.assertIn(agent.let_go_line(self.bot, 'card-agent', self.items[0]), said)
        self.assertEqual(len(self.launches()), 1)
        self.let_go()
        self.assertIn(f'{self.items[0]}: worker started', self.at(9.6))

    def test_a_worker_a_minute_under_its_hours_or_with_no_hours_in_the_definition_goes_on(self):
        for hours, at in ((8, 8 - 1 / 60), (None, 90), (0.5, 0.4)):
            with self.subTest(hours):
                self.again()
                self.allow(hours)
                self.at(0)
                self.at(at)
                self.goes_on()

    def test_a_night_asleep_or_a_pause_counts_for_two_intervals_at_most(self):
        for paused in (False, True):
            with self.subTest(paused=paused):
                self.again()
                self.at(0)
                self.at(7.4)
                if paused:
                    agent.mark(self.bot, 'card-agent', 'pause', 'x')
                    self.at(30, worked=False)
                    agent.mark(self.bot, 'card-agent', 'pause').unlink()
                self.at(40, worked=False)
                self.goes_on()
                self.at(40.25, worked=False)
                self.parked()
                self.assertIn('ran for 8.2 hours', self.notices('parked')[0])

    def test_the_time_adds_up_from_tick_to_tick_and_a_clock_set_back_adds_nothing(self):
        self.allow(1)
        for at in (0, 0.25, 0.5, -5, -4.75, -4.5):
            self.at(at, worked=False)
            self.goes_on()
        self.at(-4.2, worked=False)
        self.parked()

    def test_a_start_that_cannot_be_read_counts_for_two_intervals_at_most(self):
        self.at(0)
        agent.mark(self.bot, 'card-agent', 'pool', json.dumps({self.items[0]: 'x'}))
        self.recorded_as(at='x')
        self.at(0.25, worked=False)
        self.goes_on()

    def test_the_hours_hold_outside_agent_hours(self):
        self.at(0)
        with mock.patch.object(agent.hours, 'open_now', lambda ws, key, now=None: key != 'agent_hours'):
            self.at(9.1)
        self.parked()

    def test_the_worker_of_another_agent_or_of_nobody_known_is_left_alone(self):
        self.at(0)
        self.raw(json.loads((self.fake / 'list.json').read_text())[0], worker(7, 'working'))
        self.at(9)
        self.assertEqual(self.ended(), [full(1)[:8]])
        self.again()
        self.at(0)
        (self.bot / 'agents/other.yaml').write_text('kind: card\nassignee: Other Agent\nworker_hours: 1\n')
        agent.tick(self.bot, 'other', self.t + 7 * 3600)
        self.goes_on()

    def test_a_worker_that_cannot_be_stopped_or_told_is_not_parked_and_a_person_is_told_once_a_day(self):
        for how, change in {'unread': lambda: (self.fake / 'unreadable').touch(), 'fails': self.fails, 'no id': self.no_id}.items():
            with self.subTest(how):
                self.again()
                self.at(0)
                change()
                for hours in (9, 9.3, 9.6):
                    self.at(hours)
                self.assertEqual((self.ended(), list(self.held('pool')), self.held('waits')), ([], self.items[:1], {}))
                self.assertEqual(len(self.notices('End it by hand')), 1)
                self.assertEqual(any('claude stop' in r for r in self.research('End it by hand')), how != 'no id')
                self.assertEqual(len(self.launches()), 1)

    def test_a_session_a_person_has_open_is_not_stopped_and_gives_one_notice_a_day(self):
        self.at(0)
        self.raw(person(1))
        for hours in (9, 9.3, 9.6):
            self.at(hours)
        self.assertEqual((self.ended(), list(self.held('pool')), self.held('waits')), ([], self.items[:1], {}))
        self.assertEqual(len(self.notices(self.items[0])), 1)
        self.assertIn('Close that session and the agent goes on', self.notices(self.items[0])[0])
        self.row(state='idle')
        self.at(9.9)
        self.assertEqual(self.ended(), [full(1)[:8]])
        self.parked()

    def test_the_let_go_line_of_the_notice_works_at_once_when_the_worker_has_ended_and_not_while_it_runs(self):
        for how, change in {'no id': self.no_id, 'fails': self.fails, 'unread': lambda: (self.fake / 'unreadable').touch()}.items():
            with self.subTest(how):
                self.again()
                self.at(0)
                kept = (self.fake / 'list.json').read_text()
                change()
                self.at(9)
                self.assertIn(agent.let_go_line(self.bot, 'card-agent', self.items[0]), self.research('End it by hand')[0])
                (self.fake / 'unreadable').unlink(missing_ok=True)
                if how != 'no id':
                    self.assertEqual((self.fake / 'list.json').read_text(), kept)
                    code, said = self.typed_let_go()
                    self.assertEqual((code, list(self.held('pool'))), (1, self.items[:1]))
                    self.assertIn(f'`claude stop {full(1)[:8]}` first', said)
                    self.row(state='stopped')
                self.assertEqual(self.typed_let_go()[0], 0)
                self.assertIn(f'{self.items[0]}: worker started', self.at(9.3))

    def test_the_let_go_line_starts_no_second_worker_while_nobody_can_tell_that_the_first_has_ended(self):
        gone = subprocess.Popen(['true'])
        gone.wait()
        ways = {'unread': (lambda: (self.fake / 'unreadable').touch(), 1), 'no process id': (lambda: self.row(state='working'), 1),
                'cleared and running': (lambda: self.raw({**worker(5, 'working'), 'id': full(1)[:8]}), 1),
                'ended with a process': (lambda: self.row(state='failed', pid=os.getpid()), 1),
                'stopped': (lambda: self.row(state='stopped'), 0), 'no longer listed': (lambda: self.raw(), 0),
                'process gone': (lambda: self.row(state='working', pid=gone.pid), 0)}
        for how, (change, code) in ways.items():
            with self.subTest(how):
                self.again()
                self.at(0)
                self.fails()
                self.at(9)
                change()
                got, said = self.typed_let_go()
                self.assertEqual((got, list(self.held('pool'))), (code, self.items[:code]), said)
                self.assertEqual(f'`claude stop {full(1)[:8]}` first' in said and '`claude agents --json --all`' in said, bool(code))

    def test_a_runtime_with_no_session_list_can_still_let_a_worker_go(self):
        self.at(0)
        with mock.patch.object(runtime, 'of', lambda cfg: 'other'):
            self.at(9)
            self.assertNotIn('claude stop', self.research('End it by hand')[0])
            self.assertEqual(self.typed_let_go()[0], 0)

    def without_tracker(self):
        slot = self.bot / 'slots/tracker'
        slot.rename(slot.with_suffix('.away'))
        return lambda: slot.with_suffix('.away').rename(slot)

    def test_the_time_counts_and_the_limit_holds_while_the_tracker_gives_no_answer(self):
        self.allow(1)
        self.at(0)
        back = self.without_tracker()
        for at in (0.25, 0.5, 0.75):
            self.at(at, worked=False)
            self.goes_on()
        self.at(1.1, worked=False)
        self.assertEqual(self.ended(), [full(1)[:8]])
        self.parked()
        self.assertEqual(json.loads((self.bot / 'sessions/agents/card-agent.json').read_text())['pool'], {})
        self.row(state='stopped')
        back()
        self.at(1.3, worked=False)
        self.parked()
        self.assertEqual((len(self.launches()), self.held('sessions')), (1, {}))

    def test_a_let_go_typed_while_the_tracker_is_silent_counts_the_commits_not_shared(self):
        def git(tree, *args):
            subprocess.run(['git', '-C', str(tree), '-c', 'user.name=T', '-c', 'user.email=t@example.com', *args], check=True, capture_output=True)
        for left, words in ((2, 'its checkout still holds 2 commits its upstream does not: share or drop them first'),
                            (None, 'git cannot say what its checkout holds, so it is not let go'), (0, None)):
            with self.subTest(left):
                self.again()
                self.at(0)
                back = self.without_tracker()
                self.at(9)
                self.row(state='stopped')
                self.assertEqual(self.held('blockers'), {})
                tree = self.top / 'tree'
                git(self.top, 'init', '-q', '--bare', 'up.git')
                git(self.top, 'clone', '-q', 'up.git', 'tree')
                git(tree, 'commit', '-q', '--allow-empty', '-m', 'shared')
                git(tree, 'push', '-q', '-u', 'origin', 'HEAD')
                for n in range(left or 0):
                    git(tree, 'commit', '-q', '--allow-empty', '-m', str(n))
                bound = [{'workspace': str(self.bot), 'item': self.items[0], 'worktree': str(self.fake if left is None else tree)}]
                with mock.patch.object(common, 'bindings', lambda: bound):
                    code, said = self.typed_let_go()
                    self.assertEqual((code, list(self.held('waits'))), (1, self.items[:1]) if words else (0, []), said)
                    self.assertIn(words or 'is let go', said)
                    back()
                    self.at(9.3, worked=False)
                self.assertEqual(len(self.launches()), 1 if words else 2)

    def test_without_the_tracker_a_handover_still_exempts_and_what_is_not_stopped_is_told(self):
        ways = {'handover': (lambda: agent.say(self.bot, 'card-agent', 'handover', self.items[0]), None),
                'open': (lambda: self.raw(person(1)), 'Close that session and the agent goes on'), 'fails': (self.fails, 'End it by hand')}
        for how, (change, words) in ways.items():
            with self.subTest(how):
                self.again()
                self.at(0)
                self.without_tracker()
                change()
                for at in (9, 9.2):
                    self.at(at)
                self.assertEqual((self.ended(), list(self.held('pool')), self.held('waits')), ([], self.items[:1], {}))
                self.assertEqual([words in n for n in self.notices(self.items[0])], [True] if words else [])

    def test_a_recovery_by_hand_without_the_tracker_keeps_the_limit_too(self):
        self.at(0)
        self.at(7.9)
        self.without_tracker()
        self.assertEqual(agent.recover(self.bot, 'card-agent', self.t + 8.3 * 3600)[0], 'refused')
        self.parked()

    def test_no_let_go_is_taken_for_a_worker_within_its_hours(self):
        self.at(0)
        self.at(7)
        self.assertEqual(self.typed_let_go()[0], 1)
        self.goes_on()

    def test_a_recovery_by_hand_parks_a_worker_ended_for_its_hours_and_resumes_one_that_died_before(self):
        for hours, resumed in ((9, 0), (7, 1)):
            with self.subTest(hours):
                self.again()
                self.at(0)
                (self.fake / 'unreadable').touch()
                self.at(hours)
                (self.fake / 'unreadable').unlink()
                self.kill(self.workers()[-1])
                self.row(state='stopped')
                agent.recover(self.bot, 'card-agent', self.t + (hours + 0.1) * 3600)
                self.assertEqual(self.launches()[1:], [f'{self.items[0]} resume={full(1)}'] * resumed)
                self.assertEqual(list(self.held('waits')), [] if resumed else self.items[:1])

    def test_only_a_handover_or_a_wait_on_an_asked_question_exempts_a_worker(self):
        for key, waits in (('Q-404', 'failed:{}'), ('Q-1', 'Q-1')):
            with self.subTest(key):
                self.again()
                self.at(0)
                agent.say(self.bot, 'card-agent', 'wait', self.items[0], key=key)
                with mock.patch.object(agent, 'asked', lambda ws: {'Q-1'}):
                    self.at(9)
                self.assertEqual(self.held('waits'), {self.items[0]: waits.format(self.items[0])})
                self.assertEqual(self.ended(), [] if key == 'Q-1' else [full(1)[:8]])

    def test_a_worker_a_person_ended_after_that_notice_is_parked_and_not_resumed(self):
        self.at(0)
        (self.fake / 'unreadable').touch()
        self.at(9)
        (self.fake / 'unreadable').unlink()
        self.row(state='stopped')
        self.at(12, worked=False)
        self.parked()
        self.assertIn('ran for 9 hours', self.notices('parked')[0])
        self.assertEqual(len(self.launches()), 1)

    def test_a_stopped_worker_nobody_could_be_told_of_is_parked_later_and_not_resumed(self):
        self.at(0)
        slot = self.bot / 'slots/ask'
        slot.rename(slot.with_suffix('.away'))
        self.at(9)
        self.row(state='stopped')
        self.at(9.3, worked=False)
        self.assertEqual((self.held('waits'), len(self.launches())), ({}, 1))
        slot.with_suffix('.away').rename(slot)
        self.at(9.6, worked=False)
        self.parked()
        self.assertEqual(len(self.launches()), 1)

    def test_a_worker_that_handed_over_or_finished_is_not_stopped(self):
        for how in ('word', 'word while it is stopped', 'done'):
            with self.subTest(how):
                self.again()
                self.at(0)
                say = lambda *a: agent.say(self.bot, 'card-agent', 'handover', self.items[0])
                if how == 'word':
                    say()
                elif how == 'done':
                    self.row(state='done')
                stop = mock.patch.object(runtime, 'stop', lambda *a: (say() or True, '')) if 'while' in how else contextlib.nullcontext()
                seen = []
                with stop, mock.patch.object(agent.outward, 'deliver', lambda *a: seen.append(a[1]) or ('posted', '', [])):
                    self.at(9)
                self.assertEqual((self.ended(), self.notices('hours')), ([], []))
                self.assertEqual(seen, [] if how == 'done' else self.items[:1])
                self.assertNotIn(self.items[0], self.held('waits'))

    def test_a_worker_that_died_before_its_hours_were_up_is_resumed_and_starts_its_time_anew(self):
        self.at(0)
        self.kill(self.workers()[-1])
        self.row(state='failed')
        self.at(9, worked=False)
        self.assertEqual(self.launches()[1:], [f'{self.items[0]} resume={full(1)}'])
        self.at(16)
        self.goes_on()
        self.at(17.1)
        self.parked()

    def test_the_time_a_usage_limit_held_the_worker_does_not_count(self):
        for how in ('sent on', 'went on by itself'):
            with self.subTest(how):
                self.again()
                self.at(0)
                pid = self.workers()[-1]
                self.talk(1, self.limit(self.t - 60, self.t + 10 * 3600))
                self.row(state='blocked', pid=pid)
                self.at(7)
                self.at(9.9)
                self.goes_on()
                if how != 'sent on':
                    self.talk(1, self.limit(self.t - 60, self.t + 10 * 3600), {'type': 'user'})
                    self.row(state='working', pid=pid)
                self.at(10.1)
                self.assertEqual(len(self.launches()), 2 if how == 'sent on' else 1)
                self.ended() and (self.fake / 'stopped').unlink()
                self.at(17.8)
                self.goes_on()
                self.at(18.2)
                self.parked()

    def test_the_monitor_and_the_agent_do_not_both_tell_of_a_worker_over_its_hours(self):
        self.at(0)
        self.assertFalse(self.stuck(8.1))
        self.assertTrue(self.stuck(9))
        (self.fake / 'unreadable').touch()
        self.at(9)
        self.assertFalse(self.stuck(9.1))
        self.assertFalse(self.stuck(32))
        (self.fake / 'unreadable').unlink()
        self.at(32.5)
        self.assertFalse(self.stuck(32.6))

    def test_the_monitor_still_tells_where_the_definition_has_no_hours_or_the_worker_only_ended(self):
        self.allow(None)
        self.at(0)
        self.assertTrue(self.stuck(8.1))
        self.allow(8)
        self.row(state='done')
        self.at(9)
        self.assertTrue(self.stuck(9))
        self.allow(24)
        self.assertTrue(self.stuck(9))

    def test_hours_that_are_no_number_above_zero_are_refused_by_the_health_check_and_told_once_and_stop_nobody(self):
        self.at(0)
        for hours, fine in ((8, True), (0.5, True), (0, False), (-1, False), ('soon', False), ('nan', False), ('inf', False), ('', False)):
            with self.subTest(hours):
                self.allow(hours)
                self.assertEqual(any('worker_hours' in f for f in doctor.check(self.bot)[0]), not fine)
        for _ in range(2):
            self.at(9)
        self.assertEqual((self.ended(), len(self.notices('worker_hours'))), ([], 1))
        self.allow(8)
        self.at(9.1)
        self.parked()

    def test_a_new_card_agent_gets_eight_hours(self):
        agent.new(self.bot, 'fresh', 'card')
        self.assertEqual(common.worker_hours(agent.spec(self.bot, 'fresh')), (8, None))


class Listed(Restart):
    def resumed_after(self, change):
        self.timer()
        change()
        self.timer()
        self.assertEqual(self.launches()[1:], [f'{self.items[0]} resume={full(1)}'])
        self.assertEqual(self.notices('its old session'), [])

    def test_a_worker_listed_as_working_whose_process_is_gone_counts_as_dead(self):
        self.resumed_after(lambda: self.kill(self.workers()[0]))

    def test_a_worker_whose_number_another_program_got_counts_as_dead(self):
        self.resumed_after(lambda: self.recorded_as(start='another start'))

    def test_a_worker_the_list_showed_only_after_its_start_is_known_by_its_process_from_then_on(self):
        self.timer()
        self.recorded_as(pid=None, start=None)
        self.timer()
        held = agent.load(self.bot, 'card-agent', 'sessions')[self.items[0]]
        self.assertEqual((held['pid'], held['start']), (self.workers()[0], runtime.started(self.workers()[0])))

    def test_a_dead_session_still_listed_as_working_after_its_resume_is_not_taken_for_a_living_one(self):
        self.timer()
        self.kill(self.workers()[0])
        launch, listed = self.bot / 'agents/launch.sh', json.loads((self.fake / 'list.json').read_text())
        launch.write_text(launch.read_text().replace(']\' $id', f",{json.dumps(listed[0])}]' $id"))
        self.timer()
        self.assertEqual((len(self.launches()), self.notices(self.items[0])), (2, []))

    def test_a_worker_from_before_the_last_boot_counts_as_dead(self):
        def reboot():
            self.kill(self.workers()[0])
            self.recorded_as(boot='an earlier boot')
            self.row(state='working')
        self.resumed_after(reboot)

    def test_a_worker_whose_process_lives_gets_no_second_one_and_nobody_is_told(self):
        self.timer()
        for _ in range(2):
            self.timer()
        self.assertEqual((len(self.launches()), self.notices(self.items[0])), (1, []))

    def test_a_dead_session_the_runtime_starts_again_by_itself_gets_no_second_worker(self):
        self.timer()
        self.kill(self.workers()[0])
        again = subprocess.Popen(SLEEP.split())
        late = threading.Timer(3, lambda: self.row(state='working', pid=again.pid))
        try:
            late.start()
            self.timer()
        finally:
            late.join()
            again.kill()
            again.wait()
        self.assertEqual(len(self.launches()), 1)

    def test_a_worker_nothing_proves_dead_keeps_its_place_and_a_person_is_told_once(self):
        self.timer()
        self.row(state='working')
        for _ in range(2):
            self.timer()
        self.assertEqual((len(self.launches()), len(self.notices(UNSURE))), (1, 1))
        self.assertIn(self.items[0], agent.load(self.bot, 'card-agent', 'pool'))
        self.row(state='working', pid=self.workers()[0])
        self.assertEqual(agent.main(['--ws', str(self.bot), 'let-go', 'card-agent', self.items[0]]), 1)
        self.row(state='working')
        self.let_go()
        self.assertIn('worker started', self.timer())

    def test_a_process_is_told_from_a_later_one_and_from_none(self):
        now = runtime.pin({'pid': os.getpid()})
        with mock.patch.dict(os.environ, {'TZ': 'Asia/Tokyo'}):
            self.assertEqual(runtime.pin({'pid': os.getpid()}), now)
        self.assertTrue(now['boot'] and now['start'])
        ended = subprocess.Popen(['true'])
        until = time.time() + 10
        while runtime.started(ended.pid) and time.time() < until:
            time.sleep(0.02)
        self.assertEqual(runtime.started(ended.pid), '')
        ended.wait()
        self.assertEqual(runtime.started(ended.pid), '')
        for want, seen, was in ((True, now, now), (True, now, {}), (False, now, {**now, 'start': 'x'}), (False, {**now, 'start': ''}, {}),
                                (None, {**now, 'start': None}, now), (None, now, {'boot': 'x', 'pid': None}), (None, runtime.pin({}), now),
                                (False, runtime.pin({}), {'boot': 'x'}), (None, {**now, 'boot': '', 'pid': None}, now)):
            with self.subTest(seen=seen, was=was):
                self.assertIs(runtime.lives(seen, was), want)


class NoId(Restart):
    def test_a_living_worker_with_no_recorded_id_gets_no_second_one_and_a_person_is_told_once(self):
        (self.top / 'prints').write_text('launched\n')
        self.timer()
        for controller in ('', '', 'c1', 'c2'):
            self.timer(**({'TRAMPO_CONTROLLER': controller} if controller else {}))
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(len(self.notices(UNSURE)), 1)
        self.assertIn(self.items[0], agent.load(self.bot, 'card-agent', 'pool'))


class Stopped(Restart):
    def test_a_person_hears_once_from_each_that_the_tick_and_the_monitor_had_stopped(self):
        self.timer()
        self.killed_hard('hang-list')
        self.killed_hard('hang-list', self.watch, 'agents-monitor')
        for _ in range(2):
            self.timer()
            self.timer(self.watch, 'agents-monitor')
        for name in ('card-agent', 'agents-monitor'):
            self.assertEqual(len(self.notices(f'{name}: it had stopped')), 1, name)

    def test_a_stop_that_could_not_be_told_is_told_by_a_later_tick(self):
        self.timer()
        self.killed_hard('hang-list')
        slot = self.bot / 'slots/ask'
        slot.rename(slot.with_suffix('.away'))
        self.timer()
        slot.with_suffix('.away').rename(slot)
        self.timer()
        self.assertEqual(len(self.notices('it had stopped')), 1)

    def test_a_tick_that_ended_by_itself_tells_nothing(self):
        for _ in range(2):
            self.timer()
        self.assertEqual(self.notices('had stopped'), [])


class Findings(Transcripts, FindingsAgentWorld):
    def test_a_limit_that_passes_by_itself_asks_nobody_about_a_finding_and_leaves_its_state(self):
        now, day = int(time.time()), 86400
        patch = mock.patch.object(runtime, 'sessions', lambda *a: (runtime.rows_of(json.dumps([worker(1, 'blocked')])), ''))
        patch.start()
        self.addCleanup(patch.stop)
        first = self.found('app', 'high')
        self.ftick(now)
        launch = self.bot / 'agents/launch.sh'
        starts = launch.read_text()
        launch.write_text('#!/bin/sh\nexit 1\n')
        asked = self.found('app', 'high', 'open', 'asked')
        self.ftick(now)
        launch.write_text(starts)
        state, told = self.kept('dispositions')[asked], len(self.notes())
        self.assertEqual(state['kind'], 'ask')
        agent.mark(self.bot, 'findings', 'opened', json.dumps({first: full(1)}))
        self.talk(1, self.limit(now - 60, now + 5 * day))
        new = [self.found('app', rank, 'open', rank) for rank in ('critical', 'high')]
        for at in (now, now + day + 60, now + 4 * day):
            notes = self.ftick(at)[1]
            self.assertEqual((len(self.notes()), self.sent()), (told, [first]))
            self.assertEqual(len([n for n in notes if agent.stamp(now + 5 * day) in n]), 1, notes)
            kept = self.kept('dispositions')
            self.assertEqual([kept[f]['kind'] for f in new], ['hold', 'hold'])
            self.assertEqual(kept[asked] == state, at == now)
        with mock.patch.object(agent, 'credentials_unproven', lambda ws: ['the sandbox does not hold']):
            self.ftick(now + 4 * day + 60)
        for f in new:
            self.assertIn(f, self.ask_text())
        self.ftick(now + 5 * day + 60)
        self.assertEqual(sorted(self.sent()), sorted([first, asked, *new]))


class Review(Transcripts, ReviewAgentWorld):
    def lists(self, rows):
        found = rows if rows is None else runtime.rows_of(json.dumps(rows))
        patch = mock.patch.object(runtime, 'sessions', lambda *a: (found, '' if found is not None else 'unread'))
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_reviewer_starts_beside_a_persons_session_and_with_a_list_that_cannot_be_read(self):
        for rows in ([person(9)], None):
            with self.subTest(rows):
                self.tearDown()
                self.setUp()
                self.lists(rows)
                self.assertEqual((self.go(), len(self.sent())), ('launched', 1))

    def test_no_reviewer_starts_into_a_known_limit_and_no_change_is_called_unreviewed(self):
        now = int(time.time())
        for more, started in (((), 1), (({'type': 'user'},), 2)):
            with self.subTest(started=started):
                self.tearDown()
                self.setUp()
                self.lists([worker(1, 'blocked')])
                self.go()
                agent.mark(self.bot, 'review-agent', 'opened', json.dumps({self.changes[0]: full(1)}))
                self.talk(1, self.limit(now - 60, now + 900), *more)
                yaml = self.bot / 'agents/review-agent.yaml'
                yaml.write_text(yaml.read_text().replace('cap: 1', 'cap: 2'))
                self.go()
                self.assertEqual((self.sent(), self.comments(self.changes[1])), (self.changes[:started], []))

    def test_a_review_whose_tick_was_killed_before_its_launch_starts_at_the_next_one(self):
        self.lists([person(9)])
        with mock.patch.object(review_agent, 'start', side_effect=Killed), self.assertRaises(Killed):
            self.go()
        self.assertEqual((self.go(), self.sent()), ('launched', self.changes[:1]))

    def test_a_review_tick_killed_after_its_launch_starts_no_second_reviewer(self):
        for rows in ([], [person(9)]):
            with self.subTest(rows):
                self.tearDown()
                self.setUp()
                starts = []

                def launch(ws, cfg, unit, *a, **k):
                    starts.append(unit)
                    raise Killed
                self.lists(rows)
                with mock.patch.object(agent, 'launch', launch):
                    for _ in range(2):
                        with contextlib.suppress(Killed):
                            self.go()
                self.assertEqual(starts.count(self.changes[0]), 1)
                self.assertEqual(self.comments(self.changes[0]), [])
                with mock.patch.object(agent, 'launch', launch), contextlib.suppress(Killed):
                    self.go(time.time() + 7200)
                self.assertIn('did not report', self.comments(self.changes[0])[0]['text'])


if __name__ == '__main__':
    unittest.main()
