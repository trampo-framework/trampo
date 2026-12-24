import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402, F401

SPEC = importlib.util.spec_from_file_location('same_program', HERE.parents[1] / 'scripts' / 'same_program.py')
same = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(same)

SCRIPT = '''#!/usr/bin/env python3
"""About this file."""
import os  # noqa: F401


def f(a, b=1):
    """Add them."""
    # they are numbers
    print('adding')
    return f'{a + b} in all'


class Odd(Exception):
    """Nothing fits."""
'''
HELP = '"""Usage: x.py FILE"""\nprint(__doc__)\n\n\ndef f():\n    """Do it."""\n    return 1\n'


class Pair(unittest.TestCase):
    def same(self, old, new):
        self.assertEqual(same.differences(old.encode(), new.encode()), [])

    def differs(self, old, new, *words):
        self.assertNotEqual(old, new)
        said = ' '.join(same.differences(old.encode(), new.encode()))
        self.assertTrue(said)
        for word in words:
            self.assertIn(word, said)

    def edit(self, was, now, *words):
        self.assertIn(was, SCRIPT)
        self.differs(SCRIPT, SCRIPT.replace(was, now), *words)


class Prose(Pair):
    def test_docstrings_and_comments_may_go(self):
        bare = SCRIPT.replace('"""About this file."""\n', '').replace('    """Add them."""\n    # they are numbers\n', '')
        self.same(SCRIPT, bare)

    def test_pass_may_replace_a_docstring_that_was_the_whole_body(self):
        self.same(SCRIPT, SCRIPT.replace('"""Nothing fits."""', 'pass'))

    def test_a_docstring_may_become_a_comment(self):
        self.same(SCRIPT, SCRIPT.replace('"""Add them."""', '# floats are refused upstream'))


class Program(Pair):
    def test_a_changed_operator_fails(self):
        self.edit('a + b', 'a - b', 'program')

    def test_a_changed_string_that_is_no_docstring_fails(self):
        self.edit("'adding'", "'summing'", 'program')

    def test_a_comment_inside_a_program_held_in_a_string_is_code(self):
        hook = 'HOOK = """#!/bin/sh\n# why\nexit 0\n"""\n'
        self.differs(hook, hook.replace('# why\n', ''), 'program')

    def test_a_changed_f_string_fails(self):
        self.edit(' in all', ' in sum', 'program')

    def test_an_async_function_is_compared_like_any_other(self):
        source = 'async def f():\n    """Do it."""\n    return 1\n'
        self.same(source, source.replace('    """Do it."""\n', ''))
        self.differs(source, source.replace('return 1', 'return 2'), 'program')

    def test_a_dropped_statement_fails(self):
        self.edit("    print('adding')\n", '', 'program')

    def test_a_changed_default_fails(self):
        self.edit('b=1', 'b=True', 'program')

    def test_statements_in_another_order_fail(self):
        self.differs('a = 1\nb = 2\n', 'b = 2\na = 1\n', 'program')

    def test_a_second_string_is_not_a_docstring(self):
        self.differs('"""One."""\n"""Two."""\nx = 1\n', '"""One."""\nx = 1\n', 'program')

    def test_a_file_that_cannot_be_parsed_fails(self):
        self.differs(SCRIPT, 'def f(:\n', 'parsed')


class Help(Pair):
    def test_an_edited_help_text_fails(self):
        self.differs(HELP, HELP.replace('FILE', 'PATH'), 'help')

    def test_help_text_that_differs_only_in_its_spaces_fails(self):
        indented = HELP.replace('FILE', 'FILE\n    --all')
        self.differs(indented, indented.replace('    --all', '  --all'), 'help')

    def test_a_help_text_that_moved_to_another_function_fails(self):
        bodies = ('    """Do it."""\n    return 1\n', '    return 1\n')
        source = 'def f():\n{}\n\ndef g():\n{}\n\nprint(f.__doc__)\n'
        self.differs(source.format(*bodies), source.format(*reversed(bodies)), 'help')

    def test_a_deleted_help_text_fails(self):
        self.differs(HELP, HELP.replace('"""Usage: x.py FILE"""\n', ''), 'help')

    def test_the_other_docstrings_of_that_module_may_go(self):
        self.same(HELP, HELP.replace('    """Do it."""\n', ''))

    def test_a_command_called_help_reaches_no_docstring(self):
        source = 'def f(verb):\n    """Do it."""\n    return verb == \'help\'\n'
        self.same(source, source.replace('    """Do it."""\n', ''))

    def test_every_docstring_counts_where_one_is_reached_through_an_object(self):
        for use in ('f.__doc__', "getattr(f, '__doc__')", 'inspect.getdoc(f)', 'help(f)'):
            source = f'def f():\n    """Do it."""\n    return 1\n\n\nprint({use})\n'
            with self.subTest(use):
                self.differs(source, source.replace('    """Do it."""\n', ''), 'help')


