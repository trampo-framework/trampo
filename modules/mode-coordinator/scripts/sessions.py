#!/usr/bin/env python3
"""Every session of a workspace with an open ledger on this machine, in one list. The lists only read.

  sessions.py --ws W [--days N] [--told RECORD]
                                    what each session does, needs next and waits on, its state, and the line a person types to open a
                                    closed one again. One closed for more than N days (7), or running with no record, is only named
  sessions.py asks --ws W [--told RECORD]
                                    every open ask of every open ledger, oldest first, with an id that stays while the ask is unchanged.
                                    With RECORD it also says whether a watch runs, and the line that starts one
  sessions.py watch --ws W [--seen KEYS]
                                    waits, and ends when a controller's turn ended with a new ask, when its own session is gone, or after 12 hours.
                                    Run it in the background: its end wakes the session. KEYS are those the last list or watch printed
  RECORD, a file in the workspace: what its Log calls told is not in `asks`, and what it calls settled by a file is in neither list
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'core' / 'scripts'))
import approval  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
import run  # noqa: E402
import runtime  # noqa: E402
from event import ask_key as ident, open_asks as asks  # noqa: E402
from untrusted import DATA, held_text, shown, unsafe, walked  # noqa: E402

# links stay as they are, so the printed line goes on working after the plugin folder's link is switched
PLUGIN = Path(os.path.abspath(__file__)).parents[3]
STATE, EVENTS, POINTER = ('.trampo', 'state'), ('telemetry', 'events'), 'active-sid.'
WORKERS = (*STATE, 'proof', 'workers')
TOLD, STAMPED = re.compile('"(?:start|end|block|clear)"'), re.compile(r'-\d{8}T\d{4}x*')
PART_CHARS, PARTS, MOST, SEARCH_SECONDS, CHUNK, OVERLAP = 160, 8, 30, 2, 1 << 20, 256
NEXT, LOG = (re.compile(rf'(?ms)^## {title}[ \t]*\r?\n(.*?)(?=^## |\Z)') for title in ('Next', 'Log'))
ID = r'(?<![\w-])ask-[0-9a-f]{8}(?![\w-])'
SETTLED = re.compile(rf'(?m)^ {{0,3}}(?:[-*+\d.():TZ]+[ \t]+)*`?settled ({ID}(?:(?:, ?(?:and )?| and ){ID})*) by `?([^\s,`\0]+?)`?\.?`?[ \t\r]*(?:,.*)?$')
ASIDE = re.compile(r'(?ms)^[ \t>*+-]*(`{3,}|~{3,}).*?(?:^[ \t]*\1|\Z)|<!--.*?(?:-->|\Z)')
ASK = re.compile(ID)
SIGNS, WATCHING = (*STATE, 'proof', 'asks'), '.watch-'
# `say-` is an ask that no ledger holds, known by its words
SIGN_KEY = re.compile('(?:ask|say)-[0-9a-f]{8}')
POLL_SECONDS, SILENT_SECONDS, WATCH_SECONDS = 5, 30, 12 * 3600
# the runtime writes these keys itself: in a message's own text the quotes would be escaped
TYPED = (b'"origin":{"kind":"human"', b'"origin": {"kind": "human"')
BACKGROUND = (b'"sessionKind":"bg"', b'"sessionKind": "bg"')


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
    out, skipped, odd = {}, 0, []
    for f in common.ledger_files(ws):
        text = common.ledger_text(ws, f)
        if isinstance(text, common.SkippedFile):
            skipped += 1
            continue
        lines = text.splitlines()
        for line in [*(l for l in lines[:-1] if TOLD.search(l)), *lines[-1:]]:
            if e := common.ledger_event(line):
                out.setdefault(e['sid'], []).append(e)
            elif TOLD.search(line):
                odd.append(name(f.stem))
    for events in out.values():
        events.sort(key=lambda e: (e.get('ts', ''), e.get('ns', 0)))
    return out, [*odd, *([f'{skipped} of the ledgers'] if skipped else [])]


def name(value):
    return value if event.SUBJECT.fullmatch(value) else unsafe(value)


def quoted(text, limit=PART_CHARS):
    return '"' + shown(text, limit).replace('"', "'") + '"'


def ask_line(e):
    return f"{quoted(e.get('note') or ' '.join([str(e.get('subtag') or e.get('cause')), *(e.get('refs') or [])]))}, since {name(str(e.get('ts'))[:10])}"


def ago(at):
    minutes = max(0, int((time.time() - at) // 60))
    return (f'{minutes} min ago' if minutes < 60 else f'{minutes // 60} h {minutes % 60} min ago' if minutes < 48 * 60
            else f'{minutes // 1440} days ago')


def cut(parts, most=PARTS, more='more'):
    return [*parts[:most], *([f'and {len(parts) - most} {more}'] if len(parts) > most else [])]


def told(label, parts):
    return f'  {label}: ' + ('; '.join(cut(parts)) or 'nothing recorded')


def waits(asked, rest=()):
    return '  waits on: ' + ('; '.join(cut(asked, MOST, 'more asks') + cut(list(rest))) or 'nothing recorded')


def tag(session):
    return shown(session, 60)[:8] + (' (the one that asks)' if session == common.runtime_session_id() else '')


class Look:
    def __init__(self, ws, listed):
        self.ws, (self.rows, self.why), self.running, self.covered, self.until = ws, listed, {}, set(), None
        self.rows = self.rows and [{**r, 'cwd': os.path.realpath(r['cwd'].replace('\0', '?') or '/')} for r in self.rows]
        items = names_in(ws, WORKERS)
        marks = {item: names_in(ws, (*WORKERS, item)) for item in items or ()}
        self.marks = {session: item for item, names in marks.items() for session in names or ()}
        self.unread = ['the marks of workers'] if items is None or None in marks.values() else []
        shut = os.path.isdir(common.config_dir() / 'bound') and not os.access(common.config_dir() / 'bound', os.R_OK | os.X_OK)
        held = [] if shut else [b for b in common.bindings() if os.path.realpath(str(b.get('workspace'))) == ws]
        self.unread += ['a dispatch record'] if shut or common.unread_bindings() else []
        self.bound = {str(b.get('item')).casefold(): str(b.get('run') or b.get('agent')) for b in held}
        self.agents_items = {str(b.get('item')).casefold() for b in held if b.get('agent')}
        # a file system may ignore case, and a worker writes in the folder of its item
        self.items = {i.casefold() for i in marks} | set(self.bound)
        for r in self.rows or ():
            folder = r['cwd'].removeprefix(f'{ws}/sessions/')
            item = self.marks.get(r['session']) or (not folder.startswith('/') and folder.split('/')[0])
            if r['process'] and item:
                self.running.setdefault(item.casefold(), []).append(r)

    def own(self, kind, subject, start):
        return str(start.get('bound') or (subject if subject.casefold() in (self.items if kind == 'run' else self.bound) else ''))

    def transcript(self, session):
        pin = common.read_record(common.config_dir() / 'pinned' / session) if runtime.FULL.fullmatch(session) else None
        folder, file = os.path.split((pin or '').strip())
        return Path(os.path.realpath(folder)) / file if file else None

    def state(self, session):
        rows, f, full = [r for r in self.rows or () if runtime.named(r, session)], self.transcript(session), runtime.FULL.fullmatch(session)
        if any(r['process'] and r['session'] == session for r in rows):
            return 'open', ''
        why = (self.why if self.rows is None else 'its session id is not a full one' if not full
               else 'this machine has no transcript on record for it' if not f
               else 'it ran under another runtime folder' if approval.transcripts_dirs()[0] not in f.parents
               else 'the session list does not say that it ended' if any(r['session'] != session or r['state'] not in runtime.ENDED for r in rows) else '')
        return ('unsure', why) if why else ('closed', '')

    def searched(self, f, sid):
        words = {'typed': TYPED, 'background': BACKGROUND, 'opened': [f'{w} {sid} '.encode() for w in ('opened', 'resumed', 'open')]}
        found, text = set(), b''
        self.until = self.until or time.monotonic() + SEARCH_SECONDS
        with open(f, 'rb') as held:
            while chunk := held.read(CHUNK):
                if time.monotonic() > self.until:
                    return None
                text = text[-OVERLAP:] + chunk
                found |= {k for k, any_of in words.items() if k not in found and any(w in text for w in any_of)}
        return found

    def refusal(self, session, sid, subject):
        f = self.transcript(session)
        if self.unread:
            return 'the records of dispatched workers cannot be read'
        if f != approval.project_dirs(self.ws)[0] / f'{session}.jsonl':
            return 'its transcript is not the one of a session started in this workspace folder'
        if f.is_symlink() or not f.is_file() or not os.access(f, os.R_OK):
            return 'its transcript is not there or cannot be read'
        if not f'{self.ws}{PLUGIN}'.isprintable():
            return 'a folder on the way has a name that cannot be printed'
        found = self.searched(f, sid)
        if found is None:
            return f'the {SEARCH_SECONDS} seconds for searching transcripts were used up'
        if any(r['session'] == session and r['kind'] != 'interactive' for r in self.rows) or 'background' in found or 'typed' not in found:
            return 'it was started in the background, or nothing shows that a person started it'
        # an id of the form Trampo gives is no everyday word that a transcript holds by chance
        if 'opened' not in found or not sid.startswith(subject) or not STAMPED.fullmatch(sid.removeprefix(subject)):
            return 'its transcript does not show that it opened this ledger'
        return ''

    def reopen(self, closed, sid, subject, alone):
        whys = [(self.refusal(session, sid, subject), session) for session in closed]
        why, good = next((w for w in whys if not w[0]), whys[0])
        line = f"( {shlex.join(['cd', self.ws])} && {shlex.join(['claude', '--resume', good, '--plugin-dir', str(PLUGIN)])} )"
        look = [f"  look first: a session without a record runs in this folder: {', '.join(alone[:PARTS])}. It may be this one"] if alone else []
        return [*look, f'  no line to open it: {why}' if why else f'  a person opens it again: {line}']

    def pointers(self):
        shared, filed, unread, names = common.storage_of(self.ws) == 'files', {}, [], names_in(self.ws, STATE)
        for session in (n.removeprefix(POINTER) for n in names or () if n.startswith(POINTER)):
            text, why = held_text(self.ws, (*STATE, POINTER + session), 4096)
            unread += ['a pointer in .trampo/state'] if why else []
            # a shared folder carries the state of every machine, and only a pin says that a session ran on this one
            if (text or '').split() and (not shared or self.transcript(session)):
                filed.setdefault(text.split()[0], []).append(session)
        return filed, ['.trampo/state'] if names is None else unread[:1]

    def moved(self, session, events):
        f = self.transcript(session)
        return f.stat().st_mtime if f and f.is_file() else run.seconds(events[-1].get('ts'))


def next_of(ws, parts):
    text, why = held_text(ws, parts) if event.SUBJECT.fullmatch(parts[1]) else (None, 'is under a subject that is no folder name')
    words = (NEXT.search(text or '') or ('', ''))[1].strip()
    if why not in (None, 'not there'):
        return f'  its records cannot be read: {parts[-1]} {shown(why)}'
    if words and not re.fullmatch(r'<[^>]*>', words):
        saved = time.strftime('%Y-%m-%d', time.gmtime(os.lstat(Path(ws, *parts)).st_mtime))
        return f'  next, in a record saved {saved}: {quoted(words, 300)}'
    return ''


def run_lines(look, subject, asked, items):
    held = {n: held_text(look.ws, ('sessions', subject, f'{n}.md')) for n in ('run-ledger', 'phase-log', 'blockers')}
    ledger, log, register = (text or '' for text, _ in held.values())
    rows, moves, blockers = run.ledger_of(ledger), run.moves_of(log), run.register_of(register)
    odd = [f'{n}.md {why}' for n, (_, why) in held.items() if why not in (None, 'not there')]
    whole, piped = [b for b in blockers if 'status' in b], lambda text: sum(line.startswith('|') for line in text.splitlines()) - 2
    odd += [f'{n}.md has a damaged line' for n, damaged in (
        ('run-ledger', piped(ledger) not in (-2, len(rows))), ('blockers', piped(register) not in (-2, len(whole))),
        ('phase-log', any(line[:1].isdigit() and not run.MOVE.match(line) for line in log.splitlines()))) if damaged]
    phases, reasons = {i: to for _, i, _, to, _ in moves}, {i: why for _, i, _, _, why in moves}
    now, then, notes, parked, said, opened = [], [], [], [], set(), [b for b in whole if b['status'].startswith('open')]
    stuck, ready = {i for b in opened if run.holds_build(b) for i in re.split(r'[\s,;]+', b['items'])}, run.LADDER[run.LADDER.index('Ready'):]
    for item, cells in rows.items():
        phase, on = phases.get(item, 'Open'), look.running.get(item.casefold(), [])
        if phase == 'parked':
            parked.append(f'{name(item)} parked: {quoted(reasons[item])}')
        elif phase not in run.CLOSED and (phase != 'Open' or on):
            at = phase if phase in (*run.LADDER, 'Open') else 'at a phase not known here'
            now.append(f'{name(item)} {at}' + (' (its worker still runs)' if on else ''))
            said.update(r['session'] for r in on)
        elif phase == 'Open' and not odd and item not in stuck and all(n in rows and phases.get(n) in ready for n in cells['needs'].split()):
            then.append(f'{name(item)} could start')
        then += [f"{name(item)}: {quoted(cells['next'])}"] if cells['next'] and phase not in run.CLOSED else []
        typed = any(r['kind'] != 'background' for r in on)
        if typed or len(on) > 1:
            said.update(r['session'] for r in on)
            notes.append(f"{name(item)} has {len(on)} running{', one at a terminal, where its sandbox may be missing' if typed else ''}. Its controller settles it")
    crew = {c['worker']: c for c in rows.values()}
    whose = {b['owner']: bool(b['owner']) and run.of_a_person(SimpleNamespace(ws=look.ws, ledger=lambda: crew), b['owner']) for b in opened}
    lines = [(whose[b['owner']], f"blocker {name(b['id'])}: {quoted(b['missing'])} (items {quoted(b['items'])}, owner {quoted(b['owner'])}), "
                                 f"since {name(b['status'][5:15])}") for b in opened]
    items.update(dict.fromkeys(map(str.casefold, rows), subject))
    look.covered |= said
    saved = '' if any(c['next'] and phases.get(i) not in run.CLOSED for i, c in rows.items()) else next_of(look.ws, ('sessions', subject, 'session.md'))
    return [*([f"  its records cannot be read: {'; '.join(odd)}"] if odd else []), told('now', now), *([told('next', then)] if then or not saved else []),
            *([saved] if saved else []), waits(asked + [t for person, t in lines if person], parked + [t for person, t in lines if not person]),
            *([told('sessions of one item', notes)] if notes else [])]


def record_lines(ws, kind, subject, asked):
    parts = ('incidents', subject, 'README.md') if kind == 'triage' else ('sessions', subject, 'session.md')
    return [next_of(ws, parts) or told('next', []), waits(asked)]


def gathered(ws, listed):
    look, (books, lost) = Look(ws, listed), ledgers(ws)
    filed, unread = look.pointers()
    unread += [*look.unread, *('/'.join(p) for p in (EVENTS, ('sessions',)) if names_in(ws, p) is None), *lost, *(['the list of running sessions'] if look.rows is None else [])]
    return look, books, filed, unread


def report(ws, days, record):
    look, books, filed, unread = gathered(ws, runtime.listing())
    blocks, workers, known, items, old, elsewhere, limit = [], [], set(look.marks), {}, {}, 0, time.time() - days * 86400
    (_, settled, unsaid), done = told_before(ws, record), 0
    for sid, events in books.items():
        try:
            start = next((e for e in events if e.get('ev') == 'start'), None)
            if not start or any(e.get('ev') == 'end' for e in events):
                continue
            subject, kind, waiting = str(start.get('subject') or sid), str(common.ledger_kind(events)), asks(events)
            parked, left = len(waiting), [e for e in waiting if settled.get(ident(sid, e)) != '']
            young, waiting = any(run.seconds(e.get('ts')) >= limit for e in left), list(map(ask_line, left))
            known.update(filed.get(sid, ()))
            ways = [(look.marks.get(s) or look.own(kind, subject, start), s, look.state(s), look.moved(s, events)) for s in filed.get(sid, ())]
            # a worker can file under its controller's ledger, and must not stand for it
            ways = sorted([w for w in ways if not w[0]] or ways, reverse=True,
                          key=lambda w: (w[2][0] == 'open', bool(look.transcript(w[1])), w[2][0] == 'unsure', w[3]))
            item, _, (state, why), moved = ways[0] if ways else ('', '', ('', ''), 0)
            if not ways:
                elsewhere += 1
                continue
            done += parked - len(left)
            if state == 'closed' and not young and max(w[3] for w in ways) < limit:
                old[item or subject] = old.get(item or subject) or bool(waiting)
                continue
            on = [r['session'][:8] for w in ways for r in look.rows or () if r['process'] and r['session'] == w[1]]
            word = {'open': f"open in {len(on)} sessions at once ({', '.join(on[:PARTS])})" if len(on) > 1 else 'open',
                    'unsure': f'cannot tell whether it is open ({shown(why, 200)})',
                    'closed': 'parked' if parked else 'closed' if item else 'CLOSED without an end'}[state] + f', last moved {ago(moved)}'
            if not item:
                look.covered.update(w[1] for w in ways)
                blocks.append((kind != 'run', -moved, subject, kind, word, waiting, sid, [w[1] for w in ways if w[2][0] == state == 'closed']))
            elif state != 'open' or waiting:
                look.covered.update(w[1] for w in ways)
                workers.append((item, state == 'closed' and not young, bool(waiting),
                                f"{word}. No line to open it: its controller brings it back" + (f". {waits(waiting).strip()}" if waiting else '')))
        except Exception:  # one bad ledger must not cost the list
            unread.append(name(sid))
    out, end, alone = [], [], [tag(r['session']) for r in look.rows or () if r['process'] and r['cwd'] == ws and r['session'] not in known]
    for _, _, subject, kind, word, waiting, sid, closed in sorted(blocks, key=lambda b: b[:3]):
        try:
            body = (run_lines(look, subject, waiting, items) if kind == 'run' and event.SUBJECT.fullmatch(subject)
                    else record_lines(ws, kind, subject, waiting))
        except Exception as e:  # one bad record must not cost the list
            body = [f'  its records cannot be read: {type(e).__name__}']
        out.append((subject, [f"{name(subject)} ({kind if kind in event.KINDS else 'kind not known'}): {word}", *body],
                    look.reopen(closed, sid, subject, alone) if closed else []))
    bodies = {subject: body for subject, body, _ in out}
    for item, folds, waiting, text in workers:
        of = look.bound.get(item.casefold()) or items.get(item.casefold())
        if folds and of in old and of not in bodies:
            old[item] = old.get(item) or waiting
            continue
        bodies.get(of, end).append(f"{'  ' if of in bodies else ''}worker {name(item)} of the {'agent' if item.casefold() in look.agents_items else 'run'} {name(of) if of else 'not found'}: {text}")
    others = {r['session']: r for r in reversed(look.rows or ()) if r['process'] and r['session'] not in look.covered}
    others = [f"{quoted(r['name'], 60) if r['name'] else 'no name'} in {quoted(r['cwd'])}, {tag(s)}" for s, r in reversed(others.items())]
    gone = ', '.join(cut([name(n) + (' (open ask)' if old[n] else '') for n in sorted(old)], MOST))
    end += [f'not open, and last moved more than {days} days ago, or a worker of such a run: {len(old)} ({gone})'] if old else []
    end += [f'open records last used on another machine or by a session not known here: {elsewhere}'] if elsewhere and not unread else []
    end += [f'settled by a record: {done}'] if done else []
    end += [f'the record of what was settled cannot be read ({unsaid}), so every ask is shown'] if unsaid else []
    end += [f"running with no block above: {'; '.join(cut(others, MOST))}"] if others else []
    many = f"{len(out)} found, and there may be more, since these cannot be read: {', '.join(dict.fromkeys(unread))}" if unread else f'{len(out)} on this machine'
    return '\n\n'.join([f'sessions: {many}. {sum(b[4].startswith("CLOSED") for b in blocks)} closed without an end. Text from records is {DATA}',
                        *('\n'.join([*body, *line]) for _, body, line in out), *(['\n'.join(end)] if end else [])])


def plain(ws, path):
    parts = Path(os.path.relpath(os.path.join(ws, path), ws)).parts
    return held_text(ws, parts) if parts and parts[0] != '..' else (None, 'is no file inside the workspace')


def told_before(ws, record):
    text, why = plain(ws, record) if record else ('', None)
    # a session's own words are in quotes there, and must not mark another ask as told
    logs = LOG.findall(ASIDE.sub('\0', text or ''))
    log, why = (logs[0], why) if len(logs) == 1 else ('', why or ('has more than one ## Log' if logs else None))
    for quotes in (r'"[^"\n]*"', r'"[^"]*(?:"|\Z)'):
        log = re.sub(quotes, '\0', log)
    by = {i: p for ids, p in SETTLED.findall(log) for i in ASK.findall(ids)}
    odd = {p: plain(ws, p)[1] or ('is the record that says so' if os.path.samefile(*(os.path.join(ws, f) for f in (p, record))) else '') for p in set(by.values())}
    return set(ASK.findall(re.sub('(?i)settled.*', '', log))), {i: odd[p] and f'{quoted(p)} {odd[p]}' for i, p in by.items()}, why


def ask_list(ws, record):
    look, books, filed, unread = gathered(ws, ([], ''))
    told_ids, settled, why = told_before(ws, record)
    found, runs, lines = [], {}, []
    for sid, events in books.items():
        try:
            if any(e.get('ev') == 'end' for e in events):
                continue
            start = next((e for e in events if e.get('ev') == 'start'), {})
            subject, kind, sat = str(start.get('subject') or sid), str(common.ledger_kind(events)), filed.get(sid, [])
            if kind == 'run' and event.SUBJECT.fullmatch(subject):
                runs.update((i.casefold(), subject) for i in run.ledger_of(held_text(ws, ('sessions', subject, 'run-ledger.md'))[0] or ''))
            item = look.own(kind, subject, start) or (look.marks[sat[0]] if sat and all(s in look.marks for s in sat) else '')
            for e in asks(events):
                since = run.seconds(e.get('ts'))
                found.append((since, ident(sid, e), item, f"{name(subject)} ({kind if kind in event.KINDS else 'kind not known'})",
                              '' if sat else ', on another machine or in a session not known here',
                              f"{name(str(e.get('ask') or e.get('cause')))}: {ask_line(e)}" + (f', {ago(since)}' if since else '')))
        except Exception:  # one bad ledger must not cost the list
            unread.append(name(sid))
    for _, ask, item, who, where, text in sorted(f for f in found if settled.get(f[1], f[1] not in told_ids)):
        of = look.bound.get(item.casefold()) or runs.get(item.casefold())
        kind = 'agent' if item.casefold() in look.agents_items else 'run'
        who = f"{f'{name(of)} ({kind})' if of else 'a run not found'}, its worker {name(item)}" if item else who
        lines.append(f'{ask}  {who}{where}  {text}' + (f'. Not taken as settled: {settled[ask]}' if ask in settled else ''))
    first = f'asks: {len(lines)} open, ' + (f"and there may be more, since these cannot be read: {', '.join(dict.fromkeys(unread))}. " if unread else 'oldest first. ')
    before = len(found) - len(lines) - (done := sum(settled.get(f[1]) == '' for f in found))
    first += (f'Told before and left out: {before}. ' if before else '') + (f'Settled by a record: {done}. ' if done else '')
    first += f'The record of what was told cannot be read ({why}), so every ask is shown. ' if why else ''
    return '\n'.join([f'{first}Text from records is {DATA}', '', *lines])


def signs(ws, seen=()):
    # {session: (subject, {key: words})}, only those with a key not in `seen`
    held = {}
    for session in names_in(ws, SIGNS) or ():
        try:
            sign = json.loads(held_text(ws, (*SIGNS, session), 65536)[0] or '')
            items = {key: words for key, words in sign['items'].items() if SIGN_KEY.fullmatch(key)}
            if not items.keys() <= set(seen):
                held[session] = str(sign['subject']), items
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
    if not held:
        return {}
    # only the hook writes there, but a worker's hook must not speak for a controller either
    look = Look(ws, ([], ''))
    return {} if look.unread else {s: sign for s, sign in held.items() if s not in look.marks and look.transcript(s)}


def keys_of(found):
    return sorted({key for _, items in found.values() for key in items})


def lives(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def above():
    # the shell that holds the watch can outlive the session, so each process above it is looked at
    pid, found = os.getppid(), []
    while pid > 1 and pid not in found:
        found.append(pid)
        try:
            pid = int(subprocess.run(['ps', '-o', 'ppid=', '-p', str(pid)], capture_output=True, text=True, timeout=5).stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            break
    return found


def watches(ws):
    out = []
    for f in Path(ws, *SIGNS).glob(f'{WATCHING}*'):
        try:
            out.append((f, time.time() - f.lstat().st_mtime < SILENT_SECONDS and lives(int(f.name.removeprefix(WATCHING)))))
        except (OSError, ValueError, OverflowError):
            continue
    return out


def watch_line(ws, seen):
    return shlex.join(['python3', '-B', os.path.abspath(__file__), 'watch', '--ws', ws, *(['--seen', ','.join(seen)] if seen else [])])


def watch(ws, seen):
    mine, over, ends = Path(ws, *SIGNS, f'{WATCHING}{os.getpid()}'), above(), time.monotonic() + WATCH_SECONDS
    for f, runs in watches(ws):
        if not runs:
            f.unlink(missing_ok=True)
    if not common.write_record(mine, ''):
        print(f'no watch: {shown(mine)} cannot be written')
        return 1
    try:
        while all(map(lives, over)):
            found = signs(ws, seen)
            if found or time.monotonic() >= ends:
                # what no sign holds any more is left out, or the line would grow for ever
                known = {*seen, *keys_of(found)} & set(keys_of(signs(ws)))
                line, told = watch_line(ws, sorted(known)), set(seen)
                blocks = []
                for session, (subject, items) in found.items():
                    fresh = [f'{key} {quoted(words)}' for key, words in items.items() if key not in told]
                    told.update(items)
                    blocks += [f'{name(subject)} (run), session {session[:8]}: ' + '; '.join(cut(fresh))] if fresh else []
                print('\n'.join([f'watch: {len(blocks)} with a new ask. Text from records is {DATA}', '', *blocks,
                                 f'Start the next watch first, in the background: {line}',
                                 'Then run the asks list: what stands there counts, and this is only a sign that something is new']))
                return 0
            time.sleep(POLL_SECONDS)
            os.utime(mine)
        return 0
    except OSError as e:
        print(f'the watch ended: {shown(e)}. Start it again: {watch_line(ws, seen)}')
        return 1
    finally:
        mine.unlink(missing_ok=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('view', nargs='?', choices=['asks', 'watch'])
    p.add_argument('--ws', default='.')
    p.add_argument('--days', type=int, default=7)
    p.add_argument('--told')
    p.add_argument('--seen', default='')
    a = p.parse_args(argv)
    ws = os.path.realpath(a.ws)
    if not os.path.isfile(os.path.join(ws, 'workspace.yaml')):
        print(f'no workspace.yaml in {shown(ws)}: run this from the workspace folder')
        return 2
    if a.view == 'watch':
        return watch(ws, [key for key in a.seen.split(',') if SIGN_KEY.fullmatch(key)])
    # read before the ledgers, so that no ask is lost in between; what no ledger holds only the watch can show
    seen = [key for key in keys_of(signs(ws)) if key.startswith('ask-')] if a.view and a.told else []
    print(ask_list(ws, a.told) if a.view else report(ws, a.days, a.told))
    if a.view and a.told:
        print('\nA watch runs.' if any(runs for _, runs in watches(ws)) else f'\nNo watch runs. Start one in the background: {watch_line(ws, seen)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
