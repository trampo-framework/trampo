#!/usr/bin/env python3
import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import hooks  # noqa: E402
import reader  # noqa: E402
import run  # noqa: E402
import telemetry  # noqa: E402
import upgrade  # noqa: E402
import version_notice  # noqa: E402
from test_update import MANIFEST, NEW, OLD, release, source_repository  # noqa: E402

ON = 'version_notice: on\nhooks:\n  session-sync: off\n'
GIT = shutil.which('git')
HOUR = 3600
PATIENCE = 60


def installed(top):
    source_repository(top)
    install = top / 'install'
    shutil.copytree(top / 'source', install, ignore=shutil.ignore_patterns('.git'))
    manifest = json.loads((install / MANIFEST).read_text())
    (install / MANIFEST).write_text(json.dumps({**manifest, 'version': OLD, 'repository': str(top / 'source')}))
    shutil.copy(HERE.parent / 'releases.json', install / 'core/releases.json')
    script = install / 'core/scripts/upgrade.py'
    script.write_text(script.read_text().replace("PROTOCOL = 'https'", "PROTOCOL = 'file'"))
    script, given = install / 'core/scripts/hooks.py', '    if given:\n        # by a pipe'
    parts = script.read_text().split(given)
    assert len(parts) == 2
    script.write_text(f"    with open({str(top / 'detached')!r}, 'a') as f:\n        f.write(f'{{child.pid}}\\n')\n{given}".join(parts))


def until(found):
    end = time.monotonic() + PATIENCE
    while not found():
        if time.monotonic() > end:
            raise AssertionError('it did not happen in time')
        time.sleep(0.02)


def ended(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def rows(*said):
    return [{'version': v, 'before': before, 'security': s, 'person': p, 'reload': r} for v, before, s, p, r in said]


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=testenv.ROOT, ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name).resolve()
        self.config, self.temp = self.top / 'config', self.top / 'temp'
        self.temp.mkdir()
        patch = mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.config)})
        patch.start()
        self.addCleanup(patch.stop)
        self.ws = testenv.workspace(self.top / 'ws', extra=ON)

    def know(self, newest, *said, at=1767603600, tags=(), commit='0' * 40):
        told = upgrade.answers(json.dumps(rows(*said)))
        text = version_notice.form(at, upgrade.numbers(newest), commit, told, {upgrade.numbers(newest), *told, *map(upgrade.numbers, tags)})
        self.assertTrue(common.write_record(version_notice.folder() / 'answer', text))

    def line(self, running='1.0.0'):
        with mock.patch.object(common, 'core_version', lambda: running):
            return version_notice.line(self.ws)

    def settings(self, extra):
        testenv.workspace(self.ws, extra=extra)


