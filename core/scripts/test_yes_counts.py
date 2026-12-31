#!/usr/bin/env python3
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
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
import prepush  # noqa: E402
import run  # noqa: E402
import slot  # noqa: E402
import window  # noqa: E402

GATE, KEY, STAMP = event.OWNER_GATE, 'R-1', '2026-01-05T09:00:00.000Z'
SAY = 'Yes, validate R-1.'
SEND = 'send to client'


def person(sid='c1', text=SAY, stamp=STAMP):
    return {'type': 'user', 'uuid': f'u-{stamp}-{len(text)}', 'sessionId': sid, 'origin': {'kind': 'human'}, 'timestamp': stamp, 'message': {'content': text}}


class Case(unittest.TestCase):
    storage = 'git'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(os.path.realpath(tmp.name))
        self.projects = Path(os.environ['CLAUDE_CONFIG_DIR']) / 'projects'
        shutil.rmtree(self.projects, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.projects, True)
        self.enterContext(mock.patch.dict(os.environ, {'TRAMPO_USER': 'Robin Vale'}))
        self.ws = testenv.workspace(self.top / 'ws', storage=self.storage, extra=f'gated_commands:\n  {SEND}: slot\\.py \\S+ chat post\n')
        if self.storage == 'git':
            testenv.sh(self.top, 'git', 'init', '-q', '--bare', '-b', 'main', 'team.git')
            testenv.sh(self.ws, 'git', 'remote', 'add', 'origin', str(self.top / 'team.git'))
            self.share()

    def share(self):
        testenv.sh(self.ws, 'git', 'add', '-A')
        testenv.sh(self.ws, 'git', 'commit', '-q', '--allow-empty', '-m', 'share')
        testenv.sh(self.ws, 'git', 'push', '-q', 'origin', 'main')

    def yes(self, sid='c1', path=None, lines=None, cmd='run.py validate R-1'):
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'card', '--subject', 'W-1', '--session', sid])
        f = path or testenv.sitting(self.ws, sid, *(lines or [person(sid)]))
        self.assertIsNone(hooks.ask(self.ws, {'session_id': sid, 'transcript_path': str(f)}, GATE, KEY, cmd))
        return Path(f)

    def rewrite(self, change):
        for f in (self.ws / 'telemetry/events').glob('*.jsonl'):
            rows = [json.loads(line) for line in f.read_text().splitlines()]
            f.write_text(''.join(json.dumps(change(e) if e.get('ev') == 'approve' else e) + '\n' for e in rows))

    def plant(self, **over):
        f = self.ws / 'telemetry/events/x.jsonl'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({'ev': 'approve', 'by': 'Robin Vale', 'via': 'typed', 'sid': 'x', 'event_id': 'x-1', 'ts': STAMP, 'gate': GATE, 'key': KEY,
                                 'msg_sha': 'f' * 64, 'msg_at': STAMP, 'sitting': 'c1', **over}) + '\n')

    def counts(self):
        return event.approver_of(self.ws, GATE, KEY) is not None

    def refused(self, *words):
        self.assertFalse(self.counts())
        said = event.not_counted(self.ws, GATE, KEY)
        for word in (*words, 'types it again'):
            self.assertIn(word, said)


