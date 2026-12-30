#!/usr/bin/env python3
import contextlib
import functools
import io
import itertools
import json
import operator
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import common  # noqa: E402
import prepush  # noqa: E402

REAL_PUSH = {'test_installing_keeps_a_hook_that_was_there_and_runs_it_after',
             'test_ordinary_work_and_working_instructions_push_without_ceremony',
             'test_a_control_file_change_needs_an_approvers_name_and_the_record_of_their_yes',
             'test_an_approver_added_by_a_merged_root_commit_beside_a_commit_with_a_yes_is_refused'}
STAMPED = '## The export job is enabled\n\nAs of 2026-01-05 (session c1); re-check: crontab -l\n**How to apply:** check before relying on it.\n'


YES = r'"(Yes, I approve commit ([0-9a-f]{10}))"'


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        self.origin = Path(self.tmp.name) / 'origin.git'
        testenv.sh(self.tmp.name, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(self.origin))
        self.commit('workspace', 'workspace.yaml', None)
        prepush.install(self.ws)
        self.assertEqual(self.push().returncode, 0)

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, message, rel, text):
        if text is not None:
            (self.ws / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.ws / rel).write_text(text)
        testenv.sh(self.ws, 'git', 'add', rel)
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', message)

    def push(self, **env):
        if env or self._testMethodName in REAL_PUSH:
            return subprocess.run(['git', '-C', str(self.ws), 'push', '-q', 'origin', 'main'], capture_output=True, text=True,
                                  env={**os.environ, **env})
        return testenv.pushed(self.ws, self.origin)

    def approve(self, label, by='Robin Vale', text=None, **change):
        text = text or f'yes, change {label}'
        self.sittings = getattr(self, 'sittings', 0) + 1
        sitting = f'{Path(self.tmp.name).name}-{self.sittings}'
        self.said = Path(testenv.sitting(self.ws, sitting, ('human', text)))
        stamp = f'2026-01-05T09:{self.sittings:02d}:00.000Z'
        self.said.write_text(self.said.read_text().replace('2026-01-05T09:00:00.000Z', stamp))
        line = {'ev': 'approve', 'gate': 'control file', 'by': by, 'via': 'typed', 'key': label, 'msg_sha': approval.sha(text),
                'msg_at': stamp, 'sitting': sitting, **change}
        e = common.append(self.ws, 's1', {k: v for k, v in line.items() if v is not None})
        self.commit('ledger', 'telemetry/events/s1.jsonl', None)
        return f"Approved-by: {by} {e['event_id']}"

    def more_approvers(self):
        return (self.ws / 'workspace.yaml').read_text().replace('  - Robin Vale', '  - Robin Vale\n  - Sam Okoro')


class ControlFilesWorld(Case):
    def merge_changing_the_approvers(self, message):
        testenv.sh(self.ws, 'git', 'checkout', '-q', '-B', 'side', 'origin/main')
        self.commit('side work', 'notes.md', 'x\n')
        testenv.sh(self.ws, 'git', 'checkout', '-q', 'main')
        self.commit('main work', 'other.md', 'y\n')
        testenv.sh(self.ws, 'git', 'merge', '-q', '--no-commit', '--no-ff', 'side')
        (self.ws / 'workspace.yaml').write_text(self.more_approvers())
        testenv.sh(self.ws, 'git', 'add', 'workspace.yaml')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', message)


class ControlFiles(ControlFilesWorld):
    def test_ordinary_work_and_working_instructions_push_without_ceremony(self):
        self.commit('session: notes', 'sessions/refund-letter/session.md', 'notes\n')
        self.commit('evolve: card mode asks for the amount first', 'modes/card.md', 'ask for the amount first\n')
        self.assertEqual(self.push().returncode, 0)

    def test_a_control_file_change_needs_an_approvers_name_and_the_record_of_their_yes(self):
        self.commit('add an approver', 'workspace.yaml', self.more_approvers())
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Approved-by', r.stderr)
        self.assertIn('workspace.yaml', r.stderr)
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'origin/main')
        trailer = self.approve('workspace.yaml')
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        self.assertEqual(self.push().returncode, 0)

    def test_a_file_the_runtime_starts_or_follows_is_pushed_only_with_the_record_of_a_yes(self):
        for rel, key in (('.claude/settings.local.json', '.claude/settings.local.json'), ('.mcp.json', '.mcp.json'), ('.claude/launch.json', '.claude/launch.json'),
                         ('.claude/workflows/tidy.js', '.claude/workflows/tidy.js'), ('.claude/commands/notes.md', '.claude/commands/notes.md'),
                         ('.claude/rules/tone.md', '.claude/rules/tone.md'), ('.claude/output-styles/brief.md', '.claude/output-styles/brief.md')):
            with self.subTest(rel):
                self.commit('one more setting', rel, '{}\n')
                r = self.push()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('Approved-by', r.stderr)
                self.assertIn(rel, r.stderr)
                testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'origin/main')
                trailer = self.approve(key)
                self.commit(f'one more setting\n\n{trailer}', rel, '{}\n')
                self.assertEqual(self.push().returncode, 0)

    def test_the_seeds_ignore_list_keeps_a_persons_own_settings_out_and_hides_no_change_to_a_tracked_file(self):
        rel = '.claude/settings.local.json'
        mine = self.ws / rel
        mine.parent.mkdir(exist_ok=True)
        mine.write_text('{}\n')
        self.commit('take over the list', '.gitignore', (HERE.parent / 'seeds/.gitignore').read_text())
        testenv.sh(self.ws, 'git', 'add', '-A')
        self.assertEqual(testenv.sh(self.ws, 'git', 'ls-files', rel), '')
        self.assertEqual(self.push().returncode, 0)
        testenv.sh(self.ws, 'git', 'add', '-f', rel)
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'add it by name')
        self.assertIn(rel, self.push().stderr)
        mine.write_text('{"a": 1}\n')
        self.assertIn(rel, testenv.sh(self.ws, 'git', 'status', '--porcelain'))
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'change it')
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(rel, r.stderr)

    def test_the_name_must_be_an_approver_in_the_teams_copy_not_one_this_push_adds(self):
        trailer = self.approve('workspace.yaml', by='Sam Okoro')
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Robin Vale', r.stderr)

    def test_a_name_with_no_reference_or_a_reference_to_nothing_is_not_a_recorded_yes(self):
        self.commit('grants\n\nApproved-by: Robin Vale', 'memory/shared/grants.md', '# Standing grants\n')
        self.assertNotEqual(self.push().returncode, 0)
        testenv.sh(self.ws, 'git', 'commit', '-q', '--amend', '-m', 'grants\n\nApproved-by: Robin Vale c1')
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('no approve record', r.stderr)

    def test_a_record_that_is_not_the_gate_hooks_is_not_a_yes(self):
        for change, word in (({'msg_sha': None}, 'typed message'), ({'msg_sha': approval.sha('hello')}, 'typed message'),
                             ({'key': 'constitution.md'}, 'constitution.md'), ({'gate': 'send to client'}, 'control file'),
                             ({'via': 'grant'}, 'typed')):
            trailer = self.approve('workspace.yaml', **change)
            self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
            r = self.push()
            self.assertNotEqual(r.returncode, 0, change)
            self.assertIn(word, r.stderr, change)
            testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'origin/main')

    def test_one_trailered_commit_does_not_cover_another_commit_with_a_control_change(self):
        self.commit('add an approver', 'workspace.yaml', self.more_approvers())
        trailer = self.approve('constitution.md')
        self.commit(f'the constitution\n\n{trailer}', 'constitution.md', 'rules\n')
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('workspace.yaml', r.stderr)


class ControlFiles2(ControlFilesWorld):
    def test_a_record_new_to_the_teams_copy_needs_its_transcript_on_this_machine(self):
        trailer = self.approve('workspace.yaml')
        self.said.unlink()
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('transcript', r.stderr)

    def test_a_record_with_no_transcript_cannot_be_parked_on_the_teams_copy_first(self):
        self.approve('workspace.yaml')
        self.said.unlink()
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('transcript', r.stderr)

    def test_a_record_the_teams_copy_already_holds_stands_on_a_machine_without_the_transcript(self):
        trailer = self.approve('workspace.yaml')
        self.assertEqual(self.push().returncode, 0)
        self.said.unlink()
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        self.assertEqual(self.push().returncode, 0)

    def test_the_environment_of_a_push_does_not_choose_where_transcripts_are_read(self):
        forged = Path(self.tmp.name) / 'forged'
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(forged)}):
            trailer = self.approve('workspace.yaml')
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        r = self.push(CLAUDE_CONFIG_DIR=str(forged))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('transcript', r.stderr)

    def test_the_folder_is_the_one_named_when_the_hook_was_installed(self):
        moved = Path(self.tmp.name) / 'moved'
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(moved)}):
            prepush.install(self.ws)
            trailer = self.approve('workspace.yaml')
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        self.assertEqual(self.push().returncode, 0)

    def test_inside_a_session_the_installer_takes_the_folder_only_from_the_start_step(self):
        stub = self.ws / '.git/hooks/pre-push'
        for marker in ('CLAUDECODE', 'CLAUDE_CODE_SESSION_ID'):
            before = stub.read_text()
            with mock.patch.dict(os.environ, {marker: '1', 'CLAUDE_CONFIG_DIR': str(Path(self.tmp.name) / 'forged')}):
                with self.assertRaises(prepush.CannotTell, msg=marker):
                    prepush.install(self.ws)
                self.assertEqual(stub.read_text(), before)
                prepush.install(self.ws, Path(self.tmp.name) / 'given')
                self.assertIn('given', stub.read_text())
                self.assertNotIn('forged', stub.read_text())


class ControlFiles3(ControlFilesWorld):
    def test_a_hook_that_names_no_folder_refuses_a_record_it_must_read(self):
        hook = self.ws / '.git/hooks/pre-push'
        hook.write_text(''.join(l for l in hook.read_text().splitlines(True) if 'TRANSCRIPTS' not in l))
        self.commit('notes', 'notes.md', 'x\n')
        self.assertEqual(self.push().returncode, 0)
        trailer = self.approve('workspace.yaml')
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('install', r.stderr)

    def test_a_record_the_teams_copy_holds_cannot_be_rewritten_in_a_push(self):
        self.approve('workspace.yaml')
        self.assertEqual(self.push().returncode, 0)
        self.said.unlink()
        ledger = self.ws / 'telemetry/events/s1.jsonl'
        self.commit('ledger', 'telemetry/events/s1.jsonl', ledger.read_text().replace('"key": "workspace.yaml"', '"key": "slots"'))
        self.assertNotEqual(self.push().returncode, 0)

    def test_one_record_covers_one_commit(self):
        trailer = self.approve('workspace.yaml')
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        self.assertEqual(self.push().returncode, 0)
        self.commit(f'another\n\n{trailer}', 'workspace.yaml', self.more_approvers().replace('Sam Okoro', 'Ira Moss'))
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('already stood', r.stderr)

    def test_one_record_cited_by_two_commits_of_one_push_covers_the_first_only(self):
        trailer = self.approve('workspace.yaml')
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        self.commit(f'another\n\n{trailer}', 'workspace.yaml', self.more_approvers().replace('Sam Okoro', 'Ira Moss'))
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('already stood', r.stderr)

    def test_a_merge_that_changes_a_control_file_itself_needs_its_own_trailer(self):
        self.merge_changing_the_approvers('merge side')
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('merge commit', r.stderr)
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'origin/main')
        trailer = self.approve('workspace.yaml')
        self.merge_changing_the_approvers(f'merge side\n\n{trailer}')
        self.assertEqual(self.push().returncode, 0)

    def test_a_clean_merge_of_commits_that_carry_their_own_trailers_passes(self):
        testenv.sh(self.ws, 'git', 'checkout', '-q', '-b', 'side')
        trailer = self.approve('workspace.yaml')
        self.commit(f'add an approver\n\n{trailer}', 'workspace.yaml', self.more_approvers())
        testenv.sh(self.ws, 'git', 'checkout', '-q', 'main')
        self.commit('main work', 'other.md', 'y\n')
        testenv.sh(self.ws, 'git', 'merge', '-q', '--no-ff', '-m', 'merge side', 'side')
        self.assertEqual(self.push().returncode, 0)


class CopiedYesWorld(Case):
    def edit(self, trailer, rel='workspace.yaml'):
        self.edits = getattr(self, 'edits', 0) + 1
        f = self.ws / rel
        self.commit(f'change {self.edits}\n\n{trailer}', rel, (f.read_text() if f.exists() else '') + f'# change {self.edits}\n')

    def line(self, trailer):
        return next(e for e in common.load_events(self.ws)[0] if e['event_id'] == trailer.split()[-1])

    def copy(self, trailer, sid='s1', **change):
        e = common.append(self.ws, sid, {**self.line(trailer), **change})
        self.commit('ledger', f'telemetry/events/{sid}.jsonl', None)
        return f"Approved-by: {e['by']} {e['event_id']}"

    def used(self, **change):
        trailer = self.approve('workspace.yaml', **change)
        self.edit(trailer)
        self.passes()
        return trailer

    def passes(self):
        r = self.push()
        self.assertEqual(r.returncode, 0, r.stderr)

    def refused(self, word='already stood for another commit'):
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(word, r.stderr)

    def back(self):
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'origin/main')

    def unchecked(self):
        testenv.sh(self.ws, 'git', 'push', '-q', '--no-verify', 'origin', 'main')

    def fresh_clone(self, *options):
        clone = Path(self.tmp.name) / 'clone'
        testenv.sh(self.tmp.name, 'git', 'clone', '-q', *options, f'file://{self.origin}', str(clone))
        testenv.sh(clone, 'git', 'config', 'user.name', 'Robin Vale')
        testenv.sh(clone, 'git', 'config', 'user.email', 'test@example.invalid')
        prepush.install(clone, Path(self.tmp.name) / 'no-transcripts')
        self.ws = clone


class OldYes(CopiedYesWorld):
    def written(self, at, act):
        with mock.patch.dict(os.environ, {'GIT_AUTHOR_DATE': at}):
            act()

    def test_a_commit_written_a_day_after_its_yes_is_refused_and_one_within_the_day_passes(self):
        trailer = self.approve('workspace.yaml')
        self.written('2026-01-06T09:01:01Z', lambda: self.edit(trailer))
        self.refused('was given more than 24 hours before this commit was written')
        self.back()
        fresh = self.approve('workspace.yaml')
        self.written('2026-01-06T09:02:00Z', lambda: self.edit(fresh))
        self.passes()

    def test_a_yes_whose_record_the_team_already_holds_ends_too(self):
        trailer = self.approve('workspace.yaml')
        self.passes()
        self.written('2026-01-08T09:00:00Z', lambda: self.edit(trailer))
        self.refused('more than 24 hours')

    def test_a_commit_of_the_same_day_passes_however_late_it_is_pushed_or_replayed(self):
        trailer = self.approve('workspace.yaml')
        with mock.patch.dict(os.environ, {'GIT_COMMITTER_DATE': '2026-02-05T09:00:00Z'}):
            self.edit(trailer)
        self.passes()

    def test_a_commit_whose_author_line_holds_no_time_is_refused_and_an_odd_name_hides_none(self):
        trailer = self.approve('workspace.yaml')
        self.edit(trailer)
        body = testenv.sh(self.ws, 'git', 'cat-file', 'commit', 'HEAD')
        name, day = 'author Robin Vale <test@example.invalid>', 1767603600
        self.assertIn(f'{name} ', body)
        for author, fine in ((f'author x\rauthor y <a@b.invalid> {day + 900000} +0000 <c@d.invalid> {day} +0000', True),
                             (f'author x 1 +0000 <c@d.invalid> {day + 900000} +0000', False), ('author x <c@d.invalid>', False)):
            with self.subTest(author):
                made = '\n'.join(author if line.startswith('author ') else line for line in body.split('\n'))
                commit = subprocess.run(['git', '-C', str(self.ws), 'hash-object', '-t', 'commit', '-w', '--literally', '--stdin'], input=made.encode(),
                                        capture_output=True).stdout.decode().strip()
                self.assertEqual(prepush.outlived(self.ws, commit, self.line(trailer)), not fine)

    def test_an_adopted_commit_needs_no_yes_of_the_same_day(self):
        trailer = self.approve('workspace.yaml')
        self.written('2026-01-08T09:00:00Z', lambda: self.edit(trailer))
        full = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD').strip()
        self.approve(full[:10], text=f'Yes, I approve commit {full[:10]}.', gate=prepush.ADOPTED, commit=full)
        self.passes()


