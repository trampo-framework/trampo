#!/usr/bin/env python3
"""Reserve the next id of a numbered register, so two sessions never take one.

  ids.py reserve <prefix> '<title>' [--ws <workspace>]    prints the id, for example issue-7

An id is reserved by pushing a line to memory/ids.md on the team branch before the entry is written: the id, the time in
UTC, who took it and a title. An id is taken when that file or any entry of the register holds it. Taking the highest id
of the local file races when two sessions work at once, and two sessions that each renumbered after a clash clashed again.
Only a lost race is retried; any other refusal is said once. A workspace with no team branch to push to reserves with an
exclusive file create under memory/reservations/, so two copies of one folder cannot take one id either.
"""
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import common
import mask
import records_check

ATTEMPTS = 5
FOLDER = 'memory/reservations'
HEADER = '# Id reservations\n# One line each, added by ids.py reserve and never by hand: id, UTC time, who, title.\n\n'
PREFIX = re.compile(r'[a-z][a-z0-9]*')


class Refused(Exception):
    pass


def git(ws, *args, input=None, env=None):
    r = subprocess.run([*common.GIT, '-C', str(ws), *args], input=input, capture_output=True, text=True, timeout=120,
                       env={**os.environ, **(env or {})})
    if r.returncode != 0:
        raise Refused(f'git {args[0]} failed: {(r.stderr or r.stdout).strip()[-300:]}')
    return r.stdout.strip()


def plain(label, text):
    if re.search(r'[\x00-\x1f\x7f]', text):
        raise Refused(f'the {label} holds a control character, and a reservation line is one line of plain text')
    if '|' in text:
        raise Refused(f'the {label} holds the separator "|", which keeps the reservation file readable')
    if not text.strip():
        raise Refused(f'a reservation needs a {label}')


KINDS = {'<secret>': 'a key or another secret', '<email>': 'an email address', '<phone>': 'a phone number', '<address>': 'a street address',
         '<repo>': 'a repository address', '<url>': 'a web address', '<path>': 'a path'}

# a longer number can be a person's: a phone or an insurance number behind a few capitals
ID_DIGITS = 6


def found(title):
    """What the mask takes out of the title, by kind. Only a short item id is named, and only when no other rule took one out."""
    masked = mask.mask(title)
    kinds = [said for mark, said in KINDS.items() if masked.count(mark) > title.count(mark)]
    named = [m.group(0) for m in mask.KEY.finditer(title) if m.group(1) not in mask.NOT_KEYS]
    taken = masked.count('<key>') - title.count('<key>')
    if taken > 0:
        short = [i for i in dict.fromkeys(named) if taken == len(named) and len(i.split('-')[1]) <= ID_DIGITS]
        kinds.append('an item id' + (f" ({', '.join(short)})" if short else ''))
    return ', '.join(kinds) or 'personal data'


def check(prefix, title, who):
    if not PREFIX.fullmatch(prefix):
        raise Refused(f'the prefix {prefix[:20]!r} is a lower-case word of letters and digits, such as issue')
    plain('title', title)
    plain('name', who)
    if mask.mask(title) != title:
        raise Refused(f'the title holds {found(title)}: say what failed, not who or where')


def taken_numbers(ws, prefix):
    """The numbers of this prefix taken in this copy of the workspace."""
    ws = Path(ws)
    out = set()
    f = ws / records_check.RESERVATIONS
    register = ws / records_check.REGISTERS.get(prefix, '')
    out |= records_check.taken(prefix, f.read_text(encoding='utf-8') if f.is_file() else '',
                               register.read_text(encoding='utf-8') if register.is_file() and prefix in records_check.REGISTERS else '')
    for p in (ws / FOLDER).glob(f'{prefix}-*.txt'):
        m = re.fullmatch(rf'{prefix}-(\d+)\.txt', p.name)
        if m:
            out.add(int(m.group(1)))
    return out


def line(prefix, n, who, title, now):
    return f'{prefix}-{n} | {now:%Y-%m-%dT%H:%M:%SZ} | {who} | {title}\n'


def has_remote(ws):
    return common.storage_of(ws) != 'files' and common.git(ws, 'remote', 'get-url', 'origin')[0]


