#!/usr/bin/env python3
import json
import shutil
import sys
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import agent  # noqa: E402
import common  # noqa: E402
import run  # noqa: E402
import test_agent  # noqa: E402
from test_agent import EVIDENCE, SHA, entry, leave  # noqa: E402
import test_outward  # noqa: E402

class Outside(test_agent.World):
    def setUp(self):
        super().setUp()
        self.item = self.items[0]

    def register(self):
        f = self.bot / agent.KNOWN
        return f.read_text() if f.is_file() else ''

    def notes(self):
        return [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes')]

    def read(self, now=1_800_000_000, units=None):
        return agent.outside(self.bot, 'card-agent', {'kind': 'card'}, units or [self.item], now)

    def test_each_entry_becomes_a_register_entry_naming_the_agent_the_item_and_the_evidence_path(self):
        leave(self.bot, self.item, [entry(), entry('login:no-lockout', 'The login form never locks an account', '')])
        files, notes = self.read()
        text = self.register()
        self.assertEqual(text.count('\nFingerprint: '), 2)
        self.assertIn('## issue-1: Unverified, reported by a worker: The export route reads a folder with no size limit (', text)
        self.assertIn('Fingerprint: outside:card-agent:export:no-size-limit\nStatus: for review\n', text)
        self.assertIn(f'reported by the worker of card-agent on {self.item}, seen outside its item; evidence sessions/{self.item}/{SHA}.txt', text)
        self.assertIn('evidence none given', text)
        self.assertTrue(files)
        self.assertEqual(len(run.slot_rows(self.lead, 'tracker', 'list')), 3)
        self.assertEqual(self.notes(), [])

    def test_a_fingerprint_seen_again_is_a_sighting_on_the_entry_not_a_second_entry(self):
        leave(self.bot, self.item, [entry()])
        self.read(1_800_000_000)
        leave(self.bot, self.item, [entry(evidence='')])
        self.read(1_800_000_000 + 86400)
        text = self.register()
        self.assertEqual(text.count('\nFingerprint: '), 1)
        self.assertRegex(text, r'Sightings:\n- \d{4}-\d\d-\d\d card-agent-\d{8}: seen again by the worker of card-agent on ')

    def test_the_file_is_read_once(self):
        leave(self.bot, self.item, [entry()])
        self.read()
        self.assertEqual(self.read(), ([], []))
        self.assertFalse((self.bot / 'sessions' / self.item / 'outside.json').exists())

    def test_an_urgent_entry_is_escalated_and_one_notice_names_its_fingerprint_and_entry(self):
        leave(self.bot, self.item, [entry(urgent=True)])
        self.read()
        self.assertIn('Status: for review, escalated (approvers, ', self.register())
        told = [n for n in self.notes() if 'export:no-size-limit' in n]
        self.assertEqual(len(told), 1)
        self.assertIn('issue-1', told[0])
        self.assertIn('The export route reads a folder with no size limit', told[0])
        leave(self.bot, self.item, [entry(urgent=True)])
        self.read(1_800_000_000 + 86400)
        self.assertEqual(len([n for n in self.notes() if 'export:no-size-limit' in n]), 1)

    def test_urgent_written_as_the_text_true_or_false_is_read_as_that_boolean(self):
        leave(self.bot, self.item, [entry(urgent='true')])
        self.read()
        self.assertIn('Status: for review, escalated (approvers, ', self.register())
        self.assertEqual(len([n for n in self.notes() if 'export:no-size-limit' in n]), 1)
        self.setUp()
        leave(self.bot, self.item, [entry(urgent='false')])
        self.read()
        self.assertEqual(self.register().count('\nFingerprint: '), 1)
        self.assertNotIn('escalated (approvers', self.register())
        self.assertEqual(self.notes(), [])

    def test_urgent_written_as_any_other_text_still_refuses_the_whole_list(self):
        for word in ('True', 'FALSE', 'yes', '1', ' true', 'true ', '', 'null'):
            with self.subTest(word):
                self.setUp()
                leave(self.bot, self.item, [entry(), entry('login:no-lockout', 'The login form never locks an account', '', urgent=word)])
                self.read()
                self.assertEqual(self.register().count('\nFingerprint: '), 0)
                self.assertEqual(len([n for n in self.notes() if 'urgent is not true or false' in n]), 1)

    def test_the_worker_instruction_says_urgent_is_written_without_quotes(self):
        brief = ' '.join(agent.OUTSIDE_BRIEF.split())
        self.assertIn('written without quotes', brief)
        self.assertIn('`true` or `false`', brief)

    def test_an_entry_that_is_not_urgent_tells_nobody(self):
        leave(self.bot, self.item, [entry()])
        self.read()
        self.assertNotIn('escalated (approvers', self.register())
        self.assertEqual(self.notes(), [])

    def test_a_seen_entry_becomes_escalated_when_a_later_sighting_is_urgent(self):
        leave(self.bot, self.item, [entry()])
        self.read()
        leave(self.bot, self.item, [entry(urgent=True)])
        self.read(1_800_000_000 + 86400)
        self.assertIn('escalated (approvers, ', self.register())
        self.assertEqual(len([n for n in self.notes() if 'issue-1' in n]), 1)

    def test_six_entries_are_refused_and_five_are_taken(self):
        many = lambda n: [entry(f'export:class-{i}', f'Case {i} of the export route') for i in range(n)]
        leave(self.bot, self.item, many(6))
        self.read()
        self.assertEqual(self.register().count('\nFingerprint: '), 0)
        self.assertEqual(len([n for n in self.notes() if 'refused' in n]), 1)
        leave(self.bot, self.item, many(5))
        self.read()
        self.assertEqual(self.register().count('\nFingerprint: '), 5)

    def test_a_fingerprint_the_brief_allows_is_taken_and_one_past_its_stated_limit_is_refused_naming_the_limit(self):
        self.assertIn('at most 3 parts joined by `:`, each 1 to 40 letters, digits, dots, dashes or underscores', ' '.join(agent.OUTSIDE_BRIEF.split()))
        names = ['app:silent-config-default', 'app:unescaped-html-render', 'config:port:default-fallback', 'a' * 40]
        leave(self.bot, self.item, [entry(n, f'Case {i} of the config module') for i, n in enumerate(names)])
        self.read()
        self.assertEqual(self.register().count('\nFingerprint: '), 4)
        for name in ('a' * 41, 'a:b:c:d'):
            with self.subTest(name):
                self.setUp()
                leave(self.bot, self.item, [entry(name, 'One case of the config module')])
                self.read()
                self.assertEqual(self.register().count('\nFingerprint: '), 0)
                told = [n for n in self.notes() if 'refused' in n]
                self.assertEqual(len(told), 1, told)
                self.assertIn('at most 3 parts of 1 to 40 characters', told[0])

    def test_a_failure_line_the_brief_allows_is_taken_and_one_past_its_stated_limit_is_refused_naming_the_limit(self):
        self.assertIn('one line of at most 160 letters, digits, spaces and . , : ; \' ( ) # @ + / = - _', ' '.join(agent.OUTSIDE_BRIEF.split()))
        lines = ['app/config.py listen_port returns 8080 when PORT is unset instead of failing as its comment says',
                 'widget.render concatenates the request body into HTML unescaped via app/main.py handle',
                 "The export route reads a folder with no size limit, so a large one (over 2 GB) stops it; it's slow.", 'a' * 160]
        leave(self.bot, self.item, [entry(f'config:case-{i}', line) for i, line in enumerate(lines)])
        self.read()
        self.assertEqual(self.register().count('\nFingerprint: '), 4)
        for line in ('a' * 161, 'A <b>tag</b>', 'A `tick` here', 'A [link](x)', ' leading space'):
            with self.subTest(line):
                self.setUp()
                leave(self.bot, self.item, [entry('config:case', line)])
                self.read()
                self.assertEqual(self.register().count('\nFingerprint: '), 0)
                told = [n for n in self.notes() if 'refused' in n]
                self.assertEqual(len(told), 1, told)
                self.assertIn('one line of at most 160 characters', told[0])

    def test_a_bad_file_records_nothing_tells_a_person_once_why_and_never_quotes_its_values(self):
        good = entry()
        bad = {
            'not json': dict(raw='{"fingerprint": '),
            'not a list': dict(raw=json.dumps(good)),
            'a key it should not have': dict(entries=[{**good, 'run': 'rm -r work'}]),
            'a missing key': dict(entries=[{k: v for k, v in good.items() if k != 'urgent'}]),
            'a failure over a line': dict(entries=[entry(failure='First line\nSecond line')]),
            'a failure that is no plain value': dict(entries=[entry(failure='A <b>tag</b> | and a pipe')]),
            'a fingerprint with a space': dict(entries=[entry(fingerprint='two words')]),
            'urgent as a word': dict(entries=[entry(urgent='yes')]),
            'urgent as a list': dict(entries=[entry(urgent=['true'])]),
            'evidence with no file': dict(entries=[entry(evidence='0' * 64)], evidence=None),
            'evidence that is no hash': dict(entries=[entry(evidence='notes.txt')]),
            'evidence that does not hash to its file': dict(entries=[entry(evidence=SHA)], evidence='another file'),
        }
        for what, args in bad.items():
            with self.subTest(what):
                self.setUp()
                (self.bot / 'sessions' / self.item).mkdir(parents=True, exist_ok=True)
                if args.get('evidence', 1) == 'another file':
                    (self.bot / 'sessions' / self.item / f'{SHA}.txt').write_text('another file')
                    args = {**args, 'evidence': None}
                leave(self.bot, self.item, args.get('entries'), **{k: v for k, v in args.items() if k != 'entries'})
                files, notes = self.read()
                self.assertEqual((files, self.register().count('\nFingerprint: ')), ([], 0))
                told = [n for n in self.notes() if 'refused' in n]
                self.assertEqual(len(told), 1, told)
                self.assertTrue(notes)
                for secret in ('rm -r work', 'Second line', 'tag', 'two words', 'notes.txt', 'another file'):
                    self.assertNotIn(secret, told[0] + ' '.join(notes))
                self.read()
                self.assertEqual(len([n for n in self.notes() if 'refused' in n]), 1)

    def test_a_link_for_the_file_is_never_read(self):
        own = self.bot / 'sessions' / self.item
        own.mkdir(parents=True, exist_ok=True)
        (self.bot / 'elsewhere.json').write_text(json.dumps([entry()]))
        (own / 'outside.json').symlink_to(self.bot / 'elsewhere.json')
        self.read()
        self.assertEqual(self.register().count('\nFingerprint: '), 0)
        self.assertEqual(len([n for n in self.notes() if 'refused' in n]), 1)

    def test_a_name_the_worker_made_a_folder_cannot_make_the_same_entries_be_recorded_again(self):
        own = self.bot / 'sessions' / self.item
        (own / 'outside.read').mkdir(parents=True)
        (own / 'outside.refused').mkdir()
        for urgent in (True, False):
            leave(self.bot, self.item, [entry(urgent=urgent)])
        first = self.read(1_800_000_000)
        self.assertTrue(first[0])
        text = self.register()
        later = self.read(1_800_000_000 + 2 * 86400)
        self.assertEqual((later, self.register()), (([], []), text))

    def test_an_urgent_one_is_told_once_though_its_file_cannot_be_renamed(self):
        own = self.bot / 'sessions' / self.item
        (own / 'outside.read').mkdir(parents=True)
        leave(self.bot, self.item, [entry(urgent=True)])
        self.read(1_800_000_000)
        self.read(1_800_000_000 + 2 * 86400)
        self.assertEqual(len([n for n in self.notes() if 'export:no-size-limit' in n]), 1)
        self.assertNotIn('Sightings:\n-', self.register().split('## issue-1')[1])

    def test_a_refused_file_that_cannot_be_renamed_is_told_once(self):
        own = self.bot / 'sessions' / self.item
        (own / 'outside.refused').mkdir(parents=True)
        leave(self.bot, self.item, None, raw='nonsense')
        self.read()
        self.read(1_800_000_000 + 2 * 86400)
        self.assertEqual(len([n for n in self.notes() if 'refused' in n]), 1)

    def test_whatever_breaks_on_a_workers_file_stops_nothing_and_is_told_once_without_a_value(self):
        leave(self.bot, self.item, [entry()])
        with mock.patch.object(agent, 'known_issue', side_effect=OSError('CANARY disk full')):
            files, notes = self.read()
            self.read(1_800_000_000 + 86400)
        self.assertEqual(files, [])
        self.assertTrue([n for n in notes if 'could not be read' in n])
        told = [n for n in self.notes() if 'could not be read' in n]
        self.assertEqual(len(told), 1)
        self.assertNotIn('CANARY', told[0] + ' '.join(notes))

    def test_a_list_that_failed_is_read_again_by_a_later_tick(self):
        leave(self.bot, self.item, [entry()])
        with mock.patch.object(agent, 'known_issue', side_effect=OSError('disk full')):
            self.read()
        self.read(1_800_000_000 + 86400)
        self.assertEqual(self.register().count('\nFingerprint: '), 1)

    def test_every_entry_and_sighting_from_a_worker_says_it_is_a_workers_unverified_report(self):
        leave(self.bot, self.item, [entry()])
        self.read(1_800_000_000)
        leave(self.bot, self.item, [entry(evidence='')])
        self.read(1_800_000_000 + 86400)
        text = self.register()
        self.assertIn('## issue-1: Unverified, reported by a worker: The export route', text)
        self.assertIn('- issue-1: Unverified, reported by a worker: The export route', text)
        self.assertIn('Evidence: unverified, reported by the worker of card-agent on', text)
        self.assertRegex(text, r'card-agent-\d{8}: seen again by the worker of card-agent on \S+, unverified\n')

    def seeded(self, status='for review', failure='The list is stale'):
        agent.known_issue(self.bot, 'card-agent', 'card', 1_800_000_000, 'outside:card-agent:export:no-size-limit', failure, 'a file',
                          'cat list', 'wait', worker=True)
        f = self.bot / agent.KNOWN
        f.write_text(f.read_text().replace('Status: for review', f'Status: {status}'))
        return f.read_text()

    def test_a_workers_entry_for_an_existing_one_adds_a_sighting_and_changes_nothing_else_when_it_is_decided(self):
        for status in ('accepted (a ticket)', 'declined (nobody, no reason)', 'fixed (a ticket)'):
            with self.subTest(status):
                self.setUp()
                before = self.seeded(status)
                leave(self.bot, self.item, [entry(failure='Something else the worker claims', urgent=True)])
                self.read(1_800_000_000 + 86400)
                after = self.register()
                self.assertIn(f'Status: {status}\n', after)
                self.assertEqual(after.count('\n## issue-'), before.count('\n## issue-'))
                self.assertIn('The list is stale', after)
                self.assertNotIn('Something else', after)
                self.assertNotIn('escalated (approvers', after)
                self.assertEqual(self.notes(), [])
                self.assertIn('Sightings:\n- ', after)

    def test_an_existing_entry_still_for_review_is_escalated_and_the_notice_quotes_its_own_failure_line(self):
        self.seeded()
        leave(self.bot, self.item, [entry(failure='Something else the worker claims', urgent=True)])
        self.read(1_800_000_000 + 86400)
        text = self.register()
        self.assertIn('Status: for review, escalated (approvers, ', text)
        self.assertEqual(text.count('The list is stale'), 2)
        told = [n for n in self.notes() if 'export:no-size-limit' in n]
        self.assertEqual(len(told), 1)
        self.assertIn('The list is stale', told[0])
        self.assertNotIn('Something else', told[0])
        self.assertNotIn('Something else', text)

    def test_only_one_urgent_notice_goes_per_tick_and_the_others_are_recorded_pending_and_listed_by_fingerprint(self):
        other = self.items[1]
        leave(self.bot, self.item, [entry('export:first', 'First failure the worker names', urgent=True),
                                    entry('export:second', 'Second failure the worker names', urgent=True)])
        leave(self.bot, other, [entry('login:third', 'Third failure the worker names', urgent=True)])
        files, notes = self.read(units=[self.item, other])
        told = self.notes()
        self.assertEqual(len(told), 1, told)
        self.assertIn('export:first', told[0])
        self.assertIn('First failure the worker names', told[0])
        self.assertIn('export:second', told[0])
        self.assertIn('login:third', told[0])
        self.assertNotIn('Second failure', told[0])
        self.assertNotIn('Third failure', told[0])
        text = self.register()
        self.assertEqual(text.count('escalated-pending (approvers, '), 2)
        self.assertEqual(text.count('Status: for review, escalated (approvers, '), 1)
        self.assertEqual(text.count('\nFingerprint: '), 3)

    def test_a_workers_fingerprint_lives_under_its_own_namespace_and_never_stands_in_for_the_agents_own(self):
        leave(self.bot, self.item, [entry('findings:stale-source', 'The worker says a source is stale', urgent=True)])
        self.read()
        text = self.register()
        self.assertIn('\nFingerprint: outside:card-agent:findings:stale-source\n', text)
        self.assertNotIn('\nFingerprint: findings:stale-source\n', text)
        wrote = agent.known_issue(self.bot, 'card-agent', 'card', 1_800_000_000, 'findings:stale-source', 'A source is stale', 'a read',
                                  'read it', 'fix it')
        after = self.register()
        self.assertTrue(wrote)
        self.assertIn('## issue-2: A source is stale (', after)
        self.assertIn('\nFingerprint: findings:stale-source\nStatus: for review\n', after)
        self.assertNotIn('Sightings:', after.split('## issue-2')[1].split('## For review')[0])

    def test_a_worker_using_the_fingerprint_of_an_entry_the_agent_made_leaves_that_entry_alone(self):
        agent.known_issue(self.bot, 'card-agent', 'card', 1_800_000_000, 'findings:stale-source', 'A source is stale', 'a read',
                          'read it', 'fix it')
        before = self.register()
        leave(self.bot, self.item, [entry('findings:stale-source', 'The worker says something else', urgent=True)])
        self.read(1_800_000_000 + 86400)
        after = self.register()
        own = after.split('## issue-1')[1].split('## issue-2')[0]
        self.assertEqual(own, before.split('## issue-1')[1].split('## For review')[0])
        self.assertIn('\nFingerprint: outside:card-agent:findings:stale-source\n', after)

    def test_known_issue_never_takes_a_workers_entry_for_one_the_agent_makes(self):
        agent.known_issue(self.bot, 'card-agent', 'card', 1_800_000_000, 'findings:stale-source', 'A claim', 'a read', 'read it', 'fix it',
                          worker=True)
        wrote = agent.known_issue(self.bot, 'card-agent', 'card', 1_800_000_000 + 86400, 'findings:stale-source', 'A source is stale',
                                  'a read', 'read it', 'fix it')
        self.assertTrue(wrote)
        text = self.register()
        self.assertEqual(text.count('\nFingerprint: findings:stale-source\n'), 2)
        self.assertIn('## issue-2: A source is stale (', text)
        self.assertIsNone(agent.known_issue(self.bot, 'card-agent', 'card', 1_800_000_000 + 86400, 'findings:stale-source', 'A source is stale',
                                            'a read', 'read it', 'fix it'))

    def test_a_worker_that_leaves_none_is_read_as_before(self):
        self.assertEqual(self.read(), ([], []))
        self.assertEqual((self.notes(), self.register()), ([], ''))


class CardWorker(test_agent.World):
    def setUp(self):
        super().setUp()
        self.top = Path(self.tmp.name)
        test_outward.programs(self.bot, self.top)
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + test_outward.TEAM)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)

    def hand(self, item, outside):
        test_outward.hand(self.bot, item, 'aaa1111')
        leave(self.bot, item, None, raw=outside)
        self.assertEqual(agent.main(['--ws', str(self.bot), 'handover', 'card-agent', item]), 0)

    def told(self):
        return [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes')]

    def test_the_tick_that_reads_the_handover_records_the_outside_list_and_the_items_outcome_is_the_same(self):
        self.tick()
        self.hand(self.items[0], json.dumps([entry(urgent=True)]))
        notes = agent.tick(self.bot, 'card-agent')[1]
        register = (self.bot / agent.KNOWN).read_text()
        self.assertEqual(register.count('\nFingerprint: '), 1)
        self.assertIn(f'on {self.items[0]}, seen outside its item; evidence', register)
        self.assertEqual(len([n for n in self.told() if 'export:no-size-limit' in n]), 1)
        self.assertEqual(test_outward.lines(self.top / 'published'), [f'{self.items[0]} aaa1111'], notes)
        self.assertEqual(len(run.slot_rows(self.lead, 'tracker', 'list')), 3)

    def test_a_bad_outside_list_is_told_once_and_the_items_handover_goes_through(self):
        self.tick()
        self.hand(self.items[0], '{not json')
        agent.tick(self.bot, 'card-agent')
        self.assertEqual(len([n for n in self.told() if self.items[0] in n and 'refused' in n]), 1)
        self.assertFalse('Fingerprint: export' in ((self.bot / agent.KNOWN).read_text() if (self.bot / agent.KNOWN).exists() else ''))
        self.assertEqual(test_outward.lines(self.top / 'published'), [f'{self.items[0]} aaa1111'])

    def test_the_outside_list_is_read_only_after_the_tick_saved_the_items_own_state(self):
        self.tick()
        self.hand(self.items[0], json.dumps([entry()]))
        seen = []
        real = agent.outside

        def spy(ws, name, cfg, units, now):
            seen.extend((u in agent.load(ws, name, 'pool'), (self.top / 'published').exists()) for u in units)
            return real(ws, name, cfg, units, now)

        with mock.patch.object(agent, 'outside', spy):
            agent.tick(self.bot, 'card-agent')
        self.assertEqual(seen, [(False, True)])

    def test_a_list_that_cannot_be_recorded_does_not_stop_the_tick_or_replay_the_handover(self):
        self.tick()
        self.hand(self.items[0], json.dumps([entry()]))
        with mock.patch.object(agent, 'known_issue', side_effect=OSError('disk full')):
            agent.tick(self.bot, 'card-agent')
            agent.tick(self.bot, 'card-agent')
        self.assertEqual(test_outward.lines(self.top / 'published'), [f'{self.items[0]} aaa1111'])

    def test_a_worker_with_no_outside_list_is_handed_over_as_before(self):
        self.tick()
        test_outward.hand(self.bot, self.items[0], 'aaa1111')
        self.assertEqual(agent.main(['--ws', str(self.bot), 'handover', 'card-agent', self.items[0]]), 0)
        agent.tick(self.bot, 'card-agent')
        self.assertEqual(test_outward.lines(self.top / 'published'), [f'{self.items[0]} aaa1111'])
        self.assertFalse((self.bot / agent.KNOWN).exists() and 'Fingerprint' in (self.bot / agent.KNOWN).read_text())


class Briefs(unittest.TestCase):
    ROOT = HERE.parent.parent

    def test_every_unattended_workers_brief_says_how_and_that_it_is_for_the_outside_only(self):
        for rel in ('docs/agents.md', 'modules/mode-agents/skills/card-agent/SKILL.md', 'modules/mode-agents/skills/review-agent/SKILL.md'):
            with self.subTest(rel):
                text = (self.ROOT / rel).read_text()
                for words in ('outside.json', 'at most 5', 'never fix', 'evidence file'):
                    self.assertIn(words, text)
        findings = agent.kind_module('findings')
        for brief in (findings.HOW, findings.HOW_PLAIN):
            for words in ('outside.json', 'at most 5', 'Never fix', 'evidence file', 'outside your item only', 'urgent'):
                self.assertIn(words, brief)


if __name__ == '__main__':
    unittest.main()
