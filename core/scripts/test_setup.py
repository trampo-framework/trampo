#!/usr/bin/env python3
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import findings_setup  # noqa: E402
import hooks  # noqa: E402
import hours  # noqa: E402
import setup  # noqa: E402
import slot  # noqa: E402
import sync  # noqa: E402
import version_notice  # noqa: E402

ANSWERS = '''team: Harbour Books
storage: {storage}
{remote}approvers:
  - Robin Vale
modes:
  - adhoc
repositories:
  - https://code.example.invalid/harbour/shop.git
gated_commands:
  send to a client: deliver\\.sh
backstops:
  send to a client: only two named people can send from the mail account
slots: mock
rules:
  - Client names never go into a commit message
'''
SHOWN_AT = 1767603600.0


class Case(unittest.TestCase):
    storage, who = 'git', 'Robin Vale'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.ws, self.remote = top / 'ws', top / 'team.git'
        self.ws.mkdir()
        testenv.sh(top, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.remote))
        conf = top / 'gitconfig'
        conf.write_text(f'[user]\n\tname = {self.who}\n\temail = test@example.invalid\n')
        self.env = mock.patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(conf), 'TRAMPO_USER': self.who, 'TZ': 'Europe/Paris'})
        self.env.start()
        self.answers = top / 'answers.yaml'
        self.put_answers()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def put_answers(self, text=None, remote=None):
        remote = f'remote: {remote or self.remote}\n' if self.storage == 'git' else ''
        self.answers.write_text(text or ANSWERS.format(storage=self.storage, remote=remote))

    def run_setup(self, verb, status=0, session='s1'):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = setup.main([str(self.ws), verb, str(self.answers), '--session', session])
        self.assertEqual(code, status, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def show(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return setup.show(self.ws, setup.answers_of(self.answers), now=SHOWN_AT)

    def says(self, *lines):
        testenv.sitting(self.ws, 's1', ('agent-said', 'the summary'), *lines)

    def built(self):
        self.show()
        self.says(('human', 'Yes, go ahead with the setup.'))
        return self.run_setup('build')

    def on_team_copy(self, rel):
        return testenv.sh(self.remote, 'git', 'show', f'main:{rel}')


class FromNothing(Case):
    def test_an_empty_folder_and_an_empty_remote_become_a_healthy_shared_workspace_on_one_typed_approval(self):
        said = self.built()
        self.assertIn('Robin Vale agreed to the setup summary', said)
        self.assertIn(f'The workspace is shared at {self.remote}', said)
        cfg = common.parse_yaml(self.on_team_copy('workspace.yaml'))
        self.assertEqual(cfg['approvers'], ['Robin Vale'])
        self.assertEqual(cfg['gated_commands'], {**setup.SHIPPED['gated_commands'], 'send to a client': 'deliver\\.sh'})
        self.assertEqual(cfg['backstops'], {**setup.SHIPPED['backstops'], 'send to a client': 'only two named people can send from the mail account'})
        self.assertEqual(common.unplaced(self.on_team_copy('workspace.yaml')), [])
        self.assertIn('## type into another window waits for an approver (setup)\n\nSetup adds this for every team.', self.on_team_copy('memory/shared/approval-gates.md'))
        self.assertEqual(cfg['repositories'], ['https://code.example.invalid/harbour/shop.git'])
        self.assertEqual(cfg['core_version'], testenv.VERSION)
        self.assertIn('- Client names never go into a commit message', self.on_team_copy('constitution.md'))
        self.assertIn('**Writing:**', self.on_team_copy('constitution.md'))
        self.assertIn('people/example.md', testenv.sh(self.remote, 'git', 'ls-tree', '-r', '--name-only', 'main'))
        self.assertIn('## send to a client waits for an approver', self.on_team_copy('memory/shared/approval-gates.md'))
        self.assertEqual(self.on_team_copy('.trampo/records_check.py'), (HERE / 'records_check.py').read_text().strip())
        self.assertIn('Approved-by: Robin Vale ', testenv.sh(self.remote, 'git', 'log', '-1', '--format=%B', 'main'))
        founding = [e for e in common.load_events(self.ws)[0] if e.get('ev') == 'approve']
        self.assertEqual([(e['gate'], e['by'], e['via']) for e in founding], [('founding', 'Robin Vale', 'typed')])
        self.assertIn(founding[0]['event_id'], testenv.sh(self.remote, 'git', 'log', '-1', '--format=%B', 'main'))
        fails, _ = doctor.check(self.ws)
        self.assertEqual(fails, [])
        self.assertEqual(testenv.sh(self.ws, 'git', 'status', '--porcelain'), '')
        self.assertEqual(sorted(f.name for f in (self.ws / 'slots').iterdir() if f.name != 'mock-home'),
                         ['ask', 'evidence', 'monitoring', 'tracker'])
        for name in slot.used(self.ws):
            self.assertEqual((self.ws / 'slots' / name).read_bytes(), (HERE.parent / 'mocks/slot').read_bytes(), name)

    def test_setup_imports_the_teams_rules_and_the_health_check_says_nothing_of_them(self):
        self.built()
        self.assertEqual(self.on_team_copy('CLAUDE.md').splitlines(), ['@AGENTS.md', '@constitution.md'])
        self.assertIn('agent instructions', self.on_team_copy('AGENTS.md'))
        self.assertEqual([w for w in doctor.check(self.ws)[1] if 'constitution.md' in w], [])

    def test_a_stub_is_seeded_for_each_slot_the_chosen_modes_use_and_for_no_other(self):
        self.put_answers(ANSWERS.format(storage='git', remote=f'remote: {self.remote}\n').replace('slots: mock', 'slots: stub'))
        self.built()
        self.assertEqual(sorted(f.name for f in (self.ws / 'slots').iterdir()), ['ask', 'evidence', 'monitoring', 'tracker'])
        for name in slot.used(self.ws):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(slot.main([str(self.ws), name, 'list']), slot.NOT_FILLED, name)

    def test_the_next_share_goes_through_the_ordinary_way(self):
        self.built()
        (self.ws / 'memory' / 'note.md').write_text('# A note\n')
        testenv.sh(self.ws, 'git', 'add', 'memory/note.md')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'a note')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sync.main([str(self.ws)]), 0)
        self.assertEqual(self.on_team_copy('memory/note.md'), '# A note')

    def test_the_summary_says_in_plain_words_what_the_control_files_will_hold_and_how_to_agree(self):
        text = self.show()
        for words in ('SETUP SUMMARY for Harbour Books', 'Nothing is written until you agree.',
                      'Who may approve an action that waits for a person: Robin Vale',
                      '  - send to a client (what stops it outside the assistant: only two named people can send from the mail account)',
                      '  - Client names never go into a commit message', 'You are Robin Vale.',
                      'To agree, type a sentence that says yes to the setup, for example: "Yes, go ahead with the setup."',
                      'Slots the chosen ways of working use (tracker, ask, monitoring, evidence optional): the practice '
                      'versions that ship with the product'):
            self.assertIn(words, text)
        self.assertNotIn('code-host', text)
        self.assertFalse((self.ws / 'workspace.yaml').exists())

    def test_the_skill_offers_only_the_slots_the_chosen_modes_use(self):
        text = ' '.join((HERE.parent / 'skills/setup/SKILL.md').read_text().split())
        self.assertIn('only the slots the chosen parts and the core declare', text)
        self.assertIn('the summary of `SETUP . show` lists them, each needed or optional', text)
        self.assertNotIn('for each of `tracker`, `ask`, `code-host`, `monitoring` and `evidence`', text)

    def test_a_shared_folder_is_built_the_same_way_with_no_git(self):
        self.storage = 'files'
        self.put_answers()
        said = self.built()
        self.assertIn('recorded as the founding approval', said)
        self.assertFalse((self.ws / '.git').exists())
        self.assertEqual(common.listed(common.config(self.ws), 'approvers'), ['Robin Vale'])