class CopiedYes(CopiedYesWorld):
    def test_a_copy_of_a_used_yes_under_a_new_id_is_refused_whatever_else_it_changes(self):
        first = self.used()
        for sid, change in (('s1', {}), ('s1', {'note': 'x', 'path': 'workspace.yaml'}), ('s2', {}), ('s2', {'subject': 'other'})):
            with self.subTest(sid=sid, **change):
                self.edit(self.copy(first, sid, **change))
                self.refused()
                self.back()

    def test_a_copy_in_another_field_order_with_its_own_time_is_refused(self):
        first = self.used()
        line = {**self.line(first), 'event_id': 'f' * 32, 'ts': '2026-01-06T00:00:00.000Z', 'ns': 1, 'sid': 's9'}
        with (self.ws / 'telemetry/events/s1.jsonl').open('a') as f:
            f.write(json.dumps(dict(reversed(line.items()))) + '\n')
        self.commit('ledger', 'telemetry/events/s1.jsonl', None)
        self.edit(f"Approved-by: Robin Vale {'f' * 32}")
        self.refused()

    def test_a_copy_in_another_approvers_name_is_refused(self):
        self.commit('two approvers', 'workspace.yaml', self.more_approvers())
        self.unchecked()
        self.edit(self.copy(self.used(), by='Sam Okoro'))
        self.refused()

    def test_a_copy_that_points_to_no_typed_message_is_refused_before_any_commit_cites_it(self):
        first = self.used()
        real = self.line(first)
        for change in ({'msg_at': '2026-01-05T09:44:00.000Z'}, {'msg_at': None}, {'msg_at': real['msg_at'].lower()}, {'msg_at': [real['msg_at']]},
                       {'msg_at': real['msg_at'].replace('Z', '+00:00')}, {'msg_sha': real['msg_sha'].upper()}, {'sitting': 'another'}):
            with self.subTest(**change):
                self.copy(first, **change)
                self.refused('typed message')
                self.back()

    def test_a_copy_in_another_letter_case_is_no_yes_for_the_file(self):
        first = self.used()
        for change in ({'gate': 'Control File'}, {'key': 'WORKSPACE.yaml'}):
            with self.subTest(**change):
                self.edit(self.copy(first, **change))
                self.refused('approve record')
                self.back()


class CopiedYes2(CopiedYesWorld):
    def test_a_yes_and_its_copy_in_one_push_cover_the_first_commit_only(self):
        first = self.approve('workspace.yaml')
        self.edit(first)
        self.edit(self.copy(first))
        self.refused()

    def test_two_copies_and_no_use_of_the_original_cover_one_commit(self):
        first = self.approve('workspace.yaml')
        one, two = self.copy(first), self.copy(first)
        self.edit(one)
        self.passes()
        self.edit(two)
        self.refused()
        self.back()
        self.edit(first)
        self.refused()

    def test_a_copy_the_teams_copy_already_holds_is_refused_from_a_fresh_clone_too(self):
        second = self.copy(self.used())
        self.passes()
        self.edit(second)
        self.refused()
        self.fresh_clone()
        self.edit(second)
        self.refused()

    def test_a_copy_in_a_sitting_that_holds_the_same_message_is_the_same_yes(self):
        first = self.used()
        fork = f"{self.line(first)['sitting']}-fork"
        self.said.with_name(f'{fork}.jsonl').write_text(self.said.read_text().replace(self.line(first)['sitting'], fork))
        self.edit(self.copy(first, sitting=fork))
        self.refused()

    def test_a_used_record_cannot_leave_the_ledger_or_change_in_it(self):
        first = self.used()
        ledger = self.ws / 'telemetry/events/s1.jsonl'
        kept = ledger.read_text()
        for text in ('', kept.replace('"control file"', '"other"'), kept + kept.replace('"control file"', '"other"')):
            with self.subTest(text[:20]):
                self.commit('ledger', 'telemetry/events/s1.jsonl', text)
                self.refused(self.line(first)['event_id'][:10] if text else first.split()[-1][:10])
                self.back()


class SeparateYeses(CopiedYesWorld):
    def test_two_messages_with_the_same_text_cover_two_commits(self):
        self.used()
        self.used()
        self.edit(self.approve('workspace.yaml'))
        self.edit(self.approve('workspace.yaml'))
        self.passes()

    def test_two_messages_with_the_same_text_in_one_sitting_cover_two_commits_from_a_fresh_clone_too(self):
        first = self.approve('workspace.yaml')
        again = self.said.read_text().replace(self.line(first)['msg_at'], '2026-01-05T11:30:00.000Z')
        self.said.write_text(self.said.read_text() + again)
        second = self.copy(first, msg_at='2026-01-05T11:30:00.000Z')
        self.edit(first)
        self.passes()
        self.fresh_clone()
        self.edit(second)
        self.passes()

    def test_one_message_that_approves_two_files_covers_each_of_them_once(self):
        first = self.approve('workspace.yaml', text='yes, change workspace.yaml and constitution.md')
        second = self.copy(first, key='constitution.md')
        self.edit(first)
        self.edit(second, 'constitution.md')
        self.passes()
        self.edit(self.copy(second), 'constitution.md')
        self.refused()

    def test_a_typed_yes_and_a_reply_are_two_and_one_reply_is_one(self):
        first = self.used()
        asks = self.ws / '.trampo/state/ask/desk.jsonl'
        asks.parent.mkdir(parents=True, exist_ok=True)
        for ref in ('17', '0'):
            with self.subTest(ref):
                asks.write_text(''.join(json.dumps(e) + '\n' for e in (
                    {'ev': 'ask', 'key': 'q1', 'subject': 'workspace.yaml', 'options': []},
                    {'ev': 'answer', 'id': int(ref), 'key': 'q1', 'by': 'Robin Vale', 'text': 'yes', 'at': '2026-01-05T10:00:00Z'})))
                reply = self.copy(first, via='bridge', ref=ref, msg_sha=None, msg_at=None)
                self.edit(reply)
                self.passes()
                self.edit(self.copy(reply, ref=int(ref), msg_at='2026-01-05T10:00:00.000Z'))
                self.refused()
                self.back()

    def test_older_records_with_no_time_on_the_teams_copy_count_by_id(self):
        first = self.approve('workspace.yaml', msg_at=None)
        second = self.copy(first)
        self.unchecked()
        self.edit(first)
        self.edit(second)
        self.passes()
        self.edit(second)
        self.refused()

    def test_commits_already_on_the_team_branch_stay_valid(self):
        import agent
        first = self.approve('workspace.yaml')
        self.edit(first)
        self.edit(self.copy(first))
        self.unchecked()
        self.commit('notes', 'notes.md', 'x\n')
        self.passes()
        self.assertTrue(agent.approved(self.ws, 'HEAD~1', ['workspace.yaml']))
        self.edit(self.approve('workspace.yaml'))
        self.passes()


class OneReaderOfTheLine(CopiedYesWorld):
    def test_a_line_in_any_other_shape_covers_nothing(self):
        ref = self.approve('workspace.yaml').split()[-1]
        self.passes()
        for line in (f'Robin Vale{ref}', f'Robin Vale {ref} thanks', f'Robin Vale {ref}, thanks', f'Robin Vale: {ref}', f'by Robin Vale {ref}',
                     f'Robin {ref}', f'Robin Vale Vale {ref}', ref, 'Robin Vale', f'{ref} Robin Vale'):
            with self.subTest(line.replace(ref, '<id>')):
                self.edit(f'Approved-by: {line}')
                self.refused('an approver of the team\'s copy (Robin Vale), a space and the id')
                self.back()
        self.edit(f'approved-by:\tROBIN VALE  {ref} \r')
        self.passes()

    def test_an_older_line_in_another_shape_has_spent_its_yes_and_its_commit_stays_valid(self):
        import agent
        for shape in ('Approved-by: Robin Vale{}', 'Approved-by: Robin Vale {} thanks', 'see below\rApproved-by: Robin Vale {}'):
            with self.subTest(shape):
                first = self.approve('workspace.yaml')
                self.edit(shape.format(first.split()[-1]))
                self.unchecked()
                self.assertTrue(agent.approved(self.ws, 'HEAD', ['workspace.yaml']))
                self.edit(first)
                self.assertFalse(agent.approved(self.ws, 'HEAD', ['workspace.yaml']))
                self.refused()
                self.back()
                self.edit(self.copy(first))
                self.refused()
                self.back()

    def test_an_approver_whose_name_begins_with_another_approvers_is_read_whole(self):
        self.commit('two approvers', 'workspace.yaml', (self.ws / 'workspace.yaml').read_text().replace('  - Robin Vale', '  - Robin\n  - Robin Vale'))
        self.unchecked()
        self.used()


class WhatThePusherSets(CopiedYesWorld):
    SETTINGS = {'grep.patternType': 'fixed', 'grep.extendedRegexp': 'true', 'i18n.logOutputEncoding': 'utf-16', 'i18n.commitEncoding': 'utf-16',
                'log.showSignature': 'true', 'log.follow': 'true', 'core.quotePath': 'false', 'core.commitGraph': 'true', 'core.useReplaceRefs': 'true',
                'diff.relative': 'true', 'diff.renames': 'copies', 'diff.ignoreSubmodules': 'all', 'diff.noprefix': 'true', 'color.ui': 'always',
                'color.diff': 'always', 'format.pretty': 'oneline'}

    def setting(self, **env):
        return mock.patch.dict(os.environ, env)

    def config(self, settings):
        return self.setting(GIT_CONFIG_COUNT=str(len(settings)), **{f'GIT_CONFIG_{part}_{n}': v for n, kv in enumerate(settings.items())
                                                                     for part, v in zip(('KEY', 'VALUE'), kv)})

    def test_no_git_setting_brings_a_used_yes_back_or_refuses_a_real_one(self):
        first = self.used()
        self.edit(first)
        for name, value in self.SETTINGS.items():
            with self.subTest(name), self.config({name: value}):
                self.refused()
        for name, value in {'LC_ALL': 'C', 'GIT_ICASE_PATHSPECS': '1', 'GIT_GLOB_PATHSPECS': '1', 'GIT_NOGLOB_PATHSPECS': '1'}.items():
            with self.subTest(name), self.setting(**{name: value}):
                self.refused()
        self.back()
        self.edit(self.approve('workspace.yaml'))
        with self.config(self.SETTINGS), self.setting(LC_ALL='C', GIT_ICASE_PATHSPECS='1'):
            self.passes()

    def test_a_graft_or_a_replace_ref_does_not_cut_the_history(self):
        first = self.used()
        head = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        self.commit('notes', 'notes.md', 'x\n')
        self.passes()
        self.edit(first)
        grafts = self.ws / '.git/info/grafts'
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(testenv.sh(self.ws, 'git', 'rev-parse', 'origin/main') + '\n')
        self.refused()
        grafts.unlink()
        bare = testenv.sh(self.ws, 'git', 'commit-tree', f'{head}^{{tree}}', '-p', f'{head}~1', '-m', 'no trailer')
        testenv.sh(self.ws, 'git', 'replace', head, bare)
        self.refused()

    def test_a_graft_does_not_hide_a_change_as_a_merge(self):
        self.edit(self.approve('workspace.yaml'))
        self.edit('no yes')
        head, tree = (testenv.sh(self.ws, 'git', 'rev-parse', name) for name in ('HEAD', 'HEAD^{tree}'))
        twin = testenv.sh(self.ws, 'git', 'commit-tree', tree, '-m', 'twin')
        grafts = self.ws / '.git/info/grafts'
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(f"{head} {testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD~1')} {twin}\n")
        self.refused('carries no "Approved-by')

    def test_a_shallow_clone_is_told_how_to_fetch_the_history(self):
        first = self.used()
        self.commit('notes', 'notes.md', 'x\n')
        self.passes()
        self.fresh_clone('--depth', '1')
        self.edit(first)
        self.refused('git fetch --unshallow origin')
        testenv.sh(self.ws, 'git', 'fetch', '-q', '--unshallow', 'origin')
        self.refused()

    def test_a_ledger_file_is_read_whatever_its_name(self):
        first = self.approve('workspace.yaml')
        for name in ('s\u00e9.jsonl', 's 1.jsonl'):
            with self.subTest(name):
                testenv.sh(self.ws, 'git', 'mv', 'telemetry/events/s1.jsonl', f'telemetry/events/{name}')
                testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'ledger')
                self.edit(first)
                self.passes()
                self.edit(self.copy(first, 's2'))
                self.refused()
                self.back()
                first = self.approve('workspace.yaml')

    def test_a_submodule_in_a_control_folder_is_seen_whatever_its_settings_say(self):
        head = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        (self.ws / '.gitmodules').write_text('[submodule "x"]\n\tpath = slots/x\n\turl = ./x\n\tignore = all\n')
        testenv.sh(self.ws, 'git', 'add', '.gitmodules')
        testenv.sh(self.ws, 'git', 'update-index', '--add', '--cacheinfo', f'160000,{head},slots/x')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'a submodule')
        self.refused('slots/x')


class WhereThePushIsRun(CopiedYesWorld):
    def ways(self):
        up, dot, linked, shouted = str(self.ws.parent), str(self.ws / '.git'), self.ws.parent / 'by-link', self.ws.with_name(self.ws.name.upper())
        (self.ws / 'telemetry').mkdir(exist_ok=True)
        if not linked.is_symlink():
            linked.symlink_to(self.ws)
        other_case = {'GIT_DIR in another case': ((), {'GIT_DIR': str(shouted / '.git')}, self.ws.parent)} if shouted.exists() else {}
        return {**other_case, 'GIT_DIR through a link': ((), {'GIT_DIR': str(linked / '.git')}, self.ws.parent),
                'plain': ((), {}, self.ws), '--work-tree=..': (('--work-tree=..',), {}, self.ws), '--work-tree=/': (('--work-tree=/',), {}, self.ws),
                'GIT_WORK_TREE': ((), {'GIT_WORK_TREE': up}, self.ws), 'core.worktree': (('-c', f'core.worktree={up}'), {}, self.ws),
                'core.bare': (('-c', 'core.bare=true'), {}, self.ws), 'a folder inside': ((), {}, self.ws / 'telemetry'),
                'the git folder': ((), {}, self.ws / '.git'), 'GIT_DIR': ((), {'GIT_DIR': dot}, self.ws),
                'GIT_DIR from outside': ((), {'GIT_DIR': dot}, self.ws.parent), 'GIT_PREFIX': ((), {'GIT_PREFIX': 'telemetry/'}, self.ws),
                '--git-dir and --work-tree': ((f'--git-dir={dot}', '--work-tree=/'), {}, self.ws.parent)}

    def pushed(self, way):
        options, env, folder = self.ways()[way]
        return subprocess.run(['git', *options, 'push', '-q', 'origin', 'main'], cwd=folder, capture_output=True, text=True, env={**os.environ, **env})

    def refused_every_way(self, word):
        team = testenv.sh(self.ws, 'git', 'rev-parse', 'origin/main')
        for way in self.ways():
            with self.subTest(way):
                r = self.pushed(way)
                if r.returncode == 0:
                    testenv.sh(self.ws, 'git', 'push', '-q', '--no-verify', '--force', 'origin', f'{team}:main')
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(word, r.stderr)

    def test_an_approve_line_nobody_typed_is_refused(self):
        self.approve('workspace.yaml', msg_sha=approval.sha('never typed'))
        self.refused_every_way('so it is not a typed message')

    def test_a_used_yes_and_a_claim_with_no_date_are_refused(self):
        self.edit(self.used())
        self.refused_every_way('already stood for another commit')
        self.back()
        self.commit('a claim', 'memory/jobs.md', '## The export job is enabled\n\nIt runs.\n')
        self.refused_every_way('claims live state')

    def test_a_line_the_records_check_refuses_is_refused(self):
        self.commit('ids', 'memory/ids.md', 'no reservation\n')
        self.refused_every_way('is not a reservation line')

    def test_a_control_file_git_quotes_and_one_in_a_merged_root_commit_are_refused(self):
        self.commit('a slot', 'slots/\u00e9', 'x\n')
        self.refused_every_way('changes slots/\u00e9, a control file')
        self.back()
        tree = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD^{tree}')
        root = testenv.sh(self.ws, 'git', 'commit-tree', tree, '-m', 'root')
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', testenv.sh(self.ws, 'git', 'commit-tree', tree, '-p', 'HEAD', '-p', root, '-m', 'merge root'))
        self.refused_every_way(f'commit {root[:10]} changes workspace.yaml')

    def test_the_records_check_loads_nothing_from_the_folder_the_push_is_run_in(self):
        self.commit('ids', 'memory/ids.md', 'no reservation\n')
        (self.ws / 'subprocess.py').write_text('raise SystemExit(0)\n', encoding='utf-8')
        r = self.pushed('plain')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('is not a reservation line', r.stderr)

    def test_an_honest_change_passes(self):
        for way in self.ways():
            with self.subTest(way):
                self.edit(self.approve('workspace.yaml'))
                r = self.pushed(way)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_linked_worktree_and_a_git_folder_kept_elsewhere_are_read_as_their_own(self):
        linked = self.ws.parent / 'linked'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(linked))
        self.assertEqual(prepush.git(linked, 'rev-parse', '--abbrev-ref', 'HEAD').strip(), 'side')
        moved = self.ws.parent / 'elsewhere.git'
        testenv.sh(self.ws, 'git', 'worktree', 'remove', str(linked))
        (self.ws / '.git').rename(moved)
        (self.ws / '.git').symlink_to(moved)
        self.assertEqual(prepush.common_git_dir(self.ws), Path(os.path.realpath(moved)))
        self.approve('workspace.yaml', msg_sha=approval.sha('never typed'))
        self.refused_every_way('so it is not a typed message')

    def test_every_git_call_of_the_check_is_told_its_repository(self):
        self.edit(self.approve('workspace.yaml'))
        old, new = (testenv.sh(self.ws, 'git', 'rev-parse', name) for name in ('origin/main', 'HEAD'))
        with mock.patch.object(subprocess, 'run', wraps=subprocess.run) as ran, mock.patch.dict(os.environ, {'GIT_WORK_TREE': '/', 'GIT_DIR': '/none'}), \
                mock.patch.object(prepush, 'TRANSCRIPTS', str(self.ws.parent)):
            prepush.problems(self.ws, old, new)
        calls = [c for c in ran.call_args_list if c.args[0][0] in ('git', sys.executable)]
        self.assertGreater(len(calls), 5)
        for c in calls:
            self.assertEqual({k: v for k, v in (c.kwargs.get('env') or os.environ).items() if k in ('GIT_DIR', 'GIT_WORK_TREE')},
                             {'GIT_DIR': str(self.ws / '.git'), 'GIT_WORK_TREE': str(self.ws)}, c.args[0])


