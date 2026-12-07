#!/usr/bin/env python3
"""A worker writes no outward state: it leaves its commit, proof and question as files in its own record, and the
controller or the agent's tick does every outward act from them, deploying only while it holds the test environment's
one lock."""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import agent  # noqa: E402
import claims  # noqa: E402
import common  # noqa: E402
import outward  # noqa: E402
import run  # noqa: E402
import test_agent  # noqa: E402
import test_run  # noqa: E402

PROGRAMS = (('publish', 'echo "$2 $3" >> {top}/published\necho "R-$2"\n'),
            ('deploy', 'echo "$2 $3 $4" >> {top}/deployed\necho "redeploy the base build"\n'))
TEAM = 'run:\n  publish: agents/publish.sh\n  deploy: agents/deploy.sh\n  test_env: staging\n'


def programs(ws, top):
    (ws / 'agents').mkdir(exist_ok=True)
    for name, body in PROGRAMS:
        f = ws / 'agents' / f'{name}.sh'
        f.write_text('#!/bin/sh\n' + body.format(top=top))
        f.chmod(0o755)


def machine(home=None):
    """The environments locked on a machine: this test process's own, or the one whose config folder is `home`."""
    d = (Path(home) / 'trampo' if home else common.config_dir()) / 'locks'
    return sorted(f.stem for f in d.glob('*.json'))


def lines(f):
    return f.read_text().splitlines() if f.exists() else []


def area(ws, item, text):
    d = ws / 'sessions' / item
    d.mkdir(parents=True, exist_ok=True)
    (d / 'area.md').write_text(text)


def hand(ws, item, commit=None, proof=None, ask=None):
    """What a worker leaves in its own record before its last word."""
    d = ws / 'sessions' / item
    d.mkdir(parents=True, exist_ok=True)
    for name, text in (('report.md', commit and f'# Report: {item}\n\nCommit: {commit}\n'), ('proof.md', proof), ('ask.md', ask)):
        if text:
            (d / name).write_text(text)


class Dispatch(test_run.Case):
    def setUp(self):
        super().setUp()
        self.cmd('plan', 'W-1', 'W-2', 'W-3')

    def test_a_workers_start_denies_the_tracker_and_chat_writes_and_the_teams_own_outward_tools(self):
        self.team('run:\n  outward_tools:\n    - mcp__tracker__add_comment\n    - mcp__chat__send_message\n')
        self.ready()
        self.cmd('dispatch', 'W-1', '--brief', self.brief(), '--worktree', str(self.tree))
        deny = json.loads((self.ws / 'sessions/export/workers/W-1.settings.json').read_text())['permissions']['deny']
        for slot, verb in (('tracker', 'comment'), ('tracker', 'move'), ('tracker', 'create'), ('ask', 'ask'), ('ask', 'notify'),
                           ('code-host', 'open-review'), ('code-host', 'comment')):
            self.assertTrue([d for d in deny if f'slot.py * {slot} {verb}' in d], (slot, verb, deny))
        self.assertIn('mcp__tracker__add_comment', deny)
        self.assertIn('mcp__chat__send_message', deny)
        self.assertFalse([d for d in deny if re.search(r' (read|list|poll|status|findings)\b', d)], deny)

    def test_a_dispatched_worker_starts_with_its_own_block_of_ports_and_the_start_check_accepts_it(self):
        import hooks
        self.team('run:\n  ports: 20000-20019\n')
        self.ready()
        command = self.cmd('dispatch', 'W-1', '--brief', self.brief(), '--worktree', str(self.tree)).strip()
        env = json.loads((self.ws / 'sessions/export/workers/W-1.settings.json').read_text())['env']
        self.assertEqual(env['TRAMPO_PORTS'], '20000-20009')
        self.assertIsNone(hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(self.ws),
                                          'session_id': 'c1'}))
        self.assertTrue([p for p in run.team_problems({'ports': '80-90'}) if 'run: ports' in p])