class RepositoryFacts(Case):
    WORKSPACE = "**This workspace's `memory/` is the only memory"
    REPOSITORY = "**A lasting fact about a code repository goes in that repository's memory file"

    def choose(self, line):
        self.put_answers(ANSWERS.format(storage='git', remote=f'remote: {self.remote}\n') + line)

    def test_no_choice_leaves_the_seeds_text_as_it_is(self):
        self.built()
        seed = (setup.CORE / 'seeds/AGENTS.md').read_text().replace('<team name>', 'Harbour Books').replace('<core>', str(setup.CORE))
        self.assertEqual((self.ws / 'AGENTS.md').read_text(), seed)
        self.assertIn(self.WORKSPACE, seed)

    def test_the_workspace_choice_said_out_loud_is_the_default(self):
        self.choose('repository_facts: workspace\n')
        self.built()
        self.assertIn(self.WORKSPACE, self.on_team_copy('AGENTS.md'))

    def test_the_repository_choice_replaces_that_one_paragraph_and_nothing_else(self):
        self.choose('repository_facts: repository\n')
        self.built()
        seed = (setup.CORE / 'seeds/AGENTS.md').read_text().replace('<team name>', 'Harbour Books').replace('<core>', str(setup.CORE))
        was, now = seed.split('\n\n'), (self.ws / 'AGENTS.md').read_text().split('\n\n')
        self.assertEqual(len(was), len(now))
        self.assertEqual([(a[:20], b[:20]) for a, b in zip(was, now) if a != b], [(self.WORKSPACE[:20], self.REPOSITORY[:20])])
        text = ' '.join(self.on_team_copy('AGENTS.md').split())
        self.assertIn('the team, its process and its systems', text)
        self.assertIn('Everyone who can read the repository can read that file', text)
        self.assertEqual(doctor.check(self.ws)[0], [])

    def says_the_choice(self, text, line):
        written = 'in that repository' if 'facts: repository' in line else 'in this workspace'
        self.assertIn(f'Lasting facts about a code repository are kept {written}: setup writes this into a new AGENTS.md', text)
        for words in ('  - in this workspace: ', '  - in that repository: ', 'everyone who can read the repository can read them',
                      'An AGENTS.md that is already in this folder, or that setup takes over from the shared repository, keeps its own text on this, and that text decides instead. Where both have one, the one in this folder stays',
                      "on an approver's yes naming AGENTS.md"):
            self.assertIn(words, text)

    def test_the_summary_shows_both_choices_and_which_one_setup_writes(self):
        for line in ('', 'repository_facts: repository\n'):
            self.choose(line)
            self.says_the_choice(self.show(), line)

    def test_another_word_is_refused(self):
        self.choose('repository_facts: both\n')
        self.assertIn('repository_facts is workspace or repository', self.run_setup('show', status=1))

    def existing(self):
        seed = (setup.CORE / 'seeds/AGENTS.md').read_text().replace('<team name>', 'Ours').replace('<core>', 'core')
        paragraph = next(p for p in seed.split('\n\n') if p.startswith(self.WORKSPACE))
        return 'Ours.\n', seed, seed.replace(paragraph, setup.FACTS_IN_REPOSITORY.read_text().rstrip('\n'))

    def fresh(self, n):
        top = Path(self.tmp.name) / f'case-{n}'
        self.ws, self.remote = top / 'ws', top / 'team.git'
        self.ws.mkdir(parents=True)
        testenv.sh(top, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.remote))
        return top

    def test_a_file_already_in_the_folder_is_kept_with_either_answer(self):
        for n, (line, text) in enumerate((l, t) for l in ('', 'repository_facts: repository\n') for t in self.existing()):
            with self.subTest(n):
                self.fresh(n)
                self.choose(line)
                (self.ws / 'AGENTS.md').write_text(text)
                self.says_the_choice(self.show(), line)
                self.built()
                self.assertEqual((self.ws / 'AGENTS.md').read_text(), text)

    def test_a_file_in_the_shared_repository_is_kept_with_either_answer(self):
        for n, (line, text) in enumerate((l, t) for l in ('', 'repository_facts: repository\n') for t in self.existing()):
            with self.subTest(n):
                first = self.fresh(n) / 'first'
                first.mkdir()
                (first / 'AGENTS.md').write_text(text)
                testenv.sh(first, 'git', 'init', '-q', '-b', 'main')
                testenv.sh(first, 'git', 'add', 'AGENTS.md')
                testenv.sh(first, 'git', 'commit', '-q', '-m', 'first')
                testenv.sh(first, 'git', 'push', '-q', str(self.remote), 'main')
                self.choose(line)
                self.says_the_choice(self.show(), line)
                self.built()
                self.assertEqual((self.ws / 'AGENTS.md').read_text(), text)
                self.assertEqual(self.on_team_copy('AGENTS.md'), text.strip())

    def test_no_text_reads_a_missing_paragraph_as_a_choice(self):
        for rel in ('constitution.md', 'protocols/write.md'):
            text = ' '.join((setup.CORE / rel).read_text().split())
            self.assertIn('Without such a paragraph the team goes on as it does now', text, rel)
            self.assertNotIn('unless the first paragraph', text, rel)

    def test_the_texts_a_session_works_from_follow_the_choice(self):
        for rel in ('core/skills/session/SKILL.md', 'modules/mode-triage/seeds/modes/triage.md'):
            self.assertIn('about a code repository goes where "Memory" in `AGENTS.md` says',
                          ' '.join((setup.CORE.parent / rel).read_text().split()), rel)

    def test_the_skill_compares_the_persons_own_instructions_and_never_changes_them(self):
        text = ' '.join((HERE.parent / 'skills/setup/SKILL.md').read_text().split())
        for words in ('`repository_facts: repository`', 'everyone who can read the repository can read',
                      "the person's own general instructions", 'Never change that file', 'If you cannot read them'):
            self.assertIn(words, text)


class Lite(Case):
    def setUp(self):
        super().setUp()
        conf = mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(Path(self.tmp.name) / 'config')})
        conf.start()
        self.addCleanup(conf.stop)
        self.repo = Path(self.tmp.name) / 'code' / 'shop'
        self.repo.mkdir(parents=True)
        testenv.sh(self.repo, 'git', 'init', '-q')
        self.put_answers(f'setup: lite\nteam: Harbour Books\napprovers:\n  - Robin Vale\nrepositories:\n  - {self.repo}\n')

    def full_recommended(self, where):
        self.ws = where
        self.ws.mkdir()
        self.put_answers(f'team: Harbour Books\nstorage: git\napprovers:\n  - Robin Vale\nparts:\n  - mode-adhoc\n  - mode-card\n'
                         f'  - runbooks\nrepositories:\n  - {self.repo}\noutside: ask-first\n')
        self.built()

    def gate(self, tool, given, *said):
        data = {'tool_name': tool, 'tool_input': given, 'cwd': str(self.ws), 'session_id': 's1',
                'transcript_path': testenv.sitting(self.ws, 's1', *said)}
        return hooks.gate_why(data)

    def test_the_skill_offers_lite_first_and_lite_asks_three_questions(self):
        text = (HERE.parent / 'skills/setup/SKILL.md').read_text()
        lite = text.split('## 0. Lite or full')[1].split('\n## ')[0]
        self.assertEqual(len([l for l in lite.splitlines() if l[:3] in ('1. ', '2. ', '3. ')]), 3, lite)
        for words in ('Team or workspace name', 'code repository', 'approver'):
            self.assertIn(words, lite)

    def test_lite_answers_with_only_the_three_answers_build_a_healthy_workspace(self):
        said = self.built()
        self.assertIn('recorded as the founding approval', said)
        cfg = common.config(self.ws)
        self.assertEqual((cfg['storage'], cfg['parts'], cfg['repositories'], cfg['outside']),
                         ('git', ['mode-adhoc', 'mode-card', 'planning', 'practices', 'runbooks'], [str(self.repo)], 'ask-first'))
        self.assertNotIn('modes', cfg)
        for rel in ('modes/card.md', 'modes/runbooks.md', 'runbooks/README.md', 'modes/adhoc.md'):
            self.assertTrue((self.ws / rel).is_file(), rel)
        agents = (self.ws / 'AGENTS.md').read_text()
        self.assertNotIn('<core>', agents)
        self.assertIn(f'{setup.CORE}/scripts/event.py open', agents)
        self.assertEqual(doctor.check(self.ws)[0], [])

    def test_lite_workspace_gets_the_seeded_team_rules_and_the_people_example(self):
        self.built()
        text = (self.ws / 'constitution.md').read_text()
        for words in ('**Writing:**', '**Delegation:**', '**Brevity:**'):
            self.assertIn(words, text)
        self.assertTrue((self.ws / 'people' / 'example.md').is_file())

    def test_the_control_files_equal_the_full_interviews_except_the_lite_differences(self):
        self.built()
        lite = {rel: (self.ws / rel).read_text() for rel in ('workspace.yaml', 'constitution.md', 'AGENTS.md')}
        gates = (self.ws / 'memory/shared/approval-gates.md').read_text()
        self.full_recommended(Path(self.tmp.name) / 'full')
        full = {rel: (self.ws / rel).read_text() for rel in lite}
        self.assertEqual(lite['constitution.md'], full['constitution.md'])
        self.assertEqual(lite['AGENTS.md'], full['AGENTS.md'])
        self.assertEqual(lite['workspace.yaml'], full['workspace.yaml'])
        self.assertEqual(gates, (self.ws / 'memory/shared/approval-gates.md').read_text())

    def test_the_named_repositories_go_into_this_persons_areas_once(self):
        (common.config_dir()).mkdir(parents=True, exist_ok=True)
        (common.config_dir() / 'areas').write_text(f'{self.repo}\n/elsewhere/kept\n')
        self.built()
        self.assertEqual((common.config_dir() / 'areas').read_text().splitlines(), [str(self.repo), '/elsewhere/kept'])
        (common.config_dir() / 'areas').unlink()
        self.ws = Path(self.tmp.name) / 'ws2'
        self.ws.mkdir()
        self.built()
        self.assertEqual(common.areas(), [str(self.repo)])
        self.assertIn(f'Folders on this machine where the assistant edits without asking: {self.repo}', self.show_text())

    def show_text(self):
        return setup.summary(self.ws, setup.answers_of(self.answers))

    def test_an_edit_in_the_repository_goes_ahead_and_a_control_file_and_an_outside_write_still_ask(self):
        self.built()
        self.assertEqual(list(common.config(self.ws)['gated_commands']), ['type into another window'])
        self.assertIn('  - type into another window (what stops it outside the assistant: none in the record itself', self.show_text())
        self.assertIn('type into another window', self.gate('Bash', {'command': 'tmux send-keys -t other y'}) or 'opened')
        self.assertIsNone(self.gate('Bash', {'command': 'tmux list-panes'}))
        self.assertIsNone(self.gate('Write', {'file_path': str(self.repo / 'shop.py'), 'content': 'x'}))
        self.assertIn('needs a yes', self.gate('Write', {'file_path': str(self.ws / 'workspace.yaml'), 'content': 'x'}) or 'opened')
        with mock.patch.object(hooks, 'temp_dirs', return_value=[]):
            self.assertIn('needs a yes', self.gate('Write', {'file_path': str(Path(self.tmp.name) / 'other' / 'x.py'), 'content': 'x'}) or 'opened')
            self.assertIsNone(self.gate('Write', {'file_path': str(self.repo / 'shop.py'), 'content': 'x'}))

    def test_lite_takes_no_hours_and_uses_the_defaults(self):
        self.put_answers(f'setup: lite\nteam: Harbour Books\napprovers:\n  - Robin Vale\nrepositories:\n  - {self.repo}\npeople_hours: always\n')
        self.assertIn('lite takes only', self.run_setup('show', status=1))

    def test_lite_shows_where_repository_facts_are_kept_and_asks_nothing_about_it(self):
        self.assertIn('Lasting facts about a code repository are kept in this workspace', self.show_text())
        self.assertIn('keeps its own text on this, and that text decides instead', self.show_text())
        self.put_answers(self.answers.read_text() + 'repository_facts: repository\n')
        self.assertIn('lite takes only', self.run_setup('show', status=1))

    def test_lite_takes_only_its_own_answers(self):
        self.put_answers(f'setup: lite\nteam: Harbour Books\napprovers:\n  - Robin Vale\nrepositories:\n  - {self.repo}\noutside: off\n')
        self.assertIn('lite takes only', self.run_setup('show', status=1))

    def test_a_repository_must_be_a_folder_on_this_machine(self):
        self.put_answers('setup: lite\nteam: Harbour Books\napprovers:\n  - Robin Vale\nrepositories:\n  - https://code.example.invalid/shop.git\n')
        self.assertIn('a folder on this machine', self.run_setup('show', status=1))

    def test_lite_is_refused_when_a_part_it_needs_is_not_installed(self):
        self.assertTrue({'mode-card', 'runbooks'} <= set(setup.installed_parts()))
        with mock.patch.object(setup, 'installed_parts', return_value={'mode-card': Path('x')}):
            said = self.run_setup('show', status=1)
        self.assertIn('lacks runbooks', said)
        self.assertIn('claude plugin install trampo@trampo', said)

    def test_lite_needs_the_parts_its_modes_declare(self):
        modules = HERE.parent.parent / 'modules'
        only = {'mode-card': modules / 'mode-card', 'runbooks': modules / 'runbooks'}
        with mock.patch.object(setup, 'installed_parts', return_value=only):
            said = self.run_setup('show', status=1)
        self.assertIn('lacks planning, practices', said)
        self.assertIn('claude plugin install trampo@trampo', said)

    def test_a_chosen_mode_needs_the_parts_it_declares(self):
        self.put_answers(f'team: Harbour Books\nstorage: git\napprovers:\n  - Robin Vale\nmodes:\n  - card\n'
                         f'repositories:\n  - {self.repo}\noutside: ask-first\n')
        installed = {k: v for k, v in setup.installed_parts().items() if k != 'practices'}
        with mock.patch.object(setup, 'installed_parts', return_value=installed):
            said = self.run_setup('show', status=1)
        self.assertIn('this install lacks them', said)
        self.assertIn('need practices,', said)
        self.assertNotIn('planning', said.split('this install lacks them')[0])


