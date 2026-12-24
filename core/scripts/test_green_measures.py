#!/usr/bin/env python3
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import colours  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import release_gate  # noqa: E402
import test_agent  # noqa: E402
import test_release_gate as trg  # noqa: E402

NOW = 1797000000
LEDGER = f'card-agent-{time.strftime("%Y%m%d", time.gmtime(NOW))}'


def steps(ws, item=None):
    return [{**e['usage'], 'item': e['refs'][0]} for e in common.load_events(ws)[0]
            if e.get('ev') == 'usage' and e.get('usage', {}).get('measure') == 'green' and (item is None or e['refs'] == [item])]


def pick(ws, step, item=None):
    return [s for s in steps(ws, item) if s['step'] == step]


class Steps(test_agent.World):
    def setUp(self):
        super().setUp()
        self.item = self.items[0]
        self.repo = trg.code_repo(Path(self.tmp.name))
        self.head = trg.git(self.repo, 'rev-parse', 'HEAD')

    def gate(self, checks, head=None):
        head = head or self.head
        colours.write(self.bot, self.item, 'out', 'green', 'person', 'r3')
        with mock.patch.object(release_gate, 'evidence', lambda ws, item, h, review, now=None: release_gate.record(ws, item, h, checks, now) or checks):
            return release_gate.ready(self.bot, 'card-agent', self.item, head, 'R1', NOW)

    def test_taking_an_item_writes_a_taken_event_naming_it(self):
        self.assertEqual(self.tick(NOW), 'launched')
        taken = pick(self.bot, 'taken')
        self.assertEqual(sorted(t['item'] for t in taken), sorted(self.items[:2]))
        self.assertTrue(any(e.get('sid') == LEDGER for e in common.load_events(self.bot)[0] if e.get('ev') == 'usage'))

    def test_a_held_handover_writes_a_held_event(self):
        colours.write(self.bot, self.item, 'in', 'amber', 'person', 'r2')
        pool, notes = {self.item: {}}, []
        agent.handed_over(self.bot, 'card-agent', agent.spec(self.bot, 'card-agent'), self.item, pool, {}, notes, NOW, [])
        held = pick(self.bot, 'held')
        self.assertEqual([(h['item'], h['colour']) for h in held], [(self.item, 'amber')])

    def test_ready_writes_the_three_check_results_at_the_head(self):
        self.gate(trg.failing('review'))
        ready = pick(self.bot, 'ready')
        self.assertEqual([(r['item'], r['head'], r['tests'], r['review'], r['proof']) for r in ready],
                         [(self.item, self.head, True, False, True)])

    def test_a_failed_check_writes_a_raised_event_naming_the_checks_that_failed(self):
        self.gate(trg.failing('tests', 'proof'))
        raised = pick(self.bot, 'raised')
        self.assertEqual([(r['item'], r['head'], r['failed']) for r in raised], [(self.item, self.head, 'tests,proof')])

    def test_three_passing_checks_write_no_raised_event(self):
        self.gate(trg.ALL_PASS)
        self.assertEqual(pick(self.bot, 'raised'), [])
        self.assertEqual(len(pick(self.bot, 'ready')), 1)


