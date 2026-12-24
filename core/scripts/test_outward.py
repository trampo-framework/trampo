#!/usr/bin/env python3
"""A worker writes no outward state: it leaves its commit, proof and question as files in its own record, and the
controller or the agent's tick does every outward act from them, deploying only while it holds the test environment's
one lock."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from random import Random
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import agent  # noqa: E402
import approval  # noqa: E402
import claims  # noqa: E402
import colours  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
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


def hand(ws, item, commit=None, proof=None, ask=None, final=True):
    """What a worker leaves in its own record before its last word."""
    d = ws / 'sessions' / item
    d.mkdir(parents=True, exist_ok=True)
    proof = f'{proof}Status: final\n' if proof and final else proof
    for name, text in (('report.md', commit and f'# Report: {item}\n\nCommit: {commit}\n'), ('proof.md', proof), ('ask.md', ask)):
        if text:
            (d / name).write_text(text)


from test_asks import GOOD  # noqa: E402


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
                           ('code-host', 'open-review'), ('code-host', 'comment'), ('code-host', 'merge')):
            self.assertTrue([d for d in deny if f'slot.py * {slot} {verb}' in d], (slot, verb, deny))
        self.assertIn('mcp__tracker__add_comment', deny)
        self.assertIn('mcp__chat__send_message', deny)
        self.assertIn('Bash(*slot.py * code-host merge*)', deny)
        self.assertIn('Bash(*slots/code-host merge*)', deny)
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
        reads = {'tracker': {'list', 'read', 'search', 'attachments', 'fetch'}, 'ask': {'poll'}, 'code-host': {'list', 'status', 'findings', 'deploys', 'diff'}}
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

    def kept(self):
        top = self.ws / 'sessions'
        return [sorted((str(f), f.read_bytes()) for f in top.rglob('*') if f.is_file()), testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')]

    def wakes(self, item):
        mark = common.state_dir(self.ws) / f'worker-stop.{item}'
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(json.dumps({'at': run.now_stamp(), 'session': 'w9'}))
        return self.cmd('wait', '--since', '2020-01-01T00:00:00.000000Z', '--minutes', '0')

    def test_a_work_area_that_waits_to_be_claimed_is_said_by_state_and_wait_with_the_command_and_nothing_changes(self):
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'dispatched'})
        self.assertNotIn('work area', self.cmd('state') + self.cmd('state', 'W-1') + self.wakes('W-1'))
        area(self.ws, 'W-1', 'app\nsrc/export\n')
        before = self.kept()
        for said in (self.cmd('state'), self.cmd('state', 'W-1'), self.wakes('W-1')):
            self.assertIn('its work area waits to be claimed', said)
            self.assertIn('--run export publish W-1`', said)
        self.assertEqual(self.kept(), before)
        self.cmd('publish', 'W-1')
        self.assertNotIn('work area', self.cmd('state') + self.cmd('state', 'W-1') + self.wakes('W-1'))
        area(self.ws, 'W-1', 'app\nsrc/export\nsrc/menu\n')
        for said in (self.cmd('state'), self.wakes('W-1')):
            self.assertIn('1 path was added to its claimed work area', said)
            self.assertIn('publish W-1`', said)
        self.write({'op': 'move', 'item': 'W-1', 'to': 'parked', 'why': 'waits'})
        self.assertNotIn('work area', self.cmd('state') + self.wakes('W-1'))

    def test_a_work_area_held_by_another_item_is_not_said_to_wait_for_the_controller_until_it_is_free(self):
        self.write(*({'op': 'move', 'item': i, 'to': 'Coding', 'why': 'dispatched'} for i in ('W-1', 'W-3')))
        area(self.ws, 'W-1', 'app\nsrc\n')
        area(self.ws, 'W-3', 'app\nsrc/export\n')
        self.cmd('publish', 'W-1')
        self.assertNotIn('work area', self.cmd('state') + self.wakes('W-3'))
        claims.release(self.ws, item='W-1')
        self.write({'op': 'move', 'item': 'W-1', 'to': 'parked', 'why': 'waits'})
        self.assertIn('W-3: its work area waits to be claimed', self.cmd('state'))

    def test_a_work_area_that_cannot_be_read_or_claimed_is_said_to_be_so(self):
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'dispatched'})
        area(self.ws, 'W-1', 'app\n\nsrc\n../other\n')
        for said in (self.cmd('state'), self.wakes('W-1'), self.cmd('publish', 'W-1', status=1)):
            self.assertIn('line 4 is not a path inside the area', said)
            self.assertNotIn('../other', said)
        f = self.ws / 'sessions/W-1/area.md'
        f.unlink()
        f.symlink_to(self.top / 'elsewhere')
        for said in (self.cmd('state'), self.wakes('W-1')):
            self.assertIn('whether its work area waits to be claimed cannot be told: sessions/W-1/area.md', said)

    def test_a_refused_claim_is_said_until_publish_told_the_worker_also_once_another_sync_shared_it(self):
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'dispatched'})
        area(self.ws, 'W-1', 'app\n')
        with_origin(self.ws, self.top)
        hook = refusing(self.ws, body='echo no >&2; exit 1')
        self.cmd('publish', 'W-1', status=1)
        self.assertIn('the claim on its work area is not shared yet', self.cmd('state'))
        hook.unlink()
        start_over(self.ws)
        self.assertEqual(agent.synced(self.ws)[0], 0)
        for said in (self.cmd('state'), self.wakes('W-1')):
            self.assertIn('its work area is claimed and its worker not told yet', said)
            self.assertIn('publish W-1`', said)
        self.cmd('publish', 'W-1')
        self.assertNotIn('work area', self.cmd('state') + self.wakes('W-1'))

    def test_the_claims_are_read_once_however_many_areas_wait(self):
        for item in ('W-1', 'W-2', 'W-3'):
            self.write({'op': 'move', 'item': item, 'to': 'Coding', 'why': 'dispatched'})
            area(self.ws, item, f'app\n{item}\n')
            self.wakes(item)
        for call in (['state'], ['wait', '--since', '2020-01-01T00:00:00.000000Z', '--minutes', '0']):
            with (mock.patch.object(run, 'worker_fate', return_value=('live', '', {'session': 'w9', 'started': time.time(), 'process': True, 'state': 'busy'})),
                  mock.patch.object(claims, 'shared', wraps=claims.shared) as read,
                  mock.patch.object(claims, 'local', wraps=claims.local) as here):
                said = self.cmd(*call)
            self.assertEqual((said.count('its work area waits to be claimed'), read.call_count, here.call_count), (3, 1, 1), call[0])

    def test_the_texts_git_gives_come_whole_and_in_order_past_one_it_cannot_give_or_that_is_a_folder(self):
        texts = {'plain': 'no line end', 'empty': '', 'lines': '{"a": "\u00e9"}\n\n'}
        (self.ws / 'texts').mkdir()
        for name, text in texts.items():
            (self.ws / 'texts' / name).write_text(text, encoding='utf-8')
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'texts')
        got = claims.blobs(self.ws, ['HEAD:texts/lines', 'HEAD:gone', 'HEAD:texts', 'HEAD:texts/empty', 'HEAD:texts/plain'])
        self.assertEqual(got, [texts['lines'], '', '', '', texts['plain']])
        self.assertEqual(claims.blobs(self.ws, []), [])

    def test_with_a_new_question_there_the_line_says_that_publish_asks_it_and_claims_nothing(self):
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'dispatched'})
        area(self.ws, 'W-1', 'app\n')
        hand(self.ws, 'W-1', ask=GOOD)
        said = self.cmd('state')
        self.assertIn('its work area waits to be claimed, and its question goes first', said)
        self.assertNotIn('claims it', said)
        self.assertIn('asked a person', self.cmd('publish', 'W-1'))

    def test_a_claim_with_paths_of_another_shape_is_no_claim_and_stops_neither_state_nor_publish(self):
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'dispatched'})
        area(self.ws, 'W-1', 'app\nsrc\n')
        folder = self.ws / claims.DIR
        folder.mkdir(parents=True, exist_ok=True)
        for n, paths in enumerate(([1], 'src', {'src': 1}, 7)):
            (folder / f'a{n}.json').write_text(json.dumps({'kind': 'area', 'key': 'app', 'paths': paths, 'item': 'W-3', 'copy': 'x'}))
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'claims')
        self.assertIn('its work area waits to be claimed', self.cmd('state'))
        self.assertIn('claimed the work area app (src)', self.cmd('publish', 'W-1'))

    def test_an_item_whose_proof_is_posted_needs_no_area_so_none_is_said_to_wait(self):
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'dispatched'})
        area(self.ws, 'W-1', 'app\n')
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'aaa1111')
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'aaa1111', proof='**W-1: works**\n')
        self.assertIn('move it on to Ready', self.cmd('publish', 'W-1'))
        self.assertEqual([r for _, r in claims.shared(self.ws) if r['kind'] == 'area'], [])
        self.assertNotIn('work area', self.cmd('state') + self.wakes('W-1'))
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Ready', 'why': 'proved'})
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'po: one more column'})
        self.assertIn('its work area waits to be claimed', self.cmd('state'))

    def proved(self, proof='**W-1: works**\n'):
        """W-1 with its proof posted and its claims released, not moved yet."""
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'dispatched'})
        area(self.ws, 'W-1', 'app\nsrc\n')
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'aaa1111')
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'aaa1111', proof=proof)
        self.assertIn('proof posted', self.cmd('publish', 'W-1'))
        self.assertEqual((claims.shared(self.ws), machine()), ([], []))

    def test_a_publish_of_an_item_whose_proof_is_posted_claims_nothing_deploys_nothing_and_says_so(self):
        self.proved()
        told, deployed = (self.ws / 'sessions/W-1/outward.md').read_text(), lines(self.top / 'deployed')
        for to in (None, 'Ready'):
            if to:
                self.write({'op': 'move', 'item': 'W-1', 'to': to, 'why': 'evidence is in'})
            for _ in range(2):
                said = self.cmd('publish', 'W-1')
                self.assertIn('nothing new', said)
                self.assertNotIn('claimed the work area', said)
                self.assertNotIn('says what was done', said)
                self.assertEqual('move it on to Ready' in said, to is None, said)
                self.assertEqual((claims.shared(self.ws), claims.local(self.ws), machine()), ([], [], []), to)
            self.assertNotIn('work area', self.cmd('state') + self.cmd('state', 'W-1') + self.wakes('W-1'))
        self.assertEqual(((self.ws / 'sessions/W-1/outward.md').read_text(), lines(self.top / 'deployed')), (told, deployed))
        area(self.ws, 'W-3', 'app\nsrc\n')
        self.assertIn('W-3: claimed the work area app (src)', self.cmd('publish', 'W-3'))

    def test_a_work_area_written_after_the_posted_proof_is_claimed_at_the_next_publish_as_state_says(self):
        self.proved()
        self.cmd('publish', 'W-1')
        for text, where in (('app\nsrc\n', 'app (src)'), ('app\nsrc\ndocs\n', 'app (docs, src)')):
            area(self.ws, 'W-1', text)
            for said in (self.cmd('state'), self.wakes('W-1')):
                self.assertIn('publish W-1`', said)
            self.assertIn(f'claimed the work area {where}', self.cmd('publish', 'W-1'))
            self.assertNotIn('work area', self.cmd('state') + self.wakes('W-1'))
            self.assertIn('was claimed again after it was posted', self.cmd('publish', 'W-1'))
        self.assertEqual([r['paths'] for _, r in claims.shared(self.ws) if r['kind'] == 'area'], [['docs', 'src']])

    def moved(self, *phases):
        for to in phases:
            self.write({'op': 'move', 'item': 'W-1', 'to': to, 'why': 'po: one more column'})

    def record(self, *gone, **fields):
        f, done = outward.progress(self.ws)
        done['W-1'] = {k: v for k, v in {**done['W-1'], **fields}.items() if k not in gone}
        f.write_text(json.dumps(done))

    def opened(self, where='app (src)'):
        """state, wait and publish agree that a new round needs the area, and it is claimed once."""
        for said in (self.cmd('state'), self.cmd('state', 'W-1'), self.wakes('W-1')):
            self.assertIn('its work area waits to be claimed', said)
        self.assertIn(f'claimed the work area {where}', self.cmd('publish', 'W-1'))
        self.assertNotIn('work area', self.cmd('state') + self.wakes('W-1'))
        self.assertIn('was claimed again after it was posted', self.cmd('publish', 'W-1'))
        self.assertTrue(claims.holding(self.ws, 'area', 'app', 'W-1', ['src']))

    def test_an_item_sent_back_claims_the_area_file_that_is_there_and_another_item_waits(self):
        self.proved()
        self.moved('Ready', 'Coding', 'Coding')
        self.opened()
        area(self.ws, 'W-3', 'app\nsrc\n')
        self.assertIn('held by W-1', self.cmd('publish', 'W-3'))
        (self.ws / 'sessions/W-3/area.md').unlink()
        hand(self.ws, 'W-1', 'bbb2222')
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'bbb2222', proof='**W-1: bbb2222 works**\n')
        self.assertIn('proof posted', self.cmd('publish', 'W-1'))
        self.assertIn('nothing new', self.cmd('publish', 'W-1'))
        self.assertNotIn('work area', self.cmd('state') + self.wakes('W-1'))
        self.moved('Ready', 'Local checks')
        self.opened()

    def test_the_way_on_from_the_posting_to_ready_for_release_opens_no_round(self):
        self.team('owner_validation: off\ndecisions:\n  owner_validation: the owner reads each item in the tracker\n')
        self.proved()
        for to in ('Local checks', 'Waiting review', 'Evidence on item', 'Ready', 'Owner review', 'Ready for release'):
            self.moved(to)
            self.assertNotIn('work area', self.cmd('state') + self.wakes('W-1'), to)
            self.assertIn('nothing new', self.cmd('publish', 'W-1'), to)
        self.assertEqual(claims.shared(self.ws), [])

    def test_any_move_but_one_forward_opens_a_round(self):
        for way in (('Ready', 'Intake', 'Coding'), ('Evidence on item', 'Intake', 'Coding'), ('Local checks', 'Coding'),
                    ('Abandoned', 'Coding'), ('Ready', 'parked', 'Coding'), ('Ready', 'Open'), ('Ready', 'Open', 'Coding'), ('parked', 'Coding'),
                    ('Evidence on item', 'Coding'), ('Waiting review', 'Local checks'), ('Ready', 'Review request')):
            with self.subTest(way=way):
                self.proved(f'**W-1: works, {way}**\n')
                self.moved(*way)
                self.opened()
                outward.release(self.ws, item='W-1')

    def test_a_parked_item_dispatched_again_claims_its_area_before_its_move_is_written(self):
        self.proved()
        self.moved('Ready', 'parked')
        self.assertIn('claimed the work area app (src)', self.cmd('publish', 'W-1'))

    def test_a_proof_whose_place_in_this_runs_log_is_not_on_record_claims_the_area_again(self):
        self.proved()
        stage = outward.progress(self.ws)[1]['W-1'].get('stage', '')
        for name, fields in (('an agent or an earlier version posted it', {}), ('another run', {'stage': stage.replace('export', 'other')}),
                             ('another proof', {'stage': 'x' + stage}), ('a place the log never had', {'stage': stage + '0'})):
            for gone in ((), ('round',)):
                with self.subTest(name, gone=gone):
                    self.record('stage', *gone)
                    self.record(**fields, **({} if gone else {'round': 'over'}))
                    self.opened()
                    outward.release(self.ws, item='W-1')

    def test_a_phase_log_that_lost_lines_claims_the_area_again_also_once_it_grew_past_the_place(self):
        self.proved()
        self.moved('Ready', 'Coding')
        log = self.ws / 'sessions/export/phase-log.md'
        kept = [l for l in log.read_text().splitlines() if not run.MOVE.match(l)] + [run.Run(self.ws, 'export').text('phase-log').splitlines()[-1]]
        log.write_text('\n'.join(kept) + '\n')
        self.opened()
        outward.release(self.ws, item='W-1')
        self.record(round='over')
        self.moved('Local checks', 'Waiting review')
        self.opened()

    def test_a_publish_with_nothing_new_frees_no_claim_of_the_items_worker_or_of_an_agent(self):
        self.proved()
        claims.take(self.ws, 'ports', '20000', 'W-1', 'run export')
        claims.take(self.ws, 'worker', 'item:W-1', 'W-1', 'agent card-agent')
        before = claims.shared(self.ws)
        self.assertIn('nothing new', self.cmd('publish', 'W-1'))
        self.assertEqual((len(before), claims.shared(self.ws)), (2, before))

    def test_a_second_rounds_area_that_waited_or_was_refused_is_claimed_once_it_can_be(self):
        self.proved()
        area(self.ws, 'W-3', 'app\nsrc\n')
        self.cmd('publish', 'W-3')
        area(self.ws, 'W-1', 'app\nsrc\n')
        for _ in range(2):
            self.assertIn('waits for the work area app (src), held by W-3', self.cmd('publish', 'W-1'))
        claims.release(self.ws, item='W-3')
        (self.ws / 'sessions/W-3/area.md').unlink()
        with_origin(self.ws, self.top)
        hook = refusing(self.ws, body='echo no >&2; exit 1')
        self.cmd('publish', 'W-1', status=1)
        hook.unlink()
        start_over(self.ws)
        self.assertIn('work area', self.cmd('state'))
        self.assertIn('claimed the work area app (src)', self.cmd('publish', 'W-1'))
        self.assertTrue(claims.holding(self.ws, 'area', 'app', 'W-1', ['src']))

    def test_a_newer_commit_after_the_posted_proof_still_claims_the_area_it_was_made_in(self):
        self.proved()
        hand(self.ws, 'W-1', 'bbb2222')
        self.assertIn('its work area waits to be claimed', self.cmd('state'))
        self.assertIn('claimed the work area app (src)', self.cmd('publish', 'W-1'))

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


class Handed(test_run.Case):
    """What publish does with each file a worker may have left, one at a time and together."""
    PROOF = '**W-1: the export works**\n'
    SHARES = 'run:\n  publish: agents/publish.sh\n'

    def setUp(self):
        super().setUp()
        self.cmd('plan', 'W-1', 'W-2', 'W-3')
        self.top = Path(self.tmp.name)
        programs(self.ws, self.top)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)

    def publish(self, item='W-1', status=0):
        """(what it printed, each slot call it made as (slot, verb, what it had printed by then))"""
        calls, real = [], run.slot_rows

        def spy(ws, slot, verb, *args):
            calls.append((slot, verb, sys.stdout.getvalue()))
            return real(ws, slot, verb, *args)
        with mock.patch.object(run, 'slot_rows', spy):
            said = self.cmd('publish', item, status=status)
        return said, calls

    def posted(self, item='W-1'):
        return [c['text'] for c in self.slot('tracker', 'read', item)[0]['comments']]

    def told(self, item='W-1'):
        f = self.ws / 'sessions' / item / 'outward.md'
        return f.read_text() if f.exists() else ''

    def test_a_work_area_grant_makes_no_slot_call_whatever_proof_the_worker_left(self):
        self.team(self.SHARES)
        for item, proof, final in (('W-1', None, False), ('W-2', self.PROOF, False), ('W-3', self.PROOF, True)):
            with self.subTest(item):
                area(self.ws, item, f'app\n- src/{item}\n')
                hand(self.ws, item, proof=proof, final=final)
                said, calls = self.publish(item)
                self.assertEqual(calls, [])
                self.assertIn(f'{item}: claimed the work area app (src/{item})', said)
                self.assertEqual('its proof is not posted' in said, bool(proof) and not final, said)
                self.assertEqual('its final proof did not go out' in said, bool(proof) and final, said)
                self.assertTrue(claims.holding(self.ws, 'area', 'app', item, [f'src/{item}']))

    def test_an_area_grant_with_a_deploy_program_and_an_interim_proof_is_not_a_failure(self):
        self.team(TEAM)
        area(self.ws, 'W-1', 'app\n')
        hand(self.ws, 'W-1', proof=self.PROOF, final=False)
        self.assertEqual(self.publish()[1], [])
        self.assertEqual(lines(self.top / 'deployed'), [])

    def test_an_interim_proof_is_not_posted_and_the_output_and_the_worker_are_told_which_line_is_missing(self):
        hand(self.ws, 'W-1', proof=self.PROOF, final=False)
        for _ in range(2):
            said, calls = self.publish()
            self.assertEqual(calls, [])
            self.assertIn('its proof is not posted', said)
            self.assertIn('Status: final', said)
        self.assertEqual(self.told().count('its proof is not posted'), 1)
        self.assertIn('Status: final', self.told())
        hand(self.ws, 'W-1', proof=self.PROOF)
        self.publish()
        self.assertEqual(self.posted(), [self.PROOF])

    def test_it_says_what_it_posts_and_where_before_it_posts(self):
        self.team(self.SHARES)
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF)
        (slot, verb, before), = self.publish()[1]
        self.assertEqual((slot, verb), ('tracker', 'comment'))
        self.assertIn('W-1: posting sessions/W-1/proof.md as a comment on the tracker item W-1', before)
        self.assertIn('W-1: sharing aaa1111 through the publish program', before)
        hand(self.ws, 'W-2', ask=GOOD)
        (slot, verb, before), = self.publish('W-2')[1]
        self.assertEqual((slot, verb), ('ask', 'ask'))
        self.assertIn('W-2: putting the question in sessions/W-2/ask.md to a person through the ask slot', before)

    def test_a_final_proof_left_with_a_new_work_area_goes_out_at_the_next_publish(self):
        area(self.ws, 'W-1', 'app\n')
        hand(self.ws, 'W-1', proof=self.PROOF)
        self.assertIn('its final proof did not go out with the claim: the next hand-over or publish', self.publish()[0])
        self.assertIn('did not go out with the claim', self.told())
        self.assertEqual(self.posted(), [])
        self.publish()
        self.assertEqual(self.posted(), [self.PROOF])

    def test_a_commit_left_with_a_new_work_area_is_shared_and_deployed_at_the_next_publish(self):
        self.team(TEAM)
        area(self.ws, 'W-1', 'app\n')
        hand(self.ws, 'W-1', 'aaa1111')
        self.assertIn('its commit aaa1111 did not go out with the claim', self.publish()[0])
        self.assertEqual((lines(self.top / 'published'), lines(self.top / 'deployed')), ([], []))
        self.assertNotIn('did not go out', self.publish()[0])
        self.assertEqual((lines(self.top / 'published'), lines(self.top / 'deployed')), (['W-1 aaa1111'], ['W-1 aaa1111 staging']))

    def second_round(self, team):
        """Round 1 is posted. Round 2 keeps its area and is not Ready until its own proof is posted, whatever is run between."""
        self.team(team)
        area(self.ws, 'W-1', 'app\n')
        self.publish()
        hand(self.ws, 'W-1', 'aaa1111')
        self.publish()
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF)
        self.assertIn('move it on to Ready', self.publish()[0])

        def held(why):
            said, calls = self.publish()
            self.assertEqual(calls, [])
            self.assertNotIn('Ready', said)
            self.assertNotIn('proof posted', said)
            self.assertIn(why, said)
            self.assertTrue(claims.holding(self.ws, 'area', 'app', 'W-1', []))
            area(self.ws, 'W-2', 'app\n')
            self.assertIn('waits for the work area app, held by W-1', self.publish('W-2')[0])
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Ready', 'why': 'proved'})
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'po: one more column'})
        held('claimed the work area app')
        for _ in range(3):
            held('its work area was claimed again after it was posted')
        hand(self.ws, 'W-1', 'bbb2222')
        for _ in range(3):
            held('bbb2222 is the newest shared commit')
        self.assertIn('bbb2222 is the newest shared commit', self.told())
        self.assertEqual(lines(self.top / 'published'), ['W-1 aaa1111', 'W-1 bbb2222'])
        hand(self.ws, 'W-1', 'bbb2222', proof='**W-1: bbb2222 works**\n')
        self.assertIn('move it on to Ready', self.publish()[0])
        self.assertEqual(self.posted(), [self.PROOF, '**W-1: bbb2222 works**\n'])
        self.assertFalse(claims.holding(self.ws, 'area', 'app', 'W-1', []))

    def test_a_second_round_keeps_its_area_until_its_own_proof_is_posted(self):
        self.second_round(self.SHARES)

    def test_a_second_round_with_a_deploy_program_keeps_its_area_until_its_own_proof_is_posted(self):
        self.second_round(TEAM)
        self.assertEqual(lines(self.top / 'deployed')[-1], 'W-1 bbb2222 staging')

    def test_a_proof_already_on_the_item_is_not_posted_twice(self):
        hand(self.ws, 'W-1', proof=self.PROOF)
        self.publish()
        said, calls = self.publish()
        self.assertEqual(calls, [])
        self.assertIn('its proof is on the item already', said)
        self.assertNotIn('proof posted', said)
        self.assertIn('move it on to Ready', said)

    def upgraded(self, **record):
        """The item as an earlier version left it: its proof posted, the record holding the digest of the whole file."""
        store, _ = outward.progress(self.ws)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({'W-1': {'proof': outward.digest(self.PROOF), **record}}))

    def test_a_proof_an_older_version_posted_is_held_for_want_of_a_record_until_its_text_changes(self):
        self.upgraded(commit='aaa1111', review='R-W-1')
        for final in (False, True):
            hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF, final=final)
            said, calls = self.publish()
            self.assertEqual(calls, [])
            self.assertIn('no record says which commit it was posted for', said)
            self.assertNotIn('Ready', said)
        again = self.PROOF + 'Checked again at aaa1111.\n'
        hand(self.ws, 'W-1', 'aaa1111', proof=again)
        self.assertIn('move it on to Ready', self.publish()[0])
        self.assertEqual(self.posted(), [again])

    def test_an_item_with_no_commit_whose_proof_an_older_version_posted_goes_on(self):
        self.upgraded()
        hand(self.ws, 'W-1', proof=self.PROOF, final=False)
        said, calls = self.publish()
        self.assertEqual(calls, [])
        self.assertIn('move it on to Ready', said)
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Ready', 'why': 'evidence is in'})

    def test_a_proof_of_an_older_commit_stays_old_whatever_marks_or_blank_lines_are_added(self):
        self.team(self.SHARES)
        for item, final in (('W-1', True), ('W-2', False)):
            hand(self.ws, item, 'aaa1111', proof=self.PROOF, final=final)
            self.publish(item)
            for text in (self.PROOF, self.PROOF + '\n', '\n' + self.PROOF + '\n\n', self.PROOF + 'Status: final\n\n'):
                hand(self.ws, item, 'bbb2222', proof=text)
                said, calls = self.publish(item)
                self.assertEqual(calls, [], text)
                self.assertNotIn('Ready', said)
                self.assertIn('the worker adds one line above that, naming bbb2222 as checked again', said)
            self.assertIn('naming bbb2222 as checked again', self.told(item))
            again = self.PROOF + 'Checked again at bbb2222.\n'
            hand(self.ws, item, 'bbb2222', proof=again)
            self.assertIn('move it on to Ready', self.publish(item)[0])
            self.assertEqual(self.posted(item), [self.PROOF, again] if final else [again])

    def test_a_post_the_tracker_refuses_is_a_failure_and_is_tried_again(self):
        hand(self.ws, 'W-1', proof=self.PROOF)
        slot = self.ws / 'slots/tracker'
        real = slot.read_text()
        slot.write_text('#!/bin/sh\nexit 1\n')
        self.assertIn('its proof was not posted', self.publish(status=1)[0])
        slot.write_text(real)
        self.publish()
        self.assertEqual(self.posted(), [self.PROOF])

    def test_a_commit_is_shared_while_the_interim_proof_beside_it_stays_in(self):
        self.team(self.SHARES)
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF, final=False)
        said, calls = self.publish()
        self.assertEqual((calls, lines(self.top / 'published')), ([], ['W-1 aaa1111']))
        self.assertIn('its proof is not posted', said)

    def test_a_final_proof_handed_over_with_a_commit_to_deploy_is_said_to_wait_for_the_checks_there(self):
        self.team(TEAM)
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF)
        said, calls = self.publish()
        self.assertEqual(calls, [])
        self.assertIn('deployed aaa1111 to staging', said)
        self.assertIn('its proof is not posted: aaa1111 was only just deployed', said)
        self.assertIn('its proof is not posted: aaa1111 was only just deployed', self.told())
        self.publish()
        self.assertEqual(self.posted(), [self.PROOF])

    def test_an_interim_proof_beside_a_shared_commit_deploys_it_again_when_its_lock_was_released(self):
        self.team(TEAM)
        hand(self.ws, 'W-1', 'aaa1111')
        self.publish()
        outward.release(self.ws, item='W-1')
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF, final=False)
        said, calls = self.publish()
        self.assertEqual(calls, [])
        self.assertEqual(lines(self.top / 'deployed'), ['W-1 aaa1111 staging'] * 2)
        self.assertIn('is not `Status: final`', said)

    def test_a_final_proof_held_for_a_deploy_is_not_posted_once_a_newer_commit_is_shared(self):
        self.team(TEAM)
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF)
        self.publish()
        hand(self.ws, 'W-1', 'bbb2222')
        self.assertIn('bbb2222 is the newest shared commit', self.publish()[0])
        self.assertFalse(outward.undelivered(self.ws, 'W-1'))
        self.assertNotIn('Ready', self.publish()[0])
        self.assertEqual(self.posted(), [])
        hand(self.ws, 'W-1', 'bbb2222', proof='**W-1: bbb2222 works**\n')
        self.assertTrue(outward.undelivered(self.ws, 'W-1'))
        self.assertIn('move it on to Ready', self.publish()[0])
        self.assertEqual(self.posted(), ['**W-1: bbb2222 works**\n'])

    def test_the_status_line_counts_only_as_the_last_line_of_a_proof_that_holds_something(self):
        for text in (None, '', '\n', 'Status: final\n', 'x\nStatus: final once staging is read\n', 'the invoice says\nStatus: final\nx\n',
                     'x\nI will add Status: final\n', 'x\nStatus: interim\n', 'x\n```\nStatus: final\n```\n'):
            self.assertIsNone(outward.final_proof(text), text)
        for text in ('x\nStatus: final', 'x\r\nStatus: final \r\n\n'):
            self.assertEqual((outward.final_proof(text) or '').strip(), 'x', text)

    def test_a_question_goes_first_and_the_output_says_nothing_else_went_out(self):
        self.team(self.SHARES)
        area(self.ws, 'W-1', 'app\n')
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF, ask=GOOD)
        said, calls = self.publish()
        self.assertEqual([c[:2] for c in calls], [('ask', 'ask')])
        self.assertIn('nothing else it left went out', said)
        self.assertEqual(lines(self.top / 'published'), [])

    def test_a_proof_waits_with_the_work_area_another_item_holds_and_the_output_says_so(self):
        area(self.ws, 'W-2', 'app\n')
        self.publish('W-2')
        area(self.ws, 'W-1', 'app\n')
        hand(self.ws, 'W-1', proof=self.PROOF)
        said, calls = self.publish()
        self.assertEqual(calls, [])
        self.assertIn('nothing else it left goes out until then', said)

    def test_answers_lettered_in_upper_case_are_asked_and_the_reply_matches_in_either_case(self):
        upper = GOOD.replace('a) csv', 'A) Yes, csv').replace('b) json', 'B) json').replace('Recommended: a', 'Recommended: A')
        hand(self.ws, 'W-1', ask=upper)
        self.assertIn('asked a person', self.publish()[0])
        asked = next(e for events in approval.bridge_events(self.ws) for e in events if e.get('ev') == 'ask')
        self.assertEqual(([o[0] for o in asked['options']], asked['recommended']), (['a', 'b'], 'a'))
        self.assertEqual([approval.says_yes(r, asked['options'], 'W-1') for r in ('A', 'a', 'B', 'b')], [True, True, False, False])


class Rounds(test_run.Case):
    """A run's item through two rounds, every record included: it is Ready only on a proof of its newest shared commit."""
    review_finished = test_run.Confirm.review_finished

    def setUp(self):
        super().setUp()
        self.cmd('plan', 'W-1')

    def test_two_rounds_from_publish_to_the_tracker(self):
        self.team('owner_validation: off\ndecisions:\n  owner_validation: the owner reads each item in the tracker\n'
                  'run:\n  publish: agents/publish.sh\n')
        draft = Path(self.tmp.name) / 'r.md'
        draft.write_text('Add the export\n\nCloses W-1.\n')
        ref = self.slot('code-host', 'open-review', 'w-1-export', str(draft))[0]['review']
        (self.ws / 'agents').mkdir(exist_ok=True)
        (self.ws / 'agents/publish.sh').write_text(f'#!/bin/sh\necho {ref}\n')
        (self.ws / 'agents/publish.sh').chmod(0o755)
        self.slot('code-host', 'sim-check', ref, 'build', 'passed')
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'card', '--subject', 'W-1', '--session', 'w1'])
            (self.ws / 'sessions/W-1').mkdir(parents=True, exist_ok=True)
            (self.ws / 'sessions/W-1/qa-report.md').write_text(f"## Pass 1, head {self.slot('code-host', 'status', ref)[0]['head']}\n\nVerdict: PASS\n")
            event.main(['close', '--ws', str(self.ws), '--session', 'w1', '--outcome', 'done', '--goal-met', 'the CSV downloads'])
        self.review_finished(ref)
        state = lambda: self.slot('tracker', 'read', 'W-1')[0]['state']
        move = lambda to, why='evidence is in', status=0: self.write({'op': 'move', 'item': 'W-1', 'to': to, 'why': why}, status=status)

        def round_(commit, proof):
            hand(self.ws, 'W-1', commit, proof=proof)
            self.assertIn('move it on to Ready', self.cmd('publish', 'W-1'))
            self.assertIn('every row', self.cmd('confirm', 'W-1'))
            move('Ready')
            move('Ready for release')
            self.cmd('follow')
            self.assertEqual(state(), 'ready for release')
        move('Coding', 'dispatched')
        area(self.ws, 'W-1', 'code\n')
        self.cmd('publish', 'W-1')
        round_('aaa1111', '**W-1: aaa1111 works**\n')

        self.slot('tracker', 'move', 'W-1', 'in', 'progress')
        area(self.ws, 'W-1', 'code\n')
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'bbb2222')
        self.assertIn('bbb2222 is the newest shared commit', self.cmd('publish', 'W-1'))
        self.assertIn('bbb2222 is the newest shared commit', self.cmd('confirm', 'W-1', status=1))
        self.assertIn('bbb2222 is the newest shared commit', self.cmd('follow'))
        self.assertEqual(state(), 'in progress')
        for to in ('Ready', 'Peer review', 'Owner review', 'Ready for release'):
            self.assertIn('bbb2222 is the newest shared commit', move(to, status=1))
        self.assertEqual(run.Run(self.ws, 'export').phases()['W-1'], 'Ready for release')
        move('Coding', 'po: the header is wrong')
        self.cmd('follow')
        self.assertEqual(state(), 'in progress')
        round_('bbb2222', '**W-1: bbb2222 works**\n')
        self.assertEqual(len(self.slot('tracker', 'read', 'W-1')[0]['comments']), 2)

    def test_a_claim_after_the_proof_holds_no_move_and_neither_does_an_item_publish_never_shared(self):
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Ready', 'why': 'a person shared it'})
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'po: the header is wrong'})
        area(self.ws, 'W-1', 'code\n')
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'aaa1111', proof='**W-1: works**\n')
        self.cmd('publish', 'W-1')
        area(self.ws, 'W-1', 'code\n')
        self.assertIn('claimed the work area code', self.cmd('publish', 'W-1'))
        self.write({'op': 'move', 'item': 'W-1', 'to': 'Ready', 'why': 'evidence is in'})
        self.assertFalse(claims.holding(self.ws, 'area', 'code', 'W-1', []))

    def test_a_record_that_cannot_be_read_holds_the_move_and_says_so(self):
        store = outward.progress(self.ws)[0]
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text('not json')
        self.assertIn('cannot be read', self.write({'op': 'move', 'item': 'W-1', 'to': 'Ready', 'why': 'evidence is in'}, status=1))