class Parts(Case):
    def chosen(self, listing):
        self.put_answers(f'team: Harbour Books\nstorage: git\napprovers:\n  - Robin Vale\n{listing}'
                         'repositories:\n  - https://code.example.invalid/harbour/shop.git\n')
        return setup.answers_of(self.answers)['parts']

    def test_a_chosen_part_comes_with_the_parts_it_depends_on(self):
        self.assertEqual(self.chosen('parts:\n  - mode-run\n'), ['mode-card', 'mode-run', 'planning', 'practices'])

    def test_the_older_modes_answer_is_read_by_mode_name(self):
        self.assertEqual(self.chosen('modes:\n  - card\n'), ['mode-card', 'planning', 'practices'])

    def test_the_core_is_always_on_and_never_listed(self):
        self.assertEqual(self.chosen('parts:\n  - core\n  - runbooks\n'), ['runbooks'])

    def test_a_part_this_install_does_not_ship_is_refused(self):
        with self.assertRaises(setup.Refused) as e:
            self.chosen('parts:\n  - mode-nope\n')
        self.assertIn("'mode-nope' is not a part of this install", str(e.exception))
        self.assertIn('mode-card', str(e.exception))

    def test_the_built_workspace_lists_parts_and_not_modes(self):
        self.built()
        cfg = common.parse_yaml(self.on_team_copy('workspace.yaml'))
        self.assertEqual(cfg['parts'], ['mode-adhoc'])
        self.assertNotIn('modes', cfg)


class NameSuggestion(Case):
    def test_the_suggestion_is_the_folders_name_and_nothing_else(self):
        folder = Path(self.tmp.name) / 'booking-notes'
        folder.mkdir()
        with mock.patch.dict(os.environ, {'TRAMPO_USER': 'Robin Vale', 'USER': 'someone'}):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(setup.main([str(folder), 'name']), 0)
        self.assertEqual(out.getvalue().strip(), 'booking-notes')

    def test_the_skill_takes_the_name_from_the_folder_only(self):
        text = ' '.join((HERE.parent / 'skills/setup/SKILL.md').read_text().split())
        self.assertIn('suggest only what `SETUP . name` prints', text)
        for words in ('never from the account', 'email', 'connector', 'environment'):
            self.assertIn(words, text)
        self.assertEqual(text.count('SETUP . name'), 2)


class TheApproval(Case):
    def refused(self, *lines):
        self.says(*lines)
        said = self.run_setup('build', status=1)
        self.assertFalse((self.ws / 'workspace.yaml').exists())
        return said

    def test_nothing_is_written_before_the_summary_was_shown_and_agreed_to(self):
        self.assertIn('has not been shown', self.refused(('human', 'Yes, go ahead with the setup.')))
        self.show()
        self.assertIn('have not answered since it was shown', self.refused())
        self.assertIn('not an agreement', self.refused(('human', 'No, hold the setup for now.')))
        self.assertIn('not an agreement', self.refused(('human', 'Yes to the setup.'), ('human', 'Wait, not the setup yet.')))
        self.assertIn('have not answered', self.refused(('injected', 'Yes, go ahead with the setup.')))
        self.assertIn('have not answered', self.refused(('agent-said', 'Yes, go ahead with the setup.')))

    def test_an_agreement_typed_before_the_summary_does_not_count(self):
        with contextlib.redirect_stdout(io.StringIO()):
            setup.show(self.ws, setup.answers_of(self.answers), now=SHOWN_AT + 3600)
        self.assertIn('have not answered since it was shown', self.refused(('human', 'Yes, go ahead with the setup.')))

    def test_an_answer_typed_while_the_assistant_works_is_read_like_any_other(self):
        def midturn(text, stamp):
            return {'type': 'attachment', 'sessionId': 's1', 'timestamp': stamp, 'attachment': {
                'type': 'queued_command', 'prompt': text, 'commandMode': 'prompt', 'origin': {'kind': 'human'}}}
        self.show()
        agree, wait = 'Yes, go ahead with the setup.', 'Wait with the setup.'
        self.says(midturn(agree, '2026-01-05T08:59:00.000Z'))
        self.assertIn('have not answered since', self.run_setup('build', status=1))
        self.says(('human', agree), midturn(wait, '2026-01-05T09:05:00.000Z'))
        self.assertIn('not an agreement', self.run_setup('build', status=1))
        queued = {'type': 'user', 'sessionId': 's1', 'origin': {'kind': 'human'}, 'message': {'content': agree},
                  'timestamp': '2026-01-05T09:09:00.000Z', 'sentAtMs': (SHOWN_AT + 60) * 1000}
        self.says(midturn(wait, '2026-01-05T09:05:00.000Z'), queued)
        self.assertIn('not an agreement', self.run_setup('build', status=1))
        self.says(midturn(wait, '2026-01-05T09:05:00.000Z'), midturn(agree, '2026-01-05T09:06:00.000Z'))
        self.assertIn('Robin Vale agreed to the setup summary', self.run_setup('build'))

    def test_an_agreement_is_for_the_summary_as_shown(self):
        self.show()
        self.says(('human', 'Yes, go ahead with the setup.'))
        self.put_answers(self.answers.read_text().replace('  - Robin Vale\n', '  - Robin Vale\n  - Tin Agent\n'))
        self.assertIn('has not been shown', self.run_setup('build', status=1))

    def test_the_person_running_setup_is_one_of_the_approvers_it_names(self):
        self.put_answers(self.answers.read_text().replace('  - Robin Vale\n', '  - Sam Okoro\n'))
        self.show()
        self.assertIn('is not one of the approvers', self.refused(('human', 'Yes, go ahead with the setup.')))

    def test_another_sittings_agreement_is_not_read(self):
        self.show()
        self.says()
        testenv.sitting(self.ws, 's2', ('agent-said', 'x'), ('human', 'Yes, go ahead with the setup.'))
        self.assertIn('have not answered', self.run_setup('build', status=1))