class Signed(test_agent.World):
    def setUp(self):
        super().setUp()
        self.item = self.items[0]
        self.repo = trg.code_repo(Path(self.tmp.name))
        self.head = trg.git(self.repo, 'rev-parse', 'HEAD')
        release_gate.record(self.bot, self.item, self.head, trg.ALL_PASS)

    def sign(self, commit):
        release_gate.sign(self.bot, self.item, self.repo, commit, 'main', 'person')
        return pick(self.bot, 'signed', self.item)

    def test_signing_the_head_the_agent_handed_over_writes_a_signed_event_saying_unchanged(self):
        signed = self.sign(self.head)
        self.assertEqual([(s['head'], s['unchanged']) for s in signed], [(self.head, True)])

    def test_signing_a_later_commit_says_it_changed(self):
        later = trg.commit(self.repo, 'later.txt', 'a later change\n')
        signed = self.sign(later)
        self.assertEqual([(s['head'], s['unchanged']) for s in signed], [(later, False)])

    def test_the_signature_event_goes_to_a_ledger_of_its_own_that_any_session_can_write(self):
        self.sign(self.head)
        sids = {e['sid'] for e in common.load_events(self.bot)[0] if e.get('usage', {}).get('step') == 'signed'}
        self.assertEqual(sids, {event.SIGNATURES})

    def test_an_item_that_is_not_green_writes_no_signed_event(self):
        colours.write(self.bot, self.item, 'in', 'amber', 'person', 'r2')
        self.assertEqual(self.sign(self.head), [])


