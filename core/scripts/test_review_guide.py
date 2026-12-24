#!/usr/bin/env python3
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / 'docs' / 'review-and-qa.md'
COLUMNS = ['Stage', 'Solo', 'Team', 'Evidence', 'Status']
STAGES = ['card intake', 'self review', 'QA', 'push', 'review agent', 'release gate', 'watch after release',
          'learning (labels and measures)']
SLICES = [f'T{n}' for n in range(131, 138)]


def cells(line):
    return [c.strip() for c in line.strip().strip('|').split('|')]


def chain_rows():
    lines = GUIDE.read_text(encoding='utf-8').splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith('|') and cells(ln) == COLUMNS)
    rows = []
    for ln in lines[start + 2:]:
        if not ln.startswith('|'):
            break
        rows.append(cells(ln))
    return rows


class Guide(unittest.TestCase):
    def test_the_guide_exists(self):
        self.assertTrue(GUIDE.is_file(), 'docs/review-and-qa.md is missing')

    def test_the_chain_table_has_the_five_columns_and_the_eight_stages_in_order(self):
        rows = chain_rows()
        self.assertEqual([r[0] for r in rows], STAGES)
        self.assertTrue(all(len(r) == len(COLUMNS) for r in rows))

    def test_every_evidence_cell_gives_a_sample_size_or_says_seen_once_or_none_yet(self):
        for r in chain_rows():
            self.assertRegex(r[3], r'n=|seen once|none yet', r[0])

    def test_every_status_is_a_built_path_that_exists_or_a_planned_slice(self):
        for r in chain_rows():
            built = re.fullmatch(r'built: `([^`]+)`', r[4])
            planned = re.fullmatch(r'planned: (T\d+)', r[4])
            self.assertTrue(built or planned, f'{r[0]}: status {r[4]!r}')
            if built:
                self.assertTrue((ROOT / built.group(1)).exists(), f'{r[0]}: {built.group(1)} does not exist')
            else:
                self.assertIn(planned.group(1), SLICES, r[0])

    def test_the_guide_has_no_em_or_en_dash(self):
        text = GUIDE.read_text(encoding='utf-8')
        self.assertNotIn('\u2014', text)
        self.assertNotIn('\u2013', text)


if __name__ == '__main__':
    unittest.main()
