#!/usr/bin/env python3
"""Says that a newer version is out. Run by itself, it asks the public repository once and keeps the answer."""
import fcntl
import json
import os
import re
import shlex
import signal
import sys
import tempfile
import time
from pathlib import Path

import approval
import common
from untrusted import shown

DAY, SKEW = 24 * 3600, 60
ASK_LIMIT = 60
MOST_RELEASES = 200
COMMIT = re.compile('[0-9a-f]{40}')
SAID = {True: 'yes', False: 'no', None: "can't tell"}


def said_in(cfg):
    return str(cfg['version_notice'] or '').strip().lower() if 'version_notice' in cfg else None


def on(cfg):
    return said_in(cfg) == 'on'


def wanted(ws):
    # a person may silence their own copy, and only the team switches it on
    return on(approval.approved_config(ws)) and said_in(common.config(ws)) in ('on', None)


def may_ask(ws):
    import telemetry
    return not telemetry.switched_off(ws)


def folder():
    return common.config_dir() / 'version-notice'


def first_today(name):
    try:
        with common.log_file(folder() / name) as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            was = os.fstat(fh.fileno())
            # a time far ahead is from a clock that was set back since
            if was.st_size and -SKEW <= time.time() - was.st_mtime < DAY:
                return False
            if not was.st_size:
                fh.write(b'\n')
            os.utime(fh.fileno())
            return True
    except OSError:
        return False


def form(at, newest, commit, told, tags):
    import upgrade
    rows = [{'version': upgrade.dotted(v), **row, 'before': row['before'] and upgrade.dotted(row['before'])} for v, row in sorted(told.items(), reverse=True) if v <= newest]
    out = [upgrade.dotted(v) for v in sorted(tags, reverse=True) if v <= newest]
    return json.dumps({'at': at, 'newest': upgrade.dotted(newest), 'commit': commit, 'tags': out[:MOST_RELEASES], 'releases': rows[:MOST_RELEASES]})


def answer():
    text = common.read_record(folder() / 'answer')
    if text is None:
        return None
    import upgrade
    try:
        held = json.loads(text)
        at, newest, commit, told = held['at'], upgrade.numbers(held['newest']), held['commit'], upgrade.answers(json.dumps(held['releases']))
        tags = {upgrade.numbers(tag) for tag in held['tags']}
        # whatever this program would not have written itself makes the whole file no answer
        own = type(at) is int and newest in tags and COMMIT.fullmatch(commit) and form(at, newest, commit, told, tags) == text
        return (newest, commit, told, tags) if own else None
    except (ValueError, TypeError, KeyError, RecursionError):
        return None


def line(ws):
    held = answer()
    if not held:
        return None
    import upgrade
    running, (newest, _, told, tags) = upgrade.numbers(common.core_version()), held
    if not running or newest <= running:
        return None
    cut_short = len(tags) >= MOST_RELEASES and running < min(tags)
    whole = not cut_short and all(tag in told for tag in tags if tag > running)
    # only a no needs every release: a yes on record stays true whatever is missing
    security, person, reload = (None if said is False and not whole else said
                                for said in (upgrade.between(told, each, running, newest) for each in upgrade.ANSWERS))
    return (f'Trampo: version {upgrade.dotted(newest)} is out, and {upgrade.dotted(running)} runs here. It fixes a security problem: {SAID[security]}. '
            f'A person has something to do: {SAID[person]}. Open sessions have to reload: {SAID[reload]}'
            f"{', but after an update of an installed plugin they do' if reload is False else ''}. How to update: "
            f"{upgrade.ROOT / 'docs/wiki/Adopting-it.md'}, or `python3 -B {shlex.quote(str(common.HERE / 'upgrade.py'))} {shlex.quote(str(ws))} --to newest`.")


def due_line(ws):
    said = line(ws)
    return said if said and first_today(f'said-{common.binding_name(common.checkout_of(ws))}') else None


def health(ws):
    import window
    if not (Path(ws) / 'workspace.yaml').is_file() or not window.of_a_person(ws, {'session_id': common.runtime_session_id() or 'terminal'}):
        return None
    said = [said_in(common.config(ws)), said_in(approval.approved_config(ws))]
    odd = [value for value in said if value not in ('on', 'off', None)]
    if odd:
        return f'version_notice takes on or off, and workspace.yaml says {shown(repr(odd[0]), 40)}, so it is off.'
    if wanted(ws):
        return line(ws)
    if 'off' in said:
        return None
    return ('version_notice is off, so nothing here tells of a newer version of Trampo. To switch it on, an approver approves the line '
            '`version_notice: on` in workspace.yaml. Git then asks the public repository of Trampo at most once a day, and nothing about the team goes out.')


def ask():
    import upgrade
    signs = {signal.SIGTERM: lambda *_: sys.exit(1), signal.SIGHUP: lambda *_: sys.exit(1), signal.SIGALRM: upgrade.stop}
    with tempfile.TemporaryDirectory(prefix='trampo-') as top:
        for sign, act in signs.items():
            signal.signal(sign, act)
        signal.alarm(ASK_LIMIT)
        try:
            upgrade.far(top, upgrade.ASK_SECONDS, 'init', '-q', '--template=')
            address = upgrade.source()
            found = upgrade.tagged(top, address)
            newest = max(found, default=None)
            commit, held = found.get(newest), answer()
            told = held[2] if held and held[:2] == (newest, commit) else {}
            if newest and not told:
                told = read(top, address, newest, commit)
        finally:
            for sign in signs:
                signal.signal(sign, signal.SIG_IGN)
    if newest:
        common.write_record(folder() / 'answer', form(int(time.time()), newest, commit, told, found))


def read(top, address, version, commit):
    import upgrade
    try:
        upgrade.fetch_tag(top, address, version, commit)
        return upgrade.answers(upgrade.far(top, upgrade.ASK_SECONDS, 'cat-file', 'blob', f'{commit}:core/releases.json'))
    except upgrade.CannotTell:
        return {}


if __name__ == '__main__':
    ask()
