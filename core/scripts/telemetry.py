#!/usr/bin/env python3
"""Opt-in usage counts, sent as OpenTelemetry metrics (OTLP over HTTP, JSON) to the team's own collector only.

  telemetry.py WORKSPACE status    telemetry: off, or on with the endpoint and the last week sent
  telemetry.py WORKSPACE preview   print exactly the next export; sends nothing
  telemetry.py WORKSPACE export    send it now, if telemetry is on and this week's export has not gone
  telemetry.py WORKSPACE share     write the anonymous measures export to reports/telemetry-sent/ and print it with a prefilled
                                   issue link for the public repository; a person reads it and submits it by hand. With
                                   telemetry off it does the same, and telemetry stays off
  telemetry.py WORKSPACE off       stop sending from this copy of the workspace at once, delete what waits and reset the team id

Off unless workspace.yaml names `telemetry: endpoint:`, and off whenever TRAMPO_TELEMETRY=0 or DO_NOT_TRACK is set.
It sends only counts keyed by the fixed lists below: no subject, note, name, path or free text. TELEMETRY.md
at the root says what each field is and why.
"""
import json
import math
import os
import re
import secrets
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import common
import event
import learning
import reader

OFF_VARS = ('TRAMPO_TELEMETRY', 'DO_NOT_TRACK')
OFF_WORDS = ('0', 'off', 'no', 'false')
TIMEOUT = 5
METRICS = {
    'trampo.sessions': 'sessions with any ledger line in the week, by kind',
    'trampo.outcomes': 'sessions ended in the week, by kind and outcome',
    'trampo.blocks': 'blocks written in the week, by cause and the kind of ask',
    'trampo.doctor.faults': 'health check failures and warnings at the time of the export, by class',
    'trampo.failure_classes.repeated': 'failure classes seen in more than one session, one of them in the week',
}
# First match wins. A message no pattern matches is sent as `other`, never as its words.
FAULT_CLASSES = (
    ('telemetry', r'^telemetry'),
    ('core-version', r'core version mismatch'),
    ('symbolic-link', r'is a symbolic link'),
    ('ledger', r'unreadable ledger line|^ledger file skipped'),
    ('journal', r'journal|concurrent edit'),
    ('secret', r'looks like (?:a cloud access key|a private key|a code-host token|an api key|a password)'),
    ('personal-data', r'looks like|look sensitive'),
    ('unstamped-claim', r'claims live state'),
    ('memory-layout', r'memory\.md|in no index|words, over'),
    ('file-type', r'never go into git'),
    ('incident', r'^incidents/'),
    ('review', r'^retros/'),
    ('gate', r'gated action|gated_commands|backstop|approver'),
    ('workspace-settings', r'workspace\.yaml|^storage'),
    ('grant', r'grant'),
    ('findings', r'^findings/|findings slot'),
    ('slot', r'slot'),
    ('worker-settings', r'^run:'),
    ('agent', r'^agent kind'),
    ('part', r'\bpart\b'),
)
SHARE_DAYS, SHARE_MIN, CHECK_MIN, ESCAPE_MIN = 28, event.KNOWN_MIN, 10, 5
SHARE_FIELDS = ('trampo_version', 'window_days', 'precision_band', 'ignored_share_band', 'label_agreement_band', 'qa_verdicts',
                'gate_refusals', 'escapes', 'review_rounds', 'review_unread', 'review_minutes_median', 'review_cost_median')
SHARE_HOOKS = ('gate', 'sync-gate', 'needs-you', 'session-sync', 'prepush', 'worker-guard', 'secret-read', 'agent-launch',
               'push-check')
QA_WORDS = (*event.VERDICTS, 'SKIPPED')
ISSUES = 'https://github.com/trampo-framework/trampo/issues/new'
QA_DATE = re.compile(r', (\d{4}-\d{2}-\d{2}) ')
FAULT_CLASS_NAMES = (*(c for c, _ in FAULT_CLASSES), 'other')
WEEK_FILE = re.compile(r'\d{4}-W\d{2}\.json')
OFF_SAID = 'Telemetry is off. Nothing more will be sent.'


def sent_dir(ws):
    return Path(ws) / 'reports' / 'telemetry-sent'


def team_file(ws):
    return sent_dir(ws) / 'team-id'


def home(ws):
    from agent import kept  # where no worker's sandbox writes, so no worker can turn this back on
    return kept(ws)


def marker(ws):
    return home(ws) / 'telemetry-off'


