#!/usr/bin/env python3
import json
import os
import random
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common  # noqa: E402
import event  # noqa: E402
import agent  # noqa: E402
import reader  # noqa: E402
import testenv  # noqa: E402
from test_agent import ReviewAgentWorld  # noqa: E402
from test_card_check import record  # noqa: E402


class Labels(ReviewAgentWorld):
    def setUp(self):
        super().setUp()
        cfg = self.bot / 'agents/review-agent.yaml'
        cfg.write_text(cfg.read_text().replace('cap: 1', 'cap: 2'))

    def outcomes(self):
        return [(e['verdict'], e.get('refs'), e.get('note')) for e in common.load_events(self.bot)[0]
                if e.get('ev') == 'finding' and e['verdict'] not in ('posted',)]

    def later_head(self, ref, edit=None):
        self.new_head(ref)
        self.go()
        if edit:
            (self.tree / 'app.py').write_text(''.join(f'{edit.get(n, f"line {n}")}\n' for n in range(1, 61)))
        self.go()

    def test_a_finding_whose_line_a_later_head_changed_is_fixed_and_one_whose_lines_did_not_change_keeps_its_label(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.finding(), self.finding(line=12, category='edge-case', title='The retry has no limit'))
        self.go()
        self.later_head(ref, {11: 'line eleven, rewritten'})
        found = self.outcomes()
        self.assertEqual([v for v, _, _ in found], ['fixed'])
        self.assertTrue(found[0][1][0].endswith(self.theirs(ref, 'doubled')))

    def test_a_finding_a_person_already_decided_is_not_relabelled_fixed(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.finding())
        self.say(self.lead, ref, f"reject {self.theirs(ref, 'doubled')}. never reached")
        self.go()
        self.later_head(ref, {11: 'line eleven, rewritten'})
        self.assertEqual([v for v, _, _ in self.outcomes()], ['rejected'])

    def test_an_accept_risk_reply_with_a_reason_is_accepted_risk_and_one_without_a_reason_is_not(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.finding(), self.finding(line=12, category='edge-case', title='The retry has no limit'))
        self.go()
        self.say(self.lead, ref, f"accept risk {self.theirs(ref, 'doubled')}: refunds are capped upstream")
        self.say(self.lead, ref, f"accept risk {self.theirs(ref, 'no limit')}")
        self.go()
        self.go()
        self.assertEqual([v for v, _, _ in self.outcomes()], ['accepted-risk'])

    def test_a_finding_first_posted_at_a_later_head_on_lines_unchanged_since_the_earlier_head_is_a_miss(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.finding(line=20, title='The date is read twice'))
        first = self.commits(ref)[1]
        self.go()
        self.later_head(ref)
        self.reviewed(ref, self.finding())
        self.go()
        self.assertEqual([(v, n) for v, _, n in self.outcomes()], [('missed', first)])

    def test_a_finding_on_lines_the_later_head_changed_is_not_a_miss(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.finding(line=20, title='The date is read twice'))
        self.go()
        self.later_head(ref, {11: 'line eleven, rewritten'})
        self.reviewed(ref, self.finding(evidence_quote='line eleven, rewritten'))
        self.go()
        self.assertEqual(self.outcomes(), [])

    def two_lines(self, second='line 12'):
        return self.finding(end_line=12, evidence_quote=f'line 11\n{second}')

    def test_a_two_line_finding_unchanged_at_a_later_head_stays_posted(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.two_lines())
        self.go()
        self.later_head(ref, {30: 'line thirty, rewritten'})
        self.assertEqual(self.outcomes(), [])

    def test_a_two_line_finding_with_one_line_edited_at_a_later_head_is_fixed(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.two_lines())
        self.go()
        self.later_head(ref, {12: 'line twelve, rewritten'})
        self.assertEqual([v for v, _, _ in self.outcomes()], ['fixed'])

    def test_a_two_line_finding_first_posted_at_a_later_head_on_unchanged_lines_is_a_miss(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.finding(line=20, title='The date is read twice'))
        first = self.commits(ref)[1]
        self.go()
        self.later_head(ref)
        self.reviewed(ref, self.two_lines())
        self.go()
        self.assertEqual([(v, n) for v, _, n in self.outcomes()], [('missed', first)])

    def test_a_two_line_finding_first_posted_at_a_later_head_on_changed_lines_is_not_a_miss(self):
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.finding(line=20, title='The date is read twice'))
        self.go()
        self.later_head(ref, {12: 'line twelve, rewritten'})
        self.reviewed(ref, self.two_lines('line twelve, rewritten'))
        self.go()
        self.assertEqual(self.outcomes(), [])

    def posted_on_an_item_with_card(self, card, category='correctness'):
        ref = self.changes[0]
        link = agent.kept(self.bot) / 'outward.json'
        link.parent.mkdir(parents=True, exist_ok=True)
        link.write_text(json.dumps({'alpha': {'commit': 'c' * 40, 'review': ref}}))
        (self.bot / 'sessions' / 'alpha').mkdir(parents=True, exist_ok=True)
        (self.bot / 'sessions' / 'alpha' / 'session.md').write_text(card)
        import card_check
        card_check.snapshot(self.bot, 'alpha')
        self.go()
        self.reviewed(ref, self.finding())
        return [e.get('gap') for e in common.load_events(self.bot)[0]
                if e.get('ev') == 'finding' and e['verdict'] == 'posted' and e.get('category') == category]

    def test_a_finding_posted_on_an_item_whose_card_check_passes_is_a_build_miss(self):
        self.assertEqual(self.posted_on_an_item_with_card(record()), ['build-miss'])

    def test_a_finding_posted_on_an_item_whose_card_check_has_gaps_is_a_criterion_gap(self):
        self.assertEqual(self.posted_on_an_item_with_card(record(tests=[])), ['criterion-gap'])

    def test_the_ticks_own_proof_gap_finding_carries_no_tag(self):
        self.assertEqual(self.posted_on_an_item_with_card(record(), event.TICK_CATEGORY), [None])

    def test_a_finding_on_a_change_no_item_names_carries_no_tag(self):
        self.go()
        self.reviewed(self.changes[0], self.finding())
        self.assertEqual([e.get('gap') for e in common.load_events(self.bot)[0] if e.get('ev') == 'finding'
                          and e.get('category') == 'correctness'], [None])


