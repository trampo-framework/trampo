#!/usr/bin/env python3
import ast
import contextlib
import importlib.util
import io
import itertools
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402

SCRIPT = HERE.parent.parent / 'scripts/test.py'
spec = importlib.util.spec_from_file_location('suite_runner', SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

TWO = 'import unittest\n\n\nclass One(unittest.TestCase):\n    def test_a(self):\n        pass\n\n    def test_b(self):\n        {}\n'


def world(rnd, classes):
    return {f'test_m{c % 7}.C{c}': {f'test_m{c % 7}.C{c}.test_{t}' for t in range(rnd.randint(1, 40))} for c in range(classes)}


class Outcome(unittest.TestCase):
    def test_a_passing_file_reports_its_count(self):
        self.assertEqual(runner.outcome(0, '....\n----\nRan 4 tests in 0.1s\n\nOK\n'), (True, 4))
        self.assertEqual(runner.outcome(0, 'Ran 3 tests in 1s\n\nOK (skipped=1)\n'), (True, 3))

    def test_a_failure_an_error_or_a_crash_before_the_count_fails(self):
        self.assertEqual(runner.outcome(1, 'Ran 4 tests in 0.1s\n\nFAILED (failures=1)\n'), (False, 4))
        self.assertEqual(runner.outcome(1, 'ImportError: no module named x\n'), (False, 0))
        self.assertEqual(runner.outcome(0, 'Ran 0 tests in 0.0s\n\nNO TESTS RAN\n'), (False, 0))


class Files(unittest.TestCase):
    def test_every_suite_file_is_found_and_the_largest_starts_first(self):
        found = runner.suite_files()
        self.assertIn('test_suite_runner', [f.stem for f in found])
        self.assertEqual(len(found), len(list(runner.SUITES.glob('test_*.py'))))
        sizes = [f.stat().st_size for f in found]
        self.assertEqual(sizes, sorted(sizes, reverse=True))

    def test_each_class_is_a_unit_with_its_count_and_the_largest_runs_first(self):
        found = runner.units(runner.collected([runner.SUITES / 'test_suite_runner.py']), {})
        counts = {u.label: len(u.ids) for u in found}
        self.assertEqual((counts['test_suite_runner.Outcome'], counts['test_suite_runner.Files']), (2, 2))
        self.assertEqual({u.names for u in found}, {(label,) for label in counts})
        counts = [len(u.ids) for u in runner.units(runner.collected(runner.suite_files(['test_shellread'])), {})]
        self.assertEqual(counts, sorted(counts, reverse=True))


def not_the_same_everywhere(source):
    found, tree = [], ast.parse(source)

    def look(body, held):
        for n in body:
            if isinstance(n, ast.ClassDef):
                found.extend([f'class {n.name}'] if held else [])
                look(n.body, held)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.extend([n.name] if held and n.name.startswith('test') else [])
            elif isinstance(n, (ast.If, ast.Try, ast.TryStar, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Match)):
                parts = [n, *getattr(n, 'handlers', ()), *getattr(n, 'cases', ())]
                look([x for p in parts for name in ('body', 'orelse', 'finalbody') for x in getattr(p, name, ())], True)

    look(tree.body, False)
    for n in ast.walk(tree):
        names = [getattr(n, 'name', None), getattr(n, 'asname', None), n.id if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) else None]
        found.extend(['load_tests'] if 'load_tests' in names else [])
        if isinstance(n, ast.Call) and getattr(n.func, 'id', '') == 'setattr' and len(n.args) > 1:
            name = n.args[1].values[0] if isinstance(n.args[1], ast.JoinedStr) and n.args[1].values else n.args[1]
            text = name.left if isinstance(name, ast.BinOp) else name
            found.extend(['setattr'] if str(getattr(text, 'value', '')).startswith('test') else [])
    return found


