#!/usr/bin/env python3
import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402
import run  # noqa: E402
import severity  # noqa: E402

SEEDS = HERE.parent / 'seeds'


def prompt(pid, text='carry on', **extra):
    return {'type': 'user', 'promptId': pid, 'message': {'content': text}, **extra}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.top = Path(self.tmp.name)
        self.ws = testenv.workspace(self.top / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def open(self, subject='refund-letter', session='c1'):
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'card', '--subject', subject, '--session', session])
        return common.active(self.ws, session)[0]

    def touches(self, sid):
        return [e for e in common.session_events(self.ws, sid) if e.get('ev') == 'touch']

    def lines(self, *rows):
        f = self.top / 't.jsonl'
        f.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        return str(f)


class PromptClass(unittest.TestCase):
    def test_a_prompt_is_classed_by_what_its_transcript_line_says(self):
        for row, want in ((prompt('p', origin={'kind': 'human'}), 'human'),
                          (prompt('p', origin={'kind': 'peer'}), 'peer'),
                          (prompt('p', origin={'kind': 'task-notification'}), 'notification'),
                          (prompt('p', scheduledTaskId='t1'), 'loop'),
                          (prompt('p', '<task-notification>done</task-notification>'), 'notification'),
                          (prompt('p'), 'human'),
                          (prompt('p', '/compact'), None),
                          (prompt('p', isMeta=True), None),
                          (prompt('p', isCompactSummary=True), None),
                          ({'type': 'user', 'promptId': 'p', 'message': {'content': [{'type': 'tool_result', 'content': 'x'}]}}, None)):
            self.assertEqual(hooks.prompt_class(row), want, row)

    def test_a_prompt_of_several_blocks_is_read_by_its_text_blocks_alone(self):
        picture = {'type': 'image', 'text': '<task-notification>', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': 'AAAA'}}
        said = lambda t: {'type': 'text', 'text': t}  # noqa: E731
        for blocks, want in (([picture, said('look at this')], 'human'),
                             ([picture, said('<task-notification>done</task-notification>')], 'notification'),
                             ([said('look at this'), picture, said('and this')], 'human'),
                             ([picture, said('/compact')], None),
                             ([picture], None),
                             ([picture, said(None), said(7), said('look at this')], 'human'),
                             ([picture, {'type': 'tool_result', 'content': 'x'}], None)):
            self.assertEqual(hooks.prompt_class({'type': 'user', 'promptId': 'p', 'message': {'content': blocks}}), want, blocks)


class Touch(Case):
    def test_no_open_session_means_no_touch_and_no_file(self):
        hooks.touch({'cwd': str(self.ws), 'session_id': 'c1'})
        self.assertEqual(common.ledger_files(self.ws), [])

    def test_a_sitting_with_no_record_is_told_to_open_one_until_it_has(self):
        said = (hooks.touch({'cwd': str(self.ws), 'session_id': 'q1'}) or {}).get('say', '')
        self.assertIn('no record is open for this sitting', said)
        self.assertIn('kind adhoc', said)
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'opening-hours', '--session', 'q1'])
        self.assertIsNone(hooks.touch({'cwd': str(self.ws), 'session_id': 'q1'}))
        hooks.gate_why({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}, 'cwd': str(self.ws), 'session_id': 'q1'})
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['close', '--ws', str(self.ws), '--outcome', 'no-action', '--session', 'q1'])
        self.assertIsNone(hooks.touch({'cwd': str(self.ws), 'session_id': 'q1'}))
        self.assertIn('leaves a record', (HERE.parent / 'seeds/AGENTS.md').read_text())
        self.assertNotIn('is just a question', (HERE.parent / 'seeds/AGENTS.md').read_text())

    def test_a_prompt_with_no_transcript_is_one_untagged_touch_of_unknown_origin(self):
        sid = self.open()
        self.assertIsNone(hooks.touch({'cwd': str(self.ws), 'session_id': 'c1'}))
        (t,) = self.touches(sid)
        self.assertEqual((t['cause'], t['kind'], t['who'], t.get('prompt_origin')), ('untagged', 'card', 'Robin Vale', None))

    def test_the_origin_is_read_from_the_prompts_own_line_past_the_offset(self):
        sid = self.open()
        path = self.lines(prompt('p0', origin={'kind': 'human'}), prompt('p1', origin={'kind': 'peer'}))
        hooks.resolve_touch(str(self.ws), sid, 'card', path, 'p1', '0', '2026-01-05T09:00:00Z', wait=0)
        (t,) = self.touches(sid)
        self.assertEqual((t['prompt_origin'], t['ts'], t['cause']), ('peer', '2026-01-05T09:00:00Z', 'untagged'))

    def test_a_prompt_with_no_class_is_not_a_touch_and_an_unseen_one_is_a_touch_of_unknown_origin(self):
        sid = self.open()
        path = self.lines(prompt('p1', '/compact'))
        hooks.resolve_touch(str(self.ws), sid, 'card', path, 'p1', '0', '2026-01-05T09:00:00Z', wait=0)
        self.assertEqual(self.touches(sid), [])
        hooks.resolve_touch(str(self.ws), sid, 'card', path, 'p2', '0', '2026-01-05T09:01:00Z', wait=0)
        self.assertNotIn('prompt_origin', self.touches(sid)[0])

    def test_a_prompt_with_a_transcript_is_resolved_by_a_detached_child_so_the_prompt_never_waits(self):
        sid, seen = self.open(), []
        path = self.lines(prompt('p0'))
        with mock.patch.object(hooks, 'detach', lambda argv, log, given='': seen.append(argv)):
            hooks.touch({'cwd': str(self.ws), 'session_id': 'c1', 'transcript_path': path, 'prompt_id': 'p1'})
        self.assertEqual(self.touches(sid), [])
        self.assertEqual(seen[0][3:9], ['touch-resolve', str(self.ws), sid, 'card', path, 'p1'])
        self.assertEqual(int(seen[0][9]), Path(path).stat().st_size)

    def test_only_a_persons_prompts_wait_for_a_cause_at_close(self):
        sid = self.open()
        for origin in ('human', 'human', 'loop', 'notification', None):
            hooks.write_touch(self.ws, sid, 'card', origin, None)
        self.assertEqual(event.untagged(common.session_events(self.ws, sid)), 3)
        said = '\n'.join(event.report(self.ws))
        self.assertIn('prompts by origin: human 2, loop 1, notification 1, unknown 1', said)


