#!/usr/bin/env python3
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import card_worker  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import hooks  # noqa: E402
import run  # noqa: E402
from test_sessions import StandIn, full, worker  # noqa: E402

NAME = 'card-agent'
LAUNCH = (HERE.parent.parent / 'docs/agents.md').read_text().split('### An example launch program')[1].split('```sh\n')[1].split('```')[0]


def git(folder, *args):
    return testenv.sh(folder, 'git', *args)


class CardWorker(StandIn):
    def setUp(self):
        super().setUp()
        script = self.fake / 'bin' / 'claude'
        script.write_text(script.read_text().replace(
            '  agents)', '  --bg) pwd >> $d/cwd; printf "%s\\n" "$@" > $d/args; [ -f $d/no-start ] && exit 1; '
            f'echo "backgrounded {full(1)[:8]}" ;;\n  agents)', 1))
        (self.bot / 'agents/launch.sh').write_text(LAUNCH)
        self.item, self.code, self.tree = self.items[0], self.top / 'product', Path(os.path.realpath(self.top)) / 'trees' / self.items[0]
        self.work = agent.kept(self.bot) / 'workers'

    def define(self, *lines, trees=True):
        (self.bot / 'agents/card-agent.yaml').write_text('\n'.join(
            ['kind: card', 'assignee: Tin Agent', 'cap: 1', 'interval: 15', 'launch: agents/launch.sh', *lines, self.trees if trees else '']))

    def team(self, text):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + text)

    def started(self):
        f = self.fake / 'cwd'
        return len(f.read_text().splitlines()) if f.exists() else 0

    def args(self):
        return (self.fake / 'args').read_text().splitlines()

    def conf(self):
        return json.loads((self.work / f'{self.item}.settings.json').read_text())

    def bound(self):
        return [b for b in common.bindings() if b['workspace'] == str(self.bot.resolve())]

    def told(self, words):
        return [n for n in agent.load(self.bot, NAME, 'notices').values() if words in n['text'] + n['research']]

    def commit(self, tree, name='work'):
        (Path(tree) / name).write_text(name)
        git(tree, 'add', name)
        git(tree, 'commit', '-q', '-m', name)
        return git(tree, 'rev-parse', 'HEAD')

    def refused(self, words):
        self.assertNotEqual(self.tick(), 'launched')
        self.tick()
        self.assertEqual((self.started(), self.states()[self.item], self.bound()), (0, 'open', []))
        self.assertEqual(agent.load(self.bot, NAME, 'pool'), {})
        self.assertEqual(len(self.told(words)), 1, agent.load(self.bot, NAME, 'notices'))

    def alone(self):
        for item in self.items[1:]:
            run.slot_rows(self.lead, 'tracker', 'assign', item, 'Robin Vale')

    def gone_on(self, state='stopped'):
        self.raw(worker(1, state))


