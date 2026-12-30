#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import handover  # noqa: E402
import instructions  # noqa: E402
import run  # noqa: E402


class Case(unittest.TestCase):
    folder = 'ws'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name).resolve()
        self.ws = testenv.workspace(self.top / self.folder)
        self.tree = self.top / 'tree'
        self.tree.mkdir()

    def put(self, rel, text):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text if isinstance(text, str) else json.dumps(text))

    def settings(self, team=None):
        if team is not None:
            self.put('.claude/settings.json', team)
        return run.settings(self.ws, 'W-1', self.tree)


class Rules(Case):
    def test_what_the_instructions_import_is_handed_over_and_what_loads_by_itself_is_not(self):
        self.put('CLAUDE.md', 'The top file.\n@AGENTS.md\n@constitution.md\n')
        self.put('AGENTS.md', 'How we work. See @docs/tides.md\n')
        self.put('constitution.md', 'Name the tide table.\n')
        self.put('docs/tides.md', 'The harbour table.\n')
        self.put('.claude/rules/house.md', 'A house rule. @../../docs/house.md\n')
        self.put('docs/house.md', 'What the house rule imports.\n')
        said = handover.rules(self.ws)
        for words in ('How we work.', 'Name the tide table.', 'The harbour table.', 'What the house rule imports.'):
            self.assertEqual(said.count(words), 1, words)
        for words in ('The top file.', 'A house rule.'):
            self.assertNotIn(words, said)

    def test_it_says_which_folder_the_paths_in_it_start_from(self):
        self.assertIn(f'is from {self.ws}', handover.rules(self.ws))

    def test_an_import_from_outside_the_workspace_or_one_that_is_not_there_is_left_out(self):
        (self.top / 'private.md').write_text('Mine alone.\n')
        self.put('CLAUDE.md', '@../private.md @gone.md @docs\n')
        self.put('docs/x.md', 'x\n')
        self.assertNotIn('Mine alone', handover.rules(self.ws))
        self.assertNotIn('\n## ', handover.rules(self.ws))

    def test_a_rule_scoped_to_some_paths_hands_over_nothing(self):
        self.put('.claude/rules/web.md', '---\npaths:\n  - "web/**"\n---\n@../../docs/web.md\n')
        self.put('docs/web.md', 'For the web only.\n')
        self.assertNotIn('For the web only.', handover.rules(self.ws))


