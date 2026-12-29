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
    'a second verb': r'tmux select-window -t other \; send-keys y',
    'through its own shell': "tmux run-shell 'tmux -L work send-keys -t other y'",
    'a full path': '/usr/local/bin/tmux send-keys -t other y',
    'inside bash -c': 'bash -c \'tmux send -t other "y" Enter\'',
    'inside eval': "eval 'tmux send-keys -t other y'",
    'env': 'env X=1 tmux send-keys -t other y',
    'env by its path': '/usr/bin/env -u TMUX tmux send-keys -t other y',
    'a variable set before': 'X=1 tmux send-keys -t other y',
    'sudo': 'sudo -u robin tmux send-keys -t other y',
    'sudo without a prompt': 'sudo -n tmux send-keys -t other y',
    'timeout': 'timeout -k 5 10s tmux send-keys -t other y',
    'xargs': 'echo y | xargs -I {} tmux send-keys -t other {}',
    'a pipe': 'echo y | tmux load-buffer - && tmux paste-buffer -t other',
    'a new line': 'ls\ntmux send-keys -t other y',
    'a split line': 'tmux \\\n  send-keys -t other y',
    'a subshell': '(tmux send-keys -t other y)',
    'a substitution': 'x=$(tmux send-keys -t other y)',
    'a loop': 'for p in 1 2; do tmux send-keys -t $p y; done',
    'a condition': 'if true; then tmux send-keys -t other y; fi',
    'screen stuff': 'screen -S other -X stuff "y"',
    'screen paste': 'screen -S other -p 0 -X paste .',
    'a keystroke': 'osascript -e \'tell application "System Events" to keystroke "y"\'',
    'a key code': "osascript -e 'tell application \"System Events\"' -e 'key code 36' -e 'end tell'",
    'a keystroke on lines of its own': "osascript -e 'tell application \"System Events\"\nkeystroke \"y\"\nend tell'",
    'a keystroke in a heredoc': "osascript <<'EOF'\ntell application \"System Events\"\nkeystroke \"y\"\nend tell\nEOF",
}
FREE = {
    'list panes': 'tmux list-panes -a',
    'read a pane': 'tmux capture-pane -p -t other',
    'a window named send': 'tmux capture-pane -p -t send',
    'a new window': 'tmux new-session -d -s work',
    'load a buffer': 'tmux load-buffer note.txt',
    'look a key up': 'tmux list-keys | grep send-keys',
    'list screens': 'screen -ls',
    'a screen named stuff': 'screen -S stuff -X quit',
    'a dialog': "osascript -e 'display notification \"done\"'",
    'a commit message': "git commit -q --allow-empty -m 'Say why tmux send-keys and osascript keystroke are gated'",
    'a search': "git grep -n 'tmux send-keys' docs",
    'a search in a file': "/usr/bin/grep -n 'osascript.*keystroke' notes.md",
    'an issue text': 'code-tool issue create --body "Why (tmux send-keys) waits; tmux send-keys types"',
    'a file named so': 'python3 tools/tmux.py send-keys',
    'a note': "cat > notes.md <<'EOF'\ntmux send-keys -t other y\nEOF",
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
        for name, text in {'wrappers': 'env ' * 5000, 'options': '-u env ' * 5000, 'variables': 'A=/x/env ' * 5000, 'folders': 'a/' * 10000,
                           'verbs': 'tmux ' + 'x; ' * 5000, 'sockets': 'tmux ' + '-L -L ' * 5000, 'screens': 'screen ' + '-X ' * 2000,
                           'scripts': 'osascript ' + 'key ' * 5000}.items():
            with self.subTest(name):
                began = time.process_time()
                self.assertIsNone(pattern.search(text))
                self.assertLess(time.process_time() - began, 1)

    def test_the_backstop_says_there_is_none_in_the_record(self):
        self.assertIn('none in the record itself', self.cfg['backstops'][GATE])
        self.ws = testenv.workspace(self.ws, storage='files', extra=''.join(
            f'{key}:\n  {GATE}: {entries[GATE]}\n' for key, entries in setup.SHIPPED.items()))
        self.assertEqual(common.config(self.ws)['gated_commands'], setup.SHIPPED['gated_commands'])
        fails, warns = doctor.check(self.ws)
        self.assertEqual([w for w in fails + warns if GATE in w], [])


if __name__ == '__main__':
    unittest.main()
