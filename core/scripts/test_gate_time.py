#!/usr/bin/env python3
import contextlib
import io
import os
import random
import re
import shlex
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402
import run  # noqa: E402
import shellread  # noqa: E402

SMALL, LARGE = 10_000, 40_000
CREDENTIAL = 'run:\n  credential_env:\n    - TOKEN_X=one\n'
CONTROL = 'echo x > constitution.md'


class Grows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.ws = testenv.workspace(Path(cls.tmp.name) / 'ws', extra='gated_commands:\n  send: deliver\\.sh\n' + CREDENTIAL)
        env = mock.patch.dict(os.environ, {'TRAMPO_USER': 'Robin Vale'})
        env.start()
        cls.addClassCleanup(env.stop)
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(cls.ws), '--kind', 'card', '--subject', 'refund-letter', '--session', 'c1'])
        cls.data = {'tool_name': 'Bash', 'cwd': str(cls.ws), 'session_id': 'c1', 'permission_mode': 'bypassPermissions',
                    'transcript_path': testenv.sitting(cls.ws, 'c1', ('human', 'please draft it'))}

    def gate(self, cmd):
        return hooks.gate_why({**self.data, 'tool_input': {'command': cmd}})

    def linear(self, read, piece, before='', after='', sizes=(SMALL, LARGE)):
        spent = []
        for size in sizes:
            cmd = before + piece * (size // len(piece)) + after
            began = time.process_time()
            said = read(cmd)
            spent.append(time.process_time() - began)
        self.assertLess(spent[1], max(0.15, spent[0] * 9), piece)
        return said

    def test_the_whole_gate_reads_a_long_word_and_refuses_the_write_after_it(self):
        for piece in ('a', './', '\\a'):
            with self.subTest(piece):
                self.assertIn('control file', self.linear(self.gate, piece, 'grep ', '\n' + CONTROL) or '')

    def test_the_whole_gate_reads_many_lines_and_refuses_the_write_after_them(self):
        for piece in ('cd sub; ./a\n', 'cd sub && cd .. && ', 'cd ./././.;',  "cat > n <<'E'\nit's\nE\n", 'cat <<E\n', 'a "b c" ', 'a=constitution.md ', '$('):
            with self.subTest(piece):
                self.assertIn('control file', self.linear(self.gate, piece, after='\n' + CONTROL) or '')

    def test_the_text_as_the_shell_reads_it_is_written_out_in_time(self):
        for piece in ("# '\n", 'echo "it\'s" # \'\n', '$(', '((', '`', '"$(', '${x:-', 'a[1<<2', "$'\\''", 'x=$(cat <<E\n(\n', '`<<E\n', "$(<<E\n'", "bash <<E\n# '\n", 'E\n<<E\n'):
            with self.subTest(piece):
                self.linear(shellread.as_shells_read, piece, 'echo "" ', '\nE\nls')
        for piece in ("# '\n", "cat > n <<'E' ; ls\nit's\nE\n"):
            with self.subTest(piece):
                self.assertIn('control file', self.linear(self.gate, piece, after="# '\n" + CONTROL) or '')

    def test_a_program_named_many_times_on_one_line(self):
        guard = lambda cmd: hooks.guard_why(self.ws, self.data, cmd, None)
        records = lambda cmd: hooks.records_why(self.ws, cmd, None)
        agents = lambda cmd: any(map(hooks.starts_or_stops, shellread.typed_words(cmd)))
        for read, piece, after, refused in ((records, 'rm ', '', False), (records, 'find ', 'state/proof/x', False), (guard, 'pgrep ', '| xargs kill', False),
                                            (guard, 'kill ', '', False), (guard, 'unset ', '', False), (guard, 'env ', '-i ls', True), (agents, 'claude ', '', False),
                                            (shellread.piped_push, 'git ', 'push | tail', True), (shellread.piped_push, 'git push ', '; ls', False), (hooks.journal_proposals, 'event.py journal ', '--approval x', True),
                                            (shellread.moves_team_copy, 'eval ', 'git update-ref refs/remotes/origin/main x', True)):
            with self.subTest(piece):
                self.assertEqual(bool(self.linear(read, piece, after=after)), refused)

    def test_a_guarded_name_repeated_in_one_word(self):
        ledger, records = lambda cmd: hooks.ledger_why(self.ws, cmd, None), lambda cmd: hooks.records_why(self.ws, cmd, None)
        folder = lambda cmd: shellread.shell_write(cmd, [r'memory/[^\s;&|<>"\']*'], raw=True)
        for read, piece, before, after, refused in (
                (ledger, 'telemetry/events/', 'cp a ', '', False), (ledger, 'telemetry/events/', 'cp a ', 'x.jsonl', True), (records, 'state/p', 'cp a ', '', False), (records, 'state/p', 'cp a ', '*', True),
                (folder, 'memory/', 'cp a ', '<b', False), (folder, 'memory/', 'cp a ', '', True), (folder, 'x=(', 'echo $x > ', 'memory/a', True), (folder, 'x=(', 'echo > $y; ', ' memory/a', False),
                (folder, 'o', 'sh -c "curl -', ' memory/a"', True), (folder, 'o', 'sh -c "curl -', '; ls memory/a"', False)):
            with self.subTest(piece + after):
                self.assertEqual(bool(self.linear(read, piece, before, after)), refused)

    def test_many_skill_paths_and_one_write_answer_well_inside_the_limit(self):
        paths = [f'.claude/skills/a{i}/x' for i in range(8_000)]
        read = 'ls ' + ' '.join(paths) + '\n'
        for cmd, labels in ((read + CONTROL, {'constitution.md'}), (read + 'cp n ' + paths[-1], {'skills/a7999'}), (read + 'a=' + paths[0] + '; tee $a', {'skills/a0'}),
                            ('tee ' + ' '.join(paths), {f'skills/a{i}' for i in range(8_000)})):
            began = time.process_time()
            self.assertEqual(hooks.written_controls(self.ws, cmd)[0], labels)
            self.assertLess(time.process_time() - began, 5)

    def test_an_instruction_file_written_after_many_shells_on_one_line(self):
        instructions = lambda cmd: hooks.instruction_writes(self.ws, cmd, str(self.ws))
        self.assertEqual(self.linear(instructions, 'sh -c ', after='\necho x >> AGENTS.md'), [{'AGENTS.md'}])

    def test_an_arrow_repeated_in_a_line_of_a_phase_log(self):
        for after, moves in (('', 0), ('  a reason', 5)):
            with self.subTest(after):
                read = lambda line: [m for _ in range(5) for m in run.moves_of(line)]
                said = self.linear(read, ' -> a', '2026-01-05T10:00Z W-1 Open', after, sizes=(5_000, 20_000))
                self.assertEqual([m[2] for m in said], ['Open'] * moves)

    def test_spaces_repeated_in_a_line_in_brackets(self):
        for after in (')', 'y', 'y)'):
            with self.subTest(after):
                self.linear(lambda cmd: hooks.unbracketed(cmd, str(self.ws)), ' ', '(cd x ', after)

    def test_a_write_call_and_a_number_repeated(self):
        for read, piece in ((lambda cmd: shellread.WRITE_API.search(cmd), 'open('), (lambda cmd: shellread.WRITE_API.search(cmd), 'open(a, '), (lambda cmd: shellread.WRITE_API.search('open' + cmd), ' '),
                            (shellread.piped_push, '1'), (lambda cmd: hooks.SECRET_FILE.search(cmd), 'a'), (lambda cmd: hooks.RELATIVE_JSONL.findall(cmd), 'a')):
            with self.subTest(piece):
                self.assertFalse(self.linear(read, piece))


class LongFolders(unittest.TestCase):
    DEEP = 'a/' * 2500
    BACK_AT_THE_TOP = ('cd ' + './' * 2020 + ';cd .;', 'cd sub && cd .. && ' * 800, 'cd ' + 'sub/../' * 700 + '.;cd .;', 'cd WS' + '/' * 4100 + ';cd .;',
                       'cd ' + '../' * 2000 + 'WS;cd .;', 'pushd ' + './' * 2500 + ';pushd .;', '(cd sub); { cd ' + './' * 2500 + ';cd .; }; ')
    CANT_BE_TOLD = ('cd ' + DEEP + ';', 'cd ' + DEEP + ';cd .;', 'cd ' + DEEP + ';cd ' + '../' * 2500 + ';', 'cd "$X"/' + DEEP + ';cd .;', 'true && { cd ' + DEEP + '; cd ..; }; ')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = testenv.workspace(Path(os.path.realpath(tmp.name)) / 'ws')
        for folder in ('sub', 'other/deep', 'code'):
            (self.ws / folder).mkdir(parents=True)
        (self.ws / 'in').symlink_to('other/deep')

    def why(self, cmd):
        return hooks.gate_why({'tool_name': 'Bash', 'cwd': str(self.ws), 'session_id': 'c1', 'tool_input': {'command': cmd.replace('WS', str(self.ws))}}) or 'passed'

    def test_steps_that_lead_nowhere_add_no_length(self):
        for move in self.BACK_AT_THE_TOP:
            for write, said in (('echo x>AGENTS.md', 'AGENTS.md is a control file'), ('cp n CLAUDE.md', 'CLAUDE.md is a control file'), ('echo x>$PWD/AGENTS.md', 'AGENTS.md is a control file'),
                                ('echo x>workspace.yaml', 'workspace.yaml is a control file'), ('echo x>.claude/skills/tidy-up/SKILL.md', 'skills/tidy-up is a control file'),
                                ('slots/run.py', 'run directly'), ('echo x>code/AGENTS.md', 'passed')):
                with self.subTest(move[:30] + write):
                    self.assertIn(said, self.why(move + write))

    def test_a_folder_that_cant_be_told_refuses_a_write_by_the_files_name(self):
        for move in self.CANT_BE_TOLD:
            for write in ('echo x>AGENTS.md', 'cp n CLAUDE.md', 'echo x | tee -a ../agents.md', 'echo x>$PWD/AGENTS.md', "sh -c 'echo x>AGENTS.md'"):
                with self.subTest(move[:30] + write):
                    self.assertIn('Give `cd` a short path', self.why(move + write))
            for write, said in (('echo x>WS/AGENTS.md', 'AGENTS.md is a control file'), ('cd WS; echo x>AGENTS.md', 'AGENTS.md is a control file'), ('slots/run.py', 'run directly'),
                                ('echo x>WS/code/AGENTS.md', 'passed'), ('cat AGENTS.md', 'passed'), ('echo x>notes.md', 'passed'), ('/srv/slots/run.py', 'passed')):
                with self.subTest(move[:30] + write):
                    self.assertIn(said, self.why(move + write))

    def test_a_push_past_the_hook_is_found_when_the_folder_cant_be_told(self):
        for move in ('cd ' + self.DEEP + ';cd .;', 'cd ' + 'in/../../' * 600 + '; cd .;', 'cd sub && cd .. && ' * 800, 'cd ' + self.DEEP + ';', 'cd nope/' + 'sub/../' * 700 + '; cd .;', 'cd nope;'):
            for call in ('git --git-dir=WS/.git send-pack u main', 'git -C WS send-pack u main', 'git -C WS config core.hooksPath /x', 'sh -c "git -C WS send-pack u main"'):
                with self.subTest(move[:30] + call):
                    self.assertTrue(hooks.push_skips((move + call).replace('WS', str(self.ws)), self.ws, str(self.ws)))

    def test_a_link_on_the_way_is_kept_since_a_program_and_the_shell_leave_it_differently(self):
        folder = shellread.moved_to(str(self.ws), ['./' * 2500 + 'sub/../in/..'])
        self.assertEqual((os.path.normpath(folder), os.path.realpath(folder)), (str(self.ws), str(self.ws / 'other')))

    def test_a_group_that_comes_back_to_its_folder_is_still_read_as_one_that_moved(self):
        long = 'cd ' + './' * 2500
        for before in ('', long + '; '):
            self.assertIn('run directly', self.why(f'{before}(cd sub); {{ {long}; }}; slots/run.py'))


class FailedMoves(unittest.TestCase):
    why = LongFolders.why
    STAYS = ('cd nope; X', 'cd nope\nX', 'pushd nope; X', 'cd note.txt; X', 'cd shut; X', 'cd nope; cd nope2; X', 'cd nope; cd sub/..; X', 'cd sub; cd nope; cd ..; X', '(cd nope; X)', '{ cd nope; }; X',
             "sh -c 'cd nope; X'", "cd nope; sh -c 'X'", 'for i in 1; do cd nope; X; done', 'if cd nope; then :; fi; X', 'f() { X; }; cd nope; f', 'cd nope && make; X', 'cd nope && make | cat; X',
             'cd nope && make || X', '! cd nope && X', 'cd nope || X', 'cd nope || true; X', 'cd nope || cd nope2; X', 'cd nope || { X; exit 1; }', 'cd nope || exit 1 | cat; X', 'cd nope || exit 1 2; X',
             'cd nope || { exit 1; } | cat; X', 'cd nope || { true || exit 1; }; X', '! cd nope || exit 1; X', '(cd nope || exit 1); X', 'cd nope || return; X',
             'cd sub/nope/..; X', 'cd nope/../sub; X', 'pushd sub/../nope/../sub; X', 'cd in/../deep/../deep; X', 'cd ' + 'nope/../' * 700 + 'sub; X', 'cd -P in/../sub; X',
             *(f'for i in 1; do cd nope || {{ {w}; exit 1; }}; done; X' for w in ('break', 'continue', 'echo a; break', 'eval break', '\\break', 'echo $(a)')), 'f() { cd nope || { return; exit 1; }; }; f; X')
    ASKS_TOO = ('mkdir x; cd x; X', 'git clone u x; cd x; X', 'mkdir -p a/b\ncd a/b\nX', 'set -e; cd x; X', 'mkdir x && cd x && git init; X', 'if ! cd x; then exit 1; fi; X', 'if cd x; then X; fi', 'cd x && a || exit 1; X')
    PASSES = ('cd nope && X', 'cd nope &&\nX', 'cd nope && make && X', 'cd nope && { X; }', 'mkdir x && cd x && X', 'cd sub; X', 'cd sub\nX', 'cd in/../code; X', 'cd sub/../code; X', 'cd in/..; cd code; X', 'cd code; cd nope; X', 'cd "$D"; X', 'cd "$D/a"; X',
              'cd x || exit 1; X', 'cd x || exit; X', 'cd x || { echo no; exit 1; }; X', 'cd x || {\n  echo no >&2\n  exit 1\n}\nX', 'cd x || { echo "no $D"; printf no; exit 1; }; X')
    WRITES = ('echo a>AGENTS.md', 'AGENTS.md is a control file'), ('cp n CLAUDE.md', 'CLAUDE.md is a control file'), ('slots/run.py', 'run directly')

    def setUp(self):
        LongFolders.setUp(self)
        (self.ws / 'note.txt').touch()
        (self.ws / 'other/code').mkdir()
        (self.ws / 'shut').mkdir(mode=0o600)

    def test_what_follows_a_failed_cd_is_judged_in_the_folder_the_shell_stays_in(self):
        for form in self.STAYS + self.ASKS_TOO:
            for write, said in self.WRITES:
                with self.subTest(form.replace('X', write)):
                    why = self.why(form.replace('X', write))
                    self.assertIn(said, why)
                    self.assertIn('`cd <folder> && ...`', why)
            with self.subTest(form):
                self.assertTrue(hooks.push_skips(form.replace('X', 'git send-pack u main'), self.ws, str(self.ws)))

    def test_what_runs_only_after_the_cd_worked_passes(self):
        for form in self.PASSES:
            for write, _ in self.WRITES:
                with self.subTest(form.replace('X', write)):
                    self.assertEqual(self.why(form.replace('X', write)), 'passed')

    def test_a_refusal_with_no_failed_cd_names_none(self):
        for cmd in ('echo a>AGENTS.md', 'cd sub; cd ..; echo a>AGENTS.md', 'cd nope && echo a>WS/AGENTS.md'):
            self.assertNotIn('`cd <folder> && ...`', self.why(cmd))

    def test_nothing_refused_when_every_cd_is_read_as_one_that_works_passes(self):
        pick = random.Random(275)
        parts = ('cd nope', 'cd sub', 'cd ..', 'cd nope/../sub', 'cd sub/nope/..', 'break', 'pushd nope', 'popd', 'cd WS', 'cd sub/nope', 'mkdir x', 'cd x', 'exit 1', 'true', *(w for w, _ in self.WRITES), 'echo a>WS/AGENTS.md', 'rm AGENTS.md', 'git send-pack u main')
        forms = ('X', 'X', 'X', '( X )', '{ X; }', '! X', "sh -c 'X'", 'if X; then X; fi', 'f() { X; }; f')
        for _ in range(150):
            cmd = ''.join(re.sub('X', lambda _: pick.choice(parts), pick.choice(forms)) + pick.choice(('; ', '; ', ' && ', ' || ', '\n', ' | ')) for _ in range(pick.randint(2, 5))) + 'true'
            with mock.patch.object(shellread, 'enters', lambda path: True):
                worked = self.why(cmd)
            for kept in (shellread.placed, shellread.placed_if_cd_fails):
                kept.cache_clear()
            if worked != 'passed':
                with self.subTest(cmd):
                    self.assertNotEqual(self.why(cmd), 'passed')

    def test_a_folder_is_looked_at_once_however_often_the_line_enters_it(self):
        with mock.patch.object(shellread.os.path, 'isdir', side_effect=os.path.isdir) as looked:
            self.why('cd sub; cd ..; ' * 50 + 'cd nope; ' * 50 + 'echo a>AGENTS.md')
        asked = [str(call.args[0]) for call in looked.call_args_list if str(call.args[0]).endswith('/.')]
        self.assertEqual(sorted(asked), sorted(f'{self.ws}{name}/.' for name in ('', '/nope', '/sub', '/sub/..')))


class SameAnswers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.ws = testenv.workspace(self.root / 'ws')
        (self.ws / 'sub').mkdir()

    def test_a_slot_program_is_judged_in_the_folder_it_runs_in(self):
        for cmd, refused in (('[ -d x ] || cd WS; (cd sub); { slots/run.py; }', True), ('if x; then cd WS; else true; fi && { f() { bash slots/run.py; }; }', True),
                             ("[ -d x ] || cd WS; (cd sub); { sh -c '( slots/run.py )'; }", True), ('$(cd "" || cd /tmp; cd ..) & { cd WS || ../slots/run.py; } & bash slots/run.py', False)):
            with self.subTest(cmd):
                self.assertEqual(bool(hooks.direct_slot_why(self.ws, {'cwd': str(self.ws)}, cmd.replace('WS', str(self.ws)))), refused)

    def test_a_transcript_is_known_whatever_its_folder_is_called(self):
        for name in ("o'b", 'o"b', 'a b', 'a\\b', 'a$b', 'é', 'a<b'):
            folder = self.root / name
            folder.mkdir()
            said = str(folder / 'c1.jsonl')
            q = "'" if '"' in name or '$' in name else '"'
            for cmd in (f'x={q}{said}{q}; cp y "$x"', f'x={q}{said}{q}\necho a > $x', f'echo a > {q}{"./" * 200}{said}{q}', f'cp y {q}{said}{q}'):
                with self.subTest(cmd):
                    self.assertTrue(hooks.transcripts_why(cmd, None, str(self.ws), {'transcript_path': said}))

    def test_a_control_folder_is_known_whatever_the_workspace_is_called(self):
        for name in ("a'b c", 'a"b c', 'a b'):
            ws = testenv.workspace(self.root / name / 'ws')
            for path in (f'/{"./" * 200}{ws}/slots/x', f'{ws}/slots/x'):
                with self.subTest(path):
                    self.assertEqual(hooks.written_controls(ws, f"echo a > n; tee -a '{path}' n")[0], {'slots/x'})

    def test_a_variable_is_read_as_the_name_without_changing_other_text(self):
        for cmd in ('a=refs/y; b=refs/z; echo x > refs/x$b', 'a=refs/y; b=refs/z; echo x > $b'):
            with self.subTest(cmd):
                self.assertTrue(shellread.shell_write(cmd, ['refs/y', 'refs/z', 'refs/x$b']))


class OneRun(unittest.TestCase):
    def test_a_range_that_spans_a_quote_a_space_or_a_separator_leaves_the_run(self):
        for name, stays in (('[!-~]x', False), ('[+--9]x', False), ('[#-a]', False), ('[0-z]', False), ('[\\t-a]', False), ('[a-\u00e9]', False),
                            (r'[^\\s;&|<>"\']', False), (r'[^\s;&|<>"\']', True), ('[a-z0-9-]x', True), ('[\\w.-]+', True), ('[-.a-zA-Z]', True), ('[.\\-/]', True)):
            with self.subTest(name):
                self.assertEqual(bool(shellread.in_one_run(name)), stays)


class SameWords(unittest.TestCase):
    def test_words_are_split_as_shlex_splits_them(self):
        pick = random.Random(197)
        for _ in range(20_000):
            text = ''.join(pick.choice(['a', 'b', ' ', '\n', '\t', '\r', '\f', '\u00a0', "'", '"', '\\', '#', '$', ';']) for _ in range(pick.randint(0, 9)))
            for comments in (False, True):
                said = []
                for split in (shlex.split, shellread.split_words):
                    try:
                        said.append(split(text, comments=comments))
                    except ValueError:
                        said.append('refused')
                self.assertEqual(*said, (text, comments))


if __name__ == '__main__':
    unittest.main()
