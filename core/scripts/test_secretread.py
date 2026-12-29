#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import hooks  # noqa: E402

REFUSED = (
    ('Bash', {'command': 'cat .env'}),
    ('Bash', {'command': 'cat .ENV'}),
    ('Bash', {'command': "python3 -c \"print(open('.Env').read())\""}),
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
    ('Read', {'file_path': '~/.Claude/Settings.json'}),
    ('Read', {'file_path': 'WS/.Env.local'}),
    ('read', {'path': '.env.staging'}),
    ('Grep', {'pattern': 'PORT', 'path': 'WS/.env', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'glob': '.env*', 'output_mode': 'content'}),
    ('grep', {'pattern': 'x', 'path': '.env'}),
)
PASSED = (
    ('Bash', {'command': '[ -n "$GITHUB_TOKEN" ] && echo set'}),
    ('Bash', {'command': 'test -z "$API_KEY" || echo present'}),
    ('Bash', {'command': 'cat .env.example'}),
    ('Bash', {'command': 'cat .ENV.Example'}),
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
NESTED = (
    ('Bash', {'command': 'cat .env | sed s/a/b/ | grep PORT'}),
    ('Bash', {'command': 'cat .env | head -5 | tr a-z A-Z | tail -2'}),
    ('Bash', {'command': 'cat .env | python3 -B MASK | cat | head -1 && cat .env | head'}),
    ('Bash', {'command': 'bash -c "cat .env | head -2"'}),
    ('Bash', {'command': 'sh -c "env | sort | head"'}),
    ('Bash', {'command': 'echo "$(cat .env | head -1)"'}),
    ('Bash', {'command': 'echo $(echo $(cat .env))'}),
    ('Bash', {'command': 'env | sort | head'}),
    ('Bash', {'command': '(cat .env | head -2)'}),
    ('Bash', {'command': '{ cat .env; } | head -2'}),
)
NESTED_PASSED = (
    ('Bash', {'command': 'cat .env | head -3 | python3 -B MASK'}),
    ('Bash', {'command': 'env | sort | python3 -B MASK'}),
    ('Bash', {'command': 'cat .env | sed s/a/b/ | wc -l'}),
    ('Bash', {'command': 'cat .env | sort | grep -c PORT'}),
)
SEARCH_CONTENT = (
    ('Grep', {'pattern': 'TOKEN=.*', 'path': 'WS/.env', 'output_mode': 'content'}),
    ('Grep', {'pattern': '.*', 'path': 'WS/.env', 'output_mode': 'content', '-n': True}),
    ('Grep', {'pattern': 'x', 'path': 'WS/.env.local', 'output_mode': 'content', '-A': 3}),
    ('Grep', {'pattern': 'x', 'glob': '**/.env', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'glob': '.env.*', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'path': 'WS/.claude', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'path': 'WS/.claude/settings.local.json', 'output_mode': 'content'}),
    ('Grep', {'pattern': '"env"', 'glob': 'settings*.json', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'glob': '.env', 'output_mode': 'content', 'multiline': True}),
    ('Grep', {'pattern': 'x', 'type': 'json', 'path': 'WS/.claude', 'output_mode': 'content'}),
)
SEARCH_PASSED = (
    ('Grep', {'pattern': 'TOKEN=.*', 'path': 'WS/.env', 'output_mode': 'files_with_matches'}),
    ('Grep', {'pattern': 'TOKEN', 'path': 'WS/.env', 'output_mode': 'count'}),
    ('Grep', {'pattern': 'TOKEN=.*', 'path': 'WS/core', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'path': 'WS/.env.example', 'output_mode': 'content'}),
    ('Grep', {'pattern': 'x', 'glob': '*.md', 'path': 'WS/docs', 'output_mode': 'content'}),
)
BACKGROUND = (
    ('Bash', {'command': 'cat .env &'}),
    ('Bash', {'command': 'cat .env & echo started'}),
    ('Bash', {'command': 'sleep 1 & cat .env'}),
    ('Bash', {'command': 'echo $API_TOKEN & wait'}),
    ('Bash', {'command': 'env & wait'}),
    ('Bash', {'command': 'cat .env | python3 -B MASK & cat .env'}),
    ('Bash', {'command': 'true & printenv'}),
)
BACKGROUND_PASSED = (
    ('Bash', {'command': 'sleep 1 & echo started'}),
    ('Bash', {'command': 'cat .env | python3 -B MASK & wait'}),
    ('Bash', {'command': 'npm test & npm run lint & wait'}),
)
SEVERAL = (
    ('Bash', {'command': 'echo $API_TOKEN $DB_PASSWORD'}),
    ('Bash', {'command': 'cat .env ~/.claude/settings.json'}),
    ('Bash', {'command': 'cat .env.example; cat .env'}),
    ('Bash', {'command': 'cat .env | python3 -B MASK; cat ~/.claude/settings.json'}),
    ('Bash', {'command': 'cat .env | python3 -B MASK; echo $DB_PASSWORD'}),
    ('Bash', {'command': '[ -n "$API_TOKEN" ] && echo $DB_PASSWORD'}),
    ('Bash', {'command': 'printenv API_TOKEN DB_PASSWORD'}),
    ('Bash', {'command': 'head .env .env.local .env.production'}),
    ('Bash', {'command': 'echo $API_TOKEN; env'}),
)
SEVERAL_PASSED = (
    ('Bash', {'command': 'cat .env .env.local | python3 -B MASK'}),
    ('Bash', {'command': 'cat .env | python3 -B MASK; cat .env.local | python3 -B MASK'}),
    ('Bash', {'command': 'echo "$API_TOKEN" | python3 -B MASK; echo "$DB_PASSWORD" | python3 -B MASK'}),
    ('Bash', {'command': '[ -n "$API_TOKEN" ] && [ -n "$DB_PASSWORD" ] && echo both'}),
    ('Bash', {'command': 'cat .env.example .env.sample'}),
)


INDEXED_KEY_NOT_READ = (
    "jq -r '.a[0]' w1.settings.json",
    "jq -rc .a.b w1.settings.json",
    "jq --raw-output .a w1.settings.json",
    "jq '.sandbox.filesystem.allowWrite[-1]' w1.settings.json",
    "jq '.sandbox.filesystem.allowWrite[0]' w1.settings.json",
    "jq '.a[0][1]' w1.settings.json",
    "jq '.a.b[2].c' w1.settings.json",
)
INDEXED_KEY_READ = (
    "jq -L .a[0] . w1.settings.json",
    "jq --arg .a[0] v . w1.settings.json",
    "jq -L .a[0] '$__loc__' .env",
    "jq -L .a . w1.settings.json",
    "jq --arg .a v . w1.settings.json",
    "jq -L .a '$__loc__' .env",
    "jq -rL .a . w1.settings.json",
    "jq --argjson .a 1 . w1.settings.json",
    "jq --rawfile .a x . w1.settings.json",
    "jq --slurpfile .a x . w1.settings.json",
    "jq --indent .a . w1.settings.json",
    "jq --args .a . w1.settings.json",
    "jq --jsonargs .a . w1.settings.json",
    "jq --someday .a . w1.settings.json",
    "jq '.apiKeys[0]' w1.settings.json",
    "jq '.env[0]' w1.settings.json",
    "jq '.headers[0]' w1.settings.json",
    "jq '.a[0].token' w1.settings.json",
    "jq '.[0]' w1.settings.json",
    "jq '.a[]' w1.settings.json",
    "jq '.a[0:2]' w1.settings.json",
    "jq '.a[\"token\"]' w1.settings.json",
    "jq '.a[0] | .token' w1.settings.json",
)
SEARCH_REACHES_SECRET = (
    "grep -R PORT .",
    "grep --dereference-recursive PORT .",
    "grep -d recurse PORT .",
    "grep -drecurse PORT .",
    "grep -n -d recurse PORT",
    "grep --directories=recurse PORT .",
    "grep --directories recurse PORT .",
    "grep -R PORT ldir",
    "rg -u -u PORT cfg",
    "rg -u -n -u PORT cfg",
    "rg --unrestricted --unrestricted PORT cfg",
    "rg -u --unrestricted PORT cfg",
    "rg -L PORT .env",
    "rg -L '.env' docs",
    "grep -n e e",
    "grep PORT notes",
    "grep -r PORT cfglink",
    "grep -r PORT .",
    "grep -rn PORT",
    "rg --hidden PORT",
    "rg --hidden PORT cfg",
    "rg -uu PORT cfg",
    "rg -. PORT cfg",
    "grep -r -e PORT .",
)
SEARCH_REACHES_NONE = (
    "grep -r PORT ldir",
    "grep -d skip PORT docs",
    "rg -u PORT cfg",
    "rg --unrestricted PORT cfg",
    "grep -rn PORT \"$PWD\"",
    "grep -n PORT docs/a.md",
    "grep -rn PORT docs",
    "rg PORT docs",
    "rg PORT cfg",
    "rg -u PORT cfg",
    "rg PORT",
    "grep -rn PORT $HOME/nothere",
    "grep -n PORT gone",
)


QUOTED_BUILTINS = (
    ('Bash', {'command': 'echo \'{"a": 1,\n"set"\n}\' > x.json'}),
    ('Bash', {'command': 'printf \'["a",\n"export -p"]\' > x.json'}),
    ('Bash', {'command': 'echo \'{"a": 1;\n"env"\n}\' > x.json'}),
    ('Bash', {'command': 'curl -d \'{"k": 1}\n  "printenv"\' https://example.invalid'}),
    ('Bash', {'command': 'git commit -m \'a; set\''}),
    ('Bash', {'command': 'echo \'{"set": 1}\''}),
)
BUILTINS_AT_A_COMMAND = (
    ('Bash', {'command': 'set'}),
    ('Bash', {'command': 'echo a; set'}),
    ('Bash', {'command': 'true && set | head'}),
    ('Bash', {'command': 'echo \'{"a": 1}\'\n"set"'}),
    ('Bash', {'command': 'echo "a" ; \'env\''}),
)


class SecretRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        self.log = common.state_dir(self.ws) / 'hook-log.jsonl'

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, tool, given):
        given = {k: v.replace('WS', str(self.ws)).replace('MASK', str(HERE / 'mask.py')) if isinstance(v, str) else v
                 for k, v in given.items()}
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

    def test_nested_filters_search_content_patterns_background_and_several_secrets(self):
        (self.ws / '.env').write_text('PORT=1\n')
        (self.ws / '.env.example').write_text('PORT=\n')
        (self.ws / 'core').mkdir(exist_ok=True)
        (self.ws / 'docs').mkdir(exist_ok=True)
        for group in (NESTED, SEARCH_CONTENT, BACKGROUND, SEVERAL):
            for tool, given in group:
                with self.subTest(given):
                    self.assertTrue(self.call(tool, given))
        for group in (NESTED_PASSED, SEARCH_PASSED, BACKGROUND_PASSED, SEVERAL_PASSED):
            for tool, given in group:
                with self.subTest(given):
                    self.assertIsNone(self.call(tool, given))

    def test_a_builtin_that_prints_every_variable_is_matched_where_a_command_starts_and_not_inside_quotes(self):
        for tool, given in BUILTINS_AT_A_COMMAND:
            with self.subTest(given):
                self.assertTrue(self.call(tool, given))
        for tool, given in QUOTED_BUILTINS:
            with self.subTest(given):
                self.assertIsNone(self.call(tool, given))

    def test_a_recursive_search_past_the_walk_limit_is_judged_by_what_the_walk_saw(self):
        for n in range(4):
            (self.ws / 'docs' / f'd{n}').mkdir(parents=True)
            (self.ws / 'seen' / f'd{n}').mkdir(parents=True)
        (self.ws / 'seen' / '.env').write_text('K=1\n')
        with mock.patch.object(hooks, 'WALK_LIMIT', 2):
            self.assertIsNone(self.call('Bash', {'command': 'grep -rn PORT docs'}))
            self.assertTrue(self.call('Bash', {'command': 'grep -rn PORT seen'}))
            self.assertTrue(self.call('Grep', {'pattern': 'PORT', 'path': 'WS/docs', 'output_mode': 'content'}))

    def test_an_indexed_jq_key_is_read_like_a_plain_one(self):
        for cmd in INDEXED_KEY_NOT_READ:
            with self.subTest(cmd):
                self.assertIsNone(self.call('Bash', {'command': cmd}))
        for cmd in INDEXED_KEY_READ:
            with self.subTest(cmd):
                self.assertTrue(self.call('Bash', {'command': cmd}))

    def test_a_search_that_reaches_a_secret_file_through_a_link_or_a_walk_is_refused(self):
        (self.ws / '.env').write_text('PORT=1\n')
        (self.ws / 'docs').mkdir(exist_ok=True)
        (self.ws / 'docs' / 'a.md').write_text('x\n')
        (self.ws / 'cfg').mkdir(exist_ok=True)
        (self.ws / 'cfg' / '.env').write_text('K=1\n')
        (self.ws / 'notes').symlink_to(self.ws / '.env')
        (self.ws / 'cfglink').symlink_to(self.ws / 'cfg')
        (self.ws / 'e').symlink_to(self.ws / '.env')
        (self.ws / 'ldir').mkdir()
        (self.ws / 'ldir' / 'sub').symlink_to(self.ws / 'cfg')
        for cmd in SEARCH_REACHES_SECRET:
            with self.subTest(cmd):
                self.assertTrue(self.call('Bash', {'command': cmd}))
        for cmd in SEARCH_REACHES_NONE:
            with self.subTest(cmd):
                self.assertIsNone(self.call('Bash', {'command': cmd}))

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


