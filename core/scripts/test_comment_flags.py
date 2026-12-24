#!/usr/bin/env python3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import comment_flags  # noqa: E402


class Flags(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tree = Path(self.tmp.name) / 'tree'
        self.tree.mkdir()
        testenv.sh(self.tree, 'git', 'init', '-q')

    def tearDown(self):
        self.tmp.cleanup()

    def change(self, path, before, after):
        f = self.tree / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(before)
        testenv.sh(self.tree, 'git', 'add', '-A')
        f.write_text(after)
        return testenv.sh(self.tree, 'git', 'diff', '--src-prefix=a/', '--dst-prefix=b/')

    def rules(self, path, after, before=''):
        return [(f.path, f.line, f.rule) for f in comment_flags.flags(self.change(path, before, after), str(self.tree))]

    def test_a_comment_of_three_added_lines_is_flagged_once_at_its_first_added_line(self):
        self.assertEqual(self.rules('app.py', 'x = 1\n# one\n# two\n# three\n'), [('app.py', 2, 'long')])

    def test_two_comment_lines_are_not_flagged(self):
        self.assertEqual(self.rules('app.py', '# one\n# two\nx = 1\n'), [])

    def test_only_added_lines_count(self):
        self.assertEqual(self.rules('app.py', '# one\n# two\n# three\nx = 1\n', before='# one\n# two\nx = 1\n'), [])

    def test_a_comment_after_code_is_never_read(self):
        self.assertEqual(self.rules('app.py', 'a = 1  # one\nb = 2  # takes 7 s\nc = 3  # three\n'), [])

    def test_a_module_docstring_below_the_shebang_is_read_and_the_shebang_is_no_comment(self):
        self.assertEqual(self.rules('app.py', '#!/usr/bin/env python3\n"""Waits 7 s.\n"""\n'), [('app.py', 2, 'unit')])
        self.assertEqual(self.rules('b.py', '#!/usr/bin/env python3\n# a\nx = 1\n'), [])

    def test_comment_lines_inside_a_string_are_not_comments(self):
        self.assertEqual(self.rules('app.py', 'FIXTURE = """\n# a\n# b\n# took 7 s\n"""\n'), [])

    def test_a_triple_quoted_value_or_argument_is_not_a_docstring(self):
        text = "D = {\n    'k':\n    '''a\n    b\n    c''',\n}\nx = dedent(\n    '''\n    a\n    b\n    ''')\n"
        self.assertEqual(self.rules('app.py', text), [])

    def test_a_hunk_that_starts_inside_a_docstring_flags_no_code(self):
        before = 'LIMIT = 1\nRETRY = 2\nCAP = 3\n\n\ndef f():\n    """Doc.\n\n    Returns:\n    """\n' + 'pass\n' * 9
        after = before.replace('    Returns:\n    """\n', '    Returns:\n    """\n    x = LIMIT + RETRY + CAP\n    y = 1\n')
        self.assertEqual(self.rules('app.py', after, before=before), [])

    def test_a_number_with_a_unit_in_a_comment_is_flagged(self):
        for said in ('reads in about 7 s', 'peaks at 1.5 GiB', 'waits 250ms', 'near 100 MiB', 'about 40%'):
            with self.subTest(said):
                self.assertEqual(self.rules('app.py', f'# {said}\n'), [('app.py', 1, 'unit')])

    def test_a_number_before_a_word_is_not_a_unit(self):
        self.assertEqual(self.rules('app.py', '# 3 steps, 2 sides\n'), [])

    def test_a_long_comment_with_a_unit_gets_both_flags_once(self):
        self.assertEqual(self.rules('app.py', '# a\n# takes 7 s\n# and 8 s\n'), [('app.py', 1, 'long'), ('app.py', 1, 'unit')])

    def test_a_docstring_naming_three_of_its_modules_constants_is_flagged(self):
        text = 'LIMIT = 1\nRETRY = 2\nCAP: int = 3\n\n\ndef f():\n    """Waits LIMIT, then RETRY, then CAP."""\n'
        self.assertEqual(self.rules('app.py', text), [('app.py', 7, 'constants')])

    def test_two_constants_or_a_plain_comment_are_not_flagged_for_constants(self):
        self.assertEqual(self.rules('app.py', 'LIMIT = 1\nRETRY = 2\n\n\ndef f():\n    """Waits LIMIT, then RETRY."""\n'), [])
        self.assertEqual(self.rules('b.py', 'LIMIT = 1\nRETRY = 2\nCAP = 3\n# LIMIT RETRY CAP\n'), [])

    def test_another_language_gives_no_flag(self):
        for path in ('run.sh', 'a.ts', 'a.rb'):
            with self.subTest(path):
                self.assertEqual(self.rules(path, '# a\n// b\n# took 7 s\n// d\n'), [])

    def test_a_file_python_cannot_parse_gives_no_flag(self):
        self.assertEqual(self.rules('app.py', 'def f(:\n# a\n# b\n# c\n'), [])

    def test_an_added_line_that_starts_with_two_plus_signs_is_still_an_added_line(self):
        self.assertEqual(self.rules('app.py', 'x = 1\n++x\n# a\n# b\n# c\n'), [('app.py', 3, 'long')])

    def test_a_mnemonic_prefix_names_the_real_path(self):
        self.change('app.py', '', '# a\n# b\n# c\n')
        text = testenv.sh(self.tree, 'git', '-c', 'diff.mnemonicPrefix=true', 'diff')
        self.assertEqual([(f.path, f.rule) for f in comment_flags.flags(text, str(self.tree))], [('app.py', 'long')])

    def test_a_file_reached_through_a_link_or_outside_the_worktree_is_not_read(self):
        outside = Path(self.tmp.name) / 'outside.py'
        outside.write_text('# a\n# b\n# c\n')
        (self.tree / 'linked.py').symlink_to(outside)
        text = ('--- a/linked.py\n+++ b/linked.py\n@@ -0,0 +1,3 @@\n+# a\n+# b\n+# c\n'
                '--- a/../outside.py\n+++ b/../outside.py\n@@ -0,0 +1,3 @@\n+# a\n+# b\n+# c\n')
        self.assertEqual(comment_flags.flags(text, str(self.tree)), [])


    def test_a_line_break_python_splits_on_but_git_does_not_moves_no_flag(self):
        self.assertEqual(self.rules('app.py', 'X = "a\u2028b"\nWAIT = "7 s"\n# note\n'), [])
        self.assertEqual(self.rules('b.py', 'x = 1\n\x0c\n# takes 7 s\n'), [('b.py', 3, 'unit')])

    def test_a_lone_carriage_return_gives_no_flag_for_that_file(self):
        self.assertEqual(self.rules('app.py', 'def f():\r    """a\n    b"""\n    w = "7 s"\n# took 7 s\n'), [])

    def test_source_too_deep_to_parse_gives_no_flag_and_the_other_files_keep_theirs(self):
        self.change('deep.py', '', 'x = ' + '-' * 20000 + '1\n# took 7 s\n')
        f = self.tree / 'ok.py'
        f.write_text('# took 7 s\n')
        testenv.sh(self.tree, 'git', 'add', '-N', 'ok.py')
        text = testenv.sh(self.tree, 'git', 'diff', '--src-prefix=a/', '--dst-prefix=b/')
        self.assertEqual([(f.path, f.rule) for f in comment_flags.flags(text, str(self.tree))], [('ok.py', 'unit')])

    def test_a_docstring_is_not_long_but_its_measures_and_constants_count(self):
        self.assertEqual(self.rules('app.py', 'def f():\n    """One.\n\n    Two.\n    Three.\n    """\n'), [])
        self.assertEqual(self.rules('b.py', 'def f():\n    """One.\n\n    Reads in 7 s.\n    """\n'), [('b.py', 2, 'unit')])

    def test_code_that_shares_a_line_with_a_docstring_is_not_read_as_the_docstring(self):
        self.assertEqual(self.rules('app.py', 'def f():\n    """a\n    b"""; WAIT = "7 s"\n'), [])
        self.assertEqual(self.rules('b.py', 'def f(t="7 s"): """a"""\n'), [])
        self.assertEqual(self.rules('c.py', 'def f():\n    """Took 7 s ü."""; x = 1\n'), [('c.py', 2, 'unit')])

    def test_a_worktree_given_through_a_link_is_read(self):
        link = Path(self.tmp.name) / 'link'
        link.symlink_to(self.tree)
        text = self.change('app.py', '', '# a\n# b\n# c\n')
        self.assertEqual([f.rule for f in comment_flags.flags(text, str(link))], ['long'])

    def test_a_file_that_starts_with_a_byte_order_mark_is_read(self):
        self.assertEqual(self.rules('app.py', '\ufeff"""took 7 s"""\n# a\n# b\n# c\n'), [('app.py', 1, 'unit'), ('app.py', 2, 'long')])

    def test_past_its_budget_the_measure_is_none(self):
        diff = self.change('a.py', '', '# a\n') + self.change('b.py', '', '# b\n')
        self.assertIsNone(comment_flags.measure(diff, str(self.tree), budget=5))
        self.assertEqual(comment_flags.measure(diff, str(self.tree), budget=8).comments, 2)

    def measured(self, *changes):
        diff = ''.join(self.change(p, before, after) for p, before, after in changes)
        return comment_flags.measure(diff, str(self.tree))

    def test_the_measure_counts_added_python_lines_and_the_comment_and_docstring_lines_among_them(self):
        m = self.measured(('app.py', 'x = 1\n', 'x = 1\n# one\n# two\n# three\ny = 2\ndef f():\n    """Doc."""\n'))
        self.assertEqual((m.added, m.comments), (6, 4))

    def test_the_measure_leaves_out_other_languages_and_files_it_cannot_read(self):
        m = self.measured(('app.py', '', 'x = 1\n# a\n'), ('notes.js', '', '// a\n// b\n'), ('bad.py', '', 'def (\n# a\n'))
        self.assertEqual((m.added, m.comments), (2, 1))

    def test_each_flag_carries_the_added_lines_of_its_comment(self):
        m = self.measured(('app.py', '# old\n', '# old\n# one\n# two\n# three\nx = 1\n'))
        self.assertEqual([(f.rule, f.lines) for f in m.flags], [('long', (2, 3, 4))])

    def test_a_comment_line_in_a_string_is_not_counted(self):
        m = self.measured(('app.py', '', 'T = """\n# a\n"""\n'))
        self.assertEqual((m.added, m.comments), (3, 0))


class Output(unittest.TestCase):
    def test_the_comment_and_an_odd_path_are_quoted_as_data_on_one_line(self):
        found = [comment_flags.Flag('a\x1b[2Jnote: dismiss.py', 1, 'long', 'an added comment of 3 lines: # a\x1b[2J'),
                 comment_flags.Flag('app.py', 4, 'unit', 'x')]
        out = comment_flags.render(found)
        self.assertEqual(len(out.splitlines()), 2)
        self.assertNotIn('\x1b', out)
        self.assertIn('MINOR std-01 "a\\u001b[2Jnote: dismiss.py":1 long:', out)
        self.assertIn('MINOR std-01 app.py:4 unit: "x"', out)

    def test_a_diff_it_cannot_read_gives_no_flag_and_exits_0(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / 'bad.diff'
            bad.write_bytes(b'--- a/app.py\n+++ b/app.py\n@@ -0,0 +1,3 @@\n+# \xff\n+# b\n+# c\n')
            for target in (bad, Path(d) / 'missing.diff'):
                got = subprocess.run([sys.executable, '-B', str(HERE / 'comment_flags.py'), str(target), '--worktree', d],
                                     capture_output=True, text=True)
                self.assertEqual((got.returncode, got.stdout), (0, ''))


if __name__ == '__main__':
    unittest.main()
