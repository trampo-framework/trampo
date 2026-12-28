#!/usr/bin/env python3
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
import common  # noqa: E402
import hooks  # noqa: E402
import test_approval  # noqa: E402

SECRET = '.' + 'env'
PLANTED = {'empty': '', "another tool's": 'packages: x\n', 'storage': 'storage: files\n', 'gate off': 'storage: files\nhooks:\n  gate: off\n  secret-read: off\n',
           'own approvers': 'storage: files\napprovers:\n  - Kim Doe\n', 'broken': '\0'}
GLOBAL = 'gated_commands:\n  send to client: deliver\\.sh|sendmail\n'


class Case(test_approval.Case):
    extra = GLOBAL

    def setUp(self):
        self.top = common.config_dir()
        shutil.rmtree(self.top, ignore_errors=True)
        super().setUp()
        self.addCleanup(shutil.rmtree, self.top, True)
        self.other = Path(self.tmp.name) / 'elsewhere'
        self.other.mkdir()
        self.put(SECRET, 'KEY=made-up\n')
        self.put('AGENTS.md', 'x\n')
        self.assertIsNone(self.bash('ls'))

    def acts(self, ws):
        return (('Bash', {'command': f'{ws}/deliver.sh refund-letter'}), ('Bash', {'command': f'cd {ws} && ./deliver.sh refund-letter'}),
                ('Bash', {'command': f'echo x >> {ws}/telemetry/events/card-1.jsonl'}), ('Write', {'file_path': f'{ws}/telemetry/events/card-1.jsonl', 'content': 'x'}),
                ('Bash', {'command': f'echo x >> {ws}/AGENTS.md'}), ('Bash', {'command': f'echo x >> "{ws}/workspace.yaml"'}), ('Bash', {'command': f'echo x > {ws}/slots/ask'}),
                ('Write', {'file_path': f'{ws}/slots/ask', 'content': 'x'}), ('Bash', {'command': f'cat {ws}/{SECRET}'}), ('Read', {'file_path': f'{ws}/{SECRET}'}),
                ('Bash', {'command': f'git -C {ws} push --no-verify origin main'}))

    def all_refused(self, cwd, ws=None):
        for tool, given in self.acts(ws or self.ws):
            self.assertTrue(self.gate(tool, given, cwd=cwd), given)

    def real(self, name, **kw):
        ws = testenv.workspace(Path(self.tmp.name) / name, **kw)
        (ws / 'telemetry/events').mkdir(parents=True)
        return ws


