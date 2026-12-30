#!/usr/bin/env python3
"""A refused act's one open ask, and the line that answers it from another window of the same workspace."""
import contextlib
import difflib
import json
import os
import re
import secrets
import stat
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import approval
import binding
import common
import event
import shellread

FOLDER, TIES, SINCE, DAY, MOST_RECORD, MOST_LINE = 'open-asks', 'window-ties', 'window-yes-since', 24 * 3600, 4096, 600
MOST_FILES, MOST_ROW, PIECE, LOOK_SECONDS = 16 * 2 ** 20, 32 * 2 ** 20, 4 * 2 ** 20, 2.0
# Linux stamps a file from a clock a few milliseconds behind, and some disks keep whole seconds only
STAMP_LAG = 2
TYPED = ('typed', 'queued')
ONE = r'yes, (?:(?!asked by session).)+\. asked by session [\w-]{1,8}, code [0-9a-f]{8}(?![\w-])'
WHOLE = re.compile(rf'{ONE}\.?(?: {ONE}\.?)*')
TAKEN_BACK = re.compile(rf'\b(?:{approval.TAKE}|scratch|undo|forget|ignore|(?:take|took) (?:it|that|this) back)\b', re.I)
# the call as the runtime gave it, since the gate reads one call in several forms
CALL = {}
SAID = ('\nOr an approver types the line below in any window of this workspace on this machine, alone in a message, '
        'with no ! in front and no quotes, within 24 hours. It opens this one call once. If that opens nothing, they type a yes in the window that asks.\n')
IN_SESSION = 'For such a call an approver types a yes in the session that asks'
FOREIGN = 'it points to a message typed in another session, and no hook wrote down that it answers this one'
NOT_ALONE = ('A yes here holds the words of a printed line or the code of another ask, and is not the line of this ask alone, so it opens nothing. '
             'Type the line below, or a yes without them.')
USED = 'that yes from another window opened its one call at this same moment, so this call asks again'


def on(cfg):
    return str(cfg.get('window_yes', '')).strip().lower() == 'on'


def plain(text):
    return ' '.join(unicodedata.normalize('NFKC', str(text)).translate(approval.LEVEL).split()).casefold()


def lines_of(text):
    # one other word in the message, and it may be a paste or a question
    said = plain(text)
    return re.findall(ONE, said) if WHOLE.fullmatch(said) else []


def codes():
    return [f.name.rpartition('.')[2] for f in folder().glob('*.*')]


def looks(text, known):
    # only codes of open asks are looked for, since a date or a commit has the same form
    said = plain(text)
    return 'asked by session' in said or any(difflib.get_close_matches(word, known, 1, 0.85) for word in re.findall(r'\b\w{6,10}\b', said))


def says_no(text):
    said = str(text).translate(approval.LEVEL)
    return not lines_of(text) and bool(approval.NO.search(said) or TAKEN_BACK.search(said))


def screened(read, ask=None):
    # the reader has judged every text by now, so this can take a yes away and never a no
    held, dropped = ask and ask.held(), False
    others = [code for code in codes() if not held or code != held['code']]
    for t, v in read:
        if v != 'no' and held and ask.answers(t, held):
            t, v = ask.yes(t, held), 'yes'
        elif v == 'yes' and looks(t['text'], others):
            v, dropped = None, not lines_of(t['text'])
        dropped = dropped and not v
        if ask and says_no(t['text']):
            ask.taken.append(ask.no(t))
        yield t, v
    if ask and dropped:
        ask.notes.append(NOT_ALONE)


def line_for(gate, key, head, session, code):
    at, asker = f' at {head[:12]}' if head else '', re.sub(r'[^\w-]', '', str(session))[:8]
    yes = {event.MERGE_GATE: f'Yes, merge {key}{at}', event.OWNER_GATE: f'Yes, validate {key}{at}'}.get(gate, f'Yes, go ahead with {key}: {gate}')
    line = f"{yes}. Asked by session {asker}, code {code}"
    reads = lines_of(line) and '\n' not in line and approval.verdict(line, key) == 'yes' and (gate == event.MERGE_GATE or binding.names_gate(line, gate, key))
    return line if reads and len(line) <= MOST_LINE else None


