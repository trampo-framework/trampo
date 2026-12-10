#!/usr/bin/env python3
"""The secret-read check: a call whose text would print a credential is refused before it runs. It reads the text of the
call, never what it prints, so it narrows the commonest leaks and is no sandbox."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import hooks  # noqa: E402

REFUSED = (
    ('Bash', {'command': 'cat .env'}),
    ('Bash', {'command': 'cat app/.env.local'}),
    ('Bash', {'command': 'grep PORT .env.production'}),
    ('Bash', {'command': "python3 -c \"print(open('.env').read())\""}),
    ('Bash', {'command': 'cat ~/.claude/settings.json'}),
    ('Bash', {'command': 'head .claude/settings.local.json'}),
    ('Bash', {'command': 'cat sessions/run/workers/W-1.settings.json'}),
    ('Bash', {'command': 'env'}),
    ('Bash', {'command': 'printenv'}),
    ('Bash', {'command': 'env | grep -i proxy'}),
    ('Bash', {'command': 'set'}),
    ('Bash', {'command': 'export -p'}),
    ('Bash', {'command': 'echo $GITHUB_TOKEN'}),
    ('Bash', {'command': 'echo "key: ${Api_Key}"'}),
    ('Bash', {'command': 'printf %s "$DB_PASSWORD"'}),
    ('Bash', {'command': 'printenv CLIENT_SECRET'}),
    ('Bash', {'command': 'echo $deploy_private_key'}),
    ('Bash', {'command': 'echo $CLOUD_CREDENTIALS'}),
    ('Read', {'file_path': 'WS/.env'}),
    ('Read', {'file_path': '~/.claude/settings.json'}),
    ('read', {'path': '.env.staging'}),
    ('Grep', {'pattern': 'PORT', 'path': 'WS/.env', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'glob': '.env*', 'output_mode': 'content'}),
    ('grep', {'pattern': 'x', 'path': '.env'}),
)
PASSED = (
    ('Bash', {'command': '[ -n "$GITHUB_TOKEN" ] && echo set'}),
    ('Bash', {'command': 'test -z "$API_KEY" || echo present'}),
    ('Bash', {'command': 'cat .env.example'}),
    ('Bash', {'command': 'cp .env.sample .env'}),
    ('Bash', {'command': 'grep -rn token core/'}),
    ('Bash', {'command': 'cat .env | python3 -B MASK'}),
    ('Bash', {'command': 'env | python3 MASK'}),
    ('Bash', {'command': 'echo "$TOKEN" | python3 -B MASK'}),
    ('Bash', {'command': 'cat .env | wc -l'}),
    ('Bash', {'command': 'cat .env | grep -c PORT'}),
    ('Bash', {'command': "jq '.model' ~/.claude/settings.json"}),
    ('Bash', {'command': "grep '^PORT=' .env"}),
    ('Bash', {'command': 'grep -c TOKEN .env'}),
    ('Bash', {'command': 'env NODE_ENV=test npm test'}),
    ('Bash', {'command': 'set -euo pipefail'}),
    ('Bash', {'command': 'export PATH=$PATH:/x'}),
    ('Bash', {'command': 'echo .env >> .gitignore'}),
    ('Bash', {'command': 'curl -H "Authorization: Bearer $API_TOKEN" https://example.invalid'}),
    ('Bash', {'command': 'ls -la .envrc .env'}),
    ('Bash', {'command': 'sed -i.bak s/a/b/ .env.local'}),
    ('Bash', {'command': 'tee sessions/run/workers/W-1.settings.json < mine.json'}),
    ('Bash', {'command': 'claude -p "go" --settings sessions/run/workers/W-1.settings.json'}),
    ('Read', {'file_path': 'WS/.env.example'}),
    ('Read', {'file_path': 'WS/core/settings.json'}),
    ('Grep', {'pattern': 'token', 'path': 'WS/core'}),
    ('Grep', {'pattern': 'PORT', 'path': 'WS/.env'}),
    ('Grep', {'pattern': 'x', 'path': 'WS', 'glob': '*.py', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'path': 'WS', 'glob': '!.env*', 'output_mode': 'content'}),
)
# what an automated review found getting past the first version, each refused now
BYPASSES = (
    ('Bash', {'command': 'cat .env | grep -e -c'}),
    ('Bash', {'command': 'cat .env | grep x -- -c'}),
    ('Bash', {'command': 'cat .env | grep -ec'}),
    ('Bash', {'command': 'cat .env | echo mask.py'}),
    ('Bash', {'command': 'cat .env | python3 /tmp/mask.py'}),
    ('Bash', {'command': 'cat .env | python3 -c "import sys; print(sys.stdin.read())" MASK'}),
    ('Bash', {'command': 'test -n "$(cat .env)" && echo set'}),
    ('Bash', {'command': 'echo "$(<.env)"'}),
    ('Bash', {'command': 'ls `cat .env`'}),
    ('Bash', {'command': 'ls <(cat ~/.claude/settings.json)'}),
    ('Bash', {'command': 'git add $(cat .env.local)'}),
    ('Bash', {'command': 'grep ^PORT= -e . .env'}),
    ('Bash', {'command': 'grep ^PORT= --regexp=. .env'}),
    ('Bash', {'command': 'grep ^PORT= -f all.txt .env'}),
    ('Bash', {'command': 'grep ^PORT= . .env'}),
    ('Bash', {'command': "jq '.model' --from-file all.jq ~/.claude/settings.json"}),
    ('Bash', {'command': "jq -f all.jq '.model' ~/.claude/settings.json"}),
    ('Grep', {'pattern': 'x', 'glob': '*', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'glob': '.en?', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'glob': '{a.py,.env}', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'path': 'WS', 'output_mode': 'content'}),
    ('grep', {'pattern': 'x', 'path': 'WS'}),
)


class SecretRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        self.log = common.state_dir(self.ws) / 'hook-log.jsonl'

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, tool, given):
        given = {k: v.replace('WS', str(self.ws)).replace('MASK', str(HERE / 'mask.py')) for k, v in given.items()}
        return hooks.gate_why({'tool_name': tool, 'tool_input': given, 'cwd': str(self.ws), 'session_id': 'c1'})

    def rows(self):
        return [json.loads(l) for l in self.log.read_text().splitlines() if '"secret-read"' in l] if self.log.exists() else []

    def mode(self, value):
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + f'hooks:\n  secret-read: {value}\n')

    def test_a_call_that_would_print_a_secret_is_refused_with_one_line_naming_the_way_around(self):
        for tool, given in REFUSED:
            why = self.call(tool, given)
            self.assertTrue(why, given)
            self.assertNotIn('\n', why)
            self.assertIn('mask.py', why, given)

    def test_what_got_past_the_first_version_is_refused(self):
        (self.ws / '.env').write_text('PORT=1\n')
        for tool, given in BYPASSES:
            self.assertTrue(self.call(tool, given), given)

    def test_ordinary_work_runs(self):
        (self.ws / '.env').write_text('PORT=1\n')
        for tool, given in PASSED:
            self.assertIsNone(self.call(tool, given), given)
        self.assertEqual(self.rows(), [])

    def test_a_search_glob_is_matched_against_env_names_only(self):
        (self.ws / '.claude').mkdir(exist_ok=True)
        (self.ws / '.claude' / 'settings.json').write_text('{}')
        (self.ws / 'sub').mkdir()
        (self.ws / 'sub' / '.env.prod').write_text('PORT=1\n')
        for glob in ('*.json', '**/*.json', '*settings*'):
            for path in ({'path': 'WS'}, {}):
                self.assertIsNone(self.call('Grep', {'pattern': 'x', 'glob': glob, 'output_mode': 'content', **path}), glob)
        for glob in ('.env*', '*.env', '{.env,a}', '*.prod', 'sub/*'):
            self.assertTrue(self.call('Grep', {'pattern': 'x', 'path': 'WS', 'glob': glob, 'output_mode': 'content'}), glob)
        self.assertTrue(self.call('Read', {'file_path': 'WS/.claude/settings.json'}))
        self.assertTrue(self.call('Bash', {'command': 'cat .claude/settings.json'}))

    def test_a_search_glob_that_names_a_settings_file_is_refused_even_with_none_there(self):
        for glob in ('settings.json', 'settings.local.json', '*.settings.json', '**/.claude/settings.json',
                     '{settings.json,a}', '*settings*.json'):
            for path in ({'path': 'WS'}, {}):
                self.assertTrue(self.call('Grep', {'pattern': 'x', 'glob': glob, 'output_mode': 'content', **path}), glob)
        for glob in ('*.json', '**/*.json', '*settings*', '!settings.json', 'settings.yaml'):
            self.assertIsNone(self.call('Grep', {'pattern': 'x', 'path': 'WS', 'glob': glob, 'output_mode': 'content'}), glob)

    def test_each_refusal_is_logged_with_the_check_name_and_no_part_of_the_secret(self):
        secret = 'fixture-value-never-logged'
        (self.ws / '.env').write_text(f'API_TOKEN={secret}\n')
        self.call('Bash', {'command': 'cat .env'})
        self.call('Bash', {'command': 'echo $API_TOKEN'})
        rows = self.rows()
        self.assertEqual([(r['hook'], r['blocked']) for r in rows], [('secret-read', True)] * 2)
        self.assertNotIn(secret, self.log.read_text())

    def test_log_mode_logs_and_lets_it_run_and_off_does_nothing(self):
        self.mode('log')
        self.assertIsNone(self.call('Bash', {'command': 'cat .env'}))
        self.assertEqual([(r['hook'], r['blocked']) for r in self.rows()], [('secret-read', False)])
        self.mode('off')
        self.assertIsNone(self.call('Bash', {'command': 'cat .env'}))
        self.assertEqual(len(self.rows()), 1)

    def test_the_check_starts_as_block_in_the_seeds(self):
        seeds = common.parse_yaml((HERE.parent / 'seeds' / 'workspace.yaml').read_text())
        self.assertEqual(seeds['hooks']['secret-read'], 'block')

    def test_the_masking_filter_masks_what_is_piped_through_it(self):
        out = subprocess.run([sys.executable, '-B', str(HERE / 'mask.py')], input='API_TOKEN=Zq8vT3kLmN0pQ7rS2uW5xY9a\n',
                             capture_output=True, text=True, check=True).stdout
        self.assertNotIn('Zq8vT3kLmN0pQ7rS2uW5xY9a', out)
        self.assertIn('<secret>', out)


if __name__ == '__main__':
    unittest.main()
