#!/usr/bin/env python3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import prepush  # noqa: E402

RES = 'memory/ids.md'
KNOWN = 'memory/shared/known-issues.md'
INDEX = 'incidents/index.md'
DECISIONS = 'incidents/decisions.md'
HEAD = '# Reservations\n\n'
INDEX_HEAD = '# Incidents\n\n| Date | Incident | Severity | Status |\n| --- | --- | --- | --- |\n'
DECISIONS_HEAD = '# Decisions\n\n| Date | Triage | Prior art | Found before investigating | Outcome | Cost |\n| --- | --- | --- | --- | --- | --- |\n'
PAD = ' ' * 12
REAL_PUSH = {'test_a_reserved_id_and_its_entry_push'}
SAYS_NO = 'import sys\nprint("the shared copy says no")\nsys.exit(3)\n'
SAYS_YES = 'import sys\nsys.exit(0)\n'


def line(n, when='2026-12-15T01:02:03Z', who='Robin Vale', title='the export fails', prefix='issue'):
    return f'{prefix}-{n} | {when} | {who} | {title}\n'


def entry(n, prefix='issue'):
    return f'## {prefix}-{n}: the export fails (2026-12-15, s1)\nStatus: for review\n\n'


def row(day='2026-12-15T09:30Z', name='export down', extra='| S3 | closed |'):
    return f'| {day} | {name} {extra}\n'


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        self.origin = Path(self.tmp.name) / 'origin.git'
        testenv.sh(self.tmp.name, 'git', 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(self.origin))
        self.write(RES, HEAD)
        self.write(KNOWN, '# Known issues\n\n')
        self.write(INDEX, INDEX_HEAD)
        self.write(DECISIONS, DECISIONS_HEAD)
        self.commit('workspace', '.')
        prepush.install(self.ws)
        self.accepted()
        self.clone = Path(self.tmp.name) / 'clone'
        testenv.sh(self.tmp.name, 'git', 'clone', '-q', str(self.origin), str(self.clone))
        testenv.sh(self.clone, 'git', 'config', 'user.name', 'Sam Ortiz')
        testenv.sh(self.clone, 'git', 'config', 'user.email', 'sam@example.invalid')

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text, add=False, where=None):
        f = (where or self.ws) / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        old = f.read_text() if add and f.exists() else ''
        f.write_text(old + text)

    def commit(self, message, *rels):
        testenv.sh(self.ws, 'git', 'add', *rels)
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', message)

    def push(self):
        if self._testMethodName in REAL_PUSH:
            return subprocess.run(['git', '-C', str(self.ws), 'push', '-q', 'origin', 'main'], capture_output=True, text=True)
        return testenv.pushed(self.ws, self.origin)

    def land(self, rel, text, add=True):
        # the clone has no hook, so what the push check would refuse lands
        testenv.sh(self.clone, 'git', 'pull', '-q', '--no-rebase', 'origin', 'main')
        self.write(rel, text, add=add, where=self.clone)
        testenv.sh(self.clone, 'git', 'add', rel)
        testenv.sh(self.clone, 'git', 'commit', '-q', '-m', f'change {rel}')
        testenv.sh(self.clone, 'git', 'push', '-q', 'origin', 'main')
        testenv.sh(self.ws, 'git', 'fetch', '-q', 'origin')
        self.reset()

    def add(self, rel, text):
        self.write(rel, text, add=True)
        self.commit(f'change {rel}', rel)

    def reset(self):
        testenv.sh(self.ws, 'git', 'reset', '-q', '--hard', 'origin/main')

    def refused(self, *words):
        r = self.push()
        self.assertNotEqual(r.returncode, 0, r.stderr)
        for w in words:
            self.assertIn(w, r.stderr)
        return r

    def accepted(self):
        r = self.push()
        self.assertEqual(r.returncode, 0, r.stderr)