def folder():
    return common.config_dir() / FOLDER


def tie_name(e, sid):
    # which ledger a yes was written into, since a session that goes on with an open ledger leaves no line of its own there
    told = [e.get(k) for k in ('sitting', 'asker', 'code', 'gate', 'key', 'msg_sha', 'msg_at')] if e.get('code') else [e.get('sitting')]
    return approval.sha(json.dumps([*told, sid]))[:32]


def tie(ws, sid, line, calls=()):
    if line.get('via') != 'typed' or not (line.get('code') or os.path.lexists(common.proof_dir(ws) / SINCE)):
        return True
    f = common.proof_dir(ws) / TIES / tie_name(line, sid)
    uses = [f.with_name(f'{f.name}.{digest}.{n}') for n, digest in enumerate(slot_act(ws, call) for call in calls) if digest] if line.get('code') else []
    return all(os.path.lexists(each) or common.write_record(each, sid) for each in (*uses, f))


def tied(ws, e, sid):
    # not in the config folder, since whoever starts a command can name another one
    return any(os.path.lexists(common.proof_dir(top) / TIES / tie_name(e, sid)) for top in (ws, *approval.checkouts(str(ws))))


def slot_act(ws, call):
    left, seen = MOST_FILES, []
    try:
        for word in call:
            f = os.path.join(ws, word)
            if '\0' not in word and os.path.isfile(f):
                with common.open_plain(f) as fh:
                    held = fh.read(left + 1)
                left -= len(held)
                if left < 0:
                    return None
                seen.append(approval.hashlib.sha256(held).hexdigest())
    except OSError:
        return None
    return approval.sha(json.dumps([list(call), seen]))[:32]


def use_up(f):
    # one winner: only one of the calls of one moment can rename a file, while macOS lets each of them remove it
    try:
        mine = f.rename(f.with_name(f'used-{secrets.token_hex(8)}'))
    except OSError:
        return False
    with contextlib.suppress(OSError):
        mine.unlink()
    return True


def slot_problem(ws, e, call):
    # each slot call of the opened command takes one use
    digest = slot_act(ws, call)
    for f in sorted((common.proof_dir(ws) / TIES).glob(f"{tie_name(e, str(e.get('sid')))}.{digest}.*")) if digest else []:
        if use_up(f):
            return None
    return ('a line with a code opens the one call it was printed for, and this is another one, a second one, or one whose arguments '
            'the command did not write out')


def begin(ws):
    since = common.proof_dir(ws) / SINCE
    if not os.path.lexists(since):
        common.write_record(since, datetime.now(timezone.utc).isoformat(timespec='milliseconds'))


def line_of(e):
    return line_for(e.get('gate'), str(e.get('key') or ''), e.get('head'), e.get('asker'), e['code']) if e.get('code') else None


def problem(ws, e, text, at):
    # why a line cites a message that was not typed for its own session, or None
    sid = str(e.get('sid') or '')
    if e.get('code') or e.get('asker'):
        line = line_of(e)
        return None if line and plain(line) in lines_of(text) and tied(ws, e, sid) else FOREIGN
    since = common.proof_dir(ws) / SINCE
    if not os.path.lexists(since) or not 0 < approval.when({'at': common.read_record(since)}) < at or not on(approval.approved_config(ws)):
        return None
    if tied(ws, e, sid):
        return None
    mine = {x.get('sitting') for x in common.session_events(ws, sid, (b'"sitting"',)) if x.get('ev') in ('start', 'end')}
    return FOREIGN if any(mine) and e.get('sitting') not in mine else None


