#!/usr/bin/env python3
"""A refused act's one open ask, and the line that answers it from another window of the same workspace."""
import contextlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

import approval
import binding
import common
import event
import shellread

FOLDER, TIES, SINCE, DAY, MOST_RECORD, MOST_LINE = 'open-asks', 'ties', 'window-yes-since', 24 * 3600, 4096, 600
MOST_FILES, MOST_READ, LOOK_SECONDS = 16 * 2 ** 20, 64 * 2 ** 20, 2.0
TYPED = ('typed', 'queued')
STAMP = re.compile(rb'"timestamp": ?"([^"]{1,40})"')
SHAPE = re.compile(r'yes, .+\. asked by session [\w-]{1,8}, code ([0-9a-f]{8})', re.I)
# the call as the runtime gave it, since the gate reads one call in several forms
CALL = {}
SAID = ('\nOr an approver types the line below in any window of this workspace on this machine, alone in a message, within 24 hours. It opens this one '
        'call once. If a window does not take it, type it in the window that asks.\n')
FOREIGN = 'it points to a message typed in another session, and no hook wrote down that it answers this one'
USED = 'that yes from another window opened its one call at this same moment, so this call asks again'


def on(cfg):
    return str(cfg.get('window_yes', '')).strip().lower() == 'on'


def plain(line):
    return ' '.join(str(line).split()).casefold()


def lines_of(text):
    # one other word in the message, and it may be a paste or a question
    said = [plain(line) for line in str(text).split('\n') if line.strip()]
    return said if said and all(map(SHAPE.fullmatch, said)) else []


def line_for(gate, key, head, session, code):
    at, asker = f' at {head[:12]}' if head else '', re.sub(r'[^\w-]', '', str(session))[:8]
    yes = {event.MERGE_GATE: f'Yes, merge {key}{at}', event.OWNER_GATE: f'Yes, validate {key}{at}'}.get(gate, f'Yes, go ahead with {key}: {gate}')
    line = f"{yes}. Asked by session {asker}, code {code}"
    reads = lines_of(line) and '\n' not in line and approval.verdict(line, key) == 'yes' and (gate == event.MERGE_GATE or binding.names_gate(line, gate, key))
    return line if reads and len(line) <= MOST_LINE else None


def folder():
    return common.config_dir() / FOLDER


def tie_file(e, sid):
    # which ledger a yes was written into, since a session that goes on with an open ledger leaves no line of its own there
    told = [e.get(k) for k in ('sitting', 'asker', 'code', 'gate', 'key', 'msg_sha', 'msg_at')] if e.get('code') else [e.get('sitting')]
    return folder() / TIES / approval.sha(json.dumps([*told, sid]))[:32]


def tie(ws, sid, line):
    since = common.proof_dir(ws) / SINCE
    if line.get('via') != 'typed' or not (line.get('code') or os.path.lexists(since)):
        return True
    f = tie_file(line, sid)
    return os.path.lexists(f) or common.write_record(f, sid)


def begin(ws):
    since = common.proof_dir(ws) / SINCE
    if not os.path.lexists(since):
        common.write_record(since, datetime.now(timezone.utc).isoformat(timespec='milliseconds'))


