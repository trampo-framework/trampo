#!/usr/bin/env python3
"""One severity scale: a team's labels rank as it mapped them, a part's labels as the part ships them, and a label mapped
to nothing ranks critical, since unknown never passes. At equal rank the goal order breaks the tie."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import severity  # noqa: E402

TEAM = 'team: t\nseverity:\n  P1: critical\n  P2: high\n  P3: low\n  BLOCKER: low\n'


class Scale(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        (self.ws / 'workspace.yaml').write_text(TEAM)
        self.unranked = set()

    def tearDown(self):
        self.tmp.cleanup()

    def sort(self, labels, table):
        return sorted(labels, key=lambda l: severity.key(l, 'quality', table, self.unranked))

    def test_a_teams_mapping_ranks_and_sorts_as_mapped(self):
        table = severity.table(self.ws)
        self.assertEqual([severity.rank(l, table, self.unranked) for l in ('P1', 'p2', ' P3 ', 'medium')], [0, 1, 3, 2])
        self.assertEqual(self.sort(['P3', 'medium', 'P2', 'P1'], table), ['P1', 'P2', 'medium', 'P3'])
        self.assertEqual(self.unranked, set())

    def test_an_unmapped_label_ranks_critical_and_is_kept_for_a_person_to_be_told(self):
        table = severity.table(self.ws)
        self.assertEqual(severity.rank('P9', table, self.unranked), 0)
        self.assertEqual(severity.rank(None, table, self.unranked), 0)
        self.assertEqual(self.sort(['P1', 'P3', 'P9'], table), ['P1', 'P9', 'P3'])
        self.assertEqual(self.unranked, {'p9', 'none'})

    def test_a_label_mapped_to_a_word_off_the_scale_is_unmapped(self):
        (self.ws / 'workspace.yaml').write_text('severity:\n  P1: crit\n')
        self.assertEqual(severity.rank('P1', severity.table(self.ws), self.unranked), 0)
        self.assertEqual(self.unranked, {'p1'})

    def test_a_parts_mapping_wins_for_its_own_labels_so_a_team_cannot_bury_one(self):
        table = severity.table(self.ws, {'BLOCKER': 'critical', 'NIT': 'low'})
        self.assertEqual(severity.rank('blocker', table, self.unranked), 0)
        self.assertEqual(severity.rank('P2', table, self.unranked), 1)

    def test_no_workspace_or_no_mapping_leaves_only_the_scale_and_the_parts_labels(self):
        self.assertEqual(severity.rank('high', severity.table(None), self.unranked), 1)
        (self.ws / 'workspace.yaml').write_text('team: t\n')
        self.assertEqual(severity.rank('NIT', severity.table(self.ws, {'NIT': 'low'}), self.unranked), 3)
        self.assertEqual(self.unranked, set())

    def test_at_equal_rank_the_goal_order_breaks_the_tie_and_an_unknown_goal_goes_first(self):
        table = severity.table(self.ws)
        found = [('P2', 'security'), ('P1', 'velocity'), ('P1', 'quality'), ('P1', 'security'), ('medium', 'security')]
        got = sorted(found, key=lambda p: severity.key(*p, table, self.unranked))
        self.assertEqual(got, [('P1', 'security'), ('P1', 'quality'), ('P1', 'velocity'), ('P2', 'security'), ('medium', 'security')])
        self.assertEqual(severity.key('P1', 'not a goal', table, self.unranked), severity.key('P1', 'security', table, self.unranked))
        self.assertEqual(severity.GOALS, ('security', 'quality', 'velocity'))
        self.assertEqual(severity.RANKS, ('critical', 'high', 'medium', 'low'))


if __name__ == '__main__':
    unittest.main()
