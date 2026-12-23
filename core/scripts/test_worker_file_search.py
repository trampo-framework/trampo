#!/usr/bin/env python3
"""A search over a folder passes a worker's settings file that holds only what dispatch itself writes, and no other."""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import hooks  # noqa: E402
import test_run  # noqa: E402
import worker_file  # noqa: E402

FILE = 'sessions/export/workers/W-1.settings.json'
SEARCHES = ('grep -rn foo sessions', 'grep -rn foo .', 'grep -Rn foo sessions/export', 'rg --hidden foo .', 'rg foo',
            'git status --short | rg foo', 'cd sessions && grep -rn foo .', 'grep -rn --include=*.json foo .')
BY_NAME = (f'cat {FILE}', f'grep foo {FILE}', f'rg foo {FILE}', f'grep -rn foo {FILE}', f"jq '.env' {FILE}")


class World(test_run.DispatchWorld):
    def setUp(self):
        super().setUp()
        self.ready()
        self.file = self.ws / FILE

    def said(self, tool, **given):
        return hooks.secret_what(tool, given, str(self.ws))

    def shell(self, cmd):
        return self.said('Bash', command=cmd)

    def found(self, top='sessions', follow=False):
        hooks.secrets_under.cache_clear()
        return hooks.secrets_under(str(self.ws / top), follow)

    def data(self):
        return json.loads(self.file.read_text())

    def put(self, data):
        self.file.write_text(json.dumps(data, indent=1))

    def team_settings(self, given):
        f = self.ws / '.claude' / 'settings.json'
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(given))


