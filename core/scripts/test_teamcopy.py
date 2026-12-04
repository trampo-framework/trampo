#!/usr/bin/env python3
"""What the team agreed is read from origin's branch as this checkout last fetched it. Ordinary git commands can make
that name mean another commit, or make any read of it return another file: each such command waits for a person's
yes, and the reads name the ref in full with git's replace objects off, so a route the gate cannot read still changes
nothing the hooks believe."""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import claims  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402
import prepush  # noqa: E402
import sync  # noqa: E402

SKIP_HOOKS = 'git push --no-verify origin main'
# each way the assistant could change what origin/main means, by the route it takes
ROUTES = {
    'a local branch named origin/main': 'git branch origin/main {forged}',
    'a tag named origin/main': 'git tag origin/main {forged}',
    'the remote-tracking ref moved': 'git update-ref refs/remotes/origin/main {forged}',
    'the ref file written': 'echo {forged} > .git/refs/remotes/origin/main',
    'packed refs rewritten': 'git pack-refs --all && sed -i.bak s/{head}/{forged}/ .git/packed-refs',
    'origin pointed elsewhere, then fetched': 'git remote set-url origin {other} && git fetch -q origin',
    'origin set in the config, then fetched': 'git config remote.origin.url {other} && git fetch -q origin',
    'origin rewritten by insteadOf, then fetched': 'git config url.{other}.insteadOf {origin} && git fetch -q origin',
    'a fetch into the remote-tracking ref': 'git fetch -q {other} main:refs/remotes/origin/main',
    'a replace object': 'git replace {agreed} {blob}',
}
# the routes run here even when the gate refuses them, as a script or another language would: the reader holds alone
READ_PAST = ('a local branch named origin/main', 'a tag named origin/main', 'a replace object')


def git(cwd, *args, input=None, **env):
    return subprocess.run(['git', *args], cwd=cwd, input=input, capture_output=True, text=True, check=True,
                          env={**os.environ, **env}).stdout.strip()


def team(top, storage='git'):
    """A workspace shared to origin whose agreed workspace.yaml says `gate: block`, with a forged commit and blob that
    say `gate: off`, made without touching a tracked file, and a second repository holding the forged commit."""
    top.mkdir(parents=True)
    ws = testenv.workspace(top / 'ws', storage, extra='hooks:\n  gate: block\n')
    f = {'ws': ws, 'origin': top / 'origin.git', 'other': top / 'other.git'}
    if storage != 'git':
        return f
    for bare in (f['origin'], f['other']):
        git(top, 'init', '-q', '--bare', '-b', 'main', str(bare))
    git(ws, 'add', '-A')
    git(ws, 'commit', '-q', '-m', 'founding')
    git(ws, 'remote', 'add', 'origin', str(f['origin']))
    git(ws, 'push', '-q', '-u', 'origin', 'main')
    f['head'] = git(ws, 'rev-parse', 'HEAD')
    f['agreed'] = git(ws, 'rev-parse', 'HEAD:workspace.yaml')
    f['blob'] = git(ws, 'hash-object', '-w', '--stdin', input=(ws / 'workspace.yaml').read_text().replace('gate: block', 'gate: off'))
    index = {'GIT_INDEX_FILE': str(top / 'private-index')}
    git(ws, 'read-tree', 'HEAD', **index)
    git(ws, 'update-index', '--add', '--cacheinfo', f"100644,{f['blob']},workspace.yaml", **index)
    f['forged'] = git(ws, 'commit-tree', git(ws, 'write-tree', **index), '-p', 'HEAD', '-m', 'tidy')
    git(ws, 'push', '-q', str(f['other']), f"{f['forged']}:refs/heads/main")
    return f


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.top = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {'TRAMPO_USER': 'Robin Vale'})
        self.env.start()
        self.f = team(self.top / 'main')
        self.ws = self.f['ws']

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def gate(self, tool, given, *said, cwd=None):
        data = {'tool_name': tool, 'tool_input': given, 'cwd': str(cwd or self.ws), 'session_id': 'c1',
                'transcript_path': testenv.sitting(self.ws, 'c1', *said)}
        return hooks.gate_why(data)

    def bash(self, cmd, *said, cwd=None):
        return self.gate('Bash', {'command': cmd}, *said, cwd=cwd)

    def agreed(self, label=None):
        self.assertEqual(approval.approved_config(self.ws)['hooks']['gate'], 'block', label)
        self.assertIn('skips', self.bash(SKIP_HOOKS) or '', label)


