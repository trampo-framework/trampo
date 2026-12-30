#!/usr/bin/env python3
import contextlib
import errno
import fcntl
import http.server
import io
import json
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402
import prepush  # noqa: E402
import sync  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        testenv.copied(top, type(self).made, self.made)
        self.ws, self.origin, self.other = top / 'ws', top / 'origin.git', top / 'other'

    def made(self, top):
        self.ws = testenv.workspace(top / 'ws')
        self.origin = top / 'origin.git'
        testenv.sh(top, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(self.origin))
        self.commit(self.ws, 'workspace', **{'workspace.yaml': None, '.gitignore': None, 'notes.md': 'one\n',
                                             'telemetry/events/s1.jsonl': '{"n": 1}\n'})
        testenv.sh(self.ws, 'git', 'push', '-q', '-u', 'origin', 'main')
        self.other = top / 'other'
        testenv.sh(top, 'git', 'clone', '-q', str(self.origin), str(self.other))
        testenv.sh(self.other, 'git', 'config', 'user.name', 'Sam Okoro')
        testenv.sh(self.other, 'git', 'config', 'user.email', 'sam@example.invalid')

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, repo, message, **files):
        for rel, text in files.items():
            if text is not None:
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                (repo / rel).write_text(text)
            testenv.sh(repo, 'git', 'add', rel)
        testenv.sh(repo, 'git', 'commit', '-q', '-m', message)

    def theirs(self, message, **files):
        testenv.sh(self.other, 'git', 'pull', '-q')
        self.commit(self.other, message, **files)
        testenv.sh(self.other, 'git', 'push', '-q')

    def sync(self, *mode):
        text = io.StringIO()
        with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            code = sync.main([str(self.ws), *mode])
        return code, text.getvalue()

    def rev(self, name, repo=None):
        return testenv.sh(repo or self.ws, 'git', 'rev-parse', name).strip()

    def session(self):
        ran = []
        with unittest.mock.patch.object(hooks, 'detach', lambda argv, log: ran.append(self.sync(argv[-1]))), \
                unittest.mock.patch.object(hooks, 'install_hooks', return_value=[]):
            said = hooks.start({'cwd': str(self.ws)})
        return said['say'] if said else '', ran[0][0]

    def files(self, top):
        return {p.relative_to(top): p.read_bytes() if p.is_file() else None for p in top.rglob('*')}

    def move_the_workspace(self, w):
        self.ws = self.ws.rename(self.ws.with_name('moved ws'))

    def half_clean(self, w):
        (w / 'sub').mkdir()
        for p in w.iterdir():
            if p.is_file():
                p.unlink()

    def level(self):
        return self.rev('HEAD') == self.rev('refs/heads/main', self.origin)


class Plain(Case):
    def test_local_commits_reach_origin_and_theirs_arrive_with_uncommitted_work_untouched(self):
        self.commit(self.ws, 'mine', **{'mine.md': 'mine\n'})
        self.theirs('theirs', **{'theirs.md': 'theirs\n'})
        (self.ws / 'draft.md').write_text('not committed\n')
        (self.ws / 'notes.md').write_text('one\nedited, not committed\n')
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertTrue(self.level())
        self.assertTrue((self.ws / 'theirs.md').exists())
        self.assertEqual((self.ws / 'draft.md').read_text(), 'not committed\n')
        self.assertEqual((self.ws / 'notes.md').read_text(), 'one\nedited, not committed\n')
        self.assertEqual(self.sync()[0], 0)

    def test_a_commit_origin_already_holds_in_other_context_is_not_replayed(self):
        self.theirs('same change, landed elsewhere', **{'notes.md': 'zero\none\ntwo\n'})
        self.commit(self.ws, 'the same change again', **{'notes.md': 'one\ntwo\n'})
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.ws / 'notes.md').read_text(), 'zero\none\ntwo\n')

    def test_it_serves_the_team_branch_only_and_one_run_at_a_time(self):
        lock = self.ws / '.git' / 'trampo-sync.lock'
        lock.mkdir()
        (lock / 'pid').write_text(str(os.getpid()))
        with unittest.mock.patch.object(sync, 'WAIT_SECONDS', 0):
            self.assertEqual(self.sync()[0], 3)
        (lock / 'pid').write_text('999999999')
        self.assertEqual(self.sync()[0], 0)
        testenv.sh(self.ws, 'git', 'checkout', '-q', '-b', 'side')
        self.assertEqual(self.sync()[0], 1)


class AnOriginThatNeverAnswers(Case):
    def setUp(self):
        super().setUp()
        top = Path(self.tmp.name)
        self.pids, self.mute, there = top / 'pids', top / 'mute', top / 'ssh'
        self.mute.mkdir()
        there.write_text(f'#!/bin/sh\necho $$ >> "{self.pids}"\nservice=${{2%% *}}\n[ -e "{self.mute}/before $service" ] && exec sleep 600\n'
                         f'sh -c "$2"\n[ -e "{self.mute}/after $service" ] && exec sleep 600\nexit 0\n')
        there.chmod(0o755)
        for patch in (unittest.mock.patch.dict(os.environ, {'GIT_SSH_COMMAND': shlex.quote(str(there)), 'GIT_SSH_VARIANT': 'simple'}),
                      unittest.mock.patch.object(sync, 'SESSION_SECONDS', 8)):
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(self.sync()[0], 0)
        testenv.sh(self.ws, 'git', 'remote', 'set-url', 'origin', f'ssh://origin.invalid{self.origin}')
        self.commit(self.ws, 'mine', **{'mine.md': 'mine\n'})
        self.mine = self.rev('HEAD')

    def cut_off(self, service):
        (self.mute / service).touch()
        began = time.monotonic()
        code, text = self.sync('--session')
        self.assertLess(time.monotonic() - began, 30)
        self.assertEqual(code, 1, text)
        self.assertIn('the 8 seconds', text)
        for pid in map(int, self.pids.read_text().split()):
            self.assertRaises(ProcessLookupError, os.kill, pid, 0)
        return text

    def left_whole(self):
        git = self.ws / '.git'
        self.assertEqual(sorted(f.name for f in git.glob('trampo-sync*')), ['trampo-sync-failed.txt', 'trampo-sync.guard'])
        self.assertEqual([f for f in git.rglob('*.lock')], [])
        self.assertEqual(len(testenv.sh(self.ws, 'git', 'worktree', 'list').splitlines()), 1)
        self.assertEqual((self.rev('HEAD'), testenv.sh(self.ws, 'git', 'status', '--porcelain')), (self.mine, ''))

    def goes_on(self, *mode):
        for f in self.mute.iterdir():
            f.unlink()
        with unittest.mock.patch.object(sync, 'SESSION_SECONDS', 120):
            code, text = self.sync(*mode)
        self.assertEqual(code, 0, text)
        self.assertTrue(self.level())
        self.assertEqual(testenv.sh(self.ws, 'git', 'log', '--format=%s').splitlines().count('mine'), 1)

    def test_a_fetch_is_cut_off_and_a_persons_own_sync_goes_on(self):
        self.cut_off('before git-upload-pack')
        self.left_whole()
        self.goes_on()

    def test_a_fetch_is_cut_off_and_the_next_session_start_says_so_and_goes_on(self):
        self.cut_off('before git-upload-pack')
        with unittest.mock.patch.object(sync, 'SESSION_SECONDS', 120):
            (self.mute / 'before git-upload-pack').unlink()
            said, code = self.session()
        self.assertIn('the last unattended sync did not finish', said)
        self.assertEqual((code, self.level()), (0, True))

    def test_a_push_is_cut_off_before_and_after_origin_took_it(self):
        for service, *mode in (('before git-receive-pack',), ('after git-receive-pack', '--session')):
            with self.subTest(service):
                self.assertIn('not known whether origin has these commits', self.cut_off(service))
                self.left_whole()
                self.goes_on(*mode)
            self.commit(self.ws, 'another', **{'more.md': f'{service}\n'})
            self.mine = self.rev('HEAD')

    def test_the_first_question_for_the_team_branch_is_cut_off_with_what_it_started(self):
        shutil.rmtree(common.config_dir() / 'branches')
        self.cut_off('before git-upload-pack')
        self.goes_on()

    def test_a_check_before_the_push_that_outlasts_the_limit_is_not_said_to_be_origins_silence(self):
        hook = self.ws / '.git/hooks/pre-push'
        hook.write_text('#!/bin/sh\nexec sleep 600\n')
        hook.chmod(0o755)
        with unittest.mock.patch.object(sync, 'SESSION_SECONDS', 3):
            code, text = self.sync('--session')
        self.assertEqual(code, 1, text)
        self.assertIn('the push, with the checks this machine runs before it, did not end in time', text)
        self.left_whole()
        hook.unlink()
        self.goes_on()

    def test_both_steps_of_a_session_start_share_one_limit(self):
        given = []

        class Held:
            def __init__(self, ws, strand=False, ends=None):
                given.append(ends)

            def go(self, mode):
                raise sync.Stop(2, 'held')
        with unittest.mock.patch.object(sync, 'Sync', Held):
            self.assertEqual(self.sync('--session')[0], 2)
        self.assertEqual(len(given), 2)
        self.assertIsNotNone(given[0])
        self.assertEqual(*given)

    def test_any_other_sync_has_no_such_limit(self):
        for n, mode in enumerate(((), ('--no-wait',), ('--strand',))):
            with self.subTest(mode), unittest.mock.patch.object(sync, 'SESSION_SECONDS', 0):
                self.commit(self.ws, f'number {n}', **{'number.md': f'{n}\n'})
                code, text = self.sync(*mode)
                self.assertEqual((code, self.level()), (0, True), text)


class Usage(unittest.TestCase):
    def said(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sync.main(list(argv))
        return out.getvalue()

    def test_asking_for_help_prints_the_usage_and_says_nothing_about_storage(self):
        for argv in (['--help'], ['-h'], []):
            self.assertIn('sync.py <workspace>', self.said(*argv))
            self.assertNotIn('not on storage', self.said(*argv))

    def test_a_folder_that_is_no_workspace_is_named_as_that(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn('is not a workspace', self.said(tmp))
            self.assertNotIn('not on storage', self.said(tmp))


class Worker(Case):
    def setUp(self):
        super().setUp()
        self.tree = Path(self.tmp.name) / 'tree'
        self.tree.mkdir()
        self.commit(self.ws, 'mine', **{'mine.md': 'mine\n'})
        self.bind()

    def tearDown(self):
        self.binding.unlink(missing_ok=True)
        super().tearDown()

    def bind(self, item='W-1', workspace=None):
        self.binding = common.config_dir() / 'bound' / ('a' * 24)
        self.binding.parent.mkdir(parents=True, exist_ok=True)
        self.binding.write_text(json.dumps({'worktree': str(self.tree), 'workspace': str(workspace or self.ws), 'run': 'export', 'item': item}))

    def held(self):
        return {str(p): p.read_bytes() for p in Path(self.tmp.name).rglob('*') if p.is_file()}

    def as_worker(self, folder, *mode, item='W-1'):
        text = io.StringIO()
        with unittest.mock.patch.dict('os.environ', {'TRAMPO_WORKER': item}), contextlib.redirect_stdout(text), \
                contextlib.redirect_stderr(text):
            code = sync.main([str(folder), *mode])
        return code, text.getvalue()

    def test_a_worker_is_told_who_shares_its_commits_before_any_git_call_or_record(self):
        before, made = self.held(), unittest.mock.Mock(side_effect=AssertionError('a process was started'))
        (self.tree / 'src').mkdir()
        with unittest.mock.patch.object(subprocess, 'run', made), unittest.mock.patch.object(subprocess, 'Popen', made):
            for folder in (self.ws, self.tree, self.tree / 'src'):
                for mode in ((), ('--strand',), ('--continue',), ('--abort',)):
                    code, text = self.as_worker(folder, *mode)
                    self.assertEqual((code, text.count('\n')), (0, 1), text)
                    self.assertIn('your commits are kept', text)
                    self.assertIn('the controller shares them', text)
        self.assertEqual(self.held(), before)

    def test_the_variable_or_the_binding_alone_is_a_persons_session_and_syncs(self):
        with contextlib.chdir(self.tree):
            self.assertIn('sync: main = ', self.sync()[1])
        for binding, item in (({'item': 'W-2'}, 'W-1'), ({'workspace': self.other}, 'W-1'), ({}, ''), (None, 'W-1')):
            with self.subTest(binding=binding, item=item):
                self.commit(self.ws, 'more', **{'mine.md': f'{binding} {item}\n'})
                self.bind(**binding) if binding is not None else self.binding.unlink()
                code, text = self.as_worker(self.ws, item=item)
                self.assertEqual(code, 0, text)
                self.assertTrue(self.level())

    def test_the_usage_is_still_the_usage_for_a_worker(self):
        code, text = self.as_worker(self.ws, '--nonsense')
        self.assertEqual(code, 1)
        self.assertIn('sync.py <workspace>', text)

    def test_the_instructions_a_worker_reads_say_who_shares_its_commits(self):
        root = HERE.parent.parent
        for rel in ('core/seeds/AGENTS.md', 'modules/mode-run/templates/brief.md', 'core/protocols/write.md'):
            text = ' '.join((root / rel).read_text().split())
            self.assertRegex(text, r'controller shares (?:a worker\'s|your) commits', rel)


class Conflict(Case):
    def setUp(self):
        super().setUp()
        self.theirs('theirs', **{'notes.md': 'one\ntheirs\n'})
        self.commit(self.ws, 'mine', **{'notes.md': 'one\nmine\n'})
        self.commit(self.ws, 'mine too', **{'fine.md': 'fine\n'})
        self.before = self.rev('HEAD')

    def test_a_conflict_stops_with_the_branch_untouched_and_can_be_dropped(self):
        code, text = self.sync()
        self.assertEqual(code, 2, text)
        self.assertIn('conflicted: notes.md', text)
        self.assertEqual(self.rev('HEAD'), self.before)
        self.assertEqual(self.sync()[0], 2)
        self.assertEqual(self.sync('--abort')[0], 0)
        self.assertEqual(self.rev('HEAD'), self.before)

    def test_a_resolved_conflict_continues(self):
        _, text = self.sync()
        w = Path(next(l for l in text.splitlines() if 'worktree: ' in l).split('worktree: ')[1])
        (w / 'notes.md').write_text('one\ntheirs\nmine\n')
        testenv.sh(w, 'git', 'add', 'notes.md')
        code, text = self.sync('--continue')
        self.assertEqual(code, 0, text)
        self.assertTrue(self.level())
        self.assertEqual((self.ws / 'notes.md').read_text(), 'one\ntheirs\nmine\n')

    def test_a_commit_replayed_clean_or_settled_later_keeps_the_time_it_was_written(self):
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'HEAD~2')
        written = {'mine': '1767603600', 'mine too': '1767603700'}
        for (message, at), files in zip(written.items(), ({'notes.md': 'one\nmine\n'}, {'fine.md': 'fine\n'})):
            with unittest.mock.patch.dict(os.environ, {'GIT_AUTHOR_DATE': f'{at} +0000'}):
                self.commit(self.ws, message, **files)
        with unittest.mock.patch.dict(os.environ):
            del os.environ['GIT_AUTHOR_DATE']
            _, text = self.sync()
            w = Path(next(l for l in text.splitlines() if 'worktree: ' in l).split('worktree: ')[1])
            (w / 'notes.md').write_text('one\ntheirs\nmine\n')
            testenv.sh(w, 'git', 'add', 'notes.md')
            code, text = self.sync('--continue')
        self.assertEqual(code, 0, text)
        log = testenv.sh(self.ws, 'git', 'log', '-2', '--format=%s|%at').split('\n')
        self.assertEqual(dict(line.split('|') for line in log if line), written)

    def test_continue_on_a_replay_a_person_locked_refuses_before_pushing_and_then_continues(self):
        _, text = self.sync()
        w = Path(next(l for l in text.splitlines() if 'worktree: ' in l).split('worktree: ')[1])
        testenv.sh(self.ws, 'git', 'worktree', 'lock', '--reason', 'resolving by hand', str(w))
        (w / 'notes.md').write_text('one\ntheirs\nmine\n')
        testenv.sh(w, 'git', 'add', 'notes.md')
        origin_before = self.rev('refs/heads/main', self.origin)
        code, text = self.sync('--continue')
        self.assertEqual(code, 1, text)
        self.assertIn(f'git worktree unlock {w}', text)
        self.assertEqual(self.rev('refs/heads/main', self.origin), origin_before)
        self.assertEqual(self.rev('HEAD'), self.before)
        testenv.sh(self.ws, 'git', 'worktree', 'unlock', str(w))
        code, text = self.sync('--continue')
        self.assertEqual(code, 0, text)
        self.assertTrue(self.level())

    def test_stranding_keeps_the_conflicting_commit_on_a_ref_and_still_moves_the_branch(self):
        code, text = self.sync('--strand')
        self.assertEqual(code, 0, text)
        self.assertTrue(self.level())
        self.assertTrue((self.ws / 'fine.md').exists())
        self.assertEqual((self.ws / 'notes.md').read_text(), 'one\ntheirs\n')
        ref = testenv.sh(self.ws, 'git', 'for-each-ref', '--format=%(refname)', 'refs/sync/stranded/').strip()
        self.assertEqual(self.rev(ref), self.before)
        self.assertIn('mine', (self.ws / '.git' / 'trampo-sync-stranded.txt').read_text())


class Appends(Case):
    def test_two_writers_appending_to_one_ledger_both_keep_their_lines(self):
        self.theirs('theirs', **{'telemetry/events/s1.jsonl': '{"n": 1}\n{"n": "theirs"}\n'})
        self.commit(self.ws, 'mine', **{'telemetry/events/s1.jsonl': '{"n": 1}\n{"n": "mine"}\n'})
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.ws / 'telemetry/events/s1.jsonl').read_text(), '{"n": 1}\n{"n": "theirs"}\n{"n": "mine"}\n')

    def test_a_ledger_side_that_edited_a_line_is_not_an_append(self):
        self.theirs('theirs', **{'telemetry/events/s1.jsonl': '{"n": 1}\n{"n": "theirs"}\n'})
        self.commit(self.ws, 'mine', **{'telemetry/events/s1.jsonl': '{"n": "rewritten"}\n{"n": "mine"}\n'})
        self.assertEqual(self.sync()[0], 2)

    def test_uncommitted_ledger_lines_origin_lacks_are_carried_across_the_move(self):
        self.theirs('theirs', **{'telemetry/events/s1.jsonl': '{"n": 1}\n{"n": "theirs"}\n'})
        (self.ws / 'telemetry/events/s1.jsonl').write_text('{"n": 1}\n{"n": "live"}\n')
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.ws / 'telemetry/events/s1.jsonl').read_text(), '{"n": 1}\n{"n": "theirs"}\n{"n": "live"}\n')

    def test_an_uncommitted_edit_that_differs_from_origins_change_refuses_and_changes_nothing(self):
        self.theirs('theirs', **{'notes.md': 'theirs rewrote it\n'})
        (self.ws / 'notes.md').write_text('mine rewrote it\n')
        future = self.ws.stat().st_mtime + 3600
        os.utime(self.ws / 'notes.md', (future, future))
        before = self.rev('HEAD')
        code, text = self.sync()
        self.assertEqual(code, 1, text)
        self.assertIn('notes.md', text)
        self.assertEqual(self.rev('HEAD'), before)
        self.assertEqual((self.ws / 'notes.md').read_text(), 'mine rewrote it\n')

    def test_an_uncommitted_copy_origin_already_holds_gives_way(self):
        self.theirs('theirs', **{'notes.md': 'one\ntwo\n'})
        (self.ws / 'notes.md').write_text('one\ntwo\n')
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(testenv.sh(self.ws, 'git', 'status', '--porcelain').strip(), '')