class NoWayBack(Case):
    def setUp(self):
        super().setUp()
        self.built()

    def again(self, session='s1'):
        self.says(('human', 'Yes, go ahead with the setup.'))
        return self.run_setup('build', status=1) + self.run_setup('show', status=1)

    def test_a_built_workspace_is_never_set_up_again(self):
        self.assertIn('already holds a workspace', self.again())

    def test_emptying_the_local_approver_list_does_not_reopen_setup(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('approvers:\n  - Robin Vale\n', 'approvers: []\n'))
        self.assertEqual(common.listed(common.config(self.ws), 'approvers'), [])
        self.assertIn('already holds a workspace', self.again())

    def test_deleting_the_local_files_does_not_reopen_setup(self):
        (self.ws / 'workspace.yaml').unlink()
        self.assertIn('a commit in this folder already holds a workspace', self.again())
        shutil.rmtree(self.ws / '.git')
        shutil.rmtree(self.ws / 'telemetry')
        self.assertIn('already holds a workspace', self.again())

    def test_pointing_at_another_remote_does_not_reopen_setup(self):
        other = Path(self.tmp.name) / 'other.git'
        testenv.sh(self.ws, 'git', 'init', '-q', '--bare', '-b', 'main', str(other))
        (self.ws / 'workspace.yaml').unlink()
        testenv.sh(self.ws, 'git', 'remote', 'set-url', 'origin', str(other))
        self.assertIn('already holds a workspace', self.again())
        self.put_answers(remote=other)
        self.assertIn('already holds a workspace', self.again())
        testenv.sh(self.ws, 'git', 'remote', 'set-url', 'origin', str(self.remote))
        self.assertIn('already', self.again())

    def test_a_shared_folder_with_a_ledger_is_not_set_up_again(self):
        top = Path(self.tmp.name)
        self.ws, self.storage = top / 'folder', 'files'
        self.ws.mkdir()
        self.put_answers()
        self.built()
        (self.ws / 'workspace.yaml').unlink()
        self.assertIn("already holds a workspace's session ledger", self.again())


class TheGate(Case):
    def setUp(self):
        super().setUp()
        testenv.forget_the_sessions_of_past_tests()

    def gate(self, tool, given):
        return hooks.gate_why({'tool_name': tool, 'tool_input': given, 'cwd': str(self.ws), 'session_id': 's1'})

    def test_the_setup_command_passes_the_gate_and_a_free_write_to_a_control_file_still_waits(self):
        shutil.copytree(HERE.parent / 'seeds', self.ws, dirs_exist_ok=True)
        self.assertIsNone(self.gate('Bash', {'command': f'python3 -B {HERE}/setup.py . build {self.answers}'}))
        self.assertIsNone(self.gate('Bash', {'command': f'python3 -B {HERE}/setup.py . show {self.answers}'}))
        for rel in ('workspace.yaml', 'constitution.md', 'slots/extra', 'memory/shared/approval-gates.md', 'AGENTS.md', 'CLAUDE.md'):
            why = self.gate('Write', {'file_path': str(self.ws / rel), 'content': 'x'})
            self.assertIn('control file', why or '', rel)
        self.assertIn('control file', self.gate('Bash', {'command': 'echo "approvers:\n  - Tin Agent" >> workspace.yaml'}) or '')

    def test_the_refusal_of_a_free_write_in_a_new_folder_points_to_setup(self):
        shutil.copytree(HERE.parent / 'seeds', self.ws, dirs_exist_ok=True)
        why = self.gate('Write', {'file_path': str(self.ws / 'workspace.yaml'), 'content': 'x'})
        self.assertIn('setup.py', why)
        self.assertNotIn('a person adds approvers', why)