UNREAD = 'cannot be read: a person repairs it. Removing it makes Trampo forget what every item asked, shared and posted'
DAMAGED = {
    'empty': '', 'not JSON': '{not json', 'nested too deep': '[' * 200000, 'a list': '[]',
    'an entry of text': '{"W-1": "x"}', 'an entry of null': '{"W-1": null}',
    'another item\'s entry': '{"W-2": "x"}', 'a nested proof': '{"W-1": {"commit": "aaa1111", "proof": {"p": 1}}}',
    'proofs of text': '{"W-1": {"commit": "aaa1111", "proof": "p", "proofs": "p"}}',
    'a commit in proofs': '{"W-1": {"commit": "aaa1111", "proof": "p", "proofs": {"p": 7}}}', 'no permission': None}


def damage(ws, text):
    """Put `text` in the place of the record; None leaves a record no one may read, which holds for root too as a folder."""
    f = agent.kept(ws) / 'outward.json'
    f.parent.mkdir(parents=True, exist_ok=True)
    if text is not None:
        f.write_text(text)
        return f
    f.unlink(missing_ok=True)
    f.mkdir()
    return f


class AtReady(test_run.Case):
    def setUp(self):
        super().setUp()
        self.top = Path(self.tmp.name)
        self.team('owner_validation: off\ndecisions:\n  owner_validation: the owner reads each item in the tracker\n'
                  'run:\n  publish: agents/publish.sh\n')
        programs(self.ws, self.top)
        self.cmd('plan', 'W-1')

    def tracker(self):
        return self.slot('tracker', 'read', 'W-1')[0]

    def move(self, to, why='evidence is in', status=0):
        return self.write({'op': 'move', 'item': 'W-1', 'to': to, 'why': why}, status=status)

    def share(self, commit, proof=None):
        hand(self.ws, 'W-1', commit, proof=proof)
        return self.cmd('publish', 'W-1')

    def at_ready(self):
        self.move('Coding', 'dispatched')
        self.share('aaa1111', '**W-1: aaa1111 works**\n')
        self.move('Ready')
        self.move('Ready for release')
        self.cmd('follow')
        self.assertEqual(self.tracker()['state'], 'ready for release')

    def typed(self, said, words):
        """Run the printed command that holds these words, as a shell would."""
        command = next(c for c in re.findall(r'`([^`]+)`', said) if words in c)
        r = subprocess.run(command, shell=True, capture_output=True, text=True, cwd=self.top)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout


