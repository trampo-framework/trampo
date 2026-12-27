#!/usr/bin/env python3
"""Every session of a workspace with an open ledger on this machine, in one list. It only reads.

  sessions.py --ws W [--days N]     what each session does, needs next and waits on, whether it is open, parked, closed or cannot be told,
                                    an item with two sessions, and the line a person types to open a closed session again.
                                    One that is not open and last moved more than N days ago (14) is only counted
"""
import argparse
import os
import re
import shlex
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'core' / 'scripts'))
import approval  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import run  # noqa: E402
import runtime  # noqa: E402
from untrusted import DATA, held_text, shown, walked  # noqa: E402

# links stay as they are, so the printed line goes on working after the plugin folder's link is switched
PLUGIN = Path(os.path.abspath(__file__)).parents[3]
STATE, POINTER = ('.trampo', 'state'), 'active-sid.'
WORKERS = (*STATE, 'proof', 'workers')
TOLD = re.compile('"(?:start|end|block|clear)"')
PART_CHARS, PARTS, HELD_CHARS = 160, 8, 2000
NEXT = re.compile(r'(?ms)^## Next[ \t]*\n(.*?)(?=^## |\Z)')


def names_in(ws, parts):
    try:
        fd = walked(ws, parts)
    except OSError as e:
        return [] if isinstance(e, FileNotFoundError) else None
    try:
        return sorted(n for n in os.listdir(fd) if not n.startswith('.'))
    finally:
        os.close(fd)


def ledgers(ws):
    # most lines of a long ledger are touches, so only the lines that can matter here are parsed
    out, skipped, seen = {}, 0, set()
    for f in common.ledger_files(ws):
        text = common.ledger_text(ws, f)
        if isinstance(text, common.SkippedFile):
            skipped += 1
            continue
        lines = text.splitlines()
        for line in [*(l for l in lines[:-1] if TOLD.search(l)), *lines[-1:]]:
            e = common.ledger_event(line)
            if e and (not e.get('event_id') or e['event_id'] not in seen):
                seen.add(e.get('event_id'))
                out.setdefault(e['sid'], []).append(e)
    for events in out.values():
        events.sort(key=lambda e: (e.get('ts', ''), e.get('ns', 0)))
    return out, skipped


def asks(events):
    left = []
    for e in events:
        if e.get('ev') == 'block':
            left.append(e)
        elif e.get('ev') == 'clear':
            left = [b for b in left if e.get('note') and b.get('note') != e['note']]
    return [f"{e.get('note') or e.get('cause')}, since {str(e.get('ts'))[:10]}" for e in left]