class TypedDuringATurn(Case):
    HUMAN, PEER, NOTICE = {'kind': 'human'}, {'kind': 'peer'}, {'kind': 'task-notification'}

    def setUp(self):
        super().setUp()
        self.sid = self.open()

    def queued(self, text='use the new form', uid='q1', origin=HUMAN, line=None, **over):
        told = {} if origin is None else {'origin': origin}
        return {'type': 'attachment', 'uuid': f'a-{uid}', **(line or {}), 'attachment': {
            'type': 'queued_command', 'prompt': text, 'commandMode': 'prompt', 'source_uuid': uid, **told, **over}}

    def result(self, pid='p1'):
        return {'type': 'user', 'uuid': 'r1', 'promptId': pid, 'message': {'content': [{'type': 'tool_result', 'content': 'x'}]}}

    def began(self, origin=HUMAN):
        return prompt('p1', 'start on the letter', uuid='u0', origin=origin)

    def hook(self, before, after, text='use the new form', pid='p1', wait=0, ts='2026-01-05T09:00:00Z'):
        path = self.lines(*before)
        offset = Path(path).stat().st_size
        self.lines(*before, *after)
        said = None if text is None else hooks.hash_of_words(text)
        old = {t['event_id'] for t in self.touches(self.sid)}
        hooks.resolve_touch(str(self.ws), self.sid, 'card', path, pid, str(offset), ts, wait=wait, said=said)
        return [t.get('prompt_origin') for t in self.touches(self.sid) if t['event_id'] not in old]

    def fresh(self):
        (common.state_dir(self.ws) / f'counted.{self.sid}').unlink(missing_ok=True)

    def test_a_message_typed_during_a_turn_is_one_touch_of_a_person_whatever_id_the_hook_got(self):
        for text in ('use the new form', None):
            for pid in ('p1', 'p2'):
                for origin, after in ((self.HUMAN, [self.queued(), self.result()]), (self.HUMAN, [self.result(), self.queued()]),
                                      (self.HUMAN, [self.queued()]), (self.NOTICE, [self.queued()]), (self.PEER, [self.queued()]),
                                      (self.PEER, [prompt(pid, 'use the new form', uuid='q1', origin=self.HUMAN)])):
                    self.fresh()
                    self.assertEqual(self.hook([self.began(origin)], after, text, pid), ['human'], (text, pid, origin, after))

    def test_what_no_person_typed_keeps_its_own_origin_during_a_turn(self):
        for text in ('use the new form', None):
            for pid in ('p1', 'p2'):
                for row, want in ((self.queued(origin=self.PEER), ['peer']), (self.queued(origin=self.NOTICE), ['notification']),
                                  (self.queued(commandMode='task-notification'), ['notification']),
                                  (self.queued(origin=None, scheduledTaskId='t1'), ['loop']), (self.queued(scheduledTaskId='t1'), ['loop']),
                                  (self.queued(line={'scheduledTaskId': 't1'}), ['loop']), (self.queued(origin=None, promptSource='sdk'), ['loop']),
                                  (self.queued(isMeta=True), []), (self.queued(line={'isMeta': True}), []),
                                  (self.queued(origin={'kind': 'coordinator'}), [None])):
                    self.fresh()
                    self.assertEqual(self.hook([self.began()], [row, self.result()], text, pid), want, (text, pid, row))

    def test_the_line_with_the_hooks_own_text_is_read_and_not_one_delivered_beside_it(self):
        beside = [self.queued('a worker is done', 'q0', self.NOTICE), self.queued()]
        for after in (beside, beside[::-1]):
            self.fresh()
            self.assertEqual(self.hook([self.began()], after), ['human'])
            self.assertEqual(self.hook([self.began()], after, 'a worker is done'), ['notification'])
        self.assertEqual(self.hook([self.began()], [self.queued('use  the\nnew form', 'q5')]), ['human'])
        self.assertEqual(self.hook([self.began()], [self.queued([{'type': 'text', 'text': 'use the new form'}, {'type': 'image'}], 'q6')]), ['human'])

    def test_a_message_stored_twice_or_a_hook_run_twice_counts_once(self):
        row, own = self.queued(), prompt('p2', 'use the new form', uuid='q1', origin=self.HUMAN)
        far = [self.queued('other work', f'x{n}', self.NOTICE) for n in range(200)]
        for second in ('p1', 'p2'):
            self.fresh()
            self.assertEqual(self.hook([self.began()], [row, own]), ['human'])
            self.assertEqual(self.hook([self.began()], [row, own], pid=second), [])
            self.assertEqual(self.hook([self.began(), row, *far], [{**own, 'promptId': second}], pid=second), [])
            self.assertEqual(self.hook([self.began(), row], [self.result()], pid='p1'), [])
            self.assertEqual(self.hook([self.began()], [row, own], pid='p2', ts='2026-01-05T09:00:07Z'), [])

    def test_the_same_words_typed_twice_are_two_messages(self):
        twice = [self.queued('go on', 'q1'), self.queued('go on', 'q2')]
        self.assertEqual([self.hook([self.began()], twice, 'go on') for _ in range(3)], [['human'], ['human'], []])

    def test_the_same_words_not_delivered_in_time_still_count_with_the_origin_of_the_turn(self):
        first, noise = self.queued('go on', 'q1'), self.queued('done', 'n1', self.NOTICE)
        for origin, want in ((self.HUMAN, 'human'), (self.PEER, 'peer')):
            for before, after in (([first], []), ([first, noise], []), ([first], [noise]), ([], [first]), ([], [noise, first])):
                self.fresh()
                began = [self.began(origin)]
                self.assertEqual(self.hook(began, [*before, *after], 'go on'), ['human'])
                self.assertEqual(self.hook([*began, *before], after, 'go on', ts='2026-01-05T09:00:03Z'), [want], (before, after))
                self.assertEqual(self.hook([*began, *before, *after], [self.queued('go on', 'q2')], 'go on', ts='2026-01-05T09:00:20Z'), ['human'])

    def test_a_message_delivered_before_the_hook_looked_is_read_in_its_own_turn_alone(self):
        late, began = self.queued('go on', 'q1'), self.began(self.PEER)
        self.assertEqual(self.hook([began, late], [], 'go on'), ['human'])
        self.assertEqual(self.hook([began, late], [], 'go on'), [])
        self.fresh()
        self.assertEqual(self.hook([late, began], [], 'go on'), ['peer'])

    def test_only_a_prompt_counts_as_typed_and_the_origin_of_the_turn_is_not_the_messages(self):
        for mode in ('bash', None, ['prompt']):
            self.assertEqual(self.hook([self.began(self.PEER)], [self.queued(commandMode=mode)]), ['peer'], mode)
        self.assertEqual(self.hook([self.began(self.PEER)], [self.queued(uid='q2', origin=None, turnOrigin='scheduled')]), ['loop'])
        self.assertEqual(self.hook([self.began(self.NOTICE)], [self.queued(uid='q3', line={'turnOrigin': 'scheduled'})]), ['human'])

    def test_two_hooks_at_once_count_one_message_once(self):
        ref, note = 'q1', common.state_dir(self.ws) / f'counted.{self.sid}'
        note.parent.mkdir(parents=True, exist_ok=True)
        got = []
        with open(note, 'ab') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            other = threading.Thread(target=lambda: got.append(hooks.first_count(self.ws, self.sid, ref, 'b')))
            other.start()
            time.sleep(.2)
            self.assertEqual(got, [])
            held.write(f"{hashlib.sha256(b'q1').hexdigest()} {hashlib.sha256(b'a').hexdigest()}\n".encode())
            held.flush()
        other.join()
        self.assertEqual(got, ['before'])
        with open(note, 'ab') as held, mock.patch.object(hooks, 'COUNT_WAIT', .05):
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(hooks.first_count(self.ws, self.sid, ref, 'b'), 'new')

    def test_the_note_is_its_owners_alone_stays_small_and_goes_when_the_record_ends(self):
        note = common.state_dir(self.ws) / f'counted.{self.sid}'
        with mock.patch.object(hooks, 'COUNT_KEEP', 3):
            for n in range(20):
                self.assertEqual(hooks.first_count(self.ws, self.sid, f'q{n}', 'a'), 'new')
                self.assertEqual(hooks.first_count(self.ws, self.sid, f'q{n}', 'a'), 'this run')
                self.assertLessEqual(len(note.read_text().splitlines()), 6)
        self.assertEqual(note.stat().st_mode & 0o777, 0o600)
        for how in (['--park', '--cause', 'approval-gate', '--note', 'waits'], ['--outcome', 'no-action']):
            self.assertTrue(note.exists())
            with contextlib.redirect_stdout(io.StringIO()):
                event.main(['close', '--ws', str(self.ws), '--session', 'c1', *how])
        self.assertFalse(note.exists())

    def test_where_the_transcript_cannot_tell_the_origin_stays_what_it_was(self):
        untold = self.queued(origin=None)
        mixed = [self.queued('a', 'q8'), self.queued('b', 'q9', self.PEER)]
        for after, text in (([], 'use the new form'), ([untold], 'use the new form'), ([untold], None), (mixed, None), ([self.queued('other')], 'use the new form')):
            for origin, want in ((self.HUMAN, 'human'), (self.NOTICE, 'notification'), (self.PEER, 'peer')):
                self.assertEqual(self.hook([self.began(origin)], after, text), [want], (after, text))
            self.assertEqual(self.hook([self.began()], [*after, self.result()], text), [])
            self.assertEqual(self.hook([self.began()], after, text, 'p2'), [None])

    def test_a_prompt_between_turns_is_read_from_its_own_line_whatever_was_delivered_beside_it(self):
        late = self.queued('typed before', 'q4')
        self.assertEqual(self.hook([self.began()], [late, prompt('p2', 'a worker says hello', uuid='u2', origin=self.PEER)], 'a worker says hello', 'p2'), ['peer'])
        self.assertEqual(self.hook([self.began()], [late, prompt('p3', '/compact', uuid='u3')], '/compact', 'p3'), [])

    def test_odd_lines_neither_stop_the_reading_nor_count(self):
        odd = [prompt('p1', origin=7), prompt('p1', origin={'kind': ['human']}), {**prompt('p1'), 'message': 'x'}, {**prompt('p1'), 'message': [1]}]
        for row in odd:
            hooks.prompt_class(row)
        rows = [self.queued(origin=o, uid=u) for o in ('human', ['human'], 7, {}, {'kind': ['human']}, {'kind': None}) for u in ('q', 7, None, ['q'])]
        rows += [self.queued(p) for p in (None, 7, {'text': 'use the new form'}, ['use the new form'])] + [{'type': 'attachment', 'attachment': 7}]
        path = self.lines(self.began(self.NOTICE), *rows)
        with open(path, 'ab') as fh:
            fh.write(b'{"type":"attachment","queued_command":' + b'[' * 200000 + b'\n"queued_command" \xff\xfe\n["queued_command"]\n')
            fh.write(json.dumps(self.queued('half \ud800', 'q3')).encode() + b'\n' + json.dumps(self.queued()).encode())
        offset = len(json.dumps(self.began(self.NOTICE))) + 1
        for said in (hooks.hash_of_words('use the new form'), hooks.hash_of_words('half \ud800')):
            hooks.resolve_touch(str(self.ws), self.sid, 'card', path, 'p1', str(offset), '2026-01-05T09:00:00Z', wait=0, said=said)
        self.assertEqual([t['prompt_origin'] for t in self.touches(self.sid)], ['human', 'human'])

    def test_a_note_that_cannot_be_kept_loses_no_touch(self):
        note = common.state_dir(self.ws) / f'counted.{self.sid}'
        note.parent.mkdir(parents=True, exist_ok=True)
        note.symlink_to(self.top / 'elsewhere')
        self.assertEqual(self.hook([self.began(self.PEER)], [self.queued()]), ['human'])
        self.assertFalse((self.top / 'elsewhere').exists())
        note.unlink()
        os.mkfifo(note)
        self.assertEqual(self.hook([self.began(self.PEER)], [self.queued()]), ['human'])

    def test_the_child_gets_a_mark_of_the_words_by_a_pipe_and_nothing_of_them_as_an_argument(self):
        seen, marks = [], []
        path = self.lines(self.began(self.PEER))
        with mock.patch.object(hooks, 'detach', lambda argv, log, given='': (seen.append(argv), marks.append(given))):
            hooks.touch({'cwd': str(self.ws), 'session_id': 'c1', 'transcript_path': path, 'prompt_id': 'p1', 'prompt': 'use the new form'})
            for odd in (None, 7, ' ', ['x']):
                hooks.touch({'cwd': str(self.ws), 'session_id': 'c1', 'transcript_path': path, 'prompt_id': 'p1', 'prompt': odd})
        self.assertEqual(marks, [hooks.hash_of_words('use the new form'), '', '', '', ''])
        self.assertFalse([a for a in seen[0] if 'new form' in a or marks[0] in a])
        self.lines(self.began(self.PEER), self.queued('noise', 'q0', self.NOTICE), self.queued())
        hooks.detach(seen[0], self.top / 'log', given=marks[0])
        until = time.monotonic() + 20
        while not self.touches(self.sid) and time.monotonic() < until:
            time.sleep(.05)
        self.assertEqual([t['prompt_origin'] for t in self.touches(self.sid)], ['human'])


