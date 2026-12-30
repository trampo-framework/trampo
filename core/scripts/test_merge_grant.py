#!/usr/bin/env python3
import contextlib
import io
import os
import shutil
import subprocess
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import colours  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import merge_grant  # noqa: E402
import run  # noqa: E402
import slot  # noqa: E402
import test_run  # noqa: E402

GRANTS = 'memory/shared/grants.md'
RUN = HERE / 'run.py'


def day(ahead):
    return (date.today() + timedelta(days=ahead)).isoformat()


def entry(title=None, **over):
    fields = {'Gate': 'merge a review request', 'Scope': 'code', 'Holder': 'run', 'Target': 'export', 'Expires': day(7), 'Ceiling': '5',
              'Data-paths': 'db/migrations/', 'Merge-releases': 'no', 'Approved-by': 'Robin Vale, session s1',
              **{k.replace('_', '-'): v for k, v in over.items()}}
    return f'## {title or day(-1) + " merge what the export run finished"}\n\n' + ''.join(f'{k}: {v}\n' for k, v in fields.items() if v is not None)


class World(test_run.Case):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'c1'})
        env.start()
        self.addCleanup(env.stop)
        self.cmd('plan', 'W-1', 'W-3')
        self.team('owner_validation: off\ndecisions:\n  owner_validation: the owner reviews on the code host\n')
        self.slot('code-host', 'sim-rule', 'approvals', '0')
        self.origin = Path(self.tmp.name) / 'origin.git'
        testenv.sh(self.origin.parent, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(self.origin))
        self.grant(entry())
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'run', '--subject', 'export', '--session', 'c1'])
        self.lead = common.active(self.ws, 'c1')[0]
        self.code_origin = Path(self.tmp.name) / 'code.git'
        testenv.sh(self.origin.parent, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.code_origin))
        testenv.sh(self.code, 'git', 'remote', 'add', 'origin', str(self.code_origin))
        self.base = self.commit({'db/migrations/1.sql': 'create\n'})
        self.land()
        self.ref = self.finished('W-1', {'src/export.py': 'rows = []\n'})

    def again(self):
        self.tearDown()
        self.setUp()

    def share(self):
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'share')
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'HEAD:main')
        testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')

    def grant(self, *entries, share=True):
        f = self.ws / GRANTS
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('# Standing grants\n\n' + '\n'.join(entries))
        if share:
            self.share()

    def commit(self, files):
        for name, text in files.items():
            f = self.tree / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.unlink(missing_ok=True)
            if text is not None:
                f.write_text(text)
        testenv.sh(self.tree, 'git', 'add', '-A')
        testenv.sh(self.tree, 'git', 'commit', '-q', '--allow-empty', '-m', 'change')
        return self.at()

    def land(self):
        testenv.sh(self.tree, 'git', 'push', '-q', 'origin', '+HEAD:refs/heads/main')

    def at(self):
        return testenv.sh(self.tree, 'git', 'rev-parse', 'HEAD')

    def finished(self, item, files):
        head = self.commit(files)
        draft = Path(self.tmp.name) / 'r.md'
        draft.write_text(f'Add it\n\nCloses {item}.\n')
        ref = self.slot('code-host', 'open-review', f'{item}-branch'.lower(), str(draft))[0]['review']
        self.write({'op': 'item', 'item': item, 'set': {'review': ref}})
        self.proof(item, head)
        self.stand(item, ref, head)
        colours.save(self.ws, item, self.graded('green', 'green'))
        self.write({'op': 'move', 'item': item, 'to': 'Ready', 'why': 'checked'})
        self.write({'op': 'move', 'item': item, 'to': 'Ready for release', 'why': 'checked'})
        return ref

    def stand(self, item, ref, head, review=True):
        self.slot('code-host', 'sim-head', ref, head, self.base)
        self.slot('code-host', 'sim-check', ref, 'build', 'passed')
        self.papers(item, head)
        if review:
            self.review(ref, head)

    def papers(self, item, head):
        (self.ws / 'sessions' / item / 'report.md').write_text(f'Committed {head}. Acceptance 1: PROVEN, it works.\n')
        (self.ws / 'sessions' / item / 'qa-report.md').write_text(f'## Pass 1, head {head}\n\nVerdict: PASS\n')

    def proof(self, item, head):
        (self.ws / 'sessions' / item).mkdir(parents=True, exist_ok=True)
        worker = {'kind': 'card', 'sitting': f'{item}-sitting', 'bound': item}
        common.append(self.ws, f'{item}-1', {**worker, 'ev': 'start', 'subject': item})
        common.append(self.ws, f'{item}-1', {**worker, 'ev': 'end', 'outcome': 'done', 'goal_met': 'it works'})
        self.papers(item, head)

    def review(self, ref, head, **over):
        common.append(self.ws, self.lead, {'kind': 'review', 'ev': 'spawn', 'worker': 'reviewer', 'outcome': 'done', 'refs': [ref, head],
                                           'sitting': 'c1', 'bound': '', **over})

    def graded(self, went_in, out):
        def side(colour):
            return colour and {'colour': colour, 'by': 'person', 'rules': 'r1', 'at': '2026-01-05T00:00:00Z'}
        return {'in': side(went_in), 'out': side(out), 'asked': [], 'told': []}

    def state_of(self, ref=None):
        return self.slot('code-host', 'status', ref or self.ref)[0]['state']

    def uses(self):
        return [e for e in common.load_events(self.ws)[0] if e.get('grant_id') and not e.get('use')]

    def merges(self):
        said = self.cmd('merge', 'W-1')
        self.assertEqual(self.state_of(), 'merged')
        return said

    def stopped(self, *words, uses=0):
        said = self.cmd('merge', 'W-1', status=1)
        self.assertEqual(self.state_of(), 'open')
        for w in words:
            self.assertIn(w, said)
        self.assertEqual(len(self.uses()), uses)
        return said

    def refused(self, *words):
        return self.stopped(f"needs an approver's yes naming the review request {self.ref}", *words)

    def as_today(self):
        why = slot.merge_refusal(self.ws, [self.ref])
        said = self.cmd('merge', 'W-1', status=1)
        self.assertTrue(said.startswith(f'run: {why}. An approver types "Yes, merge {self.ref} at '), said)
        self.assertNotIn('grant', said)
        self.assertEqual(self.state_of(), 'open')

    def typed_yes(self):
        head = self.slot('code-host', 'status', self.ref)[0]['head']
        common.append(self.ws, self.lead, {'ev': 'approve', 'gate': event.MERGE_GATE, 'by': 'Robin Vale', 'key': self.ref, 'head': head,
                                           **testenv.typed_yes(self.ws, f'Yes, merge {self.ref} at {head}.')})