class ReadyThenCommit(AtReady):
    """An item at Ready for release whose newest shared commit its posted proof does not cover is said, never moved alone."""
    seed, orders = 199, 8

    def test_every_command_says_a_commit_shared_after_the_proof_and_none_moves_the_item(self):
        self.at_ready()
        said = [self.share('bbb2222'), self.cmd('follow'), self.cmd('follow'), self.cmd('state'), self.cmd('state', 'W-1'),
                self.cmd('confirm', 'W-1', status=1), self.cmd('publish', 'W-1')]
        for text in said:
            self.assertIn('bbb2222 is the newest shared commit', text)
        self.assertIn('W-1: stays at ready for release: ', said[1])
        self.assertEqual(self.tracker()['state'], 'ready for release')
        self.assertEqual(run.Run(self.ws, 'export').phases()['W-1'], 'Ready for release')
        self.assertEqual((lines(self.top / 'published'), len(self.tracker()['comments'])), (['W-1 aaa1111', 'W-1 bbb2222'], 1))

    def test_the_printed_commands_send_the_item_back_or_post_its_new_proof(self):
        self.at_ready()
        self.share('bbb2222')
        said = self.cmd('follow')
        self.typed(said, 'Coding')
        self.assertIn('ready for release -> in progress', self.typed(said, 'follow'))
        self.assertNotIn('newest shared', self.cmd('follow') + self.cmd('state'))
        hand(self.ws, 'W-1', 'bbb2222', proof='**W-1: bbb2222 works**\n')
        self.assertIn('proof posted', self.typed(said, 'publish W-1'))
        self.move('Ready for release')
        self.assertIn('in progress -> ready for release', self.cmd('follow'))

    def test_a_later_commit_with_its_own_posted_proof_goes_on(self):
        self.at_ready()
        self.assertNotIn('does not cover', self.share('bbb2222', '**W-1: bbb2222 works**\n'))
        self.assertIn('already agrees', self.cmd('follow'))
        self.assertNotIn('does not cover', self.cmd('state'))

    def test_a_proof_posted_with_no_commit_on_record_names_the_commit_to_check(self):
        self.at_ready()
        store, done = outward.progress(self.ws)
        del done['W-1']['proofs']
        store.write_text(json.dumps(done))
        said = self.cmd('follow')
        self.assertIn('no record says which commit', said)
        self.assertIn('checks aaa1111', said)

    def test_an_item_with_no_posted_proof_is_left_as_before(self):
        self.move('Ready for release', 'a person shared it')
        self.cmd('follow')
        self.share('bbb2222')
        self.assertIn('already agrees', self.cmd('follow'))
        self.assertNotIn('does not cover', self.cmd('state'))

    def test_a_tracker_that_cannot_be_read_changes_nothing_and_is_said_with_the_old_proof(self):
        self.at_ready()
        self.share('bbb2222')
        (self.ws / 'slots/tracker').rename(self.top / 'tracker')
        said = self.cmd('follow')
        (self.top / 'tracker').rename(self.ws / 'slots/tracker')
        self.assertIn('the tracker slot did not answer', said)
        self.assertIn('bbb2222 is the newest shared commit', said)
        self.assertNotIn('ask a person to set it', said)
        self.assertEqual(self.tracker()['state'], 'ready for release')

    def test_a_parked_item_the_tracker_still_shows_at_ready_for_release_is_said(self):
        self.at_ready()
        self.move('parked', 'waits for a person')
        self.assertIn('already agrees', self.cmd('follow'))
        self.share('bbb2222')
        self.assertIn('W-1: stays at ready for release: ', self.cmd('follow'))

    def test_what_a_person_moved_or_released_stays(self):
        self.at_ready()
        self.share('bbb2222')
        self.slot('tracker', 'move', 'W-1', 'in', 'review')
        self.assertIn('W-1: stays at in review: ', self.cmd('follow'))
        self.slot('tracker', 'move', 'W-1', 'done')
        self.assertIn('already agrees', self.cmd('follow'))
        self.assertEqual(self.tracker()['state'], 'done')
        self.move('Released', 'a person released it')
        self.assertNotIn('does not cover', self.cmd('follow') + self.cmd('state'))

    def test_the_run_merges_no_item_on_an_old_proof(self):
        self.at_ready()
        self.share('bbb2222')
        with mock.patch('slot.merge_refusal', return_value=None), mock.patch('slot.main', return_value=0) as merged:
            self.assertIn('bbb2222 is the newest shared commit', self.cmd('merge', 'W-1', status=1))
            self.assertFalse(merged.called)
            self.share('bbb2222', '**W-1: bbb2222 works**\n')
            self.cmd('merge', 'W-1')
            self.assertTrue(merged.called)

    def test_a_damaged_record_holds_the_item_in_every_command_and_names_the_file(self):
        self.at_ready()
        for what, text in DAMAGED.items():
            f = damage(self.ws, text)
            for args, status in ((('state',), 0), (('state', 'W-1'), 0), (('follow',), 0), (('merge', 'W-1'), 1), (('publish', 'W-1'), 1),
                                 (('confirm', 'W-1'), 1)):
                with self.subTest(what, args=args), mock.patch('slot.main', return_value=0) as merged:
                    said = self.cmd(*args, status=status)
                    self.assertIn(f'{f} {UNREAD}', said)
                    self.assertNotIn('publish W-1', said)
                    self.assertFalse(merged.called)
            if text is not None:
                self.assertEqual(f.read_text(), text)
        self.assertEqual((lines(self.top / 'published'), len(self.tracker()['comments'])), (['W-1 aaa1111'], 1))

    def test_an_old_proof_at_ready_is_always_said_and_no_outward_act_happens_twice(self):
        standing = run.LADDER[run.LADDER.index('Ready'):run.LADDER.index('Merged')]
        # the commits of the records are not under test and take most of the time
        quick = mock.patch.object(common, 'storage_of', return_value='folder')
        quick.start()
        self.addCleanup(quick.stop)
        random, old, orders = Random(self.seed), 0, self.orders
        for n in range(orders):
            item = self.slot('tracker', 'create', str(self.draft(n)))[0]['id']
            self.cmd('plan', item)
            self.write({'op': 'move', 'item': item, 'to': 'Coding', 'why': 'dispatched'})
            shared, proofs, file, phase, trail = [], [], None, 'Coding', []
            for step in range(12):
                act = random.choice(('commit', 'commit', 'both', 'proof', 'publish', 'Ready for release', 'Ready for release', 'Coding', 'by hand'))
                trail.append(act)
                left = shared[-1] if shared else None
                if act in ('commit', 'both'):
                    left = f'{n:02x}{step:02x}abc'
                    hand(self.ws, item, left)
                if act in ('both', 'proof'):
                    file = (f'proof {n} {step}\n', left)
                    hand(self.ws, item, proof=file[0])
                if act in ('commit', 'both', 'proof', 'publish'):
                    said = self.cmd('publish', item)
                    shared += [left] if left and left not in shared else []
                    if file and file not in proofs and file[1] == (shared[-1] if shared else None):
                        proofs.append(file)
                elif act == 'by hand':
                    self.slot('tracker', 'move', item, *random.choice(('in review', 'ready for release')).split())
                    said = None
                else:
                    gap = bool(proofs and shared and proofs[-1][1] != shared[-1])
                    refused = act != 'Coding' and gap
                    self.write({'op': 'move', 'item': item, 'to': act, 'why': 'reopen: again'}, status=int(refused))
                    phase, said = phase if refused else act, None
                stale = bool(phase in standing and proofs and shared and proofs[-1][1] != shared[-1])
                old += stale
                before = self.slot('tracker', 'read', item)[0]['state']
                for text in filter(None, (said, self.cmd('state', item), self.cmd('follow'))):
                    own = '\n'.join(l for l in text.splitlines() if item in l)
                    self.assertEqual('To send it back' in own, stale, (n, trail, own))
                row = self.slot('tracker', 'read', item)[0]
                self.assertTrue(not stale or row['state'] == before, (n, trail))
                self.assertNotIn(f'{item}: {row["state"]} ->', self.cmd('follow'), (n, trail))
                self.assertEqual(len(row.get('comments') or []), len(proofs), (n, trail))
            sent = [l.split()[1] for l in lines(self.top / 'published') if l.split()[0] == item]
            self.assertEqual(sent, shared, trail)
            self.write({'op': 'move', 'item': item, 'to': 'Done', 'why': 'a person closed it'})
        self.assertGreater(old, orders)

    def draft(self, n):
        f = self.top / 'draft.md'
        f.write_text(f'title: Item {n}\nneeds: \n\nbody\n')
        return f


