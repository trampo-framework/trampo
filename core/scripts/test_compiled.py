#!/usr/bin/env python3
import io
import json
import marshal
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from importlib.util import MAGIC_NUMBER, source_hash
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import compiled  # noqa: E402
import hooks  # noqa: E402

ROOT = HERE.parent.parent
OUTSIDE = 'bash deliver.sh', 'ls'
WATCHED = '''import runpy, sys
folder, out = sys.argv[1:3]
seen = []
sys.addaudithook(lambda event, args: seen.append(str(args[1])) if event == 'compile' else None)
sys.argv, sys.path[0] = [folder + '/hooks.py', 'gate'], folder
try:
    runpy.run_path(folder + '/hooks.py', run_name='__main__')
finally:
    open(out, 'w').write('\\n'.join(f for f in seen if f.startswith(folder) and not f.endswith(('/hooks.py', '/compiled.py'))))
'''


def pythons():
    found = {}
    for name in (sys.executable, 'python3.11', 'python3.12', 'python3.13', 'python3.14'):
        path = shutil.which(name)
        tag = subprocess.run([path, '-c', 'import sys; print(sys.implementation.cache_tag)'], capture_output=True, text=True).stdout.strip() if path else ''
        if tag:
            found.setdefault(tag, path)
    return found


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(os.path.realpath(self.tmp.name))
        self.ws = testenv.workspace(self.top / 'ws', extra='gated_commands:\n  send to client: deliver\\.sh\n')
        self.transcript = str(testenv.transcript(self.top / 't.jsonl', ('human', 'carry on')))
        self.plugin = self.top / 'plugin'
        for part in ('.claude-plugin', 'core', 'modules'):
            shutil.copytree(ROOT / part, self.plugin / part, ignore=shutil.ignore_patterns('__pycache__', 'test_*'))
        self.scripts = self.plugin / 'core/scripts'
        self.cache = self.scripts / '__pycache__'

    def given(self, cmd):
        return json.dumps({'session_id': 's', 'cwd': str(self.ws), 'tool_name': 'Bash', 'tool_input': {'command': cmd},
                           'transcript_path': self.transcript})

    def gate(self, cmd, python=sys.executable, **env):
        r = subprocess.run([python, '-B', str(self.scripts / 'hooks.py'), 'gate'], input=self.given(cmd), cwd=self.ws, capture_output=True,
                           text=True, env={**os.environ, **env})
        return r.returncode, r.stdout, r.stderr

    def answers(self, **env):
        return [self.gate(cmd, **env) for cmd in OUTSIDE]

    def compiled_in_a_call(self, python=sys.executable):
        out = self.top / 'seen'
        subprocess.run([python, '-B', '-c', WATCHED, str(self.scripts), str(out)], input=self.given('ls'), cwd=self.ws, capture_output=True, text=True)
        return out.read_text().split()

    def kept(self, stem='common', tag=sys.implementation.cache_tag):
        return self.cache / f'{stem}.{tag}.hooks.pyc'


