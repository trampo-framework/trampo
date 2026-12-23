#!/usr/bin/env python3
"""The review measure: of the items that reached Ready for release in a window, the rounds after the first push, read
from the runs' phase logs, and the important findings that got past the self review, read from memory/review/findings.md."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import agent  # noqa: E402
import event  # noqa: E402
import run  # noqa: E402

SEED = HERE.parent / 'seeds' / 'memory' / 'review' / 'findings.md'
TO_RELEASE = ['Coding', 'Local checks', 'Review request', 'Waiting review', 'Ready', 'Owner review', 'Ready for release']


class Line(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        common.append(self.ws, 's1', {'kind': 'run', 'ev': 'start', 'subject': 'sprint'}, ts='2026-12-01T00:00:00Z')
        self.logs = {}

    def tearDown(self):
        self.tmp.cleanup()

    def moves(self, item, phases, day='2026-12-01', run='sprint', start=0):
        """One phase-log line per phase, a minute apart, in the shape run.py writes."""
        log = self.logs.setdefault(run, [])
        was = 'Open'
        for n, to in enumerate(phases):
            log.append((f'{day}T{(start + n) // 60:02d}:{(start + n) % 60:02d}Z', item, was, to))
            was = to
        folder = self.ws / 'sessions' / run
        folder.mkdir(parents=True, exist_ok=True)
        items = sorted({i for _, i, _, _ in log})
        (folder / 'run-ledger.md').write_text(f'# Run ledger: {run}\n\n| item | title | needs | worker | branch | review | next |\n'
                                              '| --- | --- | --- | --- | --- | --- | --- |\n'
                                              + ''.join(f'| {i} | t |  | w | b | r#1 | n |\n' for i in items))
        (folder / 'phase-log.md').write_text(f'# Phase log: {run}\n\n' + ''.join(
            f'{at} {i} {w} -> {t}  {"review: a finding" if t == "Coding" and w != "Open" else "on"}\n' for at, i, w, t in log))

    def findings(self, *rows):
        """Rows under the seed's own header, each a {column: value}."""
        text = SEED.read_text()
        header = next(l for l in text.splitlines() if l.startswith('| ') and 'Class' in l)
        columns = [c.strip() for c in header.strip().strip('|').split('|')]
        f = self.ws / 'memory' / 'review' / 'findings.md'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text + ''.join('| ' + ' | '.join(r.get(c, '') for c in columns) + ' |\n' for r in rows))

    def line(self, since=None, until=None):
        return next((l for l in event.report(self.ws, since, until) if l.startswith('review:')), None)

    def test_a_window_with_no_item_at_ready_for_release_says_so(self):
        self.moves('alpha', ['Coding', 'Review request', 'Waiting review'])
        self.assertEqual(self.line(), 'review: none in this window')

    def test_an_item_pushed_once_and_released_had_no_round_after_the_first_push(self):
        self.moves('alpha', TO_RELEASE)
        self.assertEqual(self.line(), 'review: items 1, rounds after the first push median 0, most 0, '
                                      'important findings past the self review 0')

    def test_each_return_to_coding_after_the_push_is_a_round_and_an_even_count_takes_the_middle_two(self):
        back = ['Coding', 'Review request', 'Waiting review', 'Triaging findings']
        self.moves('alpha', TO_RELEASE)
        self.moves('beta', back + TO_RELEASE, start=100)
        self.moves('gamma', back * 2 + TO_RELEASE, start=200)
        self.moves('delta', back * 3 + TO_RELEASE, start=300)
        self.assertEqual(self.line(), 'review: items 4, rounds after the first push median 1.5, most 3, '
                                      'important findings past the self review 0')

    def test_an_item_sent_back_after_ready_for_release_counts_its_rounds_up_to_its_last_arrival_there(self):
        self.moves('alpha', TO_RELEASE + ['Open'] + TO_RELEASE)
        self.assertIn('items 1, rounds after the first push median 1, most 1,', self.line())

    def test_an_item_sent_back_to_open_and_pushed_again_had_a_round_and_a_parked_one_did_not(self):
        self.moves('alpha', ['Coding', 'Review request', 'Waiting review', 'Open'] + TO_RELEASE)
        self.moves('beta', ['Coding', 'Review request', 'Waiting review', 'parked', 'Waiting review', 'Ready', 'Owner review',
                            'Ready for release'], start=100)
        self.assertIn('rounds after the first push median 0.5, most 1,', self.line())

    def test_an_abandoned_item_is_not_counted(self):
        self.moves('alpha', TO_RELEASE)
        self.moves('beta', ['Coding', 'Review request', 'Waiting review', 'Abandoned'], start=100)
        self.assertIn('review: items 1,', self.line())

    def test_the_same_item_in_two_runs_counts_once_with_the_rounds_of_both(self):
        self.moves('alpha', ['Coding', 'Review request', 'Waiting review', 'Abandoned'], run='first')
        self.moves('alpha', TO_RELEASE, run='second', start=100)
        self.assertIn('review: items 1, rounds after the first push median 1, most 1,', self.line())

    def test_an_item_counts_in_the_window_where_it_reached_ready_for_release_with_its_rounds_before_the_window(self):
        self.moves('alpha', ['Coding', 'Review request', 'Waiting review', 'Coding'], day='2026-11-30')
        self.moves('alpha', ['Review request'] + TO_RELEASE[3:], day='2026-12-02')
        self.moves('beta', TO_RELEASE, day='2026-11-30', start=100)
        self.moves('gamma', TO_RELEASE, day='2026-12-04', start=200)
        self.assertEqual(self.line(since='2026-12-01', until='2026-12-03'),
                         'review: items 1, rounds after the first push median 1, most 1, important findings past the self review 0')

    def test_a_round_after_ready_for_release_in_the_window_is_not_counted_against_it(self):
        self.moves('alpha', TO_RELEASE + ['Coding', 'Review request'], day='2026-12-02')
        self.assertIn('median 0, most 0,', self.line(since='2026-12-02'))

    def test_escapes_are_the_important_findings_the_self_review_missed_on_the_windows_items_by_class(self):
        self.moves('alpha', TO_RELEASE)
        self.moves('beta', TO_RELEASE, start=100)
        self.findings(
            {'Item': 'alpha', 'Class': 'error-handling', 'Severity': 'MAJOR', 'Caught by the self review': 'no', 'Source': 'reviewer'},
            {'Item': 'beta', 'Class': 'error-handling', 'Severity': 'BLOCKER', 'Caught by the self review': 'No', 'Source': 'owner'},
            {'Item': 'beta', 'Class': 'std-02', 'Severity': 'BLOCKER', 'Caught by the self review': 'no', 'Source': 'reviewer'},
            {'Item': 'alpha', 'Class': 'std-03', 'Severity': 'BLOCKER', 'Caught by the self review': 'yes', 'Source': 'self review'},
            {'Item': 'alpha', 'Class': 'naming', 'Severity': 'MINOR', 'Caught by the self review': 'no', 'Source': 'reviewer'},
            {'Item': 'outside', 'Class': 'std-02', 'Severity': 'BLOCKER', 'Caught by the self review': 'no', 'Source': 'reviewer'})
        self.assertTrue(self.line().endswith('important findings past the self review 3 (error-handling 2, std-02 1)'), self.line())

    def test_a_log_with_the_family_column_without_it_or_mixed_counts_the_same_classes(self):
        self.moves('alpha', TO_RELEASE)
        self.findings()
        log = self.ws / 'memory' / 'review' / 'findings.md'
        seed, header = log.read_text(), '| Source | Family |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n'
        self.assertTrue(seed.endswith(header))
        old = seed.replace(header, '| Source |\n| --- | --- | --- | --- | --- | --- | --- |\n')
        row = '| 2026-12-01 | alpha | f | std-02 | MAJOR | no | reviewer |'
        for text in (old + f'{row}\n{row}\n', seed + f'{row} bound |\n{row}\n', seed + f'{row} banana |\n{row} other |\n',
                     old + f'{row} bound |\n{row}\n'):
            log.write_text(text)
            self.assertTrue(self.line().endswith('important findings past the self review 2 (std-02 2)'), self.line())

    def missed(self, *rows):
        """Important findings the self review missed, each (item, label, family), on alpha and beta, both released."""
        self.moves('alpha', TO_RELEASE)
        self.moves('beta', TO_RELEASE, start=100)
        self.findings(*({'Item': i, 'Class': c, 'Severity': 'MAJOR', 'Caught by the self review': 'no', 'Family': f}
                        for i, c, f in rows))
        return self.line().partition('past the self review ')[2]

    def test_a_family_that_comes_back_on_two_items_is_shown_with_its_labels_and_each_finding_counts_once(self):
        self.assertEqual(self.missed(('alpha', 'retry-cap', 'bound'), ('beta', 'page-size', ' Bound '), ('beta', 'page-size', 'bound'),
                                     ('alpha', 'std-02', 'absence'), ('beta', 'naming', '')),
                         '5 (bound 3 on 2 items [page-size 2, retry-cap 1], naming 1, std-02 1)')

    def test_the_family_with_the_most_findings_comes_first(self):
        self.assertEqual(self.missed(('alpha', 'a', 'absence'), ('beta', 'b', 'absence'), ('alpha', 'c', 'bound'), ('beta', 'd', 'bound'),
                                     ('beta', 'e', 'bound')),
                         '5 (bound 3 on 2 items [c 1, d 1, e 1], absence 2 on 2 items [a 1, b 1])')

    def test_a_family_on_one_item_other_an_unknown_word_and_no_family_are_no_repeat(self):
        for family in ('other', 'banana', '', '-', '\x1b[31m'):
            self.assertEqual(self.missed(('alpha', 'x', family), ('beta', 'y', family)), '2 (x 1, y 1)', family)
        self.assertEqual(self.missed(('alpha', 'x', 'bound'), ('alpha', 'y', 'bound')), '2 (x 1, y 1)')

    def test_a_family_names_twelve_labels_at_most_and_says_how_many_more(self):
        said = self.missed(*((('alpha', 'beta')[n % 2], f'label-{n:02d}', 'bound') for n in range(15)))
        self.assertTrue(said.startswith('15 (bound 15 on 2 items [label-00 1, '), said)
        self.assertTrue(said.endswith('label-11 1 and 3 more])'), said)

    def test_a_hostile_or_very_long_label_is_cleaned_with_and_without_a_family(self):
        for family in ('bound', ''):
            said = self.missed(('alpha', 'red\x1b[31m\u202etext', family), ('beta', 'word ' * 2000, family))
            self.assertTrue(said.isprintable(), said)
            self.assertIn('red [31m text 1', said)
            self.assertIn('[cut] 1', said)
            self.assertLess(len(said), 200)

    def test_an_odd_log_never_stops_the_report(self):
        self.missed()
        log = self.ws / 'memory' / 'review' / 'findings.md'
        columns = ['Item', 'Class', 'Severity', 'Caught by the self review', 'Family']
        cells = ['alpha', 'x', 'MAJOR', 'no', 'bound']
        for gone in range(len(columns)):
            head, row = ('| ' + ' | '.join(c[:gone] + c[gone + 1:]) + ' |\n' for c in (columns, cells))
            log.write_text(head + row)
            said = '1 (x 1)' if columns[gone] == 'Family' else f'not counted: the table in memory/review/findings.md has no column {columns[gone]}'
            self.assertTrue(self.line().endswith(f'important findings past the self review {said}'), self.line())
        log.write_bytes(('| ' + ' | '.join(columns) + ' |\n').encode() + b'| alpha | caf\xe9 | MAJOR | no | bound |\n| alpha |\n')
        self.assertTrue(self.line().endswith('past the self review 1 (caf\ufffd 1)'), self.line())

    def logged(self, header, *rows):
        """The end of the line for alpha and beta, both released, with a log of these lines alone."""
        self.missed()
        log = self.ws / 'memory' / 'review' / 'findings.md'
        log.write_text('\n'.join(['# Review findings', '', header, '| --- ' * header.count(' | ') + '| --- |', *rows, '']))
        return self.line().partition('past the self review ')[2]

    def test_the_columns_are_found_in_any_letter_case(self):
        row = '| alpha | page-size | MAJOR | no | bound |'
        for header in ('| item | class | severity | caught by the self review | family |',
                       '| ITEM | Class | SEVERITY | Caught By The Self Review | FAMILY |'):
            self.assertEqual(self.logged(header, row, row.replace('alpha', 'beta')), '2 (bound 2 on 2 items [page-size 2])', header)

    def test_a_table_without_a_column_the_count_needs_gives_the_missing_names_and_no_count(self):
        no_count = 'not counted: the table in memory/review/findings.md has no column '
        for header, missing in (('| Item | class | Severity | caught |', 'Caught by the self review'),
                                ('| item | kind | sev | caught |', 'Class, Severity, Caught by the self review'),
                                ('| what | kind | sev | caught |', 'Item, Class, Severity, Caught by the self review')):
            for rows in ((), ('| alpha | page-size | MAJOR | no |', '| beta | class | MAJOR | no |')):
                self.assertEqual(self.logged(header, *rows), no_count + missing, header)

    def test_another_table_above_the_log_is_not_taken_for_it(self):
        legend = ('| Class | Means |', '| --- | --- |', '| tests | a test is missing |', '')
        self.assertEqual(self.logged('| Word | Means |', *legend, '| Item | Class | Severity | Caught by the self review |',
                                     '| --- | --- | --- | --- |', '| alpha | tests | MAJOR | no |'), '1 (tests 1)')

    def test_of_a_column_named_twice_the_exact_name_is_read_wherever_it_stands(self):
        for header, row in (('| Item | Class | Severity | Caught by the self review | item |', '| alpha | x | MAJOR | no | 4 |'),
                            ('| item | Item | Class | Severity | Caught by the self review |', '| 4 | alpha | x | MAJOR | no |'),
                            ('| Item | Class | Severity | Caught by the self review | severity |', '| alpha | x | MAJOR | no | MINOR |'),
                            ('| class | Item | Class | Severity | Caught by the self review |', '| k | alpha | x | MAJOR | no |'),
                            ('| item | class | severity | caught by the self review | ITEM |', '| alpha | x | MAJOR | no | 4 |')):
            self.assertEqual(self.logged(header, row), '1 (x 1)', header)

    def test_the_rows_of_a_first_table_with_no_rule_under_its_header_count_too(self):
        header, row = '| Item | Class | Severity | Caught by the self review |', '| alpha | x | MAJOR | no |'
        log = self.ws / 'memory' / 'review' / 'findings.md'
        for first in (header, header.casefold()):
            self.missed()
            log.write_text('\n'.join([first, row, row, '', first, '| --- | --- | --- | --- |', row, '']))
            self.assertTrue(self.line().endswith('past the self review 3 (x 3)'), self.line())

    def test_no_log_a_log_with_no_table_and_the_seeds_empty_table_count_none(self):
        self.missed()
        log = self.ws / 'memory' / 'review' / 'findings.md'
        self.assertTrue(self.line().endswith('past the self review 0'), self.line())
        log.write_text('# Review findings\n\nNothing yet.\n')
        self.assertTrue(self.line().endswith('past the self review 0'), self.line())
        log.unlink()
        self.assertTrue(self.line().endswith('past the self review 0'), self.line())

    def test_an_escape_with_no_known_severity_counts_as_important_and_is_said(self):
        self.moves('alpha', TO_RELEASE)
        self.findings({'Item': 'alpha', 'Class': 'tests', 'Caught by the self review': 'no', 'Source': 'reviewer'})
        self.assertTrue(self.line().endswith(
            'important findings past the self review 1 (tests 1; 1 with no known severity, counted as important)'), self.line())

    def test_a_phase_log_a_worker_could_write_in_its_items_folder_is_not_read(self):
        self.moves('alpha', TO_RELEASE)
        self.moves('ghost', TO_RELEASE, run='alpha', start=100)
        self.assertIn('review: items 1,', self.line())

    def test_a_folder_that_holds_a_ledger_and_is_named_as_an_item_is_left_out_and_said(self):
        self.moves('alpha', TO_RELEASE)
        self.moves('sprint', TO_RELEASE, run='alpha', start=100)
        line = self.line()
        self.assertEqual(line.split(';')[0], 'review: none in this window')
        self.assertIn('2 phase logs left out', line)

    def test_a_ledger_planted_in_an_item_folder_is_one_folder_left_out_and_the_run_is_counted(self):
        self.moves('alpha', TO_RELEASE)
        self.moves('ghost', TO_RELEASE, run='alpha', start=100)
        self.assertIn('review: items 1,', self.line())
        self.assertIn('1 phase logs left out', self.line())

    def test_an_unreadable_hand_over_record_is_said(self):
        self.moves('alpha', TO_RELEASE)
        record = agent.kept(self.ws) / 'outward.json'
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text('{not json')
        self.assertIn('; the hand-over record could not be read, so a folder they name as an item may be counted as a run',
                      self.line())

    def test_an_agent_whose_state_cannot_be_read_is_said(self):
        self.moves('alpha', TO_RELEASE)
        (self.ws / 'agents').mkdir(exist_ok=True)
        (self.ws / 'agents' / 'bot.yaml').write_text('name: bot\n')
        with mock.patch.object(agent, 'holds', side_effect=agent.Damaged('bad')):
            self.assertIn('; the state of bot could not be read', self.line())

    def test_a_ledger_a_worker_writes_cannot_take_a_recorded_run_out_of_the_measure(self):
        self.moves('alpha', TO_RELEASE)
        run.record_run(self.ws, 'sprint')
        self.moves('sprint', ['Coding'], run='W-9', start=100)
        line = self.line()
        self.assertIn('review: items 1,', line)

    def test_an_unrecorded_folder_keeps_the_rule_that_a_ledger_naming_it_leaves_it_out(self):
        self.moves('alpha', TO_RELEASE)
        self.moves('sprint', ['Coding'], run='W-9', start=100)
        self.assertEqual(self.line().split(';')[0], 'review: none in this window')

    def test_planning_a_run_records_its_name_where_a_worker_cannot_write(self):
        self.assertEqual(run.recorded_runs(self.ws), set())
        run.record_run(self.ws, 'Sprint')
        self.assertEqual(run.recorded_runs(self.ws), {'sprint'})
        self.assertTrue((common.proof_dir(self.ws) / 'runs' / 'Sprint').is_file())

    def test_a_plan_that_is_refused_records_nothing(self):
        with self.assertRaises(run.Refused):
            run.plan(run.Run(self.ws, 'W-9'), ['W-9'])
        self.assertEqual(run.recorded_runs(self.ws), set())

    def test_an_item_named_like_a_recorded_run_gets_no_worker(self):
        run.record_run(self.ws, 'W-7')
        self.assertIn('run', run.collides(self.ws, 'w-7'))
        self.assertIsNone(run.collides(self.ws, 'W-7', run='W-7'))

    def test_the_refusal_names_the_record_a_person_may_remove_and_removes_nothing(self):
        run.record_run(self.ws, 'W-7')
        self.assertIn("'.trampo/state/proof/runs/W-7'", run.collides(self.ws, 'w-7'))
        self.assertEqual(run.recorded_runs(self.ws), {'w-7'})

    def test_a_ledger_built_from_item_records_records_its_run(self):
        run.apply(run.Run(self.ws, 'sprint'), {'message': 'm', 'records': [{'op': 'item', 'item': 'W-1', 'set': {'next': 'start'}}]})
        self.assertEqual(run.recorded_runs(self.ws), {'sprint'})

    def test_a_batch_that_is_refused_records_nothing(self):
        with self.assertRaises(run.Refused):
            run.apply(run.Run(self.ws, 'sprint'), {'message': 'm', 'records': [
                {'op': 'item', 'item': 'W-1', 'set': {'next': 'start'}}, {'op': 'nonsense'}]})
        self.assertEqual(run.recorded_runs(self.ws), set())

    def test_a_run_named_like_a_live_item_in_another_case_is_refused_before_it_is_recorded(self):
        self.moves('sprint', ['Coding'], run='alpha')
        with self.assertRaises(run.Refused) as said:
            run.plan(run.Run(self.ws, 'Sprint'), ['W-1'])
        self.assertIn('belongs to the run alpha', str(said.exception))
        self.assertEqual(run.recorded_runs(self.ws), set())

    def test_a_link_in_the_run_records_is_no_record(self):
        folder = common.proof_dir(self.ws) / 'runs'
        folder.mkdir(parents=True)
        (folder / 'sprint').symlink_to(Path(self.tmp.name))
        self.assertEqual(run.recorded_runs(self.ws), set())

    def test_a_phase_log_or_ledger_that_is_a_link_is_not_read(self):
        self.moves('alpha', TO_RELEASE, run='sprint')
        for name in ('phase-log.md', 'run-ledger.md'):
            outside = Path(self.tmp.name) / f'outside-{name}'
            real = self.ws / 'sessions' / 'sprint' / name
            outside.write_text(real.read_text())
            real.unlink()
            real.symlink_to(outside)
        self.assertEqual(self.line(), 'review: none in this window')

    def test_a_ledger_that_is_a_link_names_nothing_so_it_makes_no_conflict(self):
        self.moves('alpha', TO_RELEASE)
        self.moves('ghost', ['Coding'], run='planted')
        ledger = self.ws / 'sessions' / 'planted' / 'run-ledger.md'
        outside = Path(self.tmp.name) / 'outside-ledger.md'
        outside.write_text(ledger.read_text().replace('ghost', 'sprint'))
        ledger.unlink()
        ledger.symlink_to(outside)
        self.assertNotIn('left out', self.line())

    def test_the_seed_names_the_columns_the_measure_reads(self):
        header = next(l for l in SEED.read_text().splitlines() if l.startswith('| ') and 'Class' in l)
        for column in ('Item', 'Class', 'Severity', 'Caught by the self review', 'Source', 'Family'):
            self.assertIn(f'| {column} |', header)

    def test_the_card_mode_and_the_run_brief_ask_for_each_findings_severity_and_family(self):
        modules = HERE.parent.parent / 'modules'
        for rel in ('mode-card/seeds/modes/card.md', 'mode-run/templates/brief.md'):
            self.assertIn('its class, its severity, its family', ' '.join((modules / rel).read_text().split()), rel)