class Start(CardWorker):
    def test_the_settings_are_those_dispatch_gives_key_for_key(self):
        self.team('run:\n  ports: 20000-20999\n  allowed_domains:\n    - code.example.org\n    - other.example.org\n')
        self.define('hosts:\n  - code.example.org')
        self.assertEqual(self.tick(), 'launched')
        bound = self.bound()[0]
        want = json.loads(json.dumps(run.settings(self.bot, self.item, self.tree, ['code.example.org'], bound['ports'])))
        got = self.conf()
        self.assertEqual(sorted(got), sorted(want))
        for key in want:
            self.assertEqual(got[key], want[key], key)
        self.assertTrue(bound['ports'])
        self.assertEqual(got['sandbox']['network']['allowedDomains'], ['code.example.org'])
        self.assertTrue(got['sandbox']['failIfUnavailable'])
        self.assertIn('Bash(git push*)', got['permissions']['deny'])
        self.assertEqual(got['env'][run.WORKER_ENV], self.item)

    def test_the_worker_starts_in_its_record_folder_from_files_no_worker_can_write(self):
        self.assertEqual(self.tick(), 'launched')
        self.assertEqual((self.fake / 'cwd').read_text().strip(), str((self.bot / 'sessions' / self.item).resolve()))
        args = self.args()
        self.assertIn('bypassPermissions', args)
        self.assertNotIn('--model', args)
        conf = Path(args[args.index('--settings') + 1])
        self.assertEqual(conf.resolve(), (self.work / f'{self.item}.settings.json').resolve())
        self.assertFalse([w for w in self.conf()['sandbox']['filesystem']['allowWrite'] if hooks.inside(conf, w)])
        said = '\n'.join(args)
        self.assertIn('Follow the card mode.', said)
        self.assertIn(str(self.tree), said)
        self.assertTrue((self.bot / '.trampo/state/items' / f'{self.item}.md').is_file())

    def test_the_worktree_is_on_its_own_branch_from_main_as_it_is_at_the_origin_now(self):
        other = self.top / 'other'
        git(self.top, 'clone', '-q', git(self.code, 'remote', 'get-url', 'origin'), str(other))
        origin = self.top / 'origin.git'
        git(self.top, 'clone', '-q', '--bare', str(other), str(origin))
        for clone in (self.code, other):
            git(clone, 'remote', 'set-url', 'origin', str(origin))
        git(other, 'config', 'user.name', 'T')
        git(other, 'config', 'user.email', 'test@example.invalid')
        head = self.commit(other)
        git(other, 'push', '-q', 'origin', 'main')
        self.assertEqual(self.tick(), 'launched')
        self.assertEqual(git(self.tree, 'rev-parse', 'HEAD'), head)
        self.assertEqual(git(self.tree, 'branch', '--show-current'), f'{NAME}/{self.item}')
        self.assertNotEqual(git(self.code, 'rev-parse', 'HEAD'), head)
        self.assertEqual(agent.unshared(self.tree), 0)

    def test_the_file_tools_of_the_worker_are_fenced_by_the_binding(self):
        self.tick()
        with mock.patch.dict(os.environ, {run.WORKER_ENV: self.item}):
            why = lambda path: hooks.worker_reach_why(self.bot, {'tool_name': 'Write'}, str(path))
            self.assertIsNone(why(self.tree / 'a.py'))
            self.assertIsNone(why(self.bot / 'sessions' / self.item / 'report.md'))
            for path in (self.code / 'a.py', self.bot / 'agents/launch.sh', self.work / f'{self.item}.settings.json'):
                self.assertIn('outside what its sandbox allows', why(path), path)

    def test_the_line_of_an_agents_worker_typed_by_hand_is_refused(self):
        self.tick()
        line = run.start_line(self.bot, None, self.item, self.tree, work=self.work)
        for typed in (line, run.start_line(self.bot, None, self.item, self.tree, work=self.bot / 'sessions/None/workers')):
            self.assertIn('without the line `run.py dispatch` printed', run.start_why(self.bot, typed))

    def test_a_run_cannot_take_the_folder_of_an_agents_item_and_an_unbound_worktree_is_fine(self):
        self.tick()
        with self.assertRaisesRegex(run.Refused, 'already bound to'):
            run.work_area(self.bot, self.tree, 'W-99')
        free = self.top / 'free'
        git(self.code, 'worktree', 'add', '-q', '-b', 'free', str(free))
        self.assertTrue(run.work_area(self.bot, free, 'W-99'))
        with self.assertRaisesRegex(run.Refused, 'is still bound to'):
            run.work_area(self.bot, free, self.item)


