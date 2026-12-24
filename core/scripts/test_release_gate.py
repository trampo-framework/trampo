#!/usr/bin/env python3
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import colours  # noqa: E402
import common  # noqa: E402
import test_agent  # noqa: E402
import test_outward  # noqa: E402
import outward  # noqa: E402
import release_gate  # noqa: E402
import run  # noqa: E402
from test_slots import mocked  # noqa: E402


def git(repo, *args):
    return testenv.sh(repo, 'git', *args)


def commit(repo, name, text, message='change', push=True):
    (repo / name).write_text(text)
    git(repo, 'add', name)
    git(repo, 'commit', '-q', '-m', message)
    if push and 'origin' in git(repo, 'remote').split():
        git(repo, 'push', '-q', 'origin', 'HEAD')
    return git(repo, 'rev-parse', 'HEAD')


def code_repo(top):
    repo = Path(top) / 'code'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'main')
    git(repo, 'config', 'user.name', 'Robin Vale')
    git(repo, 'config', 'user.email', 'test@example.invalid')
    commit(repo, 'a.txt', ''.join(f'line {n}\n' for n in range(20)), 'start')
    git(Path(top), 'init', '-q', '--bare', '-b', 'main', 'origin.git')
    git(repo, 'remote', 'add', 'origin', str(Path(top) / 'origin.git'))
    git(repo, 'push', '-q', 'origin', 'main')
    git(repo, 'checkout', '-q', '-b', 'feature')
    commit(repo, 'own.txt', 'mine\n', 'own change')
    return repo


def base_moves(repo, name='base.txt', text='from base\n'):
    git(repo, 'checkout', '-q', 'main')
    commit(repo, name, text, 'base moves')
    git(repo, 'push', '-q', 'origin', 'main')
    git(repo, 'checkout', '-q', 'feature')


def merge_base(repo):
    git(repo, 'merge', '-q', '--no-edit', 'main')
    git(repo, 'push', '-q', 'origin', 'HEAD')
    return git(repo, 'rev-parse', 'HEAD')