def ago(at):
    minutes = max(0, int((time.time() - at) // 60))
    if minutes < 60:
        return f'{minutes} min ago'
    return f'{minutes // 60} h {minutes % 60} min ago' if minutes < 48 * 60 else f'{minutes // 1440} days ago'


def told(label, parts):
    more = f'; and {len(parts) - PARTS} more' if len(parts) > PARTS else ''
    return f'  {label}: ' + ('; '.join(shown(p[:HELD_CHARS], PART_CHARS) for p in parts[:PARTS]) + more or 'nothing recorded')


class Records(run.Run):
    def __init__(self, ws, name):
        super().__init__(ws, name)
        # `Run.text` follows a link, and a worker can put one here
        self.held = {n: held_text(ws, ('sessions', name, f'{n}.md')) for n in self.files}
        rows, phases, blockers = self.ledger(), self.phases(), self.blockers()
        self.ledger, self.phases, self.blockers = (lambda: rows), (lambda: phases), (lambda: blockers)

    def text(self, name):
        return self.held[name][0] or ''


class Look:
    def __init__(self, ws):
        self.ws, (self.rows, self.why), self.running = ws, runtime.listing(), {}
        items = names_in(ws, WORKERS)
        marks = {item: names_in(ws, (*WORKERS, item)) for item in items or ()}
        self.unsure = items is None or None in marks.values() or bool(common.unread_bindings())
        self.marks = {session: item for item, names in marks.items() for session in names or ()}
        self.bound = {str(b.get('item')): str(b.get('run')) for b in common.bindings() if os.path.realpath(str(b.get('workspace'))) == ws}
        for r in self.rows or ():
            folder = os.path.realpath(r['cwd'] or '/').removeprefix(f'{ws}/sessions/')
            item = self.marks.get(r['session']) or (not folder.startswith('/') and folder.split('/')[0])
            if r['process'] and item:
                self.running.setdefault(item, []).append(r)

    def transcript(self, session):
        pin = common.read_record(common.config_dir() / 'pinned' / session) if runtime.FULL.fullmatch(session) else None
        folder, name = os.path.split((pin or '').strip())
        return Path(os.path.realpath(folder)) / name if name else None

    def state(self, session):
        rows, f = [r for r in self.rows or () if runtime.named(r, session)], self.transcript(session)
        if any(r['process'] and r['session'] == session for r in rows):
            return 'open', ''
        if not f:
            why = 'this machine has no transcript on record for it' if runtime.FULL.fullmatch(session) else 'its session id is not a full one'
        elif approval.transcripts_dirs()[0] not in f.parents:
            why = 'it ran under another runtime folder'
        else:
            why = any(r['session'] != session or r['state'] not in runtime.ENDED for r in rows) and 'the session list does not say that it ended'
        why = self.why if self.rows is None else why
        return ('unsure', why) if why else ('closed', '')

    def reopen(self, session):
        f, why = self.transcript(session), ''
        if self.unsure:
            why = 'the records of dispatched workers cannot be read'
        elif f.parent != approval.project_dirs(self.ws)[0]:
            why = 'it was not started in this workspace folder'
        elif f.name != f'{session}.jsonl':
            why = 'its transcript goes by another name'
        elif f.is_symlink() or not f.is_file():
            why = 'its transcript is not there'
        elif any(r['session'] == session and r['kind'] != 'interactive' for r in self.rows):
            why = 'it was started in the background, with settings that a typed line would leave out'
        elif not f'{self.ws}{PLUGIN}'.isprintable():
            why = 'a folder on the way has a name that cannot be printed'
        line = f"( {shlex.join(['cd', self.ws])} && {shlex.join(['claude', '--resume', session, '--plugin-dir', str(PLUGIN)])} )"
        return f'  no line to open it: {why}' if why else f'  a person opens it again: {line}'

    def moved(self, session, events):
        try:
            return self.transcript(session).lstat().st_mtime
        except (AttributeError, OSError):
            return run.seconds(events[-1].get('ts'))


def run_lines(look, records, waiting):
    phases, now, then, notes = records.phases(), [], [], []
    reasons = {item: why for _, item, _, _, why in records.moves()}
    for item, cells in records.ledger().items():
        phase, rows = phases.get(item, 'Open'), look.running.get(item, [])
        if phase == 'parked':
            waiting.append(f'{item} parked: {reasons[item]}')
        elif phase not in run.CLOSED and (phase != 'Open' or rows):
            now.append(f'{item} {phase}' + (' (its worker still runs)' if rows else ''))
        elif phase == 'Open' and not records.waiting_on(item):
            then.append(f'{item} could start')
        then += [f"{item}: {cells['next']}"] if cells['next'] and phase not in run.CLOSED else []
        typed = ', one at a terminal, where its sandbox may be missing' if any(r['kind'] != 'background' for r in rows) else ''
        if typed or len(rows) > 1:
            notes.append(f"  {shown(item, 60)}: sessions running for this item: {len(rows)}{typed}. Its controller settles it")
    waiting += [f"blocker {b['id']}: {b['missing']} ({b['items']}; owner {b['owner']}), since {b['status'][5:15]}"
                for b in records.blockers() if b.get('status', '').startswith('open')]
    odd = '; '.join(f'{n}.md {why}' for n, (_, why) in records.held.items() if why not in (None, 'not there'))
    return [*([f'  its records cannot be read: {shown(odd)}'] if odd else []), told('now', now), told('next', then), told('waits on', waiting), *notes]


def record_lines(ws, kind, subject, waiting):
    parts = ('incidents', subject, 'README.md') if kind == 'triage' else ('sessions', subject, 'session.md')
    text, why = held_text(ws, parts) if event.SUBJECT.fullmatch(subject) else (None, 'has no folder name')
    found = NEXT.search(text or '')
    words = found[1].strip()[:HELD_CHARS] if found else ''
    if why not in (None, 'not there'):
        then = f'  next: its record cannot be read ({shown(why)})'
    elif not words or re.fullmatch(r'<[^>]*>', words):
        then = told('next', [])
    else:
        then = f"  next, in a record saved {datetime.fromtimestamp(os.lstat(Path(ws, *parts)).st_mtime, timezone.utc):%Y-%m-%d}: {shown(words)}"
    return [then, told('waits on', waiting)]


def report(ws, days):
    look, (books, skipped), filed, shared = Look(ws), ledgers(ws), {}, common.storage_of(ws) == 'files'
    for name in names_in(ws, STATE) or ():
        sid = (held_text(ws, (*STATE, name), 4096)[0] or '').split() if name.startswith(POINTER) else ()
        # a shared folder carries the state of every machine, and only a pin says that a session ran on this one
        if sid and (not shared or look.transcript(name.removeprefix(POINTER))):
            filed.setdefault(sid[0], []).append(name.removeprefix(POINTER))
    blocks, workers, known, elsewhere, closed = [], [], {common.runtime_session_id(), *look.marks}, 0, 0
    for sid, events in books.items():
        start = next((e for e in events if e.get('ev') == 'start'), None)
        if not start or any(e.get('ev') == 'end' for e in events):
            continue
        subject, kind, waiting = str(start.get('subject') or sid), str(common.ledger_kind(events)), asks(events)
        own = str(start.get('bound') or (subject if subject in look.bound else ''))
        ways = [(look.marks.get(s) or own, s, look.state(s), look.moved(s, events)) for s in filed.get(sid, ())]
        known.update(filed.get(sid, ()))
        # a worker can file under its controller's ledger, and must not stand for it
        item, session, (state, why), moved = max(ways, key=lambda w: (not w[0], w[2][0] == 'open', w[3]), default=('', '', ('', ''), 0))
        if not ways or state != 'open' and moved < time.time() - days * 86400:
            elsewhere += 1
            continue
        word = {'open': 'open', 'unsure': f'cannot tell whether it is open ({shown(why, 200)})'}.get(state) or (
            'parked' if waiting else 'closed' if item else 'CLOSED without an end')
        if not item:
            closed += word.startswith('CLOSED')
            blocks.append((kind != 'run', -moved, subject, kind, word, waiting, [look.reopen(session)] if state == 'closed' else []))
        elif state != 'open' or waiting:
            workers.append((item, f"{shown(item, 60)}: its worker is {word}, last moved {ago(moved)}, no line to open it: its controller brings it back"
                            + (f". It waits on: {shown('; '.join(waiting), PART_CHARS)}" if waiting else '')))
    out = [f'{len(blocks)} on this machine, {closed} closed without an end. Text from records is {DATA}']
    for _, moved, subject, kind, word, waiting, line in sorted(blocks, key=lambda b: b[:3]):
        mine = []
        if kind == 'run' and event.SUBJECT.fullmatch(subject) and subject[0] not in '_-':
            records = Records(ws, subject)
            body = run_lines(look, records, waiting)
            mine = [w for w in workers if look.bound.get(w[0], subject if w[0] in records.ledger() else '') == subject]
        else:
            body = record_lines(ws, kind, subject, waiting)
        workers = [w for w in workers if w not in mine]
        out.append('\n'.join([f'{shown(subject, 60)} ({shown(kind, 20)}): {word}, last moved {ago(-moved)}', *body, *(f'  {w[1]}' for w in mine), *line]))
    alone = [r['session'][:8] for r in look.rows or () if r['process'] and os.path.realpath(r['cwd'] or '/') == ws and r['session'] not in known]
    end = [f"run {shown(look.bound.get(item, 'not found'), 60)}, {text}" for item, text in workers]
    end += [f"open in this folder with no open record: {shown(', '.join(alone))}"] if alone else []
    end += [f'open records last used on another machine, by a session not known here, or more than {days} days ago: {elsewhere}'] if elsewhere else []
    end += [f'ledgers that could not be read, so a session may be missing here: {skipped}'] if skipped else []
    return '\n\n'.join(['sessions: ' + out[0], *out[1:], *(['\n'.join(end)] if end else [])])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ws', default='.')
    p.add_argument('--days', type=int, default=14)
    a = p.parse_args(argv)
    ws = os.path.realpath(a.ws)
    if not os.path.isfile(os.path.join(ws, 'workspace.yaml')):
        print(f'no workspace.yaml in {shown(ws)}: run this from the workspace folder')
        return 2
    print(report(ws, a.days))
    return 0


if __name__ == '__main__':
    sys.exit(main())
