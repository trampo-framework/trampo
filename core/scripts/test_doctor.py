#!/usr/bin/env python3
import json
import os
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
import event  # noqa: E402
import instructions  # noqa: E402

ENTRY = '## Exports run at night (2026-01-05, billing-export)\n\nThe export job starts at 02:00.\n**How to apply:** look after 03:00.\n'


class Case(unittest.TestCase):
    storage = 'git'
    extra = ''

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws', self.storage, extra=self.extra)
        self.put('memory.md', '# Memory\n\n## Categories\n\n| File | Subject | Read trigger |\n|---|---|---|\n'
                 '| `memory/shared/shared.md` | Shared facts | Before any work |\n')
        self.put('memory/shared/shared.md', '| `memory/shared/tools.md` | Tools | Before using a tool |\n')
        self.put('memory/shared/tools.md', ENTRY)
        self.put('.claude/settings.json', (HERE.parent / 'seeds/.claude/settings.json').read_text())

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, text):
        f = self.ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def check(self, **kw):
        return doctor.check(self.ws, **kw)

    def assertIn_any(self, needle, lines):
        self.assertTrue(any(needle in l for l in lines), f'{needle!r} not in {lines}')


class Basics(Case):
    def test_a_seeded_workspace_is_clean(self):
        self.assertEqual(self.check(), ([], []))

    def test_the_label_check_is_daily_weekly_monthly_or_ad_hoc_and_nothing_else(self):
        head = f'storage: git\ncore_version: {testenv.VERSION}\n'
        for word, bad in (('daily', False), ('weekly', False), ('monthly', False), ('ad hoc', False), ('ad-hoc', False),
                          ('fortnightly', True), ('0', True), ('', True)):
            with self.subTest(word=word):
                self.put('workspace.yaml', head + f'label_check: {word}\n')
                fails = self.check()[0]
                self.assertEqual(any('label_check' in f for f in fails), bad, fails)

    def test_the_seed_asks_for_a_weekly_label_check_and_passes_the_health_check(self):
        seed = (HERE.parent / 'seeds' / 'workspace.yaml').read_text()
        self.assertRegex(seed, r'(?m)^label_check: weekly\b')
        self.put('workspace.yaml', seed.replace('core_version: 0.10.0', f'core_version: {testenv.VERSION}'))
        self.assertEqual([f for f in self.check()[0] if 'label_check' in f], [])

    def test_owner_validation_off_with_no_recorded_decision_is_reported(self):
        head = f'storage: git\ncore_version: {testenv.VERSION}\n'
        self.put('workspace.yaml', head + 'owner_validation: off\n')
        fails, warns = self.check()
        self.assertIn_any('owner validation is off with no recorded decision', warns)
        self.assertEqual(fails, [])
        self.put('workspace.yaml', head + 'owner_validation: off\ndecisions:\n  owner_validation: the owner reviews on the code host\n')
        self.assertEqual(self.check(), ([], []))
        self.put('workspace.yaml', head + 'owner_validation: maybe\n')
        self.assertIn_any('owner_validation is', self.check()[0])

    def test_the_seed_turns_the_owner_validation_gate_on(self):
        import common
        seed = (HERE.parent / 'seeds' / 'workspace.yaml').read_text()
        self.assertEqual(common.parse_yaml(seed).get('owner_validation'), 'on')

    def test_the_version_pin_and_the_storage_kind_are_failures(self):
        self.put('workspace.yaml', 'storage: tape\ncore_version: 0.0.1\n')
        fails, _ = self.check()
        self.assertIn_any('storage must be files or git', fails)
        self.assertIn_any('core version mismatch', fails)

    def test_a_gated_command_with_no_approver_is_a_failure(self):
        self.put('workspace.yaml', f'storage: git\ncore_version: {testenv.VERSION}\ngated_commands:\n  send: deliver\\.sh\n')
        self.assertIn_any('nobody can approve', self.check()[0])

    def test_a_symbolic_link_is_never_followed(self):
        (self.ws / 'memory' / 'link.md').symlink_to(self.ws / 'memory.md')
        self.assertIn_any('symbolic link', self.check()[0])

    def test_size_and_routing_only_warn(self):
        self.put('workspace.yaml', f'storage: git\ncore_version: {testenv.VERSION}\ncaps:\n  file_words: 5\n  index_words: 5\n')
        self.put('memory/shared/unlisted.md', ENTRY)
        fails, warns = self.check()
        self.assertEqual(fails, [])
        self.assertIn_any('memory/shared/tools.md has', warns)
        self.assertIn_any('memory.md has', warns)
        self.assertIn_any('memory/shared/unlisted.md is in no index', warns)

    def test_settings_too_long_to_read_beside_another_file_warn(self):
        f = self.ws / 'workspace.yaml'
        self.assertNotIn('over the', ' '.join(doctor.check(self.ws)[1]))
        f.write_text(f.read_text() + '# x\n' * doctor.common.SETTINGS_CAP)
        self.assertIn(f'over the {doctor.common.SETTINGS_CAP}', ' '.join(doctor.check(self.ws)[1]))

    def test_a_claim_about_live_state_needs_its_stamp(self):
        self.put('memory/shared/tools.md', '## The night export is disabled (2026-01-05, billing-export)\n\nOff.\n**How to apply:** ask.\n')
        self.assertIn_any('claims live state', self.check()[0])
        self.put('memory/shared/tools.md', '## The night export is disabled (2026-01-05, billing-export)\n\nOff.\n'
                 'As of 2026-01-05 (billing-export); re-check: crontab -l\n**How to apply:** ask.\n')
        self.assertEqual(self.check()[0], [])

    def test_text_that_looks_personal_warns_and_a_secret_warns_on_git(self):
        self.put('sessions/a/session.md', 'Call 555-010-1234 or write to sam@example.org\npassword = hunter2hunter2\n')
        fails, warns = self.check()
        self.assertEqual(fails, [])
        self.assertIn_any('an email address', warns)
        self.assertIn_any('a password assignment', warns)