class Kept(Case):
    def test_a_pipe_or_a_very_large_file_in_place_of_a_module_changes_no_answer(self):
        want = self.answers()
        for stem in ('intime', 'common'):
            for name, put in (('pipe', os.mkfifo), ('large', lambda f: (f.touch(), os.truncate(f, 2 ** 30)))):
                with self.subTest(stem=stem, put=name):
                    self.kept(stem).unlink()
                    put(self.kept(stem))
                    began = time.monotonic()
                    self.assertEqual(self.answers(), want)
                    self.assertLess(time.monotonic() - began, 5)
                    self.kept(stem).unlink()
                    self.answers()

    def test_no_more_of_a_kept_module_is_read_than_the_bound(self):
        self.answers()
        source, kept = self.scripts / 'common.py', self.kept()
        made_from = b'%s %d %s ' % (MAGIC_NUMBER, 0, os.fsencode(os.path.realpath(source))) + source.read_bytes()
        whole = kept.read_bytes()[compiled.CHECK_BYTES:]
        for size, stays in ((compiled.MOST_BYTES, True), (compiled.MOST_BYTES + 1, False)):
            with self.subTest(size):
                body = whole + bytes(size - len(whole))
                kept.write_bytes(source_hash(made_from + body) + body)
                self.answers()
                self.assertEqual(kept.stat().st_size, compiled.CHECK_BYTES + (size if stays else len(whole)))

    def test_the_second_call_compiles_no_module_again_under_each_python(self):
        for tag, python in pythons().items():
            with self.subTest(tag):
                self.assertIn(str(self.scripts / 'common.py'), self.compiled_in_a_call(python))
                self.assertTrue(self.kept(tag=tag).is_file())
                self.assertEqual(self.compiled_in_a_call(python), [])

    def test_a_changed_source_of_the_same_size_and_time_runs_and_its_file_is_replaced(self):
        self.gate('ls')
        source, line = self.scripts / 'common.py', '#!/usr/bin/env python3\n'
        text, was, before = source.read_text(), source.stat(), self.kept().read_bytes()
        self.assertTrue(text.startswith(line))
        source.write_text('raise SystemExit(7)'.ljust(len(line) - 1) + '\n' + text[len(line):])
        os.utime(source, ns=(was.st_atime_ns, was.st_mtime_ns))
        self.assertEqual((source.stat().st_size, source.stat().st_mtime_ns), (was.st_size, was.st_mtime_ns))
        for _ in range(2):
            code, _, err = self.gate('ls')
            self.assertEqual((code, 'the check for this whole call failed' in err), (2, True), err)
        self.assertNotEqual(self.kept().read_bytes(), before)

    def code_names(self, scripts):
        return marshal.loads((scripts / '__pycache__' / self.kept().name).read_bytes()[8:]).co_filename

    def test_a_copied_folder_names_its_own_sources(self):
        self.gate('ls')
        self.assertEqual(self.code_names(self.scripts), str(self.scripts / 'common.py'))
        self.plugin = self.top / 'copy'
        shutil.copytree(self.top / 'plugin', self.plugin)
        self.scripts = self.plugin / 'core/scripts'
        self.gate('ls')
        self.assertEqual(self.code_names(self.scripts), str(self.scripts / 'common.py'))

    def test_a_folder_reached_through_a_link_uses_the_same_files(self):
        self.gate('ls')
        before = self.kept().stat().st_mtime_ns
        (self.top / 'link').symlink_to(self.plugin)
        self.scripts = self.top / 'link/core/scripts'
        self.gate('ls')
        self.assertEqual(self.kept().stat().st_mtime_ns, before)

    def test_another_level_of_optimisation_does_not_run_the_same_file(self):
        self.gate('ls')
        before = self.kept().read_bytes()
        self.gate('ls', PYTHONOPTIMIZE='300')
        self.assertNotEqual(self.kept().read_bytes(), before)

    def test_only_the_folder_of_the_scripts_is_written_to(self):
        self.gate('ls', PYTHONPYCACHEPREFIX='elsewhere')
        self.assertTrue(self.kept().is_file())
        self.assertEqual([f for f in self.top.rglob('*.pyc') if f.parent != self.cache], [])
        self.assertFalse((self.ws / 'elsewhere').exists())

    def test_no_other_user_may_write_the_files(self):
        r = subprocess.run(['sh', '-c', f'umask 0; exec "{sys.executable}" -B "{self.scripts}/hooks.py" gate'], input=self.given('ls'), text=True)
        self.assertEqual(r.returncode, 0)
        self.assertEqual([oct(f.stat().st_mode & 0o022) for f in (self.cache, self.kept())], ['0o0', '0o0'])


