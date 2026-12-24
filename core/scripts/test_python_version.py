#!/usr/bin/env python3
import ast
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import hooks  # noqa: E402
import prepush  # noqa: E402
import python_version  # noqa: E402

PLUGIN = HERE.parent.parent
CHECK = HERE / 'python_version.py'
HEALTH = PLUGIN / 'modules/runbooks/scripts/health.py'
# the push check pipes the team's copy to its own interpreter, so that one was checked already
PIPED = HERE / 'records_check.py'
SCRIPTS = [f for folder in (HERE, *PLUGIN.glob('modules/*/scripts')) for f in sorted(folder.glob('*.py'))
           if not f.name.startswith('test_') and f.name != 'testenv.py']
ENTRIES = [f for f in SCRIPTS if f != PIPED and re.search(r'^if __name__ == .__main__.:', f.read_text(), re.M)]
VERSION = 'import sys; print("%d.%d.%d" % sys.version_info[:3])'
STARTED = re.compile(r'python3 [^`\n]*?/([\w-]+\.py)\b')
OLD_LINE = "x = f'{row.get('title')}'\n"


def line_for(version, executable):
    return f'Trampo needs Python 3.12 or later; this is {version} at {executable}'


def old_pythons():
    found = {}
    for name in ('python3.9', 'python3.10', 'python3.11', '/usr/bin/python3'):
        path = shutil.which(name)
        version = subprocess.run([path, '-c', VERSION], capture_output=True, text=True).stdout.strip() if path else ''
        key = tuple(map(int, version.split('.')[:2])) if version else (3, 12)
        if (3, 9) <= key < (3, 12):
            found.setdefault(key, (path, version))
    return found


OLD = old_pythons()


def newer_syntax(text):
    # the parser judges no f-string by feature_version, so those are read by token
    try:
        ast.parse(text, feature_version=(3, 9))
    except SyntaxError as e:
        return str(e)
    open_quotes = []
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        kind = tokenize.tok_name[t.type]
        quote = t.string.lstrip('rRbBfFuU')[:3]
        quote = quote if quote in ('"""', "'''") else quote[:1]
        if open_quotes and (kind in ('STRING', 'FSTRING_START') and quote in open_quotes or kind == 'COMMENT'
                            or kind != 'FSTRING_MIDDLE' and '\\' in t.string):
            return f'line {t.start[0]}: an f-string only Python 3.12 reads'
        if kind == 'FSTRING_START':
            open_quotes.append(quote)
        elif kind == 'FSTRING_END':
            open_quotes.pop()
    return ''


def loaded_before_the_check(script):
    read = []

    def follow(f):
        if f in read:
            return False
        read.append(f)
        for node in ast.parse(f.read_text()).body:
            if f == CHECK or isinstance(node, ast.If) and ast.unparse(node.test) == 'sys.version_info < (3, 12)':
                return True
            names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                     [node.module] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                beside = [d / f'{name}.py' for d in (script.parent, HERE) if (d / f'{name}.py').is_file()]
                if beside and follow(beside[0]):
                    return True
        return False
    return read, follow(script)


class Sources(unittest.TestCase):
    def test_every_script_reaches_the_check_through_files_an_older_python_reads(self):
        self.assertGreater(len(ENTRIES), 20)
        for script in ENTRIES:
            with self.subTest(script=script.name):
                read, reached = loaded_before_the_check(script)
                self.assertTrue(reached, 'no top-level import leads to python_version.py')
                self.assertEqual({f.name: why for f in read if (why := newer_syntax(f.read_text()))}, {})

    def test_every_script_a_skill_a_hook_or_a_timer_starts_is_one_of_them(self):
        texts = [f for pattern in ('core/**/*.md', 'core/**/*.json', 'core/**/*.yaml', 'modules/**/*.md', 'modules/**/*.sh', 'docs/**/*.md')
                 for f in PLUGIN.glob(pattern) if f.name != 'decisions.md']
        started = {name for f in texts for name in STARTED.findall(f.read_text(encoding='utf-8'))}
        self.assertIn('hooks.py', started)
        self.assertLessEqual(started & {f.name for f in SCRIPTS}, {f.name for f in ENTRIES})

    def test_a_script_with_no_way_to_the_check_is_found(self):
        self.assertFalse(loaded_before_the_check(PIPED)[1])

    def test_the_parser_alone_misses_a_new_f_string_and_this_check_does_not(self):
        ast.parse(OLD_LINE, feature_version=(3, 9))
        for text in (OLD_LINE, "x = f'{re.sub(r\"[^\\w]\", \"-\", s)}'\n", "x = f'''{a  # why\n}'''\n", 'match x:\n    case 1:\n        pass\n'):
            with self.subTest(text=text):
                self.assertTrue(newer_syntax(text))
        for text in ("x = f'{row.get(\"title\")}\\n'\n", "x = f'{a}' '{b}'\n", "x = f'{a:>{b}}'\n"):
            with self.subTest(text=text):
                self.assertEqual(newer_syntax(text), '')