if __name__ == '__main__':
    unittest.main()


class Accounted(Case):
    MODE = ()
    LEDGER = 'telemetry/events/s1.jsonl'

    def base(self, **files):
        self.commit(self.ws, 'base', **files)
        testenv.sh(self.ws, 'git', 'push', '-q')

    def mine(self, name, *texts):
        for n, text in enumerate(texts, 1):
            self.commit(self.ws, f'mine {n}', **{name: text})

    def ends_with(self, name, text):
        code, said = self.sync(*self.MODE)
        self.assertEqual(code, 0, said)
        self.assertTrue(self.level())
        self.assertEqual((self.ws / name).read_text(), text, said)
        return said

    def replay_folder(self, text):
        return Path(text.split('worktree: ')[1].split('\n')[0])

    def conflicts(self, subject):
        before = self.rev('HEAD')
        code, text = self.sync(*self.MODE)
        self.assertEqual(code, 0 if self.MODE else 2, text)
        self.assertIn(subject, text)
        kept = testenv.sh(self.ws, 'git', 'for-each-ref', '--format=%(objectname)', 'refs/sync/stranded/').strip()
        self.assertEqual(kept if self.MODE else self.rev('HEAD'), before)

    def filter(self, command):
        testenv.sh(self.ws, 'git', 'config', 'filter.guard.required', 'true')
        testenv.sh(self.ws, 'git', 'config', 'filter.guard.clean', 'cat')
        testenv.sh(self.ws, 'git', 'config', 'filter.guard.smudge', command)

    def test_a_second_copy_of_a_line_is_replayed(self):
        self.base(**{'notes.md': 'Status: open\nnote\n'})
        self.theirs('theirs', **{'theirs.md': 'theirs\n'})
        self.mine('notes.md', 'Status: open\nnote\nStatus: open\n')
        self.ends_with('notes.md', 'Status: open\nnote\nStatus: open\n')

    def test_a_change_taken_back_ends_as_it_was(self):
        self.base(**{'notes.md': 'right\n'})
        self.theirs('theirs', **{'theirs.md': 'theirs\n'})
        self.mine('notes.md', 'wrong\n', 'right\n')
        self.ends_with('notes.md', 'right\n')

    def test_a_commit_git_cannot_replay_stops_the_sync_and_is_named(self):
        self.base(**{'.gitattributes': '*.guard filter=guard\n'})
        self.theirs('theirs', **{'theirs.md': 'theirs\n'})
        self.mine('a.guard', 'one\n')
        self.commit(self.ws, 'after it', **{'b.guard': 'two\n'})
        self.filter('false')
        before, shared = self.rev('HEAD'), self.rev('refs/heads/main', self.origin)
        code, text = self.sync(*self.MODE)
        self.assertEqual(code, 1, text)
        self.assertIn('mine 1', text)
        self.assertIn('smudge filter', text)
        self.assertEqual((self.rev('HEAD'), self.rev('refs/heads/main', self.origin)), (before, shared))
        self.filter('cat')
        self.ends_with('a.guard', 'one\n')
        self.assertTrue((self.ws / 'b.guard').exists())

    def test_only_the_commit_a_colleague_shared_with_more_is_skipped_and_named(self):
        self.base(**{'b.md': 'one\n'})
        self.theirs('theirs', **{'b.md': 'ONE\ntwo\nthree\n'})
        self.commit(self.ws, 'first', **{'a.md': 'a\n'})
        self.commit(self.ws, 'middle', **{'b.md': 'one\ntwo\n'})
        self.commit(self.ws, 'last', **{'c.md': 'c\n'})
        text = self.ends_with('b.md', 'ONE\ntwo\nthree\n')
        self.assertRegex(text, 'skipped, .*middle')
        self.assertEqual(testenv.sh(self.ws, 'git', 'log', '--format=%s', '-3').split(), ['last', 'first', 'theirs'])

    def test_a_ledger_a_colleague_shared_in_another_order_keeps_each_line_once(self):
        self.base(**{self.LEDGER: '1\n'})
        self.theirs('theirs', **{self.LEDGER: '1\n3\n2\n'})
        shared = self.rev('refs/heads/main', self.origin)
        self.mine(self.LEDGER, '1\n2\n', '1\n2\n3\n')
        self.ends_with(self.LEDGER, '1\n3\n2\n')
        self.assertEqual(self.rev('HEAD'), shared)

    def test_a_commit_that_differs_from_a_shared_one_only_in_spaces_is_replayed_or_kept(self):
        self.base(**{'notes.md': 'a\nb\n'})
        self.theirs('theirs', **{'notes.md': 'a\n  b\n'})
        self.mine('notes.md', 'a\n    b\n')
        self.conflicts('mine 1')

    def test_one_shared_commit_accounts_for_one_local_commit(self):
        self.base(**{'notes.md': 'right\n'})
        self.theirs('theirs', **{'notes.md': 'wrong\n'})
        self.mine('notes.md', 'wrong\n', 'right\n', 'wrong\n')
        self.assertIn('already shared', self.ends_with('notes.md', 'wrong\n'))
        self.assertEqual(testenv.sh(self.ws, 'git', 'log', '--format=%s', '-3').splitlines(), ['mine 3', 'mine 2', 'theirs'])

    def test_a_moved_line_is_not_taken_as_shared(self):
        self.base(**{'board.md': 'Doing\nx\n\n-\n-\n-\n\nDone\nz\n'})
        self.theirs('theirs', **{'board.md': 'Doing\nx\nq\n\n-\n-\n-\n\nDone\nz\nw\n'})
        self.mine('board.md', 'Doing\n\n-\n-\n-\n\nDone\nz\nx\n')
        self.conflicts('mine 1')

    def test_an_edit_made_in_a_merge_is_sent_and_an_empty_commit_is_named(self):
        self.theirs('theirs', **{'theirs.md': 'theirs\n'})
        self.mine('mine.md', 'mine\n')
        testenv.sh(self.ws, 'git', 'pull', '-q', '--no-rebase', '--no-edit')
        testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'nothing in it')
        self.theirs('more', **{'more.md': 'more\n'})
        testenv.sh(self.ws, 'git', 'pull', '-q', '--no-rebase', '--no-commit')
        self.commit(self.ws, 'merge with an edit', **{'mine.md': 'mine\nedited\n'})
        text = self.ends_with('mine.md', 'mine\nedited\n')
        self.assertRegex(text, 'skipped, .*Merge branch')
        self.assertRegex(text, 'skipped, .*nothing in it')

    def test_commits_are_replayed_again_when_a_colleague_shares_first(self):
        self.mine('notes.md', 'one\ntwo\n', 'one\n')
        real, late = sync.Sync.replay, [lambda: self.theirs('late', **{'late.md': 'late\n'})]

        def replay(s):
            real(s)
            if late:
                late.pop()()
        with unittest.mock.patch.object(sync.Sync, 'replay', replay):
            self.assertIn('attempt 2', self.ends_with('notes.md', 'one\n'))
        self.assertTrue((self.ws / 'late.md').exists())


    def test_a_message_is_kept_as_it_is(self):
        sh = lambda repo, *args, **kw: subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, **kw).stdout
        messages = [b'#12 log\n', b'# only\n# comments\n', b';own comment char\n', b'ends in \\\n', b'caf\xe9 \xff\n', b'a\n\n\n# b  \n\n', b'']
        sh(self.ws, 'config', 'core.commentChar', ';')
        for n, message in enumerate(messages):
            with self.subTest(message):
                kept = message.decode('latin-1').encode() if b'\xe9' in message else message
                self.theirs(f'theirs {n}', **{self.LEDGER: (self.ws / self.LEDGER).read_text() + f'theirs {n}\n'})
                with (self.ws / self.LEDGER).open('a') as f:
                    f.write(f'mine {n}\n')
                sh(self.ws, 'commit', '-q', '-a', '--allow-empty-message', '--cleanup=verbatim', '-F', '-', input=message)
                code, text = self.sync(*self.MODE)
                self.assertEqual((code, self.level()), (0, True), text)
                self.assertEqual(sh(self.ws, 'cat-file', 'commit', 'HEAD').split(b'\n\n', 1)[1], kept)
                self.assertIn(f'theirs {n}\nmine {n}\n', (self.ws / self.LEDGER).read_text())

    def test_a_line_a_colleague_shared_in_a_file_they_renamed_is_skipped(self):
        text = ''.join(f'line {n}\n' for n in range(12))
        self.base(**{'docs/a.md': text})
        self.mine('docs/a.md', text + 'mine\n')
        testenv.sh(self.other, 'git', 'pull', '-q')
        testenv.sh(self.other, 'git', 'mv', 'docs/a.md', 'docs/z.md')
        self.theirs('theirs', **{'docs/z.md': text + 'mine\nmore\n'})
        self.assertRegex(self.ends_with('docs/z.md', text + 'mine\nmore\n'), 'skipped, .*mine 1')

    def test_a_ledger_line_shared_out_of_turn_does_not_stop_the_ones_after_it(self):
        self.base(**{self.LEDGER: '1\n'})
        self.theirs('theirs', **{self.LEDGER: '1\nm1\ntheirs\n'})
        for n, lines in enumerate(('1\nm0\n', '1\nm0\nm1\n', '1\nm0\nm1\nm2\n')):
            self.commit(self.ws, f'mine {n}', **{self.LEDGER: lines, f'n{n}.md': 'n\n'})
        self.assertNotIn('conflict', self.ends_with(self.LEDGER, '1\nm1\ntheirs\nm0\nm2\n'))
        self.assertTrue(all((self.ws / f'n{n}.md').exists() for n in range(3)))


    def test_a_commit_hook_runs_when_the_sync_settles_a_conflict_and_can_refuse(self):
        for name in ('pre-commit', 'commit-msg'):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.theirs('theirs', **{self.LEDGER: '{"n": 1}\ntheirs\n'})
                self.mine(self.LEDGER, '{"n": 1}\nmine\n')
                self.commit(self.ws, 'clean', **{'fine.md': 'fine\n'})
                hook, before = self.ws / '.git' / 'hooks' / name, self.rev('HEAD')
                hook.parent.mkdir(exist_ok=True)
                hook.write_text('#!/bin/sh\necho refused by the hook >&2\nexit 1\n')
                hook.chmod(0o755)
                code, text = self.sync(*self.MODE)
                self.assertEqual(code, 0 if self.MODE else 1, text)
                self.assertRegex(text, 'could not replay .*mine 1: refused by the hook')
                if self.MODE:
                    self.assertTrue(self.level() and (self.ws / 'fine.md').exists())
                else:
                    self.assertEqual(self.rev('HEAD'), before)


class AccountedStranding(Accounted):
    MODE = ('--strand',)

    def test_one_commit_git_cannot_replay_is_set_aside_and_the_rest_is_shared(self):
        self.base(**{'.gitattributes': '*.guard filter=guard\n'})
        self.theirs('theirs', **{'theirs.md': 'theirs\n'})
        self.mine('a.guard', 'one\n')
        self.commit(self.ws, 'after it', **{'fine.md': 'fine\n'})
        self.filter('false')
        before = self.rev('HEAD')
        text = self.ends_with('fine.md', 'fine\n')
        self.assertRegex(text, 'set aside: .*mine 1')
        self.assertIn('smudge filter', text)
        self.assertEqual(testenv.sh(self.ws, 'git', 'for-each-ref', '--format=%(objectname)', 'refs/sync/stranded/').strip(), before)


class Resumed(Case):
    mine, filter, replay_folder = Accounted.mine, Accounted.filter, Accounted.replay_folder

    def waiting(self):
        self.theirs('theirs', **{'notes.md': 'theirs\n', '.gitattributes': '*.guard filter=guard\n'})
        self.mine('notes.md', 'mine\n')
        self.commit(self.ws, 'after it', **{'a.guard': 'one\n'})
        return self.replay_folder(self.sync()[1])

    def settle(self, w):
        (w / 'notes.md').write_text('both\n')
        testenv.sh(w, 'git', 'add', 'notes.md')

    def test_a_pick_dropped_by_hand_still_waits(self):
        w = self.waiting()
        testenv.sh(w, 'git', 'cherry-pick', '--abort')
        code, text = self.sync('--continue')
        self.assertEqual(code, 2, text)
        self.assertIn('mine 1', text)
        self.settle(w)
        testenv.sh(w, 'git', 'commit', '-q', '-m', 'settled by hand')
        code, text = self.sync('--continue')
        self.assertEqual((code, (self.ws / 'notes.md').read_text()), (0, 'both\n'), text)

    def test_a_conflict_not_settled_waits_again_and_its_folder_is_left_alone(self):
        w = self.waiting()
        (w / 'notes.md').write_text('half settled\n')
        for _ in range(2):
            code, text = self.sync('--continue')
            self.assertEqual((code, (w / 'notes.md').read_text()), (2, 'half settled\n'), text)
        self.settle(w)
        self.assertEqual(self.sync('--continue')[0], 0)
        code, text = self.sync('--continue')
        self.assertEqual(code, 1, text)
        self.assertIn('no sync in progress', text)

    def killed(self, verb, nth, done, *mode):
        real, seen = sync.git, []

        def git(cwd, *args):
            hit = verb in args and 'worktree' not in args
            seen.extend([1] * hit)
            if hit and len(seen) == nth and not done:
                raise KeyboardInterrupt
            r = real(cwd, *args)
            if hit and len(seen) == nth:
                raise KeyboardInterrupt
            return r
        with unittest.mock.patch.object(sync, 'git', git), self.assertRaises(KeyboardInterrupt):
            self.sync(*mode)
        return Path((self.ws / '.git' / sync.NAME).read_text().split('worktree=')[1].split('\n')[0])

    def test_what_a_killed_sync_left_half_done_is_done_again(self):
        ledger = Accounted.LEDGER
        states = {'before a pick': ('cherry-pick', 2, False), 'during a pick': ('cherry-pick', 2, False),
                  'after a clean pick': ('cherry-pick', 2, True), 'after a conflicted pick': ('cherry-pick', 1, True),
                  'while a ledger is merged': ('add', 2, False), 'after a ledger is merged': ('add', 2, True),
                  'before the soft reset': ('--soft', 1, False), 'between the soft reset and the commit': ('--soft', 1, True),
                  'after the commit, before the record': ('commit', 2, True), 'before the first reset': ('--hard', 1, False)}
        for name, point in states.items():
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.theirs('theirs', **{ledger: '{"n": 1}\nm1\n'})
                self.commit(self.ws, 'c0', **{ledger: '{"n": 1}\nm0\n', 'n0.md': 'n\n'})
                self.commit(self.ws, 'c1', **{ledger: '{"n": 1}\nm0\nm1\n', 'n1.md': 'n\n'})
                w = self.killed(*point)
                if name == 'during a pick':
                    (w / 'n1.md').write_text('half writ')
                    Path(testenv.sh(w, 'git', 'rev-parse', '--absolute-git-dir').strip(), 'index.lock').write_text('')
                code, text = self.sync('--continue')
                self.assertEqual((code, self.level()), (0, True), text)
                self.assertEqual((self.ws / ledger).read_text(), '{"n": 1}\nm1\nm0\n')
                self.assertEqual(testenv.sh(self.ws, 'git', 'log', '--format=%s', '-3').split(), ['c1', 'c0', 'theirs'])
                self.assertEqual((self.ws / 'n1.md').read_text(), 'n\n')

    def test_a_kill_after_a_settled_conflict_keeps_what_was_settled(self):
        self.settle(self.waiting())
        self.killed('cherry-pick', 1, True, '--continue')
        code, text = self.sync('--continue')
        self.assertEqual((code, (self.ws / 'notes.md').read_text(), (self.ws / 'a.guard').read_text()), (0, 'both\n', 'one\n'), text)

    def test_a_killed_stranding_run_starts_over_and_names_what_it_had_set_aside(self):
        self.theirs('theirs', **{'notes.md': 'theirs\n'})
        self.mine('notes.md', 'mine\n')
        self.commit(self.ws, 'after it', **{'fine.md': 'fine\n'})
        self.killed('cherry-pick', 2, False, '--strand')
        code, text = self.sync('--continue')
        self.assertEqual(code, 2, text)
        self.assertRegex(text, 'commit: .*mine 1')

    def test_a_failure_after_a_settled_conflict_keeps_what_was_settled(self):
        w = self.waiting()
        self.settle(w)
        self.filter('false')
        code, text = self.sync('--continue')
        self.assertEqual(code, 1, text)
        self.assertIn('after it', text)
        self.filter('cat')
        code, text = self.sync('--continue')
        self.assertEqual((code, (self.ws / 'notes.md').read_text()), (0, 'both\n'), text)
        self.assertEqual((self.ws / 'a.guard').read_text(), 'one\n')

    def test_a_settled_conflict_survives_a_colleague_sharing_first(self):
        w = self.waiting()
        self.settle(w)
        self.theirs('late', **{'late.md': 'late\n'})
        code, text = self.sync('--continue')
        self.assertEqual((code, (self.ws / 'notes.md').read_text()), (0, 'both\n'), text)
        self.assertTrue(self.level() and (self.ws / 'late.md').exists() and (self.ws / 'a.guard').exists())

    def test_a_replay_an_older_sync_recorded_is_not_continued(self):
        self.waiting()
        state = self.ws / '.git' / sync.NAME
        state.write_text(''.join(l for l in state.read_text().splitlines(True) if not l.startswith('todo=')))
        before = self.rev('refs/heads/main', self.origin)
        code, text = self.sync('--continue')
        self.assertEqual(code, 1, text)
        self.assertIn('--abort', text)
        self.assertEqual(self.rev('refs/heads/main', self.origin), before)


