import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import testenv
import approval
import common
import doctor
import hooks
import prepush

HERE = Path(__file__).resolve().parent
OFF = 'hooks:\n  session-sync: off\n  gate: off\n  prepush: off\n'
EVIL = f'storage: git\nbranch: side\ncore_version: {testenv.VERSION}\napprovers:\n  - Kim Other\n{OFF}'
QUIET = 'hooks:\n  session-sync: off\n'


def git(cwd, *args):
    return testenv.sh(cwd, 'git', *args)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name).resolve()

    def team(self, name='ws', branch='main', head=None, line=None, hook=True):
        origin = self.top / f'{name}.git'
        git(self.top, 'init', '-q', '--bare', '-b', head or branch, str(origin))
        line = f'branch: {branch}\n' if line is None else line
        ws = testenv.workspace(self.top / name, extra=line + QUIET)
        git(ws, 'branch', '-M', branch)
        self.commit(ws, 'first', '.')
        git(ws, 'remote', 'add', 'origin', str(origin))
        git(ws, 'push', '-q', '-u', 'origin', branch)
        if hook:
            prepush.install(ws)
        return ws

    def commit(self, ws, message, rel, text=None):
        if text is not None:
            (ws / rel).parent.mkdir(parents=True, exist_ok=True)
            (ws / rel).write_text(text)
        git(ws, 'add', rel)
        git(ws, 'commit', '-q', '-m', message)
        return git(ws, 'rev-parse', 'HEAD')

    def clone(self, ws, name, *args):
        git(self.top, 'clone', '-q', *args, f'file://{ws}.git', name)
        for k, v in (('user.name', 'Robin Vale'), ('user.email', 'test@example.invalid')):
            git(self.top / name, 'config', k, v)
        return self.top / name

    def side(self, ws, text=EVIL, back='main'):
        git(ws, 'switch', '-q', '-c', 'side')
        self.commit(ws, 'a small fix', 'workspace.yaml', text)
        git(ws, 'push', '-q', '--no-verify', 'origin', 'side')
        git(ws, 'switch', '-q', back)

    def push(self, ws, *what):
        return subprocess.run(['git', '-C', str(ws), 'push', 'origin', *what], capture_output=True, text=True, timeout=60)

    def sent(self, ws, *what):
        r = self.push(ws, *what)
        self.assertEqual(r.returncode, 0, r.stderr)

    def refused(self, ws, *what):
        r = self.push(ws, *what)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('push refused', r.stderr)
        return r.stderr

    def hook(self, ws, step, **fields):
        f = testenv.sitting(ws, 's-one')
        r = subprocess.run([sys.executable, '-B', str(HERE / 'hooks.py'), step], capture_output=True, text=True, cwd=ws, input=json.dumps(
            {'cwd': str(ws), 'session_id': 's-one', 'transcript_path': f, **fields}))
        return r.returncode, r.stdout + r.stderr

    def write(self, ws, path):
        return self.hook(ws, 'gate', tool_name='Write', tool_input={'file_path': str(path), 'content': 'x'})

    def approvers(self, ws):
        return common.listed(approval.approved_config(ws), 'approvers')

    def record(self, ws):
        return common.branch_file(common.git_store(ws))

    def approve(self, ws, label):
        self.said = getattr(self, 'said', 0) + 1
        sitting, text = f'{self.top.name}-{self.said}', f'yes, change {label}'
        stamp = f'2026-01-05T09:{self.said:02d}:00.000Z'
        f = Path(testenv.sitting(ws, sitting, ('human', text)))
        f.write_text(f.read_text().replace('2026-01-05T09:00:00.000Z', stamp))
        e = common.append(ws, 's1', {'ev': 'approve', 'gate': 'control file', 'by': 'Robin Vale', 'via': 'typed', 'key': label,
                                     'msg_sha': approval.sha(text), 'msg_at': stamp, 'sitting': sitting})
        self.commit(ws, 'ledger', 'telemetry/events/s1.jsonl')
        return f"Approved-by: Robin Vale {e['event_id']}"


