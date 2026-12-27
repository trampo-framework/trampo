#!/usr/bin/env python3
import json
import re
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import binding  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402
import test_approval  # noqa: E402
import upgrade  # noqa: E402

GATES = ('gated_commands:\n  send to client: deliver\\.sh\n  deploy to production: deploy\\.sh\n  start an item: start\\.sh\n')
SEND, DEPLOY = test_approval.SEND, './deploy.sh sessions/refund-letter/reply.txt'
CLOSE = 'python3 core/scripts/event.py close --outcome done'
OTHER = 'was used for another gate'
SHOWN = re.compile(r'(?:such as|opens it is) "([^"]+)"')


def said(minute, text):
    return {'type': 'user', 'uuid': f'u{minute}', 'sessionId': 'c1', 'origin': {'kind': 'human'}, 'message': {'content': text},
            'timestamp': f'2026-01-05T09:{minute:02d}:00.000Z'}


class Case(test_approval.Case):
    extra = GATES

    def opens(self, cmd, *lines, **kw):
        self.assertIsNone(self.bash(cmd, *lines, **kw), cmd)

    def asks(self, cmd, *lines, says=OTHER, **kw):
        why = self.bash(cmd, *lines, **kw)
        self.assertIn(says, why or 'opened', cmd)
        return SHOWN.findall(why)[-1]

    def ledger(self):
        return [e for e in common.session_events(self.ws, self.sid) if e.get('ev') == 'approve']


