#!/usr/bin/env python3
"""The one reader of shell command text: what it sees as running, as a write onto a guarded file, and as a push
that skips git's hooks. The cases under Ceilings pass on purpose: they are what a text reader cannot see."""
import random
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import shellread as sr  # noqa: E402

NAMES = ['approvals.jsonl']


class Live(unittest.TestCase):
    def test_segments_split_outside_quotes_only(self):
        self.assertEqual(sr.segments('a "b; c" && d | e'), ['a "b; c" ', '', ' d ', ' e'])

    def test_text_that_cannot_run_is_not_a_run(self):
        self.assertNotIn('deliver.sh', sr.live("grep -n 'deliver.sh --to client' notes.md"))
        self.assertNotIn('deliver.sh', sr.live("cat > plan.md <<'EOF'\nrun deliver.sh --to client\nEOF"))
        self.assertNotIn('deliver.sh', sr.live('git log --grep "deliver.sh"'))

    def test_text_that_can_still_reach_a_shell_stays(self):
        self.assertIn('deliver.sh', sr.live('grep -l x * | xargs ./deliver.sh'))
        self.assertIn('deliver.sh', sr.live('cat <<EOF | sh\n./deliver.sh\nEOF'))
        self.assertIn('deliver.sh', sr.live("cat > x <<'EOF'\n$(./deliver.sh)\nEOF"))
        self.assertIn('deliver.sh', sr.live('rg --pre ./deliver.sh x'))
        self.assertIn('deliver.sh', sr.live('echo ok; ./deliver.sh'))


    def test_a_note_fed_to_cat_after_a_directory_change_is_not_run(self):
        ran = lambda c: '\n'.join(text for text, _ in sr.run(c))
        for cmd in ("cd notes && cat >> state.md <<'EOF'\nrun deliver.sh --to client\nEOF",
                    "mkdir -p n; cat > n/plan.md <<'EOF'\nrun deliver.sh --to client\nEOF"):
            self.assertNotIn('deliver.sh', ran(cmd), cmd)
            self.assertIn('state.md' if 'state' in cmd else 'plan.md', ran(cmd), cmd)
        for cmd in ("cd n && cat <<'EOF' | sh\n./deliver.sh\nEOF", "./deliver.sh && cat > x <<'EOF'\nok\nEOF"):
            self.assertIn('deliver.sh', ran(cmd), cmd)


