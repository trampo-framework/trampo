#!/usr/bin/env python3
import os
import random
import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import hooks  # noqa: E402
import test_approval  # noqa: E402


class Removals(test_approval.Case):
    BY_NAME = ('rm {f}', 'rm -f -- {f}', 'rm notes/a.md {f}', 'unlink {f}', '/bin/rm "{f}"', 'git rm {f}', 'git rm -qf -- {f}', 'mv {f} old', 'mv notes/a.md {f} code', 'mv -t code {f}',
               'mv --target-directory=code {f}', 'git mv {f} old', 'git -C code rm ../{f}', 'git -c a=b rm {f}', 'sudo rm {f}', 'ls | xargs rm {f}', 'true; ( rm {f} )', 'if true; then rm {f}; fi',
               'rm ./{f}', 'rm code/../{f}', 'rm WS/{f}', 'rm /WS/{f}', 'cd code && rm ../{f}', "bash -c 'rm {f}'", "cd code; bash -c 'cd WS && rm {f}'", 'cd nope; rm {f}', 'cd code && cd WS && rm {f}')
    FILES = (('constitution.md', 'constitution.md'), ('workspace.yaml', 'workspace.yaml'), ('AGENTS.md', 'AGENTS.md'), ('slots/tracker', 'slots/tracker'), ('memory/shared/grants.md', 'grants.md'),
             ('.claude/skills/tidy-up/SKILL.md', 'skills/tidy-up'))
    FOLDERS = (('rm -r slots', 'slots/'), ('rm -rf slots/', 'slots/'), ('rmdir slots', 'slots/'), ('git rm -r slots', 'slots/'), ('mv slots old', 'slots/'), ('git mv slots old', 'slots/'),
               ('rm -r memory', 'grants.md'), ('rm -r memory/shared', 'grants.md'), ('rm -r .claude/skills', 'skills/tidy-up'), ('mv .claude/skills/tidy-up /tmp/x', 'skills/tidy-up'), ('rm -r agents', 'agents/'), ('cd slots && git rm -r .', 'slots/'), ('cd slots && git rm -r ./', 'slots/'), ('git -C slots rm -r .', 'slots/'), ('cd slots && rm -rf ../slots/.', 'slots/'),
               ('cd code && rm -r ../slots', 'slots/'), ('cd memory && git rm -r .', 'grants.md'), ('cd slots/sub && git rm -r ..', 'slots/'), ('git rm -r s*/../slots/.', 'slots/'),
               ('rm .claude/settings.json', '.claude/settings.json'))
    PATTERNS = (('rm const*', 'constitution.md'), ('rm ./[c]onstitution.??', 'constitution.md'), ('rm *.yaml', 'workspace.yaml'), ('rm -r s*', 'slots/'), ('rm slots/t*', 'slots/tracker'), ('rm */tracker', 'slots/tracker'),
                ('mv WS/*.yaml /tmp', 'workspace.yaml'), ('cd code && rm ../w*.yaml', 'workspace.yaml'), ('rm mem*/*/gr*', 'grants.md'), ('rm mem*//shared/./gr*', 'grants.md'), ('rm ../w*/constitution.md', 'constitution.md'),
                ('git rm "work*"', 'workspace.yaml'), ('rm [^z]onst*', 'constitution.md'), ('rm [!z]onst*', 'constitution.md'), ('rm const' + '*' * 300, 'more than one control file'))
    PASSES = ('rm notes/a.md', 'rm -rf node_modules', 'rm -rf code/node_modules', 'mv draft.md notes/', 'git rm notes/a.md', 'git rm --cached notes/a.md', 'git rm --cached constitution.md', 'git rm -n constitution.md',
              'rm code/constitution.md', 'rm -r code/slots', 'cd code && rm constitution.md', 'cd code && rm -r slots', 'cd code; git rm -r slots', '(cd code; rm -r *)', 'rm -rf code', 'git -C code rm constitution.md',
              'rm *.log', 'rm -f */*.log', 'rm -rf */node_modules', 'rm slots/*.bak', 'rm slots/gone', 'rm notes/*', 'rm -r BESIDE/slots', 'rm BESIDE/*.md', 'cd BESIDE && rm -r slots constitution.md', 'rm -r sessions', 'rm slots-old', 'cd code && git rm -r .', 'cd code && git rm -r ./', 'cd code/slots && git rm -r .', 'git rm -r --cached .', 'rm -f ""', 'rm [^c]onst*', 'rm -rf BESIDE/.',
              'mv notes/a.md notes/b.md', 'cat constitution.md', 'cp constitution.md /tmp/a', 'ls slots', 'echo rm constitution.md', "git commit -m 'rm constitution.md'", "grep -rn 'rm slots' notes",
              "cat > notes/b.md <<'EOF'\nrm constitution.md\nEOF", 'rm', 'mv notes/a.md', 'cd "$X" && rm constitution.md', 'cd nope && rm constitution.md', 'unlink "$(ls)"')

    def setUp(self):
        super().setUp()
        self.beside = Path(self.tmp.name) / 'shop'
        for rel in ('AGENTS.md', 'constitution.md', 'draft.md', 'notes/a.md', 'notes/a.log', 'slots/tracker', 'slots/sub/x', 'agents/a.yaml', 'memory/shared/grants.md', 'memory/note.md', '.claude/settings.json',
                    '.claude/skills/tidy-up/SKILL.md', 'code/constitution.md', 'code/slots/x', 'sessions/x', 'slots-old', 'node_modules/a.js', '../shop/constitution.md', '../shop/slots/x'):
            self.put(rel, 'x')

    def said(self, cmd, *yes, **kw):
        return self.bash(cmd.replace('WS', str(self.ws)).replace('BESIDE', str(self.beside)), *yes, **kw) or 'passed'

    def asked(self, cmd, label, **kw):
        with self.subTest(cmd):
            if label.endswith('/'):
                return self.assertRegex(self.said(cmd, ('human', f'Approved {label}'), **kw), f'{label} is a control folder|slots/sub, slots/tracker')
            self.assertIn(f"{label} is a control file (it decides what the assistant may do). It changes on an approver's yes naming {label}", self.said(cmd, **kw))

    def test_each_control_file_is_asked_about_by_name(self):
        for f, label in self.FILES:
            for cmd in self.BY_NAME:
                self.asked(cmd.replace('{f}', f), label)

    def test_a_folder_or_a_pattern_that_takes_one_along_is_asked_about_too(self):
        for cmd, label in self.FOLDERS + self.PATTERNS[:-1]:
            self.asked(cmd, label)
        self.assertIn(self.PATTERNS[-1][1], self.said(self.PATTERNS[-1][0]))

    def test_two_control_files_go_one_command_at_a_time(self):
        for cmd in ('rm -rf *', 'git rm -r .', 'cd code && git rm -r ..', 'rm -r .claude', 'rm constitution.md workspace.yaml', 'mv constitution.md slots/'):
            with self.subTest(cmd):
                self.assertIn('more than one control file', self.said(cmd))

    def test_what_is_no_control_file_passes(self):
        for cmd in self.PASSES:
            with self.subTest(cmd):
                self.assertEqual(self.said(cmd), 'passed')

    def test_the_yes_for_writing_it_opens_it_and_another_does_not(self):
        for cmd, label in (('rm constitution.md', 'constitution.md'), ('rm slots/tracker', 'slots/tracker'), ('mv work*.yaml old', 'workspace.yaml'), ('rm AGENTS.md', 'AGENTS.md')):
            with self.subTest(cmd):
                self.assertIn('needs a yes', self.said(cmd, ('human', approval.shortest_yes('grants.md'))))
                self.assertEqual(self.said(cmd, ('human', approval.shortest_yes(label))), 'passed')

    def test_a_link_goes_alone_and_a_file_reached_through_one_does_not(self):
        (self.ws / 'to-file').symlink_to('constitution.md')
        (self.ws / 'to-slots').symlink_to('slots')
        for cmd in ('rm to-file', 'rm to-slots'):
            self.assertEqual(self.said(cmd), 'passed', cmd)
        self.asked('rm to-slots/tracker', 'slots/tracker')
        self.asked('rm to-slots/tr*', 'slots/tracker')

    def test_a_control_folder_that_is_a_link_out_of_the_workspace_is_still_one(self):
        outside = Path(self.tmp.name) / 'outside'
        outside.mkdir()
        for name in ('slots', '.claude', 'memory'):
            (self.ws / name).rename(outside / name)
            (self.ws / name).symlink_to(outside / name)
        for cmd, label in (('rm slots/tracker', 'slots/tracker'), ('rm slots/t*', 'slots/tracker'), ('rm */tracker', 'slots/tracker'), ('cd slots && rm tracker', 'slots/tracker'), ('cd slots && git rm -r .', 'slots/'), ('rm slots/sub/x', 'slots/sub/x'),
                           ('rm WS/slots/tracker', 'slots/tracker'), ('rm slots', 'slots/'), ('rm .claude/settings.json', '.claude/settings.json'), ('rm -r .claude/skills/tidy-up', 'skills/tidy-up'), ('rm -r memory/shared', 'grants.md')):
            self.asked(cmd, label)
        self.assertEqual(self.said('rm memory/note.md'), 'passed')

    @unittest.skipIf(os.geteuid() == 0, 'root reads every folder')
    def test_a_folder_that_cant_be_read_costs_only_its_own_names(self):
        shut = (('.claude/skills', 0o000), ('slots', 0o300), ('agents', 0o000))
        try:
            for folder, mode in shut:
                (self.ws / folder).chmod(mode)
            for cmd, label in (('rm constitution.md', 'constitution.md'), ('rm const*', 'constitution.md'), ('rm slots/tracker', 'slots/tracker'), ('rm -r slots', 'slots/'), ('rm .claude/settings.json', '.claude/settings.json')):
                with mock.patch.object(hooks, 'basis_why', lambda *a: None):
                    self.asked(cmd, label)
        finally:
            for folder, _ in shut:
                (self.ws / folder).chmod(0o700)

    def test_another_checkout_of_the_workspace_counts_and_a_worktree_of_a_code_repository_does_not(self):
        testenv.sh(self.ws, 'git', 'add', 'workspace.yaml', 'constitution.md', 'notes/a.md')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'w')
        testenv.sh(self.beside, 'git', 'init', '-q')
        testenv.sh(self.beside, 'git', '-c', 'user.name=Robin Vale', '-c', 'user.email=test@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'w')
        trees = [Path(self.tmp.name) / name for name in ('tree', 'code-tree')]
        for repo, tree in zip((self.ws, self.beside), trees):
            testenv.sh(repo, 'git', 'worktree', 'add', '-q', str(tree), '-b', 'side')
        (trees[1] / 'constitution.md').write_text('x')
        self.asked('rm constitution.md', 'constitution.md', cwd=trees[0])
        self.asked(f'rm {trees[0]}/constitution.md', 'constitution.md')
        for cmd, cwd in (('rm notes/a.md', trees[0]), (f'rm -rf {trees[0]}', self.ws), ('rm constitution.md', trees[1]), ('rm *', trees[1])):
            self.assertEqual(self.said(cmd, cwd=cwd), 'passed', cmd)

    def test_nothing_refused_without_this_check_passes_with_it(self):
        pick = random.Random(215)
        names = ('constitution.md', 'slots', 'slots/tracker', 'slots/gone', 'work*', '*', '*/x', '.claude', 'notes/a.md', 'nope', 'WS/AGENTS.md', '"a b"', '"slots/[t]racker"', '$X/slots', "$'\\0'")
        verbs = ('rm X', 'rm -rf X X', 'mv X X', 'git rm X', 'git mv X X', 'unlink X', 'cp X X', 'echo a > X', 'cd X', 'cd code', 'cd ..', 'cd nope', 'cat X', 'tee X')
        forms = ('Y', 'Y', '( Y )', '{ Y; }', "sh -c 'Y'", 'if Y; then Y; fi')

        def fill(text, mark, of):
            return ''.join(pick.choice(of) if ch == mark else ch for ch in text)
        for _ in range(300):
            cmd = ''.join(fill(fill(pick.choice(forms), 'Y', verbs), 'X', names) + pick.choice(('; ', ' && ', ' || ', '\n')) for _ in range(pick.randint(1, 4))) + 'true'
            with mock.patch.object(hooks, 'removed_controls', lambda *a: ((), ())):
                before = self.said(cmd)
            if before != 'passed':
                with self.subTest(cmd):
                    self.assertNotEqual(self.said(cmd), 'passed')

    def test_a_check_that_fails_leaves_the_write_check_standing(self):
        with mock.patch.object(hooks, 'removed_controls', side_effect=ValueError):
            self.asked('echo a > constitution.md', 'constitution.md')

    def test_a_very_long_pattern_does_not_hide_the_write_before_it(self):
        for word in ('[' * 30_000, '[^' * 30_000, '*a' * 30_000, '[a]' * 30_000, 's*/' + '[' * 30_000):
            with self.subTest(word[:8]):
                began = time.process_time()
                self.assertIn('control file', self.said('echo a > constitution.md; rm ' + word))
                self.assertLess(time.process_time() - began, 5)

    def test_a_long_removal_is_read_in_time_and_no_other_folder_is_listed(self):
        (self.ws / 'many').mkdir()
        size = 200_000
        shapes = {'names': 'rm ' + ' '.join(f'a{n}' for n in range(size // 7)), 'folders': 'rm ' + ' '.join(f'{n}/x' for n in range(size // 8)), 'patterns': 'rm ' + ' '.join(f'*{n}' for n in range(size // 7)),
                  'deep patterns': 'rm ' + ' '.join(f'*/*{n}' for n in range(size // 9)), 'one word': 'rm ' + 'a/' * (size // 2), 'one name': 'rm ' + 'a' * size, 'commands': 'rm b;' * (size // 5),
                  'moves': 'cd a;rm b;' * (size // 10), 'listing': 'rm ' + 'many/* ' * (size // 7),
                  'short brackets': 'rm ' + ('[' * 250 + ' ') * (size // 251), 'distinct brackets': 'rm ' + ' '.join('[' * 240 + str(n) for n in range(size // 245)),
                  'short stars': 'rm ' + ' '.join('*t' * 120 + str(n) for n in range(size // 245)), 'bracket parts': 'rm ' + ('[' * 250 + '/') * (size // 251), 'not': 'rm ' + ' '.join(f'[^{n}]z*' for n in range(size // 10))}
        for name, cmd in shapes.items():
            with self.subTest(name), mock.patch.object(os, 'scandir', side_effect=os.scandir) as scanned, mock.patch.object(os, 'listdir', side_effect=os.listdir) as listed:
                began = time.process_time()
                self.assertEqual(hooks.removed_controls(self.ws, cmd, str(self.ws)), (set(), []))
                self.assertLess(time.process_time() - began, 5)
                self.assertFalse([c for c in scanned.call_args_list + listed.call_args_list if 'many' in str(c)])


TAKES = (('git clean -f', 'slots/new'), ('git clean -fd', 'slots/new .claude/skills/new-one/SKILL.md'), ('git clean -xdf', 'slots/new .claude/skills/new-one/SKILL.md slots/x.ign'), ('git clean -fX', 'slots/x.ign'),
         ('git clean -f slots', 'slots/new'), ('git clean -fd .claude', '.claude/skills/new-one/SKILL.md'), ('cd slots && git clean -f', 'slots/new'), ('git -C slots clean --force', 'slots/new'), ("git clean -fd -e '.claude'", 'slots/new'),
         ('git checkout -f', 'slots/staged'), ('git checkout -f --', 'slots/staged'), ('git checkout -fb x', 'slots/staged'), ('git checkout -f feature --', 'slots/staged'),
         ('git switch --discard-changes feature', 'slots/staged'), ('git switch -f -c x feature', 'slots/staged'), ('git -C code/.. switch --force feature', 'slots/staged'), ('git restore -SW .', 'slots/staged'), ('git restore --source=old slots', 'slots/tracked slots/staged'),
         ('git restore -s same .', 'slots/staged agents/feature.yaml'), ('cd slots && git restore -s old .', 'slots/tracked slots/staged'), ('git reset --hard', 'slots/staged'), ('git reset --hard same', 'slots/staged agents/feature.yaml'),
         ('git reset --hard HEAD~1', 'slots/staged agents/feature.yaml'), ('git reset --merge same', 'slots/staged agents/feature.yaml'), ('git stash', 'slots/staged'), ('git stash push -m x', 'slots/staged'), ('git stash -u -k', 'slots/new .claude/skills/new-one/SKILL.md'),
         ('git stash push -u -- slots', 'slots/staged slots/new'), ('git stash -- slots', 'slots/staged'), ('git stash -u -- slots', 'slots/staged slots/new'), ('git stash -u -- .', 'slots/staged slots/new .claude/skills/new-one/SKILL.md'), ('cd src && git stash -u -k', 'slots/new .claude/skills/new-one/SKILL.md'), ('git stash push -a -- slots', 'slots/staged slots/new slots/x.ign'), ("bash -c 'git stash'", 'slots/staged'), ('cd nope; git stash', 'slots/staged'))
FREE = ('git switch main', 'git checkout main', 'git checkout -b x', 'git switch -c x', 'git switch -c x main', 'git checkout --detach origin/main', 'git switch old', 'git checkout old', 'git checkout -', 'git checkout -b x old', 'git switch -C x old', 'git checkout -f src/a.py', 'git checkout -f -- src/a.py', 'git checkout -f old -- src/a.py', 'git checkout -- src/a.py', 'git checkout src/a.py', 'git checkout old -- src/a.py', 'git checkout .', 'git restore src/a.py', 'git restore .',
        'git restore --staged .', 'git restore -s old', 'git restore --overlay -s old .', 'git restore --source=old src', 'git restore --source=old --staged slots', 'git reset', 'git reset --soft old', 'git reset old', 'git reset --keep', 'git stash -k', 'git stash list', 'git stash -- src', 'git switch -f -c x', 'git stash push -m slots -- src', 'git stash -k; git stash pop',
        'git clean -n', 'git clean -fdn', 'git clean', 'git clean -fd src', 'cd src && git clean -fdx', "git clean -fd -e slots -e .claude", "git clean -fd --exclude=slots --exclude=.claude", 'cd code && git clean -fdx', 'cd code && git stash -u', 'cd code && git switch old', 'git -C code reset --hard old', 'cd code/slots && git clean -fd')
PLACED = '''git switch -q -c feature; echo '*.ign' > .gitignore; echo code/ >> .gitignore; echo sessions/ >> .gitignore; mkdir -p slots src agents .claude/skills/new-one
echo a > src/a.py; git add -A . ':!slots' ':!.claude' ':!agents'; git commit -qm old; git branch old
echo a > slots/tracked; git add slots; git commit -qm main; git branch same; git branch -f main; git update-ref refs/remotes/origin/main main
git switch -q same; git switch -q feature; echo a > agents/feature.yaml; git add agents; git commit -qm feature; echo a > slots/staged; git add slots
echo a > slots/new; echo a > slots/x.ign; echo a > .claude/skills/new-one/SKILL.md; echo a > src/b.py
git init -q -b main code; cd code; git config user.name 'Robin Vale'; git config user.email test@example.invalid; git commit -q --allow-empty -m old; git branch old
mkdir slots; echo a > slots/a; git add .; git commit -qm a; echo a > slots/b; git add .; echo a > slots/c'''


class TakenByGit(test_approval.Case):
    CONTROLS = ('workspace.yaml', 'slots/tracked', 'slots/staged', 'slots/new', 'slots/x.ign', 'agents/feature.yaml', '.claude/skills/new-one/SKILL.md')

    def setUp(self):
        super().setUp()
        testenv.sh(self.ws, 'bash', '-ec', PLACED)

    def asked(self, cmd, **kw):
        found = hooks.removed_controls(self.ws, cmd, str(kw.get('cwd') or self.ws))[0]
        self.assertEqual(bool(found), 'control file' in (self.bash(cmd, **kw) or ''), cmd)
        return found

    def really_taken(self, cmd):
        copy = Path(self.tmp.name) / 'copy'
        shutil.copytree(self.ws, copy, symlinks=True)
        testenv.sh(copy, 'git', 'update-index', '-q', '--refresh')
        subprocess.run(['bash', '-c', cmd], cwd=copy, capture_output=True, stdin=subprocess.DEVNULL)
        gone = {f for f in self.CONTROLS if not (copy / f).exists()}
        shutil.rmtree(copy)
        return gone

    def test_git_is_asked_what_goes_and_each_control_file_of_it_waits_for_its_yes(self):
        for cmd, files in TAKES:
            with self.subTest(cmd):
                self.assertEqual(self.really_taken(cmd), set(files.split()))
                self.assertEqual(self.asked(cmd), {approval.control_label(f) for f in files.split()})

    def test_what_git_takes_together_is_left_to_a_person_with_the_files_named(self):
        self.assertIn('take these control files off the disk together: agents/feature.yaml, slots/staged. A yes covers one, so a person runs this command', self.bash('cd slots; git reset --hard same'))
        self.assertIn('one command for each', self.bash('rm slots/new agents/feature.yaml'))
        self.put('constitution.md', 'x')
        for cmd in ('rm constitution.md; git stash', 'git stash; rm constitution.md'):
            self.assertIn('(constitution.md, slots/staged). Each changes on its own yes: one command for each', self.bash(cmd))

    def test_an_error_in_the_question_to_git_leaves_the_rm_check_standing(self):
        self.put('constitution.md', 'x')
        with mock.patch.object(hooks, 'git_takes', side_effect=RuntimeError):
            self.assertEqual(self.asked('git stash; rm constitution.md'), {'constitution.md'})

    def test_the_questions_share_one_time_and_fetch_nothing(self):
        asked = []
        with mock.patch.object(subprocess, 'run', side_effect=lambda *a, run=subprocess.run, **kw: asked.append(kw) or run(*a, **kw)):
            self.asked('git stash -u; git stash -a')
        asked = [kw for kw in asked if 'env' in kw][:4]
        left = [kw['timeout'] for kw in asked]
        self.assertEqual((left, len(left)), (sorted(left, reverse=True), 4))
        self.assertLess(left[-1], left[0])
        self.assertLess(left[0], hooks.TAKES_SECONDS)
        self.assertEqual({kw['env']['GIT_NO_LAZY_FETCH'] for kw in asked}, {'1'})

    def test_everyday_git_work_and_a_code_repository_stay_free(self):
        for cmd in FREE:
            with self.subTest(cmd):
                left = {'agents/feature.yaml', 'slots/tracked'} if re.fullmatch('git (switch|checkout) [^/]*(old|main|-)|.* origin/main', cmd) else set()
                self.assertLessEqual(self.really_taken(cmd), left)
                self.assertEqual(self.asked(cmd), set())

    def test_the_yes_for_the_file_opens_it(self):
        self.assertIn('needs a yes', self.bash('git clean -f slots'))
        self.assertIsNone(self.bash('git clean -f slots', ('human', approval.shortest_yes('slots/new'))))

    def test_a_word_of_the_line_is_never_an_option_or_a_program_to_the_question(self):
        out, ran = Path(self.tmp.name) / 'out', Path(self.tmp.name) / 'ran'
        for name in ('alias.clean', 'core.fsmonitor', 'core.pager', 'diff.external', 'filter.f.clean'):
            testenv.sh(self.ws, 'git', 'config', name, f'touch {ran}; false')
        (self.ws / '.gitattributes').write_text('* filter=f diff=f\n')
        for cmd in (f'git restore --source=--output={out} .', f'git reset --hard -- --output={out}', f'git checkout -- --output={out}', f'git clean -f -- --output={out}', f'git clean -f "$(touch {out})"', 'git stash', 'git clean -fd', 'git switch old'):
            self.asked(cmd)
            self.assertEqual([p.name for p in out.parent.iterdir() if p.name.startswith(('out', 'ran'))], [], cmd)

    def test_no_answer_in_time_lets_it_through_and_leaves_the_other_checks_standing(self):
        many = ''.join(f'git clean -f a{n}; git reset --hard no-commit-{n}; ' for n in range(3000))
        asked, real = [], subprocess.run

        def slow(cmd, *args, **kw):
            if 'clean' in cmd or 'diff-index' in cmd:
                asked.append(cmd)
                time.sleep(.05)
            return real(cmd, *args, **kw)
        with mock.patch.object(hooks, 'TAKES_SECONDS', .5), mock.patch.object(hooks.subprocess, 'run', slow):
            self.assertIn('constitution.md is a control file', self.bash(many + 'echo a > constitution.md'))
        self.assertTrue(0 < len(asked) <= 20, len(asked))
        (self.ws / 'constitution.md').write_text('x')
        for odd in ("git clean -f $'a\\0b'", 'git -C "$X" stash', 'git', 'git restore -s', 'git reset --hard ' + 'a' * 300_000):
            with self.subTest(odd[:20]):
                self.assertEqual(self.asked('rm constitution.md; ' + odd), {'constitution.md'})
        with mock.patch.object(hooks, 'TAKES_SECONDS', 0):
            self.assertEqual(self.asked('git stash'), set())

    def test_another_checkout_of_the_workspace_counts(self):
        tree = Path(self.tmp.name) / 'tree'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(tree), 'same')
        self.assertEqual(self.asked('git reset --hard old', cwd=tree), {'slots/tracked'})
        self.assertEqual(self.asked('git clean -fd', cwd=tree), set())


if __name__ == '__main__':
    unittest.main()