SHAPED = """**Closed the refund letter.**

**Needs you:**
{items}

**What changed**
The letter went out.
"""


class NeedsYou(Case):
    def stop(self, text, **extra):
        return hooks.needs_you({'cwd': str(self.ws), 'session_id': 'c1', 'last_assistant_message': text, **extra})

    def test_a_bare_question_in_needs_you_blocks_the_stop_and_names_the_item(self):
        found = self.stop(SHAPED.format(items='1. The draft is in sessions/refund-letter.\n2. Should I send it today?'))
        self.assertIn('2. Should I send it today?', found['block'])
        self.assertNotIn('1. The draft', found['block'])

    def test_an_item_that_carries_its_consequence_passes(self):
        for item in ('1. Send it today: yes posts it before the deadline, no waits to Monday. Your call.',
                     '1. Which way do I go on the wording? I recommend the short one because the long one repeats the offer.',
                     'nothing'):
            self.assertIsNone(self.stop(SHAPED.format(items=item)), item)

    def test_the_shapes_the_rule_was_first_written_for(self):
        for text in ('**Needs you:**\n1. Should I redeploy the test site after the rebase?\n\nDetail below.',
                     '**\u2b50\ufe0f Needs you:** Do you want the eight-digit table used as-is?',
                     '**Needs you:**\n1. Send the first review now.\n2. Shall I retarget the second off the merged branch?'):
            self.assertTrue(hooks.bare_asks(text), text)
        for text in ('**Needs you:** nothing for this QA pass.',
                     '**Needs you:** Review the privacy failures below before sharing.',
                     '**Needs you:**\n1. Should I redeploy? Yes costs one pipeline run, no leaves the gate detached from the head.',
                     '**Needs you:** nothing.\n\n**Detail**\nShould I have run the suite here?'):
            self.assertEqual(hooks.bare_asks(text), [], text)

    def test_a_question_on_the_header_line_with_no_list_is_an_item_too(self):
        self.assertTrue(self.stop('**Done.**\n\n**Needs you:** want me to send it?\n'))

    def test_no_needs_you_block_and_a_second_stop_are_let_through(self):
        self.assertIsNone(self.stop('Sent. Should I also file it?'))
        self.assertIsNone(self.stop(SHAPED.format(items='1. Should I send it?'), stop_hook_active=True))

    def test_the_last_reply_is_read_from_the_transcript_when_the_event_carries_none(self):
        path = testenv.transcript(self.top / 't.jsonl', ('agent-said', SHAPED.format(items='1. Can I delete the old drafts?')),
                                  ('wrote', self.ws / 'a.md'))
        self.assertTrue(hooks.needs_you({'cwd': str(self.ws), 'transcript_path': path}))

    def test_each_turn_with_a_block_leaves_one_log_row_and_log_mode_never_blocks(self):
        self.stop(SHAPED.format(items='1. Should I send it?'))
        rows = [json.loads(l) for l in (common.state_dir(self.ws) / 'hook-log.jsonl').read_text().splitlines()]
        self.assertEqual([(r['hook'], r['verdict'], r['blocked'], r['items']) for r in rows], [('needs-you', 'bare-ask', True, 1)])
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + 'hooks:\n  needs-you: log\n')
        self.assertIsNone(self.stop(SHAPED.format(items='1. Should I send it?')))


class LateAsk(Case):
    stop = NeedsYou.stop
    LONG = 'Detail of the work. ' * 90
    HEAD = '**Merged the export fix.**\n\n'

    def rows(self):
        f = common.state_dir(self.ws) / 'hook-log.jsonl'
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def test_a_long_answer_that_asks_at_the_end_with_no_needs_you_is_sent_back_with_the_shape(self):
        found = self.stop(self.HEAD + self.LONG + '\n\nShould I go ahead with the second option?')
        self.assertIn('Needs you', found['block'])
        self.assertIn('headline', found['block'])
        self.assertEqual([(r['hook'], r['verdict'], r['blocked']) for r in self.rows()], [('needs-you', 'trailing-ask', True)])

    def test_the_ask_may_sit_anywhere_in_the_last_paragraph(self):
        self.assertTrue(self.stop(self.HEAD + self.LONG + '\n\nDo you want the second option? It costs a rerun.'))

    def test_a_needs_you_block_below_the_first_labelled_block_is_late(self):
        late = self.HEAD + '**What changed**\n' + self.LONG + '\n\n**Needs you:**\n1. Send it today: yes posts it, no waits. Your call.\n\nWant me to send it?'
        self.assertTrue(self.stop(late))
        heading = self.HEAD + '## Detail\n' + self.LONG + '\n\n**Needs you:** nothing\n\nShould I also file it?'
        self.assertTrue(self.stop(heading))

    def test_a_second_stop_in_the_same_turn_passes(self):
        self.assertIsNone(self.stop(self.HEAD + self.LONG + '\n\nShould I go ahead?', stop_hook_active=True))

    def test_short_well_shaped_or_asking_nothing_passes(self):
        for text in ('Should I go ahead?',
                     self.HEAD + '**Needs you:** nothing\n\n**Detail**\n' + self.LONG + '\n\nShould I also file it?',
                     self.HEAD + '**Needs you:**\n1. Send it today: yes posts it, no waits. Your call.\n\n**Detail**\n'
                     + self.LONG + '\n\nWant me to send it?',
                     self.HEAD + self.LONG + '\n\nDone.'):
            self.assertIsNone(self.stop(text), text[-60:])
        self.assertFalse([r for r in self.rows() if r['verdict'] == 'trailing-ask'])

    def test_log_mode_logs_the_late_ask_once_and_lets_it_through(self):
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + 'hooks:\n  needs-you: log\n')
        self.assertIsNone(self.stop(self.HEAD + self.LONG + '\n\nShould I go ahead with the second option?'))
        self.assertEqual([(r['hook'], r['verdict'], r['blocked']) for r in self.rows()], [('needs-you', 'trailing-ask', False)])


class ControllerNeedsYou(Case):
    stop = NeedsYou.stop
    rows = LateAsk.rows
    PLAIN = 'Dispatched the third item and checked the register.'

    def opened(self, kind):
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', kind, '--subject', 'epic', '--session', 'c1'])

    def test_a_controller_turn_with_no_block_is_sent_back_once_at_any_length(self):
        self.opened('run')
        for text in (self.PLAIN, 'Detail of the work. ' * 90):
            found = self.stop(text)
            self.assertIn('Needs you: nothing', found['block'])
        self.assertEqual([(r['verdict'], r['blocked']) for r in self.rows()], [('missing', True)] * 2)

    def test_needs_you_nothing_passes_for_a_controller(self):
        self.opened('run')
        self.assertIsNone(self.stop('**\u2b50\ufe0f Needs you:** nothing'))

    def test_other_kinds_and_no_session_keep_the_old_rule(self):
        self.assertIsNone(self.stop(self.PLAIN))
        for kind in ('card', 'adhoc', 'triage', 'review', 'monitor'):
            self.opened(kind)
            self.assertIsNone(self.stop(self.PLAIN), kind)
        self.assertEqual(self.rows(), [])

    def test_the_second_try_is_never_sent_back_and_is_logged_as_a_retry(self):
        self.opened('run')
        self.assertIsNone(self.stop(self.PLAIN, stop_hook_active=True))
        self.assertEqual([(r['verdict'], r['retry'], r['blocked']) for r in self.rows()], [('missing', True, False)])

    def test_log_mode_lets_a_controller_turn_through_and_logs_it_unblocked(self):
        self.opened('run')
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + 'hooks:\n  needs-you: log\n')
        self.assertIsNone(self.stop(self.PLAIN))
        self.assertEqual([(r['verdict'], r['blocked']) for r in self.rows()], [('missing', False)])


