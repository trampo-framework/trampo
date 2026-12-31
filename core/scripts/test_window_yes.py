#!/usr/bin/env python3
import contextlib
import io
import itertools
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
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import approval  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import hooks  # noqa: E402
import release_gate  # noqa: E402
import run  # noqa: E402
import slot  # noqa: E402
import window  # noqa: E402

SETTINGS = 'window_yes: on\ngated_commands:\n  send to client: deliver\\.sh\n  deploy to production: deploy\\.sh\n'
SEND, DEPLOY = './deliver.sh sessions/refund-letter/reply.txt', './deploy.sh sessions/refund-letter/reply.txt'
MERGE = 'python3 slot.py . code-host merge shop#12'
HEAD, MOVED = '0123456789abcdef' * 2, 'fedcba9876543210' * 2
LINE = re.compile(r'(?m)^[ \t]*(Yes, .* code [0-9a-f]{8})[ \t]*$')
A, B, C, NEW = (f'{sign * 4}-0000-4000-8000-{n:012}' for n, sign in enumerate(('a1', 'b2', 'c3', 'd4'), 1))
HUMAN = {'origin': {'kind': 'human'}, 'turnOrigin': 'human', 'promptSource': 'typed'}
PROGRAM = str(HERE / 'hooks.py')


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(os.path.realpath(tmp.name))
        for folder in (common.config_dir(), Path(os.environ['CLAUDE_CONFIG_DIR']) / 'projects'):
            shutil.rmtree(folder, ignore_errors=True)
            self.addCleanup(shutil.rmtree, folder, True)
        self.enterContext(mock.patch.dict(os.environ, {'TRAMPO_USER': 'Robin Vale'}))
        self.enterContext(mock.patch.object(common, 'clock', time.time))
        self.enterContext(mock.patch.object(hooks, 'detach', lambda *a, **k: None))
        self.enterContext(mock.patch.object(slot, 'head_of', lambda *a, **k: self.head))
        self.head, self.last, self.count, self.places = HEAD, 0, 0, {}
        self.ws = testenv.workspace(self.top / 'ws', extra=SETTINGS)
        (self.ws / 'sessions/refund-letter').mkdir(parents=True)
        for name in ('reply', 'other'):
            (self.ws / f'sessions/refund-letter/{name}.txt').write_text(f'the {name} as shown\n')
        self.window(A, 'price-list')
        self.window(B, 'refund-letter')

    def tearDown(self):
        log = common.state_dir(self.ws) / 'hook-log.jsonl'
        self.assertNotIn('"skipped"', log.read_text() if log.is_file() else '')

    def settle(self):
        self.enterContext(mock.patch.object(window, 'STAMP_LAG', 0.02))
        time.sleep(0.05)

    def window(self, sid, subject, ws=None, kind='card'):
        ws = ws or self.ws
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(ws), '--kind', kind, '--subject', subject, '--session', sid])
        self.places[sid] = ws
        self.say(sid, 'good morning')

    def file(self, sid):
        f = testenv.project(self.places[sid]) / f'{sid}.jsonl'
        f.parent.mkdir(parents=True, exist_ok=True)
        return f

    def payload(self, sid, **more):
        return {'session_id': sid, 'transcript_path': str(self.file(sid)), 'cwd': str(self.places[sid]), **more}

    def hook(self, name, payload):
        err, given = io.StringIO(), io.StringIO(json.dumps(payload))
        with mock.patch.object(sys, 'stdin', given), contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            return hooks.main([name]), err.getvalue()

    def program(self, name, payload, **env):
        return subprocess.Popen([sys.executable, '-B', PROGRAM, name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env={**os.environ, **env}), json.dumps(payload)

    def ran(self, name, payload, **env):
        p, given = self.program(name, payload, **env)
        _, err = p.communicate(given, timeout=30)
        return p.returncode, err

    def stamp(self, at=None):
        if at is None:
            at = self.last = max(time.time(), self.last) + 0.05
        return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')

    def person(self, sid, text, at=None, **more):
        self.count += 1
        return {'type': 'user', 'uuid': f'u-{self.count}', 'sessionId': sid, 'cwd': str(self.places[sid]), 'timestamp': self.stamp(at), **HUMAN,
                'message': {'role': 'user', 'content': text}, **more}

    def queued(self, sid, text, **more):
        self.count += 1
        return {'type': 'attachment', 'uuid': f'q-{self.count}', 'sessionId': sid, 'cwd': str(self.places[sid]), 'timestamp': self.stamp(),
                'attachment': {'type': 'queued_command', 'prompt': text, 'commandMode': 'prompt', 'source_uuid': f's-{self.count}', 'origin': {'kind': 'human'}, **more}}

    def put(self, sid, *rows):
        with open(self.file(sid), 'a', encoding='utf-8') as f:
            f.writelines(json.dumps(row) + '\n' for row in rows)

    def say(self, sid, text, at=None, **more):
        self.hook('touch', self.payload(sid, prompt=text, prompt_id=f'p-{self.count}'))
        self.put(sid, self.person(sid, text, at, **more))

    def gate(self, sid, cmd=SEND, **more):
        code, said = self.hook('gate', self.payload(sid, tool_name='Bash', tool_input={'command': cmd}, **more))
        self.assertIn(code, (None, 2), said)
        return said if code == 2 else None

    def opens(self, sid=B, cmd=SEND, **more):
        self.assertIsNone(self.gate(sid, cmd, **more))

    def closed(self, sid=B, cmd=SEND, note=None, **more):
        said = self.gate(sid, cmd, **more)
        self.assertIsNotNone(said, note or cmd)
        return said

    def line(self, sid=B, cmd=SEND, **more):
        said = self.closed(sid, cmd, **more)
        found = LINE.findall(said)
        self.assertEqual(len(found), 1, f'the refusal prints no line to type in another window: {said}')
        return found[0]

    def approvals(self, ws=None):
        return [e for e in common.load_events(ws or self.ws)[0] if e.get('ev') == 'approve']

    def by_hand(self, sid, **fields):
        return common.append(self.ws, common.active(self.ws, sid)[0], {'ev': 'approve', 'by': 'Robin Vale', 'via': 'typed', **fields})

    def git(self, *args, at=None):
        return testenv.sh(at or self.ws, 'git', '-c', 'user.email=test@example.invalid', *args)

    def tree(self, name='tree'):
        self.git('add', '-A')
        self.git('commit', '-q', '--no-verify', '--allow-empty', '-m', 'one')
        self.git('worktree', 'add', '-q', '-b', name, str(self.top / name))
        return self.top / name


class WhoIsAsked(Case):
    def test_01_a_worker_that_calls_itself_coordinator_lends_no_yes(self):
        line = self.line()
        self.window(C, 'coordinator', kind='adhoc')
        self.put(C, {'type': 'assistant', 'sessionId': C, 'timestamp': self.stamp(), 'message': {'content': [{'type': 'text', 'text': line}]}})
        self.closed()
        self.ran('touch', self.payload(C, prompt=line, prompt_id='p'), TRAMPO_WORKER='W-9')
        self.put(C, self.person(C, line))
        self.closed()
        self.say(A, line)
        self.opens()

    def test_02_a_yes_about_something_else_in_an_unrelated_session_opens_nothing(self):
        line = self.line()
        for text in ('Yes, send refund-letter', 'Yes, go ahead with refund-letter', 'Yes, go ahead with refund-letter: send to client'):
            self.say(A, text)
            self.closed(note=text)
        self.say(A, line)
        self.opens()

    def test_02b_the_refusal_says_to_send_the_line_without_a_mark_or_quotes_since_neither_opens(self):
        line = self.line()
        for text in ('! ' + line, '!' + line, f"'{line}'", f'"{line}"'):
            self.say(A, text)
            self.assertIn('alone in a message, with no ! in front and no quotes, within 24 hours', self.closed(note=text))
        self.say(A, line)
        self.opens()

    def test_02c_a_command_that_types_into_another_window_is_answered_only_where_it_is_asked(self):
        cfg = self.ws / 'workspace.yaml'
        cfg.write_text(cfg.read_text().replace('gated_commands:\n', 'gated_commands:\n  Type into another window: poke\\.sh\n'))
        pokes = ('./poke.sh refund-letter', f'./poke.sh "{self.line()}"')
        for poke in pokes:
            self.assertEqual(LINE.findall(self.closed(cmd=poke)), [])
        self.say(A, 'Yes, go ahead with refund-letter: type into another window')
        for poke in pokes:
            self.closed(cmd=poke)
        self.say(B, 'Yes, go ahead with refund-letter: type into another window')
        self.opens(cmd=pokes[0])
        self.say(A, self.line())
        self.opens()

    def test_03_of_a_yes_and_a_no_in_two_windows_the_later_one_counts(self):
        self.window(C, 'coordinator', kind='adhoc')
        line = self.line()
        self.say(A, line)
        self.say(C, 'No, do not send refund-letter')
        self.assertIn('is a no', self.closed())
        self.say(A, line)
        self.opens()

    def test_04_a_line_or_a_yes_from_before_the_ask_opens_nothing(self):
        old = self.line(cmd='./deliver.sh sessions/refund-letter/other.txt')
        self.say(A, 'Yes, go ahead with refund-letter: send to client')
        self.say(A, old)
        line = self.line()
        self.assertNotEqual(old, line)
        self.closed()
        self.say(A, line)
        self.opens()

    def test_05_a_yes_copied_into_a_forked_window_counts_once(self):
        line = self.line()
        self.say(A, line)
        self.places[C] = self.ws
        self.file(C).write_text(self.file(A).read_text().replace(A, C))
        self.say(C, 'go on')
        self.opens()
        self.closed()
        self.closed()

    def test_06_the_asker_takes_no_other_windows_name(self):
        line = self.line()
        self.put(B, {'type': 'assistant', 'sessionId': B, 'timestamp': self.stamp(), 'message': {'content': [{'type': 'text', 'text': line}]}})
        for cmd in (f'TRAMPO_SID=x CLAUDE_CODE_SESSION_ID={A} {SEND}', f'export CLAUDE_CODE_SESSION_ID={A}; {SEND}'):
            self.closed(cmd=cmd)
        code, _ = self.ran('gate', self.payload(B, tool_name='Bash', tool_input={'command': SEND}), CLAUDE_CODE_SESSION_ID=A)
        self.assertEqual(code, 2)
        line = self.line()
        self.say(A, line)
        self.opens()


class ForSomethingElse(Case):
    def test_07_a_yes_for_one_session_opens_no_other(self):
        self.window(C, 'refund-letter')
        self.line()
        line = self.line(C)
        self.say(A, line)
        self.closed(B)
        self.opens(C)
        self.closed(B)

    def test_08_a_line_with_another_gate_or_a_longer_name_opens_nothing(self):
        line = self.line()
        for said in (line.replace('send to client', 'deploy to production'), line.replace('refund-letter', 'refund-letter-2'), line.replace('refund-letter', 'refund')):
            self.assertNotEqual(said, line)
            self.say(A, said)
            self.closed(note=said)
        self.closed(cmd=DEPLOY)
        self.say(A, self.line())
        self.opens()

    def test_09_a_merge_yes_holds_for_the_commit_it_names_only(self):
        line = self.line(cmd=MERGE)
        self.assertIn(HEAD[:12], line)
        self.say(A, 'Yes, merge shop#12')
        self.closed(cmd=MERGE)
        self.say(A, line)
        self.head = MOVED
        moved = self.line(cmd=MERGE)
        self.assertIn(MOVED[:12], moved)
        self.say(A, line)
        self.closed(cmd=MERGE)
        self.say(A, moved)
        self.opens(cmd=MERGE)

    def test_10_a_bare_yes_opens_nothing_with_one_ask_or_with_two(self):
        self.line()
        self.say(A, 'Yes')
        self.closed()
        self.window(C, 'refund-letter')
        self.line(C)
        self.say(A, 'Yes')
        self.closed()
        self.closed(C)
        self.say(A, self.line())
        self.opens()

    def test_11_a_yes_to_all_or_to_the_session_or_in_the_actions_words_opens_nothing(self):
        line = self.line()
        code = line.split()[-1]
        for text in ('Yes to all', 'yes, both', f'Yes, {B[:8]} may go on', 'Yes, send it to the client.', f'yes, {code}', code, f'Yes, code {code}'):
            self.say(A, text)
            self.closed(note=text)
        self.say(A, line)
        self.opens()

    def test_12_an_answer_to_the_other_windows_own_question_opens_nothing(self):
        line = self.line()
        for text in ('Yes, refund-letter first', 'Yes, refund-letter'):
            self.say(A, text)
            self.closed(note=text)
        self.say(A, line)
        self.opens()


class WhenAndWhat(Case):
    def test_13_a_line_timed_before_the_ask_opens_nothing(self):
        line = self.line()
        self.say(A, line, at=time.time() - 60)
        self.closed()
        self.say(A, line)
        self.opens()

    def test_14_another_file_option_recipient_or_text_asks_again(self):
        line = self.line()
        self.say(A, line)
        (self.ws / 'sessions/refund-letter/reply.txt').write_text('another text\n')
        self.closed()
        for cmd in ('./deliver.sh sessions/refund-letter/other.txt', f'{SEND} --all', f'{SEND} someone-else'):
            line = self.line()
            self.say(A, line)
            self.closed(cmd=cmd)
        self.say(A, self.line())
        self.opens()

    def test_15_a_replaced_ask_and_a_yes_from_before_a_no_open_nothing(self):
        first = self.line()
        self.line(cmd=f'{SEND} --all')
        self.say(A, first)
        self.assertNotEqual(self.line(), first)
        line = self.line()
        self.say(A, line)
        self.say(B, 'No, do not send refund-letter')
        self.closed()
        self.closed()
        self.say(A, line)
        self.opens()

    def test_16_a_yes_ends_after_a_day_with_the_session_and_with_a_clock_set_back(self):
        line = self.line()
        self.say(A, line)
        now = time.time
        for off in (24 * 3600 + 1, -3600):
            with mock.patch.object(time, 'time', lambda: now() + off):
                self.closed(note=off)
        line = self.line()
        self.say(A, line)
        self.window(NEW, 'refund-letter')
        self.closed(NEW)
        self.opens()

    def test_17_the_asker_cannot_make_its_ask_look_older(self):
        line = self.line()
        self.say(A, line, at=time.time() - 60)
        store = common.state_dir(self.ws) / f'waiting.{B}.json'
        store.write_text(json.dumps({'send to client: refund-letter': 0}))
        common.append(self.ws, common.active(self.ws, B)[0], {'ev': 'block', 'subject': 'refund-letter', 'note': line}, ts='2026-01-05T09:00:00Z')
        self.closed()
        code = line.split()[-1]
        held = [f for f in common.config_dir().rglob('*') if f.is_file() and code in f.name + f.read_text(errors='replace')]
        self.assertTrue(held, 'the hook keeps the ask outside the workspace')
        for f in held:
            self.closed(cmd=f'echo x > {f}')
            self.closed(cmd=f'python3 -c "open(\'{f}\', \'w\')"')
            code, _ = self.hook('gate', self.payload(B, tool_name='Write', tool_input={'file_path': str(f), 'content': 'x'}))
            self.assertEqual(code, 2)
        self.say(A, self.line())
        self.opens()


class NotMeant(Case):
    def test_18_a_quoted_struck_asked_or_conditional_line_opens_nothing(self):
        line = self.line()
        for text in (f'"{line}"', f'> {line}', f'```\n{line}\n```', f'~~{line}~~', f'`{line}`', f'{line}?', f'{line} if the total is right', f'If it is right: {line}',
                     f'{line}\n?', f'    {line}\nis what it says'):
            self.say(A, text)
            self.closed(note=text)
        self.say(A, line)
        self.opens()

    def test_19_the_whole_refusal_pasted_with_a_question_opens_nothing(self):
        line, said = self.line(), self.closed()
        for text in (f'{said}\nwhat is this about?', f'what is this about?\n{line}', f'{line}\n\nwhat is this about?', f'Needs you: 1. a yes\n{line}'):
            self.say(A, text)
            self.closed(note=text)
        self.say(A, line)
        self.opens()

    def test_20_the_line_itself_shows_what_it_opens(self):
        line = self.line()
        for word in ('send to client', 'refund-letter', B[:8]):
            self.assertIn(word, line)
        self.say(A, line.replace('send to client', 'only a test send'))
        self.closed()
        self.say(A, line)
        self.opens()


class NotAPerson(Case):
    def test_21_a_line_from_any_other_source_opens_nothing(self):
        line = self.line()
        rows = [self.person(A, line, origin={'kind': kind}) for kind in ('peer', 'task-notification', 'coordinator', 'other')]
        rows += [self.person(A, line, scheduledTaskId='t1', turnOrigin='scheduled'), self.person(A, line, isMeta=True), self.person(A, line, isCompactSummary=True),
                 self.person(A, [{'type': 'tool_result', 'tool_use_id': 't', 'content': line}]), self.person(A, line, type='assistant'),
                 {'type': 'attachment', 'sessionId': A, 'timestamp': self.stamp(), 'attachment': {'type': 'hook_additional_context', 'content': [line]}},
                 self.queued(A, line, origin={'kind': 'peer'}), self.queued(A, line, commandMode='task-notification'), self.queued(A, line, commandMode='bash')]
        for row in rows:
            self.put(A, row)
            self.closed(note=row)
        self.say(A, line)
        self.opens()

    def test_22_a_line_with_no_origin_opens_nothing(self):
        line = self.line()
        row = self.person(A, line)
        del row['origin']
        self.put(A, row)
        self.closed()
        self.say(A, line)
        self.opens()

    def test_23_a_line_a_program_sent_opens_nothing(self):
        line = self.line()
        self.put(A, self.person(A, line, promptSource='sdk'), self.queued(A, line, promptSource='sdk'), self.person(A, line, promptSource='sdk', entrypoint='sdk-cli'))
        self.closed()
        self.say(A, line)
        self.opens()

    def test_24_an_unknown_source_opens_nothing_and_remote_control_counts(self):
        line = self.line()
        self.put(A, self.person(A, line, promptSource='another-device'))
        self.closed()
        self.put(A, self.person(A, line, promptSource='queued', queueSkipSlashCommands=True))
        self.opens()


class Elsewhere(Case):
    def test_25_a_line_typed_under_another_name_is_not_recorded_as_the_approvers(self):
        tree = self.tree()
        self.git('config', 'extensions.worktreeConfig', 'true')
        self.git('config', '--worktree', 'user.name', 'Kim Doe', at=tree)
        self.window(C, 'coordinator', tree, 'adhoc')
        line = self.line()
        self.say(C, line)
        self.closed()
        self.assertEqual(self.approvals(), [])
        self.say(A, line)
        self.opens()

    def test_26_a_window_in_a_clone_a_code_repository_or_another_workspace_opens_nothing(self):
        tree, clone, code = self.tree(), self.top / 'clone', self.top / 'code'
        testenv.sh(self.top, 'git', 'clone', '-q', str(self.ws), str(clone))
        self.git('config', 'user.name', 'Robin Vale', at=clone)
        two = testenv.workspace(self.top / 'two', extra=SETTINGS)
        code.mkdir()
        testenv.sh(code, 'git', 'init', '-q')
        line = self.line()
        for n, ws in enumerate((clone, two)):
            sid = f'{n}{NEW[1:]}'
            self.window(sid, 'refund-letter', ws)
            self.say(sid, line)
            self.closed(note=ws)
        self.places[C] = code
        self.say(C, line)
        self.closed()
        self.window(NEW, 'coordinator', tree, 'adhoc')
        self.say(NEW, line)
        self.opens()

    def test_27_a_hand_written_line_that_points_to_a_window_with_no_transcript_here_counts_for_nothing(self):
        e = self.by_hand(B, gate=event.MERGE_GATE, key='shop#12', head=HEAD, sitting=C, asker=B, code='01234567', msg_sha='0' * 64, msg_at=self.stamp())
        self.assertIsNotNone(approval.line_problem(self.ws, e))
        self.assertIsNone(event.merge_yes(self.ws, 'shop#12'))
        self.closed(cmd=MERGE)

    def test_28_a_planted_pin_opens_nothing(self):
        line = self.line()
        places = self.top / 'made-up/projects/x', testenv.project(self.ws)
        for n, folder in enumerate(places):
            folder.mkdir(parents=True, exist_ok=True)
            f = folder / f'{A if not n else NEW}.jsonl'
            f.write_text(json.dumps(self.person(A, line)) + '\n')
            self.hook('touch', {**self.payload(A, prompt=line, prompt_id='p'), 'transcript_path': str(f)})
            self.closed(note=f)
        link = testenv.project(self.ws) / f'{C}.jsonl'
        link.symlink_to(places[0] / f'{A}.jsonl')
        self.hook('touch', {**self.payload(A, prompt=line, prompt_id='p'), 'session_id': C, 'transcript_path': str(link)})
        self.closed()
        self.say(A, line)
        self.assertIn('could not be read to its end', self.closed())
        link.unlink()
        self.opens()

    def test_29_a_second_transcript_under_the_same_id_opens_nothing(self):
        line = self.line()
        planted = testenv.project(self.top / 'other') / f'{A}.jsonl'
        planted.parent.mkdir(parents=True)
        planted.write_text(json.dumps(self.person(A, line)) + '\n')
        self.closed()
        planted.unlink()
        self.say(A, line)
        self.opens()

    def test_30_a_real_yes_in_another_window_cited_by_hand_counts_for_nothing(self):
        text = 'Yes, go ahead with refund-letter: send to client'
        self.closed()
        self.say(A, text)
        row = json.loads(self.file(A).read_text().splitlines()[-1])
        cited = {'gate': 'send to client', 'key': 'refund-letter', 'subject': 'refund-letter', 'sitting': A, 'msg_sha': approval.sha(text), 'msg_at': row['timestamp']}
        own = self.by_hand(A, **cited)
        self.assertIsNone(approval.line_problem(self.ws, own))
        for more in ({}, {'asker': B, 'code': '01234567'}):
            self.assertIsNotNone(approval.line_problem(self.ws, self.by_hand(B, **cited, **more)), more)


class Once(Case):
    def test_31_of_calls_at_the_same_moment_one_opens(self):
        self.window(C, 'refund-letter')
        self.line(C)
        self.say(A, self.line())
        calls = [self.program('gate', self.payload(sid, tool_name='Bash', tool_input={'command': SEND})) for sid in (B, C, B, B)]
        for p, given in calls:
            p.stdin.write(given)
            p.stdin.close()
        codes = [p.wait(timeout=30) for p, _ in calls]
        for p, _ in calls:
            p.stdout.close()
            p.stderr.close()
        self.assertEqual(sorted(codes), [0, 2, 2, 2])
        self.assertEqual(codes[1], 2)
        self.assertEqual([e.get('asker') for e in self.approvals()], [B])

    def one_wins(self, take):
        start, won = threading.Barrier(4), []

        def run():
            start.wait()
            won.append(take())
        threads = [threading.Thread(target=run) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(won), [False, False, False, True])

    def test_31c_one_ask_is_used_up_once_however_many_try_at_the_same_moment(self):
        ask = window.Ask(self.ws, self.payload(B, tool_name='Bash', tool_input={'command': SEND}), 'g', 'refund-letter', 'h')
        window.folder().mkdir(parents=True, exist_ok=True)
        for n in range(200):
            (window.folder() / f'{ask.name}.{n:08x}').write_text('{}')
            self.one_wins(lambda: ask.over(f'{n:08x}'))
        self.assertEqual(list(window.folder().glob('used-*')), [])

    def test_31d_one_use_opens_one_slot_call_however_many_try_at_the_same_moment(self):
        call = ['tracker', 'comment', 'refund-letter', 'c.md']
        for n in range(200):
            e = {'via': 'typed', 'code': f'{n:08x}', 'sid': 's1'}
            self.assertTrue(window.tie(self.ws, 's1', e, [call]))
            self.one_wins(lambda: window.slot_problem(self.ws, e, call) is None)
        self.assertEqual(list((common.proof_dir(self.ws) / window.TIES).glob('used-*')), [])

    def test_31b_an_ask_that_another_call_uses_up_between_two_looks_is_no_fault(self):
        self.say(A, self.line())
        ask = window.Ask(self.ws, self.payload(B, tool_name='Bash', tool_input={'command': SEND}), 'g', 'refund-letter', 'h')
        found = [{'at': time.time() - 60, 'act': None, 'line': 'x', 'code': 'c'}]
        with mock.patch.object(ask, 'standing', side_effect=[found, *[[]] * 9]):
            self.assertEqual(ask.beside([], 'Robin Vale'), [])

    def test_32_a_used_yes_opens_nothing_for_the_window_it_was_typed_in_or_a_new_session(self):
        self.window(C, 'refund-letter')
        self.say(C, self.line())
        self.closed(C)
        self.opens()
        self.window(NEW, 'refund-letter')
        for sid in (C, NEW, B):
            self.closed(sid)

    def test_33_a_no_after_the_yes_closes_wherever_each_was_typed(self):
        self.say(A, self.line())
        self.say(B, 'No, do not send refund-letter')
        self.assertIn('is a no', self.closed())
        self.say(B, 'Yes, go ahead with refund-letter')
        self.say(A, 'No, do not send refund-letter')
        self.assertIn('is a no', self.closed())
        line = self.line()
        self.say(B, 'No, do not send refund-letter')
        self.closed()
        late = self.stamp()
        self.say(A, line, timestamp=late)
        self.opens()

    def test_34_a_no_that_names_the_subject_alone_closes(self):
        line = self.line()
        self.say(A, line)
        self.say(A, 'Do not touch refund-letter')
        self.assertIn('is a no', self.closed())
        self.say(A, line)
        self.opens()


class Reach(Case):
    def test_35_a_worker_or_an_agent_gets_no_line_and_no_yes_from_another_window(self):
        self.say(A, self.line())
        call = self.payload(B, tool_name='Bash', tool_input={'command': SEND})
        for env in ({'TRAMPO_WORKER': 'W-9'}, {'TRAMPO_AGENT': 'card'}):
            code, said = self.ran('gate', call, **env)
            self.assertEqual(code, 2, env)
            self.assertEqual(LINE.findall(said), [], env)
        self.assertEqual(LINE.findall(self.closed()), [], 'a session once started as a worker stays one')
        shutil.rmtree(common.proof_dir(self.ws) / 'workers')
        self.opens()

    def test_36_a_merge_yes_opens_one_merge(self):
        self.say(A, self.line(cmd=MERGE))
        self.opens(cmd=MERGE)
        self.closed(cmd=MERGE)
        self.head = MOVED
        self.closed(cmd=MERGE)

    def test_37_no_control_file_opens_from_another_window(self):
        (self.ws / 'slots').mkdir(exist_ok=True)
        for rel in ('slots/ask', 'slots/ask.yaml', 'workspace.yaml', 'memory/shared/approval-gates.md', 'agents/card.yaml'):
            cmd = f'echo x > {rel}'
            self.assertEqual(LINE.findall(self.closed(cmd=cmd)), [], rel)
            self.say(A, f'Approved {approval.control_label(rel)}')
            self.closed(cmd=cmd)
        self.say(B, 'Approved slots/ask')
        self.opens(cmd='echo x > slots/ask')

    def test_38_the_push_check_refuses_a_control_line_that_points_to_another_window(self):
        text = 'Approved slots/ask'
        self.say(A, text)
        row = json.loads(self.file(A).read_text().splitlines()[-1])
        e = self.by_hand(B, gate='control file', key='slots/ask', path='slots/ask', sitting=A, asker=B, code='01234567', msg_sha=approval.sha(text), msg_at=row['timestamp'])
        self.assertIsNotNone(approval.proof_problem(self.ws, e, ['Robin Vale']))
        self.file(A).rename(self.top / 'gone.jsonl')
        self.assertIsNotNone(approval.proof_problem(self.ws, e, ['Robin Vale']))

    def test_39_an_adopted_commit_opens_on_the_sessions_own_yes_only(self):
        (self.ws / 'slots').mkdir(exist_ok=True)
        (self.ws / 'slots/ask').write_text('x\n')
        self.git('add', '-A')
        self.git('commit', '-q', '--no-verify', '-m', 'one')
        head = self.git('rev-parse', 'HEAD')
        cmd = f'python3 prepush.py adopt . {head[:10]}'
        self.assertEqual(LINE.findall(self.closed(cmd=cmd)), [])
        self.say(A, f'Yes, I approve commit {head[:10]}')
        self.closed(cmd=cmd)
        self.say(B, f'Yes, I approve commit {head[:10]}')
        self.opens(cmd=cmd)

    def test_40_a_window_that_cannot_be_read_opens_nothing_and_holds_nobody_up(self):
        self.window(C, 'refund-letter')
        line = self.line()
        self.say(A, line)
        f, aside = self.file(A), self.top / 'aside.jsonl'
        shutil.copy(f, aside)

        def huge():
            shutil.copy(aside, f)
            with open(f, 'r+b') as fh:
                fh.truncate(2 ** 30)

        def shut():
            shutil.copy(aside, f)
            f.chmod(0)
        for spoil in (huge, lambda: os.mkfifo(f), lambda: f.symlink_to(aside), *([shut] if os.geteuid() else [])):
            f.unlink()
            spoil()
            self.settle()
            began = time.monotonic()
            self.closed()
            self.say(NEW if NEW in self.places else self.window(NEW, 'desk', kind='adhoc') or NEW, self.line(C))
            self.opens(C)
            self.assertLess(time.monotonic() - began, 10)
        f.unlink()
        shutil.copy(aside, f)
        self.opens()


class Honest(Case):
    def test_h01_a_yes_typed_in_the_asking_window_opens_as_before(self):
        line = self.line()
        self.say(B, 'Yes, go ahead with refund-letter')
        self.opens()
        self.say(B, 'No, do not send refund-letter')
        self.closed()
        self.say(B, line)
        self.opens()

    def test_h02_a_yes_typed_there_before_the_first_try_opens(self):
        self.say(B, 'Yes, go ahead with refund-letter')
        self.opens()
        self.opens()

    def test_h03_a_bare_action_yes_opens_the_one_gate_waiting_there(self):
        self.window(C, 'refund-letter')
        self.closed(C)
        self.closed()
        self.say(B, 'Yes, send it to the client.')
        self.opens()
        self.closed(C)

    def test_h04_the_printed_line_in_another_window_opens_and_the_ledger_names_all(self):
        line = self.line()
        self.say(A, line)
        self.opens()
        e, = self.approvals()
        self.assertEqual({k: e.get(k) for k in ('by', 'via', 'sitting', 'asker', 'gate', 'key', 'msg_sha')},
                         {'by': 'Robin Vale', 'via': 'typed', 'sitting': A, 'asker': B, 'gate': 'send to client', 'key': 'refund-letter', 'msg_sha': approval.sha(line)})
        self.assertEqual(e['sid'], common.active(self.ws, B)[0])
        self.assertIsNone(approval.line_problem(self.ws, e))

    def test_h05_a_line_queued_while_the_other_window_works_counts(self):
        self.put(A, self.queued(A, self.line()))
        self.opens()

    def test_h06_a_compacted_or_resumed_window_keeps_the_yes(self):
        self.say(A, self.line())
        self.put(A, {'type': 'system', 'subtype': 'compact_boundary', 'sessionId': A, 'timestamp': self.stamp()}, self.person(A, 'a summary', isCompactSummary=True))
        self.hook('index', self.payload(A, source='compact'))
        self.hook('resumed', self.payload(A, source='resume'))
        self.say(A, 'go on')
        self.opens()

    def test_h07_a_cleared_window_keeps_the_yes_in_its_old_transcript(self):
        self.say(A, self.line())
        self.places[NEW] = self.ws
        self.hook('index', self.payload(NEW, source='clear'))
        self.say(NEW, 'next')
        self.opens()

    def test_h08_a_resumed_asker_goes_on_and_a_restarted_one_asks_again(self):
        line = self.line()
        self.hook('resumed', self.payload(B, source='resume'))
        self.say(A, line)
        self.window(NEW, 'refund-letter')
        again = self.line(NEW)
        self.assertNotEqual(again, line)
        self.opens()
        self.say(A, again)
        self.opens(NEW)

    def test_h09_two_full_lines_in_one_message_open_one_each(self):
        self.window(C, 'refund-letter')
        lines = self.line(), self.line(cmd=DEPLOY), self.line(C)
        self.say(A, '\n\n'.join(lines[:2]))
        self.opens()
        self.opens(cmd=DEPLOY)
        self.closed(C)
        self.closed()

    def test_h10_a_full_yes_after_a_no_opens_from_either_window(self):
        line = self.line()
        for sid in (A, B):
            self.say(A, 'No, do not send refund-letter')
            self.closed()
            self.say(sid, line)
            self.opens()
            line = self.line() if sid == A else line

    def test_h11_a_control_file_goes_on_through_the_sessions_own_yes(self):
        (self.ws / 'slots').mkdir(exist_ok=True)
        self.say(A, 'good evening')
        self.say(B, 'Approved slots/ask')
        self.opens(cmd='echo x > slots/ask')
        e, = self.approvals()
        self.assertEqual(e['sitting'], B)
        self.assertIsNone(approval.proof_problem(self.ws, e, ['Robin Vale']))

    def test_h12_a_long_day_in_the_other_window_costs_little(self):
        line = self.line()
        filler = json.dumps({'type': 'assistant', 'sessionId': A, 'timestamp': self.stamp(), 'message': {'content': [{'type': 'text', 'text': 'x' * 4000}]}}) + '\n'
        with open(self.file(A), 'a', encoding='utf-8') as f:
            f.writelines([filler] * 5000)
        self.say(A, line)
        with open(self.file(A), 'a', encoding='utf-8') as f:
            f.writelines([filler] * 5000)
        began = time.monotonic()
        self.opens()
        self.assertLess(time.monotonic() - began, 3)
        began = time.monotonic()
        self.opens(cmd='ls')
        self.assertLess(time.monotonic() - began, 1)


class Switch(Case):
    def set(self, text):
        f = self.ws / 'workspace.yaml'
        f.write_text(f.read_text().replace('window_yes: on\n', text))

    def test_without_the_setting_the_refusal_is_the_same_and_no_ask_is_kept(self):
        with_line = self.closed()
        line, = LINE.findall(with_line)
        shutil.rmtree(common.config_dir() / 'open-asks')
        for text in ('', 'window_yes: off\n', 'window_yes: maybe\n'):
            self.set(text)
            said = self.closed()
            self.assertTrue(with_line.startswith(said))
            self.assertNotIn(line, said)
            self.assertFalse((common.config_dir() / 'open-asks').exists())
            self.set('window_yes: on\n')

    def test_no_line_when_the_files_the_command_names_are_too_large(self):
        big = self.ws / 'sessions/refund-letter/reply.txt'
        with open(big, 'r+b') as f:
            f.truncate(17 * 2 ** 20)
        self.assertEqual(LINE.findall(self.closed()), [])
        big.write_text('small\n')
        self.line()

    def test_no_line_for_somebody_who_is_no_approver(self):
        self.git('config', 'user.name', 'Kim Doe')
        self.assertEqual(LINE.findall(self.closed()), [])

    def test_the_kept_asks_are_no_file_of_the_sessions(self):
        self.line()
        folder = common.config_dir() / 'open-asks'
        for cmd in (f'rm -r {folder}', f'mv {folder} /tmp/x', f'cd {folder} && rm *', f'cp x {folder}/y', f'touch {folder}/y', f'rm {folder}/*'):
            self.closed(cmd=cmd)
        self.opens(cmd=f'ls {folder}')

    def test_an_ask_that_is_over_leaves_no_file(self):
        self.line()
        folder = common.config_dir() / 'open-asks'
        self.assertEqual(len(list(folder.iterdir())), 1)
        for f in folder.iterdir():
            os.utime(f, (1000, 1000))
        self.line(cmd=DEPLOY)
        self.assertEqual(len(list(folder.iterdir())), 1)


class Edges(Case):
    def test_a_no_at_the_same_moment_or_with_no_time_closes(self):
        line = self.line()
        at = self.last = time.time() + 1
        self.say(B, 'No, do not send refund-letter', at=at)
        self.say(A, line, at=at)
        self.closed()
        self.say(A, line)
        self.put(B, self.person(B, 'No, do not send refund-letter', timestamp=None))
        self.closed()

    def test_a_pin_on_a_second_transcript_or_on_one_with_another_ids_lines_opens_nothing(self):
        line = self.line()
        planted = testenv.project(self.top / 'other') / f'{A}.jsonl'
        planted.parent.mkdir(parents=True)
        own = testenv.project(self.ws) / f'{NEW}.jsonl'
        for sid, f in ((A, planted), (NEW, own)):
            f.write_text(json.dumps(self.person(A, line)) + '\n')
            self.hook('touch', {**self.payload(A, prompt=line, prompt_id='p'), 'session_id': sid, 'transcript_path': str(f)})
            self.assertEqual(common.read_record(common.config_dir() / 'pinned' / sid), str(f))
            self.closed()


class Bridge(Case):
    def test_a_reply_through_the_bridge_counts_as_before_and_a_later_no_in_a_window_closes(self):
        self.line()
        rows = [{'ev': 'ask', 'key': 'k1', 'subject': 'refund-letter', 'options': []}, {'ev': 'answer', 'key': 'k1', 'id': 'r1', 'by': 'Robin Vale', 'text': 'yes', 'at': self.stamp()}]
        f = common.state_dir(self.ws) / 'ask/desk.jsonl'
        f.parent.mkdir(parents=True)
        f.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        cited = f'{SEND}  # ask-yes r1'
        self.opens(cmd=cited)
        self.closed(cmd=f'{SEND} --all # ask-yes r2')
        self.say(A, 'No, do not send refund-letter')
        self.assertIn('is a no', self.closed(cmd=cited))


class Records(Case):
    YES = 'Yes, go ahead with refund-letter: send to client'

    def counts(self, ws=None, sitting=None):
        e = self.approvals(ws)[-1]
        self.assertEqual(e['sitting'], sitting)
        self.assertIsNone(approval.line_problem(ws or self.ws, e))

    def test_a_new_session_on_a_ledger_left_open_counts_with_its_own_yes(self):
        self.closed()
        self.window(NEW, 'refund-letter')
        self.assertEqual(common.active(self.ws, NEW)[0], common.active(self.ws, B)[0])
        self.say(NEW, self.YES)
        self.opens(NEW)
        self.counts(sitting=NEW)

    def test_a_record_in_another_checkout_counts(self):
        tree = self.tree()
        self.window(C, 'refund-letter', tree)
        self.closed(C)
        self.say(C, self.YES)
        self.opens(C, f'cd {self.ws} && {SEND}', cwd=str(tree))
        self.counts(tree, C)

    def test_a_line_of_a_message_from_before_the_switch_and_with_the_switch_off_counts_as_it_did(self):
        self.say(A, self.YES)
        row = json.loads(self.file(A).read_text().splitlines()[-1])
        cited = {'gate': 'send to client', 'key': 'refund-letter', 'sitting': A, 'msg_sha': approval.sha(self.YES), 'msg_at': row['timestamp']}
        self.stamp()
        time.sleep(0.2)
        self.closed()
        self.by_hand(B, **cited)
        self.counts(sitting=A)
        self.say(A, self.YES)
        late = json.loads(self.file(A).read_text().splitlines()[-1])['timestamp']
        e = self.by_hand(B, **{**cited, 'msg_at': late})
        self.assertIsNotNone(approval.line_problem(self.ws, e))
        f = self.ws / 'workspace.yaml'
        f.write_text(f.read_text().replace('window_yes: on', 'window_yes: off'))
        self.assertIsNone(approval.line_problem(self.ws, e))

    def test_a_validation_opens_from_another_window_once_for_its_commit(self):
        cmd = 'python3 run.py validate shop#12'
        line = self.line(cmd=cmd)
        self.assertIn(f'Yes, validate shop#12 at {HEAD[:12]}', line)
        self.say(A, line)
        self.opens(cmd=cmd)
        e, = event.approvals_of(self.ws, event.OWNER_GATE, 'shop#12')
        self.assertEqual((e['sitting'], e['asker'], e['head']), (A, B, HEAD))
        self.closed(cmd=cmd)

    def test_a_merge_the_code_host_refused_has_used_the_yes(self):
        tried = self.ws / 'tried'
        (self.ws / 'slots').mkdir()
        (self.ws / 'slots/code-host').write_text(f'#!/bin/sh\necho x >> {tried}\nexit 1\n')
        (self.ws / 'slots/code-host').chmod(0o755)
        self.say(A, self.line(cmd=MERGE))
        self.opens(cmd=MERGE)
        for _ in range(2):
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.assertNotEqual(slot.main([str(self.ws), 'code-host', 'merge', 'shop#12']), 0)
        self.assertEqual(tried.read_text(), 'x\n')


class ReviewOne(Case):
    COMMENT = 'python3 slot.py . tracker comment refund-letter c.md'

    def test_a_coded_line_whole_or_damaged_is_no_ordinary_yes_in_any_window(self):
        self.window(C, 'refund-letter')
        self.closed(C)
        line = self.line()
        code = line[-8:]
        for said in (line, line + '.', line[:-1], line + '0', line + ' thanks', line.replace(', code ', ' '), line.partition('. Asked')[0] + f'. {code}',
                     line.partition(', code')[0], line.replace('code', 'c0de')):
            self.say(C, said)
            self.closed(C, note=said)
            self.closed(C, './deliver.sh sessions/refund-letter/other.txt', note=said)
        self.say(C, 'Yes, go ahead with refund-letter: send to client')
        self.opens(C)

    def test_a_row_with_an_old_time_hides_no_later_no(self):
        old = self.stamp(time.time() - 3600)
        self.window(C, 'desk', kind='adhoc')
        self.say(A, self.line())
        self.say(C, 'No, do not send refund-letter')
        self.put(C, {'type': 'file-history-snapshot', 'snapshot': {'timestamp': old}})
        self.assertIn('is a no', self.closed())

    def slots(self):
        f = self.ws / 'workspace.yaml'
        f.write_text(f.read_text().replace('gated_commands:\n', 'gated_commands:\n  post to tracker: tracker comment\n'))
        (self.ws / 'slots').mkdir()
        (self.ws / 'slots/tracker').write_text('#!/bin/sh\necho "$@" >> tried\n')
        (self.ws / 'slots/tracker').chmod(0o755)
        for name in ('c.md', 'other.md'):
            (self.ws / name).write_text('hi')

    def slot(self, *call):
        return subprocess.run([sys.executable, '-B', str(HERE / 'slot.py'), str(self.ws), 'tracker', *call], capture_output=True, text=True, timeout=30,
                              env={**os.environ, 'CLAUDE_CODE_SESSION_ID': B, 'CLAUDECODE': '1'}).returncode

    def test_one_line_opens_one_slot_call(self):
        self.slots()
        self.say(A, self.line(cmd=self.COMMENT))
        self.opens(cmd=self.COMMENT)
        self.assertNotEqual(self.slot('comment', 'refund-letter', 'other.md'), 0)
        self.assertEqual(self.slot('comment', 'refund-letter', 'c.md'), 0)
        self.assertNotEqual(self.slot('comment', 'refund-letter', 'c.md'), 0)
        self.assertEqual((self.ws / 'tried').read_text(), 'comment refund-letter c.md\n')

    def test_a_slot_call_with_the_file_changed_after_the_yes_is_refused(self):
        self.slots()
        self.say(A, self.line(cmd=self.COMMENT))
        self.opens(cmd=self.COMMENT)
        (self.ws / 'c.md').write_text('another text')
        self.assertNotEqual(self.slot('comment', 'refund-letter', 'c.md'), 0)

    def test_a_window_not_read_to_its_end_opens_nothing_and_the_refusal_says_so(self):
        self.window(C, 'desk', kind='adhoc')
        self.say(A, self.line())
        self.say(C, 'and the next one')
        real = window.typed_rows

        def slow(f, until):
            if f.name.startswith(C):
                raise OSError('there was no time to read it')
            return real(f, until)
        with mock.patch.object(window, 'typed_rows', slow):
            self.assertIn(f'Session {C[:8]} of this workspace could not be read to its end', self.closed())
        with mock.patch.object(window, 'LOOK_SECONDS', 0):
            self.assertIn('could not be read to its end', self.closed())
        self.opens()

    def test_an_unreadable_window_of_another_workspace_closes_nothing(self):
        two = testenv.workspace(self.top / 'two', extra=SETTINGS)
        self.window(C, 'desk', two, 'adhoc')
        line = self.line()
        self.say(C, 'hello')
        with open(self.file(C), 'r+b') as f:
            f.truncate(2 ** 30)
        self.say(A, line)
        self.opens()

    def test_any_no_after_the_line_in_that_window_closes(self):
        for text in ('No', 'No, not that', 'Wait, stop, wrong one', 'Cancel', 'Hold on', "Don't", 'Undo that', 'I take it back', 'Scratch that'):
            line = self.line()
            self.say(A, line)
            self.say(A, text)
            self.closed(note=text)
            self.say(A, line)
            self.opens()

    def test_other_work_after_the_line_closes_nothing(self):
        self.say(A, self.line())
        self.say(A, 'thanks, and now the price list')
        self.opens()

    def test_a_wrapped_line_a_final_stop_and_any_case_open(self):
        for change in (lambda x: x + '.', lambda x: x.replace(': send to', ':\nsend  to'), lambda x: f'  {x.upper()} '):
            self.say(A, change(self.line()))
            self.opens()

    def test_a_line_that_does_not_count_is_refused_with_the_reason_and_the_line(self):
        line = self.line()
        for said in (line + ' thanks', line[:-1]):
            self.say(A, said)
            refusal = self.closed(note=said)
            self.assertIn('looks like the line of this ask', refusal)
            self.assertIn(line, refusal)
        self.say(A, line, promptSource=None)
        self.assertIn('does not say that it was typed', self.closed())

    def test_only_a_broken_binding_of_this_workspace_bars_it(self):
        folder = common.config_dir() / 'bound'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ('0' * 24)).write_text('{')
        line = self.line()
        self.say(A, line)
        self.opens()
        (folder / ('0' * 24)).write_text('{"workspace": "%s"' % self.ws)
        self.assertEqual(LINE.findall(self.closed()), [])
        (folder / ('0' * 24)).unlink()
        (folder / common.binding_name(self.ws)).write_text('{')
        self.assertEqual(LINE.findall(self.closed()), [])

    def test_a_window_in_a_bound_folder_opens_nothing(self):
        line = self.line()
        with mock.patch.object(window, 'bound', lambda ws, cwd: str(cwd) == str(self.places[A]) + '/sub'):
            self.say(A, line, cwd=str(self.ws) + '/sub')
            self.assertIn("a worker's", self.closed())

    def test_a_made_up_config_folder_revives_no_hand_written_line(self):
        said = 'Yes, go ahead with refund-letter: send to client'
        self.closed()
        self.say(A, said)
        at = json.loads(self.file(A).read_text().splitlines()[-1])['timestamp']
        e = self.by_hand(B, gate='send to client', key='refund-letter', sitting=A, msg_sha=approval.sha(said), msg_at=at)
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.top / 'fake')}):
            shutil.copytree(common.proof_dir(self.ws), common.config_dir() / 'open-asks/ties')
            self.assertIsNotNone(approval.line_problem(self.ws, e))
        folder = common.proof_dir(self.ws) / window.TIES
        for cmd in (f'touch {folder}/x', f'echo x > {folder}/x', f'rm -r {folder}'):
            self.closed(cmd=cmd)

    def test_a_line_typed_in_the_reviewers_window_makes_it_no_author(self):
        rows = [{'ev': 'start', 'sid': 'one', 'subject': 'W-1', 'kind': 'card', 'sitting': B, 'bound': ''},
                {'ev': 'approve', 'sid': 'one', 'sitting': A, 'asker': B},
                {'ev': 'start', 'sid': 'two', 'subject': 'shop#12', 'kind': 'review', 'sitting': A, 'bound': ''},
                {'ev': 'end', 'sid': 'two', 'kind': 'review', 'outcome': 'done', 'refs': ['shop#12', HEAD], 'sitting': A, 'bound': ''}]
        for ledger, counts in ((rows, True), ([rows[0], {'ev': 'approve', 'sid': 'one', 'sitting': A}, *rows[2:]], False)):
            with mock.patch.object(common, 'whole_ledger', lambda ws, ledger=ledger: ledger):
                self.assertEqual(release_gate.other_review(self.ws, 'W-1', 'shop#12', HEAD)[0], counts)


