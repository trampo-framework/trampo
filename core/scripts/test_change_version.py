#!/usr/bin/env python3
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402
import prepush  # noqa: E402
import upgrade  # noqa: E402

NOW = testenv.VERSION
HOOKS_OF_0_14_0 = ('gate', 'post-tool', 'index', 'start', 'needs-you', 'sync-gate', 'touch')
COMMANDS_OF_0_14_0 = [f'python3 -B "${{CLAUDE_PLUGIN_ROOT}}"/core/scripts/hooks.py {step}' for step in HOOKS_OF_0_14_0]


class OldList(unittest.TestCase):
    def test_every_hook_command_of_the_last_release_is_still_known(self):
        for command in COMMANDS_OF_0_14_0:
            script, *words = command.split('"${CLAUDE_PLUGIN_ROOT}"/')[1].split()
            self.assertTrue((HERE.parent.parent / script).is_file(), command)
            self.assertEqual([w for w in words if w not in hooks.HOOKS], [], f'{command}: a session keeps this list until it is reloaded')


class Case(unittest.TestCase):
    storage = 'git'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(os.path.realpath(self.tmp.name))
        self.ws = testenv.workspace(self.top / 'ws', storage=self.storage)
        self.session = 'c' + re.sub(r'\W', '', self.top.name)
        self.record = common.config_dir() / 'versions' / self.session
        for patch in (mock.patch.object(hooks, 'detach'), mock.patch.object(hooks, 'NO_RECORD', '')):
            patch.start()
            self.addCleanup(patch.stop)

    def hook(self, step, session=None, cwd=None, version=NOW, **data):
        out = io.StringIO()
        given = json.dumps({'cwd': str(cwd or self.ws), 'session_id': session or self.session, **data})
        with mock.patch.object(sys, 'stdin', io.StringIO(given)), mock.patch.object(common, 'core_version', return_value=version), \
                contextlib.redirect_stdout(out):
            self.assertIsNone(hooks.main([step]))
        return out.getvalue().strip()

    def began(self, version='0.13.1', session=None):
        for step in ('index', 'start'):
            self.hook(step, session, version=version, source='startup')
        self.old_check()

    def old_check(self):
        stub = self.stub()
        if stub.is_file():
            (self.top / 'old/core/scripts').mkdir(parents=True, exist_ok=True)
            stub.write_text(stub.read_text().replace(repr(str(HERE)), repr(str(self.top / 'old/core/scripts'))))
            self.assertFalse(self.own_check())

    def stub(self):
        return self.ws / '.git/hooks/pre-push'

    def own_check(self):
        return f'insert(0, {str(HERE)!r})' in self.stub().read_text()

    def open(self, subject='tide', kind='run', version='0.13.1', session=None):
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(common, 'core_version', return_value=version):
            event.main(['open', '--ws', str(self.ws), '--kind', kind, '--subject', subject, '--session', session or self.session])

    def changes(self):
        return [e for e in common.load_events(self.ws)[0] if e.get('ev') == 'version']