class Precision(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def day(self, day, **counts):
        for verdict, count in counts.items():
            for _ in range(count):
                self.n += 1
                common.append(self.ws, f's{self.n}', {'kind': 'review', 'ev': 'finding', 'verdict': verdict.replace('_', '-')},
                              ts=f'{day}T10:00:00Z')

    def line(self):
        return next(l for l in event.report(self.ws, '2026-12-15', '2026-12-22') if l.startswith('review findings:'))

    def test_the_line_gives_the_windows_precision_and_the_lowest_and_highest_of_the_four_windows_before_it(self):
        self.day('2026-12-16', fixed=10, accepted=5, accepted_risk=3, rejected=7, ignored=4, missed=2)
        self.day('2026-12-10', fixed=12, rejected=8)
        self.day('2026-12-03', fixed=18, rejected=2)
        self.day('2026-11-26', fixed=10, rejected=10)
        self.day('2026-11-19', fixed=2, rejected=3)
        line = self.line()
        self.assertIn('precision 72% (18 of 25,', line)
        self.assertIn('lowest 50% and highest 90%', line)
        self.assertIn('ignored 4', line)
        self.assertIn('missed 2', line)

    def test_a_window_with_fewer_than_20_findings_of_known_outcome_is_too_few_to_read(self):
        self.day('2026-12-16', fixed=10, rejected=9, ignored=30)
        self.assertIn('precision: too few to read (19)', self.line())

    def test_a_window_before_with_fewer_than_20_is_left_out_of_the_band(self):
        self.day('2026-12-16', fixed=15, rejected=5)
        self.day('2026-12-10', fixed=1, rejected=9)
        self.day('2026-12-03', fixed=16, rejected=4)
        self.assertIn('lowest 80% and highest 80%', self.line())

    def test_a_window_with_no_labelled_finding_says_so(self):
        self.assertEqual(event.ignored_text([], '2026-12-15', '2026-12-22'), 'ignored: none labelled')

    def test_a_window_of_ignored_findings_only_is_a_whole_share(self):
        self.day('2026-12-16', ignored=4)
        self.assertIn('ignored 100% (4 of 4 labelled)', self.line())

    def test_the_share_sits_beside_precision_and_counts_the_labelled_findings_of_the_same_window(self):
        self.day('2026-12-16', fixed=14, rejected=6, ignored=5, posted=7)
        self.day('2026-12-01', ignored=50)
        line = self.line()
        self.assertIn('ignored 20% (5 of 25 labelled)', line)
        self.assertRegex(line, r'precision 70% \(14 of 20, ignored left out\)[^;]*; ignored 20% \(5 of 25 labelled\)')


class Corrected(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def label(self, n, verdict='fixed', ts='2026-12-16T10:00:00Z', **more):
        common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'finding', 'verdict': verdict, 'subject': 'chg', 'refs': [f'chg:f{n}'],
                                       **more}, ts=ts)

    def precision(self):
        return event.precision(common.load_events(self.ws)[0], '2026-12-15', '2026-12-22')

    def test_a_later_label_of_the_same_finding_replaces_the_one_before_it(self):
        for n in range(20):
            self.label(n)
        self.assertEqual(self.precision(), (20, 20))
        self.label(3, 'rejected', ts='2026-12-30T10:00:00Z')
        self.assertEqual(self.precision(), (19, 20))
        self.assertIn('precision 95% (19 of 20', next(l for l in event.report(self.ws, '2026-12-15', '2026-12-22')
                                                    if l.startswith('review findings:')))

    def test_a_posted_or_missed_line_is_no_label_and_never_replaces_one(self):
        self.label(1)
        self.label(1, 'posted')
        self.label(1, 'missed')
        self.assertEqual(self.precision(), (1, 1))