class Honest(Case):
    def test_typed_here_before_and_after_it_is_shared(self):
        self.yes()
        self.assertTrue(self.counts())
        self.assertEqual(event.not_counted(self.ws, GATE, KEY), '')
        self.share()
        self.assertTrue(self.counts())

    def test_typed_on_another_machine_and_shared(self):
        self.yes().unlink()
        self.share()
        self.assertTrue(self.counts())

    def test_a_workspace_that_moved(self):
        self.yes()
        moved = self.ws.with_name('moved')
        self.ws.rename(moved)
        self.ws = moved
        self.assertTrue(self.counts())

    def test_a_session_that_began_in_another_folder(self):
        other = testenv.project(self.top / 'code')
        other.mkdir(parents=True)
        self.yes(path=testenv.transcript(other / 'c1.jsonl', person()))
        self.assertTrue(self.counts())

    def test_a_session_that_was_compacted_cleared_or_forked(self):
        edge = {'type': 'system', 'subtype': 'compact_boundary', 'sessionId': 'c1'}
        for name, sid, lines in (('compacted', 'c1', [person(), edge]), ('cleared', 'c1', [person()]), ('new id', 'c2', [person('c2')]), ('old id', 'c2', [person('c1')])):
            with self.subTest(name):
                self.yes(sid, lines=lines)
                testenv.sitting(self.ws, 'c9', ('human', 'go'))
                self.assertTrue(self.counts())
                shutil.rmtree(self.ws / 'telemetry')
                shutil.rmtree(self.ws / '.trampo')
                shutil.rmtree(self.projects)

    def test_a_line_of_an_older_version_that_carries_no_hash(self):
        f = self.yes()
        self.rewrite(lambda e: {k: v for k, v in e.items() if k not in ('msg_sha', 'msg_at')})
        f.unlink()
        self.refused('not in the team\'s shared copy')
        self.share()
        self.assertTrue(self.counts())

    def bridge(self):
        folder = common.state_dir(self.ws) / 'ask'
        folder.mkdir(parents=True)
        rows = [{'ev': 'ask', 'key': 'k1', 'subject': KEY, 'at': '2026-01-05T08:00:00Z'},
                {'ev': 'answer', 'key': 'k1', 'id': 'r1', 'by': 'Robin Vale', 'text': 'Yes, validate R-1', 'at': '2026-01-05T09:00:00Z'}]
        (folder / 'a.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        return self.yes(lines=[('human', 'go on')], cmd='run.py validate R-1 # ask-yes r1'), folder

    def test_a_reply_through_the_ask_slot_here_and_from_another_machine(self):
        f, folder = self.bridge()
        self.assertTrue(self.counts())
        shutil.rmtree(folder)
        self.refused('bridge records')
        f.unlink()
        self.refused('not in the team\'s shared copy')
        self.share()
        self.assertTrue(self.counts())

    def test_a_reply_that_a_later_one_took_back_does_not_count_even_when_shared(self):
        f, folder = self.bridge()
        f.unlink()
        self.share()
        with (folder / 'a.jsonl').open('a') as h:
            h.write(json.dumps({'ev': 'answer', 'key': 'k1', 'id': 'r2', 'by': 'Robin Vale', 'text': 'no', 'at': '2026-01-05T10:00:00Z'}) + '\n')
        self.refused('followed by r2')

    def test_the_same_words_typed_again_count_when_the_first_line_does_not(self):
        self.yes().unlink()
        self.assertFalse(self.counts())
        self.yes('c2', lines=[person('c2', stamp='2026-02-05T09:00:00.000Z')])
        self.assertTrue(self.counts())


class Files(Case):
    storage = 'files'

    def test_typed_here_and_on_another_machine(self):
        f = self.yes()
        self.assertTrue(self.counts())
        f.unlink()
        self.assertTrue(self.counts())

    def test_a_line_whose_conversation_is_here_and_holds_no_such_message(self):
        self.plant()
        self.assertTrue(self.counts())
        testenv.sitting(self.ws, 'c1', ('human', 'go on'))
        self.refused('no message a person typed')


class NotCounted(Case):
    def test_a_transcript_that_is_gone_before_the_line_was_shared(self):
        self.yes().unlink()
        self.refused('is not on this machine', 'not in the team\'s shared copy')

    def test_a_line_nobody_typed(self):
        self.plant()
        self.refused('is not on this machine')
        testenv.sitting(self.ws, 'c1', ('human', 'go on'))
        self.refused('no message a person typed')
        self.share()
        self.refused('no message a person typed')

    def test_a_line_that_points_at_another_message(self):
        for text, stamp, over in (('Yes, validate R-2.', STAMP, {}), ('No, do not validate R-1.', STAMP, {}), (SAY, '2026-01-05T09:00:01.000Z', {}),
                                  (SAY, STAMP, {'msg_at': None}), (SAY, STAMP, {'msg_at': ''}), (SAY, STAMP, {'msg_sha': 7}), (SAY, STAMP, {'via': None, 'msg_sha': None})):
            with self.subTest(text=text, stamp=stamp, over=over):
                self.plant(**{'msg_sha': approval.sha(text), **over})
                testenv.sitting(self.ws, 'c1', person(text=text, stamp=stamp))
                self.assertFalse(self.counts())
        self.plant(msg_sha=approval.sha(SAY))
        testenv.sitting(self.ws, 'c1', person())
        self.assertTrue(self.counts())
        testenv.sitting(self.ws, 'c1', {**person(), 'origin': {'kind': 'peer'}})
        self.refused('no message a person typed')

    def test_a_message_that_only_holds_the_time_of_the_line_is_not_the_one(self):
        self.plant(msg_sha=approval.sha(SAY))
        testenv.sitting(self.ws, 'c1', {**person(stamp='2026-01-05T10:00:00.000Z'), 'note': STAMP})
        self.refused('no message a person typed')

    def test_a_sitting_that_reaches_into_a_folder_is_no_name(self):
        f = Path(testenv.sitting(self.ws, 'c1', person()))
        (f.parent / 'sub').mkdir()
        f.rename(f.parent / 'sub/c1.jsonl')
        self.plant(sitting='sub/c1', msg_sha=approval.sha(SAY))
        self.refused('is not on this machine')

    def test_a_sitting_in_other_letters_is_not_the_one(self):
        self.plant(sitting='C1', msg_sha=approval.sha(SAY))
        testenv.sitting(self.ws, 'c1', person())
        self.assertFalse(self.counts())

    def test_a_project_folder_that_is_a_link_is_not_read(self):
        f = self.yes()
        f.parent.rename(self.top / 'elsewhere')
        f.parent.symlink_to(self.top / 'elsewhere')
        self.refused(str(f), 'can not be read')

    def test_a_grant_line_in_an_approvers_name_is_read_like_a_typed_one(self):
        self.plant(via='grant')
        self.refused('is not on this machine')

    def test_a_sitting_or_an_id_that_is_no_name_finds_nothing(self):
        for over in ({'sitting': '../c1'}, {'sitting': None}, {'sitting': '*'}, {'event_id': None}, {'sid': '../x'}, {'event_id': '--all'}):
            with self.subTest(over):
                self.plant(**over)
                self.assertFalse(self.counts())

    def test_a_shared_line_that_was_changed_here_is_not_the_shared_one(self):
        self.yes().unlink()
        self.share()
        self.rewrite(lambda e: {**e, 'key': 'R-2'})
        self.assertIsNone(event.approver_of(self.ws, GATE, 'R-2'))

    def test_a_transcript_that_is_there_and_can_not_be_read_is_named(self):
        f = self.yes()
        self.share()
        f.chmod(0)
        self.refused(str(f), 'can not be read')
        f.unlink()
        os.mkfifo(f)
        self.refused(str(f), 'can not be read')
        f.unlink()
        f.symlink_to(self.top / 'elsewhere.jsonl')
        self.refused(str(f), 'can not be read')


HEAD = 'a1b2c3d4e5f6' + '0' * 28


class Commit(Case):
    def says(self, text, **line):
        self.plant(msg_sha=approval.sha(text), **line)
        testenv.sitting(self.ws, 'c1', person(text=text))
        return approval.line_problem(self.ws, event.on_record(self.ws, line.get('gate', GATE), KEY)[0])

    def test_a_merge_line_needs_a_yes_to_merge_at_its_own_commit(self):
        for text in ('Yes, validate R-1.', f'Yes, validate R-1 at {HEAD}.', 'Yes, post the comment on R-1.', 'Yes, merge R-1.', f'Yes, merge R-1 at {"b" * 40}.', f'Yes to R-1. Yes, merge R-2 at {HEAD}.'):
            for head in (HEAD, None):
                with self.subTest(text=text, head=head):
                    self.assertIn('the commit', self.says(text, gate=event.MERGE_GATE, head=head) or '')
                    self.assertIsNone(event.merge_yes(self.ws, KEY))
        self.assertIn('the commit', self.says(f'Yes, merge R-1 at {HEAD}.', gate=event.MERGE_GATE) or '')
        for named in (HEAD, HEAD[:12], HEAD[:12].upper()):
            self.assertIsNone(self.says(f'Yes, merge R-1 at {named}.', gate=event.MERGE_GATE, head=HEAD))
            self.assertIsNotNone(event.merge_yes(self.ws, KEY))

    def test_a_validation_line_carries_a_commit_only_when_the_yes_names_it(self):
        for text in (SAY, f'Yes, merge R-1 at {HEAD}.', f'Yes, validate R-1 at {"b" * 40}.'):
            with self.subTest(text):
                self.assertIn('the commit', self.says(text, head=HEAD) or '')
        self.assertIsNone(self.says(SAY))
        self.assertIsNone(self.says(f'Yes, validate R-1 at {HEAD[:12]}.', head=HEAD))

    def test_a_reply_through_the_ask_slot_names_no_commit(self):
        folder = common.state_dir(self.ws) / 'ask'
        folder.mkdir(parents=True)
        rows = [{'ev': 'ask', 'key': 'k1', 'subject': KEY, 'at': '2026-01-05T08:00:00Z'},
                {'ev': 'answer', 'key': 'k1', 'id': 'r1', 'by': 'Robin Vale', 'text': 'yes', 'at': '2026-01-05T09:00:00Z'}]
        (folder / 'a.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        self.plant(via='bridge', ref='r1')
        self.assertTrue(self.counts())
        self.plant(via='bridge', ref='r1', head=HEAD)
        self.refused('the commit')


class OneGate(Case):
    def setUp(self):
        super().setUp()
        self.since('2026-01-01T00:00:00.000Z')

    def since(self, at):
        common.write_record(common.proof_dir(self.ws) / approval.RULE_SINCE, at)

    def lines(self, text, *lines, key=KEY):
        testenv.sitting(self.ws, 'c1', person(text=text))
        f = self.ws / 'telemetry/events/x.jsonl'
        f.parent.mkdir(parents=True, exist_ok=True)
        rows = [{'ev': 'approve', 'by': 'Robin Vale', 'via': 'typed', 'sid': 'x', 'event_id': f'x-{n}', 'ts': STAMP, 'key': key, 'msg_sha': approval.sha(text),
                 'msg_at': STAMP, 'sitting': 'c1', **line} for n, line in enumerate(lines)]
        f.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        return [approval.line_problem(self.ws, r) for r in rows]

    def test_a_yes_that_says_another_act_opens_no_validation_and_no_close(self):
        for gate, other, own in ((GATE, 'Yes, post the comment on R-1.', SAY), (event.SKIP_GATE, 'Yes, send R-1.', 'Yes, close R-1 as done without QA.')):
            for mark in ({}, {'one_gate': True}):
                with self.subTest(gate=gate, mark=mark):
                    self.assertIn('a yes to this says', self.lines(other, {'gate': gate, **mark})[0] or '')
                    self.assertEqual(self.lines(own, {'gate': gate, **mark}), [None])

    def test_a_used_yes_stands_behind_no_line_of_another_gate(self):
        used = {'gate': SEND, 'one_gate': True}
        for mark in ({}, {'one_gate': True}):
            for text, borrowed in (('Yes, go ahead with R-1.', 'publish'), (SAY, 'publish')):
                with self.subTest(text=text, mark=mark):
                    self.assertIn('one yes opens one gate', self.lines(text, used, {'gate': borrowed, **mark})[1] or '')
        self.assertEqual(self.lines('Yes, send to client and publish: R-1.', used, {'gate': 'publish', 'one_gate': True}), [None, None])
        self.assertEqual(self.lines('Yes, go ahead with R-1.', used, used), [None, None])
        self.assertEqual([bool(why) for why in self.lines('Yes, go ahead with R-1.', used, {'gate': 'publish', 'one_gate': True})], [True, True])
        binding.keep_first(self.ws, event.on_record(self.ws, SEND, KEY)[0])
        self.assertEqual([bool(why) for why in self.lines('Yes, go ahead with R-1.', {'gate': 'publish', 'one_gate': True}, used)], [True, False])
        self.assertEqual(self.lines('Yes, go ahead with R-1.', used, {'gate': 'publish', 'one_gate': True, 'key': 'R-2'})[0], None)

    def test_a_record_from_before_the_rule_counts_as_it_did(self):
        for since in ('', '2026-02-01T00:00:00.000Z', 'x'):
            self.since(since)
            self.assertEqual(self.lines('Yes, go ahead with R-1.', {'gate': GATE}, {'gate': event.SKIP_GATE}), [None, None])
        self.assertIn('a yes to this says', self.lines('Yes, go ahead with R-1.', {'gate': GATE, 'one_gate': True})[0] or '')

    def test_the_time_is_set_once_by_the_first_hook(self):
        f = common.proof_dir(self.ws) / approval.RULE_SINCE
        f.unlink()
        approval.keep_folder(self.ws, None)
        at = common.read_record(f)
        self.assertLess(abs(approval.when({'at': at}) - time.time()), 60)
        approval.keep_folder(self.ws, None)
        self.assertEqual(common.read_record(f), at)

    def test_a_line_that_says_it_validates_needs_a_sentence_that_does(self):
        line = {'gate': GATE, 'one_gate': True, 'validates': True}
        self.assertIn('validates nothing', self.lines('Yes, R-1 is fine, please validate the rest.', line)[0] or '')
        self.assertEqual(self.lines(SAY, line), [None])

    def test_the_push_check_reads_the_same_rule(self):
        key, text = 'workspace.yaml', 'Yes, go ahead with workspace.yaml.'
        for other, counts in (('control file', True), (SEND, False)):
            self.lines(text, {'gate': other, 'one_gate': True}, key=key)
            e = {'ev': 'approve', 'gate': 'control file', 'by': 'Robin Vale', 'via': 'typed', 'key': key, 'msg_sha': approval.sha(text), 'msg_at': STAMP, 'sitting': 'c1', 'one_gate': True}
            why = approval.proof_problem(self.ws, e, ['Robin Vale'])
            self.assertEqual(why is None, counts, why)

    def test_a_reply_through_the_ask_slot(self):
        folder = common.state_dir(self.ws) / 'ask'
        folder.mkdir(parents=True)
        for text, counts in (('yes', False), ('Yes, validate R-1', True)):
            rows = [{'ev': 'ask', 'key': 'k1', 'subject': KEY, 'at': '2026-01-05T08:00:00Z'},
                    {'ev': 'answer', 'key': 'k1', 'id': 'r1', 'by': 'Robin Vale', 'text': text, 'at': '2026-01-05T09:00:00Z'}]
            (folder / 'a.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
            for mark in ({}, {'one_gate': True}):
                self.plant(via='bridge', ref='r1', **mark)
                self.assertEqual(self.counts(), counts)


class Folders(Case):
    def test_the_environment_of_a_reader_names_no_folder(self):
        own = self.top / 'own'
        (own / 'projects/a').mkdir(parents=True)
        testenv.transcript(own / 'projects/a/zz.jsonl', person('zz'))
        self.plant(sitting='zz', msg_sha=approval.sha(SAY))
        testenv.sitting(self.ws, 'c1', ('human', 'go on'))
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(own), 'XDG_CONFIG_HOME': str(own), 'HOME': str(own)}):
            self.refused('is not on this machine')

    def test_a_person_with_two_config_folders(self):
        first = self.yes()
        second = self.top / 'second/projects/a'
        second.mkdir(parents=True)
        start = {'session_id': 'c2', 'cwd': str(self.ws), 'transcript_path': testenv.transcript(second / 'c2.jsonl', ('human', 'go on'))}
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(second.parent.parent)}), mock.patch.object(hooks, 'install_checks'), \
                mock.patch.object(hooks, 'detach') as sync:
            hooks.start(start)
            sync.assert_called_once()
            self.assertEqual(len(approval.folders_seen(self.ws)), 2)
            self.assertTrue(self.counts())
            first.unlink()
            self.assertFalse(self.counts())
            self.yes('c2', path=testenv.transcript(second / 'c2.jsonl', person('c2')))
            self.assertTrue(self.counts())
        self.assertTrue(self.counts())

    def test_only_a_folder_of_the_runtimes_own_shape_is_kept(self):
        for path in (None, 7, 'projects/a/c1.jsonl', str(self.top / 'x/a/c1.jsonl'), str(self.top / 'projects/a/c1.txt')):
            approval.keep_folder(self.ws, path)
        self.assertEqual(approval.folders_seen(self.ws), [])