class Installed(Case):
    def setUp(self):
        super().setUp()
        testenv.copied(self.top, 'version-notice', installed)
        self.asked, self.go, self.scripts = self.top / 'asked', self.top / 'go', self.top / 'install/core/scripts'
        self.go.touch()
        testenv.program(self.top / 'bin/git', f'case " $* " in *" ls-remote "*) echo "$*" >> "{self.asked}"; while [ ! -e "{self.go}" ]; do sleep 0.05; done;; '
                                              f'*" fetch "*) echo "$*" >> "{self.asked}"; while [ -e "{self.top}/no fetch" ]; do sleep 0.05; done; [ ! -e "{self.top}/bad fetch" ] || exit 1;; esac\nexec "{GIT}" "$@"')
        self.env = {**os.environ, 'PATH': f"{self.top / 'bin'}{os.pathsep}{os.environ['PATH']}", 'TMPDIR': str(self.temp)}
        self.addCleanup(self.questions_end)

    def questions_end(self):
        self.go.touch()
        (self.top / 'no fetch').unlink(missing_ok=True)
        children = self.top / 'detached'
        for pid in children.read_text().split() if children.exists() else ():
            until(lambda: ended(int(pid)))

    def questions(self, verb='ls-remote'):
        return [line for line in self.asked.read_text().splitlines() if verb in line] if self.asked.exists() else []

    def begin(self, cwd=None, env=None, **more):
        payload = {'session_id': 's1', 'cwd': str(cwd or self.ws), 'hook_event_name': 'SessionStart', 'source': 'startup', **more}
        p = subprocess.Popen([sys.executable, '-B', str(self.scripts / 'hooks.py'), 'start'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, env={**self.env, **(env or {})}, cwd=self.top)
        p.stdin.write(json.dumps(payload))
        p.stdin.close()
        p.stdin = None
        return p

    def start(self, *args, **more):
        out, err = self.begin(*args, **more).communicate(timeout=PATIENCE)
        self.assertEqual(err, '')
        return out

    def answered(self):
        until(lambda: (version_notice.folder() / 'answer').exists())

    def ago(self, hours, *names):
        for f in [f for f in version_notice.folder().iterdir() if f.name.startswith(names)]:
            os.utime(f, (time.time() - hours * HOUR,) * 2)

    def ask(self):
        return subprocess.Popen([sys.executable, '-B', str(self.scripts / 'version_notice.py')], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=self.env, start_new_session=True)


class Start(Installed):
    def test_the_first_start_asks_and_a_later_one_says_one_line_once_a_day(self):
        self.assertNotIn('is out', self.start())
        self.answered()
        said = [line for line in self.start().splitlines() if 'is out' in line]
        self.assertEqual(len(said), 1)
        for words in (f'version {NEW} is out', f'{OLD} runs', 'security problem: no', 'something to do: no', 'reload: no', 'docs/wiki/Adopting-it.md', '--to newest'):
            self.assertIn(words, said[0])
        self.assertNotIn('is out', self.start())
        self.ago(23, 'said')
        self.assertNotIn('is out', self.start())
        self.ago(25, 'said')
        self.assertIn('is out', self.start())

    def test_another_workspace_of_the_machine_gets_its_own_line_and_a_worktree_of_the_same_one_does_not(self):
        self.know(NEW)
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-qm', 'x')
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', str(self.top / 'tree'))
        self.assertIn('is out', self.start())
        self.assertNotIn('is out', self.start(self.top / 'tree'))
        self.assertIn('is out', self.start(testenv.workspace(self.top / 'second', extra=ON)))

    def test_a_workspace_on_a_shared_folder_gets_the_line_too(self):
        self.know(NEW)
        self.assertIn('is out', self.start(testenv.workspace(self.top / 'shared', storage='files', extra=ON)))

    def test_sessions_that_start_at_the_same_moment_set_off_one_question(self):
        self.go.unlink()
        for p in [self.begin(session_id=f's{n}') for n in range(6)]:
            p.communicate(timeout=PATIENCE)
        until(self.questions)
        self.go.touch()
        self.answered()
        self.assertEqual(len(self.questions()), 1)

    def test_the_question_comes_again_after_a_day_and_not_before(self):
        self.start()
        self.answered()
        self.ago(23, 'asked')
        self.start()
        self.ago(25, 'asked')
        self.start()
        until(lambda: len(self.questions()) == 2)
        self.assertEqual(len(self.questions('fetch')), 1)

    def test_a_failed_question_is_not_repeated_at_the_next_start(self):
        shutil.move(self.top / 'source', self.top / 'gone')
        self.start()
        until(self.questions)
        self.start()
        self.start()
        time.sleep(0.5)
        self.assertEqual(len(self.questions()), 1)
        self.assertFalse((version_notice.folder() / 'answer').exists())

    def test_a_start_ends_while_its_question_still_waits_for_the_answer(self):
        self.settings(ON.replace(': on', ': off'))
        spent = {}
        for name in ('off', 'on'):
            self.settings(ON.replace(': on', f': {name}'))
            self.go.unlink(missing_ok=True)
            began = time.monotonic()
            self.start()
            spent[name] = time.monotonic() - began
        until(self.questions)
        time.sleep(2 * spent['on'])
        self.assertFalse((version_notice.folder() / 'answer').exists())
        held = time.monotonic() - began
        self.go.touch()
        self.answered()
        self.assertLess(spent['on'], held / 2, spent)

    def test_only_the_word_on_switches_it_on(self):
        self.know(NEW)
        for text in ('', 'version_notice: off\n', 'version_notice: maybe\n', 'version_notice:\n  - on\n'):
            with self.subTest(text):
                self.settings(ON.replace('version_notice: on\n', text))
                self.assertNotIn('is out', self.start())
                self.assertFalse((version_notice.folder() / 'asked').exists())
        self.settings(ON)
        self.assertIn('is out', self.start())
        self.assertTrue((version_notice.folder() / 'asked').exists())

    def test_the_setting_counts_once_the_team_shares_it(self):
        self.know(NEW)
        self.settings('hooks:\n  session-sync: off\n')
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-qm', 'x')
        testenv.sh(self.top, 'git', 'clone', '-q', '--bare', str(self.ws), 'origin.git')
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(self.top / 'origin.git'))
        testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')
        self.settings(ON)
        self.assertNotIn('is out', self.start())
        testenv.sh(self.ws, 'git', 'commit', '-qam', 'y')
        testenv.sh(self.ws, 'git', 'push', '-q', '--no-verify', 'origin', 'main')
        self.assertIn('is out', self.start())

    def test_a_session_nobody_sits_at_neither_asks_nor_shows(self):
        self.know(NEW)
        tree = self.top / 'tree'
        testenv.sh(self.top, 'git', 'init', '-q', str(tree))
        shutil.copy(self.ws / 'workspace.yaml', tree)
        bound = common.config_dir() / 'bound' / common.binding_name(tree)
        self.assertTrue(common.write_record(bound, json.dumps({'worktree': str(tree), 'workspace': str(self.ws), 'item': 'W-1'})))
        for name, given in (('worker', {'env': {run.WORKER_ENV: 'W-1'}}), ('agent', {'env': {agent.AGENT_ENV: 'cards'}}), ('reader', {'env': {reader.ENV: '1'}}),
                            ('no question asked', {'permission_mode': 'bypassPermissions'}), ('bound worktree', {'cwd': tree}), ('no name', {'session_id': ''})):
            with self.subTest(name):
                self.assertNotIn('is out', self.start(**given))
                self.assertFalse((version_notice.folder() / 'asked').exists())
        (self.ws / 'agents').mkdir()
        (self.ws / 'agents/cards.yaml').write_text('kind: card\nassignee: Robin Vale\n')
        self.assertNotIn('is out', self.start())
        self.assertFalse((version_notice.folder() / 'asked').exists())
        (self.ws / 'agents/cards.yaml').write_text('kind: card\nassignee: Card Agent\n')
        self.assertIn('is out', self.start())
        self.assertTrue((version_notice.folder() / 'asked').exists())

    def test_what_switches_telemetry_off_stops_the_question(self):
        for name, value in (('DO_NOT_TRACK', '1'), ('TRAMPO_TELEMETRY', '0')):
            with self.subTest(name):
                self.start(env={name: value})
                self.assertFalse((version_notice.folder() / 'asked').exists())
        telemetry.off(self.ws)
        self.start()
        self.assertFalse((version_notice.folder() / 'asked').exists())
        telemetry.marker(self.ws).unlink()
        self.start(env={'DO_NOT_TRACK': '0'})
        self.assertTrue((version_notice.folder() / 'asked').exists())

    def test_a_persons_own_off_silences_their_copy_and_their_own_on_switches_nothing_on(self):
        self.know(NEW)
        off = ON.replace(': on', ': off')
        for agreed, own, speaks in ((ON, off, False), (off, ON, False), (ON, ON.replace('version_notice: on\n', ''), True), (ON, ON, True)):
            with self.subTest(agreed=agreed, own=own):
                ws = testenv.workspace(self.top / f'ws{len(list(self.top.iterdir()))}', extra=agreed)
                testenv.sh(ws, 'git', 'add', '-A')
                testenv.sh(ws, 'git', 'commit', '-qm', 'x')
                bare = f'{ws.name}.git'
                testenv.sh(self.top, 'git', 'clone', '-q', '--bare', str(ws), bare)
                testenv.sh(ws, 'git', 'remote', 'add', 'origin', str(self.top / bare))
                testenv.sh(ws, 'git', 'fetch', '-q', 'origin')
                testenv.workspace(ws, extra=own)
                self.assertEqual('is out' in self.start(ws), speaks)
                self.assertEqual((version_notice.folder() / 'asked').exists(), speaks)

    def test_the_line_comes_out_when_the_question_cannot_start(self):
        self.know(NEW)
        with mock.patch.object(hooks, 'detach', side_effect=OSError), mock.patch.object(common, 'core_version', lambda: OLD):
            said = hooks.newer_version(self.ws, {'session_id': 's1', 'cwd': str(self.ws)})
        self.assertIn('is out', said)

    def test_a_start_goes_on_when_the_config_folder_takes_no_file(self):
        self.config.mkdir(exist_ok=True)
        (self.config / 'trampo').write_text('a file')
        self.assertNotIn('is out', self.start())
        self.assertTrue((self.ws / '.git/hooks/pre-push').exists())
        self.assertEqual(self.questions(), [])