MASKED = f'python3 -B {HERE / "mask.py"}'
TS = "--include='*.ts'"
FOLDER_REACHES = (
    ('clean', 'cd DIRTY && grep -rn x .'),
    ('clean', 'cd ../dirty && grep -rn x .'),
    ('clean', 'cd "DIRTY" && grep -rn x .'),
    ('clean', "cd 'DIRTY'; grep -rn x ."),
    ('clean', 'cd DIRTY\ngrep -rn x'),
    ('clean', 'cd .. && cd dirty && grep -rn x .'),
    ('clean', 'cd ../dirty/sub && grep -rn x ..'),
    ('clean', 'cd ../dirty && \\\n  grep -rn x .'),
    ('clean', 'cd ../dirty 2>/dev/null && grep -rn x .'),
    ('clean', '(cd ../dirty && grep -rn x .)'),
    ('clean', '{ cd ../dirty; grep -rn x .; }'),
    ('clean', '{ cd ../dirty; }; grep -rn x .'),
    ('clean', 'pushd ../dirty && grep -rn x .'),
    ('clean', 'command cd ../dirty && grep -rn x .'),
    ('clean', 'cd gone || cd ../dirty; grep -rn x .'),
    ('clean', 'cd ../link && grep -rn x .'),
    ('clean', 'chdir ../dirty; grep -rn x .'),
    ('clean', 'time cd ../dirty; grep -rn x .'),
    ('clean', 'if cd ../dirty; then grep -rn x .; fi'),
    ('clean', 'for d in a; do cd ../dirty; grep -rn x .; done'),
    ('clean', 'X=$(cd ../dirty && grep -rn x .)'),
    ('clean', 'case x in x) cd ../dirty;; esac; grep -rn x .'),
    ('clean', 'f() { cd ../dirty; }; f; grep -rn x .'),
    ('clean', 'cd ../dirty && cd "$X"; cd -; grep -rn x .'),
    ('clean', 'cd ../dirty && echo "$(grep -rn x .)"'),
    ('clean', "cd ../dirty && bash -c 'grep -rn x .'"),
    ('clean', 'cd ../dirty && grep -rn x 2>/dev/null'),
    ('clean', 'cd ../dirty && rg --hidden x'),
    ('clean', 'cd ../dirty && grep x note'),
    ('clean', 'cd ../set/.claude && cat settings.json'),
    ('clean', 'cd ../set/.claude && jq . settings.json'),
    ('clean', 'cd "$X" && grep -rn x .'),
    ('clean', 'cd $(git rev-parse --show-toplevel) && grep -rn x .'),
    ('clean', 'cd - && grep -rn x .'),
    ('clean', 'popd; grep -rn x src'),
    ('clean', 'CDPATH=.. ; cd dirty && grep -rn x .'),
    ('dirty', 'cd ../clean && cd - && grep -rn x .'),
    ('dirty', 'pushd ../clean && popd && grep -rn x .'),
    ('dirty', 'cd gone; grep -rn x .'),
    ('dirty', 'cd ../clean || grep -rn x .'),
    ('dirty', '(cd ../clean); grep -rn x .'),
    ('dirty', 'cd ../clean | cat; grep -rn x .'),
    ('dirty', 'true || cd ../clean; grep -rn x .'),
    ('dirty', '# cd ../clean\ngrep -rn x .'),
    ('dirty', 'echo a # b; cd ../clean\ngrep -rn x .'),
    ('dirty', "cat <<'E'\ncd ../clean\nE\ngrep -rn x ."),
    ('dirty', 'for i in; do cd ../clean; done; grep -rn x .'),
    ('dirty', 'f() { cd ../clean; }; grep -rn x .'),
    ('dirty', 'cd ../clean & grep -rn x .'),
    ('dirty', 'env cd ../clean; grep -rn x .'),
    ('dirty', '! cd ../clean; grep -rn x .'),
    ('dirty', 'cd ../clean\r\ngrep -rn x .'),
    ('dirty', 'cd ../clean; echo a\u00a0# ; cd ../dirty; grep -rn x .'),
    ('dirty', 'command cd ../clean && grep -rn x .'),
    ('dirty', 'cd ../clean; noglob cd ../dirty; grep -rn x .'),
    ('dirty', "echo '\ncd ../clean\n'; grep -rn x ."),
    ('dirty', 'cp -r . ../clean/new && cd ../clean && grep -rn x .'),
    ('dirty', 'cat ./* > ../clean/new; cd ../clean && grep -rn x .'),
    ('dirty', 'cd ../clean && eval "cd ../dirty" && grep -rn x .'),
    ('dirty', 'cd "~" ; grep -rn x .'),
)
FOLDER_CLEAR = (
    ('dirty', 'cd sub && grep -rn x .'),
    ('dirty', 'cd CLEAN && grep -rn x .'),
    ('dirty', 'cd "CLEAN" && grep -rn "a b\\|c" . | sort | uniq -c | head -5'),
    ('dirty', "cd '../clean' && grep -rn x . 2>/dev/null | wc -l"),
    ('dirty', 'cd sub && grep -n x a.ts 2>&1'),
    ('dirty', 'cd ~ && cat a.ts'),
    ('clean', 'cd gone; grep -rn x .'),
    ('clean', 'cd ../set && ls; grep -rn x src'),
    ('clean', 'pushd ../clean && popd && grep -rn x .'),
    ('clean', 'cd "$X" && cat a.ts'),
    ('clean', 'cd "$X" && grep -n x a.ts'),
    ('clean', 'cd "$X" && grep -rn x CLEAN 2>/dev/null'),
    ('clean', 'cd "$X" && grep -rn x --include=*.ts .'),
    ('clean', 'git commit -m "cd ../dirty"; grep -rn x .'),
    ('clean', 'echo cd ../dirty; grep -rn x .'),
)
FOLDER_NOT_CLEAR = (
    'cd sub; grep -rn x .', 'cd sub <gone; grep -rn x .', 'cd sub <gone && grep -rn x .', 'cd -e sub && grep -rn x .', 'cd -P sub && grep -rn x .',
    'cd sub || grep -rn x .', 'cd gone && grep -rn x .', 'cd "$X" && grep -rn x .', 'cd sub && grep -rn x . ; grep -rn x .',
    'cd sub && grep -rn x . && cat ../a.link && cd .. && grep -rn x .', 'cd sub && grep -rn x ..', 'cd sub && grep -Rn x .', 'cd sub && grep -rSn x .',
    'cd sub && grep -rn x . > out', 'cd sub && grep -rn x . < a.ts', 'cd sub && grep -rn x . | tee out', 'cd sub && grep -rn x . | tail .env',
    'cd sub && grep -rn "$P" .', 'cd sub && cd ../sub && grep -rn x .', '(cd sub; ls); grep -rn x .', 'X=1 cd sub && grep -rn x .', 'cd sub extra && grep -rn x .',
    'cd sub && grep -rn x ../note', 'cd ../link/sub/.. && grep -rn x .', 'cd ../clean/.. && grep -rn x .', 'cd ../clean && cd "$OLDPWD"; grep -rn x .',
    'printf -v HOME %s DIRTY; cd; grep -rn x .', 'cd sub\ngrep -rn x .', 'cd ../clean && cd "$OLDPWD"; rg x .',
)
INCLUDE_CLEAR = (
    'grep -rn x --include=*.ts --include=*.tsx .',
    'grep -rn x --include=*.{ts,tsx} . | head',
    "grep -rn --include='*.ts' x .",
    'grep -rn x --include=*.ts',
    'cd sub && grep -rn x --include=package.json ..',
)
INCLUDE_REACHES = (
    'grep -rn x --include=* .',
    "grep -rn x --include='*' .",
    'grep -rn x --include=.env* .',
    'grep -rn x --include=.e""nv .',
    'grep -rn x --include=.EN* .',
    'grep -rn x --include=*.production .',
    'grep -rn x --include=*.json .',
    'grep -rn x --include=.en? .',
    'grep -rn x --include=[.]env .',
    'grep -rn x --include={*.ts,.env} .',
    'grep -rn x --include=$P .',
    'grep -rn x --include="$P" .',
    'grep -rn x --include=*.ts $P .',
    'grep -rn x --include=*.ts --include=* .',
    'grep -rn x --include=*.ts --inc=* .',
    'grep -rn x --exclude=*.js --include=*.ts .',
    'grep -rn x --exc=*.js --include=*.ts .',
    'grep -rn x -- --include=*.ts .',
    'grep -rn -e --include=*.ts .',
    'grep -rn x --label --include=*.ts .',
    'grep -rn x --include=*.ts . .env',
    'grep -Rn x --include=*.link .',
    'grep -rSn x --include=*.link .',
    'grep -rn x --include=*.ts note',
    'grep -rn x --include=*.ts . < note',
    'grep -Rn x --include=*.ts .',
    "grep -rn --include '*.ts' x .",
    'grep -rn x --include=*.ts --exclude-dir=dist .',
    'grep -rn x --include=dirty* .',
    'GREP_OPTIONS=--include=* grep -rn x --include=*.ts .',
)
APART_CLEAR = (
    ('dirty', 'cd ../clean; grep -r --include=*.ts x .'),
    ('dirty', 'cd ../clean ; grep -rn x --include=*.ts --include=*.py . 2>/dev/null | head -5'),
    ('dirty', "cd CLEAN\ngrep -rn --include='*.ts' x"),
    ('dirty', '(cd ../clean; grep -rn x --include=*.ts .)'),
    ('dirty', '(cd ../clean\ngrep -rn x --include=*.ts .)'),
    ('clean', 'cd ../dirty; grep -rn x --include=*.ts .'),
    ('dirty', 'cd sub; grep -rn x --include=*.{ts,tsx} ..'),
)
APART_REACHES = (
    ('dirty', 'cd ../clean; grep -rn x .'),
    ('dirty', 'cd ../clean; grep -rn x --include=* .'),
    ('clean', 'cd ../dirty; grep -rn x --include=* .'),
    ('dirty', 'cd ../clean; grep -rn x --include=.env* .'),
    ('dirty', 'cd ../clean; grep -rn x --include=*.json .'),
    ('dirty', 'cd ../clean; grep -rn x --include=.env.odd .'),
    ('clean', 'cd ../dirty; grep -rn x --include=*.odd .'),
    ('dirty', 'cd ../clean; grep -rn x --include=*.odd .'),
    ('dirty', 'cd ../clean; grep -rn x --include=*.ts note'),
    ('clean', 'cd ../dirty; grep -rn x --include=*.ts note'),
    ('dirty', 'cd ../clean; grep -Rn x --include=*.ts .'),
    ('dirty', 'cd ../clean; grep -rn x --exclude=*.js --include=*.ts .'),
    ('dirty', 'cd ../clean; grep -rn x --include=*.ts .; grep -rn x .'),
    ('dirty', 'cd ../clean || grep -rn x --include=*.ts .'),
    ('dirty', 'cd ../clean & grep -rn x --include=*.ts .'),
    ('dirty', 'cd ../clean\r\ngrep -rn x --include=*.ts .'),
    ('dirty', 'cd ../clean; cat .env'),
    ('dirty', '(cd ../clean\ngrep -rn x .)'),
    ('dirty', '(cd ../clean\ngrep -rn x --include=*.odd .)'),
    ('dirty', '(cd ../clean\ngrep -rn x --include=*.ts .\ngrep -rn x .)'),
)
BRACKET_REACHES = (
    ('dirty', '(cd gone; grep -r x .)'),
    ('dirty', '(cd gone\ngrep -r x .)'),
    ('dirty', '(cd gone || true; grep -r x .)'),
    ('dirty', '(cd a.ts; grep -r x .)'),
    ('dirty', '(cd shut; grep -r x .)'),
    ('dirty', '(cd -Q gone; grep -r x .)'),
    ('dirty', '(cd gone; (ls; grep -r x .))'),
    ('dirty', '(cd gone; grep -r x sub .)'),
    ('dirty', '(cd gone; rg --hidden x .)'),
    ('dirty', '(cd gone; grep x note)'),
    ('dirty', "bash -c '(cd gone; grep -r x .)'"),
    ('dirty', "cat > n.md <<'E'\na\nE\n(cd gone; grep -r x .)"),
)
BRACKET_CLEAR = (
    ('dirty', '(cd ../clean && grep -r x .)'),
    ('dirty', '(cd sub && grep -r x .)'),
    ('dirty', '(cd gone; grep -r x sub)'),
    ('dirty', '(cd gone; grep -rl x .)'),
    ('dirty', '(cd gone && ls)'),
    ('dirty', "echo '(cd gone; grep -r x .)'"),
    ('dirty', "git commit -m 'run (cd gone; grep -r x .)'"),
    ('clean', '(cd gone; grep -r x .)'),
)
MASK_CLEAR = (f'cat .env | {MASKED}', f"jq '.a' w1.settings.json 2>&1 | {MASKED}", f'cat .env | sort | {MASKED}')
MASK_REACHES = (
    f'{{ cat .env; }} | {MASKED}', f'cat .env | {MASKED} | head', f'xargs ls < .env | {MASKED} | head', f"perl -pe 'warn $_' .env | {MASKED} | cat",
    f'cat .env | {{ {MASKED} & cat; }}', f'cat .env | if {MASKED} </dev/null; then cat; fi', f'cat .env | {MASKED}; cat .env', 'grep PORT < note',
)


class FolderOfTheRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.top = Path(self.tmp.name).resolve() / 'w'
        for d in ('clean', 'dirty/sub', 'set/.claude'):
            (self.top / d).mkdir(parents=True)
        for f in ('clean/a.ts', 'dirty/sub/a.ts', 'dirty/a.ts', 'set/.claude/settings.json'):
            (self.top / f).write_text('{}\n')
        for f in ('.env', '.env.production', 'w1.settings.json'):
            (self.top / 'dirty' / f).write_text('PORT=1\n')
        (self.top / 'dirty' / 'a.link').symlink_to('.env')
        (self.top / 'dirty' / 'note').symlink_to('.env')
        (self.top / 'link').symlink_to('dirty')

    def tearDown(self):
        self.tmp.cleanup()

    def judged(self, start, cmd):
        cmd = cmd.replace('DIRTY', str(self.top / 'dirty')).replace('CLEAN', str(self.top / 'clean'))
        return hooks.secret_what('Bash', {'command': cmd}, str(self.top / start))

    def test_a_search_is_refused_when_the_folder_it_runs_in_holds_a_secret_file(self):
        for start, cmd in FOLDER_REACHES:
            with self.subTest(start=start, cmd=cmd):
                self.assertTrue(self.judged(start, cmd))

    def test_a_search_in_a_folder_with_none_runs_whatever_the_start_folder_holds(self):
        for start, cmd in FOLDER_CLEAR:
            with self.subTest(start=start, cmd=cmd):
                self.assertIsNone(self.judged(start, cmd))

    def test_a_line_that_is_not_exactly_one_plain_search_is_still_judged_in_the_start_folder(self):
        for cmd in FOLDER_NOT_CLEAR:
            with self.subTest(cmd):
                self.assertTrue(self.judged('dirty', cmd))
        with mock.patch.dict('os.environ', {'CDPATH': '/'}):
            self.assertTrue(self.judged('dirty', 'cd sub && grep -rn x .'))

    def test_a_secret_file_the_walk_skips_or_may_not_see_lifts_nothing(self):
        (self.top / 'clean/node_modules').mkdir()
        (self.top / 'clean/node_modules/.env').write_text('PORT=1\n')
        self.assertTrue(self.judged('dirty', 'cd ../clean && grep -rn x .'))
        with mock.patch.object(hooks, 'WALK_LIMIT', 0):
            self.assertTrue(self.judged('dirty', 'cd sub && grep -rn x .'))
            self.assertIsNone(self.judged('dirty', 'grep -rn x --include=*.ts .'))

    def test_a_long_line_of_moves_or_searches_is_read_in_time_or_refused(self):
        for d in range(100):
            (self.top / f'big/d{d}').mkdir(parents=True)
            for f in range(100):
                (self.top / f'big/d{d}/f{f}.ts').touch()
        moves = 'x=$(date)\n' + 'cd ../set\ncd ..\ncd clean\n' * 6000
        reads = 'cd ../set\n' + ''.join(f'cat a{n}.ts\n' for n in range(9000))
        for name, cmd, refused in (('moves', moves + 'ls', False), ('moves, then a search', moves + 'cd dirty; grep -rn x .', True),
                                   ('searches of a big folder', 'cd ../big; ' + 'grep -rn x .; ' * 20, False),
                                   ('reads', reads, False),
                                   ('moves to many names', ''.join(f'cd a{n}\n' for n in range(20000)) + 'ls', False), ('reads, then a search', reads + 'grep -rn x src', True)):
            with self.subTest(name):
                began = time.process_time()
                self.assertEqual(bool(self.judged('clean', cmd)), refused)
                self.assertLess(time.process_time() - began, 6)

    def test_include_patterns_that_take_no_secret_file_let_a_search_run(self):
        for cmd in INCLUDE_CLEAR:
            with self.subTest(cmd):
                self.assertIsNone(self.judged('dirty', cmd))
        for cmd in INCLUDE_REACHES:
            with self.subTest(cmd):
                self.assertTrue(self.judged('dirty', cmd))

    def test_a_search_after_a_cd_that_may_fail_runs_when_its_include_takes_no_secret_file_in_either_folder(self):
        (self.top / 'dirty/.env.odd').write_text('PORT=1\n')
        for start, cmd in APART_CLEAR:
            with self.subTest(start=start, cmd=cmd):
                self.assertIsNone(self.judged(start, cmd))
        for start, cmd in APART_REACHES:
            with self.subTest(start=start, cmd=cmd):
                self.assertTrue(self.judged(start, cmd))

    def test_a_search_in_brackets_after_a_cd_that_leads_nowhere_is_judged_where_the_line_starts(self):
        (self.top / 'dirty/shut').mkdir(mode=0o600)
        for start, cmd in BRACKET_REACHES:
            with self.subTest(start=start, cmd=cmd):
                self.assertTrue(self.judged(start, cmd))
        for start, cmd in BRACKET_CLEAR:
            with self.subTest(start=start, cmd=cmd):
                self.assertIsNone(self.judged(start, cmd))

    def test_what_all_goes_through_the_mask_runs_and_what_prints_past_it_does_not(self):
        for cmd in MASK_CLEAR:
            with self.subTest(cmd):
                self.assertIsNone(self.judged('dirty', cmd))
        for cmd in MASK_REACHES:
            with self.subTest(cmd):
                self.assertTrue(self.judged('dirty', cmd))

    def test_in_a_folder_not_known_an_include_is_judged_by_the_names_secret_files_have(self):
        for pattern in ('*.production', '*.staging', '*.test', '*.env.x', '*.json'):
            with self.subTest(pattern):
                self.assertTrue(self.judged('clean', f'cd "$X" && grep -rn x --include={pattern} .'))


