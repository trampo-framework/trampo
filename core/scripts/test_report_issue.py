#!/usr/bin/env python3
import contextlib
import io
import os
import platform
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import mask  # noqa: E402
import report_issue  # noqa: E402

ROOT = HERE.parent.parent
TEMPLATE = ROOT / '.github' / 'ISSUE_TEMPLATE' / 'problem.md'
SECRET = 'ghp_' + 'aB3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF3hJ6'
KEY_VALUE = 'password=hunter2hunter2'
REMOTE = 'https://git.acme-corp.example/acme/ledger.git'
SCP_REMOTE = 'git@code.acme-corp.example:acme/ledger.git'
EMAIL = 'jo.doe@acme-corp.example'
ITEM = 'ACME' + '-1234'


def headings(text):
    return re.findall(r'(?m)^#{1,3} .+$', text.split('---', 2)[2] if text.startswith('---') else text)


def tree(root):
    return {p.relative_to(root).as_posix() for p in Path(root).rglob('*') if '.git' not in p.relative_to(root).parts}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / 'home' / 'jodoe'
        self.home.mkdir(parents=True)
        self.env = mock.patch.dict(os.environ, {'HOME': str(self.home)})
        self.env.start()
        self.ws = testenv.workspace(
            Path(self.tmp.name) / 'ws-northwind', who='Sam Ortiz',
            extra='team: Northwind Labs\nrepositories:\n  - /work/payments-service\n  - ' + SCP_REMOTE + '\n')
        (self.ws / 'workspace.yaml').write_text(
            (self.ws / 'workspace.yaml').read_text().replace('  - Robin Vale\n', '  - Robin Vale\n  - Sam Ortiz\n'))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', REMOTE)
        for rel, text in (('memory.md', '# Memory\n\n| File | Subject | Read trigger |\n|---|---|---|\n'
                                        '| `memory/shared/shared.md` | Shared facts | Before any work |\n'),
                          ('memory/shared/shared.md', '# Shared\n')):
            (self.ws / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.ws / rel).write_text(text)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def report(self, note='running setup', **kw):
        return report_issue.write(self.ws, note, **kw).read_text()