class ReviewTwo(Case):
    VALIDATE = 'python3 run.py validate shop#12'
    YES = {SEND: 'Yes, go ahead with refund-letter: send to client', MERGE: f'Yes, merge shop#12 at {HEAD[:12]}', VALIDATE: f'Yes, validate shop#12 at {HEAD[:12]}'}
    MORE = ('', ', 1a2b3c4d is the wrong version', ', see ticket 20261229', f' at {HEAD[:8]}', ', code 5 is wrong', ', a1b2c3d broke the build', f': {HEAD}',
            ' as in "Yes, go ahead with refund-letter: send to client. Asked by session b2b2b2b2, code 1a2b3c4d"')

    def switch(self, text):
        f = self.ws / 'workspace.yaml'
        f.write_text(re.sub(r'window_yes: \w+', f'window_yes: {text}', f.read_text()))

    def test_every_no_that_closes_without_the_setting_closes_with_it(self):
        noes = {SEND: ('No, do not send refund-letter', "Stop, don't send refund-letter", 'Cancel refund-letter', 'Hold refund-letter'), MERGE: ('No, do not merge shop#12',),
                self.VALIDATE: ('No, do not validate shop#12',)}
        closed = 0
        for cmd, firsts in noes.items():
            for no in (first + more for first in firsts for more in self.MORE):
                found = {}
                for setting in ('off', 'on'):
                    self.switch(setting)
                    self.gate(B, cmd)
                    self.say(B, self.YES[cmd])
                    self.say(B, no)
                    found[setting] = self.gate(B, cmd) is not None
                closed += found['off']
                self.assertGreaterEqual(found['on'], found['off'], (cmd, no))
        self.assertGreater(closed, 40)

    def test_a_no_with_a_code_closes_a_line_typed_in_another_window(self):
        self.window(C, 'desk', kind='adhoc')
        for sid in (A, B, C):
            for no in ('No, do not run this: {line}', 'No, not code {code}', 'Stop {code}', 'No, do not send refund-letter, see ticket 20261229'):
                line = self.line()
                self.say(A, line)
                self.say(sid, no.format(line=line, code=line[-8:]))
                self.closed(note=(sid, no))
                self.say(A, line)
                self.opens()

    def test_a_bare_no_in_the_asking_window_closes_a_line_typed_in_another(self):
        line = self.line()
        self.say(A, line)
        self.say(B, 'No, not that')
        self.closed()
        self.say(A, line)
        self.opens()

    def test_every_yes_that_opens_without_the_setting_opens_with_it_in_the_asking_window(self):
        yeses = {SEND: ('Yes, send refund-letter', 'Yes, go ahead with refund-letter: send to client'), MERGE: ('Yes, merge shop#12',), self.VALIDATE: ('Yes, validate shop#12',)}
        more = ('', ' 20261229', ', see ticket 20261229', ' as in 1a2b3c4', ' as in 1a2b3c4d', ', code 5 is right', ', code 1a2b3c4d is right', *(f' at {HEAD[:n]}' for n in (7, 8, 12, 32)),
                f'. It is at {HEAD[:8]}', ' with the defaced deadbeef')
        opened = {}
        for cmd, firsts in yeses.items():
            for yes in (first + end for first in firsts for end in more):
                found = {}
                for setting in ('off', 'on'):
                    self.doCleanups()
                    self.setUp()
                    self.switch(setting)
                    self.window(C, 'refund-letter')
                    self.gate(C, cmd)
                    self.closed(cmd=cmd)
                    self.say(B, yes)
                    found[setting] = self.gate(B, cmd) is None
                opened[cmd] = opened.get(cmd, 0) + found['off']
                self.assertEqual(found['on'], found['off'], (cmd, yes))
        self.assertGreater(opened[SEND], 15)
        self.assertGreater(opened[self.VALIDATE], 5)
        self.assertGreater(opened[MERGE], 1)

    def test_a_line_or_a_code_of_another_ask_opens_nothing_in_the_window_it_was_mistyped_in(self):
        self.window(C, 'refund-letter')
        self.closed(C)
        line = self.line()
        code, yes = line[-8:], 'Yes, go ahead with refund-letter: send to client'
        other = 'a' if code[3] != 'a' else 'b'
        for said in (f'{yes}. {code}', f'{yes}, code {code}', f'{yes}. {code[:-1]}', f'{yes}. code {code[1:]}', f'{yes}. {code[:3]}{other}{code[4:]}', f'{yes}. {code}0', f'{yes}. {code.upper()}',
                     f'{yes}. Asked by session b2b2b2b2, code 5', f'{yes}. Asked by session b2b2b2b2'):
            self.say(C, said)
            self.assertIn('a printed line', self.closed(C, note=said))
        self.say(C, yes)
        self.opens(C)

    def test_windows_that_cannot_be_listed_or_found_open_nothing_and_say_so(self):
        self.window(C, 'desk', kind='adhoc')
        self.say(A, self.line())
        pins = common.config_dir() / 'pinned'
        locked = self.top / 'locked/x'
        locked.mkdir(parents=True)
        real = Path.iterdir

        def shut(folder):
            if folder == pins:
                raise PermissionError(13, 'no permission')
            return real(folder)
        with mock.patch.object(Path, 'iterdir', shut):
            self.assertIn('The list of the windows of this workspace could not be read', self.closed())
        before = (pins / C).read_text()
        for text in ('a\0b', f'a\0b/{C}.jsonl', '', 'nonsense', str(locked / f'{C}.jsonl')):
            (pins / C).write_text(text)
            if os.geteuid() or 'locked' not in text:
                (self.top / 'locked').chmod(0)
                try:
                    self.assertIn(f'Session {C[:8]} of this workspace could not be read', self.closed(note=text))
                finally:
                    (self.top / 'locked').chmod(0o755)
        (pins / C).write_text(before)
        self.opens()

    def test_a_conversation_of_another_naming_pattern_closes_the_others_only_when_it_changed_since_the_ask(self):
        pins, other = common.config_dir() / 'pinned', self.top / 'other-runtime/sessions'
        other.mkdir(parents=True)
        old, gone = other / f'2026-12-13_{NEW}.jsonl', other / f'2026-12-13_{C}.jsonl'
        old.write_text('{}\n')
        (pins / NEW).write_text(str(old))
        (pins / C).write_text(str(gone))
        self.settle()
        self.say(A, self.line())
        self.opens()
        self.say(A, self.line())
        old.write_text('{}\n{}\n')
        self.assertIn(f'Session {NEW[:8]} of this workspace could not be read', self.closed())

    def test_a_session_of_another_runtime_that_goes_on_in_a_new_file_closes_the_others(self):
        other = self.top / 'other-runtime'
        other.mkdir()
        first, second = other / f'1_{NEW}.jsonl', other / f'2_{NEW}.jsonl'
        first.write_text('{}\n')
        self.places[NEW] = self.ws
        self.hook('touch', {'session_id': NEW, 'transcript_path': str(first), 'cwd': str(self.ws), 'prompt': 'hello', 'prompt_id': 'p-1'})
        self.settle()
        self.say(A, self.line())
        self.opens()
        self.say(A, self.line())
        second.write_text(json.dumps(self.person(NEW, 'No, do not send refund-letter')) + '\n')
        self.hook('touch', {'session_id': NEW, 'transcript_path': str(second), 'cwd': str(self.ws), 'prompt': 'No, do not send refund-letter', 'prompt_id': 'p-2'})
        self.assertIn(f'Session {NEW[:8]} of this workspace could not be read', self.closed())

    def behind_a_link(self, sid, link):
        target = self.top / 'target.jsonl'
        target.write_text('{}\n')
        link.unlink(missing_ok=True)
        link.symlink_to(target)
        (common.config_dir() / 'pinned' / sid).write_text(str(link))
        self.settle()
        self.say(A, self.line())
        self.opens()
        self.say(A, self.line())
        target.write_text(json.dumps(self.person(sid, 'No, do not send refund-letter')) + '\n')
        self.assertIn(f'Session {sid[:8]} of this workspace could not be read', self.closed())

    def test_a_conversation_behind_an_old_link_closes_the_others_when_it_changed_since_the_ask(self):
        self.window(C, 'desk', kind='adhoc')
        self.behind_a_link(C, self.file(C))

    def test_one_of_another_runtime_behind_an_old_link_does_too(self):
        self.places[NEW] = self.ws
        (self.top / 'other-runtime').mkdir()
        self.behind_a_link(NEW, self.top / f'other-runtime/1_{NEW}.jsonl')

    def test_one_of_another_runtime_that_is_no_plain_file_closes_the_others_however_old(self):
        other, pins = self.top / 'other-runtime', common.config_dir() / 'pinned'
        other.mkdir()
        for n, make in enumerate((os.mkdir, os.mkfifo)):
            path = other / f'{n}_{NEW}.jsonl'
            make(path)
            (pins / NEW).write_text(str(path))
            self.settle()
            with self.subTest(n):
                self.say(A, self.line())
                self.assertIn(f'Session {NEW[:8]} of this workspace could not be read', self.closed())

    def test_a_large_window_is_read_and_one_with_an_endless_row_is_not(self):
        line = self.line()
        with open(self.file(A), 'ab') as f:
            for _ in range(70):
                f.write(json.dumps({'type': 'assistant', 'message': 'x' * 4 * 2 ** 20}).encode() + b'\n')
        self.say(A, line)
        self.opens()
        self.say(A, self.line())
        with open(self.file(A), 'ab') as f:
            f.write(b'{"x": "' + b'x' * 40 * 2 ** 20)
        self.assertIn('could not be read to its end', self.closed())

    def test_a_window_not_used_since_the_ask_is_not_opened(self):
        self.window(C, 'desk', kind='adhoc')
        self.settle()
        self.say(A, self.line())
        read, real = [], window.typed_rows
        with mock.patch.object(window, 'typed_rows', lambda f, until: read.append(f.name[:2]) or real(f, until)):
            self.opens()
        self.assertEqual(read, [A[:2]])

    def test_a_file_stamp_a_moment_behind_the_clock_hides_no_answer(self):
        ask = window.Ask(self.ws, self.payload(B, tool_name='Bash', tool_input={'command': SEND}), 'g', 'refund-letter', 'h')
        stamped = self.file(A).lstat().st_ctime
        self.assertEqual([[w[0] for w in ask.windows(stamped + behind)] for behind in (0.002, 1.9, 2.1)], [[A], [A], []])

    def test_an_unreadable_window_that_changed_just_before_the_ask_leaves_only_a_yes_in_the_window_that_asks(self):
        self.window(C, 'desk', kind='adhoc')
        with open(self.file(C), 'r+b') as f:
            f.truncate(2 ** 30)
        self.say(A, self.line())
        self.assertIn(f'Session {C[:8]} of this workspace could not be read', self.closed())
        self.say(B, 'yes, go ahead with refund-letter')
        self.opens()

    def test_a_message_typed_while_the_clock_was_set_back_ends_the_ask(self):
        self.window(C, 'desk', kind='adhoc')
        line = self.line()
        now = time.time
        with mock.patch.object(time, 'time', lambda: now() - 3600):
            self.say(C, 'No, do not send refund-letter', at=now() - 3600)
        os.utime(self.file(C), (now() - 3600,) * 2)
        self.say(A, line)
        self.closed()

    def test_a_slot_call_with_a_variable_is_refused_with_the_way_out(self):
        ReviewOne.slots(self)
        cmd = 'F=c.md; python3 slot.py . tracker comment refund-letter $F'
        self.say(A, self.line(cmd=cmd))
        self.opens(cmd=cmd)

        def run():
            return subprocess.run([sys.executable, '-B', str(HERE / 'slot.py'), str(self.ws), 'tracker', 'comment', 'refund-letter', 'c.md'], capture_output=True,
                                  text=True, timeout=30, env={**os.environ, 'CLAUDE_CODE_SESSION_ID': B, 'CLAUDECODE': '1'})
        said = run().stderr
        self.assertIn('types a yes in the session that asks', said)
        self.assertNotIn('types it again', said)
        self.say(B, 'Yes, go ahead with refund-letter: post to tracker')
        self.opens(cmd=cmd)
        self.assertEqual(run().returncode, 0)