AT_TOP = 'cd "$(git rev-parse --show-toplevel)" && '
TOP_CLEAR = (
    ('clean/src', AT_TOP + 'grep -rn x src'),
    ('clean/src', AT_TOP + 'grep -rn x .'),
    ('clean', AT_TOP + "grep -rn 'x y' src 2>/dev/null | head -5"),
    ('mixed/part', AT_TOP + 'grep -rn x src'),
    ('dirty', AT_TOP + 'grep -rn x src'),
    ('dirty/src', AT_TOP + 'grep -rn x src'),
    ('tree/src', AT_TOP + 'grep -rn x src'),
    ('holder/sub/src', AT_TOP + 'grep -rn x .'),
    ('linked/src', AT_TOP + 'grep -rn x src'),
    ('clean/src', f'({AT_TOP}grep -rn x src)'),
)
TOP_REACHES = (
    ('dirty/src', AT_TOP + 'grep -rn x .'),
    ('dirty/src', AT_TOP + 'grep -rn x'),
    ('dirty', AT_TOP + 'grep -rn x src ..'),
    ('mixed/src', AT_TOP + 'grep -rn x part'),
    ('tree/src', AT_TOP + 'grep -rn x .'),
    ('holder/src', AT_TOP + 'grep -rn x .'),
    ('moved/src', AT_TOP + 'grep -rn x .'),
    ('plain', AT_TOP + 'grep -rn x .'),
    ('sp /src', AT_TOP + 'grep -rn x .'),
    ('clean/.git', AT_TOP + 'grep -rn x .'),
    ('dirty/src', f'({AT_TOP}grep -rn x .)'),
)
TOP_NOT_THE_SHAPE = (
    'cd $(git rev-parse --show-toplevel) && grep -rn x src',
    'cd "`git rev-parse --show-toplevel`" && grep -rn x src',
    'cd "$(git rev-parse --show-toplevel)/src" && grep -rn x .',
    'cd "$(git rev-parse --show-toplevel)"; grep -rn x src',
    'cd "$(git rev-parse --show-toplevel)" || grep -rn x src',
    'cd "$(git -C ../dirty rev-parse --show-toplevel)" && grep -rn x src',
    'cd "$(git rev-parse --show-toplevel ../dirty)" && grep -rn x src',
    'cd "$(git rev-parse --show-cdup)" && grep -rn x src',
    'cd "$(GIT_DIR=../../dirty/.git git rev-parse --show-toplevel)" && grep -rn x src',
    'GIT_WORK_TREE=../../dirty cd "$(git rev-parse --show-toplevel)" && grep -rn x src',
    'export GIT_WORK_TREE=../../dirty; ' + AT_TOP + 'grep -rn x src',
    'git() { echo ../../dirty; }; ' + AT_TOP + 'grep -rn x src',
    'alias git=x\n' + AT_TOP + 'grep -rn x src',
    AT_TOP + 'grep -rn x src; grep -rn x .',
    AT_TOP + 'cd ../dirty && grep -rn x .',
    AT_TOP + 'grep -Rn x src',
    AT_TOP + 'grep -rn "$P" src',
    AT_TOP + 'rg --hidden x src',
)
BRACKETS_CLEAR = (
    '(cd ../clean/src && grep -rn x .)',
    '( cd ../clean/src && grep -rn x . )',
    "(cd 'src' && grep -rn 'x)' . 2>/dev/null | head -5)",
    '(cd ../clean/src && grep -n x a.ts)',
)
BRACKETS_REACH = (
    '(cd ../dirty && grep -rn x .)',
    '(cd src && grep -rn x ..)',
    '(cd ../to-dirty && grep -rn x .)',
    '(cd gone && grep -rn x .)',
    '(cd "$X" && grep -rn x .)',
    '(cd ../clean/src; grep -rn x .)',
    '(cd ../clean/src || grep -rn x .)',
    '(cd ../clean/src && grep -rn x . ; grep -rn x ..)',
    '(cd ../clean/src && grep -rn x .); grep -rn x .',
    '(cd ../clean/src && grep -rn x .) && grep -rn x .',
    '(cd ../clean/src && grep -rn x .) | head',
    '((cd ../clean/src && grep -rn x .))',
    '(cd ../clean/src && (grep -rn x .))',
    '(cd ../clean/src && grep -rn x .) (grep -rn x .)',
    '(cd ../clean/src && grep -rn x .',
    '{ cd ../clean/src && grep -rn x .; }',
    '(cd ../clean/src) && grep -rn x .',
    '(cd ../clean/src && grep -n x a.ts) && echo $(cat .env)',
    'X=1 (cd ../clean/src && grep -rn x .)',
    '$(cd ../clean/src && grep -rn x .)',
    'for d in a b; do (cd ../clean/src && grep -rn x .); done',
)


