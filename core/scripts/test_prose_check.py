import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402, F401

SPEC = importlib.util.spec_from_file_location('prose_check', HERE.parents[1] / 'scripts' / 'prose_check.py')
prose = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prose)

LONG_DOC = 'def f():\n    """One.\n    Two.\n    Three."""\n'
AGENT = 'core/scripts/agent.py'
TEST = 'core/scripts/test_agent.py'


def found(source, path='x.py'):
    return [(b.kind, b.owner, b.lines) for b in prose.blocks(path, source)]


def in_test(source):
    return found(source, TEST)


class ThisRepository(unittest.TestCase):
    def test_no_script_holds_a_long_comment_or_docstring_and_no_test_holds_any(self):
        problems = prose.check(prose.ROOT)
        self.assertFalse(problems, '\n' + '\n'.join(problems))


class Blocks(unittest.TestCase):
    def test_a_docstring_over_one_line_is_found_under_its_owner(self):
        self.assertEqual(found(LONG_DOC), [('docstring', 'f', 3)])
        self.assertEqual(found('"""A.\nB."""\nclass C:\n    async def g(self):\n        """A.\n        B."""\n'),
                         [('docstring', '<module>', 2), ('docstring', 'C.g', 2)])

    def test_one_line_is_not_a_block(self):
        self.assertEqual(found('"""A."""\n# why\nx = 1\n# why\ny = 2  # a\nz = 3  # b\n'), [])

    def test_a_comment_block_is_found_under_the_function_that_holds_it(self):
        self.assertEqual(found('# a\n# b\ndef f():\n    # c\n    # d\n    # e\n    return 1\n'),
                         [('comment', '<module>', 2), ('comment', 'f', 3)])

    def test_a_string_that_is_not_a_docstring_is_not_prose(self):
        self.assertEqual(found('x = """a\n# b\n# c\n"""\n"""d\ne"""\nf("""g\nh""")\n'), [])

    def test_a_shebang_is_not_a_comment(self):
        self.assertEqual(found('#!/usr/bin/env python3\n# why\nx = 1\n'), [])

    def test_a_blank_line_does_not_split_a_block_but_code_does(self):
        self.assertEqual(found('# a\n\n# b\nx = 1\n# c\ny = 2\n# d\n'), [('comment', '<module>', 2)])
        self.assertEqual(found('def f():\n    x = 1\n    # a\n\n# b\ny = 2\n'), [])

    def test_a_trailing_comment_continued_below_it_is_one_block(self):
        self.assertEqual(found('x = 1  # a\n       # b\n'), [('comment', '<module>', 2)])
        self.assertEqual(found('x = """a\nb"""  # c\n# d\n'), [])
        self.assertEqual(found('x = 1  # noqa\n# why\ny = 2\n'), [])

    def test_one_very_long_line_counts_as_more_than_one(self):
        self.assertEqual(found(f'# {"a" * prose.WIDTH}\n'), [('comment', '<module>', 2)])
        self.assertEqual(found(f'"""{"a" * (prose.WIDTH + 1)}"""\n'), [('docstring', '<module>', 2)])
        self.assertEqual(found(f'"""{"a" * prose.WIDTH}"""\n'), [])


    def test_a_module_docstring_its_own_module_uses_is_output_and_not_prose(self):
        usage = '"""Do it.\n  x.py go"""\n'
        for use in ('print(__doc__)', 'def main():\n    sys.exit(__doc__)', 'P(description=__doc__.split("\\n")[0])'):
            self.assertEqual(found(f'{usage}{use}\n'), [], use)
        for other in ('print(main.__doc__)', 'x = "__doc__"', '# __doc__', '__doc__ = "a"'):
            self.assertEqual(found(f'{usage}{other}\n'), [('docstring', '<module>', 2)], other)
        self.assertEqual(found(f'{usage}print(__doc__)\n' + LONG_DOC), [('docstring', 'f', 3)])