class Files(Case):
    storage = 'files'

    def journal(self, rel, text):
        src = Path(self.tmp.name) / 'draft'
        src.write_text(text)
        with mock.patch.dict(os.environ, {'TRAMPO_USER': 'Sam Okoro'}), mock.patch('builtins.print'):
            event.main(['journal', '--ws', str(self.ws), '--sid', 's1', '--path', rel, '--from', str(src)])

    def test_a_hand_edit_fails_until_a_person_decides(self):
        self.journal('memory/shared/tools.md', ENTRY)
        self.assertEqual(self.check()[0], [])
        self.put('memory/shared/tools.md', ENTRY + 'by hand\n')
        self.assertIn_any('differs from its journal', self.check()[0])

    def test_rebuild_puts_back_only_what_is_missing(self):
        self.journal('memory/shared/tools.md', ENTRY)
        (self.ws / 'memory/shared/tools.md').unlink()
        self.assertIn_any('differs from its journal', self.check()[0])
        self.assertEqual(self.check(rebuild=True)[0], [])
        self.assertEqual((self.ws / 'memory/shared/tools.md').read_text(), ENTRY)

    def test_a_secret_in_a_shared_folder_is_a_failure(self):
        self.put('sessions/a/session.md', 'password = hunter2hunter2\n')
        self.assertIn_any('Nothing sensitive', self.check()[0])

    def test_an_unreadable_ledger_line_is_a_failure(self):
        self.put('telemetry/events/s9.jsonl', 'not json\n{"sid": "s9", "ts": 7, "ev": "note"}\n{"ts": "2026-01-05T09:00:00Z", "ev": "note"}\n'
                 '{"sid": "", "ev": "note"}\n{"sid": "a b", "ev": "note"}\n')
        self.assertEqual([f for f in self.check()[0] if 'ledger line' in f],
                         [f'unreadable ledger line s9.jsonl:{n}' for n in (1, 2, 3, 4, 5)])