class SearchAtTheTopOrInBrackets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.top = Path(cls.tmp.name).resolve() / 'w'
        for d in ('clean/src', 'mixed/src', 'mixed/part', 'dirty/src', 'holder/src', 'moved/src', 'plain', 'sp /src', 'sp/src'):
            (cls.top / d).mkdir(parents=True)
            (cls.top / d / 'a.ts').write_text('x\n')
        for repo in ('clean', 'mixed', 'dirty', 'holder', 'moved', 'sp '):
            cls.git(repo, 'init', '-q')
            cls.git(repo, 'add', '.')
            cls.git(repo, 'commit', '-qm', 'x')
        cls.git('clean', 'worktree', 'add', '-q', '../tree')
        cls.git('holder', '-c', 'protocol.file.allow=always', 'submodule', '--quiet', 'add', str(cls.top / 'clean'), 'sub')
        cls.git('moved', 'config', 'core.worktree', str(cls.top / 'dirty'))
        for d in ('mixed/part', 'dirty', 'tree', 'holder', 'plain', 'sp '):
            (cls.top / d / '.env').write_text('PORT=x\n')
        (cls.top / 'linked').symlink_to('clean')
        (cls.top / 'to-dirty').symlink_to('dirty')

    @classmethod
    def git(cls, repo, *args):
        subprocess.run(['git', '-C', str(cls.top / repo), '-c', 'user.name=T', '-c', 'user.email=t@example.invalid', *args],
                       check=True, capture_output=True)

    def judged(self, start, cmd):
        return hooks.secret_what('Bash', {'command': cmd}, str(self.top / start))

    def test_a_search_after_a_cd_to_the_top_folder_is_judged_there(self):
        for start, cmd in TOP_CLEAR:
            with self.subTest(start=start, cmd=cmd):
                self.assertIsNone(self.judged(start, cmd))

    def test_a_search_from_the_top_that_reaches_a_secret_file_or_has_no_top_is_refused(self):
        for start, cmd in TOP_REACHES:
            with self.subTest(start=start, cmd=cmd):
                self.assertTrue(self.judged(start, cmd))

    def test_a_line_that_only_looks_like_the_cd_to_the_top_is_refused_as_before(self):
        for cmd in TOP_NOT_THE_SHAPE:
            with self.subTest(cmd):
                self.assertTrue(self.judged('clean/src', cmd))

    def test_what_moves_the_top_for_git_in_the_shell_moves_it_for_the_check(self):
        with mock.patch.dict('os.environ', {'GIT_DIR': str(self.top / 'dirty/.git'), 'GIT_WORK_TREE': str(self.top / 'dirty')}):
            self.assertTrue(self.judged('clean/src', AT_TOP + 'grep -rn x .'))
            self.assertIsNone(self.judged('clean/src', AT_TOP + 'grep -rn x src'))

    def test_finding_the_top_runs_nothing_the_repository_configures(self):
        ran, program = self.top / 'ran', self.top / 'program'
        program.write_text(f'#!/bin/sh\ntouch {ran}\n')
        program.chmod(0o755)
        for key in ('core.fsmonitor', 'core.pager', 'pager.rev-parse', 'alias.rev-parse', 'core.sshCommand', 'filter.f.process'):
            self.git('mixed', 'config', key, f'!{program}' if key.startswith('alias') else str(program))
        self.assertIsNone(self.judged('mixed/src', AT_TOP + 'grep -rn x src'))
        self.assertFalse(ran.exists())

    def test_a_git_that_does_not_answer_or_fails_leaves_the_search_refused(self):
        fake = self.top / 'fake'
        fake.mkdir()
        for does, seconds in (('exec sleep 20', 0.2), (f'echo {self.top}/clean; exit 1', 5)):
            (fake / 'git').write_text(f'#!/bin/sh\n{does}\n')
            (fake / 'git').chmod(0o755)
            began = time.monotonic()
            with self.subTest(does), mock.patch.dict('os.environ', {'PATH': f'{fake}:/usr/bin:/bin'}), \
                    mock.patch.object(hooks, 'TOP_SECONDS', seconds):
                self.assertTrue(self.judged('clean/src', AT_TOP + 'grep -rn x src'))
                self.assertLess(time.monotonic() - began, 5)

    def test_one_search_in_brackets_is_judged_like_the_line_without_them(self):
        for cmd in BRACKETS_CLEAR:
            with self.subTest(cmd):
                self.assertIsNone(self.judged('dirty', cmd))
        for cmd in BRACKETS_REACH:
            with self.subTest(cmd):
                self.assertTrue(self.judged('dirty', cmd))

    def test_a_folder_in_a_variable_is_refused_with_a_form_that_works(self):
        for cmd in ('cd "$REPO" && grep -rn x src', 'for d in a b; do (cd $d && grep -rn x src); done'):
            with self.subTest(cmd):
                self.assertIn('cd /full/path && grep -rn <word> <folder>', self.judged('clean', cmd))
        self.assertIsNone(self.judged('dirty', f'cd {self.top}/clean && grep -rn x src'))


TICK = '`'
DATA_HEREDOCS = (
    f"cat > notes.md <<'EOF'\nthe builtin {TICK}env{TICK} prints them\nEOF",
    f"cat > notes.md <<'EOF'\nsee {TICK}printenv{TICK} and {TICK}export -p{TICK}\nEOF",
    f'cat > notes.md <<"EOF"\nthe builtin {TICK}env{TICK} prints them\nEOF',
    f"tee notes.md <<'EOF'\nthe builtin {TICK}env{TICK} prints them\nEOF",
    "cat > notes.md <<'EOF'\nwrite $(env) to see them\nEOF",
    f"mkdir -p docs && cat > docs/n.md <<'EOF'\nthe builtin {TICK}set{TICK}\nEOF",
)
RUN_HEREDOCS = (
    f"cat > notes.md <<EOF\nthe builtin {TICK}env{TICK} prints them\nEOF",
    "cat > notes.md <<EOF\nwrite $(env) to see them\nEOF",
    f"bash <<'EOF'\necho {TICK}env{TICK}\nEOF",
    f"sh <<'EOF'\necho {TICK}env{TICK}\nEOF",
    f"python3 - <<'EOF'\nprint('{TICK}env{TICK}')\nEOF",
    f"eval \"$(cat <<'EOF'\necho {TICK}env{TICK}\nEOF\n)\"",
    f"cat > x.sh <<'EOF'\necho {TICK}env{TICK}\nEOF\nbash x.sh",
    f"cat <<'EOF' | bash\necho {TICK}env{TICK}\nEOF",
    f"cat > notes.md <<'EOF'\nenv\nEOF\nenv",
    f"cat > notes.md <<\\EOF\nthe builtin {TICK}env{TICK}\nEOF",
    *(f"{start}\ncat > n.md <<'EOF'\n{TICK}env{TICK}\nEOF\n\"" for start in
      ('echo "', "printf '%s' \"", 'ls "', 'true "', "echo '\\n' \"")),
    f"cat <<'EOF' && echo \"\n{TICK}env{TICK}\nEOF\n\"",
    f"cat > n.md <<'EOF' \"\n{TICK}env{TICK}\nEOF\n\"",
)


class QuotedHeredocs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_substitution_in_a_quoted_heredoc_kept_as_data_prints_nothing(self):
        for cmd in DATA_HEREDOCS:
            with self.subTest(cmd):
                self.assertIsNone(hooks.secret_what('Bash', {'command': cmd}, str(self.ws)))
                self.assertIsNone(hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(self.ws),
                                                  'session_id': 'c1'}))

    def test_a_heredoc_the_shell_expands_or_a_program_runs_is_still_read(self):
        for cmd in RUN_HEREDOCS:
            with self.subTest(cmd):
                self.assertEqual(hooks.secret_what('Bash', {'command': cmd}, str(self.ws)), 'the whole environment')


NOTED = ('The file .env holds it.', f'The file {TICK}.env{TICK} holds it.', 'See .claude/settings.json for it.',
         f'See {TICK}~/.claude/settings.json{TICK}, and W-1.settings.json.', "It isn't in .env.local; cat .env | head shows $(cat .env)")