class TeamSettings(Case):
    def test_with_no_team_settings_the_worker_gets_its_own_alone(self):
        self.assertEqual(set(self.settings()), {'sandbox', 'permissions', 'env', 'worktree', 'claudeMdExcludes'})

    def test_the_teams_environment_is_handed_over_and_the_workers_own_values_win(self):
        env = self.settings({'env': {'TIDE': 'high', 'TRAMPO_WORKER': 'W-9'}})['env']
        self.assertEqual((env['TIDE'], env['TRAMPO_WORKER']), ('high', 'W-1'))

    def test_what_the_team_denies_stays_denied_from_the_workspace_it_was_written_for(self):
        deny = ['Bash(rm *)', 'Read(./private/**)', 'Read(/docs/x.md)', 'Edit(notes/a.md)', 'Read(draft.md)', 'Read(~/keys)', 'Read(//etc/x)',
                'WebFetch']
        out = self.settings({'permissions': {'deny': deny, 'ask': ['Bash(git push *)', 'Edit(/modes/**)'], 'allow': ['Bash(curl *)'],
                                             'additionalDirectories': ['/'], 'defaultMode': 'acceptEdits'}})['permissions']
        for rule in ('Bash(rm *)', f'Read(/{self.ws}/private/**)', f'Read(/{self.ws}/docs/x.md)', f'Edit(/{self.ws}/notes/a.md)',
                     f'Read(/{self.ws}/**/draft.md)', 'Read(~/keys)', 'Read(//etc/x)', 'WebFetch'):
            self.assertIn(rule, out['deny'])
        self.assertEqual(out['ask'], ['Bash(git push *)', f'Edit(/{self.ws}/modes/**)'])
        self.assertEqual(set(out), {'deny', 'ask'})

    def test_the_teams_sandbox_closes_what_it_closed_and_opens_nothing(self):
        plain = self.settings({})['sandbox']
        out = self.settings({'sandbox': {'enabled': False, 'allowUnsandboxedCommands': True, 'excludedCommands': ['git *'],
                                         'filesystem': {'allowWrite': ['/'], 'denyWrite': ['./sealed', '/var/x'], 'denyRead': ['private', '~/p']},
                                         'network': {'allowedDomains': ['*'], 'deniedDomains': ['example.invalid']}}})['sandbox']
        self.assertEqual(out['filesystem']['denyWrite'], [*plain['filesystem']['denyWrite'], f'{self.ws}/sealed', '/var/x'])
        self.assertEqual(out['filesystem']['denyRead'], [*plain['filesystem']['denyRead'], f'{self.ws}/private', '~/p'])
        self.assertEqual(out['network'].pop('deniedDomains'), ['example.invalid'])
        for box in (plain, out):
            del box['filesystem']['denyWrite'], box['filesystem']['denyRead']
        self.assertEqual(out, plain)

    def reads(self, *allowed, denied=('~/',)):
        box = self.settings({'sandbox': {'filesystem': {'denyRead': list(denied), 'allowRead': list(allowed)}}})['sandbox']['filesystem']
        return box['allowRead'][len(self.settings({})['sandbox']['filesystem']['allowRead']):]

    def test_what_the_team_opens_again_inside_its_own_denial_stays_open(self):
        home = Path.home()
        self.assertEqual(self.reads('~/code', '~/notes/**', '.', './docs', str(self.top)),
                         [f'{home}/code', f'{home}/notes', str(self.ws), f'{self.ws}/docs', str(self.top)])

    def test_nothing_the_team_opens_again_reaches_what_a_worker_is_denied(self):
        keys, own = self.top / 'keys', self.ws / 'sessions' / 'W-1'
        keys.mkdir()
        (self.top / 'by-link').symlink_to(keys)
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + f'run:\n  credential_dirs:\n    - {keys}\n    - ~/.cloud\n')
        for path in (keys, keys / 'a', f'{keys}/**', self.top / 'by-link', self.top / 'code' / '..' / 'keys', '~/.cloud/x', self.tree / '.env',
                     self.tree / 'a' / '.env.local', '.claude/settings.json', self.ws / 'x.settings.json', f'{self.top}/*', f'{self.top}/k?ys',
                     self.tree / 'src', own / 'x'):
            with self.subTest(path=path):
                self.assertEqual(self.reads(str(path)), [])

    def test_an_empty_setting_is_none_at_all(self):
        plain = self.settings({})
        self.assertEqual(self.settings({'hooks': None, 'env': None, 'permissions': None, 'sandbox': None}), plain)

    def test_a_credential_the_team_hides_stays_hidden(self):
        plain = self.settings({})['sandbox']['credentials']['envVars']
        hide, mask = {'name': 'TIDE_KEY', 'mode': 'deny'}, {'name': 'OTHER_KEY', 'mode': 'mask'}
        out = self.settings({'sandbox': {'credentials': {
            'envVars': [hide, mask], 'files': [{'path': 'keys/a', 'mode': 'deny'}, {'path': '~/b', 'mode': 'deny'}]}}})['sandbox']
        self.assertEqual(out['credentials'], {'envVars': [*plain, hide], 'files': [{'path': f'{self.ws}/keys/a', 'mode': 'deny'},
                                                                                  {'path': '~/b', 'mode': 'deny'}]})

    def test_a_workers_sandbox_must_run_whatever_the_team_says(self):
        for team in ({}, {'sandbox': {'failIfUnavailable': True}}, {'sandbox': {'failIfUnavailable': False}}):
            self.assertIs(self.settings(team)['sandbox']['failIfUnavailable'], True)

    def test_any_other_setting_is_handed_over_as_it_is_and_the_workers_own_win(self):
        out = self.settings({'attribution': {'commit': ''}, 'worktree': {'bgIsolation': 'on'}, 'claudeMdExcludes': ['**/old/**', '**/sessions/**']})
        self.assertEqual((out['attribution'], out['worktree']), ({'commit': ''}, {'bgIsolation': 'none'}))
        self.assertEqual(out['claudeMdExcludes'], [*instructions.excludes(self.ws), '**/old/**'])

    def test_a_settings_file_that_is_a_link_to_nothing_starts_no_worker(self):
        conf = self.ws / '.claude'
        for link in (conf / 'settings.json', conf):
            with self.subTest(link=link.name):
                link.parent.mkdir(exist_ok=True)
                link.symlink_to(self.top / 'gone')
                with self.assertRaises(run.Refused) as said:
                    self.settings()
                self.assertIn('.claude/settings.json', str(said.exception))
                link.unlink()
                if conf.is_dir():
                    conf.rmdir()

    def test_settings_that_cannot_be_read_start_no_worker_since_the_teams_hooks_would_be_lost_unseen(self):
        for text in ('{', '[]', '{"hooks": ["x"]}', '{"env": 3}', '{"permissions": {"deny": "x"}}', '{"sandbox": []}',
                     '{"hooks": {"Stop": null}}', '{"hooks": {"Stop": [{"hooks": "x"}]}}', '{"hooks": {"Stop": [{"hooks": [{"type": "command"}]}]}}',
                     '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x", "args": "y"}]}]}}'):
            with self.subTest(text=text), self.assertRaises(run.Refused) as said:
                self.settings(text)
            self.assertIn('.claude/settings.json', str(said.exception))


