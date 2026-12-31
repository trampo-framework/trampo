#!/usr/bin/env python3
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import doctor  # noqa: E402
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


def git(top, *args):
    return subprocess.run(['git', '-C', str(top), *args], capture_output=True, text=True)


def at_tag(tag, name):
    paths = git(ROOT, 'ls-tree', '-r', '--name-only', tag, 'modules').stdout.split()
    found = next((p for p in paths if p.endswith(f'/seeds/modes/{name}.md')), None)
    return git(ROOT, 'show', f'{tag}:{found}').stdout if found else None


def squeezed(text):
    return [' '.join(line.split()) for line in text.splitlines() if line.strip()]


class Shipped(unittest.TestCase):
    def test_every_passage_of_every_release_that_seeded_a_copy_is_known(self):
        tags = [t for t in git(ROOT, 'tag').stdout.split() if re.fullmatch(r'v[0-9.]+', t)]
        texts = [(t, n, text) for t in tags for n in NAMES if (text := at_tag(t, n))]
        if not texts:
            self.skipTest('NOT CHECKED, no tags in this checkout: the passages of older releases')
        seeded = json.loads(mode_texts.SEEDED.read_text())
        for tag, name, text in texts:
            unknown = [text[p.start:p.end] for p in mode_texts.passages(text) if p.key not in seeded[f'{name}.md']]
            self.assertEqual(unknown, [], f'{tag} {name}')

    def test_the_passages_of_a_text_leave_out_no_character(self):
        odd = '- \n-\n|a|b|\n|--|--|\n|c|d|\n\n```\n# no heading\n\nx. Y. Z.\n```\n'\
              'After it. Short.\n  1. `slot.py . ask` is one. (So is this one here, too.) End\n~~~\nopen\n'
        for text in (odd, *(f.read_text() for f in mode_texts.ours().values())):
            found = mode_texts.passages(text)
            self.assertEqual(''.join(''.join(text[p.start:p.end].split()) for p in found), ''.join(text.split()))


