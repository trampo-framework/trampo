#!/usr/bin/env python3
import functools
import json
import os
import re
import subprocess
from pathlib import Path
from untrusted import shown

LIVE = ('busy', 'idle', 'waiting', 'blocked')
ENDED = ('done', 'stopped', 'exited', 'failed', 'errored', 'killed')
RUNNING = ('working', *LIVE)
PREFIX = re.compile(r'[0-9a-f]{8,}')
FULL = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}')
OPEN = 'a person has its session open'


def of(cfg):
    return str((cfg or {}).get('runtime') or 'claude')


def call(*args):
    try:
        r = subprocess.run(['claude', *args], capture_output=True, text=True, errors='replace', timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f'claude {args[0]} did not run: {shown(e, 120)}'
    if r.returncode:
        return None, f'claude {args[0]} failed: {shown(r.stderr or r.stdout, 120)}'
    return r.stdout, ''


def rows_of(text):
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, list):
        return None
    rows = []
    for d in data:
        if not isinstance(d, dict):
            return None
        kind = d.get('kind')
        who = 'person' if kind == 'interactive' else 'agent' if kind == 'background' else 'unknown'
        # a person's session with no id could be any worker's, so it still leaves the list unread
        fit = d.get('sessionId') and isinstance(d['sessionId'], str) if who == 'person' else (
            isinstance(d.get('state'), str) and (d.get('sessionId') or d.get('id')))
        if not fit:
            return None
        rows.append({'id': str(d.get('id') or ''), 'session': str(d.get('sessionId') or d.get('id')),
                     'name': str(d.get('name') or ''), 'state': '' if who == 'person' else d['state'], 'who': who,
                     'pid': d.get('pid'), 'process': d.get('pid') is not None or d.get('status') is not None})
    return rows


def sessions(runtime='claude'):
    if runtime != 'claude':
        return None, f'the runtime {shown(runtime, 40)!r} has no list of background sessions'
    out, why = call('agents', '--json', '--all')
    if out is None:
        return None, why
    rows = rows_of(out)
    return (rows, '') if rows is not None else (None, 'the list of background sessions is not the JSON list expected')


def said_by(*cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL, env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC'})
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 or not (r.stdout or r.stderr).strip() else None


@functools.cache
def boot():
    # an id and not a time: a corrected clock moves the time of the last boot
    try:
        return Path('/proc/sys/kernel/random/boot_id').read_text(encoding='utf-8').strip()
    except OSError:
        return said_by('sysctl', '-n', 'kern.bootsessionuuid') or ''


def started(pid):
    # '' when no such process runs, None when that cannot be told
    if type(pid) is not int or pid < 1:
        return None
    if Path('/proc/self/stat').exists():
        try:
            fields = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8', errors='replace').rpartition(')')[2].split()
        except (FileNotFoundError, ProcessLookupError):
            return ''
        except OSError:
            return None
        return '' if fields[0] in 'ZX' else fields[19]
    said = said_by('ps', '-o', 'stat=', '-o', 'lstart=', '-p', str(pid))
    return said if not said else '' if said.startswith('Z') else said.partition(' ')[2].strip()


def pin(row):
    pid = (row or {}).get('pid')
    return {'boot': boot(), 'pid': pid, 'start': started(pid)}


def lives(now, was):
    # the runtime can go on listing a dead session as working; None when nothing proves either
    rebooted = bool(was.get('boot') and now['boot'] and was['boot'] != now['boot'])
    if now['pid'] is None or not now['start']:
        return False if rebooted and now['pid'] is None or now['start'] == '' else None
    if was.get('start') and was.get('pid') == now['pid']:
        return was['start'] == now['start'] and not rebooted
    return None if rebooted else True


def config_home():
    return os.path.realpath(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')


def listing():
    # a person's open session has no `state`, and only a process has a pid
    out, why = call('agents', '--json', '--all')
    try:
        data = json.loads(out) if out is not None else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, list) or not all(isinstance(d, dict) and d.get('sessionId') and isinstance(d['sessionId'], str)
                                             and isinstance(d.get('state') or '', str) for d in data):
        return None, why or 'the session list is not in the shape expected'
    return [{'session': d['sessionId'], **{k: str(d.get(k) or '') for k in ('id', 'name', 'cwd', 'state')}, 'kind': d.get('kind'),
             'process': d.get('pid') is not None or d.get('status') is not None,
             'started': d['startedAt'] / 1000 if type(d.get('startedAt')) in (int, float) else float('inf')} for d in data], ''


def hits(rows, ident):
    ident = str(ident or '')
    found = [r for r in rows or [] if ident and ident in (r['session'], r['id'])]
    if not found and PREFIX.fullmatch(ident):
        found = [r for r in rows or [] if r['session'].startswith(ident) or (r['id'] and r['id'].startswith(ident))]
    return found


def find(rows, ident):
    found = hits(rows, ident)
    return found[0] if len(found) == 1 else None


def short(session, row=None):
    return (row or {}).get('id') or str(session)[:8]


def named(row, ident):
    # looser than `hits`: a cleared session's row keeps its old short id
    return any(x == ident or PREFIX.fullmatch(ident) and x.startswith(ident) or PREFIX.fullmatch(x) and ident.startswith(x)
               for x in (row['session'], row['id']) if x)


def is_id(ident):
    # a launcher may have printed any word
    return bool(FULL.fullmatch(str(ident or '')) or PREFIX.fullmatch(str(ident or '')))


def may_act(rows, ident):
    if rows is None or not is_id(ident):
        return 'unsure', 'the session list was not read' if rows is None else 'no session id was recorded for its worker'
    ids = {r['session'] for r in rows if named(r, ident)}
    found = [r for r in rows if r['session'] in ids]
    if any(r['who'] == 'person' for r in found):
        return 'no', OPEN
    if not found:
        # a short word may be a commit's or a build's, so only a full id proves its session gone
        return ('yes', '') if FULL.fullmatch(ident) else ('unsure', 'only a short id was recorded and no listed session has it')
    row = found[0]
    if len(found) > 1:
        return 'unsure', 'its recorded session has several rows in the session list'
    if row['who'] != 'agent' or row['state'] not in (*RUNNING, *ENDED):
        return 'unsure', 'the session list gives its session a kind or a state not known here'
    if not (row['session'].startswith(ident) or ident.startswith(row['session'])):
        return 'unsure', 'its session was cleared and goes on under another id'
    if row['process'] and row['state'] in ENDED and row['state'] != 'done':
        return 'unsure', 'its session is listed as ended while its process runs'
    return 'yes', ''


def log(ident, runtime='claude'):
    if runtime != 'claude':
        return None, f'the runtime {shown(runtime, 40)!r} has no session log'
    out, why = call('logs', str(ident))
    return out, why


def stop(ident, runtime='claude'):
    if runtime != 'claude':
        return False, f'the runtime {shown(runtime, 40)!r} cannot stop a session'
    out, why = call('stop', str(ident))
    return out is not None, why