class Broken(Case):
    def setUp(self):
        super().setUp()
        self.want = self.answers()
        self.assertEqual([code for code, _, _ in self.want], [2, 0])
        self.assertIn('send to client', self.want[0][2])

    def test_a_broken_file_changes_no_answer_and_is_replaced(self):
        def code_and_rest():
            f = io.BytesIO(self.kept().read_bytes()[8:])
            return marshal.load(f), f.read()
        good, want = self.kept().read_bytes(), code_and_rest()
        flipped = bytearray(good)
        flipped[len(good) // 2] ^= 1
        for name, data in {'empty': b'', 'a few bytes': good[:5], 'only the check': good[:8], 'half': good[:len(good) // 2], 'one byte short': good[:-1],
                           'one bit': bytes(flipped), 'longer': good + b'x', 'of another module': self.kept('event').read_bytes()}.items():
            with self.subTest(name):
                self.kept().write_bytes(data)
                self.assertEqual(self.answers(), self.want)
                self.assertFalse(self.kept().read_bytes() == data, 'the broken file is still there')
                self.assertEqual(code_and_rest(), want)
                self.assertNotIn(str(self.scripts / 'common.py'), self.compiled_in_a_call())

    def test_a_loader_that_is_missing_or_broken_changes_no_answer(self):
        loader = self.scripts / 'compiled.py'
        text = loader.read_text()
        for name, broken in {'missing': None, 'empty': '', 'half': text[:len(text) // 2], 'fails at its load': text + '\n1 / 0\n',
                             'fails in use': text + '\n\ndef use(folder):\n    raise OSError(folder)\n'}.items():
            with self.subTest(name):
                loader.write_text(broken) if broken is not None else loader.unlink()
                self.assertEqual(self.answers(), self.want)

    def test_files_that_cannot_be_written_or_read_change_no_answer(self):
        def a_folder():
            self.kept().unlink()
            self.kept().mkdir()

        def no_folder():
            shutil.rmtree(self.cache)
            self.cache.write_text('')

        def a_link_to_nothing():
            self.cache.unlink()
            self.cache.symlink_to(self.top / 'gone')
        for spoil in (a_folder, no_folder, a_link_to_nothing):
            with self.subTest(spoil.__name__):
                spoil()
                self.assertEqual(self.answers(), self.want)

    @unittest.skipIf(os.geteuid() == 0, 'root writes anywhere')
    def test_a_read_only_install_changes_no_answer(self):
        shutil.rmtree(self.cache)
        self.scripts.chmod(0o555)
        self.addCleanup(self.scripts.chmod, 0o755)
        self.assertEqual(self.answers(), self.want)
        self.assertFalse(self.cache.exists())

    def test_a_disk_with_no_room_changes_no_answer(self):
        shutil.rmtree(self.cache)
        limited = f'ulimit -f 1; exec "{sys.executable}" -B "{self.scripts}/hooks.py" gate'
        r = subprocess.run(['sh', '-c', limited], input=self.given(OUTSIDE[0]), cwd=self.ws, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), self.want[0])
        self.assertLess(self.kept().stat().st_size, 2000)
        self.assertEqual(self.answers(), self.want)

    def test_calls_at_once_and_a_killed_one_answer_the_same(self):
        shutil.rmtree(self.cache)
        command = [sys.executable, '-B', str(self.scripts / 'hooks.py'), 'gate']
        calls = [subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.ws)
                 for _ in range(5)]
        for c in calls:
            c.stdin.write(self.given(OUTSIDE[0]))
            c.stdin.flush()
        calls[0].kill()
        said = [(c.communicate(), c.returncode) for c in calls]
        self.assertEqual([(code, *out) for out, code in said[1:]], [self.want[0]] * 4)
        self.assertEqual(self.answers(), self.want)


class Unseen(Case):
    def script(self, name, *args):
        r = subprocess.run([sys.executable, '-B', str(self.scripts / name), *map(str, args)], capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr

    def test_git_the_health_check_and_the_upgrade_do_not_report_them(self):
        shutil.copy(ROOT / '.gitignore', self.plugin)
        testenv.sh(self.plugin, 'git', 'init', '-q')
        testenv.sh(self.plugin, 'git', 'add', '-A')
        link = self.top / 'in use'
        seen = lambda: (subprocess.run(['git', 'status', '--porcelain', '-uall'], cwd=self.plugin, capture_output=True, text=True).stdout.count('??'),
                        self.script('doctor.py', self.ws), self.script('upgrade.py', self.ws))
        before = seen()
        self.gate('ls')
        self.assertTrue(self.kept().is_file())
        self.kept('approval').write_bytes(b'broken')
        self.assertEqual(seen(), before)
        self.assertEqual(before[0], 0)
        self.assertEqual(self.script('upgrade.py', self.ws, '--switch', link)[0], 0)

    def test_a_write_to_a_compiled_file_gets_the_answer_a_write_to_its_source_gets(self):
        for folder in (HERE, self.scripts, self.ws / 'core/scripts'):
            source, kept = folder / 'common.py', folder / '__pycache__' / self.kept().name
            for tool, field, call in (('Write', 'file_path', '{}'), ('Edit', 'file_path', '{}'), ('Bash', 'command', 'echo x > {}'),
                                      ('Bash', 'command', 'cp /tmp/x {}'), ('Bash', 'command', 'rm {}')):
                with self.subTest(folder=folder, tool=tool, call=call):
                    said = [hooks.gate({'session_id': 's', 'cwd': str(self.ws), 'tool_name': tool, 'transcript_path': self.transcript,
                                        'tool_input': {field: call.format(f), 'content': 'x', 'old_string': 'a', 'new_string': 'b'}})
                            for f in (source, kept)]
                    self.assertEqual((said[1] or '').replace(str(kept), str(source)), said[0] or '')


if __name__ == '__main__':
    unittest.main()
