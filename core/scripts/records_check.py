#!/usr/bin/env python3
"""The records check: what a push to the team branch may add to the id reservations, the numbered registers and the triage
records. Standalone on purpose: the pre-push hook runs the copy the team branch holds, so a fix to it reaches a checkout it
is refusing, and it takes no import from this folder.

  records_check.py <workspace> <old> <new>   one refusal per line on stdout and exit 3; exit 0 when the push is in order

It judges the lines the push adds, on the tree the push lands on, never the file as a whole.
"""
import re
import subprocess
import sys

REFUSED = 3
SHARED = '.trampo/records_check.py'
RESERVATIONS = 'memory/ids.md'
REGISTERS = {'issue': 'memory/shared/known-issues.md'}
INDEX = 'incidents/index.md'
DECISIONS = 'incidents/decisions.md'
PADDING = re.compile(r' {10,}')
CONTROL = re.compile(r'[\x00-\x1f\x7f]')
SHAPE = 'issue-<number> | <UTC time YYYY-MM-DDTHH:MM:SSZ> | <who> | <title>'
RESERVATION = re.compile(r'([a-z][a-z0-9]*)-(\d+) \| (\d{4}-\d\d-\d\dT[0-2]\d:[0-5]\d:[0-5]\dZ) \| ([^|\x00-\x1f\x7f]+?) \| ([^|\x00-\x1f\x7f]+)')
HEADING = re.compile(r'^## ([a-z][a-z0-9]*)-(\d+):', re.M)
DATED = re.compile(r'\|\s*(\d{4}-\d\d-\d\d)')
TIMED = re.compile(r'\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\dZ')
GIT = ('git', '--no-optional-locks', '--no-replace-objects', '-c', 'core.fsmonitor=false', '-c', 'diff.autoRefreshIndex=false')


class Unreadable(Exception):
    pass


def git(ws, *args):
    r = subprocess.run([*GIT, '-C', str(ws), *args], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise Unreadable(r.stderr.strip()[:200] or f'git {args[0]} failed')
    return r.stdout


def at(ws, commit, rel):
    r = subprocess.run([*GIT, '-C', str(ws), 'show', f'{commit}:{rel}'], capture_output=True, text=True, timeout=60)
    return r.stdout if r.returncode == 0 else ''


def added(ws, old, new, rel):
    out = git(ws, 'diff', '--no-color', '--no-ext-diff', '--no-textconv', '--unified=0', old, new, '--', rel)
    if re.search(r'(?m)^Binary files |^GIT binary patch', out):
        raise Unreadable('git holds it as a binary file')
    return [l[1:] for l in out.splitlines() if l.startswith('+') and not l.startswith('+++')]


def taken(prefix, reservations, register=''):
    out = {int(m.group(1)) for m in re.finditer(rf'(?m)^{re.escape(prefix)}-(\d+) \|', reservations)}
    return out | {int(n) for p, n in HEADING.findall(register) if p == prefix}


def reservation_problems(lines, held, rel=RESERVATIONS):
    out, seen = [], set()
    for text in lines:
        if not text.strip() or text.startswith('#'):
            continue
        shown = CONTROL.sub('?', text.rstrip())[:60]
        m = None if CONTROL.search(text) else RESERVATION.fullmatch(text.rstrip())
        if not m:
            what = 'holds the separator "|" or a control character in its title or name' if CONTROL.search(text) or text.count('|') > 3 \
                else f'is not a reservation line: {SHAPE}'
            out.append(f'{rel}: "{shown}" {what}')
            continue
        key = (m.group(1), int(m.group(2)))
        name = f'{m.group(1)}-{m.group(2)}'
        if m.group(2)[0] == '0' and len(m.group(2)) > 1:
            out.append(f'{rel}: {name} has a leading zero: an id is a plain number')
        elif key in held or key in seen:
            out.append(f'{rel}: {name} is reserved twice: an id is taken once, and ids.py reserve {m.group(1)} \'<title>\' gives the next free one')
        seen.add(key)
    return out


def entry_problems(lines, reserved, register_text, rel):
    out, flagged = [], set()
    for text in lines:
        m = HEADING.match(text)
        if not m:
            continue
        prefix, number = m.groups()
        name = f'{prefix}-{number}'
        if name in flagged:
            continue
        flagged.add(name)
        if number[0] == '0' and len(number) > 1:
            out.append(f'{rel}: {name} has a leading zero: an id is a plain number')
        elif int(number) not in reserved.get(prefix, set()):
            out.append(f'{rel}: {name} has no reservation: take an id with ids.py reserve {prefix} \'<title>\' before writing the entry')
        elif sum(1 for p, n in HEADING.findall(register_text) if (p, int(n)) == (prefix, int(number))) > 1:
            out.append(f'{rel}: {name} opens a second entry: an id has one entry, and a repeat is a sighting under the first')
    return out


def row_problems(lines, text, rel, timed):
    out = []
    held, said = [l.rstrip() for l in text.splitlines()], set()
    for row in (l.rstrip() for l in lines):
        if PADDING.search(row):
            out.append(f'{rel}: an added line holds a run of 10 or more spaces, which means a formatter re-aligned the table: '
                       'keep each row as it was written, because a re-aligned table makes every row a changed line')
            continue
        m = DATED.match(row)
        if not m:
            continue
        if held.count(row) > 1 and row not in said:
            said.add(row)
            out.append(f'{rel}: an added row repeats a row already in the file ("{row[:60]}"): one triage is one row, so a second commit of it is refused')
        cell = row.split('|')[1].strip() if row.count('|') > 1 else ''
        if timed and not TIMED.fullmatch(cell):
            out.append(f'{rel}: an added dated row carries no time in its date cell ("{cell[:30]}"): write it as YYYY-MM-DDTHH:MMZ in UTC, '
                       'which is also what tells two triages on one day apart')
    return out


def problems(ws, old, new):
    out = []
    try:
        reservations = at(ws, new, RESERVATIONS)
        held = {(p, int(n)) for p, n in re.findall(r'(?m)^([a-z][a-z0-9]*)-(\d+) \|', at(ws, old, RESERVATIONS))}
        out += reservation_problems(added(ws, old, new, RESERVATIONS), held)
        reserved = {}
        for p, n in re.findall(r'(?m)^([a-z][a-z0-9]*)-(\d+) \|', reservations):
            reserved.setdefault(p, set()).add(int(n))
        for rel in REGISTERS.values():
            out += entry_problems(added(ws, old, new, rel), reserved, at(ws, new, rel), rel)
        for rel, timed in ((INDEX, True), (DECISIONS, False)):
            out += row_problems(added(ws, old, new, rel), at(ws, new, rel), rel, timed)
    except Unreadable as e:
        out.append(f'the diff of this push could not be read ({e}), so the push is refused: a check that cannot tell does not let it through')
    return out


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    found = problems(*argv)
    print('\n'.join(found))
    return REFUSED if found else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