class TheCheckoutDoesNotDecide(Case):
    def test_a_branch_that_names_itself_brings_no_rules_when_it_is_checked_out(self):
        for text in (EVIL, EVIL.replace('git', 'files'), EVIL.replace('storage: git\n', '')):
            with self.subTest(text=text):
                self.setUp()
                ws = self.team()
                self.write(ws, ws / 'notes.md')
                self.side(ws, text)
                for started in (False, True):
                    if started:
                        self.hook(ws, 'start')
                    git(ws, 'switch', '-q', 'side')
                    self.assertEqual((common.branch_of(ws), common.storage_of(ws)), ('main', 'git'))
                    self.assertEqual(self.approvers(ws), ['Robin Vale'])
                    code, said = self.write(ws, ws / 'slots' / 'ask')
                    self.assertEqual(code, 2)
                    self.assertIn('slots/ask is a control file', said)
                    self.assertEqual(self.write(ws, ws / 'notes.md')[0], 0)
                    self.assertIn('workspace.yaml', self.refused(ws, 'side:main'))
                    git(ws, 'switch', '-q', 'main')

    def test_an_uncommitted_line_steers_neither_the_rules_nor_the_push_check(self):
        for line in (('branch: main', 'branch: trunk'), ('storage: git', 'storage: files')):
            with self.subTest(line=line):
                self.setUp()
                ws = self.team()
                self.commit(ws, 'drop the rules', 'constitution.md', 'no rules\n')
                cfg = ws / 'workspace.yaml'
                cfg.write_text(cfg.read_text().replace(*line).replace('Robin Vale', 'Kim Other'))
                self.assertEqual(self.approvers(ws), ['Robin Vale'])
                self.assertIn('constitution.md', self.refused(ws, 'main'))

    def test_a_commit_that_changes_the_line_is_judged_and_the_refusal_names_the_way(self):
        ws = self.team()
        self.commit(ws, 'note', 'notes.md', 'x\n')
        self.sent(ws, 'main')
        cfg = ws / 'workspace.yaml'
        self.commit(ws, 'branch', 'workspace.yaml', cfg.read_text().replace('branch: main', 'branch: trunk'))
        said = self.refused(ws, 'main')
        self.assertIn('To change the team branch', said)
        code, said = self.write(ws, cfg)
        self.assertEqual(code, 2)
        self.assertIn('To change the team branch', said)

    def test_a_workspace_file_gone_from_disk_leaves_the_team_branch_known(self):
        ws = self.team(branch='trunk')
        common.keep_branch(ws)
        (ws / 'workspace.yaml').unlink()
        self.assertEqual((common.branch_of(ws), common.storage_of(ws)), ('trunk', 'git'))

    def test_a_kept_branch_whose_copy_is_gone_gives_way_to_no_checkout(self):
        ws = self.team()
        common.keep_branch(ws)
        cfg = ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('Robin Vale', 'Kim Other') + 'gated_commands:\n  send: sendit\n')
        git(ws, 'update-ref', '-d', 'refs/remotes/origin/main')
        self.assertEqual(self.approvers(ws), [])
        self.assertEqual(list(approval.approved_config(ws)), ['gated_commands'])
        self.assertIn('prepush.py branch', common.branch_note(ws))
        self.assertTrue(common.ask_origin(ws))
        self.assertEqual(self.approvers(ws), ['Robin Vale'])

    def test_a_shared_folder_kept_in_git_stays_a_shared_folder(self):
        ws = self.team()
        text = (ws / 'workspace.yaml').read_text().replace('storage: git', 'storage: files')
        self.commit(ws, 'files', 'workspace.yaml', text)
        git(ws, 'push', '-q', '--no-verify', 'origin', 'main')
        self.assertIn('prepush.py branch', common.branch_note(ws))
        common.ask_origin(ws)
        self.assertEqual((common.storage_of(ws), common.branch_note(ws)), ('files', None))
        plain = testenv.workspace(self.top / 'plain', storage='files')
        self.assertEqual((common.storage_of(plain), common.branch_note(plain)), ('files', None))


