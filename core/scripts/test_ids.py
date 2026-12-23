#!/usr/bin/env python3
"""ids.py reserve: an id is reserved on the team branch before its entry is written, and never repeats."""
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import ids  # noqa: E402
import prepush  # noqa: E402
import agent  # noqa: E402

RES = 'memory/ids.md'
KNOWN = 'memory/shared/known-issues.md'


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.origin = Path(self.tmp.name) / 'origin.git'
        testenv.sh(self.tmp.name, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        self.ws = self.checkout('ws', 'Robin Vale')
        (self.ws / 'memory' / 'shared').mkdir(parents=True)
        (self.ws / KNOWN).write_text('# Known issues\n\n')
        testenv.sh(self.ws, 'git', 'add', '.')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'workspace')
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'main')

    def tearDown(self):
        self.tmp.cleanup()

    def checkout(self, name, who):
        if name == 'ws':
            ws = testenv.workspace(Path(self.tmp.name) / name, who=who)
            testenv.sh(ws, 'git', 'remote', 'add', 'origin', str(self.origin))
            return ws
        testenv.sh(self.tmp.name, 'git', 'clone', '-q', str(self.origin), str(Path(self.tmp.name) / name))
        ws = Path(self.tmp.name) / name
        testenv.sh(ws, 'git', 'config', 'user.name', who)
        testenv.sh(ws, 'git', 'config', 'user.email', 'x@example.invalid')
        return ws

    def shared(self, rel):
        r = subprocess.run(['git', '-C', str(self.origin), 'show', f'main:{rel}'], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else ''

    def tip(self):
        return testenv.sh(self.origin, 'git', 'rev-parse', 'main')


class Reserve(Case):
    def test_the_reservation_is_on_the_team_branch_when_the_id_comes_back(self):
        got = ids.reserve(self.ws, 'issue', 'the export fails')
        self.assertEqual(got, 'issue-1')
        line = self.shared(RES).strip().splitlines()[-1]
        id_, when, who, title = line.split(' | ')
        self.assertEqual((id_, who, title), ('issue-1', 'Robin Vale', 'the export fails'))
        self.assertRegex(when, r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')

    def test_the_next_reservation_is_the_next_number(self):
        self.assertEqual(ids.reserve(self.ws, 'issue', 'one'), 'issue-1')
        self.assertEqual(ids.reserve(self.ws, 'issue', 'two'), 'issue-2')

    def test_an_entry_in_the_register_takes_its_id_too(self):
        other = self.checkout('other', 'Sam Ortiz')
        (other / KNOWN).write_text('# Known issues\n\n## issue-4: an old entry (2026-01-01, s1)\n')
        testenv.sh(other, 'git', 'commit', '-q', '-am', 'an entry from before reservations')
        testenv.sh(other, 'git', 'push', '-q', 'origin', 'main')
        self.assertEqual(ids.reserve(self.ws, 'issue', 'new'), 'issue-5')

    def test_the_template_in_the_register_is_not_an_entry(self):
        (self.ws / KNOWN).write_text('# Known issues\n\n    ## issue-9: <the failure, in one line> (<date>, <session>)\n')
        self.assertEqual(ids.reserve(self.ws, 'issue', 'first'), 'issue-1')

    def test_a_reservation_taken_by_another_checkout_is_seen(self):
        other = self.checkout('other', 'Sam Ortiz')
        self.assertEqual(ids.reserve(other, 'issue', 'theirs'), 'issue-1')
        self.assertEqual(ids.reserve(self.ws, 'issue', 'mine'), 'issue-2')
        self.assertIn('| Sam Ortiz | theirs', self.shared(RES))

    def test_a_prefix_numbers_on_its_own(self):
        self.assertEqual(ids.reserve(self.ws, 'issue', 'one'), 'issue-1')
        self.assertEqual(ids.reserve(self.ws, 'note', 'one'), 'note-1')

    def test_the_checkout_and_its_branch_are_left_as_they_were(self):
        head = testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD')
        ids.reserve(self.ws, 'issue', 'one')
        self.assertEqual(testenv.sh(self.ws, 'git', 'rev-parse', 'HEAD'), head)
        self.assertEqual(testenv.sh(self.ws, 'git', 'status', '--porcelain'), '')

    def test_two_reservations_at_once_get_two_ids(self):
        others = [self.checkout(f'c{i}', f'Person {i}') for i in range(4)]
        got, errors = [], []
        start = threading.Barrier(len(others))

        def go(ws):
            try:
                start.wait()
                got.append(ids.reserve(ws, 'issue', 'at once'))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=go, args=(w,)) for w in others]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(sorted(got), ['issue-1', 'issue-2', 'issue-3', 'issue-4'])
        self.assertEqual(len([l for l in self.shared(RES).splitlines() if l.startswith('issue-')]), 4)