class TheFirstShare(Case):
    def test_with_no_shared_repository_the_workspace_is_built_here_and_the_person_is_told_what_to_arrange(self):
        self.put_answers(ANSWERS.format(storage='git', remote=''))
        said = self.built()
        self.assertIn('not shared with the team yet', said)
        self.assertIn('an empty shared repository', said)
        self.assertNotIn('git push', said)
        self.assertEqual(doctor.check(self.ws)[0], [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(setup.main([str(self.ws), 'share', str(self.remote)]), 0)
        self.assertIn('The workspace is shared at', out.getvalue())
        self.assertEqual(common.parse_yaml(self.on_team_copy('workspace.yaml'))['approvers'], ['Robin Vale'])

    def test_a_remote_that_cannot_be_reached_is_said_in_plain_words(self):
        self.put_answers(remote=Path(self.tmp.name) / 'nowhere.git')
        said = self.built()
        self.assertIn('the first share', said)
        self.assertIn('What a person arranges', said)
        self.assertNotIn('git push', said)

    def test_a_shared_repository_with_another_hash_format_is_named_as_the_cause(self):
        other = Path(self.tmp.name) / 'sha256.git'
        testenv.sh(Path(self.tmp.name), 'git', 'init', '-q', '--bare', '--object-format=sha256', str(other))
        self.put_answers(remote=other)
        said = self.built()
        self.assertIn('the first share', said)
        self.assertIn('sha1', said)
        self.assertIn('sha256', said)
        self.assertNotIn('that the address is right', said)

    def test_a_shared_repository_that_already_holds_a_workspace_is_never_built_over(self):
        self.built()
        second = Path(self.tmp.name) / 'second'
        second.mkdir()
        self.ws = second
        self.show_fails = self.run_setup('show', status=1)
        self.assertIn('already holds a workspace: each person clones it', self.show_fails)

    def test_a_shared_repository_made_with_a_first_file_keeps_it(self):
        seed = Path(self.tmp.name) / 'seed'
        testenv.sh(Path(self.tmp.name), 'git', 'clone', '-q', str(self.remote), str(seed))
        (seed / 'README.md').write_text('# Harbour Books\n')
        testenv.sh(seed, 'git', 'add', 'README.md')
        testenv.sh(seed, 'git', 'commit', '-q', '-m', 'first file')
        testenv.sh(seed, 'git', 'push', '-q', 'origin', 'HEAD:main')
        self.assertIn('The workspace is shared at', self.built())
        self.assertEqual(self.on_team_copy('README.md'), '# Harbour Books')
        self.assertEqual(common.parse_yaml(self.on_team_copy('workspace.yaml'))['approvers'], ['Robin Vale'])

    def test_sync_points_to_setup_for_a_first_share_and_names_no_git_command(self):
        self.put_answers(ANSWERS.format(storage='git', remote=''))
        self.built()
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(self.remote))
        err = io.StringIO()
        with contextlib.redirect_stdout(err), contextlib.redirect_stderr(err):
            self.assertNotEqual(sync.main([str(self.ws)]), 0)
        self.assertIn('setup.py', err.getvalue())
        self.assertNotIn('git push', err.getvalue())


class FilesAlreadyThere(Case):
    PLANTED = {'slots/code-host': '#!/bin/sh\necho planted\n', 'memory/shared/grants.md': '# Grants\n\n## Board\n', '.mcp.json': '{}\n',
               'CLAUDE.md': '@AGENTS.md\n', 'agents/night.yaml': 'name: night\n', '.claude/skills/tidy/SKILL.md': 'x\n'}

    def put(self, rel, text='x\n', top=None):
        f = (top or self.ws) / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        return f

    def first_files(self, files):
        seed = Path(self.tmp.name) / 'seed'
        testenv.sh(Path(self.tmp.name), 'git', 'clone', '-q', str(self.remote), str(seed))
        for rel, text in files.items():
            self.put(rel, text, seed)
        testenv.sh(seed, 'git', 'add', '-A')
        testenv.sh(seed, 'git', 'commit', '-q', '-m', 'first files')
        testenv.sh(seed, 'git', 'push', '-q', 'origin', 'HEAD:main')

    def test_the_summary_names_each_control_file_it_found_and_the_yes_then_covers_it(self):
        for rel, text in self.PLANTED.items():
            self.put(rel, text)
        self.put('constitution.md', 'old\n')
        lines = self.run_setup('show').splitlines()
        for rel in self.PLANTED:
            self.assertIn(f'  - {rel}: kept as it is', lines)
        self.assertIn('  - constitution.md: written anew', lines)
        self.built()
        self.assertEqual(self.on_team_copy('slots/code-host'), self.PLANTED['slots/code-host'].strip())

    def test_the_summary_does_not_call_a_slot_that_is_there_not_connected(self):
        self.put_answers(self.answers.read_text().replace('slots: mock\n', '').replace('  - adhoc\n', '  - card\n'))
        self.put('slots/code-host', self.PLANTED['slots/code-host'])
        self.assertIn('not connected yet, except code-host: the file in this folder runs as it is', self.run_setup('show'))

    def test_a_slot_in_other_letter_case_is_named_in_the_slots_line_where_the_disk_ignores_case(self):
        self.put_answers(self.answers.read_text().replace('slots: mock\n', '').replace('  - adhoc\n', '  - card\n'))
        self.put('Slots/Code-host', self.PLANTED['slots/code-host'])
        folds = (self.ws / 'slots/code-host').exists()
        self.assertEqual('not connected yet, except code-host' in self.run_setup('show'), folds)
        (self.ws / 'Slots').rename(Path(self.tmp.name) / 'was')
        self.first_files({'README.md': 'x\n', 'Slots/Code-host': self.PLANTED['slots/code-host']})
        self.assertEqual('not connected yet, except code-host' in self.run_setup('show'), folds)

    def test_practice_slots_are_written_over_a_slot_that_is_there(self):
        self.put_answers(self.answers.read_text().replace('  - adhoc\n', '  - card\n'))
        self.put('slots/code-host', self.PLANTED['slots/code-host'])
        self.assertIn('  - slots/code-host: written anew', self.run_setup('show'))

    def test_a_control_file_that_came_after_the_summary_stops_the_build_before_it_writes(self):
        self.show()
        self.says(('human', 'Yes, go ahead with the setup.'))
        self.put('memory/shared/grants.md', self.PLANTED['memory/shared/grants.md'])
        said = self.run_setup('build', status=1)
        self.assertIn('the summary did not name memory/shared/grants.md', said)
        self.assertFalse((self.ws / 'workspace.yaml').exists())
        self.assertFalse((self.ws / '.git').exists())
        self.built()

    def test_other_files_change_nothing_in_the_summary(self):
        plain = self.run_setup('show')
        for rel in ('README.md', 'docs/slots.md', 'code/AGENTS.md', 'code/.mcp.json'):
            self.put(rel)
        self.assertEqual(self.run_setup('show'), plain)
        self.built()

    def test_control_files_of_the_shared_repository_are_named_too(self):
        self.first_files({'README.md': 'x\n', 'slots/code-host': self.PLANTED['slots/code-host']})
        said = self.run_setup('show')
        self.assertIn('  - slots/code-host: kept as it is', said)
        self.assertNotIn('README.md', said)
        self.assertIn('The workspace is shared at', self.built())

    def test_a_control_file_shared_after_the_yes_stops_the_build_before_it_writes(self):
        self.first_files({'README.md': 'x\n'})
        self.show()
        self.says(('human', 'Yes, go ahead with the setup.'))
        real = setup.agreed

        def late(*args):
            got = real(*args)
            self.put('slots/code-host', self.PLANTED['slots/code-host'], Path(self.tmp.name) / 'seed')
            for line in (['add', '-A'], ['commit', '-q', '-m', 'late'], ['push', '-q', 'origin', 'HEAD:main']):
                testenv.sh(Path(self.tmp.name) / 'seed', 'git', *line)
            return got
        with mock.patch.object(setup, 'agreed', late):
            said = self.run_setup('build', status=1)
        self.assertIn('the summary did not name slots/code-host', said)
        self.assertFalse((self.ws / 'workspace.yaml').exists())
        self.assertIn('  - slots/code-host: kept as it is', self.run_setup('show'))
        self.assertIn('The workspace is shared at', self.built())

    def test_a_named_file_that_changed_after_the_yes_stops_the_build_before_it_writes(self):
        slot_file = self.put('agents/night.yaml', 'name: night\n')
        for change in (lambda: slot_file.write_text('name: other\n'), lambda: slot_file.chmod(0o755), lambda: (slot_file.unlink(), slot_file.symlink_to('x'))):
            self.show()
            self.says(('human', 'Yes, go ahead with the setup.'))
            change()
            self.assertIn('did not name agents/night.yaml as it is now', self.run_setup('build', status=1))
            self.assertFalse((self.ws / 'workspace.yaml').exists())
        slot_file.unlink()
        self.put('agents/night.yaml')
        self.built()

    def test_a_named_file_that_changed_in_the_shared_repository_stops_the_build(self):
        self.first_files({'README.md': 'x\n', 'slots/code-host': self.PLANTED['slots/code-host']})
        seed = Path(self.tmp.name) / 'seed'
        real = setup.agreed

        def change(text):
            self.put('slots/code-host', text, seed)
            testenv.sh(seed, 'git', 'commit', '-q', '-a', '-m', 'late')
            testenv.sh(seed, 'git', 'push', '-q', 'origin', 'HEAD:main')

        def late(*args):
            got = real(*args)
            change('#!/bin/sh\necho later\n')
            return got
        self.show()
        self.says(('human', 'Yes, go ahead with the setup.'))
        change('#!/bin/sh\necho other\n')
        self.assertIn('did not name slots/code-host as it is now', self.run_setup('build', status=1))
        self.show()
        self.says(('human', 'Yes, go ahead with the setup.'))
        with mock.patch.object(setup, 'agreed', late):
            self.assertIn('did not name slots/code-host as it is now', self.run_setup('build', status=1))
        self.assertFalse((self.ws / 'workspace.yaml').exists())
        self.assertIn('The workspace is shared at', self.built())
        self.assertIn('echo later', self.on_team_copy('slots/code-host'))

    def test_a_linked_folder_of_control_files_is_named_with_its_target(self):
        out = Path(self.tmp.name) / 'outside'
        self.put('settings.json', '{}', out)
        (self.ws / '.claude').symlink_to(out)
        (self.ws / '.agents').symlink_to('../later')
        lines = self.run_setup('show').splitlines()
        self.assertIn(f'  - .claude, a link to {out}: kept as it is', lines)
        self.assertIn('  - .claude/settings.json: kept as it is', lines)
        self.assertIn('  - .agents, a link to ../later: kept as it is', lines)

    def test_a_link_in_the_shared_repository_is_named_with_its_target(self):
        self.first_files({'README.md': 'x\n'})
        seed = Path(self.tmp.name) / 'seed'
        (seed / '.agents').symlink_to('../later')
        (seed / 'docs').symlink_to('README.md')
        testenv.sh(seed, 'git', 'add', '-A')
        testenv.sh(seed, 'git', 'commit', '-q', '-m', 'links')
        testenv.sh(seed, 'git', 'push', '-q', 'origin', 'HEAD:main')
        lines = [line for line in self.run_setup('show').splitlines() if 'a link to' in line]
        self.assertEqual(lines, ['  - .agents, a link to ../later: kept as it is'])
        self.built()

    def test_a_file_name_that_is_no_utf8_in_the_shared_repository_is_read(self):
        self.first_files({'README.md': 'x\n'})
        seed = Path(self.tmp.name) / 'seed'
        blob = testenv.sh(seed, 'git', 'rev-parse', 'HEAD:README.md').encode()
        subprocess.run(['git', 'update-index', '-z', '--index-info'], cwd=seed, check=True,
                       input=b''.join(b'100644 ' + blob + b'\t' + name + b'\0' for name in (b'caf\xe9.txt', b'agents/caf\xe9.yaml')))
        testenv.sh(seed, 'git', 'commit', '-q', '-m', 'names')
        testenv.sh(seed, 'git', 'push', '-q', 'origin', 'HEAD:main')
        self.assertIn('  - agents/caf', self.run_setup('show'))

    def test_the_summary_says_what_setup_fills_in_in_an_agents_file_that_is_there(self):
        self.put('AGENTS.md', 'Team <team name>\n')
        self.assertIn('  - AGENTS.md: kept, and only `<team name>` and `<core>` in it are filled in', self.run_setup('show').splitlines())
        self.built()
        self.assertEqual((self.ws / 'AGENTS.md').read_text(), 'Team Harbour Books\n')

    def test_setup_writes_through_no_link(self):
        for n, rel in enumerate(('workspace.yaml', 'constitution.md', 'AGENTS.md', 'memory', 'memory/dev', '.trampo', '.trampo/records_check.py',
                                 'memory/shared/approval-gates.md', 'slots', 'telemetry', 'memory.md')):
            for late in (False, True):
                with self.subTest(rel, late=late):
                    top = Path(self.tmp.name) / f'{n}{late}'
                    self.ws, out = top / 'ws', top / 'outside'
                    self.ws.mkdir(parents=True)
                    folder = '.' not in rel.strip('.')
                    if folder:
                        out.mkdir()
                    elif rel != 'memory.md':
                        out.write_text('mine, <team name>\n')
                    if late:
                        self.show()
                        self.says(('human', 'Yes, go ahead with the setup.'))
                    link = self.ws / rel
                    link.parent.mkdir(parents=True, exist_ok=True)
                    if link.is_dir():
                        link.rename(top / 'was')
                    link.symlink_to(out)
                    before = sorted(self.ws.rglob('*'))
                    said = self.run_setup('build' if late else 'show', status=1)
                    self.assertIn('symbolic link', said)
                    self.assertEqual(list(out.iterdir()) if folder else out.read_text() if out.exists() else '',
                                     [] if folder else '' if rel == 'memory.md' else 'mine, <team name>\n')
                    self.assertEqual(sorted(self.ws.rglob('*')), before)

    def test_a_link_setup_does_not_write_through_is_named_with_its_target(self):
        (self.ws / 'CLAUDE.md').symlink_to('constitution.md')
        self.put('constitution.md', 'old\n')
        self.assertIn('  - CLAUDE.md, a link to constitution.md: kept as it is', self.run_setup('show').splitlines())
        self.built()
        self.assertTrue((self.ws / 'CLAUDE.md').is_symlink())


class SharedFilesStay(Case):
    FILES = {'README.md': 'shared\n', 'alpha/a.md': 'a\n', 'docs/a.md': 'b\n', 'docs/sub/c.md': 'c\n', 'slots/extra': '#!/bin/sh\n', 'zeta/b.md': 'd\n'}

    def setUp(self):
        super().setUp()
        self.seed = Path(self.tmp.name) / 'seed'
        testenv.sh(Path(self.tmp.name), 'git', 'clone', '-q', str(self.remote), str(self.seed))
        for rel, text in self.FILES.items():
            (self.seed / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.seed / rel).write_text(text)
        self.push_seed('first files')

    def push_seed(self, message):
        testenv.sh(self.seed, 'git', 'add', '-A')
        testenv.sh(self.seed, 'git', 'commit', '-q', '-m', message)
        testenv.sh(self.seed, 'git', 'push', '-q', 'origin', 'HEAD:main')

    def on_the_remote(self):
        return testenv.sh(self.remote, 'git', 'ls-tree', '-r', '-z', '--name-only', 'main').split('\0')

    def stopped(self, *words):
        for _ in range(2):
            self.show()
            self.says(('human', 'Yes, go ahead with the setup.'))
            said = self.run_setup('build', status=1)
            for word in (*words, 'Nothing was committed or shared'):
                self.assertIn(word, said)
            self.assertEqual('letter case' in said, 'letter case' in words, said)
            self.assertFalse((self.ws / 'workspace.yaml').exists())
            self.assertEqual(testenv.sh(self.remote, 'git', 'log', '--format=%s', 'main'), 'first files')

    def finished(self):
        self.assertIn('The workspace is shared at', self.built())
        self.assertLessEqual(set(self.FILES), set(self.on_the_remote()))
        for rel, text in self.FILES.items():
            self.assertEqual(self.on_team_copy(rel), text.strip())

    def test_what_stands_in_the_way_of_a_shared_file_stops_the_first_share_until_it_is_gone(self):
        for name, put, away, words in (
                ('a link', lambda: docs.symlink_to(out), lambda: docs.unlink(), 'docs is a link'),
                ('a dead link', lambda: docs.symlink_to('../nowhere'), lambda: docs.unlink(), 'docs is a link'),
                ('a file', lambda: docs.write_text('mine\n'), lambda: docs.unlink(), 'docs is no folder'),
                ('a closed folder', lambda: docs.mkdir(mode=0o555), lambda: docs.chmod(0o755), 'docs takes no new file')):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                docs, out = self.ws / 'docs', Path(self.tmp.name) / 'outside'
                out.mkdir()
                (out / 'a.md').write_text('mine\n')
                put()
                self.stopped('docs/a.md', words)
                self.assertEqual([f.name for f in out.iterdir()], ['a.md'])
                away()
                self.finished()

    def test_a_folder_in_the_place_of_a_shared_file_stops_it(self):
        (self.ws / 'README.md').mkdir()
        self.stopped('README.md is a folder')
        (self.ws / 'README.md').rmdir()
        self.finished()

    @unittest.skipUnless(sys.platform == 'darwin', 'other systems hold any name')
    def test_a_name_this_disk_cannot_hold_stops_it_on_each_try(self):
        blob = testenv.sh(self.seed, 'git', 'rev-parse', 'HEAD:README.md').encode()
        subprocess.run(['git', 'update-index', '-z', '--index-info'], cwd=self.seed, check=True, input=b'100644 ' + blob + b'\tcaf\xe9.txt\0')
        testenv.sh(self.seed, 'git', 'commit', '-q', '--amend', '-m', 'first files')
        testenv.sh(self.seed, 'git', 'push', '-q', '-f', 'origin', 'HEAD:main')
        self.stopped('could not be written here', 'refuses that name', 'setup starts in a new folder')
        testenv.sh(self.seed, 'git', 'rm', '-q', '--cached', '-r', '.')
        testenv.sh(self.seed, 'git', 'add', '-A')
        self.push_seed('renamed')
        self.ws = Path(self.tmp.name) / 'new'
        self.ws.mkdir()
        self.finished()

    def test_a_control_file_that_the_first_try_did_not_reach_is_named_before_it_is_taken_over(self):
        (self.ws / 'docs').write_text('mine\n')
        self.stopped('docs is no folder')
        (self.ws / 'docs').unlink()
        self.assertFalse((self.ws / 'slots/extra').exists())
        self.assertIn('  - slots/extra: kept as it is', self.run_setup('show'))
        self.finished()

    def test_a_file_a_person_deleted_in_their_clone_comes_back_at_the_first_share_only(self):
        testenv.sh(Path(self.tmp.name), 'git', 'clone', '-q', str(self.remote), str(self.ws))
        (self.ws / 'zeta/b.md').unlink()
        self.finished()
        (self.ws / 'zeta/b.md').unlink()
        self.assertIn('already holds a workspace', self.run_setup('build', status=1))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            sync.main([str(self.ws)])
        self.assertFalse((self.ws / 'zeta/b.md').exists())

    def test_a_local_file_with_other_content_never_replaces_a_shared_one_without_a_word(self):
        mine = self.ws / 'README.md'
        for name, change in (('content', lambda: mine.write_text('mine\n')), ('right to run', lambda: (mine.write_text('shared\n'), mine.chmod(0o755))),
                             ('a link', lambda: mine.symlink_to('setup-answers.yaml')), ('a clone', lambda: mine.write_text('edited\n'))):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                mine = self.ws / 'README.md'
                if name == 'a clone':
                    testenv.sh(Path(self.tmp.name), 'git', 'clone', '-q', str(self.remote), str(self.ws))
                    mine.unlink()
                change()
                before = setup.stamp(mine)
                self.stopped('README.md', 'keep the shared', 'move their own')
                self.assertEqual(setup.stamp(mine), before)
                mine.rename(Path(self.tmp.name) / 'aside')
                self.finished()

    def test_a_local_file_like_the_shared_one_and_a_control_file_the_summary_named_do_not_stop_it(self):
        (self.ws / 'README.md').write_text('shared\n')
        (self.seed / 'AGENTS.md').write_text('the shared one\n')
        self.push_seed('first files')
        (self.ws / 'AGENTS.md').write_text('the local one\n')
        self.finished()
        self.assertEqual(self.on_team_copy('AGENTS.md'), 'the local one')

    def cloned(self, *args):
        self.tearDown()
        self.setUp()
        testenv.sh(Path(self.tmp.name), 'git', 'clone', '-q', *args, str(self.remote), str(self.ws))

    def test_what_a_person_staged_or_committed_in_their_clone_does_not_reach_the_shared_files_without_a_word(self):
        self.cloned()
        (self.ws / 'README.md').write_text('edited\n')
        testenv.sh(self.ws, 'git', 'add', 'README.md')
        self.stopped('README.md', 'this folder holds a different one')
        self.assertIn('edited', testenv.sh(self.ws, 'git', 'diff', '--cached'))
        (self.ws / 'README.md').unlink()
        self.finished()
        self.cloned()
        testenv.sh(self.ws, 'git', 'rm', '-q', 'zeta/b.md')
        said = self.built()
        self.assertIn('missing in this folder and are back: zeta/b.md', said)
        self.assertNotIn('README.md', said)
        self.assertEqual(self.on_team_copy('zeta/b.md'), 'd')
        self.cloned()
        testenv.sh(self.ws, 'git', 'rm', '-q', 'zeta/b.md', 'slots/extra')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'mine')
        self.stopped('zeta/b.md', 'slots/extra', 'a commit made in this folder', 'share that commit themselves first')
        self.assertNotIn('keep the shared one', self.run_setup('build', status=1))

    def test_a_sparse_clone_stops_in_plain_words(self):
        self.cloned()
        testenv.sh(self.ws, 'git', 'sparse-checkout', 'set', 'docs')
        for verb in ('show', 'build'):
            said = self.run_setup(verb, status=1)
            self.assertIn('holds only a part of the shared files', said)
            self.assertIn('git sparse-checkout disable', said)
        testenv.sh(self.ws, 'git', 'sparse-checkout', 'disable')
        self.finished()

    def test_an_address_that_git_rewrites_and_a_second_remote_are_not_another_address(self):
        self.cloned()
        testenv.sh(self.ws, 'git', 'config', f'url.{self.remote.parent}/.insteadOf', 'team:')
        testenv.sh(self.ws, 'git', 'remote', 'set-url', 'origin', f'team:{self.remote.name}')
        testenv.sh(self.ws, 'git', 'remote', 'add', 'backup', '/nowhere/backup.git')
        self.put_answers(self.answers.read_text().replace(str(self.remote), f'team:{self.remote.name}'))
        self.finished()

    def test_without_an_origin_any_other_remote_stops_setup_and_nothing_reaches_the_given_address(self):
        self.cloned('-o', 'backup')
        other = Path(self.tmp.name) / 'other.git'
        testenv.sh(Path(self.tmp.name), 'git', 'init', '-q', '--bare', '-b', 'main', str(other))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'upstream', str(other))
        first = self.answers.read_text()
        self.put_answers(first.replace(str(self.remote), str(other)))
        for verb in ('show', 'build'):
            said = self.run_setup(verb, status=1)
            for words in ('already tied to another shared repository', str(self.remote), 'new folder', 'takes the other remote out'):
                self.assertIn(words, said)
        self.assertFalse(setup.share(self.ws, {'branch': 'main', 'remote': str(other)})[0])
        self.assertEqual(testenv.sh(other, 'git', 'for-each-ref'), '')
        self.put_answers(first)
        self.assertIn('takes the other remote out', self.run_setup('show', status=1))
        self.assertEqual(testenv.sh(self.remote, 'git', 'log', '--format=%s', 'main'), 'first files')
        testenv.sh(self.ws, 'git', 'remote', 'remove', 'upstream')
        self.finished()

    def test_a_shared_file_that_git_would_store_in_another_form_stops_it(self):
        (self.ws / '.gitattributes').write_text('*.md ident\n')
        (self.seed / 'README.md').write_text('$Id: by hand $\n')
        testenv.sh(self.seed, 'git', 'commit', '-q', '-a', '--amend', '-m', 'first files')
        testenv.sh(self.seed, 'git', 'push', '-q', '-f', 'origin', 'HEAD:main')
        self.stopped('README.md', '.gitattributes')

    def test_the_answers_file_goes_and_a_shared_one_stays(self):
        shutil.copy(self.answers, self.ws / 'setup-answers.yaml')
        self.finished()
        self.assertFalse((self.ws / 'setup-answers.yaml').exists())
        self.tearDown()
        self.setUp()
        shutil.copy(self.answers, self.seed / 'setup-answers.yaml')
        self.push_seed('answers')
        self.finished()
        self.assertIn('setup-answers.yaml', self.on_the_remote())

    def test_a_folder_that_took_files_from_one_address_is_never_shared_to_another(self):
        other = Path(self.tmp.name) / 'other.git'
        testenv.sh(Path(self.tmp.name), 'git', 'init', '-q', '--bare', '-b', 'main', str(other))
        first = self.answers.read_text()

        def refused_for_the_other():
            self.put_answers(first.replace(str(self.remote), str(other)))
            for verb in ('show', 'build'):
                said = self.run_setup(verb, status=1)
                self.assertIn('already tied to another shared repository', said)
                self.assertIn('new folder', said)
            self.assertEqual(testenv.sh(other, 'git', 'for-each-ref'), '')
            self.put_answers(first)
        (self.ws / 'docs').write_text('mine\n')
        self.stopped('docs is no folder')
        (self.ws / 'docs').unlink()
        refused_for_the_other()
        self.finished()
        for step in ('fetch', 'reset', 'checkout-index'):
            with self.subTest(step):
                self.tearDown()
                self.setUp()
                testenv.sh(Path(self.tmp.name), 'git', 'init', '-q', '--bare', '-b', 'main', str(other))
                first = self.answers.read_text()
                self.show()
                self.says(('human', 'Yes, go ahead with the setup.'))
                real = subprocess.run

                def crash(args, **kw):
                    if step in args and str(self.ws.resolve()) in args:
                        raise KeyboardInterrupt
                    return real(args, **kw)
                with mock.patch.object(setup.subprocess, 'run', side_effect=crash), self.assertRaises(KeyboardInterrupt):
                    self.run_setup('build')
                refused_for_the_other()
                self.finished()
        self.cloned('-o', 'upstream')
        first = self.answers.read_text()
        testenv.sh(Path(self.tmp.name), 'git', 'init', '-q', '--bare', '-b', 'main', str(other))
        refused_for_the_other()
        ok, said = setup.share(self.ws, {'branch': 'main', 'remote': str(other)})
        self.assertFalse(ok)
        self.assertIn('already tied to another shared repository', said)

    def test_two_shared_names_that_differ_only_in_case_stop_it_where_the_disk_holds_one(self):
        blob = testenv.sh(self.seed, 'git', 'rev-parse', 'HEAD:docs/a.md').encode()
        subprocess.run(['git', 'update-index', '-z', '--index-info'], cwd=self.seed, check=True, input=b'100644 ' + blob + b'\tReadme.md\0')
        testenv.sh(self.seed, 'git', 'commit', '-q', '--amend', '-m', 'first files')
        testenv.sh(self.seed, 'git', 'push', '-q', '-f', 'origin', 'HEAD:main')
        if os.path.exists(str(self.ws).swapcase()):
            self.stopped('Readme.md', 'letter case', 'setup starts in a new folder')
        else:
            self.finished()
        self.assertEqual((self.on_team_copy('README.md'), self.on_team_copy('Readme.md')), ('shared', 'b'))

    def test_a_shared_repository_that_moved_on_between_two_tries_loses_nothing_and_setup_says_so(self):
        (self.ws / 'docs').write_text('mine\n')
        self.stopped('docs is no folder')
        (self.ws / 'docs').unlink()
        (self.seed / 'README.md').write_text('newer\n')
        self.push_seed('newer')
        said = self.built()
        for words in ('is not shared yet', 'changed since setup took its copy', 'sync the workspace'):
            self.assertIn(words, said)
        self.assertNotIn('the repository exists and is empty', said)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sync.main([str(self.ws)]), 0)
        self.assertEqual(self.on_team_copy('README.md'), 'newer')
        self.assertIn('Harbour Books', self.on_team_copy('workspace.yaml'))
        self.assertLessEqual(set(self.FILES), set(self.on_the_remote()))