class Ids(Case):
    def test_a_reserved_id_and_its_entry_push(self):
        self.add(RES, line(1))
        self.accepted()
        self.add(KNOWN, entry(1))
        self.accepted()

    def test_an_entry_with_a_hand_made_id_is_refused(self):
        self.add(KNOWN, entry(1))
        self.refused('issue-1 has no reservation', 'ids.py reserve issue')

    def test_an_entry_id_is_judged_against_the_reservations_of_the_tree_the_push_lands_on(self):
        self.add(RES, line(1))
        self.accepted()
        self.add(KNOWN, entry(2))
        self.refused('issue-2 has no reservation')

    def test_a_second_entry_for_one_id_is_refused(self):
        self.add(RES, line(1))
        self.add(KNOWN, entry(1))
        self.accepted()
        self.add(KNOWN, entry(1))
        self.refused('issue-1 opens a second entry')

    def test_two_entries_for_one_id_in_one_push_are_refused(self):
        self.add(RES, line(1))
        self.add(KNOWN, entry(1) + entry(1))
        self.refused('issue-1 opens a second entry')


class Ids2(Case):
    def test_an_id_reserved_twice_is_refused(self):
        self.add(RES, line(1))
        self.accepted()
        self.add(RES, line(1, when='2026-12-15T02:00:00Z', who='Sam Ortiz'))
        self.refused('issue-1 is reserved twice')

    def test_an_id_reserved_twice_in_one_push_is_refused(self):
        self.add(RES, line(1) + line(1, who='Sam Ortiz'))
        self.refused('issue-1 is reserved twice')

    def test_a_malformed_reservation_line_is_refused(self):
        self.add(RES, 'issue-1 reserved on monday\n')
        self.refused('is not a reservation line', 'issue-<number> | <UTC time')

    def test_a_reservation_with_a_local_time_is_malformed(self):
        self.add(RES, line(1, when='2026-12-15 09:30'))
        self.refused('is not a reservation line')

    def test_a_leading_zero_id_is_refused_in_both_files(self):
        self.add(RES, line('007'))
        self.refused('issue-007 has a leading zero')
        self.reset()
        self.add(RES, line(7))
        self.accepted()
        self.add(KNOWN, entry('007'))
        self.refused('issue-007 has a leading zero')


class Ids3(Case):
    def test_a_title_with_the_separator_is_refused(self):
        self.add(RES, line(1, title='a | b'))
        self.refused('holds the separator "|" or a control character')

    def test_a_title_with_a_control_character_is_refused(self):
        self.add(RES, line(1, title='a\tb'))
        self.refused('holds the separator "|" or a control character')

    def test_a_duplicate_already_on_the_shared_branch_is_not_blamed_on_a_later_push(self):
        self.land(RES, line(1) + line(1, who='Sam Ortiz'))
        self.add(RES, line(2))
        self.accepted()

    def test_another_prefix_reserves_and_is_judged_the_same_way(self):
        self.add(RES, line(1, prefix='note') + line(1))
        self.accepted()
        self.add(RES, line(1, prefix='note'))
        self.refused('note-1 is reserved twice')


class Rows(Case):
    def test_a_timed_row_pushes(self):
        self.add(INDEX, row())
        self.accepted()

    def test_a_row_that_repeats_an_existing_row_is_refused(self):
        self.add(INDEX, row())
        self.accepted()
        self.add(INDEX, row())
        self.refused('repeats a row already in the file', 'one triage is one row')

    def test_a_duplicate_inside_one_push_is_refused(self):
        self.add(INDEX, row() + row())
        self.refused('repeats a row already in the file')

    def test_two_triages_on_one_day_are_two_rows(self):
        self.add(INDEX, row('2026-12-15T09:30Z'))
        self.add(INDEX, row('2026-12-15T14:05Z'))
        self.accepted()

    def test_a_row_without_a_time_is_refused(self):
        self.add(INDEX, row('2026-12-15'))
        self.refused('carries no time', 'YYYY-MM-DDTHH:MMZ')


