#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import colours  # noqa: E402
import agent  # noqa: E402
import run  # noqa: E402
import test_agent  # noqa: E402
from test_slots import mocked  # noqa: E402

testenv.in_process_slots()


class NoteFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        self.victim = Path(self.tmp.name) / 'victim.txt'
        self.victim.write_text('precious\n')

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_note_path_that_is_a_link_is_refused_and_its_target_is_left_alone(self):
        import os
        state = self.ws / '.trampo' / 'state'
        state.mkdir(parents=True)
        os.symlink(self.victim, state / 'colours-note.txt')
        with self.assertRaises(colours.Refused):
            colours.posted(self.ws, 'W-1', 'a note')
        self.assertEqual(self.victim.read_text(), 'precious\n')

    def test_a_note_folder_that_is_a_link_is_refused(self):
        import os
        outside = Path(self.tmp.name) / 'outside'
        outside.mkdir()
        (self.ws / '.trampo').mkdir()
        os.symlink(outside, self.ws / '.trampo' / 'state')
        with self.assertRaises(colours.Refused):
            colours.posted(self.ws, 'W-1', 'a note')
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_sweep_says_the_refusal_for_the_item_and_goes_on(self):
        import os
        state = self.ws / '.trampo' / 'state'
        state.mkdir(parents=True)
        os.symlink(self.victim, state / 'colours-note.txt')
        mocked(self.ws)
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text() + 'colours:\n  live: on\n  questions:\n    - q1 | green | green | Is it small?\n')
        d = Path(self.tmp.name) / 'a'
        d.mkdir()
        draft = Path(self.tmp.name) / 'd.md'
        draft.write_text('title: One\n\nbody\n')
        run.slot_rows(self.ws, 'tracker', 'create', str(draft))
        said = colours.sweep(self.ws, d)
        self.assertTrue([l for l in said if 'refused' in l], said)
        self.assertEqual(self.victim.read_text(), 'precious\n')


class Records(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, side, colour, by='agent', item='W-1', rules='r1'):
        return colours.write(self.ws, item, side, colour, by, rules)

    def test_an_item_carries_an_in_and_an_out_colour_that_can_differ(self):
        self.put('in', 'amber')
        self.put('out', 'green')
        rec = colours.load(self.ws, 'W-1')
        self.assertEqual((rec['in']['colour'], rec['out']['colour']), ('amber', 'green'))

    def test_a_colour_records_who_wrote_it_and_the_rules_version(self):
        self.put('in', 'green', by='person', rules='r7')
        self.assertEqual({k: colours.load(self.ws, 'W-1')['in'][k] for k in ('by', 'rules')}, {'by': 'person', 'rules': 'r7'})

    def test_only_green_amber_and_red_are_colours_and_only_in_and_out_are_sides(self):
        for side, colour in (('in', 'yellow'), ('in', 'Amber'), ('before', 'green'), ('out', '')):
            with self.assertRaises(colours.Refused):
                self.put(side, colour)
        self.assertEqual(colours.load(self.ws, 'W-1')['in'], None)

    def test_an_agent_writes_into_an_empty_colour(self):
        self.put('in', 'red')
        self.assertEqual(colours.load(self.ws, 'W-1')['in']['colour'], 'red')

    def test_an_agent_never_writes_a_filled_colour_not_even_upward(self):
        self.put('in', 'amber', by='person')
        with self.assertRaises(colours.Refused):
            self.put('in', 'red', by='agent')
        self.assertEqual(colours.load(self.ws, 'W-1')['in']['by'], 'person')
        self.assertEqual(colours.load(self.ws, 'W-1')['in']['colour'], 'amber')

    def test_an_agent_never_lowers_a_colour(self):
        self.put('out', 'red', by='person')
        with self.assertRaises(colours.Refused):
            self.put('out', 'green', by='agent')
        self.assertEqual(colours.load(self.ws, 'W-1')['out']['colour'], 'red')

    def test_a_person_raises_a_filled_colour(self):
        self.put('in', 'green')
        self.put('in', 'amber', by='person')
        rec = colours.load(self.ws, 'W-1')['in']
        self.assertEqual((rec['colour'], rec['by']), ('amber', 'person'))

    def test_nobody_lowers_a_colour(self):
        self.put('in', 'red')
        with self.assertRaises(colours.Refused):
            self.put('in', 'amber', by='person')
        self.assertEqual(colours.load(self.ws, 'W-1')['in']['colour'], 'red')

    def test_only_agent_and_person_write(self):
        with self.assertRaises(colours.Refused):
            self.put('in', 'green', by='robot')

    def test_amber_going_in_with_no_later_grade_is_amber_going_out(self):
        self.put('in', 'amber')
        self.assertEqual(colours.effective(colours.load(self.ws, 'W-1')), ('amber', 'amber'))

    def test_a_later_grade_going_out_stands(self):
        self.put('in', 'amber')
        self.put('out', 'green')
        self.assertEqual(colours.effective(colours.load(self.ws, 'W-1')), ('amber', 'green'))

    def test_green_going_in_leaves_out_empty_and_an_empty_item_has_no_colour(self):
        self.put('in', 'green')
        self.assertEqual(colours.effective(colours.load(self.ws, 'W-1')), ('green', None))
        self.assertEqual(colours.effective(colours.load(self.ws, 'W-2')), (None, None))

    def test_the_record_lives_where_a_worker_cannot_write(self):
        import hooks
        self.put('in', 'green')
        rel = Path(colours.path(self.ws, 'W-1')).relative_to(self.ws).as_posix()
        self.assertRegex(rel, hooks.AGENT_STATE)


