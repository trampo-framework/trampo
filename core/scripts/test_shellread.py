#!/usr/bin/env python3
"""The one reader of shell command text: what it sees as running, as a write onto a guarded file, and as a push
that skips git's hooks. The cases under Ceilings pass on purpose: they are what a text reader cannot see."""
import random
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import hooks  # noqa: E402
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
        for program in ('curl ', 'wget ', 'cp ', 'tee ', 'sed -i ', 'curl -o', 'curl -sSLox ', 'wget -Ox ', 'c"url" -oa ', '"$(curl ',
                        'eval c"url" ', "bash -c 'curl' "):
            cmd = program * (200_000 // len(program)) + self.P
            start = time.monotonic()
            sr.shell_write(cmd, NAMES)
            self.assertLess(time.monotonic() - start, 3, program)

    def test_the_commands_of_a_line_are_read_as_bash_quotes_them(self):
        for text, want in (('a "b c" d\\ e', [['a', 'b c', 'd e']]), ('a "x\\y\\$"', [['a', 'x\\y$']]), ("a $'b\\n' # c 'd\ne", [['a', 'b\n'], ['e']]),
                           ('a "$(b "c")" d', [['b', 'c'], ['a', '$()', 'd']]), ('a > f 2>&1 b', [['a', 'b']]), ('a > >(b) c', [['b'], ['a', 'c']]),
                           ('a \\\nb; c', [['a', 'b'], ['c']]), ('a "open', [['a', 'open']])):
            self.assertEqual(sr.commands(text), want, text)

    def test_a_descriptor_joined_to_a_redirect_is_no_word(self):
        for text, want in (('x 2>&1', ['x']), ('x {fd}>f', ['x']), ('x "2">f', ['x', '2']), ('x 2 >f', ['x', '2']), ('x 3<<E\nb\nE', ['x'])):
            self.assertEqual(sr.commands(text), [want], text)

    def test_a_command_says_whether_its_output_goes_to_a_file(self):
        for text in ('x >f', 'x >>f', 'x >|f', 'x 1>f', 'x &>f', 'x &>>f', 'x >&f', '>f x', 'x >f 2>&1', 'x 2 >f', 'x > >(b)'):
            self.assertTrue(sr.commands(text)[-1].writes, text)
        for text in ('x', 'x >/dev/null', 'x >&2', 'x 2>f', 'x <f', 'x 1>&2', 'x >&-', 'x {fd}>f', 'x "$(y >f)"', 'x &>/dev/null'):
            self.assertFalse(sr.commands(text)[-1].writes, text)

    def test_a_heredoc_is_read_as_the_shell_reads_it(self):
        for opener, end in (('E', 'E'), ("'END-1'", 'END-1'), ('\\E', 'E'), ('E"O"F', 'EOF'), ("$'E'", 'E'), ('"a b"', 'a b'), ('- E', '\tE'), ("''", '')):
            self.assertEqual(sr.commands(f"cat <<{opener} >n\ndon't\n{end}\nb c"), [['cat'], ['b', 'c']], opener)
        self.assertEqual(sr.commands('cat <<E\n"it\'s" $(b "c d") \\$(no) `e`\nE'), [['cat'], ['b', 'c d'], ['e']])
        self.assertEqual(sr.commands("cat <<A <<'B'\nit's $(a)\nA\n$(no)\nB\nc"), [['cat'], ['a'], ['c']])
        self.assertEqual(sr.commands('cat <<E\na \\\nE\nb\nE\nc'), [['cat'], ['c']])
        self.assertEqual(sr.commands('cat <<E\na \\\n\\\nE\nb\nE\nc'), [['cat'], ['c']])
        for text in ('echo $((1<<2))\nb\n2', 'echo ${x:1<<2}\nb\n2', 'a[1<<2]=3\nb\n2]=3', 'cat <<E\nb'):
            self.assertIn(['b'], sr.commands(text), text)

    def test_the_caller_may_say_which_heredoc_bodies_are_data(self):
        cmd, seen = "cd x && cat <<'E-1' > n\nb\nE-1\nz <<F\n$(c)\nF", []
        line, bodies = sr.split_heredocs(cmd, lambda o: seen.append((o.before, o.quote, o.delimiter, o.rest)) or o.quote)
        self.assertEqual(seen, [('cd x && cat ', "'", 'E-1', ' > n'), ('z ', '', 'F', '')])
        self.assertEqual((sr.commands(line), bodies), ([['cd', 'x'], ['cat'], ['z']], ['$(c)\n', '$(c)\n']))
        self.assertEqual([isinstance(b, sr.Expanded) for b in bodies], [True, False])
        self.assertEqual(sr.split_heredocs("cat <<'E'\nb\nE")[1], [])
        self.assertEqual(sr.split_heredocs("bash <<'E'\nb\nE")[1], ['b\n'])

    def test_each_command_the_shell_would_run_is_given_on_its_own(self):
        for cmd, want in (("bash <<'A'\nbash <<'B'\nx 1\nB\nx 2\nA", ['bash', 'bash', 'x 2', 'x 1']), ('cat <<E\nx 0 $(bash <<F\nx 1\nF\n)\nE', ['bash', 'bash', 'x 1']),
                          ("eval \"bash -c 'x 1; x 2'\"", ["eval bash -c 'x 1; x 2'", 'bash -c x 1; x 2', 'x 1', 'x 2']), ("trap 'x 1' EXIT", ['trap x 1 EXIT', 'x 1']),
                          ("cat <<'A' <<'B'\nx 1\nA\nx 2\nB", ['x 2']), ('cat <<E\nx 1', ['x 1'])):
            self.assertEqual([text for text, _ in sr.calls(cmd)], want, cmd)

    def test_a_heredoc_a_line_only_keeps_or_passes_on_is_data_and_its_substitutions_still_run(self):
        kept = ('cat > n', 'cd a && tee n', 'python3 core/scripts/event.py note', 'git commit -F -', 'tool --body "$(cat')
        run = ('bash', 'python3 -', 'ssh host', 'sudo tee n | sh', 'cat | sh', 'bash -c "$(cat', 'x "$(sort', 'cat; eval "$(cat', 'xargs')
        for lines, quote, want in ((kept, "'", 0), (kept, '', 1), (run, "'", 2), (run, '', 2)):
            for before in lines:
                word = "it's" if want < 2 else '2'
                cmd = f"{before} <<{quote}E{quote}\nx {word}\nx `x 1`\nE" + ('\n)"' if '$(' in before else '')
                found = [text for text, _ in sr.calls(cmd) if text.startswith('x ')]
                self.assertEqual('x 1' in found, want > 0, cmd)
                self.assertEqual('x ' + word in found, want > 1, cmd)

    def test_a_command_that_only_prints_is_left_out_unless_its_output_goes_to_a_file(self):
        for cmd in ('echo x', 'cat x 2>f', 'grep x f >/dev/null', '(echo x) > f'):
            self.assertEqual(sr.calls(cmd), [], cmd)
        for cmd in ('echo x > f', 'cat x >> "f"', 'echo x | sh', 'rg --pre ./x y'):
            self.assertNotEqual(sr.calls(cmd), [], cmd)

    def test_many_unclosed_heredocs_are_read_in_time(self):
        import time
        for unit in ('curl <<E\n', "cat <<'E'\n", 'cat <<E ', 'cat <<E\n$(cat <<F\n', 'sh -c a ', 'tee|'):
            cmd = unit * (200_000 // len(unit)) + '\n"curl" -o' + self.P
            for read in (lambda: sr.shell_write(cmd, NAMES), lambda: sr.write_texts(cmd), lambda: sr.live(cmd), lambda: sr.run(cmd), lambda: sr.calls(cmd)):
                start = time.process_time()
                read()
                self.assertLess(time.process_time() - start, 5, unit)

    def test_an_option_whose_value_starts_with_an_output_letter_names_no_output_file(self):
        P = self.P
        for cmd in (f'c"url" -H -o{P} https://x', f'c"url" -Ho{P} https://x', f'c"url" --output-dir {P} -O https://x', f'c"url" -d "a -o{P}" https://x'):
            self.assertEqual(sr.downloads_spelled_out(cmd), '', cmd)
        self.assertEqual(sr.downloads_spelled_out(f'c"url" -sSLo{P} https://x; w"get" -qO {P} https://x'), f'\ncurl -o {P}\nwget -o {P}')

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


class ContinuedLines(unittest.TestCase):
    def test_an_odd_number_of_backslashes_joins_two_lines(self):
        for text, want in (('a\\\nb', 'ab'), ('a \\\n\\\n b', 'a  b'), ('a\\\\\nb', 'a\\\\\nb'), ('a\\\\\\\nb', 'a\\\\b'), ('a\\\r\nb', 'a\\\r\nb'), ('a\nb\\', 'a\nb\\')):
            with self.subTest(text):
                self.assertEqual(sr.joined(text), want)

    def test_bash_runs_the_same_words_for_the_joined_form_when_nothing_in_it_confuses(self):
        stand_ins = 'say() { printf "[%s]" "$@"; }\nsay2() { say 2 "$@"; }\n'
        runs = lambda text: subprocess.run([shutil.which('bash'), '-c', stand_ins + text], capture_output=True, env={'PATH': '/nonexistent'}).stdout
        rng = random.Random(227)
        for _ in range(60):
            text = 'say a b; say2 c; ( say d ) | { say e f; }\nsay g'
            for _ in range(rng.randint(1, 3)):
                at = rng.randint(0, len(text))
                text = text[:at] + '\\' * rng.choice((1, 1, 2, 3)) + '\n' + text[at:]
            with self.subTest(text):
                self.assertIsNone(sr.CONFUSES.search(sr.joined(text)))
                self.assertEqual(runs(sr.joined(text)), runs(text))


class Grouped(unittest.TestCase):
    """The words and brackets that group, repeat, choose, negate or time a command are taken off it, in one place."""
    RUN = ('{ X; }', '{ X & }', '( X )', '(X)', '((X); :)', '! X', '! { X; }', 'time X', 'time -p { X; }', 'time -p (X)', 'coproc X', 'coproc { X; }',
           'coproc N { X; }', 'coproc N ( X )', 'for i in 1; do X; done', 'for ((i=0;i<1;i++)); do X; done', 'for i in 1; { X; }',
           'for i in 1\ndo\n  X\ndone', 'while X; do break; done', 'while :; do X; break; done', 'until X; do break; done',
           'until false; do X; break; done', 'select i in 1; do X; break; done <<< 1', 'if X; then :; fi', 'if :; then X; fi',
           'if false; then :; elif X; then :; fi', 'if false; then :; elif :; then X; fi', 'if false; then :; else X; fi',
           'f() { X; }; f', 'f () { X; }; f', 'f()\n{\n  X\n}\nf', 'f() ( X ); f', 'function f { X; }; f', 'function f() { X; }; f',
           'case a in a) X;; esac', 'case a in (a) X;; esac', 'case a in b|a) X;; esac', 'case a in (b|a) X;; esac',
           'case a in b) :;; a) X;; esac', 'case a in\n  a)\n    X\n    ;;\nesac', '( case a in a) X;; esac )',
           'if :; then case a in (a) X;; esac; fi', ': && { X; }', 'false || ( X )', ': | { X; }', ': ; { X; }', ': & { X; }',
           ': $(X)', ': "$(X)"', ': `X`', 'a=$( { X; } )', ': "$(if :; then X; fi)"', 'cat <<E\n$(X)\nE', '{ ( X ) }',
           '{ X; } > /dev/null', '{ :; X; :; }')
    TEXT = ('echo do X', 'echo { X }', 'echo then X', "echo '{ X; }'", 'echo "( X )"', 'git log --grep "( X )"', '# { X; }', ': # do X',
            "cat <<'E'\n{ X; }\nE", 'cat <<E\n( X )\nE', 'a=(X)', '{ a=(X); }', 'a+=(b X)', 'ls do {X} then', 'echo {X,b}', 'ls (b|X)',
            '[[ ( X ) ]]', 'if [[ ( X ) ]]; then :; fi', 'echo \\( X \\)')
    PUSH = ['git', 'push']

    def test_each_form_gives_the_command_it_runs(self):
        for form in self.RUN:
            for outer in ('X', '{ X\n}', '( X\n)', 'if :; then X\nfi', 'g() { X\n}; g'):
                cmd = outer.replace('X', form).replace('X', 'say a "b c"')
                with self.subTest(cmd):
                    self.assertIn(['say', 'a', 'b c'], sr.words(cmd))

    def test_bash_runs_the_command_in_each_form(self):
        for form in self.RUN:
            with self.subTest(form):
                script = 'exec 9>&1 >/dev/null 2>&1\nsay() { printf "[%s]" "$@" >&9; }\n' + form.replace('X', 'say a "b c"') + '\nwait'
                said = subprocess.run(['bash', '-c', script], capture_output=True, text=True).stdout
                self.assertIn(said, ('[a][b c]', '') if form.startswith('coproc') else ('[a][b c]',))  # bash 3.2 has no coproc

    def test_words_that_only_look_like_a_group_stay_text(self):
        for form in self.TEXT:
            with self.subTest(form):
                self.assertNotIn(['say', 'a'], sr.words(form.replace('X', 'say a')))

    def test_a_push_outside_a_group_is_read_once_in_its_own_folder(self):
        for cmd in ('cd a && git push > /dev/null; cd b && git push', 'cd a && { x; }; cd b && git push', '(cd a && x); git push'):
            with self.subTest(cmd):
                self.assertEqual(*([w for w in read(cmd) if w[:2] == self.PUSH] for read in (sr.words, sr.typed_words)))

    def test_the_folder_a_group_enters_comes_before_the_push_in_it(self):
        for cmd in ('{ cd a; git push; }', '(cd a && git push)', 'if cd a; then git push; fi'):
            with self.subTest(cmd):
                self.assertEqual(sr.words(cmd)[-2:], [['cd', 'a'], self.PUSH])

    def test_the_checks_answer_as_they_do_for_the_command_alone(self):
        for cmd in ('git update-ref refs/remotes/origin/main HEAD', 'git branch -D -r origin/main', 'git remote set-url origin x', 'git status'):
            for form in self.RUN:
                with self.subTest(form.replace('X', cmd)):
                    self.assertEqual(sr.moves_team_copy(form.replace('X', cmd)), sr.moves_team_copy(cmd))
        for form in self.RUN:
            with self.subTest(form):
                self.assertTrue(sr.sets_git_name(form.replace('X', 'git config user.name A')))
                self.assertFalse(sr.sets_git_name(form.replace('X', 'git config --get user.name')))
                self.assertTrue(hooks.spawn_why(form.replace('X', 'claude --bg x'), HERE))
                self.assertIsNone(hooks.spawn_why(form.replace('X', 'echo claude --bg x'), HERE))


class Folders(unittest.TestCase):
    """placed() gives each command the folder it runs in: a group's `cd` stays or ends with the group, as in bash."""
    # @ is a stand-in that says its folder; the words after the bar are the folders, in the order the text has them
    STATES = {
        'cd b; (@); @': 'b b', '(@); cd b; @': '. b', '(cd b; @); @': 'b .', '(cd b); (@)': '.', '(cd a; @); (cd b; @)': 'a b', '((cd b); @); @': '. .',
        '{ @; }; cd b; @': '. b', '{ cd b; @; }; @': 'b b', 'cd b; { @; }; @': 'b b',
        'if :; then @; fi; cd b': '.', 'if :; then cd b; @; fi; @': 'b b', 'if cd b; then @; fi; @': 'b b', 'if false; then cd a; else @; fi; { @; }': '. ?',
        'if false; then cd a; elif :; then cd b; @; fi; { @; }': 'b ?', 'if :; then @; else cd b; @; fi': '. b',
        'for i in 1; do @; done; cd b; @': '. b', 'for i in 1; do cd b; @; done; @': 'b b', 'while cd b; do @; break; done; @': 'b b',
        'case a in a) @;; esac; cd b': '.', 'case a in b) cd a;; a) @;; esac': '.', 'case a in (a) cd b; @;; esac; @': 'b b', '(case a in a) cd b;; esac); @': '.',
        'f() { @; }; f; cd b; @': '? b', 'f() { @; }; cd b; f': '?', 'cd b; f() { @; }; f': 'b', 'f() { cd b; @; }; f; { @; }': 'b ?', 'f() ( cd b; @ ); f; @': 'b .',
        'f() { (:); cd b; }; (@)': '?', 'f() { (@); cd b; @; }; f; { @; }': '. b ?', '{ (:); cd b; }; (@)': 'b',
        'function f { @; }; cd b; f': '?', ': $(@); cd b; @': '. b', ': "$(cd b; @)"; @': 'b .', 'cd b; : `@`; @': 'b b', 'a=$(cd b; @); { @; }': 'b .',
        '{ cd b; @; } | cat; @': 'b .', ': | { cd b; @; }; @': 'b .', 'cd b | cat; @': '.', 'cd b & @': '.', ': && cd b & @': '.', 'cd a && { cd b; } & @': '.',
        'cd b || :; @': 'b', 'false || cd b; { @; }': '?', 'case a in a) cd b;; *) cd a;; esac; (@)': '?', 'if :; then cd b; else cd b; fi; (@)': 'b', 'cd "b" 2>/dev/null; (@)': 'b', 'cd -P b; (@)': 'b', 'cd -- b; (@)': 'b', 
        '! cd b; @': 'b', 'time -p (cd b; @); @': 'b .', 'cd a; cd ../b; (@)': 'a/../b'}

    TOP = '/w'

    def numbered(self, text):
        """The text with each @ made a call that says its own number."""
        parts = text.split('@')
        return parts[0] + ''.join(f'say {n}{p}' for n, p in enumerate(parts[1:]))

    def told(self, cmd):
        return {int(toks[1]): folder for folder, toks, _ in sr.placed(cmd, self.TOP) if toks[0] == 'say'}

    def bash(self, cmd):
        script = f'exec 9>&1 >/dev/null 2>&1\nHERE={self.TOP}\nsay() {{ echo "$1 $HERE" >&9; }}\ncd() {{ HERE="$HERE/${{@: -1}}"; }}\n{cmd}\nwait'
        said = subprocess.run(['bash', '-c', script], capture_output=True, text=True).stdout
        return {int(n): folder for n, folder in (line.split(' ', 1) for line in said.splitlines())}

    def test_each_state_has_its_folder(self):
        for text, want in self.STATES.items():
            with self.subTest(text):
                cmd = self.numbered(text)
                self.assertEqual([self.told(cmd)[n] for n in range(text.count('@'))],
                                 [None if w == '?' else self.TOP if w == '.' else f'{self.TOP}/{w}' for w in want.split()])

    def test_bash_runs_each_command_in_the_folder_it_is_given(self):
        rng = random.Random(236)
        forms = ('{ X; }', '( X )', 'if :; then X; fi', 'if false; then X; else X; fi', 'for i in 1; do X; done', 'f() { X; }; f', 'f() ( X ); f',
                 ': $(X)', ': "$(X)"', 'case a in (b) X;; (a) X;; esac', '{ X; } | cat', ': | { X; }', 'X || X', 'X && X', '! X')

        def text(depth):
            parts = [rng.choice(('@', '@', 'cd a', 'cd b', 'cd ..')) if not depth or rng.random() < .4 else
                     ''.join(text(depth - 1) if ch == 'X' else ch for ch in rng.choice(forms)) for _ in range(rng.randint(1, 3))]
            return '; '.join(parts)
        lines = [*self.STATES, *(text(2) for _ in range(150))]
        for line in lines:
            cmd = self.numbered(line)
            with self.subTest(cmd):
                told = self.told(cmd)
                for n, folder in self.bash(cmd).items():
                    self.assertIn(told[n], (None, folder))

    def test_a_line_with_no_group_is_read_as_typed(self):
        rng = random.Random(237)
        parts = ('cd a', 'git push', 'x "( y )"', "x '{ y; }'", 'echo do x', 'x > f', 'a=(b c)', 'x {a,b}', 'x # ( y )')
        for _ in range(200):
            cmd = ''.join(rng.choice(parts) + rng.choice(('; ', ' && ', ' | ', ' || ', '\n')) for _ in range(rng.randint(1, 5)))
            with self.subTest(cmd):
                self.assertEqual(sr.words(cmd), sr.typed_words(cmd))

if __name__ == '__main__':
    unittest.main()