def problem(ws, e, text, at):
    # why a line cites a message that was not typed for its own session, or None
    sid = str(e.get('sid') or '')
    if e.get('code') or e.get('asker'):
        line = line_for(e.get('gate'), str(e.get('key') or ''), e.get('head'), e.get('asker'), e.get('code'))
        return None if line and plain(line) in lines_of(text) and os.path.lexists(tie_file(e, sid)) else FOREIGN
    since = common.proof_dir(ws) / SINCE
    if not os.path.lexists(since) or not 0 < approval.when({'at': common.read_record(since)}) < at or not on(approval.approved_config(ws)):
        return None
    if os.path.lexists(tie_file(e, sid)):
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
    return bool(name) and not (any(os.environ.get(v) for v in (run.WORKER_ENV, agent.AGENT_ENV, reader.ENV)) or common.unread_bindings()
                               or common.bound_workspace(data.get('cwd') or os.getcwd()) or a_workers(ws, name) or agent.acting(ws))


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
        self.root, self.action, self.lost = Path(os.path.realpath(str(data.get('transcript_path') or ''))).parent.parent, action, False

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

    def own(self, said):
        # a line in the asking window opens its own ask only, and any other text there is read as before
        for t in said:
            if not lines_of(t['text']):
                yield t
            elif self.answers(t, held := self.held()):
                yield {**t, 'code': held['code']}

    def beside(self, said, me):
        # the latest word decides, wherever it was typed: a tie or a missing time closes
        asked, held = self.standing(), self.held()
        if not asked:
            return said
        others = [t for w in self.windows(min(a['at'] for a in asked)) for t in self.words(*w, held, me)]
        refused = [t for t in (*said, *others) if not t['yes']]
        opens = [t for t in others if t['yes'] and not self.lost and all(n['at'] < t['sent'] for n in refused)]
        return [*said, *opens, *(t for t in others if not t['yes'])]

    def windows(self, since):
        # (session, the rows it typed since then, its file), newest first; one that can't be read is left out alone
        found, until = [], time.monotonic() + LOOK_SECONDS
        with contextlib.suppress(OSError):
            for pin in (common.config_dir() / 'pinned').iterdir():
                f = Path(common.read_record(pin) or '')
                with contextlib.suppress(OSError):
                    if pin.name != self.session and f.name == f'{pin.name}.jsonl' and f.stat().st_mtime >= since:
                        found.append((f.stat().st_mtime, pin.name, f))
        for _, session, f in sorted(found, reverse=True):
            if time.monotonic() >= until:
                # an unread window may hold a no
                self.lost = True
                return
            with contextlib.suppress(OSError):
                if f.is_symlink() or f.parent.is_symlink() or Path(os.path.realpath(f)).parent.parent != self.root:
                    continue
                rows = typed_since(f, since, until)
                if rows and any(self.same(w) for w in ran_in(session, rows[-1])):
                    yield session, rows, f

    def words(self, session, rows, f, held, me):
        for row in rows:
            for t in approval.said_by_person(json.dumps(row)):
                read = approval.read_yes(self.ws, t['text'], self.key, (self.key,) if t['midturn'] else (), self.action)
                if read == 'no':
                    yield {**t, 'at': t['at'] or float('inf'), 'yes': False, 'who': me, 'via': 'typed'}
                elif read == 'yes' and self.answers(t, held) and t['sitting'] == session \
                        and by_hand(row) and self.a_persons(session, row, me) and self.only_file(f):
                    yield {**t, 'yes': True, 'who': me, 'via': 'typed', 'code': held['code']}

    def a_persons(self, session, row, me):
        here = [w for w in ran_in(session, row) if self.same(w)]
        return bool(here) and common.same(typing(here[0]), me) and not any(a_workers(w, session) for w in {self.ws, *here}) \
            and not common.bound_workspace(str(row.get('cwd') or '/'))

    def only_file(self, f):
        with os.scandir(self.root) as folders:
            return sum(os.path.lexists(os.path.join(d.path, f.name)) for d in folders) == 1

    def over(self, code):
        # of two calls at one moment only one removes the file; a yes in other words leaves the ask for a later no
        try:
            code and (folder() / f'{self.name}.{code}').unlink()
            return True
        except OSError:
            return False

    def printed(self):
        if self.barred:
            return ''
        end_old()
        held = self.held()
        for f in folder().glob(f'{self.name}.*'):
            if not held or f != held['file']:
                f.unlink(missing_ok=True)
        if held:
            return SAID + held['line']
        code = secrets.token_hex(4)
        line = self.act and line_for(self.gate, self.key, self.head, self.session, code)
        kept = line and common.write_record(folder() / f'{self.name}.{code}', json.dumps({'at': time.time(), 'act': self.act, 'line': line}))
        return SAID + line if kept else ''


def end_old():
    with contextlib.suppress(OSError):
        for f in folder().iterdir():
            if f.is_file() and not -DAY < time.time() - f.lstat().st_mtime < DAY:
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


def typed_since(f, since, until):
    rows, moment = [], datetime.fromtimestamp(since, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z').encode()
    for raw in common.lines_back(f, MOST_READ):
        if time.monotonic() >= until:
            raise OSError('there was no time to read it')
        stamps = STAMP.findall(raw)
        if stamps and max(stamps) < moment:
            break
        if b'"human"' in raw and (b'"user"' in raw or b'"queued_command"' in raw):
            with contextlib.suppress(ValueError, RecursionError):
                row = json.loads(raw)
                rows += [row] if isinstance(row, dict) else []
    return rows[::-1]