class IdleRun(Case):
    stop = NeedsYou.stop
    rows = LateAsk.rows
    opened = ControllerNeedsYou.opened
    NOTHING = '**Merged the third item.**\n\n**Needs you:** nothing'

    def setUp(self):
        super().setUp()
        self.opened('run')

    def records(self, items, *moves, blockers=()):
        its = run.Run(self.ws, 'epic')
        ledger = {i: {**dict.fromkeys(run.LEDGER_CELLS, ''), 'title': 'a made-up item', 'needs': needs} for i, needs in items.items()}
        log = [f'2026-01-05T09:00Z {item} Open -> {to}  made up' for item, to in moves]
        rows = [{'id': str(n), 'missing': 'a test key', 'items': item, 'owner': 'Robin Vale', 'resume': 'the key is there', 'status': status}
                for n, (item, status) in enumerate(blockers, 1)]
        its.dir.mkdir(parents=True, exist_ok=True)
        for name, text in its.render(ledger, log, rows).items():
            its.files[name].write_text(text)
        lines = ''.join(f'- {i}: none\n' for i in items)
        (its.dir / 'readiness.md').write_text('# Readiness: epic   2026-01-05   Verdict: READY\n\n' + '\n'.join(
            f'## {part}\n{lines}' for part in ('Hosts', 'Domain values', 'Gates')))
        return its

    def mode(self, value):
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + f'hooks:\n  needs-you: {value}\n')

    def test_nothing_needed_while_an_item_could_start_is_sent_back_and_names_the_item(self):
        self.records({'W-1': '', 'W-2': 'W-1', 'W-3': 'W-2'}, ('W-1', 'Merged'))
        said = self.stop(self.NOTHING)['block']
        self.assertTrue(said.startswith('W-2 could start'), said)
        self.assertEqual([(r['verdict'], r['blocked']) for r in self.rows()], [('idle', True)])

    def test_each_spelling_of_nothing_is_read(self):
        self.records({'W-1': ''})
        for text in ('**Needs you:** nothing', '**Needs you:** nothing.', '**Needs you:** **nothing**', '**Needs you:** Nothing for this pass.',
                     '**Needs you:**\nnothing', '**Needs you:**\n\nNothing.', '**Needs you:**\n- nothing', '**Needs you:**\n1. nothing right now.',
                     '**Needs you**: nothing', '**\u2b50\ufe0f Needs you:** nothing', '\u2b50\ufe0f **Needs you:** nothing needed from you',
                     '**Needs you:** nothing\n**Detail** merged one item.', '**Needs you:** nothing\n\nW-1 is next.',
                     '**Needs you:** none', '**Needs you:** None.', '**Needs you:** none right now', '**Needs you:**\n- **None**'):
            self.assertIn('W-1 could start', (self.stop(text) or {}).get('block', ''), text)

    def sent_back(self, *texts):
        self.records({'W-1': ''})
        for text in texts:
            self.assertIn('W-1 could start', (self.stop(text) or {}).get('block', ''), text)

    def test_what_follows_a_blank_line_is_no_part_of_the_answer(self):
        self.sent_back('**Needs you:** nothing\n\n- W-7 merged, once its checks were green.\n- W-8 closed.',
                       '**Needs you:** nothing.\n\n1. Is W-7 done? Yes, it merged.',
                       '**Needs you:** nothing\n\nW-7 merged after its review.',
                       '**Needs you:**\n\nnothing\n\n- W-7 merged when its checks were green.')

    def test_nothing_with_more_words_on_its_line_is_nothing(self):
        self.sent_back('**Needs you:** nothing right now, the third item is merged.', '**Needs you:** nothing from you on this one.',
                       '**Needs you:** Nothing. The report of W-7 is in its record.', '**Needs you:**\n- **Nothing** new, W-7 merged.')

    def test_nothing_with_a_list_on_the_next_line_is_nothing(self):
        self.sent_back('**Needs you:** nothing to decide:\n- W-7 merged.\n- W-8 closed.', '**Needs you:**\nnothing\n1. W-7 merged.')

    def test_nothing_that_asks_or_says_what_holds_the_run_passes(self):
        self.records({'W-1': ''})
        for why in ('until Monday', 'unless you want W-1 today', 'W-1 can wait', 'W-1 waits for the freeze', 'waiting for the freeze', 'I hold W-1',
                    'the freeze holds W-1', 'W-1 is held', 'because of the freeze', 'W-1 starts after the freeze', 'not before Monday',
                    'once the freeze ends', 'W-1 starts when the freeze ends', 'the run is paused', 'a usage limit', 'W-1 is blocked',
                    'or is W-1 yours? I left it', 'want me to start W-1'):
            for text in (f'**Needs you:** nothing, {why}.', f'**Needs you:**\nNothing. {why.capitalize()}.', f'**Needs you:** nothing\n- W-7 merged.\n- {why}.'):
                self.assertNotIn('could start', (self.stop(text) or {}).get('block', ''), text)
        self.assertNotIn('idle', {r['verdict'] for r in self.rows()})

    def test_a_block_that_starts_with_a_decision_passes(self):
        self.records({'W-1': ''})
        for text in ('**Needs you:**\n1. Start W-1 today: yes costs one worker, no waits to Monday. Your call.',
                     '**Needs you:** nothing but a yes for the host of W-1.', '**Needs you:** nothing except the key.', '**Needs you:** none but a yes for the host of W-1.', '**Needs you:** the key for W-1. Nothing else.', '**Needs you:**\n1. The key for W-1.\n2. nothing more'):
            self.assertNotIn('could start', (self.stop(text) or {}).get('block', ''), text)

    def test_a_parked_item_could_start_once_its_blocker_is_cleared(self):
        self.records({'W-1': ''}, ('W-1', 'parked'), blockers=[('W-1', 'open 2026-01-05')])
        self.assertIsNone(self.stop(self.NOTHING))
        self.records({'W-1': ''}, ('W-1', 'parked'), blockers=[('W-1', 'cleared 2026-01-06')])
        self.assertIn('W-1 could start', self.stop(self.NOTHING)['block'])

    def test_three_items_are_named_and_the_rest_only_mentioned(self):
        self.records({f'W-{n}': '' for n in range(1, 4)})
        said = self.stop(self.NOTHING)['block']
        self.assertIn('W-1, W-2, W-3 could start', said)
        self.assertNotIn('and more', said)
        self.records({f'W-{n}': '' for n in range(1, 6)})
        said = self.stop(self.NOTHING)['block']
        self.assertIn('W-1, W-2, W-3 and more could start', said)
        self.assertNotIn('W-4', said)

    def test_a_worker_at_work_passes(self):
        for phase in ('Intake', 'Coding', 'Waiting review'):
            self.records({'W-1': '', 'W-2': ''}, ('W-1', phase))
            self.assertIsNone(self.stop(self.NOTHING), phase)

    def test_an_item_dispatched_and_still_open_counts_as_at_work(self):
        self.records({'W-1': '', 'W-2': ''})
        with mock.patch.object(run, 'last_dispatch', lambda ws, item: (1.0, self.top) if item == 'W-1' else None):
            self.assertIsNone(self.stop(self.NOTHING))

    def test_a_finished_run_and_one_whose_items_all_wait_pass(self):
        self.records({'W-1': '', 'W-2': 'W-1'}, ('W-1', 'Merged'), ('W-2', 'Done'))
        self.assertIsNone(self.stop(self.NOTHING))
        self.records({'W-1': '', 'W-2': 'W-1', 'W-3': 'X-9'}, blockers=[('W-1', 'open 2026-01-05')])
        self.assertIsNone(self.stop(self.NOTHING))

    def test_another_kind_of_session_reads_no_run(self):
        self.records({'W-1': ''})
        self.open('W-1', session='c2')
        with mock.patch.object(run, 'idle', side_effect=AssertionError):
            self.assertIsNone(self.stop(self.NOTHING, session_id='c2'))
        self.assertEqual([(r['verdict'], 'error' in r) for r in self.rows()], [('pass', False)])

    def test_a_second_stop_passes(self):
        self.records({'W-1': ''})
        self.assertIsNone(self.stop(self.NOTHING, stop_hook_active=True))
        self.assertEqual([(r['verdict'], r['retry'], r['blocked']) for r in self.rows()], [('idle', True, False)])

    def test_log_mode_logs_it_and_off_does_not_look(self):
        self.records({'W-1': ''})
        kept = (self.ws / 'workspace.yaml').read_text()
        self.mode('log')
        self.assertIsNone(self.stop(self.NOTHING))
        (self.ws / 'workspace.yaml').write_text(kept)
        self.mode('off')
        self.assertIsNone(self.stop(self.NOTHING))
        self.assertEqual([(r['verdict'], r['blocked']) for r in self.rows()], [('idle', False)])

    def test_a_workspace_without_the_run_mode_passes(self):
        self.records({'W-1': ''})
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + 'parts:\n  - mode-card\n')
        self.assertIsNone(self.stop(self.NOTHING))

    def test_records_that_are_missing_or_damaged_pass(self):
        for name in ('run-ledger', 'phase-log', 'blockers'):
            for damage in (None, b'\xff\xfe', b'<<<<<<< mine\n', b'| 1 | a test key |\n', b'2026-01-05T09:00Z W-1 Open\n'):
                f = self.records({'W-1': '', 'W-2': ''}).files[name]
                f.write_bytes(f.read_bytes() + damage) if damage else f.unlink()
                self.assertIsNone(self.stop(self.NOTHING), (name, damage))

    def test_a_check_that_fails_or_hangs_leaves_the_others_standing(self):
        self.records({'W-1': ''})
        late = self.NOTHING.replace('**Needs', '**Detail** first.\n\n**Needs') + '\n\n' + LateAsk.LONG + '\n\nShould I go ahead?'
        for failure in (OSError, hooks.OutOfTime):
            with mock.patch.object(run, 'idle', side_effect=failure):
                self.assertIsNone(self.stop(self.NOTHING))
                self.assertIn('headline', self.stop(late)['block'])


