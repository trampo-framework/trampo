#!/usr/bin/env python3
"""The evidence rules of a review: a finding that breaks one is dropped in code, so a wrong one never reaches a person."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_check  # noqa: E402
import severity  # noqa: E402

CODE = '\n'.join(f'line {n}' for n in range(1, 61)) + '\n'
DIFF = '--- a/app.py\n+++ b/app.py\n@@ -10,2 +10,3 @@\n context\n+added\n context\n'


def finding(**kw):
    base = {'path': 'app.py', 'line': 11, 'severity': 'MAJOR', 'category': 'correctness', 'title': 'Wrong total',
            'body': 'The total is doubled for a refund.', 'evidence_quote': 'line 11'}
    return {**base, **kw}


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tree = Path(self.tmp.name)
        (self.tree / 'app.py').write_text(CODE)
        (self.tree / 'other.py').write_text(CODE)

    def tearDown(self):
        self.tmp.cleanup()

    def verdict(self, *found, comments=(), cap=12):
        rows, _ = review_check.check({'findings': list(found)}, self.tree, DIFF, comments, cap)
        return [why for _, _, why in rows]

    def test_a_finding_that_meets_every_rule_is_kept(self):
        self.assertEqual(self.verdict(finding()), ['KEEP'])

    def test_the_path_and_the_line_must_exist_at_head(self):
        self.assertIn('not a readable file', self.verdict(finding(path='gone.py'))[0])
        self.assertIn('not a readable file', self.verdict(finding(path='../outside.py'))[0])
        self.assertIn('line is not in the file', self.verdict(finding(line=99, evidence_quote='x'))[0])

    def test_the_quote_must_be_the_text_of_the_cited_line(self):
        self.assertIn('not the text', self.verdict(finding(evidence_quote='line 12'))[0])
        self.assertEqual(self.verdict(finding(evidence_quote='  line   11 '))[0], 'KEEP')

    def test_the_line_must_be_near_a_hunk_unless_it_names_the_other_end(self):
        far = finding(line=50, evidence_quote='line 50')
        self.assertIn('more than 10 lines', self.verdict(far)[0])
        self.assertEqual(self.verdict({**far, 'cross_file': {'path': 'other.py', 'line': 3}})[0], 'KEEP')

    def test_a_cross_file_outside_the_worktree_or_through_a_link_reads_as_a_missing_one(self):
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        secret = Path(out.name) / 'secret.py'
        secret.write_text(CODE)
        (self.tree / 'link.py').symlink_to(secret)
        far = finding(line=50, evidence_quote='line 50')
        missing = self.verdict({**far, 'cross_file': {'path': 'gone.py', 'line': 3}})
        self.assertIn('more than 10 lines', missing[0])
        for named in (os.path.relpath(secret, self.tree), str(secret), 'link.py'):
            self.assertEqual(self.verdict({**far, 'cross_file': {'path': named, 'line': 3}}), missing, named)
        self.assertEqual(self.verdict(finding(path='link.py')), self.verdict(finding(path='gone.py')))

    def test_a_worktree_file_over_the_cap_is_never_read_whole_and_reads_as_a_missing_one(self):
        (self.tree / 'big.py').write_text(CODE)
        with mock.patch.object(review_check, 'FILE_MAX', len(CODE) - 1, create=True):
            self.assertEqual(self.verdict(finding(path='big.py')), self.verdict(finding(path='gone.py')))
            far = finding(line=50, evidence_quote='line 50')
            self.assertEqual(self.verdict({**far, 'cross_file': {'path': 'big.py', 'line': 3}}),
                             self.verdict({**far, 'cross_file': {'path': 'gone.py', 'line': 3}}))

    def test_a_claim_of_absence_carries_the_search_that_proved_it(self):
        self.assertIn('grep_evidence', self.verdict(finding(body='The refund path is never called.'))[0])
        self.assertEqual(self.verdict(finding(body='The refund path is never called.', grep_evidence='grep -rn refund . : no match'))[0], 'KEEP')

    def test_a_nit_is_never_posted_and_a_style_class_is_never_a_real_severity(self):
        self.assertIn('nit, not MAJOR', self.verdict(finding(category='naming'))[0])
        self.assertIn('never posted', self.verdict(finding(severity='NIT', category='naming'))[0])

    def test_a_finding_a_reply_refuted_is_not_raised_again_while_the_line_is_unchanged(self):
        old = [{'refuted': True, 'path': 'app.py', 'line': 11, 'quote': 'line 11'}]
        self.assertIn('refuted', self.verdict(finding(), comments=old)[0])
        changed = [{'refuted': True, 'path': 'app.py', 'line': 11, 'quote': 'line eleven'}]
        self.assertEqual(self.verdict(finding(), comments=changed)[0], 'KEEP')

    def test_only_the_worst_up_to_the_cap_are_posted(self):
        got = self.verdict(finding(severity='MINOR'), finding(severity='BLOCKER'), finding(severity='MAJOR'), cap=2)
        self.assertEqual(got, ['over the cap', 'KEEP', 'KEEP'])


    def test_a_security_finding_is_posted_over_the_cap_and_never_traded_for_time(self):
        got = self.verdict(finding(severity='BLOCKER'), finding(severity='MINOR', category='security'), finding(severity='MAJOR'), cap=1)
        self.assertEqual(got, ['KEEP', 'KEEP', 'over the cap'])

    def test_a_label_mapped_to_nothing_ranks_critical_and_is_kept_for_a_person_never_dropped(self):
        unranked = set()
        rows, _ = review_check.check({'findings': [finding(severity='MAJOR'), finding(severity='SEV-9')]}, self.tree, DIFF,
                                     cap=1, unranked=unranked)
        self.assertEqual([why for _, _, why in rows], ['over the cap', 'KEEP'])
        self.assertEqual(unranked, {'sev-9'})

    def test_the_command_names_each_label_mapped_to_nothing_once(self):
        import contextlib, io, json
        (self.tree / 'f.json').write_text(json.dumps({'findings': [finding(severity='SEV-9'),
                                                                   finding(severity='sev-9', line=12, evidence_quote='line 12')]}))
        (self.tree / 'd.patch').write_text(DIFF)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = review_check.main([str(self.tree / 'f.json'), '--worktree', str(self.tree), '--diff', str(self.tree / 'd.patch')])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().count('maps to no rank'), 1, out.getvalue())
        self.assertIn('"sev-9" maps to no rank, so it ranked critical', out.getvalue())

    def test_a_teams_own_label_ranks_as_the_team_mapped_it_and_the_review_labels_as_shipped(self):
        ws = Path(self.tmp.name) / 'ws'
        ws.mkdir()
        (ws / 'workspace.yaml').write_text('severity:\n  P1: critical\n  MAJOR: low\n')
        rows, _ = review_check.check({'findings': [finding(severity='MINOR'), finding(severity='MAJOR'), finding(severity='P1')]},
                                     self.tree, DIFF, cap=2, table=severity.table(ws, review_check.CODE))
        self.assertEqual([why for _, _, why in rows], ['over the cap', 'KEEP', 'KEEP'])

    def test_at_equal_rank_a_security_finding_takes_its_place_under_the_cap_first(self):
        got = self.verdict(finding(severity='MAJOR'), finding(severity='MAJOR', category='security'), cap=1)
        self.assertEqual(got, ['over the cap', 'KEEP'])

    def test_a_duplicate_of_an_open_finding_is_dropped(self):
        open_one = [{'open': True, 'path': 'app.py', 'line': 13, 'category': 'correctness'}]
        self.assertIn('duplicates an open finding', self.verdict(finding(), comments=open_one)[0])
        self.assertEqual(self.verdict(finding(category='data-loss'), comments=open_one)[0], 'KEEP')
        far = [{'open': True, 'path': 'app.py', 'line': 15, 'category': 'correctness'}]
        self.assertEqual(self.verdict(finding(), comments=far)[0], 'KEEP')

    def test_a_security_finding_is_never_dropped_as_refuted_or_as_a_repeat_and_still_meets_the_evidence_rules(self):
        refuted = [{'refuted': True, 'path': 'app.py', 'line': 11, 'quote': 'line 11'}]
        open_one = [{'open': True, 'path': 'app.py', 'line': 11, 'category': 'security'}]
        self.assertEqual(self.verdict(finding(category='security'), comments=refuted), ['KEEP'])
        self.assertEqual(self.verdict(finding(category='security'), comments=open_one), ['KEEP'])
        self.assertIn('not the text', self.verdict(finding(category='security', evidence_quote='line 12'), comments=refuted)[0])

    def test_a_suppression_drops_or_downgrades_a_class_but_never_a_security_finding(self):
        rules = review_check.suppressions(SUPPRESSIONS)
        self.assertEqual([r['id'] for r in rules], ['S1', 'S2'])
        rows, post = review_check.check({'findings': [finding(title='Lockfile names an unreleased version', path='app.py'),
                                                      finding(title='Handler not wired yet'),
                                                      finding(title='Token not wired to the check', category='security', severity='BLOCKER')]},
                                        self.tree, DIFF, (), 12, rules)
        self.assertIn('suppressed by S1', rows[0][2])
        self.assertEqual((rows[1][2], rows[1][1]['severity']), ('KEEP', 'MINOR'))
        self.assertEqual((rows[2][2], rows[2][1]['severity']), ('KEEP', 'BLOCKER'))


def touching(path, line='x = 1'):
    return f'--- a/{path}\n+++ b/{path}\n@@ -1,1 +1,2 @@\n context\n+{line}\n'


class SecurityPass(unittest.TestCase):
    """A change that touches a risky area gets the security section of the brief; a secret in it is named, never shown."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        (self.ws / 'workspace.yaml').write_text('storage: git\n')

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_change_touching_each_marked_area_gets_the_security_section_and_one_touching_none_does_not(self):
        marks = review_check.marks(self.ws)
        by_path = {'sign-in and sessions': touching('web/login_view.py'),
                   'access checks': touching('api/views.py', 'if not user.hasPermission(item):'),
                   'money': touching('billing/invoice.py'),
                   'personal data': touching('model.py', 'phone_number = field()'),
                   'input handling': touching('report.py', 'cursor.execute(text)'),
                   review_check.DEPENDENCIES: touching('frontend/package-lock.json', '"version": "2.0.1",')}
        self.assertEqual(sorted(by_path), sorted(marks))
        for area, diff in by_path.items():
            with self.subTest(area):
                self.assertEqual(list(review_check.marked(diff, marks)), [area])
                section = review_check.security_section(diff, marks)
                self.assertIn('## Security pass', section)
                self.assertIn(area, section)
        self.assertEqual(review_check.marked(DIFF, marks), {})
        self.assertEqual(review_check.security_section(DIFF, marks), '')
        self.assertEqual(review_check.marked(touching('docs/author.md', 'The retrieval of footprints'), marks), {})
        self.assertIn('web/login_view.py', review_check.security_section(by_path['sign-in and sessions'], marks))
        self.assertIn('entry point', review_check.security_section(by_path['sign-in and sessions'], marks))
        self.assertIn('never the value', review_check.security_section(by_path['money'], marks))

    def test_a_team_extends_the_marks_in_its_workspace_and_never_loses_the_shipped_ones(self):
        (self.ws / 'workspace.yaml').write_text('storage: git\nsecurity_marks:\n  money:\n    - tally\n  tenancy:\n    - lease\n'
                                                '  dependency manifests:\n    - deps.edn\n')
        marks = review_check.marks(self.ws)
        self.assertEqual(list(review_check.marked(touching('tally.py'), marks)), ['money'])
        self.assertEqual(list(review_check.marked(touching('app.py', 'leaseEnd = when'), marks)), ['tenancy'])
        self.assertEqual(list(review_check.marked(touching('svc/deps.edn'), marks)), [review_check.DEPENDENCIES])
        self.assertEqual(list(review_check.marked(touching('billing/invoice.py'), marks)), ['money'])
        self.assertEqual(review_check.marked(touching('svc/deps.edn'), review_check.marks(None)), {})

    def test_the_command_prints_the_section_for_a_marked_diff_and_nothing_for_another(self):
        import contextlib, io
        diff = self.ws / 'd.patch'
        diff.write_text(touching('auth/session.py'))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(review_check.main(['--security', str(diff)]), 0)
        self.assertIn('## Security pass', out.getvalue())
        diff.write_text(DIFF)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(review_check.main(['--security', str(diff)]), 0)
        self.assertEqual(out.getvalue().strip(), '')

    def test_a_secret_in_a_diff_is_found_by_its_variable_name_and_a_reference_to_one_is_not(self):
        password, key = 'hunter2-' + 'Zq81', 's3cr3t' + 'V4lu3K3yAbCdEf'
        diff = ('--- a/settings.py\n+++ b/settings.py\n@@ -3,1 +3,6 @@\n context\n'
                f'+DB_PASSWORD = "{password}"\n+apiKey: {key}\n+token = os.environ["TOKEN"]\n'
                '+password_field = "password_input"\n+SECRET = "${VAULT_SECRET}"\n')
        self.assertEqual(review_check.secrets(diff), [('settings.py', 4, 'DB_PASSWORD', password),
                                                      ('settings.py', 5, 'apiKey', key)])
        self.assertEqual(review_check.hidden(f'x {password} y', [password]), 'x [secret left out] y')

    def test_each_file_given_for_tracing_is_traced_or_the_pass_says_why_not(self):
        areas = {'money': ['billing/invoice.py', 'pay.py'], review_check.DEPENDENCIES: ['package.json']}
        self.assertEqual(review_check.untraced({'traced': ['billing/invoice.py', 'pay.py']}, areas), [])
        self.assertEqual(review_check.untraced(None, areas), ['the worker reported no security pass'])
        why = review_check.untraced({'traced': ['billing/invoice.py'], 'untraced': [{'path': 'pay.py', 'why': 'generated code'}]}, areas)
        self.assertEqual(why, ['pay.py could not be traced (generated code)'])
        self.assertEqual(review_check.untraced({'traced': []}, {'money': ['pay.py']}), ['pay.py was not traced'])
        self.assertEqual(review_check.untraced(None, {review_check.DEPENDENCIES: ['package.json']}), [])


SUPPRESSIONS = """# Suppressions

| id | action | category | path | title | reason |
| --- | --- | --- | --- | --- | --- |
| S1 | suppress | correctness | *.py | unreleased\\|nonexistent | rejected every time it was raised |
| S2 | downgrade:MINOR | * | * | not wired | staged work is normal |
"""

if __name__ == '__main__':
    unittest.main()