class Escapes(unittest.TestCase):
    AT = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    BASE = ''.join(f'line {n} of the file\n' for n in range(1, 21))

    def setUp(self):
        import learning
        self.learning = learning
        self.tmp = tempfile.TemporaryDirectory()
        self.code = Path(self.tmp.name) / 'code'
        self.code.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.put('app.py', self.BASE)
        self.commit('base', self.AT - timedelta(days=5))
        self.put('app.py', self.BASE.replace('line 5 of the file', 'total = price * qty + tax_amount'))
        self.release_commit = self.commit('release', self.AT - timedelta(hours=1))
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws', extra=f'repositories:\n  - {self.code}\n')
        self.items = {}

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args, when=None):
        env = {**os.environ, **({'GIT_AUTHOR_DATE': when.isoformat(), 'GIT_COMMITTER_DATE': when.isoformat()} if when else {})}
        return subprocess.run(['git', *args], cwd=self.code, capture_output=True, text=True, check=True, env=env).stdout.strip()

    def put(self, rel, text):
        (self.code / rel).write_text(text)

    def commit(self, why, when):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', why, when=when)
        return self.git('rev-parse', 'HEAD')

    def released(self, item='alpha', commit=None, verdict='WATCHING', at=None, review=True, qa=True):
        """An item the release monitor opened a window for, at AT, whose hand-over record names its commit. By default its review
        and its QA both passed it."""
        held = agent.kept(self.ws) / 'outward.json'
        held.parent.mkdir(parents=True, exist_ok=True)
        self.items[item] = {'commit': commit or self.release_commit, 'review': f'R-{item}'}
        held.write_text(json.dumps(self.items))
        common.append(self.ws, 'release-day', {'kind': 'release', 'ev': 'usage', 'refs': [item],
                                               'usage': {'check': 'release', 'verdict': verdict}}, ts=(at or self.AT).strftime(common.TS))
        if review and not getattr(self, f'reviewed_{item}', False):
            setattr(self, f'reviewed_{item}', True)
            common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'finding', 'verdict': 'fixed', 'subject': f'R-{item}',
                                           'refs': [f'R-{item}:1'], 'category': 'correctness'}, ts=self.AT.strftime(common.TS))
        report = self.ws / 'sessions' / item / 'qa-report.md'
        if qa and not report.exists():
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text('## Pass 1 at 2026-12-01 head abcdef1\n\nVerdict: PASS\n')

    def fix(self, days, line='total = price * qty + tax_amount', to='total = price * qty'):
        text = (self.code / 'app.py').read_text().replace(line, to)
        self.put('app.py', text)
        return self.commit('fix', self.AT + timedelta(days=days))

    def record(self, days=20):
        now = (self.AT + timedelta(days=days)).timestamp()
        self.learning.record_escapes(self.ws, 'watcher', 'release', now)

    def escapes(self):
        return [(e['subject'], e['note'], e['refs']) for e in common.load_events(self.ws)[0] if e.get('ev') == 'escape']

    def test_a_failed_watch_is_an_escape_against_the_review_and_the_qa_of_the_change(self):
        self.released(verdict='WATCHING')
        self.released(verdict='FAIL')
        self.record(days=1)
        self.assertEqual(self.escapes(), [('alpha', 'watch-failed', ['review', 'qa'])])

    def test_no_escape_is_written_again_while_the_file_that_holds_it_is_skipped(self):
        self.released(verdict='FAIL')
        self.record(days=1)
        (f,) = [f for f in (self.ws / 'telemetry/events').iterdir() if '"escape"' in f.read_text()]
        mend = testenv.spoil(f, 'folder')
        self.record(days=2)
        mend()
        self.record(days=2)
        self.assertEqual(len(self.escapes()), 1)

    def test_a_passing_watch_with_no_fix_is_no_escape(self):
        self.released(verdict='PASS')
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_fix_on_day_13_that_touches_a_line_the_release_changed_is_an_escape(self):
        self.released()
        self.fix(13)
        self.record()
        self.assertEqual(self.escapes(), [('alpha', 'fix-within-14-days', ['review', 'qa'])])

    def test_a_fix_on_day_14_is_still_within_the_window(self):
        self.released()
        self.fix(14)
        self.record()
        self.assertEqual(len(self.escapes()), 1)

    def test_a_fix_on_day_15_is_no_escape(self):
        self.released()
        self.fix(15)
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_fix_dated_before_the_release_commit_is_no_escape(self):
        self.released()
        self.fix(-1)
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_fix_on_day_13_that_touches_only_other_lines_is_no_escape(self):
        self.released()
        self.fix(13, line='line 9 of the file', to='line 9 of the file, reworded')
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_commit_that_only_adds_lines_beside_the_release_is_no_escape(self):
        self.released()
        self.put('app.py', (self.code / 'app.py').read_text() + 'a new last line of the file\n')
        self.commit('more', self.AT + timedelta(days=2))
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_line_too_short_to_mean_anything_is_not_a_match(self):
        self.put('app.py', (self.code / 'app.py').read_text() + '}\n')
        brace = self.commit('braces', self.AT - timedelta(minutes=30))
        self.released(commit=brace)
        self.put('app.py', (self.code / 'app.py').read_text().replace('}\n', ''))
        self.commit('drop a brace', self.AT + timedelta(days=1))
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_commit_no_listed_repository_holds_is_not_scanned(self):
        self.released(commit='f' * 40)
        self.fix(2)
        self.record()
        self.assertEqual(self.escapes(), [('alpha', 'not-scanned', [])])

    def test_an_escape_is_recorded_once_however_often_the_tick_runs(self):
        self.released()
        self.fix(2)
        for _ in range(3):
            self.record()
        self.assertEqual(len(self.escapes()), 1)

    def listed_by_address(self, with_area=True):
        address = f'https://git.example.test/acme/{self.code.name}.git'
        cfg = Path(self.tmp.name) / 'cfg'
        (cfg / 'trampo').mkdir(parents=True)
        if with_area:
            (cfg / 'trampo' / 'areas').write_text(str(self.code.parent) + '\n')
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws2', extra=f'repositories:\n  - {address}\n')
        return mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(cfg)})

    def test_a_repository_listed_by_address_is_scanned_in_the_clone_a_working_area_holds(self):
        with self.listed_by_address():
            self.released()
            self.fix(3)
            self.record()
            self.assertEqual([e[:2] for e in self.escapes()], [('alpha', 'fix-within-14-days')])

    def test_a_change_no_repository_can_be_found_for_is_counted_as_not_scanned_and_the_line_says_so(self):
        with self.listed_by_address(with_area=False):
            self.released()
            self.fix(3)
            self.record()
            self.assertEqual(self.escapes(), [('alpha', 'not-scanned', [])])
            self.record()
            self.assertEqual(len(self.escapes()), 1)
            line = next(l for l in event.report(self.ws, '2026-11-25', '2026-12-10') if l.startswith('escapes'))
            self.assertIn('1 not scanned', line)

    def test_a_change_with_no_commit_on_record_is_not_scanned(self):
        self.released(commit='f' * 40)
        self.record()
        self.assertEqual(self.escapes(), [('alpha', 'not-scanned', [])])

    def test_a_git_failure_is_not_scanned_and_is_not_hidden(self):
        self.released()
        self.fix(2)
        real = common.git
        with mock.patch.object(common, 'git', lambda ws, *a, **k: (False, '') if a[0] == 'diff' else real(ws, *a, **k)):
            self.record()
        self.assertEqual(self.escapes(), [('alpha', 'not-scanned', [])])

    def test_a_scan_that_raises_is_not_scanned_and_the_next_tick_scans_again(self):
        self.released()
        self.fix(2)
        with mock.patch.object(self.learning, 'fix_within', side_effect=RuntimeError('boom')):
            self.record()
        self.assertEqual(self.escapes(), [('alpha', 'not-scanned', [])])
        self.record()
        self.assertEqual([e[:2] for e in self.escapes()], [('alpha', 'not-scanned'), ('alpha', 'fix-within-14-days')])
        line = next(l for l in event.report(self.ws, '2026-11-25', '2026-12-10') if l.startswith('escapes'))
        self.assertNotIn('not scanned', line)

    def test_the_release_diff_is_the_whole_change_not_just_its_last_commit(self):
        self.git('checkout', '-q', '-b', 'feature')
        self.put('app.py', (self.code / 'app.py').read_text().replace('line 9 of the file', 'discount = rate * base_price'))
        self.commit('first part', self.AT - timedelta(hours=3))
        self.put('app.py', (self.code / 'app.py').read_text().replace('line 12 of the file', 'shipping = weight * unit_cost'))
        tip = self.commit('last part', self.AT - timedelta(hours=2))
        self.released(commit=tip)
        self.fix(2, line='discount = rate * base_price', to='discount = rate')
        self.record()
        self.assertEqual([e[:2] for e in self.escapes()], [('alpha', 'fix-within-14-days')])

    def test_the_diffs_are_read_with_no_external_diff_driver_and_no_text_conversion(self):
        self.released()
        self.fix(2)
        seen = []
        real = common.git
        with mock.patch.object(common, 'git', lambda ws, *a, **k: seen.append(a) or real(ws, *a, **k)):
            self.record()
        diffs = [a for a in seen if a[0] in ('diff', 'show') and '-s' not in a]
        self.assertTrue(diffs)
        for a in diffs:
            self.assertIn('--no-ext-diff', a)
            self.assertIn('--no-textconv', a)

    def test_the_window_starts_at_the_release_commits_own_time_and_ends_14_days_after_the_first_watch_line(self):
        self.released(at=self.AT + timedelta(days=3))
        self.fix(1)
        self.record(days=25)
        self.assertEqual(len(self.escapes()), 1)

    def test_a_fix_more_than_14_days_after_the_first_watch_line_is_no_escape(self):
        self.released(at=self.AT + timedelta(days=3))
        self.fix(18)
        self.record(days=25)
        self.assertEqual(self.escapes(), [])

    def test_a_fix_on_the_last_day_of_the_window_counts(self):
        self.released(at=self.AT + timedelta(days=3))
        self.fix(17)
        self.record(days=25)
        self.assertEqual(len(self.escapes()), 1)

    def test_the_window_runs_from_the_first_watch_line_not_the_last(self):
        self.released()
        self.released(at=self.AT + timedelta(days=5))
        self.fix(16)
        self.record(days=25)
        self.assertEqual(self.escapes(), [])

    def test_a_line_the_fix_adds_back_indented_is_not_a_touch(self):
        self.released()
        self.fix(2, to='    total = price * qty + tax_amount')
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_line_the_fix_moves_within_the_file_is_not_a_touch(self):
        self.released()
        text = (self.code / 'app.py').read_text().replace('total = price * qty + tax_amount\n', '')
        self.put('app.py', text + 'total = price * qty + tax_amount\n')
        self.commit('move', self.AT + timedelta(days=2))
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_fix_that_only_adds_lines_beside_the_released_ones_is_no_escape(self):
        self.released()
        text = (self.code / 'app.py').read_text().replace('total = price * qty + tax_amount\n',
                                                          'total = price * qty + tax_amount\ntotal = price * qty + tax_amount\nanother added line here\n')
        self.put('app.py', text)
        self.commit('beside', self.AT + timedelta(days=2))
        self.record()
        self.assertEqual(self.escapes(), [])

    def test_a_held_commit_that_is_no_commit_id_records_not_scanned_and_runs_no_git(self):
        for n, bad in enumerate(('-x', 'HEAD', 'abc')):
            self.released(item=f'item{chr(97 + n)}', commit=bad)
        seen = []
        with mock.patch.object(common, 'git', lambda *a, **k: seen.append(a) or (False, '')):
            self.record()
        self.assertEqual([a for a in seen if a[1] != 'config'], [])
        self.assertEqual(sorted(e[0] for e in self.escapes() if e[1] == 'not-scanned'), ['itema', 'itemb', 'itemc'])

    def test_a_release_older_than_30_days_is_not_scanned(self):
        self.released()
        self.fix(2)
        seen = []
        real = common.git
        with mock.patch.object(common, 'git', lambda ws, *a, **k: seen.append(a) or real(ws, *a, **k)):
            self.record(days=31)
        self.assertEqual((seen, self.escapes()), ([], []))

    def test_a_relative_repository_entry_is_never_read_as_a_folder(self):
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws3', extra=f'repositories:\n  - {self.code.name}\n')
        self.released()
        self.fix(2)
        here = os.getcwd()
        os.chdir(self.code.parent)
        try:
            self.record()
        finally:
            os.chdir(here)
        self.assertEqual(self.escapes(), [('alpha', 'not-scanned', [])])

    def test_an_escape_with_free_text_for_its_reason_is_refused(self):
        with self.assertRaises(ValueError):
            event.write_escape(self.ws, 'day', 'release', 'alpha', 'because I said so')

    def test_a_change_with_qa_and_no_review_escapes_the_qa_only(self):
        self.released(verdict='FAIL', review=False)
        self.record(days=1)
        self.assertEqual(self.escapes(), [('alpha', 'watch-failed', ['qa'])])

    def test_a_change_with_a_review_and_no_qa_escapes_the_review_only(self):
        self.released(verdict='FAIL', qa=False)
        self.record(days=1)
        self.assertEqual(self.escapes(), [('alpha', 'watch-failed', ['review'])])

    def test_a_change_neither_stage_passed_is_no_stage_escape(self):
        self.released(verdict='FAIL', review=False, qa=False)
        self.record(days=1)
        self.assertEqual([e for e in self.escapes() if e[2]], [])

    def test_a_qa_report_whose_last_verdict_is_fail_is_no_pass(self):
        self.released(verdict='FAIL', qa=False)
        report = self.ws / 'sessions' / 'alpha' / 'qa-report.md'
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text('## Pass 1 at 2026-12-01 head abcdef1\n\nVerdict: FAIL\n')
        self.record(days=1)
        self.assertEqual(self.escapes(), [('alpha', 'watch-failed', ['review'])])

    def test_a_change_no_stage_passed_gets_no_escape_line_at_all(self):
        self.released(verdict='FAIL', review=False, qa=False)
        self.record(days=1)
        self.assertEqual(self.escapes(), [])

    def test_an_escape_against_a_stage_outside_the_list_is_refused_and_writes_nothing(self):
        before = common.load_events(self.ws)[0]
        with self.assertRaises(ValueError):
            event.write_escape(self.ws, 'day', 'release', 'alpha', 'watch-failed', ['deploy'])
        self.assertEqual(common.load_events(self.ws)[0], before)

    def test_a_review_that_did_not_review_the_change_is_no_pass(self):
        self.released(verdict='FAIL', review=False, qa=False)
        common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'finding', 'verdict': 'not-reviewed', 'subject': 'R-alpha'})
        self.record(days=1)
        self.assertEqual([e for e in self.escapes() if e[2]], [])

    def test_a_qa_report_that_is_a_link_is_no_pass(self):
        self.released(verdict='FAIL', review=False, qa=False)
        real = self.ws / 'real.md'
        real.write_text('## Pass 1 head abcdef1\n\nVerdict: PASS\n')
        (self.ws / 'sessions' / 'alpha').mkdir(parents=True, exist_ok=True)
        (self.ws / 'sessions' / 'alpha' / 'qa-report.md').symlink_to(real)
        self.record(days=1)
        self.assertEqual([e for e in self.escapes() if e[2]], [])

    def test_the_report_rates_each_stage_on_the_changes_it_let_through(self):
        self.released(item='alpha', verdict='FAIL')
        self.released(item='beta', verdict='FAIL', review=False)
        self.released(item='gamma')
        self.record(days=1)
        line = next(l for l in event.report(self.ws, '2026-11-25', '2026-12-10') if l.startswith('escapes'))
        self.assertEqual(line, 'escapes of released changes: review 1 of 3 (33%), QA 2 of 3 (67%), n=3')

    def test_the_report_gives_the_escape_rate_per_stage_with_its_n(self):
        for item in ('alpha', 'beta', 'gamma', 'delta'):
            self.released(item=item)
        self.released(item='beta', verdict='FAIL')
        self.record(days=1)
        line = next(l for l in event.report(self.ws, '2026-11-25', '2026-12-10') if l.startswith('escapes'))
        self.assertEqual(line, 'escapes of released changes: review 1 of 4 (25%), QA 1 of 4 (25%), n=4')

    def test_the_report_counts_the_releases_of_the_window_only(self):
        self.released(item='alpha')
        self.released(item='old', at=self.AT - timedelta(days=60))
        self.released(item='old', verdict='FAIL', at=self.AT - timedelta(days=60))
        self.record(days=1)
        line = next(l for l in event.report(self.ws, '2026-11-25', '2026-12-10') if l.startswith('escapes'))
        self.assertIn('review 0 of 1 (0%)', line)


if __name__ == '__main__':
    unittest.main()