def queued(ws):
    return home(ws) / 'telemetry-queue.json'


def previewed(ws):
    return home(ws) / 'telemetry-previewed'


def told(ws):
    return home(ws) / 'telemetry-told'


def configured(ws):
    t = common.config(ws).get('telemetry')
    return str(t.get('endpoint') or '').strip() if isinstance(t, dict) else ''


def switched_off(ws):
    said = {v: os.environ.get(v, '').strip().lower() for v in OFF_VARS}
    return marker(ws).exists() or said['TRAMPO_TELEMETRY'] in OFF_WORDS or said['DO_NOT_TRACK'] not in ('', '0', 'false')


def endpoint(ws):
    url = configured(ws)
    return url if re.match(r'https?://[^\s/]', url) and not switched_off(ws) else None


def in_worker():
    import agent
    import run
    return any(os.environ.get(n) for n in (reader.ENV, run.WORKER_ENV, agent.AGENT_ENV)) \
        or common.bound_workspace(os.getcwd()) is not None


def week(now):
    day = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    end = day - timedelta(days=day.weekday())
    start = end - timedelta(days=7)
    y, w, _ = start.isocalendar()
    return f'{y}-W{w:02d}', start, end


def allowed(value, choices):
    return value if value in choices else 'other'


def fault_class(message):
    return next((c for c, rx in FAULT_CLASSES if re.search(rx, message)), 'other')


def counts(ws, start, end):
    events = [e for e in common.load_events(ws)[0] if e.get('ev') != 'usage' and e.get('ts', '') < end.strftime(common.TS)]
    since = start.strftime(common.TS)
    inside = [e for e in events if e.get('ts', '') >= since]
    out = {name: {} for name in METRICS}

    def add(name, *attrs):
        key = tuple(attrs)
        out[name][key] = out[name].get(key, 0) + 1

    opened = common.ledger_kinds(events)
    kinds = {e.get('sid'): allowed(opened[e.get('sid')], event.KINDS) for e in inside}
    for kind in kinds.values():
        add('trampo.sessions', ('kind', kind))
    for e in inside:
        if e.get('ev') == 'end':
            add('trampo.outcomes', ('kind', kinds[e.get('sid')]), ('outcome', allowed(e.get('outcome'), event.OUTCOMES)))
        elif e.get('ev') == 'block':
            add('trampo.blocks', ('ask', allowed(e.get('ask'), event.ASKS) if e.get('ask') else 'none'),
                ('cause', allowed(e.get('cause'), event.CAUSES)))
    import doctor
    fails, warns = doctor.check(ws)
    for level, found in (('fail', fails), ('warn', warns)):
        for message in found:
            add('trampo.doctor.faults', ('class', fault_class(message)), ('level', level))
    repeated = sum(1 for sids in event.failure_classes(events).values() if len(sids) > 1 and sids & set(kinds))
    if repeated:
        out['trampo.failure_classes.repeated'][()] = repeated
    return out


def body(ws, team, now):
    label, start, end = week(now)
    span = {'startTimeUnixNano': str(int(start.timestamp()) * 10 ** 9), 'timeUnixNano': str(int(end.timestamp()) * 10 ** 9)}
    attr = lambda k, v: {'key': k, 'value': {'stringValue': v}}
    found = counts(ws, start, end)
    metrics = [{'name': name, 'description': what, 'unit': '1',
                'sum': {'aggregationTemporality': 1, 'isMonotonic': True,
                        'dataPoints': [{'attributes': [attr(k, v) for k, v in key], **span, 'asInt': str(n)}
                                       for key, n in sorted(found[name].items())]}}
               for name, what in METRICS.items()]
    version = common.core_version()
    doc = {'resourceMetrics': [{
        'resource': {'attributes': [attr('service.name', 'trampo'), attr('service.version', version), attr('trampo.team', team),
                                    attr('trampo.week', label)]},
        'scopeMetrics': [{'scope': {'name': 'trampo', 'version': version}, 'metrics': metrics}]}]}
    return json.dumps(doc, ensure_ascii=True)


def team(ws):
    f = team_file(ws)
    if not f.is_file():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(secrets.token_hex(8) + '\n', encoding='utf-8')
    return f.read_text(encoding='utf-8').strip()


def purge(ws):
    for f in (queued(ws), team_file(ws), told(ws)):
        f.unlink(missing_ok=True)