class Merges(World):
    def test_a_proven_change_merges_and_the_ledger_and_the_log_name_the_grant(self):
        said = self.merges()
        self.assertIn('W-1: Merged, merged on the code host under the grant "', said)
        self.assertEqual(said.count('" merged, '), 1)
        use, = self.uses()
        self.assertEqual((use['sid'], use['key'], use['head'], use['by']), (self.lead, self.ref, self.at(), 'Robin Vale'))
        self.assertIn('merge what the export run finished', use['grant'])
        for proof in ('close-out', 'build', 'review', '1 changed file', 'green', 'owner'):
            self.assertIn(proof, ' '.join(use['refs']))
        log = (self.ws / 'sessions/export/phase-log.md').read_text()
        self.assertIn('under the grant "', log)
        self.assertNotIn("'s yes", log)

    def test_a_typed_yes_is_used_first_and_the_grant_is_left_as_it_was(self):
        self.typed_yes()
        self.assertIn("merged on the code host on Robin Vale's yes", self.merges())
        self.assertEqual(self.uses(), [])

    def test_the_direct_call_of_the_slot_still_asks_for_the_typed_yes(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(slot.main([str(self.ws), 'code-host', 'merge', self.ref]), 2)
        self.assertEqual(err.getvalue(), slot.merge_refusal(self.ws, [self.ref]) + '\n')
        self.assertNotIn('grant', err.getvalue())

    def test_with_no_entry_for_this_run_the_refusal_is_the_one_from_before(self):
        for entries in ((), (entry(Target='billing'),), (entry(Gate='release'),), (entry(Target='Export'),), (entry(Target=None),)):
            with self.subTest(entries):
                self.grant(*entries)
                self.as_today()

    def test_the_adapter_is_given_the_head_that_was_proven(self):
        calls, real = [], subprocess.run

        def seen(args, *rest, **kw):
            calls.append([str(a) for a in args])
            return real(args, *rest, **kw)
        with mock.patch.object(subprocess, 'run', seen):
            self.merges()
        self.assertIn(['merge', self.ref, self.at()], [c[1:] for c in calls])

    def test_a_merge_by_hand_after_a_failed_one_is_not_called_the_grants(self):
        self.slot('code-host', 'sim-rule', 'approvals', '1')
        self.assertNotIn('did not happen', self.stopped('may have merged', 'state` records', 'counts', uses=1))
        self.slot('code-host', 'sim-rule', 'approvals', '0')
        self.slot('code-host', 'sim-merge', self.ref)
        said = self.cmd('state')
        self.assertIn('has no recorded end', said)
        self.assertNotIn('merged on the code host under', said)

    def test_a_long_heading_still_fits_the_line_of_the_log(self):
        self.grant(entry(title=f'{day(-1)} ' + 'merge the finished work ' * 12))
        self.assertIn('under the grant "', self.merges())

    def test_a_review_id_is_in_scope_by_the_repository_it_names(self):
        two, one = {'repositories': ['/home/x/code', 'docs']}, {'repositories': ['/home/x/code']}
        self.assertEqual([merge_grant.repository(two, r) for r in ('code#7', 'docs#7', 'odd#7', '7')], ['code', 'docs', None, None])
        self.assertEqual([merge_grant.repository(one, r) for r in ('code#7', '7', 'odd#7')], ['code', 'code', None])
        self.assertIsNone(merge_grant.repository({}, '7'))

    def test_a_merged_request_is_not_merged_again(self):
        self.slot('code-host', 'sim-merge', self.ref)
        self.assertIn('merged', self.cmd('merge', 'W-1', status=1))
        self.assertEqual(self.uses(), [])


class HeldMerge(World):
    SIGNED = {'op': 'block', 'missing': 'the sign-off', 'items': 'W-1', 'owner': 'Robin Vale', 'resume': 'it is signed', 'ask': 'direction'}

    def test_an_open_blocker_on_the_merge_stops_it_under_a_grant_and_a_cleared_one_does_not(self):
        self.write({**self.SIGNED, 'holds': 'merge'})
        said = self.stopped('W-1 is not merged: its merge waits for blocker 1: the sign-off')
        self.assertNotIn('code-host merge', said)
        self.write({'op': 'edit', 'id': '1', 'status': 'cleared', 'note': 'signed'})
        self.merges()

    def test_it_stops_a_merge_on_a_typed_yes_alike_and_leaves_the_yes_unused(self):
        self.write({**self.SIGNED, 'holds': 'merge'})
        self.typed_yes()
        self.stopped('its merge waits for blocker 1: the sign-off')
        self.write({'op': 'edit', 'id': '1', 'status': 'cleared', 'note': 'signed'})
        self.assertIn("Robin Vale's yes", self.merges())

    def test_without_a_grant_or_a_yes_the_refusal_prints_no_call_that_merges(self):
        self.grant()
        self.assertIn('code-host merge', self.cmd('merge', 'W-1', status=1))
        self.write({**self.SIGNED, 'holds': 'merge'})
        said = self.stopped('its merge waits for blocker 1')
        self.assertNotIn('code-host merge', said)
        self.assertNotIn('Yes, merge', said)

    def test_a_blocker_without_the_mark_or_on_another_item_stops_no_merge_as_before(self):
        self.write(self.SIGNED, {**self.SIGNED, 'items': 'W-3', 'holds': 'merge'})
        self.merges()

    def test_a_blocker_on_another_item_of_the_same_review_request_stops_it(self):
        self.write({'op': 'item', 'item': 'W-3', 'set': {'review': self.ref}}, {**self.SIGNED, 'items': 'W-3', 'holds': 'merge'})
        self.typed_yes()
        self.stopped('the merge of W-3, behind the same review request, waits for blocker 1')

    def test_a_blocker_written_while_the_proof_is_read_stops_it_and_uses_nothing(self):
        real = merge_grant.Use.start
        with mock.patch.object(merge_grant.Use, 'start', lambda use: (self.write({**self.SIGNED, 'holds': 'merge'}), real(use))[1]):
            self.stopped('did not happen', 'waits for blocker 1')

    def test_the_slots_own_call_stays_the_approvers_decision(self):
        self.write({**self.SIGNED, 'holds': 'merge'})
        self.typed_yes()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(slot.main([str(self.ws), 'code-host', 'merge', self.ref]), 0)
        self.assertEqual(self.state_of(), 'merged')


class MergeStep(World):
    NONE = 'merge) echo "no such step" >&2; exit 3;;'

    def adapter(self, *cases):
        here, real = self.ws / 'slots/code-host', Path(self.tmp.name) / 'real/code-host'
        if not real.exists():
            real.parent.mkdir()
            shutil.move(here, real)
        self.log = Path(self.tmp.name) / 'calls.log'
        self.log.write_text('')
        here.write_text(f'#!/bin/sh\nreal="{real}"\necho "$@" >> "{self.log}"\ncase "$1" in\n' + '\n'.join(cases) + '\nesac\nexec "$real" "$@"\n')
        here.chmod(0o755)

    def calls(self, verb):
        return [line.split()[1:] for line in self.log.read_text().splitlines() if line.split()[0] == verb]

    def go(self, status=0):
        self.ready()
        self.write({'op': 'item', 'item': 'W-3', 'set': {'worker': 'gone'}})
        return self.cmd('dispatch', 'W-3', '--brief', self.brief(test_run.BRIEF), '--worktree', str(self.tree), status=status)

    def held(self, *words):
        for said in (self.go(status=1), self.cmd('state')):
            for w in (*words, 'merge what the export run finished', 'slots/code-host', GRANTS):
                self.assertIn(w, said)
        self.assertEqual((self.state_of(), self.uses()), ('open', []))

    def free(self):
        self.assertIn('--bg', self.go())
        said = self.cmd('state')
        self.assertNotIn('merge under the grant', said)
        self.assertEqual((self.state_of(), self.uses()), ('open', []))
        return said

    def test_no_item_starts_under_a_grant_while_the_code_host_has_no_merge_step_and_state_says_so(self):
        self.adapter(self.NONE)
        self.held('no `merge` step')
        self.adapter()
        self.free()

    def test_a_run_with_no_grant_in_force_is_asked_nothing_and_starts(self):
        for entries in ((), (entry(Target='billing'),), (entry(Gate='release'),), (entry(Expires=day(-1), title=f'{day(-3)} merge'),), (entry(Ceiling=None),)):
            with self.subTest(entries):
                self.grant(*entries)
                self.adapter(self.NONE)
                self.free()
                self.assertEqual(self.calls('merge'), [])
                self.assertNotIn(merge_grant.NO_REVIEW, self.log.read_text())

    def test_a_grants_file_nobody_can_read_is_no_grant_in_force(self):
        f = self.ws / GRANTS
        f.write_bytes(f.read_bytes() + b'\xff\n')
        self.share()
        self.adapter(self.NONE)
        self.free()

    def test_the_question_names_no_request_and_no_commit_that_can_exist(self):
        self.adapter()
        self.free()
        self.assertTrue(self.calls('merge'))
        self.assertEqual({tuple(c) for c in self.calls('merge')}, {('2147483647', '0' * 40)})

    def test_with_several_repositories_the_question_names_one_in_scope(self):
        self.team('')
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('repositories:\n', 'repositories:\n  - /home/x/docs\n'))
        self.share()
        self.adapter(self.NONE)
        self.assertIn('no `merge` step', self.cmd('state'))
        self.assertEqual(self.calls('merge'), [['code#2147483647', '0' * 40]])

    def test_an_adapter_that_ignores_the_commit_merges_nothing_when_asked(self):
        self.adapter('merge) exec "$real" sim-merge "$2";;')
        self.free()
        self.merges()

    def test_an_adapter_that_answers_for_any_request_is_never_asked_to_merge(self):
        head = 'a' * 40
        self.adapter(f'status) echo \'{{"review": "R1", "state": "open", "head": "{head}"}}\'; exit 0;;', f'merge) exec "$real" sim-merge {self.ref};;')
        said = self.cmd('state')
        self.assertIn('could not be told', said)
        self.assertEqual(self.calls('merge'), [])
        self.adapter()
        self.assertEqual(self.state_of(), 'open')

    def test_an_adapter_that_counts_its_arguments_first_is_asked_with_as_many_as_a_merge_has(self):
        self.adapter('merge) [ $# -eq 3 ] || exit 3;;')
        self.free()
        self.adapter('merge) [ $# -eq 3 ] && exit 3;;')
        self.held('no `merge` step')

    def test_an_adapter_that_says_it_merged_what_does_not_exist_is_held(self):
        self.adapter('merge) exit 0;;')
        self.held('does not exist')

    def test_a_slow_adapter_is_told_as_unclear_and_holds_nothing(self):
        for verb in ('merge', 'status'):
            with self.subTest(verb), mock.patch.object(merge_grant, 'ASK_SECONDS', 0.5):
                self.adapter(f'{verb}) [ "$2" = 2147483647 ] && exec sleep 5;;')
                self.assertIn('--bg', self.go())
                self.assertIn('could not be told', self.cmd('state'))

    def test_a_status_step_that_is_missing_or_gives_too_little_holds_it_and_is_named(self):
        self.adapter('status) exit 3;;')
        for said in (self.go(status=1), self.cmd('state')):
            self.assertIn('no `status` step', said)
        cut = lambda name: f'status) "$real" "$@" > "$0.out" || exit 1; sed "s/\\"{name}\\"/\\"other\\"/" "$0.out"; exit 0;;'
        for name in ('head', 'base', 'checks', 'open_findings'):
            with self.subTest(name):
                self.adapter(cut(name))
                self.held(f'`status` gives no usable `{name}`')
        self.adapter(cut('author'))
        self.free()

    def test_with_no_open_request_to_read_the_fields_of_status_hold_nothing(self):
        self.slot('code-host', 'sim-merge', self.ref)
        self.adapter()
        self.assertIn('--bg', self.go())

    def test_a_slot_that_is_not_there_or_cannot_start_holds_it(self):
        self.adapter()
        here = self.ws / 'slots/code-host'
        here.chmod(0o644)
        self.assertIn('cannot be started', self.go(status=1))
        here.rename(here.with_name('gone'))
        self.assertIn('there is no program', self.go(status=1))

    def test_a_merge_call_the_team_gates_is_not_asked(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('gated_commands:\n', 'gated_commands:\n  ship the code: code-host merge\n'))
        self.share()
        self.adapter()
        self.assertIn('could not be told', self.cmd('state'))
        self.assertEqual(self.calls('merge'), [])

    def test_a_worker_that_reads_the_state_asks_nothing(self):
        self.adapter(self.NONE)
        with mock.patch.dict(os.environ, {'TRAMPO_WORKER': 'W-1'}):
            self.assertNotIn('no `merge` step', self.cmd('state'))
        self.assertEqual(self.calls('merge'), [])

    def test_a_merge_step_that_is_missing_uses_no_merge_of_the_grant(self):
        self.grant(entry(Ceiling='1'))
        self.adapter(self.NONE)
        said = self.stopped('did not happen', 'no `merge` step', 'on the code host')
        self.assertNotIn('counts', said)
        self.assertEqual({c[0] for c in self.calls('merge')}, {merge_grant.NO_REVIEW})
        self.adapter()
        self.merges()

    def test_each_try_that_may_have_reached_the_code_host_still_counts(self):
        for name, case in (('it failed', '*) exit 1;;'), ('it ended as not filled in all the same', '*) exit 3;;'), ('it died', '*) kill -9 $$;;')):
            with self.subTest(name):
                self.again()
                self.grant(entry(Ceiling='1'))
                self.adapter(f'merge) case "$2" in 2147483647) exit 1;; {case} esac;;')
                self.stopped('may have merged', 'counts', uses=1)
                self.assertEqual(self.calls('merge')[-1], [self.ref, self.at()])
                self.stopped('covers 1, and 1', uses=1)

    def test_a_try_that_timed_out_or_whose_question_did_still_counts(self):
        with mock.patch.object(slot, 'TIMEOUT', 1), mock.patch.object(merge_grant, 'ASK_SECONDS', 0.5):
            self.adapter('merge) exec sleep 5;;')
            self.stopped('may have merged', 'counts', uses=1)