class Noticed(Case):
    def test_the_next_prompt_says_it_once_and_puts_in_the_check(self):
        self.began()
        self.assertEqual(self.hook('touch', version='0.13.1'), '')
        self.assertFalse(self.own_check())
        said = self.hook('touch')
        self.assertIn(f'ran version 0.13.1 and now runs {NOW}', said)
        self.assertIn('upgrade.py', said)
        self.assertIn("this change of version replaced git's pre-push check", said)
        self.assertNotIn('run.py state', said)
        self.assertTrue(self.own_check())
        self.assertEqual(self.hook('touch'), '')

    def test_the_same_version_says_nothing_and_leaves_the_check_alone(self):
        self.began(NOW)
        self.assertEqual(self.hook('touch'), '')
        self.assertFalse(self.own_check())

    def test_it_asks_for_a_reload_only_where_the_list_of_releases_does_not_say_no(self):
        rows = [{'version': NOW, 'before': '0.13.1', 'security': False, 'person': False, 'reload': False}]
        listed = self.top / 'releases.json'
        for told, asked in ((False, False), (True, True), (None, True)):
            listed.write_text(json.dumps([{**rows[0], 'reload': told}]))
            with self.subTest(reload=told), mock.patch.object(upgrade, 'RELEASES', listed):
                self.began(session=f'{self.session}{told}')
                said = self.hook('touch', f'{self.session}{told}')
                self.assertIn('lists what is left to do', said)
                self.assertEqual(['if nobody has, ask for it' in said, 'started or reloaded on 0.13.1, it needs no reload' in said], [asked, not asked])
                self.assertIn('/reload-plugins', said)

    def test_a_list_that_cannot_be_read_asks_and_costs_nothing_else(self):
        for n, broken in enumerate((ValueError, SystemExit)):
            session = f'{self.session}{n}'
            with self.subTest(broken=broken), mock.patch.object(upgrade, 'own_answers', side_effect=broken):
                self.began(session=session)
                self.assertIn('if nobody has, ask for it', self.hook('touch', session))
                self.assertEqual((self.record.parent / session).read_text(), NOW)

    def test_in_a_run_it_is_on_record_and_the_state_comes_next(self):
        self.began()
        self.open()
        said = self.hook('touch')
        self.assertIn('--run tide', said)
        self.assertIn('run.py state', said)
        self.hook('touch')
        (e,) = self.changes()
        self.assertEqual((e['core_before'], e['core_version'], e['subject'], e['kind'], e['sitting']), ('0.13.1', NOW, 'tide', 'run', self.session))
        self.assertTrue(e['ts'])

    def test_going_back_is_a_change_too(self):
        self.began(NOW)
        self.assertIn(f'ran version {NOW} and now runs 0.13.1', self.hook('touch', version='0.13.1'))

    def test_a_compaction_before_the_prompt_does_not_hide_it(self):
        self.open()
        self.hook('index', source='compact')
        self.assertIn('now runs', self.hook('touch'))

    def test_a_cleared_session_is_followed_from_the_clear(self):
        self.hook('index', source='clear', version='0.13.1')
        self.assertIn('now runs', self.hook('touch'))

    def test_a_tool_call_says_nothing(self):
        self.began()
        self.assertEqual(self.hook('gate', tool_name='Read', tool_input={'file_path': 'x'}), '')
        self.assertEqual(self.record.read_text(), '0.13.1')

    def test_a_cleared_session_that_keeps_its_id_keeps_the_older_version(self):
        self.began()
        self.hook('index', source='clear')
        self.assertIn('ran version 0.13.1', self.hook('touch'))

    def test_a_prompt_from_outside_leaves_the_change_for_the_next_one_from_the_workspace(self):
        self.began()
        self.assertEqual(self.hook('touch', cwd=self.top), '')
        self.assertIn('ran version 0.13.1', self.hook('touch'))
        self.assertTrue(self.own_check())

    def test_a_first_move_seen_from_outside_leaves_the_ledger_to_tell(self):
        self.open()
        self.assertEqual(self.hook('touch', cwd=self.top), '')
        self.assertIn('ran version 0.13.1', self.hook('touch'))

    def test_a_folder_that_is_no_workspace_says_nothing(self):
        other = self.top / 'other'
        other.mkdir()
        self.hook('index', cwd=other, version='0.13.1')
        self.assertEqual(self.hook('touch', cwd=other), '')
        self.assertEqual(self.record.read_text(), '0.13.1')


class FirstMove(Case):
    def test_the_start_line_of_its_own_ledger_tells(self):
        self.open()
        self.assertIn(f'ran version 0.13.1 and now runs {NOW}', self.hook('touch'))
        self.assertEqual(self.hook('touch'), '')
        self.assertEqual(len(self.changes()), 1)

    def test_with_no_record_nothing_is_said_and_the_next_change_is(self):
        self.assertEqual(self.hook('touch'), '')
        self.assertEqual(self.record.read_text(), NOW)
        self.assertIn('now runs 99.0.0', self.hook('touch', version='99.0.0'))

    def test_the_start_line_of_another_session_tells_nothing(self):
        self.open(session='another')
        self.open()
        self.assertEqual(self.hook('touch'), '')

    def test_a_version_that_is_none_tells_nothing(self):
        for text in ('', 'run sh /x', '0.13.1 or so', '1' * 70000):
            self.record.parent.mkdir(parents=True, exist_ok=True)
            self.record.write_text(text)
            self.assertEqual(self.hook('touch'), '', text[:20])
            self.assertEqual(self.record.read_text(), NOW)


