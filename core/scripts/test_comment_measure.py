#!/usr/bin/env python3
import json
import sys
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common  # noqa: E402
import event  # noqa: E402
import review_agent  # noqa: E402
from test_agent import ReviewAgentWorld  # noqa: E402

NEW = 'x = 1\n# one\n# two\n# three\nWAIT = 1  # took\n# takes 7 s\n'
ADDED = '--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,6 @@\n' + ''.join(f'+{l}\n' for l in NEW.splitlines())


class TickWorld(ReviewAgentWorld):
    def setUp(self):
        super().setUp()
        (self.tree / 'new.py').write_text(NEW)

    def std01(self, line, quote):
        return self.finding(line=line, path='new.py', category='std-01', title='A fact about the system', evidence_quote=quote)

    def measures(self):
        return [e for e in common.load_events(self.bot)[0] if e.get('ev') == 'comments']


class Tick(TickWorld):
    def test_a_flag_is_confirmed_when_a_posted_std01_finding_sits_on_its_lines(self):
        self.changed(ADDED)
        self.go()
        ref = self.changes[0]
        self.reviewed(ref, self.std01(3, '# two'))
        [m] = self.measures()
        self.assertEqual(m['usage'], {'added': 6, 'comments': 4, 'flags': 2, 'confirmed': 1, 'std01': 1})
        self.assertEqual((m['review'], m['kind']), (ref, 'review'))

    def test_the_tick_counts_from_the_code_hosts_diff_not_the_one_the_worker_hands_over(self):
        self.changed('--- a/app.py\n+++ b/app.py\n@@ -10,2 +10,3 @@\n context\n+added\n context\n', host=ADDED)
        self.go()
        self.reviewed(self.changes[0])
        self.assertEqual(self.measures()[0]['usage'], {'added': 6, 'comments': 4, 'flags': 2, 'confirmed': 0, 'std01': 0})

    def test_a_std01_finding_off_the_flagged_lines_confirms_no_flag(self):
        self.changed(ADDED)
        self.go()
        self.reviewed(self.changes[0], self.std01(1, 'x = 1'))
        self.assertEqual(self.measures()[0]['usage'], {'added': 6, 'comments': 4, 'flags': 2, 'confirmed': 0, 'std01': 1})

    def test_without_the_code_hosts_diff_nothing_is_measured(self):
        self.changed(ADDED)
        self.go()
        with mock.patch.object(review_agent, 'answered', return_value=(None, 'the code host gave no diff')):
            self.reviewed(self.changes[0])
        self.assertEqual(self.measures(), [])

    def test_a_change_past_the_read_budget_is_not_measured_and_still_reviewed(self):
        self.changed(ADDED)
        self.go()
        with mock.patch.object(review_agent, 'MEASURE_MAX', 10):
            self.reviewed(self.changes[0])
        self.assertEqual(self.measures(), [])
        self.assertIn('Posted 0 of 0 findings', self.comments(self.changes[0])[0]['text'])

    def test_nobody_writes_the_line_by_hand(self):
        self.assertIn('comments', event.OWN_WRITER)


class Held(TickWorld):
    reviews_before = 0

    def test_a_held_finding_is_not_a_confirmation(self):
        self.changed(ADDED)
        self.go()
        self.reviewed(self.changes[0], self.std01(3, '# two'))
        self.assertEqual([m['usage'].get('confirmed') for m in self.measures()], [0])


class Report(unittest.TestCase):
    def setUp(self):
        import tempfile
        import testenv
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, subject, ts, **usage):
        common.append(self.ws, f'review-{subject}', {'kind': 'review', 'ev': 'comments', 'subject': subject, 'review': subject,
                                                     'head': 'abcdef123', 'usage': usage}, ts=ts)

    def lines(self, since=None, until=None):
        out = event.report(self.ws, since, until)
        at = next((i for i, l in enumerate(out) if l.startswith('comments')), None)
        if at is None:
            return []
        return [out[at], *[l for l in out[at + 1:] if l.startswith('  ')][:21]]

    def test_the_total_and_each_change_newest_first_with_the_share_of_flags_confirmed(self):
        self.put('a', '2026-12-01T00:00:00Z', added=1000, comments=12, flags=4, confirmed=1, std01=2)
        self.put('b', '2026-12-02T00:00:00Z', added=500, comments=3, flags=0, confirmed=0, std01=0)
        self.assertEqual(self.lines(), [
            'comments in added Python lines: 10 per 1,000 (15 of 1,500), std-01 findings posted 2, flags confirmed 1 of 4 (25%), changes 2',
            '  b at abcdef1: 6 per 1,000 (3 of 500), std-01 0, flags confirmed 0 of 0',
            '  a at abcdef1: 12 per 1,000 (12 of 1,000), std-01 2, flags confirmed 1 of 4'])

    def test_a_change_reviewed_again_counts_at_its_last_head_only(self):
        self.put('a', '2026-12-01T00:00:00Z', added=100, comments=50, flags=2, confirmed=2, std01=2)
        self.put('a', '2026-12-03T00:00:00Z', added=100, comments=1, flags=0, confirmed=0, std01=0)
        self.assertEqual(self.lines()[0], 'comments in added Python lines: 10 per 1,000 (1 of 100), std-01 findings posted 0, '
                                          'flags confirmed 0 of 0, changes 1')

    def test_the_window_holds_the_changes_measured_in_it(self):
        self.put('a', '2026-11-01T00:00:00Z', added=100, comments=5, flags=0, confirmed=0, std01=0)
        self.put('b', '2026-12-02T00:00:00Z', added=100, comments=1, flags=0, confirmed=0, std01=0)
        self.assertIn('(1 of 100)', self.lines('2026-12-01', '2026-12-31')[0])

    def test_past_twenty_changes_the_rest_are_counted_not_listed(self):
        for n in range(23):
            self.put(f'c{n}', f'2026-12-01T00:00:{n:02d}Z', added=10, comments=0, flags=0, confirmed=0, std01=0)
        got = self.lines()
        self.assertEqual(len(got), 22)
        self.assertEqual(got[-1], '  and 3 more')
        self.assertTrue(got[1].startswith('  c22 at'))

    def test_no_added_python_line_says_so_and_no_measure_prints_nothing(self):
        self.assertEqual(self.lines(), [])
        self.put('a', '2026-12-01T00:00:00Z', added=0, comments=0, flags=0, confirmed=0, std01=1)
        self.assertTrue(self.lines()[0].startswith('comments in added Python lines: none added, std-01 findings posted 1'))

    def test_a_value_that_is_not_a_count_is_read_as_none(self):
        self.put('a', '2026-12-01T00:00:00Z', added='x', comments=-3, flags=None, confirmed=True, std01=2)
        self.assertTrue(self.lines()[0].startswith('comments in added Python lines: none added, std-01 findings posted 2, '
                                                   'flags confirmed 0 of 0'))


if __name__ == '__main__':
    unittest.main()