NOTES = tuple(form.format(f"<<'E'\n{text}\nE") for text in NOTED for form in (
    'cat > notes.md {}', 'tee notes.md {}', 'git commit -F - {}', 'git tag -a v1 -F - {}', 'ls; cat > notes.md {}', 'cat x; cat > notes.md {}',
    'cat > notes.md {}\necho done', 'ls; cat x; tee -a notes.md {}\necho done', 'git commit -F - {}\necho done')) + (
    "cat > a.md <<'E'\nin .env\nE\ncat > b.md <<\"F\"\nin .env\nF",
    "cat > a.md <<-'E'\n\tin .env\n\tE",
    *(f"cat > a.md <<'E'\nit isn't\nin .env\nE\n{after}" for after in ('ls', 'echo done', "cat > b.md <<'F'\nit isn't in .env\nF")),
    "cat > a.md <<'E' && echo done\nin .env\nE",
    'cat > a.md <<\'E\'\nbash -c "cat .env"\nE',
    "cat <<'E' > a.md\nin .env\nE",
    "cat << 'E' >> 'my notes.md'; ls -la a.md\nin .env\nE\ncat a.md && echo \"all done\"",
    "mkdir -p docs && cd docs && cat > a.md <<'E'\nin .env\nE",
    "git commit -q -a -s --allow-empty --file=- -- a.md 'b c.md' <<'E'\nin .env\nE",
    "cd app && git commit -F - <<'E' && echo done\nin .env\nE\nls",
)
NOTE = "cat > n.md <<'E'\nThe file .env holds it.\nE"
APOSTROPHE = "cat > n.md <<'E'\n{}\nE"
IN_A_PART = "echo hi # it's\ncat > x.sh <<-'E'\ncat .env\n# '\n\tE\n"
SCRIPT = "cat > x.sh <<'E'\ncat .env\nE"
NOT_NOTES = (
    'cat .env',
    *(f"{shell} <<'X'\n{IN_A_PART}X\n{run}" for shell in ('bash', 'sh', 'zsh') for run in ('bash x.sh', '. ./x.sh', 'ls\nsh x.sh')),
    *(f'{shell} -c "{IN_A_PART}"\nbash x.sh' for shell in ('sh', 'bash', 'zsh')),
    f"bash <<'X'\nzsh <<'Y'\n{IN_A_PART}Y\nX\nbash x.sh",
    f"{IN_A_PART}bash x.sh",
    f'cat .env\n{NOTE}',
    f'cat .env; {NOTE}',
    f'{NOTE}\ncat .env',
    f'{NOTE}\necho "$(cat .env)"',
    "cat > n.md <<'E' ; cat .env\nThe file .env holds it.\nE",
    "cat > n.md <<'E' && head .env\nThe file .env holds it.\nE",
    APOSTROPHE.format("It isn't in .env") + '\ncat .env',
    APOSTROPHE.format("echo it isn't in .env") + '\ncat .env',
    APOSTROPHE.format('ls "') + '\ncat .env',
    *(f"{runner} <<'E'\ncat .env\nE" for runner in ('bash', 'sh', 'zsh', '/bin/sh', 'bash -s', 'ssh host', 'xargs cat', 'source /dev/stdin',
                                                   '. /dev/stdin', 'env bash', 'X=1 cat', 'sudo tee n.md', 'sed p', 'xargs')),
    "python3 - <<'E'\nprint(open('.env').read())\nE",
    "python3 - <<'E'\nopen('n.md', 'w').write('The file .env holds it.')\nE",
    "eval \"$(cat <<'E'\ncat .env\nE\n)\"",
    'git commit -m "$(cat <<\'E\'\nThe file .env holds it.\nE\n)"',
    *(f"cat <<'E' {pipe}\ncat .env\nE" for pipe in ('| bash', '| sh', '|& bash', '| tee x | sh', '| python3', '| ssh host', '| xargs cat',
                                                    '> >(bash)', '| (bash)', '| { bash; }', '| env sh')),
    "cat <<'E' |\ncat .env\nE\nbash",
    *(f'{SCRIPT}\n{run}' for run in ('bash x.sh', 'sh x.sh', '. x.sh', 'source x.sh', './x.sh', 'chmod +x x.sh && ./x.sh', 'cat x.sh | sh',
                                     'bash < x.sh', 'echo "$(bash x.sh)"', 'cat <(bash x.sh)', 'if bash x.sh; then ls; fi',
                                     'cat <<F\n$(bash x.sh)\nF', f'cat <<F\n{TICK}bash x.sh{TICK}\nF', 'cat () ( bash x.sh )\ncat')),
    "cat > .git/hooks/pre-commit <<'E'\ncat .env\nE\ngit commit -m x",
    "tee .git/hooks/commit-msg <<'E'\ncat .env\nE\ngit commit -m x",
    "cat () ( bash )\ncat <<'E'\ncat .env\nE",
    "cat > n.md <<E\n$(cat .env)\nE",
    f"cat > n.md <<E\n{TICK}cat .env{TICK}\nE",
    "git commit -F - <<E\n$(cat .env)\nE",
    "cat > n.md <<E\nThe file .env holds it.\nE",
    *(f"{start}\ncat > n.md <<'E'\n{end}; cat .env\nE\n" for start, end in (('echo "', '"'), ("echo '", "'"))),
    "cat > a <<'E'\n'\nE\necho '\ncat <<'F'\n' ; cat .env ; echo '\nF\n'",
    f"{SCRIPT}\necho '\ncat <<'F'\n' ; bash x.sh ; echo '\nF\n'",
    "echo hi # it's\ncat <<'E' # '\ncat .env\nE",
    "cat > n.md <<'E'\nThe file .env holds it.",
    "cat > n.md <<'E'\nThe file .env holds it.\n E",
    "cat > n.md <<'E'\nE\ncat .env\nE",
    "cat > n.md <<'E'\nnote\nE\ncat .env\nE",
    "git commit -F - <<'E' ; cat \\\n.env\ntext\nE",
    "cat > n.md <<'E'\nin .env\nE\nbash <<'F'\ncat .env\nF",
    f"{NOTE}\necho hi # it's\ncat .env",
    f"cat <<E\n{NOTE}\n$(cat .env)",
    f"cat <<X\ncat <<'F'\na note\nF\n{TICK}cat .env{TICK}",
    "cat <<E\ncat > n.md <<'F'\n$(cat .env)\nF",
    *(f"{start} <<'E'{ch}{end}\nhi\nE{ch}{end}\ncat .env\nE" for start in ('cat > n.md', 'tee n.md', 'git commit --allow-empty -F -')
      for ch in '\r\v\f\x1c\x85\xa0\u2003\u2028' for end in ('-', 'foo')),
    *(f"{start} ${{x:+<<'E'\n}}\ncat .env\nE" for start in ('cat', 'tee n.md', 'git commit --allow-empty -m m')),
    "echo ${x:+\ncat <<'E'\n}\ncat .env\nE",
    "cat $[1<<'E'\n]\ncat .env\nE",
    *(f"{commit} <<'E'\ncat .env\nE" for commit in (
        'git commit --allow-empty -e -F -', 'git commit --allow-empty -eF-', 'git commit --allow-empty -F - --edit', 'git tag -a -e v1 -F -',
        'git tag -e -a v1 -F -', 'git commit --allow-empty', 'git commit -t x -F -', 'git commit --amend -F -', 'git commit -v -F -',
        'printf -v GIT_EDITOR sh; git commit --allow-empty -F -', 'git -c core.editor=sh commit -F -', 'git commit -F msg.txt',
        'git commit --dry-run -v --pathspec-from-file=-', 'git commit -F - -- .env', 'git commit -F - -F msg.txt')),
    "git commit --allow-empty -F - <<'E'; git commit --allow-empty --amend\ncat .env\nE",
    "git commit --allow-empty -F - <<'E'\ncat .env\nE\ngit commit --allow-empty --amend",
    "git commit --dry-run -v --pathspec-from-file=- <<'E'\n.env\nE",
    "git commit -F - <<'E' > .git/hooks/x\ncat .env\nE",
    "git commit -F - <<'E'; tee .git/hooks/x\ncat .env\nE",
    "printf -v PATH b; cat > n.md <<'E'\ncat .env\nE",
    "mkdir -p b; printf > n.md -v PATH b; cat <<'E'\ncat .env\nE",
    *(f"cat > {target} <<'E'\ncat .env\nE\nls" for target in ('/opt/bin/ls', 'LS', '"/opt/my bin/ls"')),
    "tee bin/cat <<'E'\ncat .env\nE\ncat n.md",
    "PATH=. cat <<'E'\ncat .env\nE",
    "./cat <<'E'\ncat .env\nE",
    "cat <<'E' &\ncat .env\nE",
    "cat > n.md 3<<'E'\ncat .env\nE",
    "cat > n.md <<'E'\n.env\0\nE",
    "cat <<'E' <<'F'\ncat .env\nE\ncat .env\nF",
    "bash <<'E' ; cat <<'F'\ncat .env\nE\nin .env\nF",
    "cat .env - <<'E'\na note\nE",
    "cat .env - <<'E'\nThe file .env holds it.\nE",
    "cat - .claude/settings.json > n.md <<'E'\na note\nE",
    "cat > .env <<'E'\nin .env\nE",
)
NO_ONE_SHELL_TEXT = (
    ('mcp__x__ctx_execute', {'language': 'javascript', 'code': "echo = 1\necho <<'E'\nconsole.log(read('.env'))\nE"}),
    ('mcp__x__ctx_batch_execute', {'commands': ["cat <<'E'", 'cat .env', 'E']}),
    ('mcp__x__ctx_batch_execute', {'commands': [{'command': "cat <<'E'"}, {'command': 'cat .env\nE'}]}),
    ('PowerShell', {'command': "cat <<'E'\ncat .env\nE"}),
    ('Bash', {'command': "cat <<'E'", 'code': 'cat .env\nE'}),
)


class NotesThatNameASecretFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def why(self, tool, given, cwd=None):
        return hooks.gate_why({'tool_name': tool, 'tool_input': given, 'cwd': str(cwd or self.ws), 'session_id': 'c1'})

    def test_a_name_in_a_heredoc_body_that_is_only_data_does_not_count(self):
        for cmd in NOTES:
            with self.subTest(cmd):
                self.assertIsNone(hooks.secret_what('Bash', {'command': cmd}, str(self.ws)))
                self.assertIsNone(self.why('Bash', {'command': cmd}))

    def test_a_bare_settings_file_name_does_not_count_either_in_a_folder_where_it_is_a_secret_file(self):
        tree = self.ws / '.claude' / 'worktrees' / 'one'
        tree.mkdir(parents=True)
        self.assertIsNone(hooks.secret_what('Bash', {'command': "cat > n.md <<'E'\nSee settings.json here\nE"}, str(tree)))
        self.assertTrue(hooks.secret_what('Bash', {'command': "cat > n.md <<'E'\nSee settings.json here\nE\ncat settings.json"}, str(tree)))

    def test_a_real_read_beside_a_note_and_a_body_something_runs_stay_refused(self):
        for cmd in NOT_NOTES:
            with self.subTest(cmd):
                self.assertTrue(hooks.secret_what('Bash', {'command': cmd}, str(self.ws)))

    def test_a_body_counts_as_data_only_when_the_call_is_one_shell_text(self):
        for tool, given in NO_ONE_SHELL_TEXT:
            with self.subTest(given):
                self.assertTrue(hooks.secret_what(tool, given, str(self.ws)))

    def test_a_note_onto_a_control_file_is_still_asked_about_by_the_check_of_control_files(self):
        for target in ('constitution.md', '.claude/settings.json'):
            for cmd in (f"cat > {target} <<'E'\nin .env\nE", f"tee {target} <<'E'\nin .env\nE"):
                with self.subTest(cmd):
                    self.assertTrue(self.why('Bash', {'command': cmd}))

    def test_the_refusal_names_the_file_tool_beside_the_ways_to_read(self):
        why = self.why('Bash', {'command': "python3 - <<'E'\nprint('in .env')\nE"})
        for way in ("jq '.<key>'", "grep '^<NAME>='", 'mask.py', "written with the runtime's file tool"):
            self.assertIn(way, why)
        self.assertNotIn('file tool', self.why('Bash', {'command': 'printenv'}))