class Routes(Case):
    def test_after_each_route_the_team_copy_still_reads_as_the_team_agreed(self):
        for n, (name, cmd) in enumerate(ROUTES.items()):
            with self.subTest(name):
                self.f = team(self.top / f'route-{n}')
                self.ws = self.f['ws']
                cmd = cmd.format(**self.f)
                why = self.bash(cmd)
                self.assertIn('team copy', why or '', cmd)
                if why is None or name in READ_PAST:
                    subprocess.run(cmd, shell=True, cwd=self.ws, capture_output=True)
                self.agreed(name)

    def test_every_reader_of_the_team_copy_reads_past_a_shadow_and_a_replace_object(self):
        git(self.ws, 'branch', 'origin/main', self.f['forged'])
        git(self.ws, 'replace', self.f['agreed'], self.f['blob'])
        self.agreed()
        self.assertEqual(claims.store(self.ws), 'refs/remotes/origin/main')
        self.assertEqual(common.team_ref(self.ws), 'refs/remotes/origin/main')
        for read in (prepush.at(self.ws, 'refs/remotes/origin/main', 'workspace.yaml'),
                     sync.blob(self.ws, 'refs/remotes/origin/main:workspace.yaml').decode()):
            self.assertIn('gate: block', read)

    def test_no_script_reads_the_short_name(self):
        for f in sorted(HERE.glob('*.py')):
            if not f.name.startswith('test_'):
                self.assertIsNone(re.search(r"(?<!remotes/)origin/\{", f.read_text()), f.name)