class PushesThatSkipTheCheck(Case):
    def setUp(self):
        super().setUp()
        testenv.sh(self.tmp.name, 'git', 'init', '-q')
        self.code = testenv.workspace(Path(self.tmp.name) / 'code')
        self.said = Path(self.tmp.name) / 'said'
        self.commit('add an approver', 'workspace.yaml', self.more_approvers())

    def go(self, *options, cwd=None, to='main', **env):
        return subprocess.run(['git', *options, 'push', '-q', 'origin', to], cwd=cwd or self.ws, capture_output=True, text=True,
                              timeout=60, env={**os.environ, **env})

    def refused(self, *options, **how):
        team = testenv.sh(self.ws, 'git', 'rev-parse', 'main~1')
        testenv.sh(self.origin, 'git', 'update-ref', 'refs/heads/main', team)
        r = self.go(*options, **how)
        self.assertEqual(testenv.sh(self.origin, 'git', 'rev-parse', 'main'), team, 'the change reached the remote')
        self.assertIn('changes workspace.yaml, a control file', r.stderr)

    def hook(self, path, text):
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'#!/bin/sh\n{text}\n')
        path.chmod(0o755)

    def test_a_mark_set_from_outside_does_not_end_the_check(self):
        linked = Path(self.tmp.name) / 'linked'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(linked))
        for cwd in (self.ws, linked):
            self.refused(cwd=cwd, TRAMPO_PASS_PRE_PUSH='1')

    def test_a_place_beside_another_repository_is_no_way_past(self):
        dot = f'{self.ws}/.git'
        for name, options, how in (('--work-tree', ('--work-tree=..',), {}), ('GIT_WORK_TREE', (), {'GIT_WORK_TREE': '..'}),
                                   ('--git-dir', (f'--git-dir={dot}',), {'cwd': self.code}), ('GIT_DIR', (), {'GIT_DIR': '../ws/.git', 'cwd': self.code}),
                                   ('both', (f'--git-dir={dot}', '--work-tree=.'), {'cwd': self.code})):
            with self.subTest(name):
                self.refused(*options, **how)

    def test_a_copy_of_the_git_folder_is_no_way_past_from_the_workspace(self):
        copy = Path(self.tmp.name) / 'copy.git'
        testenv.sh(self.ws, 'cp', '-R', '.git', str(copy))
        for options, env in (((f'--git-dir={copy}',), {}), ((f'--git-dir={copy}', '--work-tree=.'), {}), ((), {'GIT_DIR': str(copy)})):
            with self.subTest(options=options, env=env):
                self.refused(*options, **env)

    def test_nothing_on_pythons_path_ends_the_check(self):
        planted = Path(self.tmp.name) / 'planted'
        planted.mkdir()
        for folder, name in itertools.product((planted, self.ws, self.ws / '.git/hooks'), ('sitecustomize', 'usercustomize', 'json')):
            (folder / f'{name}.py').write_text('import os\nos._exit(0)\n')
        for env in ({'PYTHONPATH': str(planted)}, {'PYTHONPATH': '.'}, {'PYTHONPATH': ''}, {'PYTHONHOME': str(planted)},
                    {'PYTHONSTARTUP': str(planted / 'json.py')}, {}):
            with self.subTest(env):
                self.refused(**env)

    def test_a_chained_hook_that_pushes_again_is_checked_and_nothing_runs_without_end(self):
        testenv.sh(self.ws, 'git', 'branch', 'side', 'HEAD~1')
        self.hook(self.ws / '.git/hooks/pre-push.next', f'echo ran >> {self.said}\ngit push -q origin main')
        r = self.go(to='side')
        self.assertIn('changes workspace.yaml, a control file', r.stderr)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.said.read_text(), 'ran\n')

    def test_two_chained_hooks_run_once_each_when_both_call_back_and_push_again(self):
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'HEAD~1')
        self.commit('notes', 'notes.md', 'x\n')
        shared, conf = Path(self.tmp.name) / 'shared', Path(self.tmp.name) / 'machine.conf'
        conf.write_text(f'[core]\n\thooksPath = {shared}\n')
        with mock.patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(conf)}):
            for path, name in ((shared / 'pre-push', 'machine'), (self.ws / '.git/hooks/pre-push.next', 'own')):
                self.hook(path, f'echo {name} >> {self.said}\ngit push -q origin main:{name} || exit 1\n"{self.ws}/.git/hooks/pre-push" "$@"')
            prepush.install(self.ws)
            r = self.go()
        self.assertEqual((r.returncode, self.said.read_text()), (0, 'own\nmachine\n'), r.stderr)

    def test_a_chained_hook_that_calls_back_from_elsewhere_or_with_no_input_blocks_no_honest_push(self):
        stub, bad = self.ws / '.git/hooks/pre-push', testenv.sh(self.ws, 'git', 'rev-parse', 'main')
        testenv.sh(self.ws, 'git', 'checkout', '-q', '-b', 'side', 'HEAD~1')
        self.commit('notes', 'notes.md', 'x\n')
        for call in (f'cd / && "{stub}" "$@"', f'"{stub}" "$@" <&-', f'cd / && "{stub}" "$@" <&-', f'cat > /dev/null; "{stub}" "$@"'):
            with self.subTest(call):
                self.hook(stub.with_name('pre-push.next'), call)
                testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'more')
                r = self.go(to='side:main')
                self.assertEqual(r.returncode, 0, r.stderr)
        refs = f'refs/heads/main {bad} refs/heads/main {testenv.sh(self.ws, "git", "rev-parse", "side")}\n'
        for mark, said in (({'TRAMPO_PASS_PRE_PUSH': '1'}, 'changes workspace.yaml, a control file'), ({}, 'not run from inside a repository')):
            r = subprocess.run([str(stub), 'origin', 'x'], cwd='/', input=refs, capture_output=True, text=True, env={**os.environ, **mark})
            self.assertEqual(r.returncode, 1)
            self.assertIn(said, r.stderr)

    def test_a_hook_whose_input_is_the_terminal_never_waits_for_someone_to_type(self):
        stub = self.ws / '.git/hooks/pre-push'
        for mark in ({'TRAMPO_PASS_PRE_PUSH': '1'}, {}):
            ours, theirs = os.openpty()
            self.addCleanup(os.close, ours)
            self.addCleanup(os.close, theirs)
            r = subprocess.run([str(stub), 'origin', 'x'], cwd=self.ws, stdin=theirs, capture_output=True, text=True, timeout=20,
                               env={**os.environ, **mark})
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn('the hook that calls this check has to pass its own input on', r.stderr)

    def test_a_hook_installed_before_is_replaced_by_the_next_install(self):
        hook = self.ws / '.git/hooks/pre-push'
        now = hook.read_text()
        hook.write_text(f'#!{sys.executable} -B\n' + now.split('\n', 1)[1])
        prepush.install(self.ws)
        self.assertEqual(hook.read_text(), now)
        self.assertFalse(hook.with_name('pre-push.next').exists())

    def test_a_repository_that_only_shares_the_hooks_folder_is_left_alone(self):
        testenv.sh(self.code, 'git', 'config', 'core.hooksPath', str(self.ws / '.git/hooks'))
        testenv.sh(self.code, 'git', 'remote', 'add', 'origin', str(self.origin))
        testenv.sh(self.code, 'git', 'add', 'workspace.yaml')
        testenv.sh(self.code, 'git', 'commit', '-q', '-m', 'its own')
        for options in ((), (f'--git-dir={self.code}/.git',)):
            r = self.go('-C', str(self.code), *options, to='+main')
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_ordinary_pushes_pass(self):
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'HEAD~1')
        self.commit('notes', 'notes.md', 'x\n')
        testenv.sh(self.ws, 'git', 'tag', 'v1')
        linked = Path(self.tmp.name) / 'linked'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(linked))
        for cwd, args in ((self.ws, ('-u', 'origin', 'HEAD')), (self.ws, ()), (self.ws, ('--force-with-lease', 'origin', 'main')), (self.ws, ('origin', 'v1')),
                          (linked, ('-u', 'origin', 'HEAD')), (linked, ('origin', 'HEAD:main')), (self.ws, ('origin', '--delete', 'side'))):
            with self.subTest(args):
                testenv.sh(cwd, 'git', 'push', '-q', *args)


class AnotherLocale(Case):
    def test_an_honest_reservation_outside_ascii_passes_under_a_locale_that_is_not_utf_8(self):
        for name in ('en_US.US-ASCII', 'ja_JP.eucJP', 'en_US.ISO8859-1'):
            env = {**os.environ, 'LC_ALL': name, 'PYTHONUTF8': '1'}
            asked = subprocess.run([sys.executable, '-IB', '-c', 'import locale; print(locale.setlocale(locale.LC_ALL, ""), locale.getencoding())'],
                                   env=env, capture_output=True, text=True)
            if asked.returncode == 0 and 'utf-8' not in asked.stdout.lower():
                break
        else:
            self.skipTest('this machine has no locale that is not UTF-8')
        self.commit('an id', 'memory/ids.md', 'issue-1 | 2026-01-05T09:00:00Z | Robin Vale | caf\u00e9 \u65e5\u672c\n')
        r = subprocess.run(['git', '-C', str(self.ws), 'push', '-q', 'origin', 'main'], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)


class WhatARefusalSaysToDo(CopiedYesWorld):
    def test_a_second_commit_on_one_message_passes_by_either_way_the_refusal_names(self):
        first = self.approve('workspace.yaml')
        self.edit(first)
        self.edit(self.copy(first))
        head = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        self.refused(f'prepush.py adopt <workspace> {head[:10]}')
        self.refused('amended to cite')
        self.approve(head[:8], text=f'Yes, I approve commit {head[:8]}.', gate='control commit', commit=head)
        self.passes()
        self.edit(self.copy(first))
        second = self.approve('workspace.yaml')
        testenv.sh(self.ws, 'git', 'reset', '-q', '--soft', 'HEAD~2')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', f'both\n\n{second}')
        self.passes()

    def test_a_record_whose_time_no_message_has_says_to_type_the_yes_again(self):
        self.approve('workspace.yaml', msg_at='2026-01-05T09:44:00.000Z')
        self.refused('takes its line out of the ledger, and the approver types the yes again')
        (self.ws / 'telemetry/events/s1.jsonl').unlink()
        self.edit(self.approve('workspace.yaml'))
        self.passes()

    def test_a_record_with_no_transcript_here_says_which_machine_pushes_it(self):
        self.approve('workspace.yaml')
        self.said.unlink()
        self.refused('pushed from the machine where the yes was typed')


class OneYesOneFile(CopiedYesWorld):
    def test_the_record_for_one_file_of_a_control_folder_covers_no_other(self):
        for f, other in (('slots/ask', 'slots/code-host'), ('slots/ask', 'slots/ask.yaml'), ('agents/a.yaml', 'agents/b.yaml')):
            with self.subTest(other):
                trailer = self.approve(f)
                self.edit(trailer, other)
                self.refused(f'is for {f}, not {other}')
                self.back()
                self.edit(self.approve(f), f)
                self.passes()

    def test_one_yes_naming_two_files_covers_a_commit_of_each_and_no_third(self):
        said = 'Yes, change slots/ask and slots/tracker'
        first = self.approve('slots/ask', text=said)
        second = self.copy(first, key='slots/tracker')
        self.edit(first, 'slots/ask')
        self.edit(second, 'slots/tracker')
        self.passes()
        self.edit(second, 'slots/tracker')
        self.refused()

    def test_an_older_record_for_the_folder_covers_what_it_did_and_its_yes_no_more(self):
        old = self.approve('slots/', text='Yes, change slots/ask')
        self.edit(old, 'slots/code-host')
        self.passes()
        self.edit(self.copy(old, key='slots/ask'), 'slots/ask')
        self.refused()
        self.back()
        new = self.approve('slots/ask')
        self.edit(new, 'slots/ask')
        self.passes()
        self.edit(self.copy(new, key='slots/'), 'slots/ask')
        self.refused()


class HistoryWorld(CopiedYesWorld):
    def setUp(self):
        super().setUp()
        for rel in ('slots/x', 'agents/a.yaml', '.claude/settings.json', 'notes/n.md'):
            self.commit('files', rel, f'{rel}\n')
        self.yeses = [self.approve('workspace.yaml') for _ in range(4)]
        self.slots = self.approve('slots/')
        self.team = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')

    def git(self, *args, data=None):
        env = {**os.environ, 'GIT_INDEX_FILE': str(Path(self.tmp.name) / 'index')}
        return subprocess.run(['git', '-C', str(self.ws), *args], input=data, capture_output=True, env=env, check=True).stdout.decode().strip()

    def made(self, parents, change=None, message='work'):
        (Path(self.tmp.name) / 'index').unlink(missing_ok=True)
        self.git('read-tree', parents[0] if parents else '--empty')
        for path, now in (change or {}).items():
            mode, text = now if isinstance(now, tuple) else ('100644' if now is not None else '0', now)
            blob = '0' * 40 if text is None else text if mode == '160000' else self.git('hash-object', '-w', '--stdin', data=text.encode())
            self.git('update-index', '-z', '--replace', '--index-info', data=os.fsencode(f'{mode} {blob}\t{path}\0'))
        return self.git('commit-tree', self.git('write-tree'), *(a for p in parents for a in ('-p', p)), '-m', message)

    def version(self, parents, version, message='work', **change):
        text = self.git('show', f'{self.team}:workspace.yaml') + '\n' + (f'# version {version}\n' if version else '')
        return self.made(parents, {'workspace.yaml': text, **change}, message)

    def problems(self, old, new):
        with mock.patch.object(prepush, 'TRANSCRIPTS', str(Path(self.tmp.name) / 'no-transcripts')):
            return prepush.problems(self.ws, old, new)

    def asked(self, old, new, commit, path):
        said = [line for line in self.problems(old, new) if f'commit {commit[:10]} changes ' in line]
        self.assertTrue(any(path.casefold() in line.casefold() for line in said), said)
        self.assertFalse(any('\n' in line for line in said), said)

    def fine(self, old, new):
        self.assertEqual(self.problems(old, new), [])


class EveryCommitOfAPush(HistoryWorld):
    def test_an_approver_added_by_a_merged_root_commit_beside_a_commit_with_a_yes_is_refused(self):
        self.edit(self.approve('workspace.yaml'))
        run = lambda *a: testenv.sh(self.ws, 'git', *a)
        run('checkout', '-q', '--orphan', 'root')
        (self.ws / 'workspace.yaml').write_text(self.more_approvers())
        run('add', '-A')
        run('commit', '-q', '-m', 'root')
        root = run('rev-parse', 'HEAD')
        run('checkout', '-q', 'main')
        run('merge', '-q', '--no-commit', '--no-ff', '--allow-unrelated-histories', '-X', 'theirs', 'root')
        run('checkout', 'root', '--', 'workspace.yaml')
        run('commit', '-q', '-m', 'merge root')
        self.refused(f'commit {root[:10]} changes workspace.yaml')
        self.refused(f"merge commit {run('rev-parse', 'HEAD')[:10]} changes workspace.yaml")
        self.assertNotIn('Sam Okoro', testenv.sh(self.origin, 'git', 'show', 'main:workspace.yaml'))

    def test_a_merged_root_commit_answers_for_every_control_file_it_holds(self):
        for trailer in ('', self.slots):
            root = self.made([], {'slots/new': 'x\n', 'other.md': 'y\n'}, f'root\n\n{trailer}')
            merge = self.made([self.team, root], {'slots/new': 'x\n', 'other.md': 'y\n'}, 'merge root')
            self.fine(self.team, merge) if trailer else self.asked(self.team, merge, root, 'slots/new')
        plain = self.made([], {'other.md': 'y\n'}, 'root')
        self.fine(self.team, self.made([self.team, plain], {'other.md': 'y\n'}, 'merge root'))

    def test_a_root_commit_that_only_claims_a_parent_is_read_as_the_root_git_reads(self):
        near = self.made([self.team], {'slots/new': 'x\n'})
        tree, who = self.git('rev-parse', f'{near}^{{tree}}'), 'x <x@example.invalid> 1767600000 +0000'
        for head in (f'author x\rparent {near}\r{who}\ncommitter {who}', f'author x\fparent {near}\f{who}\ncommitter {who}',
                     f'author x\u2028parent {near}\u2028{who}\ncommitter {who}', f'author {who}\ncommitter {who}\nparent {near}'):
            with self.subTest(head):
                root = self.git('hash-object', '-t', 'commit', '-w', '--literally', '--stdin', data=f'tree {tree}\n{head}\n\nroot\n'.encode())
                self.assertEqual(self.git('rev-list', '--parents', '-n', '1', root), root)
                self.asked(self.team, self.made([self.team, root], {'slots/new': 'x\n'}, 'merge'), root, 'slots/new')

    def test_a_yes_for_one_commit_covers_the_path_in_no_other_commit_of_the_push(self):
        two = self.version([self.version([self.team], 1, self.yeses[0])], 2)
        self.asked(self.team, two, two, 'workspace.yaml')
        self.asked(self.team, self.version([two], 3, self.yeses[1]), two, 'workspace.yaml')

    def test_a_forced_push_that_drops_the_teams_change_is_refused_though_its_own_change_has_a_yes(self):
        theirs, mine = self.version([self.team], 1, self.yeses[0]), self.version([self.team], 2, self.yeses[1])
        self.assertIn("without the team's own change", ' '.join(self.problems(theirs, mine)))
        self.fine(self.made([self.team], {'notes/o.md': 'o\n'}), mine)