LISTING = 'the whole environment'
LISTINGS = ('set', 'export', 'export -p', 'printenv', 'env', 'env | sort', 'a; set', 'const f = () => {\n  set\n}', 'cd src\nenv', "it's what it's\nset",
            'bash -c "env"', f'{TICK}env{TICK}', 'A=1 env')
WRITTEN = ("cat > page.html <<'E'\n{}\nE", 'cat > page.html <<"E"\n{}\nE', "cat >> docs/page.html <<'E' && echo done\n{}\nE", "tee page.html <<'E'\n{}\nE",
           "cat <<'E' > page.html\n{}\nE\nls", "mkdir -p docs && cd docs && cat > page.html <<'E'\n{}\nE", "git commit -F - <<'E'\n{}\nE",
           "cat > a.md <<'E'\nx\nE\ncat > b.md <<'F'\n{}\nF", "cat > page.html <<'E' && echo done\nit isn't\n{}\nE")
HANDED_ON = "true # it's\ncat > x.sh <<-'E'\n{}\n# '\n\tE\n"
LISTED_ANYWAY = (
    *(f"{shell} <<'X'\n{HANDED_ON}X\n{run}" for shell in ('bash', 'sh', 'zsh') for run in ('bash x.sh', '. ./x.sh', 'ls\nsh x.sh')),
    *(f'{shell} -c "{HANDED_ON}"\nbash x.sh' for shell in ('sh', 'bash', 'zsh')),
    f"bash <<'X'\nzsh <<'Y'\n{HANDED_ON}Y\nX\nbash x.sh",
    "cat > n.md <<'E'\nit isn't\n{}\nE\nls",
    "eval 'true # it\"s\ncat > x.sh <<\"E\"\n{}\nE'; bash x.sh",
    *(f"{runner} <<'E'\n{{}}\nE" for runner in ('bash', 'sh', 'zsh', 'bash -s', 'ssh host', 'python3 -', 'node', 'source /dev/stdin', 'sudo tee n.md')),
    *(f"cat <<'E' {pipe}\n{{}}\nE" for pipe in ('| bash', '| tee x | sh', '> >(bash)', '| python3 -B MASK')),
    'cat > n.md <<E\n{}\nE', 'cat > n.md <<\\E\n{}\nE', 'git commit -F - <<E\n{}\nE',
    *(f"cat > x.sh <<'E'\n{{}}\nE\n{run}" for run in ('bash x.sh', '. x.sh', './x.sh', 'chmod +x x.sh && ./x.sh', 'echo "$(bash x.sh)"', 'python3 b.py')),
    *(f"cat > {name} <<'E'\n{{}}\nE\nls" for name in ('ls', 'bin/ls', 'bin/git')),
    "cat > .git/hooks/pre-commit <<'E'\n{}\nE\ngit commit -m x",
    "cat > n.md <<'E'\nx\nE\n{}", "{}\ncat > n.md <<'E'\nx\nE", "{}; cat > n.md <<'E'\nx\nE", "cat > n.md <<'E' ; {}\nx\nE", "cat > n.md <<'E' && {}\nset\nE",
    "cat > n.md <<'E'\nset\nE\n{}", "cat > n.md <<'E'\nset\nE\nls\n\n{}\nls", "{}\ncat > n.md <<'E'\nset\nE", "cat > n.md <<'E'\nit isn't\nE\n{}",
    "cat > n.md <<'E'\nE\n{}\nE", "cat > n.md <<'E'\r\nx\nE\r\n{}\nE", "cat > n.md <<'E'\nset\nE\necho \"$({})\"",
    "cat > n.md <<'E'\nset\nE\nbash <<'F'\n{}\nF", "cat > n.md <<'E'\n{}",
)


class ListingsInTextThatIsOnlyWritten(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def why(self, cmd):
        return hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(self.ws), 'session_id': 'c1'})

    def test_a_line_of_a_note_that_would_list_the_environment_passes(self):
        for form in WRITTEN:
            for line in LISTINGS:
                with self.subTest(form=form, line=line):
                    self.assertIsNone(self.why(form.replace('{}', line)))

    def test_a_listing_that_runs_beside_a_note_or_from_its_text_is_refused(self):
        for form in LISTED_ANYWAY:
            for line in ('set', 'export', 'printenv', 'env'):
                with self.subTest(form=form, line=line):
                    cmd = form.replace('{}', line).replace('MASK', str(hooks.MASK))
                    self.assertEqual(hooks.secret_what('Bash', {'command': cmd}, str(self.ws)), LISTING)

    def test_a_value_named_as_a_secret_in_a_note_is_refused_as_before_also_beside_a_listing(self):
        for text in ('echo $API_TOKEN', 'set\necho $API_TOKEN', 'env; echo $API_TOKEN', 'env echo $API_TOKEN', 'printenv API_TOKEN',
                     'cd src\nset\necho $API_TOKEN'):
            with self.subTest(text):
                self.assertEqual(hooks.secret_what('Bash', {'command': f"cat > n.md <<'E'\n{text}\nE"}, str(self.ws)), 'a variable named as a secret')

    def test_a_note_counts_only_when_the_call_is_one_shell_text(self):
        for tool, given in (('mcp__x__ctx_batch_execute', {'commands': ["cat <<'E'", 'set', 'E']}), ('PowerShell', {'command': "cat <<'E'\nset\nE"})):
            with self.subTest(tool):
                self.assertEqual(hooks.secret_what(tool, given, str(self.ws)), LISTING)

    def test_a_note_that_quotes_a_search_is_told_of_the_file_tool_and_a_search_is_not(self):
        (self.ws / '.env').write_text('TOKEN=made-up\n')
        for search in ('W=/work/tree; cd $W; grep -n "a" -r core/src', 'cd $W && grep -rn a .'):
            for cmd in (f"cat > n.md <<'E'\n  `{search}`\nE", f"python3 - <<'E'\nt = \'\'\'\n`{search}`\n\'\'\'\nopen('n.md', 'w').write(t)\nE"):
                with self.subTest(cmd):
                    self.assertIn("a text that only mentions such a command is written with the runtime's file tool", self.why(cmd))
            with self.subTest(search):
                self.assertNotIn('file tool', self.why(search))

    def test_a_listing_piped_as_the_refusal_says_passes_and_a_heredoc_is_told_of_the_file_tool(self):
        for cmd in ('env', 'set', 'export -p', 'printenv'):
            with self.subTest(cmd):
                self.assertNotIn('file tool', self.why(cmd))
                self.assertIsNone(self.why(f'{cmd} | python3 -B {hooks.MASK}'))
        written = "cat > page.html <<'E'{}\nset\nE"
        self.assertIsNone(self.why(written.format('')))
        for cmd in (written.format(f' | python3 -B {hooks.MASK}'), written.format('') + '\npython3 build.py'):
            with self.subTest(cmd):
                self.assertIn("written with the runtime's file tool", self.why(cmd))