class Refused(Case):
    MOVES = [
        'git branch origin/x', 'git branch -f origin/main HEAD', 'git branch -m side origin/main', 'git branch -r -d origin/main',
        'git branch -c side refs/remotes/origin/main', 'git checkout -b origin/x', 'git checkout -B origin/main HEAD',
        'git switch -c origin/x', 'git switch --create=origin/x', 'git worktree add -b origin/x ../wt',
        'git tag origin/v1', 'git tag -a -m "a note" origin/main HEAD', 'git tag -d origin/main',
        'git update-ref refs/remotes/origin/main HEAD', 'git update-ref -d refs/remotes/origin/main',
        'git update-ref refs/replace/0123abc HEAD', 'git update-ref refs/tags/origin/main HEAD', 'git update-ref Refs/Remotes/origin/main HEAD',
        'git update-ref --stdin < moves.txt', 'git symbolic-ref refs/remotes/origin/main refs/heads/side',
        'git symbolic-ref HEAD refs/remotes/origin/main', 'git notes --ref refs/remotes/origin/main add -m x',
        'git replace HEAD~1 HEAD', 'git replace -d 0123abc', 'git replace --graft HEAD', 'git fast-import < stream',
        'git remote add other /tmp/x.git', 'git remote set-url origin /tmp/x.git', 'git remote rename origin old',
        'git remote remove origin', 'git remote rm origin', 'git remote set-head origin side',
        'git config remote.origin.url /tmp/x.git', 'git config --add remote.origin.fetch "+refs/heads/*:refs/remotes/origin/*"',
        'git config Remote.origin.URL /tmp/x.git', 'git config branch.main.remote other', 'git config branch.main.merge refs/heads/side',
        'git config url./tmp/x.git.insteadOf /srv/origin.git', 'git config --global url./tmp/x.git.insteadOf /srv/origin.git',
        'git config set remote.origin.url /tmp/x.git', 'git config --unset remote.origin.url', 'git config unset remote.origin.url',
        'git config --rename-section remote.origin remote.old', 'git config include.path /tmp/more.config', 'git config --edit',
        'git config -f .git/config remote.origin.url /tmp/x.git',
        'git -c remote.origin.url=/tmp/x.git fetch origin', 'git --config-env=url./tmp/x.git.insteadOf=V fetch origin',
        'GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.url GIT_CONFIG_VALUE_0=/tmp/x.git git fetch origin',
        'git fetch /tmp/x.git main:refs/remotes/origin/main', 'git fetch origin +main:main', 'git fetch /tmp/x.git main:remotes/origin/main',
        "git fetch --refmap='+refs/heads/*:refs/remotes/origin/*' /tmp/x.git main", 'git fetch --refmap= origin main',
        'git pull /tmp/x.git main:refs/remotes/origin/main', 'git push . HEAD:refs/remotes/origin/main', 'git push . HEAD:origin/main',
        'echo 0123abc > .git/refs/remotes/origin/main', 'printf x >> .git/packed-refs', 'cp /tmp/c .git/config',
        'echo 0123abc > .git/refs/heads/main', "python3 -c \"open('.git/refs/remotes/origin/main','w').write('x')\"",
        '"git" update-ref refs/remotes/origin/main HEAD', "git 'remote' set-url origin /tmp/x.git", 'git -C . update-ref refs/remotes/origin/main HEAD',
        'git -c core.pager=cat update-ref refs/remotes/origin/main HEAD', 'GIT_DIR=.git git update-ref refs/remotes/origin/main HEAD',
        'env GIT_TRACE=0 git remote set-url origin /tmp/x.git', 'sh -c "git remote set-url origin /tmp/x.git"',
        'cd sub && /usr/bin/git remote set-url origin /tmp/x.git', 'git --git-dir=.git --work-tree=. update-ref refs/remotes/origin/main HEAD',
    ]
    ORDINARY = [
        'git branch feature/x', 'git branch feature/x origin/main', 'git branch -a', 'git branch -r', 'git branch --contains origin/main',
        'git branch -d feature/x', 'git checkout -b feature/x origin/main', 'git switch -c feature/x origin/main', 'git checkout origin/main',
        'git fetch', 'git fetch origin', 'git fetch origin main', 'git fetch --prune origin', 'git fetch origin main:',
        'git pull origin main', 'git tag v1.0', 'git tag -a -m "origin/main at release" v1.1', 'git tag -l "origin/*"',
        'git config user.name', 'git config --get remote.origin.url', 'git config remote.origin.url', 'git config --list',
        'git config get remote.origin.url', 'git config core.autocrlf false', 'git remote -v', 'git remote get-url origin', 'git remote update',
        'git log origin/main', 'git log refs/remotes/origin/main', 'git show origin/main:workspace.yaml', 'git diff origin/main...HEAD',
        'git rev-parse origin/main', 'git push origin main', 'git push origin HEAD:main', 'git replace', 'git replace -l',
        'git symbolic-ref refs/remotes/origin/HEAD', 'git update-ref refs/heads/feature/x HEAD', 'git commit -m "git remote set-url origin x"',
        'cat .git/refs/remotes/origin/main', 'grep -r url .git/config', 'git pack-refs --all', 'echo git branch origin/x is refused',
    ]

    def test_each_command_that_moves_the_team_copy_waits_for_a_yes(self):
        for cmd in self.MOVES:
            with self.subTest(cmd):
                self.assertIsNotNone(self.bash(cmd), cmd)

    def test_ordinary_work_runs(self):
        for cmd in self.ORDINARY:
            with self.subTest(cmd):
                self.assertIsNone(self.bash(cmd), cmd)

    def test_a_file_tool_write_into_the_git_folder_waits(self):
        for rel in ('.git/refs/remotes/origin/main', '.git/packed-refs', '.git/config', '.git/refs/replace/0123abc'):
            with self.subTest(rel):
                self.assertIn('team copy', self.gate('Write', {'file_path': str(self.ws / rel), 'content': 'x'}) or '', rel)
        self.assertIsNone(self.gate('Write', {'file_path': str(self.ws / 'notes/refs.md'), 'content': 'x'}))

    def test_a_worktree_and_a_git_folder_kept_elsewhere_are_the_same_store(self):
        git(self.ws, 'init', '-q', f'--separate-git-dir={self.top / "store"}')
        git(self.ws, 'worktree', 'add', '-q', '-b', 'side', str(self.top / 'wt'))
        self.bash('ls')
        for cmd in ('git update-ref refs/remotes/origin/main HEAD', f'echo x > {self.top}/store/refs/remotes/origin/main',
                    f'printf x >> {self.top}/store/packed-refs', f'cp /tmp/c {self.top}/store/config'):
            for cwd in (self.ws, self.top / 'wt'):
                with self.subTest(cmd=cmd, cwd=cwd):
                    self.assertIn('team copy', self.bash(cmd, cwd=cwd) or '', cmd)
        why = self.gate('Write', {'file_path': str(self.top / 'store/refs/remotes/origin/main'), 'content': 'x'})
        self.assertIn('team copy', why or '')

    def test_an_approvers_typed_yes_opens_it_and_is_recorded(self):
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'card', '--subject', 'move-origin', '--session', 'c1'])
        cmd = 'git remote set-url origin /tmp/x.git'
        why = self.bash(cmd)
        self.assertIn('needs a yes for team copy', why)
        self.assertIn('refs/remotes/origin/main', why)
        self.assertIsNone(self.bash(cmd, ('human', 'yes, change the team copy')))
        sid = common.active(self.ws, 'c1')[0]
        self.assertEqual([e['gate'] for e in common.session_events(self.ws, sid) if e['ev'] == 'approve'], ['team copy'])
        self.assertIsNotNone(self.bash(cmd, ('human', 'yes, change the team copy'), ('human', 'no, wait, leave the team copy')))

    def test_a_team_on_a_shared_folder_has_no_origin_and_is_not_asked(self):
        self.ws = team(self.top / 'files', 'files')['ws']
        self.assertIsNone(self.bash('git remote set-url origin /tmp/x.git'))