class ReadyWithoutProof(AtReady):
    """An item whose proof.md holds a text that was never posted is refused at Ready, with the command that posts it."""
    WHY = 'the present text of sessions/W-1/proof.md was never posted on the item from this copy of the workspace'
    PROOF = '**W-1: aaa1111 works**\n'

    def held(self, *ways):
        """Every way to Ready says why and prints the command."""
        for args, status in ways or ((('confirm', 'W-1'), 1), (('follow',), 0), (('state', 'W-1'), 0), (('merge', 'W-1'), 1)):
            with self.subTest(args=args), mock.patch('slot.merge_refusal', return_value='not under test'):
                said = self.cmd(*args, status=status)
                self.assertIn(self.WHY, said)
                self.assertRegex(said, r'`[^`]+ publish W-1` posts it, or says what it still needs')
        for to in ('Ready', 'Ready for release'):
            with self.subTest(to):
                said = self.move(to, status=1)
                self.assertIn(f'W-1 does not move to {to}: {self.WHY}', said)
        return said

    def free(self):
        self.assertNotIn(self.WHY, self.cmd('confirm', 'W-1', status=1))
        self.move('Ready')
        self.move('Ready for release')
        self.assertNotIn(self.WHY, self.cmd('state', 'W-1') + self.cmd('follow'))

    def test_a_held_proof_keeps_the_item_from_ready_until_the_printed_command_posts_it(self):
        self.move('Coding', 'dispatched')
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF, final=False)
        self.cmd('publish', 'W-1')
        said = self.held((('confirm', 'W-1'), 1))
        hand(self.ws, 'W-1', proof=self.PROOF)
        self.assertIn('proof posted', self.typed(said, 'publish W-1'))
        self.free()

    def test_a_proof_nobody_published_keeps_the_item_from_ready(self):
        for commit in (None, 'aaa1111'):
            hand(self.ws, 'W-1', commit, proof=self.PROOF)
            self.held((('confirm', 'W-1'), 1))

    def test_a_proof_changed_at_ready_for_release_is_said_by_every_command_and_held(self):
        self.at_ready()
        hand(self.ws, 'W-1', proof=self.PROOF + 'And the header.\n')
        self.assertNotIn('To send it back', self.held())
        self.assertIn('proof posted', self.cmd('publish', 'W-1'))
        self.free()

    def test_line_ends_blank_lines_and_the_last_line_make_no_new_text(self):
        self.at_ready()
        f = self.ws / 'sessions/W-1/proof.md'
        for text in (self.PROOF, f'{self.PROOF}\n\nStatus: final\n\n', f'{self.PROOF}And more.\nStatus: final\n'):
            hand(self.ws, 'W-1', proof=text)
            self.cmd('publish', 'W-1')
            with self.subTest(text):
                f.write_bytes(text.replace('\n', '\r\n').encode())
                self.free()

    def test_a_post_the_tracker_refused_is_no_post(self):
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF)
        with mock.patch.object(run, 'slot_rows', return_value=None):
            self.assertIn('the tracker refused it', self.cmd('publish', 'W-1', status=1))
        said = self.held((('confirm', 'W-1'), 1))
        self.assertIn('proof posted', self.typed(said, 'publish W-1'))
        self.free()

    def test_an_item_with_no_proof_file_goes_on_whatever_else_its_record_holds(self):
        hand(self.ws, 'W-1', '`aaa1111`')
        self.free()

    def test_a_proof_that_is_a_link_holds_the_item(self):
        hand(self.ws, 'W-1', 'aaa1111')
        os.symlink(self.ws / 'workspace.yaml', self.ws / 'sessions/W-1/proof.md')
        self.assertIn('sessions/W-1/proof.md is a link', self.move('Ready', status=1))

    def test_an_item_whose_own_files_cannot_be_read_is_held_and_the_others_go_on(self):
        self.cmd('plan', 'W-1', 'W-2')
        self.move('Ready')
        self.write({'op': 'move', 'item': 'W-2', 'to': 'Coding', 'why': 'dispatched'})
        d = self.ws / 'sessions/W-1'
        d.mkdir(parents=True, exist_ok=True)

        def as_folder():
            (d / 'proof.md').mkdir()

        def no_permission():
            (d / 'proof.md').rmdir()
            (d / 'proof.md').write_text(self.PROOF)
            (d / 'proof.md').chmod(0)

        def closed_folder():
            d.chmod(0o600)
        for made in (as_folder, *(() if os.geteuid() == 0 else (no_permission, closed_folder))):
            made()
            self.reads(d, made.__name__)

    def reads(self, d, how):
        try:
            for args, status in ((('state',), 0), (('state', 'W-1'), 0), (('follow',), 0), (('confirm', 'W-1'), 1), (('merge', 'W-1'), 1)):
                with self.subTest(how, args=args):
                    if args[0] == 'merge':
                        with mock.patch.object(run.Run, 'phases', return_value={'W-1': 'Ready for release'}), \
                                mock.patch.object(run.Run, 'ledger', return_value={'W-1': {'review': 'R-1'}}):
                            said = self.cmd(*args, status=status)
                    else:
                        said = self.cmd(*args, status=status)
                    self.assertRegex(said, r'sessions/W-1/\S+ (is not a|cannot be|could not be)')
                    if args == ('state',):
                        self.assertIn('W-2: Coding', said)
            with self.subTest(how, args='write'):
                self.assertIn('sessions/W-1/proof.md ', self.move('Ready for release', status=1))
        finally:
            d.chmod(0o700)

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_a_report_that_cannot_be_read_is_named_by_confirm(self):
        hand(self.ws, 'W-1', 'aaa1111')
        for name in ('report.md', 'qa-report.md'):
            f = self.ws / 'sessions/W-1' / name
            f.write_text('Commit: aaa1111')
            f.chmod(0)
            with self.subTest(name):
                self.assertIn(f'sessions/W-1/{name} cannot be read', self.cmd('confirm', 'W-1', status=1))
            f.chmod(0o600)

    def test_a_proof_first_handed_over_with_an_older_commit_is_told_the_step_that_posts_it(self):
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF)
        with mock.patch.object(run, 'slot_rows', return_value=None):
            self.cmd('publish', 'W-1', status=1)
        hand(self.ws, 'W-1', 'bbb2222')
        said = self.typed(self.held((('confirm', 'W-1'), 1)), 'publish W-1')
        self.assertIn('writes the proof anew', said)
        hand(self.ws, 'W-1', proof=self.PROOF + 'Checked again at bbb2222.\n')
        self.assertIn('proof posted', self.cmd('publish', 'W-1'))
        self.free()

    def test_a_post_cut_off_after_the_tracker_took_it_is_held_and_sent_once_more(self):
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF)
        real = run.slot_rows

        def cut(ws, slot, verb, *args):
            rows = real(ws, slot, verb, *args)
            if verb == 'comment':
                raise KeyboardInterrupt
            return rows
        with mock.patch.object(run, 'slot_rows', cut), self.assertRaises(KeyboardInterrupt):
            self.cmd('publish', 'W-1')
        said = self.held((('confirm', 'W-1'), 1))
        self.assertIn('proof posted', self.typed(said, 'publish W-1'))
        self.assertEqual([c['text'] for c in self.tracker()['comments']], [self.PROOF] * 2)
        self.free()

    def test_an_upgrade_in_mid_run_leaves_a_printed_way_on(self):
        self.move('Ready', 'an older version let it')
        hand(self.ws, 'W-1', 'aaa1111', proof=self.PROOF, final=False)
        store = outward.progress(self.ws)[0]
        store.parent.mkdir(parents=True, exist_ok=True)
        for record in ({'commit': 'aaa1111', 'review': 'R-W-1'}, {}):
            store.write_text(json.dumps({'W-1': record}))
            said = self.held((('confirm', 'W-1'), 1), (('follow',), 0), (('state',), 0))
        hand(self.ws, 'W-1', proof=self.PROOF)
        self.typed(said, 'publish W-1')
        self.free()

    def test_a_proof_an_earlier_version_posted_counts_by_the_digest_it_kept(self):
        hand(self.ws, 'W-1', proof=self.PROOF, final=False)
        store = outward.progress(self.ws)[0]
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({'W-1': {'proof': outward.digest(self.PROOF)}}))
        self.free()