class Classified(unittest.TestCase):
    def test_every_slot_verb_that_writes_is_denied_to_a_worker_and_every_read_is_left_to_it(self):
        text = (HERE.parent / 'protocols/slots.md').read_text()
        reads = {'tracker': {'list', 'read', 'search'}, 'ask': {'poll'}, 'code-host': {'list', 'status', 'findings', 'deploys', 'diff'}}
        for slot, verbs in reads.items():
            table = text.split(f'## {slot}\n')[1].split('\n## ')[0]
            self.assertEqual(set(re.findall(rf'^\| `{slot} ([\w-]+)', table, re.M)) - verbs, set(outward.WRITES[slot]), slot)


class Publish(test_run.Case):
    """The controller's side: `run.py publish` does every outward act from the worker's files."""

    def setUp(self):
        super().setUp()
        self.cmd('plan', 'W-1', 'W-2', 'W-3')
        self.top = Path(self.tmp.name)
        programs(self.ws, self.top)
        self.team(TEAM)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)

    def test_the_controller_shares_deploys_under_the_lock_and_posts_the_proof_from_the_workers_files(self):
        hand(self.ws, 'W-1', 'aaa1111')
        hand(self.ws, 'W-3', 'ccc3333')
        self.assertIn('R-W-1', self.cmd('publish', 'W-1'))
        self.assertEqual(run.Run(self.ws, 'export').ledger()['W-1']['review'], 'R-W-1')
        self.assertIn('waits for the lock on staging, held by W-1', self.cmd('publish', 'W-3'))
        self.assertEqual(lines(self.top / 'deployed'), ['W-1 aaa1111 staging'])
        self.assertIn('deployed aaa1111 to staging', (self.ws / 'sessions/W-1/outward.md').read_text())
        hand(self.ws, 'W-1', 'aaa1111', proof='**W-1: the export works on staging**\n')
        self.cmd('publish', 'W-1')
        self.assertIn('the export works on staging', self.slot('tracker', 'read', 'W-1')[0]['comments'][-1]['text'])
        self.cmd('publish', 'W-3')
        self.assertEqual(lines(self.top / 'deployed'), ['W-1 aaa1111 staging', 'W-3 ccc3333 staging'])
        self.assertEqual(lines(self.top / 'published'), ['W-1 aaa1111', 'W-3 ccc3333'])

    def test_a_deploy_program_with_no_environment_to_lock_deploys_nothing_and_says_so(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('  test_env: staging\n', ''))
        hand(self.ws, 'W-1', 'aaa1111')
        self.assertIn('names no environment', self.cmd('publish', 'W-1', status=1))
        self.assertEqual(lines(self.top / 'deployed'), [])

    def test_a_park_or_a_takeover_written_to_the_phase_log_releases_the_lock(self):
        hand(self.ws, 'W-1', 'aaa1111')
        self.cmd('publish', 'W-1')
        self.assertEqual([l['item'] for l in outward.locks(self.ws)], ['W-1'])
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Test checks', 'why': 'deployed'})
        self.assertEqual([l['item'] for l in outward.locks(self.ws)], ['W-1'])
        self.write({'op': 'move', 'item': 'W-1', 'to': 'parked', 'why': 'the export spec is missing'})
        self.assertEqual(outward.locks(self.ws), [])