class SameListEverywhere(unittest.TestCase):
    TEST = 'def test_x(self):\n    pass\n'

    def test_no_suite_defines_a_test_that_only_some_machines_find(self):
        for f in runner.suite_files():
            with self.subTest(f.name):
                self.assertEqual(not_the_same_everywhere(f.read_text(encoding='utf-8')), [])

    def test_a_test_defined_on_a_condition_or_by_a_call_is_found(self):
        indented = lambda text: ''.join(f'    {line}\n' for line in text.splitlines())
        one = 'class A(Case):\n' + indented(self.TEST)
        for head, tail in (('if x:', ''), ('if y:\n    pass\nelse:', ''), ('try:', 'except E:\n    pass\n'), ('try:\n    pass\nexcept E:', ''),
                           ('try:\n    pass\nfinally:', ''), ('for x in y:', ''), ('while x:', ''), ('with x:', '')):
            for body in (one, self.TEST):
                placed = f'{head}\n{indented(body)}{tail}'
                with self.subTest(placed):
                    self.assertTrue(not_the_same_everywhere('class B(Case):\n' + indented(placed)))
            self.assertTrue(not_the_same_everywhere(f'{head}\n{indented(one)}{tail}'))
        for text in ('def load_tests(a, b, c):\n    pass\n', 'load_tests = f\n', 'from x import load_tests\n', 'from x import y as load_tests\n',
                     'setattr(A, "test_x", f)\n', 'for n in x:\n    setattr(A, f"test_{n}", f)\n', 'setattr(A, "test_" + n, f)\n'):
            with self.subTest(text):
                self.assertTrue(not_the_same_everywhere(text))

    def test_a_plain_suite_and_a_condition_inside_a_test_are_fine(self):
        text = ('class A(Case):\n    def test_x(self):\n        with x:\n            class B:\n                pass\n            setattr(a, "name", 1)\n'
                'if __name__ == "__main__":\n    unittest.main()\n')
        self.assertEqual(not_the_same_everywhere(text), [])