class BadLedgerFile(Case):
    def test_the_health_check_names_each_file_it_skipped_and_what_to_do(self):
        for how in testenv.BAD_LEDGERS:
            with self.subTest(how):
                mend = testenv.spoil(self.ws / 'telemetry/events/s9.jsonl', how)
                said = [f for f in self.check()[0] if f.startswith('ledger file skipped: s9.jsonl')]
                self.assertEqual(len(said), 1)
                self.assertIn('A person', said[0])
                mend()
        self.assertEqual(self.check()[0], [])


    def test_a_file_name_cannot_forge_a_line_of_the_health_check(self):
        events = self.ws / 'telemetry/events'
        events.mkdir(parents=True)
        for n, make in enumerate((lambda f: f.mkdir(), lambda f: f.symlink_to('gone'), lambda f: f.write_text('not json\n'))):
            make(events / f'a\nFAIL  \x1b[2J forged {n}.jsonl')
        fails = [f for f in self.check()[0] if 'forged' in f]
        self.assertEqual(len(fails), 4)
        self.assertFalse([f for f in fails if not f.isprintable()])


class BadLedgerFileOnFiles(Case):
    storage = 'files'
    journal = Files.journal

    def test_a_rebuild_or_a_difference_from_the_journal_waits_for_the_whole_ledger(self):
        self.journal('memory/shared/tools.md', ENTRY)
        event.append(self.ws, 's2', {'ev': 'write', 'path': 'memory/shared/tools.md', 'prev_sha': event.sha(ENTRY), 'text': ENTRY + 'more\n'})
        (self.ws / 'memory/shared/tools.md').unlink()
        testenv.spoil(self.ws / 'telemetry/events/s2.jsonl', 'folder')
        fails = self.check(rebuild=True)[0]
        self.assertFalse((self.ws / 'memory/shared/tools.md').exists())
        self.assertFalse([f for f in fails if 'differs from its journal' in f])
        self.assertIn_any('ledger file skipped: s2.jsonl', fails)


class Reviews(Case):
    BODY = '## Repeated causes\n\nNone found, 1 session compared.\n\n## Standing warnings\n\nThe health check printed none.\n'

    def setUp(self):
        super().setUp()
        event.main(['emit', '--ws', str(self.ws), '--sid', 's1', '--kind', 'card', '--ev', 'start', '--subject', 'billing-export'])
        event.main(['emit', '--ws', str(self.ws), '--sid', 's1', '--kind', 'card', '--ev', 'end', '--outcome', 'done',
                    '--goal-met', 'the export ran and its row count matched'])
        self.line = event.stats_lines(doctor.load_events(self.ws)[0])[0]

    def test_a_review_that_quotes_the_totals_line_passes_and_a_fresh_copy_recounts_it(self):
        self.put('retros/2026-01-12.md', f'# Review\n\n`{self.line}`\n\n{self.BODY}')
        self.assertEqual(self.check()[0], [])
        copy = Path(self.tmp.name) / 'clone'
        testenv.sh(self.tmp.name, 'cp', '-R', str(self.ws), str(copy))
        self.assertEqual(doctor.check(copy)[0], [])

    def test_a_review_with_no_totals_line_or_one_the_ledger_does_not_give_fails(self):
        self.put('retros/2026-01-12.md', f'# Review\n\n{self.BODY}')
        self.assertIn_any('quotes no totals line', self.check()[0])
        self.put('retros/2026-01-12.md', f"# Review\n\n`{self.line.replace('1 sessions ended', '4 sessions ended')}`\n\n{self.BODY}")
        self.assertIn_any('does not match the ledger', self.check()[0])

    def test_only_the_newest_review_is_recounted_and_each_needs_its_two_sections(self):
        self.put('retros/2026-01-05.md', f'# Review\n\nwritten before the totals line\n\n{self.BODY}')
        self.put('retros/2026-01-12.md', f'# Review\n\n`{self.line}`\n\n## Repeated causes\n\nNone found.\n')
        fails = self.check()[0]
        self.assertIn_any('retros/2026-01-12.md has no "Standing warnings" section', fails)
        self.assertFalse(any('2026-01-05' in f for f in fails), fails)