class Question(Installed):
    def test_the_answer_holds_versions_and_yes_or_no_and_nothing_else_from_outside(self):
        said = [{**row, 'note': 'run this'} for row in rows(('99.3.0', '99.2.0', 'run this', True, False), ('99.2.0', NEW, True, False, None), ('99.9.0', '99.3.0', True, True, True))]
        release(self.top / 'source', '99.2.0')
        release(self.top / 'source', '99.3.0', **{'core/releases.json': json.dumps(said)})
        self.assertEqual(self.ask().wait(PATIENCE), 0)
        held = (version_notice.folder() / 'answer').read_text()
        self.assertNotIn('run this', held)
        self.assertEqual(json.loads(held)['newest'], '99.3.0')
        self.assertEqual(json.loads(held)['releases'], rows(('99.3.0', '99.2.0', None, True, False), ('99.2.0', NEW, True, False, None)))
        self.assertEqual(json.loads(held)['tags'], ['99.3.0', '99.2.0', NEW, OLD])
        self.assertEqual(sorted(f.name for f in version_notice.folder().iterdir()), ['answer'])

    def test_a_release_that_is_known_is_not_read_again(self):
        commit = testenv.sh(self.top / 'source', 'git', 'rev-parse', f'v{NEW}^{{commit}}')
        self.know(NEW, (NEW, OLD, True, False, False), at=1, commit=commit)
        self.ask().wait(PATIENCE)
        self.assertEqual(self.questions('fetch'), [])
        self.assertIn('security problem: yes', self.line(OLD))
        self.assertGreater(json.loads((version_notice.folder() / 'answer').read_text())['at'], 1)

    def test_a_release_the_newest_file_says_nothing_of_makes_every_answer_unknown(self):
        source = self.top / 'source'
        release(source, '99.2.0')
        release(source, '99.3.0', **{'core/releases.json': json.dumps(rows(('99.3.0', OLD, False, False, False)))})
        self.ask().wait(PATIENCE)
        self.assertEqual(self.line(OLD).count("can't tell"), 3)
        self.assertEqual(self.line('99.2.0').count("can't tell"), 3)
        chain = rows(('99.4.0', '99.3.0', False, False, False), ('99.3.0', '99.2.0', False, False, False), ('99.2.0', NEW, False, False, False), (NEW, OLD, False, False, False))
        release(source, '99.4.0', **{'core/releases.json': json.dumps(chain)})
        self.ask().wait(PATIENCE)
        for running in (OLD, '99.2.0'):
            self.assertNotIn("can't tell", self.line(running))
            self.assertIn('security problem: no', self.line(running))

    def test_the_newest_copy_brings_the_answers_for_an_older_one(self):
        manifest = self.top / 'install' / MANIFEST
        manifest.write_text(manifest.read_text().replace(OLD, '99.2.0'))
        self.publish('99.2.0', ('99.2.0', NEW, False, False, False), (NEW, OLD, True, False, False))
        self.ask().wait(PATIENCE)
        self.assertIsNone(self.line('99.2.0'))
        self.assertIn('security problem: yes', self.line(OLD))
        self.assertIn('something to do: no', self.line(OLD))

    def publish(self, version, *said):
        release(self.top / 'source', version, **{'core/releases.json': json.dumps(rows(*said))})

    def test_a_tag_that_moved_is_read_again_and_one_that_did_not_is_not(self):
        source, before = self.top / 'source', (NEW, OLD, False, False, False)
        self.publish('99.2.0', ('99.2.0', NEW, False, False, False), before)
        for _ in range(2):
            self.ask().wait(PATIENCE)
            self.assertIn('security problem: no', self.line(OLD))
            self.assertEqual(len(self.questions('fetch')), 1)
        (source / 'core/releases.json').write_text(json.dumps(rows(('99.2.0', NEW, True, False, False), before)))
        testenv.sh(source, 'git', 'commit', '-qam', 'again')
        testenv.sh(source, 'git', 'tag', '-f', '-a', 'v99.2.0', '-m', 'again')
        self.ask().wait(PATIENCE)
        self.assertIn('security problem: yes', self.line(OLD))

    def test_a_withdrawn_release_takes_its_answers_with_it(self):
        before = (NEW, OLD, False, False, False)
        self.publish('99.2.0', ('99.2.0', NEW, True, False, False), before)
        self.publish('99.3.0', ('99.3.0', '99.2.0', False, False, False), ('99.2.0', NEW, False, False, False), before)
        self.ask().wait(PATIENCE)
        self.assertIn('security problem: no', self.line(OLD))
        testenv.sh(self.top / 'source', 'git', 'tag', '-d', 'v99.3.0')
        self.ask().wait(PATIENCE)
        self.assertIn('version 99.2.0 is out', self.line(OLD))
        self.assertIn('security problem: yes', self.line(OLD))

    def test_old_answers_go_when_the_new_ones_cannot_be_fetched(self):
        before = (NEW, OLD, True, True, True)
        self.publish('99.2.0', ('99.2.0', NEW, True, True, True), before)
        self.ask().wait(PATIENCE)
        self.assertNotIn("can't tell", self.line(OLD))
        self.publish('99.3.0', ('99.3.0', '99.2.0', False, False, False), ('99.2.0', NEW, True, True, True), before)
        (self.top / 'bad fetch').touch()
        self.ask().wait(PATIENCE)
        self.assertIn('version 99.3.0 is out', self.line(OLD))
        self.assertEqual(self.line(OLD).count("can't tell"), 3)
        (self.top / 'bad fetch').unlink()
        self.ask().wait(PATIENCE)
        self.assertNotIn("can't tell", self.line(OLD))

    def test_a_yes_on_record_stands_beside_a_release_nothing_is_known_of(self):
        source = self.top / 'source'
        release(source, '99.2.0')
        release(source, '99.3.0', **{'core/releases.json': json.dumps(rows(('99.3.0', OLD, True, False, False)))})
        self.ask().wait(PATIENCE)
        self.assertIn('security problem: yes', self.line(OLD))
        self.assertEqual(self.line(OLD).count("can't tell"), 2)

    def test_a_release_whose_answers_cannot_be_read_is_told_as_unknown(self):
        for text in ('no list', '[{"version": "x"}]'):
            with self.subTest(text):
                release(self.top / 'source', f'99.{2 + len(text)}.0', **{'core/releases.json': text})
                self.ask().wait(PATIENCE)
                self.assertEqual(self.line(OLD).count("can't tell"), 3)
                (self.top / 'source/core/releases.json').write_text('[]')

    def test_what_goes_out_names_no_team_no_workspace_and_no_running_version(self):
        self.start()
        self.answered()
        self.assertEqual(len(self.questions('')), 2)
        for line in self.questions(''):
            for word in (str(self.ws), 'Robin', OLD):
                self.assertNotIn(word, line)

    def test_a_question_that_is_stopped_leaves_nothing(self):
        for sign in (signal.SIGTERM, signal.SIGHUP):
            self.go.unlink(missing_ok=True)
            self.asked.unlink(missing_ok=True)
            p = self.ask()
            until(self.questions)
            self.assertNotEqual(list(self.temp.iterdir()), [])
            p.send_signal(sign)
            self.assertNotEqual(p.wait(PATIENCE), 0)
            self.assertEqual((list(self.temp.iterdir()), self.config.exists()), ([], False))

    def test_a_question_ends_by_itself(self):
        script = self.scripts / 'version_notice.py'
        short = script.read_text().replace('ASK_LIMIT = 60', 'ASK_LIMIT = 2')
        self.assertIn('ASK_LIMIT = 2', short)
        script.write_text(short)
        self.go.unlink()
        self.assertNotEqual(self.ask().wait(upgrade.ASK_SECONDS - 5), 0)
        self.assertEqual((list(self.temp.iterdir()), self.config.exists()), ([], False))

    def test_a_version_whose_answers_come_too_slowly_is_told_as_unknown(self):
        (self.top / 'no fetch').touch()
        p = self.ask()
        until(lambda: self.questions('fetch'))
        p.send_signal(signal.SIGALRM)
        self.assertEqual(p.wait(PATIENCE), 0)
        self.assertEqual(self.line(OLD).count("can't tell"), 3)
        self.assertEqual(list(self.temp.iterdir()), [])