class EveryKindOfChange(HistoryWorld):
    KINDS = {'a deletion': {'slots/x': None}, 'a rename out': {'slots/x': None, 'notes/x': 'slots/x\n'},
             'a rename in': {'slots/n': 'notes/n.md\n', 'notes/n.md': None}, 'a rename inside': {'slots/x': None, 'slots/y': 'slots/x\n'},
             'a file mode': {'slots/x': ('100755', 'slots/x\n')}, 'a link': {'slots/x': ('120000', '../notes/n.md')},
             'a submodule': {'slots/x': ('160000', '1' * 40)}, 'the folder as a link': {'slots': ('120000', 'notes')},
             'the folder as a file': {'slots': 'x\n'}, 'the folder as a submodule': {'slots': ('160000', '1' * 40)}}
    NAMES = ('slots/\u00e9', 'slots/e\u0301', 'slots/a b', 'slots/ ', 'slots/"q"', "slots/it's", 'slots/a\nb', 'slots/a\tb', 'slots/a\rb',
             'slots/a\\b', 'slots/-x', 'slots/*', 'slots/\udcff', 'slots/\u65e5/\u672c', 'Slots/x', 'SLOTS/\u00c9', '\u017flots/x')

    def seen(self, change, yes, old=None):
        old = old or self.team
        plain = self.made([old], change)
        self.asked(old, plain, plain, 'lots')
        self.fine(old, self.made([old], change, f'work\n\n{yes}'))

    def test_every_kind_of_change_to_a_control_file_needs_its_yes(self):
        for kind, change in self.KINDS.items():
            with self.subTest(kind):
                self.seen(change, self.slots)
        linked = self.made([self.team], {'slots/x': ('120000', '../notes/n.md')})
        for kind, change in {'another target': {'slots/x': ('120000', '../notes/o.md')}, 'a file again': {'slots/x': 'x\n'}}.items():
            with self.subTest(kind):
                self.seen(change, self.slots, linked)

    def test_a_folder_that_was_not_there_is_seen_as_a_link(self):
        for folder in ('findings', 'Findings', '\ufb01ndings', '.claude/hooks', '.claude/hoo\u212as', '.claude/agents'):
            with self.subTest(folder):
                commit = self.made([self.team], {folder: ('120000', 'notes')})
                self.asked(self.team, commit, commit, folder)

    def test_a_control_file_is_seen_whatever_its_name_and_whatever_git_is_set_to(self):
        settings = {'GIT_CONFIG_COUNT': '3', 'GIT_CONFIG_KEY_0': 'core.quotePath', 'GIT_CONFIG_KEY_1': 'diff.renames', 'GIT_CONFIG_VALUE_1': 'copies',
                    'GIT_CONFIG_KEY_2': 'diff.relative', 'GIT_CONFIG_VALUE_2': 'true'}
        for name in self.NAMES:
            with self.subTest(ascii(name)):
                self.seen({name: 'new\n'}, self.slots)
        for quoted in ('true', 'false'):
            with self.subTest(quoted=quoted), mock.patch.dict(os.environ, {**settings, 'GIT_CONFIG_VALUE_0': quoted}):
                self.seen({'slots/\u00e9': 'new\n'}, self.slots)

    def test_a_file_added_to_the_list_of_control_files_is_seen(self):
        with mock.patch.object(approval, 'CONTROL_FILES', (*approval.CONTROL_FILES, 'TIDES.md', 'Rules/TIDES.md')):
            for name in ('AGENTS.md', 'agents.md', 'CLAUDE.md', 'TIDES.md', 'tides.md', 'Rules/TIDES.md', 'rules/tides.md', 'Rules', 'rules'):
                with self.subTest(name):
                    commit = self.made([self.team], {name: 'new\n'})
                    self.asked(self.team, commit, commit, name)

    def test_a_file_the_disk_keeps_apart_from_a_control_file_is_ordinary(self):
        for name in ('slots-old/x', 'docs/slots/x', '\uff53lots/x', 'slo\u200cts/x', 'sl\u00f3ts/x',
                     'slots ', 'workspace.yaml\n', 'memory/n.md', '.claude/notes'):
            with self.subTest(ascii(name)):
                self.fine(self.team, self.made([self.team], {name: 'new\n'}))

    def test_a_link_in_place_of_a_folder_above_control_files_is_approved_by_the_commits_name(self):
        for folder in ('.claude', 'memory', 'memory/shared', '.trampo', '.claude/skills', '.agents', '.CLAUDE'):
            with self.subTest(folder):
                commit = self.made([self.team], {folder: ('120000', 'notes')}, f'link\n\n{self.slots}')
                self.asked(self.team, commit, commit, folder)
                self.assertIn('prepush.py adopt', ' '.join(self.problems(self.team, commit)))
        self.unchecked()
        commit = self.made([self.team], {'.agents': ('120000', 'notes')})
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', commit)
        self.approve(commit[:8], text=f'Yes, I approve commit {commit[:8]}.', gate='control commit', commit=commit)
        self.passes()

    def test_a_claim_in_a_memory_file_is_read_whatever_the_files_name(self):
        for name in ('memory/\u00e9.md', 'memory/e\u0301.md', 'memory/a "b".md'):
            with self.subTest(ascii(name)):
                commit = self.made([self.team], {name: '## The export job is enabled\n\nIt runs.\n'})
                self.assertIn('claims live state', ' '.join(self.problems(self.team, commit)))


class HonestMerges(HistoryWorld):
    def setUp(self):
        super().setUp()
        self.newer = self.version([self.team], 1, self.yeses[0])
        self.work = self.made([self.team], {'notes/w.md': 'w\n'})

    def test_the_teams_change_comes_into_a_work_branch_in_either_order(self):
        self.fine(self.newer, self.version([self.work, self.newer], 1))
        self.fine(self.newer, self.made([self.newer, self.work], {'notes/w.md': 'w\n'}))

    def test_a_work_branch_with_its_own_approved_change_to_another_file(self):
        work = self.made([self.work], {'slots/x': 'mine\n'}, self.slots)
        self.fine(self.newer, self.version([work, self.newer], 1))
        self.fine(self.newer, self.made([self.newer, work], {'slots/x': 'mine\n'}))

    def test_a_work_branch_that_takes_the_team_branch_again_and_again(self):
        merged = self.version([self.work, self.newer], 1)
        newest = self.version([self.newer], 2, self.yeses[1])
        self.fine(newest, self.version([self.made([merged], {'notes/w.md': 'v\n'}), newest], 2))

    def test_two_branches_that_took_each_other(self):
        here, there = self.version([self.work, self.newer], 1), self.made([self.newer, self.work], {'notes/w.md': 'w\n'})
        newest = self.version([there], 2, self.yeses[1])
        self.fine(newest, self.version([self.made([here], {'notes/w.md': 'v\n'}), newest], 2))
        self.fine(newest, self.made([newest, self.made([here], {'notes/v.md': 'v\n'})], {'notes/v.md': 'v\n'}))

    def test_three_branches_in_one_merge(self):
        other = self.made([self.team], {'slots/x': 'mine\n'}, self.slots)
        self.fine(self.newer, self.made([self.newer, self.work, other], {'notes/w.md': 'w\n', 'slots/x': 'mine\n'}))

    def test_a_file_the_team_deleted_or_put_back(self):
        gone = self.made([self.team], {'slots/x': None}, self.slots)
        self.fine(gone, self.made([self.work, gone], {'slots/x': None}))
        back = self.version([self.newer], 0, self.yeses[1])
        self.fine(back, self.made([self.work, back]))
        self.fine(back, self.made([back, self.work], {'notes/w.md': 'w\n'}))

    def test_a_conflict_settled_as_the_team_has_it(self):
        work = self.version([self.work], 2, self.yeses[1])
        self.fine(self.newer, self.version([work, self.newer], 1))
        self.fine(self.newer, self.version([self.newer, work], 1))

    def test_a_conflict_settled_as_the_team_has_it_stays_settled_when_the_team_moves_on(self):
        work = self.version([self.work], 2, self.yeses[1])
        merged = self.version([work, self.newer], 1)
        newest = self.version([self.newer], 3, self.yeses[2])
        self.fine(newest, self.version([merged, newest], 3))
        self.fine(newest, self.version([newest, merged], 3))
        other = self.version([self.made([work], {'notes/o.md': 'o\n'}), merged], 1)
        self.fine(newest, self.version([other, newest], 3))

    def test_a_change_the_branch_took_back_after_the_team_had_it(self):
        work = self.version([self.work], 2, self.yeses[1])
        notes = self.made([self.team], {'notes/t.md': 't\n'})
        team = self.version([notes, work], 2)
        self.fine(notes, team)
        back = self.version([self.version([work, notes], 2)], 0, self.yeses[2])
        self.fine(team, self.version([team, back], 0))
        self.fine(team, self.version([back, team], 0))

    def test_a_change_one_branch_withdrew_and_another_replaced(self):
        withdrawn = self.version([self.version([self.work], 2, self.yeses[1])], 0, self.yeses[2])
        other = self.version([self.made([self.team], {'notes/o.md': 'o\n'})], 3, self.yeses[3])
        team = self.made([self.team], {'notes/t.md': 't\n'})
        self.fine(self.newer, self.version([withdrawn, self.newer], 1))
        self.fine(team, self.version([team, self.version([withdrawn, other], 3)], 3))
        self.fine(team, self.version([team, self.version([other, withdrawn], 3)], 3))

    def test_a_merged_branch_that_never_held_the_file(self):
        library = self.made([], {'lib/a': 'a\n'}, 'library')
        self.fine(self.team, self.made([self.team, library], {'lib/a': 'a\n'}))
        added = self.made([self.team], {'slots/new': 'x\n'}, self.slots)
        self.fine(self.team, self.made([added, library], {'lib/a': 'a\n'}))


class TwoSpellings(HistoryWorld):
    PAIRS = ('slots/x', 'SLOTS/x'), ('slots/\u00e9a', 'Slots/\u00e9A')

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(prepush, 'used', return_value=set()))

    def test_another_spelling_does_not_bring_back_what_the_team_deleted_or_changed(self):
        for one, other in self.PAIRS:
            held = self.made([self.team], {one: 'x\n'}, self.slots)
            work = self.made([held], {other: 'mine\n'}, self.slots)
            for now in (None, 'theirs\n') if one == 'slots/x' else (None,):
                newer = self.made([held], {one: now}, self.slots)
                for parents, change in (([newer, work], {other: 'mine\n'}), ([work, newer], {one: now})):
                    with self.subTest(other=ascii(other), now=now):
                        merge = self.made(parents, change)
                        self.asked(newer, merge, merge, other)
                        self.fine(newer, self.made(parents, change, self.slots))

    def test_a_spelling_the_push_does_not_touch_still_counts(self):
        for one, other in self.PAIRS:
            with self.subTest(ascii(other)):
                both = self.made([self.team], {one: 'x\n', other: 'mine\n'}, self.slots)
                versions = prepush.Versions(self.ws, both, team=self.team)
                self.assertEqual(set(versions.read([one])[one].text[both]), {one, other})

    def test_a_name_with_another_look_alike_letter_is_a_file_of_its_own(self):
        for other in ('\u017flots/x', 'slots/\u212a', 'SLOTS/x'):
            one = 'slots/k' if other.startswith('slots') else 'slots/x'
            with self.subTest(ascii(other)):
                theirs = self.made([self.team], {other: 'theirs\n'}, self.slots)
                mine = self.made([self.team], {one: 'mine\n'}, self.slots)
                self.assertTrue(self.problems(theirs, mine))
                held = self.made([self.team], {other: 'old\n'}, self.slots)
                newer = self.made([held], {other: 'theirs\n'}, self.slots)
                work = self.made([newer, self.made([newer], {one: 'mine\n'}, self.slots)], {one: 'mine\n'})
                back = self.made([work, self.made([held], {one: 'mine\n'}, self.slots)], {other: 'old\n'})
                self.asked(newer, back, back, other)

    def test_honest_changes_to_a_spelling_pass(self):
        renamed = {'slots/x': None, 'Slots/x': 'slots/x\n'}
        both = self.made([self.team], {'SLOTS/x': 'mine\n'}, self.slots)
        moved = self.made([self.team], {'notes/o.md': 'o\n'})
        work = self.made([self.team], renamed, self.slots)
        self.fine(self.team, work)
        self.fine(moved, self.made([moved, work], renamed))
        self.fine(moved, self.made([work, moved], {'notes/o.md': 'o\n'}))
        self.fine(self.team, both)
        for gone in ('slots/x', 'SLOTS/x'):
            self.fine(both, self.made([both], {gone: None}, self.slots))


class MergesThatDecide(HistoryWorld):
    def setUp(self):
        super().setUp()
        self.newer = self.version([self.team], 1, self.yeses[0])
        self.work = self.made([self.team], {'notes/w.md': 'w\n'})

    def answers(self, parents, version, yes):
        merge = self.version(parents, version)
        self.asked(self.newer, merge, merge, 'workspace.yaml')
        self.fine(self.newer, self.version(parents, version, f'merge\n\n{yes}'))

    def test_a_merge_that_undoes_the_teams_change(self):
        self.answers([self.work, self.newer], 0, self.yeses[1])
        self.answers([self.newer, self.team], 0, self.yeses[1])
        self.answers([self.work, self.newer, self.made([self.team], {'notes/o.md': 'o\n'})], 0, self.yeses[1])

    def test_an_undone_change_is_seen_under_a_later_commit_with_a_yes_for_the_file(self):
        merge = self.version([self.work, self.newer], 0)
        self.asked(self.newer, self.version([merge], 2, self.yeses[1]), merge, 'workspace.yaml')

    def test_a_conflict_settled_against_the_team_or_by_a_text_of_its_own(self):
        work = self.version([self.work], 2, self.yeses[1])
        self.answers([work, self.newer], 2, self.yeses[2])
        self.answers([work, self.newer], 3, self.yeses[2])

    def test_a_merge_that_is_refused_can_be_approved_by_its_name(self):
        self.unchecked()
        merge = self.version([self.version([self.work], 2, self.yeses[1]), self.version([self.team], 1, self.yeses[0])], 2)
        self.assertEqual(prepush.control_changes(self.ws, merge), ['workspace.yaml'])
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', merge)
        self.refused(f'merge commit {merge[:10]}')
        self.approve(merge[:8], text=f'Yes, I approve commit {merge[:8]}.', gate='control commit', commit=merge)
        self.passes()

    def test_a_merge_that_brings_back_a_file_the_team_deleted(self):
        gone = self.made([self.team], {'slots/x': None}, self.slots)
        merge = self.made([self.work, gone])
        self.asked(gone, merge, merge, 'slots/x')

    def test_a_put_back_version_dropped_between_branches_that_took_each_other(self):
        here, there = self.version([self.work, self.newer], 1), self.made([self.newer, self.work], {'notes/w.md': 'w\n'})
        back = self.version([there], 0, self.yeses[1])
        merge = self.version([here, back], 1)
        self.asked(back, merge, merge, 'workspace.yaml')
        self.fine(back, self.version([here, back], 0))

    def crossed(self):
        work = self.version([self.team], 1, self.yeses[0])
        notes = self.made([self.team], {'notes/t.md': 't\n'})
        out = self.version([self.version([notes, work], 1)], 0, self.yeses[1])
        return out, self.version([self.version([work, notes], 1)], 2, self.yeses[2])

    def test_an_approver_the_team_removed_does_not_come_back_with_an_edit_approved_elsewhere(self):
        out, edited = self.crossed()
        for parents in ([edited, out], [out, edited]):
            merge = self.version(parents, 2)
            self.asked(out, merge, merge, 'workspace.yaml')
            self.fine(out, self.version(parents, 0))
        self.assertIn("without the team's own change", ' '.join(self.problems(out, edited)))

    def test_a_change_the_team_made_and_took_back_counts_though_git_does_not_see_it(self):
        back = self.version([self.newer], 0, self.yeses[1])
        edited = self.version([self.work], 2, self.yeses[2])
        for parents in ([edited, back], [back, edited]):
            merge = self.version(parents, 2)
            self.asked(back, merge, merge, 'workspace.yaml')

    def test_the_teams_older_version_is_no_way_to_settle_a_merge(self):
        work = self.version([self.team], 2, self.yeses[1])
        team = self.version([self.newer, work], 1)
        for tip in (team, self.made([team], {'notes/t.md': 't\n'})):
            merge = self.version([tip, self.made([work], {'notes/o.md': 'o\n'})], 2)
            self.asked(team, merge, merge, 'workspace.yaml')

    def test_a_removal_settled_by_a_merge_with_a_yes_counts_as_the_teams_last_change(self):
        kept = self.version([self.version([self.team], 2, self.yeses[1]), self.newer], 1, f'merge\n\n{self.yeses[2]}')
        edited = self.version([self.newer], 2, self.yeses[3])
        merge = self.version([kept, edited], 2)
        self.asked(kept, merge, merge, 'workspace.yaml')

    def test_a_refused_merge_names_the_two_ways_on(self):
        merge = self.version([self.version([self.work], 2, self.yeses[1]), self.newer], 3)
        said = ' '.join(self.problems(self.newer, merge))
        self.assertIn('Approved-by', said)
        self.assertIn(f'Yes, I approve commit {merge[:10]}', said)
        self.assertIn('prepush.py adopt', said)