class Card(test_agent.World):
    """The agent's side: the tick does every outward act from the worker's files, and its card workers deploy one at a time."""

    def setUp(self):
        super().setUp()
        self.top = Path(self.tmp.name)
        programs(self.bot, self.top)
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + TEAM)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)

    def hand(self, item, commit=None, proof=None, ask=None):
        hand(self.bot, item, commit, proof, ask)
        self.assertEqual(agent.main(['--ws', str(self.bot), 'handover', 'card-agent', item]), 0)

    def test_two_items_reaching_the_deploy_step_at_once_deploy_one_at_a_time(self):
        first, second = self.items[:2]
        self.tick()
        self.hand(first, 'aaa1111')
        self.hand(second, 'bbb2222')
        notes = agent.tick(self.bot, 'card-agent')[1]
        self.assertEqual(lines(self.top / 'published'), [f'{first} aaa1111', f'{second} bbb2222'])
        self.assertEqual(lines(self.top / 'deployed'), [f'{first} aaa1111 staging'])
        self.assertIn(f'{second}: waits for the lock on staging, held by {first}', notes)
        self.assertEqual((self.sent().count(first), self.sent().count(second)), (2, 1))
        self.tick()
        self.assertEqual(lines(self.top / 'deployed'), [f'{first} aaa1111 staging'])
        self.assertEqual(lines(self.top / 'published'), [f'{first} aaa1111', f'{second} bbb2222'])
        self.hand(first, 'aaa1111', proof=f'**{first}: the export works on staging**\n')
        self.tick()
        self.tick()
        self.assertEqual(self.states()[first], 'ready for release')
        self.assertIn('the export works on staging', run.slot_rows(self.lead, 'tracker', 'read', first)[0]['comments'][-1]['text'])
        self.assertEqual(lines(self.top / 'deployed'), [f'{first} aaa1111 staging', f'{second} bbb2222 staging'])
        self.assertEqual([l['item'] for l in outward.locks(self.bot)], [second])

    def test_a_workers_question_is_asked_by_the_tick_and_the_waiting_item_holds_no_lock(self):
        first = self.items[0]
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        self.assertEqual([l['item'] for l in outward.locks(self.bot)], [first])
        self.hand(first, 'aaa1111', ask='Which format?\n a) csv\n b) json\n')
        self.tick()
        key = agent.load(self.bot, 'card-agent', 'waits')[first]
        self.assertIn(key, [a['key'] for a in run.slot_rows(self.lead, 'ask', 'sim-open')])
        self.assertEqual(outward.locks(self.bot), [])
        run.slot_rows(self.lead, 'ask', 'sim-answer', key, 'a')
        self.tick()
        self.assertEqual(self.sent().count(first), 3)

    def test_a_takeover_releases_the_lock(self):
        first = self.items[0]
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        run.slot_rows(self.lead, 'tracker', 'assign', first, 'Robin Vale')
        self.tick()
        self.assertEqual(outward.locks(self.bot), [])

    def test_a_lock_given_up_at_an_ask_is_deployed_again_before_the_proof_goes_out(self):
        first, second = self.items[:2]
        proof = f'**{first}: the export works on staging**\n'
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        self.hand(first, 'aaa1111', ask='Which format?\n a) csv\n b) json\n')
        self.tick()
        self.hand(second, 'bbb2222')
        self.tick()
        run.slot_rows(self.lead, 'ask', 'sim-answer', agent.load(self.bot, 'card-agent', 'waits')[first], 'a')
        self.tick()
        self.hand(first, 'aaa1111', proof=proof)
        self.tick()
        posted = lambda: [c for c in run.slot_rows(self.lead, 'tracker', 'read', first)[0]['comments'] if 'export works' in c['text']]
        self.assertEqual(posted(), [])
        self.assertEqual(lines(self.top / 'deployed'), [f'{first} aaa1111 staging', f'{second} bbb2222 staging'])
        self.hand(second, 'bbb2222', proof=f'**{second}: done on staging**\n')
        for _ in range(3):
            self.tick()
        self.assertEqual(lines(self.top / 'deployed')[-1], f'{first} aaa1111 staging')
        self.assertEqual(posted(), [])
        self.hand(first, 'aaa1111', proof=proof)
        self.tick()
        self.assertEqual(len(posted()), 1)
        self.assertEqual(self.states()[first], 'ready for release')

    def test_another_team_with_the_same_item_keys_never_frees_a_lock_and_is_kept_out_of_it_on_one_machine_only(self):
        self.assertIsNone(outward.take(self.lead, 'staging', 'X-12', 'agent card-agent'))
        self.assertEqual((outward.take(self.bot, 'staging', 'X-12', 'agent card-agent') or {}).get('item'), 'X-12')
        outward.release(self.bot, item='X-12')
        self.assertEqual([l['item'] for l in outward.locks(self.lead)], ['X-12'])
        self.assertTrue(outward.holding(self.lead, 'staging', 'X-12'))
        self.assertEqual(outward.locks(self.bot), [])
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(Path(self.tmp.name) / 'another-machine')}):
            self.assertIsNone(outward.take(self.bot, 'staging', 'X-12', 'agent card-agent'))

    def test_a_tick_releases_only_the_claims_its_own_copy_took(self):
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(Path(self.tmp.name) / 'another-machine')}):
            self.assertIsNone(outward.take(self.bot, 'shared-env', 'X-9', 'agent card-agent'))
        self.tick()
        self.assertEqual([l['item'] for l in outward.locks(self.bot)], ['X-9'])

    def test_a_work_area_keeps_a_second_worker_out_of_it_and_a_disjoint_one_is_let_in(self):
        first, second = self.items[:2]
        self.tick()
        area(self.bot, first, 'app\n- src/export\n')
        self.hand(first)
        area(self.bot, second, 'app\n- src/export/csv\n')
        self.hand(second, 'bbb2222')
        notes = agent.tick(self.bot, 'card-agent')[1]
        self.assertIn(f'{first}: claimed the work area app (src/export)', notes)
        self.assertIn(f'{second}: waits for the work area app (src/export/csv), held by {first}', notes)
        self.assertEqual(lines(self.top / 'published'), [])
        self.assertEqual((self.sent().count(first), self.sent().count(second)), (2, 1))
        self.assertIn('the work area app (src/export) is yours', (self.bot / f'sessions/{first}/outward.md').read_text())
        self.tick()
        self.assertEqual(lines(self.top / 'published'), [])
        area(self.bot, second, 'app\n- src/billing\n')
        notes = agent.tick(self.bot, 'card-agent')[1]
        self.assertIn(f'{second}: claimed the work area app (src/billing)', notes)
        self.assertEqual(lines(self.top / 'published'), [f'{second} bbb2222'])

    def test_each_worker_starts_holding_its_own_block_of_ports_and_gives_it_up_when_its_item_leaves(self):
        import claims
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + '  ports: 20000-20019\n')
        top = Path(self.tmp.name)
        (self.bot / 'agents/launch.sh').write_text(f'#!/bin/sh\n[ "$1" = -- ] && shift\necho "$1 $TRAMPO_PORTS" >> {top}/ports\n')
        self.assertEqual(self.tick(), 'launched')
        self.assertEqual(lines(top / 'ports'), [f'{self.items[0]} 20000-20009', f'{self.items[1]} 20010-20019'])
        run.slot_rows(self.lead, 'tracker', 'assign', self.items[0], 'Robin Vale')
        self.tick()
        self.assertEqual([r['item'] for _, r in claims.shared(self.bot) if r['kind'] == 'ports'], [self.items[1]])

    def test_a_workers_file_is_never_read_through_a_link_and_nothing_goes_out_from_it(self):
        first = self.items[0]
        self.tick()
        (self.bot / 'sessions' / first).mkdir(parents=True)
        os.symlink(self.bot / 'workspace.yaml', self.bot / 'sessions' / first / 'proof.md')
        self.hand(first)
        notes = agent.tick(self.bot, 'card-agent')[1]
        self.assertTrue([n for n in notes if 'proof.md is a link' in n], notes)
        self.assertEqual(run.slot_rows(self.lead, 'tracker', 'read', first)[0]['comments'], [])
        self.assertEqual(self.states()[first], 'in progress')