TEAM = """colours:
  live: off
  questions:
    - live | amber:amber | green | Does the change touch a live system?
    - money | red | green | Does it move money?
    - revert | green | amber:amber | Can it be reverted?
"""
TEAM_WITH = TEAM.replace("live: off", "live: LIVE")
EASY = {'live': 'no', 'money': 'no', 'revert': 'yes'}


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws', extra=TEAM)
        self.qs = colours.questions(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def grade(self, answers, facts=()):
        return colours.grade(self.qs, answers, facts)

    def test_the_questions_are_read_in_order_from_the_teams_workspace_file(self):
        self.assertEqual([q.id for q in self.qs], ['live', 'money', 'revert'])
        self.assertEqual(self.qs[0].text, 'Does the change touch a live system?')
        self.assertEqual((self.qs[0].yes, self.qs[0].no), (('amber', 'amber'), ('green', 'green')))
        self.assertEqual(self.qs[1].yes, ('red', 'red'))

    def test_a_question_line_with_a_bad_colour_or_too_few_parts_is_refused(self):
        for n, bad in enumerate(('x | maybe | green | text?', 'x | green | text?', 'Bad Id | green | green | text?', 'x | green | green |')):
            ws = testenv.workspace(Path(self.tmp.name) / f'bad{n}', extra=f'colours:\n  questions:\n    - {bad}\n')
            with self.assertRaises(colours.Refused, msg=bad):
                colours.questions(ws)

    def test_an_answer_is_exactly_yes_or_no(self):
        self.assertIs(colours.yes_no('yes'), True)
        self.assertIs(colours.yes_no('no'), False)
        for bad in ('maybe', 'Yes', 'NO', 'y', '', None, True, False, 1, ['yes'], 'yes '):
            with self.assertRaises(colours.Refused, msg=repr(bad)):
                colours.yes_no(bad)

    def test_maybe_is_refused_and_never_read_as_no(self):
        with self.assertRaises(colours.Refused):
            self.grade({'live': 'no', 'money': 'no', 'revert': 'maybe'})

    def test_an_answer_for_an_unknown_question_refuses_the_item(self):
        with self.assertRaises(colours.Refused):
            self.grade({**EASY, 'weather': 'no'})

    def test_the_colour_is_the_highest_each_side_reaches_over_the_answers(self):
        self.assertEqual(self.grade(EASY), ({'in': 'green', 'out': 'green'}, None))
        self.assertEqual(self.grade({'live': 'yes', 'money': 'no', 'revert': 'no'}), ({'in': 'amber', 'out': 'amber'}, None))
        self.assertEqual(self.grade({'live': 'no', 'money': 'yes', 'revert': 'yes'}), ({'in': 'red', 'out': 'red'}, None))

    def test_a_question_the_text_does_not_answer_leaves_the_colour_empty_and_names_the_first_one(self):
        self.assertEqual(self.grade({'live': 'no', 'revert': 'yes'}), (None, self.qs[1]))
        self.assertEqual(self.grade({}), (None, self.qs[0]))

    def test_an_answer_after_a_gap_does_not_grade_either(self):
        colour, missing = self.grade({'money': 'yes', 'revert': 'yes'})
        self.assertIsNone(colour)
        self.assertEqual(missing.id, 'live')

    def test_a_person_changing_a_live_system_by_hand_raises_going_out_to_amber(self):
        self.assertEqual(self.grade(EASY, ['hand-change']), ({'in': 'green', 'out': 'amber'}, None))

    def test_a_change_to_how_the_agents_are_controlled_raises_both_sides_to_red(self):
        self.assertEqual(self.grade(EASY, ['agent-controls']), ({'in': 'red', 'out': 'red'}, None))

    def test_open_findings_and_failed_gates_raise_going_out_to_amber(self):
        for fact in ('open-finding', 'failed-gate'):
            self.assertEqual(self.grade(EASY, [fact])[0], {'in': 'green', 'out': 'amber'})

    def test_a_raise_never_lowers_what_the_answers_gave(self):
        red = {'live': 'no', 'money': 'yes', 'revert': 'yes'}
        self.assertEqual(self.grade(red, ['hand-change'])[0], {'in': 'red', 'out': 'red'})

    def test_an_unknown_fact_is_refused(self):
        with self.assertRaises(colours.Refused):
            self.grade(EASY, ['full-moon'])

    def test_a_changed_control_file_is_the_agent_controls_fact(self):
        self.assertEqual(colours.facts_for_paths(['README.md', '.claude/settings.json']), ['agent-controls'])
        self.assertEqual(colours.facts_for_paths(['README.md', 'src/app.py', 'AGENTS.md', 'CLAUDE.md']), [])
        self.assertEqual(colours.facts_for_paths(['CLAUDE.local.md', '.claude/CLAUDE.md', '.claude/rules/tone.md', '.claude/output-styles/brief.md']), [])
        for path in ('.mcp.json', '.claude/settings.local.json', '.claude/commands/notes.md', '.claude/launch.json', '.claude/workflows/tidy.js'):
            self.assertEqual(colours.facts_for_paths([path]), ['agent-controls'], path)

    def test_the_rules_version_follows_the_questions_and_nothing_else(self):
        v = colours.rules_version(self.ws)
        self.assertEqual(colours.rules_version(self.ws), v)
        (self.ws / 'workspace.yaml').write_text((self.ws / 'workspace.yaml').read_text().replace('revert | green', 'revert | amber'))
        self.assertNotEqual(colours.rules_version(self.ws), v)


class Tracker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = mocked(testenv.workspace(Path(self.tmp.name) / 'ws'), Path(self.tmp.name) / 'world')
        draft = Path(self.tmp.name) / 'd.md'
        draft.write_text('title: One\n\nbody\n')
        self.item = run.slot_rows(self.ws, 'tracker', 'create', str(draft))[0]['id']

    def tearDown(self):
        self.tmp.cleanup()

    def read(self):
        return run.slot_rows(self.ws, 'tracker', 'read', self.item)[0]

    def test_a_colour_written_is_copied_to_the_trackers_field_with_who_and_the_rules_version(self):
        colours.write(self.ws, self.item, 'in', 'amber', 'agent', 'r3')
        colours.write(self.ws, self.item, 'out', 'green', 'person', 'r3')
        self.assertEqual(self.read()['colours'], {'in': {'colour': 'amber', 'by': 'agent', 'rules': 'r3'},
                                                  'out': {'colour': 'green', 'by': 'person', 'rules': 'r3'}})

    def test_a_refused_write_copies_nothing(self):
        colours.write(self.ws, self.item, 'in', 'red', 'person', 'r3')
        with self.assertRaises(colours.Refused):
            colours.write(self.ws, self.item, 'in', 'green', 'agent', 'r3')
        self.assertEqual(self.read()['colours']['in']['colour'], 'red')

    def test_a_raise_by_a_person_replaces_the_copy(self):
        colours.write(self.ws, self.item, 'in', 'green', 'agent', 'r3')
        colours.write(self.ws, self.item, 'in', 'amber', 'person', 'r4')
        self.assertEqual(self.read()['colours']['in'], {'colour': 'amber', 'by': 'person', 'rules': 'r4'})

    def test_a_tracker_with_no_such_field_still_keeps_the_record(self):
        (self.ws / 'slots' / 'tracker').write_text('#!/bin/sh\nexit 3\n')
        self.assertFalse(colours.write(self.ws, self.item, 'in', 'amber', 'agent', 'r3'))
        self.assertEqual(colours.load(self.ws, self.item)['in']['colour'], 'amber')

    def test_the_copy_is_reported_when_it_lands(self):
        self.assertTrue(colours.write(self.ws, self.item, 'in', 'amber', 'agent', 'r3'))

    def test_the_mock_refuses_a_colour_that_is_not_one(self):
        r = subprocess.run([str(self.ws / 'slots' / 'tracker'), 'colour', self.item, 'in', 'teal', 'agent', 'r3'], cwd=self.ws,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class Sweep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name)
        self.ws = mocked(testenv.workspace(top / 'ws', extra=TEAM), top / 'world')
        self.answers = top / 'answers'
        self.answers.mkdir()
        self.items = []
        for title in ('One', 'Two', 'Three'):
            d = top / 'd.md'
            d.write_text(f'title: {title}\nassignee: Robin Vale\n\nbody\n')
            self.items.append(run.slot_rows(self.ws, 'tracker', 'create', str(d))[0]['id'])

    def tearDown(self):
        self.tmp.cleanup()

    def live(self):
        f = self.ws / 'workspace.yaml'
        f.write_text(f.read_text().replace('live: off', 'live: on'))

    def answer(self, item, answers=EASY, **more):
        (self.answers / f'{item}.json').write_text(json.dumps({'answers': answers, **more}))

    def sweep(self):
        return colours.sweep(self.ws, self.answers)

    def read(self, item):
        return run.slot_rows(self.ws, 'tracker', 'read', item)[0]

    def test_it_prints_what_it_would_write_and_writes_nothing_until_a_team_turns_it_live(self):
        self.answer(self.items[0])
        before = (self.ws / 'workspace.yaml').read_text()
        said = self.sweep()
        self.assertTrue(any(self.items[0] in l and 'would write' in l and 'in green' in l and 'out green' in l for l in said), said)
        self.assertFalse(colours.path(self.ws, self.items[0]).exists())
        self.assertNotIn('colours', self.read(self.items[0]))
        self.assertEqual((self.ws / 'workspace.yaml').read_text(), before)

    def test_it_stays_dry_when_the_setting_is_anything_but_on(self):
        self.answer(self.items[0])
        f = self.ws / 'workspace.yaml'
        for word in ('yes', 'true', 'On', ''):
            f.write_text(TEAM_WITH.replace('LIVE', word))
            self.sweep()
            self.assertFalse(colours.path(self.ws, self.items[0]).exists(), word)

    def test_live_it_writes_each_empty_colour_as_an_agent_stamped_with_the_rules_version(self):
        self.live()
        self.answer(self.items[0])
        self.answer(self.items[1], {'live': 'yes', 'money': 'no', 'revert': 'yes'})
        self.sweep()
        rec = colours.load(self.ws, self.items[1])
        self.assertEqual((rec['in']['colour'], rec['out']['colour'], rec['in']['by']), ('amber', 'amber', 'agent'))
        self.assertEqual(rec['in']['rules'], colours.rules_version(self.ws))
        self.assertEqual(self.read(self.items[0])['colours']['out']['colour'], 'green')

    def test_live_it_leaves_a_filled_colour_alone_and_fills_the_other_side(self):
        self.live()
        colours.write(self.ws, self.items[0], 'in', 'amber', 'person', 'r0')
        self.answer(self.items[0])
        self.sweep()
        rec = colours.load(self.ws, self.items[0])
        self.assertEqual((rec['in']['colour'], rec['in']['by'], rec['out']['colour']), ('amber', 'person', 'green'))

    def test_it_never_edits_its_own_rules(self):
        self.live()
        self.answer(self.items[0])
        before = (self.ws / 'workspace.yaml').read_bytes()
        self.sweep()
        self.sweep()
        self.assertEqual((self.ws / 'workspace.yaml').read_bytes(), before)

    def test_an_item_that_is_done_is_not_graded(self):
        self.live()
        run.slot_rows(self.ws, 'tracker', 'move', self.items[0], 'done')
        self.answer(self.items[0])
        self.sweep()
        self.assertFalse(colours.path(self.ws, self.items[0]).exists())

    def test_a_question_the_text_does_not_answer_gets_one_comment_and_no_colour(self):
        self.live()
        self.answer(self.items[0], {'live': 'no'})
        self.sweep()
        self.sweep()
        comments = [c['text'] for c in self.read(self.items[0])['comments']]
        self.assertEqual(len(comments), 1)
        self.assertIn('Does it move money?', comments[0])
        self.assertIn('[colours', comments[0])
        self.assertIsNone(colours.load(self.ws, self.items[0])['in'])

    def test_the_next_question_is_asked_once_the_first_is_answered_and_each_only_once(self):
        self.live()
        self.answer(self.items[0], {'live': 'no'})
        self.sweep()
        self.answer(self.items[0], {'live': 'no', 'money': 'no'})
        self.sweep()
        self.sweep()
        comments = [c['text'] for c in self.read(self.items[0])['comments']]
        self.assertEqual([('move money' in c, 'reverted' in c) for c in comments], [(True, False), (False, True)])

    def test_dry_it_posts_no_comment_and_does_not_remember_asking(self):
        self.answer(self.items[0], {})
        said = self.sweep()
        self.assertTrue(any('would ask' in l and 'touch a live system' in l for l in said), said)
        self.assertEqual(self.read(self.items[0])['comments'], [])
        self.assertEqual(colours.load(self.ws, self.items[0])['asked'], [])

    def test_an_answer_that_is_not_yes_or_no_refuses_that_item_and_the_others_go_on(self):
        self.live()
        self.answer(self.items[0], {**EASY, 'revert': 'maybe'})
        self.answer(self.items[1])
        said = self.sweep()
        self.assertTrue(any(self.items[0] in l and 'refused' in l for l in said), said)
        self.assertIsNone(colours.load(self.ws, self.items[0])['in'])
        self.assertEqual(colours.load(self.ws, self.items[1])['in']['colour'], 'green')

    def test_a_fact_that_asks_for_more_than_a_filled_colour_holds_is_told_once_and_changes_nothing(self):
        self.live()
        colours.write(self.ws, self.items[0], 'out', 'green', 'person', 'r0')
        self.answer(self.items[0], EASY, facts=['open-finding'])
        self.sweep()
        self.sweep()
        rec = colours.load(self.ws, self.items[0])
        self.assertEqual(rec['out']['colour'], 'green')
        comments = [c['text'] for c in self.read(self.items[0])['comments']]
        self.assertEqual(len(comments), 1)
        self.assertIn('a person changes a filled colour', comments[0])

    def test_changed_paths_that_are_control_files_raise_the_item(self):
        self.live()
        self.answer(self.items[0], EASY, changed=['hooks/gate.sh', '.claude/settings.json'])
        self.sweep()
        self.assertEqual(colours.load(self.ws, self.items[0])['in']['colour'], 'red')

    def test_a_file_of_answers_that_is_not_an_object_refuses_the_item(self):
        self.live()
        (self.answers / f'{self.items[0]}.json').write_text('["yes"]')
        said = self.sweep()
        self.assertTrue(any(self.items[0] in l and 'refused' in l for l in said), said)

    def test_the_command_line_sweeps_dry_by_default(self):
        self.answer(self.items[0])
        r = subprocess.run([sys.executable, '-B', str(HERE / 'colours.py'), '--ws', str(self.ws), 'sweep', '--answers', str(self.answers)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('would write', r.stdout)
        self.assertFalse(colours.path(self.ws, self.items[0]).exists())


class RedWork(test_agent.World):
    graded = False

    def red(self, item, side='in', colour='red'):
        colours.write(self.bot, item, side, colour, 'person', 'r1')

    def told(self):
        return [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if 'colour is Red' in n['text']]

    def test_the_card_agent_never_takes_a_red_item_and_starts_the_next_one(self):
        for i in self.items[1:]:
            self.red(i, 'in', 'green')
        self.red(self.items[0])
        self.assertEqual(self.tick(), 'launched')
        self.assertEqual(self.sent(), self.items[1:])
        self.assertEqual(self.states()[self.items[0]], 'open')

    def test_a_red_colour_going_out_is_never_taken_either(self):
        self.red(self.items[0], 'in', 'green')
        self.red(self.items[0], 'out')
        self.tick()
        self.assertNotIn(self.items[0], self.sent())
        self.assertEqual(self.states()[self.items[0]], 'open')

    def test_the_skip_is_shown_to_a_person_once_in_a_notice_naming_the_item(self):
        self.red(self.items[0])
        word, notes = agent.tick(self.bot, 'card-agent')
        self.assertTrue(any(self.items[0] in n and 'Red' in n for n in notes), notes)
        self.tick()
        self.assertEqual(len(self.told()), 1)
        self.assertIn(self.items[0], self.told()[0])

    def test_an_item_whose_colour_record_cannot_be_read_is_left_alone(self):
        f = colours.path(self.bot, self.items[0])
        f.parent.mkdir(parents=True)
        f.write_text('{not json')
        self.tick()
        self.assertNotIn(self.items[0], self.sent())
        self.assertEqual(self.states()[self.items[0]], 'open')

    def test_a_red_item_alone_leaves_the_agent_idle(self):
        for i in self.items[1:]:
            run.slot_rows(self.lead, 'tracker', 'assign', i, 'Robin Vale')
        self.red(self.items[0])
        self.assertEqual(self.tick(), 'idle')
        self.assertEqual(self.sent(), [])


class GreenOnly(test_agent.World):
    graded = False

    def grade(self, item, colour):
        colours.write(self.bot, item, 'in', colour, 'person', 'r1')

    def told(self, text):
        return [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if text in n['text']]

    def test_an_item_that_is_green_going_in_is_taken(self):
        self.grade(self.items[0], 'green')
        self.assertEqual(self.tick(), 'launched')
        self.assertEqual(self.sent(), [self.items[0]])

    def test_an_item_that_is_amber_going_in_is_left_for_a_person_and_told_once(self):
        self.grade(self.items[0], 'amber')
        self.tick()
        self.tick()
        self.assertNotIn(self.items[0], self.sent())
        self.assertEqual(self.states()[self.items[0]], 'open')
        self.assertEqual(self.told('its In colour is Amber'), [
            f'card-agent: leaves {self.items[0]} alone: its In colour is Amber, and the card agent takes Green work only.\n'])

    def test_an_item_with_no_colour_waits_is_told_once_and_is_taken_once_graded_green(self):
        self.tick()
        self.tick()
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.told(f'leaves {self.items[0]} alone: it has no colour'), [
            f'card-agent: leaves {self.items[0]} alone: it has no colour yet, and the card agent takes Green work only.\n'])
        self.grade(self.items[0], 'green')
        self.assertEqual(self.tick(), 'launched')
        self.assertEqual(self.sent(), [self.items[0]])

    def test_a_team_that_never_grades_gets_no_work_taken(self):
        self.assertEqual(self.tick(), 'idle')
        self.assertEqual(self.sent(), [])


class Seed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = testenv.workspace(Path(self.tmp.name) / 'ws')
        (self.ws / 'workspace.yaml').write_text((HERE.parent / 'seeds' / 'workspace.yaml').read_text())
        self.qs = colours.questions(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_seeded_default_asks_the_five_generic_questions_in_order(self):
        self.assertEqual([q.id for q in self.qs], ['live-system', 'agent-controls', 'personal-data', 'money', 'revertible'])
        self.assertTrue(all(q.text.endswith('?') for q in self.qs))

    def test_the_seeded_sweep_is_dry(self):
        self.assertFalse(colours.live(self.ws))

    def test_the_default_gives_each_answer_the_colours_the_docs_say(self):
        def graded(**said):
            answers = {'live-system': 'no', 'agent-controls': 'no', 'personal-data': 'no', 'money': 'no', 'revertible': 'yes', **said}
            return colours.grade(self.qs, answers)[0]
        self.assertEqual(graded(), {'in': 'green', 'out': 'green'})
        self.assertEqual(graded(**{'live-system': 'yes'}), {'in': 'green', 'out': 'amber'})
        self.assertEqual(graded(**{'personal-data': 'yes'}), {'in': 'amber', 'out': 'amber'})
        self.assertEqual(graded(revertible='no'), {'in': 'amber', 'out': 'amber'})
        self.assertEqual(graded(money='yes'), {'in': 'red', 'out': 'red'})
        self.assertEqual(graded(**{'agent-controls': 'yes'}), {'in': 'red', 'out': 'red'})


if __name__ == '__main__':
    unittest.main()
