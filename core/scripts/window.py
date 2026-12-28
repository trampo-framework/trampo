#!/usr/bin/env python3
"""A refused act's one open ask, and the line that answers it from another window of the same workspace."""
import contextlib
import json
import os
import re
import secrets
import time

import approval
import binding
import common
import event
import shellread

FOLDER, DAY, MOST_RECORD, MOST_LINE = 'open-asks', 24 * 3600, 4096, 600
MOST_FILES = 16 * 2 ** 20
SHAPE = re.compile(r'yes, .+\. asked by session [\w-]{1,8}, code ([0-9a-f]{8})', re.I)
# the call as the runtime gave it, since the gate reads one call in several forms
CALL = {}
SAID = ('\nOr an approver types the line below in any window of this workspace on this machine, alone in a message, within 24 hours. It opens this one '
        'call once. If a window does not take it, type it in the window that asks.\n')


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
    def __init__(self, ws, data, gate, key, head):
        self.ws, self.gate, self.key, self.head = ws, gate, str(key), head
        self.session = str(data.get('session_id') or '')
        self.act = act_of(CALL or data, head)
        self.name = approval.sha(json.dumps([common.checkout_of(ws), self.session, gate, self.key.casefold()]))[:32]
        self.why = None

    def standing(self):
        # newest first; one from a clock that was set back since is over too
        found, now = [], time.time()
        for f in folder().glob(f'{self.name}.*'):
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                held = json.loads(common.read_record(f, MOST_RECORD) or '')
                code = f.name.rpartition('.')[2]
                if held['at'] <= now < held['at'] + DAY and held['line'] == line_for(self.gate, self.key, self.head, self.session, code):
                    found.append({**held, 'code': code, 'file': f})
        return sorted(found, key=lambda a: -a['at'])

    def held(self):
        return next((a for a in self.standing() if self.act and a['act'] == self.act), None)

    def printed(self):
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
