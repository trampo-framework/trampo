#!/usr/bin/env python3
import random
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import card_check  # noqa: E402
import event  # noqa: E402
import merge_grant  # noqa: E402

LONG = 250_000
SECONDS = 3
COMMENTS = ('<!--', '-->', '<!-- ', '<!-- ` ', '|<!--`', '<!---->', '<!--`-->', '` <!-- ')
MARKS = ('~~~', '|', '<', '#', '> ', ' ', '<!-- --> ')
CODE = ('`', 'a `` b ` ', '`` ` ', '`a')
HEAD = '1234567'
RECORD = '''| Field | Value |
| --- | --- |
| Touches | money |
| Note | {0} |

{0}

## Goal list

| Slice | Requirement | Criteria | Expected size |
| --- | --- | --- | --- |
| {0} | R1 | a; b; c | 100 |
'''
REVIEW = f'## Self review 1, head {HEAD}\n\nRead: a.py, {{0}}\n\nFindings:{{1}}\n\nSelf review: ran\n'


def line_of(mark):
    return (mark * (LONG // len(mark) + 1))[:LONG]


def mutations(text):
    body = event.qa_last_pass(text)[0]
    return [m.groups() for m in event.MUTATION.finditer(event.visible(body))]


class ReadsInLinearTime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        self.record = self.ws / 'sessions' / 'X-1' / 'session.md'
        self.record.parent.mkdir(parents=True)

    def card(self, text):
        self.record.write_text(RECORD.format(text), encoding='utf-8')
        card_check.refusal(self.ws, 'X-1')
        return card_check.facts(self.ws, 'X-1')

    def quick(self, marks, readers):
        for mark in marks:
            for name, read in readers.items():
                for place in ('{}', 'some text {} and more'):
                    with self.subTest(mark=mark, reader=name, place=place):
                        text = place.format(line_of(mark))
                        began = time.process_time()
                        read(text)
                        self.assertLess(time.process_time() - began, SECONDS)

    def readers(self):
        return {
            'visible': event.visible,
            'grant': lambda t: merge_grant.entries_of(merge_grant.visible(t)),
            'card': self.card,
            'self review': lambda t: event.self_review_of(REVIEW.format(t, f'\n- a finding {t}')),
            'nothing found': lambda t: event.self_review_of(REVIEW.format('b.py', f' n/a{t}x')),
            'verdict': lambda t: event.self_review_of(REVIEW.format('b.py', f'\n- a finding: pass{t}x')),
            'qa report': lambda t: mutations(f'## Pass 1, head {HEAD}\n\n{t}\nMutation: {t}\nMutation: a | b{t}\nVerdict: PASS\n'),
        }

    def test_comment_marks(self):
        self.quick(COMMENTS, self.readers())

    def test_other_marks(self):
        self.quick(MARKS, self.readers())

    def test_backticks(self):
        self.quick(CODE, self.readers())

    def test_many_refutations(self):
        self.quick((': refuted (a) b', ': refuted ('), {'verdict': self.readers()['verdict']})


class SameAnswers(unittest.TestCase):
    def test_what_a_reader_sees(self):
        for text, seen in (
                ('a `<!--` b <!-- c --> d', 'a `<!--` b  d'),
                ('a ``<!-- ` --> `` b', 'a ``<!-- ` --> `` b'),
                ('a ```<!-- x --> `` b', 'a ```<!-- x --> `` b'),
                ('a ````<!-- x --> `` b', 'a ````<!-- x --> `` b'),
                ('a `````<!-- x --> `` b', 'a `````<!-- x --> `` b'),
                ('a ``<!-- x --> ` b', 'a ``<!-- x --> ` b'),
                ('a `<!-- x --> b', 'a ` b'),
                ('a <!-- `x` --> b', 'a  b'),
                ('a <!-- `x --> b` c', 'a '),
                ('a <!-- b\n```\nc --> d\ne', 'a \n d\ne'),
                ('a\n```\n<!--\n```\nb', 'a\nb'),
                ('a\n~~~~\nb\n~~~\nc\n~~~~\nd', 'a\nd'),
                ('a <!--> b --> c', 'a  c'),
                ('a <!--> b', 'a '),
                ('a <!<!-- x -->-- b', 'a '),
                ('--> a', '--> a'),
                ('a <!-- b', 'a ')):
            with self.subTest(text):
                self.assertEqual(seen, event.visible(text))

    def test_the_card_check_reads_no_code(self):
        text = '| x |\n| - |\n| a `<!--` b --> c |\n| d <!-- e --> f |\n<!-- | g |\n| h | --> \n| i |'
        rows = card_check.sections(text)[0]['']
        self.assertEqual([['x'], ['a ` c'], ['d  f']], rows)

    def test_a_grant_text_ends_at_an_open_comment(self):
        self.assertEqual('a  c ', merge_grant.visible('a <!-- b\n --> c <!-- d'))
        self.assertEqual('a ', merge_grant.visible('a <!--> b'))

    def test_a_fence_mark_in_a_comment_hides_nothing(self):
        self.assertEqual('\na\n', merge_grant.visible('<!--\n```\n-->\na\n<!--\n```\n-->'))

    def test_words_after_an_answer_leave_it_open(self):
        for findings, unanswered in ((' none', 0), (' none of these were fixed', 1), ('\n- a: pass.', 0), ('\n- a: pass..', 1)):
            with self.subTest(findings):
                self.assertEqual(unanswered, event.self_review_of(REVIEW.format('b.py', findings)).unanswered)

    def test_code_is_a_run_and_the_next_run_that_holds_it(self):
        code, rng = re.compile(r'(`+)(?:(?!\1).)+\1'), random.Random(453)
        for _ in range(5000):
            line = ''.join(rng.choice(('`', '``', '```', 'a', ' ', '<!--', '-->')) for _ in range(rng.randrange(14)))
            self.assertEqual(code.sub(lambda m: 'x' * len(m[0]), line), event.without_code(line), line)

    def test_a_refutation_closes_at_the_end(self):
        for item, unanswered in (('a: refuted (b)', 0), ('a: REFUTED ( b ) . ', 0), ('a: refuted ())', 0), ('a: refuted ( )', 1),
                                 ('a: refuted (b) c', 1), ('a: refuted (b)..', 1), ('a: refuted () b: refuted (c)', 0), ('refuted (b)', 1)):
            with self.subTest(item):
                self.assertEqual(unanswered, event.self_review_of(REVIEW.format('b.py', f'\n- {item}')).unanswered)


if __name__ == '__main__':
    unittest.main()