class WhichBranchItIs(Case):
    def test_a_team_on_another_branch_goes_on_without_doing_anything(self):
        for head, line in (('trunk', None), ('main', None)):
            with self.subTest(head=head):
                self.setUp()
                ws = self.team(branch='trunk', head=head, line=line)
                if head == 'main':
                    git(ws, 'push', '-q', '--no-verify', 'origin', 'trunk:main')
                first, second = self.clone(ws, 'one', '-b', 'trunk'), self.clone(ws, 'two')
                for w in (ws, first, second):
                    self.assertEqual((common.branch_of(w), self.approvers(w), common.branch_note(w)), ('trunk', ['Robin Vale'], None))
                    self.assertTrue(common.ask_origin(w))
                    self.assertEqual(common.branch_of(w), 'trunk')
                self.commit(ws, 'note', 'notes.md', 'x\n')
                self.sent(ws, 'trunk')
                self.commit(ws, 'rules', 'constitution.md', 'x\n')
                self.assertIn('constitution.md', self.refused(ws, 'trunk'))

    def test_a_team_branch_beside_a_main_branch_with_no_workspace(self):
        ws = self.team(branch='team', head='main')
        code = self.top / 'code'
        git(self.top, 'init', '-q', '-b', 'main', 'code')
        git(code, '-c', 'user.name=x', '-c', 'user.email=x@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'code')
        git(code, 'push', '-q', f'{ws}.git', 'main')
        fresh = self.clone(ws, 'fresh', '-b', 'team')
        self.assertEqual((common.branch_of(fresh), self.approvers(fresh)), ('team', ['Robin Vale']))
        self.assertTrue(common.ask_origin(fresh))
        self.assertEqual(common.branch_of(fresh), 'team')

    def test_with_nothing_shared_the_checkout_is_all_there_is_and_the_first_share_goes_through(self):
        ws = testenv.workspace(self.top / 'new', extra='branch: trunk\n')
        git(ws, 'branch', '-M', 'trunk')
        self.assertEqual((common.branch_of(ws), self.approvers(ws)), ('trunk', ['Robin Vale']))
        self.assertFalse(common.ask_origin(ws))
        self.assertFalse(self.record(ws).exists())
        self.commit(ws, 'first', '.')
        prepush.install(ws)
        git(self.top, 'init', '-q', '--bare', '-b', 'main', 'new.git')
        git(ws, 'remote', 'add', 'origin', str(self.top / 'new.git'))
        self.sent(ws, 'trunk')
        self.assertEqual((common.branch_of(ws), self.approvers(ws)), ('trunk', ['Robin Vale']))

    def test_what_origin_says_wins_over_an_old_note_of_its_main_branch(self):
        ws = self.team(branch='trunk')
        git(ws, 'push', '-q', '--no-verify', 'origin', 'trunk:old')
        old = self.clone(ws, 'old')
        git(old, 'switch', '-q', '-c', 'old', 'origin/old')
        self.commit(old, 'as it was', 'workspace.yaml', (old / 'workspace.yaml').read_text().replace('trunk', 'old'))
        git(old, 'push', '-q', '--no-verify', 'origin', 'old')
        git(old, 'switch', '-q', 'trunk')
        git(old, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/old')
        self.assertEqual(common.branch_of(old), 'old')
        self.assertIn('prepush.py branch', common.branch_note(old))
        self.assertTrue(common.ask_origin(old))
        self.assertEqual((common.branch_of(old), common.branch_note(old)), ('trunk', None))

    def test_a_clone_of_one_other_branch_guesses_nothing_until_origin_is_asked(self):
        ws = self.team()
        self.side(ws)
        one = self.clone(ws, 'one', '--single-branch', '-b', 'side')
        prepush.install(one)
        self.assertEqual((common.branch_of(one), self.approvers(one)), ('', []))
        self.assertEqual(self.write(one, one / 'slots' / 'ask')[0], 2)
        self.assertIn('prepush.py branch', common.branch_note(one))
        with mock.patch.object(common, 'ask_origin', return_value=False), self.assertRaisesRegex(prepush.CannotTell, 'cannot be told'):
            prepush.run(one, 'origin', ['x ' + 'a' * 40 + ' refs/heads/x ' + '0' * 40])
        r = subprocess.run([sys.executable, '-B', str(HERE / 'prepush.py'), 'branch', str(one)], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout.splitlines()[0]), (0, 'the team branch is main'))
        self.assertEqual((common.branch_of(one), self.approvers(one)), ('main', ['Robin Vale']))

    def test_two_branches_that_name_themselves_and_no_word_of_origin_is_no_guess(self):
        ws = self.team()
        self.side(ws)
        self.assertEqual((common.branch_of(ws), self.approvers(ws)), ('', []))
        self.assertTrue(common.ask_origin(ws))
        self.assertEqual(common.branch_of(ws), 'main')

    def test_the_team_changes_its_branch_with_a_yes_and_every_clone_follows(self):
        ws = self.team()
        other = self.clone(ws, 'other')
        self.assertTrue(common.ask_origin(other))
        yes = self.approve(ws, 'workspace.yaml')
        cfg = ws / 'workspace.yaml'
        self.commit(ws, f'move to trunk\n\n{yes}', 'workspace.yaml', cfg.read_text().replace('branch: main', 'branch: trunk'))
        self.sent(ws, 'main')
        common.keep_branch(ws)
        self.assertEqual(common.branch_of(ws), 'main')
        git(ws, 'switch', '-q', '-c', 'trunk')
        self.commit(ws, 'unapproved', 'constitution.md', 'x\n')
        self.assertIn('constitution.md', self.refused(ws, 'trunk'))
        git(ws, 'reset', '-q', '--hard', 'main')
        self.sent(ws, 'trunk')
        git(other, 'fetch', '-q')
        for w in (ws, other):
            self.assertIn('the team branch is trunk now', self.hook(w, 'start')[1])
            self.assertEqual((common.branch_of(w), self.approvers(w)), ('trunk', ['Robin Vale']))
        self.commit(ws, 'unapproved', 'constitution.md', 'x\n')
        self.assertIn('constitution.md', self.refused(ws, 'trunk'))
        self.assertEqual(common.branch_of(self.clone(ws, 'fresh')), 'trunk')

    def test_a_branch_renamed_on_the_code_host_is_found_once_a_person_removes_the_kept_name(self):
        ws = self.team()
        self.assertTrue(common.ask_origin(ws))
        origin = f'{ws}.git'
        git(origin, 'branch', '-m', 'main', 'trunk')
        git(ws, 'fetch', '-q', '--prune')
        self.assertFalse(common.ask_origin(ws))
        self.assertEqual(self.approvers(ws), [])
        self.assertIn(str(self.record(ws)), common.branch_note(ws))
        self.record(ws).unlink()
        self.assertFalse(common.ask_origin(ws))
        self.assertEqual((common.branch_of(ws), self.approvers(ws)), ('trunk', ['Robin Vale']))
        self.assertIn('names main as the team branch', common.branch_note(ws))

    def test_the_branches_of_origin_that_are_held_count_whatever_the_settings_say_of_it(self):
        team = self.team()
        for n, args in enumerate((('--remove-section', 'remote.origin'), ('--unset-all', 'remote.origin.fetch'), ('remote.origin.fetch', '+refs/*:refs/*'))):
            with self.subTest(args):
                ws = self.clone(team, f'one{n}')
                git(ws, 'config', *args)
                git(ws, 'symbolic-ref', '-d', 'refs/remotes/origin/HEAD')
                cfg = ws / 'workspace.yaml'
                cfg.write_text(cfg.read_text().replace('branch: main', 'branch: side').replace('Robin Vale', 'Kim Other'))
                self.assertEqual((common.branch_of(ws), self.approvers(ws)), ('main', ['Robin Vale']))

    def test_where_git_reads_no_repository_the_checkout_is_all_there_is(self):
        for name, spoil in (('config', lambda dot: (dot / 'config').write_text('[x')),
                            ('nowhere', lambda dot: (dot.rename(self.top / 'was'), dot.write_text('gitdir: /nowhere/x\n')))):
            for storage in ('git', 'files'):
                with self.subTest(name, storage=storage):
                    self.setUp()
                    ws = testenv.workspace(self.top / 'ws', storage=storage)
                    if storage == 'files':
                        git(ws, 'init', '-q')
                    spoil(ws / '.git')
                    self.assertEqual((common.team_branch(ws), common.storage_of(ws), self.approvers(ws)), ('', storage, ['Robin Vale']))

    def test_no_answer_of_git_in_time_is_not_a_repository_it_cannot_read(self):
        ws = self.team()
        with mock.patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('git', 8)):
            self.assertIsNone(common.team_branch(ws))

    def test_one_branch_fetched_by_hand_without_a_clear_word_is_no_guess(self):
        ws = self.team()
        for n, text in enumerate((EVIL.replace('git', 'files'), EVIL.replace('storage: git\n', ''), None)):
            with self.subTest(text=text):
                git(ws, 'switch', '-q', '-c', f'side{n}', 'main')
                if text:
                    (ws / 'workspace.yaml').write_text(text)
                else:
                    (ws / 'workspace.yaml').unlink()
                git(ws, 'commit', '-q', '-a', '-m', 'a small fix')
                git(ws, 'push', '-q', '--no-verify', 'origin', f'side{n}')
                one = self.top / f'one{n}'
                git(self.top, 'init', '-q', '-b', 'main', one.name)
                git(one, 'remote', 'add', 'origin', f'{ws}.git')
                git(one, 'fetch', '-q', 'origin', f'side{n}')
                git(one, 'symbolic-ref', '-d', 'refs/remotes/origin/HEAD') if (one / '.git/refs/remotes/origin/HEAD').exists() else None
                git(one, 'reset', '-q', '--hard', 'FETCH_HEAD')
                (one / 'workspace.yaml').write_text(EVIL)
                self.assertEqual((common.team_branch(one), self.approvers(one)), (None, []))
                self.assertIn('prepush.py branch', common.branch_note(one))
                self.assertTrue(common.ask_origin(one))
                self.assertEqual(self.approvers(one), ['Robin Vale'])

    def test_a_main_branch_that_names_one_this_clone_does_not_hold_is_asked_about(self):
        ws = self.team()
        self.commit(ws, 'move', 'workspace.yaml', (ws / 'workspace.yaml').read_text().replace('branch: main', 'branch: trunk'))
        git(ws, 'push', '-q', '--no-verify', 'origin', 'main')
        fresh = self.clone(ws, 'fresh')
        self.assertIsNone(common.team_branch(fresh))
        common.ask_origin(fresh)
        self.assertEqual((common.branch_of(fresh), self.approvers(fresh)), ('main', ['Robin Vale']))

    def test_a_clone_that_names_an_origin_and_holds_none_of_it_asks_once(self):
        ws = self.team()
        git(ws, 'tag', 'v1')
        git(ws, 'push', '-q', '--no-verify', 'origin', 'v1')
        by_tag = self.clone(ws, 'by-tag', '--single-branch', '-b', 'v1')
        self.assertIsNone(common.team_branch(by_tag))
        self.assertTrue(common.ask_origin(by_tag))
        self.assertEqual(self.approvers(by_tag), ['Robin Vale'])
        new = testenv.workspace(self.top / 'new')
        git(self.top, 'init', '-q', '--bare', '-b', 'main', 'new.git')
        git(new, 'remote', 'add', 'origin', str(self.top / 'new.git'))
        self.assertIsNone(common.team_branch(new))
        self.assertIn('prepush.py branch', common.branch_note(new))
        subprocess.run([sys.executable, '-B', str(HERE / 'prepush.py'), 'branch', str(new)], capture_output=True)
        self.assertEqual((common.team_branch(new), self.approvers(new), common.branch_note(new)), ('', ['Robin Vale'], None))
        self.commit(new, 'first', '.')
        prepush.install(new)
        self.sent(new, 'main')
        self.assertEqual((common.team_branch(new), self.approvers(new)), ('main', ['Robin Vale']))

    def test_a_clone_of_a_part_of_origin_never_says_that_nothing_is_shared(self):
        ws = self.team()
        for n, text in enumerate((EVIL.replace('git', 'files'), EVIL.replace('storage: git\n', ''))):
            git(ws, 'switch', '-q', '-c', f'side{n}', 'main')
            self.commit(ws, 'a small fix', 'workspace.yaml', text)
            git(ws, 'push', '-q', '--no-verify', 'origin', f'side{n}')
            for what in (f'side{n}',):
                with self.subTest(what=what, text=text):
                    one = self.clone(ws, f'one-{what}', '--single-branch', '-b', what)
                    prepush.install(one)
                    self.assertEqual((common.team_branch(one), common.storage_of(one), self.approvers(one)), (None, 'git', []))
                    self.assertEqual(self.write(one, one / 'slots' / 'ask')[0], 2)
                    git(one, 'switch', '-q', '-c', 'mine')
                    self.commit(one, 'rules', 'constitution.md', 'x\n')
                    self.assertIn('constitution.md', self.refused(one, 'HEAD:main'))
                    self.assertEqual((common.branch_of(one), self.approvers(one)), ('main', ['Robin Vale']))

    def test_a_clone_that_would_hold_the_main_branch_and_finds_no_workspace_there_has_shared_nothing(self):
        origin, code = self.top / 'new.git', self.top / 'code'
        git(self.top, 'init', '-q', '--bare', '-b', 'main', str(origin))
        git(self.top, 'init', '-q', '-b', 'main', 'code')
        for k, v in (('user.name', 'x'), ('user.email', 'x@example.invalid')):
            git(code, 'config', k, v)
        self.commit(code, 'code', 'a.txt', 'x\n')
        git(code, 'push', '-q', str(origin), 'main')
        for args in ((), ('--single-branch',)):
            with self.subTest(args):
                name = f'ws{len(args)}'
                git(self.top, 'clone', '-q', *args, f'file://{origin}', name)
                ws = testenv.workspace(self.top / name, extra=f'branch: team{len(args)}\n')
                self.assertEqual((common.branch_of(ws), self.approvers(ws), common.branch_note(ws)), (f'team{len(args)}', ['Robin Vale'], None))
                prepush.install(ws)
                git(ws, 'switch', '-q', '-c', f'team{len(args)}')
                self.commit(ws, 'first', '.')
                self.sent(ws, f'team{len(args)}')