class Races(Case):
    def test_a_lost_race_is_retried_and_takes_the_next_id(self):
        other = self.checkout('other', 'Sam Ortiz')
        real, calls = ids.push, []

        def racing(ws, commit, branch):
            if ws != self.ws:
                return real(ws, commit, branch)
            calls.append(commit)
            if len(calls) == 1:
                ids.reserve(other, 'issue', 'won the race')
            return real(ws, commit, branch)

        with mock.patch.object(ids, 'push', racing):
            self.assertEqual(ids.reserve(self.ws, 'issue', 'lost the race'), 'issue-2')
        self.assertEqual(len(calls), 2)

    def test_a_real_refusal_is_reported_once_and_never_retried(self):
        hook = self.origin / 'hooks' / 'pre-receive'
        hook.write_text('#!/bin/sh\necho "no reservations today" >&2\nexit 1\n')
        hook.chmod(0o755)
        before, calls, real = self.tip(), [], ids.push

        def counting(*a):
            calls.append(a)
            return real(*a)

        with mock.patch.object(ids, 'push', counting):
            with self.assertRaises(ids.Refused) as e:
                ids.reserve(self.ws, 'issue', 'refused')
        self.assertEqual(len(calls), 1)
        self.assertIn('no reservations today', str(e.exception))
        self.assertEqual(self.tip(), before)

    def test_it_gives_up_after_five_lost_races(self):
        with mock.patch.object(ids, 'push', return_value=(False, 'rejected')) as p:
            with mock.patch.object(ids, 'moved', return_value=True):
                with self.assertRaises(ids.Refused) as e:
                    ids.reserve(self.ws, 'issue', 'busy')
        self.assertEqual(p.call_count, 5)
        self.assertIn('5 times', str(e.exception))


class Refusals(Case):
    def refuse(self, title, *words, prefix='issue'):
        before = self.tip()
        with self.assertRaises(ids.Refused) as e:
            ids.reserve(self.ws, prefix, title)
        for w in words:
            self.assertIn(w, str(e.exception))
        self.assertEqual(self.tip(), before)

    def test_a_title_with_a_control_character(self):
        self.refuse('a\tb', 'control character')
        self.refuse('a\nb', 'control character')

    def test_a_title_with_the_separator(self):
        self.refuse('a | b', 'separator')

    def test_a_title_with_personal_data(self):
        self.refuse('mail robin.vale@example.com about it', 'an email address')

    def test_a_title_with_an_item_id_names_the_id(self):
        self.refuse('the export of A1-12 fails', 'an item id (A1-12)')

    def test_a_title_with_a_standard_in_the_shape_of_an_id_is_taken(self):
        self.assertEqual(ids.reserve(self.ws, 'issue', 'the export is not UTF-8'), 'issue-1')

    def test_a_long_number_behind_capitals_is_not_named(self):
        for title, number in (('call TEL-07123456789', '07123456789'), ('the row of SSN-123456789', '123456789')):
            with self.assertRaises(ids.Refused) as e:
                ids.reserve(self.ws, 'issue', title)
            self.assertIn('an item id', str(e.exception))
            self.assertNotIn(number, str(e.exception))
        self.refuse('A1-123456 fails', 'an item id (A1-123456)')

    def test_what_the_mask_found_is_never_printed_but_for_an_item_id(self):
        for title, secret in (('mail A1-12@example.com about C3-3', 'A1-12'), ('password: A1-12', 'A1-12'), ('call +61 400 000 111', '400'),
                              ('see /Users/robin/notes', 'robin')):
            with self.assertRaises(ids.Refused) as e:
                ids.reserve(self.ws, 'issue', title)
            self.assertNotIn(secret, str(e.exception), title)

    def test_an_empty_title(self):
        self.refuse('  ', 'needs a title')

    def test_a_prefix_that_is_not_a_plain_word(self):
        self.refuse('x', 'prefix', prefix='Issue')
        self.refuse('x', 'prefix', prefix='a-b')

    def test_a_name_with_the_separator(self):
        testenv.sh(self.ws, 'git', 'config', 'user.name', 'A | B')
        self.refuse('x', 'separator')