class Shares(unittest.TestCase):
    ODD = (None, 0, -3, 'x', True, float('nan'), float('inf'), [], 1e9, 1e-9)

    def test_the_parts_together_hold_every_test_once_whatever_the_weights_say(self):
        rnd = random.Random(1)
        for n, classes in itertools.product((1, 2, 3, 8, 9, 20), (1, 8, 200)):
            tests = world(rnd, classes)
            for times in ({}, None, [], dict.fromkeys(tests, 5), {c: rnd.random() * 130 for c in tests},
                          {c: rnd.choice(self.ODD) for c in tests}, {'test_gone.Class': 90}):
                with self.subTest(n=n, classes=classes, times=str(times)[:30]):
                    whole = runner.units(tests, times)
                    ran = [i for p in range(1, n + 1) for u in runner.share(whole, p, n) for i in u.ids]
                    self.assertEqual(sorted(ran), sorted(set().union(*tests.values())))

    def test_the_order_the_classes_are_found_in_changes_no_part(self):
        tests = world(random.Random(2), 60)
        turned = {c: tests[c] for c in reversed(tests)}
        self.assertEqual(*([runner.share(runner.units(t, {'test_m0.C0': 70}), p, 5) for p in range(1, 6)] for t in (tests, turned)))

    def test_what_a_process_is_told_to_run_is_what_it_is_counted_for(self):
        tests = {'test_m.Slow': {f'test_m.Slow.test_{n}' for n in range(5)}, 'test_m.Quick': {'test_m.Quick.test_x'}}
        got = {u.label: (u.names, u.ids) for u in runner.units(tests, {'test_m.Slow': 2 * runner.LONGEST})}
        self.assertEqual(got.pop('test_m.Quick'), (('test_m.Quick',), ('test_m.Quick.test_x',)))
        self.assertEqual(sorted(got), ['test_m.Slow [1/2]', 'test_m.Slow [2/2]'])
        self.assertTrue(all(names == ids for names, ids in got.values()))

    def test_only_a_part_that_exists_can_be_asked_for(self):
        self.assertEqual(runner.part('9/9'), (9, 9))
        for wrong in ('0/9', '10/9', '1', '/9', '1/0', '-1/9', '1/9/9', ''):
            with self.subTest(wrong), self.assertRaises(runner.argparse.ArgumentTypeError):
                runner.part(wrong)

    def test_the_seconds_are_the_middle_of_the_logs_and_a_split_class_is_added_up(self):
        logs = [f'job\tstep\t2026 ok   test_a.One [{n}/2]: 3 tests, {s}s\n' for n, s in ((1, 10), (2, 11.5))]
        self.assertEqual(runner.learned([''.join(logs), 'ok   test_a.One: 6 tests, 30s\nok   test_a.Two: 1 tests, 0.4s\n']), {'test_a.One': 25.8})


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.suites = Path(self.tmp.name)
        for name, value in (('SUITES', self.suites), ('TIMES', self.suites / 'times.json')):
            self.enterContext(mock.patch.object(runner, name, value))
        self.enterContext(mock.patch.object(runner.signal, 'signal'))
        self.enterContext(mock.patch.object(sys, 'path', list(sys.path)))

    def suite(self, name, text):
        (self.suites / f'{name}.py').write_text(text)
        self.addCleanup(sys.modules.pop, name, None)

    def said(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = runner.main(['-j', '1', *args])
        return code, out.getvalue()

    def test_a_run_that_passes_says_how_many_of_all_tests_it_ran(self):
        self.suite('test_zz_good', TWO.format('pass'))
        code, said = self.said()
        self.assertEqual((code, 'Ran 2 of the 2 tests it was given, of 2 in all' in said), (0, True), said)

    def test_a_test_that_was_skipped_is_counted_on_the_line_of_its_class(self):
        self.suite('test_zz_skips', TWO.format('self.skipTest("no tags")'))
        code, said = self.said()
        self.assertEqual(code, 0, said)
        self.assertRegex(said, r'(?m)^ok  .*: 2 tests, [0-9.]+s, 1 skipped$')

    def test_a_class_that_fails_crashes_or_does_not_load_fails_the_run(self):
        for n, what in enumerate(('self.fail()', 'import os; os._exit(0)', '(')):
            with self.subTest(what):
                self.suite('test_zz_bad', TWO.format(what))
                self.suite('test_zz_good', TWO.format('pass'))
                code, said = self.said()
                self.assertEqual((code, 'ok   test_zz_good.One: 2 tests' in said, 'FAIL test_zz_bad' in said), (1, True, True), said)
                (self.suites / 'test_zz_bad.py').unlink()
                sys.modules.pop('test_zz_bad', None)

    def test_a_suite_that_ends_the_process_at_its_import_fails_the_run_and_the_part_that_holds_it(self):
        self.suite('test_zz_ends', 'import sys\nsys.exit(0)\n')
        self.suite('test_zz_good', TWO.format('pass'))
        self.assertEqual(self.ended(), (1, True, True))
        self.assertEqual(sorted(self.ended('--part', f'{n}/2') for n in (1, 2)), [(0, False, True), (1, True, False)])

    def ended(self, *args):
        sys.modules.pop('test_zz_good', None)
        try:
            code, said = self.said(*args)
        except SystemExit as e:
            self.fail(f'the run ended with {e.code}')
        return code, 'FAIL test_zz_ends: 0 tests' in said, 'ok   test_zz_good.One: 2 tests' in said

    def test_a_class_that_runs_another_number_of_tests_than_it_was_given_fails_the_run(self):
        self.suite('test_zz_less', TWO.format('pass') + f'\n\nimport os\nif os.getpid() != {os.getpid()}:\n    del One.test_b\n')
        code, said = self.said()
        self.assertEqual((code, '1 of 2 tests ran' in said), (1, True), said)

    def test_a_part_that_holds_no_test_fails(self):
        self.suite('test_zz_good', TWO.format('pass'))
        self.assertEqual([self.said('--part', f'{n}/2')[0] for n in (1, 2)], [0, 1])


class StandIns(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        shared = self.top / 'shared'
        shared.mkdir()
        patch = mock.patch.object(testenv, 'SHARED', str(shared))
        patch.start()
        self.addCleanup(patch.stop)

    def said(self, f, *args):
        return subprocess.run([str(f), *args], capture_output=True, text=True, check=True).stdout

    def test_two_programs_are_one_file_and_each_does_its_own(self):
        one = testenv.program(self.top / 'one/ask', 'echo "one $1 $#"')
        two = testenv.program(self.top / 'two/ask', 'echo "two $0"')
        self.assertTrue(one.samefile(two))
        self.assertEqual((self.said(one, 'a b', 'c'), self.said(two)), ('one a b 2\n', f'two {two}\n'))
        testenv.program(one, 'exit 0')
        self.assertEqual((self.said(one), self.said(two)), ('', f'two {two}\n'))

    def test_a_program_that_was_there_is_replaced_and_its_other_names_keep_their_text(self):
        mine, other = self.top / 'ask', self.top / 'other'
        mine.write_text('theirs')
        os.link(mine, other)
        self.assertEqual(self.said(testenv.program(mine, 'echo new')), 'new\n')
        self.assertEqual(other.read_text(), 'theirs')

    @unittest.skipUnless(os.geteuid(), 'the superuser may write anywhere')
    def test_a_test_cannot_write_through_its_program_into_that_of_another(self):
        one = testenv.program(self.top / 'one', 'exit 0')
        with self.assertRaises(PermissionError):
            one.write_text('#!/bin/sh\n')

    def test_a_shared_file_that_was_changed_is_refused(self):
        one = testenv.program(self.top / 'one', 'exit 0')
        for spoil, mend in ((lambda: one.chmod(0o755), lambda: one.chmod(0o555)),
                            (lambda: (one.chmod(0o755), one.write_text('x'), one.chmod(0o555)), lambda: None)):
            spoil()
            with self.assertRaisesRegex(AssertionError, 'changed the shared launcher'):
                testenv.program(self.top / 'two', 'exit 0')
            mend()

    def test_the_processes_of_one_run_share_the_file_and_two_runs_do_not(self):
        suite = ('import os\nimport sys\nimport unittest\nsys.path.insert(0, {here!r})\nimport testenv\n\n\n'
                 'def note(name):\n    f = testenv.program(os.path.join({top!r}, name + str(os.getpid())), "exit 0")\n'
                 '    with open({top!r} + "/inodes", "a") as out:\n        out.write(str(f.stat().st_ino) + " ")\n\n\n'
                 'class A(unittest.TestCase):\n    def test_a(self):\n        note("a")\n\n\n'
                 'class B(unittest.TestCase):\n    def test_b(self):\n        note("b")\n').format(here=str(HERE), top=str(self.top))
        suites = self.top / 'suites'
        suites.mkdir()
        (suites / 'test_shared_x.py').write_text(suite)
        self.enterContext(mock.patch.object(runner.signal, 'signal'))
        self.addCleanup(sys.modules.pop, 'test_shared_x', None)
        for _ in range(2):
            with mock.patch.object(runner, 'SUITES', suites), contextlib.redirect_stdout(io.StringIO()) as out, \
                    mock.patch.object(sys, 'path', list(sys.path)):
                self.assertEqual(runner.main(['-j', '2']), 0, out.getvalue())
        made = (self.top / 'inodes').read_text().split()
        self.assertEqual((made[0] == made[1], made[2] == made[3], made[0] == made[2]), (True, True, False))


class Copies(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top, self.built = Path(tmp.name), 0
        self.enterContext(mock.patch.object(testenv, 'STARTS', {}))

    def build(self, top):
        self.built += 1
        ws = testenv.workspace(top / 'ws')
        (ws / 'notes.md').write_text('one\n')
        testenv.sh(ws, 'git', 'add', '-A')
        testenv.sh(ws, 'git', 'commit', '-q', '-m', 'start')
        testenv.sh(top, 'git', 'clone', '-q', '--bare', str(ws), str(top / 'origin.git'))
        testenv.sh(ws, 'git', 'remote', 'add', 'origin', str(top / 'origin.git'))
        testenv.sh(ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(top / 'side'))
        (top / 'where').write_text(f'{top}\n{top.resolve()}\n')
        return str((top / 'side').resolve())

    def copy(self, name):
        self.said = testenv.copied(self.top / name, 'made up', self.build)
        return self.top / name

    def test_it_is_built_once_and_each_copy_names_only_itself(self):
        one, two = self.copy('one'), self.copy("the team's $HOME (1) ")
        self.assertEqual((self.built, self.said), (1, str((two / 'side').resolve())))
        for top in (one, two):
            self.assertEqual((top / 'where').read_text(), f'{top}\n{top.resolve()}\n')
            self.assertEqual(testenv.sh(top / 'ws', 'git', 'remote', 'get-url', 'origin'), str(top / 'origin.git'))
            listed = testenv.sh(top / 'ws', 'git', 'worktree', 'list', '--porcelain')
            self.assertEqual(re.findall('^worktree (.+)$', listed, re.M), [str((top / n).resolve()) for n in ('ws', 'side')])
            self.assertEqual(testenv.sh(top / 'side', 'git', 'rev-parse', '--path-format=absolute', '--git-common-dir'), str((top / 'ws/.git').resolve()))

    def test_what_one_copy_does_reaches_no_other(self):
        one, two = self.copy('one'), self.copy('two')
        for n, tree in enumerate(('ws', 'side')):
            (one / tree / 'notes.md').write_text(f'{n}\n')
            testenv.sh(one / tree, 'git', 'commit', '-qam', f'mine {n}')
        testenv.sh(one / 'ws', 'git', 'push', '-q', 'origin', 'main', 'side')
        for top in (two, self.copy('three')):
            self.assertEqual(testenv.sh(top / 'origin.git', 'git', 'log', '--all', '--format=%s'), 'start')
            self.assertEqual((top / 'ws/notes.md').read_text() + (top / 'side/notes.md').read_text(), 'one\none\n')

    def test_git_sees_a_copy_as_unchanged_also_where_it_may_not_refresh(self):
        top = self.copy('one')
        for tree in ('ws', 'side'):
            self.assertEqual(testenv.sh(top / tree, 'git', 'diff-files', '--name-only'), '')

    def test_a_start_with_its_path_in_a_commit_is_refused(self):
        def build(top):
            self.build(top)
            testenv.sh(top / 'side', 'git', 'commit', '-q', '--allow-empty', '-m', f'made in {top}')
        with self.assertRaisesRegex(AssertionError, 'a commit names the folder'):
            testenv.copied(self.top / 'one', 'other', build)


class Bytecode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name)
        self.source = self.top / 'held.py'
        self.source.write_text('SAYS = 1\n')

    def imported(self, *options):
        return testenv.sh(self.top, sys.executable, '-B', *options, '-c', f'import sys; sys.path.insert(0, {str(self.top)!r}); import held; print(held.SAYS)')

    def test_a_changed_source_is_never_read_stale_even_with_the_same_size_and_time(self):
        with runner.bytecode(self.top):
            self.assertTrue(list((self.top / '__pycache__').glob('held.*.pyc')))
            stamp = self.source.stat()
            self.source.write_text('SAYS = 2\n')
            os.utime(self.source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertEqual((self.imported(), self.imported('-I')), ('2', '2'))

    def test_the_run_reads_the_bytecode_when_the_source_is_the_same(self):
        with runner.bytecode(self.top):
            said = subprocess.run([sys.executable, '-B', '-v', '-c', 'import held'], cwd=self.top, capture_output=True, text=True).stderr
            self.assertRegex(said, r'code object from .*__pycache__.*held')

    def test_nothing_is_left_behind_also_after_an_error_or_a_stop(self):
        for stop in (None, KeyboardInterrupt, SystemExit):
            with self.subTest(stop), contextlib.suppress(KeyboardInterrupt, SystemExit), runner.bytecode(self.top):
                if stop:
                    raise stop
            self.assertEqual([f.name for f in self.top.iterdir()], ['held.py'])

    def test_another_run_that_removes_the_folder_first_is_no_fault(self):
        def after_the_other(real):
            def call(path, *args):
                with contextlib.suppress(OSError):
                    os.rmdir(self.top / '__pycache__')
                return real(path, *args)
            return call
        for name in ('iterdir', 'rmdir'):
            with self.subTest(name), mock.patch.object(Path, name, after_the_other(getattr(Path, name))):
                with runner.bytecode(self.top):
                    pass
        self.assertFalse((self.top / '__pycache__').exists())

    def test_bytecode_that_was_there_stays(self):
        kept = self.top / '__pycache__' / 'other.pyc'
        kept.parent.mkdir()
        kept.write_bytes(b'x')
        with runner.bytecode(self.top):
            pass
        self.assertEqual(list(kept.parent.iterdir()), [kept])

    def test_a_folder_that_cannot_be_written_to_stops_nothing(self):
        with mock.patch.object(runner.py_compile, 'compile', side_effect=PermissionError), runner.bytecode(self.top):
            self.assertEqual(self.imported(), '1')


if __name__ == '__main__':
    unittest.main()
