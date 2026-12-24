#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import approval  # noqa: E402
import hooks  # noqa: E402
import runtime  # noqa: E402
from test_approval import Case  # noqa: E402

ROOT = HERE.parent.parent
# history keeps its words: the changelog and the decisions log say what was and why it went
HISTORY = {ROOT / 'CHANGELOG.md', ROOT / 'docs' / 'decisions.md'}
PI = re.compile(r'\bPi\b')


class NothingShips(unittest.TestCase):
    def test_no_pi_package_or_extension(self):
        self.assertFalse((ROOT / 'pi').exists())
        self.assertFalse((ROOT / 'package.json').exists())

    def test_no_doc_names_pi(self):
        docs = [ROOT / 'README.md', ROOT / 'AGENTS.md', *ROOT.glob('docs/**/*.md'), *ROOT.glob('core/**/*.md'),
                *ROOT.glob('modules/**/*.md')]
        named = [str(p.relative_to(ROOT)) for p in docs if p not in HISTORY and PI.search(p.read_text(encoding='utf-8'))]
        self.assertEqual(named, [])


class NoPiTranscript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_a_pi_shaped_typed_record_is_not_a_typed_input(self):
        text = '\n'.join(json.dumps(e) for e in (
            {'type': 'session', 'id': 'sit-1'},
            {'type': 'custom', 'customType': 'trampo-typed', 'data': {'sha': approval.sha('yes')}},
            {'type': 'message', 'message': {'role': 'user', 'content': 'yes'}, 'timestamp': '2026-12-20T00:00:00Z'}))
        self.assertEqual(approval.typed(text), [])

    def test_a_claude_typed_line_still_counts(self):
        line = json.dumps({'type': 'user', 'origin': {'kind': 'human'}, 'message': {'role': 'user', 'content': 'yes'},
                           'timestamp': '2026-12-20T00:00:00Z', 'sessionId': 'sit-1'})
        self.assertEqual([t['text'] for t in approval.typed(line)], ['yes'])

    def test_no_pi_folder_is_a_transcript_root(self):
        pi = Path(self.tmp.name) / 'pi-agent'
        with mock.patch.dict(os.environ, {'PI_CODING_AGENT_DIR': str(pi), 'PI_CODING_AGENT': '1', 'PI_SESSION_ID': 'x'}):
            roots = approval.transcripts_dirs()
        self.assertTrue(roots)
        self.assertFalse(any(str(r).startswith(os.path.realpath(pi)) for r in roots), roots)

    def test_only_the_claude_folder_spelling_is_read(self):
        ws = Path(self.tmp.name) / 'ws'
        ws.mkdir()
        dirs = approval.project_dirs(ws, top=self.tmp.name)
        self.assertFalse(any(d.name.startswith('--') for d in dirs), dirs)

    def test_a_timestamp_prefixed_file_is_not_a_sittings_transcript(self):
        ws = Path(self.tmp.name) / 'ws'
        ws.mkdir()
        top = Path(self.tmp.name) / 'top'
        folder = top / re.sub(r'[^A-Za-z0-9]', '-', os.path.realpath(ws))
        folder.mkdir(parents=True)
        (folder / '20261220T000000_sit-1.jsonl').write_text('planted')
        self.assertEqual(approval.sitting_transcripts(ws, 'sit-1', top=top), [])
        (folder / 'sit-1.jsonl').write_text('real')
        self.assertEqual(approval.sitting_transcripts(ws, 'sit-1', top=top), ['real'])

    def test_the_pi_session_variable_names_no_transcript(self):
        f = Path(self.tmp.name) / 'x.jsonl'
        with mock.patch.dict(os.environ, {'PI_SESSION_FILE': str(f)}):
            self.assertEqual(hooks.given_transcripts({}), [])


class SkillFoldersAgree(unittest.TestCase):
    def test_the_skill_path_pattern_names_exactly_the_skill_folders(self):
        named = set(re.search(r'\(\?:([^)]*)\)/skills/', hooks.SKILL_PATH.pattern).group(1).split('|'))
        self.assertEqual({'.' + n + '/skills' for n in named}, set(approval.SKILL_DIRS))

    def test_every_path_the_skill_pattern_matches_has_a_control_label(self):
        for d in approval.SKILL_DIRS:
            path = f'{d}/aaa/f'
            self.assertTrue(hooks.SKILL_PATH.fullmatch(path), path)
            self.assertIsNotNone(approval.control_label(path), path)


class GateStillRefuses(Case):
    # a step that raises is swallowed in the real gate entry, so only the exit status shows a skip

    def entry(self, cmd):
        data = {'session_id': 'c1', 'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': cmd},
                'cwd': str(self.ws), 'transcript_path': testenv.sitting(self.ws, 'c1')}
        return subprocess.run([sys.executable, '-B', str(HERE / 'hooks.py'), 'gate'], input=json.dumps(data), text=True,
                              capture_output=True, cwd=self.ws, timeout=60)

    def test_a_stray_skill_folder_beside_a_control_write_is_still_refused(self):
        for stray in ('.pi/skills/aaa/f', '.other/skills/aaa/f'):
            for cmd in (f'echo x > {stray}; echo y > slots/evil', f'echo x > {stray}; echo y > workspace.yaml',
                        f'echo x > {stray}; echo y > agents/a.yaml', f'echo x > {stray}; ./deliver.sh sessions/r.txt'):
                r = self.entry(cmd)
                self.assertEqual(r.returncode, 2, (cmd, r.stdout, r.stderr))

    def test_written_controls_never_holds_an_empty_label(self):
        labels, _ = hooks.written_controls(self.ws, 'echo x > .pi/skills/aaa/f; echo y > slots/evil')
        self.assertNotIn(None, labels)


class NoPiRuntime(unittest.TestCase):
    def test_pi_is_an_unknown_runtime(self):
        rows, why = runtime.sessions('pi')
        self.assertIsNone(rows)
        self.assertNotIn('not supported', why)
        self.assertIn('no list of background sessions', why)


if __name__ == '__main__':
    unittest.main()