class PublishNamesRepository(test_run.Case):
    """With more than one repository, the publish program is told the item's repository and prints <repository>#<number>."""
    SAID = 'name the repository: <repository>#<number>'

    def setUp(self):
        super().setUp()
        self.cmd('plan', 'W-1')
        self.top = Path(self.tmp.name)
        programs(self.ws, self.top)
        self.team(TEAM)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)
        hand(self.ws, 'W-1', 'aaa1111')

    def prints(self, last):
        f = self.ws / 'agents/publish.sh'
        f.write_text(f'#!/bin/sh\necho "$*" >> {self.top}/published\necho "{last}"\n')

    def two(self):
        cfg = self.ws / 'workspace.yaml'
        line = f'  - {self.code.resolve()}\n'
        cfg.write_text(cfg.read_text().replace(line, line + '  - git@host.invalid:team/docs.git\n'))

    def review(self):
        return run.Run(self.ws, 'export').ledger()['W-1']['review']

    def test_the_program_is_given_the_repository_the_items_work_area_names(self):
        self.two()
        area(self.ws, 'W-1', 'docs\n- guides\n')
        self.prints('$4#7')
        self.assertIn('claimed the work area docs (guides)', self.cmd('publish', 'W-1'))
        self.assertIn('docs#7', self.cmd('publish', 'W-1'))
        self.assertEqual(lines(self.top / 'published'), ['-- W-1 aaa1111 docs'])
        self.assertEqual(self.review(), 'docs#7')

    def test_an_id_printed_without_a_repository_name_is_not_recorded_and_the_item_is_told(self):
        self.two()
        area(self.ws, 'W-1', 'code\n')
        self.prints('7')
        self.cmd('publish', 'W-1')
        told = f'the publish program printed 7: {self.SAID}'
        self.assertIn(told, self.cmd('publish', 'W-1', status=1))
        self.assertIn(told, (self.ws / 'sessions/W-1/outward.md').read_text())
        self.assertEqual(self.review(), '')
        self.prints('code#7')
        self.cmd('publish', 'W-1')
        self.assertEqual(self.review(), 'code#7')
        self.assertEqual(lines(self.top / 'published'), ['-- W-1 aaa1111 code'] * 2)

    def test_an_item_with_no_work_area_or_one_naming_no_declared_repository_is_not_published(self):
        self.two()
        self.prints('code#7')
        self.assertIn('names no repository', self.cmd('publish', 'W-1', status=1))
        area(self.ws, 'W-1', 'site\n')
        self.cmd('publish', 'W-1')
        self.assertIn('site, which is not a repository the team declares', self.cmd('publish', 'W-1', status=1))
        self.assertEqual(lines(self.top / 'published'), [])
        self.assertEqual(self.review(), '')

    def test_with_no_publish_program_a_work_area_that_is_no_declared_repository_holds_nothing_back(self):
        self.two()
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(''.join(l for l in cfg.read_text().splitlines(True) if 'agents/publish.sh' not in l))
        area(self.ws, 'W-1', 'site\n')
        self.cmd('publish', 'W-1')
        said = self.cmd('publish', 'W-1')
        self.assertIn('names no program, so aaa1111 is not shared: a person shares it', said)
        self.assertNotIn('not a repository', said)
        self.assertIn('nothing new', self.cmd('publish', 'W-1'))

    def test_with_one_repository_the_program_is_given_the_item_and_the_commit_and_a_bare_id_is_fine(self):
        self.prints('7')
        self.cmd('publish', 'W-1')
        self.assertEqual(lines(self.top / 'published'), ['-- W-1 aaa1111'])
        self.assertEqual(self.review(), '7')