class LabelCheck(unittest.TestCase):
    NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc).timestamp()

    def setUp(self):
        import learning
        self.learning = learning
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def cadence(self, word):
        f = self.ws / 'workspace.yaml'
        f.write_text(re.sub(r'(?m)^label_check:.*\n', '', f.read_text()) + f'label_check: {word}\n')

    def checked_days_ago(self, days):
        self.checked_seconds_ago(round(days * 86400))

    def checked_seconds_ago(self, seconds, outcome='done', origin=None):
        origin = self.NOW if origin is None else origin
        ts = datetime.fromtimestamp(origin - seconds, timezone.utc).strftime(common.TS)
        common.append(self.ws, 'check', {'kind': 'review', 'ev': 'start', 'subject': 'label-check'}, ts=ts)
        common.append(self.ws, 'check', {'kind': 'review', 'ev': 'labelcheck', 'subject': 'chg', 'refs': ['chg:old'], 'verdict': 'fixed',
                                         'outcome': 'matched'}, ts=ts)
        common.append(self.ws, 'check', {'kind': 'review', 'ev': 'end', 'outcome': outcome}, ts=ts)

    def label(self, n, verdict='fixed', day=10):
        common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'finding', 'verdict': verdict, 'subject': 'chg', 'refs': [f'chg:f{n}'],
                                       'rank': 'high', 'category': 'correctness', 'note': f'app.py:{n} The total is doubled'},
                      ts=f'2026-12-{day:02d}T10:00:00Z')

    def labels(self, n, **more):
        for i in range(n):
            self.label(i, **more)

    def run_check(self, answers, **kw):
        asked = []
        said = self.learning.run_check(self.ws, self.NOW, lambda text: asked.append(text) or next(answers, ''), **kw)
        return said, asked

    def answers_then_eof(self, answers):
        asked = []

        def ask(text):
            asked.append(text)
            try:
                return next(answers)
            except StopIteration:
                raise EOFError
        return ask

    def test_a_check_cut_short_by_the_end_of_input_does_not_restart_the_cadence(self):
        import time
        self.cadence('weekly')
        self.checked_seconds_ago(10 * 86400, origin=time.time())
        self.labels(3)
        self.learning.run_check(self.ws, self.NOW, self.answers_then_eof(iter(['fixed'])), since='2026-12-01')
        self.assertTrue(self.learning.due(self.ws, time.time()))

    def test_a_check_in_which_every_drawn_label_was_answered_restarts_the_cadence(self):
        import time
        self.cadence('weekly')
        self.checked_seconds_ago(10 * 86400, origin=time.time())
        self.labels(3)
        self.run_check(iter(['fixed'] * 3), since='2026-12-01')
        self.assertFalse(self.learning.due(self.ws, time.time()))

    def test_the_label_checks_own_ledger_is_not_counted_as_a_review_session(self):
        self.labels(3)
        before = [l for l in event.report(self.ws, '2026-12-01', None) if l.startswith('review: sessions')]
        self.run_check(iter(['fixed'] * 3), since='2026-12-01')
        report = event.report(self.ws, '2026-12-01', None)
        self.assertEqual([l for l in report if l.startswith('review: sessions')], before)
        self.assertIn('labels checked: 3', '\n'.join(report))

    def test_each_cadence_is_due_at_its_own_interval_and_never_before(self):
        for word, days, due in (('daily', 0.5, False), ('daily', 1, True), ('weekly', 6.9, False), ('weekly', 7, True),
                                ('monthly', 29, False), ('monthly', 30, True), ('ad hoc', 400, False)):
            with self.subTest(word=word, days=days):
                self.cadence(word)
                for f in (self.ws / 'telemetry' / 'events').glob('check.jsonl'):
                    f.unlink()
                self.checked_days_ago(days)
                self.assertIs(self.learning.due(self.ws, self.NOW), due)

    def test_a_check_one_second_short_of_its_interval_is_not_yet_due(self):
        self.cadence('weekly')
        self.checked_seconds_ago(7 * 86400 - 1)
        self.assertFalse(self.learning.due(self.ws, self.NOW))

    def test_a_team_that_never_checked_is_due_on_a_timed_cadence_and_not_on_ad_hoc(self):
        self.cadence('weekly')
        self.assertTrue(self.learning.due(self.ws, self.NOW))
        self.cadence('ad hoc')
        self.assertFalse(self.learning.due(self.ws, self.NOW))

    def test_the_notice_says_it_is_due_and_writes_nothing(self):
        self.cadence('weekly')
        self.labels(3)
        before = common.load_events(self.ws)[0]
        self.assertIn('label check is due', self.learning.due_notice(self.ws, self.NOW))
        self.assertEqual(common.load_events(self.ws)[0], before)
        self.checked_days_ago(1)
        self.assertIsNone(self.learning.due_notice(self.ws, self.NOW))

    def test_a_session_start_says_the_check_is_due_and_does_not_run_it(self):
        import contextlib
        import io
        for n in range(3):
            common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'finding', 'verdict': 'fixed', 'subject': 'chg', 'refs': [f'chg:{n}']})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'x', '--session', 's1'])
        self.assertIn('the label check is due', out.getvalue())
        self.assertEqual([e for e in common.load_events(self.ws)[0] if e.get('ev') == 'labelcheck'], [])

    def test_ten_labels_are_drawn_when_more_exist_and_fewer_when_fewer_do(self):
        self.labels(25)
        drawn = self.learning.draw(self.ws, '2026-12-01', None, random.Random(1))
        self.assertEqual(len(drawn), 10)
        self.assertEqual(len({tuple(e['refs']) for e in drawn}), 10)
        self.assertEqual(len(self.learning.draw(self.ws, '2026-12-01', None, random.Random(2))), 10)
        self.assertNotEqual({tuple(e['refs']) for e in drawn}, {tuple(e['refs']) for e in self.learning.draw(
            self.ws, '2026-12-01', None, random.Random(2))})

    def test_fewer_than_ten_labels_are_all_drawn(self):
        self.labels(4)
        self.assertEqual(len(self.learning.draw(self.ws, '2026-12-01', None, random.Random(1))), 4)

    def test_a_label_outside_the_window_or_already_checked_is_not_drawn(self):
        self.labels(3)
        self.label(9, day=2)
        self.assertEqual(len(self.learning.draw(self.ws, '2026-12-05', None, random.Random(1))), 3)
        self.run_check(iter([]), since='2026-12-05')
        self.assertEqual(self.learning.draw(self.ws, '2026-12-05', None, random.Random(1)), [])

    def test_each_label_is_shown_with_its_finding_its_cited_line_and_what_the_later_head_did(self):
        self.labels(1)
        _, asked = self.run_check(iter([]), since='2026-12-01')
        self.assertIn('app.py:0 The total is doubled', asked[0])
        self.assertIn('fixed', asked[0])
        self.assertIn('a later head changed the cited line', asked[0])

    def test_a_correction_is_written_as_the_new_outcome_changes_the_precision_and_the_report_counts_the_matches(self):
        self.labels(20)
        before = event.precision(common.load_events(self.ws)[0], '2026-12-01', None)
        said, _ = self.run_check(iter(['', 'rejected', '', '']), since='2026-12-01', rng=random.Random(5), count=4)
        events = common.load_events(self.ws)[0]
        corrected = [e for e in events if e.get('ev') == 'finding' and e.get('note') == self.learning.CORRECTED]
        self.assertEqual([e['verdict'] for e in corrected], ['rejected'])
        self.assertEqual(event.precision(events, '2026-12-01', None), (before[0] - 1, before[1]))
        report = event.report(self.ws, '2026-12-01', None)
        self.assertIn('labels checked: 4, matched 3', report)
        self.assertIn('matched 3', said)

    def test_a_confirmed_label_changes_nothing_but_the_check_record(self):
        self.labels(2)
        n = len(common.load_events(self.ws)[0])
        self.run_check(iter(['', '']), since='2026-12-01')
        events = common.load_events(self.ws)[0]
        self.assertEqual([e['ev'] for e in events[n:] if e['ev'] != 'start' and e['ev'] != 'end'], ['labelcheck', 'labelcheck'])

    def test_an_answer_that_is_no_outcome_is_asked_again(self):
        self.labels(1)
        _, asked = self.run_check(iter(['banana', 'rejected']), since='2026-12-01')
        self.assertEqual(len(asked), 2)
        self.assertIn('labels checked: 1, matched 0', event.report(self.ws, '2026-12-01', None))

    def test_labels_with_no_person_at_the_keyboard_exits_2_and_writes_nothing(self):
        import io
        self.labels(3)
        self.cadence('daily')
        out = io.StringIO()
        with mock.patch.object(sys, 'stdin', io.StringIO('fixed\n' * 3)), mock.patch('sys.stdout', out):
            code = self.learning.main([str(self.ws), 'labels', '--anyway'])
        self.assertEqual(code, 2)
        self.assertEqual([e for e in common.load_events(self.ws)[0] if e.get('ev') == 'labelcheck'], [])

    def test_a_check_is_refused_to_a_worker(self):
        import agent
        import run
        self.labels(1)
        for name in (reader.ENV, run.WORKER_ENV, agent.AGENT_ENV):
            with self.subTest(name), mock.patch.dict(os.environ, {name: 'x'}):
                with self.assertRaises(SystemExit):
                    self.run_check(iter([]), since='2026-12-01')
            self.assertEqual([e for e in common.load_events(self.ws)[0] if e.get('ev') in ('labelcheck', 'finding')
                              and e.get('verdict') != 'fixed'], [])
        self.assertEqual([e for e in common.load_events(self.ws)[0] if e.get('ev') == 'labelcheck'], [])