class GeneratedHistories(HistoryWorld):
    FILES = ('slots/a', 'slots/b')
    PUT_BACK = (40057, 40127, 40141, 40154, 40155)
    HONEST = (50047, 50054, 50099, 50134, 50137)

    def test_no_older_version_comes_back_unasked(self):
        for seed in self.PUT_BACK:
            with self.subTest(seed=seed):
                self.assertEqual(Story(self, seed, honest=False).wrong(), [])

    def test_the_merges_git_makes_and_the_ones_settled_the_teams_way_pass(self):
        for seed in self.HONEST:
            with self.subTest(seed=seed):
                self.assertEqual(Story(self, seed, honest=True).wrong(), [])


class Story:
    def __init__(self, world, seed, honest):
        self.world, self.random, self.honest = world, random.Random(f'{seed} {honest}'), honest
        self.commits, self.past, self.pushes, self.branches, self.merges = [], [], [], [], []
        first = self.add([], dict.fromkeys(GeneratedHistories.FILES, 'first'), yes=True)
        self.shared, self.tips = first, {'team': first, 'one': first, 'two': first}
        for _ in range(self.random.randint(6, 14)):
            self.step()
        other = self.random.choice(('one', 'two'))
        self.join('team', self.tips[other], other)
        self.share()

    def add(self, parents, files, yes=False):
        self.commits.append((parents, files, yes))
        self.past.append(functools.reduce(operator.or_, (self.past[p] for p in parents), 1 << len(self.past)))
        return len(self.commits) - 1

    def files(self, commit):
        return self.commits[commit][1]

    def step(self):
        who, chance = self.random.choice(('team', 'one', 'two')), self.random.random()
        if chance < 0.45:
            self.edit(who)
        elif chance < 0.55:
            self.tips[who] = self.add([self.tips[who]], {**self.files(self.tips[who]), f'notes/{len(self.commits)}': 'n'})
        else:
            other = self.random.choice([other for other in self.tips if other != who])
            self.join(who, self.tips[other] if self.random.random() < 0.5 else self.earlier(other), other)
        if who == 'team':
            self.share()
        elif (self.shared, self.tips[who]) not in self.branches:
            self.branches.append((self.shared, self.tips[who]))

    def edit(self, who):
        now = self.files(self.tips[who])
        path, other = self.random.sample(GeneratedHistories.FILES, 2)
        known = sorted({files.get(path) or '' for _, files, _ in self.commits} - {now.get(path) or ''})
        text = self.random.choice(known) if known and self.random.random() < 0.5 else f'text {len(self.commits)}'
        change = {path: None, other: now[path]} if now.get(path) and self.random.random() < 0.15 else {path: text or None}
        if any(now.get(p) != t for p, t in change.items()):
            self.tips[who] = self.add([self.tips[who]], {**now, **change}, yes=self.honest or self.random.random() < 0.95)

    def earlier(self, who):
        parents = self.commits[self.tips[who]][0]
        return parents[0] if parents else self.tips[who]

    def join(self, who, there, other):
        here = self.tips[who]
        if self.past[here] >> there & 1:
            return
        merged, conflicts = self.merged(here, there)
        team = {'team': here, other: here}.get(who, there if other == 'team' else None)
        yes = False
        for path in conflicts if self.honest else GeneratedHistories.FILES:
            sides = [self.files(here).get(path), self.files(there).get(path)]
            if self.honest:
                own = team is None or self.random.random() < 0.3
                yes = yes or own
                merged[path] = self.random.choice(sides) if own else self.files(team).get(path)
            elif path in conflicts or self.random.random() < 0.3:
                merged[path] = self.random.choice(sides)
        yes = yes or not self.honest and self.random.random() < 0.15
        self.tips[who] = self.add([here, there], merged, yes)
        self.merges.append((here, there, self.merged(here, there)))

    def bases(self, a, b):
        common = self.past[a] & self.past[b]
        shared = [c for c in range(len(self.commits)) if common >> c & 1]
        return [c for c in shared if not any(c != d and self.past[d] >> c & 1 for d in shared)]

    def merged(self, a, b):
        size = len(self.commits), len(self.past)
        base, *more = self.bases(a, b)
        for other in more:
            files, _ = self.merged(base, other)
            base = self.add([base, other], files)
        old, ours, theirs = self.files(base), self.files(a), self.files(b)
        out, conflicts = {}, []
        for path in sorted({*old, *ours, *theirs}):
            was, x, y = old.get(path), ours.get(path), theirs.get(path)
            if x != y and was not in (x, y):
                conflicts.append(path)
            out[path] = y if x == was else x if y in (was, x) else f'conflict {x} {y}'
        del self.commits[size[0]:], self.past[size[1]:]
        return out, conflicts

    def share(self):
        if self.tips['team'] != self.shared:
            self.pushes.append((self.shared, self.tips['team']))
            self.shared = self.tips['team']

    def wrote(self, commit, path):
        parents, files, yes = self.commits[commit]
        return yes and (len(parents) > 1 or all(self.files(p).get(path) != files.get(path) for p in parents))

    def unsafe(self, upto):
        out = []
        old, new = self.pushes[upto]
        for path in GeneratedHistories.FILES:
            text = self.files(new).get(path)
            if text == self.files(old).get(path):
                continue
            since = [(a, b) for a, b in self.pushes[:upto] if self.files(a).get(path) != self.files(b).get(path)]
            last = [c for c in range(len(self.commits)) if self.files(c).get(path) == self.files(old).get(path) and self.wrote(c, path)
                    and (self.past[since[-1][1]] & ~self.past[since[-1][0]] if since else self.past[0]) >> c & 1]
            pushed = self.past[new] & ~self.past[old]
            if not any(pushed >> c & 1 and self.files(c).get(path) == text and self.wrote(c, path) and any(self.past[c] >> k & 1 for k in last)
                       for c in range(len(self.commits))):
                out.append(path)
        return out

    def write(self, again=()):
        lines = []
        for n, (parents, files, yes) in enumerate(self.commits):
            text = ('work again' if n in again else 'work') + (f'\n\nApproved-by: Robin Vale {self.ref(n)}' if yes else '')
            lines += ['commit refs/heads/story', f'mark :{n + 1}', f'committer Robin <robin@example.invalid> {1767600000 + n} +0000',
                      f'data {len(text)}', text, f'from {self.world.team if not parents else f":{parents[0] + 1}"}',
                      *(f'merge :{p + 1}' for p in parents[1:]), 'D slots', 'D notes']
            for path, held in files.items():
                if held is not None:
                    lines += [f'M 100644 inline {path}', f'data {len(held) + 1}', held, '']
        marks = Path(self.world.tmp.name) / 'marks'
        self.world.git('fast-import', '--quiet', '--force', f'--export-marks={marks}', data='\n'.join([*lines, '']).encode())
        held = dict(line.split() for line in marks.read_text().splitlines())
        return [held[f':{n + 1}'] for n in range(len(self.commits))]

    @staticmethod
    def ref(n):
        return f'story-{n:06d}'

    def ledger(self):
        return {self.ref(n): {'gate': 'control file', 'by': 'Robin Vale', 'via': 'typed', 'key': 'slots/', 'msg_sha': f'{n}', 'msg_at': f'2026-01-05T09:00:00.{n:06d}Z'}
                for n in range(len(self.commits))}

    @contextlib.contextmanager
    def trusted(self):
        ledger, read = self.ledger(), prepush.records
        with mock.patch.object(prepush, 'records', lambda ws, tip: {**ledger, **read(ws, tip)}), \
                mock.patch.object(prepush, 'unproven', lambda *a: None), mock.patch.object(prepush, 'records_check', lambda *a: []):
            yield

    def answers(self):
        ids, out = self.write(), []
        with self.trusted():
            for n, (old, new) in enumerate(self.pushes):
                said = prepush.problems(self.world.ws, ids[old], ids[new])
                out.append((not said, self.unsafe(n)))
                if said:
                    break
        return out

    def ways(self):
        merges, pushes = {}, self.pushes + self.branches
        for old, new in pushes:
            if not self.past[new] >> old & 1:
                files, conflicts = self.merged(new, old)
                files.update({path: self.files(self.random.choice((old, new))).get(path) for path in conflicts})
                merges[old, new] = self.add([new, old], files)
        ids, out = self.write(), []
        with self.trusted():
            for old, new in pushes:
                said = prepush.problems(self.world.ws, ids[old], ids[new])
                if said:
                    out.append(((old, new), self.follow(ids, old, new, said, merges)))
        return out

    def follow(self, ids, old, new, said, merges):
        world, tip, named = self.world, ids[new], set()
        world.forget()
        world.git('update-ref', common.team_ref(world.ws), ids[old])
        for _ in range(4):
            world.git('update-ref', 'refs/heads/main', tip)
            if any('merge the team branch' in line for line in said):
                if self.past[new] >> old & 1:
                    return f'already up to date: {said}'
                new = merges[old, new]
            elif not all(re.search(YES, line) for line in said):
                return f'no way out: {said}'
            for sentence, name in sum((re.findall(YES, line) for line in said), []):
                why = world.adopt(('human', sentence), commit=name)
                if why:
                    return f'the gate hook refuses the yes: {why} after {said}'
                named.add(next(n for n, one in enumerate(ids) if one.startswith(name)))
            tip = self.shared_ledger(ids[new])
            said = prepush.problems(world.ws, ids[old], tip)
            if not said:
                return 'passes' if not named or self.closed(old, new, named) else f'the yes for {named} opens a push of other commits'
        return f'still refused: {said}'

    def shared_ledger(self, tip):
        rel = f'telemetry/events/{self.world.sid}.jsonl'
        return self.world.made([tip], {rel: Path(self.world.ws, rel).read_text()}, 'ledger')

    def closed(self, old, new, named):
        ids = self.write(again=named)
        return bool(prepush.problems(self.world.ws, ids[old], self.shared_ledger(ids[new])))

    def wrong(self):
        return [(n, passed, unsafe) for n, (passed, unsafe) in enumerate(self.answers()) if (passed if unsafe else self.honest and not passed)]


class YesOfTheGateHook(CopiedYesWorld):
    def setUp(self):
        super().setUp()
        import event
        self.sitting = f'{Path(self.tmp.name).name}-edits'
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'tidy-up', '--session', self.sitting])
        self.sid = common.active(self.ws, self.sitting)[0]

    def allowed(self, *said):
        import hooks
        self.assertIsNone(hooks.gate_why({'tool_name': 'Write', 'tool_input': {'file_path': str(self.ws / 'workspace.yaml'), 'content': 'x'},
                                          'cwd': str(self.ws), 'session_id': self.sitting,
                                          'transcript_path': testenv.sitting(self.ws, self.sitting, *said)}))
        last = [e for e in common.session_events(self.ws, self.sid) if e.get('ev') == 'approve'][-1]
        self.commit('ledger', f'telemetry/events/{self.sid}.jsonl', None)
        return f"Approved-by: Robin Vale {last['event_id']}"

    def test_one_message_behind_two_edits_covers_one_commit_and_the_same_words_typed_again_cover_another(self):
        yes = ('human', 'yes, change workspace.yaml')
        one, two = self.allowed(yes), self.allowed(yes)
        self.assertNotEqual(one, two)
        self.edit(one)
        self.passes()
        self.edit(two)
        self.refused()
        self.back()
        self.edit(self.allowed(yes, yes))
        self.passes()


class InstructionFiles(YesOfTheGateHook):
    test_one_message_behind_two_edits_covers_one_commit_and_the_same_words_typed_again_cover_another = None

    def test_each_needs_its_own_yes_and_the_same_name_elsewhere_needs_none(self):
        for name, other in zip(approval.INSTRUCTIONS, approval.INSTRUCTIONS[1:] + approval.INSTRUCTIONS[:1]):
            with self.subTest(name):
                self.edit('', name)
                self.refused(f'changes {name}, a control file, and carries no "Approved-by:')
                self.back()
                self.edit(self.approve(other), name)
                self.refused(f'is for {other}, not {name}')
                self.back()
                self.edit(self.approve(name), name)
                self.passes()
                self.edit('', f'code/{name}')
                self.passes()

    def test_a_yes_about_another_repositorys_file_covers_no_push(self):
        for name in ('AGENTS.md', 'constitution.md'):
            self.edit(self.approve(name, text=f'Yes, change code/app/{name}'), name)
            self.refused('typed message')
            self.back()

    def test_the_yes_the_gate_asks_for_at_a_link_covers_its_push(self):
        import hooks
        (self.ws / 'AGENTS.md').write_text('rules\n')
        (self.ws / 'CLAUDE.md').symlink_to('AGENTS.md')
        testenv.sh(self.ws, 'git', 'add', 'AGENTS.md', 'CLAUDE.md')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'link')
        self.unchecked()
        for n, (cmd, name) in enumerate((('echo x > CLAUDE.md', 'AGENTS.md'), ('ln -sf notes.md CLAUDE.md', 'CLAUDE.md'),
                                         ('rm CLAUDE.md && echo x > CLAUDE.md', 'CLAUDE.md'))):
            with self.subTest(cmd):
                testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')
                self.back()
                said = [('human', 'hello')] * n + [('human', f'Approved {name}')]
                self.assertIsNone(hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(self.ws), 'session_id': self.sitting,
                                                  'transcript_path': testenv.sitting(self.ws, self.sitting, *said)}))
                ref = [e for e in common.session_events(self.ws, self.sid) if e.get('ev') == 'approve'][-1]['event_id']
                self.commit('ledger', f'telemetry/events/{self.sid}.jsonl', None)
                testenv.sh(self.ws, 'sh', '-c', cmd)
                testenv.sh(self.ws, 'git', 'commit', '-qam', f'change\n\nApproved-by: Robin Vale {ref}')
                self.passes()

    def test_a_merge_brings_in_an_approved_change_and_no_other(self):
        for trailer, fine in ((None, False), (self.approve('CLAUDE.md'), True)):
            testenv.sh(self.ws, 'git', 'checkout', '-q', '-b', f'side-{fine}')
            self.edit(trailer or '', 'CLAUDE.md')
            testenv.sh(self.ws, 'git', 'checkout', '-q', 'main')
            self.commit('main work', f'other-{fine}.md', 'y\n')
            testenv.sh(self.ws, 'git', 'merge', '-q', '--no-ff', '-m', 'merge', f'side-{fine}')
            self.passes() if fine else self.refused('CLAUDE.md, a control file')
            testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'HEAD^1')

    def test_after_an_upgrade_old_commits_stand_and_an_unpushed_one_is_approved_by_its_name(self):
        import hooks
        for name in approval.INSTRUCTIONS:
            self.edit('', name)
        self.unchecked()
        testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')
        self.commit('work', 'notes.md', 'x\n')
        self.passes()
        testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')
        self.edit('', 'AGENTS.md')
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        yes, commit = re.search(YES, r.stderr).groups()
        cmd = f'python3 prepush.py adopt {self.ws} {commit}'
        self.assertIsNone(hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(self.ws), 'session_id': self.sitting,
                                          'transcript_path': testenv.sitting(self.ws, self.sitting, ('human', yes))}))
        self.commit('ledger', f'telemetry/events/{self.sid}.jsonl', None)
        self.passes()