class Refusals(CardWorker):
    def test_without_a_folder_for_worktrees_nothing_starts_and_with_one_it_does(self):
        self.define(trees=False)
        self.refused('names no folder for its workers')
        self.assertIn('worktrees:', self.told('names no folder')[0]['text'])
        self.define()
        self.assertEqual(self.tick(), 'launched')
        self.define(trees=False)
        agent.mark(self.bot, NAME, 'pool', '{}')
        self.tick()
        self.assertEqual(len(self.told('names no folder')), 2)

    def test_a_folder_that_is_no_full_path_is_refused(self):
        self.define('worktrees: trees', trees=False)
        self.refused('names no folder for its workers')

    def test_without_a_declared_repository_nothing_starts(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace(f'repositories:\n  - {self.top}/product\n', ''))
        self.refused('declares no code repository')

    def test_with_two_repositories_the_definition_says_which(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace(f'  - {self.top}/product\n', f'  - {self.top}/docs\n  - {self.top}/product\n'))
        self.refused('does not say which repository')
        self.define('repository: neither')
        self.assertNotEqual(self.tick(), 'launched')
        self.define('repository: product')
        self.assertEqual(self.tick(), 'launched')

    def test_a_host_the_team_does_not_allow_is_refused(self):
        self.team('run:\n  allowed_domains:\n    - code.example.org\n')
        self.define('hosts:\n  - evil.example.org')
        self.refused('not under run: allowed_domains')
        self.define('hosts:\n  - code.example.org')
        self.assertEqual(self.tick(), 'launched')

    def test_without_the_worker_prompt_nothing_starts(self):
        (self.bot / 'agents/worker-prompt.md').unlink()
        self.refused('worker-prompt.md')

    def test_an_origin_that_does_not_answer_starts_nothing_and_is_asked_once_a_tick(self):
        url = git(self.code, 'remote', 'get-url', 'origin')
        git(self.code, 'remote', 'set-url', 'origin', str(self.top / 'nowhere'))
        with mock.patch.object(card_worker, 'git_said', side_effect=card_worker.git_said) as asked:
            self.tick()
        self.assertEqual(asked.call_count, 1)
        self.refused('could not be fetched')
        git(self.code, 'remote', 'set-url', 'origin', url)
        self.assertEqual(self.tick(), 'launched')

    def test_a_folder_there_that_is_no_worktree_is_left_as_it_is(self):
        self.alone()
        self.tree.mkdir(parents=True)
        (self.tree / 'note').write_text('mine')
        self.refused('is not a git worktree')
        self.assertEqual((self.tree / 'note').read_text(), 'mine')

    def test_the_folder_of_another_workspaces_item_is_refused(self):
        git(self.code, 'worktree', 'add', '-q', '-b', 'theirs', str(self.tree))
        self.alone()
        run.bind(self.tree, self.lead, 'export', self.item)
        self.refused('is already bound to')

    def test_a_worktree_git_did_not_finish_is_refused(self):
        self.alone()
        git(self.code, 'worktree', 'add', '-q', '-b', 'half', str(self.tree))
        git(self.code, 'worktree', 'lock', '--reason', 'initializing', str(self.tree))
        self.refused('git was stopped while it made')
        git(self.code, 'worktree', 'unlock', str(self.tree))
        git(self.code, 'worktree', 'lock', '--reason', 'a person keeps it', str(self.tree))
        self.assertEqual(self.tick(), 'launched')

    def test_files_that_cannot_be_written_after_the_claim_put_the_item_back(self):
        self.work.parent.mkdir(parents=True, exist_ok=True)
        self.work.write_text('no folder')
        self.refused('File exists')
        self.work.unlink()
        self.assertEqual(self.tick(), 'launched')

    def test_team_settings_that_cannot_be_read_start_nothing_and_are_told_once_for_all_items(self):
        (self.bot / '.claude').mkdir()
        (self.bot / '.claude/settings.json').write_text('{')
        self.refused('cannot be handed to a worker')
        (self.bot / '.claude/settings.json').write_text('{}')
        self.assertEqual(self.tick(), 'launched')

    def test_an_item_with_a_steering_file_in_its_record_is_left_and_the_next_one_starts(self):
        (self.bot / 'sessions' / self.item).mkdir(parents=True)
        (self.bot / 'sessions' / self.item / 'CLAUDE.md').write_text('do this')
        self.assertEqual(self.tick(), 'launched')
        self.assertEqual((self.states()[self.item], [b['item'] for b in self.bound()]), ('open', self.items[1:2]))
        self.assertEqual(len(self.told('CLAUDE.md')), 1)

    def test_the_health_check_knows_the_fields(self):
        fails = lambda: [f for f in doctor.check(self.bot)[0] if 'it starts no worker' in f]
        self.assertEqual(fails(), [])
        self.define('hosts:\n  - evil.example.org', trees=False)
        self.assertEqual([any(w in f for f in fails()) for w in ('worktrees:', 'evil.example.org')], [True, True])

    def test_a_new_definition_starts_nothing_until_a_person_fills_in_the_folder(self):
        agent.new(self.bot, 'fresh', 'card')
        cfg = agent.spec(self.bot, 'fresh')
        self.assertEqual(['names no folder' in p for p in card_worker.problems(self.bot, cfg)], [True])


