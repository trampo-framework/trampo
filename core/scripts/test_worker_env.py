#!/usr/bin/env python3
"""The credentials a worker's commands start without: a fixed list, what a team adds to it, and no name Trampo itself reads."""
import ast
import contextlib
import io
import random
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import common  # noqa: E402
import reader  # noqa: E402
import run  # noqa: E402
from test_run import BRIEF, DispatchWorld  # noqa: E402
from test_secretsandbox import Case  # noqa: E402

# names Trampo reads that a team may still take from a worker's commands, and why nothing there needs them
FREE = {
    'chain_mark()': "not one name: set and read inside one run of git's hooks",
    'WATCH_CHANGE_HOME': 'a landed change is watched by the session that landed it, never by a worker',
    'CDPATH': 'the secret-read check only refuses more when it is set',
    'GREP_OPTIONS': 'the secret-read check only refuses more when it is set',
    'DENY_TERMS': "a list of a team's private words, read by the product's own scan only",
}
# a call handed the whole environment that reads names from it: read_only_git reads only git's own, which it sets itself
READS_WHOLE = {'read_only_git'}


def product(*suffixes):
    files = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '--cached', '--others', '--exclude-standard', 'core', 'modules', 'scripts'],
                           capture_output=True, text=True, check=True).stdout.splitlines()
    return [ROOT / f for f in files if f.endswith(suffixes) and not re.match(r'test|.*\.test\.', Path(f).name) and (ROOT / f).is_file()]


def is_environ(node):
    return isinstance(node, ast.Attribute) and node.attr == 'environ' or isinstance(node, ast.Name) and node.id == 'environ'