class Entry(World):
    def test_an_entry_that_is_not_whole_or_not_in_force_opens_nothing(self):
        for name, over, words in (
                ('another repository', {'Scope': 'docs'}, 'docs'),
                ('no scope', {'Scope': None}, 'Scope'),
                ('another holder', {'Holder': 'card'}, 'Holder'),
                ('two holders', {'Holder': 'run, card'}, 'Holder'),
                ('any holder', {'Holder': 'any'}, 'any'),
                ('ended', {'Expires': day(-1), 'title': f'{day(-3)} merge'}, 'ended'),
                ('no end', {'Expires': None}, 'Expires'),
                ('an end nobody can read', {'Expires': '2026-13-45'}, 'Expires'),
                ('an end with a condition', {'Expires': f'{day(3)} or later'}, 'Expires'),
                ('an end before the entry', {'Expires': day(-2)}, 'Expires'),
                ('fifteen days', {'Expires': day(15), 'title': f'{day(0)} merge'}, '14 days'),
                ('no date of its own', {'title': 'merge what is finished'}, 'heading'),
                ('two dates', {'title': f'{day(-1)} merge, was {day(-30)}'}, 'heading'),
                ('dated ahead', {'title': f'{day(1)} merge'}, 'heading'),
                ('no ceiling', {'Ceiling': None}, 'Ceiling'),
                ('a ceiling in words', {'Ceiling': 'a few'}, 'Ceiling'),
                ('a ceiling of none', {'Ceiling': '0'}, 'Ceiling'),
                ('no paths', {'Data_paths': None}, 'Data-paths'),
                ('paths nobody knows', {'Data_paths': 'unknown'}, 'Data-paths'),
                ('paths not applicable', {'Data_paths': 'n/a'}, 'Data-paths'),
                ('paths and none', {'Data_paths': 'none, db/'}, 'Data-paths'),
                ('a pattern over folders', {'Data_paths': 'services/**/migrations/'}, 'Data-paths'),
                ('no answer on releases', {'Merge_releases': None}, 'Merge-releases'),
                ('a merge releases', {'Merge_releases': 'yes'}, 'Merge-releases'),
                ('a merge may release', {'Merge_releases': 'no, except on Fridays'}, 'Merge-releases'),
                ('no approver', {'Approved_by': 'Sam Okoro, session s1'}, 'Approved-by')):
            with self.subTest(name):
                self.grant(entry(**over))
                self.refused('The grant "', words)

    def test_the_near_neighbours_of_those_are_whole(self):
        for name, over in (('today is the last day', {'Expires': day(0)}), ('fourteen days', {'Expires': day(14), 'title': f'{day(0)} merge'}),
                           ('a unit', {'Ceiling': '1 merge'}), ('no such path', {'Data_paths': 'none'}), ('capital', {'Merge_releases': 'No'}),
                           ('several paths', {'Data_paths': 'db/migrations/, *.sql, jobs/backfill.py'})):
            with self.subTest(name):
                self.grant(entry(**over))
                grant, = approval.grants(self.ws)
                self.assertEqual((grant['problems'], merge_grant.ended(grant)), ([], None))
        self.grant(entry(Data_paths='db/migrations/, *.sql'))
        self.merges()

    def test_the_health_check_names_what_an_older_entry_lacks(self):
        self.grant(entry(Data_paths=None, Merge_releases=None, Expires=None))
        fails = ' '.join(approval.grant_findings(self.ws, approval.approved_config(self.ws))[0])
        for word in ('Data-paths', 'Merge-releases', 'Expires'):
            self.assertIn(word, fails)

    def test_an_entry_on_another_gate_needs_none_of_the_new_lines(self):
        self.grant('## 2026-01-05 send the report\n\nGate: send the report\nScope: reports\nHolder: triage\nTarget: the board\nApproved-by: Robin Vale, s1\n')
        self.assertEqual([g['problems'] for g in approval.grants(self.ws)], [[]])

    def test_a_line_given_twice_or_a_heading_given_twice_opens_nothing(self):
        self.grant(entry() + 'Merge-releases: no\n')
        self.refused('twice')
        self.grant(entry(), entry())
        self.refused('same heading')

    def test_an_entry_inside_a_comment_or_an_example_opens_nothing(self):
        for before, after in (('<!--\n', '\n-->'), ('```\n', '\n```'), ('<!--\n', ''), ('<pre>\n', '\n</pre>\n'), ('<PRE class="x">\n', ''), ('> ```\n', '')):
            with self.subTest(before + after):
                self.grant(before + entry() + after)
                self.refused('comment or an example')
        self.grant('> ```\n> an example\n> ```\n\n<pre>\nanother\n</pre>\n\n' + entry())
        self.merges()

    def test_a_branch_line_only_in_this_copy_changes_nothing(self):
        cfg = self.ws / 'workspace.yaml'
        text = cfg.read_text()
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'HEAD:side')
        testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')
        self.grant()
        cfg.write_text(text + 'branch: side\n')
        self.as_today()
        cfg.write_text(text)
        self.grant(entry())
        cfg.write_text(text + 'branch: side\n')
        self.merges()

    def unknown_branch(self):
        text = (self.ws / 'workspace.yaml').read_text()
        testenv.sh(self.ws, 'git', 'switch', '-q', '-c', 'side')
        (self.ws / 'workspace.yaml').write_text(text + 'branch: side\n')
        testenv.sh(self.ws, 'git', 'commit', '-qam', 'side')
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'side')
        testenv.sh(self.ws, 'git', 'switch', '-q', '-')
        (self.ws / '.git/refs/remotes/origin/HEAD').unlink(missing_ok=True)
        common.branch_file(common.git_store(self.ws)).unlink(missing_ok=True)
        self.assertIsNone(common.team_branch(self.ws))

    def test_a_typed_yes_counts_before_a_grant_where_the_team_branch_was_not_known_yet(self):
        for way in ('no name', 'no copy'):
            with self.subTest(way):
                self.setUp()
                self.unknown_branch() if way == 'no name' else testenv.sh(self.ws, 'git', 'update-ref', '-d', 'refs/remotes/origin/main')
                self.typed_yes()
                self.assertIn("Robin Vale's yes", self.merges())
                self.assertEqual(self.uses(), [])

    def test_nothing_merges_and_nothing_is_used_while_the_team_branch_cannot_be_told(self):
        self.unknown_branch()
        testenv.sh(self.origin, 'git', 'symbolic-ref', 'HEAD', 'refs/heads/nowhere')
        self.typed_yes()
        self.stopped('is not merged: the team branch cannot be told', 'prepush.py branch')
        self.assertIsNone(common.choose_branch(self.ws, 'main'))
        self.assertIn("Robin Vale's yes", self.merges())
        self.assertEqual(self.uses(), [])

    def test_a_branch_the_team_agreed_is_the_one_that_is_read(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'branch: team\n')
        self.share()
        self.refused("team's branch could not be fetched")
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'HEAD:team')
        self.merges()

    def test_the_example_in_the_seed_is_no_entry_and_is_whole_once_copied(self):
        text = (HERE.parent / 'seeds' / GRANTS).read_text()
        cfg = approval.approved_config(self.ws)
        self.assertEqual(approval.grants(self.ws, cfg, text), [])
        copied = '\n'.join(line[4:] for line in text.splitlines() if line.startswith('    ')) + '\n'
        for blank, value in (('<date, such as 2026-01-05>', day(0)), ('<at most 14 days after that date>', day(14)), ('<repository>', 'code'),
                             ('<approver>', 'Robin Vale'), ('<run>', 'export'), ('<session>', 's1')):
            self.assertIn(blank, copied)
            copied = copied.replace(blank, value)
        self.assertNotIn('<', copied)
        found, = approval.grants(self.ws, cfg, copied)
        self.assertEqual((found['problems'], found['target']), ([], 'export'))

    def test_the_entry_opens_nothing_in_the_gate_hook(self):
        runs = [['tool', 'export', 'code']]
        self.assertEqual(approval.grants(self.ws)[0]['problems'], [])
        self.assertEqual(approval.granted(self.ws, event.MERGE_GATE, 'run', self.lead, str(self.ws), runs), [None])

    def test_an_entry_only_in_this_copy_opens_nothing(self):
        self.grant()
        self.grant(entry(), share=False)
        self.as_today()

    def removed_elsewhere(self):
        other = Path(self.tmp.name) / 'other'
        testenv.sh(self.ws, 'git', 'clone', '-q', str(self.origin), str(other))
        (other / GRANTS).write_text('# Standing grants\n')
        testenv.sh(other, 'git', '-c', 'user.name=Robin Vale', '-c', 'user.email=t@example.invalid', 'commit', '-qam', 'remove')
        testenv.sh(other, 'git', 'push', '-q', 'origin', 'HEAD:main')
        testenv.sh(self.ws, 'git', 'config', 'remote.origin.fetch', '+refs/tags/*:refs/tags/*')

    def test_an_entry_removed_on_the_teams_branch_by_another_copy_ends_at_once(self):
        self.removed_elsewhere()
        self.as_today()

    def test_an_entry_removed_while_the_proof_is_read_ends_at_once(self):
        real = merge_grant.Use.start
        with mock.patch.object(merge_grant.Use, 'start', lambda use: (self.removed_elsewhere(), real(use))[1]):
            self.stopped('no longer stands')

    def test_a_team_branch_that_cannot_be_read_merges_nothing(self):
        self.origin.rename(self.origin.with_name('gone.git'))
        self.stopped("team's branch could not be fetched")

    def test_a_workspace_with_no_team_branch_merges_nothing_under_a_grant(self):
        testenv.sh(self.ws, 'git', 'remote', 'remove', 'origin')
        self.refused("team's branch")

    def test_on_shared_files_only_an_entry_written_on_an_approvers_yes_counts(self):
        shared = testenv.workspace(Path(self.tmp.name) / 'files', storage='files')
        (shared / GRANTS).parent.mkdir(parents=True)
        (shared / GRANTS).write_text(entry())
        self.assertIn("approver's yes", merge_grant.unshared(shared))
        with mock.patch.object(approval, 'approver', return_value='Robin Vale'):
            self.assertIsNone(merge_grant.unshared(shared))