class RunAsks(Case):
    stop = NeedsYou.stop
    rows = LateAsk.rows
    opened = ControllerNeedsYou.opened
    mode = IdleRun.mode
    ASKS = '**Merged the third item.**\n\n**Needs you:**\n1. The test key for W-1.'
    NOTHING = IdleRun.NOTHING

    def setUp(self):
        super().setUp()
        self.opened('run')
        self.sid = common.active(self.ws, 'c1')[0]
        self.sign = common.proof_dir(self.ws) / 'asks/c1'

    def emit(self, ev, note, *more):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            event.main(['emit', '--ws', str(self.ws), '--sid', self.sid, '--kind', 'run', '--ev', ev, '--note', note,
                        *(('--cause', 'tooling') if ev == 'block' else ()), *more])
        return out.getvalue().strip()

    ASKING = ('pick the rounding:\n- per line\n- per invoice', '\n1. Send it today, your call:\n   - yes: it goes out\n   - no: it waits',
              'for your information, W-3 is merged.', 'approve 7', 'merge W-3', 'Not urgent: pick a colour',
              'No host is known for W-4', '\n| what | item |\n| --- | --- |\n| the key | W-1 |', '\u8bf7\u628a\u5bc6\u94a5\u7ed9\u6211', 'nichts',
              'W-1 waits for the build', 'nonetheless, the key for W-1')

    def test_anything_but_nothing_is_sent_back_once_while_the_ledger_has_no_open_ask(self):
        for asked in self.ASKING:
            with self.subTest(asked):
                said = self.stop(f'**Needs you:** {asked}')['block']
                self.assertIn('The ledger of this run has no open ask', said)
                self.assertIn(f'--sid {self.sid} --kind run --ev block --cause', said)
                self.assertIn('or write "Needs you: nothing"', said)
                self.assertIsNone(self.stop(f'**Needs you:** {asked}', stop_hook_active=True))
        self.assertIsNone(self.stop(self.NOTHING))
        self.assertEqual([(r['verdict'], r['blocked']) for r in self.rows()][:2], [('unlisted', True), ('unlisted', False)])

    def test_one_open_ask_is_enough_whatever_the_text_holds(self):
        self.emit('block', 'the test key for W-1')
        for asked in (*self.ASKING, '\n1. The key for W-1.\n2. The price list.'):
            self.assertIsNone(self.stop(f'**Needs you:** {asked}'), asked)

    def test_nothing_with_an_open_line_is_sent_back_once_with_its_key(self):
        self.assertIsNone(self.stop(self.NOTHING))
        key = self.emit('block', 'the test key for W-1')
        self.assertRegex(key, r'^ask-[0-9a-f]{8}$')
        said = self.stop(self.NOTHING)['block']
        self.assertIn(f'{key}  "the test key for W-1"', said)
        self.assertIn('--ev clear --note <key>', said)
        self.assertIsNone(self.stop(self.NOTHING, stop_hook_active=True))
        self.assertIsNone(self.stop('**Needs you:** nothing until the key is there'))
        self.emit('clear', key)
        self.assertIsNone(self.stop(self.NOTHING))

    def test_what_begins_with_nothing_is_never_unlisted_and_only_the_bare_word_is_uncleared(self):
        bare = ('nothing', 'Nothing.', '**nothing**', '_nothing_.', '\n\nnothing', '\n- nothing', '\n1. nothing.', '`nothing`', 'nothing\n\nW-1 is next.',
                'none', 'None.', '**None**', '\n- none')
        more = ('nothing: W-1 waits for the nightly build', 'nothing new: still the key for W-1', 'nothing until you merge W-3', 'nothing but a yes for W-1',
                'nothing right now', 'nothing, W-3 is merged', 'nothing?', 'nothing\n- W-3 is merged.', '\n1. nothing more\n2. the list', 'nothing \u7121',
                'none right now', 'none: W-1 waits for the build')
        for text in (*bare, *more):
            self.assertIsNone(self.stop(f'**Needs you:** {text}'), text)
        self.assertFalse(self.sign.exists())
        self.emit('block', 'the key')
        for text in bare:
            self.assertIn('has 1 open', (self.stop(f'**Needs you:** {text}') or {}).get('block', ''), text)
        for text in more:
            self.assertIsNone(self.stop(f'**Needs you:** {text}'), text)

    def test_no_two_messages_that_meet_ask_for_opposite_things(self):
        IdleRun.records(self, {'W-1': ''})
        late = '**Merged the export fix.**\n\n**Detail** first.\n\n**Needs you:** {}\n\n' + LateAsk.LONG + '\n\nShould I go ahead?'
        says = {'late': 'headline first', 'missing': 'ends with a "Needs you" block', 'bare': 'state no consequence', 'idle': 'W-1 could start',
                'unlisted': 'no open ask', 'uncleared': 'has 1 open'}
        met = set()

        def told(text):
            said = (self.stop(text) or {}).get('block', '')
            met.add(tuple(k for k, words in says.items() if words in said))
            return [k for k, words in says.items() if words in said]
        way_out = '**Needs you:** nothing: W-1 waits for the nightly build'
        self.assertEqual(told('Done.'), ['missing'])
        self.assertEqual(told('**Needs you:** nothing'), ['idle'])
        self.assertEqual(told('**Needs you:** should I send it?'), ['bare', 'unlisted'])
        self.assertEqual(told(late.format('should I send it?')), ['late', 'bare', 'unlisted'])
        self.assertEqual(told(late.format('nothing')), ['late', 'idle'])
        self.assertEqual(told(way_out), [])
        self.emit('block', 'the key')
        self.assertEqual(told('Done.'), ['missing'])
        self.assertEqual(told('**Needs you:** nothing'), ['idle', 'uncleared'])
        self.assertEqual(told('**Needs you:** nothing new: still the key for W-2'), ['idle'])
        self.assertEqual(told('**Needs you:** should I send it?'), ['bare'])
        self.assertEqual(told(late.format('nothing')), ['late', 'idle', 'uncleared'])
        for text in (way_out, '**Needs you:** the key, W-1 waits for it'):
            self.assertEqual(told(text), [])
        self.assertFalse([m for m in met if {'unlisted', 'idle'} <= {*m} or {'unlisted', 'uncleared'} <= {*m}])

    def test_the_form_that_idle_and_unlisted_name_is_sent_back_by_neither(self):
        IdleRun.records(self, {'W-1': ''})
        form = 'Needs you: nothing: W-1 waits for the build'
        idle, unlisted = (self.stop(f'**Needs you:** {text}')['block'] for text in ('nothing', 'W-1 waits for the build'))
        self.assertIn('W-1 could start', idle)
        self.assertIn('The ledger of this run has no open ask', unlisted)
        for said in (idle, unlisted):
            self.assertIn(f'"{form}"', said)
        for _ in range(2):
            self.assertIsNone(self.stop(form.replace('Needs you:', '**Needs you:**')))
            self.emit('block', 'the key')

    def test_each_ask_is_masked_as_its_own_when_masking_joins_their_lines(self):
        import mask
        real = mask.mask
        keys = [self.emit('block', words) for words in ('the password:', 'the list for W-2', 'token=Zx81Qwerty99')]
        joins = lambda text, ws=None: real(text, ws).replace('\n', ' ', 1)  # noqa: E731
        with mock.patch.object(mask, 'mask', joins):
            self.stop('**Needs you:** see the list')
        held = self.held()
        self.assertEqual(list(held), keys)
        self.assertEqual(held[keys[1]], 'the list for W-2')
        self.assertNotIn('Zx81Qwerty99', held[keys[2]])
        self.sign.unlink()
        with mock.patch.object(mask, 'mask', joins), mock.patch.object(hooks, 'MARK_SECONDS', 0):
            hooks.hand_on(self.ws, {'session_id': 'c1'}, self.sid, dict.fromkeys(keys, 'token=Zx81Qwerty99'), None)
        self.assertEqual(set(self.held().values()), {'not shown, since masking it took too long'})

    def test_any_session_but_a_controller_is_treated_as_before(self):
        for name, value in ((run.WORKER_ENV, 'W-1'), ('TRAMPO_AGENT', 'card-agent')):
            with mock.patch.dict(os.environ, {name: value}):
                self.assertIsNone(self.stop(self.ASKS), name)
        with mock.patch.object(event, 'bound_item', return_value=None):
            self.assertIsNone(self.stop(self.ASKS))
        for kind in ('card', 'adhoc', 'triage', 'review', 'monitor'):
            with contextlib.redirect_stdout(io.StringIO()):
                event.main(['open', '--ws', str(self.ws), '--kind', kind, '--subject', f'a-{kind}', '--session', f's-{kind}'])
            self.assertIsNone(self.stop(self.ASKS, session_id=f's-{kind}'), kind)
        common.keep_note(self.ws, 'active-sid.s-card', common.active(self.ws, 's-card')[0] + ' run\n')
        self.assertIsNone(self.stop(self.ASKS, session_id='s-card'))
        self.assertFalse(self.sign.parent.exists())
        self.assertTrue(self.stop(self.ASKS))

    def test_a_ledger_that_cannot_be_told_passes(self):
        f = self.ws / f'telemetry/events/{self.sid}.jsonl'
        whole = f.read_text()
        for text in (whole + '{"ev": "block", "sid": \n', '', whole + json.dumps({'sid': self.sid, 'ev': 'end', 'kind': 'run'}) + '\n'):
            f.write_text(text)
            self.assertIsNone(self.stop(self.ASKS), text[-60:])
        f.write_text(whole)
        for failure in (OSError, hooks.OutOfTime):
            with mock.patch.object(hooks, 'open_in_run', side_effect=failure):
                self.assertIsNone(self.stop(self.ASKS))
        self.assertTrue(self.stop(self.ASKS))

    def test_log_mode_lets_it_through_and_off_or_no_run_mode_does_not_look(self):
        kept = (self.ws / 'workspace.yaml').read_text()
        self.mode('log')
        self.assertIsNone(self.stop(self.ASKS))
        self.assertEqual([(r['verdict'], r['blocked']) for r in self.rows()], [('unlisted', False)])
        self.assertTrue(self.sign.exists())
        self.sign.unlink()
        (self.ws / 'workspace.yaml').write_text(kept)
        self.mode('off')
        self.assertIsNone(self.stop(self.ASKS))
        (self.ws / 'workspace.yaml').write_text(kept + 'parts:\n  - mode-card\n')
        self.assertIsNone(self.stop(self.ASKS))
        self.assertFalse(self.sign.exists())

    def held(self):
        return json.loads(self.sign.read_text())['items']

    def test_a_recorded_ask_leaves_a_masked_sign_whatever_the_text_says(self):
        key = self.emit('block', 'type: approve 7')
        self.assertFalse(self.sign.exists())
        for text in ('approve 7', 'Not urgent: pick a colour', 'nothing until you merge W-3'):
            self.sign.unlink(missing_ok=True)
            self.assertIsNone(self.stop(f'**Needs you:** {text}'))
            self.assertEqual(self.held(), {key: 'type: approve 7'}, text)
        other = self.emit('block', 'is this right: password=Zx81Qwerty99')
        self.assertIsNone(self.stop('No block at all.', stop_hook_active=True))
        self.assertEqual(list(self.held()), [key, other])
        self.assertNotIn('Zx81Qwerty99', self.sign.read_text())
        self.assertEqual(self.sign.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.sign.read_text())['subject'], 'epic')

    def test_the_sign_is_written_again_only_when_the_open_asks_change(self):
        first = self.emit('block', 'the key')
        self.stop('**Needs you:** the key')
        was = self.sign.stat().st_ino
        for text in ('**Needs you:** the key', '**Needs you:** still that key, please'):
            self.stop(text)
            self.assertEqual(self.sign.stat().st_ino, was, text)
        second = self.emit('block', 'the list')
        self.stop('**Needs you:** the key')
        self.assertEqual(list(self.held()), [first, second])
        self.emit('clear', first)
        self.stop('**Needs you:** the list')
        self.assertEqual(list(self.held()), [second])
        self.emit('clear', second)
        self.stop(self.NOTHING)
        self.assertEqual(self.held(), {})

    def test_words_that_were_never_recorded_are_handed_on_once(self):
        texts = ('**Needs you:** the key', '**Needs you:**\nThe  key', '**Needs you:** the list')
        (one,), (same,), (other,) = [(self.stop(text, stop_hook_active=True), list(self.held()))[1] for text in texts]
        self.assertRegex(one, r'^say-[0-9a-f]{8}$')
        self.assertEqual(one, same)
        self.assertNotEqual(one, other)
        self.stop(self.NOTHING)
        self.stop(texts[0], stop_hook_active=True)
        self.assertEqual(self.held(), {})
        self.stop('**Needs you:** password=Zx81Qwerty99 ' + 'x ' * 5000, stop_hook_active=True)
        self.assertNotIn('Zx81Qwerty99', self.sign.read_text())
        self.assertLess(self.sign.stat().st_size, 1000)

    def test_signs_are_bounded_and_go_with_the_session(self):
        for n in range(70):
            self.emit('block', f'ask {n} ' + '\u5bc6' * 100)
        self.sign.parent.mkdir(parents=True)
        for n in range(60):
            (self.sign.parent / f'old-{n}').write_text('{}')
            os.utime(self.sign.parent / f'old-{n}', (time.time() - 1000 + n,) * 2)
        self.assertIsNone(self.stop('**Needs you:** see the list'))
        self.assertEqual(len(self.held()), 64)
        self.assertLess(self.sign.stat().st_size, 65536)
        self.assertIn('ask 69', list(self.held().values())[-1])
        self.assertEqual(len(list(self.sign.parent.iterdir())), 50)
        self.assertFalse((self.sign.parent / 'old-0').exists())
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['close', '--ws', str(self.ws), '--session', 'c1', '--outcome', 'abandoned'])
        self.assertFalse(self.sign.exists())

    def test_a_sign_that_cannot_be_written_changes_no_answer(self):
        self.sign.parent.parent.mkdir(parents=True)
        self.sign.parent.write_text('not a folder')
        self.assertTrue(self.stop(self.ASKS))
        self.emit('block', 'the test key for W-1')
        self.assertIsNone(self.stop(self.ASKS))


