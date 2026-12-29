import contextlib
import importlib.util
import io
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402

SCRIPTS = HERE.parents[1] / 'scripts'
sys.path.append(str(SCRIPTS))
import linux  # noqa: E402

spec = importlib.util.spec_from_file_location('suite_runner_linux', SCRIPTS / 'test.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

DOCKER = '''printf '%s\\n' "$*" >> "{top}/calls"
case "$1" in
  version) exit ${{NO_ANSWER:-0}};;
  image) [ -e "{top}/built-$3" ];;
  build) cat > "{top}/dockerfile"; [ -z "$NO_BUILD" ] || exit 1; : > "{top}/built-$3";;
  run) printf '%s\\n' "$@" > "{top}/run"; tr '\\0' '\\n' > "{top}/files"; [ -z "$STOPS" ] || {{ kill -$STOPS $PPID; sleep 5; }}; cat "{top}/says"; exit $(cat "{top}/code");;
  rm) echo "Error: No such container" >&2; exit 1;;
esac'''
TIMED = '''import time
import unittest

LIMIT = 2


class A(unittest.TestCase):
    def test_ends_in_time(self):
        self.assertLess(time.monotonic(), 2)

    def test_uses_little_of_the_processor(self):
        self.assertLess(time.process_time(), 2)

    def test_answers(self):
        self.assertEqual(1, 2)

    def test_calls_a_helper_that_measures(self):
        self.within(3)

    def within(self, n):
        self.assertLess(time.perf_counter(), n)
'''


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(os.path.realpath(tmp.name))
        self.root = self.top / 'tree with space'
        testenv.program(self.top / 'bin/docker', DOCKER.format(top=self.top))
        (self.root / 'core/scripts').mkdir(parents=True)
        (self.root / 'scripts').mkdir()
        (self.root / 'scripts/linux.Dockerfile').write_text('FROM made-up\n')
        (self.root / 'core/scripts/test_made_up.py').write_text(TIMED)
        (self.root / 'kept.md').write_text('one\n')
        testenv.sh(self.root, 'git', 'init', '-q', '-b', 'main')
        testenv.sh(self.root, 'git', 'add', '-A')
        self.enterContext(mock.patch.dict(os.environ, {'PATH': f'{self.top / "bin"}{os.pathsep}{os.environ["PATH"]}'}))
        self.enterContext(mock.patch.object(linux, 'ROOT', self.root))
        self.enterContext(mock.patch.object(linux.signal, 'signal'))
        self.answers('Ran 4 of the 4 tests\nOK\n')

    def answers(self, says, code=0):
        (self.top / 'says').write_text(says)
        (self.top / 'code').write_text(str(code))

    def go(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = runner.main(['--linux', *args])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue()

    def calls(self):
        f = self.top / 'calls'
        return [line.split()[0] for line in f.read_text().splitlines()] if f.exists() else []

    def told(self):
        return (self.top / 'run').read_text().splitlines()


class Command(Case):
    def test_the_container_has_no_network_no_rights_and_fixed_limits_and_sees_the_tree_read_only(self):
        self.assertEqual(self.go()[0], 0)
        told = self.told()
        for option, value in (('--network', 'none'), ('--cap-drop', 'ALL'), ('--security-opt', 'no-new-privileges'), ('--cpus', '2'),
                              ('--memory', '2g'), ('--memory-swap', '2g'), ('--pids-limit', '2000'),
                              ('--mount', f'type=bind,"source={self.root}",target=/src,readonly')):
            self.assertEqual(told[told.index(option) + 1], value, option)
        self.assertIn('--rm', told)
        self.assertEqual([told.count('--mount'), told.count('-v'), told.count('--volume'), told.count('--privileged')], [1, 0, 0, 0])

    def test_the_user_is_the_one_who_calls_and_never_root(self):
        for uid, gid, user in ((501, 20, '501:20'), (0, 0, '1001:1001')):
            with mock.patch.object(linux.os, 'getuid', return_value=uid), mock.patch.object(linux.os, 'getgid', return_value=gid):
                self.go()
            told = self.told()
            self.assertEqual(told[told.index('--user') + 1], user)

    def test_limits_part_jobs_and_files_reach_their_places(self):
        self.go('--cpus', '4', '--memory', '1200m', '-j', '3', '--part', '2/9', 'test_ids', 'test_sync.py')
        told = self.told()
        self.assertEqual([told[told.index(o) + 1] for o in ('--cpus', '--memory', '--memory-swap')], ['4', '1200m', '1200m'])
        self.assertEqual(told[told.index('tests') + 1:], ['-j', '3', '--part', '2/9', 'test_ids', 'test_sync.py'])

    def test_without_a_number_of_jobs_there_is_one_for_each_core(self):
        self.go('--cpus', '3')
        self.assertEqual(self.told()[self.told().index('tests') + 1:], ['-j', '3'])

    def test_a_limit_that_is_none_is_refused_before_anything_starts(self):
        for wrong in (('--cpus', '0'), ('--cpus', '-1'), ('--cpus', 'all'), ('--memory', '0'), ('--memory', '-1'), ('--memory', 'x'), ('-j', '0')):
            self.assertEqual(self.go(*wrong)[0], 2, wrong)
        self.assertEqual(self.calls(), [])

    def test_two_runs_have_two_names_and_each_removes_its_own(self):
        names = []
        for _ in range(2):
            self.go()
            names.append(self.told()[self.told().index('--name') + 1])
        self.assertNotEqual(*names)
        removed = [line for line in (self.top / 'calls').read_text().splitlines() if line.startswith('rm')]
        self.assertEqual(removed, [f'rm -f {name}' for name in names])

    def test_the_tree_as_it_stands_is_tested(self):
        (self.root / '.gitignore').write_text('ignored\n')
        (self.root / 'ignored').write_text('x')
        (self.root / 'new file.md').write_text('x')
        (self.root / 'link').symlink_to('nowhere')
        (self.root / 'kept.md').unlink()
        other = self.root / 'another tree'
        other.mkdir()
        testenv.sh(other, 'git', 'init', '-q')
        testenv.sh(other, 'git', '-c', 'user.name=x', '-c', 'user.email=x@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'x')
        self.go()
        self.assertEqual(sorted((self.top / 'files').read_text().split('\n')),
                         ['', '.gitignore', 'core/scripts/test_made_up.py', 'link', 'new file.md', 'scripts/linux.Dockerfile'])

    def test_the_copy_inside_is_the_named_files_as_they_are(self):
        src, work = self.root, self.top / 'work'
        (src / 'scripts/test.py').write_text('import os\nimport sys\nprint(sys.argv[1:], open("new file.md").read(), os.environ["TMPDIR"])\nsys.exit(7)\n')
        (src / 'new file.md').write_text('mine')
        (src / 'secret').write_text('x')
        listed = ''.join(f'{f}\0' for f in ('scripts/test.py', 'new file.md'))
        inside = re.sub('/src|/work', lambda m: shlex.quote(str(src)) if m[0] == '/src' else str(work), linux.INSIDE)
        work.mkdir()
        r = subprocess.run(['bash', '-c', inside, 'tests', '-j', '1'], input=listed, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (7, f"['-j', '1'] mine {work}/tmp\n"), r.stderr)
        self.assertFalse((work / 'repo/secret').exists())
        self.assertEqual(testenv.sh(work / 'repo', 'git', 'ls-files'), 'new file.md\nscripts/test.py')
        self.assertEqual(testenv.sh(work / 'repo', 'git', 'status', '--porcelain'), '')


class Image(Case):
    def test_it_is_built_once_and_again_only_when_its_file_changes(self):
        self.go()
        self.assertEqual((self.top / 'dockerfile').read_text(), 'FROM made-up\n')
        self.go()
        self.assertEqual(self.calls().count('build'), 1)
        (self.root / 'kept.md').write_text('two\n')
        self.go()
        self.assertEqual(self.calls().count('build'), 1)
        (self.root / 'scripts/linux.Dockerfile').write_text('FROM another\n')
        self.go()
        self.assertEqual(self.calls().count('build'), 2)

    def test_an_image_that_cannot_be_built_stops_the_run(self):
        with mock.patch.dict(os.environ, {'NO_BUILD': '1'}):
            code, said = self.go()
        self.assertEqual((code, 'run' in self.calls()), (1, False))
        self.assertIn('scripts/linux.Dockerfile could not be built', said)

    def test_the_base_is_pinned_by_its_digest(self):
        lines = (SCRIPTS / 'linux.Dockerfile').read_text().splitlines()
        bases = [line for line in lines if line.startswith('FROM')]
        self.assertEqual(len(bases), 1)
        self.assertRegex(bases[0], r'^FROM python:3\.12\S*@sha256:[0-9a-f]{64}$')


class Messages(Case):
    def test_no_container_program_and_one_that_does_not_answer_are_told_apart(self):
        with mock.patch.dict(os.environ, {'NO_ANSWER': '1'}):
            code, said = self.go()
        self.assertEqual((code, self.calls()), (1, ['version']))
        self.assertIn('docker is installed and does not answer: start it', said)
        with mock.patch.object(linux.shutil, 'which', return_value=None):
            code, said = self.go()
        self.assertEqual(code, 1)
        self.assertIn('--linux needs docker, and there is none on the PATH. Without --linux the tests run on this machine itself', said)

    def test_the_load_is_said_at_the_start_and_the_code_and_words_of_the_run_come_through(self):
        for code in (0, 1, 137):
            self.answers('ok   test_x.A: 1 tests, 0.1s\n', code)
            with mock.patch.object(linux.os, 'getloadavg', return_value=(12.34, 0, 0)):
                got, said = self.go()
            self.assertEqual(got, code)
            self.assertIn('Load of this machine: 12.3', said.splitlines()[0])
            self.assertIn('ok   test_x.A: 1 tests, 0.1s\n', said)

    def failed(self, *tests):
        lines = ''.join(f'{kind}: {name} (test_made_up.A.{name}){more}\n' for kind, name, more in tests)
        self.answers(f'FAIL test_made_up.A: 2 tests, 0.1s\n\n===== test_made_up.A =====\n{lines}\nFAILED: test_made_up.A\n', 1)
        code, said = self.go()
        self.assertEqual(code, 1)
        return 'a run on a quiet machine decides' in said

    def test_when_only_timed_tests_fail_a_quiet_machine_decides_and_the_run_still_fails(self):
        self.assertTrue(self.failed(('FAIL', 'test_ends_in_time', '')))
        self.assertTrue(self.failed(('FAIL', 'test_uses_little_of_the_processor', '')))
        self.assertTrue(self.failed(('FAIL', 'test_ends_in_time', " (n='2')"), ('ERROR', 'test_calls_a_helper_that_measures', '')))

    def test_one_other_failure_or_one_that_cannot_be_read_and_nothing_is_said_of_time(self):
        self.assertFalse(self.failed(('FAIL', 'test_answers', '')))
        self.assertFalse(self.failed(('FAIL', 'test_ends_in_time', ''), ('FAIL', 'test_answers', '')))
        self.assertFalse(self.failed(('FAIL', 'test_ends_in_time', ''), ('ERROR', 'test_not_there', '')))
        self.assertFalse(self.failed())

    def test_a_class_that_crashed_beside_a_timed_failure_is_no_question_of_time(self):
        self.answers('===== test_made_up.A =====\nFAIL: test_ends_in_time (test_made_up.A.test_ends_in_time)\n'
                     '===== test_made_up.B =====\nSegmentation fault\n', 1)
        self.assertNotIn('quiet machine', self.go()[1])


class Stopped(Case):
    def test_a_stop_removes_the_container_and_is_no_success(self):
        (self.root / 'scripts/linux.py').write_bytes((SCRIPTS / 'linux.py').read_bytes())
        (self.root / 'scripts/test.py').write_bytes((SCRIPTS / 'test.py').read_bytes())
        for name, code in (('INT', 130), ('TERM', 143)):
            r = subprocess.run([sys.executable, '-B', str(self.root / 'scripts/test.py'), '--linux'], env={**os.environ, 'STOPS': name},
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, code, r.stderr)
            self.assertNotIn('Traceback', r.stderr)
            self.assertEqual((self.top / 'calls').read_text().splitlines()[-1], f'rm -f {self.told()[self.told().index("--name") + 1]}')


class Ordinary(Case):
    def test_without_the_option_no_container_program_is_asked_and_its_limits_are_refused(self):
        self.enterContext(mock.patch.object(sys, 'path', list(sys.path)))
        with mock.patch.object(runner, 'SUITES', self.top / 'none'), mock.patch.object(runner.signal, 'signal'):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(runner.main(['-j', '1']), 1)
            for option in ('--cpus', '--memory'):
                with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                    runner.main([option, '2'])
                self.assertIn('only with --linux', err.getvalue())
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()