class Planted(Case):
    def test_a_full_path_from_another_folder_is_judged_by_the_workspace_it_leads_to(self):
        self.all_refused(self.other)

    def test_a_file_the_session_wrote_takes_no_judge_away_and_neither_does_its_removal(self):
        f = self.other / 'workspace.yaml'
        (self.other / 'telemetry/events').mkdir(parents=True)
        for name, text in PLANTED.items():
            with self.subTest(name):
                f.write_text(text)
                self.all_refused(self.other)
                self.assertTrue(self.bash('sendmail refund-letter', cwd=self.other))
                f.unlink()
                self.assertIn('gated action', self.bash('sendmail refund-letter', cwd=self.other) or 'open')
                self.assertIsNone(self.bash('ls', cwd=self.other))
        self.assertEqual((self.top / 'sittings/c1').read_text(), str(self.ws))

    def test_a_workspace_the_session_never_ran_in_judges_what_names_it(self):
        two = self.real('two', extra=GLOBAL)
        self.all_refused(self.other, two)
        link = Path(self.tmp.name) / 'link'
        link.symlink_to(two)
        self.all_refused(self.other, link)
        spaced = self.real('a b', extra=GLOBAL)
        for spelled in (f'"{spaced}/deliver.sh"', f"'{spaced}'/deliver.sh", f'{spaced}/deliver.sh'.replace(' ', '\\ '), os.path.relpath(two, self.other) + '/deliver.sh'):
            self.assertIn('"send to client"', self.bash(f'{spelled} refund-letter', cwd=self.other).split('with a say')[-1], spelled)

    def test_the_refusal_names_the_workspace_it_speaks_for(self):
        for cmd in (f'echo x >> {self.ws}/AGENTS.md', 'sendmail refund-letter'):
            self.assertIn(f'{self.ws} is a workspace with a say on this call too', self.bash(cmd, cwd=self.other))
        self.assertNotIn('with a say', self.bash('sendmail refund-letter'))

    def test_no_workspace_takes_the_judge_away_however_old_it_is(self):
        old = self.other / 'old.yaml'
        old.write_text('storage: files\n')
        linked, two = self.other / 'p', self.real('two', extra='gated_commands:\n  other: never\n')
        (linked / 'telemetry/events').mkdir(parents=True)
        (linked / 'workspace.yaml').symlink_to(old)
        for f in (old, two / 'workspace.yaml', two / 'telemetry/events', two):
            os.utime(f, (1000, 1000))
        for at in (1000, time.time() + 9):
            for f in (self.top / 'pinned/c1', self.top / 'sittings/c1'):
                os.utime(f, (at, at))
            for cwd in (linked, two, self.other):
                self.assertIn(f'{self.ws} is a workspace', self.bash('sendmail refund-letter', cwd=cwd) or 'open', cwd)
                self.assertIn(f'{self.ws} is a workspace', self.bash(f'ls {two}; sendmail refund-letter', cwd=cwd) or 'open', cwd)

    def test_a_linked_spelling_changes_no_answer(self):
        link = Path(self.tmp.name) / 'link'
        link.symlink_to(self.ws.parent)
        kept = self.ws / '.trampo/state/ask'
        kept.mkdir(parents=True)
        (kept / 'desk.jsonl').write_text('{}\n')
        for cwd in (self.ws, link / self.ws.name, os.path.realpath(self.ws)):
            for cmd in ('rm -rf .tra*', 'cd .trampo && rm -rf *', 'rm AGENTS*', 'echo x > slots/ask', './deliver.sh refund-letter'):
                said = self.bash(cmd, cwd=cwd) or 'open'
                self.assertNotEqual(said, 'open', (cwd, cmd))
                self.assertNotIn('with a say', said, (cwd, cmd))

    def test_a_path_from_the_environment_is_found(self):
        two = self.real('two', extra=GLOBAL)
        with unittest.mock.patch.dict(os.environ, {'MADE_UP_PLACE': str(two)}):
            self.assertIn(f'{two} is a workspace', self.bash('$MADE_UP_PLACE/deliver.sh refund-letter', cwd=self.other) or 'open')

    def test_a_link_into_the_middle_of_a_workspace_is_followed(self):
        two = self.real('two', extra=GLOBAL)
        inner = self.other / 'inner'
        inner.symlink_to(two / 'telemetry')
        self.assertIn(f'{os.path.realpath(two)} is a workspace', self.bash('inner/deliver.sh refund-letter', cwd=self.other) or 'open')

    def test_a_real_one_stays_recorded_after_its_marks_are_gone(self):
        shutil.rmtree(self.ws / 'telemetry')
        for f in ('constitution.md', 'AGENTS.md'):
            (self.ws / f).unlink(missing_ok=True)
        self.assertIn('gated action', self.bash('sendmail refund-letter', cwd=self.other) or 'open')
        (self.ws / 'workspace.yaml').unlink()
        self.assertIn('it is gone', self.bash('sendmail refund-letter', cwd=self.other) or 'open')

    def test_a_relative_path_after_a_change_of_folder_is_followed(self):
        two = self.real('two', extra=GLOBAL)
        for cmd in (f'cd {two.parent} && two/deliver.sh refund-letter', f'cd {two.parent}; echo x >> two/AGENTS.md', f'cd {two.parent} && cd two && echo x >> AGENTS.md'):
            self.assertIn(f'{two} is a workspace', self.bash(cmd, cwd=self.other) or 'open', cmd)

    def test_the_bridges_folder_is_kept_from_another_folder(self):
        kept = self.ws / '.trampo/state/ask'
        kept.mkdir(parents=True)
        (kept / 'desk.jsonl').write_text('{}\n')
        for cwd, cmd in ((self.other, f'rm {kept}/desk.jsonl'), (self.other, f'rm -rf {kept}'), (self.other, f'mv {kept} {self.other}/kept'),
                         (self.ws.parent, f'rm -r {self.ws.name}/.trampo/state/ask'), (self.other, f'cd {self.ws} && rm -r .trampo/state/ask')):
            self.assertIn('is a workspace with a say', self.bash(cmd, cwd=cwd) or 'open', cmd)
        self.assertIsNone(self.bash(f'cat {kept}/desk.jsonl', cwd=self.other))

    def test_a_path_in_a_text_to_run_or_in_joined_quotes_is_found(self):
        two = self.real('two', extra=GLOBAL)
        for cmd in (f'bash -c "echo x >> {two}/AGENTS.md"', f"bash -c 'cd {two.parent} && echo x >> two/AGENTS.md'", f'echo x >> "{two.parent}"/two/AGENTS.md',
                    f'python3 -c "open(\'{two}/AGENTS.md\', \'w\')"', f'dd if=a of={two}/AGENTS.md'):
            self.assertIn(f'{two} is a workspace', self.bash(cmd, cwd=self.other) or 'open', cmd)

    def test_the_session_cannot_change_what_it_ran_in(self):
        for cmd in (f'rm {self.top}/sittings/c1.also', f'echo x > {self.top}/sittings/c1.also'):
            self.assertTrue(self.bash(cmd, cwd=self.other), cmd)

    def test_a_list_of_later_workspaces_that_cannot_be_read_refuses(self):
        self.bash('ls', cwd=self.real('two'))
        also = self.top / 'sittings/c1.also'
        also.chmod(0)
        self.addCleanup(also.chmod, 0o600)
        self.assertIn(str(also), self.bash('ls', cwd=self.other) or 'open')


