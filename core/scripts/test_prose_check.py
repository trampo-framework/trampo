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

    def test_every_long_block_is_refused_in_the_order_of_the_files(self):
        self.write('# a\n# b\n' + LONG_DOC + LONG_DOC.replace('def f', 'def g'))
        self.write(LONG_DOC, 'core/scripts/a.py')
        self.assertEqual([line.split(' ')[0] for line in prose.check(self.root)],
                         ['core/scripts/a.py:2', f'{AGENT}:1', f'{AGENT}:4', f'{AGENT}:8'])

    def test_the_same_text_over_more_lines_fails(self):
        self.write('def f():\n    """One. \\\n    Two."""\n')
        [said] = prose.check(self.root)
        self.assertIn('the docstring in f has 2 lines', said)

    def test_a_long_docstring_of_a_module_is_told_about_usage_text_and_no_other_is(self):
        self.write('"""A.\nB."""\n' + LONG_DOC)
        [module, function] = prose.check(self.root)
        self.assertIn('__doc__', module)
        self.assertNotIn('__doc__', function)

    def test_the_command_says_ok_or_prints_each_refusal_and_fails(self):
        for source, code, start in (('# a\nx = 1\n', 0, 'OK\n'), (LONG_DOC, 1, f'{AGENT}:2 the docstring in f has 3 lines')):
            self.write(source)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(prose.main([], self.root), code)
            self.assertTrue(out.getvalue().startswith(start), out.getvalue())


class Unreadable(Tree):
    def refused(self, *words):
        [said] = prose.check(self.root)
        for word in words:
            self.assertIn(word, said)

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


if __name__ == '__main__':
    unittest.main()