class Index(Case):
    def test_the_start_says_the_category_routes_and_each_gate_rule(self):
        (self.ws / 'memory.md').write_text('# Memory\n\nintro\n\n## Categories\n\n| Category | Index | Read trigger |\n| --- | --- | --- |\n'
                                           '| shared | memory/shared/shared.md | always |\n\n## Other\n\nnot said\n')
        (self.ws / 'memory/shared').mkdir(parents=True)
        (self.ws / 'memory/shared/approval-gates.md').write_text(
            '# Gates\n\n## Sending to a client waits (2026-01-05)\n\nLong story.\n\n**How to apply:** draft, show, wait.\nSecond line.\n\nMore story.\n')
        said = hooks.index({'cwd': str(self.ws)})['say']
        self.assertIn('| shared | memory/shared/shared.md | always |', said)
        self.assertIn('### Sending to a client waits (2026-01-05)\n**How to apply:** draft, show, wait.\nSecond line.', said)
        self.assertNotIn('not said', said)
        self.assertNotIn('story', said)

    def test_a_missing_file_is_said_and_never_stops_the_session(self):
        said = hooks.index({'cwd': str(self.ws)})['say']
        self.assertIn('memory.md not found', said)
        self.assertIn('approval-gates.md not found', said)
        self.assertIsNone(hooks.index({'cwd': str(self.top)}))