class Writes(Case):
    def test_a_report_holds_the_version_platform_step_error_doctor_output_and_note(self):
        text = self.report('setting up a worker', step='worker start', error='the worker did not start (no port)')
        self.assertIn(testenv.VERSION, text)
        self.assertIn(platform.system(), text)
        self.assertIn('setting up a worker', text)
        self.assertIn('worker start', text)
        self.assertIn('the worker did not start (no port)', text)
        self.assertRegex(text, r'\d+ failures, \d+ warnings')

    def test_the_file_is_reports_issue_date_and_a_second_one_never_overwrites_the_first(self):
        first = report_issue.write(self.ws, 'one')
        second = report_issue.write(self.ws, 'two')
        self.assertEqual(first.parent, self.ws / 'reports')
        self.assertRegex(first.name, r'^issue-\d{4}-\d{2}-\d{2}\.md$')
        self.assertNotEqual(first, second)
        self.assertIn('one', first.read_text())

    def test_the_command_prints_the_path_and_that_nothing_was_sent(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(report_issue.main([str(self.ws), '--note', 'first run']), 0)
        shown = out.getvalue()
        self.assertIn(str(next((self.ws / 'reports').glob('issue-*.md'))), shown)
        self.assertIn('Read it before you post it. Nothing has been sent.', shown)

    def test_a_doctor_fault_is_the_step_that_failed(self):
        (self.ws / 'workspace.yaml').write_text('storage: tape\ncore_version: 0.0.1\n')
        text = self.report()
        self.assertIn('The health check fails', text)
        self.assertNotIn('No failed step on record.', text)

    def test_a_block_nobody_cleared_is_the_step_that_failed(self):
        import event
        event.emit(self.ws, event.emit_args(sid='s1', kind='adhoc', ev='start', subject='setup'))
        event.emit(self.ws, event.emit_args(sid='s1', kind='adhoc', ev='block', cause='tooling', note='the build step broke'))
        text = self.report()
        self.assertIn('waiting on a person', text)
        self.assertIn('tooling', text)
        self.assertNotIn('No failed step on record.', text)

    def test_with_no_failure_it_says_so_and_keeps_the_rest(self):
        (self.ws / 'workspace.yaml').write_text(f'storage: git\ncore_version: {testenv.VERSION}\napprovers:\n  - Robin Vale\n')
        text = self.report('just checking')
        self.assertIn('No failed step on record.', text)
        self.assertIn(testenv.VERSION, text)
        self.assertIn(platform.system(), text)
        self.assertIn('0 failures', text)
        self.assertIn('just checking', text)

    def test_the_command_writes_only_inside_reports(self):
        before = tree(self.ws)
        path = report_issue.write(self.ws, 'x', error='boom')
        added = tree(self.ws) - before
        self.assertEqual(added, {'reports', f'reports/{path.name}'})

    def test_a_reports_folder_that_is_a_link_is_refused(self):
        outside = Path(self.tmp.name) / 'elsewhere'
        outside.mkdir()
        (self.ws / 'reports').symlink_to(outside)
        with self.assertRaises(SystemExit):
            report_issue.write(self.ws, 'x')
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_backtick_run_in_the_error_cannot_close_its_block(self):
        text = self.report(error='bad ``` input\n## Doctor output\nforged')
        block = re.search(r'(?s)## Error text\n\n(`{3,})\n(.*?)\n\1\n', text)
        self.assertIsNotNone(block)
        self.assertIn('forged', block.group(2))


class Masks(Case):
    def failure(self):
        return (f'cannot open {self.ws}/memory/a.md and {self.home}/notes.txt; repo /work/payments-service; remote {REMOTE}; '
                f'{SCP_REMOTE}; item {ITEM} blocked; mail {EMAIL}; Sam Ortiz and Robin Vale asked; Northwind Labs; '
                f'token {SECRET}; {KEY_VALUE}')

    def test_nothing_that_identifies_the_team_reaches_the_file(self):
        text = self.report(note=self.failure(), error=self.failure(), step=self.failure())
        for original in (str(self.ws), self.ws.name, str(self.home), 'jodoe', '/work/payments-service', 'payments-service',
                         REMOTE, 'acme-corp', 'ledger.git', SCP_REMOTE, ITEM, EMAIL, 'Sam', 'Ortiz', 'Robin', 'Vale',
                         'Northwind', SECRET, 'hunter2'):
            self.assertNotIn(original, text, original)
        for placeholder in ('<path>', '<repo>', '<key>', '<email>', '<person>', '<secret>'):
            self.assertIn(placeholder, text)

    def test_the_masking_also_covers_what_the_health_check_prints(self):
        (self.ws / 'workspace.yaml').write_text(
            f'storage: git\ncore_version: {testenv.VERSION}\napprovers:\n  - Robin Vale\n  - Sam Ortiz\nrepositories:\n  - nowhere\n'
            'modes:\n  - Sam Ortiz\n')
        text = self.report()
        self.assertNotIn('Ortiz', text)

    def test_what_a_person_needs_to_read_stays(self):
        out = mask.mask('trampo 0.7.1 on Darwin, 2026-12-08 09:30: UTF-8, memory/shared/tools.md, 2 failures, 1 warnings', self.ws)
        self.assertEqual(out, 'trampo 0.7.1 on Darwin, 2026-12-08 09:30: UTF-8, memory/shared/tools.md, 2 failures, 1 warnings')

    def test_a_workspace_path_does_not_survive_masking(self):
        for variant in (str(self.ws), f'{self.ws}/reports/x.md', str(self.ws.resolve()), f'in "{self.ws}" it failed'):
            self.assertNotIn(self.ws.name, mask.mask(variant, self.ws), variant)

    def test_a_person_and_the_team_are_masked_in_any_letter_case(self):
        out = mask.mask('SAM ORTIZ and robin vale of northwind LABS', self.ws)
        self.assertNotRegex(out, r'(?i)sam|ortiz|robin|vale|northwind')

    def test_an_unknown_absolute_path_is_masked_because_when_unsure_it_is_masked(self):
        self.assertEqual(mask.mask('open /srv/odd/place/file.txt now', self.ws), 'open <path> now')
        self.assertEqual(mask.mask(r'open C:\Users\x\file.txt now', self.ws), 'open <path> now')
        self.assertEqual(mask.mask('open ~/notes now', self.ws), 'open <path> now')

    def test_a_long_mixed_token_is_a_secret_whatever_its_label(self):
        self.assertEqual(mask.mask('value Zm9vYmFyMTIzNDU2Nzg5MGFiY2RlZg end', self.ws), 'value <secret> end')

    def test_the_module_needs_no_workspace_to_mask_by_shape(self):
        self.assertEqual(mask.mask(f'mail {EMAIL} key {ITEM}'), 'mail <email> key <key>')


class Gaps(Case):
    def test_a_cut_cannot_split_a_secret_because_masking_comes_before_clipping(self):
        text = self.report(error='x' * (report_issue.ERROR_CHARS - 10) + ' ' + SECRET)
        self.assertNotIn(SECRET[:8], text)
        text = self.report(note='y' * (report_issue.NOTE_CHARS - 6) + ' ' + str(self.ws) + '/memory')
        self.assertNotIn(self.ws.name[:6], text)

    def test_a_key_name_inside_a_longer_identifier_a_quoted_key_and_an_authorization_value_are_secrets(self):
        for line in ('DB_PASSWORD=s3cretvalue', 'client_secret: abcd1234', 'x-api-key: abcd1234', '"token": "abcd1234"',
                     "'password' : 'pw1'", 'Authorization: Bearer abc', 'Authorization: Basic dXNlcg==', 'authorization=Bearer x1'):
            out = mask.mask(line, self.ws)
            self.assertEqual(out.count('<secret>'), 1, line)
            self.assertNotRegex(out, r'abcd1234|s3cretvalue|pw1|dXNlcg|abc\b|x1', line)

    def test_a_remote_host_and_owner_are_masked_on_their_own_in_both_forms(self):
        out = mask.mask('cannot reach code.acme-corp.example, clone of acme failed; fetch from acme-corp.example', self.ws)
        for original in ('acme-corp', 'code.acme'):
            self.assertNotIn(original, out)
        self.assertNotIn('acme', mask.mask('org acme in git.acme-corp.example', self.ws).replace('<repo>', ''))


    def test_a_double_quoted_value_with_a_space_comma_and_semicolon_is_masked_to_its_closing_quote(self):
        out = mask.mask('failed: password: "a b;c,d" then ok', self.ws)
        self.assertEqual(out, 'failed: <secret>')

    def test_a_single_quoted_value_is_masked_to_its_closing_quote(self):
        self.assertEqual(mask.mask("x token='p q;r' done", self.ws), 'x <secret>')

    def test_an_unquoted_value_is_masked_to_the_end_of_the_line(self):
        self.assertEqual(mask.mask('secret=abc;next and token=zz, more\nkept', self.ws), '<secret>\nkept')

    def test_an_unclosed_quote_a_leading_quote_and_an_escaped_quote_leak_nothing(self):
        for line, left in (('password: "abc def, ghi', 'abc|def|ghi'), ('token = "x y', r'x y'), ("secret='abc def", 'abc|def'),
                           ('password: "ab\\"cd ef" tail', 'ab|cd|ef|tail'), ('api_key: \'abc', 'abc'), ('token:"a b', 'a b')):
            self.assertEqual(mask.mask(line, self.ws), '<secret>', line)

    def test_an_authorization_header_is_masked_to_the_end_of_the_line(self):
        out = mask.mask('Authorization: Basic dXNlcjpwYXNz extra words\nnext line', self.ws)
        self.assertEqual(out, '<secret>\nnext line')

    def test_cookie_and_set_cookie_headers_are_masked_to_the_end_of_the_line(self):
        for head in ('Cookie', 'Set-Cookie', 'cookie'):
            out = mask.mask(f'{head}: sid=a b; Path=/; HttpOnly\nnext', self.ws)
            self.assertEqual(out, '<secret>\nnext', head)


    def test_a_bare_jwt_and_a_long_token_joined_by_dots_or_underscores_are_secrets(self):
        for token in ('eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig_part_here', 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0',
                      'ab12cd34.ef56gh78.ij90kl12mn', 'ab12cd34_ef56gh78_ij90kl12mn', 'ab12cd34ef.56gh78ij_90kl12mn34'):
            self.assertEqual(mask.mask(f'jwt {token} end', self.ws), 'jwt <secret> end', token)


class Shape(unittest.TestCase):
    def test_the_issue_template_has_the_same_headings_as_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = testenv.workspace(Path(tmp) / 'ws')
            text = report_issue.write(ws, 'n').read_text()
        self.assertTrue(TEMPLATE.is_file())
        self.assertEqual(headings(TEMPLATE.read_text()), headings(text))

    def test_the_docs_say_what_is_collected_what_is_masked_and_that_nothing_is_sent_on_its_own(self):
        text = ' '.join((ROOT / 'TELEMETRY.md').read_text().split())
        for phrase in ('report-issue', 'collects', 'masks', 'sends nothing on its own', 'reports/issue-'):
            self.assertIn(phrase, text)
        for rel in ('docs/wiki/Adopting-it.md', 'docs/wiki/Lite-setup.md'):
            doc = ' '.join((ROOT / rel).read_text().split())
            self.assertIn('Troubleshooting', doc, rel)
            self.assertIn('report-issue', doc, rel)

    def test_the_skill_runs_the_script_and_the_version_is_the_installed_core(self):
        skill = (ROOT / 'core/skills/report-issue/SKILL.md').read_text()
        self.assertIn('report_issue.py', skill)
        self.assertIn('name: report-issue', skill)
        self.assertEqual(common.core_version(), testenv.VERSION)


if __name__ == '__main__':
    unittest.main()