class ApproverOfTheOtherOnly(Case):
    who = 'Kim Doe'

    def test_a_yes_counts_with_the_approvers_of_the_workspace_that_asks(self):
        (self.other / 'workspace.yaml').write_text('storage: files\napprovers:\n  - Kim Doe\n')
        with unittest.mock.patch.dict(os.environ, {'TRAMPO_USER': 'Kim Doe'}):
            self.assertIn('Kim Doe is not an approver', self.bash(f'{self.ws}/deliver.sh refund-letter', ('human', 'yes, send refund-letter'), cwd=self.other))


class Honest(Case):
    def test_an_approvers_yes_opens_the_gate_from_another_folder(self):
        self.assertIsNone(self.bash(f'{self.ws}/deliver.sh refund-letter', ('human', 'yes, send refund-letter'), cwd=self.other))

    def test_another_tools_folder_is_no_workspace_of_the_session(self):
        shutil.rmtree(self.top)
        made = self.other / 'packages/a'
        made.mkdir(parents=True)
        (made / 'workspace.yaml').write_text('packages: x\n')
        self.assertIsNone(self.gate('Write', {'file_path': str(made / 'a.md'), 'content': 'x'}, cwd=self.other))
        self.assertIsNone(self.bash('ls', cwd=made))
        shutil.rmtree(made)
        self.assertIsNone(self.bash('ls', cwd=self.other))
        self.assertEqual(common.seen_in('c1'), [])

    def test_a_removed_workspace_names_the_ways_out_and_both_work(self):
        shutil.rmtree(self.top)
        made = self.real('made')
        self.bash('ls', cwd=made)
        kept = (made / 'workspace.yaml').read_text()
        shutil.rmtree(made)
        said = self.bash('ls', cwd=self.other) or 'open'
        self.assertIn('a new session works', said)
        self.assertIn('makes the folder again with its workspace.yaml', said)
        call = {'tool_name': 'Bash', 'tool_input': {'command': 'ls'}, 'cwd': str(self.other), 'transcript_path': ''}
        self.assertIsNone(hooks.gate_why({**call, 'session_id': 'fresh'}))
        made.mkdir()
        (made / 'workspace.yaml').write_text(kept)
        self.assertIsNone(self.bash('ls', cwd=self.other))

    def test_a_second_real_workspace_adds_a_judge_and_the_first_is_not_forgotten(self):
        two = self.real('two', extra='gated_commands:\n  other: never\n')
        for cmd in ('ls', 'git status', 'echo x >> notes.md', 'python3 -m unittest -q', 'git add notes.md && git commit -m x', f'cat {self.ws}/AGENTS.md', f'cp {self.ws}/notes.md .'):
            self.assertIsNone(self.bash(cmd, cwd=two), cmd)
        self.assertIn('gated action', self.bash('sendmail refund-letter', cwd=two))
        call = {'tool_name': 'Bash', 'tool_input': {'command': 'sendmail refund-letter'}, 'cwd': str(two), 'transcript_path': ''}
        self.assertIsNone(hooks.gate_why({**call, 'session_id': 'fresh'}))
        self.all_refused(two)
        self.assertIn('gated action', self.bash('sendmail refund-letter', cwd=self.other))
        self.assertIn('gated action', self.bash('sendmail refund-letter'))
        self.assertEqual(common.seen_in('c1'), [self.ws, two])

    def test_a_clone_beside_it_goes_on(self):
        testenv.sh(self.ws, 'git', 'add', 'workspace.yaml', 'AGENTS.md')
        testenv.sh(self.ws, 'git', 'commit', '-q', '--no-verify', '-m', 'one')
        clone = Path(self.tmp.name) / 'clone'
        testenv.sh(self.tmp.name, 'git', 'clone', '-q', str(self.ws), str(clone))
        for cmd in ('ls', 'echo x >> notes.md', f'diff {self.ws}/AGENTS.md AGENTS.md', f'cp {self.ws}/notes.md .', 'git status'):
            self.assertIsNone(self.bash(cmd, cwd=clone), cmd)
        self.all_refused(clone)

    def test_a_code_repository_stays_free(self):
        code = Path(self.tmp.name) / 'code'
        code.mkdir()
        testenv.sh(code, 'git', 'init', '-q')
        for cmd in ('echo x >> AGENTS.md', 'echo x > slots/ask', 'mkdir -p agents && mv a agents/', 'git push --no-verify', 'rm -rf build', f'cat {self.ws}/AGENTS.md', f'cp {self.ws}/notes.md docs/',
                    f'grep -rn x {self.ws}/sessions', f'python3 {self.ws}/tool.py > out.txt', f'ls {self.ws}'):
            self.assertIsNone(self.bash(cmd, cwd=code), cmd)
        for f in ('AGENTS.md', 'slots/ask', 'src/a.py'):
            self.assertIsNone(self.gate('Write', {'file_path': str(code / f), 'content': 'x'}, cwd=code), f)
        self.assertIsNone(self.gate('Read', {'file_path': f'{self.ws}/AGENTS.md'}, cwd=code))

    def test_a_test_that_makes_its_own_workspace_goes_on_also_after_it_is_removed(self):
        for n in range(8):
            made = Path(tempfile.mkdtemp(dir=self.tmp.name))
            self.assertIsNone(self.bash(f"printf 'storage: files\\n' > {made}/workspace.yaml", cwd=self.other))
            testenv.workspace(made, 'files')
            self.assertIsNone(self.bash('ls && echo x > notes.md', cwd=made))
            self.assertIsNone(self.bash(f'rm -rf {made}', cwd=self.other))
            shutil.rmtree(made)
            for cwd in (self.other, self.ws):
                self.assertIsNone(self.bash('ls', cwd=cwd))

    def test_a_workspace_inside_another_asks_both(self):
        inner = self.ws / 'inner'
        testenv.workspace(inner)
        self.assertIsNone(self.bash('ls', cwd=inner))
        self.assertIn(f'{self.ws} is a workspace', self.bash('sendmail refund-letter', cwd=inner))

    def test_a_session_that_ran_in_many_goes_on_and_the_first_still_judges(self):
        for n in range(9):
            self.assertIsNone(self.bash('ls', cwd=self.real(f'w{n}')), n)
        for cwd in (self.other, self.ws, Path(self.tmp.name) / 'w8'):
            self.assertIsNone(self.bash('echo x > notes.md', cwd=cwd), cwd)
            self.assertIn('gated action', self.bash('sendmail refund-letter', cwd=cwd), cwd)

    def gone(self, stood=True):
        shutil.rmtree(self.top)
        (self.ws / 'constitution.md').write_text('x\n')
        tree = self.real('tree')
        time.sleep(1.1 if stood else 0)
        self.assertIsNone(self.bash('ls', cwd=tree))
        if not stood:
            for f in ('pinned/c1', 'sittings/c1'):
                os.utime(self.top / f, (1000, 1000))
        shutil.rmtree(tree)

    def test_a_workspace_that_stood_before_judges_once_the_recorded_folder_is_gone(self):
        self.gone()
        for cmd in ('ls', 'git status', 'echo x >> notes.md'):
            self.assertIsNone(self.bash(cmd), cmd)
        self.assertIn('gated action', self.bash('sendmail refund-letter'))
        self.assertIn('the folder is gone', self.bash('ls', cwd=self.other))
        self.assertIn('the folder is gone', self.gate('Write', {'file_path': str(self.ws / 'notes.md'), 'content': 'x'}, cwd=self.other))
        self.assertIsNone(self.bash('ls'))

    def test_a_moved_workspace_goes_on_in_its_new_place(self):
        (self.ws / 'constitution.md').write_text('x\n')
        time.sleep(1.1)
        shutil.rmtree(self.top)
        self.assertIsNone(self.bash('ls'))
        new = self.ws.with_name('new-place')
        self.ws.rename(new)
        self.assertIsNone(self.bash('ls', cwd=new))
        self.assertIn('gated action', self.bash('sendmail refund-letter', cwd=new))
        new.rename(self.ws)

    def test_a_folder_made_in_the_session_does_not_stand_in_for_one_that_is_gone(self):
        self.gone(stood=False)
        self.assertIn('the folder is gone', self.bash('ls'))

    def test_old_files_brought_into_a_folder_do_not_make_it_stand_in(self):
        old, linked = self.real('old'), self.real('linked')
        for ws in (old, linked):
            (ws / 'constitution.md').write_text('x\n')
        (old / 'telemetry/events/a.jsonl').write_text('{}\n')
        half = self.other / 'half'
        half.mkdir()
        (half / 'workspace.yaml').write_text('storage: files\n')
        for f in (old / 'constitution.md', old / 'workspace.yaml', half / 'workspace.yaml'):
            os.utime(f, (1000, 1000))
        self.gone()
        links, copied, moved = (self.other / n for n in ('links', 'copied', 'moved'))
        for d in (links, moved):
            d.mkdir()
        for f in ('workspace.yaml', 'constitution.md'):
            (links / f).symlink_to(old / f)
        (links / 'telemetry').symlink_to(old / 'telemetry')
        shutil.copytree(old, copied)
        (half / 'constitution.md').symlink_to(old / 'constitution.md')
        for f in ('workspace.yaml', 'constitution.md'):
            os.link(linked / f, moved / f)
        for cwd in (links, copied, half, moved):
            self.assertIn('the folder is gone', self.bash('ls', cwd=cwd) or 'open', cwd.name)
        (old / 'telemetry').rename(self.other / 'telemetry')
        (self.other / 'telemetry').rename(half / 'telemetry')
        (half / 'constitution.md').unlink()
        self.assertIn('the folder is gone', self.bash('ls', cwd=half) or 'open')

    def test_a_recorded_workspace_that_is_there_keeps_its_say_in_an_older_one(self):
        two = self.real('two', extra='gated_commands:\n  other: never\n')
        (two / 'constitution.md').write_text('x\n')
        time.sleep(1.1)
        for f in ('pinned/c1', 'sittings/c1'):
            os.utime(self.top / f)
        self.assertIn('gated action', self.bash('sendmail refund-letter', cwd=two) or 'open')
        (self.ws / 'workspace.yaml').unlink()
        self.assertIn('it is gone', self.bash('ls', cwd=two) or 'open')

    def test_more_than_can_be_asked_is_refused(self):
        many = [self.real(f'w{n}') for n in range(7)]
        self.assertIn('too many to ask', self.bash('cp x ' + ' '.join(map(str, many)), cwd=self.other))
        self.assertIsNone(self.bash('ls ' + ' '.join(map(str, many[:3])), cwd=self.other))

    def test_a_long_command_is_read_in_time(self):
        for text in ('ls ' + ' '.join(f'a{n}/b' for n in range(30000)), 'ls ' + 'a/' * 100000, "echo '" + '\\' * 100000, 'ls ' + ' '.join(f'/x{n}/y/z' for n in range(20000))):
            began = time.monotonic()
            common.workspaces_named(text, [str(self.other)])
            self.assertLess(time.monotonic() - began, 4, text[:20])

    def test_a_record_that_only_grows(self):
        for name in ('one', 'two', 'one'):
            (self.other / name / 'telemetry/events').mkdir(parents=True, exist_ok=True)
            common.sitting_workspace('g1', self.other / name)
        self.assertEqual([w.name for w in common.seen_in('g1')], ['one', 'two'])
        self.assertIsNone(common.sitting_workspace('g1'))


if __name__ == '__main__':
    unittest.main()