class Controller(World):
    def test_only_the_session_that_holds_the_run_open_uses_the_grant(self):
        for name, env in (('another session', {'CLAUDE_CODE_SESSION_ID': 'c2'}), ('no session', {'CLAUDE_CODE_SESSION_ID': ''}),
                          ('a worker', {'TRAMPO_WORKER': 'W-1'}), ('an agent', {'TRAMPO_AGENT': 'card-agent'}),
                          ('a read worker', {'TRAMPO_READ_ONLY': '/x'}), ('a ledger named by hand', {'CLAUDE_CODE_SESSION_ID': 'c2', 'TRAMPO_SID': self.lead})):
            with self.subTest(name), mock.patch.dict(os.environ, env):
                self.refused('controller')
        self.merges()

    def test_a_session_of_another_run_or_kind_or_a_closed_one_is_not_the_controller(self):
        active = common.state_dir(self.ws) / 'active-sid.c1'
        for sid, kind, subject in (('other-1', 'run', 'billing'), ('card-1', 'card', 'export')):
            with self.subTest(sid):
                common.append(self.ws, sid, {'kind': kind, 'ev': 'start', 'subject': subject, 'sitting': 'c1', 'bound': ''})
                active.write_text(f'{sid} {kind}\n')
                self.refused('controller')
        active.write_text(f'{self.lead} run\n')
        common.append(self.ws, self.lead, {'kind': 'run', 'ev': 'end', 'outcome': 'done', 'goal_met': 'x'})
        self.refused('controller')

    def test_a_session_that_worked_on_an_item_is_not_the_controller(self):
        mark = common.proof_dir(self.ws) / 'workers' / 'W-3' / 'c1'
        mark.parent.mkdir(parents=True)
        mark.write_text('{}')
        self.refused('controller')
        mark.unlink()
        common.append(self.ws, 'W-3-9', {'kind': 'card', 'ev': 'start', 'subject': 'W-3', 'sitting': 'c1', 'bound': ''})
        self.refused('controller')

    def test_a_session_in_a_workers_folder_or_one_that_cannot_be_placed_is_not_the_controller(self):
        for bound in ('W-1', None):
            with self.subTest(now=bound), mock.patch.object(event, 'bound_item', return_value=bound):
                self.refused('controller')
        for bound in ('W-1', None):
            with self.subTest(opened=bound):
                sid = f'export-{bound}'
                common.append(self.ws, sid, {'kind': 'run', 'ev': 'start', 'subject': 'export', 'sitting': 'c1', 'bound': bound})
                (common.state_dir(self.ws) / 'active-sid.c1').write_text(f'{sid} run\n')
                self.refused('controller')

    def test_an_agents_clone_is_not_the_controller(self):
        (self.ws / 'agents').mkdir()
        (self.ws / 'agents/card-agent.yaml').write_text('kind: card\nassignee: Robin Vale\n')
        self.refused('controller')