class Grants(Case):
    TITLE = '2026-01-02 send letters'

    def entry(self, title=TITLE, gate=SEND, more=''):
        f = self.ws / approval.GRANTS
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f'# Standing grants\n\n## {title}\nGate: {gate}\nScope: refund-letter\nTarget: refund-letter\nHolder: card\nApproved-by: Robin Vale c0\n{more}')
        self.share()

    def why(self, ref=TITLE):
        return approval.line_problem(self.ws, {'ev': 'approve', 'gate': SEND, 'by': 'grant', 'via': 'grant', 'subject': 'refund-letter', 'ref': ref}) or ''

    def test_a_line_of_a_grant_that_stands(self):
        for title in (self.TITLE, 'send every letter to each client ' * 5):
            self.entry(title)
            self.assertEqual(self.why(approval.shown(title.strip(), 100)), '')

    def test_a_line_of_no_grant_that_stands_for_this_gate(self):
        self.assertIn('no grant that stands now', self.why())
        self.entry()
        for ref in ('made up', None, ''):
            self.assertIn('no grant that stands now', self.why(ref))
        self.entry(gate='publish')
        self.assertIn('no grant that stands now', self.why())
        self.entry(more='Expires: 2026-01-03\n')
        self.assertIn('no grant that stands now', self.why())