class Hooks(Case):
    folder = "the team's ws"

    def ran(self, hook):
        self.put('tools/hook.sh', '#!/bin/sh\necho "$PWD|$CLAUDE_PROJECT_DIR|$*"\ncat\n')
        (self.ws / 'tools/hook.sh').chmod(0o755)
        own = self.ws / 'sessions' / 'W-1'
        own.mkdir(parents=True, exist_ok=True)
        given = self.settings({'hooks': {'SessionStart': [{'matcher': 'startup', 'hooks': [hook]}]}})['hooks']['SessionStart'][0]
        self.assertEqual(given['matcher'], 'startup')
        out = given['hooks'][0]
        argv = [out['command'], *out['args']] if 'args' in out else ['sh', '-c', out['command']]
        done = subprocess.run(argv, cwd=own, input='{"a": 1}', capture_output=True, text=True,
                              env={'PATH': '/usr/bin:/bin', 'CLAUDE_PROJECT_DIR': str(own)})
        return done.stdout, done.returncode

    def test_a_team_hook_runs_from_the_workspace_with_its_input_whichever_way_it_names_its_script(self):
        want = f'{self.ws}|{self.ws}|x y\n' + '{"a": 1}'
        for hook in ({'command': 'tools/hook.sh "x y"'}, {'command': '"$CLAUDE_PROJECT_DIR"/tools/hook.sh "x y"'},
                     {'command': '"${CLAUDE_PROJECT_DIR}/tools/hook.sh" "x y"'}, {'command': 'false || ./tools/hook.sh "x y"'},
                     {'command': 'tools/hook.sh', 'args': ['x y']}, {'command': '${CLAUDE_PROJECT_DIR}/tools/hook.sh', 'args': ['x y']}):
            with self.subTest(hook=hook):
                self.assertEqual(self.ran({'type': 'command', **hook})[0], want)

    def test_a_hook_that_refuses_still_refuses(self):
        self.assertEqual(self.ran({'type': 'command', 'command': 'exit 2'})[1], 2)

    def test_a_hook_keeps_its_other_settings_and_one_that_is_no_command_is_handed_over_as_it_is(self):
        web = {'type': 'http', 'url': 'http://localhost/x'}
        given = self.settings({'hooks': {'Stop': [{'hooks': [web, {'type': 'command', 'command': 'true', 'timeout': 5}]}]}})['hooks']['Stop'][0]['hooks']
        self.assertEqual(given[0], web)
        self.assertEqual(given[1]['timeout'], 5)


if __name__ == '__main__':
    unittest.main()
