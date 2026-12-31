#!/usr/bin/env python3
import re
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import event  # noqa: E402
import mode_texts  # noqa: E402
import review_judge  # noqa: E402
import run  # noqa: E402
import setup  # noqa: E402

ROOT = HERE.parent.parent
NAMES = ['adhoc', 'agents', 'card', 'coordinator', 'review', 'run', 'runbooks', 'triage']
OURS = re.compile(r'\$\{CLAUDE_PLUGIN_ROOT\}/(modules/[\w-]+/modes/([\w-]+)\.md)')
TEAMS = re.compile(r"(?<![\w/-])modes/([\w-]+)\.md")
CARD_PATH = '`<full path of the card text>` is `${CLAUDE_PLUGIN_ROOT}/modules/mode-card/modes/card.md`'
SKILLS = sorted([*ROOT.glob('core/skills/*/SKILL.md'), *ROOT.glob('modules/*/skills/*/SKILL.md')])


def flat(rel):
    return ' '.join((ROOT / rel).read_text().split())


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def put(self, rel, text):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        return f


class Place(unittest.TestCase):
    def test_each_text_is_in_its_own_part_under_modes_and_no_part_seeds_one(self):
        self.assertEqual(sorted(mode_texts.ours()), [f'{n}.md' for n in NAMES])
        self.assertEqual([p.as_posix() for p in ROOT.glob('*/**/seeds/modes')], [])
        for f in ROOT.glob('modules/*/module.md'):
            self.assertNotIn('modes/', f.read_text().split('---')[1], f)

    def test_setup_puts_none_in_a_workspace_in_lite_either(self):
        for kind in ('lite', 'full'):
            self.assertEqual([rel for rel in setup.seed_files({'setup': kind}) if rel.startswith('modes/')], [])


class Named(unittest.TestCase):
    def test_a_skill_that_sends_to_a_text_names_ours_and_then_the_teams(self):
        sent = set()
        for f in SKILLS:
            text = ' '.join(f.read_text().split())
            for rel, name in OURS.findall(text.replace(CARD_PATH, '')):
                with self.subTest(f, name=name):
                    self.assertTrue((ROOT / rel).is_file())
                    self.assertRegex(text, re.escape(f'`${{CLAUDE_PLUGIN_ROOT}}/{rel}`')
                                     + rf", then the team's `modes/{name}\.md` if it exists: the team's words win\b")
                    sent.add(name)
        self.assertEqual(sorted(sent), NAMES)

    def test_a_skill_that_names_the_teams_file_also_names_ours(self):
        for f in SKILLS:
            text = f.read_text()
            ours = {name for _, name in OURS.findall(text)}
            judged = {'review'} if f.parent.name == 'review-agent' else set()
            self.assertEqual(sorted(set(TEAMS.findall(OURS.sub('', text))) - ours - judged), [], f)

    def test_no_text_says_that_the_team_edits_it_and_those_that_did_say_where_the_teams_words_stand(self):
        for name, f in mode_texts.ours().items():
            text = ' '.join(f.read_text().split())
            if name not in ('agents.md', 'review.md', 'run.md'):
                self.assertIn(f"What the team adds or decides otherwise stands in the workspace's `modes/{name}`: read it after this one, "
                              'and it wins.', text)
            self.assertNotRegex(text, r'(?i)team edits (it|this file)|edits? (to )?this file')

    def test_no_doc_says_that_a_workspace_holds_the_text_itself(self):
        for f in [*ROOT.glob('docs/wiki/*.md'), ROOT / 'docs/writing-a-module.md', *ROOT.glob('modules/*/*.md'), *SKILLS]:
            self.assertNotRegex(' '.join(f.read_text().split()), r'seeds/modes|once (setup|it) (has|is) copied|once they are copied', f)


class Worker(Case):
    def test_the_brief_asks_for_the_full_path_of_ours_and_the_controller_is_given_it(self):
        self.assertIn('`<full path of the card text>`', flat('modules/mode-run/templates/brief.md'))
        self.assertIn("the team's `modes/card.md` if it exists", flat('modules/mode-run/templates/brief.md'))
        self.assertIn(CARD_PATH, flat('modules/mode-run/skills/controller/SKILL.md'))

    def test_a_workers_sandbox_lets_it_read_ours_and_not_write_it(self):
        tree = Path(self.tmp.name).resolve() / 'tree'
        tree.mkdir()
        files = run.sandbox(self.ws, 'W-1', tree)['filesystem']
        for f in mode_texts.ours().values():
            for folder in (f, *f.parents):
                self.assertNotIn(str(folder), files['denyRead'])
                self.assertNotIn(str(folder), files['allowWrite'])


class Hashes(Case):
    def with_ours(self, text):
        f = Path(self.tmp.name) / 'review.md'
        f.write_text(text)
        return unittest.mock.patch.object(mode_texts, 'ours', return_value={'review.md': f})

    def test_a_change_of_ours_or_of_the_teams_text_changes_each_hash(self):
        for told in (event.modes_sha, review_judge.fingerprint):
            with self.subTest(told.__name__):
                with self.with_ours('ours\n'):
                    alone = told(self.ws)
                    self.assertEqual(alone, told(self.ws))
                    added = self.put('modes/review.md', 'the team\n')
                    both = told(self.ws)
                    self.assertNotEqual(alone, both)
                with self.with_ours('ours, newer\n'):
                    self.assertNotIn(told(self.ws), (alone, both))
                    added.unlink()
                    self.assertNotIn(told(self.ws), (alone, both))


if __name__ == '__main__':
    unittest.main()