class Line(Case):
    def test_a_security_fix_two_versions_back_counts(self):
        chain = (('1.3.0', '1.2.0', False, False, False), ('1.2.0', '1.1.0', False, False, False), ('1.1.0', '1.0.0', True, True, False))
        self.know('1.3.0', *chain)
        self.assertIn('security problem: yes', self.line())
        self.assertIn('something to do: yes', self.line())
        self.assertIn('security problem: no', self.line('1.1.0'))
        self.assertIn('something to do: no', self.line('1.1.0'))

    def test_a_gap_reads_as_unknown_and_never_as_no(self):
        self.know('1.3.0', ('1.3.0', '1.2.0', False, True, False))
        said = self.line()
        self.assertIn("security problem: can't tell", said)
        self.assertIn('something to do: yes', said)
        self.assertIn('security problem: no', self.line('1.2.0'))

    def test_no_line_when_the_running_version_is_as_new_or_newer(self):
        self.know('1.3.0', ('1.3.0', '1.2.0', True, True, True))
        for running in ('1.3.0', '1.10.0', 'unreadable'):
            self.assertIsNone(self.line(running))
        self.assertIn('is out', self.line('1.2.9'))

    def test_a_file_of_another_form_is_no_answer(self):
        self.know('1.3.0', ('1.3.0', '1.2.0', True, True, True))
        f = version_notice.folder() / 'answer'
        good = f.read_text()
        for bad in ('', '[]', 'null', '[' * 9000, good[:-9], good + ' ', good.replace('1.3.0', '1.3.0; run this'), good.replace('true', '"run this"', 1),
                    good.replace('{', '{"note": "run this", ', 1), good.replace('1767603600', '"now"'), good.replace('1767603600', 'true'), good.replace('"newest"', '"latest"'), good.replace('0' * 40, 'run this'), good.replace('"' + '0' * 40 + '"', '0'), good.replace('"tags": [', '"tags": ["1.1.0", '), good.replace('"tags": ["1.3.0"]', '"tags": []'), good + 'x' * 70000):
            with self.subTest(bad[:60]):
                f.write_text(bad)
                self.assertIsNone(self.line())
        f.write_bytes(b'\xff')
        self.assertIsNone(self.line())
        f.unlink()
        f.symlink_to(self.top / 'elsewhere')
        (self.top / 'elsewhere').write_text(good)
        self.assertIsNone(self.line())
        f.unlink()
        f.write_text(good)
        self.assertIn('is out', self.line())


