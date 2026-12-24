#!/usr/bin/env python3
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import parts  # noqa: E402
import slot  # noqa: E402

ROOT = HERE.parent.parent
SCRIPT = HERE / 'parts.py'
INDEPENDENT = ('planning', 'practices')
CHECK = re.compile(r'python3 \$\{CLAUDE_PLUGIN_ROOT\}/core/scripts/parts\.py --ws \. check ([\w-]+)')


def run(ws, part):
    r = subprocess.run([sys.executable, '-B', str(SCRIPT), '--ws', str(ws), 'check', part], capture_output=True, text=True,
                       timeout=60, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / 'ws'
        self.ws.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def yaml(self, text):
        (self.ws / 'workspace.yaml').write_text(f'storage: git\n{text}')

    def test_a_listed_part_is_on(self):
        self.yaml('parts:\n  - mode-card\n  - runbooks\n')
        self.assertEqual(run(self.ws, 'mode-card'), (0, ''))

    def test_a_part_left_out_is_off_and_the_person_is_told_how_to_turn_it_on(self):
        self.yaml('parts:\n  - runbooks\n')
        code, said = run(self.ws, 'mode-run')
        self.assertEqual(code, 1)
        for words in ('mode-run', '`parts:`', 'workspace.yaml', '  - mode-run', 'a person', 'approver', 'Stop here',
                      'Do not edit workspace.yaml yourself'):
            self.assertIn(words, said)

    def test_a_part_a_listed_part_depends_on_is_on(self):
        self.yaml('parts:\n  - mode-card\n')
        for part in ('planning', 'practices'):
            self.assertEqual(run(self.ws, part)[0], 0, part)
        self.assertEqual(run(self.ws, 'runbooks')[0], 1)

    def test_parts_wins_over_the_older_modes_list(self):
        self.yaml('modes:\n  - run\nparts:\n  - mode-card\n')
        self.assertEqual(run(self.ws, 'mode-run')[0], 1)

    def test_it_cannot_tell_and_lets_the_skill_go_on(self):
        cases = {
            'no workspace here': None,
            'only the older modes list, which never listed every part': 'modes:\n  - card\n',
            'an empty parts list': 'parts: []\n',
            'no list at all': 'team: x\n',
            'parts is not a list': 'parts: mode-card\n',
        }
        for why, text in cases.items():
            with self.subTest(why):
                (self.ws / 'workspace.yaml').unlink(missing_ok=True)
                if text is not None:
                    self.yaml(text)
                self.assertEqual(run(self.ws, 'runbooks'), (0, ''))

    def test_a_missing_workspace_folder_is_not_a_refusal(self):
        self.assertEqual(run(self.ws / 'nowhere', 'runbooks')[0], 0)

    def test_a_name_that_is_not_a_part_name_or_not_shipped_is_not_a_refusal(self):
        self.yaml('parts:\n  - runbooks\n')
        for name in ('../x', 'mode-card/../../etc', 'MODE-CARD', '', 'a' * 41, 'mode-nope', 'core'):
            with self.subTest(name):
                code, said = run(self.ws, name)
                self.assertEqual(code, 0)
                self.assertNotIn('Stop here', said)

    def test_a_linked_huge_or_unreadable_workspace_file_is_not_a_refusal(self):
        real = Path(self.tmp.name) / 'real.yaml'
        real.write_text('parts:\n  - runbooks\n')
        (self.ws / 'workspace.yaml').symlink_to(real)
        self.assertEqual(run(self.ws, 'mode-run')[0], 0, 'a link is not followed')
        (self.ws / 'workspace.yaml').unlink()
        self.yaml('parts:\n  - runbooks\n' + '#' * (parts.CAP + 10) + '\n')
        self.assertEqual(run(self.ws, 'mode-run')[0], 0, 'over the cap')
        (self.ws / 'workspace.yaml').write_bytes(b'parts:\n  - runbooks\n\xff\xfe\n')
        self.assertEqual(run(self.ws, 'mode-run')[0], 0, 'not text')


class SkillsAsk(unittest.TestCase):
    def skills(self, top):
        return sorted(top.glob('skills/*/SKILL.md'))

    def test_every_part_skill_checks_its_own_part_first(self):
        for top in sorted(d for d in (ROOT / 'modules').iterdir() if d.is_dir() and d.name not in INDEPENDENT):
            for f in self.skills(top):
                with self.subTest(f.relative_to(ROOT).as_posix()):
                    body = f.read_text().split('---', 2)[2].strip()
                    first = body.split('\n\n')[0]
                    self.assertEqual(CHECK.findall(first), [top.name], first)
                    self.assertIn('stop', first)

    def test_the_core_and_the_independent_parts_never_check(self):
        tops = [ROOT / 'core'] + [ROOT / 'modules' / p for p in INDEPENDENT]
        for f in (f for top in tops for f in self.skills(top)):
            self.assertNotIn('parts.py', f.read_text(), f.relative_to(ROOT).as_posix())


class Listing(unittest.TestCase):
    def test_parts_first_then_the_older_modes(self):
        self.assertEqual(common.chosen_parts({'parts': ['mode-card'], 'modes': ['run']}), ['mode-card'])
        self.assertEqual(common.chosen_parts({'modes': ['card', 'run']}), ['mode-card', 'mode-run'])
        self.assertEqual(common.chosen_parts({}), [])
        self.assertEqual(common.chosen_parts({'parts': [], 'modes': ['card']}), ['mode-card'])

    def test_the_slots_follow_either_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            new = testenv.workspace(Path(tmp) / 'new', storage='files', extra='parts:\n  - mode-card\n')
            old = testenv.workspace(Path(tmp) / 'old', storage='files', extra='modes:\n  - card\n')
            self.assertEqual(slot.used(new), slot.used(old))
            self.assertTrue(slot.used(new)['code-host'])
            self.assertEqual(slot.used(new), slot.needed_by(['mode-card']))


if __name__ == '__main__':
    unittest.main()