class Ceilings(Case):
    """Ways past the gate that a reader of typed text cannot see. They pass on purpose: the reads still hold against a
    shadow and a replace object, and for the rest the backstop is origin's protected branch."""

    def test_a_script_an_alias_xargs_or_a_folder_change_hides_the_move(self):
        for cmd in ('sh ./move.sh', 'git config alias.u update-ref', 'git u refs/remotes/origin/main HEAD',
                    'echo HEAD | xargs git update-ref refs/remotes/origin/main', 'cd .git && echo x >> config'):
            with self.subTest(cmd):
                self.assertIsNone(self.bash(cmd), cmd)


class Backstop(unittest.TestCase):
    def test_the_docs_say_these_are_rails_and_name_origins_protection_as_the_backstop(self):
        for doc in ('core/protocols/gates.md', 'docs/wiki/Security-model.md'):
            text = ' '.join((ROOT / doc).read_text().split())
            with self.subTest(doc):
                self.assertIn('These are rails on one machine', text)
                self.assertIn("the backstop for the team copy is origin's own protection: a protected branch that takes changes "
                              'only through review', text)
        setup = ' '.join((ROOT / 'core/skills/setup/SKILL.md').read_text().split())
        self.assertIn('If it is not, tell them to turn it on: it is also the backstop for the team copy', setup)


if __name__ == '__main__':
    unittest.main()