class OneMachine(test_agent.World):
    """Two workspaces on one machine that deploy to one test environment: the machine's own lock keeps them apart, as the
    shared claim keeps two machines apart."""

    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)

    def test_the_second_workspace_waits_for_the_environment_the_first_holds_and_holds_no_half_of_its_lock(self):
        self.assertIsNone(outward.take(self.lead, 'staging', 'A-1', 'agent card-agent'))
        held = outward.take(self.bot, 'staging', 'B-1', 'agent card-agent')
        self.assertEqual((held or {}).get('item'), 'A-1')
        self.assertIn('A-1 of the workspace lead on this machine', outward.who(self.bot, held))
        self.assertIsNone(outward.holding(self.bot, 'staging', 'B-1'))
        self.assertEqual(outward.locks(self.bot), [])
        self.assertTrue(outward.holding(self.lead, 'staging', 'A-1'))
        outward.release(self.lead, item='A-1')
        self.assertIsNone(outward.take(self.bot, 'staging', 'B-1', 'agent card-agent'))
        self.assertTrue(outward.holding(self.bot, 'staging', 'B-1'))

    def test_two_workspaces_on_the_machine_hold_two_environments_at_once(self):
        self.assertIsNone(outward.take(self.lead, 'staging', 'A-1', 'agent card-agent'))
        self.assertIsNone(outward.take(self.bot, 'review-env', 'B-1', 'agent card-agent'))
        self.assertTrue(outward.holding(self.lead, 'staging', 'A-1'))
        self.assertTrue(outward.holding(self.bot, 'review-env', 'B-1'))
        self.assertEqual(machine(), ['review-env', 'staging'])

    def test_holding_needs_both_halves_and_release_frees_both(self):
        self.assertIsNone(outward.take(self.lead, 'staging', 'A-1', 'agent card-agent'))
        self.assertEqual(machine(), ['staging'])
        claims.release(self.lead, item='A-1', kinds=('env',))
        self.assertIsNone(outward.holding(self.lead, 'staging', 'A-1'))
        self.assertIsNone(outward.take(self.lead, 'staging', 'A-1', 'agent card-agent'))
        self.assertEqual(outward.release(self.lead, item='A-1'), ['staging'])
        self.assertEqual((machine(), outward.locks(self.lead)), ([], []))

    def test_holding_is_none_once_this_machines_lock_file_is_gone_though_the_shared_claim_holds(self):
        self.assertIsNone(outward.take(self.lead, 'staging', 'A-1', 'agent card-agent'))
        (common.config_dir() / 'locks' / 'staging.json').unlink()
        self.assertEqual([l['item'] for l in outward.locks(self.lead)], ['A-1'])
        self.assertIsNone(outward.holding(self.lead, 'staging', 'A-1'))

    def test_holding_is_none_while_the_machine_lock_names_another_workspaces_item_and_nothing_here_frees_it(self):
        self.assertIsNone(outward.take(self.lead, 'staging', 'A-1', 'agent card-agent'))
        f = common.config_dir() / 'locks' / 'staging.json'
        f.unlink()
        theirs = json.dumps({'item': 'B-1', 'holder': 'agent card-agent', 'workspace': str(self.bot.resolve())})
        f.write_text(theirs)
        self.assertEqual([l['item'] for l in outward.locks(self.lead)], ['A-1'])
        self.assertIsNone(outward.holding(self.lead, 'staging', 'A-1'))
        outward.release(self.lead, item='A-1')
        outward.release(self.lead, holder='agent card-agent')
        self.assertEqual(f.read_text(), theirs)

    def test_a_machine_lock_is_never_read_through_a_link_and_never_freed_through_one(self):
        d = common.config_dir() / 'locks'
        d.mkdir(parents=True, exist_ok=True)
        planted = Path(self.tmp.name) / 'planted.json'
        planted.write_text(json.dumps({'item': 'B-1', 'holder': 'agent card-agent', 'workspace': str(self.bot.resolve())}))
        for make in (os.symlink, os.link):
            make(planted, d / 'staging.json')
            self.assertIsNotNone(outward.take(self.bot, 'staging', 'B-1', 'agent card-agent'), make)
            self.assertIsNone(outward.holding(self.bot, 'staging', 'B-1'), make)
            self.assertEqual(outward.locks(self.bot), [], make)
            outward.release(self.bot, item='B-1')
            self.assertEqual(machine(), ['staging'], make)
            (d / 'staging.json').unlink()
        self.assertTrue(planted.is_file())