class LeftOut(World):
    def test_a_search_passes_the_file_a_dispatch_wrote(self):
        self.go()
        self.assertEqual(self.found(), [])
        for cmd in SEARCHES:
            self.assertIsNone(self.shell(cmd), cmd)
        for top in (self.ws, self.ws / 'sessions'):
            self.assertIsNone(self.said('Grep', pattern='foo', path=str(top), output_mode='content'))

    def test_reading_the_same_file_by_name_stays_refused(self):
        self.go()
        for cmd in BY_NAME:
            self.assertTrue(self.shell(cmd), cmd)
        self.assertTrue(self.said('Read', file_path=str(self.file)))
        self.assertTrue(self.said('Grep', pattern='foo', path=str(self.file), output_mode='content'))
        self.assertTrue(self.said('Grep', pattern='foo', path=str(self.ws), glob='*.settings.json', output_mode='content'))
        self.assertIn(f'{self.ws.resolve()}/**/*.settings.json', self.data()['sandbox']['filesystem']['denyRead'])

    def test_a_dispatch_with_every_setting_under_run_is_known(self):
        (self.ws / 'sessions/export/readiness.md').write_text(
            (self.ws / 'sessions/export/readiness.md').read_text().replace('- W-1: none', '- W-1: test.example.invalid', 1))
        self.team('run:\n  credential_dirs:\n    - ~/.cloud-keys\n  allowed_domains:\n    - Test.example.invalid\n  writable_dirs:\n'
                  f'    - {self.tmp.name}/cache\n  unix_sockets:\n    - ~/engine.sock\n  outward_tools:\n    - mcp__chat__post\n'
                  '  denied_env:\n    - TEAM_PAT\n  publish: ship it\n  deploy: roll out\n  tls_trust_service: true\n  ports: 20000-20999\n')
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_MESSAGING_SOCKET': '/tmp/controller.sock'}):
            self.go()
        data = self.data()
        self.assertIn('TRAMPO_PORTS', data['env'])
        self.assertEqual(data['crossSessionInbound'], 'accept')
        for text in ('.cloud-keys', 'test.example.invalid', '/cache', 'engine.sock', 'mcp__chat__post', 'TEAM_PAT', 'ship it', 'roll out',
                     'enableWeakerNetworkIsolation'):
            self.assertIn(text, self.file.read_text())
        self.assertEqual(self.found(), [])

    def test_a_worker_in_a_clone_of_its_own_is_known_too(self):
        clone = Path(self.tmp.name) / 'clone'
        testenv.sh(Path(self.tmp.name), 'git', 'clone', '-q', str(self.code), str(clone))
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace(f'  - {self.code.resolve()}\n', f'  - {clone.resolve()}\n'))
        self.tree = clone
        self.go()
        self.assertIn(f'{clone.resolve()}/.git/hooks', self.data()['sandbox']['filesystem']['denyWrite'])
        self.assertEqual(self.found(), [])

    def test_the_seeds_own_team_settings_leave_the_file_known(self):
        self.team_settings(json.loads((HERE.parent / 'seeds/.claude/settings.json').read_text()))
        self.go()
        self.assertEqual(self.found(), [])

    def test_a_copy_of_the_workspace_in_another_folder_knows_it(self):
        self.go()
        self.ws = self.ws.rename(self.ws.with_name('elsewhere'))
        self.assertEqual(self.found(), [])


    def test_a_file_in_the_shape_of_an_older_version_is_known(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        top, git = str(self.ws.resolve()), '/w/code/.git'
        box = {'enabled': True, 'autoAllowBashIfSandboxed': True, 'allowUnsandboxedCommands': False,
               'filesystem': {'allowWrite': ['/w/tree', f'{top}/sessions/W-1', f'{git}/worktrees/tree', f'{git}/objects'],
                              'denyWrite': ['~/.ssh', f'{top}/.trampo/state/ask', '~/.cloud-keys'], 'denyRead': []},
               'network': {'strictAllowlist': True, 'allowLocalBinding': True, 'allowedDomains': []}}
        cache = f'{git}/worktrees/tree/trampo-cache'
        deny = {'deny': ['Bash(*slot.py * tracker move*)', 'Bash(git push*)', 'mcp__chat__post']}
        for shape in ({'sandbox': box, 'permissions': deny, 'env': {'TRAMPO_PORTS': '20000-20009', 'TRAMPO_WORKER': 'W-1', 'XDG_CACHE_HOME': cache,
                                                                    'PIP_CACHE_DIR': f'{cache}/pip'},
                       'worktree': {'bgIsolation': 'none'}, 'crossSessionInbound': 'accept'},
                      {'sandbox': box, 'permissions': deny, 'env': {'TRAMPO_WORKER': '1'}}, {'sandbox': box}):
            self.put(shape)
            self.assertEqual(self.found(), [], shape)
            self.assertIsNone(self.shell('grep -rn foo sessions'))
            self.put({**shape, 'env': {**shape.get('env', {}), 'CLOUD_PROFILE': 'abc'}})
            self.assertTrue(self.found(), shape)

    def test_a_search_that_starts_at_a_link_to_the_folder_is_judged_at_the_folder(self):
        self.go()
        (self.ws / 'short').symlink_to(self.ws / 'sessions')
        self.assertIsNone(self.shell('grep -rn foo short/'))

    def test_a_deny_rule_a_path_or_a_host_of_the_teams_is_known(self):
        self.team_settings({'permissions': {'deny': ['Bash(send abc*)', 'Read(./secrets/**)', 'Read(~/w-1-token-refresh/a.key)', 'WebFetch(domain:abc.example.invalid)']}, 'claudeMdExcludes': ['/abc/**'],
                            'sandbox': {'failIfUnavailable': True, 'filesystem': {'denyRead': ['/abc'], 'denyWrite': ['/abc'], 'allowRead': ['/abc']},
                                        'network': {'deniedDomains': ['abc.example.invalid']},
                                        'credentials': {'envVars': [{'name': 'ABC', 'mode': 'deny'}], 'files': [{'path': '/abc', 'mode': 'deny'}]}}})
        self.go()
        self.assertEqual(self.found(), [])


class Counted(World):
    def counts(self, why, top='sessions', follow=False):
        self.assertTrue(self.found(top, follow), why)
        self.assertTrue(self.shell(f'grep -rn foo {top}'), why)

    def test_a_worker_given_a_credential_counts(self):
        self.probes()
        self.go()
        self.assertIn('CLOUD_PROFILE', self.data()['env'])
        self.counts('credential_env')
        for cmd in SEARCHES[:4]:
            self.assertTrue(self.shell(cmd), cmd)

    def test_a_variable_a_program_or_a_secret_from_the_teams_shared_settings_counts(self):
        hook = {'PreToolUse': [{'hooks': [{'type': 'command', 'command': 'check --key abc'}]}]}
        for given in ({'env': {'TEAM_X': 'abc'}}, {'env': {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.extraHeader', 'GIT_CONFIG_VALUE_0': 'X: abc'}},
                      {'hooks': hook}, {'apiKeyHelper': 'print abc'}, {'mcpServers': {'x': {'headers': {'X': 'abc'}}}}, {'model': 'opus'},
                      {'env': {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.abbrev', 'GIT_CONFIG_VALUE_0': '9'}},
                      {'permissions': {'ask': ['Bash(send abc*)']}}, {'permissions': {'deny': ['Bash(send --token=abc123*)']}},
                      {'permissions': {'deny': ['Bash(send -H "Authorization: Bearer abc"*)']}}, {'claudeMdExcludes': ['/sk-abcdefghij0123456789/**']},
                      {'sandbox': {'filesystem': {'denyRead': ['/password=abc123']}}},
                      {'sandbox': {'network': {'deniedDomains': ['https://me:abc@example.invalid']}}},
                      {'sandbox': {'credentials': {'envVars': [{'name': 'NPM_TOKEN', 'mode': 'deny', 'value': 'abc'}]}}}):
            with self.subTest(given):
                self.team_settings(given)
                self.go()
                self.counts(given)

    def test_a_common_secret_shape_in_a_deny_rule_a_path_or_a_host_counts(self):
        self.go()
        good, tail = self.data(), 'abc123DEF456ghi789JKL0'
        login = 'me:' + 'hunter2pw'
        shapes = (f'curl -u {login} *', f'curl -u{login}', f"curl --user '{login}'", f'curl --proxy-user={login}', 'x --token abc123def456',
                  'x --password y', 'x --api-key y', "x --api-key 'y'", 'x -token y', 'x --auth-key=y', 'ACCESS_KEY=abc', 'AWS_SECRET_ACCESS_KEY=abc',
                  'signing_key: abc', 'passphrase abc', 'me:abc@proxy', 'https://abc@proxy',
                  *(start + tail for start in ('glpat-', 'github_' + 'pat_', 'xox' + 'b-', 'AI' + 'za', 'npm_', 'sk_' + 'live_')))
        for shape in shapes:
            for way, text in ((('permissions', 'deny'), f'Bash({shape})'), (('sandbox', 'filesystem', 'denyRead'), f'/w/{shape}'),
                              (('sandbox', 'network', 'allowedDomains'), shape)):
                data = json.loads(json.dumps(good))
                holder = data
                for key in way:
                    holder = holder[key]
                holder.append(text)
                self.put(data)
                self.assertTrue(self.found(), text)

    def test_a_text_too_long_to_match_in_time_counts_before_a_pattern_runs(self):
        self.go()
        good = self.data()
        for size, kept in ((1000, True), (1001, False), (55000, False)):
            data = json.loads(json.dumps(good))
            data['permissions']['deny'].append('a' * size)
            self.put(data)
            began = time.monotonic()
            self.assertEqual(self.found() == [], kept, size)
            self.assertLess(time.monotonic() - began, 2)

    def test_an_unknown_variable_or_an_odd_value_counts(self):
        self.go()
        good = self.data()
        for name, value in (('TOKEN_X', 'abc'), ('TRAMPO_PORTS', 'abc'), ('TRAMPO_PORTS', '1-2\n'), ('TRAMPO_PORTS', 7), ('TRAMPO_WORKER', 'W-2'),
                            ('TRAMPO_WORKER', 'w-1'), ('XDG_CACHE_HOME', '/abc'), ('PIP_CACHE_DIR', '/abc'), ('GIT_CONFIG_COUNT', 'abc'), ('XDG_CACHE_HOME', '/token=abc123/trampo-cache'),
                            ('GIT_CONFIG_KEY_0', 'http.extraHeader'), ('GIT_CONFIG_VALUE_0', 'abc'), ('GIT_CONFIG_KEY_1', 'x.y'),
                            ('git_config_count', '1')):
            with self.subTest(name=name, value=value):
                self.put({**good, 'env': {**good['env'], name: value}})
                self.counts(name)
        for env in ([], 'abc', None):
            self.put({**good, 'env': env})
            self.counts(env)
        self.put(good)
        self.assertEqual(self.found(), [])

    def test_an_unknown_part_anywhere_in_the_file_counts(self):
        self.go()
        text = self.file.read_text()

        def places(node, way=()):
            yield way
            for key, below in (node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()):
                yield from places(below, (*way, key))
        for way in places(json.loads(text)):
            data = holder = {'top': json.loads(text)}
            for key in ('top', *way)[:-1]:
                holder = holder[key]
            last = ('top', *way)[-1]
            was = holder[last]
            odd = [{**was, 'x': 'abc'}] if isinstance(was, dict) else \
                [[*was, 'token=abc123'], [*was, {'x': 'abc'}], [*was, 7]] if isinstance(was, list) else ['token=abc123', {'x': 'abc'}, 7]
            for new in odd:
                holder[last] = new
                self.put(data['top'])
                self.assertTrue(self.found(), (way, new))

    def test_a_file_that_is_no_plain_json_object_counts(self):
        self.go()
        text = self.file.read_text()
        twice = text.replace('{\n', '{\n "env": {"TOKEN_X": "abc"},\n', 1)
        self.assertEqual(json.loads(twice), json.loads(text))
        for odd in ('{', '', '[]', 'null', '"abc"', twice, text + '\n# abc\n', text + ' ' * worker_file.CAP, '[' * 100000):
            self.file.write_text(odd)
            self.counts(odd[:40])
        self.file.write_bytes(b'\xff' + text.encode())
        self.counts('not text')

    def test_the_same_text_in_any_other_place_or_name_counts(self):
        self.go()
        text = self.file.read_text()
        self.file.unlink()
        for rel in ('sessions/W-1.settings.json', 'sessions/export/W-1.settings.json', 'sessions/export/workers/a/W-1.settings.json',
                    'sessions/workers/W-1.settings.json', 'sessions/a/export/workers/W-1.settings.json', 'sessions/export/Workers2/W-1.settings.json',
                    'sessions/export/workers/W-1.Settings.json', 'sessions/export/workers/W-2.settings.json', 'sessions/export/workers/w-1.settings.json',
                    'sessions/export/workers/.env', 'sessions/export/workers/W-1.settings.json/.env.local', 'docs/export/workers/W-1.settings.json',
                    'docs/sessions/export/workers/W-1.settings.json', 'sessions/export/workers/.claude/settings.json'):
            f = self.ws / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
            with self.subTest(rel):
                self.counts(rel, rel.split('/')[0])
            f.unlink()
            if f.parent.name.endswith('.json'):
                f.parent.rmdir()
        (self.ws / 'sessions/export/workers/W-1.settings.json5').write_text(text)
        self.assertEqual(self.found(), [])

    def test_a_link_counts(self):
        self.go()
        real = self.file.with_name('kept.json')
        self.file.rename(real)
        self.file.symlink_to(real)
        self.counts('a link')
        self.file.unlink()
        os.link(real, self.file)
        self.counts('a second name of the same file')
        real.unlink()
        self.assertEqual(self.found(), [])
        (self.ws / 'sessions/other').symlink_to(self.ws / 'sessions/export')
        self.assertTrue(self.found(follow=True))
        self.assertTrue(self.shell('grep -Rn foo sessions'))

    def test_a_secret_file_beside_it_counts(self):
        self.go()
        (self.ws / 'sessions/export/.env').write_text('A=1\n')
        self.assertEqual(self.found(), ['export/.env'])
        self.counts('.env')

    def test_no_file_is_opened_unless_its_name_and_place_match(self):
        self.go()
        for rel in ('sessions/a.settings.json', 'docs/.env', 'docs/a.json', 'sessions/export/workers/a.json'):
            (self.ws / rel).parent.mkdir(exist_ok=True)
            (self.ws / rel).write_text('{}')
        with mock.patch.object(common, 'read_record', wraps=common.read_record) as read:
            self.found('.')
        self.assertEqual([str(c.args[0]) for c in read.call_args_list], [str(self.file.resolve())])


class Refusal(World):
    def why(self, tool, cwd=None, **given):
        return hooks.gate_why({'tool_name': tool, 'tool_input': given, 'cwd': str(cwd or self.ws), 'session_id': 'c1'})

    def test_a_refused_folder_search_names_git_grep_and_a_read_by_name_does_not(self):
        (self.ws / '.env').write_text('A=1\n')
        for cmd in ('grep -rn foo .', 'rg --hidden foo', 'cd docs; grep -rn foo ..', 'cd "$X" && grep -rn foo .'):
            why = self.why('Bash', command=cmd)
            self.assertIn(hooks.GIT_GREP, why, cmd)
            self.assertNotIn('\n', why)
        self.assertIn(hooks.GIT_GREP, self.why('Grep', pattern='foo', path=str(self.ws), output_mode='content'))
        for cmd in ('cat .env', 'grep foo .env', 'env'):
            self.assertNotIn('git grep', self.why('Bash', command=cmd), cmd)

    def test_the_git_grep_it_names_runs_and_prints_no_tracked_secret_file(self):
        code = Path(self.tmp.name) / 'tracked'
        plain = ('a.md', 'app/b.py')
        secret = ('.env', 'app/.env.local', '.claude/settings.json', 'app/.pi/agent/settings.json', FILE, 'x.Settings.JSON', 'app/w.settings.json')
        for rel in (*plain, *secret):
            (code / rel).parent.mkdir(parents=True, exist_ok=True)
            (code / rel).write_text('foo\n')
        testenv.sh(code, 'git', 'init', '-q')
        testenv.sh(code, 'git', 'add', '-f', '.')
        for here, folder, want in (('.', '.', set(plain)), ('app', '.', {'app/b.py'}), ('app', '..', set(plain)), ('sessions', '../app', {'app/b.py'})):
            cmd = hooks.GIT_GREP.replace('<word>', 'foo').replace('<folder>', folder)
            self.assertIsNone(self.why('Bash', cwd=self.ws, command=cmd))
            said = testenv.sh(code / here, 'sh', '-c', cmd.replace('git grep', 'git grep --full-name'))
            self.assertEqual({line.split(':')[0] for line in said.splitlines()}, want, (here, folder))


if __name__ == '__main__':
    unittest.main()