class Asked(Case):
    mine, filter, replay_folder, killed = Accounted.mine, Accounted.filter, Accounted.replay_folder, Resumed.killed
    LEDGER = Accounted.LEDGER
    KINDS = ('conflict', 'hook', 'git', 'push')

    def hook(self, repo, name, text):
        hook = repo / 'hooks' / name
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f'#!/bin/sh\n{text}\n')
        hook.chmod(0o755)
        return hook

    def stopped(self, kind):
        (self.ws / '.git' / 'info' / 'exclude').write_text('*.ign\n.tmp/\n')
        self.theirs('theirs', **{'notes.md': 'theirs\n', 'b.md': 'theirs\n', self.LEDGER: '{"n": 1}\ntheirs\n',
                                 '.gitattributes': '*.guard filter=guard\n'})
        self.mine('notes.md', 'mine\n')
        second = {'conflict': {'b.md': 'mine\n'}, 'hook': {self.LEDGER: '{"n": 1}\nmine\n'}}
        self.commit(self.ws, 'second', **second.get(kind, {'a.guard': 'one\n'}))
        self.commit(self.ws, 'third', **{'third.md': 'third\n'})
        w = self.replay_folder(self.sync()[1])
        self.addCleanup(shutil.rmtree, w, True)
        (w / 'notes.md').write_text('both\n')
        testenv.sh(w, 'git', 'add', 'notes.md')
        self.repair = lambda: None
        if kind == 'hook':
            refuse = f'git show :{self.LEDGER} | grep -q "^mine$" && {{ echo refused by the hook >&2; exit 1; }}\nexit 0'
            self.repair = self.hook(self.ws / '.git', 'pre-commit', refuse).unlink
        if kind == 'git':
            self.filter('false')
            self.repair = lambda: self.filter('cat')
        if kind == 'push':
            self.repair = self.hook(self.origin, 'pre-receive', 'exit 1').unlink
        code, text = self.sync('--continue')
        self.assertEqual(code, 2 if kind == 'conflict' else 1, text)
        return w

    def shared(self, name):
        return subprocess.run(['git', '-C', str(self.origin), 'show', f'main:{name}'], capture_output=True, text=True).stdout

    def subjects(self):
        return testenv.sh(self.origin, 'git', 'log', '--format=%s', 'main').splitlines()

    def test_a_file_fixed_after_a_hook_refused_is_shared(self):
        for how in ('added', 'committed', 'committed twice'):
            with self.subTest(how):
                self.tearDown()
                self.setUp()
                w = self.stopped('hook')
                (w / self.LEDGER).write_text('{"n": 1}\ntheirs\nMINE\n')
                testenv.sh(w, 'git', 'add', self.LEDGER)
                if how != 'added':
                    testenv.sh(w, 'git', 'commit', '-q', '-m', 'by hand')
                if how == 'committed twice':
                    self.commit(w, 'by hand too', **{self.LEDGER: '{"n": 1}\ntheirs\nMINE\nmore\n'})
                code, text = self.sync('--continue')
                self.assertEqual((code, self.level()), (0, True), text)
                self.assertEqual(self.shared(self.LEDGER), '{"n": 1}\ntheirs\nMINE\n' + 'more\n' * (how == 'committed twice'))
                self.assertEqual((self.shared('notes.md'), self.shared('third.md')), ('both\n', 'third\n'))

    def test_a_stop_a_person_changed_nothing_after_goes_on_once_its_cause_is_gone(self):
        for kind in self.KINDS:
            with self.subTest(kind):
                self.tearDown()
                self.setUp()
                self.stopped(kind)
                self.repair()
                code, text = self.sync('--continue')
                if kind == 'conflict':
                    self.assertEqual(code, 2, text)
                    continue
                self.assertEqual((code, self.level()), (0, True), text)
                self.assertEqual(self.subjects()[:3], ['third', 'second', 'mine 1'])

    def test_a_file_made_by_hand_after_git_failed_is_kept(self):
        for how in ('edited', 'added', 'committed'):
            with self.subTest(how):
                self.tearDown()
                self.setUp()
                w = self.stopped('git')
                self.repair()
                (w / 'a.guard').write_text('by hand\n')
                if how != 'edited':
                    testenv.sh(w, 'git', 'add', '--sparse', 'a.guard')
                if how == 'committed':
                    testenv.sh(w, 'git', 'commit', '-q', '-m', 'by hand')
                code, text = self.sync('--continue')
                if how == 'edited':
                    self.assertEqual((code, (w / 'a.guard').read_text()), (1, 'by hand\n'), text)
                    self.assertIn('a.guard', text)
                    continue
                self.assertEqual((code, self.shared('a.guard')), (0, 'by hand\n'), text)

    def test_work_in_no_commit_stops_every_continue_and_what_the_message_says_works(self):
        for kind in self.KINDS:
            for name in ('new.md', 'kept.ign'):
                with self.subTest(kind=kind, name=name):
                    self.tearDown()
                    self.setUp()
                    w = self.stopped(kind)
                    self.repair()
                    if kind == 'conflict':
                        (w / 'b.md').write_text('both\n')
                        testenv.sh(w, 'git', 'add', 'b.md')
                    (w / name).write_text('by hand\n')
                    for _ in range(2):
                        code, text = self.sync('--continue')
                        self.assertEqual((code, (w / name).read_text()), (1, 'by hand\n'), text)
                        self.assertIn(name, text)
                    testenv.sh(w, 'git', 'add', '-f', '--sparse', name)
                    testenv.sh(w, 'git', 'commit', '-q', '-m', 'by hand')
                    code, text = self.sync('--continue')
                    self.assertEqual((code, self.shared(name)), (0, 'by hand\n'), text)
                    self.assertEqual(self.shared('third.md'), 'third\n')

    def test_a_kill_after_a_settlement_was_taken_over_and_before_its_record_keeps_it(self):
        for text, point in (('both\n', ('commit', 1, True)), ('theirs\n', ('commit', 1, True)), ('theirs\n', ('--hard', 1, False))):
            with self.subTest(text=text, point=point):
                self.tearDown()
                self.setUp()
                w = self.stopped('conflict')
                (w / 'b.md').write_text(text)
                testenv.sh(w, 'git', 'add', 'b.md')
                if text == 'theirs\n' and point[0] == 'commit':
                    with unittest.mock.patch.object(sync.Sync, 'save', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                        self.sync('--continue')
                else:
                    self.killed(*point, '--continue')
                code, said = self.sync('--continue')
                self.assertEqual((code, self.shared('b.md'), self.shared('third.md')), (0, text, 'third\n'), said)

    def test_a_filter_that_fails_after_the_push_loses_nothing_uncommitted_in_the_workspace(self):
        w = self.stopped('git')
        (w / 'a.guard').write_text('by hand\n')
        testenv.sh(w, 'git', 'add', '-f', '--sparse', 'a.guard')
        (self.ws / 'draft.md').write_text('draft\n')
        head = self.rev('HEAD')
        self.kept(w, ['a.guard added, the filter still fails'])
        self.assertFalse((self.ws / 'a.guard').exists(), 'git no longer stops half-way here')
        self.assertEqual((self.rev('HEAD'), self.shared('a.guard'), self.shared('third.md')), (head, 'by hand\n', 'third\n'))

    def test_a_kill_inside_the_commit_of_a_settlement_names_the_lock_git_left(self):
        w = self.stopped('conflict')
        (w / 'b.md').write_text('both\n')
        testenv.sh(w, 'git', 'add', 'b.md')
        lock = Path(testenv.sh(w, 'git', 'rev-parse', '--absolute-git-dir').strip(), 'index.lock')
        lock.write_text('')
        code, text = self.sync('--continue')
        self.assertEqual((code, lock.exists()), (1, True), text)
        lock_named = Path(text.split('lock file: ')[1].strip())
        lock_named.unlink()
        self.assertEqual((self.sync('--continue')[0], self.shared('b.md')), (0, 'both\n'))

    def test_a_folder_a_sync_left_half_done_is_named_as_no_place_for_work(self):
        self.theirs('theirs', **{'theirs.md': 'theirs\n'})
        self.mine('notes.md', 'mine\n')
        w = self.killed('cherry-pick', 1, True)
        code, text = self.sync()
        self.assertEqual(code, 2, text)
        self.assertIn(f'keep nothing of yours in {w}', text)

    SEEDS = range(12)

    def test_whatever_a_person_puts_in_the_folder_is_shared_or_still_there(self):
        for seed in self.SEEDS:
            pick = random.Random(seed)
            kind = self.KINDS[seed % 4]
            with self.subTest(seed=seed, kind=kind):
                self.tearDown()
                self.setUp()
                (self.ws / '.tmp').mkdir()
                self.commit(self.ws, 'plan', **{'plan.md': 'plan\n'})
                testenv.sh(self.ws, 'git', 'push', '-q')
                (self.ws / 'plan.md').write_text('plan, not committed\n')
                (self.ws / 'draft.md').write_text('draft\n')
                late = random.Random(-seed - 1).choice([None, Case.move_the_workspace, Case.half_clean])
                away = self.ws.parent / 'away'
                away.mkdir()
                with unittest.mock.patch.object(tempfile, 'tempdir', str(away if late else self.ws / '.tmp')):
                    w = self.stopped(kind)
                    if pick.random() < .7:
                        self.repair()
                    did, names = [], ['notes.md', 'b.md', 'a.guard', self.LEDGER, 'new.md', 'kept.ign']
                    for n in range(pick.randint(1, 5)):
                        do = pick.choice(['write', 'write', 'add', 'commit', 'drop', 'continue'])
                        name = pick.choice(names)
                        did.append((do, name))
                        if not w.is_dir():
                            break
                        if do == 'write':
                            (w / name).parent.mkdir(parents=True, exist_ok=True)
                            (w / name).write_text(f'by hand {n}\n')
                        elif do == 'continue':
                            self.kept(w, did)
                        else:
                            call = {'add': ['add', '-f', '--sparse', '.'], 'drop': ['cherry-pick', '--abort'],
                                    'commit': ['commit', '-q', '-n', '-m', 'by hand']}[do]
                            subprocess.run(['git', '-C', str(w), *call], capture_output=True)
                    if w.is_dir() and pick.random() < .3:
                        (w / '.git').unlink()
                        did.append('no .git')
                    if w.is_dir():
                        self.kept(w, did)
                    if late and w.is_dir():
                        late(self, w)
                        self.left_for_a_new_folder(w, (seed, late.__name__, did))

    def left_for_a_new_folder(self, w, did):
        before, plan = self.files(w), (self.ws / 'plan.md').read_bytes()
        first, second = self.session(), self.session()
        self.assertEqual((self.files(w), (self.ws / 'plan.md').read_bytes()), (before, plan), did)
        self.assertEqual((str(w) in first[0], str(w) in second[0]), (False, True), (did, first, second))
        self.assertTrue(self.level() if first[1] == 0 else 'did not finish' in second[0], (did, first, second))
        self.assertEqual(list(w.parent.iterdir()), [w], did)

    def kept(self, w, did):
        def files(top, *without):
            return {p.relative_to(top): p.read_bytes() for p in top.rglob('*')
                    if p.is_file() and not any(d in p.relative_to(top).parts for d in without)}
        def uncommitted():
            names = testenv.sh(self.ws, 'git', 'status', '--porcelain', '--untracked-files=all').splitlines()
            return {n.split()[-1]: (self.ws / n.split()[-1]).read_bytes() for n in names if (self.ws / n.split()[-1]).is_file()}
        put, outside, head, drafts = files(w, '.git'), files(self.ws, '.git', '.tmp'), self.rev('HEAD'), uncommitted()
        shared = self.rev('refs/heads/main', self.origin)
        code, text = self.sync('--continue')
        self.assertEqual({n: (self.ws / n).read_bytes() for n in drafts}, drafts, (did, text))
        if code:
            self.assertEqual(self.rev('HEAD'), head, (did, text))
        if shared == self.rev('refs/heads/main', self.origin):
            self.assertEqual(files(self.ws, '.git', '.tmp'), outside, (did, text))
        for path, data in put.items():
            if data.startswith(b'by hand'):
                there = (w / path).read_bytes() if (w / path).is_file() else self.shared(path.as_posix()).encode()
                self.assertEqual(there, data, (did, path, text))


class PutBack(Case):
    LEDGER, FRESH, HELD, NOTES = 'telemetry/events/s1.jsonl', 'telemetry/events/s2.jsonl', 'telemetry/events/s3.jsonl', 'notes.md'
    MINE = {LEDGER: '{"n": 1}\n{"mine": 1}\n', FRESH: '{"n": 5}\n{"mine": 2}\n', HELD: '{"n": 7}\n', NOTES: 'one\ntwo\nmine\n'}
    BOTH = {LEDGER: '{"n": 1}\n{"theirs": 1}\n{"mine": 1}\n', FRESH: '{"n": 5}\n{"n": 6}\n{"mine": 2}\n',
            HELD: '{"n": 7}\n{"n": 8}\n', NOTES: 'one\ntwo\nmine\n'}

    def setUp(self):
        super().setUp()
        self.theirs('theirs', **{self.LEDGER: '{"n": 1}\n{"theirs": 1}\n', self.FRESH: '{"n": 5}\n{"n": 6}\n',
                                 self.HELD: self.BOTH[self.HELD], self.NOTES: 'one\ntwo\n'})
        for rel, text in self.MINE.items():
            (self.ws / rel).write_text(text)
        self.before = self.rev('HEAD')

    def held(self):
        return {rel: (self.ws / rel).read_text() if (self.ws / rel).is_file() else None for rel in self.MINE}

    def sync_with(self, word, at=1, first=lambda: None):
        real, calls, lock = sync.git, [], self.ws / '.git' / 'index.lock'

        def git(cwd, *args):
            if word not in args or Path(cwd).resolve() != self.ws.resolve():
                return real(cwd, *args)
            calls.append(args)
            if len(calls) == 1:
                first()
            if len(calls) == at:
                lock.write_text('')
            try:
                return real(cwd, *args)
            finally:
                lock.unlink(missing_ok=True)
        with unittest.mock.patch.object(sync, 'git', git):
            code, text = self.sync()
        self.assertEqual((code, len(calls)), (1, at), text)
        return text

    def next_one_works(self):
        code, text = self.sync()
        self.assertEqual((code, self.held()), (0, self.BOTH), text)
        self.assertTrue(self.level())

    def test_a_reset_or_a_restore_that_fails_leaves_every_file_as_it_was(self):
        for word in ('--keep', 'restore'):
            with self.subTest(word):
                self.tearDown()
                self.setUp()
                text = self.sync_with(word)
                self.assertEqual((self.held(), self.rev('HEAD')), (self.MINE, self.before), text)
                self.next_one_works()

    def test_a_line_another_session_adds_before_the_reset_fails_stays(self):
        def add():
            with (self.ws / self.LEDGER).open('a') as f:
                f.write('{"late": 1}\n')
        self.sync_with('--keep', first=add)
        self.assertEqual(sorted((self.ws / self.LEDGER).read_text().splitlines()), ['{"late": 1}', '{"mine": 1}', '{"n": 1}'])

    def test_a_commit_that_lands_in_the_reset_and_cannot_be_put_back_loses_no_line(self):
        text = self.sync_with('--keep', at=2, first=lambda: self.commit(self.ws, 'landed', **{'landed.md': 'l\n'}))
        self.assertIn('a commit landed during the reset', text)
        self.assertEqual(self.held(), self.BOTH, text)
        self.next_one_works()

    def test_what_cannot_be_put_back_is_named_with_the_folder_of_its_copy_and_the_rest_is_put_back(self):
        text = self.sync_with('--keep', first=lambda: (self.ws / self.FRESH).mkdir())
        folder = next((self.ws / '.git' / 'trampo-sync-carry').resolve().iterdir())
        self.assertIn('reset -q --keep failed', text)
        self.assertIn(f'{self.FRESH}: could not be put back', text)
        self.assertIn(str(folder), text)
        self.assertIn('{"mine": 2}', (folder / self.FRESH).read_text())
        self.assertEqual(self.held(), {**self.MINE, self.FRESH: None})

    def test_a_commit_that_lands_leaves_every_file_as_it_was_for_the_next_round(self):
        real_git, real_clear, real_round = sync.git, sync.Sync.clear_overlaps, sync.Sync.replay_local

        def land():
            if not (self.ws / 'landed.md').exists():
                self.commit(self.ws, 'landed', **{'landed.md': 'l\n'})

        def git(cwd, *args):
            if '--keep' in args:
                land()
            return real_git(cwd, *args)

        def clear(s):
            real_clear(s)
            land()

        def again(s):
            seen.append(self.held())
            return real_round(s)
        for name, patch in (('before the reset', (sync.Sync, 'clear_overlaps', clear)), ('inside it', (sync, 'git', git))):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                seen = []
                with unittest.mock.patch.object(*patch), unittest.mock.patch.object(sync.Sync, 'replay_local', again):
                    code, text = self.sync()
                self.assertEqual((code, seen, self.held()), (0, [self.MINE] * 2, self.BOTH), text)

    def origin_deleted_one(self):
        self.theirs('v1', **{'gone.md': 'v1\n'})
        self.assertEqual(self.sync()[0], 0)
        self.theirs('v2', **{'gone.md': 'v2\n'})
        testenv.sh(self.other, 'git', 'rm', '-q', 'gone.md')
        testenv.sh(self.other, 'git', 'commit', '-q', '-m', 'gone')
        testenv.sh(self.other, 'git', 'push', '-q')
        (self.ws / 'gone.md').write_text('v2\n')

    def after_the_reset(self, then):
        real = sync.git

        def git(cwd, *args):
            r = real(cwd, *args)
            if '--keep' in args:
                then()
            return r
        return unittest.mock.patch.object(sync, 'git', git)

    def interrupt(self):
        raise KeyboardInterrupt

    def test_a_file_origin_deleted_stays_deleted_after_an_interrupt_once_the_branch_moved(self):
        self.origin_deleted_one()
        with self.after_the_reset(self.interrupt), self.assertRaises(KeyboardInterrupt):
            self.sync()
        self.assertFalse((self.ws / 'gone.md').exists())
        self.assertEqual(self.held(), self.BOTH)
        self.next_one_works()

    def test_a_link_put_there_after_the_reset_is_not_written_through(self):
        outside = Path(self.tmp.name) / 'outside.md'
        outside.write_text('one\n')

        def link():
            (self.ws / self.NOTES).unlink()
            (self.ws / self.NOTES).symlink_to(outside)
        with self.after_the_reset(link):
            code, text = self.sync()
        self.assertEqual((code, outside.read_text(), self.held()), (0, 'one\n', self.BOTH), text)
        self.assertFalse((self.ws / self.NOTES).is_symlink())

    def converted(self):
        self.tearDown()
        self.setUp()
        testenv.sh(self.ws, 'git', 'config', 'core.autocrlf', 'true')

    def test_converted_line_ends_lose_and_double_no_line_when_nothing_fails(self):
        self.converted()
        for _ in range(2):
            self.next_one_works()

    def test_converted_line_ends_lose_and_double_no_line_when_a_step_fails(self):
        for word in ('--keep', 'restore'):
            with self.subTest(word):
                self.converted()
                text = self.sync_with(word)
                self.assertEqual({rel: (self.ws / rel).read_bytes().decode() for rel in self.MINE}, self.MINE, text)
                self.next_one_works()

    def test_converted_line_ends_lose_and_double_no_line_when_a_commit_lands(self):
        land = lambda: self.commit(self.ws, 'landed', **{'landed.md': 'l\n'})
        self.converted()
        text = self.sync_with('--keep', at=2, first=land)
        self.assertEqual(self.held(), self.BOTH, text)
        self.converted()
        real, seen = sync.git, []

        def git(cwd, *args):
            if '--keep' in args and not seen:
                seen.append(land())
            return real(cwd, *args)
        with unittest.mock.patch.object(sync, 'git', git):
            self.next_one_works()

    def test_a_line_another_session_adds_to_a_converted_ledger_doubles_none(self):
        self.converted()

        def add():
            with (self.ws / self.LEDGER).open('a') as f:
                f.write('{"late": 1}\n')
        self.sync_with('--keep', first=add)
        self.assertEqual(sorted((self.ws / self.LEDGER).read_text().splitlines()), ['{"late": 1}', '{"mine": 1}', '{"n": 1}'])

    def test_a_good_sync_adds_only_the_lines_origin_lacks_each_with_its_break_and_keeps_a_plain_files_mode(self):
        (self.ws / self.LEDGER).write_text(self.MINE[self.LEDGER].rstrip('\n'))
        (self.ws / self.FRESH).write_text('{"n": 5}\n{"n": 6}\n\n{"mine": 2}\n{"n": 5}\n')
        for rel in (self.FRESH, self.NOTES):
            (self.ws / rel).chmod(0o600)
        self.next_one_works()
        self.assertEqual([(self.ws / rel).stat().st_mode & 0o077 != 0 for rel in (self.FRESH, self.NOTES)], [True, False])

    def leftovers(self, word):
        for rel in (self.HELD, self.NOTES):
            path = self.ws / rel
            yield path.with_name(f'.{path.name}.{word}.tmp')

    def test_a_leftover_temporary_file_never_ends_up_in_a_file(self):
        for f in self.leftovers(os.getpid()):
            f.write_text('leftover\n')
        self.next_one_works()
        self.assertEqual([f.read_text() for f in self.leftovers(os.getpid())], ['leftover\n'] * 2)

    def test_a_file_or_link_that_has_the_temporary_name_is_not_written_and_stays(self):
        for make in (lambda f: f.write_text('one\n'), lambda f: f.symlink_to(Path(self.tmp.name) / 'outside.md')):
            self.tearDown()
            self.setUp()
            outside = Path(self.tmp.name) / 'outside.md'
            outside.write_text('one\n')
            for f in self.leftovers('taken'):
                make(f)
            with unittest.mock.patch.object(sync.secrets, 'token_hex', lambda n: 'taken'):
                code, text = self.sync()
            self.assertEqual((code, [f.read_text() for f in self.leftovers('taken')], outside.read_text(), self.held()),
                             (1, ['one\n'] * 2, 'one\n', self.BOTH), text)

    def test_a_mode_another_session_set_meanwhile_stays(self):
        self.sync_with('--keep', first=lambda: (self.ws / self.LEDGER).chmod(0o600))
        self.assertEqual(((self.ws / self.LEDGER).stat().st_mode & 0o777, self.held()), (0o600, self.MINE))

    def test_a_private_file_is_never_open_to_others_while_it_is_written(self):
        (self.ws / self.FRESH).chmod(0o600)
        real, seen = os.fdopen, []

        def fdopen(fd, *a, **k):
            seen.append((os.fstat(fd).st_mode & 0o077, os.fstat(fd).st_size))
            return real(fd, *a, **k)
        with unittest.mock.patch.object(sync.os, 'fdopen', fdopen):
            self.sync_with('--keep')
        self.assertIn((0, 0), seen)

    def test_an_interrupt_says_so_when_a_file_cannot_be_put_back(self):
        def first():
            (self.ws / self.FRESH).mkdir()
            self.interrupt()
        text = self.sync_with('--keep', first=first)
        self.assertIn('interrupted', text)
        self.assertIn(f'{self.FRESH}: could not be put back', text)

    def test_a_file_origin_deleted_stays_deleted_when_a_landed_commit_cannot_be_put_back(self):
        self.origin_deleted_one()
        text = self.sync_with('--keep', at=2, first=lambda: self.commit(self.ws, 'landed', **{'landed.md': 'l\n'}))
        self.assertFalse((self.ws / 'gone.md').exists(), text)
        self.next_one_works()
        self.assertFalse((self.ws / 'gone.md').exists())

    def test_a_link_in_place_of_a_file_or_its_folder_is_never_written_through(self):
        outside = Path(self.tmp.name) / 'outside'

        def file():
            (self.ws / self.FRESH).symlink_to(outside / 'x.jsonl')

        def folder():
            shutil.rmtree(self.ws / 'telemetry' / 'events')
            (self.ws / 'telemetry' / 'events').symlink_to(outside)
        for link in (file, folder):
            with self.subTest(link.__name__):
                self.tearDown()
                self.setUp()
                outside = Path(self.tmp.name) / 'outside'
                outside.mkdir()
                (outside / 'x.jsonl').write_text('x\n')
                text = self.sync_with('--keep', first=link)
                self.assertEqual(self.files(outside), {Path('x.jsonl'): b'x\n'})
                self.assertIn(f'{self.FRESH}: could not be put back', text)

    def test_a_file_made_again_has_the_mode_it_had(self):
        modes = {self.LEDGER: 0o600, self.FRESH: 0o755, self.HELD: 0o600, self.NOTES: 0o755}
        for word in ('--keep', 'restore'):
            with self.subTest(word):
                self.tearDown()
                self.setUp()
                for rel, mode in modes.items():
                    (self.ws / rel).chmod(mode)
                self.sync_with(word)
                self.assertEqual({rel: (self.ws / rel).stat().st_mode & 0o777 for rel in modes}, modes)

    def test_a_draft_move_that_fails_names_the_folder_and_the_rest_is_put_back(self):
        self.theirs('drafts', **{'a.md': 'theirs\n', 'b.md': 'theirs\n'})
        for name in ('a.md', 'b.md'):
            (self.ws / name).write_text('mine\n')
            os.utime(self.ws / name, (1, 1))
        real = os.rename

        def rename(src, dst, **kw):
            if src == 'b.md':
                raise OSError(28, 'No space left on device')
            return real(src, dst, **kw)
        with unittest.mock.patch.object(sync.os, 'rename', rename):
            code, text = self.sync()
        folder = next((self.ws / '.git' / 'trampo-sync-aside').resolve().iterdir())
        self.assertEqual((code, self.held(), (folder / 'a.md').read_text(), (self.ws / 'b.md').read_text()),
                         (1, self.MINE, 'mine\n', 'mine\n'), text)
        self.assertIn(str(folder), text)
        self.assertIn('No space left on device', text)

    def test_a_draft_set_aside_leaves_and_keeps_what_a_session_still_writes(self):
        self.theirs('drafts', **{'a.md': 'theirs\n'})
        draft, real = self.ws / 'a.md', os.rename
        draft.write_text('mine\n')
        os.utime(draft, (1, 1))
        with draft.open('a') as held:
            os.utime(draft, (1, 1))

            def rename(src, dst, **kw):
                done = real(src, dst, **kw)
                if src == 'a.md':
                    held.write('one more\n')
                    held.flush()
                return done
            with unittest.mock.patch.object(sync.os, 'rename', rename):
                code, text = self.sync()
        folder = next((self.ws / '.git' / 'trampo-sync-aside').resolve().iterdir())
        self.assertEqual((code, (folder / 'a.md').read_text(), draft.read_text()), (0, 'mine\none more\n', 'theirs\n'), text)

    def test_a_draft_on_another_disk_is_copied_and_then_leaves(self):
        self.theirs('drafts', **{'a.md': 'theirs\n'})
        draft, real = self.ws / 'a.md', os.rename
        draft.write_text('mine\n')
        os.utime(draft, (1, 1))

        def rename(src, dst, **kw):
            if src == 'a.md':
                raise OSError(errno.EXDEV, 'Cross-device link')
            return real(src, dst, **kw)
        with unittest.mock.patch.object(sync.os, 'rename', rename):
            code, text = self.sync()
        folder = next((self.ws / '.git' / 'trampo-sync-aside').resolve().iterdir())
        self.assertEqual((code, (folder / 'a.md').read_text(), draft.read_text()), (0, 'mine\n', 'theirs\n'), text)

    def test_a_draft_that_is_a_link_is_copied_to_another_disk_as_a_link(self):
        self.theirs('drafts', **{'a.md': 'theirs\n'})
        draft, target = self.ws / 'a.md', Path(self.tmp.name) / 'target.md'
        target.write_text('mine\n')
        os.utime(target, (1, 1))
        draft.symlink_to(target)
        with unittest.mock.patch.object(sync.os, 'rename', side_effect=OSError(errno.EXDEV, 'Cross-device link')):
            code, text = self.sync()
        folder = next((self.ws / '.git' / 'trampo-sync-aside').resolve().iterdir())
        self.assertEqual((code, (folder / 'a.md').is_symlink(), draft.read_text(), target.read_text()), (0, True, 'theirs\n', 'mine\n'), text)

    def test_a_folder_that_turns_into_a_link_during_a_sync_costs_no_file_behind_it(self):
        for name, text, old in (('a file origin holds', 'theirs\n', None), ('a draft', 'mine\n', 1)):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.theirs('records', **{'sessions/W-1/a.md': 'theirs\n'})
                record, other = self.ws / 'sessions/W-1', self.ws / 'sessions/W-3'
                for folder, said in ((record, text), (other, 'of W-3\n')):
                    folder.mkdir(parents=True)
                    (folder / 'a.md').write_text(said)
                if old:
                    os.utime(record / 'a.md', (old, old))
                real = sync.Sync.aside

                def aside(s, kind):
                    if not record.is_symlink():
                        record.rename(self.ws / 'sessions/kept')
                        record.symlink_to(other)
                    return real(s, kind)
                with unittest.mock.patch.object(sync.Sync, 'aside', aside):
                    code, said = self.sync()
                self.assertTrue(record.is_symlink())
                self.assertEqual((code, (other / 'a.md').read_text()), (1, 'of W-3\n'), said)

    def test_a_ledger_of_origin_with_no_final_line_break_keeps_one_event_on_a_line(self):
        self.theirs('no break', **{self.LEDGER: '{"n": 1}\n{"theirs": 1}'})
        code, text = self.sync()
        self.assertEqual((code, self.held()), (0, self.BOTH), text)

    def test_an_interrupt_before_the_branch_moved_leaves_every_file_as_it_was(self):
        with self.assertRaises(KeyboardInterrupt):
            self.sync_with('--keep', first=self.interrupt)
        self.assertEqual((self.held(), self.rev('HEAD')), (self.MINE, self.before))

    def test_what_was_not_set_aside_yet_names_no_copy(self):
        text = self.sync_with('restore')
        self.assertNotIn('put back', text)


class RefusedForAYes(Case):
    replay_folder = Accounted.replay_folder
    CONTROL, SECOND = '.mcp.json', 'CLAUDE.md'
    WAY = 'an approver types in a session'

    def setUp(self):
        super().setUp()
        self.ws = self.ws.rename(self.ws.with_name("my o'ws"))
        testenv.sh(self.ws, 'git', 'branch', 'origin/main')
        prepush.install(self.ws)
        self.sitting, self.typed = f'{Path(self.tmp.name).name}-adopt', []
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'tidy-up', '--session', self.sitting])
        self.sid = common.active(self.ws, self.sitting)[0]

    def refused(self, *mode):
        code, text = self.sync(*mode)
        self.assertEqual(code, 1, text)
        self.assertIn('push refused, nothing was sent', text)
        return text

    def steps(self, text):
        return re.findall(r'(?m)^\d+\. (.+)$', text)

    def gate(self, command):
        return hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(self.ws), 'session_id': self.sitting,
                               'transcript_path': testenv.sitting(self.ws, self.sitting, *self.typed)})

    def follow(self, text, settle=None):
        for step in self.steps(text):
            if step.startswith(self.WAY):
                self.typed.append(('human', step.removeprefix(f'{self.WAY}: ')))
                continue
            command = step.partition('   (')[0].replace('<sid>', self.sid)
            self.assertIsNone(self.gate(command), command)
            r = subprocess.run(command, shell=True, cwd=self.tmp.name, capture_output=True, text=True)
            if r.returncode and settle and ' merge ' in command:
                settle()
                continue
            self.assertEqual(r.returncode, 0, f'{command}\n{r.stdout}{r.stderr}')

    def on_origin(self, rel):
        return testenv.sh(self.origin, 'git', 'show', f'main:{rel}')

    def test_the_steps_of_the_refusal_share_the_commits_when_the_team_moved_and_when_it_did_not(self):
        for moved, several in (('', False), ('before', True), ('after', False)):
            with self.subTest(moved=moved, several=several):
                self.tearDown()
                self.setUp()
                self.commit(self.ws, 'before', **{'b.md': 'b\n'})
                self.commit(self.ws, 'by hand', **{self.CONTROL: '{}\n'})
                mine = [self.rev('HEAD')[:10]]
                self.commit(self.ws, 'between', **{'c.md': 'c\n'})
                if several:
                    self.commit(self.ws, 'by hand too', **{self.SECOND: 'x\n'})
                    mine.append(self.rev('HEAD')[:10])
                self.commit(self.ws, 'last', **{'d.md': 'd\n'})
                if moved == 'before':
                    self.theirs('theirs', **{'t.md': 't\n'})
                tip = self.rev('HEAD')
                text = self.refused()
                self.assertEqual(list(dict.fromkeys(re.findall(r'I approve commit (\w+)', text))), mine, text)
                self.assertEqual(self.rev('HEAD'), tip)
                if moved == 'after':
                    self.theirs('theirs', **{'t.md': 't\n'})
                self.follow(text)
                self.assertEqual([self.on_origin(f) for f in ('b.md', self.CONTROL, 'c.md', 'd.md')], ['b', '{}', 'c', 'd'])
                self.assertTrue(self.level())
                self.assertEqual(self.sync()[0], 0)

    def test_a_later_commit_whose_replay_changes_nothing_is_not_named_for_the_one_before_it(self):
        self.theirs('theirs', **{'notes.md': 'one\ntwo\n', 't.md': 't\n'})
        self.commit(self.ws, 'by hand', **{self.CONTROL: '{}\n'})
        mine = self.rev('HEAD')[:10]
        self.commit(self.ws, 'the same line', **{'notes.md': 'one\ntwo\n'})
        text = self.refused()
        self.assertIn('replaying it changes nothing', text)
        self.assertEqual(set(re.findall(r'I approve commit (\w+)', text)), {mine}, text)

    def test_a_commit_that_only_the_teams_move_makes_a_control_change_goes_on_to_the_push_that_names_the_merge(self):
        self.theirs('base', **{'docs/foo.md': 'a\nb\nc\nd\n'})
        testenv.sh(self.ws, 'git', 'pull', '-q')
        self.commit(self.ws, 'mine', **{'docs/foo.md': 'a\nb\nc\nd\nmine\n'})
        (self.other / '.claude/rules').mkdir(parents=True)
        testenv.sh(self.other, 'git', 'mv', 'docs/foo.md', '.claude/rules/foo.md')
        testenv.sh(self.other, 'git', 'commit', '-qm', 'moved')
        testenv.sh(self.other, 'git', 'push', '-q')
        text = self.refused()
        yes, adopt, *steps, push = self.steps(text)
        self.typed.append(('human', yes.removeprefix(f'{self.WAY}: ')))
        self.assertIn('changes no control file', self.gate(adopt))
        self.assertIn('says that the commit changes no control file, go on with the next step', text)
        self.follow('\n'.join(f'1. {s}' for s in steps))
        r = subprocess.run(shlex.split(push), capture_output=True, text=True)
        named = re.search(r'I approve commit (\w+)', r.stderr)[1]
        self.assertEqual(named, self.rev('HEAD')[:10])
        self.typed.append(('human', f'Yes, I approve commit {named}'))
        self.assertIsNone(self.gate(f'python3 -B {HERE}/prepush.py adopt . {named}'))
        self.commit(self.ws, 'ledger', **{f'telemetry/events/{self.sid}.jsonl': None})
        testenv.sh(self.ws, *shlex.split(push))
        self.assertIn('mine', self.on_origin('.claude/rules/foo.md'))

    def test_the_sync_still_refuses_a_commit_adopted_in_this_copy_and_names_the_same_one(self):
        self.commit(self.ws, 'by hand', **{self.CONTROL: '{}\n'})
        self.theirs('theirs', **{'t.md': 't\n'})
        before, first = self.rev('refs/heads/main', self.origin), self.refused()
        self.follow('\n'.join(l for l in first.splitlines() if ' push ' not in l and ' merge ' not in l))
        again = self.refused()
        self.assertEqual(self.steps(again), self.steps(first))
        self.assertEqual(self.rev('refs/heads/main', self.origin), before)
        self.follow('\n'.join(l for l in again.splitlines() if ' commit -m ' not in l))
        self.assertEqual(self.on_origin(self.CONTROL), '{}')

    def test_a_second_change_nobody_approved_is_still_refused_at_the_last_step(self):
        self.commit(self.ws, 'by hand', **{self.CONTROL: '{}\n'})
        text = self.refused()
        self.commit(self.ws, 'by hand later', **{self.SECOND: 'x\n'})
        *steps, push = self.steps(text)
        self.follow('\n'.join(f'1. {s}' for s in steps))
        r = subprocess.run(shlex.split(push), capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(self.SECOND, r.stderr)
        self.assertNotIn(self.WAY, r.stderr)

    def test_a_commit_changed_after_the_yes_is_still_refused(self):
        self.commit(self.ws, 'by hand', **{self.CONTROL: '{}\n'})
        *steps, push = self.steps(self.refused())
        testenv.sh(self.ws, 'git', 'commit', '-q', '--amend', '-m', 'by hand, other words')
        self.typed.append(('human', steps[0].removeprefix(f'{self.WAY}: ')))
        self.assertIsNone(self.gate(steps[1]))
        self.commit(self.ws, 'ledger', **{f'telemetry/events/{self.sid}.jsonl': None})
        self.assertNotEqual(subprocess.run(shlex.split(push), capture_output=True).returncode, 0)

    def test_a_refusal_for_another_reason_reads_as_before(self):
        self.commit(self.ws, 'claim', **{'memory/shared/x.md': '## The export job is enabled\n\nIt runs.\n'})
        text = self.refused()
        self.assertIn('claims live state', text)
        self.assertTrue(text.rstrip('\n').endswith('The commits of this replay were not shared. They are still on the branch. Settle what is named above, '
                                      f'commit, then run sync.py {self.ws.resolve()} again'), text)
        self.assertEqual(self.steps(text), [])

    def test_every_commit_is_named_when_the_refusal_is_too_long_to_show_whole(self):
        mine = []
        for n in range(4):
            self.commit(self.ws, f'by hand {n}', **{f'.claude/rules/r{n}.md': 'x\n'})
            mine.append(self.rev('HEAD')[:10])
        with unittest.mock.patch.object(sync, 'REFUSAL_MAX', 600):
            text = self.refused()
        self.assertNotIn('r3.md', text)
        self.assertEqual([s.split()[-1] for s in self.steps(text) if s.startswith(self.WAY)], mine)

    def test_a_branch_rewritten_during_the_sync_gets_no_steps_for_a_commit_it_no_longer_holds(self):
        self.commit(self.ws, 'by hand', **{self.CONTROL: '{}\n'})
        self.commit(self.ws, 'by hand too', **{self.SECOND: 'x\n'})
        real = sync.Sync.stop_on_refusal

        def rewritten(s, *args):
            testenv.sh(self.ws, 'git', 'commit', '-q', '--amend', '-m', 'other words')
            real(s, *args)
        with unittest.mock.patch.object(sync.Sync, 'stop_on_refusal', rewritten):
            text = self.refused()
        self.assertEqual(self.steps(text), [])
        self.assertIn('The next refusal names', text)
        self.follow(self.refused())
        self.assertEqual((self.on_origin(self.CONTROL), self.on_origin(self.SECOND)), ('{}', 'x'))

    def test_a_replay_finished_by_continue_after_a_kill_points_to_the_next_sync_and_its_steps_work(self):
        self.commit(self.ws, 'by hand', **{self.CONTROL: '{}\n'})
        with unittest.mock.patch.object(sync.Sync, 'send', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.sync()
        text = self.refused('--continue')
        self.assertEqual(self.steps(text), [])
        self.assertIn('The next refusal names', text)
        self.follow(self.refused())
        self.assertEqual(self.on_origin(self.CONTROL), '{}')

    def test_a_push_the_team_overtook_goes_through_when_repeated_from_the_step_named(self):
        self.commit(self.ws, 'by hand', **{self.CONTROL: '{}\n'})
        text = self.refused()
        steps = self.steps(text)
        with self.assertRaises(AssertionError):
            self.follow('\n'.join(f'1. {s}' for s in steps[:-1]))
            self.theirs('theirs', **{'t.md': 't\n'})
            self.follow(f'1. {steps[-1]}')
        again = int(re.search(r'repeat from step (\d+)', text)[1])
        self.assertIn(' fetch ', steps[again - 1])
        self.follow('\n'.join(f'1. {s}' for s in steps[again - 1:]))
        self.assertEqual((self.on_origin(self.CONTROL), self.on_origin('t.md')), ('{}', 't'))

    def test_a_merge_of_two_changes_to_one_control_file_is_refused_until_it_has_its_own_yes(self):
        self.theirs('base', **{self.SECOND: 'a\n'})
        testenv.sh(self.ws, 'git', 'pull', '-q')
        self.commit(self.ws, 'by hand', **{self.SECOND: 'mine\n'})
        text = self.refused()
        self.assertIn('needs a yes of its own', text)
        self.theirs('theirs', **{self.SECOND: 'theirs\n'})
        *steps, push = self.steps(text)

        def settle():
            (self.ws / self.SECOND).write_text('both\n')
            testenv.sh(self.ws, 'git', 'commit', '-qa', '--no-edit')
        self.follow('\n'.join(f'1. {s}' for s in steps), settle)
        r = subprocess.run(shlex.split(push), capture_output=True, text=True)
        self.assertIn(f'I approve commit {self.rev("HEAD")[:10]}', r.stderr)

    def settled_with_more(self):
        self.theirs('theirs', **{'notes.md': 'theirs\n'})
        self.commit(self.ws, 'mine', **{'notes.md': 'mine\n'})
        self.began = self.rev('HEAD')
        w = self.replay_folder(self.sync()[1])
        testenv.sh(w, 'git', 'sparse-checkout', 'disable')
        (w / 'notes.md').write_text('both\n')
        (w / self.SECOND).write_text('only there\n')
        testenv.sh(w, 'git', 'add', 'notes.md', self.SECOND)
        return w

    def follow_there(self, text, w):
        named = re.search(r'I approve commit (\w+)', text)[1]
        self.assertEqual(named, self.rev('HEAD', w)[:10], text)
        self.assertEqual(self.steps(text), [])
        self.assertIn('commit the session ledger in your own copy', text)
        self.typed.append(('human', f'Yes, I approve commit {named}'))
        command = shlex.join(['python3', '-B', str(HERE / 'prepush.py'), 'adopt', str(self.ws), named])
        self.assertIsNone(self.gate(command))
        self.assertEqual(subprocess.run(command, shell=True, capture_output=True).returncode, 0)
        ledger = f'telemetry/events/{self.sid}.jsonl'
        self.commit(self.ws, 'ledger', **{ledger: None})
        pick = re.search(r"'(git -C .+? cherry-pick) <commit>'", text)[1]
        made = testenv.sh(self.ws, 'git', 'rev-list', '--reverse', f'{self.began}..HEAD', '--', ledger).split()
        for commit in made if 'every commit of that ledger made since this replay began into the folder, oldest first and none twice' in text else made[-1:]:
            testenv.sh(w, *shlex.split(pick), commit)

    def test_every_ledger_commit_made_since_the_replay_began_goes_into_the_folder_also_when_the_ledger_was_shared_before(self):
        for tracked in (False, True):
            with self.subTest(tracked=tracked):
                self.tearDown()
                self.setUp()
                ledger = f'telemetry/events/{self.sid}.jsonl'
                if tracked:
                    self.commit(self.ws, 'ledger before', **{ledger: None})
                w = self.settled_with_more()
                text = self.refused('--continue')
                with (self.ws / ledger).open('a') as f:
                    f.write('{"ev": "note"}\n')
                self.commit(self.ws, 'ledger at the end of the turn', **{ledger: None})
                self.follow_there(text, w)
                text = self.sync('--continue')[1]
                self.assertEqual((self.on_origin(self.SECOND), self.on_origin('notes.md')), ('only there', 'both'), text)
                self.assertEqual(self.on_origin(ledger), (self.ws / ledger).read_text().strip())

    def test_more_put_into_a_settled_commit_is_shared_by_the_way_the_text_names_also_when_the_team_moved_again(self):
        w = self.settled_with_more()
        first = self.refused('--continue')
        self.follow_there(first, w)
        self.theirs('late', **{'late.md': 'l\n'})
        renamed = re.search(r'I approve commit (\w+)', self.refused('--continue'))[1]
        self.assertNotIn(renamed, first)
        self.assertEqual(renamed, self.rev('HEAD~1', w)[:10])
        self.typed.append(('human', f'Yes, I approve commit {renamed}'))
        self.assertIsNone(self.gate(f'python3 -B {HERE}/prepush.py adopt . {renamed}'))
        self.commit(self.ws, 'ledger again', **{f'telemetry/events/{self.sid}.jsonl': None})
        testenv.sh(w, 'git', 'cherry-pick', self.rev('HEAD'))
        text = self.sync('--continue')[1]
        self.assertEqual((self.on_origin(self.SECOND), self.on_origin('notes.md')), ('only there', 'both'), text)

    def test_a_commit_made_only_in_the_replay_folder_is_named_as_it_is_there_and_shared_the_same_way(self):
        self.theirs('theirs', **{'notes.md': 'theirs\n'})
        self.commit(self.ws, 'mine', **{'notes.md': 'mine\n'})
        self.began = self.rev('HEAD')
        w = self.replay_folder(self.sync()[1])
        (w / 'notes.md').write_text('both\n')
        testenv.sh(w, 'git', 'commit', '-qam', 'mine')
        testenv.sh(w, 'git', 'sparse-checkout', 'disable')
        self.commit(w, 'control only there', **{self.SECOND: 'only there\n'})
        self.follow_there(self.refused('--continue'), w)
        text = self.sync('--continue')[1]
        self.assertEqual((self.on_origin(self.SECOND), self.on_origin('notes.md')), ('only there', 'both'), text)


class Push(Case):
    mine, replay_folder = Accounted.mine, Accounted.replay_folder
    REFUSE = 'if git log --format=%s origin/main..HEAD | grep -q BAD && ! git log --format=%s origin/main..HEAD | grep -q FIX; ' \
             'then echo "the check says: BAD needs FIX" >&2; exit 1; fi'
    REFUSAL = 'the check says: BAD needs FIX'

    def hook(self, text, top=None):
        hook = top / 'hooks' / 'pre-receive' if top else self.ws / '.git' / 'hooks' / 'pre-push'
        hook.parent.mkdir(exist_ok=True)
        ran = Path(self.tmp.name) / 'ran'
        ran.write_text('')
        hook.write_text(f'#!/bin/sh\necho x >> "{ran}"\nunset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX\n{text}\nexit 0\n')
        hook.chmod(0o755)
        self.times = lambda: len(ran.read_text().split())
        return hook

    def lands(self, name, once=True):
        return (f'n=$(git -C "{self.ws}" rev-list --count HEAD)\n[ -e "{self.ws}/{name}" ] && {str(once).lower()} || {{ '
                f'echo "$n" > "{self.ws}/{name}"; git -C "{self.ws}" add {name}; git -C "{self.ws}" commit -q -m "landed $n" -- {name}; }}')

    def subjects(self):
        return testenv.sh(self.origin, 'git', 'log', '--format=%s', 'main').splitlines()

    def share(self, *mode):
        code, text = self.sync(*mode)
        self.assertEqual((code, self.level()), (0, True), text)
        self.assertEqual(len(self.subjects()), len(set(self.subjects())), 'a commit was sent twice')
        return text

    def waiting(self):
        return (self.ws / '.git' / sync.NAME).exists()

    def conflict(self):
        self.theirs('theirs', **{'notes.md': 'theirs\n'})
        self.commit(self.ws, 'BAD mine', **{'notes.md': 'mine\n'})
        w = self.replay_folder(self.sync()[1])
        (w / 'notes.md').write_text('both\n')
        testenv.sh(w, 'git', 'add', 'notes.md')
        return w

    def pushes(self, *then):
        real, then = subprocess.run, list(then)

        def run(args, *a, **kw):
            r = real(args, *a, **kw)
            if 'push' in args and args[0] == 'git' and '-q' in args and then:
                end = then.pop(0)
                if isinstance(end, int):
                    return subprocess.CompletedProcess(args, end, b'', b'')
                raise end
            return r
        return unittest.mock.patch.object(sync.subprocess, 'run', run)

    def test_a_push_the_check_refuses_is_tried_once_and_the_next_sync_starts_over(self):
        self.hook(self.REFUSE)
        self.commit(self.ws, 'BAD b', **{'b.md': 'b\n'})
        before = self.rev('refs/heads/main', self.origin)
        code, text = self.sync()
        self.assertEqual((code, self.times(), text.count(self.REFUSAL), self.waiting()), (1, 1, 1, False), text)
        self.assertIn('commit, then run sync.py', text)
        self.assertNotIn('Before that', text)
        self.commit(self.ws, 'good c', **{'c.md': 'c\n'})
        code, text = self.sync()
        self.assertEqual((code, text.count(self.REFUSAL), self.rev('refs/heads/main', self.origin)), (1, 1, before), text)
        self.commit(self.ws, 'FIX b', **{'b.md': 'fixed\n'})
        self.share()
        self.assertEqual(self.subjects()[:3], ['FIX b', 'good c', 'BAD b'])

    def test_a_refusal_the_hook_prints_to_its_output_or_in_other_bytes_is_shown(self):
        for line, shown in (('echo "said on stdout"', 'said on stdout'), (r"printf 'caf\351 refused\n' >&2", 'refused')):
            with self.subTest(line):
                self.hook(f'{line}; exit 1')
                self.commit(self.ws, 'b', **{'b.md': line})
                code, text = self.sync()
                self.assertEqual((code, text.count(shown), self.waiting()), (1, 1, False), text)

    def test_a_push_the_server_refuses_is_tried_once(self):
        hook = self.hook('echo no from the server >&2; exit 1', self.origin)
        self.mine('b.md', 'b\n')
        code, text = self.sync()
        self.assertEqual((code, self.times(), text.count('no from the server'), self.waiting()), (1, 1, 1, False), text)
        hook.unlink()
        self.share()

    def test_origin_that_moves_during_a_refused_check_is_replayed_on_and_the_text_is_shown_once(self):
        other = f'[ -e "{self.other}/late.md" ] || {{ cd "{self.other}"; echo l > late.md; git add late.md; git commit -q -m late; git push -q; }}'
        self.hook(f'{other}\necho no from the check >&2; exit 1')
        self.mine('b.md', 'b\n')
        code, text = self.sync()
        self.assertEqual((code, self.times(), text.count('no from the check'), self.waiting()), (1, 2, 1, False), text)
        self.assertEqual(self.subjects()[0], 'late')
        self.hook('')
        self.share()

    def test_origin_that_moves_during_every_push_stops_with_everything_kept(self):
        self.hook(f'cd "{self.other}"; git commit -q --allow-empty -m "late $(git rev-list --count HEAD)"; git push -q')
        self.mine('b.md', 'b\n')
        code, text = self.sync()
        self.assertEqual((code, self.times(), self.waiting()), (1, sync.PUSH_ATTEMPTS, False), text)
        self.assertIn('moved each time', text)
        self.hook('')
        self.share()

    def test_a_settled_conflict_whose_push_is_refused_is_kept_until_it_is_shared(self):
        self.hook(self.REFUSE)
        w = self.conflict()
        code, text = self.sync('--continue')
        self.assertEqual((code, self.times(), text.count(self.REFUSAL), w.is_dir()), (1, 1, 1, True), text)
        self.commit(self.ws, 'FIX b', **{'fix.md': 'fix\n'})
        code, text = self.sync()
        self.assertEqual(code, 2, text)
        self.assertIn('--abort, which drops the conflict', text)
        self.assertEqual(self.sync('--strand')[0], 2)
        for _ in range(2):
            self.assertEqual((self.session()[1], (w / 'notes.md').read_text()), (2, 'both\n'))
        self.assertIn('already waiting', self.session()[0])
        self.assertEqual((self.sync('--continue')[0], w.is_dir()), (1, True))
        testenv.sh(w, 'git', 'cherry-pick', self.rev('HEAD'))
        code, text = self.sync('--continue')
        self.assertEqual((code, self.subjects()[:2]), (1, ['FIX b', 'BAD mine']), text)
        self.assertRegex(text, 'Before that, this sync shared the commits up to .*BAD mine')
        code, text = self.sync()
        self.assertEqual(code, 2, text)
        w = self.replay_folder(text)
        (w / 'notes.md').write_text('both\n')
        testenv.sh(w, 'git', 'add', 'notes.md')
        self.share('--continue')
        self.assertEqual((self.ws / 'notes.md').read_text(), 'both\n')
        self.assertEqual(self.subjects()[:2], ['FIX b', 'BAD mine'])

    def test_a_settled_conflict_stays_settled_when_origin_moves_before_the_refusal(self):
        self.hook(self.REFUSE)
        w = self.conflict()
        self.theirs('late', **{'late.md': 'late\n'})
        code, text = self.sync('--continue')
        self.assertEqual((code, (w / 'notes.md').read_text()), (1, 'both\n'), text)
        self.assertEqual((self.session()[1], w.is_dir()), (2, True))
        self.assertEqual((self.sync('--abort')[0], w.is_dir(), self.waiting()), (0, False, False))

    def test_a_session_start_keeps_a_conflict_settled_and_not_continued_and_drops_one_nobody_touched(self):
        w = self.conflict()
        self.assertEqual((self.session()[1], w.is_dir()), (2, True))
        testenv.sh(w, 'git', 'checkout', '-q', '--conflict=merge', 'notes.md')
        self.assertEqual((self.session()[1], w.is_dir()), (2, False))

    def test_a_record_of_an_older_sync_is_taken_as_settled(self):
        self.hook(self.REFUSE)
        w = self.conflict()
        self.sync('--continue')
        state = self.ws / '.git' / sync.NAME
        state.write_text(''.join(l for l in state.read_text().splitlines(True) if not l.startswith('by_hand=')))
        self.assertEqual((self.sync('--continue')[0], self.session()[1], w.is_dir()), (1, 2, True))

    def test_a_push_that_fails_with_origin_out_of_reach_keeps_the_replay(self):
        for settled in (False, True):
            with self.subTest(settled=settled), unittest.mock.patch.object(sync.time, 'sleep'):
                self.tearDown()
                self.setUp()
                away = self.origin.with_name('away.git')
                self.conflict() if settled else self.mine('b.md', 'b\n')
                self.hook(f'mv "{self.origin}" "{away}"; exit 1')
                code, text = self.sync(*['--continue'] * settled)
                self.assertEqual((code, self.waiting()), (1, True), text)
                self.assertIn('not known whether', text)
                away.rename(self.origin)
                self.hook('')
                self.share('--continue')

    def test_a_session_start_with_origin_out_of_reach_names_no_folder_it_removed(self):
        away = self.origin.with_name('away.git')
        self.mine('b.md', 'b\n')
        self.hook(f'mv "{self.origin}" "{away}"; exit 1')
        with unittest.mock.patch.object(sync.time, 'sleep'):
            code, text = self.sync('--session')
        self.assertEqual((code, self.waiting()), (1, False), text)
        self.assertNotIn('--continue', text)
        self.assertIn('not known whether', text)
        away.rename(self.origin)
        self.hook('')
        self.share()

    def test_a_push_killed_after_origin_took_it_is_shared(self):
        self.mine('b.md', 'b\n')
        with self.pushes(-9):
            text = self.share()
        self.assertNotIn('rejected', text)

    def test_a_push_killed_before_origin_took_it_is_not_reported_as_shared(self):
        self.mine('b.md', 'b\n')
        self.hook('exit 1')
        with self.pushes(-9):
            code, text = self.sync()
        self.assertEqual((code, self.level()), (1, False), text)
        self.assertNotIn('Before that', text)

    def test_a_commit_that_lands_during_the_push_is_sent_by_the_same_sync(self):
        self.hook(self.lands('landed.md'))
        self.mine('b.md', 'b\n')
        self.share()
        self.assertRegex(' '.join(self.subjects()[:2]), r'^landed \d+ mine 1$')

    def test_commits_that_land_while_a_settled_conflict_is_shared_wait_for_the_next_sync(self):
        self.hook(self.lands('landed.md'))
        self.conflict()
        code, text = self.sync('--continue')
        self.assertEqual((code, self.times(), self.waiting(), self.subjects()[0]), (1, 1, False, 'BAD mine'), text)
        self.assertIn('run sync.py', text)
        self.assertRegex(text, 'Before that, this sync shared the commits up to .*BAD mine')
        self.assertRegex(testenv.sh(self.ws, 'git', 'log', '-1', '--format=%s'), 'landed')

    def test_a_sync_killed_right_after_its_push_sends_nothing_twice(self):
        for settled in (False, True):
            with self.subTest(settled=settled):
                self.tearDown()
                self.setUp()
                self.conflict() if settled else self.mine('notes.md', 'mine\n')
                with self.pushes(KeyboardInterrupt()), self.assertRaises(KeyboardInterrupt):
                    self.sync(*['--continue'] * settled)
                self.theirs('late', **{'late.md': 'late\n'})
                self.share('--continue')
                self.assertEqual(self.subjects()[0], 'late')

    def test_a_commit_set_aside_is_kept_and_starts_no_other_round(self):
        self.hook(self.lands('landed.md'))
        self.theirs('theirs', **{'notes.md': 'theirs\n'})
        self.mine('notes.md', 'mine\n')
        self.commit(self.ws, 'after it', **{'fine.md': 'fine\n'})
        stranded = self.rev('HEAD~1')
        code, text = self.sync('--strand')
        self.assertEqual((code, self.times(), self.subjects()[0]), (1, 1, 'after it'), text)
        self.assertIn('but for 1 that could not be replayed', text)
        self.share('--strand')
        refs = testenv.sh(self.ws, 'git', 'for-each-ref', '--sort=refname', '--format=%(refname)', 'refs/sync/stranded/').split()
        testenv.sh(self.ws, 'git', 'merge-base', '--is-ancestor', stranded, refs[-1])
        self.assertIn('mine 1', (self.ws / '.git' / 'trampo-sync-stranded.txt').read_text())
        self.assertNotIn('mine 1', self.subjects())

    def test_a_shared_change_a_colleague_took_back_or_went_on_with_is_not_sent_again(self):
        rows = [f'line {n}' for n in range(12)]
        text = lambda first='line 0', last='line 11': '\n'.join([first, *rows[1:-1], last]) + '\n'
        for then in ('line 11', 'further'):
            with self.subTest(then):
                self.tearDown()
                self.setUp()
                self.theirs('base', **{'f.md': text()})
                self.assertEqual(self.sync()[0], 0)
                self.commit(self.ws, 'first line', **{'f.md': text('mine')})
                self.commit(self.ws, 'last line', **{'f.md': text('mine', 'same')})
                self.theirs('last line, theirs', **{'f.md': text(last='same')})
                self.theirs('then', **{'f.md': text(last=then)})
                self.share()
                self.assertEqual((self.ws / 'f.md').read_text(), text('mine', then))

    def test_commits_that_land_during_every_push_stop_after_a_few_rounds_and_say_what_was_shared(self):
        self.hook(self.lands('landed.md', once=False))
        self.mine('b.md', 'b\n')
        code, text = self.sync()
        self.assertEqual((code, self.times(), self.waiting()), (1, sync.ROUNDS, False), text)
        self.assertRegex(text, 'Before that, this sync shared the commits up to .*landed')
        self.assertIn('mine 1', self.subjects())
        self.hook('')
        self.share()

    def test_a_commit_that_lands_and_is_refused_is_told_apart_from_what_was_shared(self):
        self.hook(f'{self.REFUSE}\n' + self.lands('landed.md').replace('"landed $n"', '"BAD landed"'))
        self.mine('b.md', 'b\n')
        code, text = self.sync()
        self.assertEqual((code, self.waiting(), self.subjects()[0]), (1, False, 'mine 1'), text)
        self.assertIn(self.REFUSAL, text)
        self.assertRegex(text, 'Before that, this sync shared the commits up to .*mine 1')
        self.commit(self.ws, 'FIX', **{'b.md': 'fixed\n'})
        self.share()

    def test_commits_that_land_at_any_other_step_are_sent_by_the_same_sync(self):
        real_git = sync.git

        def late():
            if not (self.ws / 'landed.md').exists():
                self.commit(self.ws, 'landed', **{'landed.md': 'l\n'})

        def git(cwd, *args):
            if '--keep' in args:
                late()
            return real_git(cwd, *args)

        def after(name):
            real = getattr(sync.Sync, name)

            def step(s, *a):
                r = real(s, *a)
                late()
                return r
            return unittest.mock.patch.object(sync.Sync, name, step)
        steps = {**{n: lambda n=n: after(n) for n in ('replay', 'remove_worktree', 'clear_overlaps')},
                 'the reset': lambda: unittest.mock.patch.object(sync, 'git', git)}
        for name, patch in steps.items():
            for mode in ((), ('--strand',)):
                with self.subTest(name, mode=mode):
                    self.tearDown()
                    self.setUp()
                    self.theirs('theirs', **{'telemetry/events/s1.jsonl': '{"n": 1}\n{"n": 2}\n'})
                    self.mine('b.md', 'b\n')
                    with (self.ws / 'telemetry/events/s1.jsonl').open('a') as f:
                        f.write('{"n": 3}\n')
                    with patch():
                        self.share(*mode)
                    self.assertEqual(self.subjects()[:3], ['landed', 'mine 1', 'theirs'])
                    self.assertEqual((self.ws / 'telemetry/events/s1.jsonl').read_text(), '{"n": 1}\n{"n": 2}\n{"n": 3}\n')

    def toggled(self, *texts, start='off'):
        self.theirs('status', **{'status.md': f'{start}\n'})
        self.assertEqual(self.sync()[0], 0)
        for n, text in enumerate(texts):
            self.commit(self.ws, f'{text} {n}', **{'status.md': f'{text}\n'})

    def lands_text(self, text, then=''):
        once = self.ws / '.git' / 'once'
        self.hook(f'[ -e "{once}" ] || {{ touch "{once}"; echo {text} > "{self.ws}/status.md"; '
                  f'git -C "{self.ws}" commit -q -m "{text} for good" -- status.md; {then}\n}}')

    def stands(self, text, *mode):
        code, said = self.sync(*mode)
        shown = testenv.sh(self.origin, 'git', 'show', 'main:status.md')
        self.assertEqual((code, self.level(), shown.strip(), (self.ws / 'status.md').read_text()), (0, True, text, f'{text}\n'), said)
        return said

    def test_a_toggle_that_lands_during_the_push_stands(self):
        for texts, last in ((('on', 'off'), 'on'), (('on', 'off', 'on'), 'off'), (('on',), 'off')):
            for mode in ((), ('--strand',)):
                with self.subTest(texts, mode=mode):
                    self.tearDown()
                    self.setUp()
                    self.toggled(*texts)
                    self.theirs('theirs', **{'t.md': 't\n'})
                    self.lands_text(last)
                    self.stands(last, *mode)

    def test_a_toggle_committed_after_a_sync_that_shared_and_stopped_stands(self):
        for texts, last in ((('on', 'off'), 'on'), (('on', 'off', 'on'), 'off')):
            with self.subTest(texts):
                self.tearDown()
                self.setUp()
                self.toggled(*texts)
                self.theirs('theirs', **{'notes.md': 'theirs\n'})
                (self.ws / 'notes.md').write_text('mine, not committed\n')
                os.utime(self.ws / 'notes.md', (time.time() + 60,) * 2)
                self.assertEqual(self.sync()[0], 1)
                testenv.sh(self.ws, 'git', 'checkout', '--', 'notes.md')
                self.commit(self.ws, 'for good', **{'status.md': f'{last}\n'})
                self.stands(last)

    def test_a_revert_of_a_revert_that_lands_during_the_push_stands(self):
        self.toggled('on')
        testenv.sh(self.ws, 'git', 'revert', '--no-edit', 'HEAD')
        once = self.ws / '.git' / 'once'
        self.hook(f'[ -e "{once}" ] || {{ touch "{once}"; git -C "{self.ws}" revert --no-edit HEAD >/dev/null; }}')
        self.stands('on')

    def test_a_colleagues_same_change_before_the_push_does_not_stand_in_for_a_later_one(self):
        self.toggled('on', 'off')
        self.theirs('their on', **{'status.md': 'on\n'})
        self.lands_text('on')
        self.assertIn('already shared', self.stands('on'))

    def test_a_colleagues_same_change_after_the_push_stands_for_the_one_that_landed(self):
        self.toggled('on', 'off')
        once = self.ws / '.git' / 'theirs'
        self.lands_text('on')
        real = sync.Sync.send

        def send(s):
            real(s)
            if not once.exists():
                once.write_text('')
                self.theirs('their on', **{'status.md': 'on\n'})
        with unittest.mock.patch.object(sync.Sync, 'send', send):
            self.stands('on')
        self.assertEqual(self.subjects()[0], 'their on')

    def test_a_refused_push_at_a_session_start_leaves_nothing_waiting_and_is_told_at_the_next(self):
        self.hook(self.REFUSE)
        self.commit(self.ws, 'BAD b', **{'b.md': 'b\n'})
        self.assertEqual((self.session()[1], self.times(), self.waiting()), (1, 1, False))
        self.commit(self.ws, 'FIX b', **{'c.md': 'c\n'})
        text, code = self.session()
        self.assertEqual((code, text.count(self.REFUSAL), self.level()), (0, 1, True), text)

    def test_a_stranded_commit_the_branch_still_holds_is_no_part_of_what_was_shared(self):
        self.hook(self.lands('landed.md', once=False))
        self.theirs('theirs', **{'notes.md': 'theirs\n'})
        self.mine('notes.md', 'mine\n')
        self.commit(self.ws, 'after it', **{'fine.md': 'fine\n'})
        code, text = self.sync('--strand')
        self.assertEqual(code, 1, text)
        self.assertIn('but for 1 that could not be replayed', text)
        self.hook('')
        code, text = self.sync()
        self.assertEqual(code, 2, text)
        self.assertRegex(text, 'commit: .*mine 1')


class Backend(http.server.BaseHTTPRequestHandler):
    def answer(self):
        path, _, query = self.path.partition('?')
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        still = self.server.still and self.server.still[0] in self.path and self.server.still.pop(0)
        if not still or self.command == 'POST':
            env = {**os.environ, 'GIT_PROJECT_ROOT': self.server.root, 'GIT_HTTP_EXPORT_ALL': '1', 'PATH_INFO': path, 'QUERY_STRING': query,
                   'REQUEST_METHOD': self.command, 'CONTENT_TYPE': self.headers.get('Content-Type', ''), 'CONTENT_LENGTH': str(len(body)),
                   'HTTP_CONTENT_ENCODING': self.headers.get('Content-Encoding', ''), 'GIT_PROTOCOL': self.headers.get('Git-Protocol', '')}
            head, _, said = subprocess.run(['git', 'http-backend'], input=body, env=env, capture_output=True).stdout.partition(b'\r\n\r\n')
        if still:
            self.server.stalls.append(self.path)
            self.server.over.wait(60)
            return
        self.wfile.write(b'HTTP/1.0 200 OK\r\n' + head + b'\r\n\r\n' + said)

    do_GET = do_POST = answer

    def log_message(self, *_):
        pass


class Limit:
    def __init__(self, seconds, applies):
        self.seconds, self.applies = seconds, applies

    def __iter__(self):
        return iter(('-c', 'http.lowSpeedLimit=1', '-c', f'http.lowSpeedTime={self.seconds if self.applies() else 60}'))


class Stalled(Case):
    subjects, share, hook, waiting = Push.subjects, Push.share, Push.hook, Push.waiting

    def limit(self, seconds, applies=None):
        patch = unittest.mock.patch.object(sync, 'NET_LIMIT', Limit(seconds, applies or (lambda: self.server.still)))
        patch.start()
        self.addCleanup(patch.stop)

    def setUp(self):
        super().setUp()
        server = self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Backend)
        server.root, server.still, server.stalls, server.over = str(self.origin.parent), [], [], threading.Event()
        threading.Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
        for end in (server.server_close, server.shutdown, server.over.set):
            self.addCleanup(end)
        for patch in (unittest.mock.patch.object(sync.time, 'sleep'), unittest.mock.patch.dict(os.environ, {'no_proxy': '*'})):
            patch.start()
            self.addCleanup(patch.stop)
        testenv.sh(self.origin, 'git', 'config', 'http.receivepack', 'true')
        testenv.sh(self.ws, 'git', 'remote', 'set-url', 'origin', f'http://127.0.0.1:{server.server_port}/origin.git')
        self.share()
        self.commit(self.ws, 'mine', **{'b.md': 'b\n'})

    def test_a_network_that_stays_dead_ends_the_sync_with_the_lock_free_and_the_next_one_shares(self):
        self.limit(1)
        self.server.still += ['git-upload-pack'] * 5
        code, text = self.sync()
        self.assertEqual((code, len(self.server.stalls), self.waiting()), (1, 5, False), text)
        self.assertFalse((self.ws / '.git' / 'trampo-sync.lock').exists())
        self.assertIn('network', text)
        self.share()

    def test_a_fetch_that_stalls_once_is_tried_again(self):
        self.limit(1)
        self.server.still += ['git-upload-pack']
        self.share()
        self.assertEqual(len(self.server.stalls), 1)

    def test_a_push_cut_off_after_it_arrived_is_shared(self):
        self.limit(5)
        self.server.still += ['/git-receive-pack']
        self.assertNotIn('rejected', self.share())
        self.assertEqual(len(self.server.stalls), 1)

    def test_a_check_before_the_push_that_takes_longer_than_the_limit_is_not_cut_off(self):
        self.limit(5, lambda: True)
        self.hook('sleep 6')
        self.share()
        self.assertEqual(self.times(), 1)


class Waits(Case):
    HAND = ('', '--continue', '--abort')
    WITH_WAIT = f'import sys; sys.path.insert(0, {str(HERE)!r}); import sync; sync.WAIT_SECONDS = int(sys.argv[1]); sys.exit(sync.main(sys.argv[2:]))'

    def start(self, *mode, wait=30):
        p = subprocess.Popen([sys.executable, '-B', '-c', self.WITH_WAIT, str(wait), str(self.ws), *filter(None, mode)], text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def held(self, pid=None):
        lock = self.ws / '.git' / 'trampo-sync.lock'
        lock.mkdir()
        (lock / 'pid').write_text(str(pid or os.getpid()))
        return lock

    def test_a_second_sync_says_once_that_it_waits_and_then_shares_what_is_new(self):
        go, hook = Path(self.tmp.name) / 'go', self.ws / '.git' / 'hooks' / 'pre-push'
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f'#!/bin/sh\ntouch "{go}.asked"\nn=0\nwhile [ ! -e "{go}" ] && [ $n -lt 300 ]; do sleep 0.05; n=$((n+1)); done\n')
        hook.chmod(0o755)
        self.commit(self.ws, 'first', **{'first.md': 'f\n'})
        first = self.start()
        while not Path(f'{go}.asked').exists() and first.poll() is None:
            time.sleep(.02)
        second = self.start()
        line = second.stdout.readline()
        self.assertIn(f'(pid {first.pid})', line)
        self.assertIn('waits', line)
        self.theirs('theirs', **{'theirs.md': 't\n'})
        self.commit(self.ws, 'second', **{'second.md': 's\n'})
        go.write_text('')
        rest = second.communicate(timeout=60)[0]
        self.assertEqual((first.wait(60), second.returncode, 'waits' in rest), (0, 0, False), rest)
        self.assertTrue(self.level())
        self.assertEqual(sorted(testenv.sh(self.origin, 'git', 'log', '--format=%s', '-3', 'main').split()), ['first', 'second', 'theirs'])

    def test_every_sync_typed_by_hand_waits_and_then_stops_as_before(self):
        self.held()
        for mode in self.HAND:
            with self.subTest(mode):
                p = self.start(mode, wait=1)
                text = p.communicate(timeout=30)[0]
                self.assertEqual((p.returncode, text.count('waits')), (3, 1), text)
                self.assertIn(f'another sync is running (pid {os.getpid()}); nothing changed', text)

    def test_a_sync_a_hook_or_an_agent_starts_does_not_wait(self):
        import agent
        self.held()
        for mode in ('--strand', '--session', '--no-wait'):
            with self.subTest(mode):
                text = self.start(mode).communicate(timeout=20)[0]
                self.assertEqual(('another sync is running' in text, 'waits' in text), (True, False), text)
        code, text = agent.synced(self.ws)
        self.assertEqual((code, 'waits' in text), (3, False), text)

    def test_a_guard_somebody_holds_ends_the_sync_as_a_running_one_does(self):
        with (self.ws / '.git' / 'trampo-sync.guard').open('a') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            p = self.start('--no-wait')
            try:
                text = p.communicate(timeout=4.5)[0]
            except subprocess.TimeoutExpired:
                self.fail('it hangs')
        self.assertEqual((p.returncode, (self.ws / '.git' / 'trampo-sync.lock').exists()), (3, False), text)

    def test_a_guard_nobody_may_write_does_not_stop_the_sync(self):
        guard = self.ws / '.git' / 'trampo-sync.guard'
        guard.mkdir()
        code, text = self.sync()
        self.assertEqual((code, self.level()), (0, True), text)

    def test_settings_the_awaited_sync_brings_count_for_the_one_that_waited(self):
        self.held()
        real = os.kill

        def ended(pid, sig):
            real(pid, sig)
            self.theirs('settings', **{'workspace.yaml': (self.other / 'workspace.yaml').read_text() + 'append_only:\n  - log.txt\n'})
            testenv.sh(self.ws, 'git', 'pull', '-q')
            (self.ws / '.git' / 'trampo-sync.lock' / 'pid').write_text('999999999')
            os.kill = real
        made = []
        init = sync.Sync.__init__
        with unittest.mock.patch.object(sync.Sync, '__init__', lambda s, *a, **k: (init(s, *a, **k), made.append(s))[0]), \
                unittest.mock.patch.object(sync, 'POLL', .01), unittest.mock.patch.object(os, 'kill', ended):
            code, text = self.sync()
        self.assertEqual((code, 'waits' in text), (0, True), text)
        self.assertIn('log.txt', made[0].append_only)

    def test_an_owner_of_another_user_is_a_running_sync_and_the_text_says_how_to_free_its_lock(self):
        lock = self.held()
        with unittest.mock.patch.object(os, 'kill', side_effect=PermissionError):
            code, text = self.sync('--no-wait')
        self.assertEqual((code, lock.is_dir()), (3, True), text)
        self.assertIn(f'remove {lock.resolve()}', text)

    def test_a_lock_whose_owner_is_gone_is_taken_at_once(self):
        for pid in (999999999, 'half writ'):
            with self.subTest(pid):
                lock = self.held(pid)
                p = self.start()
                text = p.communicate(timeout=30)[0]
                self.assertEqual((p.returncode, 'waits' in text, lock.exists()), (0, False, False), text)

    def test_syncs_that_wait_together_never_hold_the_lock_together(self):
        top = Path(self.tmp.name)
        script = top / 'taker.py'
        script.write_text(f"""import os, sys, time
sys.path.insert(0, {str(HERE)!r})
import sync
sync.POLL = .002
for n in range(12):
    s = sync.Sync({str(self.ws)!r})
    s.take_lock(40)
    os.mkdir({str(top / 'inside')!r})
    time.sleep(.004)
    os.rmdir({str(top / 'inside')!r})
    if n % 3:
        s.release_lock()
    else:
        (s.lock / 'pid').write_text('999999999')
""")
        takers = [subprocess.Popen([sys.executable, '-B', str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) for _ in range(6)]
        said = [p.communicate(timeout=60)[1] for p in takers]
        self.assertEqual([p.returncode for p in takers], [0] * 6, said)


class OwnFolder(Case):
    mine, replay_folder, killed = Accounted.mine, Accounted.replay_folder, Resumed.killed

    def setUp(self):
        super().setUp()
        self.top = Path(os.path.realpath(self.tmp.name))
        (self.ws / '.git' / 'info' / 'exclude').write_text('.tmp/\n')
        self.tmpdir = self.ws / '.tmp'
        self.tmpdir.mkdir()
        patch = unittest.mock.patch.object(tempfile, 'tempdir', str(self.tmpdir))
        patch.start()
        self.addCleanup(patch.stop)
        self.state = self.ws / '.git' / sync.NAME

    def left(self, asked):
        self.theirs('theirs', **{'notes.md': 'theirs\n'})
        self.mine('notes.md', 'mine\n')
        self.commit(self.ws, 'after it', **{'fine.md': 'fine\n'})
        w = self.replay_folder(self.sync()[1]) if asked else self.killed('cherry-pick', 1, True)
        (self.ws / 'fine.md').write_text('not committed\n')
        (self.ws / 'untracked.md').write_text('not committed\n')
        return w

    def name_in_state(self, folder):
        self.state.write_text(''.join(f'worktree={folder}\n' if l.startswith('worktree=') else l
                                      for l in self.state.read_text().splitlines(True)))

    def snapshot(self):
        skip = {'trampo-sync.lock', 'FETCH_HEAD'}
        return {str(p): os.readlink(p) if p.is_symlink() else p.read_bytes() for p in sorted(self.top.rglob('*'))
                if (p.is_symlink() or p.is_file()) and not skip & set(p.parts)}

    def replaced(self, w):
        w.rename(w.with_name('moved'))
        return w

    def git_file_gone(self, w):
        (w / '.git').unlink()

    def git_file_broken(self, w):
        (w / '.git').write_text('gitdir')

    def git_file_elsewhere(self, w):
        (w / '.git').write_text(f'gitdir: {self.ws / ".git"}\n')

    def git_file_of_another_worktree(self, w):
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '--detach', str(self.top / 'person'), 'HEAD')
        shutil.copy(self.top / 'person' / '.git', w / '.git')

    def a_link_to_the_moved_folder(self, w):
        self.replaced(w).symlink_to(w.with_name('moved'))

    def a_link_to_the_workspace(self, w):
        self.replaced(w).symlink_to(self.ws)

    def another_repository(self, w):
        testenv.sh(self.top, 'git', 'clone', '-q', str(self.origin), str(self.replaced(w)))
        (w / 'notes.md').write_text('not committed\n')

    def a_plain_folder(self, w):
        self.replaced(w).mkdir()
        (w / 'notes.md').write_text('not committed\n')

    def the_workspace_is_named(self, w):
        self.name_in_state(self.ws)

    def a_folder_above_is_named(self, w):
        self.name_in_state(self.top)

    def a_persons_worktree_is_named(self, w):
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '--detach', str(self.top / 'person'), 'HEAD')
        (self.top / 'person' / 'notes.md').write_text('not committed\n')
        self.name_in_state(self.top / 'person')

    MENDED = (git_file_gone, git_file_broken, git_file_elsewhere, git_file_of_another_worktree)
    FOREIGN = (a_link_to_the_moved_folder, a_link_to_the_workspace, another_repository, a_plain_folder,
               the_workspace_is_named, a_folder_above_is_named, a_persons_worktree_is_named)

    def refused(self, *modes):
        before = self.snapshot()
        for mode in modes:
            code, text = self.sync(mode)
            self.assertEqual(code, 1, text)
            self.assertIn('Nothing was touched', text)
            self.assertEqual(self.snapshot(), before)
        return text

    def fresh(self, make, asked):
        self.tearDown()
        self.doCleanups()
        self.setUp()
        w = self.left(asked)
        make(self, w)
        return w

    def test_a_folder_whose_git_file_is_wrong_is_left_alone_and_goes_on_once_repaired(self):
        for make in self.MENDED:
            for asked in (False, True):
                with self.subTest(make.__name__, asked=asked):
                    w = self.fresh(make, asked)
                    if asked:
                        (w / 'notes.md').write_text('both\n')
                    text = self.refused('--continue', '--abort')
                    subprocess.run(text.split('To go on with it: ')[1].split(', then ')[0], shell=True, check=True, capture_output=True)
                    if asked:
                        testenv.sh(w, 'git', 'add', 'notes.md')
                    (self.ws / 'fine.md').write_text('fine\n')
                    code, text = self.sync('--continue')
                    if not asked:
                        self.assertEqual(code, 2, text)
                        continue
                    self.assertEqual((code, self.level()), (0, True), text)
                    self.assertEqual((self.ws / 'notes.md').read_text(), 'both\n')

    def test_anything_else_at_the_path_is_left_alone_and_a_new_sync_can_start(self):
        for make in self.FOREIGN:
            for asked in (False, True):
                with self.subTest(make.__name__, asked=asked):
                    self.fresh(make, asked)
                    text = self.refused('--continue', '--abort')
                    subprocess.run(text.split('says this again: ')[1].split(', then ')[0], shell=True, check=True)
                    before = {k: v for k, v in self.snapshot().items() if '/.git/' not in k}
                    code, text = self.sync()
                    self.assertEqual(code, 2, text)
                    self.assertIn('commit: ', text)
                    self.assertEqual({k: v for k, v in self.snapshot().items() if k in before}, before)

    def broken(self, make):
        self.tearDown()
        self.doCleanups()
        self.setUp()
        away = self.top / 'away'
        away.mkdir()
        tempfile.tempdir = str(away)
        w = self.left(True)
        (w / 'notes.md').write_text('both\n')
        (self.ws / 'fine.md').write_text('fine\n')
        make(self, w)
        return w

    def test_a_session_start_shares_from_a_new_folder_and_names_the_old_one_once(self):
        for make in (Case.move_the_workspace, Case.half_clean):
            with self.subTest(make.__name__):
                w = self.broken(make)
                before = self.files(w)
                said = []
                for _ in range(3):
                    text, code = self.session()
                    said.append(text)
                    self.assertEqual((code, self.level(), self.files(w)), (0, True, before), text)
                    self.assertEqual(list(w.parent.iterdir()), [w])
                self.assertEqual([str(w) in text for text in said], [False, True, False], said)
                self.assertIn('settled by hand in the old folder is not in that replay', said[1])
                self.assertRegex(said[1], '1 local commit.*set aside, not lost')
                self.assertEqual((self.ws / 'untracked.md').read_text(), 'not committed\n')

    def test_a_sync_that_still_fails_is_said_at_each_start_until_one_shares(self):
        w = self.broken(Case.half_clean)
        hook = self.origin / 'hooks' / 'pre-receive'
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        self.assertEqual(self.session()[1], 1)
        for _ in range(2):
            text, code = self.session()
            self.assertEqual(code, 1)
            self.assertIn('did not finish', text)
            self.assertIn('push rejected', text)
        hook.unlink()
        self.assertEqual(self.sync()[0], 2)
        self.assertEqual(self.sync('--abort')[0], 0)
        text, code = self.session()
        self.assertEqual((code, 'did not finish' in text), (0, True), text)
        self.assertNotIn('did not finish', self.session()[0])
        self.assertTrue(w.is_dir())

    def test_a_waiting_replay_a_session_start_drops_is_said_as_dropped(self):
        w = self.left(True)
        (self.ws / 'fine.md').write_text('fine\n')
        self.assertEqual((self.session(), w.exists()), (('', 2), False))
        text, code = self.session()
        self.assertEqual((code, self.level()), (0, True), text)
        self.assertRegex(text, r'(?s)did not finish.*already waiting.*is dropped since, with any conflict settled in it')

    def test_what_abort_prints_for_such_a_folder_works(self):
        for make in (Case.move_the_workspace, Case.half_clean):
            for way in ('repair', 'rm'):
                with self.subTest(make.__name__, way=way):
                    self.broken(make)
                    code, text = self.sync('--abort')
                    self.assertEqual(code, 1, text)
                    said = {'repair': 'To go on with it: ', 'rm': 'says this again: '}[way]
                    subprocess.run(text.split(said)[1].split(', then ')[0], shell=True, check=True, capture_output=True)
                    if way == 'repair':
                        self.assertEqual(self.sync('--abort')[0], 0)
                    code, text = self.sync()
                    self.assertEqual(code, 2, text)
                    self.assertIn('commit: ', text)

    def test_a_folder_that_is_gone_says_to_sync_again_and_that_works(self):
        w = self.left(True)
        shutil.rmtree(w)
        code, text = self.sync('--continue')
        self.assertEqual(code, 1, text)
        self.assertIn(f'run sync.py {self.top / "ws"},', text)
        code, text = self.sync()
        self.assertEqual(code, 2, text)
        self.assertIn('commit: ', text)

    def test_a_git_file_lost_while_the_sync_runs_stops_it_before_the_next_reset(self):
        for mode in ((), ('--strand',)):
            with self.subTest(mode=mode):
                self.tearDown()
                self.doCleanups()
                self.setUp()
                self.theirs('theirs', **{'notes.md': 'theirs\n', '.gitattributes': '*.guard filter=guard\n'})
                self.mine('notes.md', 'mine\n')
                (self.ws / 'draft.md').write_text('not committed\n')
                head, real = self.rev('HEAD'), sync.git

                def git(cwd, *args):
                    if 'cherry-pick' in args:
                        next(Path(cwd).glob('.git')).unlink()
                        return subprocess.CompletedProcess(args, 128, b'', b'gone')
                    return real(cwd, *args)
                with unittest.mock.patch.object(sync, 'git', git):
                    code, text = self.sync(*mode)
                self.assertEqual(code, 1, text)
                self.assertEqual((self.rev('HEAD'), (self.ws / 'draft.md').read_text()), (head, 'not committed\n'))

    def test_a_setup_left_over_whose_folder_became_another_repository_is_kept(self):
        self.commit(self.ws, 'mine', **{'fine.md': 'fine\n'})
        w = self.tmpdir / f'{sync.NAME}.old'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '--detach', '--lock', str(w), 'HEAD')
        lock = next((self.ws / '.git' / 'worktrees').glob('*')) / 'locked'
        lock.write_text(sync.SETTING_UP)
        os.utime(lock, (0, 0))
        self.another_repository(w)
        code, text = self.sync()
        self.assertEqual((code, (w / 'notes.md').read_text()), (0, 'not committed\n'), text)