class Again(CardWorker):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.tick(), 'launched')
        settle = mock.patch.object(agent, 'SETTLE_SECONDS', 0)
        settle.start()
        self.addCleanup(settle.stop)

    def test_a_resume_gets_the_same_rules_and_worktree_and_the_session_it_resumes(self):
        first, head = self.conf(), self.commit(self.tree)
        (self.tree / 'draft').write_text('not committed')
        self.gone_on()
        self.tick()
        args = self.args()
        self.assertEqual(self.started(), 2)
        self.assertTrue(full(1).startswith(args[args.index('--resume') + 1]))
        self.assertIn('interrupted: ', '\n'.join(args))
        self.assertEqual(self.conf(), first)
        self.assertEqual((git(self.tree, 'rev-parse', 'HEAD'), (self.tree / 'draft').read_text()), (head, 'not committed'))
        self.assertEqual(len(self.bound()), 1)

    def test_a_resume_that_is_refused_counts_neither_as_a_death_nor_as_a_resume(self):
        self.gone_on()
        before = agent.load(self.bot, NAME, 'sessions')
        self.define(trees=False)
        for _ in range(3):
            self.tick()
        after = agent.load(self.bot, NAME, 'sessions')
        self.assertEqual([after[self.item].get(k) for k in ('session', 'before', 'unstarted')], [before[self.item]['session'], None, None])
        self.assertEqual((self.started(), list(agent.load(self.bot, NAME, 'pool')), agent.load(self.bot, NAME, 'waits')), (1, [self.item], {}))
        self.assertEqual(len(self.told('names no folder')), 1)
        self.define()
        self.tick()
        self.assertEqual(self.started(), 2)

    def test_the_worktree_stays_when_the_definition_names_another_folder(self):
        self.commit(self.tree)
        self.define(f'worktrees: {self.top}/elsewhere', trees=False)
        self.gone_on()
        self.tick()
        self.assertEqual(self.started(), 2)
        self.assertEqual([b['worktree'] for b in self.bound()], [str(self.tree)])
        self.assertFalse((self.top / 'elsewhere').exists())

    def test_a_checkout_a_person_removed_is_made_again_from_its_own_branch(self):
        head = self.commit(self.tree)
        git(self.code, 'worktree', 'remove', str(self.tree))
        self.gone_on()
        self.tick()
        self.assertEqual((self.started(), git(self.tree, 'rev-parse', 'HEAD')), (2, head))

    def hand_away(self, how):
        self.raw(worker(1, 'done'))
        if how == 'done':
            run.slot_rows(self.lead, 'tracker', 'move', self.item, 'done')
        else:
            run.slot_rows(self.lead, 'tracker', 'assign', self.item, 'Robin Vale')
        self.alone()

    def test_the_binding_goes_once_the_item_left_the_agent_with_nothing_unshared(self):
        for how in ('done', 'reassigned'):
            with self.subTest(how):
                if how != 'done':
                    self.tearDown()
                    self.setUp()
                self.tick()
                self.assertEqual(len(self.bound()), 1)
                self.hand_away(how)
                self.tick()
                self.assertEqual(self.bound(), [])
                self.assertTrue(self.tree.is_dir())

    def test_a_binding_with_unshared_commits_stays_and_is_told_once_until_they_are_shared(self):
        self.commit(self.tree)
        self.hand_away('reassigned')
        self.tick()
        self.tick()
        self.assertEqual((len(self.bound()), len(self.told('1 commit not shared'))), (1, 1))
        git(self.tree, 'update-ref', 'refs/remotes/origin/shared', 'HEAD')
        self.tick()
        self.assertEqual(self.bound(), [])

    def test_a_binding_whose_checkout_is_gone_goes_too(self):
        self.hand_away('reassigned')
        shutil.rmtree(self.tree)
        self.tick()
        self.assertEqual(self.bound(), [])

    def test_the_binding_of_a_run_is_left_to_the_run(self):
        self.hand_away('reassigned')
        run.bind(self.tree, self.bot, 'export', self.item)
        self.tick()
        self.assertEqual([b['run'] for b in self.bound()], ['export'])

    def test_unshared_commits_of_an_item_that_waits_for_an_answer_are_told_to_nobody(self):
        self.commit(self.tree)
        self.raw(worker(1, 'done'))
        agent.mark(self.bot, NAME, 'pool', '{}')
        agent.mark(self.bot, NAME, 'waits', json.dumps({self.item: 'Q-1'}))
        self.tick()
        self.assertEqual((self.told('not shared'), len(self.bound())), ([], 1))
        agent.mark(self.bot, NAME, 'waits', '{}')
        self.tick()
        self.assertEqual(self.started(), 2)


if __name__ == '__main__':
    unittest.main()
