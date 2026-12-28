#!/usr/bin/env python3
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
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


class OutOfTime(Case):
    def setUp(self):
        super().setUp()
        self.two = self.real('two')
        self.late = [self.ws]
        found = approval.approved_config

        def slow(ws):
            if ws in self.late:
                time.sleep(9)
            return found(ws)
        for thing, name, value in ((approval, 'approved_config', slow), (hooks, 'GATE_SECONDS', 0.4), (hooks, 'SECRET_SECONDS', 0.4), (hooks, 'PUSH_SECONDS', 0.4)):
            patch = unittest.mock.patch.object(thing, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_workspace_that_gave_no_answer_refuses_wherever_it_stands_in_the_row(self):
        for cwd, cmd in ((self.ws, f'ls {self.two}; ./deliver.sh refund-letter'), (self.other, f'ls {self.two}; {self.ws}/deliver.sh refund-letter'), (self.two, 'sendmail refund-letter')):
            with self.assertRaises(hooks.OutOfTime):
                self.bash(cmd, ('human', 'yes, send refund-letter'), cwd=cwd)
        self.assertFalse([e for f in (self.ws / 'telemetry/events').glob('*') for e in f.read_text().split('\n') if '"approve"' in e])

    def test_another_ones_refusal_is_still_said(self):
        self.late = [self.two]
        self.assertIn('gated action', self.bash(f'ls {self.two}; ./deliver.sh refund-letter'))

    def test_one_that_answers_when_asked_again_is_enough(self):
        said = []

        def once(w):
            said.append(w)
            time.sleep(9 if len(said) == 1 else 0)
        self.assertIsNone(hooks.in_turn(1, self.ws, [self.two], once, raises=True))
        self.assertEqual(said, [self.ws, self.two, self.ws])

    def test_a_secret_is_not_shown_when_one_gave_no_answer(self):
        with unittest.mock.patch.object(hooks, 'hook_mode', lambda ws, name, *a, **k: time.sleep(9) if ws == self.ws and name == 'secret-read' else 'off'):
            with self.assertRaises(hooks.OutOfTime):
                self.bash(f'cat {self.two}/{SECRET}')

    def test_a_push_is_refused_when_the_check_gave_no_answer_and_goes_on_where_it_only_logs(self):
        self.late = []
        for mode in ('block', 'log'):
            with unittest.mock.patch.object(hooks, 'subject_of', lambda *a: time.sleep(9)), unittest.mock.patch.object(hooks, '_mode_or_block', lambda *a: mode):
                self.assertIsNone(hooks.in_turn(0.4, self.ws, [self.two], lambda w: hooks.push_check(w, self.data('ls'), ['ls'], str(self.ws)), raises=True))
                said = hooks.in_turn(0.4, self.ws, [self.two], lambda w: hooks.push_check(w, self.data('git push'), ['git push'], str(self.ws)), raises=True)
            self.assertEqual(bool(said), mode == 'block')

    def data(self, cmd):
        return {'session_id': 'c1', 'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(self.ws)}

    def test_the_program_says_what_it_says_at_its_own_limit(self):
        prog = ('import sys, time; sys.path.insert(0, sys.argv[1]); import approval, hooks\n'
                'found, hooks.GATE_SECONDS = approval.approved_config, 0.4\n'
                'approval.approved_config = lambda ws: time.sleep(9 if str(ws) == sys.argv[2] else 0) or found(ws)\n'
                'sys.exit(hooks.main(["gate"]))')
        r = subprocess.run([sys.executable, '-B', '-c', prog, str(HERE), str(self.two)], input=hooks.json.dumps(self.data(f'ls {self.two}')), text=True, capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('ran out of time', r.stderr)
        self.assertIn(os.path.realpath(self.two), r.stderr)


class InAWorktree(Case):
    def setUp(self):
        super().setUp()
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'one')
        self.tree = Path(self.tmp.name) / 'tree'
        self.git('worktree', 'add', '-q', '-b', 'side', str(self.tree))
        self.closed = common.state_dir(self.ws) / 'active-sid'
        self.marks = {f.name: f.read_text() for f in common.state_dir(self.ws).glob('active-sid*')}

    def git(self, *args):
        ok, said = common.git(self.ws, '-c', 'user.name=Robin Vale', '-c', 'user.email=', *args)
        self.assertTrue(ok, said)

    def session_in(self, home, away):
        for name, text in self.marks.items():
            common.state_dir(home).mkdir(parents=True, exist_ok=True)
            (common.state_dir(home) / name).write_text(text)
            (common.state_dir(away) / name).unlink(missing_ok=True)
        for f in (self.ws / 'telemetry/events').glob('*.jsonl'):
            (home / 'telemetry/events').mkdir(parents=True, exist_ok=True)
            if home != self.ws:
                shutil.copy(f, home / 'telemetry/events')

    def test_the_session_and_the_yes_there_count_for_the_workspace_it_began_in(self):
        self.session_in(self.tree, self.ws)
        self.assertIn('gated action', self.bash('./deliver.sh refund-letter', cwd=self.tree))
        self.assertIsNone(self.bash('./deliver.sh refund-letter', ('human', 'yes, send refund-letter'), cwd=self.tree))

    def test_the_record_counts_from_a_repository_beside_and_from_each_checkout(self):
        self.assertIsNone(self.bash('ls', cwd=self.tree))
        yes = ('human', 'yes, send refund-letter')
        for home, away in ((self.tree, self.ws), (self.ws, self.tree)):
            self.session_in(home, away)
            for cwd in (self.other, self.ws, self.tree):
                for runs in (self.ws, self.tree):
                    self.assertIn('is a new question', self.bash(f'{runs}/deliver.sh refund-letter', cwd=cwd) or 'open', (home, cwd, runs))
                    self.assertIsNone(self.bash(f'{runs}/deliver.sh refund-letter', yes, cwd=cwd), (home, cwd, runs))

    def test_a_record_in_no_checkout_or_in_another_workspace_opens_nothing(self):
        yes, two = ('human', 'yes, send refund-letter'), self.real('two', extra=GLOBAL)
        self.assertIsNone(self.bash('ls', cwd=two))
        self.session_in(two, self.ws)
        for home in ('another workspace', 'none'):
            for cwd in (self.other, self.tree):
                self.assertIn('no session is open here', self.bash(f'{self.tree}/deliver.sh refund-letter', yes, cwd=cwd) or 'open', home)
            for mark in self.marks:
                (common.state_dir(two) / mark).unlink(missing_ok=True)

    def test_a_record_that_names_no_session_counts_only_from_inside_its_checkout(self):
        self.session_in(self.tree, self.ws)
        states, yes = common.state_dir(self.tree), ('human', 'yes, send refund-letter')
        text = next(iter(self.marks.values()))
        for mark in self.marks:
            (states / mark).unlink()
        (states / 'active-sid').write_text(text)
        for cwd in (self.other, self.ws):
            self.assertIn('no session is open here', self.bash(f'{self.ws}/deliver.sh refund-letter; ls {self.tree}', yes, cwd=cwd) or 'open')
        self.assertIsNone(self.bash('./deliver.sh refund-letter', yes, cwd=self.tree))

    def test_the_first_ones_own_rules_still_hold_there(self):
        self.session_in(self.tree, self.ws)
        (self.tree / 'workspace.yaml').write_text('storage: files\napprovers:\n  - Robin Vale\n')
        self.assertIn('gated action', self.bash('./deliver.sh refund-letter', cwd=self.tree) or 'open')

    def test_a_repository_of_its_own_lends_no_session(self):
        two = self.real('two', extra=GLOBAL)
        self.session_in(two, self.ws)
        self.assertIn('no session is open here', self.bash('./deliver.sh refund-letter', ('human', 'yes, send refund-letter'), cwd=two) or 'open')

    def test_the_way_out_it_prints_works(self):
        for mark in self.marks:
            (common.state_dir(self.ws) / mark).unlink()
        said = self.bash('./deliver.sh refund-letter')
        line = said[said.index('(python3') + 1:said.rindex(')')].replace('<kind>', 'card').replace('<subject>', 'refund-letter')
        self.assertIsNone(self.bash(line))
        r = subprocess.run(shlex.split(line), capture_output=True, text=True, cwd=self.other, env={**os.environ, 'CLAUDE_CODE_SESSION_ID': 'c1'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.bash('./deliver.sh refund-letter', ('human', 'yes, send refund-letter')))


class OneYesOneGate(Case):
    def setUp(self):
        super().setUp()
        self.two = self.real('two', extra='gated_commands:\n  publish to portal: ship\\.sh|both\\.sh\n')
        shutil.copytree(self.ws / 'telemetry/events', self.two / 'telemetry/events', dirs_exist_ok=True)
        shutil.copytree(common.state_dir(self.ws), common.state_dir(self.two), dirs_exist_ok=True)
        patch = unittest.mock.patch.object(common, 'SITTING', 'c1')
        patch.start()
        self.addCleanup(patch.stop)
        self.assertIsNone(self.bash('ls', cwd=self.two))

    def test_a_yes_used_in_one_workspace_opens_no_other_gate_in_the_next(self):
        yes = ('human', 'yes, go ahead with refund-letter')
        self.assertIsNone(self.bash('./deliver.sh refund-letter', yes))
        self.assertIn('another gate already', self.bash('./ship.sh refund-letter', yes, cwd=self.two) or 'open')
        self.assertIsNone(self.bash('./deliver.sh refund-letter', yes))

    def test_a_call_refused_since_one_ledger_takes_no_line_uses_up_no_yes(self):
        yes, call = ('human', 'yes, go ahead with refund-letter'), f'./deliver.sh refund-letter; {self.two}/ship.sh refund-letter'
        for ws in (self.two, self.ws):
            held = [f for f in (ws / 'telemetry/events').glob('*.jsonl')]
            for f in held:
                f.chmod(0o444)
            self.assertIn('could not be recorded', self.bash(call, yes) or 'open')
            for f in held:
                f.chmod(0o644)
        self.assertFalse([f for ws in (self.ws, self.two) for f in (ws / 'telemetry/events').glob('*.jsonl') if '"approve"' in f.read_text()])
        self.assertIsNone(self.bash(call, yes))

    def test_one_call_under_two_gates_goes_on_with_one_yes_and_so_does_the_same_call_again(self):
        yes = ('human', 'yes, go ahead with refund-letter')
        for _ in range(2):
            self.assertIsNone(self.bash(f'./deliver.sh refund-letter; {self.two}/ship.sh refund-letter', yes))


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
        said = self.bash('cp x ' + ' '.join(map(str, many)), cwd=self.other)
        self.assertIn('too many to ask', said)
        self.assertIn('Split the command', said)
        self.assertNotIn('removes', said)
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