def files_named(cmd, cwd):
    folders = dict.fromkeys([str(cwd), *(f for f, _ in shellread.placed_within(cmd, str(cwd)) if f)])
    words = {w for t in (cmd, os.path.expandvars(cmd)) for w in (*re.split(common.BETWEEN_PATHS, t),
             *(re.sub(r'''\\(.)|["']''', r'\1', w) for w in re.findall(common.SHELL_WORD, t)))}
    paths = {os.path.normpath(os.path.join(f, os.path.expanduser(w.lstrip('@')))) for w in words if w and len(w) < 4096 and '\0' not in w for f in folders}
    return sorted(p for p in paths if os.path.isfile(p))


def act_of(data, head):
    # None when the files are too large to look at, or one can't be read
    given, cwd, left, seen = data.get('tool_input') or {}, data.get('cwd') or os.getcwd(), MOST_FILES, []
    texts = {k: v for k, v in given.items() if k not in ('description', 'timeout', 'run_in_background')}
    try:
        for path in files_named('\n'.join(v for v in texts.values() if isinstance(v, str)), cwd):
            with common.open_plain(path) as fh:
                held = fh.read(left + 1)
            left -= len(held)
            if left < 0:
                return None
            seen.append((path, approval.hashlib.sha256(held).hexdigest()))
    except OSError:
        return None
    return approval.sha(json.dumps([data.get('tool_name'), texts, os.path.realpath(cwd), head, seen], sort_keys=True))


def of_a_person(ws, data):
    import agent
    import reader
    import run
    name = re.sub(r'[^\w-]', '', str(data.get('session_id') or ''))
    return bool(name) and not (any(os.environ.get(v) for v in (run.WORKER_ENV, agent.AGENT_ENV, reader.ENV))
                               or bound(ws, data.get('cwd') or os.getcwd()) or a_workers(ws, name) or agent.acting(ws))


def bound(ws, cwd):
    # a binding that can't be read counts when it is of a folder above, or when its text names this workspace
    here = Path(os.path.realpath(cwd))
    names = {common.binding_name(d) for d in (here, *here.parents)}
    return bool(common.bound_workspace(cwd)) or any(f.name in names or any(str(top) in (common.read_record(f) or '') for top in {ws, os.path.realpath(ws)})
                                                    for f in common.unread_bindings())


def a_workers(ws, session):
    return any((common.proof_dir(ws) / 'workers').glob(f'*/{session}'))