class Evidence(World):
    def test_a_missing_item_of_the_checklist_holds_the_merge_and_is_named(self):
        (self.ws / 'sessions/W-1/report.md').write_text('')
        self.refused('report.md is missing')

    def test_checks_that_failed_run_or_cannot_be_read_hold_the_merge(self):
        for state in ('failed', 'pending', 'running', 'success'):
            with self.subTest(state):
                self.slot('code-host', 'sim-check', self.ref, 'build', state)
                self.refused(f'build is {state}')
        self.slot('code-host', 'sim-check', self.ref, 'build', 'passed')
        self.merges()

    def test_a_status_row_that_lacks_or_garbles_a_part_holds_the_merge(self):
        good, real = self.slot('code-host', 'status', self.ref)[0], run.slot_rows
        for change, words in (({'checks': {}}, 'no check'), ({'checks': None}, 'checks'), ({'checks': ['build']}, 'checks'),
                              ({'open_findings': None}, 'open findings'), ({'open_findings': '0'}, 'open findings'), ({'open_findings': False}, 'open findings'),
                              ({'open_findings': 1}, 'open findings'), ({'head': good['head'][:12]}, 'head'), ({'head': None}, 'head'),
                              ({'base': None}, 'base'), ({'base': good['head']}, 'base'), ({'review': 'R9'}, 'R9'), ({'state': 'closed'}, 'closed'),
                              ({'state': None}, 'state')):
            row = {k: v for k, v in {**good, **change}.items() if v is not None}
            with self.subTest(change), mock.patch.object(run, 'slot_rows', lambda ws, name, *a: [row] if a[:1] == ('status',) else real(ws, name, *a)):
                self.assertIn(words, ' '.join(merge_grant.stands(self.ws, self.ref)[1]))
                self.cmd('merge', 'W-1', status=1)
        self.assertEqual((self.state_of(), self.uses()), ('open', []))
        for rows in (None, [], [good, good]):
            with self.subTest(rows), mock.patch.object(run, 'slot_rows', return_value=rows):
                self.assertIn('could not be read', ' '.join(merge_grant.stands(self.ws, self.ref)[1]))
        self.assertEqual(merge_grant.stands(self.ws, self.ref), (good, []))

    def test_the_review_is_required_where_the_setting_is_off_too_and_only_another_sessions_at_this_head(self):
        self.stand('W-1', self.ref, self.commit({'src/more.py': 'x = 1\n'}), review=False)
        self.refused('no review by another session')
        self.assertIn('every row', self.cmd('confirm', 'W-1'))
        self.review(self.ref, self.at(), sitting='W-1-sitting')
        self.refused('no review by another session')
        self.review(self.ref, self.at())
        self.merges()

    def test_an_open_finding_holds_the_merge(self):
        note = Path(self.tmp.name) / 'finding.md'
        note.write_text('severity: note\nA name is unclear.\n')
        self.slot('code-host', 'comment', self.ref, str(note))
        self.refused('1 findings still open')

    def test_what_confirm_only_says_it_could_not_compare_holds_the_merge(self):
        (self.ws / 'sessions/W-1/qa-report.md').write_text(f'## Pass 1, head {"a" * 40}\n\nVerdict: PASS\n')
        self.assertIn('every row', self.cmd('confirm', 'W-1'))
        self.refused('could not compare')

    def test_a_red_ungraded_or_unreadable_item_holds_the_merge(self):
        f = colours.path(self.ws, 'W-1')
        for went_in, out, words in (('red', 'green', 'Red'), ('green', 'red', 'Red'), ('red', None, 'Red'), ('green', None, 'not graded'),
                                    (None, None, 'not graded'), ('blue', 'green', 'cannot be read')):
            with self.subTest((went_in, out)):
                colours.save(self.ws, 'W-1', self.graded(went_in, out))
                self.refused(words)
        for text in ('{', '7', '{"in": "green", "out": "green"}'):
            with self.subTest(text):
                f.write_text(text)
                self.refused('cannot be read')
        f.unlink()
        self.refused('not graded')
        colours.save(self.ws, 'W-1', self.graded('amber', None))
        self.merges()

    def test_an_ungraded_item_behind_the_same_review_request_holds_the_merge(self):
        self.write({'op': 'item', 'item': 'W-3', 'set': {'review': self.ref}})
        self.refused('W-3 is not graded')

    def finish(self, item, **row):
        self.write({'op': 'item', 'item': item, 'set': row})
        self.proof(item, self.at())
        colours.save(self.ws, item, self.graded('green', 'green'))
        for to in ('Ready', 'Ready for release'):
            self.write({'op': 'move', 'item': item, 'to': to, 'why': 'checked'})

    def test_each_item_behind_the_request_passes_all_the_merged_one_must(self):
        self.write({'op': 'item', 'item': 'W-3', 'set': {'review': self.ref}})
        colours.save(self.ws, 'W-3', self.graded('green', 'green'))
        self.refused('W-3 is at', 'sessions/W-3/report.md is missing')
        self.finish('W-3', review=self.ref)
        self.merges()

    def test_the_worker_of_another_item_behind_the_request_is_no_reviewer(self):
        self.stand('W-1', self.ref, self.commit({'src/three.py': 'x = 1\n'}), review=False)
        self.finish('W-3', review=self.ref)
        self.review(self.ref, self.at(), sitting='W-3-sitting', bound='W-3', worker='helper')
        self.refused('no review by another session')
        self.review(self.ref, self.at())
        self.merges()

    def test_two_spellings_of_one_review_id_are_one_review(self):
        for spelled in (self.ref.lower(), f'code#{self.ref[1:]}'):
            with self.subTest(spelled):
                self.assertEqual(merge_grant.one_review(approval.approved_config(self.ws), self.ref, spelled), spelled == self.ref.lower())
        two = {'repositories': ['/x/code', '/x/docs']}
        for cfg, a, b, one in ((two, 'code#7', 'CODE#07', True), (two, 'code#7', 'docs#7', False), (two, 'code#7', '7', True), (two, 'code#7', 'code#8', False),
                               ({'repositories': ['/x/code']}, '7', 'code#7', True)):
            with self.subTest((a, b)):
                self.assertEqual(merge_grant.one_review(cfg, a, b), one)
        self.finish('W-3', review=self.ref.lower())
        colours.save(self.ws, 'W-3', self.graded('red', 'red'))
        self.refused('W-3 is graded Red')
        colours.save(self.ws, 'W-3', self.graded('green', 'green'))
        self.merges()

    def test_an_item_of_another_run_behind_the_request_is_looked_at_too(self):
        other = self.ws / 'sessions/billing'
        other.mkdir(parents=True)
        (other / 'run-ledger.md').write_text('| ' + ' | '.join(['W-9', *(self.ref if c == 'review' else '-' for c in run.LEDGER_CELLS)]) + ' |\n')
        self.refused('W-9')
        (other / 'run-ledger.md').write_text('| ' + ' | '.join(['W-9', *('R77' if c == 'review' else '-' for c in run.LEDGER_CELLS)]) + ' |\n')
        self.merges()

    def test_an_item_that_waits_for_its_owner_holds_the_merge(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('owner_validation: off', 'owner_validation: on'))
        self.share()
        self.assertEqual(self.refused("owner's validation").count('"Yes, validate '), 1)
        yes = {'ev': 'approve', 'gate': event.OWNER_GATE, 'by': 'Robin Vale', 'key': self.ref, **testenv.typed_yes(self.ws, f'Yes, validate {self.ref}.')}
        common.append(self.ws, self.lead, yes)
        at = lambda head: {**yes, 'head': head, **testenv.typed_yes(self.ws, f'Yes, validate {self.ref} at {head}.')}
        words = f'"Yes, validate {self.ref} at {self.at()[:12]}"'
        self.refused("owner's validation", 'names no commit', words, f'validate {self.ref}`')
        common.append(self.ws, self.lead, at('a' * 40))
        self.refused("owner's validation", 'aaaaaaa')
        common.append(self.ws, self.lead, {**at(self.at()), 'by': 'Sam Okoro'})
        self.refused("owner's validation")
        common.append(self.ws, self.lead, at(self.at()))
        self.merges()

    def test_a_skipped_ledger_file_or_a_line_nobody_can_read_holds_the_merge(self):
        mend = testenv.spoil(self.ws / 'telemetry/events/w0.jsonl', 'folder')
        self.assertIn('w0.jsonl', self.cmd('merge', 'W-1', status=1))
        self.assertEqual(self.state_of(), 'open')
        mend()
        broken = self.ws / 'telemetry/events/w1.jsonl'
        broken.write_text('{"ev": "spend", "gra\n')
        self.refused('w1.jsonl:1')
        broken.unlink()
        self.merges()

    def elsewhere(self, *lines):
        other = self.ws / 'sessions/billing/run-ledger.md'
        other.parent.mkdir(parents=True, exist_ok=True)
        head = '# Run ledger: billing\n\n| item | title | needs | worker | branch | review | next |\n| --- | --- | --- | --- | --- | --- | --- |\n'
        other.write_text(head + ''.join(f'{line}\n' for line in lines))

    def test_an_item_of_this_run_that_another_run_ties_to_the_request_is_looked_at_there(self):
        colours.save(self.ws, 'W-3', self.graded('red', 'red'))
        self.elsewhere(f'| W-3 | t | - | - | - | {self.ref} | - |')
        self.refused('W-3 is graded Red', 'the run billing')
        self.elsewhere('| W-3 | t | - | - | - | R77 | - |')
        self.merges()

    def test_a_row_of_any_runs_ledger_that_cannot_be_read_holds_the_merge(self):
        whole = '| W-8 | t | - | - | - | R77 | - |'
        for row in (f'| W-9 | - | {self.ref} | - | - ', f'| W-9 | t | - | - | - | {self.ref} | nex', f'|W-9 | t | - | - | - | {self.ref} | - |', f' | W-9 | t | - | - | - | {self.ref} | - |',
                    f'W-9 {self.ref}', f'| W-9 | t | - | - | - | {self.ref} | - |\n| W-9 | t | - | - | - | - | - |', f'| W-9 | t | a | b | - | - | - | {self.ref} | - |'):
            with self.subTest(row):
                self.elsewhere(whole, row)
                self.refused('sessions/billing/run-ledger.md')
        self.elsewhere(whole)
        own = self.ws / 'sessions/export/run-ledger.md'
        text = own.read_text()
        own.write_text(f'{text}| W-9 | t | {self.ref}\n')
        self.refused('sessions/export/run-ledger.md')
        own.write_text(text)
        self.merges()

    def test_all_proof_is_of_one_commit_whenever_the_request_moves(self):
        reviewed, late = self.at(), self.commit({'src/late.py': 'x = 1\n'})
        real = run.slot_rows
        for turn in range(1, 7):
            seen = []

            def rows(ws, name, *args):
                if args[:1] == ('status',):
                    seen.append(args)
                    if len(seen) == turn and real(ws, name, *args)[0]['state'] == 'open':
                        real(ws, name, 'sim-head', self.ref, late, self.base)
                return real(ws, name, *args)
            self.slot('code-host', 'sim-head', self.ref, reviewed, self.base)
            with self.subTest(turn=turn), mock.patch.object(run, 'slot_rows', rows):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
                    run.main(['--ws', str(self.ws), '--run', 'export', 'merge', 'W-1'])
            if self.state_of() == 'merged':
                break
        self.assertEqual((self.state_of(), self.slot('code-host', 'status', self.ref)[0]['head']), ('merged', reviewed))
        self.assertGreater(turn, 2)
        self.assertEqual({u['head'] for u in self.uses()}, {reviewed})

    def test_a_qa_pass_at_an_older_head_counts_while_the_items_own_change_is_the_same(self):
        saw = self.at()
        testenv.sh(self.tree, 'git', 'checkout', '-q', '--detach', self.base)
        self.base = self.commit({'src/other.py': 'y = 1\n'})
        self.land()
        testenv.sh(self.tree, 'git', 'checkout', '-q', 'code-w1')
        testenv.sh(self.tree, 'git', 'merge', '-q', '--no-edit', self.base)
        self.stand('W-1', self.ref, self.at())
        self.papers('W-1', saw)
        self.merges()

    def test_a_qa_pass_from_before_the_item_changed_holds_the_merge(self):
        saw = self.at()
        self.stand('W-1', self.ref, self.commit({'src/more.py': 'x = 1\n'}))
        self.papers('W-1', saw)
        self.refused(f'QA passed at {saw[:12]}')
        self.papers('W-1', self.at())
        self.merges()

    def just_before(self, late):
        real = merge_grant.Use.start
        return mock.patch.object(merge_grant.Use, 'start', lambda use: (late(), real(use))[1])

    def test_a_head_that_moves_while_the_proof_is_read_holds_the_merge(self):
        with self.just_before(lambda: self.slot('code-host', 'sim-push', self.ref)):
            self.stopped('did not happen', 'moved')
        self.refused('no review by another session')

    def test_a_finding_opened_or_an_item_sent_back_just_before_the_merge_holds_it(self):
        note = Path(self.tmp.name) / 'late.md'
        note.write_text('severity: note\nLate.\n')
        with self.just_before(lambda: self.slot('code-host', 'comment', self.ref, str(note))):
            self.stopped('did not happen', 'open findings')
        self.slot('code-host', 'resolve', self.ref, 'F1')
        with self.just_before(lambda: self.write({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'review: late'})):
            self.stopped('did not happen', 'Ready for release')

    def test_a_gate_the_team_wrote_for_the_call_stays_closed_and_uses_nothing(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('gated_commands:\n', 'gated_commands:\n  ship the code: code-host merge\n'))
        self.share()
        self.stopped('"ship the code" is a gated action')

    def test_a_reader_that_breaks_merges_nothing_and_is_named(self):
        with mock.patch.object(run, 'confirm', side_effect=KeyError('odd')):
            self.refused('close-out checklist')