def file_constants(path):
    """The file's top-level names and what each is set to."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    taken = {a.asname or a.name: ast.Attribute(ast.Name(n.module), a.name)
             for n in tree.body if isinstance(n, ast.ImportFrom) for a in n.names}
    return {**taken, **{n.targets[0].id: n.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}}


class Reads(ast.NodeVisitor):
    """The names one file reads from the environment, and the reads whose name cannot be told."""

    def __init__(self, path):
        self.path, self.constants, self.names, self.unknown, self.loops = path, file_constants(path), set(), [], []
        tree = ast.parse(path.read_text(encoding='utf-8'))
        self.modules = {a.asname: a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.asname}
        self.visit(tree)

    def value(self, node, constants):
        if isinstance(node, ast.Constant):
            return (node.value,)
        if isinstance(node, (ast.Tuple, ast.List)):
            return tuple(v for e in node.elts for v in self.value(e, constants))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'chain_mark':
            return ('chain_mark()',)
        if isinstance(node, ast.Name):
            over = next((loop[node.id] for loop in reversed(self.loops) if node.id in loop), None)
            return self.value(over or constants[node.id], constants)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            there = file_constants(HERE / f'{self.modules.get(node.value.id, node.value.id)}.py')
            return self.value(there[node.attr], there)
        raise LookupError

    def read(self, key):
        try:
            found = self.value(key, self.constants)
        except (LookupError, OSError):
            found = (None,)
        if all(isinstance(n, str) for n in found):
            self.names.update(found)
        else:
            self.unknown.append(f'{self.path.name}:{key.lineno}')

    def looped(self, node, loops):
        self.loops.append({g.target.id: g.iter for g in loops if isinstance(g.target, ast.Name)})
        self.generic_visit(node)
        self.loops.pop()

    def visit_For(self, node):
        self.looped(node, [node])

    def visit_ListComp(self, node):
        self.looped(node, node.generators)

    visit_SetComp = visit_GeneratorExp = visit_DictComp = visit_ListComp

    def visit_Subscript(self, node):
        if is_environ(node.value) and isinstance(node.ctx, ast.Load):
            self.read(node.slice)
        self.generic_visit(node)

    def visit_Compare(self, node):
        if any(is_environ(c) for c in node.comparators):
            self.read(node.left)
        self.generic_visit(node)

    def visit_Call(self, node):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
        if name == 'getenv' or name in ('get', 'pop', 'setdefault') and is_environ(getattr(node.func, 'value', None)):
            self.read(node.args[0])
        elif any(is_environ(a) for a in node.args) and name not in READS_WHOLE:
            self.unknown.append(f'{self.path.name}:{node.lineno}')
        self.generic_visit(node)


def shell_reads(text):
    text = re.sub(r'(?m)^\s*#.*$', '', text)
    own = set(re.findall(r'(?:\b|\\n)([A-Z][A-Z0-9_]+)=', re.sub(r'"?\$\{([A-Z][A-Z0-9_]+):?=[^}]*\}', '', text)))
    return {n for n in re.findall(r'\$\{?([A-Z][A-Z0-9_]+)', text) if n not in own} - {'BASH_REMATCH', 'BASH_SOURCE'}


class EveryNameRead(unittest.TestCase):
    def test_no_name_trampo_reads_is_taken_from_a_workers_commands(self):
        read, unknown = {}, []
        for f in product('.py'):
            found = Reads(f)
            unknown += found.unknown
            for n in found.names:
                read.setdefault(n, f.name)
        for f in product('.sh', 'hooks.json'):
            for n in shell_reads(f.read_text(encoding='utf-8')):
                read.setdefault(n, f.name)
        self.assertEqual(unknown, [], 'a read of the environment whose name this test cannot tell')
        self.assertIn('XDG_CONFIG_HOME', read)
        self.assertEqual(set(read) & set(common.DENIED_ENV), set())
        self.assertEqual({n: f for n, f in read.items() if n not in FREE and not run.denied_env({'denied_env': [n]})[1]}, {},
                         'a team could take this from a worker, whose Trampo commands read it: add it to run.WORKER_NEEDS')

    def test_a_new_read_in_any_form_is_seen(self):
        code = Path(testenv.ROOT) / 'sample_reads.py'
        code.write_text("import os\nfrom os import environ\nA = ('T_ONE', 'T_TWO')\nos.getenv('T_THREE')\nos.environ['T_FOUR']\n"
                        "'T_FIVE' in os.environ\nenviron.get('T_SIX')\n[os.environ.get(v) for v in A]\ndef f(k): return os.environ.get(k)\n"
                        "def g(e): return e['T_SEVEN']\ng(os.environ)\ndef h():\n    import run as r\n    os.environ.get(r.WORKER_ENV)\n")
        found = Reads(code)
        self.assertEqual(found.names, {'T_ONE', 'T_TWO', 'T_THREE', 'T_FOUR', 'T_FIVE', 'T_SIX', 'TRAMPO_WORKER'})
        self.assertEqual(found.unknown, ['sample_reads.py:9', 'sample_reads.py:11'])
        self.assertEqual(shell_reads('H="${T_HOME:-x}"\nT_OWN=1; echo "$T_OWN $T_READ"\n# $T_NOTE'), {'T_HOME', 'T_READ'})


class Denied(Case):
    def team(self, *lines):
        f = self.ws / 'workspace.yaml'
        f.write_text(f.read_text() + 'run:\n' + ''.join(f'  {line}\n' for line in lines))

    def names(self, out):
        entries = out['sandbox']['credentials']['envVars']
        self.assertEqual({e['mode'] for e in entries}, {'deny'})
        return [e['name'] for e in entries]

    def test_a_worker_and_a_read_worker_are_denied_the_fixed_list(self):
        for out in (run.settings(self.ws, 'W-1', self.tree), reader.settings(self.ws, self.ws / 'sessions/R-1')):
            self.assertEqual(self.names(out), list(common.DENIED_ENV))
        self.assertIn('SSH_AUTH_SOCK', common.DENIED_ENV)

    def test_a_team_adds_names_to_both(self):
        self.team('denied_env:', '  - TEAM_VAULT_PIN', '  - SSH_AUTH_SOCK')
        for out in (run.settings(self.ws, 'W-1', self.tree), reader.settings(self.ws, self.ws / 'sessions/R-1')):
            self.assertEqual(self.names(out), [*common.DENIED_ENV, 'TEAM_VAULT_PIN'])

    def test_a_credential_the_team_gives_its_workers_is_not_taken_back(self):
        name = common.DENIED_ENV[0]
        self.team('credential_env:', f'  - {name}=for-the-test-account')
        out = run.settings(self.ws, 'W-1', self.tree)
        self.assertNotIn(name, self.names(out))
        self.assertEqual(out['env'][name], 'for-the-test-account')
        self.assertIn(name, self.names(reader.settings(self.ws, self.ws / 'sessions/R-1')))

    def test_the_settings_do_not_change_with_the_session_that_builds_them(self):
        first = run.settings(self.ws, 'W-1', self.tree)
        with mock.patch.dict(run.os.environ, {common.DENIED_ENV[0]: 'held', 'ANOTHER_TOKEN': 'held'}):
            self.assertEqual(run.settings(self.ws, 'W-1', self.tree), first)

    def test_a_name_that_starts_no_worker(self):
        for name, said in (('TEAM-PIN', 'not a variable name'), ('A=b', 'not a variable name'), ('2PIN', 'not a variable name'),
                           ('PINÉ', 'not a variable name'), ('PATH', 'needs'), ('HOME', 'needs'), ('TRAMPO_WORKER', 'needs'),
                           ('XDG_CONFIG_HOME', 'needs'), ('CLAUDE_CONFIG_DIR', 'needs'), ('PIP_CACHE_DIR', 'needs'),
                           ('CLAUDE_CODE_MESSAGING_TOKEN', 'needs'), ('CLOUD_PROFILE', 'credential_env')):
            cfg = {'denied_env': [name], 'credential_env': ['CLOUD_PROFILE=test'], 'probe_must_pass': ['true'], 'probe_must_fail': ['false']}
            self.assertIn(said, ' '.join(run.team_problems(cfg)), name)
            self.assertEqual(run.denied_env(cfg)[0], list(common.DENIED_ENV), name)
        self.assertEqual(run.team_problems({'denied_env': ['TEAM_VAULT_PIN']}), [])
        self.assertIn('run: denied_env is not a list', ' '.join(run.team_problems({'denied_env': 'TEAM_VAULT_PIN'})))

    def test_a_credential_named_like_the_runtimes_or_trampos_own_can_be_denied(self):
        for name in ('CLAUDE_CODE_OAUTH_REFRESH_TOKEN', 'CLAUDE_API_KEY', 'CLAUDE_OTHER_TOKEN', 'TRAMPO_DEPLOY_TOKEN', 'XDG_VAULT_KEY'):
            names, bad = run.denied_env({'denied_env': [name]})
            self.assertEqual((name in names, bad), (True, []), name)
        self.assertLessEqual({'CLAUDE_CODE_OAUTH_REFRESH_TOKEN', 'CLAUDE_API_KEY'}, set(common.DENIED_ENV))

    def test_no_name_the_settings_themselves_set_can_be_denied(self):
        worker = run.settings(self.ws, 'W-1', self.tree, ports=(20000, 20009), git=('/g/one', '/g/two'))['env']
        read = reader.settings(self.ws, self.ws / 'sessions/R-1')['env']
        self.assertLessEqual({'TRAMPO_PORTS', 'XDG_CACHE_HOME', 'PIP_CACHE_DIR'}, set(worker))
        self.assertIn('GIT_CONFIG_KEY_0', read)
        for name in {*worker, *read}:
            names, bad = run.denied_env({'denied_env': [name]})
            self.assertEqual((name in names, len(bad)), (False, 1), name)

    def test_an_entry_that_is_no_name_is_told_by_its_list_and_position_and_never_shown(self):
        held = 'FAKE' + 'VALUE'
        both = (f'fk-{held}', f'fk/{held}==', 86420975, f'TEAM-TOKEN={held}', f'TEAM_TOKEN: {held}', f'TEAM_TOKEN {held}', f'"{held}',
                f'{held}\nMORE', [held], {'TEAM_TOKEN': held}, f'\u00e9{held}', f'{held}\u00e9=x', '')
        for key, good, entries in (('denied_env', 'TEAM_VAULT_PIN', (*both, f'TEAM_TOKEN={held}')),
                                   ('credential_env', 'CLOUD_PROFILE=test', (*both, held, None))):
            for entry in entries:
                with self.subTest(key=key, entry=entry):
                    said = run.team_problems({key: [good, entry], 'probe_must_pass': ['true'], 'probe_must_fail': ['false']})
                    self.assertEqual(len(said), 1)
                    self.assertTrue(said[0].startswith(f'run: {key}, entry 2, is not '), said)
                    for part in (held, 'TEAM', 'fk', '86420975', '\u00e9', 'MORE'):
                        self.assertNotIn(part, said[0])
        self.assertNotIn(held, ' '.join(run.team_problems({'denied_env': f'TEAM_TOKEN={held}'})))

    def test_a_valid_name_refused_for_another_reason_is_shown(self):
        self.assertIn('run: denied_env, entry 1, lists PATH, which a worker needs', ' '.join(run.team_problems({'denied_env': ['PATH']})))


class OnePattern(unittest.TestCase):
    def test_the_tests_start_without_every_name_dispatch_would_warn_of(self):
        held = {'TEAM_PAT': 'v', 'TEAM_TOKENS': 'v', 'TEAM_SECRETS': 'v', 'TEAM_KEYS': 'v', 'DB_PASS': 'v', 'TEAM_PASSPHRASE': 'v'}
        left = subprocess.run([sys.executable, '-B', '-c', 'import os, testenv; print(*sorted(os.environ))'], cwd=HERE,
                              env={**run.os.environ, **held, 'KEYBOARD': 'v'}, capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(set(left) & {*held, 'KEYBOARD'}, {'KEYBOARD'})


class Warned(DispatchWorld):
    HELD = {'TEAM_DEPLOY_TOKEN': 'v-one', 'team_db_password': 'v-two', 'VENDOR_API_KEY': 'v-three', 'PORTAL_SESSION': 'v-four',
            'DB_PASS': 'v-five', 'CLAUDE_OTHER_TOKEN': 'v-six', 'TRAMPO_DEPLOY_TOKEN': 'v-seven',
            'CLAUDE_CODE_ATTENDED_SESSION': 'v-eight', 'CLAUDE_CODE_SESSION_TOKEN': 'v-nine'}
    QUIET = {'GITHUB_TOKEN': 'v-fixed', 'TEAM_VAULT_SECRET': 'v-listed', 'CLOUD_KEY': 'v-given', 'CLAUDE_CODE_SESSION_ID': 'v-runtime',
             'TRAMPO_SESSION_ID': 'v-trampo', 'GIT_CONFIG_KEY_7': 'v-git', 'TERM_SESSION_ID': 'v-terminal', 'KEYBOARD': 'v-word',
             'MONKEY_NAME': 'v-word', 'TOKENIZERS_PARALLELISM': 'v-word', 'PWD': '/v-folder', 'BAD-NAME_TOKEN': 'v-shape', 'BYPASS_CACHE': 'v-word',
             'CLAUDE_CODE_MESSAGING_TOKEN': 'v-inbox', 'CLAUDE_CODE_CHILD_SESSION': 'v-child', 'CLAUDE_CODE_MAX_OUTPUT_TOKENS': 'v-limit',
             'CLAUDE_CODE_REMOTE_SESSION_ID': 'v-remote', 'CLAUDE_CODE_SESSION_ATTENDED': 'v-flag', 'MAX_THINKING_TOKENS': 'v-limit'}

    def setUp(self):
        super().setUp()
        self.ready()
        self.probes(must_fail='production', env='CLOUD_PROFILE=worker-test')
        f = self.ws / 'workspace.yaml'
        f.write_text(f.read_text().replace('    - CLOUD_PROFILE=worker-test\n', '    - CLOUD_PROFILE=worker-test\n    - CLOUD_KEY=for-the-test-account\n')
                     + '  denied_env:\n    - TEAM_VAULT_SECRET\n')

    def said(self, held):
        self.settle()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(run.os.environ, held), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = run.main(['--ws', str(self.ws), '--run', 'export', 'dispatch', 'W-1', '--brief', self.brief(BRIEF), '--worktree', str(self.tree)])
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue(), err.getvalue(), next((self.ws / 'sessions/export/workers').glob('W-1.s*.json')).read_text()

    def test_dispatch_names_each_uncovered_credential_once_and_no_value(self):
        plain, quiet, settings = self.said(self.QUIET)
        self.assertEqual(quiet, '')
        out, err, same = self.said({**self.HELD, **self.QUIET})
        self.assertIn(''.join(f'    - {n}\n' for n in sorted(self.HELD)), err)
        self.assertEqual(err.count('denied_env:'), 1)
        self.assertIn('only what this shell holds', err)
        for name in self.QUIET:
            self.assertNotIn(name, err)
        self.assertEqual([v for v in (*self.HELD.values(), *self.QUIET.values()) if v in out + err], [])
        self.assertEqual((out, same), (plain, settings))

    def test_the_lines_it_gives_cover_what_it_named(self):
        _, err, _ = self.said(self.HELD)
        lines = err[err.index('  denied_env:'):]
        self.assertTrue(lines.startswith('  denied_env:\n    - '))
        f = self.ws / 'workspace.yaml'
        f.write_text(f.read_text().replace('  denied_env:\n', lines))
        self.assertEqual(self.said(self.HELD)[1], '')


class Pasted(DispatchWorld):
    def test_dispatch_and_the_health_check_print_no_part_of_a_pasted_value(self):
        import doctor
        self.ready()
        f = self.ws / 'workspace.yaml'
        plain = f.read_text().split('run:\n')[0]
        for key in ('denied_env', 'credential_env'):
            for entry in ('86420975', 'fk-FAKEVALUE', 'fk/FAKEVALUE=='):
                with self.subTest(key=key, entry=entry):
                    f.write_text(f'{plain}run:\n  {key}:\n    - {entry}\n')
                    for said in (self.go(status=1), '\n'.join(map(str, doctor.check(self.ws)))):
                        self.assertIn(f'run: {key}, entry 1, is not ', said)
                        self.assertNotRegex(said, '86420975|fk[-/]|FAKEVALUE')


class EmptyItem(DispatchWorld):
    PLACES = {'first': (1, '-', '- {a}', '- {b}'), 'middle': (2, '- {a}', '-', '- {b}'), 'last': (3, '- {a}', '- {b}', '-'),
              'spaces': (2, '- {a}', '-   ', '- {b}'), 'comment': (2, '- {a}', '- # why', '- {b}'), 'quoted': (2, '- {a}', '- ""', '- {b}'),
              'blank text': (2, '- {a}', '- "  "', '- {b}')}

    def read(self, key, lines, indent='    ', top='run:\n  '):
        return common.parse_yaml(f'{top}{key}:\n' + ''.join(f'{indent}{line.format(a="one", b="two")}\n' for line in lines) + f'{top[5:]}after: x\n')

    def test_the_items_after_it_count_in_every_list_and_none_of_it_is_an_item(self):
        for place, (_, *lines) in self.PLACES.items():
            for key in common.GUARD_LISTS:
                self.assertEqual(common.listed(self.read(key, lines)['run'], key), ['one', 'two'], (place, key))
            for key in ('approvers', 'strong_gates', 'repositories'):
                self.assertEqual(common.listed(self.read(key, lines, '  ', ''), key), ['one', 'two'], (place, key))
        self.assertEqual(self.read('denied_env', ('-', '- {a}', '-', '-', '- {b}'))['run'], {'denied_env': ['', 'one', '', '', 'two'], 'after': 'x'})

    def test_no_worker_starts_and_each_is_told_by_its_list_and_position(self):
        for key in common.GUARD_LISTS:
            for place, (n, *lines) in self.PLACES.items():
                with self.subTest(key=key, place=place):
                    said = [p for p in run.team_problems(self.read(key, lines)['run']) if 'filled in' in p]
                    self.assertEqual([p.split(', is')[0] for p in said], [f'run: {key}, entry {n}'])
                    self.assertNotRegex(said[0], 'one|two')

    def test_a_later_entry_keeps_its_own_position(self):
        said = run.team_problems(self.read('denied_env', ('-', '- {a}', '- 2PIN'))['run'])
        self.assertIn('run: denied_env, entry 3, is not a variable name', ' '.join(said))

    def test_one_that_is_in_no_list_never_removes_the_settings_beside_it(self):
        text = 'run:\n  denied_env:\n    - TEAM_A\n  model: opus\n  -\n  - x\ngated_commands:\n  send: s\n  -\n  deploy: d\n'
        cfg = common.parse_yaml(text)
        self.assertEqual((cfg['run']['denied_env'], cfg['run']['model']), (['TEAM_A'], 'opus'))
        self.assertEqual((cfg['gated_commands']['send'], cfg['gated_commands']['deploy']), ('s', 'd'))

    def test_a_guard_list_in_another_form_is_refused(self):
        for key in common.GUARD_LISTS:
            for form in (' TEAM_X=FAKEVALUE', '\n    TEAM_X: FAKEVALUE', ' 86420975', '', ' ""', ' [TEAM_X=FAKEVALUE]'):
                with self.subTest(key=key, form=form):
                    said = ' '.join(run.team_problems(common.parse_yaml(f'run:\n  {key}:{form}\n')['run']))
                    self.assertIn(f'run: {key} is not a list', said)
                    self.assertNotRegex(said, 'TEAM_X|FAKEVALUE|86420975')
            self.assertEqual(run.team_problems(common.parse_yaml(f'run:\n  {key}: []\n')['run']), [])

    def test_dispatch_an_agents_start_and_the_health_check_refuse_both(self):
        import agent
        import doctor
        self.ready()
        f = self.ws / 'workspace.yaml'
        plain = f.read_text().split('run:\n')[0]
        for lines, said in (('  denied_env:\n    - TEAM_A\n    -\n    - TEAM_B\n', 'run: denied_env, entry 2, is not filled in'),
                            ('  probe_must_fail:\n    -\n    - "false"\n', 'run: probe_must_fail, entry 1, is not filled in'),
                            ('  credential_env: TEAM_X=FAKEVALUE\n', 'run: credential_env is not a list')):
            f.write_text(f'{plain}run:\n{lines}')
            for told in (self.go(status=1), agent.start(self.ws, {'name': 'card-agent'}, {}, 'W-1', 0)[1], '\n'.join(doctor.check(self.ws)[0])):
                self.assertIn(said, told)
                self.assertNotRegex(told, 'TEAM_|FAKEVALUE')

    def test_the_health_check_tells_of_it_among_the_approvers_and_the_strong_gates(self):
        import doctor
        f = self.ws / 'workspace.yaml'
        plain = f.read_text()
        for key in ('approvers', 'strong_gates'):
            base = plain.replace('approvers:', 'others:') if key == 'approvers' else plain
            f.write_text(f'{base}\n{key}:\n  - Robin Vale\n  -\n  - Kai Moss\n')
            told = '\n'.join(doctor.check(self.ws)[0])
            self.assertIn(f'{key}: in workspace.yaml, entry 2, is not filled in', told)
            f.write_text(f'{base}\n{key}: FAKEVALUE\n')
            told = '\n'.join(doctor.check(self.ws)[0])
            self.assertIn(f'{key}: in workspace.yaml must be a list', told)
            self.assertNotIn('FAKEVALUE', told)


def reader_before(text):
    """The reader of workspace.yaml as 0.12.0 had it, with #261, kept to compare with."""
    out, key, sub = {}, None, None
    for raw in text.splitlines():
        line = raw.split(' #', 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if not line.startswith(' '):
            k, _, v = line.partition(':')
            key, sub, v = k.strip(), None, v.strip()
            out[key] = common.scalar(v) if v else None
        elif line.strip().startswith('- ') or line.strip() == '-' and took_items(out.get(key), sub):
            item = common.scalar(line.strip()[2:].strip())
            nested = out.get(key) if isinstance(out.get(key), dict) else {}
            if sub in nested and (nested[sub] == '' or isinstance(nested[sub], list)):
                nested[sub] = nested[sub] or []
                nested[sub].append(item)
                continue
            if not isinstance(out.get(key), list):
                out[key] = []
            out[key].append(item)
        else:
            if not isinstance(out.get(key), dict):
                out[key] = {}
            k, _, v = line.strip().partition(':')
            sub = k.strip()
            out[key][sub] = common.scalar(v.strip())
    return out


def took_items(value, sub):
    """Whether a bare `-` is an empty item here: an item among a table's settings would replace the whole table."""
    return not isinstance(value, dict) or sub != '-' and (value.get(sub) == '' or isinstance(value.get(sub), list))


PEOPLE = ['Robin Vale', 'Kai Moss', 'Lee Ash']
STRAYS = ['- x', ' - x', '  - x', '    - x', '  -', '  word', '    word', 'word', '  a: b', '      a: b', '    a:', '  -x', '    -x', '  -y: p', '    -\tx',
          '\t- x', '\ta: b', '\trun:', '---', '- a: b', 'run', 'run:', 'run: text', 'run:\t# c', 'gated_commands:', 'gated_commands: text',
          'gated_commands:\t# c', 'approvers:', 'approvers: text', '  - Kai Moss', '- Kai Moss', 'strong_gates:', 'strong_gates: x', '  send: other',
          '  writable_dirs:', '  allowed_domains:', '    - /again', '  tls_trust_service: true', '  send:', '  denied_env: z', '  denied_env:', '     credential_dirs:', '  credential_dirs: []']


OPENS = ('allowed_domains', 'unix_sockets', 'writable_dirs')


def right_lines(r):
    team = ['run:']
    for key in r.sample(OPENS, r.randint(0, 2)):
        team += [f'  {key}:', *(f'    - {key}_{i}' for i in range(r.randint(1, 2)))]
    for key in r.sample(common.GUARD_LISTS, r.randint(1, 4)):
        team += [f'  {key}:', *(f'    - {key}_{i}' for i in range(r.randint(1, 3)))]
    blocks = [['storage: git'], ['approvers:', *(f'  - {p}' for p in r.sample(PEOPLE, r.randint(1, 3)))], [*team, '  model: opus'],
              ['gated_commands:', *(f'  {g}: {g}.*' for g in r.sample(['send', 'deploy', 'post'], r.randint(1, 3)))], ['strong_gates:', '  - post', '  - send']]
    r.shuffle(blocks)
    return [line for block in blocks for line in block]


def held_back(cfg):
    """Every gate's pattern, strong gate, guard entry and probe of a reading."""
    gates, team = (cfg[k] if isinstance(cfg.get(k), dict) else {} for k in ('gated_commands', 'run'))
    return {('gate', p) for p in gates.values() if isinstance(p, str) and p} | {('strong', s) for s in common.listed(cfg, 'strong_gates')} | {
        (key, v) for key in common.GUARD_LISTS for v in common.listed(team, key)}


def opened(cfg):
    """What a reading lets a worker reach."""
    team = cfg['run'] if isinstance(cfg.get('run'), dict) else {}
    return {(key, v) for key in OPENS for v in common.listed(team, key)} | {(k, team[k]) for k in ('tls_trust_service',) if k in team}


class ReadsNoWeaker(unittest.TestCase):
    def test_of_each_list_under_run_named_twice_only_one_that_holds_a_worker_back_is_joined(self):
        seed = (HERE.parent / 'seeds/workspace.yaml').read_text()
        block = re.search(r'(?m)^# run:\n((?:#  .*\n)+)', seed)[1]
        names = re.findall(r'(?m)^#   ([a-z_]+):', block)
        self.assertLess({*common.GUARD_LISTS, *OPENS}, set(names))
        for name in names:
            for again in ('', 'run:\n'):
                read = common.parse_yaml(f'run:\n  {name}:\n    - a\n{again}  {name}:\n    - b\n')['run'][name]
                self.assertEqual(read, ['a', 'b'] if name in common.GUARD_LISTS else ['b'], (name, again))

    def test_no_text_takes_a_guard_away_or_makes_an_approver_and_a_right_file_reads_the_same(self):
        for seed in range(6000):
            r = random.Random(seed)
            lines = right_lines(r)
            self.assertEqual(common.parse_yaml('\n'.join(lines)), reader_before('\n'.join(lines)))
            self.assertEqual(common.unplaced('\n'.join(lines)), [])
            for _ in range(r.randint(1, 3)):
                lines.insert(r.randrange(len(lines) + 1), r.choice(STRAYS))
            text = '\n'.join(lines)
            before, now = reader_before(text), common.parse_yaml(text)
            self.assertEqual(held_back(before) - held_back(now), set(), text)
            self.assertEqual(common.listed(now, 'approvers'), common.listed(before, 'approvers'), text)
            aside = []
            common.parse_yaml(text, aside)
            if before != now:
                self.assertTrue(aside, text)
            # these alone made the reader before drop the whole block, with what the team opened there
            strays = {n for n, _ in aside if lines[n - 1].strip().startswith('-') or lines[n - 1] == '  denied_env: z'}
            without = reader_before('\n'.join(line for n, line in enumerate(lines, 1) if n not in strays))
            self.assertEqual(opened(now) - opened(before) - opened(without), set(), text)


class StrayLine(DispatchWorld):
    RUN = 'run:\n  credential_dirs:\n    - ~/.fake\n  denied_env:\n    - TEAM_A\n'
    GUARDS = {'credential_dirs': ['~/.fake'], 'denied_env': ['TEAM_A']}
    BOTH = {**GUARDS, 'denied_env': ['TEAM_A', 'TEAM_B']}
    MODEL = {'run': {**GUARDS, 'model': 'opus'}}
    # {what: (text, what is read, the first line that does not fit, its block when Trampo knows the name)}
    LINES = {
        'an item after a value': (RUN + '  model: opus\n    - FAKE\n', MODEL, 7, 'run'),
        'at the indent of the name': (RUN + '  model: opus\n  - FAKE\n', MODEL, 7, 'run'),
        'at indent 1': (RUN + '  model: opus\n - FAKE\n', MODEL, 7, 'run'),
        'not indented': (RUN + '- FAKE\n  model: opus\n', MODEL, 6, 'run'),
        'first in a table': ('gated_commands:\n  - FAKE\n  send: s\n', {'gated_commands': {'send': 's'}}, 3, 'gated_commands'),
        'in a table': ('gated_commands:\n  send: s\n  - FAKE\n  deploy: d\n', {'gated_commands': {'send': 's', 'deploy': 'd'}}, 3, 'gated_commands'),
        'a table under a text': ('gated_commands: FAKE\n  send: s\n', {'gated_commands': {'send': 's'}}, 2, 'gated_commands'),
        'after a top-level value': ('storage: git\n  - FAKE\nbranch: main\n', {'storage': 'git', 'branch': 'main'}, 2, 'storage'),
        'a setting among the strong gates': ('strong_gates:\n  - a\n  FAKE: x\n  - b\n', {'strong_gates': ['a', 'b']}, 3, 'strong_gates'),
        'no space after the dash': (RUN + '    -FAKE\n    - TEAM_B\n', {'run': {**BOTH, '-FAKE': ''}}, 6, 'run'),
        'a tab after the dash': (RUN + '    -\tFAKE\n    - TEAM_B\n', {'run': {**BOTH, '-\tFAKE': ''}}, 6, 'run'),
        'a tab before the item': (RUN + '\t- FAKE\n  model: opus\n', MODEL, 6, 'run'),
        'a second line of an item': (RUN + '      FAKE: x\n    - TEAM_B\n', {'run': {**GUARDS, 'FAKE': 'x'}}, 6, 'run'),
        'a word': (RUN + '    FAKE\n    - TEAM_B\n', {'run': {**GUARDS, 'FAKE': ['TEAM_B']}}, 6, 'run'),
        'a name with no colon': ('gated_commands\n  send: s\n', {'gated_commands': {'send': 's'}}, 1, 'gated_commands'),
        'a table named twice': (RUN + 'run:\n  model: opus\n', MODEL, 6, 'run'),
        'a list named twice': (RUN + '  denied_env:\n    - TEAM_B\n', {'run': BOTH}, 6, 'run'),
        'a list named again as none': (RUN + '  denied_env: []\n', {'run': GUARDS}, 6, 'run'),
        'a value named twice': ('storage: git\nstorage: files\n', {'storage': 'files'}, 2, 'storage'),
        'a gate named twice': ('gated_commands:\n  send: s\n  send: FAKE\n', {'gated_commands': {'send (before line 3)': 's', 'send': 'FAKE'}}, 3, 'gated_commands'),
        'approvers named twice': ('approvers:\n  - Robin Vale\napprovers:\n  - Kai Moss\n', {'approvers': ['Kai Moss']}, 3, 'approvers'),
        'hooks named twice': ('hooks:\n  gate: off\nhooks:\n  sync-gate: block\n', {'hooks': {'sync-gate': 'block'}}, 3, 'hooks'),
        'a list not indented': ('approvers:\n- FAKE\nbranch: main\n', {'approvers': None, '- FAKE': None, 'branch': 'main'}, 2, None),
    }

    def test_the_file_of_the_issue_keeps_every_setting(self):
        self.assertEqual(common.parse_yaml(self.RUN + '  model: opus\n    - x\n  effort: low\n'),
                         {'run': {**self.GUARDS, 'model': 'opus', 'effort': 'low'}})

    def test_each_form_is_told_by_its_line_and_block_and_not_by_its_text(self):
        for what, (text, read, n, block) in self.LINES.items():
            with self.subTest(what):
                self.assertEqual(common.parse_yaml(text), read)
                said = common.unplaced(text)
                self.assertIn(f'workspace.yaml, line {n}, ' + (f'under {block}:, ' if block else 'does '), said[0])
                self.assertNotIn('FAKE', ' '.join(said))

    def test_a_block_name_that_may_be_a_pasted_secret_is_not_printed(self):
        [said] = common.unplaced('zzfakezz: x\n  - y\n')
        self.assertIn('workspace.yaml, line 2, ', said)
        self.assertNotIn('zz', said)

    def test_what_a_right_file_may_hold_is_not_told(self):
        for text, read in (('---\nteam: x\n', {'---': None, 'team': 'x'}), ('approvers: []\n  - Robin Vale\n', {'approvers': ['Robin Vale']}),
                           ('run:\n  denied_env:\n  - TEAM_A\n  model: opus\n', {'run': {'denied_env': ['TEAM_A'], 'model': 'opus'}}),
                           ('gated_commands: {}\n  send: s\n', {'gated_commands': {'send': 's'}})):
            self.assertEqual((common.parse_yaml(text), common.unplaced(text)), (read, []))
        self.assertEqual(common.unplaced((HERE.parent / 'seeds' / 'workspace.yaml').read_text()), [])

    def test_dispatch_an_agents_start_and_the_health_check_refuse_it(self):
        import agent
        import doctor
        self.ready()
        f = self.ws / 'workspace.yaml'
        plain = f.read_text().split('run:\n')[0]
        at = plain.count('\n')
        for lines, n, block in ((self.LINES['an item after a value'][0], at + 7, 'run'), (self.RUN + 'backstops: x\n  - FAKE\n', at + 7, 'backstops')):
            f.write_text(plain + lines)
            for told in (self.go(status=1), agent.start(self.ws, {'name': 'card-agent'}, {}, 'W-1', 0)[1], '\n'.join(doctor.check(self.ws)[0])):
                self.assertIn(f'workspace.yaml, line {n}, under {block}:, ', told)
                self.assertNotIn('FAKE', told)

    def test_a_stray_line_in_the_agreed_copy_is_told_by_its_own_line_and_copy(self):
        self.ready()
        f = self.ws / 'workspace.yaml'
        good = f.read_text().split('run:\n')[0]
        bad = '\n\n' + good + self.RUN + '  model: opus\n  - FAKE\n'
        f.write_text(bad)
        origin = self.ws.parent / 'agreed.git'
        subprocess.run(['git', 'init', '-q', '--bare', str(origin)], check=True)

        def git(*a):
            subprocess.run(['git', '-C', str(self.ws), *a], check=True, capture_output=True)
        git('remote', 'add', 'origin', str(origin))
        git('add', 'workspace.yaml')
        git('-c', 'user.name=Robin Vale', '-c', 'user.email=', 'commit', '--no-verify', '-qm', 'settings')
        git('push', '-q', '--no-verify', 'origin', f'HEAD:{common.branch_of(self.ws)}')
        line = f'line {bad.count(chr(10))}, under run:'
        self.assertIn(f'workspace.yaml, {line}', run.credentials_unproven(self.ws)[0])
        f.write_text(good)
        [said] = run.credentials_unproven(self.ws)
        self.assertIn(f"workspace.yaml as the team's branch holds it (the copy here differs: share the fix), {line}", said)


if __name__ == '__main__':
    unittest.main()