class Ask:
    # one for each session, gate and subject: a new act takes the place of the last one
    def __init__(self, ws, data, gate, key, head, action=()):
        self.ws, self.gate, self.key, self.head = ws, gate, str(key), head
        self.session = str(data.get('session_id') or '')
        self.barred = not of_a_person(ws, data)
        self.act = None if self.barred else act_of(CALL or data, head)
        self.places = {ws: common.checkout_of(ws)}
        self.name = approval.sha(json.dumps([self.places[ws], self.session, gate, self.key.casefold()]))[:32]
        self.root, self.action, self.lost = Path(os.path.realpath(str(data.get('transcript_path') or ''))).parent.parent, action, ''
        self.notes, self.until, self.taken = [], 0, []

    def standing(self):
        # newest first; one from a clock that was set back since is over too
        found, now = [], time.time()
        for f in () if self.barred else folder().glob(f'{self.name}.*'):
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                held = json.loads(common.read_record(f, MOST_RECORD) or '')
                code = f.name.rpartition('.')[2]
                if held['at'] <= now < held['at'] + DAY and held['line'] == line_for(self.gate, self.key, self.head, self.session, code):
                    found.append({**held, 'code': code, 'file': f})
        return sorted(found, key=lambda a: -a['at'])

    def held(self):
        return next((a for a in self.standing() if self.act and a['act'] == self.act), None)

    def same(self, ws):
        if ws not in self.places:
            self.places[ws] = common.checkout_of(ws)
        return self.places[ws] == self.places[self.ws]

    def answers(self, t, held):
        return bool(held) and held['at'] < t['sent'] and plain(held['line']) in lines_of(t['text'])

    def yes(self, t, held):
        return {**t, 'code': held['code'], 'line': held['line']}

    def no(self, t, typed=None):
        return {**t, 'at': max(t['at'], typed['sent'] if typed else 0) if t['at'] else float('inf'), 'yes': False, 'via': 'typed'}

    def beside(self, said, me):
        # the latest word decides, wherever it was typed: a tie or a missing time closes
        asked = self.standing()
        if not asked:
            return said
        since = min(a['at'] for a in asked)
        others = [t for w in self.windows(since) for t in self.words(*w, since, self.held(), me)]
        coded = [t['sent'] for t in (*said, *others) if t.get('code')]
        others += [t for t in self.taken if coded and t['at'] >= min(coded)]
        refused = [t for t in (*said, *others) if not t['yes']]
        if self.lost:
            self.notes.append(f'{self.lost} of this workspace could not be read to its end and may hold a no, so a line typed in another window '
                              'opens nothing now. A yes typed in the window that asks still counts.')
        opens = [t for t in others if t['yes'] and not self.lost and all(n['at'] < t['sent'] for n in refused)]
        return [*said, *opens, *({**t, 'who': me} for t in others if not t['yes'])]

    def windows(self, since):
        # a file whose status is older than the ask holds no word on it; end_old covers a clock set back
        since -= STAMP_LAG
        self.until = time.monotonic() + LOOK_SECONDS
        try:
            pins = [pin for pin in (common.config_dir() / 'pinned').iterdir() if pin.name != self.session]
        except FileNotFoundError:
            pins = []
        except OSError:
            pins, self.lost = [], 'The list of the windows'
        for pin in pins:
            f, rows = Path(common.read_record(pin) or ''), []
            try:
                if not f.is_absolute() or f.suffix != '.jsonl':
                    raise OSError('its record names no conversation')
                known = f.name == f'{pin.name}.jsonl'
                if max(f.lstat().st_ctime, 0 if known else pin.lstat().st_ctime) < since:
                    there = f.stat()
                    if there.st_ctime < since and (known or stat.S_ISREG(there.st_mode)):
                        continue
                    raise OSError('it is no plain file, or it changed behind a link')
                if not known:
                    raise OSError('its record names a conversation of another name')
                if f.is_symlink() or f.parent.is_symlink():
                    raise OSError('it is a link')
                if Path(os.path.realpath(f)).parent.parent != self.root:
                    continue
                rows.extend(typed_rows(f, self.until))
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError):
                if self.concerns(pin.name, f, rows):
                    self.lost = self.lost or f'Session {pin.name[:8]}'
                continue
            if rows and any(self.same(w) for w in ran_in(pin.name, rows[-1])):
                yield pin.name, rows, f

    def concerns(self, session, f, rows):
        # a window of another workspace may be unreadable, and this one goes on; one that nothing places may be of this one
        folders = {d.name for top in approval.checkouts(str(self.ws)) for d in approval.project_dirs(top, self.root)}
        ran = ran_in(session, rows[-1] if rows else {})
        return f.parent.name in folders or any(self.same(w) for w in ran) or not ran and f.parent.parent != self.root

    def words(self, session, rows, f, since, held, me):
        typed = None
        for t in rows:
            if time.monotonic() >= self.until:
                self.lost = self.lost or f'Session {session[:8]}'
                return
            quoted = bool(held) and held['code'] in plain(t['text'])
            if 0 < t['at'] < since and not typed and not quoted:
                continue
            v = approval.read_yes(self.ws, t['text'], self.key, (self.key,) if t['midturn'] else (), self.action)
            if v == 'no' or (typed or quoted) and says_no(t['text']):
                yield self.no(t, typed)
            elif self.answers(t, held):
                why = self.unfit(session, t, f, me)
                if why:
                    self.notes.append(f'The line of this ask stands in session {session[:8]}, but {why}, so it opens nothing.')
                else:
                    typed = t
                    yield {**self.yes(t, held), 'yes': True, 'who': me, 'via': 'typed'}
            elif looks(t['text'], [held['code']] if held else []) and not lines_of(t['text']) and (quoted or approval.names(plain(t['text']), plain(self.key))):
                self.notes.append(f'A message in session {session[:8]} looks like the line of this ask, but it is not that line alone and whole, so it opens nothing.')

    def unfit(self, session, t, f, me):
        here = [w for w in ran_in(session, t) if self.same(w)]
        if t['sitting'] != session or not self.only_file(f):
            return 'that conversation is not the one the runtime keeps for it'
        if not t['by_hand']:
            return 'the runtime does not say that it was typed'
        if not here or any(a_workers(w, session) for w in {self.ws, *here}) or bound(self.ws, str(t['cwd'] or '/')):
            return "that window is a worker's or of another workspace"
        return None if common.same(typing(here[0]), me) else 'another person is at the keyboard there'

    def only_file(self, f):
        with os.scandir(self.root) as folders:
            return sum(os.path.lexists(os.path.join(d.path, f.name)) for d in folders) == 1

    def over(self, code):
        # a yes in other words leaves the ask for a later no
        return not code or use_up(folder() / f'{self.name}.{code}')

    def printed(self):
        notes = ''.join(f'\n{note}' for note in dict.fromkeys(self.notes))
        if self.barred:
            return notes
        end_old()
        held = self.held()
        for f in folder().glob(f'{self.name}.*'):
            if not held or f != held['file']:
                f.unlink(missing_ok=True)
        if held:
            return notes + SAID + held['line']
        code = secrets.token_hex(4)
        line = self.act and line_for(self.gate, self.key, self.head, self.session, code)
        kept = line and common.write_record(folder() / f'{self.name}.{code}', json.dumps({'at': time.time(), 'act': self.act, 'line': line}))
        return notes + (SAID + line if kept else '')


