#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent  # noqa: E402

GOOD = ('Which export format?\nRisk: a wrong format breaks the nightly import.\nFlagged: the item names two formats.\n'
        'a) csv: the import reads it today.\nb) json: the import needs a change first.\nRecommended: a, it needs no change.\n')
RISK = 'Risk: a wrong format breaks the nightly import.'


class Shape(unittest.TestCase):
    def refused(self, text, rule):
        why = agent.unfit(text, asking=True)
        self.assertIsNotNone(why, text)
        self.assertIn(rule, why)

    def test_a_question_in_the_shape_is_fit(self):
        self.assertIsNone(agent.unfit(GOOD, asking=True))
        three = GOOD.replace('Recommended', 'c) both: the import reads either.\nRecommended')
        self.assertIsNone(agent.unfit(three, asking=True))

    def test_one_answer_or_four_are_refused(self):
        self.refused(GOOD.replace('b) json: the import needs a change first.\n', ''), 'two or three answers')
        four = GOOD.replace('Recommended', 'c) both: x.\nd) neither: y.\nRecommended')
        self.refused(four, 'two or three answers')

    def test_the_recommendation_is_one_of_the_offered_letters(self):
        self.refused(GOOD.replace('Recommended: a, it needs no change.\n', ''), 'Recommended:')
        self.refused(GOOD.replace('Recommended: a,', 'Recommended: c,'), 'Recommended:')
        self.refused(GOOD.replace('Recommended: a,', 'Recommended: csv,'), 'Recommended:')

    def test_the_risk_and_flagged_lines_are_there_in_order(self):
        self.refused(GOOD.replace(RISK + '\n', ''), 'Risk:')
        self.refused(GOOD.replace('Flagged: the item names two formats.\n', ''), 'Flagged:')
        swapped = 'Which?\nFlagged: x.\nRisk: y.\na) csv: z.\nb) json: w.\nRecommended: a, v.\n'
        self.refused(swapped, 'order')

    def test_a_line_is_at_most_200_characters(self):
        pad = lambda n: 'Risk: ' + 'x' * (n - len('Risk: '))
        self.assertIsNone(agent.unfit(GOOD.replace(RISK, pad(200)), asking=True))
        self.refused(GOOD.replace(RISK, pad(201)), '200 characters')

    def test_a_notice_keeps_its_one_line_rule(self):
        self.assertIsNone(agent.unfit('W-1 waits on a person: the export format', asking=False))
        self.assertIn('one line', agent.unfit('W-1 waits\nAnd a second line.', asking=False))
        self.assertIsNone(agent.unfit('W-1 ' + 'x' * 290))

    def test_upper_case_answer_letters_are_put_in_lower_case_and_no_other_word_changes(self):
        upper = GOOD.replace('a) csv', 'A) csv').replace('b) json', 'B. JSON').replace('Recommended: a, it', 'Recommended: A, It')
        self.assertEqual(agent.lettered(upper), GOOD.replace('b) json', 'b. JSON').replace('Recommended: a, it', 'Recommended: a, It'))
        self.assertIsNone(agent.unfit(agent.lettered(upper), asking=True))
        named = GOOD.replace('Which export format?', 'B. Smith asks: which export format?')
        self.assertEqual(agent.lettered(named), named)
        self.assertEqual(agent.lettered(GOOD.replace('Recommended: a,', 'Recommended: Csv,')), GOOD.replace('Recommended: a,', 'Recommended: Csv,'))

    def test_the_shape_is_built_in_one_place(self):
        text = agent.shaped('Which?', 'a risk', 'a flag', ['csv: now.', 'json: later.'], 'a', 'it is cheaper')
        self.assertIsNone(agent.unfit(text, asking=True), text)
        self.assertTrue(text.endswith('Recommended: a, it is cheaper.\n'), text)


class Plain(unittest.TestCase):
    def refused(self, text, kind, asking=True):
        body = GOOD.replace('the item names two formats.', text) if asking else text
        why = agent.unfit(body, asking=asking)
        self.assertIsNotNone(why, body)
        self.assertIn(kind, why)
        return why

    def test_a_path_is_refused_by_kind_and_never_quoted(self):
        for p in ('sessions/W-1/ask.md', '/Users/x/code', './a/b', 'a/b/c', 'notes.md', 'findings/app.yaml'):
            self.assertNotIn(p, self.refused(f'see {p} for it.', 'file path'))

    def test_a_hash_is_refused_by_kind(self):
        for h in ('a3f9c0e1b2', 'e' * 39 + '1', 'abcdef0123456789' * 4):
            self.assertNotIn(h, self.refused(f'it is {h}.', 'hash'))

    def test_an_agents_own_state_key_is_refused_by_kind(self):
        for k in ('agent-findings.questions', 'findings-r1-0a1b2c3d', '.trampo/state'):
            self.assertNotIn(k, self.refused(f'it is {k}.', 'state key'))

    def test_a_notice_is_held_to_it_too(self):
        self.assertNotIn('sessions/W-1/report.md', self.refused('W-1 waits on sessions/W-1/report.md', 'file path', asking=False))

    def test_tracker_ids_words_and_links_pass(self):
        ok = 'Q-3781 and W-12 wait; yes/no, and/or a 2026-12-14 date of 3 files in 1.5 s, at https://example.invalid/x/y.'
        body = GOOD.replace('the item names two formats.', ok)
        self.assertIsNone(agent.unfit(body, asking=True), body)


if __name__ == '__main__':
    unittest.main()