class Rows2(Case):
    def test_a_local_time_or_a_second_is_not_the_format(self):
        for cell in ('2026-12-15 09:30', '2026-12-15T09:30', '2026-12-15T09:30:10Z', '2026-12-15T25:30Z'):
            self.add(INDEX, row(cell))
            self.refused('carries no time')
            self.reset()

    def test_a_row_the_file_already_holds_without_a_time_stays_valid(self):
        self.land(INDEX, row('2026-11-02'))
        self.add(INDEX, row('2026-12-15T09:30Z'))
        self.accepted()

    def test_an_old_untimed_row_that_is_repeated_is_refused_as_a_duplicate_and_for_its_time(self):
        self.land(INDEX, row('2026-11-02'))
        self.add(INDEX, row('2026-11-02'))
        self.refused('repeats a row already in the file', 'carries no time')

    def test_a_re_aligned_table_is_refused(self):
        self.add(INDEX, row())
        self.accepted()
        self.write(INDEX, INDEX_HEAD + row().replace('export down', 'export down' + PAD))
        self.commit('format', INDEX)
        self.refused('a run of 10 or more spaces', 'formatter')

    def test_old_rows_with_padding_are_not_judged_when_a_push_leaves_them_alone(self):
        self.land(INDEX, row().replace('export down', 'export down' + PAD))
        self.add(INDEX, row('2026-12-16T09:30Z'))
        self.accepted()


class Rows3(Case):
    def test_the_decisions_file_gets_the_duplicate_and_padding_rules(self):
        d = '| 2026-12-15 | export down | none | no | NEW | 20 |\n'
        self.add(DECISIONS, d)
        self.accepted()
        self.add(DECISIONS, d)
        self.refused('decisions.md', 'repeats a row already in the file')
        self.reset()
        self.add(DECISIONS, d.replace('export down', 'export down' + PAD).replace('2026-12-15', '2026-12-16'))
        self.refused('decisions.md', 'a run of 10 or more spaces')

    def test_the_decisions_file_asks_no_time_in_its_date_cell(self):
        self.add(DECISIONS, '| 2026-12-15 | export down | none | no | NEW | 20 |\n')
        self.accepted()

    def test_an_unreadable_diff_refuses_the_push_and_says_why(self):
        self.write('.gitattributes', f'{INDEX} -diff\n')
        self.commit('attributes', '.gitattributes')
        self.add(INDEX, row())
        self.refused('could not be read', 'a check that cannot tell does not let it through')


class FromTheSharedBranch(Case):
    def shared(self, source):
        self.land('.trampo/records_check.py', source, add=False)

    def test_the_check_is_the_copy_on_the_shared_branch(self):
        self.shared(SAYS_NO)
        self.add(KNOWN, '# a note\n')
        self.refused('the shared copy says no')

    def test_a_copy_in_the_checkout_or_in_the_push_does_not_replace_it(self):
        self.shared(SAYS_NO)
        self.write('.trampo/records_check.py', SAYS_YES)
        self.commit('a fix that waves everything through', '.trampo/records_check.py')
        self.refused('the shared copy says no')

    def test_a_fix_on_the_shared_branch_reaches_a_checkout_that_it_was_blocking(self):
        self.shared(SAYS_NO)
        self.add(KNOWN, '# a note\n')
        self.refused('the shared copy says no')
        self.land('.trampo/records_check.py', SAYS_YES, add=False)
        testenv.sh(self.ws, 'git', 'pull', '-q', '--no-rebase', '--no-edit', 'origin', 'main')
        self.accepted()

    def test_a_shared_branch_with_no_copy_uses_the_one_that_ships_with_the_core(self):
        self.add(INDEX, row('2026-12-15'))
        self.refused('carries no time')

    def test_a_check_that_fails_to_run_refuses_the_push(self):
        self.shared('raise SystemExit("boom")\n')
        self.add(KNOWN, '# a note\n')
        self.refused('could not tell', 'boom')


if __name__ == '__main__':
    unittest.main()