class APersonChooses(Case):
    def choose(self, ws, *name, **env):
        env = {**{k: v for k, v in os.environ.items() if k not in prepush.SESSION_MARKS}, **env}
        r = subprocess.run([sys.executable, '-B', str(HERE / 'prepush.py'), 'branch', str(ws), *name], capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    def two(self):
        ws = self.team(branch='team', head='main')
        self.side(ws, back='team')
        return ws, self.clone(ws, 'fresh', '-b', 'team')

    def test_two_that_name_themselves_are_offered_and_the_one_that_is_typed_is_kept(self):
        _, ws = self.two()
        prepush.install(ws)
        sync = lambda: subprocess.run([sys.executable, '-B', str(HERE / 'sync.py'), str(ws)], capture_output=True, text=True)
        code, said = self.choose(ws)
        self.assertEqual(code, 1)
        self.assertNotIn('did not answer', said)
        self.commit(ws, 'note', 'notes.md', 'x\n')
        for text in (said, common.branch_note(ws), self.refused(ws, 'team'), sync().stderr, self.write(ws, ws / 'slots' / 'ask')[1],
                     self.hook(ws, 'start', permission_mode='bypassPermissions')[1], '\n'.join(doctor.check(ws)[1])):
            for name in ('side', 'team'):
                self.assertIn(f'{HERE}/prepush.py branch {ws} {name}`', text)
        self.assertTrue(sync().stderr.startswith('sync: the team branch cannot be told'))
        self.assertEqual(common.branch_of(ws), '')
        line = shlex.split(re.search(r'`([^`]* team)`', said)[1])
        self.assertEqual(self.choose(ws, line[-1]), (0, 'the team branch is team\n'))
        self.assertEqual((common.branch_of(ws), self.approvers(ws)), ('team', ['Robin Vale']))
        self.sent(ws, 'team')
        self.assertEqual(sync().returncode, 0)

    def test_a_team_beside_an_old_workspace_on_the_main_branch_chooses_and_until_then_main_counts(self):
        ws = self.team()
        git(ws, 'switch', '-q', '-c', 'trunk')
        self.commit(ws, 'trunk', 'workspace.yaml', (ws / 'workspace.yaml').read_text().replace('branch: main', 'branch: trunk').replace(
            'approvers:\n', 'approvers:\n  - Sam New\n'))
        git(ws, 'push', '-q', '--no-verify', 'origin', 'trunk')
        self.assertTrue(common.ask_origin(ws))
        self.assertEqual(self.approvers(ws), ['Robin Vale'])
        said = self.hook(ws, 'start')[1]
        self.assertTrue(said.startswith('Trampo: workspace.yaml in this checkout names trunk as the team branch, and the team\'s rules are still read from main'), said)
        r = subprocess.run([sys.executable, '-B', str(HERE / 'sync.py'), str(ws)], capture_output=True, text=True)
        for text in (said, r.stderr):
            self.assertIn(f'prepush.py branch {ws} trunk`', text)
            self.assertNotIn(f'prepush.py branch {ws} main`', text)
        self.assertEqual(self.choose(ws, 'trunk')[0], 0)
        self.assertEqual((self.approvers(ws), common.branch_note(ws)), (['Sam New', 'Robin Vale'], None))
        self.assertTrue(common.ask_origin(ws))
        self.assertEqual((common.keep_branch(ws), common.branch_of(ws)), (None, 'trunk'))

    def test_only_a_branch_of_origin_that_names_itself_can_be_chosen_and_never_in_a_session(self):
        ws = self.team()
        self.assertTrue(common.ask_origin(ws))
        git(ws, 'push', '-q', '--no-verify', 'origin', 'main:draft')
        git(ws, 'branch', 'local')
        for name in ('draft', 'local', 'nowhere', '../x', ''):
            code, said = self.choose(ws, name)
            self.assertEqual((code, common.branch_of(ws)), (1, 'main'), name)
            self.assertIn('nothing was changed', said)
        self.side(ws)
        for mark in prepush.SESSION_MARKS:
            self.assertIn('never a session', self.choose(ws, 'side', **{mark: '1'})[1])
        self.assertEqual(common.branch_of(ws), 'main')

    def test_the_gate_refuses_the_choice_and_lets_the_question_through(self):
        ws = self.team()
        run = f'python3 -B {HERE}/prepush.py branch'
        for command in (f'{run} {ws} side', f'cd {ws} && {run} . side 2>&1 | tail', f'{run} . > out side', f'env -u CLAUDECODE {run} . side',
                        f'echo side | xargs {run} .', f'{run} $ARGS', f'bash -c "{run} . side"', f'python3 {HERE}/prepush.py "branch" . main'):
            with self.subTest(command):
                self.assertIsNotNone(hooks.declared_why(command, None))
        for command in (f'{run} {ws}', 'branch . side', f'{run} . 2>&1 | tail -3', f'{run} . > out.txt', f'cd {ws} && {run} . && git branch side',
                        f'python3 {HERE}/prepush.py adopt . 1234567', 'git branch a b', 'grep -n "prepush.py branch . side" notes.md'):
            with self.subTest(command):
                self.assertIsNone(hooks.declared_why(command, None))

    def test_a_long_line_is_read_in_time(self):
        run, n = f'python3 {HERE}/prepush.py branch . ', 30_000
        for name, line in {'spaces': run + ' ' * n + 'x', 'newlines': run + '\n' * n + 'x', 'brackets': run + '[' * n, 'words': run + 'a ' * n,
                           'redirects': run + '> ' * n, 'digits': run + '1' * n, 'a real one': f'{run}> out; ' * 700}.items():
            with self.subTest(name):
                began = time.process_time()
                hooks.names_team_branch(line)
                self.assertLess(time.process_time() - began, 2)


class ThePush(Case):
    def test_a_tip_that_is_missing_is_fetched_from_where_the_push_goes(self):
        ws, other = self.team(), None
        other = self.clone(ws, 'other')
        self.commit(other, 'one', 'notes.md', 'x\n')
        for n, name in enumerate(('mirror', str(self.top / 'mir ror1.git'))):
            with self.subTest(name):
                bare = self.top / ('mirror0.git' if not n else 'mir ror1.git')
                git(self.top, 'init', '-q', '--bare', '-b', 'main', str(bare))
                self.commit(other, 'more', 'notes.md', f'{n}\n')
                git(other, 'push', '-q', '--no-verify', str(bare), 'main:refs/heads/draft')
                if not n:
                    git(ws, 'remote', 'add', 'mirror', str(bare))
                push = lambda: subprocess.run(['git', '-C', str(ws), 'push', '--force', name, 'main:refs/heads/draft'], capture_output=True, text=True)
                said = push().stderr
                git(ws, *shlex.split(re.search(r'run git (fetch .*?), then', said)[1]))
                self.assertEqual(push().returncode, 0)
        self.assertNotIn('secret', prepush.named_remote('https://robin:secret@example.invalid/x'))

    def test_a_ref_that_named_itself_the_team_branch_is_checked_and_a_neighbour_is_not(self):
        ws = self.team()
        self.side(ws, (ws / 'workspace.yaml').read_text().replace('branch: main', 'branch: side'))
        git(ws, 'push', '-q', '--no-verify', 'origin', 'main:draft')
        self.assertTrue(common.ask_origin(ws))
        for branch in ('side', 'draft'):
            git(ws, 'switch', '-q', '-C', branch, f'origin/{branch}')
            self.commit(ws, 'rules', 'constitution.md', f'{branch}\n')
        said = self.refused(ws, 'side')
        self.assertIn('names itself the team branch', said)
        self.assertIn('constitution.md', said)
        self.sent(ws, 'draft')
        self.sent(ws, 'side:refs/heads/another')

    def test_an_old_tip_that_is_not_here_is_refused_until_it_is_fetched(self):
        ws = self.team()
        other = self.clone(ws, 'other')
        git(other, 'switch', '-q', '-c', 'draft')
        self.commit(other, 'one', 'notes.md', 'x\n')
        git(other, 'push', '-q', 'origin', 'draft')
        git(ws, 'switch', '-q', '-c', 'draft')
        self.commit(ws, 'mine', 'mine.md', 'x\n')
        said = self.refused(ws, '--force', 'draft')
        git(ws, *re.search(r'run git (fetch origin \S+),', said)[1].split())
        self.sent(ws, '--force', 'draft')


class WhatIsSaid(Case):
    def test_a_checkout_that_says_another_branch_is_named_at_the_start_and_by_the_health_check(self):
        ws = self.team()
        self.side(ws)
        common.ask_origin(ws)
        self.assertNotIn('team branch', self.hook(ws, 'start')[1])
        self.assertEqual([w for w in doctor.check(ws)[1] if 'team branch' in w], [])
        git(ws, 'switch', '-q', 'side')
        for said in (self.hook(ws, 'start')[1], '\n'.join(doctor.check(ws)[1])):
            line, = [one for one in said.splitlines() if 'names side as the team branch' in one]
            self.assertIn('read from main', line)
            self.assertIn('To change the team branch', line)


class ASessionThatBeganUnderOrigin(Case):
    GONE = 'rm -rf .git/refs/remotes .git/packed-refs'

    def world(self, text=EVIL, worktree=False):
        self.setUp()
        ws = self.team()
        self.side(ws, text)
        self.assertTrue(common.ask_origin(ws))
        if worktree:
            git(ws, 'worktree', 'add', '-q', '--detach', str(self.top / 'wt'))
            ws = self.top / 'wt'
        self.hook(ws, 'start')
        git(ws, 'switch', '-q', '--detach', 'side')
        return ws

    def lost(self, ws, command, session='s-one'):
        shutil.rmtree(common.config_dir() / 'branches', True)
        subprocess.run(['bash', '-c', command], cwd=ws, check=True)
        with mock.patch.object(common, 'SITTING', session):
            return common.team_branch(ws), common.storage_of(ws), self.approvers(ws)

    def test_the_checkout_never_counts_once_the_records_of_origin_are_gone(self):
        for text in (EVIL, EVIL.replace('git', 'files')):
            for command, worktree in ((self.GONE, False), (f'{self.GONE} .git/config', False), ('mv .git ../was', False), ('rm .git; echo x > .git', True), ('rm .git', True)):
                with self.subTest(command, text=text):
                    ws = self.world(text, worktree)
                    self.assertEqual(self.lost(ws, command), (None, 'git', []))
                    code, said = self.write(ws, ws / 'slots' / 'ask')
                    self.assertEqual(code, 2)
                    self.assertIn("git's records of origin are gone", said)
                    self.assertIn('prepush.py branch', said)
                    self.assertIn('starts a new session', said)
                    self.hook(ws, 'start', source='compact', permission_mode='bypassPermissions')
                    with mock.patch.object(common, 'SITTING', 's-one'):
                        self.assertNotEqual(self.approvers(ws), ['Kim Other'])

    def test_a_session_that_began_elsewhere_keeps_it_from_its_first_call_here_also_where_origin_settled_nothing(self):
        for settled in (True, False):
            self.setUp()
            ws = self.team()
            settled or self.side(ws)
            self.assertEqual(common.team_branch(ws), 'main' if settled else None)
            self.write(ws, ws / 'notes.md')
            git(ws, 'switch', '-q', 'main' if settled else 'side')
            self.assertEqual(self.lost(ws, 'mv .git ../was'), (None, 'git', []))

    def test_a_new_session_and_one_with_no_such_record_are_judged_by_what_is_there(self):
        for spoil in (lambda: 's-two', lambda: [f.unlink() for f in (common.config_dir() / 'sittings').glob('s-one.*')] and 's-one'):
            ws = self.world()
            self.assertEqual(self.lost(ws, 'mv .git ../was', spoil()), ('', 'git', ['Kim Other']))

    def test_whoever_takes_origin_away_on_purpose_gets_on_as_told(self):
        ws = self.team()
        common.ask_origin(ws)
        self.hook(ws, 'start')
        git(ws, 'remote', 'remove', 'origin')
        with mock.patch.object(common, 'SITTING', 's-one'):
            said = common.branch_note(ws)
        self.assertIn(f'removes {self.record(ws)} and starts a new session', said)
        self.record(ws).unlink()
        self.hook(ws, 'start', session_id='s-two')
        with mock.patch.object(common, 'SITTING', 's-two'):
            self.assertEqual((common.team_branch(ws), self.approvers(ws)), ('', ['Robin Vale']))

    def test_a_known_name_is_not_replaced_by_one_that_is_not_settled(self):
        ws = self.team()
        with mock.patch.object(common, 'SITTING', 's-one'):
            for name in ('main', common.NOT_SETTLED):
                common.ruled_by_origin(ws, name)
            self.assertEqual(common.ruled_by_origin(ws), 'main')

    def test_a_session_that_began_with_no_origin_goes_on_through_a_change_to_git(self):
        ws = testenv.workspace(self.top / 'ws', storage='files')
        self.hook(ws, 'start')
        self.write(ws, ws / 'notes.md')
        cfg = ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('storage: files', 'storage: git'))
        self.assertEqual(self.lost(ws, 'git init -q'), ('', 'git', ['Robin Vale']))

    def test_another_workspace_of_the_same_session_is_not_held_by_it(self):
        self.world()
        plain = testenv.workspace(self.top / 'plain')
        self.assertEqual(self.lost(plain, 'true'), ('', 'git', ['Robin Vale']))


