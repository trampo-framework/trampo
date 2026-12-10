#!/usr/bin/env python3
"""Opt-in usage counts, sent as OpenTelemetry metrics (OTLP over HTTP, JSON) to the team's own collector only.

  telemetry.py WORKSPACE status    telemetry: off, or on with the endpoint and the last week sent
  telemetry.py WORKSPACE preview   print exactly the next export; sends nothing
  telemetry.py WORKSPACE export    send it now, if telemetry is on and this week's export has not gone
  telemetry.py WORKSPACE off       stop sending on this machine at once, delete what waits and reset the team id

Off unless workspace.yaml names `telemetry: endpoint:`, and off whenever TRAMPO_TELEMETRY=0 or DO_NOT_TRACK is set.
Only counts keyed by the fixed lists below leave the machine: no subject, note, name, path or free text. TELEMETRY.md
at the root says what each field is and why.
"""
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import common
import event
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
    ('ledger', r'unreadable ledger line'),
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


def endpoint(ws):
    """The collector this machine sends to now, or None."""
    url = configured(ws)
    if not re.match(r'https?://[^\s/]', url) or marker(ws).exists():
        return None
    said = {v: os.environ.get(v, '').strip().lower() for v in OFF_VARS}
    if said['TRAMPO_TELEMETRY'] in OFF_WORDS or said['DO_NOT_TRACK'] not in ('', '0', 'false'):
        return None
    return url


def in_worker():
    return bool(os.environ.get(reader.ENV)) or common.bound_workspace(os.getcwd()) is not None


def week(now):
    """(label, start, end) of the last whole week, Monday to Monday in UTC."""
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

    kinds = {}
    for e in inside:
        kinds.setdefault(e.get('sid'), allowed(e.get('kind'), event.KINDS))
    for kind in kinds.values():
        add('trampo.sessions', ('kind', kind))
    for e in inside:
        if e.get('ev') == 'end':
            add('trampo.outcomes', ('kind', allowed(e.get('kind'), event.KINDS)), ('outcome', allowed(e.get('outcome'), event.OUTCOMES)))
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
    """The next export, built once and kept until it is sent, so the preview and the send are the same bytes."""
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
    """Send what waits, to the configured collector only. Telemetry is read again here, so a switch made after an export
    was queued still stops it."""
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
    """Called when a person's session closes and on each timer tick. Never raises: local work never waits on it."""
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


def off(ws):
    marker(ws).parent.mkdir(parents=True, exist_ok=True)
    marker(ws).write_text('', encoding='utf-8')
    purge(ws)
    return (f'{OFF_SAID}\nThis machine sends nothing from now on. For every copy of the workspace, an approver removes '
            'telemetry.endpoint from workspace.yaml.')


def main(argv, now=None):
    verbs = {'status': status, 'off': off, 'preview': lambda ws: preview(ws, now),
             'export': lambda ws: after(ws, now) or status(ws)}
    if len(argv) != 2 or argv[1] not in verbs or not Path(argv[0]).is_dir():
        print(__doc__)
        return 2
    print(verbs[argv[1]](Path(argv[0]).resolve()))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