def end_old():
    with contextlib.suppress(OSError):
        for f in folder().iterdir():
            if f.is_file() and not 0 <= time.time() - f.lstat().st_mtime < DAY:
                f.unlink(missing_ok=True)


def typing(ws):
    # what another window has in its environment can't be seen from here
    if common.storage_of(ws) != 'files':
        return common.identity(ws)
    return next((line.strip() for line in common.machine_record('user').splitlines() if line.strip()), '')


def ran_in(session, row):
    return [w for w in (common.find_workspace(str(row.get('cwd') or '/')), *common.seen_in(session)) if w and (w / 'workspace.yaml').is_file()]


def by_hand(row):
    # lists what is known to come from a person, so that a source nobody looked at opens nothing
    queued = approval.queued_message(row)
    source = (queued or {}).get('promptSource', 'queued') if queued else row.get('promptSource')
    return source in TYPED and not any(e.get(k) for e in (row, queued or {}) for k in ('isMeta', 'isCompactSummary', 'isSidechain', 'scheduledTaskId')) \
        and all(e.get('turnOrigin') in (None, 'human') for e in (row, queued or {}))


def typed_rows(f, until):
    # to the end, whatever the times in it say, or an error: a word further on may be a no
    with common.open_plain(f) as fh:
        rest = b''
        while True:
            if time.monotonic() >= until:
                raise OSError('there was no time to read it')
            piece = fh.read(PIECE)
            held = rest + piece
            cut = held.rfind(b'\n') + 1 if piece else len(held)
            yield from typed_in(held[:cut])
            rest = held[cut:]
            if len(rest) > MOST_ROW:
                raise OSError('one row of it is too long')
            if not piece:
                return


def typed_in(raw):
    # the text and the folder of each message only, since a row may hold pictures
    at = raw.find(b'"human"')
    while at >= 0:
        end = raw.find(b'\n', at)
        end = len(raw) if end < 0 else end
        line = raw[raw.rfind(b'\n', 0, at) + 1:end]
        with contextlib.suppress(ValueError, RecursionError):
            row = json.loads(line)
            for t in approval.said_by_person(line.decode()):
                yield {**t, 'cwd': row.get('cwd'), 'by_hand': by_hand(row)}
        at = raw.find(b'"human"', end)