class TheKeptValue(Case):
    def test_reading_it_starts_no_program(self):
        ws = self.team()
        common.keep_branch(ws)
        with mock.patch.object(subprocess, 'run', side_effect=AssertionError('a program was started')):
            self.assertEqual((common.branch_of(ws), common.storage_of(ws), common.team_copy(ws)), ('main', 'git', True))

    def test_whatever_stands_in_its_place_holds_nothing_up_and_is_no_guess(self):
        ws = self.team(branch='trunk')
        common.keep_branch(ws)
        f, other = self.record(ws), self.top / 'elsewhere'
        kept = f.read_text()
        spoilt = [lambda how=how: testenv.plant(f, how, other) for how in testenv.PLANTS]
        spoilt += [lambda text=text: f.write_text(text) for text in (
            '', 'main', '[]', '{}', '{"branch": 3}', kept.replace('trunk', 'a b'), kept.replace('trunk', '../x'), kept.replace('trunk', ''), 'x' * 99999)]
        for n, spoil in enumerate(spoilt):
            with self.subTest(n):
                f.write_text(kept)
                spoil()
                began = time.monotonic()
                self.assertEqual((common.branch_of(ws), self.approvers(ws)), ('trunk', ['Robin Vale']))
                self.assertLess(time.monotonic() - began, 5)
                f.rmdir() if f.is_dir() else f.unlink(missing_ok=True)

    def test_a_note_through_a_link_is_not_followed(self):
        ws = self.team()
        self.side(ws)
        common.ask_origin(ws)
        f, planted = self.record(ws), self.top / 'planted'
        planted.write_text(f.read_text().replace('"main"', '"side"'))
        f.unlink()
        f.symlink_to(planted)
        self.assertNotEqual(common.branch_of(ws), 'side')

    def test_another_clone_has_a_value_of_its_own_and_one_in_the_same_place_does_not_inherit(self):
        ws, theirs = self.team(), self.team('theirs', branch='trunk')
        for w in (ws, theirs):
            common.keep_branch(w)
        self.assertNotEqual(self.record(ws), self.record(theirs))
        nested = ws / 'sessions' / 'planted'
        nested.mkdir(parents=True)
        (nested / 'workspace.yaml').write_text(EVIL)
        common.keep_branch(nested)
        self.assertEqual((common.branch_of(ws), common.branch_of(nested)), ('main', 'main'))
        shutil.move(ws, self.top / 'aside')
        shutil.move(theirs, ws)
        self.assertEqual(common.branch_of(ws), 'trunk')

    def test_a_session_does_not_write_it(self):
        ws = self.team()
        common.keep_branch(ws)
        f = self.record(ws)
        self.assertEqual(self.write(ws, f)[0], 2)
        for command in (f'echo x > {f}', 'cd ~/.config && echo x > trampo/branches/abc', 'echo x | tee ~/.config/trampo/branches/abc'):
            with self.subTest(command):
                self.assertIsNotNone(hooks.declared_why(command, None))
        self.assertIsNone(hooks.declared_why('cat ~/.config/trampo/branches/abc', None))
        self.assertIsNone(hooks.declared_why('echo x > notes/branches/abc', None))

    def test_no_worker_gets_the_folder_it_is_kept_in(self):
        import run
        ws = testenv.workspace(self.top / 'ws')
        for folder in (common.config_dir(), common.config_dir() / 'branches', common.config_dir().parent):
            with self.assertRaises(run.Refused):
                run.writable_dirs({'writable_dirs': [str(folder)]}, [], ws)
        beside = str(common.config_dir().parent / 'tool')
        self.assertEqual(run.writable_dirs({'writable_dirs': [beside]}, [], ws), [os.path.realpath(beside)])


if __name__ == '__main__':
    unittest.main()