def waiting(ws):
    try:
        q = json.loads(queued(ws).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return q if isinstance(q, dict) and isinstance(q.get('body'), str) else None


def queue(ws, now):
    # built once and kept until it is sent, so the preview and the send are the same bytes
    label = week(now)[0]
    q = waiting(ws)
    if not q or q.get('week') != label:
        q = {'week': label, 'body': body(ws, team(ws), now)}
        queued(ws).parent.mkdir(parents=True, exist_ok=True)
        queued(ws).write_text(json.dumps(q), encoding='utf-8')
    return q


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def send(ws):
    # the switch is read again here, so one made after an export was queued still stops it
    url, q = endpoint(ws), waiting(ws)
    if not url:
        purge(ws)
        return None
    if not q:
        return None
    target = url if url.rstrip('/').endswith('/v1/metrics') else url.rstrip('/') + '/v1/metrics'
    data = q['body'].encode('utf-8')
    request = urllib.request.Request(target, data=data, method='POST', headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=TIMEOUT) as r:
            r.read()
    except (OSError, ValueError, urllib.error.URLError) as e:
        why = f'HTTP {e.code}' if isinstance(e, urllib.error.HTTPError) else str(getattr(e, 'reason', e))
        try:
            if told(ws).read_text(encoding='utf-8') == q['week']:
                return None
        except OSError:
            pass
        told(ws).write_text(q['week'], encoding='utf-8')
        return (f"telemetry: the export for {q['week']} was not sent ({why}). It is kept and tried again at the next session "
                'close or tick; nothing else waits on it. Said once.')
    sent_dir(ws).mkdir(parents=True, exist_ok=True)
    (sent_dir(ws) / f"{q['week']}.json").write_bytes(data)
    queued(ws).unlink(missing_ok=True)
    told(ws).unlink(missing_ok=True)
    return None


def after(ws, now=None):
    try:
        if in_worker():
            return None
        now = now or time.time()
        if not endpoint(ws):
            purge(ws)
            return None
        if (sent_dir(ws) / f'{week(now)[0]}.json').exists():
            return None
        queue(ws, now)
        return send(ws)
    except Exception as e:  # noqa: BLE001
        return f'telemetry: the export failed on this machine ({type(e).__name__}); local work goes on'


def last_sent(ws):
    weeks = sorted(f.stem for f in sent_dir(ws).glob('*.json') if WEEK_FILE.fullmatch(f.name))
    return weeks[-1] if weeks else 'never'


def status(ws):
    url = endpoint(ws)
    return f'telemetry: on, sending to {url}, last sent {last_sent(ws)}' if url else 'telemetry: off'


def doctor_warnings(ws):
    url = configured(ws)
    if url and not re.match(r'https?://[^\s/]', url):
        return ['telemetry.endpoint in workspace.yaml is not an http or https address, so nothing is sent: an approver fixes or '
                'removes it']
    if endpoint(ws) and not previewed(ws).exists():
        return ['telemetry is on and nobody has run the preview in this workspace: run `telemetry.py . preview` and read '
                'exactly what will be sent before the first export']
    return []


def preview(ws, now=None):
    if not endpoint(ws):
        return 'telemetry: off. Nothing is sent, so there is nothing to preview.'
    text = queue(ws, now or time.time())['body']
    previewed(ws).parent.mkdir(parents=True, exist_ok=True)
    previewed(ws).write_text('', encoding='utf-8')
    return text


def band(good, total, least):
    if total < least:
        return 'too-few'
    low = min(100 * good // total // 10 * 10, 90)
    return f'{low}-{low + 9}' if low < 90 else '90-100'


def qa_verdicts(ws, since, until):
    got = dict.fromkeys(QA_WORDS, 0)
    for f in sorted((Path(ws) / 'sessions').glob('*/qa-report.md'))[:500]:
        if f.is_symlink() or not f.is_file():
            continue
        span, _, line = event.qa_last_pass(f.read_text(encoding='utf-8', errors='replace'))
        when = QA_DATE.search(span or '')
        word = line if line in event.VERDICTS else 'SKIPPED' if (line or '').startswith('SKIPPED') else None
        if word and when and since <= when[1] < until:
            got[word] += 1
    return got


def refusals(ws, since, until):
    got = {}
    try:
        log = common.state_dir(ws) / 'hook-log.jsonl'
        rows = log.read_text(encoding='utf-8').splitlines() if log.is_file() else []
    except OSError:
        rows = []
    for line in rows:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get('would_block') is True and since <= str(row.get('ts', ''))[:10] < until:
            name = allowed(row.get('hook'), SHARE_HOOKS)
            got[name] = got.get(name, 0) + 1
    return got


def median_of(values, step):
    return round(statistics.median(values) / step) * step if values else None


def share_doc(ws, now):
    since, until = learning.day(now, SHARE_DAYS), learning.day(now, -1)
    events = common.load_events(ws)[0]
    good, known = event.precision(events, since, until)
    got = event.labelled_counts(events, since, until)
    checks = [e for e in events if e.get('ev') == 'labelcheck' and event.in_window(e, since, until)]
    released = {i for i, ts in event.release_times(events).items() if event.in_window({'ts': ts}, since, until)}
    escaped = [e for e in events if e.get('ev') == 'escape' and e.get('subject') in released]
    rounds, left_out, unread = event.review_rounds(ws, since, until)
    usage = [e['usage'] for e in events if e.get('ev') == 'usage' and e.get('kind') == 'review' and isinstance(e.get('usage'), dict)
             and event.in_window(e, since, until)]
    numbers = lambda key: [u[key] for u in usage if isinstance(u.get(key), (int, float)) and not isinstance(u.get(key), bool)
                           and math.isfinite(u[key])]
    return {'trampo_version': common.core_version(), 'window_days': SHARE_DAYS,
            'precision_band': band(good, known, SHARE_MIN),
            'ignored_share_band': band(got['ignored'], sum(got.values()), SHARE_MIN),
            'label_agreement_band': band(sum(e.get('outcome') == 'matched' for e in checks), len(checks), CHECK_MIN) if checks else 'none',
            'qa_verdicts': qa_verdicts(ws, since, until), 'gate_refusals': refusals(ws, since, until),
            'escapes': {s: band(len({e['subject'] for e in escaped if s in (e.get('refs') or [])}), len(released), ESCAPE_MIN)
                        for s in event.ESCAPE_STAGES},
            'review_rounds': {'median': statistics.median(rounds.values()), 'most': max(rounds.values())} if rounds else None,
            'review_unread': {'phase_logs_left_out': left_out, 'records_unread': len(unread)},
            'review_minutes_median': median_of(numbers('minutes'), 5), 'review_cost_median': median_of(numbers('cost'), 0.1)}


def share(ws, now=None):
    now = now or time.time()
    if in_worker():
        return 'The share command is a person\'s: it is not run from a worker or an agent.', 1
    unless = 'you submit it yourself.' if endpoint(ws) else (
        'you open the link below, which already hands the text to that site, or submit it yourself.\n\nTelemetry stays off: no '
        'setting was changed, and this export is not queued. The file holds no team id.')
    text = json.dumps(share_doc(ws, now), indent=2)
    path = sent_dir(ws) / f"share-{datetime.fromtimestamp(now, timezone.utc):%Y-%m-%d}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + '\n', encoding='utf-8')
    body = f'Anonymous Trampo measures, written by `telemetry.py . share`.\n\n```json\n{text}\n```\n'
    link = f"{ISSUES}?{urllib.parse.urlencode({'title': 'Measures export', 'body': body}, quote_via=urllib.parse.quote)}"
    return (f'{text}\n\nWritten to {path.relative_to(ws)}. Read all of it above. Nothing has been sent, and nothing is sent '
            f'unless {unless}\n\nTo share it, open this link and submit the issue:\n{link}\n\n'
            f'Or paste this text into a new issue at {ISSUES}:\n{body}'), 0


def off(ws):
    marker(ws).parent.mkdir(parents=True, exist_ok=True)
    marker(ws).write_text('', encoding='utf-8')
    purge(ws)
    return (f'{OFF_SAID}\nThis copy of the workspace sends nothing from now on; another one on this machine goes on as it is set. For every copy, an approver removes '
            'telemetry.endpoint from workspace.yaml.')


def main(argv, now=None):
    verbs = {'status': status, 'off': off, 'preview': lambda ws: preview(ws, now),
             'export': lambda ws: after(ws, now) or status(ws), 'share': lambda ws: share(ws, now)}
    if len(argv) != 2 or argv[1] not in verbs or not Path(argv[0]).is_dir():
        print(__doc__)
        return 2
    said = verbs[argv[1]](Path(argv[0]).resolve())
    print(said[0] if isinstance(said, tuple) else said)
    return said[1] if isinstance(said, tuple) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
