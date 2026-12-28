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

    def began(self, at):
        real = testenv.pin
        testenv.pin = lambda sid, path: (real(sid, path), os.utime(self.top / 'pinned' / sid, (at, at)))
        os.utime(self.top / 'sittings/c1', (at, at))
        self.addCleanup(setattr, testenv, 'pin', real)


class Planted(Case):
    def test_a_full_path_from_another_folder_is_judged_by_the_workspace_it_leads_to(self):
        self.all_refused(self.other)

    def test_a_file_the_session_wrote_takes_no_judge_away_and_neither_does_its_removal(self):
        self.began(1000)
        f = self.other / 'workspace.yaml'
        (self.other / 'telemetry/events').mkdir(parents=True)
        for name, text in PLANTED.items():
            with self.subTest(name):
                f.write_text(text)
                self.all_refused(self.other)
                self.assertTrue(self.bash('sendmail refund-letter', cwd=self.other))
                f.unlink()
                self.assertIn('gated action', self.bash('sendmail refund-letter', cwd=self.other) or 'open')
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

    def test_another_workspace_that_stood_before_takes_no_judge_away_by_being_named(self):
        two = self.real('two')
        self.began(time.time() + 9)
        for cmd in (f'ls {two}; sendmail refund-letter', f'sendmail refund-letter {two}/notes.md'):
            self.assertIn('gated action', self.bash(cmd, cwd=self.other) or 'open', cmd)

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

    def test_the_session_cannot_change_when_it_began_or_what_it_ran_in(self):
        for cmd in (f'touch {self.top}/pinned/c1', f'touch -t 203001010000 {self.top}/pinned/c1', f'rm {self.top}/sittings/c1.also', f'echo x > {self.top}/sittings/c1.also'):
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

    def test_a_second_real_workspace_speaks_for_itself_and_the_first_is_not_forgotten(self):
        two = self.real('two', extra='gated_commands:\n  other: never\n')
        self.began(time.time() + 9)
        self.assertIsNone(self.bash('sendmail refund-letter', cwd=two))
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
            common.sitting_workspace('g1', Path('/made-up') / name)
        self.assertEqual([w.name for w in common.seen_in('g1')], ['one', 'two'])
        self.assertIsNone(common.sitting_workspace('g1'))


if __name__ == '__main__':
    unittest.main()