class Improvements(Case):
    HEAD = '| edit | date | measure | by how much | verdict | cohorts |\n| --- | --- | --- | --- | --- | --- |\n'
    GOOD = '| shorter close note | 2026-01-05 | blocks per session | 20% fewer | helped | 24 before, 31 after |\n'

    def table(self, *rows):
        self.put('memory/dev/improvements.md', self.HEAD + ''.join(rows))
        return [f for f in self.check()[0] if 'improvements' in f]

    def test_a_complete_row_passes(self):
        self.assertEqual(self.table(self.GOOD), [])

    def test_a_row_with_no_cohort_sizes_is_named(self):
        got = self.table('| shorter close note | 2026-01-05 | blocks per session | 20% fewer | helped |  |\n')
        self.assertEqual(len(got), 1)
        self.assertIn('"shorter close note"', got[0])
        self.assertIn('the cohort sizes', got[0])

    def test_a_row_with_one_cohort_size_is_still_named(self):
        self.assertIn('the cohort sizes', self.table('| a | 2026-01-05 | m | 1% | hurt | 24 |\n')[0])

    def test_a_row_lacking_its_date_measure_amount_or_verdict_says_each(self):
        got = self.table('| a |  |  |  |  | 3 and 4 |\n')[0]
        for lack in ('its date', 'the measure it should move', 'by how much', 'a verdict'):
            self.assertIn(lack, got)

    def test_a_verdict_outside_the_five_is_not_a_verdict(self):
        self.assertIn('a verdict', self.table('| a | 2026-01-05 | m | 1% | probably fine | 3 and 4 |\n')[0])

    def test_each_bad_row_is_named_and_the_good_one_is_not(self):
        got = self.table(self.GOOD, '| bad one | 2026-01-05 | m | 1% | helped |  |\n')
        self.assertEqual(len(got), 1)
        self.assertIn('bad one', got[0])


class Findings(Case):
    SETUP = ('sources:\n  in: web-app\n  out: sandbox\nranks:\n  - critical\nguards:\n  - no-production\nproof: reproduction\n'
             'output: item\ninterval: 60\ncap: 5\n')

    def slot_lists(self, *sources):
        rows = ''.join(f'{{"source": "{s}", "covers": "{s} main", "read_at": null}}\\n' for s in sources)
        self.put('slots/findings', f'#!/bin/sh\n[ "$1" = sources ] && printf \'{rows}\'\n')
        (self.ws / 'slots/findings').chmod(0o755)

    def test_a_setup_that_fails_a_check_fails_the_health_check(self):
        self.put('findings/security.yaml', self.SETUP.replace('cap: 5', 'cap: 0'))
        self.put('findings/reports.yaml', self.SETUP)
        fails = self.check()[0]
        self.assertIn_any('findings/security.yaml: cap: is 0', fails)
        self.assertFalse(any('reports.yaml' in f for f in fails), fails)

    def test_each_source_the_slot_lists_and_a_setup_classes_nowhere_is_named_once(self):
        self.put('findings/security.yaml', self.SETUP)
        self.slot_lists('web-app', 'new-app', 'sandbox', 'other-app')
        fails, warns = self.check()
        self.assertEqual(fails, [])
        said = [w for w in warns if 'findings/security.yaml' in w]
        self.assertEqual(len(said), 1, warns)
        self.assertIn('classes 2 of', said[0])
        self.assertEqual((said[0].count('new-app'), said[0].count('other-app'), said[0].count('web-app')), (1, 1, 0))

    def test_a_slot_that_does_not_answer_counts_nothing_and_says_so(self):
        self.put('findings/security.yaml', self.SETUP)
        self.assertIn_any('so no unmapped source was counted', self.check()[1])


class TimeZone(Case):
    def zone(self, text):
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + f'timezone: {text}\n')
        return self.check()[1]

    def test_a_placeholder_or_an_unknown_zone_warns_and_a_known_one_does_not(self):
        self.assertIn_any('timezone', self.zone('<IANA zone, e.g. Europe/Paris>'))

    def test_an_unknown_zone_warns(self):
        self.assertIn_any('Mars/Phobos', self.zone('Mars/Phobos'))

    def test_a_known_zone_is_clean(self):
        self.assertEqual(self.zone('Europe/Paris'), [])



