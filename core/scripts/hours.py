#!/usr/bin/env python3
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
KEYS = ('days', 'start', 'end', 'timezone')
DEFAULTS = {'people_hours': {'days': 'mon-fri', 'start': '09:00', 'end': '17:00'}, 'agent_hours': 'same', 'release_days': 'always'}
TIME = re.compile(r'(?:[01]?\d|2[0-3]):[0-5]\d')


def clock(text):
    if not TIME.fullmatch(str(text)):
        raise ValueError(f'{str(text)[:20]!r} is not a time such as 09:00')
    h, m = str(text).split(':')
    return int(h) * 60 + int(m)


def days_of(text):
    out = set()
    for part in str(text).lower().replace(' ', '').split(','):
        a, _, b = part.partition('-')
        if a not in DAYS or (b and b not in DAYS):
            raise ValueError(f'days is a range such as mon-fri or a list such as mon,wed, not {str(text)[:30]!r}')
        i, j = DAYS.index(a), DAYS.index(b or a)
        out |= {DAYS[(i + k) % 7] for k in range((j - i) % 7 + 1)}
    return {DAYS.index(d) for d in out}


class UnsetZone(ValueError):
    # the health check already warns about the timezone line itself
    pass


def read(cfg, key):
    value = cfg.get(key)
    if key == 'agent_hours' and value in (None, 'same'):
        return read(cfg, 'people_hours')
    if value is None or value == 'always':
        return None
    if not isinstance(value, dict):
        raise ValueError(f'{key}: is a block of days, start and end, or the word always' + (', or same' if key == 'agent_hours' else ''))
    odd = sorted(str(k) for k in value if k not in KEYS)
    if odd:
        raise ValueError(f'{key}: knows days, start, end and timezone, not {odd[0][:30]}')
    zone = str(value.get('timezone') or cfg.get('timezone') or '')
    if not common.known_zone(zone):
        raise (ValueError if value.get('timezone') else UnsetZone)(f'{key}: needs a timezone, here or at the top of workspace.yaml, that is an IANA zone such as Europe/Paris')
    base = DEFAULTS['people_hours']
    start, end = clock(value.get('start', base['start'])), clock(value.get('end', base['end']))
    if start == end:
        raise ValueError(f'{key}: start and end are the same time; write always for every hour')
    return days_of(value.get('days', base['days'])), start, end, zone


def problem(cfg, key):
    try:
        read(cfg, key)
    except UnsetZone:
        return None if 'timezone' in cfg else f'{key}: needs a timezone, here or at the top of workspace.yaml, that is an IANA zone such as Europe/Paris'
    except ValueError as e:
        return str(e) if str(e).startswith(key) else f'{key}: {e}'
    return None


def window(cfg, key):
    try:
        return read(cfg, key)
    except ValueError:
        base = DEFAULTS['people_hours']
        zone = str(cfg.get('timezone') or '')
        return days_of(base['days']), clock(base['start']), clock(base['end']), zone if common.known_zone(zone) else 'UTC'


def is_open(cfg, key, now):
    w = window(cfg, key)
    if w is None:
        return True
    days, start, end, zone = w
    t = datetime.fromtimestamp(now, ZoneInfo(zone))
    minute, today = t.hour * 60 + t.minute, t.weekday()
    if start < end:
        return today in days and start <= minute < end
    return (today in days and minute >= start) or ((today - 1) % 7 in days and minute < end)


def open_now(ws, key, now=None):
    import approval
    import time
    return is_open(approval.approved_config(ws), key, time.time() if now is None else now)


def describe(cfg, key):
    w = window(cfg, key)
    if w is None:
        return 'every hour'
    days, start, end, zone = w
    names = ','.join(DAYS[d] for d in sorted(days))
    return f'{names} {start // 60:02d}:{start % 60:02d} to {end // 60:02d}:{end % 60:02d} ({zone})'
