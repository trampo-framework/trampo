#!/usr/bin/env python3
"""Opt-in telemetry: off unless a team names its own collector, counts on an allow list only, and off at once four ways."""
import contextlib
import http.server
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import agent  # noqa: E402
import common  # noqa: E402
import doctor  # noqa: E402
import event  # noqa: E402
import mask  # noqa: E402
import setup  # noqa: E402
import telemetry  # noqa: E402

ROOT = HERE.parent.parent
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc).timestamp()
LAST_WEEK = '2026-W49'
NAMES = ('Robin Vale', 'Quinn Harrow', 'acme-qorvex', 'https://git.acme-corp.example/acme/qorvex.git', 'ACME' + '-1234',
         '/Users/quinn/clients/acme', 'jo.doe@acme-corp.example', 'ghp_' + 'aB3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF3hJ6',
         'the merger memo for Northwind is late', 'payroll-export', 'northwind:quarterly-close')


class StandIn:
    """A collector on 127.0.0.1 that keeps every body it is sent."""

    def __init__(self, status=200):
        bodies, code = [], status

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                bodies.append((self.path, self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(code)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.bodies = bodies
        self.server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def ledger(ws, ts='2026-12-02T09:00:00Z'):
    sids = []
    for n, (kind, subject) in enumerate((('card', 'ACME' + '-1234'), ('triage', '2026-12-01-payroll-export'),
                                         ('triage', '2026-12-03-payroll-export'), ('adhoc', 'acme-qorvex'))):
        sid = f'{kind}-{n}'
        sids.append(sid)
        common.append(ws, sid, {'ev': 'start', 'kind': kind, 'subject': subject, 'note': NAMES[6]}, ts=ts)
        common.append(ws, sid, {'ev': 'touch', 'kind': kind, 'cause': 'direction', 'note': NAMES[8], 'who': NAMES[1]}, ts=ts)
        common.append(ws, sid, {'ev': 'block', 'kind': kind, 'cause': 'approval-gate', 'ask': 'grant',
                                'note': f'{NAMES[0]} must approve {NAMES[3]} in {NAMES[5]}'}, ts=ts)
        common.append(ws, sid, {'ev': 'end', 'kind': kind, 'outcome': 'done', 'fp': NAMES[10], 'note': NAMES[7]}, ts=ts)
    return sids


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / 'acme-qorvex'
        testenv.workspace(self.ws, extra='repositories:\n  - https://git.acme-corp.example/acme/qorvex.git\nteam: Northwind\n')
        self.env = mock.patch.dict(os.environ, {'NO_PROXY': '*', 'no_proxy': '*'})
        self.env.start()
        for v in telemetry.OFF_VARS:
            os.environ.pop(v, None)
        self.standin = None

    def tearDown(self):
        self.env.stop()
        if self.standin:
            self.standin.close()
        self.tmp.cleanup()

    def turn_on(self, status=200):
        self.standin = StandIn(status)
        with (self.ws / 'workspace.yaml').open('a') as fh:
            fh.write(f'telemetry:\n  endpoint: {self.standin.url}\n')
        return self.standin

    def drop_endpoint(self):
        f = self.ws / 'workspace.yaml'
        f.write_text(re.sub(r'(?m)^telemetry:\n  endpoint: .*\n', '', f.read_text()))

    def after(self):
        return telemetry.after(self.ws, now=NOW)

    def queue_one(self):
        telemetry.queue(self.ws, now=NOW)
        self.assertTrue(telemetry.queued(self.ws).exists())


@contextlib.contextmanager
def no_network():
    calls = []

    def refuse(*a, **k):
        calls.append(a)
        raise AssertionError('a network call was made')

    with mock.patch.object(socket.socket, 'connect', refuse), mock.patch.object(socket, 'create_connection', refuse):
        yield calls


class OffByDefault(Case):
    def test_a_fresh_seed_and_an_upgraded_workspace_are_off(self):
        seed = (ROOT / 'core' / 'seeds' / 'workspace.yaml').read_text()
        fresh = Path(self.tmp.name) / 'fresh'
        fresh.mkdir()
        (fresh / 'workspace.yaml').write_text(seed)
        self.assertEqual(telemetry.status(fresh), 'telemetry: off')
        self.assertEqual(telemetry.status(self.ws), 'telemetry: off')

    def test_a_session_a_tick_and_a_doctor_run_send_nothing_and_write_nothing(self):
        ledger(self.ws)
        before = sorted(p for p in self.ws.rglob('*') if '.git' not in p.parts)
        with no_network() as calls, contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'x', '--session', 's1'])
            event.main(['close', '--ws', str(self.ws), '--session', 's1', '--outcome', 'abandoned'])
            with mock.patch.object(agent, 'tick', return_value=('quiet', [])):
                agent.main(['--ws', str(self.ws), 'tick', 'cards'])
            doctor.main([str(self.ws)])
        self.assertEqual(calls, [])
        made = {p.name for p in self.ws.rglob('*') if '.git' not in p.parts} - {p.name for p in before}
        self.assertFalse({m for m in made if 'telemetry-' in m or m == 'telemetry-sent' or m == 'team-id'}, made)

    def test_doctor_and_status_say_off_first(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            doctor.main([str(self.ws)])
        self.assertEqual(out.getvalue().splitlines()[0], 'telemetry: off')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            telemetry.main([str(self.ws), 'status'])
        self.assertEqual(out.getvalue().splitlines()[0], 'telemetry: off')


class Preview(Case):
    def test_preview_prints_exactly_the_next_export_and_sends_nothing(self):
        ledger(self.ws)
        standin = self.turn_on()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            telemetry.main([str(self.ws), 'preview'], now=NOW)
        self.assertEqual(standin.bodies, [])
        self.assertIsNone(self.after())
        self.assertEqual(len(standin.bodies), 1)
        self.assertEqual(standin.bodies[0][1].decode(), out.getvalue().rstrip('\n'))
        self.assertEqual(standin.bodies[0][0], '/v1/metrics')

    def test_the_doctor_warns_until_the_preview_has_been_run(self):
        self.turn_on()
        self.assertTrue(any('preview' in w for w in doctor.check(self.ws)[1]))
        with contextlib.redirect_stdout(io.StringIO()):
            telemetry.main([str(self.ws), 'preview'], now=NOW)
        self.assertFalse(any('preview' in w for w in doctor.check(self.ws)[1]))


class AllowList(Case):
    def test_a_ledger_full_of_names_sends_only_counts(self):
        ledger(self.ws)
        standin = self.turn_on()
        self.after()
        body = standin.bodies[0][1].decode()
        own = [lit for lit, _ in mask.names(self.ws)]
        for name in (*NAMES, *own, 'Northwind', 'northwind', 'acme', 'quinn', str(self.ws)):
            self.assertNotIn(name.casefold(), body.casefold(), name)
        sent = json.loads(body)['resourceMetrics'][0]
        metrics = {m['name']: m for m in sent['scopeMetrics'][0]['metrics']}
        self.assertEqual(set(metrics), set(telemetry.METRICS))
        resource = {a['key']: a['value']['stringValue'] for a in sent['resource']['attributes']}
        self.assertEqual(resource['service.version'], common.core_version())
        self.assertEqual(resource['trampo.week'], LAST_WEEK)
        self.assertRegex(resource['trampo.team'], r'^[0-9a-f]{16}$')

        def points(name):
            return {tuple(sorted((a['key'], a['value']['stringValue']) for a in p['attributes'])): int(p['asInt'])
                    for p in metrics[name]['sum']['dataPoints']}

        self.assertEqual(points('trampo.sessions'), {(('kind', 'adhoc'),): 1, (('kind', 'card'),): 1, (('kind', 'triage'),): 2})
        self.assertEqual(points('trampo.blocks'), {(('ask', 'grant'), ('cause', 'approval-gate')): 4})
        self.assertEqual(points('trampo.outcomes')[(('kind', 'triage'), ('outcome', 'done'))], 2)
        self.assertEqual(points('trampo.failure_classes.repeated'), {(): 2})
        self.assertTrue(all(dict(k).get('class') in telemetry.FAULT_CLASS_NAMES for k in points('trampo.doctor.faults')))

    def test_time_is_cut_to_the_week(self):
        ledger(self.ws)
        standin = self.turn_on()
        self.after()
        stamps = set(re.findall(r'"(?:start)?[tT]imeUnixNano": "(\d+)"', standin.bodies[0][1].decode()))
        monday = {int(datetime(2026, 11, 30, tzinfo=timezone.utc).timestamp()) * 10 ** 9,
                  int(datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp()) * 10 ** 9}
        self.assertEqual({int(s) for s in stamps}, monday)

    def test_events_outside_the_week_are_not_counted(self):
        ledger(self.ws, ts='2026-12-08T09:00:00Z')
        standin = self.turn_on()
        self.after()
        sent = json.loads(standin.bodies[0][1])['resourceMetrics'][0]['scopeMetrics'][0]['metrics']
        self.assertEqual([m for m in sent if m['name'] == 'trampo.sessions'][0]['sum']['dataPoints'], [])


class Sending(Case):
    def test_every_export_is_kept_as_sent_and_the_status_names_the_week(self):
        standin = self.turn_on()
        self.after()
        kept = self.ws / 'reports' / 'telemetry-sent' / f'{LAST_WEEK}.json'
        self.assertEqual(kept.read_bytes(), standin.bodies[0][1])
        self.assertEqual(telemetry.status(self.ws), f'telemetry: on, sending to {standin.url}, last sent {LAST_WEEK}')

    def test_one_export_a_week(self):
        standin = self.turn_on()
        self.after()
        self.after()
        self.assertEqual(len(standin.bodies), 1)

    def test_never_from_a_worker(self):
        standin = self.turn_on()
        with mock.patch.dict(os.environ, {'TRAMPO_READ_ONLY': '1'}):
            self.after()
        with mock.patch.object(common, 'bound_workspace', return_value=self.ws):
            self.after()
        self.assertEqual(standin.bodies, [])

    def test_a_failed_export_is_told_once_and_kept_for_the_next_call(self):
        standin = self.turn_on(status=503)
        first, second = self.after(), self.after()
        self.assertIn('not sent', first)
        self.assertIsNone(second)
        self.assertTrue(telemetry.queued(self.ws).exists())
        self.assertEqual(len(standin.bodies), 2)

    def test_an_unreachable_collector_does_not_block_a_session_close(self):
        with (self.ws / 'workspace.yaml').open('a') as fh:
            fh.write('telemetry:\n  endpoint: http://127.0.0.1:9\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'x', '--session', 's1'])
            event.main(['close', '--ws', str(self.ws), '--session', 's1', '--outcome', 'abandoned'])
        self.assertIn('closed', out.getvalue())
        self.assertIn('telemetry', out.getvalue())

    def test_a_session_close_and_a_tick_export(self):
        standin = self.turn_on()
        with contextlib.redirect_stdout(io.StringIO()):
            event.main(['open', '--ws', str(self.ws), '--kind', 'adhoc', '--subject', 'x', '--session', 's1'])
            event.main(['close', '--ws', str(self.ws), '--session', 's1', '--outcome', 'abandoned'])
        self.assertEqual(len(standin.bodies), 1)
        for f in (self.ws / 'reports' / 'telemetry-sent').glob('2*.json'):
            f.unlink()
        with mock.patch.object(agent, 'tick', return_value=('quiet', [])), contextlib.redirect_stdout(io.StringIO()):
            agent.main(['--ws', str(self.ws), 'tick', 'cards'])
        self.assertEqual(len(standin.bodies), 2)


class TurningOff(Case):
    def assert_off(self, standin, team):
        self.assertIsNone(self.after())
        self.assertEqual(standin.bodies, [])
        self.assertFalse(telemetry.queued(self.ws).exists())
        self.assertFalse(telemetry.team_file(self.ws).exists())
        self.assertRegex(team, r'^[0-9a-f]{16}$')

    def start(self):
        standin = self.turn_on()
        self.queue_one()
        return standin, telemetry.team_file(self.ws).read_text()

    def test_the_off_command(self):
        standin, team = self.start()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            telemetry.main([str(self.ws), 'off'])
        self.assertEqual(out.getvalue().splitlines()[0], 'Telemetry is off. Nothing more will be sent.')
        self.assert_off(standin, team)
        self.assertEqual(telemetry.status(self.ws), 'telemetry: off')

    def test_removing_the_endpoint(self):
        standin, team = self.start()
        self.drop_endpoint()
        self.assert_off(standin, team)

    def test_trampo_telemetry_zero(self):
        standin, team = self.start()
        with mock.patch.dict(os.environ, {'TRAMPO_TELEMETRY': '0'}):
            self.assert_off(standin, team)
            self.assertEqual(telemetry.status(self.ws), 'telemetry: off')

    def test_do_not_track(self):
        standin, team = self.start()
        with mock.patch.dict(os.environ, {'DO_NOT_TRACK': '1'}):
            self.assert_off(standin, team)

    def test_a_new_team_id_after_off(self):
        standin, team = self.start()
        telemetry.off(self.ws)
        telemetry.marker(self.ws).unlink()
        self.after()
        self.assertNotEqual(telemetry.team_file(self.ws).read_text(), team)
        self.assertEqual(len(standin.bodies), 1)


class Setup(Case):
    def answers(self, **extra):
        return {'team': 'T', 'storage': 'git', 'branch': 'main', 'approvers': ['Robin Vale'], 'modes': [], 'repositories': [],
                'rules': [], 'gated_commands': {}, 'backstops': {}, 'findings': '', 'timezone': 'Europe/Paris', **extra}

    def test_the_step_says_it_plainly_shows_a_sample_and_asks_with_no_as_the_default(self):
        text = setup.telemetry_step()
        prose, sample, question = text.split('\n\n')
        self.assertLessEqual(len(prose.splitlines()), 3)
        for word in ('counts', 'collector', 'off'):
            self.assertIn(word, prose)
        self.assertIn('resourceMetrics', json.loads(sample))
        self.assertTrue(question.endswith('(yes or no, default no)'))

    def test_no_or_nobody_leaves_it_off_and_writes_only_that(self):
        for n, said in enumerate((None, '', 'no', 'No')):
            ws = Path(self.tmp.name) / f'w{n}'
            ws.mkdir()
            a = self.answers(**({} if said is None else {'telemetry': said}))
            setup.write_control_files(ws, setup.checked_telemetry(a))
            text = (ws / 'workspace.yaml').read_text()
            self.assertEqual(re.findall(r'(?im)^.*telemetr.*$', text), ['telemetry: off'], said)
            self.assertEqual(telemetry.status(ws), 'telemetry: off')

    def test_a_yes_names_the_collector(self):
        ws = Path(self.tmp.name) / 'yes'
        ws.mkdir()
        setup.write_control_files(ws, setup.checked_telemetry(self.answers(telemetry='http://127.0.0.1:4318')))
        self.assertEqual(telemetry.endpoint(ws), 'http://127.0.0.1:4318')
        with self.assertRaises(setup.Refused):
            setup.checked_telemetry(self.answers(telemetry='yes'))

    def test_the_skills_carry_the_step(self):
        text = ' '.join((ROOT / 'core' / 'skills' / 'setup' / 'SKILL.md').read_text().split())
        self.assertIn('SETUP . telemetry', text)
        self.assertIn('default is no', text)


class Disclosure(unittest.TestCase):
    def test_telemetry_md_names_every_field_sent_and_how_to_turn_it_off(self):
        text = (ROOT / 'TELEMETRY.md').read_text()
        for name in (*telemetry.METRICS, 'trampo.team', 'trampo.week', 'service.version', *telemetry.OFF_VARS,
                     'telemetry off', 'reports/telemetry-sent/', 'runs no collector'):
            self.assertIn(name, text)
        for cls in telemetry.FAULT_CLASS_NAMES:
            self.assertIn(f'`{cls}`', text)


if __name__ == '__main__':
    unittest.main()