class Patched(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_as(self, version, *argv, script=CHECK, stdin=''):
        out, err, code = io.StringIO(), io.StringIO(), None
        with mock.patch.object(sys, 'version_info', version), mock.patch.object(sys, 'argv', list(argv)), \
                mock.patch.object(sys, 'stdin', io.StringIO(stdin)), mock.patch.object(tempfile, 'tempdir', self.tmp.name), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                exec(compile(script.read_text(), str(script), 'exec'), {'__name__': script.stem})
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_a_script_and_the_push_check_stop_with_the_line(self):
        for script, name in ((CHECK, 'doctor.py'), (CHECK, '.git/hooks/pre-push'), (HEALTH, 'health.py')):
            for version in ((3, 9, 6), (3, 11, 9)):
                with self.subTest(name=name, version=version):
                    said = line_for('.'.join(map(str, version)), sys.executable)
                    self.assertEqual(self.run_as(version, name, script=script), (said, '', ''))

    def test_a_supported_python_goes_on_in_silence(self):
        for name in ('doctor.py', 'hooks.py', 'pre-push'):
            self.assertEqual(self.run_as((3, 12, 0), name, 'touch'), (None, '', ''))

    def test_a_hook_that_cannot_load_lets_the_call_through_and_says_so_once_a_session(self):
        first, again, other = (self.run_as((3, 9, 6), 'core/scripts/hooks.py', 'touch', stdin=json.dumps({'session_id': s}))
                               for s in ('a/../b', 'a/../b', 'c'))
        self.assertEqual([r[0] for r in (first, again, other)], [0, 0, 0])
        self.assertIn(line_for('3.9.6', sys.executable), json.loads(first[1])['systemMessage'])
        self.assertEqual((again[1], other[1]), ('', first[1]))
        self.assertEqual(self.run_as((3, 9, 6), 'hooks.py', 'gate'), (0, '', ''))

    def test_a_hook_that_cannot_tell_the_session_says_it_each_time(self):
        for given in ('', '[]', '{}'):
            self.assertIn('systemMessage', self.run_as((3, 9, 6), 'hooks.py', 'touch', stdin=given)[1])

    def test_a_hook_that_loads_goes_on_and_a_commit_goes_on_with_the_line(self):
        self.assertEqual(self.run_as((3, 11, 0), 'hooks.py', 'gate'), (None, '', ''))
        self.assertEqual(self.run_as((3, 9, 6), '.git/hooks/prepare-commit-msg'), (None, '', line_for('3.9.6', sys.executable) + '\n'))


class SessionStart(unittest.TestCase):
    def start(self, version, extra='', **data):
        ran, line = [], line_for('.'.join(map(str, version)), '/bin/python3')
        with tempfile.TemporaryDirectory() as tmp:
            ws = testenv.workspace(Path(tmp) / 'ws', extra=extra)
            with mock.patch.object(sys, 'version_info', version), mock.patch.object(python_version, 'LINE', line), \
                    mock.patch.object(hooks, 'detach', lambda argv, log: ran.append(argv)):
                return (hooks.start({'session_id': 's', 'cwd': str(ws), **data}) or {}).get('say', ''), ran

    def test_an_older_python_starts_no_sync_and_says_so(self):
        said, ran = self.start((3, 11, 9))
        self.assertEqual(ran, [])
        for part in (line_for('3.11.9', '/bin/python3'), 'the gates still work', 'no script runs', "this workspace isn't synced", 'Tell the person.'):
            self.assertEqual(said.count(part), 1, said)

    def test_a_supported_python_syncs_and_says_nothing(self):
        said, ran = self.start((3, 12, 0))
        self.assertEqual((said, len(ran)), ('', 1))

    def test_nothing_is_said_where_no_sync_is_skipped(self):
        for how in ({'extra': 'hooks:\n  session-sync: off\n'}, {'permission_mode': 'bypassPermissions'}):
            with self.subTest(how=how):
                self.assertEqual(self.start((3, 11, 9), **how), ('', []))


class Real(unittest.TestCase):
    def setUp(self):
        if not {(3, 10), (3, 11)} <= set(OLD) and os.environ.get('GITHUB_ACTIONS'):
            self.fail('CI has no Python 3.10 and 3.11 to try')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws', extra='gated_commands:\n  send to client: deliver\\.sh\n')

    def test_every_script_ends_with_the_one_line(self):
        for path, version in OLD.values():
            for script in ENTRIES:
                if script.name != 'hooks.py':
                    with self.subTest(script=script.name, version=version):
                        r = subprocess.run([path, '-B', str(script), str(self.ws)], input='', capture_output=True, text=True)
                        self.assertEqual((r.returncode, r.stdout), (1, ''))
                        self.assertRegex(r.stderr, rf'\A{re.escape(line_for(version, "/"))}\S+\n\Z')

    def test_the_gate_refuses_where_it_loads_and_else_lets_the_call_through(self):
        for key, (path, _) in OLD.items():
            with self.subTest(python=key):
                given = {'session_id': 's', 'cwd': str(self.ws), 'tool_name': 'Bash', 'tool_input': {'command': 'bash deliver.sh'},
                         'transcript_path': testenv.transcript(Path(self.tmp.name) / 't.jsonl', ('human', 'carry on'))}
                r = subprocess.run([path, '-B', str(HERE / 'hooks.py'), 'gate'], input=json.dumps(given), capture_output=True, text=True)
                if key < (3, 11):
                    self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
                else:
                    self.assertEqual(r.returncode, 2, r.stderr)
                    self.assertIn('send to client', r.stderr)

    def test_the_session_start_says_that_the_workspace_is_not_synced_where_the_hooks_load(self):
        for key, (path, version) in OLD.items():
            with self.subTest(python=key):
                r = subprocess.run([path, '-B', str(HERE / 'hooks.py'), 'start'], input=json.dumps({'session_id': 's', 'cwd': str(self.ws)}),
                                   capture_output=True, text=True)
                self.assertEqual((r.returncode, r.stderr), (0, ''))
                self.assertEqual("this workspace isn't synced" in r.stdout and line_for(version, '/') in r.stdout, key >= (3, 11))
                self.assertFalse((self.ws / '.git/trampo-session-sync.log').exists())

    def test_an_installed_push_check_refuses_every_push_and_a_commit_goes_through(self):
        for key, (path, version) in OLD.items():
            with self.subTest(python=key):
                origin = Path(self.tmp.name) / f'{key[1]}.git'
                testenv.sh(self.tmp.name, 'git', 'init', '-q', '--bare', '-b', 'main', str(origin))
                with mock.patch.object(prepush, 'SHEBANG', f'#!{path} -IBXutf8'):
                    prepush.install(self.ws, Path(self.tmp.name) / 'none')
                testenv.sh(self.ws, 'git', 'add', '.')
                testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'work')
                r = subprocess.run(['git', 'push', '-q', str(origin), 'main'], cwd=self.ws, capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(line_for(version, '/'), r.stderr)
                self.assertNotIn('Traceback', r.stderr)
                self.assertEqual(testenv.sh(origin, 'git', 'branch'), '')


if __name__ == '__main__':
    unittest.main()