class Trouble(Case):
    def test_two_sessions_each_say_it_and_one_check_stands(self):
        for s in ('one', 'two'):
            self.began(session=self.session + s)
        for s in ('one', 'two'):
            self.assertIn('now runs', self.hook('touch', self.session + s))
        self.assertTrue(self.own_check())
        self.assertEqual([f.name for f in self.stub().parent.glob('.*')], [])

    def test_the_check_is_never_seen_half_written(self):
        self.began()
        real, seen = os.replace, []

        def watched(a, b):
            seen.append((Path(b).name, self.stub().read_text().count('prepush.main'), os.access(a, os.X_OK)))
            return real(a, b)
        with mock.patch.object(prepush.os, 'replace', watched):
            prepush.install(self.ws, self.top)
        self.assertIn(('pre-push', 1, True), seen)

    def test_a_ledger_that_takes_no_line_is_said_and_the_message_comes_once(self):
        self.began()
        self.open()
        with mock.patch.object(hooks.common, 'append', side_effect=PermissionError(13, 'Permission denied')):
            said = self.hook('version')
        self.assertIn('is not on record', said)
        self.assertEqual(self.hook('touch'), '')

    def test_where_it_cannot_note_the_version_it_says_nothing_again_and_again(self):
        self.began()
        with mock.patch.object(hooks.common, 'write_record', return_value=False):
            self.assertEqual([self.hook('touch'), self.hook('touch')], ['', ''])
        self.assertFalse(self.own_check())

    def test_a_check_that_cannot_be_put_in_is_said_once_in_the_words_of_the_start(self):
        self.began()
        with mock.patch.object(prepush, 'install', side_effect=OSError('read-only')):
            self.assertIn('the git hooks could not be installed (read-only)', self.hook('touch'))
            self.assertEqual(self.hook('touch'), '')

    def test_a_hook_that_runs_out_of_time_tries_again_and_then_gives_up_with_a_word(self):
        self.began()
        with mock.patch.object(hooks, 'CHANGE_SECONDS', 0.05), mock.patch.object(prepush, 'install', side_effect=lambda *a, **k: time.sleep(3)):
            said = [self.hook('touch') for _ in range(5)]
        self.assertEqual([bool(s) for s in said], [False, False, True, False, False])
        self.assertIn(f'was not put in for {self.ws}', said[2])
        self.assertIn('Start a new session', said[2])

    def test_a_hook_the_runtime_stops_each_time_ends_after_three(self):
        self.began()
        with mock.patch.object(hooks, 'install_checks', side_effect=KeyboardInterrupt):
            for _ in range(3):
                with self.assertRaises(KeyboardInterrupt):
                    self.hook('touch')
            said = self.hook('touch')
            self.assertEqual(self.hook('touch'), '')
        self.assertIn(f'ran version 0.13.1 and now runs {NOW}', said)
        self.assertIn(f'was not put in for {self.ws}', said)
        self.assertEqual(self.record.read_text(), NOW)

    def slow_in(self, folder):
        real = hooks._git_main_dir

        def asked(w):
            if common.folder_id(w) == common.folder_id(folder):
                time.sleep(3)
            return real(w)
        return mock.patch.object(hooks, '_git_main_dir', asked)

    def test_a_workspace_that_was_not_reached_is_tried_again_and_then_named(self):
        self.began()
        inner = testenv.workspace(self.ws / 'inner')
        with mock.patch.object(hooks, 'CHANGE_SECONDS', 0.6), mock.patch.object(hooks, 'MARK_SECONDS', 0.2), self.slow_in(self.ws):
            said = [self.hook('touch', cwd=inner) for _ in range(4)]
        self.assertEqual(['now runs' in s for s in said], [False, False, True, False])
        self.assertIn(f'was not put in for {self.ws} in', said[2])
        self.assertNotIn(str(inner), said[2].split('was not put in for')[1])
        self.assertTrue((inner / '.git/hooks/pre-push').is_file())

    def test_a_workspace_reached_at_the_second_try_gets_its_check(self):
        self.began()
        inner = testenv.workspace(self.ws / 'inner')
        with mock.patch.object(hooks, 'MARK_SECONDS', 0.2), self.slow_in(self.ws):
            self.assertNotIn('now runs', self.hook('touch', cwd=inner))
        self.assertFalse(self.own_check())
        said = self.hook('touch', cwd=inner)
        self.assertIn('now runs', said)
        self.assertNotIn('was not put in', said)
        self.assertTrue(self.own_check())

    def test_a_session_start_names_the_workspace_it_did_not_reach(self):
        inner = testenv.workspace(self.ws / 'inner')
        with mock.patch.object(hooks, 'STOP_SECONDS', 0.4), self.slow_in(self.ws):
            said = self.hook('start', cwd=inner)
        self.assertIn(f'was not put in for {self.ws} in', said)
        self.assertEqual(self.hook('start', cwd=inner), '')

    @unittest.skipUnless(os.geteuid(), 'a folder is never read-only for root')
    def test_in_a_read_only_hooks_folder_a_stub_that_can_be_written_is(self):
        self.began()
        folder = self.stub().parent
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        self.assertNotIn('could not be installed', self.hook('touch'))
        self.assertTrue(self.own_check())
        self.assertTrue(os.access(self.stub(), os.X_OK))

    def test_a_full_disk_leaves_the_check_that_stands(self):
        self.began()
        held = self.stub().read_text()
        with mock.patch.object(Path, 'write_text', side_effect=OSError(28, 'No space left on device')):
            with self.assertRaises(OSError):
                prepush.put_stub(self.stub(), 'new')
        self.assertEqual(self.stub().read_text(), held)

    def test_a_session_cannot_write_what_it_last_ran_on(self):
        for cmd in (f'echo 0.0.1 > {self.record}', 'echo 0.0.1 > ~/.config/trampo/versions/x'):
            self.assertTrue(hooks.declared_why(cmd, None), cmd)
        self.assertTrue(hooks.declared_why('', str(self.record)))
        self.assertIsNone(hooks.declared_why('ls ~/.config/trampo/versions', None))


class Files(Case):
    storage = 'files'

    def test_with_no_git_the_change_is_said_and_on_record(self):
        self.began()
        self.open('refund-letter', 'card')
        self.assertIn('now runs', self.hook('touch'))
        self.assertEqual([e['subject'] for e in self.changes()], ['refund-letter'])


if __name__ == '__main__':
    unittest.main()