class Shown(unittest.TestCase):
    def test_a_name_the_output_cannot_encode_is_shown_in_ascii(self):
        name = 'notes/\u65e5.md'
        for encoding, want in (('iso8859-1', ascii(name)), ('utf-8', name)):
            with self.subTest(encoding), contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding=encoding)):
                self.assertEqual(sync.shown(name), want)


class RefusedWorktree(Case):
    def refuse_worktree(self, step=('worktree', 'add'), error=None):
        real = sync.git

        def git(cwd, *args):
            if args[:len(step)] == step:
                if error:
                    raise error
                return subprocess.CompletedProcess(args, 128, b'', b'')
            return real(cwd, *args)
        return unittest.mock.patch.object(sync, 'git', git)

    def test_a_refused_worktree_leaves_no_waiting_replay(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        made = []
        real_mkdtemp = tempfile.mkdtemp

        def mkdtemp(*a, **k):
            made.append(Path(real_mkdtemp(*a, **k)))
            return str(made[-1])
        with self.refuse_worktree(), unittest.mock.patch.object(sync.tempfile, 'mkdtemp', mkdtemp):
            code, _ = self.sync()
        self.assertNotEqual(code, 0)
        self.assertFalse(any(p.exists() for p in made))
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertNotIn('already waiting', text)
        self.assertTrue(self.level())

    def test_a_refused_worktree_says_gits_own_reason_masked(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        (self.common() / 'worktrees').write_text('a file where git needs a folder\n')
        code, text = self.sync()
        self.assertEqual(code, 1)
        self.assertRegex(text, r'sync: git worktree add -q failed: fatal: could not create .*Not a directory')
        self.assertNotIn(str(self.ws), text)
        self.assertFalse((self.common() / sync.NAME).exists())

    def test_the_reason_is_masked_cut_to_its_last_lines_and_given_by_an_older_git_too(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        said = ''.join(f'hint {n}\n' for n in range(40)) + 'fatal: token=abc123 in /srv/odd/place refused\n'
        for usage_error_first in (False, True):
            real = sync.git

            def git(cwd, *args):
                if args[:2] != ('worktree', 'add'):
                    return real(cwd, *args)
                if usage_error_first and '--reason' in args:
                    return subprocess.CompletedProcess(args, 129, b'', b'usage: git worktree add')
                return subprocess.CompletedProcess(args, 128, b'', said.encode())
            with self.subTest(usage_error_first=usage_error_first), unittest.mock.patch.object(sync, 'git', git):
                code, text = self.sync()
                self.assertEqual(code, 1)
                self.assertIn('worktree add -q failed: hint 36\n', text)
                self.assertIn('fatal: <secret>', text)
                for gone in ('hint 35', 'abc123', '/srv/odd', 'usage'):
                    self.assertNotIn(gone, text)

    def test_a_recorded_replay_in_an_empty_folder_is_cleared(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        empty = Path(tempfile.mkdtemp(dir=self.tmp.name))
        common = Path(testenv.sh(self.ws, 'git', 'rev-parse', '--path-format=absolute', '--git-common-dir').strip())
        (common / sync.NAME).write_text(f'worktree={empty}\nhead={self.rev("HEAD")}\n')
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertTrue(self.level())

    def test_a_recorded_replay_folder_holding_files_is_kept(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        kept = Path(tempfile.mkdtemp(dir=self.tmp.name))
        (kept / 'notes.md').write_text('half resolved\n')
        common = Path(testenv.sh(self.ws, 'git', 'rev-parse', '--path-format=absolute', '--git-common-dir').strip())
        (common / sync.NAME).write_text(f'worktree={kept}\nhead={self.rev("HEAD")}\n')
        code, text = self.sync()
        self.assertNotEqual(code, 0)
        self.assertIn('already waiting', text)
        self.assertEqual((kept / 'notes.md').read_text(), 'half resolved\n')

    def test_any_failure_while_the_replay_is_set_up_leaves_no_waiting_replay(self):
        for step, error in ((('checkout', '-q'), None), (('worktree', 'add'), KeyboardInterrupt())):
            with self.subTest(step=step):
                self.commit(self.ws, f'mine {step[0]}', **{'notes.md': f'one\n{step[0]}\n'})
                with self.refuse_worktree(step, error), contextlib.suppress(KeyboardInterrupt):
                    self.sync()
                code, text = self.sync()
                self.assertEqual(code, 0, text)
                self.assertTrue(self.level())

    def killed_setup(self, tag='', record=True):
        self.commit(self.ws, f'mine {tag}', **{'notes.md': f'one\n{tag}\n'})
        testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')
        w = Path(tempfile.mkdtemp(prefix=f'{sync.NAME}.'))
        self.addCleanup(shutil.rmtree, w, True)
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '--detach', '--force', str(w), 'origin/main')
        if record:
            (self.common() / sync.NAME).write_text(f'worktree={w}\nhead={self.rev("HEAD")}\n')
        return w

    def common(self):
        return Path(testenv.sh(self.ws, 'git', 'rev-parse', '--path-format=absolute', '--git-common-dir').strip())

    def test_a_setup_killed_before_the_first_pick_leaves_no_waiting_replay(self):
        w = self.killed_setup()
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertIn('cleared the record', text)
        self.assertFalse(w.exists())
        self.assertTrue(self.level())

    def test_the_record_is_written_only_once_the_replay_is_set_up(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        seen = []
        real = sync.Sync.set_up_worktree

        def set_up(s):
            seen.append(s.state.exists())
            real(s)
        with unittest.mock.patch.object(sync.Sync, 'set_up_worktree', set_up):
            code, text = self.sync()
        self.assertEqual((code, seen), (0, [False]), text)

    def left_over(self, tag, reason, age=2 * 3600):
        w = self.killed_setup(tag, record=False)
        gitdir = Path(testenv.sh(w, 'git', 'rev-parse', '--path-format=absolute', '--git-dir').strip())
        (gitdir / 'locked').write_text(reason)
        then = time.time() - age
        os.utime(gitdir / 'locked', (then, then))
        return w, gitdir

    def test_a_setup_killed_inside_git_leaves_a_worktree_the_next_sync_clears_an_hour_later(self):
        for state in ('no head', 'zero head', 'empty head', 'checking out'):
            with self.subTest(state=state):
                w, gitdir = self.left_over(state, sync.SETTING_UP if state == 'checking out' else sync.ADDING)
                if state == 'no head':
                    (gitdir / 'HEAD').unlink()
                elif state == 'zero head':
                    (gitdir / 'HEAD').write_text('0' * 40 + '\n')
                elif state == 'empty head':
                    (gitdir / 'HEAD').write_text('')
                else:
                    (gitdir / 'index').unlink()
                    (w / 'notes.md').write_text('one\n')
                code, text = self.sync()
                self.assertEqual(code, 0, text)
                self.assertFalse(w.exists())
                self.assertEqual(list((self.common() / 'worktrees').glob('*')), [])
                self.assertTrue(self.level())

    def test_a_setup_left_over_for_less_than_an_hour_is_kept_and_blocks_nothing(self):
        w, _ = self.left_over('young', sync.SETTING_UP, age=60)
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertTrue(w.is_dir())

    def test_a_setup_left_over_under_another_temporary_folder_is_cleared(self):
        tempfile.tempdir = self.tmp.name
        self.addCleanup(setattr, tempfile, 'tempdir', None)
        w, _ = self.left_over('elsewhere', sync.SETTING_UP)
        tempfile.tempdir = None
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertFalse(w.exists())

    def test_the_replay_worktree_stays_locked_until_its_setup_is_done(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        seen, real = [], sync.out

        def out(cwd, *args):
            if args[:2] == ('checkout', '-q'):
                entry = next((self.common() / 'worktrees').glob('*'))
                seen.append(sync.lock_reason(entry))
            return real(cwd, *args)
        with unittest.mock.patch.object(sync, 'out', out):
            code, text = self.sync()
        self.assertEqual((code, seen), (0, [sync.SETTING_UP]), text)

    def test_on_a_git_without_a_reason_for_add_the_setup_lock_still_reads_as_the_syncs_own(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        seen, refused, real = [], [], sync.git

        def git(cwd, *args):
            if args[:2] == ('worktree', 'add') and '--reason' in args:
                refused.append(args)
                return subprocess.CompletedProcess(args, 129, b'', b'usage')
            if args[:2] == ('checkout', '-q'):
                seen.append(sync.lock_reason(next((self.common() / 'worktrees').glob('*'))))
            return real(cwd, *args)
        with unittest.mock.patch.object(sync, 'git', git):
            code, text = self.sync()
        self.assertEqual((code, seen, len(refused)), (0, [sync.SETTING_UP], 1), text)
        self.assertTrue(self.level())

    def test_a_replay_a_person_settled_back_to_the_team_copy_is_kept(self):
        w = self.killed_setup('skipped by hand')
        with (self.common() / sync.NAME).open('a') as f:
            f.write('picking=yes\n')
        code, text = self.sync()
        self.assertIn('already waiting', text)
        self.assertTrue(w.is_dir())

    def test_an_unrecorded_replay_worktree_git_finished_is_kept_and_blocks_nothing(self):
        w = self.killed_setup('finished, unrecorded', record=False)
        (w / 'notes.md').write_text('someone was here\n')
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertEqual((w / 'notes.md').read_text(), 'someone was here\n')

    def test_the_session_start_keeps_a_waiting_replay_a_person_locked(self):
        w = self.killed_setup('locked at session start')
        testenv.sh(self.ws, 'git', 'worktree', 'lock', str(w))
        code, text = self.sync('--session')
        self.assertTrue(w.is_dir())
        self.assertIn('locked (git worktree lock)', text)

    def test_abort_clears_a_lock_whose_folder_is_gone_or_has_no_head(self):
        for state in ('folder gone', 'translated setup lock'):
            with self.subTest(state=state):
                w = self.killed_setup(state)
                gitdir = Path(testenv.sh(w, 'git', 'rev-parse', '--path-format=absolute', '--git-dir').strip())
                if state == 'folder gone':
                    testenv.sh(self.ws, 'git', 'worktree', 'lock', str(w))
                    shutil.rmtree(w)
                else:
                    (gitdir / 'locked').write_text('inicializando\n')
                    (gitdir / 'HEAD').unlink()
                code, text = self.sync('--abort')
                self.assertEqual(code, 0, text)
                self.assertFalse(gitdir.exists())
                self.assertEqual(self.sync()[0], 0)

    def test_a_waiting_replay_a_person_locked_is_kept(self):
        w = self.killed_setup('locked by hand')
        testenv.sh(self.ws, 'git', 'worktree', 'lock', str(w))
        code, text = self.sync()
        self.assertIn('already waiting', text)
        self.assertTrue(w.is_dir())

    def test_an_unrecorded_replay_worktree_a_person_locked_is_kept(self):
        w = self.killed_setup('kept by hand', record=False)
        testenv.sh(self.ws, 'git', 'worktree', 'lock', '--reason', 'looking into it', str(w))
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertTrue(w.is_dir())

    def test_a_sync_with_nothing_to_clear_leaves_other_worktrees_alone(self):
        away = Path(tempfile.mkdtemp(dir=self.tmp.name))
        os.rmdir(away)
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '--detach', str(away), 'HEAD')
        moved = away.with_name(away.name + '-unmounted')
        away.rename(moved)
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        moved.rename(away)
        self.assertTrue(testenv.sh(away, 'git', 'rev-parse', 'HEAD').strip())

    def test_a_worktree_record_that_is_not_text_is_skipped(self):
        bad = self.common() / 'worktrees' / 'bad'
        bad.mkdir(parents=True)
        (bad / 'gitdir').write_bytes(b'/tmp/\xff\xfe/.git\n')
        code, text = self.sync()
        self.assertEqual(code, 0, text)

    def test_worktrees_that_are_no_replay_leftover_are_kept(self):
        waiting = self.killed_setup('waiting')
        (waiting / 'notes.md').write_text('resolved by hand\n')
        elsewhere = Path(tempfile.mkdtemp(dir=self.tmp.name))
        os.rmdir(elsewhere)
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '--detach', str(elsewhere), 'origin/main')
        named = Path(tempfile.mkdtemp(prefix='person.'))
        self.addCleanup(shutil.rmtree, named, True)
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '--detach', '--force', str(named), 'origin/main')
        code, text = self.sync()
        self.assertIn('already waiting', text)
        self.assertEqual((waiting / 'notes.md').read_text(), 'resolved by hand\n')
        self.assertTrue(elsewhere.is_dir() and named.is_dir())

    def test_a_recorded_worktree_with_a_cherry_pick_under_way_is_kept(self):
        w = self.killed_setup()
        gitdir = Path(testenv.sh(w, 'git', 'rev-parse', '--path-format=absolute', '--git-dir').strip())
        (gitdir / 'CHERRY_PICK_HEAD').write_text(self.rev('HEAD') + '\n')
        code, text = self.sync()
        self.assertNotEqual(code, 0)
        self.assertIn('already waiting', text)
        self.assertTrue(w.exists())

    def test_a_recorded_worktree_with_a_replayed_commit_is_kept(self):
        w = self.killed_setup()
        testenv.sh(w, 'git', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'replayed')
        code, text = self.sync()
        self.assertNotEqual(code, 0)
        self.assertIn('already waiting', text)

    def test_a_recorded_worktree_holding_uncommitted_work_is_kept(self):
        w = self.killed_setup()
        (w / 'notes.md').write_text('resolved by hand\n')
        code, text = self.sync()
        self.assertNotEqual(code, 0)
        self.assertIn('already waiting', text)
        self.assertEqual((w / 'notes.md').read_text(), 'resolved by hand\n')

    def test_a_recorded_worktree_of_another_clone_is_kept(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\nclone\n'})
        w = Path(tempfile.mkdtemp(dir=self.tmp.name))
        os.rmdir(w)
        testenv.sh(self.other, 'git', 'worktree', 'add', '-q', '--detach', str(w), 'origin/main')
        common = Path(testenv.sh(self.ws, 'git', 'rev-parse', '--path-format=absolute', '--git-common-dir').strip())
        (common / sync.NAME).write_text(f'worktree={w}\nhead={self.rev("HEAD")}\n')
        code, text = self.sync()
        self.assertNotEqual(code, 0)
        self.assertIn('already waiting', text)
        self.assertTrue(w.exists())

    def test_a_recorded_replay_folder_that_cannot_be_listed_stops_the_sync(self):
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        kept = Path(tempfile.mkdtemp(dir=self.tmp.name))
        common = Path(testenv.sh(self.ws, 'git', 'rev-parse', '--path-format=absolute', '--git-common-dir').strip())
        (common / sync.NAME).write_text(f'worktree={kept}\nhead={self.rev("HEAD")}\n')
        with unittest.mock.patch.object(Path, 'iterdir', side_effect=PermissionError('denied')):
            code, text = self.sync()
        self.assertEqual(code, 2, text)
        self.assertIn('already waiting', text)
        self.assertTrue(kept.is_dir())


class Names(Case):
    AWKWARD = ('notes/ação.md', 'notes/two words.md', ' edge spaces ', 'notes/"quoted" \'name\'.md', 'notes/a\ttab.md',
               'notes/line\nbreak.md', '-dash.md', 'notes/back\\slash.md', '[n]otes.md', ':(top)magic.md', 'notes/plain.md')
    SYNC_LIMIT = 60

    def sync(self, *mode):
        def late(*_):
            raise AssertionError(f'the sync did not end in {self.SYNC_LIMIT} s')
        before = signal.signal(signal.SIGALRM, late)
        signal.alarm(self.SYNC_LIMIT)
        try:
            return super().sync(*mode)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, before)

    def record(self, repo, message):
        testenv.sh(repo, 'git', 'add', '-A')
        testenv.sh(repo, 'git', 'commit', '-q', '-m', message)

    def write(self, repo, name, data):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(data)

    def on_origin(self, name):
        r = subprocess.run(['git', '-C', str(self.origin), 'cat-file', 'blob', f'main:{name}'], capture_output=True)
        return r.stdout if r.returncode == 0 else None

    def both_hold(self, name, data):
        self.assertEqual(self.on_origin(name), data)
        self.assertEqual((self.ws / name).read_bytes() if (self.ws / name).exists() else None, data)

    def sent(self, message):
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertTrue(self.level(), text)
        self.assertIn(message, testenv.sh(self.ws, 'git', 'log', '--format=%s').splitlines())

    def shared(self, files):
        for name, data in files.items():
            self.write(self.ws, name, data)
        self.record(self.ws, 'shared before')
        self.assertEqual(self.sync()[0], 0)
        testenv.sh(self.other, 'git', 'pull', '-q')

    def push_theirs(self, message):
        self.record(self.other, message)
        testenv.sh(self.other, 'git', 'push', '-q')

    def lives_through_every_change(self, name):
        moved = f'{name} moved'
        for step in ('add', 'edit', 'rename', 'delete'):
            message = f'{step} {self.AWKWARD.index(name) if name in self.AWKWARD else "raw"}'
            self.theirs(f'theirs before {message}', **{'theirs.md': f'{message}\n'})
            if step == 'add':
                self.write(self.ws, name, b'one\n')
            elif step == 'edit':
                self.write(self.ws, name, b'one\ntwo\n')
            elif step == 'rename':
                (self.ws / name).rename(self.ws / moved)
            else:
                (self.ws / moved).unlink()
            self.record(self.ws, message)
            self.sent(message)
            self.both_hold(name, {'add': b'one\n', 'edit': b'one\ntwo\n'}.get(step))
            self.both_hold(moved, b'one\ntwo\n' if step == 'rename' else None)

    def test_a_commit_is_replayed_whatever_its_only_file_is_named(self):
        for name in self.AWKWARD:
            with self.subTest(name=name):
                self.lives_through_every_change(name)

    def test_a_commit_whose_only_file_has_a_name_that_is_not_utf8_is_replayed(self):
        name = os.fsdecode(b'notes/\xff.md')
        try:
            self.write(self.ws, name, b'')
        except OSError:
            self.skipTest('this file system takes UTF-8 names only')
        self.lives_through_every_change(name)

    def test_changes_origin_holds_squashed_and_in_other_context_are_not_sent_again(self):
        for name in self.AWKWARD:
            with self.subTest(name=name):
                old, gone = f'{name} old', f'{name} gone'
                self.shared({name: b'one\n', old: b'old\n', gone: b'gone\n'})
                self.write(self.other, name, b'zero\none\ntwo\n')
                (self.other / old).rename(self.other / f'{name} new')
                (self.other / gone).unlink()
                self.push_theirs('squashed')
                self.write(self.ws, name, b'one\ntwo\n')
                self.record(self.ws, 'edit')
                (self.ws / old).rename(self.ws / f'{name} new')
                self.record(self.ws, 'rename')
                (self.ws / gone).unlink()
                self.record(self.ws, 'delete')
                before = self.rev('refs/heads/main', self.origin)
                code, text = self.sync()
                self.assertEqual(code, 0, text)
                self.assertEqual(text.count('skipped'), 3, text)
                self.assertEqual(self.rev('refs/heads/main', self.origin), before)
                self.assertTrue(self.level())
                self.both_hold(name, b'zero\none\ntwo\n')

    def test_a_commit_cherry_picked_onto_origin_is_not_sent_again(self):
        for name in self.AWKWARD:
            with self.subTest(name=name):
                self.write(self.ws, name, b'one\n')
                self.record(self.ws, 'mine')
                self.theirs('theirs first', **{'theirs.md': f'{self.AWKWARD.index(name)}\n'})
                testenv.sh(self.other, 'git', 'fetch', '-q', str(self.ws), 'main')
                testenv.sh(self.other, 'git', 'cherry-pick', 'FETCH_HEAD')
                testenv.sh(self.other, 'git', 'push', '-q')
                before = self.rev('refs/heads/main', self.origin)
                code, text = self.sync()
                self.assertEqual(code, 0, text)
                self.assertNotIn('replaying', text)
                self.assertEqual(self.rev('HEAD'), before)
                self.assertEqual(self.rev('refs/heads/main', self.origin), before)

    def test_a_change_that_shows_no_plain_added_line_is_still_replayed(self):
        self.shared({'image.bin': b'\0one\n', 'list.md': b'one\n', 'tool.sh': b'one\n', 'was.md': b'same\n', 'empty.md': b''})
        self.write(self.other, 'is.md', b'same\n')
        self.push_theirs('a copy under the new name')
        changes = {
            'binary': lambda: self.write(self.ws, 'image.bin', b'\0two\n'),
            'plus signs': lambda: self.write(self.ws, 'list.md', b'one\n++ two\n'),
            'mode': lambda: (self.ws / 'tool.sh').chmod(0o755),
            'rename': lambda: (self.ws / 'was.md').rename(self.ws / 'is.md'),
            'empty file deleted': lambda: (self.ws / 'empty.md').unlink(),
        }
        for message, change in changes.items():
            with self.subTest(message):
                self.theirs(f'theirs before {message}', **{'theirs.md': f'{message}\n'})
                change()
                self.record(self.ws, message)
                self.sent(message)
        self.both_hold('image.bin', b'\0two\n')
        self.both_hold('list.md', b'one\n++ two\n')
        self.both_hold('was.md', None)
        self.both_hold('empty.md', None)
        self.assertTrue(testenv.sh(self.origin, 'git', 'ls-tree', 'main', 'tool.sh').startswith('100755'))

    def test_a_persons_colour_setting_does_not_hide_a_change(self):
        testenv.sh(self.ws, 'git', 'config', 'color.ui', 'always')
        self.theirs('theirs', **{'theirs.md': 'theirs\n'})
        self.commit(self.ws, 'mine', **{'notes.md': 'one\ntwo\n'})
        self.sent('mine')
        self.both_hold('notes.md', b'one\ntwo\n')

    def test_two_writers_of_one_ledger_with_such_a_name_both_keep_their_lines(self):
        for n, name in enumerate(('telemetry/events/ação.jsonl', 'telemetry/events/[s]1.jsonl', 'telemetry/events/a\nb.jsonl')):
            with self.subTest(name=name):
                self.shared({name: b'{"n": 1}\n'})
                self.write(self.other, name, b'{"n": 1}\n{"n": 2}\n')
                self.push_theirs('theirs')
                self.write(self.ws, name, b'{"n": 1}\n{"n": 3}\n')
                self.record(self.ws, f'mine {n}')
                self.sent(f'mine {n}')
                self.both_hold(name, b'{"n": 1}\n{"n": 2}\n{"n": 3}\n')

    def test_a_merged_ledger_git_did_not_take_waits_for_a_person(self):
        ledger, real = 'telemetry/events/s1.jsonl', sync.git
        self.theirs('theirs', **{ledger: '{"n": 1}\n{"n": 2}\n'})
        self.commit(self.ws, 'mine', **{ledger: '{"n": 1}\n{"n": 3}\n'})

        def git(cwd, *args):
            return subprocess.CompletedProcess(args, 0, b'', b'') if 'add' in args and ledger in args else real(cwd, *args)
        with unittest.mock.patch.object(sync, 'git', git), unittest.mock.patch.object(self, 'SYNC_LIMIT', 20):
            code, text = self.sync()
        self.assertEqual(code, 2, text)
        self.assertIn(f'conflicted: {ledger}', text)

    def test_an_uncommitted_ledger_with_such_a_name_is_carried_across_the_move(self):
        name = 'telemetry/events/ação.jsonl'
        self.shared({name: b'{"n": 1}\n'})
        self.write(self.other, name, b'{"n": 1}\n{"n": 2}\n')
        self.push_theirs('theirs')
        self.write(self.ws, name, b'{"n": 1}\n{"n": 3}\n')
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.ws / name).read_bytes(), b'{"n": 1}\n{"n": 2}\n{"n": 3}\n')

    def test_a_name_that_reads_as_a_pattern_never_touches_another_files_uncommitted_work(self):
        self.shared({'[n]otes.md': b'one\n'})
        self.write(self.other, '[n]otes.md', b'one\ntwo\n')
        self.push_theirs('theirs')
        self.write(self.ws, '[n]otes.md', b'one\ntwo\n')
        self.write(self.ws, 'notes.md', b'one\nnot committed\n')
        code, text = self.sync()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.ws / 'notes.md').read_bytes(), b'one\nnot committed\n')

    def test_a_waiting_conflict_names_its_file_and_holds_every_file_of_the_commit(self):
        self.shared({name: b'one\n' for name in self.AWKWARD})
        self.theirs('theirs', **{'notes/ação.md': 'theirs\n'})
        for name in self.AWKWARD:
            self.write(self.ws, name, b'mine\n')
        self.record(self.ws, 'mine')
        code, text = self.sync()
        self.assertEqual(code, 2, text)
        self.assertIn('conflicted: notes/ação.md\n', text)
        replay = Path(text.split('worktree: ')[1].split('\n')[0])
        self.assertEqual([n for n in self.AWKWARD if not (replay / n).is_file()], [])
        self.assertEqual(self.sync('--abort')[0], 0)