class BlocksOfATest(unittest.TestCase):
    def test_every_comment_and_docstring_is_found_whatever_its_length(self):
        self.assertEqual(in_test('# a\nx = 1  # b\n'), [('comment', '<module>', 1), ('comment', '<module>', 1)])
        self.assertEqual(in_test('"""A."""\nclass C:\n    """B."""\n    def test_f(self):\n        """C."""\n'),
                         [('docstring', '<module>', 1), ('docstring', 'C', 1), ('docstring', 'C.test_f', 1)])
        self.assertEqual(in_test('def f():\n    """"""\n#\n'), [('docstring', 'f', 1), ('comment', '<module>', 1)])

    def test_the_same_lines_in_a_script_are_allowed(self):
        self.assertEqual(found('"""A."""\n# a\nx = 1  # b\ndef f():\n    """B."""\n'), [])

    def test_a_marker_in_a_script_counts_as_a_line_of_its_block(self):
        self.assertEqual(found('# noqa\n# why\nx = 1\n'), [('comment', '<module>', 2)])

    def test_a_marker_that_a_tool_reads_is_allowed(self):
        for marker in ('# noqa', '#noqa', '# NOQA', '# noqa: E402', '# noqa:E402', '# noqa: E402,F401', '# noqa: E402, F401'):
            self.assertEqual(in_test(f'import os  {marker}\n'), [], marker)

    def test_a_marker_with_prose_or_another_comment_that_only_resembles_one_is_refused(self):
        for comment in ('# noqa: E402 the path is set first', '# noqa the path is set first', '# noqa: E402, F401 # why',
                        '# noqa: why', '# noqas', '# why noqa', '# type: ignore', '# pragma: no cover'):
            self.assertEqual(in_test(f'import os  {comment}\n'), [('comment', '<module>', 1)], comment)

    def test_a_comment_below_a_marker_is_found_on_its_own_line(self):
        [block] = prose.blocks(TEST, 'import os  # noqa\n# why\nx = 1\n')
        self.assertEqual((block.at, block.lines), (2, 1))

    def test_a_shebang_and_a_coding_line_are_allowed_only_where_they_are_read(self):
        for coding in ('# -*- coding: utf-8 -*-', '# coding: utf-8', '# coding=utf-8'):
            self.assertEqual(in_test(f'#!/usr/bin/env python3\n{coding}\nx = 1\n'), [], coding)
            self.assertEqual(in_test(f'{coding}\nx = 1\n'), [], coding)
            self.assertEqual(in_test(f'x = 1\ny = 2\n{coding}\n'), [('comment', '<module>', 1)], coding)
        self.assertEqual(in_test('x = 1\n#!/usr/bin/env python3\n'), [('comment', '<module>', 1)])
        self.assertEqual(in_test('# coding: utf-8 since names are odd\n'), [('comment', '<module>', 1)])

    def test_only_a_module_docstring_that_the_file_prints_is_allowed(self):
        self.assertEqual(in_test('"""Do it.\n  x.py go"""\nprint(__doc__)\n'), [])
        self.assertEqual(in_test('"""Do it."""\nprint(__doc__)\ndef f():\n    """A."""\n'), [('docstring', 'f', 1)])

    def test_a_string_that_only_looks_like_a_comment_is_allowed(self):
        self.assertEqual(in_test('x = """a\n# b\n"""\n'), [])