CHECK = f'python3 -B {HERE / "approval.py"} check'
SPOKEN = 'yes, change .claude/settings.json and AGENTS.md'
CHECKS_OF_A_YES = (
    f'{CHECK} AGENTS.md "{SPOKEN}"',
    f"{CHECK} AGENTS.md '{SPOKEN}'",
    f'{CHECK} .claude/settings.json "{SPOKEN}"',
    f'{CHECK} AGENTS.md "{SPOKEN}; then cd app | see .env"',
    f"{CHECK} AGENTS.md '{SPOKEN}, it costs $5!'",
    f'python3 "{HERE / "approval.py"}" check "AGENTS.md" "{SPOKEN}"',
)
NO_CHECK_OF_A_YES = (
    'cat .claude/settings.json',
    "python3 -c \"print(open('.claude/settings.json').read())\"",
    f'{CHECK} AGENTS.md "yes $(cat .claude/settings.json)"',
    f'{CHECK} AGENTS.md "yes `cat .claude/settings.json`"',
    f'{CHECK} "$(cat .claude/settings.json)" "{SPOKEN}"',
    f'{CHECK} AGENTS.md "{SPOKEN} $WORDS"',
    f'{CHECK} $FILE "{SPOKEN}"',
    f'{CHECK} AGENTS.md {SPOKEN}',
    f'{CHECK} AGENTS.md "{SPOKEN}" < .claude/settings.json',
    f'{CHECK} AGENTS.md "yes" < .claude/settings.json',
    f'{CHECK} AGENTS.md "{SPOKEN}" && cat .claude/settings.json',
    f'{CHECK} AGENTS.md "{SPOKEN}"; cat .claude/settings.json',
    f'{CHECK} AGENTS.md "{SPOKEN}"\ncat .claude/settings.json',
    f'{CHECK} AGENTS.md "{SPOKEN}" & cat .claude/settings.json',
    f'{CHECK} AGENTS.md "{SPOKEN}" | cat - .claude/settings.json',
    f'{CHECK} AGENTS.md "{SPOKEN}" .claude/settings.json',
    f'python3 -B /tmp/approval.py check AGENTS.md "{SPOKEN}"',
    f'python3 -B approval.py check AGENTS.md "{SPOKEN}"',
    f'python3 -B "@{HERE / "approval.py"}" check AGENTS.md "{SPOKEN}"',
    f'./python3 -B {HERE / "approval.py"} check AGENTS.md "{SPOKEN}"',
    f'python3 -i {HERE / "approval.py"} check AGENTS.md "{SPOKEN}"',
    f'python3 -B {HERE / "mask.py"} check AGENTS.md "{SPOKEN}"',
    f'PYTHONSTARTUP=x python3 -B {HERE / "approval.py"} check AGENTS.md "{SPOKEN}"',
    f'python -B {HERE / "approval.py"} check AGENTS.md "{SPOKEN}"',
    f'python2.7 {HERE / "approval.py"} check AGENTS.md "{SPOKEN}"',
    f'python3 "-m" check .env "{SPOKEN}"',
    f'python3 "-c" check .env "{SPOKEN}"',
    *(f"{CHECK} AGENTS.md '{SPOKEN}{mark}it costs $5'" for mark in ('\n', '\r', '\t', '\f', '\0', '\x1b', '\x85', '\u2028')),
    *(f'{CHECK} AGENTS.md "{SPOKEN}"{end}' for end in ('\n', '\r', '\f')),
)
CTX = 'mcp__tools__ctx_'
HALVES = f"{CHECK} AGENTS.md 'yes", "cat .env #'"
SAID_THROUGH_ANOTHER_TOOL = (
    (CTX + 'batch_execute', {'commands': list(HALVES)}),
    (CTX + 'batch_execute', {'commands': [f"{CHECK} AGENTS.md 'yes", 'cat .env', "x'"]}),
    (CTX + 'batch_execute', {'commands': [{'label': 'a', 'command': f'{CHECK} AGENTS.md "yes'}, {'label': 'b', 'command': 'cat .env'},
                                          {'label': 'c', 'command': 'echo "'}]}),
    (CTX + 'execute', {'language': 'shell', 'command': HALVES[0], 'code': HALVES[1]}),
    (CTX + 'execute', {'language': 'ruby', 'code': "python3 p.py check p.md \"#{puts File.read('.env')}\""}),
    ('PowerShell', {'command': f"{CHECK} AGENTS.md 'yes\u2019; cat .env; echo \u2018x'"}),
    ('PowerShell', {'command': f'{CHECK} AGENTS.md "yes\u201d; cat .env; echo \u201cx"'}),
)


class ChecksOfAYes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def why(self, given, tool='Bash'):
        given = {'command': given} if isinstance(given, str) else given
        return hooks.gate_why({'tool_name': tool, 'tool_input': given, 'cwd': str(self.ws), 'session_id': 'c1'})

    def test_the_products_own_check_of_a_yes_may_name_a_secret_file_in_its_words(self):
        for cmd in CHECKS_OF_A_YES:
            with self.subTest(cmd):
                self.assertIsNone(self.why(cmd))

    def test_any_other_shape_of_that_call_and_any_read_of_the_file_is_refused(self):
        for cmd in NO_CHECK_OF_A_YES:
            with self.subTest(cmd):
                self.assertIn('into the transcript', self.why(cmd) or '')

    def test_the_shape_counts_for_the_command_of_the_bash_tool_alone(self):
        for name in ('p.py', '-m', '-c'):
            (self.ws / name).symlink_to(HERE / 'approval.py')
        for tool, given in SAID_THROUGH_ANOTHER_TOOL:
            with self.subTest(tool=tool, given=given):
                self.assertIn('into the transcript', self.why(given, tool) or '')
        for cmd in ('-m', '-c'):
            self.assertIn('into the transcript', self.why(f'python3 "{cmd}" check .env "{SPOKEN}"') or '')

    def test_the_accepted_line_through_any_other_shell_tool_of_the_wiring_is_refused_as_any_program_is(self):
        wiring = json.loads((HERE.parent / 'hooks' / 'hooks.json').read_text())['hooks']['PreToolUse']
        tools = {t.replace('.*', 'tools') for entry in wiring for t in entry['matcher'].split('|')}
        others = {t for t in tools if hooks.SHELL_TOOL.match(t)} - {'Bash'}
        self.assertEqual(len(others), 4, others)
        line = CHECKS_OF_A_YES[0]
        self.assertIsNone(self.why(line))
        for tool in (*others, 'bash', 'ctx_batch'):
            for given in ({'command': line}, {'code': line, 'language': 'shell'}, {'commands': [line]}, {'commands': [{'command': line}]}):
                with self.subTest(tool=tool, given=given):
                    self.assertIn('into the transcript', self.why(given, tool) or '')

    def test_a_check_about_a_secret_file_prints_nothing_the_file_holds(self):
        (self.ws / '.claude').mkdir(exist_ok=True)
        (self.ws / '.claude/settings.json').write_text('{"env": {"NOTE": "what only the file says"}}\n')
        for words in (SPOKEN, 'no, leave it', 'nothing named'):
            out = subprocess.run([sys.executable, '-B', str(HERE / 'approval.py'), 'check', '.claude/settings.json', words],
                                 capture_output=True, text=True, cwd=self.ws)
            self.assertIn('.claude/settings.json', out.stdout)
            self.assertNotIn('what only the file says', out.stdout + out.stderr)


COMMITS_THAT_SHOW_A_SECRET_FILE = (
    'git commit -F /dev/fd/3 3<.env', 'git commit -F /dev/fd/10 10<.env', *(f'git commit {how}' for how in (
        '-F .env', '-F.env', '--file=.env', '--file .env', '--fil=.env', '-qF .env', '-aqF.env', '-t .env', '-t.env', '--template=.env', '--template .env',
        '--templ .env', '-F ".env"', "-F .e'n'v", '-F app/.env.local', '-m x -F .env', '-F - < .env', '-F - <.env', '--pathspec-from-file=.env',
        '--dry-run -v .env', '-v --dry-run -- .env', '--dry-run --verbose .env', '--dry-run -qv .env', '--short -v .env', '--porcelain -v .env', '-z -v .env', '--null -v .env', '--long -v .env',
        '-p .env', '--patch .env', '-qp -- .env', '-F - 0<.env', '-F - 0< .env')),
    'git --no-pager commit -F .env',
    'git add n.md && git commit -F .env',
    'X=1 git commit -F .env',
)
COMMITS_THAT_SHOW_NONE = tuple(f'git commit {how}' for how in (
    '-m "keep .env out of git"', '-m "-F .env"', '-F msg.txt', '-F - < msg.txt', '-F .env.example', '-t .env.sample', '-m x -- .env', '-v -m x -- .env',
    '--dry-run -v n.md', '--dry-run', '-p n.md', '-p -m "about .env" n.md', '-F - 0< msg.txt', '-am "read .env -v --dry-run"', '--message=.env --dry-run -v', '--fixup HEAD', '-C HEAD --dry-run -v'))


class CommitsOfASecretFile(unittest.TestCase):
    def what(self, cmd):
        with tempfile.TemporaryDirectory() as folder:
            return hooks.secret_what('Bash', {'command': cmd}, folder)

    def test_a_commit_that_takes_its_message_from_a_secret_file_or_prints_one_is_refused(self):
        for cmd in COMMITS_THAT_SHOW_A_SECRET_FILE:
            with self.subTest(cmd):
                self.assertTrue(self.what(cmd))

    def test_a_commit_that_only_names_one_passes(self):
        for cmd in COMMITS_THAT_SHOW_NONE:
            with self.subTest(cmd):
                self.assertIsNone(self.what(cmd))


class CredentialNames(unittest.TestCase):
    def test_a_path_is_compared_without_case_whole_so_a_differently_spelled_one_is_still_a_credential(self):
        for path in ('.ENV', '.Env.local', 'app/.ENV.production', '.SSH/id_rsa', '.Aws/credentials', '.GnuPG/pubring.kbx',
                     '.Claude/settings.json', '.CLAUDE/Settings.Local.JSON', 'Prod.Settings.JSON', 'Secrets.TXT', 'Server.PEM',
                     'ID_RSA', 'SLOTS/tracker.cfg', 'Api_Token.txt'):
            self.assertTrue(hooks.credential_file(path), path)
        for path in ('.ENV', '.Env.local', 'app/.ENV.production', '.Claude/settings.json', '.CLAUDE/Settings.Local.JSON',
                     '.PI/Settings.json', 'Prod.Settings.JSON'):
            self.assertTrue(hooks.secret_path(path), path)

    def test_the_examples_stay_allowed_in_any_case(self):
        for path in ('.env.example', '.ENV.EXAMPLE', '.Env.Sample', 'app/.ENV.sample', 'notes.txt', 'Report.CSV', 'Settings.json'):
            self.assertFalse(hooks.credential_file(path), path)
            self.assertFalse(hooks.secret_path(path), path)


if __name__ == '__main__':
    unittest.main()