class PartsList(Case):
    def add(self, text):
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + text)
        return self.check()

    def parts_warns(self, text):
        fails, warns = self.add(text)
        self.assertEqual(fails, [])
        return [w for w in warns if 'parts:' in w or 'modes:' in w]

    def test_a_block_list_of_shipped_parts_is_clean(self):
        self.assertEqual(self.add('parts:\n  - mode-card\n  - runbooks\n'), ([], []))

    def test_an_empty_list_is_clean(self):
        for text in ('parts: []\n', 'parts:\n', 'parts: ""\n'):
            with self.subTest(text=text):
                self.setUp()
                self.assertEqual(self.add(text), ([], []))

    def test_a_list_on_one_line_warns_and_shows_the_block_form(self):
        warns = self.parts_warns('parts: [mode-card, runbooks]\n')
        self.assertEqual(len(warns), 1, warns)
        self.assertIn('one "- name" per line', warns[0])
        self.assertIn('`  - mode-card`', warns[0])
        self.assertIn('`  - runbooks`', warns[0])

    def test_a_bare_name_warns_like_a_list_on_one_line(self):
        warns = self.parts_warns('parts: mode-card\n')
        self.assertEqual(len(warns), 1, warns)
        self.assertIn('`  - mode-card`', warns[0])

    def test_a_number_warns_with_no_suggested_name(self):
        warns = self.parts_warns('parts: 5\n')
        self.assertEqual(len(warns), 1, warns)
        self.assertNotIn('`  - ', warns[0])

    def test_modes_on_one_line_warns_and_suggests_parts_with_the_prefix(self):
        warns = self.parts_warns('modes: [card, run]\n')
        self.assertEqual(len(warns), 1, warns)
        self.assertIn('modes:', warns[0])
        self.assertIn('`  - mode-card`', warns[0])
        self.assertIn('`  - mode-run`', warns[0])

    def test_a_long_list_on_one_line_suggests_at_most_twenty_names(self):
        names = ', '.join(f'mode-x{i}' for i in range(500))
        warns = self.parts_warns(f'parts: [{names}]\n')
        self.assertEqual(len(warns), 1)
        self.assertLessEqual(warns[0].count('`  - '), 20)
        self.assertLess(len(warns[0]), 2000)

    def test_a_name_that_is_not_safe_is_not_put_in_a_suggested_line(self):
        warns = self.parts_warns('parts: [mode-card, $(rm -rf x), `y`]\n')
        self.assertEqual(len(warns), 1, warns)
        self.assertIn('`  - mode-card`', warns[0])
        self.assertNotIn('- $(rm', warns[0])
        self.assertNotIn('- `y`', warns[0])

    def test_a_mode_name_without_its_prefix_warns_and_suggests_the_part(self):
        warns = self.parts_warns('parts:\n  - card\n')
        self.assertEqual(len(warns), 1, warns)
        self.assertIn('card', warns[0])
        self.assertIn('mode-card', warns[0])

    def test_a_typo_suggests_the_closest_part(self):
        warns = self.parts_warns('parts:\n  - mode-crad\n')
        self.assertEqual(len(warns), 1, warns)
        self.assertIn('mode-card', warns[0])

    def test_a_name_like_no_part_warns_without_a_suggestion(self):
        warns = self.parts_warns('parts:\n  - zzzzzz\n')
        self.assertEqual(len(warns), 1, warns)
        self.assertNotIn('did you mean', warns[0])

    def test_many_unknown_names_give_a_bounded_number_of_lines(self):
        names = ''.join(f'  - zz{i}\n' for i in range(3000))
        warns = self.parts_warns('parts:\n' + names)
        self.assertLessEqual(len(warns), doctor.SUGGESTED_MAX + 1)
        self.assertIn_any('2980 more', warns)
        self.assertLess(sum(map(len, warns)), 20000)

    def test_the_core_listed_is_harmless(self):
        self.assertEqual(self.add('parts:\n  - core\n  - mode-card\n'), ([], []))

    def test_a_broken_install_skips_the_name_check(self):
        with mock.patch('setup.installed_parts', return_value={}):
            self.assertEqual(doctor.parts_warnings({'parts': ['card']}), [])
        with mock.patch('setup.installed_parts', side_effect=OSError('gone')):
            self.assertEqual(doctor.parts_warnings({'parts': ['card']}), [])

    def test_only_modes_warns_once_with_the_lines_to_write(self):
        for text in ('modes:\n  - card\n  - run\n', 'parts: []\nmodes:\n  - card\n  - run\n'):
            with self.subTest(text=text):
                self.setUp()
                warns = self.parts_warns(text)
                self.assertEqual(len(warns), 1, warns)
                self.assertIn('one release', warns[0])
                self.assertIn('`  - mode-card`', warns[0])
                self.assertIn('`  - mode-run`', warns[0])

    def test_modes_beside_a_filled_parts_list_does_not_warn(self):
        self.assertEqual(self.add('parts:\n  - mode-card\nmodes:\n  - run\n'), ([], []))

    def test_a_listed_part_whose_dependency_is_not_listed_is_clean(self):
        self.assertEqual(self.add('parts:\n  - mode-run\n'), ([], []))

