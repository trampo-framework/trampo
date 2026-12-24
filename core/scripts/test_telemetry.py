#!/usr/bin/env python3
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
import urllib.parse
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


class Kinds(Case):
    def test_a_run_counts_as_a_run_in_a_week_that_opens_with_its_reviewers_spawn(self):
        at = lambda ts, **e: common.append(self.ws, 'r1', e, ts=ts)
        at('2026-01-05T09:00:00Z', ev='start', kind='run', subject='billing')
        at('2026-02-03T09:00:00Z', ev='spawn', kind='review', worker='h1')
        at('2026-02-04T09:00:00Z', ev='end', kind='run', outcome='done')
        got = telemetry.counts(self.ws, *telemetry.week(datetime(2026, 2, 10, tzinfo=timezone.utc).timestamp())[1:])
        self.assertEqual(got['trampo.sessions'], {(('kind', 'run'),): 1})
        self.assertEqual(got['trampo.outcomes'], {(('kind', 'run'), ('outcome', 'done')): 1})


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
        return {'team': 'T', 'storage': 'git', 'branch': 'main', 'approvers': ['Robin Vale'], 'parts': [], 'repositories': [],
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


class Share(Case):
    ONE_MONTH = 28

    def setUp(self):
        super().setUp()
        self.turn_on()
        self.n = 0

    def label(self, verdict, n, day='2026-12-05'):
        for _ in range(n):
            self.n += 1
            common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'finding', 'verdict': verdict, 'subject': NAMES[8],
                                           'refs': [f'{NAMES[8]}:{self.n}'], 'note': NAMES[5], 'who': NAMES[1],
                                           'category': 'correctness'}, ts=f'{day}T10:00:00Z')

    def fill(self):
        self.label('fixed', 14)
        self.label('rejected', 6)
        self.label('ignored', 5)
        for n, answer in enumerate(('matched',) * 9 + ('corrected',)):
            common.append(self.ws, 'chk', {'kind': 'review', 'ev': 'labelcheck', 'subject': NAMES[8], 'refs': [f'{NAMES[8]}:{n}'],
                                           'verdict': 'fixed', 'outcome': answer, 'note': NAMES[5]}, ts='2026-12-06T10:00:00Z')
        for item in ('a', 'b', 'c', 'd', 'e', 'f'):
            common.append(self.ws, 'rel', {'kind': 'release', 'ev': 'usage', 'refs': [NAMES[9] + item],
                                           'usage': {'check': 'release', 'verdict': 'WATCHING'}}, ts='2026-12-04T10:00:00Z')
        common.append(self.ws, 'rel', {'kind': 'release', 'ev': 'escape', 'subject': NAMES[9] + 'a', 'note': 'watch-failed',
                                       'refs': ['review', 'qa']}, ts='2026-12-05T10:00:00Z')
        common.append(self.ws, 'rel', {'kind': 'release', 'ev': 'escape', 'subject': NAMES[9] + 'b', 'note': 'watch-failed',
                                       'refs': ['qa']}, ts='2026-12-05T10:00:00Z')
        common.append(self.ws, 'rel', {'kind': 'release', 'ev': 'usage', 'refs': [NAMES[9] + 'old'],
                                       'usage': {'check': 'release', 'verdict': 'WATCHING'}}, ts='2026-09-04T10:00:00Z')
        common.append(self.ws, 'rel', {'kind': 'release', 'ev': 'escape', 'subject': NAMES[9] + 'old', 'note': 'watch-failed',
                                       'refs': ['review', 'qa']}, ts='2026-12-05T10:00:00Z')
        for n, minutes in enumerate((10, 20, 30)):
            common.append(self.ws, 'rev', {'kind': 'review', 'ev': 'usage', 'refs': [f'{NAMES[8]}:r{n}'],
                                           'usage': {'minutes': minutes, 'cost': 1.5, 'session': NAMES[4]}}, ts='2026-12-05T10:00:00Z')
        for n, verdict in enumerate(('PASS', 'PASS', 'FAIL')):
            d = self.ws / 'sessions' / f'done{n}'
            d.mkdir(parents=True)
            (d / 'qa-report.md').write_text(f'# QA report\n\nAbout {NAMES[8]} for {NAMES[2]}\n\n'
                                            f'## Pass 1, 2026-12-05 10:00 UTC, base aaaaaaa head bbbbbbb\n\nVerdict: {verdict}\n')
        log = self.ws / '.trampo' / 'state' / 'hook-log.jsonl'
        log.parent.mkdir(parents=True, exist_ok=True)
        rows = [{'ts': '2026-12-05T10:00:00Z', 'hook': 'gate', 'would_block': True, 'why': NAMES[8]},
                {'ts': '2026-12-05T10:00:00Z', 'hook': 'gate', 'would_block': True},
                {'ts': '2026-12-05T10:00:00Z', 'hook': NAMES[9], 'would_block': True, 'why': NAMES[5]},
                {'ts': '2026-12-05T10:00:00Z', 'hook': 'prepush', 'would_block': False}]
        log.write_text(''.join(json.dumps(r) + '\n' for r in rows))

    def share(self):
        out = io.StringIO()
        with no_network() as calls, contextlib.redirect_stdout(out), mock.patch('urllib.request.urlopen') as urlopen, \
                mock.patch.object(telemetry.urllib.request.OpenerDirector, 'open') as opened:
            code = telemetry.main([str(self.ws), 'share'], now=NOW)
        self.assertEqual((calls, urlopen.call_count, opened.call_count), ([], 0, 0))
        return code, out.getvalue()

    def exported(self):
        files = sorted((telemetry.sent_dir(self.ws)).glob('share-*.json'))
        return files, [json.loads(f.read_text()) for f in files]

    def test_it_writes_the_export_to_the_sent_folder_with_a_dated_name_and_prints_it_in_full(self):
        self.fill()
        code, said = self.share()
        files, docs = self.exported()
        self.assertEqual((code, [f.name for f in files]), (0, ['share-2026-12-09.json']))
        self.assertIn(files[0].read_text().strip(), said)

    def test_the_export_holds_exactly_the_listed_fields_and_only_bands_and_counts(self):
        self.fill()
        self.share()
        doc = self.exported()[1][0]
        self.assertEqual(set(doc), set(telemetry.SHARE_FIELDS))
        self.assertEqual(doc['precision_band'], '70-79')
        self.assertEqual(doc['ignored_share_band'], '20-29')
        self.assertEqual(doc['label_agreement_band'], '90-100')
        self.assertEqual(doc['qa_verdicts'], {'PASS': 2, 'FAIL': 1, 'CANNOT-VERIFY': 0, 'SKIPPED': 0})
        self.assertEqual(doc['gate_refusals'], {'gate': 2, 'other': 1})
        self.assertEqual(doc['escapes'], {'review': '10-19', 'qa': '30-39'})
        self.assertEqual((doc['review_minutes_median'], doc['review_cost_median']), (20, 1.5))
        self.assertNotIn('14', json.dumps({k: v for k, v in doc.items() if k.startswith('precision')}))

    def test_the_export_counts_what_the_review_measure_could_not_read_and_names_none_of_it(self):
        with mock.patch.object(telemetry.event, 'review_rounds', return_value=({}, 2, ['the hand-over record', f'the state of {NAMES[4]}'])):
            doc = self.doc()
        self.assertEqual(doc['review_unread'], {'phase_logs_left_out': 2, 'records_unread': 2})
        self.assertNotIn(NAMES[4], json.dumps(doc))

    def test_with_everything_read_the_unread_counts_are_zero(self):
        self.assertEqual(self.doc()['review_unread'], {'phase_logs_left_out': 0, 'records_unread': 0})

    def usage(self, kind='review', n=0, **fields):
        common.append(self.ws, 'x', {'kind': kind, 'ev': 'usage', 'refs': [f'{NAMES[8]}:u{n}'], 'usage': fields}, ts='2026-12-05T10:00:00Z')

    def qa(self, name, when, verdict='PASS'):
        d = self.ws / 'sessions' / name
        d.mkdir(parents=True, exist_ok=True)
        (d / 'qa-report.md').write_text(f'## Pass 1, {when} 10:00 UTC, base aaaaaaa head bbbbbbb\n\nVerdict: {verdict}\n')

    def doc(self):
        self.share()
        return self.exported()[1][-1]

    def test_the_escapes_are_a_band_per_stage_and_too_few_under_5_released_changes(self):
        for item in ('a', 'b', 'c', 'd'):
            common.append(self.ws, 'rel', {'kind': 'release', 'ev': 'usage', 'refs': [item], 'usage': {'check': 'release', 'verdict': 'FAIL'}},
                          ts='2026-12-04T10:00:00Z')
        common.append(self.ws, 'rel', {'kind': 'release', 'ev': 'escape', 'subject': 'a', 'note': 'watch-failed', 'refs': ['qa']},
                      ts='2026-12-05T10:00:00Z')
        self.assertEqual(self.doc()['escapes'], {'review': 'too-few', 'qa': 'too-few'})
        common.append(self.ws, 'rel', {'kind': 'release', 'ev': 'usage', 'refs': ['e'], 'usage': {'check': 'release', 'verdict': 'FAIL'}},
                      ts='2026-12-04T10:00:00Z')
        self.assertEqual(self.doc()['escapes'], {'review': '0-9', 'qa': '20-29'})

    def test_an_escape_against_qa_alone_counts_for_qa_alone_and_one_of_a_change_released_before_the_window_for_neither(self):
        doc = self.fill_doc()
        self.assertEqual((doc['escapes']['review'], doc['escapes']['qa']), ('10-19', '30-39'))

    def fill_doc(self):
        self.fill()
        return self.doc()

    def test_a_qa_pass_dated_before_the_window_is_not_counted(self):
        self.qa('early', '2026-10-01')
        self.qa('inside', '2026-12-05')
        self.assertEqual(self.doc()['qa_verdicts']['PASS'], 1)

    def test_the_medians_are_rounded_to_their_step(self):
        for n, (minutes, cost) in enumerate(((7, 0.35), (9, 0.39), (8, 0.37))):
            self.usage(n=n, minutes=minutes, cost=cost)
        doc = self.doc()
        self.assertEqual((doc['review_minutes_median'], doc['review_cost_median']), (10, 0.4))

    def test_a_qa_report_that_is_a_link_is_not_read(self):
        real = self.ws / 'real.md'
        real.write_text('## Pass 1, 2026-12-05 10:00 UTC, base aaaaaaa head bbbbbbb\n\nVerdict: PASS\n')
        d = self.ws / 'sessions' / 'linked'
        d.mkdir(parents=True)
        (d / 'qa-report.md').symlink_to(real)
        self.assertEqual(self.doc()['qa_verdicts']['PASS'], 0)

    def test_three_label_checks_are_too_few_to_band(self):
        for n in range(3):
            common.append(self.ws, 'chk', {'kind': 'review', 'ev': 'labelcheck', 'subject': 's', 'refs': [f's:{n}'], 'verdict': 'fixed',
                                           'outcome': 'matched'}, ts='2026-12-06T10:00:00Z')
        self.assertEqual(self.doc()['label_agreement_band'], 'too-few')

    def test_a_boolean_is_not_a_number_of_minutes_or_cost(self):
        self.usage(n=1, minutes=True, cost=True)
        doc = self.doc()
        self.assertEqual((doc['review_minutes_median'], doc['review_cost_median']), (None, None))

    def test_a_value_that_is_not_finite_is_dropped_before_the_median(self):
        for n, minutes in enumerate((float('nan'), float('inf'), 10)):
            self.usage(n=n, minutes=minutes, cost=float('nan'))
        code, _ = self.share()
        self.assertEqual(code, 0)
        doc = self.exported()[1][-1]
        self.assertEqual((doc['review_minutes_median'], doc['review_cost_median']), (10, None))

    def test_only_review_usage_moves_the_review_medians(self):
        self.usage(kind='qa', n=1, minutes=50, cost=9)
        self.usage(kind='agent', n=2, minutes=50, cost=9)
        self.usage(kind='review', n=3, minutes=10, cost=1)
        doc = self.doc()
        self.assertEqual((doc['review_minutes_median'], doc['review_cost_median']), (10, 1))

    def test_no_subject_path_name_or_free_text_leaves_even_when_the_events_carry_them(self):
        self.fill()
        _, said = self.share()
        text = said + ''.join(f.read_text() for f in self.exported()[0])
        for name in NAMES:
            self.assertNotIn(name, text)
        self.assertNotIn(str(self.ws), text)
        self.assertNotIn(self.standin.url, text)

    def test_a_share_is_a_band_of_ten_points_whatever_its_edge(self):
        for good, total, want in ((0, 20, '0-9'), (9, 20, '40-49'), (14, 20, '70-79'), (15, 20, '70-79'), (79, 100, '70-79'),
                                  (16, 20, '80-89'), (18, 20, '90-100'), (19, 20, '90-100'), (20, 20, '90-100'), (5, 19, 'too-few')):
            self.assertEqual(telemetry.band(good, total, 20), want, (good, total))

    def test_a_precision_that_rests_on_too_few_findings_is_too_few_to_read_not_a_band(self):
        self.label('fixed', 5)
        self.label('rejected', 5)
        self.share()
        doc = self.exported()[1][0]
        self.assertEqual((doc['precision_band'], doc['ignored_share_band'], doc['label_agreement_band']),
                         ('too-few', 'too-few', 'none'))

    def test_it_prints_a_prefilled_issue_link_and_the_same_text_to_paste_and_says_nothing_was_sent(self):
        self.fill()
        _, said = self.share()
        url = next(l for l in said.splitlines() if l.startswith('https://github.com/trampo-framework/trampo/issues/new?'))
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        file_text = self.exported()[0][0].read_text().strip()
        self.assertIn(file_text, query['body'][0])
        self.assertIn(query['body'][0], said)
        self.assertIn('Nothing has been sent', said)

    def test_a_week_of_no_data_still_exports_without_failing(self):
        code, _ = self.share()
        self.assertEqual(code, 0)
        self.assertEqual(self.exported()[1][0]['precision_band'], 'too-few')

    WAYS_OFF = ('setting', 'endpoint', 'command', *telemetry.OFF_VARS)

    @contextlib.contextmanager
    def turned_off(self, how):
        self.tearDown()
        self.setUp()
        self.fill()
        self.queue_one()
        self.team = telemetry.team_file(self.ws).read_text().strip()
        home = Path(self.tmp.name) / 'home'
        home.mkdir()
        (home / 'notes').write_text('as it was')
        if how in ('setting', 'endpoint'):
            self.drop_endpoint()
        if how == 'setting':
            with (self.ws / 'workspace.yaml').open('a') as fh:
                fh.write('telemetry: off\n')
        if how == 'command':
            telemetry.off(self.ws)
        off = {'TRAMPO_TELEMETRY': '0', 'DO_NOT_TRACK': '1'}
        with mock.patch.dict(os.environ, {'HOME': str(home), **({how: off[how]} if how in off else {})}):
            self.assertEqual(telemetry.status(self.ws), 'telemetry: off')
            yield

    def on_disk(self):
        return {str(f): f.read_bytes() if f.is_file() else None
                for root in (self.tmp.name, testenv.ROOT) for f in Path(root).rglob('*')}

    def test_with_telemetry_off_it_writes_the_export_and_changes_nothing_else_on_disk(self):
        for how in self.WAYS_OFF:
            with self.subTest(how), self.turned_off(how):
                folder = telemetry.sent_dir(self.ws)
                before = self.on_disk()
                with mock.patch('subprocess.Popen', side_effect=AssertionError('a program was started')):
                    code, _ = self.share()
                    after = self.on_disk()
                    export = str(folder / 'share-2026-12-09.json')
                    self.assertEqual((code, set(after) - set(before) - {str(folder), str(folder.parent)}), (0, {export}))
                    self.assertEqual({f: after.get(f) for f in before}, before)
                    self.share()
                    self.assertEqual(self.on_disk(), after)
                self.assertIsNone(self.after())
                self.assertEqual(self.standin.bodies, [])

    def test_a_second_export_with_telemetry_off_does_not_need_the_first(self):
        for how in self.WAYS_OFF:
            with self.subTest(how), self.turned_off(how):
                _, first = self.share()
                (path,), _ = self.exported()
                path.unlink()
                self.assertEqual(self.share(), (0, first))

    def test_the_export_with_telemetry_off_is_the_one_with_telemetry_on_and_holds_no_team_id(self):
        self.fill()
        self.share()
        on = self.exported()[0][0].read_bytes()
        for how in self.WAYS_OFF:
            with self.subTest(how), self.turned_off(how):
                _, said = self.share()
                self.assertEqual(self.exported()[0][0].read_bytes(), on)
                self.assertNotIn(self.team, said)

    def test_with_telemetry_off_it_says_what_is_in_the_file_that_nothing_was_sent_and_how_to_submit_it(self):
        for how in self.WAYS_OFF:
            with self.subTest(how), self.turned_off(how):
                _, said = self.share()
                self.assertTrue(said.startswith(self.exported()[0][0].read_text()))
                for words in ('Written to reports/telemetry-sent/share-2026-12-09.json', 'Nothing has been sent', 'Telemetry stays off',
                              'not queued', 'no team id', 'unless you open the link below', f'{telemetry.ISSUES}?', 'paste this text'):
                    self.assertIn(words, said)

    def test_with_telemetry_on_the_words_are_as_before(self):
        self.fill()
        _, said = self.share()
        self.assertIn('Written to reports/telemetry-sent/share-2026-12-09.json. Read all of it above. Nothing has been sent, and nothing '
                      'is sent unless you submit it yourself.\n\nTo share it, open this link and submit the issue:\n', said)
        self.assertNotIn('stays off', said)

    def test_a_worker_cannot_run_it_with_telemetry_off_either(self):
        import run
        for how in self.WAYS_OFF:
            with self.subTest(how), self.turned_off(how):
                before = self.on_disk()
                for name in (telemetry.reader.ENV, run.WORKER_ENV, agent.AGENT_ENV):
                    with mock.patch.dict(os.environ, {name: 'x'}):
                        code, said = self.share()
                    self.assertEqual(code, 1)
                    self.assertIn("a person's", said)
                with mock.patch.object(common, 'bound_workspace', return_value=self.ws):
                    self.assertEqual(self.share()[0], 1)
                self.assertEqual(self.on_disk(), before)

    def test_a_worker_cannot_run_it(self):
        import agent
        import run
        self.fill()
        for name in (telemetry.reader.ENV, run.WORKER_ENV, agent.AGENT_ENV):
            with self.subTest(name), mock.patch.dict(os.environ, {name: 'x'}):
                code, said = self.share()
            self.assertEqual(code, 1)
            self.assertEqual(self.exported()[0], [])

    def test_the_export_fields_are_all_in_telemetry_md_with_a_reason(self):
        doc = (ROOT / 'TELEMETRY.md').read_text()
        for field in telemetry.SHARE_FIELDS:
            row = next((l for l in doc.splitlines() if l.startswith(f'| `{field}`')), None)
            self.assertIsNotNone(row, field)
            self.assertGreater(len(row.split('|')[-2].strip()), 10, row)


if __name__ == '__main__':
    unittest.main()
