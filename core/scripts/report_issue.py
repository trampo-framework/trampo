#!/usr/bin/env python3
"""Write up a problem as a masked, ready-to-file issue. Local only: nothing is sent.

  report_issue.py WORKSPACE --note TEXT [--step TEXT] [--error TEXT | --error -]

Writes reports/issue-<date>.md in the workspace. `--error -` reads the error text from standard input.
"""
import argparse
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import common
import doctor
import event
from mask import mask
from untrusted import shown

NONE_ON_RECORD = 'No failed step on record.'
NOTE_CHARS, ERROR_CHARS = 500, 4000


def fenced(text):
    ticks = '`' * max(3, max((len(m) for m in re.findall(r'`+', text)), default=0) + 1)
    return f'{ticks}\n{text}\n{ticks}'


def clip(text, limit):
    text = ''.join(c if c.isprintable() or c in '\n\t' else ' ' for c in str(text))
    return text if len(text) <= limit else text[:limit] + ' [cut]'


def failed_steps(ws, step, fails):
    steps = [shown(step, NOTE_CHARS)] if step else []
    if fails:
        steps.append('The health check fails (the doctor output is below).')
    for q in event.waiting(ws):
        steps.append(f"A session has been waiting on a person for {q['days']} days: {q['cause']}"
                     f"{', ' + q['ask'] if q['ask'] else ''}{', ' + shown(q['note'], 140) if q['note'] else ''}")
    return steps


def build(ws, note, step=None, error=None):
    note, step, error = (mask(v, ws) if v else v for v in (note, step, error))
    fails, warns = doctor.check(ws)
    diagnosis = '\n'.join([*(f'WARN  {w}' for w in warns), *(f'FAIL  {f}' for f in fails),
                           f'{len(fails)} failures, {len(warns)} warnings'])
    steps = failed_steps(ws, step, fails)
    sections = [
        ('Trampo version', common.core_version()),
        ('Platform', f'{platform.system()} {platform.release()} {platform.machine()}, Python {platform.python_version()}'),
        ('What I was doing', shown(note, NOTE_CHARS) or 'Not said.'),
        ('Step that failed', '\n'.join(f'- {s}' for s in steps) or NONE_ON_RECORD),
        ('Error text', fenced(clip(error, ERROR_CHARS)) if error else 'None given.'),
        ('Doctor output', fenced(clip(diagnosis, ERROR_CHARS))),
    ]
    body = '\n\n'.join(f'## {h}\n\n{t}' for h, t in sections)
    return mask(f'# Problem report\n\nWritten by `report-issue`. Names, paths, addresses and secrets are masked; read it '
                f'before you post it.\n\n{body}\n', ws)


def write(ws, note, step=None, error=None):
    ws = Path(ws)
    why = common.path_problem(ws, 'reports')
    if why:
        raise SystemExit(why)
    text = build(ws, note, step, error)
    folder = ws / 'reports'
    folder.mkdir(exist_ok=True)
    day = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    for n in range(1, 100):
        path = folder / (f'issue-{day}.md' if n == 1 else f'issue-{day}-{n}.md')
        try:
            with path.open('x', encoding='utf-8') as fh:
                fh.write(text)
            return path
        except FileExistsError:
            continue
    raise SystemExit('reports/ already holds 99 issue files for today: read and remove some')


def main(argv):
    ap = argparse.ArgumentParser(prog='report_issue.py', description=__doc__.split('\n\n')[0], allow_abbrev=False)
    ap.add_argument('ws')
    ap.add_argument('--note', required=True)
    ap.add_argument('--step')
    ap.add_argument('--error')
    a = ap.parse_args(argv)
    if not Path(a.ws).is_dir():
        sys.exit(f'{a.ws} is not a folder')
    error = sys.stdin.read() if a.error == '-' else a.error
    print(f'{write(a.ws, a.note, a.step, error)}\nRead it before you post it. Nothing has been sent.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