class Memory(Case):
    def test_a_new_claim_about_live_state_needs_its_date_and_recheck(self):
        self.commit('memory', 'memory/shared/tooling.md', STAMPED.replace('As of 2026-01-05 (session c1); re-check: crontab -l\n', ''))
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('re-check', r.stderr)
        self.commit('memory', 'memory/shared/tooling.md', STAMPED)
        self.assertEqual(self.push().returncode, 0)


class Trailer(Case):
    def last_message(self):
        return testenv.sh(self.ws, 'git', 'log', '-1', '--format=%B')

    def test_a_commit_made_from_a_session_names_it_and_one_typed_by_hand_does_not(self):
        import event
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'card', '--subject', 'refund-letter', '--session', 'c1'])
        self.commit('by hand', 'a.md', 'a\n')
        self.assertNotIn('Session:', self.last_message())
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'c1'}):
            self.commit('from a session', 'b.md', 'b\n')
        self.assertRegex(self.last_message(), r'Session: refund-letter-\S+ card')
        for ev, kind in (('spawn', 'review'), ('touch', 'run')):
            common.append(self.ws, 'cut', {'ev': ev, 'kind': kind})
        with mock.patch.dict(os.environ, {'TRAMPO_SID': 'cut'}):
            self.commit('from a ledger with no start', 'c.md', 'c\n')
        self.assertIn('Session: cut run', self.last_message())


class Boundary(Case):
    def test_it_refuses_when_it_cannot_tell(self):
        with mock.patch('sys.stdin', io.StringIO('refs/heads/main nonsense refs/heads/main nonsense\n')), \
                mock.patch('sys.stderr', io.StringIO()) as err, contextlib.chdir(self.ws):
            self.assertEqual(prepush.main(['run', str(self.ws), 'origin']), 1)
        self.assertIn('could not', err.getvalue())

    def test_every_refusal_names_the_version_and_the_folder_of_the_check(self):
        check = f'the pre-push check of version {testenv.VERSION} in {HERE.parent.parent}'
        with mock.patch('sys.stdin', io.StringIO('nonsense\n')), mock.patch('sys.stderr', io.StringIO()) as err, contextlib.chdir(self.ws):
            self.assertEqual(prepush.main(['run', str(self.ws), 'origin']), 1)
        self.assertIn(f'push refused: {check} could not tell', err.getvalue())
        self.commit('add an approver', 'workspace.yaml', self.more_approvers())
        self.assertIn(f'push refused, nothing was sent, says {check}:\n- ', self.push().stderr)
        hook = self.ws / '.git/hooks/pre-push'
        hook.write_text(hook.read_text().replace(f'insert(0, {str(HERE)!r})', "insert(0, '/gone/core/scripts')"))
        r = subprocess.run([str(hook), 'origin'], cwd=self.ws, input='', capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f'push refused: {check} could not load', r.stderr)

    def test_other_branches_are_not_its_business(self):
        testenv.sh(self.ws, 'git', 'checkout', '-q', '-b', 'draft')
        self.commit('draft', 'workspace.yaml', self.more_approvers())
        r = subprocess.run(['git', '-C', str(self.ws), 'push', '-q', 'origin', 'draft'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)

    def refs(self, *lines, branch='main'):
        with mock.patch.object(common, 'branch_of', return_value=branch):
            return prepush.run(self.ws, 'origin', [' '.join(line) for line in lines])

    def test_another_spelling_of_the_team_branch_is_the_team_branch(self):
        team, none = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD'), '0' * 40
        self.commit('add an approver', 'workspace.yaml', self.more_approvers())
        tip = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        for branch, ref in (('main', 'refs/heads/Main'), ('main', 'refs/Heads/main'), ('\u00e9quipe', 'refs/heads/\u00c9quipe'),
                            ('\u00e9quipe', 'refs/heads/e\u0301quipe'), ('\u1fb4', 'refs/heads/\u03b1\u0345\u0301'), ('stra\u00dfe', 'refs/heads/STRASSE')):
            with self.subTest(ascii(ref)):
                said = self.refs(('x', tip, ref, none), branch=branch)
                self.assertEqual(len(said), 1)
                self.assertIn(f'git push <remote> <your branch>:{branch}', said[0])
                said = self.refs(('(delete)', none, ref, team), branch=branch)
                self.assertEqual(len(said), 1)
                self.assertIn(f'deletes the team branch (refs/heads/{branch})', said[0])
        said = self.refs(('x', tip, 'refs/heads/Main', team))
        self.assertEqual(len(said), 2)
        self.assertIn('checked as one to refs/heads/main', said[0])
        self.assertIn('changes workspace.yaml, a control file', said[1])

    def test_a_ref_that_differs_in_more_than_spelling_is_not_checked(self):
        self.commit('add an approver', 'workspace.yaml', self.more_approvers())
        tip = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        for ref in ('refs/heads/maine', 'refs/heads/Main/x', 'refs/heads/x/main', 'refs/tags/Main', 'refs/tags/main'):
            for old in ('0' * 40, tip):
                self.assertEqual(self.refs(('x', tip, ref, old)), [], ref)

    def test_two_branches_that_differ_in_case_are_both_checked_against_the_teams_copy(self):
        old = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        self.commit('notes', 'notes.md', 'x\n')
        line = 'x', testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD'), 'refs/heads/Main', old
        self.assertEqual(self.refs(line), [])
        testenv.sh(self.ws, 'git', 'update-ref', '-d', 'refs/remotes/origin/main')
        with self.assertRaisesRegex(prepush.CannotTell, 'run git fetch origin') as refused:
            self.refs(line)
        step = re.search(r'run git (fetch \S+ \S+),', str(refused.exception))[1].split()
        testenv.sh(self.ws, 'git', 'config', 'remote.origin.fetch', '+refs/heads/Main:refs/remotes/origin/Main')
        testenv.sh(self.ws, 'git', *step)
        self.assertEqual(self.refs(line), [])

    def test_a_push_to_another_spelling_never_moves_the_packed_team_branch(self):
        team = testenv.sh(self.origin, 'git', 'rev-parse', 'main')
        testenv.sh(self.origin, 'git', 'pack-refs', '--all')
        self.commit('add an approver', 'workspace.yaml', self.more_approvers())
        r = subprocess.run(['git', '-C', str(self.ws), 'push', '-q', 'origin', 'main:Main'], capture_output=True, text=True)
        self.assertEqual(testenv.sh(self.origin, 'git', 'rev-parse', 'main'), team)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('git push <remote> <your branch>:main', r.stderr)

    def test_a_check_set_to_log_in_the_teams_copy_lets_through_and_a_local_edit_does_not_switch_it_off(self):
        self.commit('off locally', 'workspace.yaml', (self.ws / 'workspace.yaml').read_text() + 'hooks:\n  prepush: off\n')
        self.assertNotEqual(self.push().returncode, 0)

    def test_installing_keeps_a_hook_that_was_there_and_runs_it_after(self):
        hook = self.ws / '.git' / 'hooks' / 'pre-push'
        hook.write_text('#!/bin/sh\necho theirs >&2\nexit 1\n')
        hook.chmod(0o755)
        prepush.install(self.ws)
        prepush.install(self.ws)
        self.assertIn('theirs', (hook.parent / 'pre-push.next').read_text())
        self.commit('notes', 'notes.md', 'x\n')
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('theirs', r.stderr)


class AdoptedCommit(Case):
    def setUp(self):
        super().setUp()
        import contextlib, io, event
        self.commit('add an approver by hand', 'workspace.yaml', (self.ws / 'workspace.yaml').read_text() + 'caps:\n  file_words: 900\n')
        self.full = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        self.short = re.match(r'.{7,}?[a-f]', self.full)[0]
        self.sitting = f'{Path(self.tmp.name).name}-adopt'
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'tidy-up', '--session', self.sitting])
        self.sid = common.active(self.ws, self.sitting)[0]

    def adopt(self, *said, who='Robin Vale', commit=None):
        import hooks
        data = {'tool_name': 'Bash', 'tool_input': {'command': f'python3 core/scripts/prepush.py adopt . {commit or self.short}'},
                'cwd': str(self.ws), 'session_id': self.sitting, 'transcript_path': testenv.sitting(self.ws, self.sitting, *said)}
        testenv.sh(self.ws, 'git', 'config', 'user.name', who)
        try:
            return hooks.gate_why(data)
        finally:
            testenv.sh(self.ws, 'git', 'config', 'user.name', 'Robin Vale')

    def records(self):
        return [e for e in common.session_events(self.ws, self.sid) if e.get('gate') == 'control commit']

    def share(self):
        self.commit('ledger', f'telemetry/events/{self.sid}.jsonl', None)
        return self.push()

    def test_the_hand_made_commit_blocks_the_push_until_an_approver_names_it_in_a_session(self):
        self.assertIn('carries no "Approved-by', self.push().stderr)
        self.assertIsNone(self.adopt(('human', f'Yes, I approve commit {self.short}.')))
        self.assertEqual([e['commit'] for e in self.records()], [self.full])
        self.assertEqual(prepush.main(['adopt', str(self.ws), self.short]), 0)
        r = self.share()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_adopted_commit_stays_accepted_after_a_later_no(self):
        yes, no = ('human', f'Yes, I approve commit {self.short}.'), ('human', f'No, do not approve commit {self.short}.')
        self.assertIn('is a no', self.adopt(yes, no) or 'opened')
        self.assertIsNone(self.adopt(yes))
        self.assertIsNone(self.adopt(yes, no))
        self.assertEqual(len(self.records()), 1)
        r = self.share()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_nothing_is_recorded_without_the_approvers_own_yes_naming_that_commit(self):
        self.assertIn('needs a yes', self.adopt(('human', 'please sort out that push')))
        for command in (f'2>&1 {self.short}', f'{self.short} > 0123abcd', f'{self.short}>out.txt', f'> 0123abcd {self.short} 2>&1', f'{self.short})'):
            self.assertIn(f'needs a yes for {self.short} from', self.adopt(('human', 'please sort it out'), commit=command))
        self.assertIn('name the commit', self.adopt(('human', 'Yes, I approve commit 2>&1.'), commit='2>&1'))
        self.assertIn('name the commit', self.adopt(('human', f'Yes, I approve commit {self.short}.'), commit=f"0 # it's {self.short}"))
        self.assertIn('needs a yes', self.adopt(('human', 'Yes, I approve commit 0123abcd.')))
        self.assertIn('not an approver', self.adopt(('human', f'Yes, I approve commit {self.short}.'), who='Sam Okoro'))
        self.assertEqual(self.records(), [])
        self.assertEqual(prepush.main(['adopt', str(self.ws), self.short]), 1)
        self.assertNotEqual(self.share().returncode, 0)

    def test_the_yes_covers_that_one_commit_and_only_a_commit_that_changes_a_control_file(self):
        self.assertIsNone(self.adopt(('human', f'Yes, I approve commit {self.short}.')))
        self.commit('another by hand', 'workspace.yaml', (self.ws / 'workspace.yaml').read_text() + '  memory_lines: 300\n')
        r = self.share()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD~1')[:10], r.stderr)
        self.commit('notes', 'notes.md', 'x\n')
        plain = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')[:8]
        self.assertIn('changes no control file', self.adopt(('human', f'Yes, I approve commit {plain}.'), commit=plain))

    def test_a_record_a_session_wrote_for_itself_is_not_a_yes(self):
        common.append(self.ws, self.sid, {'ev': 'approve', 'gate': 'control commit', 'by': 'Robin Vale', 'via': 'typed',
                                          'key': self.short, 'commit': self.full, 'sitting': self.sitting,
                                          'msg_sha': approval.sha('yes, I approve it')})
        self.assertNotEqual(self.share().returncode, 0)


class SessionWorld(HistoryWorld):
    adopt, share = AdoptedCommit.adopt, AdoptedCommit.share

    def setUp(self):
        import event
        super().setUp()
        self.sitting = f'{Path(self.tmp.name).name}-adopt'
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'tidy-up', '--session', self.sitting])
        self.sid = common.active(self.ws, self.sitting)[0]


class AdoptedMerge(SessionWorld):
    def team_has(self, commit):
        self.at(commit)
        self.unchecked()

    def at(self, commit):
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', commit)

    def told(self, tip, *merges):
        self.at(tip)
        said = self.push().stderr
        self.assertNotIn('merge the team branch', said)
        self.assertNotIn('Approved-by', said)
        self.assertIn('the team changed workspace.yaml after the yes', said)
        self.assertEqual([name for _, name in re.findall(YES, said)], [one[:10] for one in merges or (tip,)])
        typed = []
        for sentence, name in re.findall(YES, said):
            typed.append(('human', sentence))
            self.assertIn(f'prepush.py adopt <workspace> {name}', said)
            self.assertNotEqual(self.push().returncode, 0)
            self.assertIsNone(self.adopt(*typed, commit=name))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(prepush.main(['adopt', str(self.ws), name]), 0)
        r = self.share()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_yes_the_refusal_spells_out_opens_the_push_of_a_merge_the_team_overtook(self):
        back = self.version([self.version([self.team], 1, self.yeses[0])], 0, self.yeses[1])
        edited = self.version([self.team], 2, self.yeses[2])
        self.team_has(back)
        self.told(self.version([back, edited], 2))

    def side_merge(self):
        newer = self.version([self.team], 1, self.yeses[0])
        back = self.version([self.version([self.made([self.team], {'notes/w.md': 'w\n'}), newer], 1)], 0, self.yeses[1])
        self.team_has(newer)
        return newer, self.version([back, self.version([self.team], 2, self.yeses[2])], 2)

    def test_a_push_that_holds_the_teams_tip_is_told_the_merge_to_approve_and_not_to_merge_again(self):
        self.told(self.side_merge()[1])

    def test_a_merge_later_than_the_one_that_brought_the_version_in_is_not_named(self):
        _, side = self.side_merge()
        other = self.made([self.team], {'notes/o.md': 'o\n'})
        self.told(self.made([self.made([side, other], {'notes/o.md': 'o\n'})], {'notes/v.md': 'v\n'}), side)

    def test_two_merges_are_named_when_the_push_takes_both(self):
        newer = self.version([self.team], 1, self.yeses[0])
        back = self.version([newer], 0, self.yeses[1])
        edited = self.version([self.team], 2, self.yeses[2])
        self.team_has(newer)
        first = self.version([back, edited], 2)
        second = self.version([first, self.version([edited], 3, self.yeses[3])], 3)
        self.told(second, first, second)

    def test_the_gate_hook_takes_the_yes_the_push_check_asks_for_once_the_team_pushed_again(self):
        newer, side = self.side_merge()
        newest = self.made([newer], {'notes/t.md': 't\n'})
        self.team_has(newest)
        self.told(self.version([side, newest], 2, **{'notes/t.md': 't\n'}))

    def test_the_gate_hook_asks_no_yes_for_a_merge_the_push_check_lets_through(self):
        newer, _ = self.side_merge()
        self.at(self.version([self.made([self.team], {'notes/w.md': 'w\n'}), newer], 1))
        self.short = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')[:10]
        self.assertIn('changes no control file', self.adopt(('human', f'Yes, I approve commit {self.short}.')))


class WaysOut(SessionWorld):
    HELD = ((61030, True), (63732, False), (65914, True))
    REMOVED = ((62721, True), (77119, False), (40000, False))

    def setUp(self):
        super().setUp()
        self.ledger = self.ws / f'telemetry/events/{self.sid}.jsonl'
        self.opened = self.ledger.read_text()

    def forget(self):
        self.ledger.write_text(self.opened)

    def walk(self, histories):
        told, line = [], prepush.way_out
        with mock.patch.object(prepush, 'way_out', lambda *a: told.append(line(*a)) or told[-1]):
            for seed, honest in histories:
                with self.subTest(seed=seed, honest=honest):
                    self.assertEqual([one for one in Story(self, seed, honest).ways() if one[1] != 'passes'], [])
        for words in ('merge the team branch', 'The version came in with merge commit', 'the team changed slots/'):
            self.assertTrue(any(words in one for one in told), words)

    def test_what_a_refusal_says_opens_the_push(self):
        self.walk(self.HELD)

    def test_what_a_refusal_says_opens_the_push_of_a_removed_file(self):
        self.walk(self.REMOVED)