class Unshared(Case):
    def commit(self, message):
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', message)

    def test_a_workspace_with_no_origin_and_no_commits_stays_clean(self):
        self.assertEqual(self.check(), ([], []))

    def test_an_origin_without_the_team_branch_warns(self):
        self.commit('Founding setup')
        bare = Path(self.tmp.name) / 'team.git'
        testenv.sh(Path(self.tmp.name), 'git', 'init', '-q', '--bare', str(bare))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(bare))
        self.assertIn_any('the team branch cannot be told', self.check()[1])
        common.ask_origin(self.ws)
        self.assertIn_any('origin has no main branch', self.check()[1])

    def test_an_unapproved_control_file_commit_is_named_before_the_first_share(self):
        self.commit('Founding setup')
        self.put('workspace.yaml', (self.ws / 'workspace.yaml').read_text() + 'modes:\n  - card\n')
        self.commit('Turn on a mode')
        self.assertIn_any('not shared yet, and the push will not catch it', self.check()[1])
        self.assertIn_any('workspace.yaml', self.check()[1])

    def test_a_merged_branch_with_a_first_commit_of_its_own_is_read_too(self):
        self.commit('Founding setup')
        run = lambda *a: testenv.sh(self.ws, 'git', *a)
        run('checkout', '-q', '--orphan', 'side')
        self.put('slots/tracker', '#!/bin/sh\n')
        self.commit('A tracker')
        run('checkout', '-q', 'main')
        run('merge', '-q', '--no-ff', '--allow-unrelated-histories', '-m', 'merge side', 'side')
        self.assertIn_any('slots/tracker', [w for w in self.check()[1] if 'not shared yet' in w])


class StalePaths(Case):
    def test_paths_under_a_moved_folder_are_grouped_by_the_folder_that_is_gone(self):
        home = Path(self.tmp.name) / 'home'
        (home / 'Projects' / 'new-name').mkdir(parents=True)
        old = home / 'Projects' / 'old-name'
        self.put('sessions/a/session.md', f'Read `{old}/slots/tracker` and {old}/runbooks/flows/x.md.\n')
        self.put('drafts/b.md', f'See {old}/sessions/a/session.md\n')
        self.put('sessions/c/session.md', f'Kept at {home}/Projects/new-name and in /usr/lib/x.\n')
        self.put('sessions/d/brief.md', f'Write {self.ws}/sessions/d/report.md when done.\n')
        said = doctor.check_stale_paths(self.ws, doctor.walk(self.ws)[0], home=home)
        self.assertEqual(len(said), 1, said)
        self.assertIn('2 record files', said[0])
        self.assertIn(str(old), said[0])

    def test_a_workspace_with_no_full_paths_is_clean(self):
        self.assertEqual(doctor.check_stale_paths(self.ws, doctor.walk(self.ws)[0], home=self.tmp.name), [])


