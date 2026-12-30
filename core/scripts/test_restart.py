#!/usr/bin/env python3
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import run  # noqa: E402
import runtime  # noqa: E402
from test_agent import ReviewAgentWorld  # noqa: E402
from test_sessions import StandIn, full  # noqa: E402

LOOP = HERE.parent.parent / 'modules/mode-agents/loop/agent-loop.sh'
SLEEP = 'sleep 300'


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

    def let_go(self):
        self.assertEqual(agent.main(['--ws', str(self.bot), 'let-go', 'card-agent', self.items[0]]), 0)


class Tick(Restart):
    def test_a_tick_killed_while_it_starts_a_worker_leaves_the_next_one_free_and_starts_no_second_worker(self):
        self.killed_hard('hang')
        self.assertIn(agent.NO_ID, self.timer())
        self.timer()
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(len(self.notices('no session id was recorded')), 1)
        self.let_go()
        self.assertIn('worker started', self.timer())
        self.assertEqual(len(self.launches()), 2)

    def test_a_tick_killed_beside_a_living_worker_leaves_the_next_one_free(self):
        self.timer()
        self.killed_hard('hang-list')
        self.timer()
        self.assertEqual(agent.mark(self.bot, 'card-agent', 'last').read_text(), 'capped')
        self.assertEqual(len(self.launches()), 1)

    def aged(self):
        name = f'aged-{os.getpid()}'
        (self.bot / f'agents/{name}.yaml').write_text((self.bot / 'agents/card-agent.yaml').read_text())
        (self.bot / 'agents/card-agent.yaml').unlink()
        agent.mark(self.bot, name, 'lock').mkdir(parents=True)
        return name

    def test_a_lock_folder_an_earlier_version_left_blocks_nothing(self):
        self.assertIn('worker started', self.timer(name=self.aged()))

    def test_a_tick_of_an_earlier_version_that_still_runs_is_waited_for(self):
        old = self.top / 'old' / 'agent-loop.sh'
        old.parent.mkdir()
        old.write_text(f'#!/bin/sh\n{SLEEP}\n:\n')
        old.chmod(0o755)
        name = self.aged()
        p = subprocess.Popen([str(old), str(self.bot), 'run', name], start_new_session=True)
        try:
            self.assertIn('a tick of an earlier version is running', self.timer(name=name))
            self.assertEqual(self.launches(), [])
        finally:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
        self.assertIn('worker started', self.timer(name=name))

    def test_a_disk_without_locks_starts_nothing(self):
        with mock.patch.object(agent.fcntl, 'flock', side_effect=OSError(45, 'not supported')), self.assertRaises(OSError):
            agent.main(['--ws', str(self.bot), 'run', 'card-agent'])
        self.assertEqual(self.launches(), [])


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
        self.let_go()
        self.assertIn('worker started', self.timer())
        self.assertEqual(self.launches()[2:], [f'{self.items[0]} resume='])

    def test_a_dead_worker_that_left_its_word_is_not_resumed(self):
        self.timer()
        agent.say(self.bot, 'card-agent', 'handover', self.items[0])
        self.die()
        self.timer()
        self.assertFalse([l for l in self.launches() if not l.endswith('resume=')])

    def test_a_dead_worker_whose_item_went_to_somebody_else_is_not_resumed(self):
        self.timer()
        self.die()
        run.slot_rows(self.lead, 'tracker', 'assign', self.items[0], 'Robin Vale')
        self.timer()
        self.assertFalse([l for l in self.launches() if not l.endswith('resume=')])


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
        self.assertEqual((len(self.launches()), len(self.notices(agent.NO_PROOF))), (1, 1))
        self.assertIn(self.items[0], agent.load(self.bot, 'card-agent', 'pool'))
        self.let_go()
        self.assertIn('worker started', self.timer())

    def test_a_process_is_told_from_a_later_one_and_from_none(self):
        now = runtime.pin({'pid': os.getpid()})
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
        self.assertEqual(len(self.notices('no session id was recorded for its worker')), 1)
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

    def test_a_tick_that_ended_by_itself_tells_nothing(self):
        for _ in range(2):
            self.timer()
        self.assertEqual(self.notices('had stopped'), [])


class Review(ReviewAgentWorld):
    def test_a_review_tick_killed_after_its_launch_starts_no_second_reviewer(self):
        starts = []

        def launch(ws, cfg, unit, *a, **k):
            starts.append(unit)
            raise Killed
        with mock.patch.object(agent, 'launch', launch):
            with self.assertRaises(Killed):
                self.go()
            self.go()
        self.assertEqual(len(starts), 1)


if __name__ == '__main__':
    unittest.main()