class Files(World):
    def changed(self, files, before=None):
        if before:
            self.base = self.commit(before)
            self.land()
        self.stand('W-1', self.ref, self.commit(files))

    def test_what_steers_agents_and_what_holds_data_steps_is_told_by_its_path(self):
        for name in ('AGENTS.md', 'web/claude.md', 'CLAUDE.local.md', '.claude/settings.json', 'web/.Claude/skills/x/SKILL.md', '.mcp.json', 'constitution.md',
                     'workspace.yaml', 'tools/workspace.yaml', 'slots/tracker', 'Agents/card.yaml', 'findings/rules.yaml', 'memory/shared/grants.md',
                     'team/memory/shared/grants.md', '.ci/build.yml', '.hooks/pre-push', 'hooks/pre-push', 'plugin/hooks/hooks.json', 'lib/deploy/SKILL.md',
                     '.claude', 'hooks', 'a "quoted" name/AGENTS.md', 'tab\tname/.claude/x', 'AGENT\u017f.md', '.gitattributes', '.gitmodules'):
            with self.subTest(name):
                self.assertTrue(merge_grant.steers(name))
        for name in ('docs/agents.md.txt', 'src/hooks/use.py', 'src/agents/list.py', '.gitignore', 'web/.gitkeep', 'web/slots/a.py', 'logo.bin', 'my.claude/x'):
            with self.subTest(name):
                self.assertFalse(merge_grant.steers(name))
        paths = ['db/migrations/', '*.sql', 'jobs/backfill.py', 'schema*/']
        for name in ('db/migrations/1.py', 'services/shop/DB/Migrations/2.py', 'db/migrations', 'a/b.SQL', 'jobs/backfill.py', 'schema-v2/x.py'):
            with self.subTest(name):
                self.assertTrue(merge_grant.holds_data(name, paths))
        for name in ('db/migrations.md', 'db/x/migrations/1.py', 'b.sql.md', 'jobs/backfill.pyc'):
            with self.subTest(name):
                self.assertFalse(merge_grant.holds_data(name, paths))

    def test_a_change_to_either_holds_the_merge_and_an_ordinary_one_merges(self):
        for name in ('web/AGENTS.md', 'services/shop/db/migrations/2.py'):
            with self.subTest(name):
                self.changed({name: 'x\n'})
                self.refused(name)
                self.commit({name: None})
        self.changed({'src/hooks/use_export.py': 'x\n', 'logo.bin': '\0\1\2', 'émoji 🎈.txt': 'x\n'})
        self.merges()

    def test_a_control_file_moved_away_in_or_removed_holds_the_merge(self):
        text = 'one\ntwo\nthree\nfour\n'
        for name, before, after in (('away', {'AGENTS.md': text}, {'AGENTS.md': None, 'notes.md': text}),
                                    ('in', {'notes.md': text}, {'notes.md': None, 'AGENTS.md': text}),
                                    ('removed', {'AGENTS.md': text}, {'AGENTS.md': None})):
            with self.subTest(name):
                self.again()
                self.changed(after, before)
                self.refused('AGENTS.md')

    def test_a_control_file_made_executable_holds_the_merge(self):
        self.base = self.commit({'AGENTS.md': 'x\n'})
        self.land()
        (self.tree / 'AGENTS.md').chmod(0o755)
        self.changed({})
        self.refused('AGENTS.md')

    def test_a_link_in_place_of_the_folder_and_a_binary_control_file_hold_the_merge(self):
        (self.tree / '.claude').symlink_to('src')
        self.changed({'AGENTS.md': '\0\1'})
        self.refused('.claude', 'AGENTS.md')

    def test_a_repository_inside_the_repository_holds_the_merge(self):
        testenv.sh(self.tree, 'git', 'update-index', '--add', '--cacheinfo', f'160000,{self.base},vendor/lib')
        testenv.sh(self.tree, 'git', 'commit', '-q', '-m', 'lib')
        self.stand('W-1', self.ref, self.at())
        self.refused('vendor/lib')

    def test_commits_that_no_clone_here_holds_or_that_change_nothing_hold_the_merge(self):
        for head, base in (('b' * 40, self.base), (self.at(), 'c' * 40)):
            with self.subTest(head=head[:7], base=base[:7]):
                self.assertIn('no clone', merge_grant.changed(self.ws, 'W-1', base, head)[1])
        was = self.at()
        self.land()
        self.assertIn('no changed file', merge_grant.changed(self.ws, 'W-1', was, self.commit({}))[1])

    def test_a_base_that_main_does_not_hold_hides_nothing(self):
        between = self.commit({'AGENTS.md': 'x\n'})
        head = self.commit({'src/z.py': 'z\n'})
        self.stand('W-1', self.ref, head)
        self.refused('AGENTS.md')
        self.slot('code-host', 'sim-head', self.ref, head, between)
        self.refused('no commit of the main branch')
        testenv.sh(self.code, 'git', 'update-ref', 'refs/remotes/origin/main', between)
        self.refused('no commit of the main branch')

    def test_what_main_took_back_counts_as_changed(self):
        start = self.base
        took = self.commit({'AGENTS.md': 'v2\n'})
        self.commit({'AGENTS.md': None})
        self.land()
        testenv.sh(self.tree, 'git', 'reset', '-q', '--hard', start)
        self.base = took
        self.changed({'AGENTS.md': 'v2\n', 'src/z.py': 'z\n'})
        self.refused('AGENTS.md')
        self.changed({'AGENTS.md': None})
        self.base = start
        self.changed({'src/z.py': 'y\n'})
        self.merges()

    def test_a_main_branch_that_cannot_be_read_or_is_not_fetched_holds_the_merge(self):
        away = self.code_origin.with_name('away.git')
        self.code_origin.rename(away)
        self.refused('main branch of code')
        away.rename(self.code_origin)
        other = Path(self.tmp.name) / 'other-code'
        testenv.sh(self.ws, 'git', 'clone', '-q', str(self.code_origin), str(other))
        testenv.sh(other, 'git', '-c', 'user.name=Robin Vale', '-c', 'user.email=t@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'on')
        testenv.sh(other, 'git', 'push', '-q', 'origin', 'HEAD:main')
        self.refused('fetch')
        testenv.sh(self.code, 'git', 'fetch', '-q', 'origin')
        self.merges()

    def test_a_data_path_that_matches_no_file_opens_nothing_and_is_named(self):
        self.changed({'db/migrations/2.sql': 'drop\n'})
        for paths, wrong in (('db/migrations/ *.sql', 'db/migrations/ *.sql'), ('.sql', '.sql'), ('unknown.', 'unknown.'), ('code/db/migrations/', 'code/db/migrations/'),
                             ('db/migrations/ and jobs/', 'db/migrations/ and jobs/'), ('*.sql, jobs/backfill.py', 'jobs/backfill.py')):
            with self.subTest(paths):
                self.grant(entry(Data_paths=paths))
                self.refused('Data-paths', f'{wrong} matches no file')
        self.grant(entry(Data_paths='db/migrations/, *.SQL'))
        self.refused('db/migrations/2.sql')
        self.changed({'db/migrations/2.sql': None, 'src/z.py': 'z\n'})
        self.merges()

    def test_a_data_path_may_match_in_any_repository_in_scope_and_each_is_read(self):
        docs, origin = Path(self.tmp.name) / 'docs', Path(self.tmp.name) / 'docs.git'
        self.repo(docs, Path(self.tmp.name) / 'docs-w1')
        (docs / 'seed').mkdir()
        (docs / 'seed/people.csv').write_text('a\n')
        testenv.sh(docs, 'git', 'add', '-A')
        testenv.sh(docs, 'git', 'commit', '-q', '-m', 'seed')
        testenv.sh(docs.parent, 'git', 'clone', '-q', '--bare', str(docs), str(origin))
        testenv.sh(docs, 'git', 'remote', 'add', 'origin', str(origin))
        self.team(f'  - {docs.resolve()}\n')
        cfg = self.ws / 'workspace.yaml'
        text = cfg.read_text().replace(f'  - {docs.resolve()}\n', '')
        cfg.write_text(text.replace('repositories:\n', f'repositories:\n  - {docs.resolve()}\n'))
        self.share()
        g = {'scope': ['code', 'docs'], 'data': ['db/migrations/', 'seed/']}
        self.assertEqual(merge_grant.unmatched(self.ws, 'W-1', 'code', g), [])
        self.assertIn('seed/ matches no file', ' '.join(merge_grant.unmatched(self.ws, 'W-1', 'code', {**g, 'scope': ['code']})))
        origin.rename(origin.with_name('gone.git'))
        self.assertIn('main branch of docs', ' '.join(merge_grant.unmatched(self.ws, 'W-1', 'code', g)))
        self.assertEqual(merge_grant.unmatched(self.ws, 'W-1', 'code', {**g, 'data': ['db/migrations/']}), [])

    def test_the_repositorys_own_settings_hide_nothing(self):
        for name, value in (('diff.relative', 'true'), ('diff.ignoreSubmodules', 'all'), ('diff.noprefix', 'true'), ('diff.renames', 'copies')):
            testenv.sh(self.code, 'git', 'config', name, value)
        self.changed({'AGENTS.md': 'x\n', '.gitattributes': 'AGENTS.md -diff\n'})
        self.refused('AGENTS.md', '.gitattributes')


class Ceiling(World):
    def second(self):
        self.base = self.at()
        self.land()
        return self.finished('W-3', {'src/footer.py': 'x = 1\n'})

    def test_the_last_merge_it_covers_passes_and_the_next_one_does_not(self):
        self.grant(entry(Ceiling='1'))
        self.merges()
        ref = self.second()
        self.assertIn('covers 1, and 1', self.cmd('merge', 'W-3', status=1))
        self.assertEqual(self.state_of(ref), 'open')
        self.grant(entry(Ceiling='2'))
        self.cmd('merge', 'W-3')
        self.assertEqual(self.state_of(ref), 'merged')

    def test_a_line_on_the_teams_branch_cut_anywhere_makes_the_count_unknown(self):
        f = self.ws / 'telemetry/events/other.jsonl'
        for cut in ('{"ev": "spend", "kind": "run", "gate": "merge a review requ', '{"ev": "spend", "grant_id": "x', '{}\n'):
            with self.subTest(cut):
                f.write_text(cut)
                self.share()
                f.unlink()
                self.refused('how many merges')
        f.symlink_to('W-1-1.jsonl')
        self.share()
        f.unlink()
        self.refused('how many merges')
        self.share()
        common.append(self.ws, 'other', {'ev': 'note', 'kind': 'run'})
        self.share()
        f.unlink()
        self.merges()

    def test_a_ledger_folder_on_the_teams_branch_that_is_no_folder_of_plain_files_makes_the_count_unknown(self):
        events, keep = self.ws / 'telemetry/events', Path(self.tmp.name) / 'keep'
        shutil.move(events, keep)
        for name, make in (('a link', lambda: events.symlink_to('../x')), ('a file', lambda: events.write_text('x\n')),
                           ('a folder in it', lambda: ((events / 'more').mkdir(parents=True), (events / 'more/a.jsonl').write_text('x\n'))),
                           ('a link in it', lambda: (events.mkdir(), (events / 'note').symlink_to('../x')))):
            with self.subTest(name):
                make()
                self.share()
                shutil.rmtree(events) if events.is_dir() and not events.is_symlink() else events.unlink()
                shutil.copytree(keep, events)
                self.refused('how many merges')
                shutil.rmtree(events)
        above = self.ws / 'telemetry'
        shutil.move(above, keep.with_name('above'))
        above.symlink_to('x')
        self.share()
        above.unlink()
        shutil.move(keep.with_name('above'), above)
        shutil.copytree(keep, events)
        self.refused('how many merges')
        self.share()
        self.merges()

    def test_a_use_that_only_the_teams_branch_holds_counts(self):
        self.grant(entry(Ceiling='1'))
        ident = merge_grant.ident(approval.grants(self.ws)[0]['title'])
        common.append(self.ws, 'export-elsewhere', {'ev': 'spend', 'kind': 'run', 'gate': event.MERGE_GATE, 'key': 'R9', 'head': 'd' * 40, 'grant_id': ident})
        self.share()
        (self.ws / 'telemetry/events/export-elsewhere.jsonl').unlink()
        self.stopped('covers 1, and 1')

    def start(self, item):
        return subprocess.Popen([sys.executable, '-B', str(RUN), '--ws', str(self.ws), '--run', 'export', 'merge', item], cwd=self.ws,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_two_calls_at_once_never_go_over_it(self):
        self.grant(entry(Ceiling='1'))
        ref = self.second()
        calls = [self.start('W-1'), self.start('W-3')]
        said = [c.communicate(timeout=120) for c in calls]
        self.assertEqual(sorted(c.returncode for c in calls), [0, 1], said)
        self.assertEqual(sorted((self.state_of(), self.state_of(ref))), ['merged', 'open'])
        self.assertEqual(len(self.uses()), 1)

    def test_a_call_killed_as_the_merge_starts_has_used_one(self):
        self.grant(entry(Ceiling='1'))
        real, here = Path(self.tmp.name) / 'real', self.ws / 'slots/code-host'
        real.mkdir()
        shutil.move(here, real / 'code-host')
        here.write_text(f'#!/bin/sh\n[ "$1" = merge ] && [ "$2" != 2147483647 ] && kill -9 $PPID && exit 1\nexec "{real}/code-host" "$@"\n')
        here.chmod(0o755)
        call = self.start('W-1')
        said = call.communicate(timeout=120)
        self.assertEqual(call.returncode, -9, said)
        self.stopped('covers 1, and 1', uses=1)

    def test_a_count_that_cannot_be_held_merges_nothing(self):
        (common.proof_dir(self.ws) / 'merge-grants.lock').mkdir(parents=True)
        self.stopped('could not be held')

    def test_a_use_does_not_make_a_later_typed_yes_look_used(self):
        self.slot('code-host', 'sim-rule', 'approvals', '1')
        self.stopped('may have merged', uses=1)
        yes = {'ev': 'approve', 'gate': event.MERGE_GATE, 'by': 'Robin Vale', 'key': self.ref, 'head': self.at(), 'sid': self.lead,
               **testenv.typed_yes(self.ws, f'Yes, merge {self.ref} at {self.at()}.')}
        with (self.ws / 'telemetry/events' / f'{self.lead}.jsonl').open('a') as f:
            f.write(run.json.dumps(yes) + '\n')
        self.typed_yes()
        self.assertIsNotNone(event.merge_yes(self.ws, self.ref))


if __name__ == '__main__':
    unittest.main()