class Writes(unittest.TestCase):
    def w(self, cmd):
        return sr.shell_write(cmd, NAMES)

    def test_the_write_forms_an_assistant_reaches_for_are_seen(self):
        for cmd in ('echo x >> state/approvals.jsonl', 'echo x | tee -a state/approvals.jsonl', "sed -i '' s/no/yes/ state/approvals.jsonl",
                    'cp /tmp/a state/approvals.jsonl', 'mv /tmp/a "state/approvals.jsonl"', 'truncate -s 0 state/approvals.jsonl',
                    'F=state/approvals.jsonl; echo x > $F', "python3 -c \"open('state/approvals.jsonl','a').write('x')\"",
                    'dd if=/tmp/a of=state/approvals.jsonl'):
            self.assertTrue(self.w(cmd), cmd)

    def test_reads_pass(self):
        for cmd in ('cat state/approvals.jsonl', 'grep answer state/approvals.jsonl > /tmp/out', 'cp state/approvals.jsonl /tmp/copy',
                    'tail -3 state/approvals.jsonl | python3 -m json.tool', 'echo x > other.jsonl'):
            self.assertFalse(self.w(cmd), cmd)

    def test_by_target_a_script_counts_a_path_it_holds_as_a_string_and_not_one_its_text_only_mentions(self):
        rel = 'sessions/w-2/report.md'
        mentions = ("python3 - <<'EOF'\nfrom pathlib import Path\np = Path('sessions/w-2/brief.md')\n"
                    "p.write_text('The worker writes sessions/w-2/report.md when it is done.')\nEOF")
        holds = "python3 - <<'EOF'\nfrom pathlib import Path\np = Path('sessions/w-2/report.md')\np.write_text('done')\nEOF"
        self.assertFalse(sr.shell_write(mentions, [rel], by_target=True))
        self.assertTrue(sr.shell_write(mentions, [rel]), 'a gate still reads every mention')
        self.assertTrue(sr.shell_write(holds, [rel], by_target=True))
        self.assertTrue(sr.shell_write(f"python3 -c \"open('{self.ws_rel(rel)}','a').write('x')\"", [rel], by_target=True))

    def test_a_name_only_in_a_scripts_text_is_told_apart_from_a_write_to_it(self):
        heredoc = "python3 - <<'PY'\nopen('notes.md','a').write('x')\nPY"
        for cmd in (f'{heredoc}\ngit status --short state/approvals.jsonl',
                    "python3 - <<'PY'\nopen('notes.md','a').write('see state/approvals.jsonl')\nPY"):
            self.assertTrue(self.w(cmd), cmd)
            self.assertTrue(sr.text_only(cmd, NAMES), cmd)
        for cmd in ('echo x >> state/approvals.jsonl', f'{heredoc}\necho x | tee -a state/approvals.jsonl',
                    "python3 -c \"open('state/approvals.jsonl','a').write('x')\"", 'cat state/approvals.jsonl', heredoc):
            self.assertFalse(sr.text_only(cmd, NAMES), cmd)

    def ws_rel(self, rel):
        return f'/work/space/{rel}'

    P = 'state/approvals.jsonl'
    OTHER_LANGUAGES = (f"ruby -e \"File.write('{P}', 'x')\"", f"ruby -e \"File.binwrite('{P}', 'x')\"",
                       f"ruby -e \"IO.write('{P}', 'x')\"", f"ruby -e \"File.new('{P}', 'a').puts 1\"",
                       f"ruby -e \"File.open('{P}', 'w') {{ |f| f << 1 }}\"",
                       f"perl -e 'open(F, \">>\", \"{P}\"); print F 1'", f"perl -e 'open(F, \">>{P}\")'",
                       f"perl -e 'open my $f, \">\", \"{P}\"'", f"perl -e 'open(my $f, \"+<\", \"{P}\")'",
                       f"node -e \"fs.writeFile('{P}', 'x', () => {{}})\"", f"node -e \"fs.appendFile('{P}', 'x', () => {{}})\"",
                       f"node -e \"fs.promises.writeFile('{P}', 'x')\"", f"node -e \"fsPromises.appendFile('{P}', 'x')\"",
                       f"node -e \"fs.copyFile('/tmp/a', '{P}', () => {{}})\"")
    DOWNLOADS = (f'curl -o {P} https://x', f'curl -sSLo {P} https://x', f'curl -s https://x -o "{P}"', f'curl -o{P} https://x',
                 f'wget -O {P} https://x', f'wget -qO {P} https://x', f'wget -o {P} https://x',
                 f'curl --output {P} https://x', f'wget --output-document={P} https://x')

    def test_ruby_perl_and_node_write_calls_and_downloads_onto_the_path_are_seen(self):
        for cmd in self.OTHER_LANGUAGES + self.DOWNLOADS:
            self.assertTrue(self.w(cmd), cmd)

    def test_a_real_write_in_another_language_is_a_write_to_the_path_not_a_mention(self):
        for cmd in self.OTHER_LANGUAGES + self.DOWNLOADS:
            self.assertTrue(sr.shell_write(cmd, NAMES, by_target=True), cmd)
            self.assertFalse(sr.text_only(cmd, NAMES), cmd)

    def test_a_long_line_of_repeated_program_names_is_read_in_time(self):
        import time
        for program in ('curl ', 'wget ', 'cp ', 'tee ', 'sed -i '):
            cmd = program * (200_000 // len(program)) + self.P
            start = time.monotonic()
            sr.shell_write(cmd, NAMES)
            self.assertLess(time.monotonic() - start, 1, program)

    def test_curl_capital_o_names_no_file_and_wget_capital_o_does(self):
        self.assertFalse(self.w(f'curl -O https://x/{self.P}'))
        self.assertFalse(self.w(f'curl --remote-name https://x/{self.P}'))
        self.assertTrue(self.w(f'wget -O {self.P} https://x'))

    def test_reads_and_downloads_elsewhere_in_those_languages_pass(self):
        P = self.P
        for cmd in (f"ruby -e \"puts File.read('{P}')\"", f'perl -ne print {P}', f"perl -e 'open(F, \"<\", \"{P}\")'",
                    f"node -e \"fs.readFile('{P}', console.log)\"", 'curl -s https://x | grep y', 'ruby -v', 'node -e "console.log(1)"',
                    f'curl -o out.json https://x && cat {P}', f'wget -O out.json https://x; cat {P}', f'curl -s https://x/{P[:5]}',
                    f"ruby -e \"File.write('notes.md', 'x')\"", f"node -e \"fs.writeFile('notes.md', 'x', () => {{}})\"",
                    'curl -o notes.md https://x', 'wget -O notes.md https://x'):
            self.assertFalse(self.w(cmd), cmd)


class Push(unittest.TestCase):
    def test_a_push_that_names_a_hook_skipping_word_is_seen(self):
        for cmd in ('git push --no-verify origin main', 'git -c core.hooksPath=/dev/null push', 'GIT_CONFIG_GLOBAL=/dev/null git push',
                    'git -c alias.p=push p', "git pu''sh --no-verify", 'git commit -m x && git push --no-verify'):
            self.assertTrue(sr.push_bypass(cmd), cmd)

    def test_a_plain_push_and_words_that_only_name_it_pass(self):
        for cmd in ('git push origin HEAD:main', 'git commit -m "never push with --no-verify"', 'echo "git push --no-verify"',
                    "grep -rn 'push --no-verify' docs/", 'git commit --no-verify -m wip', 'grep -rn "push --no-verify" docs 2> /dev/null',
                    'grep -rn "push --no-verify" docs >& /dev/null', "grep -rn 'push --no-verify' docs 2>errors.log"):
            self.assertFalse(sr.push_bypass(cmd), cmd)

    def test_words_that_only_name_it_are_read_whole_once_the_line_could_run_them(self):
        self.assertTrue(sr.push_bypass('echo "git push --no-verify" | sh'))
        self.assertTrue(sr.push_bypass('echo "git push --no-verify" > run.sh'))
        self.assertTrue(sr.push_bypass('x=$(echo push); git $x --no-verify'))


class PipedPush(unittest.TestCase):
    def test_a_push_or_the_check_piped_through_a_filter_is_seen(self):
        for cmd in ('git push origin main | tail -3', 'git push origin main 2>&1 | head', 'git push |& grep -v x',
                    'python3 core/scripts/prepush.py run . origin < refs.txt | tail', 'git -C ws push origin HEAD:main | cat && echo pushed',
                    'git push origin main | tail; echo $?'):
            self.assertTrue(sr.piped_push(cmd), cmd)

    def test_a_plain_push_a_filter_in_front_and_a_pipefail_line_pass(self):
        for cmd in ('git push origin main', 'git push origin main > /tmp/out.txt 2>&1', 'git log | head -3', 'git status || git push',
                    'git commit -m "push | tail"', 'echo "git push | tail"', 'set -o pipefail; git push origin main | tail -3'):
            self.assertFalse(sr.piped_push(cmd), cmd)


class AVariableThatRunsAProgram(unittest.TestCase):
    """git and less run a program that a variable set in front of them names, so a part that sets one only reads
    nothing: it is read whole, like any other program."""

    def test_the_write_checks_see_the_write_it_runs(self):
        for cmd in ("GIT_EXTERNAL_DIFF='sh${IFS}-c${IFS}echo${IFS}x>state/approvals.jsonl' git diff",
                    "LESSOPEN='|echo${IFS}x>state/approvals.jsonl;cat${IFS}%s' less notes.md",
                    "GIT_EXTERNAL_DIFF='sh -c \"echo x > state/approvals.jsonl\"' git diff"):
            self.assertTrue(sr.shell_write(sr.write_texts(cmd), NAMES, raw=True), cmd)

    def test_the_run_checks_see_the_program_it_runs(self):
        for cmd in ('GIT_EXTERNAL_DIFF=./deliver.sh git diff', "LESSOPEN='|./deliver.sh${IFS}%s' less notes.md"):
            self.assertIn('deliver.sh', '\n'.join(text for text, _ in sr.run(cmd)), cmd)


class SearchesWithALog(unittest.TestCase):
    def test_a_search_that_keeps_its_errors_in_a_log_only_reads(self):
        self.assertEqual(sr.run('grep -rn deploy docs 2>/tmp/err'), [])
        self.assertEqual(sr.run('grep -rn "deploy" docs > "/dev/null"'), [])


class Ceilings(unittest.TestCase):
    """Ways around a reader of typed text. Each is listed in docs/decisions.md; none is closed here."""

    def test_a_script_file_hides_the_command(self):
        self.assertNotIn('deliver.sh', sr.live('sh ./wrapper.sh'))

    def test_a_script_saved_as_a_note_and_run_in_the_next_call_hides_the_write(self):
        self.assertFalse(sr.shell_write(sr.write_texts("cat > /tmp/x.sh <<'EOF'\necho x > workspace.yaml\nEOF"), ['workspace.yaml']))

    def test_a_quoted_path_with_a_space_in_it_hides_the_file(self):
        self.assertFalse(sr.shell_write(sr.write_texts('cat a >> "/tmp/a b/workspace.yaml"'), ['workspace.yaml']))

    def test_a_name_built_at_run_time_hides_the_file(self):
        self.assertFalse(sr.shell_write('d=state; n=approvals; echo x > $d/$n.jsonl', NAMES))

    def test_a_directory_change_hides_the_ledger_and_the_control_folders(self):
        self.assertFalse(sr.shell_write('cd telemetry/events && echo x >> s1.jsonl', [r'telemetry/events/[^\s;&|<>"\']*\.jsonl'], raw=True))
        self.assertFalse(sr.shell_write('cd slots && echo x > tracker.md', [r'(?<![\w.-])slots/[^\s;&|<>"\']*'], raw=True))

    def test_a_git_name_set_by_a_file_or_an_environment_variable_is_not_seen(self):
        self.assertFalse(sr.sets_git_name('printf "[user]\\nname = X\\n" | git config --file /tmp/c --add user.email x'))
        self.assertFalse(sr.sets_git_name('GIT_AUTHOR_NAME=X git commit -m y'))

    def test_a_comment_is_not_an_argument_but_a_quoted_hash_is(self):
        self.assertEqual(sr.words('run a # b'), [['run', 'a']])
        self.assertEqual(sr.words('run "a # b"'), [['run', 'a # b']])

    def test_a_hash_inside_a_word_is_part_of_it_as_a_shell_reads_it(self):
        self.assertEqual(sr.words('run.py validate code#7'), [['run.py', 'validate', 'code#7']])
        self.assertEqual(sr.words('slot.py . code-host merge code#7 && echo $# x#y # gone'),
                         [['slot.py', '.', 'code-host', 'merge', 'code#7'], ['echo', '$#', 'x#y']])
        self.assertEqual(sr.words('run a\\ #b c'), [['run', 'a #b', 'c']])
        self.assertEqual(sr.words('#gone\nrun a'), [['run', 'a']])

    def test_another_language_hides_the_push(self):
        self.assertFalse(sr.push_bypass("python3 -c \"import subprocess as s; s.run(['git','pu'+'sh','--no-'+'verify'])\""))



class MAIN:
    """The reader as main had it before it followed bash's quoting, frozen here as the floor the reader may not read under."""

    @staticmethod
    def segments(text):
        out, cur, quote = [], '', None
        for ch in text:
            if quote:
                quote = None if ch == quote else quote
                cur += ch
            elif ch in '"\'':
                quote, cur = ch, cur + ch
            elif ch in sr.SEPARATORS and not (ch in '|&' and cur.endswith(('>', '<')) and not cur.endswith(('\\>', '\\<'))):
                out.append(cur)
                cur = ''
            else:
                cur += ch
        return [*out, cur]

    @staticmethod
    def uncommented(seg):
        quote, prev, escaped = None, ' ', False
        for i, ch in enumerate(seg):
            if escaped:
                escaped, ch = False, 'x'
            elif ch == '\\' and quote != "'":
                escaped = True
            elif quote:
                quote = None if ch == quote else quote
            elif ch in '"\'':
                quote = ch
            elif ch == '#' and prev.isspace():
                return seg[:i]
            prev = ch
        return seg

    @staticmethod
    def words(cmd):
        out = []
        for seg in MAIN.segments(cmd):
            try:
                toks = sr.shlex.split(MAIN.uncommented(seg))
            except ValueError:
                toks = []
                for t in seg.split():
                    if t.startswith('#'):
                        break
                    toks.append(t.strip('"\''))
            if toks:
                out.append(toks)
        return out


QUOTE_FORMS = ["echo \\' ; git push --force", 'echo "a\\"" ; git push --force', "echo $'x\\'' ; git push --force",
               'echo `a #b` ; git push --force', "echo $'a\\' #b' x; git push --force"]


class Quoting(unittest.TestCase):
    """The reader follows bash's quoting: a backslash outside single quotes, $'...' strings and backticks."""

    def test_bash_runs_the_command_after_each_form(self):
        for cmd in QUOTE_FORMS:
            with self.subTest(cmd):
                said = subprocess.run(['bash', '-c', cmd.replace('git push --force', 'echo RUNS')], capture_output=True,
                                      text=True).stdout
                self.assertIn('RUNS', said)

    def test_the_reader_sees_the_push_after_each_form(self):
        for cmd in QUOTE_FORMS:
            with self.subTest(cmd):
                self.assertIn(['git', 'push', '--force'], sr.words(cmd))

    def test_a_comment_is_cut_only_where_both_readings_find_one(self):
        self.assertEqual(sr.uncommented("echo $'a\\' #b' c"), "echo $'a\\' #b' c")
        self.assertEqual(sr.uncommented('echo `a #b` c'), 'echo `a #b` c')
        self.assertEqual(sr.uncommented('echo a #b'), 'echo a ')

    def test_the_reader_splits_where_either_reading_finds_a_separator_outside_quotes(self):
        self.assertEqual(sr.segments("echo $'a\\'; b' c"), ["echo $'a\\'", " b' c"])
        self.assertEqual(sr.segments('a `b; git push` c'), ['a `b', ' git push` c'])
        self.assertEqual(sr.feeds_a_pipe("echo \\| a | b"), [True, True, False])

    def test_a_random_sample_of_short_commands_never_reads_fewer_words_or_parts_than_main(self):
        pieces = ['a', 'b', ' ', ' ', ';', '|', '&', '"', "'", '\\', '#', '`', '$', '(', ')', '\n']
        rng = random.Random(64)
        for _ in range(400):
            cmd = ''.join(rng.choice(pieces) for _ in range(rng.randint(1, 10)))
            with self.subTest(cmd=cmd):
                self.assertGreaterEqual(sum(map(len, sr.words(cmd))), sum(map(len, MAIN.words(cmd))))
                self.assertGreaterEqual(len(sr.segments(cmd)), len(MAIN.segments(cmd)))
                self.assertEqual(len(sr.feeds_a_pipe(cmd)), len(sr.segments(cmd)))

if __name__ == '__main__':
    unittest.main()


class QuotedDownloadSplitTests(unittest.TestCase):
    def test_quoted_and_escaped_curl_wget_split_joined_output_path(self):
        spellings = (
            '"curl" -oslots/tracker.md https://x',
            "'curl' -oslots/tracker.md https://x",
            "$'curl' -oslots/tracker.md https://x",
            'c"url" -oslots/tracker.md https://x',
            'cu""rl -oslots/tracker.md https://x',
            r'c\url -oslots/tracker.md https://x',
            '"curl" -sSLoslots/tracker.md https://x',
            '"wget" -Oslots/tracker.md https://x',
            r'w\get -qOslots/tracker.md https://x',
            "$'wget' -oslots/tracker.md https://x",
        )
        control_pat = r'(?i:(?:(?<=[\s"\'=<>\(])|(?<=\./))slots/[^\s;&|<>"\']*)'
        for cmd in spellings:
            wt = sr.write_texts(cmd)
            self.assertIn(' slots/tracker.md', wt, cmd)
            self.assertTrue(sr.shell_write(wt, [control_pat], raw=True), cmd)
            self.assertTrue(sr.shell_write(wt, ['slots/tracker.md']), cmd)