class Seeds(Case):
    def seeded(self):
        shutil.copytree(SEEDS, self.ws, dirs_exist_ok=True)
        text = (self.ws / 'workspace.yaml').read_text().replace('approvers: []', 'approvers:\n  - Robin Vale').replace('<IANA zone, e.g. Europe/Paris>', 'Europe/Paris')
        (self.ws / 'workspace.yaml').write_text(text)
        return self.ws

    def test_a_workspace_made_from_the_seeds_is_healthy_and_pins_the_running_core(self):
        self.assertEqual(doctor.check(self.seeded()), ([], []))
        self.assertEqual(str(common.config(self.ws)['core_version']), common.core_version())

    def test_the_seeded_constitution_carries_the_writing_delegation_and_brevity_rules(self):
        text = ' '.join((SEEDS / 'constitution.md').read_text().split())
        self.assertNotIn('No team rules yet', text)
        for words in ('**Writing:**', '**Delegation:**', '**Brevity:**', 'three or more file reads', 'Needs you', 'Answer shape'):
            self.assertIn(words, text)
        self.assertEqual([c for c in text if c in '\u2013\u2014'], [])

    def test_a_seeded_session_loads_the_core_text_then_the_team_rules_each_saying_what_a_team_rule_may_not_do(self):
        self.assertEqual((SEEDS / 'CLAUDE.md').read_text(), '@AGENTS.md\n@constitution.md\n')
        for rel in ('seeds/AGENTS.md', 'seeds/constitution.md'):
            self.assertIn('can add to a core rule and never remove one', self.flat(rel), rel)

    def flat(self, rel):
        return ' '.join((HERE.parent / rel).read_text().split())

    def test_the_verification_method_names_one_proof_for_each_kind_of_work_written_before_the_work(self):
        method = (SEEDS / 'memory/shared/verification-method.md').read_text()
        shapes = tuple(line[4:].split('**')[0] for line in method.splitlines() if line.startswith('- **'))
        self.assertEqual(shapes, common.PROOF_SHAPES)
        flat = self.flat('seeds/memory/shared/verification-method.md')
        for words in ('Write the check before the work', '`Proof: <shape>`', 'failing test, see it fail',
                      'reproduce it before proposing a fix'):
            self.assertIn(words, flat)
        self.assertNotIn('Code is written test first', flat)
        rule = self.flat('constitution.md')
        for words in ('write the check before the work', "code's test written first", 'names the shape'):
            self.assertIn(words, rule)
        self.assertNotIn('write code test first', rule)

    def test_the_comment_rule_is_a_seeded_review_standard(self):
        text = self.flat('seeds/memory/review/standards.md')
        for words in ('## std-01', 'no comment', 'why, never what', 'change narration', 'restate', 'falsif'):
            self.assertIn(words, text)

    def test_the_comment_rule_flags_a_system_fact_and_names_no_route(self):
        text = self.flat('seeds/memory/review/standards.md')
        for words in ('a partner\'s documented behaviour', 'measured fact about the running system',
                      'is not a why', 'may name where the fact is recorded',
                      'in the work\'s own record when the mode has no other place for it'):
            self.assertIn(words, text)
        for words in ('what a dependency does', 'the reason a limit has its value', 'whatever route', 'runbooks/',
                      'modes/'):
            self.assertNotIn(words, text)

    def test_the_card_and_run_self_reviews_send_a_system_fact_to_close_out_item_6(self):
        root = HERE.parent.parent
        card = ' '.join((root / 'modules/mode-card/seeds/modes/card.md').read_text().split())
        brief = ' '.join((root / 'modules/mode-run/templates/brief.md').read_text().split())
        for steps in (card, brief):
            self.assertIn('every added comment against `std-01`', steps)
            self.assertIn('close-out item 6', steps)
            self.assertIn('deleted or cut to one line of why', steps)
        self.assertIn('Facts about how the system behaves go in `docs/`', ' '.join((root / 'AGENTS.md').read_text().split()))

    def test_the_starter_standards_each_carry_an_id_and_a_severity_on_the_review_scale(self):
        text = (HERE.parent / 'seeds/memory/review/standards.md').read_text()
        found = {m.group(1): m.group(2) for m in re.finditer(r'(?m)^## (std-\d\d) .*\n(?:.*\n){0,8}?\*\*Severity:\*\* (\S+?)[.;,]?(?: |$)', text)}
        self.assertEqual(sorted(found), [f'std-{n:02d}' for n in range(1, 10)])
        self.assertEqual({k: v for k, v in found.items() if k != 'std-01'},
                         {'std-02': 'BLOCKER', 'std-03': 'BLOCKER', 'std-04': 'BLOCKER', 'std-05': 'BLOCKER',
                          'std-06': 'MAJOR', 'std-07': 'MAJOR', 'std-08': 'MAJOR', 'std-09': 'MINOR'})
        flat = self.flat('seeds/memory/review/standards.md').lower()
        for words in ('secret', 'sign-in', 'untrusted input', 'money', 'error', 'each changed branch',
                      '/trampo:code-principles', "safety first, then yagni, occam's razor, solid, dry, miller's law"):
            self.assertIn(words, flat)
        self.assertEqual(text.count('**Evidence:** none yet'), 9)

    def test_the_answer_rules_sit_where_they_are_read(self):
        agents, constitution = self.flat('seeds/AGENTS.md'), self.flat('seeds/constitution.md')
        for words in ('answerable from the message alone', 'never contradict', 'carries its claim', 'positively',
                      'look-alike', 'debugging journey', 'confidence', 'full absolute path', 'time zone',
                      'unscheduled', 'a named workflow stage is not a stop'):
            self.assertIn(words, (agents + ' ' + constitution).lower())
        for rel in ('seeds/AGENTS.md', 'seeds/constitution.md', 'seeds/memory/review/standards.md'):
            self.assertEqual([c for c in (HERE.parent / rel).read_text() if c in '\u2013\u2014'], [], rel)

    def test_the_seeded_workspace_declares_the_time_zone_people_read_times_in(self):
        self.seeded()
        self.assertIn('timezone', common.config(self.ws))

    def test_the_people_example_exists_is_pointed_to_and_is_no_real_person(self):
        example = (SEEDS / 'people' / 'example.md').read_text()
        self.assertIn('example', example.splitlines()[0].lower())
        for words in ('report shape', 'pacing', 'words to avoid', 'never whether'):
            self.assertIn(words, example.lower())
        self.assertEqual([c for c in example if c in '\u2013\u2014'], [])
        self.assertIn('example.md', (SEEDS / 'people' / 'README.md').read_text())
        self.assertEqual(doctor.check(self.seeded()), ([], []))

    def test_the_seeds_carry_the_four_categories_the_registers_and_the_refusals(self):
        for rel in ('memory.md', 'memory/shared/shared.md', 'memory/dev/dev.md', 'memory/support/support.md', 'memory/review/review.md',
                    'memory/shared/approval-gates.md', 'memory/shared/verification-method.md', 'memory/shared/known-issues.md',
                    'memory/shared/grants.md', 'people/README.md', 'constitution.md', 'AGENTS.md', '.gitignore'):
            self.assertTrue((SEEDS / rel).is_file(), rel)
        ignored = (SEEDS / '.gitignore').read_text()
        for word in ('.trampo/state/', '*.pdf', '*.zip', '*.png'):
            self.assertIn(word, ignored)

    def test_the_seeds_carry_an_empty_file_of_kept_decisions_with_its_row_and_an_entry_in_its_form_is_healthy(self):
        ws = self.seeded()
        f = ws / 'memory/shared/decisions.md'
        text = f.read_text()
        self.assertEqual(doctor.entries(text), [])
        rows = [l for l in (ws / 'memory/shared/shared.md').read_text().splitlines() if '`memory/shared/decisions.md`' in l]
        self.assertEqual(len(rows), 1)
        self.assertIn('before asking', rows[0].split('|')[3])
        form = [l[4:] for l in text.splitlines() if l.startswith('    ')]
        self.assertEqual([l.split()[0] for l in form], ['##', 'Question:', 'Answer:', 'By:'])
        entry = '## Export format (2026-01-05)\nQuestion: Is the monthly file enabled for every region?\nAnswer: yes\nBy: Robin Vale, session run-1\n'
        f.write_text(f'{text}\n{entry}Replaced 2026-01-06\n\n{entry.replace("01-05", "01-06")}')
        self.assertEqual(len(doctor.entries(f.read_text())), 2)
        self.assertEqual(doctor.check(ws), ([], []))

    def test_an_urgent_out_of_scope_finding_goes_to_a_person_now_and_is_still_not_fixed_in_the_work(self):
        core = HERE.parent
        for rel in ('constitution.md', 'protocols/write.md', 'seeds/AGENTS.md', 'seeds/memory/shared/known-issues.md',
                    'skills/session/SKILL.md'):
            text = ' '.join((core / rel).read_text().split())
            self.assertIn('live exposure', text, rel)
            self.assertIn('escalated', text, rel)
        self.assertIn('`escalated (<to whom, when>)`', (core / 'seeds/memory/shared/known-issues.md').read_text())

    def test_the_start_names_a_memory_file_that_is_in_no_index(self):
        ws = self.seeded()
        self.assertNotIn('in no index', hooks.index({'cwd': str(ws)})['say'])
        (ws / 'memory/shared/supplier-addresses.md').write_text('# Supplier addresses\n')
        (ws / 'memory/archive').mkdir(exist_ok=True)
        (ws / 'memory/archive/old.md').write_text('# Old\n')
        said = hooks.index({'cwd': str(ws)})['say']
        self.assertIn('in no index', said)
        self.assertIn('memory/shared/supplier-addresses.md', said)
        self.assertNotIn('archive/old.md', said)

    def test_the_seeded_index_and_gate_rules_are_what_the_start_says(self):
        said = hooks.index({'cwd': str(self.seeded())})['say']
        self.assertIn('memory/shared/shared.md', said)
        self.assertIn('**How to apply:**', said)
        self.assertNotIn('not found', said)

    def test_size_and_routing_only_warn(self):
        ws = self.seeded()
        (ws / 'memory/dev/loose.md').write_text('# Loose\n\n' + 'word ' * 2000)
        fails, warns = doctor.check(ws)
        self.assertEqual(fails, [])
        self.assertEqual(len([w for w in warns if 'loose.md' in w]), 2)


class Schema(unittest.TestCase):
    def test_the_published_lists_are_the_lists_the_code_checks(self):
        props = json.loads((HERE.parent / 'schemas' / 'event.schema.json').read_text())['properties']
        mode, declared = props['kind']['anyOf']
        self.assertEqual(mode['enum'], list(event.KINDS))
        import slot
        self.assertEqual(declared['pattern'], f'^{slot.NAME.pattern}$')
        for field, want in (('ev', (*event.EVS, *event.OWN_WRITER)), ('cause', event.CAUSES), ('ask', event.ASKS),
                            ('source', event.SOURCES), ('prior', event.PRIORS), ('outcome', event.OUTCOMES),
                            ('prompt_origin', hooks.PROMPT_CLASSES), ('verdict', event.FINDING_VERDICTS),
                            ('rank', severity.RANKS), ('ask_kind', event.ASK_KINDS), ('effort', event.EFFORTS)):
            self.assertEqual(props[field]['enum'], list(want), field)


class FileTypes(Case):
    def test_a_document_archive_or_screenshot_git_would_take_is_a_warning(self):
        (self.ws / 'memory.md').write_text('# Memory\n')
        for name in ('export.pdf', 'bundle.zip', 'screen.png'):
            (self.ws / name).write_bytes(b'x')
        warns = doctor.check(self.ws)[1]
        self.assertEqual(len([w for w in warns if 'never go into git' in w]), 3)
        (self.ws / '.gitignore').write_text('.trampo/state/\n*.pdf\n*.zip\n*.png\n')
        self.assertEqual([w for w in doctor.check(self.ws)[1] if 'never go into git' in w], [])


class Backstops(Case):
    def test_a_gated_action_with_no_backstop_named_is_a_warning_until_one_is(self):
        (self.ws / 'memory.md').write_text('# Memory\n')
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'gated_commands:\n  send to a client: deliver\\.sh\n  release: release\\.sh\n'
                                         'backstops:\n  release: the release account is held by two named people\n')
        warns = [w for w in doctor.check(self.ws)[1] if 'backstop' in w]
        self.assertEqual(len(warns), 1, warns)
        self.assertIn('send to a client', warns[0])

    def test_a_backstop_recorded_as_nothing_yet_is_still_a_warning(self):
        (self.ws / 'memory.md').write_text('# Memory\n')
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'gated_commands:\n  send to a client: deliver\\.sh\n  release: release\\.sh\n  refund: refund\\.sh\n'
                                         'backstops:\n  send to a client: Nothing yet.\n  release: none\n'
                                         '  refund: nothing reaches the bank without the second signer\n')
        warns = [w for w in doctor.check(self.ws)[1] if 'backstop' in w]
        self.assertEqual(len(warns), 2, warns)
        self.assertIn('recorded as "Nothing yet."', ' '.join(warns))
        self.assertNotIn('refund', ' '.join(warns))


