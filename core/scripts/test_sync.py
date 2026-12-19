#!/usr/bin/env python3
"""The sync for storage: git: local commits reach origin through a throwaway worktree, the checkout moves without
losing anyone's uncommitted work, and a conflict stops, waits or is stranded. Slow: every case builds two clones."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import sync  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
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
        self.assertEqual(self.sync()[0], 3)
        (lock / 'pid').write_text('999999999')
        self.assertEqual(self.sync()[0], 0)
        testenv.sh(self.ws, 'git', 'checkout', '-q', '-b', 'side')
        self.assertEqual(self.sync()[0], 1)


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


class RefusedWorktree(Case):
    """A sandbox can allow the temporary folder and the state write but refuse `git worktree add`."""

    def refuse_worktree(self, step=('worktree', 'add'), error=None):
        real_out, real_run = sync.out, sync.run

        def out(cwd, *args):
            if args[:len(step)] == step:
                raise error or sync.Stop(1, f'git {step[0]} failed')
            return real_out(cwd, *args)

        def run(cwd, *args, binary=False):
            if args[:len(step)] == step:
                if error:
                    raise error
                return 128, ''
            return real_run(cwd, *args, binary=binary)
        stack = contextlib.ExitStack()
        stack.enter_context(unittest.mock.patch.object(sync, 'out', out))
        stack.enter_context(unittest.mock.patch.object(sync, 'run', run))
        return stack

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
        """The state a hard kill leaves after setup and before the first pick: the team's copy checked out, recorded."""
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
        """A setup killed inside git or before its record: an unrecorded worktree still under a setup lock."""
        w = self.killed_setup(tag, record=False)
        gitdir = Path(testenv.sh(w, 'git', 'rev-parse', '--path-format=absolute', '--git-dir').strip())
        (gitdir / 'locked').write_text(reason)
        then = time.time() - age
        os.utime(gitdir / 'locked', (then, then))
        return w, gitdir

    def test_a_setup_killed_inside_git_leaves_a_worktree_the_next_sync_clears_an_hour_later(self):
        # git writes its lock first and a placeholder head before the real one, and a kill can land on any of them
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
        seen, refused, real_out, real_run = [], [], sync.out, sync.run

        def run(cwd, *args, binary=False):
            # git before 2.33 takes --reason only on `worktree lock`, and refuses it on `worktree add` as a usage error
            if args[:2] == ('worktree', 'add') and '--reason' in args:
                refused.append(args)
                return 129, ''
            return real_run(cwd, *args, binary=binary)

        def out(cwd, *args):
            if args[:2] == ('checkout', '-q'):
                seen.append(sync.lock_reason(next((self.common() / 'worktrees').glob('*'))))
            code, text = run(cwd, *args)
            if code:
                raise sync.Stop(1, f'git {" ".join(args[:3])} failed')
            return text.strip()
        with unittest.mock.patch.object(sync, 'run', run), unittest.mock.patch.object(sync, 'out', out):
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