class Line(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, step, item, at, **f):
        self.n += 1
        common.append(self.ws, 'card-agent-20261201', {'kind': 'card', 'ev': 'usage', 'refs': [item],
                      'usage': {'measure': 'green', 'step': step, **f}}, ts=f'2026-12-01T{at}Z')

    def cost(self, item, cost):
        common.append(self.ws, 'card-agent-20261201', {'kind': 'card', 'ev': 'usage', 'refs': [item],
                      'usage': {'session': 's', 'minutes': 3, 'cost': cost}}, ts='2026-12-01T01:00:00Z')

    def line(self):
        return next((l for l in event.report(self.ws) if l.startswith('green delivery')), None)

    def item(self, key, hours, unchanged=True, cost=None, checks=(True, True, True)):
        self.put('taken', key, '01:00:00')
        self.put('ready', key, '02:00:00', head='a' * 40, tests=checks[0], review=checks[1], proof=checks[2])
        if hours is not None:
            self.put('signed', key, f'{2 + hours:02d}:00:00', head='a' * 40, unchanged=unchanged)
        if cost is not None:
            self.cost(key, cost)

    def test_a_window_with_no_green_item_says_so(self):
        common.append(self.ws, 's1', {'kind': 'card', 'ev': 'start', 'subject': 'x'})
        self.assertEqual(self.line(), 'green delivery: none in this window')

    def test_the_line_counts_each_step_and_the_raised_checks_by_name(self):
        for n in range(4):
            self.item(f'G-{n}', 4 + n, unchanged=n != 3, cost=1.0 + n)
        self.item('G-4', None, checks=(False, True, True))
        self.put('raised', 'G-4', '03:00:00', head='a' * 40, failed='tests')
        self.item('G-5', None, checks=(True, False, True))
        self.put('raised', 'G-5', '03:00:00', head='a' * 40, failed='review,tests')
        self.put('held', 'G-6', '03:00:00', colour='amber')
        self.assertEqual(self.line(),
                         'green delivery: taken 6, ready with all checks passing 4, raised to Amber 2 (tests 2, review 1, proof 0), held 1, '
                         'signed 4 (unchanged 3), hours from ready to signature median 5.5, worker cost per item median $2.50, '
                         'bar: 4 of 20 signed so far, too early to judge')

    def test_a_step_whose_time_is_not_a_date_is_counted_and_left_out_of_the_hours(self):
        self.item('G-0', 5)
        self.item('G-1', 7)
        for f in (self.ws / 'telemetry/events').glob('*.jsonl'):
            f.write_text(f.read_text().replace('2026-12-01T09:00:00Z', 'soon'))
        self.assertIn('signed 2 (unchanged 2), hours from ready to signature median 5,', self.line())

    def test_with_no_prices_set_the_cost_part_says_so(self):
        self.item('G-0', 5)
        self.assertIn('hours from ready to signature median 5, worker cost: no prices set, bar:', self.line())

    def test_a_raised_item_is_not_counted_as_passing(self):
        self.item('G-0', None, checks=(True, True, False))
        self.assertIn('ready with all checks passing 0,', self.line())

    def test_a_signature_on_a_later_commit_is_not_counted_unchanged(self):
        self.item('G-0', 5, unchanged=False)
        self.assertIn('signed 1 (unchanged 0)', self.line())

    def signed(self, unchanged_of_first_20, extra=0):
        for n in range(20 + extra):
            self.item(f'G-{n}', 1, unchanged=n < unchanged_of_first_20)

    def test_twenty_signed_with_fourteen_unchanged_keeps_it(self):
        self.signed(14)
        self.assertTrue(self.line().endswith('bar: 14 of the first 20 signed unchanged; this window 14 of 20, kept'), self.line())

    def test_twenty_signed_with_thirteen_unchanged_does_not(self):
        self.signed(13)
        self.assertTrue(self.line().endswith('bar: 14 of the first 20 signed unchanged; this window 13 of 20, not kept'), self.line())

    def test_only_the_first_twenty_signed_are_judged(self):
        self.signed(14, extra=3)
        self.assertTrue(self.line().endswith('this window 14 of 20, kept'), self.line())

    def test_an_item_signed_twice_counts_once_and_unchanged_once(self):
        self.put('taken', 'G-0', '01:00:00')
        self.put('ready', 'G-0', '02:00:00', head='a' * 40, tests=True, review=True, proof=True)
        self.put('signed', 'G-0', '03:00:00', head='a' * 40, unchanged=True)
        self.put('signed', 'G-0', '07:00:00', head='a' * 40, unchanged=True)
        line = self.line()
        self.assertIn('signed 1 (unchanged 1), hours from ready to signature median 5,', line)

    def test_twenty_signatures_on_nineteen_items_leave_the_bar_short(self):
        for n in range(19):
            self.item(f'G-{n}', 1)
        self.put('signed', 'G-0', '09:00:00', head='a' * 40, unchanged=True)
        self.assertTrue(self.line().endswith('bar: 19 of 20 signed so far, too early to judge'), self.line())

    def test_an_item_readied_twice_counts_as_passing_once_and_raised_once(self):
        self.put('taken', 'G-0', '01:00:00')
        self.put('ready', 'G-0', '02:00:00', head='a' * 40, tests=False, review=True, proof=True)
        self.put('raised', 'G-0', '02:00:00', head='a' * 40, failed='tests')
        self.put('ready', 'G-0', '04:00:00', head='b' * 40, tests=True, review=True, proof=True)
        line = self.line()
        self.assertIn('ready with all checks passing 1, raised to Amber 1 (tests 1, review 0, proof 0)', line)

    def test_an_item_taken_twice_counts_once(self):
        self.put('taken', 'G-0', '01:00:00')
        self.put('taken', 'G-0', '05:00:00')
        self.assertIn('taken 1,', self.line())

    def test_the_window_bounds_the_line(self):
        self.item('G-0', 5)
        common.append(self.ws, 's1', {'kind': 'card', 'ev': 'start', 'subject': 'x'}, ts='2026-12-03T00:00:00Z')
        self.assertEqual(next(l for l in event.report(self.ws, since='2026-12-02T00:00:00Z') if l.startswith('green')),
                         'green delivery: none in this window')

    def test_the_bar_is_written_once_in_the_roadmap_and_the_line_reads_the_constant_it_names(self):
        text = (HERE.parent.parent / 'ROADMAP.md').read_text()
        self.assertEqual(event.GREEN_BAR, (14, 20))
        self.assertIn('`GREEN_BAR` in `core/scripts/event.py`', text)
        self.assertIn('14 of the first 20', text)

    def test_the_retro_skill_names_the_line_as_the_measure_for_unattended_green_delivery(self):
        text = (HERE.parent / 'skills' / 'retro' / 'SKILL.md').read_text()
        self.assertIn('green delivery:', text)


if __name__ == '__main__':
    unittest.main()