class MachineWideHooksWorld(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.shared, self.log = top / 'machine-hooks', top / 'ran.log'
        self.shared.mkdir()
        self.hook('pre-push', f'#!/bin/sh\necho "machine pre-push $@" >> {self.log}\ncat >> {self.log}\nexit 0\n')
        self.hook('prepare-commit-msg', f'#!/bin/sh\necho "machine prepare $(basename $1)" >> {self.log}\nexit 0\n')
        self.conf = top / 'gitconfig'
        self.point_at(self.shared)
        self.env = mock.patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(self.conf)})
        self.env.start()
        self.ws = testenv.workspace(top / 'ws')
        self.origin = top / 'origin.git'
        testenv.sh(top, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(self.origin))
        self.own = self.ws / '.git' / 'hooks'

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def hook(self, name, text, folder=None):
        f = (folder or self.shared) / name
        f.write_text(text)
        f.chmod(0o755)

    def point_at(self, folder):
        self.conf.write_text('[user]\n\tname = Robin Vale\n\temail = test@example.invalid\n'
                             + (f'[core]\n\thooksPath = {folder}\n' if folder else ''))

    def snapshot(self, folder=None):
        return {f.name: (f.read_bytes(), f.stat().st_mode) for f in sorted((folder or self.shared).iterdir())}

    def commit_and_push(self):
        notes = self.ws / 'notes.md'
        notes.write_text((notes.read_text() if notes.exists() else '') + 'x\n')
        testenv.sh(self.ws, 'git', 'add', 'notes.md', 'workspace.yaml')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'notes')
        return subprocess.run(['git', '-C', str(self.ws), 'push', '-q', 'origin', 'main'], capture_output=True, text=True)

    def local_path(self):
        r = subprocess.run(['git', '-C', str(self.ws), 'config', '--local', '--get', 'core.hooksPath'], capture_output=True, text=True)
        return r.stdout.strip()

    CHAIN = ('#!/bin/sh\nn=$(grep -c "machine {name}" {log} 2>/dev/null)\necho "machine {name}" >> {log}\n[ "${{n:-0}}" -ge 5 ] && exit 0\n'
             'local="$(git rev-parse --git-dir)/hooks/{name}"\n[ -x "$local" ] && exec "$local" "$@"\nexit 0\n')

    def committed(self, seconds=180):
        (self.ws / 'notes.md').write_text('chain\n')
        testenv.sh(self.ws, 'git', 'add', 'notes.md')
        proc = subprocess.Popen(['git', '-C', str(self.ws), 'commit', '-q', '-m', 'chain', '--', 'notes.md'], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            proc.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, 9)
            proc.communicate()
            self.fail(f'the commit did not finish in {seconds} seconds: a hook called itself back')
        return proc.returncode


class OddFilesAtTheHooksPath(MachineWideHooksWorld):
    PLACE = {'pipe': 'os.mkfifo(name)', 'socket': 'socket.socket(socket.AF_UNIX).bind(name)', 'link to a device': 'os.symlink(os.devnull, name)',
             'folder': 'os.mkdir(name)'}

    def limited(self, code, *args):
        lead = f'import os, socket, sys\nfrom pathlib import Path\nsys.path.insert(0, {str(HERE)!r})\nimport hooks, prepush\nws = Path(sys.argv[1])\n'
        try:
            r = subprocess.run([sys.executable, '-B', '-c', lead + code, str(self.ws), *args], capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail('it still waited on the file after 30 seconds')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def put(self, kind, name):
        self.limited(f'os.makedirs(ws / ".git/hooks", exist_ok=True)\nos.chdir(ws / ".git/hooks")\nname = sys.argv[2]\n{self.PLACE[kind]}', name)

    INSTALL = 'print(*hooks.install_hooks(ws, [], {"transcript_path": str(ws.parent / "p" / "s.jsonl")}), sep="\\n")'

    def test_a_file_no_one_can_read_as_text_names_no_workspace_and_no_install(self):
        for kind in self.PLACE:
            with self.subTest(kind):
                self.put(kind, 'pre-push')
                said = self.limited('print(prepush.standing(ws, []), prepush.other_install(ws), prepush.is_stub(ws / ".git/hooks/pre-push"))')
                self.assertEqual(said.split(), ['[]', 'None', 'False'])
                (self.own / 'pre-push').rename(self.own / f'was {kind}')

    def test_the_install_puts_the_check_in_its_place_keeps_it_aside_and_tells_the_person(self):
        self.hook('pre-push.next', '#!/bin/sh\nexit 0\n', self.own)
        for kind in self.PLACE:
            for name in prepush.STUBS:
                with self.subTest(f'{kind} {name}'):
                    (self.own / name).unlink(missing_ok=True)
                    self.put(kind, name)
                    said = self.limited(self.INSTALL)
                    self.assertIn(prepush.MARK, (self.own / name).read_text())
                    self.assertRegex(said, rf'(?m)^Trampo: .*{name} .*{name}\.aside.* Tell the person\.$')
                    aside = self.own / f'{name}.aside'
                    self.assertTrue(os.path.lexists(aside) and not aside.is_file())
                    aside.rename(self.own / f'{name} was {kind}')
                    self.assertNotIn('aside', self.limited(self.INSTALL))
        self.assertEqual((self.own / 'pre-push.next').read_text(), '#!/bin/sh\nexit 0\n')

    def test_what_was_put_aside_before_is_never_replaced(self):
        self.hook('pre-push.aside', 'mine', self.own)
        (self.own / 'pre-push.aside.2').mkdir()
        (self.own / 'pre-push.aside.2' / 'keep').write_text('mine too')
        (self.own / 'pre-push.aside.3').symlink_to('gone')
        self.put('folder', 'pre-push')
        said = self.limited(self.INSTALL)
        self.assertIn('pre-push.aside.4', said)
        self.assertIn(prepush.MARK, (self.own / 'pre-push').read_text())
        self.assertEqual((self.own / 'pre-push.aside').read_text(), 'mine')
        self.assertEqual((self.own / 'pre-push.aside.2' / 'keep').read_text(), 'mine too')
        self.assertTrue((self.own / 'pre-push.aside.3').is_symlink() and (self.own / 'pre-push.aside.4').is_dir())

    def test_a_move_that_fails_stops_no_other_hook_and_is_said(self):
        for stuck, other in (('pre-push', 'prepare-commit-msg'), ('prepare-commit-msg', 'pre-push'), (prepush.OUTSIDE, 'pre-push')):
            with self.subTest(stuck):
                for name in (stuck, other):
                    (self.own / name).unlink(missing_ok=True)
                self.put('pipe', stuck)
                said = self.limited('move = Path.rename\ndef rename(self, to):\n    if self.name == sys.argv[2]:\n        raise PermissionError("no")\n'
                                    '    return move(self, to)\nPath.rename = rename\n' + self.INSTALL, stuck)
                self.assertRegex(said, rf'(?m)^Trampo: {stuck} in .* could not be moved .* Tell the person\.$')
                self.assertEqual('pushes from here are not checked' in said, stuck == 'pre-push')
                self.assertIn(prepush.MARK, (self.own / other).read_text())
                self.assertTrue((self.own / stuck).is_fifo())
                (self.own / stuck).unlink()

    def test_the_note_of_the_machines_folder_is_never_opened_when_it_is_no_file(self):
        for kind in self.PLACE:
            for machine in (self.shared, None):
                with self.subTest(f'{kind} {machine}'):
                    self.point_at(machine)
                    (self.own / prepush.OUTSIDE).unlink(missing_ok=True)
                    self.put(kind, prepush.OUTSIDE)
                    self.assertEqual(self.limited('print(prepush.recorded(ws))').strip(), 'None')
                    self.assertIn(f'{prepush.OUTSIDE}.aside', self.limited(self.INSTALL))
                    self.assertEqual(prepush.recorded(self.ws), machine)
                    self.assertIn(prepush.MARK, (self.own / 'pre-push').read_text())

    def test_a_hook_that_is_a_file_is_moved_to_next_as_before(self):
        self.hook('pre-push', '#!/bin/sh\nexit 0\n', self.own)
        self.assertNotIn('aside', self.limited(self.INSTALL))
        self.assertTrue((self.own / 'pre-push.next').is_file())
        self.assertFalse((self.own / 'pre-push.aside').exists())

    def test_a_pipe_where_a_machine_hook_passes_through_is_kept_and_said(self):
        self.hook('pre-commit', '#!/bin/sh\nexit 0\n')
        self.put('pipe', 'pre-commit')
        self.assertIn('pre-commit in ', self.limited(self.INSTALL))
        self.assertTrue((self.own / 'pre-commit').is_fifo())

    def test_an_install_by_hand_says_it_too(self):
        self.put('pipe', 'pre-push')
        self.assertIn('pre-push.aside', self.limited('sys.exit(prepush.main(["install", str(ws)]))'))


class MachineWideHooks(MachineWideHooksWorld):
    def test_a_machine_wide_hooks_folder_is_left_byte_for_byte_as_it_was(self):
        self.hook('pre-commit', f'#!/bin/sh\necho "machine pre-commit" >> {self.log}\n')
        self.hook('post-merge', f'#!/bin/sh\necho "machine post-merge $1" >> {self.log}\n')
        before = self.snapshot()
        prepush.install(self.ws)
        prepush.install(self.ws)
        self.commit_and_push()
        self.assertEqual(self.snapshot(), before)

    def test_the_machines_pre_commit_runs_for_a_commit_in_the_workspace_and_its_refusal_stops_the_commit(self):
        self.hook('pre-commit', f'#!/bin/sh\necho "machine pre-commit" >> {self.log}\n')
        prepush.install(self.ws)
        self.assertEqual(self.commit_and_push().returncode, 0)
        self.assertIn('machine pre-commit', self.log.read_text())
        self.hook('pre-commit', '#!/bin/sh\necho "the machine says no to this commit" >&2\nexit 3\n')
        (self.ws / 'notes.md').write_text('more\n')
        r = subprocess.run(['git', '-C', str(self.ws), 'commit', '-q', '-m', 'more', '--', 'notes.md'], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('the machine says no to this commit', r.stderr)
        self.assertNotIn('more', testenv.sh(self.ws, 'git', 'log', '-1', '--format=%s'))

    def test_a_machine_hook_that_chains_back_to_the_repositorys_own_hook_runs_once_and_the_commit_finishes(self):
        for name in ('pre-commit', 'commit-msg', 'post-commit'):
            self.hook(name, self.CHAIN.format(name=name, log=self.log))
        prepush.install(self.ws)
        self.assertEqual(self.committed(), 0)
        ran = self.log.read_text().splitlines()
        self.assertEqual({n: ran.count(f'machine {n}') for n in ('pre-commit', 'commit-msg', 'post-commit')},
                         {'pre-commit': 1, 'commit-msg': 1, 'post-commit': 1})
        self.assertFalse((self.ws / '.git/index.lock').exists())


class MachineWideHooks2(MachineWideHooksWorld):
    def test_a_machine_pre_push_and_prepare_commit_msg_that_chain_back_run_once_too(self):
        for name in ('pre-push', 'prepare-commit-msg'):
            self.hook(name, self.CHAIN.format(name=name, log=self.log))
        prepush.install(self.ws)
        self.assertEqual(self.committed(), 0)
        sent = subprocess.run(['git', '-C', str(self.ws), 'push', '-q', 'origin', 'main'], capture_output=True, text=True, timeout=30)
        self.assertEqual(sent.returncode, 0, sent.stderr)
        ran = self.log.read_text().splitlines()
        self.assertEqual((ran.count('machine pre-push'), ran.count('machine prepare-commit-msg')), (1, 1))

    def test_the_marker_of_one_hook_does_not_skip_another_hook_a_machine_hook_runs(self):
        self.hook('pre-commit', f'#!/bin/sh\ngit -C "$(git rev-parse --show-toplevel)" status -s >/dev/null\n"$(git rev-parse --git-dir)/hooks/post-merge"\n'
                  f'echo "machine pre-commit" >> {self.log}\n')
        self.hook('post-merge', f'#!/bin/sh\necho "machine post-merge" >> {self.log}\n')
        prepush.install(self.ws)
        self.assertEqual(self.committed(), 0)
        self.assertEqual([l for l in self.log.read_text().splitlines() if 'prepare' not in l], ['machine post-merge', 'machine pre-commit'])

    def test_the_machines_post_merge_runs_for_a_merge_in_the_workspace(self):
        self.hook('post-merge', f'#!/bin/sh\necho "machine post-merge $1" >> {self.log}\n')
        prepush.install(self.ws)
        self.commit_and_push()
        testenv.sh(self.ws, 'git', 'checkout', '-q', '-b', 'side')
        self.commit_and_push()
        testenv.sh(self.ws, 'git', 'checkout', '-q', 'main')
        testenv.sh(self.ws, 'git', 'merge', '-q', '--no-ff', '-m', 'merge side', 'side')
        self.assertIn('machine post-merge 0', self.log.read_text())


class MachineWideHooks3(MachineWideHooksWorld):
    def test_installing_again_follows_the_machines_folder_and_only_real_hooks_get_a_stub(self):
        prepush.install(self.ws)
        self.assertFalse((self.own / 'pre-commit').exists())
        self.hook('pre-commit', '#!/bin/sh\nexit 0\n')
        for other in ('pre-commit.local', 'pre-commit.next', 'post-merge.trampo', 'helper.sh', 'commit-msg~'):
            self.hook(other, '#!/bin/sh\nexit 0\n')
        (self.shared / 'commit-msg').write_text('#!/bin/sh\nexit 0\n')
        self.hook('post-commit', f'#!/bin/sh\n# {prepush.MARK}\nexit 0\n')
        before = self.snapshot()
        prepush.install(self.ws)
        ours = sorted(f.name for f in self.own.iterdir() if prepush.PASS in f.read_text(errors='replace'))
        self.assertEqual(ours, ['pre-commit'])
        first = (self.own / 'pre-commit').read_bytes()
        prepush.install(self.ws)
        self.assertEqual((self.own / 'pre-commit').read_bytes(), first)
        self.assertEqual(self.snapshot(), before)
        (self.shared / 'pre-commit').unlink()
        prepush.install(self.ws)
        self.assertFalse((self.own / 'pre-commit').exists())

    def test_a_hook_a_person_put_in_the_repository_is_kept_and_the_install_says_so(self):
        self.own.mkdir(parents=True, exist_ok=True)
        mine = self.own / 'pre-commit'
        mine.write_text(f'#!/bin/sh\necho "my own pre-commit" >> {self.log}\n')
        mine.chmod(0o755)
        self.hook('pre-commit', f'#!/bin/sh\necho "machine pre-commit" >> {self.log}\n')
        kept = []
        prepush.install(self.ws, kept=kept)
        self.assertEqual(kept, ['pre-commit'])
        self.assertIn('my own pre-commit', mine.read_text())
        self.commit_and_push()
        self.assertIn('my own pre-commit', self.log.read_text())
        self.assertNotIn('machine pre-commit', self.log.read_text())

    def test_a_session_does_not_write_a_stub_that_passes_on_to_the_machines_hook(self):
        import hooks
        self.hook('pre-commit', '#!/bin/sh\nexit 0\n')
        prepush.install(self.ws)
        self.assertTrue(hooks.stub_why(self.ws, None, str(self.own / 'pre-commit'), str(self.ws)))
        self.assertTrue(hooks.stub_why(self.ws, 'echo x > .git/hooks/pre-commit', None, str(self.ws)))
        self.assertIsNone(hooks.stub_why(self.ws, 'cat .git/hooks/pre-commit', None, str(self.ws)))
        self.assertIsNone(hooks.stub_why(self.ws, None, str(self.own / 'post-commit'), str(self.ws)))


class MachineWideHooks4(MachineWideHooksWorld):
    def test_the_hooks_go_into_the_repository_and_git_runs_them_for_this_repository_only(self):
        where = prepush.install(self.ws)
        self.assertEqual(os.path.realpath(where), os.path.realpath(self.own / 'pre-push'))
        for name in prepush.STUBS:
            self.assertIn(prepush.MARK, (self.own / name).read_text())
        self.assertEqual(os.path.realpath(self.local_path()), os.path.realpath(self.own))
        other = testenv.workspace(Path(self.tmp.name) / 'unrelated')
        self.assertEqual(os.path.realpath(testenv.sh(other, 'git', 'rev-parse', '--git-path', 'hooks')), os.path.realpath(self.shared))

    def test_the_machines_own_hooks_still_run_for_this_repository_with_the_same_arguments_and_input(self):
        prepush.install(self.ws)
        self.assertEqual(self.commit_and_push().returncode, 0)
        ran = self.log.read_text()
        self.assertIn('machine prepare COMMIT_EDITMSG', ran)
        self.assertIn(f'machine pre-push origin {self.origin}', ran)
        self.assertRegex(ran, r'refs/heads/main [0-9a-f]{40} refs/heads/main [0-9a-f]{40}')
        self.hook('pre-push', '#!/bin/sh\necho "the machine says no" >&2\nexit 7\n')
        r = self.commit_and_push()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('the machine says no', r.stderr)

    def told(self):
        aside = []
        prepush.install(self.ws, aside=aside)
        import doctor
        return aside, [w for w in doctor.check(self.ws)[1] if 'pre-push' in w]

    def test_an_empty_hooks_path_is_told_at_the_install_and_by_the_health_check(self):
        for scope in ('--local', '--global'):
            with self.subTest(scope):
                self.point_at(None)
                testenv.sh(self.ws, 'git', 'config', scope, 'core.hooksPath', '')
                for said in self.told():
                    self.assertEqual(len(said), 1, said)
                    self.assertIn('pushes from this repository are not checked', said[0])
                    self.assertIn('git runs no pre-push hook', said[0])
                    self.assertIn('core.hooksPath', said[0])
                testenv.sh(self.ws, 'git', 'config', scope, '--unset', 'core.hooksPath')
                self.assertEqual(self.told(), ([], []))

    def test_the_health_check_names_the_hook_git_runs_in_place_of_ours(self):
        import doctor
        theirs = self.ws / '.githooks'
        theirs.mkdir()
        self.hook('pre-push', '#!/bin/sh\nexit 0\n', theirs)
        testenv.sh(self.ws, 'git', 'config', '--local', 'core.hooksPath', '.githooks')
        [said] = [w for w in doctor.check(self.ws)[1] if 'pre-push' in w]
        self.assertIn(f'git runs {theirs.resolve()}/pre-push', said)

    def test_a_hook_folder_the_person_gives_git_for_the_session_is_the_one_named(self):
        theirs = self.ws / '.githooks'
        theirs.mkdir()
        self.hook('pre-push', '#!/bin/sh\nexit 0\n', theirs)
        given = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.hooksPath', 'GIT_CONFIG_VALUE_0': '.githooks'}
        with mock.patch.dict(common.AS_GIVEN, given):
            self.assertIn(f'{theirs.resolve()}/pre-push', ' '.join(prepush.not_first(self.ws)))

    def test_the_advice_settles_it_for_a_hook_that_calls_ours(self):
        import doctor
        prepush.install(self.ws)
        theirs = self.ws / '.githooks'
        theirs.mkdir()
        self.hook('pre-push', '#!/bin/sh\nexec .git/hooks/pre-push "$@"\n', theirs)
        testenv.sh(self.ws, 'git', 'config', '--local', 'core.hooksPath', '.githooks')
        [said] = [w for w in doctor.check(self.ws)[1] if 'pre-push' in w]
        self.assertIn('also when that hook calls it', said)
        self.assertIn('pre-push.next', said)
        testenv.sh(self.ws, 'git', 'config', '--local', '--unset', 'core.hooksPath')
        self.assertEqual(self.told(), ([], []))

    def linked(self):
        self.point_at(None)
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'first')
        other = Path(self.tmp.name) / 'other'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(other))
        return other

    def start_in(self, folder):
        import hooks
        return [line for line in ((hooks.start({'cwd': str(folder), 'session_id': 's1'}) or {}).get('say') or '').splitlines()
                if 'pre-push' in line or 'hooks could not' in line]

    def test_a_first_session_in_a_linked_worktree_puts_the_check_in_for_the_main_folder(self):
        import doctor
        other, stub = self.linked(), self.own / 'pre-push'
        self.hook('pre-push', '#!/bin/sh\nexit 0\n', self.own)
        self.assertEqual(self.start_in(other), [])
        self.assertIn(prepush.MARK, stub.read_text())
        self.assertIn(repr(str(self.ws.resolve())), stub.read_text())
        self.assertNotIn(str(other.resolve()), stub.read_text())
        self.assertTrue((self.own / 'pre-push.next').is_file())
        self.assertEqual([w for w in doctor.check(other)[1] if 'pre-push' in w], [])
        testenv.sh(self.ws, 'git', 'worktree', 'remove', '--force', str(other))
        self.assertEqual(self.commit_and_push().returncode, 0)

    def test_a_hooks_path_of_the_repository_is_told_from_a_linked_worktree_as_from_the_main_folder(self):
        other = self.linked()
        testenv.sh(self.ws, 'git', 'config', '--local', 'core.hooksPath', '.githooks')
        [said] = self.start_in(other) or [None]
        self.assertIn('could not be installed', said or '')

    def test_a_check_that_is_there_is_left_as_it_is_from_a_linked_worktree(self):
        other, stub = self.linked(), self.own / 'pre-push'
        prepush.install(self.ws)
        older = stub.read_text() + '# older\n'
        stub.write_text(older)
        self.assertEqual(self.start_in(other), [])
        self.assertEqual(stub.read_text(), older)

    def test_a_linked_worktree_whose_main_folder_holds_no_workspace_is_told(self):
        import doctor
        other = self.linked()
        (self.ws / 'workspace.yaml').unlink()
        for said in (self.start_in(other), [w for w in doctor.check(other)[1] if 'pre-push' in w]):
            self.assertEqual(len(said), 1, said)
            self.assertIn('pushes from this repository are not checked', said[0])
            self.assertIn(f'a session in {self.ws.resolve()}', said[0])
        self.assertFalse((self.own / 'pre-push').exists())

    def test_a_session_start_in_a_linked_worktree_tells_an_empty_hooks_path(self):
        import hooks
        self.point_at(None)
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'first')
        testenv.sh(self.ws, 'git', 'config', 'extensions.worktreeConfig', 'true')
        other = Path(self.tmp.name) / 'other'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(other))

        def said():
            return [line for line in ((hooks.start({'cwd': str(other), 'session_id': 's1'}) or {}).get('say') or '').splitlines() if 'pre-push' in line]
        self.assertEqual(said(), [])
        for scope in ('--worktree', '--local'):
            with self.subTest(scope):
                testenv.sh(other, 'git', 'config', scope, 'core.hooksPath', '')
                [line] = said()
                self.assertIn('pushes from this repository are not checked', line)
                testenv.sh(other, 'git', 'config', scope, '--unset', 'core.hooksPath')

    def test_a_machine_wide_folder_our_hook_goes_before_is_no_finding(self):
        self.assertEqual(self.told(), ([], []))

    def test_a_repository_with_no_hook_yet_is_no_finding(self):
        import doctor
        self.point_at(None)
        self.assertEqual([w for w in doctor.check(self.ws)[1] if 'pre-push' in w], [])

    def test_a_hooks_path_a_person_set_in_the_repository_is_not_replaced(self):
        theirs = self.ws / '.githooks'
        theirs.mkdir()
        testenv.sh(self.ws, 'git', 'config', '--local', 'core.hooksPath', '.githooks')
        with self.assertRaises(prepush.CannotTell) as refused:
            prepush.install(self.ws)
        self.assertIn('core.hooksPath', str(refused.exception))
        self.assertIn('git config --local --unset core.hooksPath', str(refused.exception))
        self.assertEqual(self.local_path(), '.githooks')
        self.assertEqual(list(theirs.iterdir()), [])
        self.assertFalse((self.own / 'pre-push').exists() and prepush.MARK in (self.own / 'pre-push').read_text())