def fetch(ws, branch):
    """The tip of the team branch as the remote holds it now, or None when the remote has no such branch yet."""
    r = subprocess.run([*common.GIT, '-C', str(ws), 'fetch', '-q', 'origin', f'+refs/heads/{branch}:refs/remotes/origin/{branch}'],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        if "couldn't find remote ref" in r.stderr:
            return None
        raise Refused(f'the team branch could not be read: {r.stderr.strip()[-300:]}')
    return git(ws, 'rev-parse', f'refs/remotes/origin/{branch}')


def push(ws, commit, branch):
    r = subprocess.run([*common.GIT, '-C', str(ws), 'push', '-q', 'origin', f'{commit}:refs/heads/{branch}'],
                       capture_output=True, text=True, timeout=120)
    return r.returncode == 0, r.stderr.strip()


def moved(ws, base, branch):
    try:
        return fetch(ws, branch) != base
    except Refused:
        return False


def show(ws, commit, rel):
    r = subprocess.run([*common.GIT, '-C', str(ws), 'show', f'{commit}:{rel}'], capture_output=True, text=True, timeout=60)
    return r.stdout if r.returncode == 0 else ''


def commit_on(ws, base, text, message, who):
    """A commit on the team branch's tip that adds the reservation, made without touching the checkout, its index or its branch."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {'GIT_INDEX_FILE': str(Path(tmp) / 'index')}
        git(ws, 'read-tree', base, env=env)
        blob = git(ws, 'hash-object', '-w', '--stdin', input=text)
        git(ws, 'update-index', '--add', '--cacheinfo', f'100644,{blob},{records_check.RESERVATIONS}', env=env)
        tree = git(ws, 'write-tree', env=env)
    email = common.git(ws, 'config', 'user.email')[1] or 'reservations@localhost'
    return git(ws, '-c', f'user.name={who}', '-c', f'user.email={email}', 'commit-tree', tree, '-p', base, '-m', message)


def on_branch(ws, prefix, title, who, now):
    branch = common.branch_of(ws)
    for _ in range(ATTEMPTS):
        base = fetch(ws, branch)
        if base is None:
            return None
        text = show(ws, base, records_check.RESERVATIONS)
        register = show(ws, base, records_check.REGISTERS[prefix]) if prefix in records_check.REGISTERS else ''
        n = max(records_check.taken(prefix, text, register) | taken_numbers(ws, prefix), default=0) + 1
        body = (text or HEADER)
        commit = commit_on(ws, base, body + ('' if body.endswith('\n') else '\n') + line(prefix, n, who, title, now),
                           f'ids: reserve {prefix}-{n}', who)
        ok, why = push(ws, commit, branch)
        if ok:
            return f'{prefix}-{n}'
        if not moved(ws, base, branch):
            raise Refused(f'the team branch refused the reservation of {prefix}-{n}, and it is not retried: {why[-400:]}')
    raise Refused(f'the reservation lost the race {ATTEMPTS} times in a row: try again')


def in_folder(ws, prefix, title, who, now):
    folder = Path(ws) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    for _ in range(50):
        n = max(taken_numbers(ws, prefix), default=0) + 1
        try:
            fd = os.open(folder / f'{prefix}-{n}.txt', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(line(prefix, n, who, title, now))
        return f'{prefix}-{n}'
    raise Refused('the reservation folder kept filling under it: try again')


def reserve(ws, prefix, title, who=None, now=None):
    """The id, reserved: on the team branch when the workspace has one, else in the shared folder."""
    ws, now = Path(ws), now or datetime.now(timezone.utc)
    who = (who or common.identity(ws) or 'unknown').strip()
    check(prefix, title, who)
    got = on_branch(ws, prefix, title, who, now) if has_remote(ws) else None
    return got or in_folder(ws, prefix, title, who, now)


def main(argv):
    ws = None
    if '--ws' in argv:
        i = argv.index('--ws')
        ws, argv = Path(argv[i + 1]), argv[:i] + argv[i + 2:]
    if len(argv) != 3 or argv[0] != 'reserve':
        print(__doc__)
        return 2
    try:
        ws = ws or common.find_workspace(Path.cwd())
        if ws is None:
            raise Refused('no workspace here: run it inside one, or name it with --ws <workspace>')
        print(reserve(ws, argv[1], argv[2]))
    except Refused as e:
        print(f'not reserved: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