class Gaps(unittest.TestCase):
    def setUp(self):
        import learning
        self.learning = learning
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def card(self, name, text):
        f = self.ws / 'sessions' / name / 'session.md'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def snap(self, name):
        import card_check
        card_check.snapshot(self.ws, name)

    def test_a_card_whose_snapshot_passed_means_the_build_missed_what_the_criteria_covered(self):
        self.card('alpha', record())
        self.snap('alpha')
        self.assertEqual(self.learning.card_gap(self.ws, ['alpha']), 'build-miss')

    def test_a_card_whose_snapshot_has_gaps_means_the_criteria_did_not_cover_it(self):
        self.card('beta', record(tests=[]))
        self.snap('beta')
        self.assertEqual(self.learning.card_gap(self.ws, ['beta']), 'criterion-gap')

    def test_a_worker_filling_in_the_criteria_after_the_snapshot_does_not_change_the_tag(self):
        self.card('alpha', record(tests=[]))
        self.snap('alpha')
        self.card('alpha', record())
        self.assertEqual(self.learning.card_gap(self.ws, ['alpha']), 'criterion-gap')

    def test_an_item_with_no_snapshot_is_not_tagged_even_when_its_record_would_pass_now(self):
        self.card('alpha', record())
        self.assertIsNone(self.learning.card_gap(self.ws, ['alpha']))

    def test_no_item_tags_nothing(self):
        self.assertIsNone(self.learning.card_gap(self.ws, []))
        self.assertIsNone(self.learning.card_gap(self.ws, None))

    def test_a_snapshot_of_a_record_that_could_not_be_read_tags_nothing(self):
        self.snap('nowhere')
        self.assertIsNone(self.learning.card_gap(self.ws, ['nowhere']))

    def test_one_item_passing_and_one_with_no_snapshot_tags_nothing(self):
        self.card('alpha', record())
        self.snap('alpha')
        self.card('beta', record())
        self.assertIsNone(self.learning.card_gap(self.ws, ['alpha', 'beta']))

    def test_one_item_passing_and_one_with_gaps_is_a_criterion_gap(self):
        self.card('alpha', record())
        self.card('beta', record(tests=[]))
        self.snap('alpha')
        self.snap('beta')
        self.assertEqual(self.learning.card_gap(self.ws, ['alpha', 'beta']), 'criterion-gap')

    def test_the_report_prints_the_split_for_findings_that_were_real(self):
        for n, (verdict, gap) in enumerate((('fixed', 'criterion-gap'), ('accepted', 'criterion-gap'), ('fixed', 'build-miss'),
                                            ('rejected', 'build-miss'), ('fixed', None))):
            common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'finding', 'verdict': 'posted', 'subject': 'c', 'refs': [f'c:{n}'],
                                           'gap': gap}, ts='2026-12-16T09:00:00Z')
            common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'finding', 'verdict': verdict, 'subject': 'c', 'refs': [f'c:{n}']},
                          ts='2026-12-16T10:00:00Z')
        report = event.report(self.ws, '2026-12-15', '2026-12-22')
        self.assertIn('review findings missed by: criterion-gap 2, build-miss 1', report)



if __name__ == '__main__':
    unittest.main()