class Machines(unittest.TestCase):
    """Two machines, each with its own clone of one workspace and its own machine folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        origin = top / 'origin.git'
        testenv.sh(top, 'git', 'init', '-q', '--bare', '-b', 'main', str(origin))
        first = testenv.workspace(top / 'first', who='Tin Agent')
        testenv.sh(first, 'git', 'add', '-A')
        testenv.sh(first, 'git', 'commit', '-q', '-m', 'the workspace')
        testenv.sh(first, 'git', 'remote', 'add', 'origin', str(origin))
        testenv.sh(first, 'git', 'push', '-q', '-u', 'origin', 'main')
        second = top / 'second'
        testenv.sh(top, 'git', 'clone', '-q', str(origin), str(second))
        testenv.sh(second, 'git', 'config', 'user.name', 'Tin Agent')
        testenv.sh(second, 'git', 'config', 'user.email', 'test@example.invalid')
        self.machines = [(first, top / 'machine-1'), (second, top / 'machine-2')]

    def tearDown(self):
        self.tmp.cleanup()

    def on(self, n, fn, *args, **kw):
        ws, home = self.machines[n]
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(home)}):
            return fn(ws, *args, **kw)

    def origin_claims(self):
        return testenv.sh(self.machines[0][0], 'git', 'ls-tree', '-r', '--name-only', 'origin/main', '--',
                          'sessions/agents/claims/').split()

    def test_two_machines_taking_one_environments_lock_leave_exactly_one_holder_once_their_writes_are_shared(self):
        won = [self.on(n, outward.take, 'staging', item, 'agent card-agent') for n, item in ((0, 'W-1'), (1, 'W-2'))]
        self.assertEqual([w is None for w in won], [True, False])
        self.assertEqual(won[1]['item'], 'W-1')
        self.assertTrue(self.on(0, outward.holding, 'staging', 'W-1'))
        self.assertIsNone(self.on(1, outward.holding, 'staging', 'W-2'))
        self.assertEqual([l['item'] for l in self.on(1, outward.locks)], ['W-1'])
        self.on(0, outward.release, item='W-1')
        self.assertIsNone(self.on(1, outward.take, 'staging', 'W-2', 'agent card-agent'))
        self.on(0, agent.level)
        self.assertEqual([l['item'] for l in self.on(0, outward.locks)], ['W-2'])

    def test_when_both_wrote_a_claim_before_either_shared_it_the_first_shared_holds_and_the_other_drops_its_own(self):
        import claims
        real, raced = claims.put, []

        def put(ws, rec):
            name = real(ws, rec)
            if not raced:
                raced.append('started')
                raced.append(self.on(1, outward.take, 'staging', 'W-2', 'agent card-agent'))
            return name
        with mock.patch.object(claims, 'put', put):
            first = self.on(0, outward.take, 'staging', 'W-1', 'agent card-agent')
        self.assertIsNone(raced[1])
        self.assertEqual((first or {}).get('item'), 'W-2')
        self.assertEqual(len(self.origin_claims()), 1)
        self.assertEqual([l['item'] for l in self.on(0, outward.locks)], ['W-2'])
        self.assertIsNone(self.on(0, outward.holding, 'staging', 'W-1'))

    def test_a_lost_or_unshared_shared_claim_leaves_no_machine_lock_behind(self):
        self.assertIsNone(self.on(0, outward.take, 'staging', 'W-1', 'agent card-agent'))
        self.assertEqual((self.on(1, outward.take, 'staging', 'W-2', 'agent card-agent') or {}).get('item'), 'W-1')
        self.assertEqual((machine(self.machines[0][1]), machine(self.machines[1][1])), (['staging'], []))
        with mock.patch.object(claims, 'take', return_value=claims.UNSHARED):
            self.assertIs(self.on(1, outward.take, 'review-env', 'W-3', 'agent card-agent'), claims.UNSHARED)
        self.assertEqual(machine(self.machines[1][1]), [])

    def test_one_item_is_worked_from_one_machine(self):
        import claims
        self.assertIsNone(self.on(0, claims.take, 'area', 'reports/q3', 'W-1', 'agent card-agent'))
        held = self.on(1, claims.take, 'area', 'datasets/sales', 'W-1', 'agent card-agent')
        self.assertEqual((held or {}).get('key'), 'reports/q3')


class Areas(unittest.TestCase):
    """A work area is a repository or a folder, and the paths in it an item touches: none for all of it."""

    def test_areas_clash_only_where_their_paths_overlap(self):
        import claims
        a = lambda key, *paths, item='A': {'kind': 'area', 'key': key, 'paths': claims.paths_of(paths), 'item': item, 'copy': 'c'}
        for one, other, clash in ((a('app'), a('app', 'src', item='B'), True),
                                  (a('app', 'src/export'), a('app', 'src/export/csv', item='B'), True),
                                  (a('app', 'src/export'), a('app', './src/export/', item='B'), True),
                                  (a('app', 'src/ex'), a('app', 'src/export', item='B'), False),
                                  (a('app', 'src'), a('reports', 'src', item='B'), False),
                                  (a('reports/q3', 'draft.md'), a('reports/q3', 'figures', item='B'), False)):
            self.assertEqual(claims.clash(one, other), clash, (one, other))
        with self.assertRaises(ValueError):
            claims.paths_of(['../outside'])

    def test_on_a_shared_folder_the_first_create_holds_and_the_second_copy_waits(self):
        import claims
        with tempfile.TemporaryDirectory() as top:
            ws = testenv.workspace(Path(top) / 'team', storage='files')
            take = lambda machine, item: self.on(top, machine, claims.take, ws, 'area', 'reports/q3', item, 'agent a', ['draft.md'])
            self.assertIsNone(take('one', 'R-1'))
            self.assertEqual(take('two', 'R-2')['item'], 'R-1')
            self.assertEqual(sorted(p.name for p in (ws / claims.DIR).iterdir()), ['000001.json'])
            self.on(top, 'one', claims.release, ws, item='R-1')
            self.assertIsNone(take('two', 'R-2'))

    def on(self, top, machine, fn, *args, **kw):
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(Path(top) / machine)}):
            return fn(*args, **kw)


class Monitor(test_agent.World):
    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)

    def test_a_claim_whose_item_closed_is_released_and_a_stale_one_is_told_once_and_never_taken_over(self):
        import claims
        first, second = self.items[:2]
        self.assertIsNone(claims.take(self.watch, 'area', 'app', first, 'agent card-agent', ['src/export']))
        self.assertIsNone(claims.take(self.watch, 'area', 'app', second, 'agent card-agent', ['src/billing']))
        run.slot_rows(self.lead, 'tracker', 'move', first, 'done')
        now = time.time()
        beat = agent.mark(self.watch, 'card-agent', 'beat', agent.stamp(now))
        self.assertTrue([n for n in agent.monitor(self.watch, 'agents-monitor', now)[1] if first in n and 'released' in n])
        self.assertEqual([r['item'] for _, r in claims.shared(self.watch)], [second])
        later = now + 9 * 3600
        os.utime(beat, (later, later))
        for at in (later, later + 600):
            agent.monitor(self.watch, 'agents-monitor', at)
        told = [n for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if second in n['text'] and 'last ticked' in n['text']]
        self.assertEqual(len(told), 1)
        self.assertEqual([r['item'] for _, r in claims.shared(self.watch)], [second])

    def test_a_lock_whose_item_closed_is_released_by_the_monitor_and_a_live_one_is_kept(self):
        first, second = self.items[:2]
        self.assertIsNone(outward.take(self.watch, 'staging', first, 'agent card-agent'))
        self.assertIsNone(outward.take(self.watch, 'review-env', second, 'agent card-agent'))
        self.assertEqual(outward.take(self.watch, 'staging', second, 'agent card-agent')['item'], first)
        agent.mark(self.watch, 'card-agent', 'beat', agent.stamp(__import__('time').time()))
        run.slot_rows(self.lead, 'tracker', 'move', first, 'done')
        notes = agent.monitor(self.watch, 'agents-monitor')[1]
        self.assertEqual([l['item'] for l in outward.locks(self.watch)], [second])
        self.assertEqual(machine(), ['review-env'])
        self.assertTrue([n for n in notes if first in n and 'staging' in n], notes)
        self.assertTrue([n for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if first in n['text'] and 'staging' in n['text']])

    def test_the_monitor_reads_and_frees_only_the_locks_its_own_workspace_took(self):
        self.assertIsNone(outward.take(self.bot, 'staging', self.items[0], 'agent card-agent'))
        run.slot_rows(self.lead, 'tracker', 'move', self.items[0], 'done')
        agent.mark(self.watch, 'card-agent', 'beat', agent.stamp(__import__('time').time()))
        self.assertFalse([n for n in agent.monitor(self.watch, 'agents-monitor')[1] if 'staging' in n])
        self.assertEqual([l['item'] for l in outward.locks(self.bot)], [self.items[0]])
        self.assertEqual(machine(), ['staging'])

    def test_a_machine_lock_no_claim_backs_is_freed_and_another_workspaces_is_told_once_and_never_taken_over(self):
        first = self.items[0]
        cfg = self.watch / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'run:\n  test_env: staging\n')
        self.assertIsNone(outward.take(self.watch, 'review-env', first, 'agent card-agent'))
        claims.release(self.watch, item=first, kinds=('env',))
        self.assertIsNone(outward.take(self.bot, 'staging', 'B-1', 'agent card-agent'))
        now = time.time()
        agent.mark(self.watch, 'card-agent', 'beat', agent.stamp(now))
        agent.monitor(self.watch, 'agents-monitor', now)
        self.assertEqual(machine(), ['review-env', 'staging'])
        self.assertFalse([n for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if 'B-1' in n['text']])
        later = now + 9 * 3600
        for at in (later, later + 600):
            agent.monitor(self.watch, 'agents-monitor', at)
        notes = [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes')]
        self.assertEqual(len([n for n in notes if first in n and 'review-env' in n and 'released' in n]), 1, notes)
        self.assertEqual(len([n for n in notes if 'B-1' in n and 'staging' in n]), 1, notes)
        self.assertEqual(machine(), ['staging'])


class Seeds(unittest.TestCase):
    """Workspace mode files are not rewritten on upgrade: these are the lines a team copies."""

    def text(self, rel):
        return ' '.join((HERE.parent.parent / rel).read_text().split())

    def test_a_worker_is_told_it_writes_no_outward_state_and_where_its_files_go(self):
        for rel in ('modules/mode-run/templates/brief.md', 'modules/mode-agents/seeds/modes/agents.md',
                    'modules/mode-card/seeds/modes/card.md', 'docs/agents.md'):
            said = self.text(rel)
            self.assertIn('writes no outward state', said, rel)
            for name in ('Commit:', f'sessions/<item>/{outward.PROOF}', f'sessions/<item>/{outward.ASK}',
                         f'sessions/<item>/{outward.AREA}'):
                self.assertIn(name, said, (rel, name))

    def test_the_controller_and_the_tick_do_the_outward_acts_and_deploy_under_the_lock(self):
        run_mode = self.text('modules/mode-run/seeds/modes/run.md')
        self.assertIn('run.py publish <item>', run_mode)
        self.assertIn('run.py --ws W --run R publish', run.__doc__)
        self.assertIn('run.py publish', run.RAILS)
        self.assertIn('publish', self.text('modules/mode-run/skills/controller/SKILL.md'))
        for rel in ('modules/mode-agents/seeds/modes/agents.md', 'modules/mode-agents/skills/card-agent/SKILL.md', 'docs/agents.md'):
            said = self.text(rel)
            self.assertIn('agent.py --ws . handover <agent> <item>', said, rel)
            self.assertIn('lock', said, rel)
        rule = self.text('modules/mode-agents/seeds/modes/agents.md').split('## Test-environment writes')[1].split('## ')[0]
        self.assertIn('the tick deploys', rule)
        self.assertIn('one lock', rule)
        seed = self.text('core/seeds/workspace.yaml')
        for key in ('outward_tools:', 'publish:', 'deploy:', 'test_env:', 'ports:'):
            self.assertIn(key, seed)


if __name__ == '__main__':
    unittest.main()