class Markers(Pair):
    def test_a_lost_marker_fails_and_is_named(self):
        for line, marker in (('import os  # noqa: F401', 'noqa: F401'), ('x = []  # type: ignore', 'type: ignore'),
                             ('x = 1  # pragma: no cover', 'pragma: no cover'), ('x = 1  # NOQA', 'NOQA'),
                             ('x = 1  # ruff: noqa', 'ruff: noqa'), ('# fmt: off', 'fmt: off'), ('x = 1  # nosec B101', 'nosec'),
                             ('x = 1  # pylint: disable=all', 'pylint: disable=all'), ('# -*- coding: utf-8 -*-', 'coding: utf-8')):
            with self.subTest(marker):
                self.differs(f'{line}\n', line.split('#')[0].rstrip() + '\n', marker)

    def test_an_added_marker_fails_and_is_named(self):
        self.differs('x = 1\n', 'x = 1  # noqa\n', 'added', 'noqa')

    def test_one_of_two_equal_markers_lost_fails(self):
        self.differs('# fmt: off\nx = 1\n# fmt: off\n', '# fmt: off\nx = 1\n', 'lost', 'fmt: off')

    def test_a_marker_moved_to_another_line_fails(self):
        self.differs('import os  # noqa\nimport re\n', 'import os\nimport re  # noqa\n', 'noqa')

    def test_the_words_after_a_marker_may_go(self):
        self.same('import os  # noqa: E402 the path is set above\n', 'import os  # noqa: E402\n')

    def test_prose_that_only_mentions_a_marker_may_go(self):
        self.same('x = 1  # the type: a number\n', 'x = 1\n')

    def test_a_lost_shebang_fails(self):
        self.edit('#!/usr/bin/env python3\n', '', 'shebang')


class Tree(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.git('init', '-q', '-b', 'main')
        self.write('a.py', SCRIPT)
        self.commit()
        self.git('switch', '-q', '-c', 'work')

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.root), *args], check=True, capture_output=True)

    def write(self, path, text):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def commit(self):
        self.git('add', '-A')
        self.git('-c', 'user.name=t', '-c', 'user.email=t', 'commit', '-q', '-m', 'x')

    def check(self):
        return same.check(self.root, 'main')

    def fails(self, *words):
        problems = self.check()[2]
        self.assertEqual(len(problems), 1, problems)
        for word in words:
            self.assertIn(word, problems[0])

    def test_a_changed_file_is_compared_whether_committed_or_not(self):
        self.write('a.py', SCRIPT.replace('    """Add them."""\n', ''))
        self.assertEqual(self.check(), (['a.py'], [], []))
        self.write('a.py', SCRIPT.replace('a + b', 'a - b'))
        self.fails('a.py', 'program')
        self.commit()
        self.fails('a.py', 'program')

    def test_an_added_deleted_or_renamed_file_fails(self):
        self.write('b.py', 'x = 1\n')
        self.fails('b.py', 'added')
        self.commit()
        self.fails('b.py', 'added')
        (self.root / 'a.py').rename(self.root / 'b.py')
        self.commit()
        self.assertEqual(len(self.check()[2]), 2)

    def test_a_file_that_is_not_python_is_listed(self):
        self.write('b.sh', 'exit 0\n')
        self.assertEqual(self.check(), ([], ['b.sh'], []))

    def test_a_python_file_is_known_by_its_shebang_too(self):
        self.git('switch', '-q', 'main')
        self.write('tool', SCRIPT)
        self.commit()
        self.git('switch', '-q', '-C', 'work')
        self.write('tool', SCRIPT.replace('    """Add them."""\n', ''))
        self.assertEqual(self.check(), (['tool'], [], []))
        self.write('tool', SCRIPT.replace('a + b', 'a - b'))
        self.fails('tool', 'program')
        self.write('tool', SCRIPT.replace('#!/usr/bin/env python3\n', ''))
        self.fails('tool', 'shebang')
        (self.root / 'tool').unlink()
        self.fails('tool', 'deleted')
        self.commit()
        self.write('other', SCRIPT)
        self.assertEqual(len(self.check()[2]), 2)

    def test_a_lost_file_mode_fails(self):
        (self.root / 'a.py').chmod(0o755)
        self.fails('a.py', 'mode')

    def test_only_the_proof_script_and_its_test_may_be_added(self):
        for path in ('scripts/same_program.py', 'core/scripts/test_same_program.py'):
            self.write(path, 'x = 1\n')
        self.assertEqual(self.check()[2], [])
        for path in ('scripts/same.py', 'core/scripts/test_same.py', 'same_program.py'):
            self.write(path, 'x = 1\n')
        self.assertEqual(len(self.check()[2]), 3)

    def test_the_command_exits_1_on_a_problem_and_0_without(self):
        with mock.patch.object(same, 'ROOT', self.root), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(same.main(['main']), 0)
            self.write('a.py', SCRIPT.replace('a + b', 'a - b'))
            self.assertEqual(same.main(['main']), 1)
        self.assertIn('a.py is not the same program', out.getvalue())

    def test_a_change_on_the_base_after_the_branch_left_it_is_not_this_branch(self):
        self.git('switch', '-q', 'main')
        self.write('a.py', 'x = 1\n')
        self.commit()
        self.git('switch', '-q', 'work')
        self.assertEqual(self.check(), ([], [], []))


if __name__ == '__main__':
    unittest.main()