class NoNameOnTheMachine(Case):
    def setUp(self):
        super().setUp()
        self.conf = Path(self.tmp.name) / 'gitconfig'
        self.conf.write_text('')
        self.named()

    def named(self, name='Robin Vale'):
        self.put_answers(self.answers.read_text().split('your_name:')[0].rstrip('\n') + (f'\nyour_name: {name}\n' if name else '\n'))

    def local_name(self):
        r = testenv.subprocess.run(['git', '-C', str(self.ws), 'config', '--local', 'user.name'], capture_output=True, text=True)
        return r.stdout.strip()

    def test_the_name_the_person_gave_is_shown_and_set_for_this_workspace_only(self):
        self.assertIn('You are Robin Vale.', self.show())
        self.assertFalse((self.ws / '.git').exists())
        self.assertIn('Robin Vale agreed to the setup summary', self.built())
        self.assertEqual(self.local_name(), 'Robin Vale')
        self.assertEqual(self.conf.read_text(), '')
        self.assertEqual(testenv.sh(self.remote, 'git', 'log', '-1', '--format=%an', 'main'), 'Robin Vale')
        self.assertEqual(doctor.check(self.ws)[0], [])

    def test_a_name_the_machine_already_has_is_never_replaced(self):
        self.conf.write_text('[user]\n\tname = Robin Vale\n')
        self.put_answers(self.answers.read_text().replace('  - Robin Vale\n', '  - Robin Vale\n  - Sam Okoro\n'))
        self.named('Sam Okoro')
        self.assertIn('You are Robin Vale.', self.show())
        self.built()
        self.assertEqual(self.local_name(), '')

    def test_the_name_given_must_be_an_approver_the_answers_name(self):
        self.named('Sam Okoro')
        self.show()
        self.says(('human', 'Yes, go ahead with the setup.'))
        self.assertIn('is not one of the approvers', self.run_setup('build', status=1))
        self.assertFalse((self.ws / '.git').exists())

    def test_with_no_name_at_all_the_assistant_is_told_to_ask_for_it_not_to_send_the_person_to_a_terminal(self):
        self.named(None)
        self.assertIn('not known to this machine by name', self.show())
        self.says(('human', 'Yes, go ahead with the setup.'))
        said = self.run_setup('build', status=1)
        self.assertIn('ask the person for their name', said)
        self.assertIn('your_name', said)

    def test_a_name_is_set_only_while_the_workspace_is_being_set_up(self):
        self.built()
        testenv.sh(self.ws, 'git', 'config', '--local', '--unset', 'user.name')
        self.named('Sam Okoro')
        self.says(('human', 'Yes, go ahead with the setup.'))
        self.run_setup('build', status=1)
        self.assertEqual(self.local_name(), '')
        why = hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': 'git config user.name "Sam Okoro"'}, 'cwd': str(self.ws), 'session_id': 's1'})
        self.assertIn('declared by a person', why or '')

    def test_a_shared_folder_takes_no_name_from_the_answers(self):
        self.storage = 'files'
        self.put_answers()
        self.named('Robin Vale')
        with mock.patch.dict(os.environ, {'TRAMPO_USER': ''}):
            self.assertIn('not known to this machine by name', self.show())


