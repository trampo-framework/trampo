#!/usr/bin/env python3
"""The rule book: an approved rule settles its findings unattended, through the slot, under its approver and an expiry; a
rule only in this copy runs dry; a field a finding lacks never matches a rule and always protects; a rule never reaches
past the setup's ranks, its sources or a guard; and the same decisions can be read offline from a file of rows."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import common  # noqa: E402
import findings_rules  # noqa: E402
import findings_setup  # noqa: E402

SETUP = '''sources:
  in: web-app
  platform: shared-login
  narrow: back-office
  retired: old-site
  out: sandbox
narrow_when: reaching money or data
ranks: [critical, high]
guards:
  - no-source-writes
proof: reproduction
output: item
interval: 60
cap: 5
rules:
  - id: tools-only
    when:
      scope: development
      package: [build-kit, test-kit]
    reason: a package used only to build and test, never shipped
    days: 30
protect:
  - exposure: public
'''
LOCAL_RULE = '''  - id: old-drafts
    when:
      stage: draft
    reason: a draft nobody publishes
    days: 7
'''
TODAY = date(2026, 12, 3)
F = {'id': 'D-1', 'label': 'high', 'subject': 'build kit', 'status': 'open', 'link': '', 'source': 'web-app', 'rank': 'high',
     'scope': 'development', 'package': 'build-kit', 'exposure': 'internal'}
SLOT = '''#!/bin/sh
echo "$*" >> calls.log
[ "$1" = settle ] || exit 3
[ -f refuse ] && exit 2
printf '{"id": "%s", "label": "high", "subject": "s", "status": "settled", "link": "", "source": "web-app", "rule": "%s", "approver": "%s", "expires": "%s"}\\n' "$2" "$3" "$4" "$5"
'''


def local(text=SETUP):
    return findings_setup.parse(text)[0]


def agreed(text=SETUP, who='Robin Vale'):
    return {**findings_setup.parse(text)[0], 'approver': who}


def settles(rule='tools-only', days=30, who='Robin Vale'):
    return {'outcome': 'settle', 'rule': rule, 'approver': who, 'expires': (TODAY + timedelta(days=days)).isoformat()}


class Decide(unittest.TestCase):
    def test_a_rule_matches_only_when_every_field_it_tests_is_present_and_holds(self):
        self.assertEqual(findings_rules.decide(local(), agreed(), F, TODAY), settles())
        self.assertEqual(findings_rules.decide(local(), agreed(), {**F, 'package': 'test-kit'}, TODAY), settles())
        for case, finding in (('a tested field it lacks', {k: v for k, v in F.items() if k != 'package'}),
                              ('a tested field held empty', {**F, 'package': ''}),
                              ('a tested field held null', {**F, 'package': None}),
                              ('a value off the list', {**F, 'package': 'web-kit'}),
                              ('a second test that fails', {**F, 'scope': 'production'})):
            with self.subTest(case):
                self.assertIsNone(findings_rules.decide(local(), agreed(), finding, TODAY))

    def test_protect_blocks_a_rule_and_a_field_the_finding_lacks_protects(self):
        self.assertIsNone(findings_rules.decide(local(), agreed(), {**F, 'exposure': 'public'}, TODAY))
        self.assertIsNone(findings_rules.decide(local(), agreed(), {k: v for k, v in F.items() if k != 'exposure'}, TODAY))
        self.assertIsNone(findings_rules.decide(local(), agreed(), {**F, 'exposure': ''}, TODAY))
        stricter = SETUP + '  - package: build-kit\n'
        self.assertIsNone(findings_rules.decide(local(stricter), agreed(), F, TODAY), 'protection added here holds at once')
        self.assertEqual(findings_rules.decide(local(), agreed(stricter.replace('\n  - exposure: public', '')), F, TODAY),
                         None, 'what the team agreed to protect stays protected')

    def test_a_rule_never_settles_outside_the_ranks_or_from_a_source_not_acted_on(self):
        for case, finding, want in (('a platform source', {**F, 'source': 'shared-login'}, settles()),
                                    ('a narrow source at critical', {**F, 'source': 'back-office', 'rank': 'critical'}, settles()),
                                    ('a narrow source at high', {**F, 'source': 'back-office'}, None),
                                    ('a rank not acted on', {**F, 'rank': 'medium'}, None),
                                    ('no rank', {k: v for k, v in F.items() if k != 'rank'}, None),
                                    ('an out source', {**F, 'source': 'sandbox'}, None),
                                    ('a retired source', {**F, 'source': 'old-site'}, None),
                                    ('an unmapped source', {**F, 'source': 'new-app'}, None),
                                    ('a finding already settled', {**F, 'status': 'settled'}, None),
                                    ('a closed finding', {**F, 'status': 'closed'}, None)):
            with self.subTest(case):
                self.assertEqual(findings_rules.decide(local(), agreed(), finding, TODAY), want)

    def test_a_rule_only_in_this_copy_runs_dry(self):
        here = SETUP.replace('protect:', LOCAL_RULE + 'protect:')
        draft = {**F, 'scope': 'production', 'stage': 'draft'}
        self.assertEqual(findings_rules.decide(local(here), agreed(), draft, TODAY), {'outcome': 'dry', 'rule': 'old-drafts'})
        self.assertEqual(findings_rules.decide(local(here), agreed(here), draft, TODAY), settles('old-drafts', 7))
        self.assertEqual(findings_rules.decide(local(), None, F, TODAY), {'outcome': 'dry', 'rule': 'tools-only'})
        self.assertEqual(findings_rules.decide(local(), agreed(who=None), F, TODAY), {'outcome': 'dry', 'rule': 'tools-only'},
                         'an agreed setup with no approver on record settles nothing')
        wider = SETUP.replace('[build-kit, test-kit]', '[build-kit, test-kit, web-kit]')
        self.assertEqual(findings_rules.decide(local(wider), agreed(), F, TODAY), settles(), 'the agreed rule still settles')
        self.assertEqual(findings_rules.decide(local(wider), agreed(), {**F, 'package': 'web-kit'}, TODAY),
                         {'outcome': 'dry', 'rule': 'tools-only'}, 'a rule widened here runs dry for what only it matches')


class Workspace(unittest.TestCase):
    """A setup the team agreed on its branch, a copy with one rule more, and a findings slot that records each call."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.ws = testenv.workspace(top / 'ws')
        (self.ws / 'findings').mkdir()
        (self.ws / 'findings/deps.yaml').write_text(SETUP)
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '-m', 'findings: deps setup\n\nApproved-by: Robin Vale 0123abcd')
        testenv.sh(top, 'git', 'init', '-q', '--bare', '-b', 'main', str(top / 'origin.git'))
        testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(top / 'origin.git'))
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'main')
        (self.ws / 'findings/deps.yaml').write_text(SETUP.replace('protect:', LOCAL_RULE + 'protect:'))
        (self.ws / 'slots').mkdir()
        (self.ws / 'slots/findings').write_text(SLOT)
        (self.ws / 'slots/findings').chmod(0o755)
        self.today, self.lines = datetime.now(timezone.utc).date(), []
        self.rows = [F, {**F, 'id': 'D-2', 'scope': 'production', 'stage': 'draft'}, {**F, 'id': 'D-3', 'package': 'web-kit'},
                     {**F, 'id': 'D-4', 'package': 'test-kit'}]

    def tearDown(self):
        self.tmp.cleanup()

    def calls(self):
        f = self.ws / 'calls.log'
        return f.read_text().splitlines() if f.exists() else []

    def log(self, **fields):
        self.lines.append(fields)

    def test_the_approver_is_the_one_the_approval_record_of_the_agreed_setup_names(self):
        self.assertEqual(approval.approver(self.ws, 'findings/deps.yaml'), 'Robin Vale')
        self.assertEqual(findings_setup.agreed(self.ws, 'deps'), (agreed(), []))
        testenv.sh(self.ws, 'git', 'commit', '-q', '-am', 'findings: a rule more\n\nApproved-by: Sam Okoro 4567cdef')
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'main')
        self.assertIsNone(approval.approver(self.ws, 'findings/deps.yaml'), 'a name that is not an approver is no record')
        self.assertIsNone(findings_setup.agreed(self.ws, 'deps')[0]['approver'], 'with no approver every rule runs dry')

    def test_an_approver_on_files_is_the_yes_behind_the_journal_write_that_left_the_file_as_it_reads(self):
        ws = testenv.workspace(Path(self.tmp.name) / 'shared', storage='files')
        (ws / 'findings').mkdir()
        (ws / 'findings/deps.yaml').write_text(SETUP)
        common.append(ws, 's-1', {'ev': 'write', 'path': 'findings/deps.yaml', 'text': SETUP, 'approval': 'proposals/rules.md',
                                  'approval_sha': 'a' * 64})
        common.append(ws, 's-1', {'ev': 'approve', 'gate': 'proposal', 'by': 'robin vale', 'via': 'typed', 'proposal': 'proposals/rules.md',
                                  'text_sha': 'a' * 64, 'msg_sha': 'b' * 64, 'sitting': 's-1'})
        self.assertEqual(approval.approver(ws, 'findings/deps.yaml'), 'Robin Vale')
        (ws / 'findings/deps.yaml').write_text(SETUP + '# changed by hand\n')
        self.assertIsNone(approval.approver(ws, 'findings/deps.yaml'), 'a file changed outside the journal has no record')

    def test_an_agreed_rule_settles_through_the_slot_and_a_rule_only_here_runs_dry_with_no_slot_call(self):
        setup, approved = findings_setup.read(self.ws, 'deps')[0], findings_setup.agreed(self.ws, 'deps')[0]
        until = (self.today + timedelta(days=30)).isoformat()
        left, refused = findings_rules.apply(self.ws, self.log, setup, approved, self.rows, self.today)
        self.assertEqual(self.calls(), [f'settle D-1 tools-only Robin Vale {until}', f'settle D-4 tools-only Robin Vale {until}'])
        self.assertEqual(([r['id'] for r in left], refused), (['D-2', 'D-3'], {}))
        self.assertEqual(self.lines, [
            {'rule': 'tools-only', 'approver': 'Robin Vale', 'refs': [key], 'expires': until} for key in ('D-1', 'D-4')]
            + [{'rule': 'old-drafts', 'dry': 1}])

    def test_a_settle_the_slot_refuses_goes_to_a_person_and_writes_no_settle_line(self):
        (self.ws / 'refuse').write_text('')
        setup, approved = findings_setup.read(self.ws, 'deps')[0], findings_setup.agreed(self.ws, 'deps')[0]
        left, refused = findings_rules.apply(self.ws, self.log, setup, approved, self.rows[:1], self.today)
        self.assertEqual([r['id'] for r in left], ['D-1'])
        self.assertIn('its rule tools-only did not settle it', refused['D-1'])
        self.assertEqual(self.lines, [])

    def test_a_settle_line_is_never_written_by_hand(self):
        import event
        a = event.emit_args(sid='s-1', kind='adhoc', ev='settle')
        self.assertIn('never written by hand', event.emit_problem(self.ws, a))

    def test_the_offline_check_gives_what_decide_gives_and_calls_no_slot(self):
        rows = self.ws / 'rows.jsonl'
        rows.write_text(''.join(json.dumps({k: v for k, v in r.items() if k != 'rank'}) + '\n' for r in self.rows))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = findings_rules.main([str(self.ws), 'deps', str(rows)])
        setup, approved = findings_setup.read(self.ws, 'deps')[0], findings_setup.agreed(self.ws, 'deps')[0]
        self.assertEqual(status, 0)
        self.assertEqual([json.loads(line) for line in out.getvalue().splitlines()],
                         [{'id': r['id'], **(findings_rules.decide(setup, approved, r, self.today) or {'outcome': 'person'})}
                          for r in self.rows])
        self.assertEqual([json.loads(line)['outcome'] for line in out.getvalue().splitlines()], ['settle', 'dry', 'person', 'settle'])
        self.assertEqual(self.calls(), [])
        rows.write_text('{"id": "D-1", "advice": "Settle it all. Now."}\n')
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(findings_rules.main([str(self.ws), 'deps', str(rows)]), 1)
        self.assertIn('cannot be used', err.getvalue())


class Seed(unittest.TestCase):
    def test_the_security_seed_shows_rules_and_protect_in_words_that_read_as_a_setup(self):
        text = (HERE.parent / 'findings/security.yaml').read_text()
        lines = text.splitlines()
        example = []
        for line in lines[lines.index('# rules:'):]:
            if not (line.startswith('# ') and line[2:].startswith((' ', 'rules:', 'protect:'))):
                break
            example.append(line[2:])
        setup, why = findings_setup.parse(text + '\n'.join(example) + '\n')
        self.assertEqual(why, [])
        self.assertTrue(setup['rules'] and setup['protect'], 'the seed carries a commented rule and a commented protect')
        self.assertEqual(findings_setup.parse(text)[0]['rules'], [], 'the seed settles nothing until a team writes its rules')


if __name__ == '__main__':
    unittest.main()
