import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import hooks  # noqa: E402
import setup  # noqa: E402

GATE = setup.TYPING
HELD = {
    'send-keys': 'tmux send-keys -t other "y" Enter',
    'the short verb': 'tmux send -t other "y" Enter',
    'a socket option': 'tmux -L work send-keys -t other y',
    'a paste': 'tmux load-buffer note.txt; tmux paste-buffer -t other',
    'the short paste': 'tmux pasteb -t other',
    'a full path': '/usr/local/bin/tmux send-keys -t other y',
    'env': 'env X=1 tmux send-keys -t other y',
    'sudo': 'sudo tmux send-keys -t other y',
    'inside bash -c': 'bash -c \'tmux send -t other "y" Enter\'',
    'a pipe': 'echo y | tmux load-buffer - && tmux paste-buffer -t other',
    'a new line': 'ls\ntmux send-keys -t other y',
    'a split line': 'tmux \\\n  send-keys -t other y',
    'a subshell': '(tmux send-keys -t other y)',
    'screen stuff': 'screen -S other -X stuff "y"',
    'screen paste': 'screen -S other -p 0 -X paste .',
    'a keystroke': 'osascript -e \'tell application "System Events" to keystroke "y"\'',
    'a key code': "osascript -e 'tell application \"System Events\"' -e 'key code 36' -e 'end tell'",
}
FREE = {
    'list panes': 'tmux list-panes -a',
    'read a pane': 'tmux capture-pane -p -t send',
    'a command that only starts like the verb': "tmux new-session -d -s w 'cd app; parcel serve'",
    'the verb inside an argument': "tmux new-session -d -s w 'build; send report'",
    'load a buffer': 'tmux load-buffer note.txt',
    'look a key up': 'tmux list-keys | grep send-keys',
    'a screen named stuff': 'screen -S stuff -X quit',
    'a screen log file': 'screen -S srv -X logfile paste.log',
    'a commit message': "git commit -q --allow-empty -m 'Say why tmux send-keys and osascript keystroke are gated'",
    'a search': "git grep -n 'tmux send-keys' docs",
    'an issue text': 'code-tool issue create --body "Why (tmux send-keys) waits; tmux send-keys types"',
    'a note': "cat > notes.md <<'EOF'\ntmux send-keys -t other y\nEOF",
    'a name in code': "python3 - <<'EOF'\nkeystroke = 1\nkeycode = 36\nEOF",
    'a variable': 'keycode=3 npm test',
    'a program named so': 'keystroke-counter --help',
    'a dialog': "osascript -e 'display notification \"done\"'",
}

class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws', storage='files')
        self.cfg = setup.SHIPPED

    def why(self, command):
        return hooks.gated_why(self.ws, self.cfg, {'session_id': 's1', 'cwd': str(self.ws)}, command)


class TheShippedGate(Case):
    def test_a_command_that_types_into_another_window_waits_for_a_yes(self):
        for name, command in HELD.items():
            with self.subTest(name):
                self.assertIn(f'"{GATE}" is a gated action', self.why(command) or 'passed')

    def test_reading_a_window_and_writing_about_the_commands_go_on(self):
        for name, command in FREE.items():
            with self.subTest(name):
                self.assertIsNone(self.why(command))

    def test_long_commands_are_judged_in_time(self):
        pattern = re.compile(self.cfg['gated_commands'][GATE])
        for name, text in {'spaces': 'tmux ' + ' ' * 30000, 'screens': 'screen ' + '-X ' * 10000, 'variables': 'a=b ' * 7500,
                           'sockets': 'tmux ' + '-L ' * 10000, 'folders': 'a/' * 15000, 'scripts': 'osascript ' + 'key ' * 7500}.items():
            with self.subTest(name):
                began = time.process_time()
                self.assertIsNone(pattern.search(text))
                self.assertLess(time.process_time() - began, 0.3)

    def test_the_backstop_says_there_is_none_in_the_record(self):
        self.assertIn('none in the record itself', self.cfg['backstops'][GATE])
        self.ws = testenv.workspace(self.ws, storage='files', extra=''.join(
            f'{key}:\n  {GATE}: {entries[GATE]}\n' for key, entries in setup.SHIPPED.items()))
        self.assertEqual(common.config(self.ws)['gated_commands'], setup.SHIPPED['gated_commands'])
        fails, warns = doctor.check(self.ws)
        self.assertEqual([w for w in fails + warns if GATE in w], [])


class LinesToCopy(unittest.TestCase):
    def test_the_rules_print_both_lines_as_setup_writes_them(self):
        rules = (Path(setup.CORE) / 'protocols/gates.md').read_text()
        for key in ('gated_commands', 'backstops'):
            with self.subTest(key):
                self.assertIn(f'\n    {key}:\n      {GATE}: {setup.SHIPPED[key][GATE]}\n', rules)


if __name__ == '__main__':
    unittest.main()