class Signature(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.ws = testenv.workspace(top / 'ws')
        self.repo = code_repo(top)
        self.signed = git(self.repo, 'rev-parse', 'HEAD')
        release_gate.sign(self.ws, 'W-1', self.repo, self.signed, 'main', 'person')

    def tearDown(self):
        self.tmp.cleanup()

    def carried(self, head):
        return release_gate.carried(self.repo, release_gate.load(self.ws, 'W-1')['signature'], head)[0]

    def test_a_signature_records_the_commit_who_signed_and_when(self):
        sig = release_gate.load(self.ws, 'W-1')['signature']
        self.assertEqual((sig['commit'], sig['by']), (self.signed, 'person'))
        self.assertRegex(sig['at'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')

    def test_only_a_person_signs(self):
        with self.assertRaises(release_gate.Refused):
            release_gate.sign(self.ws, 'W-2', self.repo, self.signed, 'main', 'agent')
        self.assertIsNone(release_gate.load(self.ws, 'W-2')['signature'])

    def test_the_signed_commit_carries_itself(self):
        self.assertTrue(self.carried(self.signed))

    def test_a_merge_of_the_base_branch_keeps_the_signature(self):
        base_moves(self.repo)
        self.assertTrue(self.carried(merge_base(self.repo)))

    def test_two_update_rounds_in_a_row_keep_it_because_the_carry_is_measured_from_the_signed_commit(self):
        base_moves(self.repo)
        self.assertTrue(self.carried(merge_base(self.repo)))
        base_moves(self.repo, 'more.txt', 'again\n')
        self.assertTrue(self.carried(merge_base(self.repo)))

    def test_a_base_change_beside_the_items_own_lines_keeps_it_though_the_line_numbers_move(self):
        text = ''.join(f'line {n}\n' for n in range(20))
        git(self.repo, 'checkout', '-q', 'main')
        commit(self.repo, 'a.txt', 'top\n' + text, 'base adds a line above')
        git(self.repo, 'push', '-q', 'origin', 'main')
        git(self.repo, 'checkout', '-q', 'feature')
        self.assertTrue(self.carried(merge_base(self.repo)))

    def test_a_real_change_loses_the_signature(self):
        self.assertFalse(self.carried(commit(self.repo, 'own.txt', 'mine, changed\n')))

    def test_a_real_change_stays_lost_through_a_later_merge_of_the_base(self):
        changed = commit(self.repo, 'own.txt', 'mine, changed\n')
        self.assertFalse(self.carried(changed))
        base_moves(self.repo)
        self.assertFalse(self.carried(merge_base(self.repo)))

    def test_a_new_file_of_the_items_own_loses_it(self):
        self.assertFalse(self.carried(commit(self.repo, 'extra.txt', 'new\n')))

    def test_a_base_ref_that_does_not_exist_is_not_a_carry(self):
        sig = {**release_gate.load(self.ws, 'W-1')['signature'], 'base': 'no-such-branch'}
        ok, why = release_gate.carried(self.repo, sig, commit(self.repo, 'x.txt', 'x\n'))
        self.assertFalse(ok)
        self.assertIn('no-such-branch', why)

    def test_a_change_of_indentation_alone_loses_it_since_it_changes_what_a_file_means(self):
        self.assertFalse(self.carried(commit(self.repo, 'own.txt', '    mine\n')))

    def test_a_change_of_line_endings_alone_loses_it(self):
        self.assertFalse(self.carried(commit(self.repo, 'own.txt', 'mine\r\n')))

    def test_the_signature_records_the_commit_the_change_was_measured_from(self):
        sig = release_gate.load(self.ws, 'W-1')['signature']
        self.assertEqual(sig['merge_base'], git(self.repo, 'rev-parse', 'main'))

    def test_a_local_base_ref_moved_to_hold_the_unsigned_change_does_not_carry_it(self):
        commit(self.repo, 'own2.txt', 'unsigned work\n')
        git(self.repo, 'checkout', '-q', 'main')
        commit(self.repo, 'own2.txt', 'unsigned work\n', 'a look-alike on the local base only', push=False)
        git(self.repo, 'checkout', '-q', 'feature')
        head = merge_base(self.repo)
        self.assertFalse(self.carried(head))

    def test_a_base_the_team_has_rewritten_so_the_signed_base_is_gone_does_not_carry(self):
        git(self.repo, 'checkout', '-q', '--orphan', 'other')
        commit(self.repo, 'z.txt', 'z\n', 'orphan root')
        git(self.repo, 'push', '-q', '--force', 'origin', 'other:main')
        git(self.repo, 'checkout', '-q', 'feature')
        head = commit(self.repo, 'x.txt', 'x\n')
        ok, why = release_gate.carried(self.repo, release_gate.load(self.ws, 'W-1')['signature'], head)
        self.assertFalse(ok)
        self.assertIn('shared base', why)

    def test_a_head_only_this_clone_holds_does_not_carry_the_signature(self):
        base_moves(self.repo)
        git(self.repo, 'merge', '-q', '--no-edit', 'main')
        ok, why = release_gate.carried(self.repo, release_gate.load(self.ws, 'W-1')['signature'], git(self.repo, 'rev-parse', 'HEAD'))
        self.assertFalse(ok)
        self.assertIn('shared remote', why)

    def test_a_commit_the_team_cannot_see_is_not_signed(self):
        local = commit(self.repo, 'private.txt', 'p\n', push=False)
        with self.assertRaises(release_gate.Refused):
            release_gate.sign(self.ws, 'W-3', self.repo, local, 'main', 'person')

    def test_a_workspace_with_no_shared_remote_for_the_base_signs_nothing(self):
        git(self.repo, 'remote', 'remove', 'origin')
        with self.assertRaises(release_gate.Refused):
            release_gate.sign(self.ws, 'W-3', self.repo, self.signed, 'main', 'person')

    def test_a_base_or_commit_that_could_read_as_an_option_is_refused(self):
        for base, commit_id in (('--output=x', self.signed), ('main', '--output=x'), ('-main', self.signed)):
            with self.assertRaises(release_gate.Refused):
                release_gate.sign(self.ws, 'W-3', self.repo, commit_id, base, 'person')

    def test_an_item_id_that_could_name_a_path_is_refused(self):
        with self.assertRaises(release_gate.Refused):
            release_gate.sign(self.ws, '../x', self.repo, self.signed, 'main', 'person')


ALL_PASS = {name: {'pass': True, 'why': ''} for name in release_gate.CHECKS}


def failing(*names):
    return {n: {'pass': n not in names, 'why': '' if n not in names else 'it did not'} for n in release_gate.CHECKS}


class Command(unittest.TestCase):
    def test_a_clone_that_acts_as_an_agent_cannot_sign(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        top = Path(tmp.name)
        ws = testenv.workspace(top / 'ws', who='Tin Agent')
        (ws / 'agents').mkdir()
        (ws / 'agents' / 'card-agent.yaml').write_text('kind: card\nassignee: Tin Agent\ncap: 1\ninterval: 15\nlaunch: agents/l.sh\n')
        repo = code_repo(top)
        self.assertEqual(release_gate.main(['--ws', str(ws), 'sign', 'W-1', git(repo, 'rev-parse', 'HEAD'), '--repo', str(repo)]), 1)
        self.assertIsNone(release_gate.load(ws, 'W-1')['signature'])

    def test_a_person_signs_and_the_check_reads_it(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        top = Path(tmp.name)
        ws = testenv.workspace(top / 'ws')
        repo = code_repo(top)
        head = git(repo, 'rev-parse', 'HEAD')
        colours.write(ws, 'W-1', 'out', 'amber', 'person', 'r1')
        self.assertEqual(release_gate.main(['--ws', str(ws), 'sign', 'W-1', head, '--repo', str(repo)]), 0)
        self.assertEqual(release_gate.main(['--ws', str(ws), 'check', 'W-1', head, '--repo', str(repo)]), 0)


class Verdict(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.ws = testenv.workspace(top / 'ws')
        self.repo = code_repo(top)
        self.head = git(self.repo, 'rev-parse', 'HEAD')

    def tearDown(self):
        self.tmp.cleanup()

    def colour(self, out, item='W-1'):
        colours.write(self.ws, item, 'out', out, 'person', 'r1')

    def verdict(self, item='W-1'):
        return release_gate.decide(self.ws, item, self.head, self.repo)

    def sign(self, item='W-1'):
        release_gate.sign(self.ws, item, self.repo, self.head, 'main', 'person')

    def test_nothing_is_released_unsigned_whatever_its_colour(self):
        for out in ('green', 'amber', 'red'):
            self.colour(out, f'W-{out}')
            release_gate.record(self.ws, f'W-{out}', self.head, ALL_PASS)
            v = self.verdict(f'W-{out}')
            self.assertFalse(v['release'], out)
            self.assertTrue([w for w in v['waits'] if 'signature' in w], out)

    def test_an_item_with_no_colour_yet_is_not_released_unsigned_either(self):
        self.assertFalse(self.verdict()['release'])

    def test_a_signed_green_item_with_three_passing_checks_is_released(self):
        self.colour('green')
        release_gate.record(self.ws, 'W-1', self.head, ALL_PASS)
        self.sign()
        v = self.verdict()
        self.assertEqual((v['release'], v['waits']), (True, []))

    def test_a_signed_amber_item_needs_no_checks(self):
        self.colour('amber')
        self.sign()
        self.assertTrue(self.verdict()['release'])

    def test_no_signature_releases_an_item_whose_proof_is_older_than_its_newest_shared_commit(self):
        store = agent.kept(self.ws) / 'outward.json'
        store.parent.mkdir(parents=True, exist_ok=True)
        for out in ('green', 'amber', 'red'):
            self.colour(out)
            release_gate.record(self.ws, 'W-1', self.head, ALL_PASS)
            self.sign()
            store.write_text(json.dumps({'W-1': {'commit': self.head, 'proof': 'p', 'proofs': {'p': 'a' * 40}}}))
            v = self.verdict()
            self.assertFalse(v['release'], out)
            self.assertIn(f'{self.head} is the newest shared commit', v['waits'][0])
            store.write_text(json.dumps({'W-1': {'commit': self.head, 'proof': 'q', 'proofs': {'q': self.head}}}))
            self.assertTrue(self.verdict()['release'], out)

    def test_a_damaged_hand_over_record_holds_a_signed_item_and_names_no_command(self):
        self.colour('amber')
        self.sign()
        self.assertTrue(self.verdict()['release'])
        for what, text in test_outward.DAMAGED.items():
            with self.subTest(what):
                f = test_outward.damage(self.ws, text)
                self.assertEqual(self.verdict()['waits'], [f'{f} {test_outward.UNREAD}'])
                self.assertIn(str(f), release_gate.proof_check(self.ws, 'W-1', self.head)['why'])

    def test_a_green_item_whose_checks_were_never_recorded_waits_and_is_not_raised(self):
        self.colour('green')
        self.sign()
        v = self.verdict()
        self.assertFalse(v['release'])
        self.assertEqual(v['colour'], 'green')
        self.assertIsNone(release_gate.load(self.ws, 'W-1')['raised'])

    def test_checks_recorded_at_an_older_head_count_for_nothing(self):
        self.colour('green')
        release_gate.record(self.ws, 'W-1', 'a' * 40, ALL_PASS)
        self.sign()
        self.assertFalse(self.verdict()['release'])

    def test_each_failed_check_raises_a_green_item_to_amber_and_stops_the_release(self):
        for name in release_gate.CHECKS:
            item = f'W-{name}'
            self.colour('green', item)
            release_gate.record(self.ws, item, self.head, failing(name))
            self.sign(item)
            v = self.verdict(item)
            self.assertFalse(v['release'], name)
            self.assertEqual((v['colour'], v['failed']), ('amber', [name]), name)
            self.assertEqual(release_gate.load(self.ws, item)['raised'], {'head': self.head, 'to': 'amber', 'failed': [name]})

    def test_a_check_missing_from_the_record_counts_as_failed(self):
        self.colour('green')
        release_gate.record(self.ws, 'W-1', self.head, {k: v for k, v in ALL_PASS.items() if k != 'review'})
        self.sign()
        v = self.verdict()
        self.assertEqual((v['release'], v['failed']), (False, ['review']))

    def test_a_failed_check_is_recorded_beside_the_signature_too(self):
        self.colour('green')
        release_gate.record(self.ws, 'W-1', self.head, failing('tests'))
        self.sign()
        sig = release_gate.load(self.ws, 'W-1')['signature']
        self.assertEqual(sig['checks']['tests']['pass'], False)
        self.assertEqual({k: v['pass'] for k, v in sig['checks'].items()}, {'tests': False, 'review': True, 'proof': True})

    def test_the_signature_records_every_check_beside_it(self):
        self.colour('green')
        release_gate.record(self.ws, 'W-1', self.head, ALL_PASS)
        self.sign()
        self.assertEqual(set(release_gate.load(self.ws, 'W-1')['signature']['checks']), set(release_gate.CHECKS))

    def test_a_changed_head_needs_a_new_signature(self):
        self.colour('amber')
        self.sign()
        self.head = commit(self.repo, 'own.txt', 'mine, changed\n')
        v = self.verdict()
        self.assertFalse(v['release'])
        self.assertTrue([w for w in v['waits'] if 'signed' in w], v)


class Evidence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.ws = mocked(testenv.workspace(top / 'ws'), top / 'world')
        draft = top / 'review.md'
        draft.write_text('Change\nbody\n')
        self.ref = run.slot_rows(self.ws, 'code-host', 'open-review', 'feature', str(draft))[0]['review']
        self.head = self.row()['head']

    def tearDown(self):
        self.tmp.cleanup()

    def row(self):
        return next(r for r in run.slot_rows(self.ws, 'code-host', 'list') if r['review'] == self.ref)

    def prove(self, text=None, commit=None, covers=None):
        proof = text if text is not None else f'Proved on the test environment at {self.head[:7]}\n'
        d = self.ws / 'sessions' / 'W-1'
        d.mkdir(parents=True, exist_ok=True)
        (d / 'proof.md').write_text(proof)
        store = agent.kept(self.ws) / 'outward.json'
        store.parent.mkdir(parents=True, exist_ok=True)
        text = outward.proof_digest(proof)
        store.write_text(json.dumps({'W-1': {'commit': commit or self.head, 'proof': text, 'proofs': {text: covers or commit or self.head}}}))

    def write(self, head=None):
        return release_gate.evidence(self.ws, 'W-1', head or self.head, self.ref)

    def reviewed(self, head=None, state='reviewed'):
        (self.ws / 'agents').mkdir(exist_ok=True)
        (self.ws / 'agents' / 'review-agent.yaml').write_text('kind: review\nassignee: Tin Agent\n')
        agent.mark(self.ws, 'review-agent', 'reviews', json.dumps({self.ref: {'ref': self.ref, 'state': state, 'head': head or self.head}}))

    def passes(self):
        run.slot_rows(self.ws, 'code-host', 'sim-check', self.ref, 'ci', 'passed')
        self.prove()
        self.reviewed()

    def test_three_passing_checks_are_written_beside_the_head_they_were_read_at(self):
        self.passes()
        checks = self.write()
        self.assertEqual({k: v['pass'] for k, v in checks.items()}, {'tests': True, 'review': True, 'proof': True})
        rec = release_gate.load(self.ws, 'W-1')['evidence']
        self.assertEqual((rec['head'], set(rec['checks'])), (self.head, set(release_gate.CHECKS)))

    def test_a_failed_check_is_recorded_as_a_failure_with_its_reason(self):
        self.passes()
        run.slot_rows(self.ws, 'code-host', 'sim-check', self.ref, 'ci', 'failed')
        self.write()
        tests = release_gate.load(self.ws, 'W-1')['evidence']['checks']['tests']
        self.assertEqual(tests['pass'], False)
        self.assertIn('ci', tests['why'])

    def test_no_check_at_all_is_not_a_passing_test_run(self):
        self.prove()
        self.assertFalse(self.write()['tests']['pass'])

    def test_a_check_still_running_is_not_a_pass(self):
        run.slot_rows(self.ws, 'code-host', 'sim-check', self.ref, 'ci', 'running')
        self.prove()
        self.assertFalse(self.write()['tests']['pass'])

    def test_an_open_review_finding_fails_the_review_check(self):
        self.passes()
        f = Path(self.tmp.name) / 'f.md'
        f.write_text('severity: minor\nA name is unclear\n')
        run.slot_rows(self.ws, 'code-host', 'comment', self.ref, str(f))
        checks = self.write()
        self.assertEqual((checks['review']['pass'], checks['tests']['pass']), (False, True))

    def test_a_resolved_finding_no_longer_fails_it(self):
        self.passes()
        f = Path(self.tmp.name) / 'f.md'
        f.write_text('severity: minor\nA name is unclear\n')
        run.slot_rows(self.ws, 'code-host', 'comment', self.ref, str(f))
        run.slot_rows(self.ws, 'code-host', 'resolve', self.ref, 'F1')
        self.assertTrue(self.write()['review']['pass'])

    def test_zero_open_findings_without_a_review_at_the_head_fails_the_review_check(self):
        self.passes()
        agent.mark(self.ws, 'review-agent', 'reviews', '{}')
        review = self.write()['review']
        self.assertFalse(review['pass'])
        self.assertIn(f'no review finished at {self.head[:7]}', review['why'])

    def test_a_review_finished_at_an_earlier_head_does_not_cover_this_one(self):
        self.passes()
        self.reviewed(head='d' * 40)
        self.assertFalse(self.write()['review']['pass'])

    def test_a_review_still_working_or_not_reviewed_is_not_a_review(self):
        self.passes()
        for state in ('working', 'not-reviewed'):
            self.reviewed(state=state)
            self.assertFalse(self.write()['review']['pass'], state)

    def test_an_approval_alone_is_not_a_review_at_the_head(self):
        self.passes()
        agent.mark(self.ws, 'review-agent', 'reviews', '{}')
        run.slot_rows(self.ws, 'code-host', 'sim-approve', self.ref, 'Ari Penn')
        self.assertFalse(self.write()['review']['pass'])

    def test_a_record_kept_by_an_agent_of_another_kind_is_not_a_review(self):
        self.passes()
        (self.ws / 'agents' / 'review-agent.yaml').write_text('kind: card\nassignee: Tin Agent\n')
        self.assertFalse(self.write()['review']['pass'])

    def test_a_team_with_no_review_agent_fails_the_review_check(self):
        self.passes()
        (self.ws / 'agents' / 'review-agent.yaml').unlink()
        self.assertFalse(self.write()['review']['pass'])

    def test_a_review_whose_head_moved_fails_tests_and_review_at_the_commit_asked_about(self):
        self.passes()
        checks = self.write(head='b' * 40)
        self.assertEqual((checks['tests']['pass'], checks['review']['pass']), (False, False))

    def test_a_review_request_the_code_host_does_not_list_fails_both(self):
        self.passes()
        checks = release_gate.evidence(self.ws, 'W-1', self.head, 'R99')
        self.assertEqual((checks['tests']['pass'], checks['review']['pass']), (False, False))

    def test_a_proof_that_does_not_name_the_head_fails(self):
        self.passes()
        self.prove(text='Proved on the test environment\n')
        self.assertFalse(self.write()['proof']['pass'])

    def test_a_proof_for_another_commit_fails(self):
        self.passes()
        self.prove(commit='c' * 40)
        self.assertFalse(self.write()['proof']['pass'])

    def test_a_proof_handed_over_before_the_newest_shared_commit_fails(self):
        self.passes()
        self.prove(covers='c' * 40)
        self.assertFalse(self.write()['proof']['pass'])

    def test_a_proof_whose_commit_no_record_names_fails(self):
        self.passes()
        store, done = outward.progress(self.ws)
        del done['W-1']['proofs']
        store.write_text(json.dumps(done))
        self.assertFalse(self.write()['proof']['pass'])

    def test_a_proof_nobody_posted_fails(self):
        run.slot_rows(self.ws, 'code-host', 'sim-check', self.ref, 'ci', 'passed')
        self.assertFalse(self.write()['proof']['pass'])

    def test_a_proof_edited_after_it_was_posted_fails(self):
        self.passes()
        (self.ws / 'sessions' / 'W-1' / 'proof.md').write_text(f'Edited later, {self.head[:7]}\n')
        self.assertFalse(self.write()['proof']['pass'])


SATURDAY = 1797062400
TEAM_WEEK = 'timezone: UTC\npeople_hours:\n  days: mon-fri\n  start: 09:00\n  end: 17:00\n'


def waiting(why='no release signature yet: a person signs the item'):
    return {'release': False, 'waits': [why], 'warnings': [], 'colour': 'amber', 'failed': []}


class Handover(test_agent.World):
    def asks(self):
        return run.slot_rows(self.lead, 'ask', 'sim-open')

    def hand_over(self, verdict, item='W-1', now=None):
        return release_gate.hand_over(self.bot, 'card-agent', item, verdict, now or 1797000000)

    def test_a_release_handed_to_a_person_is_asked_and_blocked_in_the_same_step(self):
        notes = self.hand_over(waiting())[0]
        self.assertEqual(len(self.asks()), 1)
        self.assertIn('W-1', self.asks()[0]['subject'])
        row = agent.load(self.bot, 'card-agent', 'blockers')['release:W-1']
        self.assertEqual(row['ask'], self.asks()[0]['key'])
        self.assertTrue(notes)
        sid = agent.day_ledger(self.bot, 'card-agent', 'card', 1797000000)
        ledger = [e for e in common.session_events(self.bot, sid) if e['ev'] == 'block']
        self.assertEqual([e.get('ask') for e in ledger], [row['ask']])

    def test_the_row_is_written_for_a_person_to_read(self):
        self.hand_over(waiting())
        text = (self.bot / 'sessions' / 'agents' / 'card-agent' / 'blockers.md').read_text()
        self.assertIn('W-1', text)
        self.assertIn('signs the item', text)

    def test_a_wait_already_open_is_not_asked_again(self):
        self.hand_over(waiting())
        self.assertEqual(self.hand_over(waiting()), ([], []))
        self.assertEqual(len(self.asks()), 1)

    def test_the_ask_names_why_a_failed_check_raised_the_item(self):
        self.hand_over({**waiting('tests failed, so it is raised to Amber'), 'failed': ['tests']})
        self.assertIn('raised to Amber', self.asks()[0]['text'])

    def test_a_release_that_may_go_clears_the_row(self):
        self.hand_over(waiting())
        self.hand_over({'release': True, 'waits': [], 'warnings': [], 'colour': 'green', 'failed': []})
        self.assertTrue(agent.load(self.bot, 'card-agent', 'blockers')['release:W-1']['cleared'])

    def test_outside_people_hours_the_ask_is_held_and_the_wait_is_still_written(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + TEAM_WEEK)
        self.hand_over(waiting(), now=SATURDAY)
        self.assertEqual(self.asks(), [])
        self.assertEqual(len(agent.load(self.bot, 'card-agent', 'held')), 1)
        self.assertIn('release:W-1', agent.load(self.bot, 'card-agent', 'blockers'))


class ReadyStepWorld(test_outward.Card):
    def ready(self):
        first = self.items[0]
        self.tick()
        self.hand(first, 'aaa1111')
        self.tick()
        self.hand(first, 'aaa1111', proof=f'**{first}: the export works on staging, aaa1111**\n')
        self.tick()
        self.tick()
        return first


class ReadyStep(ReadyStepWorld):
    def test_the_item_moves_to_ready_the_evidence_is_written_and_a_person_is_asked_to_sign(self):
        first = self.ready()
        self.assertEqual(self.states()[first], 'ready for release')
        seen = release_gate.load(self.bot, first)['evidence']
        self.assertEqual((seen['head'], set(seen['checks'])), ('aaa1111', set(release_gate.CHECKS)))
        asks = run.slot_rows(self.lead, 'ask', 'sim-open')
        self.assertEqual(len([a for a in asks if first in a['subject']]), 1)
        self.assertIn(f'release:{first}', agent.load(self.bot, 'card-agent', 'blockers'))

    def test_the_proof_check_reads_the_proof_the_ready_step_posted(self):
        first = self.ready()
        self.assertTrue(release_gate.load(self.bot, first)['evidence']['checks']['proof']['pass'])

    def test_an_unreadable_hand_over_between_the_deliver_and_the_ready_step_does_not_abort_the_tick(self):
        from unittest import mock
        real_deliver, real_handed, state = outward.deliver, outward.handed, {'after': False}

        def deliver(*a, **kw):
            state['after'] = False
            out = real_deliver(*a, **kw)
            state['after'] = True
            return out

        def handed(ws, item):
            if state['after']:
                raise outward.Unread(f'sessions/{item}/report.md is a link')
            return real_handed(ws, item)
        with mock.patch.object(outward, 'deliver', deliver), mock.patch.object(outward, 'handed', handed):
            first = self.ready()
        self.assertEqual(self.states()[first], 'ready for release')
        self.assertIn(f'release:{first}', agent.load(self.bot, 'card-agent', 'blockers'))


class ReadyStep2(ReadyStepWorld):
    def test_a_gate_that_cannot_read_its_own_record_leaves_a_note_and_a_blocker_and_the_tick_goes_on(self):
        first, second = self.items[:2]
        self.tick()
        self.hand(first, 'aaa1111')
        self.hand(second, 'bbb2222')
        self.tick()
        self.hand(first, 'aaa1111', proof=f'**{first}: the export works on staging, aaa1111**\n')
        record = release_gate.path(self.bot, first)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text('not json')
        notes = agent.tick(self.bot, 'card-agent')[1] + agent.tick(self.bot, 'card-agent')[1]
        self.assertEqual(self.states()[first], 'ready for release')
        self.assertTrue([n for n in notes if first in n and 'release gate' in n], notes)
        self.assertIn(f'release:{first}', agent.load(self.bot, 'card-agent', 'blockers'))
        self.assertEqual(self.states()[second], 'in progress')

    def test_the_gate_is_given_the_commit_the_deliver_checked(self):
        first = self.ready()
        self.assertEqual(release_gate.load(self.bot, first)['evidence']['head'], 'aaa1111')

    def test_a_later_tick_asks_nothing_more(self):
        self.ready()
        before = len(run.slot_rows(self.lead, 'ask', 'sim-open'))
        self.tick()
        self.assertEqual(len(run.slot_rows(self.lead, 'ask', 'sim-open')), before)


RELEASE_WEEK = 'timezone: UTC\nrelease_days:\n  days: mon-thu\n  start: 08:00\n  end: 17:00\n'


def at(y, m, d, h):
    from datetime import datetime, timezone
    return datetime(y, m, d, h, tzinfo=timezone.utc).timestamp()


TUESDAY_NOON, FRIDAY_NOON, SATURDAY_NOON, SUNDAY_NOON = at(2026, 12, 15, 12), at(2026, 12, 18, 12), at(2026, 12, 19, 12), at(2026, 12, 20, 12)


class ReleaseDays(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.ws = mocked(testenv.workspace(top / 'ws', extra=RELEASE_WEEK), top / 'world')
        self.repo = code_repo(top)
        self.head = git(self.repo, 'rev-parse', 'HEAD')
        draft = top / 'd.md'
        draft.write_text('title: One\n\nbody\n')
        self.item = run.slot_rows(self.ws, 'tracker', 'create', str(draft))[0]['id']
        (self.ws / 'agents').mkdir()
        (self.ws / 'agents' / 'card-agent.yaml').write_text('kind: card\nassignee: Tin Agent\ncap: 1\ninterval: 15\nlaunch: agents/l.sh\n')
        colours.write(self.ws, self.item, 'out', 'amber', 'person', 'r1')

    def tearDown(self):
        self.tmp.cleanup()

    def sign(self, now):
        return release_gate.sign(self.ws, self.item, self.repo, self.head, 'main', 'person', now)

    def verdict(self, **kw):
        return release_gate.decide(self.ws, self.item, self.head, self.repo, **kw)

    def test_a_signature_inside_release_days_warns_of_nothing(self):
        self.assertEqual(self.sign(TUESDAY_NOON), [])
        v = self.verdict()
        self.assertEqual((v['release'], v['warnings']), (True, []))

    def test_a_signature_outside_release_days_warns_and_blocks(self):
        warned = self.sign(SATURDAY_NOON)
        self.assertEqual(len(warned), 1)
        v = self.verdict()
        self.assertEqual((v['release'], len(v['warnings'])), (False, 1))
        self.assertIn('release days', v['warnings'][0])
        self.assertIn('it was signed outside release days (', v['waits'][-1])
        self.assertTrue(v['waits'][-1].endswith('): a person signs it again inside them.'), v['waits'])

    def test_the_hours_of_a_release_day_count_too(self):
        self.sign(at(2026, 12, 15, 18))
        self.assertEqual(len(self.verdict()['warnings']), 1)

    def test_the_warning_is_on_the_item_and_in_the_notice(self):
        self.sign(SUNDAY_NOON)
        comments = run.slot_rows(self.ws, 'tracker', 'read', self.item)[0]['comments']
        self.assertTrue([c for c in comments if 'release days' in c['text']], comments)
        self.assertTrue([n for n in run.slot_rows(self.ws, 'ask', 'sim-notes') if 'release days' in n['text']])

    def plant(self, target):
        state = self.ws / '.trampo' / 'state'
        state.parent.mkdir(parents=True, exist_ok=True)
        return state

    def test_a_note_path_that_is_a_link_is_refused_and_the_file_it_points_at_is_left_alone(self):
        victim = Path(self.tmp.name) / 'victim.txt'
        victim.write_text('precious\n')
        state = self.plant(victim)
        state.mkdir()
        os.symlink(victim, state / 'release-note.txt')
        with self.assertRaises(release_gate.Refused):
            self.sign(FRIDAY_NOON)
        self.assertEqual(victim.read_text(), 'precious\n')
        self.assertIsNone(release_gate.load(self.ws, self.item)['signature'])

    def test_a_note_folder_that_is_a_link_is_refused_and_nothing_is_written_through_it(self):
        outside = Path(self.tmp.name) / 'outside'
        outside.mkdir()
        state = self.plant(outside)
        os.symlink(outside, state)
        with self.assertRaises(release_gate.Refused):
            self.sign(FRIDAY_NOON)
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_signature_inside_posts_no_warning_anywhere(self):
        self.sign(TUESDAY_NOON)
        self.assertEqual(run.slot_rows(self.ws, 'tracker', 'read', self.item)[0]['comments'], [])
        self.assertEqual(run.slot_rows(self.ws, 'ask', 'sim-notes'), [])

    def test_a_release_signed_outside_release_days_waits_and_a_signature_inside_them_releases(self):
        self.sign(FRIDAY_NOON)
        v = self.verdict()
        self.assertFalse(v['release'])
        self.assertTrue([w for w in v['waits'] if 'release days' in w], v)
        self.sign(TUESDAY_NOON)
        self.assertTrue(self.verdict()['release'])

    def test_with_no_release_days_every_hour_is_a_release_hour(self):
        (self.ws / 'workspace.yaml').write_text('storage: git\ncore_version: %s\napprovers:\n  - Robin Vale\n' % testenv.VERSION)
        self.sign(SUNDAY_NOON)
        v = self.verdict()
        self.assertEqual((v['release'], v['warnings']), (True, []))

    def test_the_hours_are_read_in_the_teams_zone(self):
        (self.ws / 'workspace.yaml').write_text(
            'storage: git\ncore_version: %s\napprovers:\n  - Robin Vale\ntimezone: Asia/Tokyo\n'
            'release_days:\n  days: mon-thu\n  start: 08:00\n  end: 17:00\n' % testenv.VERSION)
        self.sign(at(2026, 12, 15, 12))
        self.assertEqual(len(self.verdict()['warnings']), 1)


class Settings(unittest.TestCase):
    def test_release_days_are_unlimited_by_default(self):
        import hours
        self.assertEqual(hours.DEFAULTS['release_days'], 'always')
        self.assertTrue(hours.is_open({'timezone': 'UTC'}, 'release_days', SUNDAY_NOON))

    def test_the_seed_documents_release_days_with_the_default_filled_in(self):
        import hours
        text = (HERE.parent / 'seeds' / 'workspace.yaml').read_text()
        self.assertIn('release_days: always', text)
        self.assertEqual(common.parse_yaml(text)['release_days'], 'always')
        self.assertIsNone(hours.problem(common.parse_yaml(text), 'release_days'))

    def test_the_health_check_flags_a_release_days_block_that_is_not_a_window(self):
        import doctor
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        ws = testenv.workspace(Path(self.tmp.name) / 'ws', extra='release_days:\n  days: someday\n')
        self.assertTrue([f for f in doctor.check(ws)[0] if 'release_days' in f])


class WorkerTree(test_agent.World):
    # a worker writes the config, hooks and refs of its checkout

    def setUp(self):
        super().setUp()
        top = Path(self.tmp.name)
        self.repo = code_repo(top)
        self.signed = git(self.repo, 'rev-parse', 'HEAD')
        release_gate.sign(self.bot, 'W-1', self.repo, self.signed, 'main', 'person')
        self.tree = top / 'worker'
        git(top, 'clone', '-q', str(top / 'origin.git'), 'worker')
        git(self.tree, 'checkout', '-q', 'feature')
        self.marker = top / 'ran-in-worker-tree'
        hook = self.tree / '.git' / 'hooks' / 'reference-transaction'
        hook.write_text(f'#!/bin/sh\ntouch {self.marker}\n')
        hook.chmod(0o755)
        monitor = top / 'fsmonitor.sh'
        monitor.write_text(f'#!/bin/sh\ntouch {self.marker}\n')
        monitor.chmod(0o755)
        git(self.tree, 'config', 'core.fsmonitor', str(monitor))
        bound = common.config_dir() / 'bound'
        bound.mkdir(parents=True, exist_ok=True)
        self.binding = bound / 't112-worker-tree'
        self.binding.write_text(json.dumps({'worktree': str(self.tree), 'workspace': str(self.bot), 'item': 'W-1'}))
        self.addCleanup(self.binding.unlink, missing_ok=True)
        base_moves(self.repo)

    def gate(self, head):
        return release_gate.ready(self.bot, 'card-agent', 'W-1', head, 'R1', 1797000000)

    def waits(self):
        return agent.load(self.bot, 'card-agent', 'blockers').get('release:W-1', {}).get('missing', '')

    def test_the_gate_runs_nothing_from_a_workers_checkout(self):
        self.gate(self.signed)
        self.assertFalse(self.marker.exists())

    def test_no_git_call_of_the_gate_is_made_in_a_workers_checkout(self):
        import subprocess
        seen = []
        real = subprocess.run

        def spy(argv, *args, **kw):
            seen.append([str(a) for a in argv])
            return real(argv, *args, **kw)
        from unittest import mock
        later = commit(self.repo, 'later.txt', 'a later change\n')
        with mock.patch.object(release_gate.subprocess, 'run', spy):
            self.gate(later)
        self.assertFalse([a for a in seen if str(self.tree) in a], seen)

    def test_a_change_that_exists_only_in_the_workers_checkout_does_not_carry_the_signature(self):
        top = Path(self.tmp.name)
        git(top, 'clone', '-q', '--bare', str(top / 'origin.git'), 'forged.git')
        forged = top / 'forged'
        git(top, 'clone', '-q', str(top / 'forged.git'), 'forged')
        git(forged, 'config', 'user.name', 'Robin Vale')
        git(forged, 'config', 'user.email', 'test@example.invalid')
        commit(forged, 'own2.txt', 'unsigned work\n', 'a look-alike on the forged base', push=False)
        git(forged, 'push', '-q', 'origin', 'main')
        git(self.tree, 'config', 'user.name', 'Robin Vale')
        git(self.tree, 'config', 'user.email', 'test@example.invalid')
        commit(self.tree, 'own2.txt', 'unsigned work\n', 'the unsigned change', push=False)
        git(self.tree, 'remote', 'set-url', 'origin', str(top / 'forged.git'))
        git(self.tree, 'fetch', '-q', 'origin')
        git(self.tree, 'merge', '-q', '--no-edit', 'origin/main')
        head = git(self.tree, 'rev-parse', 'HEAD')
        self.gate(head)
        self.assertIn('signed', self.waits())


for _name in dir(test_outward.Card):
    if _name.startswith('test_') and _name not in ReadyStepWorld.__dict__:
        setattr(ReadyStepWorld, _name, None)


if __name__ == '__main__':
    unittest.main()