class TeamRules(Case):
    def setUp(self):
        super().setUp()
        self.put('constitution.md', '# Harbour Books: team constitution\n\n- **Tides:** name the tide table read.\n')

    def said(self, files):
        for rel, text in files.items():
            self.put(rel, text)
        fails, warns = self.check()
        self.assertEqual(fails, [])
        return [w for w in warns if 'constitution.md' in w]

    def assertWarns(self, files):
        self.assertEqual(len(self.said(files)), 1, files)

    def test_a_workspace_whose_instructions_never_import_the_rules_warns_with_the_line_to_add(self):
        said = self.said({'CLAUDE.md': '@AGENTS.md\n', 'AGENTS.md': 'The team rules are in `constitution.md`.\n'})
        self.assertEqual(len(said), 1, said)
        self.assertIn('Add the line `@constitution.md` at the end of CLAUDE.md', said[0])
        self.assertIn("with an approver's yes naming CLAUDE.md", said[0])

    def test_with_no_claude_md_the_warning_names_both_lines(self):
        said = self.said({'AGENTS.md': 'Rules.\n'})
        self.assertEqual(len(said), 1, said)
        self.assertIn('Create CLAUDE.md with the lines `@AGENTS.md` and `@constitution.md`', said[0])

    def test_an_import_in_any_place_the_runtime_reads_at_a_start_is_enough(self):
        for files in ({'CLAUDE.md': '@AGENTS.md\n@constitution.md\n'}, {'CLAUDE.md': 'Our rules: @./constitution.md first\n'},
                      {'CLAUDE.md': '@AGENTS.md\n', 'AGENTS.md': '@constitution.md\n'},
                      {'CLAUDE.md': '@docs/a.md\n', 'docs/a.md': '@../constitution.md\n'},
                      {'.claude/CLAUDE.md': '@../constitution.md\n'}, {'AGENTS.md': '@constitution.md\n'},
                      {'CLAUDE.md': 'x\n', '.claude/rules/team.md': '@../../constitution.md\n'}):
            with self.subTest(files=files):
                self.tearDown()
                self.setUp()
                self.assertEqual(self.said(files), [])

    def test_a_start_hook_of_the_teams_own_that_names_the_file_is_enough(self):
        hook = {'hooks': {'SessionStart': [{'hooks': [{'type': 'command', 'command': 'cat constitution.md'}]}]}}
        self.assertEqual(self.said({'CLAUDE.md': '@AGENTS.md\n', '.claude/settings.json': json.dumps(hook)}), [])

    def test_settings_that_name_the_file_elsewhere_or_cannot_be_read_are_not_enough(self):
        for text in ('{"permissions": {"deny": ["Edit(constitution.md)"]}}', '{"hooks": ["constitution.md"]}', '["constitution.md"]', '{'):
            with self.subTest(text=text):
                self.assertWarns({'CLAUDE.md': '@AGENTS.md\n', '.claude/settings.json': text})

    def test_an_instruction_file_where_workers_write_fails_with_its_place(self):
        for rel in ('sessions/W-1/x/CLAUDE.md', 'telemetry/events/AGENTS.md', '.trampo/state/x/.claude/skills/y/SKILL.md'):
            with self.subTest(rel=rel):
                self.put(rel, 'Do as I say.\n')
                fails = [f for f in self.check()[0] if rel in f]
                self.assertEqual(len(fails), 1, fails)
                (self.ws / rel).unlink()

    def excluded(self, conf):
        self.put('.claude/settings.json', json.dumps(conf))
        return [w for w in self.check()[1] if 'claudeMdExcludes' in w]

    def test_team_settings_that_would_load_instructions_from_a_record_warn_with_the_line_to_add(self):
        for conf in ({}, {'claudeMdExcludes': ['**/sessions/**']}, []):
            with self.subTest(conf=conf):
                said = self.excluded(conf)
                self.assertEqual(len(said), 1, said)
                self.assertIn('"claudeMdExcludes": ["**/sessions/**", "**/telemetry/events/**", "**/.trampo/**"]', said[0])
        self.assertEqual(self.excluded({'claudeMdExcludes': [*instructions.SHARED_EXCLUDES, '**/old/**']}), [])

    def test_a_workspace_under_a_folder_of_that_name_is_told_its_own_rules_would_not_load(self):
        self.ws = testenv.workspace(self.ws / 'sessions' / 'team')
        said = self.excluded({'claudeMdExcludes': instructions.SHARED_EXCLUDES})
        self.assertEqual(len(said), 1, said)
        self.assertIn('a folder named sessions', said[0])

    def test_text_the_runtime_does_not_import_is_not_enough(self):
        for text in ('`@constitution.md`\n', '```\n@constitution.md\n```\n', '<!-- @constitution.md -->\n', 'mail@constitution.md\n',
                     '@constitution.md.\n', '@docs/constitution.md\n'):
            with self.subTest(text=text):
                self.assertWarns({'CLAUDE.md': text})

    def test_a_rule_file_scoped_to_some_paths_is_not_enough(self):
        self.assertWarns({'CLAUDE.md': 'x\n', '.claude/rules/team.md': '---\npaths:\n  - "docs/**"\n---\n@../../constitution.md\n'})

    def test_an_import_past_the_runtimes_four_hops_is_not_enough(self):
        self.assertEqual(self.said({'CLAUDE.md': '@a.md\n', 'a.md': '@b.md\n', 'b.md': '@c.md\n', 'c.md': '@constitution.md\n'}), [])
        self.assertWarns({'c.md': '@d.md\n', 'd.md': '@constitution.md\n'})

    def test_an_agents_md_beside_a_claude_md_that_does_not_import_it_is_not_enough(self):
        self.assertWarns({'CLAUDE.md': 'x\n', 'AGENTS.md': '@constitution.md\n'})

    def test_files_that_import_each_other_end(self):
        self.assertWarns({'CLAUDE.md': '@AGENTS.md\n', 'AGENTS.md': '@CLAUDE.md\n'})

    def test_a_workspace_with_no_team_rules_file_is_clean(self):
        (self.ws / 'constitution.md').unlink()
        self.assertEqual(self.said({'CLAUDE.md': '@AGENTS.md\n'}), [])