def refusing(ws, name='pre-push', body='exit 1'):
    f = ws / '.git/hooks' / name
    f.parent.mkdir(exist_ok=True)
    f.write_text(f'#!/bin/sh\n{body}\n')
    f.chmod(0o755)
    return f


def with_origin(ws, top):
    origin = top / 'origin.git'
    testenv.sh(ws, 'git', 'add', '-A')
    testenv.sh(ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'all')
    testenv.sh(ws, 'git', 'clone', '-q', '--bare', str(ws), str(origin))
    testenv.sh(ws, 'git', 'remote', 'add', 'origin', str(origin))
    testenv.sh(ws, 'git', 'fetch', '-q', 'origin')


def start_over(ws):
    """The sync a refused push left waiting, dropped, where this version leaves one."""
    subprocess.run([sys.executable, '-B', str(HERE / 'sync.py'), str(ws), '--abort'], capture_output=True)


class ClaimNotShared(test_run.Case):
    """What publish says when its own claim never reached the team's copy."""
    REFUSAL = 'the check says: a date has no time'

    def setUp(self):
        super().setUp()
        self.cmd('plan', 'W-1', 'W-2')
        self.top = Path(self.tmp.name)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)
        area(self.ws, 'W-1', 'app\n')

    def shared(self):
        with_origin(self.ws, self.top)
        return refusing(self.ws, body=f'echo "{self.REFUSAL}" >&2; exit 1')

    def test_a_work_area_whose_claim_is_refused_fails_with_what_the_sync_said_and_is_granted_once_it_goes_out(self):
        hook = self.shared()
        said = self.cmd('publish', 'W-1', status=1)
        self.assertEqual(said.count(self.REFUSAL), 1, said)
        self.assertIn('W-1: the claim on the work area app could not be shared', said)
        for wrong in ('held by', 'waits for', 'releases its claim', 'claimed the work area'):
            self.assertNotIn(wrong, said)
        self.assertFalse(claims.holding(self.ws, 'area', 'app', 'W-1', []))
        hook.unlink()
        start_over(self.ws)
        self.assertIn('claimed the work area app', self.cmd('publish', 'W-1'))

    def test_a_test_environment_whose_claim_is_refused_fails_the_same_way_and_deploys_nothing(self):
        programs(self.ws, self.top)
        self.team(TEAM)
        hook = self.shared()
        hook.unlink()
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'aaa1111')
        refusing(self.ws, body=f'echo "{self.REFUSAL}" >&2; exit 1')
        said = self.cmd('publish', 'W-1', status=1)
        self.assertEqual(said.count(self.REFUSAL), 1, said)
        self.assertIn('W-1: the claim on the test environment staging could not be shared', said)
        self.assertNotIn('held by', said)
        self.assertEqual((lines(self.top / 'deployed'), machine()), ([], []))

    def test_a_refused_claim_that_another_sync_shared_is_granted_once_at_the_next_publish(self):
        hook = self.shared()
        self.cmd('publish', 'W-1', status=1)
        hook.unlink()
        start_over(self.ws)
        self.assertEqual(agent.synced(self.ws)[0], 0)
        told = lambda: (self.ws / 'sessions/W-1/outward.md').read_text().count('the work area app is yours')
        self.assertIn('claimed the work area app', self.cmd('publish', 'W-1'))
        self.assertEqual(told(), 1)
        self.assertIn('handed over nothing new', self.cmd('publish', 'W-1'))
        self.assertEqual(told(), 1)

    def test_a_refused_test_environment_says_that_the_commit_was_shared(self):
        programs(self.ws, self.top)
        self.team(TEAM)
        self.shared().unlink()
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'aaa1111')
        refusing(self.ws)
        for _ in range(2):
            said = self.cmd('publish', 'W-1', status=1)
            self.assertIn('its commit is shared but not deployed', said)
            self.assertNotIn('nothing it left went out', said)
        self.assertEqual(lines(self.top / 'published'), ['W-1 aaa1111'])

    def test_a_claim_a_commit_hook_refused_is_a_failure_and_is_committed_at_the_next_publish(self):
        programs(self.ws, self.top)
        self.team(TEAM)
        self.shared().unlink()
        self.cmd('publish', 'W-1')
        hand(self.ws, 'W-1', 'aaa1111')
        hook = refusing(self.ws, 'pre-commit', f'echo "{self.REFUSAL}" >&2; exit 1')
        for _ in range(2):
            said = self.cmd('publish', 'W-1', status=1)
            self.assertEqual((said.count(self.REFUSAL), 'held by' in said), (1, False), said)
        hook.unlink()
        self.assertIn('deployed aaa1111 to staging', self.cmd('publish', 'W-1'))
        self.assertEqual(testenv.sh(self.ws, 'git', 'status', '--porcelain', '--', claims.DIR), '')

    def test_a_sync_that_fails_without_a_word_is_a_failure(self):
        self.shared()
        with mock.patch.object(agent, 'synced', return_value=(-9, '')):
            said = self.cmd('publish', 'W-1', status=1)
        self.assertIn('sync.py ended with code -9 and said nothing', said)
        self.assertNotIn('held by', said)

    def test_a_claim_another_item_holds_still_waits_with_the_push_refused_or_not(self):
        hook = self.shared()
        hook.unlink()
        self.cmd('publish', 'W-1')
        area(self.ws, 'W-2', 'app\n')
        want = ('W-2: waits for the work area app, held by W-1\n'
                'W-2: run publish again once the item it waits on releases its claim: nothing else it left goes out until then\n')
        self.assertEqual(self.cmd('publish', 'W-2'), want)
        refusing(self.ws)
        testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'not shared')
        self.assertEqual(self.cmd('publish', 'W-2'), want)

    def test_a_claim_kept_back_by_another_sync_is_tried_again(self):
        self.shared().unlink()
        lock = self.ws / '.git' / 'trampo-sync.lock'
        lock.mkdir()
        (lock / 'pid').write_text(str(os.getpid()))
        said = self.cmd('publish', 'W-1')
        self.assertIn("this copy's claim is not shared yet, so it is tried again", said)
        self.assertIn('W-1: run publish again: nothing else', said)
        self.assertNotIn('the item it waits on', said)
        shutil.rmtree(lock)
        self.assertIn('claimed the work area app', self.cmd('publish', 'W-1'))

    def test_a_sync_that_ends_in_time_out_is_a_failure_that_says_so(self):
        self.shared()
        real = subprocess.run

        def run_(args, *a, **kw):
            if str(agent.SYNC) in args:
                raise subprocess.TimeoutExpired(args, 300)
            return real(args, *a, **kw)
        with mock.patch.object(agent.subprocess, 'run', run_):
            self.assertIn('gave no answer', self.cmd('publish', 'W-1', status=1))

    def test_a_sync_that_fails_after_the_claim_went_out_grants_it(self):
        self.shared().unlink()
        real = agent.synced
        with mock.patch.object(agent, 'synced', lambda ws: (real(ws) and 1, 'a later step failed')):
            self.assertIn('claimed the work area app', self.cmd('publish', 'W-1'))