class Tree(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def write(self, source, path=AGENT):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(source, encoding='utf-8')

    def baselined(self, source):
        self.write(source)
        prose.save(self.root, prose.scan(self.root))

    def update(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = prose.main(['--update'], self.root)
        return code, out.getvalue()

    def entries(self):
        return [(e.path, e.owner, e.lines) for e in prose.load(self.root)]


class Scope(Tree):
    def test_scripts_and_tests_are_covered(self):
        covered = [AGENT, TEST, 'core/scripts/testenv.py', 'modules/mode-x/scripts/test_y.py', 'modules/mode-x/scripts/y.py', 'scripts/test.py']
        for path in covered + ['docs/z.py']:
            self.write(LONG_DOC, path)
        self.assertEqual([b.path for b in prose.scan(self.root)], covered)


class Check(Tree):
    def test_a_new_long_docstring_or_comment_fails_and_says_what_to_do(self):
        self.write(LONG_DOC + '# a\n# b\n')
        said = prose.check(self.root)
        self.assertEqual(len(said), 2)
        for line, place in zip(said, (f'{AGENT}:2', f'{AGENT}:5')):
            self.assertTrue(line.startswith(place), line)
            for words in ('delete it', 'rename', 'docs/'):
                self.assertIn(words, line)

    def test_a_short_comment_or_docstring_in_a_test_fails_and_says_what_to_do(self):
        source = 'def test_f():\n    """A."""\n    x = 1  # b\n'
        for path in (TEST, 'core/scripts/testenv.py'):
            self.write(source, path)
        self.write(source)
        said = prose.check(self.root)
        self.assertEqual([line.split(' ')[0] for line in said],
                         [f'{TEST}:2', f'{TEST}:3', 'core/scripts/testenv.py:2', 'core/scripts/testenv.py:3'])
        for line in said:
            self.assertIn('delete it, or let the name of the test say it', line)

    def test_existing_prose_passes_wherever_its_lines_move(self):
        self.baselined(LONG_DOC + '# a\n# b\n')
        self.write('import os\n\n# a\n# b\nx = 1\n' + LONG_DOC)
        self.assertEqual(prose.check(self.root), [])

    def test_a_renamed_function_or_one_moved_to_another_file_passes(self):
        self.baselined(LONG_DOC)
        self.write(LONG_DOC.replace('def f', 'def g'))
        self.assertEqual(prose.check(self.root), [])
        self.write('x = 1\n')
        self.write('class C:\n    ' + LONG_DOC.replace('\n    ', '\n        '), 'core/scripts/run.py')
        self.assertEqual(prose.check(self.root), [])

    def test_an_edit_of_the_same_length_passes_and_a_longer_one_fails(self):
        self.baselined(LONG_DOC)
        self.write(LONG_DOC.replace('Two', 'Other'))
        self.assertEqual(prose.check(self.root), [])
        self.write(LONG_DOC.replace('Two.', 'Two.\n    More.'))
        [said] = prose.check(self.root)
        self.assertIn('from 3 lines to 4', said)

    def test_the_same_text_over_more_lines_fails(self):
        self.baselined(LONG_DOC)
        self.write(LONG_DOC.replace('Two.', 'Two.\\\n'))
        [said] = prose.check(self.root)
        self.assertIn('from 3 lines to 4', said)

    def test_a_copy_or_a_different_docstring_elsewhere_fails(self):
        self.baselined(LONG_DOC)
        self.write(LONG_DOC + LONG_DOC.replace('def f', 'def g'))
        self.assertEqual(len(prose.check(self.root)), 1)
        self.write(LONG_DOC.replace('def f', 'def g').replace('Two', 'Other'))
        self.assertIn(f'{AGENT}:2', prose.check(self.root)[0])

    def test_an_entry_for_less_prose_or_none_fails_and_names_the_command(self):
        for source in (LONG_DOC.replace('    Two.\n', ''), 'x = 1\n'):
            self.baselined(LONG_DOC)
            self.write(source)
            [said] = prose.check(self.root)
            self.assertIn(prose.COMMAND, said)


class Blame(Tree):
    def two(self, first, second):
        body = ''.join(''.join(f'    # {word}{n}\n' for n in range(lines)) + f'    x = {lines}\n'
                       for word, lines in (first, second))
        return f'def f():\n{body}'

    def test_the_comment_that_grew_is_named_and_not_the_one_reworded(self):
        for a, b, grown in ((3, 2, 3), (2, 3, 4), (3, 3, 4), (5, 2, 4)):
            for word in ('new', 'other', 'fresh', 'late'):
                self.baselined(self.two(('a', a), ('b', b)))
                self.write(self.two((word, a), ('b', grown)))
                [said] = prose.check(self.root)
                self.assertTrue(said.startswith(f'{AGENT}:{a + 3} '), said)
                self.assertIn(f'from {b} lines to {grown}', said)

    def test_the_first_comment_is_named_when_it_is_the_one_that_grew(self):
        self.baselined(self.two(('a', 2), ('b', 3)))
        self.write(self.two(('a', 3), ('new', 3)))
        [said] = prose.check(self.root)
        self.assertTrue(said.startswith(f'{AGENT}:2 '), said)

    def test_when_it_cannot_tell_it_names_the_function_and_lists_every_candidate(self):
        self.baselined(self.two(('a', 3), ('b', 1)))
        self.write(self.two(('new', 3), ('other', 2)))
        [said] = prose.check(self.root)
        self.assertIn('in f', said)
        self.assertIn('line 2 (3 lines)', said)
        self.assertIn('line 6 (2 lines)', said)

    def test_edits_that_all_fit_pass_in_any_order(self):
        self.baselined(self.two(('a', 2), ('b', 3)))
        self.write(self.two(('new', 3), ('other', 2)))
        self.assertEqual(prose.check(self.root), [])


class Unreadable(Tree):
    def refused(self, *words):
        for said in (prose.check(self.root), self.update()[1].splitlines()):
            self.assertEqual(len(said), 1)
            for word in words:
                self.assertIn(word, said[0])

    def test_a_syntax_error_is_one_line_with_its_place(self):
        self.write('x = 1\ny = )\n')
        self.refused(f'{AGENT}:2', 'cannot be parsed')

    def test_a_byte_order_mark_is_one_line(self):
        self.write('\ufeffx = 1\n')
        self.refused(AGENT, 'byte-order mark')

    def test_a_file_that_is_not_utf_8_is_one_line(self):
        self.write('')
        (self.root / AGENT).write_bytes(b'# \xff\n')
        self.refused(AGENT, 'UTF-8')

    def test_conflict_markers_in_the_baseline_are_one_line_and_stay_in_place(self):
        self.write('x = 1\n')
        self.write('<<<<<<< HEAD\n', prose.BASELINE)
        self.refused(f'{prose.BASELINE}:1', 'take either side')
        self.assertEqual((self.root / prose.BASELINE).read_text(), '<<<<<<< HEAD\n')


class Update(Tree):
    def test_it_lowers_and_drops_entries(self):
        self.baselined(LONG_DOC + '# a\n# b\n')
        self.write(LONG_DOC.replace('    Two.\n', ''))
        self.assertEqual(self.update()[0], 0)
        self.assertEqual(self.entries(), [(AGENT, 'f', 2)])
        self.assertEqual(prose.check(self.root), [])

    def test_it_never_adds_or_raises_one(self):
        self.baselined(LONG_DOC)
        before = self.entries()
        for source in (LONG_DOC + '# a\n# b\n', LONG_DOC.replace('Two.', 'Two.\n    More.')):
            self.write(source)
            code, said = self.update()
            self.assertEqual((code, self.entries()), (1, before))
            self.assertIn('docs/', said)

    def test_a_rename_with_an_edit_is_refused_and_says_to_rename_the_entry(self):
        self.baselined(LONG_DOC)
        self.write(LONG_DOC.replace('def f', 'def g').replace('Two', 'Other'))
        code, said = self.update()
        self.assertEqual(code, 1)
        self.assertIn('put the new path and name on that line', said)
        f = self.root / prose.BASELINE
        f.write_text(f.read_text().replace(' f ', ' g '))
        self.assertEqual(self.update(), (0, 'OK\n'))
        self.assertEqual(self.entries(), [(AGENT, 'g', 3)])

    def test_a_missing_baseline_allows_nothing(self):
        self.write(LONG_DOC)
        self.assertEqual(self.update()[0], 1)
        self.assertFalse((self.root / prose.BASELINE).exists())

    def test_a_hash_holds_no_digit_so_the_deny_scan_never_reads_one_as_an_account_id(self):
        self.write(''.join(f'# {n}\n# {n}\nx = 1\n' for n in range(300)))
        for b in prose.scan(self.root):
            self.assertRegex(b.text, r'\A[a-p]{12}\Z')

    def test_the_baseline_reads_back_as_written(self):
        self.baselined(LONG_DOC + '# a\n# b\n')
        self.assertEqual([b._replace(at=0) for b in prose.scan(self.root)], prose.load(self.root))


if __name__ == '__main__':
    unittest.main()