class Release(unittest.TestCase):
    ROOT = HERE.parent.parent

    def test_the_version_is_one_number_in_every_manifest_and_the_seed(self):
        self.assertEqual(testenv.VERSION, '0.23.0')
        self.assertEqual(json.loads((self.ROOT / '.claude-plugin' / 'plugin.json').read_text())['version'], testenv.VERSION)
        self.assertIn(f'core_version: {testenv.VERSION}\n', (SEEDS / 'workspace.yaml').read_text())
        self.assertIn(f'Status: {testenv.VERSION}', (self.ROOT / 'README.md').read_text())

    def jobs(self):
        ci = (self.ROOT / '.github/workflows/ci.yml').read_text()
        parts = re.split(r'(?m)^  ([\w-]+):\n', ci[ci.index('\njobs:\n') + 7:])
        return dict(zip(parts[1::2], parts[2::2]))

    def test_ci_runs_every_suite_through_the_parallel_runner_with_git_isolated(self):
        tests = self.jobs()['tests']
        runs = [line for line in tests.splitlines() if 'scripts/test.py' in line]
        self.assertEqual(len(runs), 1)
        n = int(re.search(r'run: GIT_CONFIG_GLOBAL=/dev/null python3 -B scripts/test\.py --part \$\{\{ matrix\.part \}\}/(\d+)$', runs[0])[1])
        self.assertEqual(json.loads(re.search(r'matrix: \{ part: (\[.*\]) \}', tests)[1]), list(range(1, n + 1)))
        self.assertIn('fail-fast: false', tests)
        self.assertNotRegex(tests, r'\bif:|continue-on-error|exclude')

    def test_the_result_of_ci_waits_for_every_job_and_always_runs(self):
        jobs = self.jobs()
        checks = jobs.pop('checks')
        self.assertLessEqual({'tests', 'seeds', 'leaks'}, set(jobs))
        self.assertEqual(sorted(re.search(r'needs: \[(.*)\]', checks)[1].split(', ')), sorted(jobs))
        self.assertEqual(re.findall(r'.*\b(?:if|continue-on-error):.*', checks), ['    if: always()'])
        self.assertIn('NEEDS: ${{ toJSON(needs) }}\n', checks)
        for name, job in jobs.items():
            self.assertNotRegex(job, r'\bif:|continue-on-error|needs:', name)

    def test_the_result_of_ci_is_green_only_when_every_job_succeeded(self):
        code = re.search(r"python3 -c '(.+)'\n", self.jobs()['checks'])[1]
        passed = {'tests': {'result': 'success', 'outputs': {}}, 'leaks': {'result': 'success', 'outputs': {}}}
        cases = [('', False), ('{}', False), ('null', False), ('[]', False), (json.dumps(passed), True),
                 (json.dumps({**passed, 'seeds': {}}), False)]
        cases += [(json.dumps({**passed, 'seeds': {'result': r}}), r == 'success')
                  for r in ('success', 'skipped', 'cancelled', 'failure', '', None, 'Success')]
        for needs, green in cases:
            with self.subTest(needs):
                r = subprocess.run([sys.executable, '-c', code], env={**os.environ, 'NEEDS': needs}, capture_output=True)
                self.assertEqual(r.returncode == 0, green)

    def test_a_push_to_any_branch_is_scanned_for_leaks_and_shows_no_check_named_checks(self):
        flows = {f.name: f.read_text() for f in (self.ROOT / '.github/workflows').iterdir()}
        self.assertIn("on:\n  push: { branches: [main], tags: ['**'] }\n  pull_request:\n", flows['ci.yml'])
        self.assertIn('on:\n  push: { branches-ignore: [main] }\n  workflow_call:\n', flows['leaks.yml'])
        self.assertIn('uses: ./.github/workflows/leaks.yml\n', self.jobs()['leaks'])
        self.assertTrue(self.jobs()['leaks'].startswith('    uses: ./.github/workflows/leaks.yml\n    secrets:\n      DENY_TERMS: ${{ secrets.DENY_TERMS }}\n'))
        scan = flows['leaks.yml']
        self.assertIn('gitleaks:v', scan)
        self.assertRegex(scan, r'- uses: actions/checkout@.*\n        with: \{ fetch-depth: 0 \}\n')
        self.assertIn("        env: { DENY_TERMS: '${{ secrets.DENY_TERMS }}' }\n        run: scripts/deny-scan.sh\n", scan)
        self.assertNotRegex(scan, r'\bif:|continue-on-error')
        for name, text in flows.items():
            self.assertEqual(len(re.findall(r'(?m)^  checks:|name: *.?checks\b', text)), name == 'ci.yml', name)

    def test_a_newer_commit_stops_the_run_of_a_pull_request_and_never_one_of_main(self):
        ci = (self.ROOT / '.github/workflows/ci.yml').read_text()
        self.assertIn("concurrency: { group: 'ci-${{ github.event.pull_request.number || github.run_id }}', cancel-in-progress: true }\n", ci)

    def test_no_workflow_names_an_action_or_an_image_that_can_move(self):
        flows = {p.name: p.read_text() for p in (self.ROOT / '.github/workflows').iterdir()}
        self.assertLessEqual({'ci.yml', 'site.yml'}, set(flows))
        for name, text in flows.items():
            self.assertRegex(text, r'(?m)^permissions:', name)
            for line in text.splitlines():
                with self.subTest(f'{name}: {line.strip()}'):
                    if re.search(r'\buses:', line) and line.strip() != 'uses: ./.github/workflows/leaks.yml':
                        self.assertRegex(line, r'uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$')
                    if re.search(r'\bdocker (run|pull)\b|\b(image|container):', line):
                        self.assertRegex(line, r'@sha256:[0-9a-f]{64}\b')
        self.assertIn('permissions: { contents: read }\n', flows['ci.yml'])

    def test_a_file_the_site_downloads_is_checked_before_it_is_published(self):
        site = (self.ROOT / '.github/workflows/site.yml').read_text()
        fetched = re.findall(r'curl .*-o (\S+)', site)
        self.assertEqual(len(fetched), len(re.findall(r'\b(?:curl|wget)\b', site)))
        self.assertTrue(fetched)
        for path in fetched:
            check = re.search(rf'echo "[0-9a-f]{{64}}  {re.escape(path)}" \| sha256sum -c -\n', site)
            self.assertTrue(check, path)
            self.assertLess(check.end(), site.index('upload-pages-artifact'))

    def test_retro_measures_a_change_to_model_output_with_an_eval_it_can_trust(self):
        retro = ' '.join((HERE.parent / 'skills/retro/SKILL.md').read_text().split())
        for words in ('## 5. Measuring a change with an eval', 'telemetry/events/', 'never a 1-to-5 score',
                      'a different model from the one under test', 'grade one output twice', 'Measure the noise first',
                      'Hold out a test set', 'never pastes a failing case', 'a floor under every other',
                      'One change per round', 'sort the remaining failures by cause', 'within noise, do not merge',
                      'Read the outputs, not just the score'):
            self.assertIn(words, retro)

    def test_setup_asks_what_each_decision_needs(self):
        setup = (HERE.parent / 'skills/setup/SKILL.md').read_text()
        for words in ('Approvers', 'gated_commands:', 'backstop for each gated action', 'pass a review before they take effect',
                      'outside: ask-first', 'Slots', 'Standing grants', 'Size prompts', 'seeds/'):
            self.assertIn(words, setup, words)

    def test_the_review_cadence_is_a_setting_setup_asks_for(self):
        seed = (SEEDS / 'workspace.yaml').read_text()
        self.assertRegex(seed, r'(?m)^retro:\n  every_days: 7\n  window_days: 14$')
        setup = (HERE.parent / 'skills/setup/SKILL.md').read_text()
        self.assertIn('retro.every_days', setup)
        self.assertIn('EV stats', (HERE.parent / 'skills/retro/SKILL.md').read_text())

    def test_the_release_notes_say_what_changed_how_to_upgrade_and_what_is_new(self):
        notes = (self.ROOT / 'docs/decisions.md').read_text()
        at = notes.index('## Release 0.3')
        for head in ('### What changed and why', '### Upgrading from 0.2.8', '### Why the hooks are Python',
                     '### Every hook is a check against a confused assistant', '### What is new relative to the reference',
                     '### Enforced and prose'):
            self.assertIn(head, notes[at:], head)

    def test_no_document_describes_a_removed_command(self):
        gone = ('event.py approve ', 'event.py approved', 'event.py show', 'event.py prefer', 'event.py sync', 'decline-gate',
                'propose-gate', 'records/<mode>', '120 words', 'live:')
        for top in ('core', 'modules'):
            for f in (self.ROOT / top).rglob('*.md'):
                text = f.read_text()
                for word in gone:
                    self.assertNotIn(word, text, f'{f.relative_to(self.ROOT)}: {word}')
        for name in ('README.md', 'AGENTS.md'):
            for word in gone:
                self.assertNotIn(word, (self.ROOT / name).read_text(), f'{name}: {word}')


if __name__ == '__main__':
    unittest.main()