class ReleaseEvery(test_run.Case):
    """A release frees every claim of its item on the team's copy, whichever of them were ever committed."""
    EVERY = {('area', 'app'), ('env', 'staging'), ('ports', '20000'), ('worker', 'item:W-1')}

    def setUp(self):
        super().setUp()
        self.top = Path(self.tmp.name)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)
        with_origin(self.ws, self.top)

    def take(self, *wanted, item='W-1'):
        for kind, key in wanted:
            (outward.take(self.ws, key, item, 'run r') if kind == 'env' else claims.take(self.ws, kind, key, item, 'run r'))

    def held(self, item='W-1'):
        """The item's claims, on the team's copy and in this one."""
        testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')
        return tuple({(r['kind'], r['key']) for _, r in rows if r['item'] == item} for rows in (claims.shared(self.ws), claims.local(self.ws)))

    def status(self):
        return testenv.sh(self.ws, 'git', 'status', '--porcelain')

    def test_a_release_frees_the_committed_claims_beside_any_kind_that_never_was(self):
        for refused in (('env', 'ports'), ('area', 'worker')):
            with self.subTest(refused=refused):
                never = {c for c in self.EVERY if c[0] in refused}
                self.take(*self.EVERY - never)
                hook = refusing(self.ws, 'pre-commit')
                self.take(*never)
                hook.unlink()
                self.assertEqual(self.held()[0], self.EVERY - never)
                self.take(('area', 'other'), item='W-2')
                outward.release(self.ws, item='W-1')
                self.assertEqual(self.held(), (set(), set()))
                self.assertEqual(self.held('W-2'), ({('area', 'other')},) * 2)
                self.assertEqual((self.status(), machine()), ('', []))

    def test_a_release_leaves_the_staged_and_changed_files_of_others_and_another_copys_claim(self):
        testenv.sh(self.ws, 'git', 'remote', 'remove', 'origin')
        with mock.patch.object(claims, 'copy_of', lambda ws: 'another-copy'):
            self.take(('area', 'theirs'))
        with mock.patch.object(claims, 'clash', lambda a, b: False):
            self.take(('area', 'app'))
        for name in ('staged.txt', 'new.txt'):
            (self.ws / name).write_text('x')
        testenv.sh(self.ws, 'git', 'add', 'staged.txt')
        hook = refusing(self.ws, 'pre-commit')
        with mock.patch.object(claims, 'clash', lambda a, b: False):
            self.take(('ports', '20000'))
        hook.unlink()
        self.assertEqual(claims.release(self.ws, item='W-1', kinds=('area',)), [('area', 'app')])
        claims.release(self.ws, item='W-1')
        self.assertEqual([r['key'] for rows in (claims.shared(self.ws), claims.local(self.ws)) for _, r in rows], ['theirs'] * 2)
        self.assertEqual(self.status().split('\n'), ['A  staged.txt', '?? new.txt'])

    def test_a_release_a_commit_hook_refuses_loses_nothing_reports_nothing_and_goes_through_the_next_time(self):
        self.take(*self.EVERY - {('ports', '20000')})
        claims.update(self.ws, 'env', 'staging', 'W-1', commit='aaa1111')
        hook = refusing(self.ws, 'pre-commit')
        claims.update(self.ws, 'env', 'staging', 'W-1', commit='bbb2222')
        self.take(('ports', '20000'))
        self.assertEqual(outward.release(self.ws, item='W-1'), [])
        self.assertEqual(self.held(), (self.EVERY - {('ports', '20000')},) * 2)
        self.assertEqual((machine(), claims.own(self.ws, 'ports', 'W-1')), (['staging'], []))
        self.assertIn('bbb2222', ''.join(f.read_text() for f in (self.ws / claims.DIR).glob('*.json')))
        swept = claims.swept(self.ws, lambda item: True, lambda holder: None, 8, time.time())[0]
        self.assertEqual((len(swept), [l for l in swept if 'not released yet' not in l]), (3, []))
        hook.unlink()
        self.assertEqual(outward.release(self.ws, item='W-1'), ['staging'])
        self.assertEqual((self.held(), machine(), self.status()), ((set(), set()), [], ''))

    def test_a_release_whose_push_is_refused_is_not_reported_and_goes_out_with_the_next_sync(self):
        self.take(('area', 'app'), ('env', 'staging'))
        hook = refusing(self.ws)
        self.assertEqual(outward.release(self.ws, item='W-1'), [])
        self.assertEqual(self.held()[0], {('area', 'app'), ('env', 'staging')})
        hook.unlink()
        self.assertEqual(agent.synced(self.ws)[0], 0)
        self.assertEqual(self.held(), (set(), set()))

    def test_an_agents_release_loses_no_claim_when_its_state_commit_is_refused(self):
        claims.take(self.ws, 'worker', 'item:W-1', 'W-1', 'agent card-agent')
        hook = refusing(self.ws, 'pre-commit')
        claims.take(self.ws, 'area', 'app', 'W-1', 'agent card-agent')
        self.assertEqual(agent.share(self.ws, 'card-agent', time.time()), ['card-agent: its state could not be committed'])
        self.assertEqual(self.held(), ({('worker', 'item:W-1')},) * 2)
        hook.unlink()
        self.assertEqual((agent.share(self.ws, 'card-agent', time.time()), self.held()), ([], (set(), set())))

    def taken_over(self, trouble):
        """The agent let W-1 go while git refused its state commit, or has not ticked yet, and a run publishes W-1."""
        agents = 'agent card-agent'
        programs(self.ws, self.top)
        self.team(TEAM)
        self.cmd('plan', 'W-1', 'W-2')
        for item in ('W-1', 'W-2'):
            area(self.ws, item, 'app\n')
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'the run')
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'HEAD:main')
        claims.take(self.ws, 'worker', 'item:W-1', 'W-1', agents)
        claims.update(self.ws, 'worker', 'item:W-1', 'W-1', session=str(uuid.UUID(int=1, version=4)))
        claims.take(self.ws, 'area', 'app', 'W-1', agents)
        outward.take(self.ws, 'staging', 'W-1', agents)
        outward.deployed(self.ws, 'staging', 'W-1', 'aaa1111')
        lock = self.ws / '.git/index.lock'
        if trouble:
            lock.write_text('') if trouble == 'lock' else refusing(self.ws, 'pre-commit')
            agent.share(self.ws, 'card-agent', time.time())
            self.assertEqual(self.held()[1], {('worker', 'item:W-1'), ('area', 'app'), ('env', 'staging')})
            (lock if trouble == 'lock' else self.ws / '.git/hooks/pre-commit').unlink()

    def test_a_claim_taken_over_from_an_agent_is_its_new_holders_and_the_agents_next_tick_frees_none_of_it(self):
        for trouble in ('hook', 'lock', ''):
            with self.subTest(trouble=trouble):
                self.taken_over(trouble)
                self.assertIn('is still claimed by agent card-agent', outward.area_waits(
                    self.ws, 'W-1', 'publish W-1', lambda: (claims.shared(self.ws), claims.local(self.ws))))
                hand(self.ws, 'W-1', 'aaa1111')
                self.cmd('publish', 'W-1')
                self.assertEqual(claims.holder_state(self.ws, claims.holding(self.ws, 'area', 'app', 'W-1'), []), 'unclear')
                self.assertEqual(agent.share(self.ws, 'card-agent', time.time()), [])
                mine = {('area', 'app'), ('env', 'staging')}
                self.assertEqual(self.held(), (mine, mine))
                self.assertEqual({r['holder'] for _, r in claims.shared(self.ws)}, {'run export'})
                self.assertTrue(outward.holding(self.ws, 'staging', 'W-1'))
                self.assertIn('held by W-1', self.cmd('publish', 'W-2'))
                outward.release(self.ws, item='W-1')
                (self.ws / 'sessions/W-1/report.md').unlink()

    def second_copy(self):
        there = self.top / 'second'
        testenv.sh(self.top, 'git', 'clone', '-q', str(self.top / 'origin.git'), str(there))
        for key, value in (('user.name', 'Mon Agent'), ('user.email', 'mon@example.invalid')):
            testenv.sh(there, 'git', 'config', key, value)
        return there

    def test_a_claim_another_copy_freed_is_taken_anew_by_its_next_holder_and_stops_no_sync(self):
        self.cmd('plan', 'W-1', 'W-2')
        area(self.ws, 'W-1', 'app\n')
        area(self.ws, 'W-2', 'lib\n')
        there = self.second_copy()
        claims.take(self.ws, 'area', 'app', 'W-1', 'agent card-agent')
        claims.level(there)
        claims.drop(there, [n for n, _ in claims.shared(there)], 'released')
        self.cmd('publish', 'W-1')
        self.assertIn('claimed the work area lib', self.cmd('publish', 'W-2'))
        self.assertEqual((agent.synced(self.ws)[0], self.held()), (0, ({('area', 'app')},) * 2))
        self.assertEqual({r['holder'] for _, r in claims.shared(self.ws)}, {'run export'})

    def test_a_claim_another_copys_item_has_by_now_is_waited_for(self):
        there = self.second_copy()
        claims.take(self.ws, 'area', 'app', 'W-1', 'agent card-agent')
        claims.level(there)
        claims.drop(there, [n for n, _ in claims.shared(there)], 'released')
        self.assertIsNone(claims.take(there, 'area', 'app', 'W-2', 'run r'))
        self.assertEqual((claims.take(self.ws, 'area', 'app', 'W-1', 'run r') or {}).get('item'), 'W-2')
        self.assertEqual((self.held(), self.status()), ((set(), set()), ''))

    def test_a_new_holder_changes_nothing_while_the_sync_before_it_fails(self):
        claims.take(self.ws, 'area', 'app', 'W-1', 'agent card-agent')
        before = claims.local(self.ws), testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        for code, want in ((1, {**claims.UNSHARED, 'refused': 'no answer'}), (None, {**claims.UNSHARED, 'refused': 'no answer'}),
                           (claims.ANOTHER_SYNC_RUNS, claims.UNSHARED)):
            with mock.patch.object(agent, 'synced', return_value=(code, 'no answer')):
                self.assertEqual(claims.take(self.ws, 'area', 'app', 'W-1', 'run r'), want)
            self.assertEqual((claims.local(self.ws), testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')), before)
        self.assertIsNone(claims.take(self.ws, 'area', 'app', 'W-1', 'run r'))
        with mock.patch.object(agent, 'synced') as synced:
            self.assertIsNone(claims.take(self.ws, 'area', 'app', 'W-1', 'run r'))
        synced.assert_not_called()

    def test_a_claim_whose_new_holder_was_not_committed_is_not_held_and_is_still_the_last_ones_to_free(self):
        self.take(*self.EVERY)
        hook = refusing(self.ws, 'pre-commit')
        for kind, key in self.EVERY - {('env', 'staging')}:
            self.assertIn('refused', claims.take(self.ws, kind, key, 'W-1', 'run b') or {})
        self.assertIn('refused', outward.take(self.ws, 'staging', 'W-1', 'run b') or {})
        self.assertEqual(machine(), ['staging'])
        hook.unlink()
        self.assertEqual(({r['holder'] for _, r in claims.local(self.ws)}, self.status()), ({'run r'}, ''))
        outward.release(self.ws, holder='run r')
        self.assertEqual((self.held(), machine()), ((set(), set()), []))

    def test_a_claim_written_meanwhile_is_not_overwritten_by_a_refused_release(self):
        self.take(('area', 'app'))
        name = claims.own(self.ws, 'area', 'W-1')[0]
        f = self.ws / claims.DIR / name
        newer = f.read_text().replace('run r', 'run newer')
        for body in (f"cp '{self.top}/newer' '{f}'; exit 1", ''):
            (self.top / 'newer').write_text(newer)
            if body:
                refusing(self.ws, 'pre-commit', body).chmod(0o755)
                self.assertIn('did not commit', claims.drop(self.ws, [name], 'x'))
                self.ws.joinpath('.git/hooks/pre-commit').unlink()
            else:
                kept = {}
                claims.drop(self.ws, [name], 'x', kept)
                f.write_text(newer)
                testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'newer', '--', str(f))
                f.unlink()
                claims.put_back(self.ws, kept)
            self.assertEqual(f.read_text(), newer)

    def test_a_release_says_that_a_claim_stands_where_git_has_no_repository_or_no_commit(self):
        for name in ('unborn', 'none'):
            ws = testenv.workspace(self.top / name)
            shutil.rmtree(ws / '.git')
            if name == 'unborn':
                testenv.sh(ws, 'git', 'init', '-q', '-b', 'main')
                refusing(ws, 'pre-commit')
            claims.take(ws, 'area', 'app', 'W-1', 'run r')
            left = claims.release(ws, item='W-1')
            self.assertEqual((left, len(claims.local(ws))), ([('area', 'app')], 0) if name == 'unborn' else ([], 1))

    def test_a_commit_made_before_its_slow_hook_ran_out_of_time_counts(self):
        hook = refusing(self.ws, 'post-commit', 'sleep 4')
        with mock.patch.object(agent, 'COMMIT_SECONDS', 2):
            self.assertIsNone(claims.take(self.ws, 'area', 'app', 'W-1', 'run r'))
            self.assertEqual(claims.release(self.ws, item='W-1'), [('area', 'app')])
        hook.unlink()

    def test_the_monitor_keeps_both_halves_of_a_lock_whose_release_is_refused(self):
        self.take(('env', 'staging'))
        hook = refusing(self.ws, 'pre-commit')
        with mock.patch.object(agent, 'closed', lambda ws, item: True), mock.patch.object(agent, 'listed', lambda ws: (None, '')):
            self.assertIn('not released yet', ' '.join(agent.swept(self.ws, {}, time.time(), False)[0]))
            self.assertEqual((machine(), self.held()[1]), (['staging'], {('env', 'staging')}))
            hook.unlink()
            self.assertEqual(len(agent.swept(self.ws, {}, time.time(), False)[0]), 1)
        self.assertEqual((machine(), self.held()), ([], (set(), set())))

    def test_a_shared_folder_releases_every_claim_of_the_item_and_no_other(self):
        ws = testenv.workspace(self.top / 'files', storage='files')
        for kind, key in self.EVERY:
            self.assertIsNone(claims.take(ws, kind, key, 'W-1', 'run r'))
        self.assertIsNone(claims.take(ws, 'area', 'lib', 'W-2', 'run r'))
        self.assertEqual(set(claims.release(ws, item='W-1')), self.EVERY)
        self.assertEqual([r['item'] for _, r in claims.shared(ws)], ['W-2'])

    def test_a_changed_area_is_not_claimed_until_the_old_one_is_released(self):
        self.cmd('plan', 'W-1', 'W-2')
        area(self.ws, 'W-1', 'app\n')
        self.cmd('publish', 'W-1')
        area(self.ws, 'W-1', 'lib\n')
        hook = refusing(self.ws, 'pre-commit', 'echo "the check says no" >&2; exit 1')
        self.assertIn('the check says no', self.cmd('publish', 'W-1', status=1))
        self.assertEqual(self.held(), ({('area', 'app')},) * 2)
        hook.unlink()
        self.assertIn('claimed the work area lib', self.cmd('publish', 'W-1'))
        self.assertEqual(self.held(), ({('area', 'lib')},) * 2)

    def test_a_lock_a_slow_commit_hook_left_is_named_with_what_to_do_and_kept(self):
        self.cmd('plan', 'W-1', 'W-2')
        area(self.ws, 'W-1', 'app\n')
        hook = refusing(self.ws, 'pre-commit', 'sleep 4')
        with mock.patch.object(agent, 'COMMIT_SECONDS', 1):
            self.assertIn('git did not commit the claim in 1 seconds', self.cmd('publish', 'W-1', status=1))
        hook.unlink()
        lock = self.ws / '.git/index.lock'
        said = self.cmd('publish', 'W-1', status=1)
        self.assertNotIn('pathspec', said)
        self.assertIn(f'lock file: {lock}', said)
        self.assertIn('remove it and try again', said)
        self.assertEqual((outward.release(self.ws, item='W-1'), lock.exists(), self.held()[1]), ([], True, {('area', 'app')}))
        lock.unlink()
        self.assertIn('claimed the work area app', self.cmd('publish', 'W-1'))


class Card(test_agent.World):
    """The agent's side: the tick does every outward act from the worker's files, and its card workers deploy one at a time."""

    def setUp(self):
        super().setUp()
        self.top = Path(self.tmp.name)
        programs(self.bot, self.top)
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + TEAM)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)

    def hand(self, item, commit=None, proof=None, ask=None, final=True):
        hand(self.bot, item, commit, proof, ask, final)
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

    def test_an_interim_proof_is_not_posted_and_the_worker_starts_again_told_how_to_mark_it_final(self):
        first = self.items[0]
        proof = f'**{first}: the export works on staging**\n'
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        self.hand(first, 'aaa1111', proof=proof, final=False)
        self.tick()
        posted = lambda: [c['text'] for c in run.slot_rows(self.lead, 'tracker', 'read', first)[0]['comments'] if 'export works' in c['text']]
        self.assertEqual((posted(), self.states()[first], self.sent().count(first)), ([], 'in progress', 3))
        self.assertIn('Status: final', (self.bot / f'sessions/{first}/outward.md').read_text())
        self.hand(first, 'aaa1111', proof=proof, final=False)
        self.tick()
        self.assertEqual((posted(), self.sent().count(first)), ([], 3))
        self.assertTrue([n for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if first in n['text'] and 'went nowhere' in n['text']])
        self.hand(first, 'aaa1111', proof=proof)
        self.tick()
        self.assertEqual((posted(), self.states()[first]), ([proof], 'ready for release'))

    def test_each_different_held_proof_is_told_to_a_person_once(self):
        first = self.items[0]
        told = lambda: [n for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if first in n['text'] and 'went nowhere' in n['text']]
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        for n in (1, 2):
            for _ in range(4):
                self.hand(first, 'aaa1111', proof=f'**{first}: draft {n}**\n', final=False)
                self.tick()
            self.assertEqual(len(told()), n)

    def refused_move(self, ticks):
        """The proof is posted and the tracker refuses the move once: `ticks` more hand-overs finish the item, as before."""
        first = self.items[0]
        cfg, real = self.bot / 'agents/card-agent.yaml', agent.written
        cfg.write_text(cfg.read_text().replace('cap: 2', 'cap: 3'))
        posted = lambda: [c['text'] for c in run.slot_rows(self.lead, 'tracker', 'read', first)[0]['comments'] if 'works' in c['text']]
        proof = f'**{first}: the export works**\n'
        self.tick()
        area(self.bot, first, 'app\n')
        for files in ({}, {'commit': 'aaa1111'}):
            self.hand(first, **files)
            self.tick()
        self.hand(first, 'aaa1111', proof=proof)
        refuse = lambda ws, cfg, verb, *args: (None, 'the tracker refused it') if verb == 'move' else real(ws, cfg, verb, *args)
        with mock.patch.object(agent, 'written', refuse):
            self.tick()
        self.assertEqual((self.states()[first], posted()), ('in progress', [proof]))
        for _ in range(ticks):
            self.assertEqual(self.states()[first], 'in progress')
            self.hand(first)
            self.tick()
        self.assertEqual((self.states()[first], posted()), ('ready for release', [proof]))

    def test_an_item_whose_move_the_tracker_refused_is_moved_at_the_next_hand_over(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('  deploy: agents/deploy.sh\n  test_env: staging\n', ''))
        self.refused_move(1)

    def test_an_item_whose_move_the_tracker_refused_is_deployed_again_and_then_moved(self):
        self.refused_move(2)

    def two_rounds(self):
        """A person sends the item back. The tick moves it to ready again only on a proof of the newest commit."""
        cfg = self.bot / 'agents/card-agent.yaml'
        cfg.write_text(cfg.read_text().replace('cap: 2', 'cap: 3'))
        first, second = self.items[:2]
        proof = lambda commit: f'**{first}: {commit} works**\n'
        posted = lambda: [c['text'] for c in run.slot_rows(self.lead, 'tracker', 'read', first)[0]['comments'] if 'works' in c['text']]
        self.tick()
        area(self.bot, first, 'app\n')
        self.hand(first)
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        self.hand(first, 'aaa1111', proof=proof('aaa1111'))
        self.tick()
        self.assertEqual((self.states()[first], posted()), ('ready for release', [proof('aaa1111')]))
        run.slot_rows(self.lead, 'tracker', 'move', first, 'in', 'progress')
        self.tick()
        self.hand(first)
        self.tick()
        self.assertTrue(claims.holding(self.bot, 'area', 'app', first, []))
        for commit in ('aaa1111', 'bbb2222', 'bbb2222', 'bbb2222'):
            self.hand(first, commit)
            area(self.bot, second, 'app\n')
            self.hand(second)
            self.tick()
            self.assertEqual((self.states()[first], posted()), ('in progress', [proof('aaa1111')]), commit)
            self.assertTrue(claims.holding(self.bot, 'area', 'app', first, []), commit)
        self.assertIn('bbb2222 is the newest shared commit', (self.bot / f'sessions/{first}/outward.md').read_text())
        self.assertTrue([n for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if first in n['text'] and 'went nowhere' in n['text']])
        self.hand(first, 'bbb2222', proof=proof('bbb2222'))
        self.tick()
        self.assertEqual((self.states()[first], posted()), ('ready for release', [proof('aaa1111'), proof('bbb2222')]))
        self.assertFalse(claims.holding(self.bot, 'area', 'app', first, []))

    def test_two_rounds_of_an_agents_item_with_a_deploy_program(self):
        self.two_rounds()

    def test_two_rounds_of_an_agents_item_without_one(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('  deploy: agents/deploy.sh\n  test_env: staging\n', ''))
        self.two_rounds()

    def raise_colour(self, item, colour):
        colours.write(self.bot, item, 'in', colour, 'person', 'r2')

    def held_handover(self, colour):
        first = self.items[0]
        self.tick()
        self.raise_colour(first, colour)
        self.hand(first, 'aaa1111', proof=f'**{first}: the export works on staging**\n')
        self.tick()
        self.tick()
        self.assertEqual((lines(self.top / 'published'), lines(self.top / 'deployed')), ([], []))
        posted = [c for c in run.slot_rows(self.lead, 'tracker', 'read', first)[0]['comments'] if 'export works' in c['text']]
        self.assertEqual(posted, [])
        told = [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if 'holds' in n['text']]
        self.assertEqual(told, [f"card-agent: holds {first}'s handover: its colour was raised to {colour.title()} while the worker ran.\n"])
        self.assertTrue((self.bot / 'sessions' / first / 'report.md').exists())

    def test_an_item_raised_to_amber_while_the_worker_runs_has_its_handover_held(self):
        self.held_handover('amber')

    def test_an_item_raised_to_red_while_the_worker_runs_has_its_handover_held(self):
        self.held_handover('red')

    def test_a_ledger_a_worker_left_running_after_its_held_handover_wrote_is_not_read_as_a_run(self):
        first = self.items[0]
        self.tick()
        self.raise_colour(first, 'amber')
        self.hand(first, 'aaa1111')
        self.tick()
        self.assertNotIn(first, {**agent.load(self.bot, 'card-agent', 'pool'), **agent.load(self.bot, 'card-agent', 'waits')})
        self.assertIn(first, agent.load(self.bot, 'card-agent', 'launched'))
        for folder in (first, 'run-1'):
            (self.bot / 'sessions' / folder).mkdir(parents=True, exist_ok=True)
            (self.bot / 'sessions' / folder / 'run-ledger.md').write_text(
                '| item | title | needs | worker | branch | review | next |\n| --- | --- | --- | --- | --- | --- | --- |\n'
                '| W-77 | t |  | w | b | R-9 | n |\n')
        runs, conflicts, damaged = run.trusted_runs(self.bot)
        self.assertEqual(([r.name for r in runs], conflicts, damaged), (['run-1'], [first], []))

    def test_a_workers_question_is_asked_by_the_tick_and_the_waiting_item_holds_no_lock(self):
        first = self.items[0]
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        self.assertEqual([l['item'] for l in outward.locks(self.bot)], [first])
        self.hand(first, 'aaa1111', ask=GOOD)
        self.tick()
        key = agent.load(self.bot, 'card-agent', 'waits')[first]
        self.assertIn(key, [a['key'] for a in run.slot_rows(self.lead, 'ask', 'sim-open')])
        self.assertEqual(outward.locks(self.bot), [])
        run.slot_rows(self.lead, 'ask', 'sim-answer', key, 'a')
        self.tick()
        self.assertEqual(self.sent().count(first), 3)

    def test_a_question_out_of_shape_is_not_asked_and_the_item_keeps_going(self):
        first = self.items[0]
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        self.hand(first, 'aaa1111', ask='Which format?\n a) csv\n b) json\n')
        self.tick()
        self.assertEqual(run.slot_rows(self.lead, 'ask', 'sim-open'), [])
        self.assertNotIn(first, agent.load(self.bot, 'card-agent', 'waits'))

    def test_a_handover_whose_claim_cannot_be_shared_is_told_once_and_tried_at_each_tick(self):
        first = self.items[0]
        with_origin(self.bot, self.top)
        self.tick()
        area(self.bot, first, 'app\n')
        self.hand(first)
        hook = refusing(self.bot, body='echo the check says no >&2; exit 1')
        for _ in range(2):
            notes = '\n'.join(agent.tick(self.bot, 'card-agent')[1])
            self.assertIn(f'{first}: the claim on the work area app could not be shared', notes)
        told = [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if first in n['text']]
        self.assertEqual(len(told), 1, told)
        self.assertIn('each tick tries again', told[0])
        hook.unlink()
        start_over(self.bot)
        self.assertIn(f'{first}: claimed the work area app', agent.tick(self.bot, 'card-agent')[1])

    def test_a_refused_claim_that_another_sync_shared_starts_the_worker_again_at_the_next_tick(self):
        first = self.items[0]
        with_origin(self.bot, self.top)
        self.tick()
        area(self.bot, first, 'app\n')
        self.hand(first)
        hook = refusing(self.bot)
        agent.tick(self.bot, 'card-agent')
        hook.unlink()
        start_over(self.bot)
        self.assertEqual(agent.synced(self.bot)[0], 0)
        self.assertIn(f'{first}: claimed the work area app', agent.tick(self.bot, 'card-agent')[1])
        self.assertEqual(self.sent().count(first), 2)

    def test_a_person_is_told_that_the_commit_was_shared_when_the_environments_claim_was_not(self):
        first = self.items[0]
        with_origin(self.bot, self.top)
        self.tick()
        self.hand(first, 'aaa1111')
        refusing(self.bot)
        agent.tick(self.bot, 'card-agent')
        told = [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if first in n['text']]
        self.assertEqual((len(told), 'its commit is shared but not deployed' in told[0], 'nothing it left' in told[0]), (1, True, False), told)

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
        self.hand(first, 'aaa1111', ask=GOOD)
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
        self.assertEqual(lines(self.top / 'published'), [])
        self.hand(second, 'bbb2222')
        self.tick()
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
            for name in ('Commit:', outward.FINAL, f'sessions/<item>/{outward.PROOF}', f'sessions/<item>/{outward.ASK}',
                         f'sessions/<item>/{outward.AREA}'):
                self.assertIn(name, said, (rel, name))

    def test_the_run_mode_and_the_proof_template_name_the_line_that_makes_a_proof_final_and_no_template_starts_with_it(self):
        for rel in ('modules/mode-run/seeds/modes/run.md', 'modules/mode-card/templates/proof.md', 'docs/wiki/Controllers-and-agents.md'):
            self.assertIn(f'`{outward.FINAL}`', self.text(rel), rel)
        self.assertIsNone(outward.final_proof((HERE.parent.parent / 'modules/mode-card/templates/proof.md').read_text()))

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