class Readers(Case):
    def test_a_merge_yes(self):
        self.plant(gate=event.MERGE_GATE, head='a' * 40)
        self.assertIsNone(event.merge_yes(self.ws, KEY))
        why = slot.merge_check(self.ws, [KEY])[0]
        self.assertIn('is on record and does not count', why)
        self.assertIn('types it again', why)
        self.assertNotIn('and used', why)

    def test_closing_with_qa_skipped(self):
        self.plant(gate=event.SKIP_GATE, key='W-1')
        self.assertFalse(event.skip_approved(self.ws, 'W-1'))
        report = self.ws / 'sessions/W-1/qa-report.md'
        report.parent.mkdir(parents=True)
        report.write_text('Verdict: SKIPPED: no time\n')
        self.assertIn('is on record and does not count', event.qa_problem(self.ws, 'W-1'))

    def gated(self, **line):
        common.append(self.ws, 'card-1', {'ev': 'start', 'kind': 'card', 'subject': 'refund-letter'})
        common.keep_note(self.ws, 'active-sid.c1', 'card-1 card')
        common.append(self.ws, 'card-1', {'ev': 'approve', 'gate': SEND, 'key': 'refund-letter', 'subject': 'refund-letter', 'by': 'Robin Vale', 'via': 'typed',
                                          'sitting': 'c1', 'msg_at': STAMP, **line})
        whys = []
        with mock.patch.dict(os.environ, {prepush.SESSION_MARKS[0]: '1', 'CLAUDE_CODE_SESSION_ID': 'c1'}):
            return slot.unapproved(self.ws, 'chat', ['post', 'refund-letter'], left_out=whys), whys

    def test_a_gated_slot_call(self):
        for text in ('Yes, send refund-letter to the client.', 'Yes, send it to the client.'):
            with self.subTest(text):
                testenv.sitting(self.ws, 'c1', person(text=text))
                self.assertEqual(self.gated(msg_sha=approval.sha(text)), (None, []))
                (self.ws / 'telemetry/events/card-1.jsonl').unlink()
        gate, whys = self.gated(msg_sha='f' * 64)
        self.assertEqual(gate, SEND)
        self.assertIn('no message a person typed', whys[-1])
        (self.ws / 'telemetry/events/card-1.jsonl').unlink()
        gate, whys = self.gated(via='grant', by='grant', sitting=None, msg_at=None, ref='made up', key=None)
        self.assertEqual(gate, SEND)
        self.assertIn('A yes for refund-letter', whys[-1])
        self.assertIn('no grant that stands now', whys[-1])

    def test_the_yes_a_hook_records_for_a_gated_command_opens_the_slot_call(self):
        for n, text in enumerate(('Yes, send refund-letter to the client.', 'Yes, go ahead with refund-letter.')):
            with self.subTest(text):
                sid = f'c{n + 1}'
                with contextlib.redirect_stdout(io.StringIO()):
                    event.main(['open', '--ws', str(self.ws), '--kind', 'card', '--subject', 'refund-letter', '--session', sid])
                f = testenv.sitting(self.ws, sid, person(sid, text))
                call = {'session_id': sid, 'transcript_path': f, 'cwd': str(self.ws), 'tool_name': 'Bash',
                        'tool_input': {'command': f'python3 -B {HERE}/slot.py . chat post refund-letter'}}
                self.assertIsNone(hooks.gate_why(call))
                with mock.patch.dict(os.environ, {prepush.SESSION_MARKS[0]: '1', 'CLAUDE_CODE_SESSION_ID': sid}):
                    self.assertIsNone(slot.unapproved(self.ws, 'chat', ['post', 'refund-letter']))

    def test_the_first_gate_and_each_named_one_stay_open_in_any_order_and_a_third_does_not(self):
        cfg, publish = self.ws / 'workspace.yaml', 'publish the page'
        cfg.write_text(cfg.read_text().replace('chat post\n', f'chat post\n  {publish}: slot\\.py \\S+ tracker comment\n  start an item: slot\\.py \\S+ tracker move\n'))
        self.share()
        send, page, third = ('chat', 'post'), ('tracker', 'comment'), ('tracker', 'move')
        text = f'Yes, go ahead with refund-letter, also {publish}.'
        for n, order in enumerate(((send, send, page, send, page), (page, send, page, send), (send, page, page, send))):
            sid = f'c{n + 1}'
            with contextlib.redirect_stdout(io.StringIO()):
                event.main(['open', '--ws', str(self.ws), '--kind', 'card', '--subject', 'refund-letter', '--session', sid])
            f = testenv.sitting(self.ws, sid, person(sid, text, f'2026-01-05T0{n + 1}:00:00.000Z'))

            def hook(name, verb):
                return hooks.gate_why({'session_id': sid, 'transcript_path': f, 'cwd': str(self.ws), 'tool_name': 'Bash',
                                       'tool_input': {'command': f'python3 -B {HERE}/slot.py . {name} {verb} refund-letter'}})

            def script(name, verb):
                with mock.patch.dict(os.environ, {prepush.SESSION_MARKS[0]: '1', 'CLAUDE_CODE_SESSION_ID': sid}):
                    return slot.unapproved(self.ws, name, [verb, 'refund-letter'])
            opened = []
            for call in order:
                with self.subTest(order=order, call=call, opened=len(opened)):
                    allowed = call == page or order[0] == send
                    self.assertEqual(hook(*call) is None, allowed)
                    opened += [call] if allowed else []
                    for before in opened:
                        self.assertIsNone(script(*before))
            self.assertIn('one yes opens one gate', hook(*third))
            self.assertEqual(script(*third), 'start an item')

    def test_the_hook_says_why_a_line_on_record_does_not_count(self):
        self.plant()
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'card', '--subject', 'W-1', '--session', 'c5'])
        call = {'session_id': 'c5', 'transcript_path': testenv.sitting(self.ws, 'c5', ('human', 'go')), 'cwd': str(self.ws), 'tool_name': 'Bash',
                'tool_input': {'command': f'python3 -B {HERE}/run.py --ws . --run export validate R-1'}}
        self.assertIn('is on record and does not count', hooks.gate_why(call))

    def test_a_large_transcript_is_not_parsed_line_by_line(self):
        f = self.yes()
        filler = json.dumps({'type': 'user', 'sessionId': 'c1', 'timestamp': '2026-01-04T09:00:00.000Z', 'message': {'content': 'x' * 2000}}) + '\n'
        f.write_text(filler * 10000 + f.read_text())
        with mock.patch.object(approval.json, 'loads', side_effect=json.loads) as parsed:
            began = time.monotonic()
            self.assertIsNone(approval.line_problem(self.ws, event.on_record(self.ws, GATE, KEY)[0]))
            self.assertLess(time.monotonic() - began, 1)
        self.assertLess(parsed.call_count, 10)