class OneGate(Case):
    YES = said(1, 'Yes, send refund-letter to the client.')

    def test_the_first_gate_that_uses_a_yes_is_the_one_it_opens(self):
        for first, second in ((SEND, DEPLOY), (DEPLOY, SEND)):
            yes = said(1 if first == SEND else 2, 'Yes, go ahead with refund-letter')
            self.opens(first, yes)
            self.asks(second, yes)
            self.asks('./start.sh refund-letter', yes)
            self.opens(first, yes)

    def test_the_same_gate_opens_again_on_the_same_subject_with_another_option_too(self):
        for cmd in (SEND, SEND, f'{SEND} --all', './deliver.sh sessions/refund-letter/other.txt'):
            self.opens(cmd, self.YES)

    def test_the_line_a_refusal_shows_opens_the_refused_gate_and_not_a_third(self):
        self.opens(SEND, self.YES)
        line = said(2, self.asks(DEPLOY, self.YES))
        self.opens(DEPLOY, self.YES, line)
        self.asks('./start.sh refund-letter', self.YES, line)
        self.opens(SEND, self.YES, line)

    def test_a_yes_that_names_a_second_gate_in_full_opens_that_one_too(self):
        both = said(1, 'Yes, send to client and deploy to production: refund-letter.')
        self.opens(SEND, both)
        self.opens(DEPLOY, both)
        self.asks('./start.sh refund-letter', both)
        for minute, text in enumerate(('Yes, send refund-letter. How does deploy to production work?', 'Yes, send refund-letter.\n> deploy to production',
                                       'Yes, send refund-letter, deploy'), 3):
            self.opens(SEND, said(minute, text))
            self.asks(DEPLOY, said(minute, text))

    def test_one_line_with_two_gates_needs_two_yeses_or_both_names(self):
        self.asks(f'{SEND} && {DEPLOY}', self.YES)
        self.assertEqual(self.ledger(), [])
        self.opens(f'{SEND} && {DEPLOY}', self.YES, said(2, 'Yes, go ahead with refund-letter'))

    def test_a_no_after_a_yes_closes_every_gate(self):
        self.assertIn('is a no', self.bash(SEND, said(1, 'Yes, send refund-letter'), said(2, 'No, do not send refund-letter')))

    def test_one_yes_names_several_subjects_and_each_gets_its_gate(self):
        yes = said(1, 'Yes, change slots/ask and agents/a.yaml and switch refund-letter to v1.2')
        for rel in ('slots/ask', 'agents/a.yaml', 'slots/ask'):
            self.assertIsNone(self.gate('Write', {'file_path': str(self.ws / rel), 'content': 'x'}, yes), rel)
        for item in ('W-1', 'W-2'):
            self.opens(f'./start.sh refund-letter {item}', yes)
        self.asks('./deploy.sh refund-letter v1.2', yes)

    def test_a_refused_call_uses_up_nothing(self):
        self.assertIn('session ledger', self.bash(f'{SEND}; echo x > telemetry/events/a.jsonl', self.YES))
        self.assertEqual(self.ledger(), [])
        self.opens(DEPLOY, self.YES)

    def test_a_record_of_an_older_version_binds_nothing(self):
        text = self.YES['message']['content']
        common.append(self.ws, self.sid, {'ev': 'approve', 'gate': 'send to client', 'by': 'Robin Vale', 'via': 'typed', 'key': 'refund-letter',
                                          'subject': 'refund-letter', 'msg_sha': approval.sha(text), 'msg_at': self.YES['timestamp'], 'note': 'one_gate'})
        self.opens(DEPLOY, self.YES)
        self.asks(SEND, self.YES)

    def test_a_ledger_file_that_cant_be_read_keeps_no_yes_from_counting(self):
        (self.ws / 'telemetry/events/old-1.jsonl').mkdir()
        self.opens(SEND, self.YES)
        line = said(2, self.asks(DEPLOY, self.YES))
        self.opens(DEPLOY, self.YES, line)

    def test_a_merge_keeps_its_own_rule_and_its_yes_opens_no_other_gate(self):
        text = f'Yes, merge R1 at {"a" * 12}'
        yes = {'via': 'typed', 'msg_sha': approval.sha(text), 'msg_at': self.YES['timestamp']}
        for used, asked, opens in (('send to client', event.MERGE_GATE, True), (event.MERGE_GATE, 'send to client', False)):
            line = {'ev': 'approve', 'gate': used, 'key': 'R1', binding.MARK: True, **yes}
            why = binding.reader(self.ws, asked, 'R1', None, [line])(yes, text)
            self.assertEqual(why is None, opens, why)

    def test_a_large_ledger_and_forty_used_yeses_keep_the_check_fast(self):
        yeses = [said(n, 'Yes, send refund-letter') for n in range(1, 41)]
        for n in range(1, 41):
            self.opens(SEND, *yeses[:n])
        row = json.dumps({'ts': '2026-01-04T00:00:00Z', 'ev': 'touch', 'sid': 'old-1', 'event_id': 'x' * 32, 'text': 'filler ' * 30}) + '\n'
        self.put('telemetry/events/old-1.jsonl', row * (75 * 2 ** 20 // len(row)))
        began = time.monotonic()
        self.opens(SEND, *yeses)
        self.asks(DEPLOY, *yeses)
        self.assertLess(time.monotonic() - began, 5)


class TheWordsTwoGatesAlwaysNeed(Case):
    def report(self):
        self.put('sessions/refund-letter/qa-report.md', '## Pass 1\n\nVerdict: SKIPPED: no way to check it now, the test site is down\n')

    def test_closing_without_qa_takes_a_yes_that_says_qa(self):
        self.report()
        line = self.asks(CLOSE, said(1, 'Yes, close refund-letter as done'), says='says "without QA"')
        self.opens(CLOSE, said(1, 'Yes, close refund-letter as done'), said(2, line))
        self.assertTrue(event.skip_approved(self.ws, 'refund-letter'))

    def test_only_words_that_say_the_check_is_left_out_close_without_qa(self):
        for text in ('Yes, deploy {} to QA', 'Yes, send {}, QA passed', 'Yes, send {} to the QA team', 'Yes, close {}, QA is done', 'Yes, send {}, it came through without QA problems',
                     'Yes, close {} without skipping QA', "Yes, close {} but don't skip QA", 'Yes, close {}, not without QA', 'Yes, close {}, never skip QA', 'Yes, close {}. QA was skipped.'):
            with self.subTest(text):
                self.assertFalse(binding.names_gate(text.format('refund-letter'), event.SKIP_GATE, 'refund-letter'))
        for text in ('Yes, close {} as done without QA', 'Yes, close {}, QA skipped', 'Yes, skip QA for {}', 'yes, close {} without qa please', 'Approved {}: close it, QA skipped',
                     'Yes, skip the QA and close {}', 'Yes, close {} without QA', 'Yes, close {}, QA was skipped'):
            with self.subTest(text):
                self.assertTrue(binding.names_gate(text.format('refund-letter'), event.SKIP_GATE, 'refund-letter'))

    def test_the_word_inside_the_subject_does_not_count(self):
        for gate, keys in ((event.SKIP_GATE, ('qa-dashboard', 'fix-qa', 'ACME.qa', 'qa', 'without', 'skipped')), (event.OWNER_GATE, ('validate-form', 'validate'))):
            for key in keys:
                with self.subTest(key):
                    self.assertFalse(binding.names_gate(f'Yes, send {key} to the client', gate, key))
                    self.assertTrue(binding.names_gate(binding.line_for(gate, key), gate, key))

    def test_an_older_record_of_a_skipped_qa_stands(self):
        self.report()
        common.append(self.ws, self.sid, {'ev': 'approve', 'gate': event.SKIP_GATE, 'by': 'Robin Vale', 'via': 'typed', 'key': 'refund-letter', 'msg_sha': 'a'})
        self.opens(CLOSE)


class ThePrintedLine(unittest.TestCase):
    NAMES = ('refund-letter', 'W-1', 'no-item', 'do-not-send', 'stop-loss', 'cancel-order', 'if-then', 'after-sales', 'qa', 'validate', 'only-new', 'a.b', 'yes')

    def test_it_is_a_yes_for_the_gate_whatever_the_subject_is_called(self):
        for gate in ('send to client', event.SKIP_GATE, event.OWNER_GATE):
            for name in self.NAMES:
                with self.subTest(gate=gate, name=name):
                    line = binding.line_for(gate, name)
                    self.assertEqual(approval.verdict(line, name), 'yes')
                    self.assertTrue(gate == 'send to client' or binding.names_gate(line, gate, name))


class TheBridge(test_approval.Bridge):
    extra = GATES

    def test_one_reply_opens_one_gate_and_a_new_one_the_next(self):
        self.asks(self.ASK, self.reply('yes'))
        self.assertIsNone(self.bash(f'{SEND} # ask-yes 17'))
        self.assertIsNone(self.bash(f'{SEND} # ask-yes 17'))
        self.assertIn(OTHER, self.bash(f'{DEPLOY} # ask-yes 17'))
        again, line = {**self.ASK, 'key': 'q2'}, binding.line_for('deploy to production', 'refund-letter')
        self.asks(self.ASK, self.reply('yes'), again, {**self.reply(line), 'key': 'q2', 'id': '18'})
        self.assertIsNone(self.bash(f'{DEPLOY} # ask-yes 18'))

    def test_the_printed_line_and_one_word_more_is_no_longer_that_line(self):
        self.asks(self.ASK, self.reply(binding.line_for('send to client', 'refund-letter') + ' once Sam agrees'))
        self.assertIn('is not a yes', self.bash(f'{SEND} # ask-yes 17'))


class APathInTheYes(Case):
    extra = GATES + 'outside: ask-first\n'

    def setUp(self):
        super().setUp()
        temp = mock.patch.object(hooks, 'temp_dirs', return_value=[str(Path(self.tmp.name) / 'temp')])
        temp.start()
        self.addCleanup(temp.stop)
        self.top = Path(self.tmp.name) / 'elsewhere'
        self.table, self.namesake = self.top / 'a' / 'table.csv', self.top / 'b' / 'table.csv'

    def write(self, path, *lines):
        return self.gate('Write', {'file_path': str(path), 'content': 'x'}, *lines)

    def test_a_yes_with_a_path_writes_that_file_and_not_one_of_the_same_name(self):
        for text in (f'Yes, write {self.table}', f'Yes, write `{self.table}`.', 'Yes, write a/table.csv', f'Yes, write "{self.table}" as shown'):
            with self.subTest(text):
                yes = said(1, text)
                why = self.write(self.namesake, yes)
                self.assertIn('names another path', why or 'opened')
                self.assertIsNone(self.write(self.table, yes))
                self.assertIsNone(self.write(self.table, yes))

    def test_a_path_only_mentioned_beside_the_yes_opens_nothing(self):
        yes = said(1, f'Yes, write {self.table}. It replaces the old {self.namesake}\n> Yes, write {self.namesake}\nThe log says "yes, write {self.namesake}" here')
        self.assertIsNotNone(self.write(self.namesake, yes))
        self.assertIsNone(self.write(self.table, yes))

    def test_a_folder_with_a_space_is_read_whole(self):
        one, other = self.top / 'My a' / 'table.csv', self.top / 'a' / 'table.csv'
        self.assertIsNotNone(self.write(other, said(1, f'Yes, write {one}')))
        self.assertIsNone(self.write(one, said(1, f'Yes, write {one}')))

    def test_a_yes_with_the_name_alone_and_one_with_both_paths_open_as_before(self):
        self.assertIsNone(self.write(self.table, said(1, 'Yes, write table.csv')))
        self.assertIsNone(self.write(self.namesake, said(1, 'Yes, write table.csv')))
        both = said(2, f'Yes, write {self.table} and {self.namesake}')
        self.assertIsNone(self.write(self.table, both))
        self.assertIsNone(self.write(self.namesake, both))


class TheStepsOfAnUpgrade(unittest.TestCase):
    def test_each_name_a_step_waits_for_is_one_a_yes_can_open(self):
        found = 0
        for version, steps in upgrade.releases():
            for name in {n for step in steps if 'file' in step for n in [upgrade.step_line(version, step, '')[1]] if n}:
                self.assertEqual(approval.check(name, approval.shortest_yes(name))[0], 0, name)
                found += 1
        self.assertGreater(found, 3)


if __name__ == '__main__':
    unittest.main()