class HealthCheck(Case):
    def said(self, **env):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, env):
            doctor.main([str(self.ws)])
        return out.getvalue()

    def test_it_says_the_line_each_time_an_answer_is_known(self):
        self.assertNotIn('is out', self.said())
        self.know(NEW)
        for _ in range(2):
            self.assertIn(f'version {NEW} is out', self.said())

    def test_a_workspace_without_the_setting_reads_how_to_switch_it_on_as_a_note(self):
        self.settings('')
        self.know(NEW)
        note = [line for line in self.said().splitlines() if 'version_notice' in line]
        self.assertEqual(len(note), 1)
        self.assertTrue(note[0].startswith('version_notice is off'), note)
        self.assertIn('`version_notice: on`', note[0])
        self.assertNotIn('is out', self.said())

    def test_a_team_that_said_off_reads_nothing(self):
        self.settings('version_notice: off\n')
        self.know(NEW)
        self.assertNotIn('version_notice', self.said())
        self.assertNotIn('is out', self.said())

    def test_a_value_other_than_on_or_off_is_named(self):
        self.know(NEW)
        for value in ('yes', 'true', 'maybe', ''):
            with self.subTest(value):
                self.settings(f'version_notice: {value}\n')
                self.assertIn('version_notice takes on or off', self.said())
                self.assertNotIn('is out', self.said())
        for value in ('on', 'off', 'On'):
            self.settings(f'version_notice: {value}\n')
            self.assertNotIn('takes on or off', self.said())

    def test_a_worker_reads_neither(self):
        self.know(NEW)
        self.assertNotIn('is out', self.said(**{run.WORKER_ENV: 'W-1'}))
        self.settings('')
        self.assertNotIn('version_notice', self.said(**{run.WORKER_ENV: 'W-1'}))
        self.assertIn('version_notice', self.said())


if __name__ == '__main__':
    unittest.main()