class LaterNo(Case):
    NO = 'No, do not validate R-1.'

    def heard(self, *said, first=SAY):
        rows = [person(text=text, stamp=f'2026-01-05T09:{n:02d}:00.000Z') for n, text in enumerate((first, *said))]
        return testenv.sitting(self.ws, 'c1', *rows)

    def test_a_no_on_the_subject_after_the_yes_closes_it(self):
        self.yes()
        self.assertTrue(self.counts())
        for said in ((self.NO,), ('thanks', self.NO, 'and the price list'), ('Stop R-1', 'go on with R-2'), ('Cancel R-1',)):
            with self.subTest(said):
                self.heard(*said)
                self.refused('a later message', 'is a no')
        self.heard(self.NO, 'Yes, R-2 is next')
        self.refused('a later message')

    def test_other_words_change_nothing(self):
        self.yes()
        for text in ('No, do not validate R-2.', 'No, do not validate R-10.', 'No, not R-1-old', 'thanks, R-1 looks fine', 'No', 'no rush with the price list'):
            with self.subTest(text):
                self.heard(text)
                self.assertTrue(self.counts())

    def test_a_no_from_before_the_yes_changes_nothing(self):
        self.yes(lines=[person(text=self.NO, stamp='2026-01-05T08:00:00.000Z'), person()])
        self.assertTrue(self.counts())

    def test_a_no_with_no_time_or_typed_while_the_assistant_works_closes(self):
        f = self.yes()
        untimed = {**person(text=self.NO), 'timestamp': None}
        queued = {'type': 'attachment', 'uuid': 'q-1', 'sessionId': 'c1', 'timestamp': '2026-01-05T09:05:00.000Z',
                  'attachment': {'type': 'queued_command', 'prompt': self.NO, 'commandMode': 'prompt', 'origin': {'kind': 'human'}}}
        for row in (untimed, queued):
            testenv.transcript(f, person(), row)
            self.refused('a later message')

    def test_a_no_nobody_typed_changes_nothing(self):
        f = self.yes()
        testenv.transcript(f, person(), ('injected', self.NO), ('assistant', self.NO))
        self.assertTrue(self.counts())

    def test_a_no_in_the_same_sitting_continued_in_another_folder_closes(self):
        self.yes()
        other = testenv.project(self.top / 'code')
        other.mkdir(parents=True)
        testenv.transcript(other / 'c1.jsonl', person(text=self.NO, stamp='2026-01-05T09:05:00.000Z'))
        self.refused('a later message')

    def test_a_no_in_another_sitting_or_gone_with_its_conversation_is_not_seen(self):
        f = self.yes()
        testenv.sitting(self.ws, 'c2', person('c2', self.NO, '2026-01-05T09:05:00.000Z'))
        self.assertTrue(self.counts())
        self.heard(self.NO)
        self.share()
        f.unlink()
        self.assertTrue(self.counts())

    def calling(self, *said, sid='c2'):
        testenv.sitting(self.ws, sid, *(person(sid, text, stamp) for text, stamp in said))
        return mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': sid})

    def test_a_later_no_in_the_session_that_acts_closes_a_yes_of_another_one(self):
        self.yes()
        after, before = '2026-01-05T09:05:00.000Z', '2026-01-05T08:00:00.000Z'
        for said, stands in ((((self.NO, after),), False), ((('Stop. Do not validate R-1, the export is wrong.', after),), False),
                             (((self.NO, before),), True), ((('No, do not validate R-2.', after),), True), ((('go on', after),), True), ((), True)):
            with self.subTest(said), self.calling(*said):
                self.assertEqual(self.counts(), stands)
        with self.calling((self.NO, after)):
            self.refused('a later message', 'is a no')
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'c3'}):
            self.assertTrue(self.counts())

    def test_a_later_no_in_the_session_that_acts_closes_a_yes_whose_conversation_is_not_here(self):
        f = self.yes()
        self.share()
        f.unlink()
        with self.calling((self.NO, '2026-01-05T08:00:00.000Z')):
            self.assertTrue(self.counts())
        with self.calling((self.NO, '2026-01-05T09:05:00.000Z')):
            self.refused('a later message', 'is a no')

    def test_a_reply_whose_record_only_the_shared_copy_holds_stays(self):
        self.plant(via='bridge', ref='r1')
        self.share()
        with self.calling((self.NO, '2026-01-05T09:05:00.000Z')):
            self.assertTrue(self.counts())

    def test_the_gate_asks_the_conversation_the_runtime_hands_it(self):
        self.yes()
        elsewhere = self.top / 'resumed.jsonl'
        testenv.transcript(elsewhere, person('c2', self.NO, '2026-01-05T09:05:00.000Z'))
        with mock.patch.dict(window.CALL, {'session_id': 'c2', 'transcript_path': str(elsewhere)}):
            self.assertFalse(self.counts())

    def test_the_gate_asks_the_session_the_runtime_names(self):
        self.yes()
        testenv.sitting(self.ws, 'c2', person('c2', self.NO, '2026-01-05T09:05:00.000Z'))
        with mock.patch.dict(window.CALL, {'session_id': 'c2'}):
            self.assertFalse(self.counts())

    def test_a_conversation_that_cannot_be_read_opens_nothing_and_is_the_one_named(self):
        yes = self.yes()
        with self.calling(('go on', '2026-01-05T09:05:00.000Z')):
            acts = testenv.project(self.ws) / 'c2.jsonl'
            acts.chmod(0)
            self.addCleanup(acts.chmod, 0o600)
            why = approval.line_problem(self.ws, event.on_record(self.ws, GATE, KEY)[0])
            self.assertIn(f'{acts} is there and can not be read', why)
            self.assertNotIn(str(yes), why)
            self.share()
            yes.unlink()
            self.refused('what was typed in this session since then can not be read')

    def test_a_merge_in_the_session_that_was_told_no(self):
        head, merge = 'a' * 40, 'python3 -B core/scripts/slot.py . code-host merge R-1'
        said = f'Yes, merge R-1 at {head[:12]}.'
        slots = self.ws / 'slots/code-host'
        slots.parent.mkdir()
        slots.write_text('#!/bin/sh\necho \'{"head": "' + head + '"}\'\n')
        slots.chmod(0o755)
        self.plant(gate=event.MERGE_GATE, msg_sha=approval.sha(said), head=head)
        self.heard(first=said)
        for text, stamp, opens in (('go on', '2026-01-05T09:05:00.000Z', True), ('No, do not merge R-1.', '2026-01-05T08:00:00.000Z', True),
                                   ('No, do not merge R-1.', '2026-01-05T09:05:00.000Z', False)):
            with self.subTest(text, stamp=stamp), self.calling((text, stamp)):
                data = {'session_id': 'c2', 'transcript_path': str(testenv.project(self.ws) / 'c2.jsonl'), 'cwd': str(self.ws)}
                self.assertEqual(hooks.review_yes_why(self.ws, data, merge) is None, opens)
                self.assertEqual(slot.merge_check(self.ws, ['R-1'])[0] is None, opens)

    def test_a_reply_through_the_ask_slot_stays(self):
        folder = common.state_dir(self.ws) / 'ask'
        folder.mkdir(parents=True)
        rows = [{'ev': 'ask', 'key': 'k1', 'subject': KEY, 'at': '2026-01-05T08:00:00Z'},
                {'ev': 'answer', 'key': 'k1', 'id': 'r1', 'by': 'Robin Vale', 'text': 'yes', 'at': '2026-01-05T09:00:00Z'}]
        (folder / 'a.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        self.plant(via='bridge', ref='r1')
        self.heard(self.NO)
        self.assertTrue(self.counts())

    def test_a_close_without_qa(self):
        said = 'Yes, close W-1 as done without QA.'
        self.plant(gate=event.SKIP_GATE, key='W-1', msg_sha=approval.sha(said))
        self.heard('thanks', first=said)
        self.assertTrue(event.skip_approved(self.ws, 'W-1'))
        self.heard('No, do not close W-1 without QA.', first=said)
        self.assertFalse(event.skip_approved(self.ws, 'W-1'))

    def test_a_gated_slot_call(self):
        for said in ('Yes, send refund-letter to the client.', 'Yes, send it to the client.'):
            for more, gate in (('thanks', None), ('No, do not send the price-list', None), ('No, do not send refund-letter.', SEND)):
                with self.subTest(said=said, more=more):
                    self.heard(more, first=said)
                    found, whys = Readers.gated(self, msg_sha=approval.sha(said))
                    self.assertEqual(found, gate)
                    self.assertEqual('a later message' in ''.join(whys), bool(gate))
                    (self.ws / 'telemetry/events/card-1.jsonl').unlink()


if __name__ == '__main__':
    unittest.main()
