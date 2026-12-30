#!/usr/bin/env python3
import shutil
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402,F401
import agent  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import hours  # noqa: E402
import run  # noqa: E402
import test_agent  # noqa: E402
import test_outward  # noqa: E402
from test_asks import GOOD  # noqa: E402


def at(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc).timestamp()


MON_10, MON_18, SAT_10, TUE_08 = at(2026, 12, 14, 9), at(2026, 12, 14, 17), at(2026, 12, 12, 9), at(2026, 12, 15, 7)
WEEK = {'timezone': 'Europe/Paris', 'people_hours': {'days': 'mon-fri', 'start': '09:00', 'end': '17:00'}}
TEAM = 'timezone: Europe/Paris\npeople_hours:\n  days: mon-fri\n  start: 09:00\n  end: 17:00\n'


def opened(cfg, key, now):
    return hours.is_open(cfg, key, now)


class Window(unittest.TestCase):
    def test_inside_and_outside_a_working_day_in_the_teams_zone(self):
        self.assertTrue(opened(WEEK, 'people_hours', MON_10))
        self.assertFalse(opened(WEEK, 'people_hours', MON_18))
        self.assertFalse(opened(WEEK, 'people_hours', TUE_08))
        self.assertFalse(opened(WEEK, 'people_hours', at(2026, 12, 14, 16, 0) + 3600))

    def test_the_end_is_not_inside_and_the_start_is(self):
        self.assertTrue(opened(WEEK, 'people_hours', at(2026, 12, 14, 8, 0)))
        self.assertFalse(opened(WEEK, 'people_hours', at(2026, 12, 14, 16, 0)))
        self.assertTrue(opened(WEEK, 'people_hours', at(2026, 12, 14, 15, 59)))

    def test_a_weekend_is_outside(self):
        self.assertFalse(opened(WEEK, 'people_hours', SAT_10))
        self.assertFalse(opened(WEEK, 'people_hours', at(2026, 12, 13, 9)))

    def test_a_window_across_midnight_belongs_to_the_day_it_starts_on(self):
        cfg = {'timezone': 'Europe/Paris', 'people_hours': {'days': 'mon-fri', 'start': '22:00', 'end': '06:00'}}
        self.assertTrue(opened(cfg, 'people_hours', at(2026, 12, 15, 22)))
        self.assertTrue(opened(cfg, 'people_hours', at(2026, 12, 16, 3)))
        self.assertTrue(opened(cfg, 'people_hours', at(2026, 12, 19, 3)))
        self.assertFalse(opened(cfg, 'people_hours', at(2026, 12, 14, 3)))
        self.assertFalse(opened(cfg, 'people_hours', at(2026, 12, 16, 8)))
        self.assertFalse(opened(cfg, 'people_hours', at(2026, 12, 19, 22)))

    def test_a_zone_with_another_offset_moves_the_same_instant_in_or_out(self):
        tokyo = {'timezone': 'Asia/Tokyo', 'people_hours': WEEK['people_hours']}
        instant = at(2026, 12, 14, 1)
        self.assertTrue(opened(tokyo, 'people_hours', instant))
        self.assertFalse(opened(WEEK, 'people_hours', instant))
        own = {'timezone': 'Europe/Paris', 'people_hours': {**WEEK['people_hours'], 'timezone': 'Asia/Tokyo'}}
        self.assertTrue(opened(own, 'people_hours', instant))

    def test_the_day_is_read_in_the_zone_not_in_utc(self):
        la = {'timezone': 'America/Los_Angeles', 'people_hours': WEEK['people_hours']}
        friday_afternoon_there = at(2026, 12, 12, 0, 30)
        self.assertTrue(opened(la, 'people_hours', friday_afternoon_there))
        self.assertFalse(opened({'timezone': 'UTC', 'people_hours': WEEK['people_hours']}, 'people_hours', friday_afternoon_there))

    def test_days_are_a_range_or_a_list_and_a_range_may_wrap_the_week(self):
        cfg = lambda days: {'timezone': 'UTC', 'people_hours': {'days': days, 'start': '00:00', 'end': '23:59'}}
        self.assertTrue(opened(cfg('mon,wed'), 'people_hours', at(2026, 12, 16, 12)))
        self.assertFalse(opened(cfg('mon,wed'), 'people_hours', at(2026, 12, 15, 12)))
        self.assertTrue(opened(cfg('fri-mon'), 'people_hours', at(2026, 12, 13, 12)))
        self.assertFalse(opened(cfg('fri-mon'), 'people_hours', at(2026, 12, 16, 12)))

    def test_no_block_means_always_and_agent_hours_follow_people_hours_unless_set(self):
        self.assertTrue(opened({}, 'people_hours', SAT_10))
        self.assertTrue(opened({}, 'agent_hours', SAT_10))
        self.assertFalse(opened(WEEK, 'agent_hours', SAT_10))
        self.assertFalse(opened({**WEEK, 'agent_hours': 'same'}, 'agent_hours', SAT_10))
        self.assertTrue(opened({**WEEK, 'agent_hours': 'always'}, 'agent_hours', SAT_10))
        own = {**WEEK, 'agent_hours': {'days': 'mon-sun', 'start': '00:00', 'end': '23:59'}}
        self.assertTrue(opened(own, 'agent_hours', SAT_10))
        self.assertFalse(opened(own, 'people_hours', SAT_10))

    def test_a_malformed_block_is_named_and_reads_as_the_default_week(self):
        for bad in ({'days': 'someday', 'start': '09:00', 'end': '17:00'}, {'days': 'mon-fri', 'start': '9am', 'end': '17:00'},
                    {'days': 'mon-fri', 'start': '09:00', 'end': '09:00'}, {'days': 'mon-fri', 'start': '09:00', 'end': '25:00'},
                    {'days': 'mon-fri', 'hours': '9'}, {'days': '', 'start': '09:00', 'end': '17:00'},
                    {'days': 'mon-fri', 'timezone': 'Mars/Phobos'}):
            cfg = {'timezone': 'Europe/Paris', 'people_hours': bad}
            self.assertTrue(hours.problem(cfg, 'people_hours'), bad)
            self.assertTrue(opened(cfg, 'people_hours', MON_10), bad)
            self.assertFalse(opened(cfg, 'people_hours', SAT_10), bad)
        for bad in ('sometimes', 5, ['mon']):
            self.assertTrue(hours.problem({'agent_hours': bad}, 'agent_hours'), bad)
        self.assertIn('timezone', hours.problem({'people_hours': {'days': 'mon-fri'}}, 'people_hours'))

    def test_a_well_formed_block_has_no_problem(self):
        self.assertIsNone(hours.problem(WEEK, 'people_hours'))
        self.assertIsNone(hours.problem({**WEEK, 'agent_hours': 'always'}, 'agent_hours'))
        self.assertIsNone(hours.problem({}, 'people_hours'))

    def test_the_shipped_defaults_are_a_working_week_nine_to_five_and_agents_follow(self):
        self.assertEqual(hours.DEFAULTS, {'people_hours': {'days': 'mon-fri', 'start': '09:00', 'end': '17:00'}, 'agent_hours': 'same',
                                          'release_days': 'always'})
        cfg = {'timezone': 'Europe/Paris', **hours.DEFAULTS}
        self.assertIsNone(hours.problem(cfg, 'people_hours'))
        self.assertTrue(opened(cfg, 'agent_hours', MON_10))
        self.assertFalse(opened(cfg, 'agent_hours', SAT_10))