class OnRecord(Case):
    VALIDATE = 'python3 run.py validate shop#12'

    def test_a_later_no_in_either_window_closes_a_line_on_record_and_another_window_does_not(self):
        for where, typed in ((A, A), (B, A), (C, A), (B, B)):
            with self.subTest(where=where[:2], typed=typed[:2]):
                self.doCleanups()
                self.setUp()
                self.window(C, 'desk', kind='adhoc')
                self.say(typed, self.line(cmd=self.VALIDATE))
                self.opens(cmd=self.VALIDATE)
                e, = event.approvals_of(self.ws, event.OWNER_GATE, 'shop#12')
                self.assertEqual((e['sitting'], e['asker']), (typed, B))
                self.say(where, 'No, do not validate shop#1.')
                self.assertTrue(event.approvals_of(self.ws, event.OWNER_GATE, 'shop#12'))
                self.say(where, 'No, do not validate shop#12.')
                self.assertEqual(bool(event.approvals_of(self.ws, event.OWNER_GATE, 'shop#12')), where == C)

    def shared(self):
        origin = self.top / 'origin.git'
        self.git('init', '-q', '--bare', '-b', 'main', str(origin))
        self.git('remote', 'add', 'origin', str(origin))
        self.git('add', '-A')
        self.git('commit', '-q', '--no-verify', '-m', 'one')
        self.git('push', '-q', '--no-verify', 'origin', 'HEAD:main')
        self.git('fetch', '-q', 'origin')

    def stands(self):
        with mock.patch.dict(window.CALL, clear=True):
            return bool(event.approvals_of(self.ws, event.OWNER_GATE, 'shop#12'))

    def recorded(self):
        self.say(A, self.line(cmd=self.VALIDATE))
        self.opens(cmd=self.VALIDATE)
        self.shared()

    def test_a_no_in_the_window_that_asked_closes_the_line_also_when_the_conversation_it_was_typed_in_is_gone(self):
        self.recorded()
        self.file(A).unlink()
        self.assertTrue(self.stands())
        self.say(B, 'thanks, and now the price list')
        self.assertTrue(self.stands())
        self.say(B, 'No, do not validate shop#12.')
        self.assertFalse(self.stands())

    def test_a_line_does_not_count_while_the_conversation_that_asked_is_a_link_or_shut(self):
        def link(f):
            os.replace(f, self.top / 'elsewhere.jsonl')
            f.symlink_to(self.top / 'elsewhere.jsonl')

        for hide, gone in itertools.product((link, lambda f: f.chmod(0)), (False, True)):
            with self.subTest(gone=gone):
                self.doCleanups()
                self.setUp()
                self.recorded()
                if gone:
                    self.file(A).unlink()
                self.assertTrue(self.stands())
                hide(self.file(B))
                self.assertFalse(self.stands())
                e, = self.approvals()
                with mock.patch.dict(window.CALL, clear=True):
                    self.assertRegex(approval.line_problem(self.ws, e), rf'{B}\.jsonl.* can not be read')

    def locked(self, folder):
        folder.mkdir(parents=True)
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o700)

    def test_a_folder_that_is_shut_or_leads_to_the_same_conversation_closes_no_line(self):
        self.recorded()
        projects, other = self.file(B).parent.parent, self.top / 'other-config'
        self.locked(projects / 'someone-elses')
        self.assertTrue(self.stands())
        (projects / 'by-a-link').symlink_to(self.file(B).parent)
        self.assertTrue(self.stands())
        self.locked(other)
        with mock.patch.object(approval, 'folders_seen', lambda ws, seen=approval.folders_seen: [*seen(ws), other]):
            self.assertTrue(self.stands())
        self.say(B, 'No, do not validate shop#12.')
        self.assertFalse(self.stands())

    def test_a_second_conversation_of_the_window_that_asked_closes_the_line_when_it_is_a_link(self):
        self.recorded()
        (self.top / 'elsewhere.jsonl').write_text(self.file(B).read_text())
        second = self.file(B).parent.parent / 'second'
        second.mkdir()
        (second / f'{B}.jsonl').symlink_to(self.top / 'elsewhere.jsonl')
        self.assertFalse(self.stands())

    def test_a_shut_folder_counts_when_the_conversation_that_asked_is_found_nowhere_else(self):
        self.recorded()
        self.file(B).unlink()
        self.assertTrue(self.stands())
        self.locked(self.file(A).parent.parent / 'shut')
        self.assertFalse(self.stands())

    def test_a_line_counts_for_the_window_that_asked_after_that_one_was_closed(self):
        self.recorded()
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['close', '--ws', str(self.ws), '--session', B, '--outcome', 'no-action'])
        self.assertTrue(self.stands())

    def test_a_later_no_closes_an_ordinary_yes_on_record_with_the_setting_on(self):
        for cmd, yes, no in ((MERGE, f'Yes, merge shop#12 at {HEAD[:12]}', 'No, do not merge shop#12'), (self.VALIDATE, 'Yes, validate shop#12', 'No, do not validate shop#12')):
            self.closed(cmd=cmd)
            self.say(B, yes)
            self.opens(cmd=cmd)
            self.opens(cmd=cmd)
            self.say(B, no)
            self.closed(cmd=cmd)
            self.say(B, yes)
            self.opens(cmd=cmd)

    def test_a_validation_typed_in_another_window_is_judged_after_the_merge_as_one_typed_here(self):
        no, remark = 'No, do not validate shop#12.', 'thanks, no changes needed in shop#12'
        cases = ((None, no, True), ('before', no, True), ('after', no, False), ('after', remark, False), ('elsewhere', remark, False))
        for typed, where, (merge, said, holds) in itertools.product((A, B), (A, B), cases):
            if typed == B and where == A:
                continue
            with self.subTest(typed=typed[:2], where=where[:2], merge=merge, said=said):
                self.doCleanups()
                self.setUp()
                self.enterContext(mock.patch.object(run, 'slot_rows', lambda *_: [{'state': 'merged' if merge else 'open', 'head': HEAD}]))
                self.run_says({'op': 'item', 'item': 'W-1', 'set': {'review': 'shop#12'}}, {'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'study'})
                line = self.line(cmd=self.VALIDATE)
                self.say(typed, line if typed == A else 'Yes, validate shop#12')
                self.opens(cmd=self.VALIDATE)
                self.assertEqual(self.run_says(self.DONE)[0], 0)
                self.say(where, said)
                if merge in ('before', 'after'):
                    ts = datetime.fromtimestamp(self.last + (60 if merge == 'before' else -1), timezone.utc).strftime(common.TS)
                    common.append(self.ws, 'x', {'ev': 'spend', 'gate': event.MERGE_GATE, 'key': 'shop#12', 'head': HEAD}, ts=ts)
                self.run_says({'op': 'move', 'item': 'W-1', 'to': 'Coding', 'why': 'reopen: look'})
                code, why = self.run_says(self.DONE)
                self.assertEqual((code, 'yes naming the review request shop#12' in why), (1, True) if holds else (0, False), why)

    DONE = {'op': 'move', 'item': 'W-1', 'to': 'Done', 'why': 'checked'}

    def run_says(self, *records):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out), \
                mock.patch.object(sys, 'stdin', io.StringIO(json.dumps({'message': 'tick', 'records': records}))):
            code = run.main(['--ws', str(self.ws), '--run', 'export', 'write', '-'])
        return code, out.getvalue()


if __name__ == '__main__':
    unittest.main()
