#!/usr/bin/env python3
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import hooks  # noqa: E402
import shellread  # noqa: E402
from test_approval import Case  # noqa: E402

SEARCH = 'grep -rn total --include=*.py .'
SEARCHES_PASS = (
    SEARCH,
    f'{SEARCH} | head',
    f'{SEARCH} | cut -c1-160',
    f"{SEARCH} | cut -d: -f1,2 | sort | uniq -c",
    f"{SEARCH} 2>/dev/null | cut -d ':' -f 1- | head -5",
    f'{SEARCH} | grep -v test',
    f"{SEARCH} | grep -v 'a test' | grep -iE \"b|c\" | cut -c 1-80",
    f'echo results; {SEARCH}',
    f"echo 'the results:' && {SEARCH} | cut -c1-160",
    f'echo "one two"\n{SEARCH}',
    f'{SEARCH}; echo done',
    f'{SEARCH} || echo "none found"',
    f'echo results; cd web && {SEARCH}',
    r"git grep 'process\.env' -- web/src",
    r'git grep -n "process\.env" -- web/src | head',
    r"git grep 'process[.]env' -- web/src",
    r"grep -rn 'process\.env' web/src",
    r"grep -rn 'process\.env' --include=*.py . | cut -c1-160",
)
SEARCHES_REFUSED = (
    'grep -rn total .',
    'grep -rn total . | cut -c1-160',
    'grep -rn total . | grep -v test',
    'echo results; grep -rn total .',
    "grep -rn total --include='*' . | cut -c1-160",
    'grep -rn total --include=.env* . | grep -v test',
    'echo results; grep -rn total --include=.en? .',
    f'{SEARCH} | cut -c1-160 .env',
    f'{SEARCH} | cut -c1-160 < .env',
    f'{SEARCH} | cut -c1-160 note',
    f'{SEARCH} | cut -c1-160; cat .env',
    f'{SEARCH} | cut -c1-160 && grep -rn total .',
    f'{SEARCH} | cut -c1-160 | xargs cat .env',
    f'{SEARCH} | cut -c1-160 | tail .env',
    f'{SEARCH} | cut $OPTS',
    f'{SEARCH} | grep -v test .env',
    f'{SEARCH} | grep -v test note',
    f'{SEARCH} | grep -v test .',
    f'{SEARCH} | grep -f .env',
    f'{SEARCH} | grep -f note',
    f'{SEARCH} | grep -rv test',
    f'{SEARCH} | grep -e test .env',
    f'{SEARCH} | grep -v "$P"',
    f'{SEARCH} | rg total',
    f'{SEARCH}; {SEARCH}',
    f'{SEARCH} | grep -v test; grep -rn total .',
    f'echo $(cat .env); {SEARCH}',
    f'echo `cat .env`; {SEARCH}',
    f'echo "$(cat .env)"; {SEARCH}',
    f'echo $API_TOKEN; {SEARCH}',
    f'echo results > note; {SEARCH}',
    f'echo results | {SEARCH}',
    f'echo results; cat .env; {SEARCH}',
    f'{SEARCH}; echo "$(cat .env)"',
    f'{SEARCH}; echo done; cat .env',
    r"git grep '\.env' -- web/src",
    r"git grep 'a/\.env' -- web/src",
    r"git grep 'process\.env' -- .env",
    r"git grep 'process\.env' .env",
    r"git grep 'process\.env' $(cat .env)",
    r"git grep 'process\.env|.env' -- web/src",
    r"git grep 'process\.env'; cat .env",
    r"git grep 'process\.env' < .env",
    r"git grep -f .env 'process\.env'",
    r"grep -n 'process\.env' .env",
    r"grep -n 'process\.env' web/.env",
    r"grep -rn 'process\.env' .",
    r'cat web/\.env',
    *(rf"{g} 'process\.env' {p}" for g in ('grep -n', 'git grep -n') for p in ('.en?', '.e*', '.en{v,x}', '.[e]nv', '~/x', '$F', '"$F"', r'web\.env', "'.e*'", '-- .e*')),
    r'cat \.env',
)