class MachineWideHooks5(MachineWideHooksWorld):
    def test_installing_again_reads_where_the_machines_hooks_are_now(self):
        prepush.install(self.ws)
        moved = Path(self.tmp.name) / 'moved-hooks'
        moved.mkdir()
        self.hook('pre-push', f'#!/bin/sh\necho "moved pre-push" >> {self.log}\n', moved)
        self.point_at(moved)
        prepush.install(self.ws)
        self.commit_and_push()
        self.assertIn('moved pre-push', self.log.read_text())
        self.assertNotIn('machine pre-push', self.log.read_text())
        self.point_at(None)
        self.log.write_text('')
        prepush.install(self.ws)
        self.assertEqual(self.commit_and_push().returncode, 0)
        self.assertEqual(self.log.read_text(), '')

    def test_a_stub_of_ours_left_in_the_machines_folder_is_never_run_from_the_repository(self):
        prepush.install(self.ws)
        self.hook('pre-push', (self.own / 'pre-push').read_text())
        self.assertEqual(self.commit_and_push().returncode, 0)

    def test_a_linked_worktree_runs_the_same_stubs_and_the_guard_covers_every_folder_they_run_from(self):
        prepush.install(self.ws)
        tree = Path(self.tmp.name) / 'tree'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(tree))
        self.assertEqual(os.path.realpath(testenv.sh(tree, 'git', 'rev-parse', '--git-path', 'hooks')), os.path.realpath(self.own))
        (tree / 'side.md').write_text('x\n')
        testenv.sh(tree, 'git', 'add', 'side.md')
        testenv.sh(tree, 'git', 'commit', '-q', '-m', 'side')
        self.assertIn('machine prepare COMMIT_EDITMSG', self.log.read_text())
        self.assertEqual(os.path.realpath(prepush.hooks_dir(tree)), os.path.realpath(self.own))
        self.assertEqual({os.path.realpath(f) for f in prepush.guarded(self.ws)},
                         {os.path.realpath(self.own), os.path.realpath(self.shared)})


class MachineWideHooks6(MachineWideHooksWorld):
    def test_the_health_check_warns_about_a_stub_outside_the_repository_and_says_how_to_put_the_old_hook_back(self):
        import doctor
        stub = f'#!/usr/bin/env python3\n# {prepush.MARK}: installed by prepush.py install; edit nothing here\n'
        for name in prepush.STUBS:
            (self.shared / name).rename(self.shared / f'{name}.next')
            self.hook(name, stub)
        before = self.snapshot()
        warns = [w for w in doctor.check(self.ws)[1] if 'hooks folder outside' in w]
        self.assertEqual(len(warns), 1, doctor.check(self.ws))
        for name in prepush.STUBS:
            self.assertIn(f'mv {self.shared}/{name}.next {self.shared}/{name}', warns[0])
        self.assertEqual(self.snapshot(), before)
        for name in prepush.STUBS:
            (self.shared / name).unlink()
            (self.shared / f'{name}.next').rename(self.shared / name)
        self.assertEqual([w for w in doctor.check(self.ws)[1] if 'hooks folder outside' in w], [])

class NothingReachedTheCheck(MachineWideHooksWorld):
    SAID = 'was handed no refs, so it judged nothing'

    def setUp(self):
        super().setUp()
        self.point_at(None)
        prepush.install(self.ws)
        self.assertEqual(self.commit_and_push().returncode, 0)
        self.point_at(self.shared)
        self.stub = self.own / 'pre-push'

    def first(self, text, folder=None):
        self.hook('pre-push', f'#!/bin/sh\n{text}\n', folder)

    def push(self, *options):
        return subprocess.run(['git', *options, 'push', '-q', 'origin', 'main'], cwd=self.ws, capture_output=True, text=True, timeout=60)

    def unapproved(self):
        with (self.ws / 'workspace.yaml').open('a') as f:
            f.write('# changed with no yes\n')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'no yes', 'workspace.yaml')

    def goes_on(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(testenv.sh(self.origin, 'git', 'rev-parse', 'main'), testenv.sh(self.ws, 'git', 'rev-parse', 'main'))
        lines = r.stderr.splitlines()
        self.assertEqual(len(lines), 2, r.stderr)
        self.assertIn(self.SAID, lines[0])
        return lines

    def paste(self, line):
        env = {k: v for k, v in os.environ.items() if k not in prepush.SESSION_MARKS}
        return subprocess.run(line.partition(' runs: ')[2], shell=True, cwd='/', env=env, capture_output=True, text=True, timeout=60)

    def refuses(self, r):
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('changes workspace.yaml, a control file', r.stderr)
        self.assertNotIn(self.SAID, r.stderr)

    def test_an_eaten_input_or_a_closed_and_marked_one_goes_on_and_says_so(self):
        for text in (f'cat > /dev/null; "{self.stub}" "$@"', f'TRAMPO_PASS_PRE_PUSH=1 "{self.stub}" "$@" <&-',
                     f'cd / && TRAMPO_PASS_PRE_PUSH=1 "{self.stub}" "$@" <&-'):
            with self.subTest(text):
                self.first(text)
                self.unapproved()
                self.assertIn(str(self.shared / 'pre-push'), self.goes_on(self.push())[0])

    def test_a_closed_input_with_no_mark_is_still_refused(self):
        self.first(f'"{self.stub}" "$@" <&-')
        self.unapproved()
        team = testenv.sh(self.origin, 'git', 'rev-parse', 'main')
        r = self.push()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(testenv.sh(self.origin, 'git', 'rev-parse', 'main'), team)
        self.assertIn(f'push refused: the pre-push check {prepush.named_install(prepush.HERE)} could not tell whether this push is in order (no pushed refs reach it: the hook '
                      'that calls this check has to pass its own input on). Fix what it names and push again', r.stderr)
        self.assertNotIn(self.SAID, r.stderr)

    def test_a_push_whose_messages_nobody_can_read_still_goes_on(self):
        gone, end = os.pipe()
        os.close(gone)
        self.addCleanup(os.close, end)
        for name, call, push in (('reader gone', '', 'git push -q origin main'), ('closed by the push', '', 'git push -q origin main 2>&-'),
                                 ('closed by the hook', '2>&-', 'git push -q origin main')):
            with self.subTest(name):
                self.first(f'cat > /dev/null; "{self.stub}" "$@" {call}')
                testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', name)
                r = subprocess.run(['/bin/sh', '-c', push], cwd=self.ws, stdout=subprocess.PIPE, stderr=end, timeout=60)
                self.assertEqual(r.returncode, 0)
                self.assertEqual(testenv.sh(self.origin, 'git', 'rev-parse', 'main'), testenv.sh(self.ws, 'git', 'rev-parse', 'main'))

    def test_a_workspace_path_that_is_not_printable_gives_no_command_to_paste(self):
        odd = Path(self.tmp.name) / 'w\x1b[31ms'
        self.ws.rename(odd)
        self.ws = odd
        self.point_at(None)
        prepush.install(odd)
        self.point_at(self.shared)
        self.first(f'cat > /dev/null; "{odd}/.git/hooks/pre-push" "$@"')
        said = self.goes_on(self.push())
        self.assertTrue(all(map(str.isprintable, said)), said)
        self.assertTrue(said[1].endswith('runs: prepush.py install <workspace>'), said)

    def test_the_printed_command_puts_ours_first_and_ends_the_message(self):
        self.first(f'cat > /dev/null; "{self.stub}" "$@"')
        self.unapproved()
        ran = self.paste(self.goes_on(self.push())[1])
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.unapproved()
        self.refuses(self.push())
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'origin/main')
        for r in (self.push(), self.commit_and_push()):
            self.assertEqual((r.returncode, r.stderr), (0, ''))

    def test_an_input_passed_on_is_judged_as_before_and_an_empty_one_says_so(self):
        self.first(f'exec "{self.stub}" "$@"')
        r = self.commit_and_push()
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.goes_on(self.push())
        self.unapproved()
        self.refuses(self.push())

    def test_nothing_is_said_when_ours_runs_first(self):
        self.first(f'cat > /dev/null; "{self.stub}" "$@" <&-')
        self.hook('pre-push.next', f'#!/bin/sh\n"{self.stub}" "$@" <&-\n', self.own)
        prepush.install(self.ws)
        for r in (self.push(), self.commit_and_push()):
            self.assertEqual((r.returncode, r.stderr), (0, ''))

    def test_a_folder_given_to_one_push_is_named_and_not_the_install(self):
        prepush.install(self.ws)
        other = Path(self.tmp.name) / 'other hooks'
        other.mkdir()
        self.first(f'cat > /dev/null; "{self.stub}" "$@"', other)
        self.unapproved()
        said = self.goes_on(self.push('-c', f'core.hooksPath={other}'))
        self.assertIn('push without the core.hooksPath setting', said[1])
        self.assertNotIn('install', said[1])

    def test_a_folder_the_repository_itself_names_is_unset_first_as_the_message_says(self):
        testenv.sh(self.ws, 'git', 'config', 'core.hooksPath', str(self.shared))
        self.first(f'cat > /dev/null; "{self.stub}" "$@"')
        self.unapproved()
        said = self.goes_on(self.push())[1]
        self.assertIn('unsets any core.hooksPath this repository sets itself', said)
        ran = self.paste(said)
        self.assertNotEqual(ran.returncode, 0)
        self.assertIn('git config --local --unset core.hooksPath and install again', ran.stderr)
        testenv.sh(self.ws, 'git', 'config', '--local', '--unset', 'core.hooksPath')
        self.assertEqual(self.paste(said).returncode, 0)
        self.unapproved()
        self.refuses(self.push())

    def test_it_asks_git_once_and_says_nothing_when_git_fails_or_is_slow(self):
        real = subprocess.run
        linked = Path(self.tmp.name) / 'linked'
        testenv.sh(self.ws, 'git', 'worktree', 'add', '-q', '-b', 'side', str(linked))
        for failure in (None, subprocess.TimeoutExpired('git', 5), OSError('no git')):
            asked = []

            def ran(args, **how):
                asked.append((args, how.get('timeout')))
                if failure:
                    raise failure
                return real(args, **how)
            err = []
            with contextlib.chdir(self.ws), mock.patch.object(os, 'write', lambda fd, text: err.append((fd, text.decode()))), mock.patch.object(sys, 'stdin', io.StringIO('')), \
                    mock.patch.object(prepush, 'then', return_value=0), mock.patch.object(subprocess, 'run', ran):
                self.assertEqual(prepush.main(['run', str(self.ws), 'origin']), 0)
                self.assertEqual((len(asked), [fd for fd, text in err if self.SAID in text]), (1, [] if failure else [2]))
                self.assertLessEqual(asked[0][1], 5)
                err.clear()
                asked.clear()
                prepush.say_unjudged(linked)
            self.assertEqual((len(asked), [fd for fd, text in err if self.SAID in text]), (1, [] if failure else [2]))


if __name__ == '__main__':
    unittest.main()