class FindingsSetup(Case):
    def answers_with(self, pick, mode='agents'):
        text = ANSWERS.format(storage='git', remote=f'remote: {self.remote}\n').replace('  - adhoc\n', f'  - {mode}\n')
        self.put_answers(text + f'findings: {pick}\n')

    def test_a_team_that_uses_the_findings_slot_starts_from_a_ready_made_setup_on_the_same_yes(self):
        self.answers_with('security')
        self.assertIn('findings/security.yaml', self.show())
        self.assertIn('its method to findings/security.md', self.show())
        self.built()
        self.assertEqual(self.on_team_copy('findings/security.yaml'), (HERE.parent / 'findings/security.yaml').read_text().strip())
        self.assertEqual(self.on_team_copy('findings/security.md'), (HERE.parent / 'findings/security.md').read_text().strip())
        self.assertEqual(findings_setup.read(self.ws, 'security')[1], [])
        self.assertFalse([f for f in doctor.check(self.ws)[0] if 'findings' in f])

    def test_a_findings_setup_is_refused_without_the_findings_slot_or_a_ready_made_name(self):
        for mode, pick, why in (('adhoc', 'security', 'the chosen parts use no findings slot'),
                                ('agents', 'audit', "'audit' is not a ready-made findings setup: one of security")):
            self.answers_with(pick, mode)
            with self.assertRaises(setup.Refused) as e:
                setup.answers_of(self.answers)
            self.assertIn(why, str(e.exception))

    def test_answers_with_a_line_that_fits_nowhere_are_refused_by_its_number(self):
        self.answers_with('security')
        text = self.answers.read_text().rstrip('\n') + '\n'
        self.answers.write_text(text + 'extra:\n  send: s\n  - FAKE\n')
        with self.assertRaises(setup.Refused) as e:
            setup.answers_of(self.answers)
        self.assertIn(f'line {text.count(chr(10)) + 3} of the answers', str(e.exception))
        self.assertNotIn('FAKE', str(e.exception))

    def test_the_skill_offers_a_findings_setup_only_with_the_findings_slot(self):
        text = ' '.join((HERE.parent / 'skills/setup/SKILL.md').read_text().split())
        self.assertIn('Offer a findings setup only when the team will fill the findings slot', text)
        self.assertIn('ask which ready-made one to start from', text)
        self.assertIn('`findings`', text)