class OrdinarySearches(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.ws = testenv.workspace(Path(cls.tmp.name).resolve() / 'w')
        (cls.ws / 'web/src').mkdir(parents=True)
        (cls.ws / 'web/src/a.py').write_text('total = process.env\n')
        for f in ('.env', 'web/.env'):
            (cls.ws / f).write_text('PORT=1\n')
        (cls.ws / 'note').symlink_to('.env')

    def what(self, cmd):
        return hooks.secret_what('Bash', {'command': cmd}, str(self.ws))

    def why(self, cmd):
        return hooks.secret_why({'tool_name': 'Bash', 'tool_input': {'command': cmd}}, str(self.ws))

    def test_a_search_that_reaches_a_secret_file_stays_refused(self):
        for cmd in SEARCHES_REFUSED:
            with self.subTest(cmd):
                self.assertTrue(self.what(cmd))

    def test_a_search_that_reaches_none_runs_in_the_forms_people_write(self):
        for cmd in SEARCHES_PASS:
            with self.subTest(cmd):
                self.assertIsNone(self.what(cmd))

    def test_a_refused_search_with_an_include_says_when_one_counts(self):
        for cmd in (f'{SEARCH} | sed p', f'cd web && cd src && {SEARCH} ../..', f'{SEARCH} & echo a', f'{SEARCH}; grep -rn total .'):
            with self.subTest(cmd):
                self.assertIn(hooks.INCLUDE_COUNTS, self.why(cmd))
        self.assertNotIn('--include', self.why('grep -rn total .'))

    def test_a_long_line_is_judged_as_fast_as_before(self):
        for cmd in ('echo ' + 'a ' * 100000 + f'; {SEARCH}', 'echo a; ' * 25000 + SEARCH, SEARCH + ' | cut -c1-9' * 15000, SEARCH + ' | grep -v a' * 15000,
                    "git grep '" + r'a\.env' * 30000 + "'", 'echo a;' * 28000 + 'x'):
            with self.subTest(cmd[:40]):
                began = time.process_time()
                self.what(cmd)
                self.assertLess(time.process_time() - began, 4)



def script(body, program="python3 - <<'E'", end='\nE'):
    return f'{program}\n{body}{end}'


class ScriptsThatNameAControlFile(Case):
    NOTE = 'write that text with the file tool'
    OPENS_AN_ARGUMENT = "import sys\nopen(sys.argv[1], 'w').write('x')"
    ONE = 'change that one with the file tool'
    COMPARES = "import json\np = '.mcp.json'\nd = json.load(open(p))\nif d['run'] == '.claude/hooks/x.py':\n    d['run'] = ''\nopen(p, 'w').write(json.dumps(d))"

    def test_a_script_whose_text_names_a_control_file_stays_refused_and_is_told_of_the_file_tool(self):
        for name, label in (('workspace.yaml', 'workspace.yaml'), ('constitution.md', 'constitution.md'), ('AGENTS.md', 'AGENTS.md'), ('slots/tracker', 'slots/tracker'),
                            ('.claude/hooks/x.py', '.claude/hooks/x.py'), ('.claude/skills/tidy-up/SKILL.md', 'skills/tidy-up')):
            body = f"open('sessions/refund-letter/session.md', 'a').write('see {name} for it\\n')"
            for cmd in (script(body), f'python3 -c "{body}"'):
                with self.subTest(cmd):
                    said = self.bash(cmd) or 'passed'
                    self.assertIn(f'{label} is a control file', said)
                    self.assertIn(self.NOTE, said)
                    self.assertIsNone(self.bash(cmd, ('human', f'Approved {label}')))

    def test_a_real_write_keeps_the_refusal_it_had(self):
        for cmd in (script("open('workspace.yaml', 'a').write('x')"), script("p = 'workspace.yaml'\nopen(p, 'w').write('x')"), 'echo x >> workspace.yaml',
                    script("open('n.md', 'a').write('see workspace.yaml for it')") + '\necho x >> workspace.yaml', "sed -i '' s/a/b/ workspace.yaml", 'rm workspace.yaml',
                    script("open('n.md', 'a').write('see workspace.yaml for it')") + '\nrm workspace.yaml'):
            with self.subTest(cmd):
                said = self.bash(cmd) or 'passed'
                self.assertIn('workspace.yaml is a control file', said)
                self.assertNotIn(self.NOTE, said)

    def test_a_name_beside_the_script_keeps_the_refusal_it_had(self):
        note = "open('n.md', 'w').write('see workspace.yaml for it')"
        for cmd in (script(self.OPENS_AN_ARGUMENT, "python3 - workspace.yaml <<'E'"), f'python3 -c "{self.OPENS_AN_ARGUMENT}" workspace.yaml',
                    'cat workspace.yaml | python3 -c "import sys; open(\'n.md\', \'w\').write(sys.stdin.read())"', script(note) + '\ncat workspace.yaml',
                    f'F=workspace.yaml python3 -c "{note}"', script(note) + '\nls\nE', 'cat workspace.yaml; ' + script(note), script(note, "cat workspace.yaml | python3 - <<'E'")):
            with self.subTest(cmd):
                said = self.bash(cmd) or 'passed'
                self.assertIn('workspace.yaml is a control file', said)
                self.assertNotIn(self.NOTE, said)

    def test_a_long_script_costs_no_more_and_goes_without_the_sentence(self):
        names = ' '.join(f'.claude/skills/s-{i}/x' for i in range(7000))
        began = time.process_time()
        said = self.bash(script(f"open('n.md', 'a').write('{names}')"))
        self.assertIn('more than one control file', said)
        self.assertNotIn(self.ONE, said)
        self.assertLess(time.process_time() - began, 4)

    def test_the_time_grows_with_the_length_and_not_with_its_square(self):
        calls = [f'{start}{sign * 200000}{end}' for sign in (' ', '"', "'", '-', '\\', '\n', '\t', "''", ' -', " '") for start, end in (
            ('python3', 'x > workspace.yaml'), ('python3 -c ', ' > workspace.yaml'), ("python3 - <<'E'\n", '\nE > workspace.yaml'), ("git commit -m 'cp'", ' telemetry/events/s-1.jsonl'),
            ('git commit', " -m 'cp' telemetry/events/s-1.jsonl"), (f'{SEARCH} | cut', ' x'), (f'{SEARCH} | grep', ' $'), ('echo', f' $; {SEARCH}'), ("git grep 'a\\.env'", ' $'))]
        reads = (hooks.one_script, shellread.messages_apart, hooks.without_words_searched_for, hooks.ONE_SEARCH.fullmatch)
        for call in calls:
            for read in reads:
                with self.subTest(call[:40], end=call[-30:], read=getattr(read, '__name__', read)):
                    began = time.process_time()
                    read(call)
                    self.assertLess(time.process_time() - began, 1)
        began = time.process_time()
        self.assertIn('workspace.yaml is a control file', self.bash(calls[0]))
        self.assertLess(time.process_time() - began, 4)

    def test_a_script_that_only_compares_a_value_with_a_second_control_file_is_told_the_way(self):
        said = self.bash(script(self.COMPARES), ('human', 'Approved .mcp.json')) or 'passed'
        self.assertIn('more than one control file (.claude/hooks/x.py, .mcp.json)', said)
        self.assertIn(self.ONE, said)

    def test_commands_that_write_two_control_files_keep_the_plain_refusal(self):
        for cmd in ('echo x > workspace.yaml; echo x > constitution.md', 'cp a.md workspace.yaml && cp b.md constitution.md'):
            with self.subTest(cmd):
                said = self.bash(cmd) or 'passed'
                self.assertIn('more than one control file', said)
                self.assertNotIn(self.ONE, said)



class TheLedgerInACommit(Case):
    L = 'telemetry/events/s-1.jsonl'
    FILES = f'sessions/s/session.md {L}'
    WRITING = ('install', 'cp', 'tee', 'mv', 'ln', 'dd', 'rsync', 'truncate')

    def said(self, cmd):
        return hooks.ledger_why(self.ws, cmd, None, one=True)

    def test_a_writing_word_in_the_quoted_message_does_not_make_the_commit_a_write(self):
        for word in self.WRITING:
            for cmd in (f"git commit -q -m 's: main {word} moved' -- {self.FILES}", f'git commit -m "s: {word} moved" -- {self.L}',
                        f"cd sub\ngit commit -q -m 's: main {word} on 0.20.1' -- {self.FILES}; python3 core/scripts/sync.py . 2>&1 | tail -1",
                        f"cd 'a b' && git add {self.L} && git commit -am 's: {word}; it is #3' -m 'more {word}' -- {self.FILES}",
                        f"git commit -m 'a {word} b' -- {self.L}; git commit --message='c {word} d' -- {self.L}",
                        f'git commit -m "it\'s {word} time" -- {self.L} && git status'):
                with self.subTest(cmd):
                    self.assertIsNone(self.said(cmd))
        self.assertIsNone(self.bash(f"git commit -q -m 's: main install moved' -- {self.FILES}"))

    def test_what_is_more_than_a_plain_message_stays_refused(self):
        L, q = self.L, "git commit -m 'cp moved'"
        for cmd in (f'git commit -m "s: $(cp a b) moved" -- {L}', f'git commit -m "s: `cp a b` moved" -- {L}', f'git commit -m "s: cp $X" -- {L}',
                    f"git commit -m 's' -- {L}; cp a {L}", f"cp a {L}; {q} -- {L}", f"{q} -- {L} && echo x >> {L}", f"{q} -- {L} | tee {L}",
                    f"cp 'git commit -m' {L}", f"cp git commit -m 'x' {L}", f"cp a \\\ngit commit -m 'x' {L}", f"{q} -- a && install a {L}",
                    f"git -c alias.commit='!cp a' commit -m 'cp x' {L}", f"git -c alias.x='!cp' x -m 'install a' {L}", f"alias git='cp a'\n{q} {L}",
                    f"git() {{ cp a \"$4\"; }}; {q} {L}", f"PATH=.:$PATH {q} -- {L}", f"env {q} -- {L}", f"X=1 {q} -- {L}", f"export PATH=.; {q} -- {L}",
                    f"tool -m 'cp moved' -- {L}", f"git tag -m 'cp moved' {L}", f"git x -m 'cp moved' -- {L}", f"install -m 'cp moved' {L}", f"sudo cp -m 'x' a {L}",
                    f"git commit -m 's: cp moved -- {L}", f'git commit -m "s: cp moved -- {L}', f"git commit -m 's: 'cp moved' x' -- {L}", f"git commit -m 'it's cp moved' -- {L}",
                    f"git commit -m cp -- {L}", f"git commit -m $'cp moved' -- {L}", f"git commit -m 'a'cp -- {L}", f"git commit -m 'cp 'moved {L}", f"echo \"it's\" # '\n{q} -- {L}",
                    f"git commit -m 's: cp a {L}'", f"git commit -m 'x; cp a {L}' | sh", f"{q} -- {L} | sh", f"{q} -- {L}; git log -1 --format=%s | xargs cp a",
                    f"{q} -- {L}; eval \"$(git log -1 --format=%B)\"", f"bash -c \"{q} -- {L}\"", f"cat <<'E'\n{q} -- {L}\nE", f"{q} -- {L}; bash x.sh"):
            with self.subTest(cmd):
                self.assertIn('written only by event.py', self.bash(cmd) or 'passed')


    def test_only_one_command_of_the_bash_tool_in_plain_ascii_is_read_that_way(self):
        plain, curly = f"git commit -m 'cp moved' -- {self.L}", f"git commit -m 'x\u2019; cp \u2018a' {self.L}"
        refused = [(tool, {'commands': batch}) for tool in ('Bash', 'mcp__x__ctx_batch_execute') for batch in (
            ["git commit -m ' ", f"tee ' ' {self.L} <a"], ["git commit -m '", f"cp -S' ' a {self.L}"], ["cd '", "x '", "git commit -m '", f"tee ' ' {self.L} <a"], [plain])]
        refused += [('mcp__x__ctx_execute', {'language': 'shell', 'code': plain}), ('PowerShell', {'command': plain}), ('PowerShell', {'command': curly}), ('Bash', {'command': curly}),
                    ('Bash', {'command': "git commit -m '", 'code': f"tee ' ' {self.L}"}), ('Bash', {'command': f"git commit -m 'cp\u00a0moved' -- {self.L}"}),
                    ('Bash', {'command': f"git commit -m 'cp moved\r' -- {self.L}"})]
        for tool, given in refused:
            with self.subTest(tool, given=given):
                self.assertIn('written only by event.py', self.gate(tool, given) or 'passed')
        self.assertIsNone(self.gate('Bash', {'command': plain, 'description': 'Commit the record', 'timeout': 5000}))

    def test_a_text_read_a_second_way_is_not_the_command_the_shell_gets(self):
        again = hooks.misread_calls({'tool_name': 'Bash', 'tool_input': {'command': f"echo hi # it's\ngit commit -m 'cp moved' -- {self.L}"}})
        self.assertTrue(again)
        for call in again:
            self.assertFalse(hooks.one_command(call['tool_name'], call['tool_input']))


class AYesThatNamesAPath(Case):
    SETTINGS = '.claude/settings.json'
    SHORT = 'ask for the line "Approved {}"'

    def test_the_full_path_of_the_workspaces_own_file_opens_it(self):
        for rel in ('workspace.yaml', self.SETTINGS, 'constitution.md'):
            for said in (f'yes, change {self.ws}/{rel}', f'yes to change {self.ws}/{rel}', f'Approved {self.ws}/{rel}'):
                with self.subTest(said):
                    self.assertIsNone(self.bash(f'echo x >> {rel}', ('human', said)))

    def test_a_path_to_another_file_opens_nothing_and_the_refusal_names_the_short_form(self):
        (self.ws / 'to-code').symlink_to(self.ws.parent)
        for rel in ('workspace.yaml', self.SETTINGS):
            for path in (f'/srv/team/{rel}', f'{self.ws}-2/{rel}', f'~/{rel}', f'../{rel}', f'{self.ws}/../{rel}', f'code/app/{rel}', f'{self.ws}/to-code/{rel}'):
                for said in (f'yes, change {path}', f'Approved {path}'):
                    with self.subTest(said):
                        why = self.bash(f'echo x >> {rel}', ('human', said)) or 'opened'
                        self.assertIn('needs a yes', why)
                        self.assertIn(self.SHORT.format(rel), why)

    def test_a_yes_for_the_persons_own_settings_file_is_given_by_its_short_name(self):
        write = 'echo x >> ~/.claude/settings.json'
        for path in ('~/.claude/settings.json', os.path.expanduser('~/.claude/settings.json')):
            self.assertIn(self.SHORT.format(self.SETTINGS), self.bash(write, ('human', f'yes, change {path}')) or 'opened')
        self.assertIsNone(self.bash(write, ('human', f'Approved {self.SETTINGS}')))

    def test_the_short_form_is_named_only_after_a_yes_that_gave_another_path(self):
        for said in ((), (('human', 'carry on'),), (('human', 'No, not /srv/team/workspace.yaml'),), (('human', 'the file /srv/team/workspace.yaml is old'),)):
            with self.subTest(said):
                self.assertNotIn(self.SHORT.format('workspace.yaml'), self.bash('echo x >> workspace.yaml', *said) or 'opened')

    def test_a_yes_with_no_path_to_another_file_gets_the_refusal_it_had(self):
        for key, rel, said in (('slots/', 'slots/x', 'ok/approved: slots/'), ('workspace.yaml', 'workspace.yaml', 'yes/ok, change workspace.yaml'),
                               ('workspace.yaml', 'workspace.yaml', f'ok/approved: {self.ws}/workspace.yaml')):
            with self.subTest(said):
                why = self.bash(f'echo x >> {rel}', ('human', said)) or 'opened'
                self.assertIn('needs a yes', why)
                self.assertNotIn(self.SHORT.format(key), why)

    def test_a_later_no_is_still_the_reason_given(self):
        why = self.bash('echo x >> workspace.yaml', ('human', 'yes, change /srv/team/workspace.yaml'), ('human', 'No, do not change workspace.yaml'))
        self.assertIn('is a no', why)
        self.assertNotIn(self.SHORT.format('workspace.yaml'), why)

    def test_the_preview_says_the_same(self):
        code, said = approval.check('workspace.yaml', 'yes, change /srv/team/workspace.yaml')
        self.assertEqual(code, 1)
        self.assertIn("by a path that is not this workspace's own", said)
        self.assertNotIn("by a path that is not this workspace's own", approval.check('workspace.yaml', 'the file workspace.yaml is old')[1])



class TheBriefOfAWorker(unittest.TestCase):
    def test_it_says_what_the_sandbox_keeps_a_check_from(self):
        brief = ' '.join((HERE.parent.parent / 'modules/mode-run/templates/brief.md').read_text(encoding='utf-8').split())
        for words in ('write each output to a file of its own', '`diff <(a) <(b)` fails in the sandbox with `/dev/fd: Operation not permitted`',
                      "never throw away a command's error text (`2>/dev/null`): a refusal then looks like an empty answer"):
            self.assertIn(words, brief)


if __name__ == '__main__':
    unittest.main()