class Seed(unittest.TestCase):
    def test_the_seeded_workspace_carries_both_documented_blocks_with_the_defaults(self):
        text = (HERE.parent / 'seeds' / 'workspace.yaml').read_text()
        cfg = common.parse_yaml(text)
        self.assertEqual({k: cfg[k] for k in hours.DEFAULTS}, hours.DEFAULTS)
        self.assertIn('# People hours', text)
        self.assertIn('# Agent hours', text)


class Doctor(unittest.TestCase):
    def check(self, extra):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            ws = testenv.workspace(Path(tmp) / 'ws', extra=extra)
            return doctor.check(ws)[0]

    def test_a_malformed_block_fails_the_health_check_and_a_good_one_does_not(self):
        self.assertTrue([f for f in self.check(TEAM.replace('mon-fri', 'someday')) if 'people_hours' in f])
        self.assertTrue([f for f in self.check(TEAM + 'agent_hours: sometimes\n') if 'agent_hours' in f])
        self.assertFalse([f for f in self.check(TEAM + 'agent_hours: always\n') if 'hours' in f])
        self.assertFalse([f for f in self.check('') if 'hours' in f])

    def test_a_fresh_seed_warns_once_about_its_unset_timezone_and_fails_nothing_on_hours(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(HERE.parent / 'seeds', tmp, dirs_exist_ok=True)
            fails, warns = doctor.check(Path(tmp))[:2]
        self.assertFalse([f for f in fails if 'hours' in f])
        self.assertTrue([w for w in warns if w.startswith('timezone:')])

    def test_a_block_with_its_own_unknown_zone_still_fails(self):
        self.assertTrue([f for f in self.check(TEAM + 'agent_hours:\n  days: mon-fri\n  timezone: Nowhere/Here\n') if 'agent_hours' in f])


class Tick(test_agent.World):
    bot_extra = TEAM

    def sent_notes(self):
        return [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if agent.UNSURE not in n['text']]

    def test_outside_agent_hours_the_tick_picks_up_nothing_and_logs_why(self):
        word, notes = agent.tick(self.bot, 'card-agent', SAT_10)
        self.assertEqual(self.sent(), [])
        self.assertEqual({self.states()[i] for i in self.items}, {'open'})
        self.assertNotEqual(word, 'launched')
        self.assertTrue([n for n in notes if 'outside agent hours' in n and 'no new work' in n], notes)

    def test_inside_agent_hours_it_picks_up_and_says_nothing_about_hours(self):
        word, notes = agent.tick(self.bot, 'card-agent', MON_10)
        self.assertEqual(word, 'launched')
        self.assertFalse([n for n in notes if 'agent hours' in n], notes)

    def test_a_worker_already_running_is_left_alone_when_the_hours_end(self):
        self.tick(MON_10)
        running = self.sent()
        self.assertEqual(len(running), 2)
        word, notes = agent.tick(self.bot, 'card-agent', MON_18)
        self.assertEqual(self.sent(), running)
        self.assertEqual({self.states()[i] for i in self.items[:2]}, {'in progress'})
        self.assertTrue([n for n in notes if 'outside agent hours' in n])

    def test_a_team_that_opts_into_all_hours_works_at_night_and_at_the_weekend(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'agent_hours: always\n')
        self.assertEqual(self.tick(SAT_10), 'launched')

    def test_agent_hours_of_their_own_apply_while_people_hours_stay(self):
        cfg = self.bot / 'workspace.yaml'
        cfg.write_text(cfg.read_text() + 'agent_hours:\n  days: sat\n  start: 09:00\n  end: 17:00\n')
        self.assertNotEqual(self.tick(MON_10), 'launched')
        self.assertEqual(self.tick(SAT_10), 'launched')

    def test_a_notice_outside_people_hours_is_held_and_not_posted(self):
        self.assertTrue(agent.notify(self.bot, 'card-agent', 'W-1 is in review', now=SAT_10))
        self.assertEqual(self.sent_notes(), [])
        self.assertEqual(len(agent.load(self.bot, 'card-agent', 'held')), 1)

    def test_a_notice_inside_people_hours_goes_out_at_once(self):
        agent.notify(self.bot, 'card-agent', 'W-1 is in review', now=MON_10)
        self.assertEqual(self.sent_notes(), ['card-agent: W-1 is in review\n'])

    def test_held_notices_go_out_together_in_one_notice_when_people_hours_start(self):
        agent.notify(self.bot, 'card-agent', 'W-1 is in review', now=SAT_10)
        agent.tell(self.bot, 'card-agent', ['k2'], 'W-2 is ready for release', SAT_10)
        agent.tick(self.bot, 'card-agent', SAT_10)
        self.assertEqual(self.sent_notes(), [])
        agent.tick(self.bot, 'card-agent', MON_10)
        out = self.sent_notes()
        self.assertEqual(len(out), 1, out)
        self.assertIn('W-1 is in review', out[0])
        self.assertIn('W-2 is ready for release', out[0])
        self.assertEqual(agent.load(self.bot, 'card-agent', 'held'), {})
        agent.tick(self.bot, 'card-agent', MON_10 + 900)
        self.assertEqual(len(self.sent_notes()), 1)

    def test_nothing_held_means_no_notice_when_hours_start(self):
        agent.tick(self.bot, 'card-agent', MON_10)
        self.assertEqual(self.sent_notes(), [])

    def test_an_urgent_escalation_is_not_held(self):
        self.assertTrue(agent.alert(self.bot, 'card-agent', [('W-1', 3, 'the export reads a folder with no limit', 'export:no-limit')], SAT_10))
        out = self.sent_notes()
        self.assertEqual(len(out), 1)
        self.assertIn('urgent defect', out[0])
        self.assertEqual(agent.load(self.bot, 'card-agent', 'held'), {})

    def test_an_urgent_tell_is_not_held_and_a_plain_one_is(self):
        agent.tell(self.bot, 'card-agent', ['a'], 'plain news', SAT_10)
        agent.tell(self.bot, 'card-agent', ['b'], 'live exposure', SAT_10, urgent=True)
        self.assertEqual(len(self.sent_notes()), 1)
        self.assertIn('live exposure', self.sent_notes()[0])

    def test_a_held_notice_that_could_not_go_out_stays_held(self):
        agent.notify(self.bot, 'card-agent', 'W-1 is in review', now=SAT_10)
        import unittest.mock as mock
        with mock.patch.object(agent, 'slot_rows', return_value=None):
            agent.tick(self.bot, 'card-agent', MON_10)
        self.assertEqual(len(agent.load(self.bot, 'card-agent', 'held')), 1)


class Asks(test_agent.World):
    bot_extra = TEAM + test_outward.TEAM

    def setUp(self):
        super().setUp()
        self.top = Path(self.tmp.name)
        test_outward.programs(self.bot, self.top)
        self.addCleanup(shutil.rmtree, common.config_dir() / 'locks', True)

    def hand(self, item, commit=None, proof=None, ask=None):
        test_outward.hand(self.bot, item, commit, proof, ask)
        self.assertEqual(agent.main(['--ws', str(self.bot), 'handover', 'card-agent', item]), 0)

    def asks(self):
        return [a['key'] for a in run.slot_rows(self.lead, 'ask', 'sim-open')]

    def test_a_workers_question_outside_people_hours_is_not_asked_and_goes_out_when_they_start(self):
        first = self.items[0]
        self.tick(MON_10)
        self.hand(first, 'aaa1111', ask=GOOD)
        notes = agent.tick(self.bot, 'card-agent', MON_18)[1]
        self.assertEqual(self.asks(), [])
        self.assertNotIn(first, agent.load(self.bot, 'card-agent', 'waits'))
        self.assertTrue([n for n in notes if 'held until people hours' in n], notes)
        agent.tick(self.bot, 'card-agent', SAT_10)
        self.assertEqual(self.asks(), [])
        agent.tick(self.bot, 'card-agent', at(2026, 12, 15, 8))
        self.assertEqual(len(self.asks()), 1)
        self.assertIn(first, agent.load(self.bot, 'card-agent', 'waits'))

    def test_the_held_question_and_the_held_notice_share_one_notice_to_the_team(self):
        first = self.items[0]
        self.tick(MON_10)
        self.hand(first, 'aaa1111', ask=GOOD)
        agent.tick(self.bot, 'card-agent', MON_18)
        agent.tick(self.bot, 'card-agent', MON_18 + 900)
        agent.tick(self.bot, 'card-agent', at(2026, 12, 15, 8))
        told = [n['text'] for n in run.slot_rows(self.lead, 'ask', 'sim-notes') if 'held' in n['text']]
        self.assertEqual(len(told), 1, told)
        self.assertIn(first, told[0])


if __name__ == '__main__':
    unittest.main()