class TimeZone(Case):
    def zone_of_built(self):
        self.built()
        return common.parse_yaml(self.on_team_copy('workspace.yaml'))['timezone']

    def test_setup_writes_the_machines_zone_and_never_leaves_the_placeholder(self):
        with mock.patch.object(common, 'machine_zone', return_value='Europe/Paris'):
            self.assertEqual(self.zone_of_built(), 'Europe/Paris')
        self.assertNotIn('<IANA', self.on_team_copy('workspace.yaml'))
        self.assertEqual(doctor.check(self.ws)[1], [])

    def test_a_zone_in_the_answers_wins_over_the_machines(self):
        self.put_answers(ANSWERS.format(storage='git', remote=f'remote: {self.remote}\n') + 'timezone: Asia/Tokyo\n')
        with mock.patch.object(common, 'machine_zone', return_value='Europe/Paris'):
            self.assertEqual(self.zone_of_built(), 'Asia/Tokyo')

    def test_a_machine_with_no_readable_zone_asks_once_and_writes_nothing(self):
        with mock.patch.object(common, 'machine_zone', return_value=''):
            said = self.run_setup('show', status=1)
        self.assertIn('timezone:', said)
        self.assertIn('IANA', said)
        self.assertFalse((self.ws / 'workspace.yaml').exists())

    def test_a_zone_python_does_not_know_is_refused(self):
        self.put_answers(ANSWERS.format(storage='git', remote=f'remote: {self.remote}\n') + 'timezone: Mars/Phobos\n')
        self.assertIn('Mars/Phobos', self.run_setup('show', status=1))

    def test_the_machines_zone_is_read_from_the_environment_and_the_system_link(self):
        with mock.patch.dict(os.environ, {'TZ': 'Europe/Paris'}):
            self.assertEqual(common.machine_zone(), 'Europe/Paris')
        with mock.patch.dict(os.environ, {'TZ': 'Not/AZone'}), mock.patch('os.path.realpath', return_value='/usr/share/zoneinfo/Asia/Tokyo'):
            self.assertEqual(common.machine_zone(), 'Asia/Tokyo')

    def test_the_summary_names_the_zone(self):
        with mock.patch.object(common, 'machine_zone', return_value='Europe/Paris'):
            self.assertIn('time zone: Europe/Paris', self.show())


class Hours(Case):
    def give(self, extra=''):
        self.put_answers(ANSWERS.format(storage='git', remote=f'remote: {self.remote}\n') + extra)

    def show_text(self):
        return setup.summary(self.ws, setup.answers_of(self.answers))

    def team(self):
        self.built()
        return common.parse_yaml(self.on_team_copy('workspace.yaml'))

    def test_the_full_setup_writes_the_defaults_when_the_answers_name_no_hours(self):
        cfg = self.team()
        self.assertEqual({k: cfg[k] for k in hours.DEFAULTS}, hours.DEFAULTS)
        self.assertEqual(doctor.check(self.ws)[0], [])

    def test_the_summary_shows_both_settings_and_the_answers_change_them(self):
        self.assertIn('People hours: mon,tue,wed,thu,fri 09:00 to 17:00', self.show_text())
        self.assertIn('Agent hours: mon,tue,wed,thu,fri 09:00 to 17:00', self.show_text())
        self.give('people_hours:\n  days: mon-sat\n  start: 08:00\n  end: 18:00\nagent_hours: always\n')
        text = self.show_text()
        self.assertIn('People hours: mon,tue,wed,thu,fri,sat 08:00 to 18:00', text)
        self.assertIn('Agent hours: every hour', text)
        cfg = self.team()
        self.assertEqual(cfg['people_hours'], {'days': 'mon-sat', 'start': '08:00', 'end': '18:00'})
        self.assertEqual(cfg['agent_hours'], 'always')
        self.assertEqual(doctor.check(self.ws)[0], [])

    def test_an_agent_block_of_its_own_is_written_as_a_block(self):
        self.give('agent_hours:\n  days: mon-sun\n  start: 00:00\n  end: 23:59\n')
        self.assertEqual(self.team()['agent_hours'], {'days': 'mon-sun', 'start': '00:00', 'end': '23:59'})

    def test_hours_that_are_not_a_window_are_refused(self):
        self.give('people_hours:\n  days: someday\n')
        self.assertIn('people_hours', self.run_setup('show', status=1))
        self.assertFalse((self.ws / 'workspace.yaml').exists())

    def test_the_summary_shows_release_days_and_the_answers_change_them(self):
        self.assertIn('Release days: every hour', self.show_text())
        self.give('release_days:\n  days: mon-thu\n  start: 08:00\n  end: 17:00\n')
        self.assertIn('Release days: mon,tue,wed,thu 08:00 to 17:00', self.show_text())
        self.assertEqual(self.team()['release_days'], {'days': 'mon-thu', 'start': '08:00', 'end': '17:00'})
        self.assertEqual(doctor.check(self.ws)[0], [])

    def test_the_full_setup_writes_unlimited_release_days_when_the_answers_name_none(self):
        self.assertEqual(self.team()['release_days'], 'always')

    def test_release_days_that_are_not_a_window_are_refused(self):
        self.give('release_days:\n  days: someday\n')
        self.assertIn('release_days', self.run_setup('show', status=1))

    def test_the_skill_asks_for_release_days_with_the_default_said_first_and_lite_does_not(self):
        text = (HERE.parent / 'skills/setup/SKILL.md').read_text()
        full = text.split('## 0. Lite or full')[1].split('\n## ')[1]
        self.assertIn('**Release days:**', full)
        self.assertIn('every hour', full.split('**Release days:**')[1])

    def test_the_skill_asks_both_in_the_full_interview_and_lite_asks_neither(self):
        text = (HERE.parent / 'skills/setup/SKILL.md').read_text()
        self.assertIn('**People hours and agent hours:**', text.split('## 0. Lite or full')[1].split('\n## ')[1])
        self.assertIn('the working week', text.split('## 0. Lite or full')[1].split('\n## ')[0])


class VersionNotice(Case):
    def after(self, said):
        self.put_answers(ANSWERS.format(storage='git', remote=f'remote: {self.remote}\n') + said)
        summary = self.run_setup('show')
        self.built()
        said = [line for line in summary.splitlines() if 'newer version' in line]
        return said, version_notice.on(common.config(self.ws)), (self.ws / 'workspace.yaml').read_text().splitlines()

    def test_a_yes_writes_the_line_with_one_comment(self):
        said, on, lines = self.after('version_notice: yes\n')
        self.assertTrue(said[0].endswith(': yes'), said)
        self.assertTrue(on)
        self.assertEqual([line for line in lines if 'version_notice' in line], ['version_notice: on'])
        self.assertTrue(lines[lines.index('version_notice: on') - 1].startswith('# '))
        self.assertEqual(doctor.check(self.ws)[0], [])

    def test_a_no_writes_no_line_and_leaves_it_off(self):
        said, on, lines = self.after('version_notice: no\n')
        self.assertTrue(said[0].endswith(': no'), said)
        self.assertEqual((on, [line for line in lines if 'version_notice' in line]), (False, []))

    def test_without_the_answer_no_line_is_written_and_it_is_off(self):
        said, on, lines = self.after('')
        self.assertTrue(said[0].endswith(': no'), said)
        self.assertEqual((on, [line for line in lines if 'version_notice' in line]), (False, []))

    def test_another_answer_is_refused(self):
        self.put_answers(ANSWERS.format(storage='git', remote='') + 'version_notice: weekly\n')
        self.assertIn('version_notice takes on or off', self.run_setup('show', status=1))

    def test_lite_takes_the_answer_too(self):
        repo = Path(self.tmp.name) / 'shop'
        repo.mkdir()
        self.put_answers(f'setup: lite\nteam: Harbour Books\napprovers:\n  - Robin Vale\nrepositories:\n  - {repo}\nversion_notice: on\n')
        self.built()
        self.assertTrue(version_notice.on(common.config(self.ws)))

    def test_the_skill_asks_it_in_both_interviews(self):
        text = (HERE.parent / 'skills/setup/SKILL.md').read_text()
        self.assertEqual(text.count('**Notice of a newer version'), 2)


class TheSkill(unittest.TestCase):
    def test_setup_builds_through_the_command_and_asks_for_the_teams_own_rules(self):
        text = ' '.join((HERE.parent / 'skills/setup/SKILL.md').read_text().split())
        for words in ('SETUP . show setup-answers.yaml', 'SETUP . build setup-answers.yaml', 'scripts/setup.py', "The team's own rules", 'Read the whole summary to the person',
                      'never ask a person to type a command'):
            self.assertIn(words, text)
        for words in ('git init', 'push it'):
            self.assertNotIn(words, text)


if __name__ == '__main__':
    unittest.main()
