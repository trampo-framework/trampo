#!/usr/bin/env python3
"""The gate and the shell agree on where a heredoc, a comment and a quote end: what runs after one is read as a command."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import hooks  # noqa: E402
import shellread  # noqa: E402

READ = 'cat .env'
WRITE = 'echo x > constitution.md'
ODD_BLANKS = ('\r', '\v', '\f', '\x1c', '\x85', '\u00a0', '\u2003', '\u2028', '\u3000')
FIRST, LAST = 'echo M"1"M', 'echo M"2"M'
# text that ends before the shell thinks it does: what stands for {} runs
HIDDEN = {
    'a plain note': "cat <<'E'\nhi\nE\n{}",
    'an opener in a parameter': "cat ${{x:+<<'E'\n}}\n{}\nE",
    'an opener in a quoted parameter': "cat \"${{x:+<<'E'}}\"\n{}\nE",
    'an opener in a string': "echo \"<<'E'\"\n{}\nE",
    'an opener in a comment': "echo hi # <<'E'\n{}\nE",
    'a here-string': "cat <<<'E'\n{}\nE",
    'a shift': "echo $((1<<2))\n{}\n2",
    'a shift in (( ))': "((1<<2))\n{}\n2",
    'an opener whose substitution ends on its line': "x=$(cat <<'E')\n{}\nE",
    'an opener whose backquotes end on its line': "x=`cat <<'E'`\n{}\nE",
    'backquotes that end in the body': "x=`cat <<'E'\nhi\n`\n{}\nE",
    'an empty note': "cat <<'E'\nE\n{}\nE",
    'a delimiter with more behind its quotes': "cat <<'E'%\nhi\nE%\n{}\nE",
    'a quote in a comment': "echo hi # '\n{}",
    'a quote in a comment and one after': "echo hi # it's\n{}\necho '",
    'a double quote in a comment': 'echo hi # "\n{}',
    'a plain comment that ends in a backslash': 'echo hi # \\\n{}',
    'a comment that ends in a backslash': "echo hi # it's \\\n{}",
    'an odd quote in a note': "cat > n.md <<'E' ; date\nit isn't so\nE\n{}",
    'an odd double quote in a note': "cat > n.md <<'E' ; date\n6\" wide\nE\n{}",
    'an odd quote in a note the shell expands': "cat > n.md <<E ; date\nit isn't so\nE\n{}",
    'an odd quote in a commit message': "git add n.md && git commit -q -F - <<'END-1'\nit isn't so\nEND-1\n{}",
    'an escaped quote in a string': 'echo "\\""; {}',
    'an escaped quote in $\'...\'': "echo $'\\''; {}",
    'a quote in a string in a substitution': "echo \"$(echo \"it's\")\"; {}",
    'a comment in a program given to a shell': "bash -c 'echo hi # \"\n{}'",
    'a comment in a script on standard input': "bash <<'E'\necho hi # '\n{}\nE",
    'a comment in a substitution': "x=$(echo hi # '\n{} >&2\n)",
    'a note in a group in a group': "((cat <<'E'; ls) )\nit's\nE\n{}",
    'a delimiter after a line with only a backslash': "cat > n.md <<E\nit's\n\\\nE\n{}\n'\nE",
    'a comment on a continued line': "echo \\\n# '\n{}",
    'a comment that backquotes end': "echo `echo # it's`; {}",
    'a double quote in a string in a quoted substitution': "echo \"$(echo 'a\"')\"\n{}",
    'a double quote in $\'...\' in a quoted substitution': "echo \"$(echo $'a\"')\"\n{}",
    **{f'{ch!r} in the delimiter': f"cat <<'E'{ch}-\nhi\nE{ch}-\n{{}}\nE" for ch in ODD_BLANKS},
    **{f'{ch!r} after the delimiter': f"cat <<'E'{ch}\nhi\nE{ch}\n{{}}\nE" for ch in ODD_BLANKS},
    **{f'{ch!r} before a #': f'echo hi{ch}# ; {{}}' for ch in ODD_BLANKS},
}
# only one of the two shells runs what follows
HIDDEN_IN_ONE = {
    'a substitution that ends in the body': "x=$(cat <<'E'\na) b\n{}\nE\n)",
    'an opener in an array': "a=(<<'E')\n{}\nE",
    'an odd quote in a note in a substitution': "x=$(cat <<'E'\nit's\nE\n)\n{} #'",
    'a string that backquotes end': "echo `echo x' `\n{}",
    'a quote in a parameter in a string': "echo \"${{x:-'}}\"$\"\\\"\"; {} # '",
    'a # in a sum': 'echo $((#x)); {}',
    'a quote in a sum': "((x='1))\n{}",
    'a quote in (( ))': "((1 # '\n))\n{}",
}
TEXT = {
    'a note': "cat > n.md <<'E'\n{}\nE",
    'a note with an odd quote': "cat > n.md <<'E'\nit isn't so\n{}\nE",
    'a note with Windows line ends': "cat > n.md <<'E'\r\nit isn't so\r\n{}\r\nE\r\n",
    'a commit message': "git commit -q -F - <<'E'\nIt isn't so\n\n{}\nE",
    'a commit message with a carriage return': "git commit -q -F - <<'E'\r\nIt isn't so\r\n{}\r\nE\r\n",
}
EVERYDAY = (
    "ls # don't",
    "ls # don't\ngit status",
    "git commit -m \"it isn't so\" && git status",
    "git commit -m 'it isn'\\''t so' && git status",
    "git add n.md && git commit -q -F - <<'E'\nIt isn't so\nE\ngit status",
    "git commit -m \"$(cat <<'E'\nIt isn't so (yet)\n\n1) one\n2) two\nE\n)\" && git status",
    "git status\r\nls # don't\r\necho done\r\n",
    "echo \"say \\\"hi\\\"\"; ls",
    "echo $((1 << 2)); ls # it's",
    "python3 - <<'E'\n# don't\nprint('hi')\nE\nls",
    "grep -n \"it's\" n.md | head # don't",
    "cat <<'END-1'\nit isn't so\nEND-1\nls",
    "awk '{print $1}' n.md; sed -n '1,3p' n.md # it's",
)
SAID = ('The rule moved -> `{}`', "Move the rule to `{}`, it isn't here", 'cp the note into `{}`', 'mv old text to `{}`; keep the rest', 'Run `cp a.md {}` first', 'Run `echo x > {}` first',
        '`mv a {}` (see #12)', 'Ran `tee {}`')
SAYING = {
    'a commit message': lambda s: "git commit -m '" + s.replace("'", "'\\''") + "'",
    'a commit message in double quotes': lambda s: 'git commit -m "' + s.replace('`', '\\`') + '"',
    'a commit message on standard input': lambda s: f"git commit -F - <<'EOF'\n{s}\n\n{s}\nEOF",
    'a note': lambda s: f"cat > notes.md <<'EOF'\n# Notes\n\n{s}\nEOF",
    'a note and a command': lambda s: f"cat > notes.md <<'EOF'\n{s}\nEOF\nwc -l notes.md # it's",
    'a search': lambda s: "grep -n '" + s.replace("'", '.') + "' notes.md | head",
}

HANDED = {
    'a group': "{{\nbash\n}} <<'E'\n{}\nE",
    'round brackets': "(\nbash\n) <<'E'\n{}\nE",
    'an if': "if true; then\nbash\nfi <<'E'\n{}\nE",
    'a loop': "while read -r l; do\neval \"$l\"\ndone <<'E'\n{}\nE",
    'a function': "k() {{\nbash\n}}\nk <<'E'\n{}\nE",
    'a variable': "S=/bin/bash\n$S <<'E'\n{}\nE",
    'the name of the shell itself': "\"$BASH\" <<'E'\n{}\nE",
    'another shell': "tcsh <<'E'\n{}\nE",
    'a pipe that goes on after the note': "cat <<'E' |\n{}\nE\nbash",
    'a line before the opener': "bash \\\n<<'E'\n{}\nE",
}


class Gate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.ws = testenv.workspace(Path(cls.tmp.name) / 'ws', extra='hooks:\n  secret-read: block\n')

    def why(self, cmd, tool='Bash', **given):
        return hooks.gate_why({'tool_name': tool, 'tool_input': given or {'command': cmd}, 'cwd': str(self.ws), 'session_id': 'c1'})

    def test_a_read_or_a_write_that_runs_after_text_is_refused(self):
        for name, form in {**HIDDEN, **HIDDEN_IN_ONE}.items():
            for run in (READ, WRITE):
                with self.subTest(name, run=run):
                    self.assertIsNotNone(self.why(form.format(run)))
            with self.subTest(name, run='secret_what'):
                self.assertTrue(hooks.secret_what('Bash', {'command': form.format(READ)}, str(self.ws)))

    def test_the_same_forms_pass_with_nothing_to_refuse(self):
        for name, form in {**HIDDEN, **HIDDEN_IN_ONE}.items():
            with self.subTest(name):
                self.assertIsNone(self.why(form.format('ls')))

    def test_every_check_gains(self):
        for run in ('git push --no-verify', 'git config user.name X', 'launchctl load x'):
            for form in ("echo hi # '\n{}", "cat > n.md <<'E' ; date\nit isn't so\nE\n{}", "cat <<'E'\nE\n{}\nE",
                         "cat <(cat <<'E'\nF\n\"(\" )\n\n{}\nE", "cat <(cat <<E\n)\n'\n#\nE\n) && {}\n2"):
                with self.subTest(run, form=form):
                    self.assertEqual(bool(self.why(run)), bool(self.why(form.format(run))))

    def test_a_read_or_a_write_in_a_substitution_is_refused(self):
        for run in (READ, WRITE, 'cat ".env"', 'echo x > "constitution.md"', "echo x >> 'constitution.md'", 'cp n.md constitution.md', 'echo x | tee constitution.md',
                    'curl -o constitution.md http://x.invalid'):
            for form in ('x=`{}`', 'x="`{}`"', 'x=$({})', 'x="$({})"', 'echo `{}`'):
                with self.subTest(form, run=run):
                    self.assertIsNotNone(self.why(form.format(run)))

    def test_a_write_in_backquotes_through_a_variable_set_before_them_is_refused(self):
        self.assertIsNotNone(self.why('F=constitution.md; x=`echo x > $F`'))

    def test_a_substitution_that_only_names_a_control_file_passes(self):
        for cmd in ('x=`wc -l constitution.md`', 'x=`echo hi`; ls constitution.md', 'echo x > n.md; y=`cat constitution.md`'):
            with self.subTest(cmd):
                self.assertIsNone(self.why(cmd))

    def test_what_the_shell_reads_as_text_passes(self):
        for name, form in TEXT.items():
            with self.subTest(name):
                self.assertIsNone(self.why(form.format(WRITE)))

    def test_markdown_that_names_a_control_file_in_backquotes_passes(self):
        for name in ('AGENTS.md', 'workspace.yaml', 'constitution.md'):
            for said in SAID:
                for form, write in SAYING.items():
                    with self.subTest(form, said=said, name=name):
                        self.assertIsNone(self.why(write(said.format(name))))
        for name in ('AGENTS.md', 'workspace.yaml', 'constitution.md'):
            for said in SAID[:4]:
                with self.subTest('the body of a pull request', said=said, name=name):
                    self.assertIsNone(self.why(f"gh pr create --title x --body-file - <<'EOF'\n{said.format(name)}\nEOF"))

    def test_a_heredoc_is_read_wherever_the_shell_that_gets_it_stands(self):
        for name, form in HANDED.items():
            for body in ("echo a # '\n{}", "echo a # it's\n{} # it's", "cat <<'F'\r-\nhi\nF\r-\n{}\nF"):
                for run in (READ, WRITE):
                    with self.subTest(name, body=body, run=run):
                        self.assertIsNotNone(self.why(form.format(body.format(run))))

    def test_a_line_that_goes_on_after_the_opener_may_hand_the_heredoc_to_a_shell(self):
        self.assertIsNotNone(self.why(f"cat <<'E' \\\n| bash\nx=`{WRITE}`\nE"))

    def test_nested_backquotes_run(self):
        for form in ('echo `echo \\`{}\\``', 'echo "`echo \\`{}\\``"', 'echo `echo \\`echo \\\\\\`{}\\\\\\`\\``'):
            for run in (READ, WRITE, 'cp f constitution.md'):
                with self.subTest(form, run=run):
                    self.assertIsNotNone(self.why(form.format(run)))
            with self.subTest(form, run='ls'):
                self.assertIsNone(self.why(form.format('ls')))

    def test_only_an_option_that_takes_a_text_keeps_a_heredoc_from_a_shell(self):
        body = f"echo a # '\n{READ}"
        for line in ("bash --rcfile - <<'E'", "bash --init-file - <<'E'", "x --file - <<'E'", "x --body-file - <<'E' | cat", "bash -c bash --body-file - <<'E'"):
            with self.subTest(line):
                self.assertIsNotNone(self.why(f'{line}\n{body}\nE'))

    def test_backquotes_in_a_heredoc_the_shell_expands_run(self):
        for said in ('Run `cp a.md {}` first', 'Run `echo x > {}` first'):
            for form in ('gh pr create --body-file - <<EOF\n{}\nEOF', 'cat > notes.md <<EOF\n{}\nEOF'):
                with self.subTest(form, said=said):
                    self.assertIsNotNone(self.why(form.format(said.format('constitution.md'))))

    def test_everyday_commands_pass(self):
        for cmd in EVERYDAY:
            with self.subTest(cmd):
                self.assertIsNone(self.why(cmd))

    def test_each_command_of_a_batch_is_a_text_of_its_own(self):
        batch = 'mcp__x__ctx_batch_execute'
        self.assertIsNotNone(self.why('', batch, commands=['ls', {'command': f"echo hi # '\n{WRITE}"}]))
        self.assertIsNone(self.why('', batch, commands=["ls # don't", {'command': "echo 'hi'"}]))
        self.assertIsNone(self.why('', 'mcp__x__ctx_execute', language='python', code=f"x = 1 # '\n'''\n{WRITE[:4]}\n'''"))


def shells():
    return [(name, path) for name in ('bash', 'zsh') if (path := shutil.which(name))]


class TheShellItself(unittest.TestCase):
    """Runs harmless markers and holds every reading of the text against what ran."""

    def ran(self, shell, cmd):
        with tempfile.TemporaryDirectory() as folder:
            said = subprocess.run([shell, *(['-f'] if shell.endswith('zsh') else []), '-c', cmd], cwd=folder, capture_output=True, timeout=20,
                                  stdin=subprocess.DEVNULL, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}).stdout.decode(errors='replace')
        return {mark for mark in ('M1M', 'M2M') if mark in said}

    def read(self, cmd):
        texts = [cmd, *shellread.as_shells_read(cmd)]
        return [{toks[1] for toks in shellread.commands(text) if toks[:1] == ['echo'] and toks[1:2] in (['M1M'], ['M2M'])} for text in texts]

    def check(self, form):
        cmd = form.replace('{}', FIRST) + '\n' + LAST
        for name, path in shells():
            with self.subTest(cmd, shell=name):
                self.assertLessEqual(self.ran(path, cmd), set().union(*self.read(cmd)))

    def setUp(self):
        missing = {'bash', 'zsh'} - {name for name, _ in shells()}
        if len(missing) == 2:
            self.skipTest('neither bash nor zsh is installed')

    def test_a_shell_that_is_not_here_is_named(self):
        missing = sorted({'bash', 'zsh'} - {name for name, _ in shells()})
        if missing:
            self.skipTest(f'{" and ".join(missing)} not installed: these tests did not ask it')

    def test_no_reading_misses_what_a_shell_runs(self):
        for form in {**HIDDEN, **HIDDEN_IN_ONE}.values():
            if 'git ' not in form:
                self.check(form.replace('{{', '{').replace('}}', '}').replace(' ; date', ''))

    def test_white_space_in_and_around_a_delimiter(self):
        for ch in (' ', '\t', *ODD_BLANKS):
            for form in (f"cat <<'E'{ch}\nhi\nE{ch}\n{{}}\nE", f"cat <<{ch}'E'\n{{}}\nE", f"cat <<'E'\nhi\nE{ch}\n{{}}\nE", f"cat <<E{ch}x\nhi\nE{ch}x\n{{}}\nE"):
                self.check(form)

    def test_the_reading_corrected_for_the_shell_finds_the_heredoc_the_shell_finds(self):
        for ch in ODD_BLANKS:
            cmd = f"cat <<'E'{ch}-\nhi\nE{ch}-\n{FIRST}\nE\n{LAST}"
            with self.subTest(repr(ch)):
                self.assertIn({'M1M', 'M2M'}, self.read(cmd)[1:])
                for _, path in shells():
                    self.assertEqual({'M1M', 'M2M'}, self.ran(path, cmd))

    def test_openers_in_each_place(self):
        for form in ("x=$(cat <<'E'\n{}\nE\n)", "x=`cat <<'E'\n{}\nE\n`", "(cat <<'E')\n{}\nE", "{ cat <<'E'; }\n{}\nE", "[[ 1 <<'E' ]]\n{}\nE",
                     "[[ -n x ]] <<'E'\n{}\nE", "[[ x =~ <<'E' ]]\n{}\nE", "echo $[1<<2]\n{}\n2", "cat <(cat <<'E'\nhi\n)\n{}\nE", "a[1<<2]=3\n{}\n2]=3",
                     "echo \\<<'E'\n{}\nE", "echo hi#<<'E'\n{}\nE", "x=$(cat <<'E'\nhi\nE)\n{}\nE\n)", "cat <<\\\n'E'\n{}\nE", "for ((i=1;i<1<<2;i++)); do :; done\n{}\n2",
                     "echo a[1]<<'E'\nit's\nE\n{}", "x=$(cat <<'E')\nit's\nE\n{}", "x=$(cat <<'E')\n'\nE\n{}\n'", "case x in x) cat <<'E';; esac\nit's\nE\n{}"):
            self.check(form)


if __name__ == '__main__':
    unittest.main()