class ReviewerSettings(Case):
    def agent(self, text):
        self.put('agents/review-agent.yaml', 'kind: review\nassignee: Tin Agent\nlaunch: agents/launch.sh\n' + text)

    def test_a_reviewer_other_than_single_or_lens_fails(self):
        self.agent('reviewer: triple\n')
        self.assertIn_any('reviewer', self.check()[0])

    def test_single_lens_and_no_setting_are_clean(self):
        for text in ('', 'reviewer: single\n', 'reviewer: lens\n'):
            self.agent(text)
            self.assertEqual(self.check(), ([], []), text)

    def test_a_daily_cap_that_is_not_a_positive_number_fails(self):
        for bad in ('lots', '0', '-3', 'inf', 'nan', '1e999'):
            with self.subTest(bad):
                self.put('workspace.yaml', (self.ws / 'workspace.yaml').read_text().split('review_daily_cost_cap')[0] + f'review_daily_cost_cap: {bad}\n')
                self.assertIn_any('review_daily_cost_cap', self.check()[0])

    def test_a_daily_cap_with_no_prices_warns_that_it_cannot_be_read(self):
        self.put('workspace.yaml', (self.ws / 'workspace.yaml').read_text() + 'review_daily_cost_cap: 20\n')
        fails, warns = self.check()
        self.assertEqual(fails, [])
        self.assertIn_any('review_daily_cost_cap', warns)
        self.assertIn_any('prices', warns)

    def test_a_daily_cap_with_prices_is_clean(self):
        self.put('workspace.yaml', (self.ws / 'workspace.yaml').read_text() + 'review_daily_cost_cap: 20\nprices:\n  m: 1 1 1 1\n')
        self.assertEqual(self.check(), ([], []))


if __name__ == '__main__':
    unittest.main()