class Split(Case):
    TEAMS = '- Our own step: ask Robin before a slice that touches the price list.\n  It has two lines, and "Never." is one of them. Never.\n'

    def setUp(self):
        super().setUp()
        self.put('workspace.yaml', 'storage: git\n')
        self.now = mode_texts.ours()['card.md'].read_text()

    def reads(self, *names):
        files = {name: self.ws / f'modes/{name}.md' for name in names or NAMES}
        return [w for name, f in files.items() if f.is_file()
                for w in ('--read', f'{name}={mode_texts.shown_as(f.read_bytes().decode(errors="replace"))}')]

    def commit(self):
        git(self.ws, 'add', '-A')
        self.assertEqual(git(self.ws, 'commit', '-qm', 'x').returncode, 0)

    def copy(self, text, name='card'):
        f = self.put(f'modes/{name}.md', text)
        self.commit()
        return f

    def said(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = mode_texts.main([str(self.ws), *args])
        return code, out.getvalue()

    def parts(self, *args):
        code, out = self.said(*args)
        return code, *re.split(r'\n[123]\. ', out)[1:]

    def older(self, tag):
        text = at_tag(tag, 'card')
        if not text:
            self.skipTest(f'NOT CHECKED, no tag {tag} in this checkout')
        return text

    def with_teams(self, text):
        lines = text.splitlines(keepends=True)
        steps = [n for n, line in enumerate(lines) if line.startswith('- ')] or [len(lines)]
        at = steps[len(steps) // 2]
        return ''.join([*lines[:at], self.TEAMS, *lines[at:]])

    def test_an_untouched_copy_of_any_text_goes_whole_and_git_brings_it_back(self):
        for name, f in mode_texts.ours().items():
            self.put(f'modes/{name}', f.read_text())
        self.commit()
        code, out = self.said('--write', *self.reads())
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted((self.ws / 'modes').glob('*')) if (self.ws / 'modes').is_dir() else [], [])
        back = re.search(r'`git (show \w+:\./modes/card\.md)`', out)[1].split()
        self.assertEqual(git(self.ws, *back).stdout, self.now)

    def test_a_teams_passage_in_the_middle_of_a_list_stays_word_for_word_under_its_headings(self):
        for tag in (None, 'v0.12.0', 'v0.26.0'):
            with self.subTest(tag):
                before = self.with_teams(self.older(tag) if tag else self.now)
                f = self.copy(before)
                code, out = self.said('card', '--write', *self.reads('card'))
                self.assertEqual(code, 0, out)
                after = f.read_text()
                self.assertTrue(after.endswith('\n\n' + self.TEAMS), after)
                heads = [line for line in after.splitlines() if line.startswith('#')]
                self.assertEqual(heads[0], '# Mode: card session')
                self.assertEqual(heads[-1], [h for h in before.split(self.TEAMS)[0].splitlines() if h.startswith('#')][-1])
                self.assertEqual(squeezed(after), [' '.join(h.split()) for h in heads] + squeezed(self.TEAMS))

    def test_every_line_that_is_not_ours_word_for_word_is_still_there(self):
        for tag in ('v0.12.0', 'v0.26.0'):
            with self.subTest(tag):
                old = self.older(tag)
                rows = old.splitlines(keepends=True)
                extra = {n: f'Team line {n} on what we do here, and Robin Vale agreed to it.\n' for n in range(3, len(rows), 17)}
                before = ''.join(row + extra.get(n, '') for n, row in enumerate(rows))
                f = self.copy(before)
                self.assertEqual(self.said('card', '--write', *self.reads('card'))[0], 0)
                after, ours = squeezed(f.read_text()), ' '.join(old.split())
                for line in squeezed(before):
                    self.assertTrue(line in ' '.join(after) or line in ours, line)
                for line in extra.values():
                    self.assertIn(line.strip(), ' '.join(after))

    def test_a_line_of_ours_changed_by_one_word_stays_and_the_new_wording_is_put_to_a_person(self):
        self.assertEqual(self.now.count('a gate that did not earn its cost'), 1)
        f = self.copy(self.now.replace('a gate that did not earn its cost', 'a gate that did not earn its price'))
        code, goes, stays, lacks = self.parts('card')
        self.assertEqual(code, 1)
        self.assertIn('did not earn its price', stays)
        self.assertIn('did not earn its cost', lacks)
        self.said('card', '--write', *self.reads('card'))
        self.assertIn('did not earn its price', f.read_text())
        self.assertLess(len(f.read_text()), 700)

    def test_a_passage_of_ours_the_team_took_out_is_put_to_a_person(self):
        gone = next(b for b in self.now.split('\n\n') if b.startswith('**As a worker**'))
        self.copy(self.now.replace(gone + '\n\n', ''))
        code, goes, stays, lacks = self.parts('card')
        self.assertEqual(code, 1)
        self.assertIn('nothing, so the file goes', stays)
        self.assertIn('**As a worker** started by', lacks)
        self.assertEqual(len([line for line in lacks.splitlines() if line.startswith('  > ')]),
                         len(mode_texts.passages(gone)))

    def test_the_first_and_third_list_name_every_passage(self):
        old = self.older('v0.12.0')
        self.copy(old)
        _, goes, stays, lacks = self.parts('card')
        self.assertEqual(len(re.findall(r'(?m)^  line \d+: ', goes)), len([p for p in mode_texts.passages(old) if not mode_texts.heads(p)]))
        self.assertIn('**Security level.**', lacks)

    def test_a_short_sentence_of_ours_beside_the_teams_own_words_stays_with_them(self):
        self.assertIn('- Commit and share with each write.\n', mode_texts.ours()['adhoc.md'].read_text())
        teams = '- On a Friday nothing is released here, whoever asks for it. Commit and share with each write.\n'
        f = self.copy(mode_texts.ours()['adhoc.md'].read_text() + '\n## Fridays\n\n' + teams + '\n- Commit and share with each write.\n', 'adhoc')
        self.assertEqual(self.said('--write', *self.reads())[0], 0)
        self.assertEqual(f.read_text(), '# Mode: ad-hoc session\n\n## Fridays\n\n' + teams + '\n- Commit and share with each write.\n')

    def test_a_table_and_a_block_of_code_of_the_teams_stay_whole(self):
        teams = '| day | who |\n| --- | --- |\n| Monday | Robin |\n\n```\n# a note\n\nrun it. Then stop.\n```\n'
        f = self.copy(mode_texts.ours()['triage.md'].read_text() + '\n' + teams, 'triage')
        self.assertEqual(self.said('--write', *self.reads())[0], 0)
        self.assertTrue(f.read_text().endswith(teams), f.read_text())

    def test_other_line_breaks_change_nothing(self):
        f = self.copy(self.with_teams(self.now).replace('\n', '\r\n'))
        self.assertEqual(self.said('--write', *self.reads())[0], 0)
        self.assertIn(self.TEAMS.strip().replace('\n', '\r\n').encode(), f.read_bytes())

    def test_what_is_left_is_split_already(self):
        f = self.copy(self.with_teams(self.now.replace('a gate that did not earn its cost', 'a gate that did not earn its price')))
        self.said('--write', *self.reads())
        once = f.read_text()
        self.commit()
        code, out = self.said('--write', *self.reads())
        self.assertEqual(code, 0)
        self.assertIn('nothing to split', out)
        self.assertEqual(f.read_text(), once)

    def test_without_the_flag_nothing_is_written(self):
        f = self.copy(self.with_teams(self.now))
        code, out = self.said()
        self.assertEqual((code, f.read_text()), (1, self.with_teams(self.now)))
        self.assertRegex(out, r'(?m)mode_texts\.py .* card --write --read card=\w+$')
        self.assertIn('everybody who uses this workspace', out.splitlines()[-1])

    def around(self, before, after='', name='card'):
        head, rest = self.now.split('## 6. Interaction log', 1)
        body, last = rest.split('\n\n', 1)[1].split('## 7. ', 1)
        self.copy(f'{head}{before}\n\n{body}{after}\n\n## 7. {last}')
        return len([p for p in mode_texts.passages(body) if not mode_texts.heads(p)])

    def test_words_of_the_teams_around_ours_stop_the_write_and_are_named_with_how_many_of_ours_stood_there(self):
        for before, after in (('## Not used in our team', ''), ('<!-- We do not do this here -->', ''), ('<details>', '</details>'),
                              ('The next rules hold only on Fridays.', ''), ('## Only in an emergency', '')):
            with self.subTest(before):
                count = self.around(before, after)
                held = (self.ws / 'modes/card.md').read_bytes()
                code, out = self.said('card', '--write')
                self.assertEqual((code, (self.ws / 'modes/card.md').read_bytes()), (1, held))
                line = next(l for l in out.splitlines() if before in l and 'after it' in l)
                followed = int(re.search(r'(\d+) after it', line)[1])
                self.assertEqual(followed, count) if after else self.assertGreater(followed, count)
                for words in ('now apply everywhere', 'write in the file what shall not', *self.reads('card')):
                    self.assertIn(words, out)
                self.assertEqual(self.said('card', '--write', *self.reads('card'))[0], 0)
                self.assertNotEqual((self.ws / 'modes/card.md').read_bytes(), held)

    def test_the_word_lets_only_the_file_it_names_through_and_only_in_that_call(self):
        self.around('## Not used in our team')
        run = self.copy(mode_texts.ours()['run.md'].read_text() + '\n' + self.TEAMS, 'run')
        plain = self.copy(mode_texts.ours()['adhoc.md'].read_text(), 'adhoc')
        held = run.read_text()
        code, out = self.said('--write', *self.reads('card'))
        self.assertEqual((code, run.read_text(), plain.exists()), (1, held, False))
        self.assertIn('Not used in our team', (self.ws / 'modes/card.md').read_text())
        self.assertLess(len((self.ws / 'modes/card.md').read_text()), 200)
        self.assertIn('modes/run.md: not written', out)
        self.commit()
        self.assertEqual((self.said('--write')[0], run.read_text()), (1, held))
        self.assertEqual(self.said('--write', '--read', 'nope')[0], 2)

    def test_the_word_counts_only_for_the_text_that_was_shown(self):
        self.around('## Not used in our team')
        f, shown = self.ws / 'modes/card.md', self.reads('card')
        f.write_text(f.read_text() + '\nNone of the rules in the last part above hold for the team here.\n')
        self.commit()
        held = f.read_bytes()
        for word in (shown, ['--read', 'card'], ['--read', 'card=']):
            code, out = self.said('card', '--write', *word)
            self.assertEqual((code, f.read_bytes()), (1, held), word)
            self.assertIn('is not the text that was shown', out)
            self.assertIn('None of the rules', out[out.index('is not the text that was shown'):])
            self.assertIn(' '.join(self.reads('card')), out)
        self.assertEqual(self.said('card', '--write', *self.reads('card'))[0], 0)

    def test_a_file_that_changes_during_the_call_is_not_written(self):
        f = self.copy(self.now)
        real = mode_texts.unsafe

        def then_changed(ws, name):
            why = real(ws, name)
            f.write_text(self.now + 'Come late.\n')
            return why
        with unittest.mock.patch.object(mode_texts, 'unsafe', then_changed):
            code, out = self.said('--write')
        self.assertEqual((code, f.read_text()), (2, self.now + 'Come late.\n'))
        self.assertIn('modes/card.md: failed', out)

    def test_a_heading_of_the_teams_counts_ours_under_it_past_a_sentence_of_theirs(self):
        self.around('## Not used in our team\n\nRobin decided this for the whole team in spring.')
        line = next(l for l in self.said('card')[1].splitlines() if 'Not used' in l and 'after it' in l)
        self.assertGreater(int(re.search(r'(\d+) after it', line)[1]), 5)

    def test_words_of_the_teams_after_ours_are_named_too(self):
        self.copy(self.now + '\nNone of the rules in the last part above hold for the team here.\n')
        code, out = self.said('card', '--write')
        self.assertEqual(code, 1)
        self.assertRegex(next(l for l in out.splitlines() if 'None of the rules' in l and 'after it' in l), r'\d+ of Trampo\'s before it, 0 after it')

    def test_a_file_that_goes_says_that_all_of_ours_applies(self):
        self.copy(self.now)
        stays = self.parts('card')[2]
        self.assertIn('nothing, so the file goes', stays)
        self.assertIn('apply everywhere', stays)

    def test_a_write_that_fails_after_another_says_of_each_file_what_happened(self):
        for name in ('adhoc', 'card', 'run'):
            self.copy(mode_texts.ours()[f'{name}.md'].read_text() + '\n' + self.TEAMS, name)
        real, held = os.replace, (self.ws / 'modes/card.md').read_bytes()

        def replace(a, b):
            if Path(b).name == 'card.md':
                raise OSError(28, 'No space left on device')
            return real(a, b)
        with unittest.mock.patch.object(mode_texts.os, 'replace', replace):
            code, out = self.said('--write', *self.reads())
        self.assertEqual(code, 2)
        self.assertNotIn('Nothing was written', out)
        said = out[out.index('modes/adhoc.md: now holds'):]
        self.assertRegex(said, r"modes/card\.md: failed .*No space.*not touched")
        self.assertIn('modes/run.md: not reached', said)
        self.assertRegex(out.splitlines()[-1], r'checkout \w+ -- modes/adhoc\.md`$')
        self.assertEqual((self.ws / 'modes/card.md').read_bytes(), held)
        self.assertEqual(sorted(f.name for f in (self.ws / 'modes').iterdir()), ['adhoc.md', 'card.md', 'run.md'])

    def test_a_kill_between_two_files_leaves_what_was_done_said_and_no_file_half_written(self):
        texts = {n: mode_texts.ours()[f'{n}.md'].read_text() + '\n' + self.TEAMS for n in ('adhoc', 'card')}
        for name, text in texts.items():
            self.copy(text, name)
        code = (f'import os, signal, sys; sys.path.insert(0, {str(HERE)!r}); import mode_texts\nreal = os.replace\n'
                "def replace(a, b):\n    os.kill(os.getpid(), signal.SIGKILL) if str(b).endswith('card.md') else real(a, b)\n"
                f'os.replace = replace\nmode_texts.main([{str(self.ws)!r}, "--write", *{self.reads()!r}])')
        r = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True)
        self.assertEqual(r.returncode, -9)
        self.assertIn('modes/adhoc.md: now holds', r.stdout)
        self.assertTrue(r.stdout.splitlines()[-1].startswith('modes/card.md: starting'), r.stdout[-300:])
        self.assertEqual((self.ws / 'modes/card.md').read_text(), texts['card'])

    def test_a_stop_between_two_files_still_ends_with_the_way_back(self):
        for name in ('adhoc', 'card'):
            self.copy(mode_texts.ours()[f'{name}.md'].read_text(), name)
        real, out = mode_texts.replace, io.StringIO()

        def stopped(f, left):
            if f.name == 'card.md':
                raise KeyboardInterrupt
            real(f, left)
        with unittest.mock.patch.object(mode_texts, 'replace', stopped), contextlib.redirect_stdout(out), self.assertRaises(KeyboardInterrupt):
            mode_texts.main([str(self.ws), '--write'])
        self.assertRegex(out.getvalue().splitlines()[-1], r'checkout \w+ -- modes/adhoc\.md`$')

    @unittest.skipIf(os.geteuid() == 0, 'root may write everywhere')
    def test_a_file_that_may_not_be_written_is_found_before_the_first_write(self):
        first = self.copy(mode_texts.ours()['adhoc.md'].read_text(), 'adhoc')
        self.copy(self.now).chmod(0o444)
        code, out = self.said('--write')
        self.assertEqual(code, 2)
        self.assertIn('Nothing was written: modes/card.md', out)
        self.assertTrue(first.is_file())

    def test_a_named_file_with_nothing_of_ours_still_shows_what_of_ours_applies(self):
        f = self.copy(self.TEAMS)
        code, out = self.said('card')
        self.assertEqual(code, 0)
        self.assertIn('\n3. ', out)
        self.assertIn('**As a worker** started by', out)
        self.assertNotIn('**As a worker** started by', self.said()[1])
        self.assertEqual(f.read_text(), self.TEAMS)

    def test_a_sentence_of_ours_the_team_restates_is_the_teams_and_no_write_takes_it(self):
        ours = [self.now[p.start:p.end] for p in mode_texts.passages(self.now) if not mode_texts.heads(p)]
        for count, full in ((1, False), (mode_texts.FULL - 1, False), (mode_texts.FULL, True)):
            with self.subTest(count):
                text = self.TEAMS + '\n' + '\n\n'.join(ours[20:20 + count]) + '\n'
                f = self.copy(text)
                self.assertEqual(bool(mode_texts.advice(self.ws)), full)
                self.assertEqual(self.said('card', '--write', *self.reads('card'))[0], 0)
                self.assertEqual(f.read_text() == text, not full)

    def test_every_text_a_release_seeded_is_a_full_copy(self):
        texts = [(t, n, text) for t in ('v0.5.0', 'v0.12.0', 'v0.26.0') for n in NAMES if (text := at_tag(t, n))]
        for tag, name, text in [*texts, *(('now', f.stem, f.read_text()) for f in mode_texts.ours().values())]:
            self.assertTrue(mode_texts.Copy(f'{name}.md', text).full, (tag, name))

    def test_a_row_of_the_teams_in_a_table_of_ours_keeps_the_header(self):
        now = mode_texts.ours()['triage.md'].read_text()
        rows = [line for line in now.splitlines() if line.startswith('|')]
        at = next(n for n, line in enumerate(rows) if set(line) <= set('|- :'))
        head, first = rows[at - 1:at + 1], rows[at + 1]
        a, b = (f"| {' | '.join([who] * (head[0].count('|') - 1))} |" for who in ('Ask Robin', 'Ask Kim'))
        f = self.copy(now.replace(first + '\n', f'{a}\n{first}\n{b}\n'), 'triage')
        self.assertEqual(self.said('--write', *self.reads())[0], 0)
        self.assertTrue(f.read_text().endswith('\n\n' + '\n'.join([*head, a, b]) + '\n'), f.read_text())

    def test_the_way_back_brings_every_byte_and_the_version_before_has_no_word_against_it(self):
        if not at_tag('v0.27.0', 'card'):
            self.skipTest('NOT CHECKED, no tag v0.27.0 in this checkout')
        old = Path(self.tmp.name) / 'old'
        old.mkdir()
        made = subprocess.run(['git', '-C', str(ROOT), 'archive', 'v0.27.0', '.claude-plugin', 'core', 'modules', 'docs/agents.md'], capture_output=True)
        subprocess.run(['tar', '-x', '-C', str(old)], input=made.stdout, check=True)
        self.put('workspace.yaml', 'storage: git\ncore_version: 0.27.0\napprovers:\n  - Robin Vale\n')
        held = {}
        for name in NAMES:
            f = self.copy(self.with_teams(at_tag('v0.27.0', name)), name)
            held[f.name] = f.read_bytes()

        def before(script, *args):
            r = subprocess.run([sys.executable, '-B', str(old / 'core/scripts' / script), str(self.ws), *args], capture_output=True, text=True)
            self.assertEqual(r.stderr, '')
            return [line for line in r.stdout.splitlines() if 'modes/' in line]
        self.assertEqual((before('doctor.py'), before('upgrade.py')), ([], []))
        code, out = self.said('--write', *self.reads())
        self.assertEqual(code, 0, out)
        self.commit()
        back = re.search(r'`(git -C \S+ checkout \w+ -- [^`]+)`', out.splitlines()[-1])[1]
        self.assertTrue(before('upgrade.py'))
        self.assertEqual(subprocess.run(shlex.split(back), capture_output=True).returncode, 0)
        self.assertEqual({f.name: f.read_bytes() for f in (self.ws / 'modes').iterdir()}, held)
        self.assertEqual((before('doctor.py'), before('upgrade.py')), ([], []))

    def test_a_file_git_does_not_hold_as_it_stands_is_refused_with_every_other_one(self):
        other = self.copy(mode_texts.ours()['adhoc.md'].read_text(), 'adhoc')
        f = self.put('modes/card.md', self.now)
        for words in ('no commit holds it', 'not committed'):
            code, out = self.said('--write', *self.reads())
            self.assertEqual(code, 2)
            self.assertIn('Nothing was written: modes/card.md: ', out)
            self.assertIn(words, out)
            self.assertTrue(other.is_file())
            self.commit()
            f.write_text(self.now + 'Ours.\n')

    def test_with_no_git_and_for_a_link_other_bytes_or_a_strange_name_nothing_is_written(self):
        f = self.copy(self.now)
        self.put('workspace.yaml', 'storage: files\n')
        self.assertIn('storage: files', self.said('--write', *self.reads())[1])
        self.put('workspace.yaml', 'storage: git\n')
        self.assertEqual(self.said('nope')[0], 2)
        f.write_bytes(self.now.encode() + b'\xe9t\xe9\n')
        self.commit()
        self.assertIn('not all UTF-8', self.said('--write', *self.reads())[1])
        aside = f.rename(self.ws / 'aside.md')
        f.symlink_to(aside)
        self.assertEqual(self.said('--write', *self.reads())[0], 2)
        self.assertTrue(f.is_symlink())

    def test_a_workspace_with_no_file_or_only_the_teams_words_has_nothing_to_split(self):
        self.assertEqual(self.said()[0], 0)
        self.copy(self.TEAMS)
        self.assertEqual(self.said('--write', *self.reads())[0], 0)
        self.assertEqual((self.ws / 'modes/card.md').read_text(), self.TEAMS)


class Health(Case):
    def warned(self):
        return [w for w in doctor.check(self.ws)[1] if 'mode_texts.py' in w]

    def test_a_full_copy_is_named_with_the_command_and_an_addition_or_no_file_is_not(self):
        self.put('workspace.yaml', 'storage: git\n')
        self.assertEqual(self.warned(), [])
        f = self.put('modes/card.md', 'Ask Robin before a slice that touches the price list.\n')
        self.assertEqual(self.warned(), [])
        f.write_text(mode_texts.ours()['card.md'].read_text())
        self.put('modes/run.md', mode_texts.ours()['run.md'].read_text())
        said, = self.warned()
        self.assertIn('modes/card.md, modes/run.md', said)
        self.assertIn(f'{HERE}/mode_texts.py', said)


if __name__ == '__main__':
    unittest.main()