class Folders(Case):
    def test_a_workspace_without_a_remote_reserves_with_an_exclusive_file_create(self):
        solo = testenv.workspace(Path(self.tmp.name) / 'solo')
        self.assertEqual(ids.reserve(solo, 'issue', 'one'), 'issue-1')
        self.assertEqual(ids.reserve(solo, 'issue', 'two'), 'issue-2')
        self.assertIn('issue-1 | ', (solo / 'memory' / 'reservations' / 'issue-1.txt').read_text())

    def test_a_shared_folder_reserves_with_an_exclusive_file_create(self):
        files = testenv.workspace(Path(self.tmp.name) / 'files', storage='files')
        self.assertEqual(ids.reserve(files, 'issue', 'one'), 'issue-1')
        self.assertEqual(ids.reserve(files, 'issue', 'two'), 'issue-2')

    def test_a_file_made_between_the_read_and_the_create_is_never_overwritten(self):
        files = testenv.workspace(Path(self.tmp.name) / 'files', storage='files')
        real, once = ids.taken_numbers, []

        def stale(ws, prefix):
            found = real(ws, prefix)
            if not once:
                once.append(1)
                d = Path(ws) / 'memory' / 'reservations'
                d.mkdir(parents=True, exist_ok=True)
                (d / 'issue-1.txt').write_text('issue-1 | 2026-12-15T00:00:00Z | Sam Ortiz | theirs\n')
            return found

        with mock.patch.object(ids, 'taken_numbers', stale):
            self.assertEqual(ids.reserve(files, 'issue', 'mine'), 'issue-2')
        self.assertIn('theirs', (files / 'memory' / 'reservations' / 'issue-1.txt').read_text())

    def test_entries_in_the_register_are_counted_in_a_folder_too(self):
        files = testenv.workspace(Path(self.tmp.name) / 'files', storage='files')
        (files / 'memory' / 'shared').mkdir(parents=True)
        (files / KNOWN).write_text('## issue-9: old (2026-01-01, s1)\n')
        self.assertEqual(ids.reserve(files, 'issue', 'new'), 'issue-10')


class Command(Case):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(HERE / 'ids.py'), *args], cwd=self.ws, capture_output=True, text=True)

    def test_reserve_prints_the_id(self):
        r = self.run_cli('reserve', 'issue', 'the export fails')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'issue-1'), r.stderr)

    def test_a_refusal_exits_1_with_the_reason(self):
        r = self.run_cli('reserve', 'issue', 'a | b')
        self.assertEqual(r.returncode, 1)
        self.assertIn('separator', r.stderr)

    def test_no_workspace_is_a_refusal(self):
        r = subprocess.run([sys.executable, '-B', str(HERE / 'ids.py'), 'reserve', 'issue', 'x'], cwd=self.tmp.name,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn('workspace', r.stderr)


class Agents(Case):
    def test_an_entry_an_agent_writes_takes_a_reserved_id(self):
        agent.known_issue(self.ws, 'card-agent', 'card', 1_800_000_000, 'deps:stale', 'The list | is stale', 'a file', 'cat list', 'wait')
        self.assertIn('issue-1 | ', self.shared(RES))
        self.assertRegex(self.shared(RES), r'issue-1 \| \S+ \| Robin Vale \| The list +is stale\n')
        self.assertIn('## issue-1: The list | is stale', (self.ws / KNOWN).read_text())
        agent.known_issue(self.ws, 'card-agent', 'card', 1_800_000_000, 'deps:other', 'Another', 'a file', 'cat list', 'wait')
        self.assertIn('## issue-2: Another', (self.ws / KNOWN).read_text())


class TheCheckAcceptsWhatTheScriptWrites(Case):
    def test_a_reservation_and_its_entry_pass_the_hook(self):
        prepush.install(self.ws)
        got = ids.reserve(self.ws, 'issue', 'the export fails')
        testenv.sh(self.ws, 'git', 'pull', '-q', '--no-rebase', 'origin', 'main')
        (self.ws / KNOWN).write_text(f'# Known issues\n\n## {got}: the export fails (2026-12-15, s1)\n')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-am', 'the entry')
        r = subprocess.run(['git', '-C', str(self.ws), 'push', '-q', 'origin', 'main'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
