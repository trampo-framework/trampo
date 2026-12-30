#!/usr/bin/env python3
import collections
import contextlib
import fcntl
import fnmatch
import functools
import glob
import hashlib
import itertools
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

if __name__ == '__main__':
    try:
        import compiled
        compiled.use(sys.path[0])
    except Exception:
        pass
    import intime
    intime.answer(sys.argv[1] if len(sys.argv) > 1 else '')

import approval
import binding
import common
import event
import intime
import pushcheck
import python_version
import shellread
import slot
import version_notice
import window
from untrusted import shown

FILE_TOOLS = {'Write': 'file_path', 'Edit': 'file_path', 'MultiEdit': 'file_path', 'NotebookEdit': 'notebook_path'}
SHELL_TOOL = re.compile(r'^(?i:bash|powershell)$|^(?:mcp__.*__)?ctx_(?:execute|execute_file|batch|batch_execute)$')
DECLARES = re.compile(r'(?<!\w)TRAMPO_USER\s*=')
MACHINE_RECORDS = ('user', 'areas', 'pinned', 'versions', 'branches', 'sittings', 'bound', 'open-asks')
DECLARED_FILES = ['trampo/user', 'trampo/areas', 'trampo/bound']
GIT_CONFIG_FILES = [r'\.git/config', r'\.gitconfig', r'\.config/git/config']
ASK_FILE = re.compile(r'state/ask/([\w.-]+)')
HOOK_RECORD = r'state/(?:proof(?![\w-])\S*|p\S*[*?]\S*)'


def after_first(program, ends=r';&|\n'):
    # only its first call is tried: a later one in the same part has no more to show
    return rf'(?:\A|[{ends}])(?>[^{ends}]*?(?<![\w-]){program}\b)[^{ends}]*'


REMOVES = re.compile(after_first('(?:rm|unlink|shred|rmdir)') + '(?:' + HOOK_RECORD + r'|\.trampo(?:/state)?/?(?=\s|$))')
WRITE_PROGRAMS = ('touch', 'mkdir', 'mv', 'cp', 'ln', 'rm', 'rmdir', 'unlink', 'shred', 'tee', 'install', 'dd', 'truncate', 'unzip', 'rsync')
FIND_ACTS = ('-delete', '-exec', '-execdir', '-ok', '-okdir')
WRITE_CALLS = ('remove', 'rmtree', 'removedirs', 'rename', 'replace', 'makedirs', 'write_text', 'write_bytes', 'copy', 'copy2',
               'copyfile', 'copytree', 'move', 'rmSync', 'rmdirSync', 'unlinkSync', 'mkdirSync', 'renameSync', 'copyFileSync',
               'writeFileSync', 'appendFileSync', 'writeFile', 'appendFile', 'rm', 'unlink', 'mkdir', 'rename')
AGENT_STATE = r'(?:state/agent-[\w.-]+|\.trampo/agents/[\w.-]+|sessions/agents/[\w.-]+)'


def jsonl_under(folder):
    # from the last time the word names the folder, so that a word that repeats it is read once
    again = f'(?!{folder}/)' if shellread.in_one_run(folder) else ''
    return rf'''{folder}/(?:{again}[^\s;&|<>"'])*\.jsonl'''


LEDGER_FILE = jsonl_under('telemetry/events')
PROPOSAL = re.compile(r'proposals/([\w.-]+)\.md')
SETS_HOME = re.compile(r'(?<!\w)(?:home|claude_config_dir|pi_coding_agent_dir)\b[\]\s]*=(?!=)')
STUB_NAME = re.compile(r'pre-push|prepare-commit-msg', re.I)
STUB_TEXT = r'hooks/(?:pre-push|prepare-commit-msg)'
PATH_WORD = re.compile(r'''[^\s;&|<>"'=()]+''')
DESCRIBES = re.compile(r'[A-Za-z]+-\d+|[A-Za-z]{5,}')
RELATIVE_JSONL = re.compile(r'''(?<![^\s;&|<>"'=()])[^\s;&|<>"'=()]+\.jsonl''', re.I)


def file_tool_path(tool, given):
    key = FILE_TOOLS.get(tool, '')
    return given.get(key) or (given.get('file_path') if key == 'path' else None)


UNICODE_SPACES = re.compile('[\u00a0\u2000-\u200a\u202f\u205f\u3000]')


def normal_path(raw, cwd):
    if not isinstance(raw, str):
        return None
    path = UNICODE_SPACES.sub(' ', raw)
    path = path[1:] if path.startswith('@') else path
    if path == '~' or path.startswith('~/'):
        path = os.path.expanduser('~').rstrip('/') + '/' + path[2:]
    if path.startswith('file://'):
        try:
            url = urlsplit(path)
        except ValueError:
            return None
        if url.netloc.lower() not in ('', 'localhost') or '%2f' in url.path.lower():
            return None
        path = unquote(url.path)
    return os.path.abspath(os.path.join(cwd, path)) if path and '\0' not in path else None


def shell_texts(tool, given):
    # each on its own, since no quote crosses from one to the next
    if not SHELL_TOOL.match(tool) or tool.lower() == 'powershell':
        return []
    code = given.get('code') if str(given.get('language') or 'shell').lower() in JOINS_LINES else ''
    batch = [c.get('command') if isinstance(c, dict) else c for c in given.get('commands') or []]
    return [str(text) for text in (given.get('command'), code, *batch) if text]


def shell_text(tool, given):
    if not SHELL_TOOL.match(tool):
        return None
    batch = [str(c.get('command', '') if isinstance(c, dict) else c) for c in given.get('commands') or []
             if isinstance(c, (dict, str))]
    return '\n'.join([str(given.get('command') or ''), str(given.get('code') or ''), *batch]).strip()


JOINS_LINES = ('shell', 'bash', 'sh', 'zsh')


def joined_call(data):
    # a backslash continues no line in PowerShell, and another language has quotes and comments of its own
    tool, given = str(data.get('tool_name') or ''), data.get('tool_input') or {}
    if not SHELL_TOOL.match(tool) or tool.lower() == 'powershell':
        return None
    shell = str(given.get('language') or 'shell').lower() in JOINS_LINES
    one = {k: v if k == 'code' and not shell else each_text(v, shellread.joined) for k, v in given.items()}
    return {**data, 'tool_input': one} if one != given else None


def each_text(v, change):
    return (change(v) if isinstance(v, str) else {k: each_text(x, change) for k, x in v.items()} if isinstance(v, dict)
            else [each_text(x, change) for x in v] if isinstance(v, list) else v)


SPELLED_WORD = re.compile(r'''[^\s;&|<>"'=(),`]+''')
KEPT_NAMES = re.compile(rf'(?i)(?:telemetry/events|\.trampo/state|trampo/(?:{"|".join(MACHINE_RECORDS)})(?![\w-]))[\w./-]*')
FOLDS_CASE = os.path.exists(__file__.swapcase())


def one_spelling(text, cwd):
    # `a//b`, `a/./b` and `a/x/../b` name one file, and on some disks so do `a` and `A`; the `://` of an address stays
    led, base = {}, os.path.realpath(cwd)

    def leads_to(folder):
        # through a link into a workspace, as `/var` is one on a Mac; the `..` after a link is beside its target
        full = os.path.join(base, os.path.expanduser(folder) if folder.startswith('~/') else folder)
        real = os.path.realpath(full) if len(full) <= shellread.LONGEST_PATH else ''
        return real if real and real.lstrip('/') != os.path.normpath(full).lstrip('/') and common.find_workspace(real) else None

    def short(word):
        address, path = re.match(r'([^/]*:/(?=/))?(.*)', word[0], re.S).groups()
        names = []
        if '/' not in path:
            return word[0]
        for name in path.split('/'):
            if name == '..' and names and names[-1] != '..' and not re.match(r'~|.*[$*?{\[]', names[-1]):
                names.pop()
            elif name not in ('', '.'):
                names.append(name)
        folder, last = os.path.split(path)
        folder, last = (path, '') if last in ('', '.', '..') else (folder, last)
        led[folder] = led[folder] if folder in led else leads_to(folder)
        if led[folder]:
            return (address or '') + f'{led[folder]}/{last}'
        start = '/' if path[0] == '/' else './' if path.startswith('./') and names[:1] != ['..'] else ''
        return (address or '') + (start + '/'.join(names) + ('/' if names and path[-1] == '/' else '') or '.')
    said = SPELLED_WORD.sub(short, text)
    return KEPT_NAMES.sub(lambda m: m[0].lower(), said) if FOLDS_CASE else said


def respelled(data):
    given = data.get('tool_input') or {}
    cwd = data.get('cwd') or os.getcwd()
    one = each_text(given, lambda text: one_spelling(text, cwd)) if SHELL_TOOL.match(str(data.get('tool_name') or '')) else given
    return {**data, 'tool_input': one} if one != given else None


def misread_calls(data):
    said = (said for text in shell_texts(str(data.get('tool_name') or ''), data.get('tool_input') or {}) for said in shellread.as_shells_read(text))
    return [{**data, 'tool_input': {'command': text, 'reread': True}} for text in dict.fromkeys(said)]


class Place:
    # kept as names, so that a step costs its own names only; `links` reads as os.path.realpath does, else as abspath

    def __init__(self, path, links=True):
        self.links, self.names, self.size = links, [], 0
        self.go(path)

    def go(self, word):
        word = os.path.expanduser(word)
        if word.startswith('/'):
            self.names, self.size = [], 0
        for name in word.split('/'):
            if name == '..' and self.names:
                self.size -= len(self.names.pop()) + 1
            elif name not in ('', '.', '..'):
                self.names.append(name)
                self.size += len(name) + 1
                # a longer path names nothing on any disk, so no link
                if self.links and self.size <= shellread.LONGEST_PATH and os.path.islink(str(self)):
                    self.names = [n for n in os.path.realpath(str(self)).split('/') if n]
                    self.size = sum(len(n) + 1 for n in self.names)
        return self

    def then(self, word=''):
        out = Place('', self.links)
        out.names, out.size = [*self.names], self.size
        return out.go(word)

    def leads(self, word, folder):
        # a place too long for any disk is copied for no word that can't shorten it
        stays = self.size > shellread.LONGEST_PATH and not word.startswith(('/', '~')) and '..' not in word.split('/')
        names = self.names if stays else self.then(word).names
        return len(names) > len(folder.names) and names[:len(folder.names)] == folder.names

    def __str__(self):
        return '/' + '/'.join(self.names)


def places_from(at, folder):
    key, way = folder, []
    while key not in at:
        way.append(key)
        key = key.rpartition('/')[0]
    for key in reversed(way):
        at[key] = [p.then('./' + key.rpartition('/')[2]) for p in at[key.rpartition('/')[0]]]
    return at[key]


def within(path, top):
    path, top = Path(os.path.realpath(path)), Path(os.path.realpath(top))
    for up in (path, *path.parents):
        if up == top or (up.name.casefold() == top.name.casefold() and up.exists() and top.exists() and os.path.samefile(up, top)):
            return path.relative_to(up)
    return None


def inside(path, top):
    return within(path, top) is not None


def transcript_of(data):
    try:
        return common.plain_text(data.get('transcript_path') or '', 'replace')
    except OSError:
        return ''


def person_rows(data):
    try:
        return approval.person_rows(data.get('transcript_path') or '')
    except OSError:
        return ''


# with the longest wait of each hook these stay under its limit in hooks.json
MARK_SECONDS, SECRET_SECONDS, GATE_SECONDS, PUSH_SECONDS, STOP_SECONDS, TURN_SECONDS = 1.0, 2.5, 6.0, 4.0, 6.0, 15.0
# a second reading that is not done by then is dropped, so that the push check still runs
JOINED_BY = 10.0
MOST_WORKSPACES = 5
CROWDED = (f'more than {MOST_WORKSPACES} folders above this call or named in it hold a workspace.yaml, too many to ask each in time, and leaving '
           'one out could leave out the real workspace. Split the command, or name fewer of these folders in it: ')


class OutOfTime(BaseException):
    # no Exception, so that no check inside a workspace's turn takes it for a failure of its own and goes on
    pass


# within the limits in hooks.json of the gate, the needs-you check and the sync gate
GATE_ENDS, ASK_ENDS, SYNC_ENDS, NOTE_SECONDS = 13.5, 9.0, 18.0, 1.0
USE_SECONDS = 3


def decided(ends, check):
    # logs and notes wait until the answer is known, and what is not written in time is left out
    began, common.LATER = time.monotonic(), []
    try:
        return check()
    finally:
        later, common.LATER = common.LATER, None

        def write():
            for each in later:
                with contextlib.suppress(Exception):
                    each()
        with contextlib.suppress(OutOfTime):
            limited(min(NOTE_SECONDS, ends - (time.monotonic() - began)), write)


def limited(seconds, call):
    # by a signal, so that it also stops a wait on a pipe or a program
    def stop(*_):
        raise OutOfTime()
    began, outer = time.monotonic(), signal.getitimer(signal.ITIMER_REAL)[0]
    before = signal.signal(signal.SIGALRM, stop)
    try:
        try:
            # it fires again each second, or a check that waits once more while it cleans up would never end
            signal.setitimer(signal.ITIMER_REAL, max(seconds, 0.05), 1)
            return call()
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
        if outer:
            signal.setitimer(signal.ITIMER_REAL, max(outer - (time.monotonic() - began), 0.05), 1)


def also_asked(ws, cwd, path=None):
    # none of their files is read here: in_turn reads each in that workspace's own share of the time
    bound = guarded(None, 'bound', lambda: common.bound_workspace(cwd))
    found = [*common.workspaces_above(cwd, *([path] if path else [])), *([bound] if bound else [])]
    others = {common.folder_id(w): w for w in found if not ws or common.folder_id(w) != common.folder_id(ws)}
    return list(others.values())[:MOST_WORKSPACES]


def judges(data, ws, cwd, path=None, named=()):
    # those that judge the whole call, then those it touches nowhere, which judge its gated actions and its secrets
    whole = {}
    for w in (*([ws] if ws else []), *also_asked(ws, cwd, path), *named):
        whole.setdefault(common.folder_id(w), w)
    far = [w for w in common.seen_in(data.get('session_id')) if common.folder_id(w) not in whole and os.path.exists(w / 'workspace.yaml')]
    # the earliest are kept, so that folders made later crowd none of them out
    return list(whole.values()), far[:MOST_WORKSPACES]


def in_turn(seconds, ws, others, ask, missed=None, raises=False):
    missed, failed = [] if missed is None else missed, None
    if not others:
        return ask(ws) if ws else None
    turns = [*([ws] if ws else []), *others]
    missed[:] = turns

    def turn(w):
        return ask(w) if common.small_settings(w) and (w == ws or common.names_a_workspace(w)) else None
    seconds = min(seconds, signal.getitimer(signal.ITIMER_REAL)[0] or seconds)
    # a long read cannot be stopped midway, and the time it overruns is not taken from the others
    ends, least = time.monotonic() + seconds, seconds / len(turns)
    while turns and time.monotonic() < ends:
        late = []
        for n, w in enumerate(turns):
            try:
                said = limited(max((ends - time.monotonic()) / (len(turns) - n), least), lambda: turn(w))
            except (Exception, OutOfTime) as e:
                late += [w] if isinstance(e, OutOfTime) else []
                failed = failed or (e if isinstance(e, Exception) else None)
                said, row = None, {'hook': 'workspace', 'skipped': str(w), 'error': type(e).__name__}
                try:
                    limited(0.2, lambda: common.hook_log(w, row))
                except (Exception, OutOfTime):
                    pass
            else:
                missed.remove(w)
            if said:
                return said
        turns, least = late, 0
    if raises and turns:
        intime.LATE[:] = turns
        raise OutOfTime()
    if raises and failed:
        raise failed
    return None


def subject_of(ws, sid):
    return common.first_subject(ws, sid)


class Reading:
    def __init__(self):
        self.yeses, self.waits, self.asks, self.unnamed, self.uses = [], {}, [], None, []


READING = []


UNRECORDED = 'the approval could not be recorded, so it opens nothing: '


def approve(ws, sid, line):
    # returns why it is not on record: what no record holds opens nothing
    if READING:
        READING[0].yeses.append((ws, sid, line))
        return None
    try:
        common.append(ws, sid, {'ev': 'approve', **line})
        binding.keep_first(ws, line)
        return None if window.tie(ws, sid, line, slots_opened(line)) else UNRECORDED + 'the hook could not keep its own record of it'
    except (OSError, SystemExit) as e:
        return UNRECORDED + shown(getattr(e, 'strerror', None) or e, 500)


def slots_opened(line):
    # the slot runner sees the arguments and not the command, so it is told which calls the line opened
    cmd = shell_text(str(window.CALL.get('tool_name') or ''), window.CALL.get('tool_input') or {}) if line.get('code') else None
    found = [slot_call(words) for _, words in shellread.calls(cmd)] if cmd else []
    return [[w for w in call[2:] if w != '--rows'] for call in found if call]


UNRECORDED_YES = []


def open_line(ws):
    return f'python3 -B {shlex.quote(str(common.HERE / "event.py"))} open --ws {shlex.quote(str(ws))} --kind <kind> --subject <subject>'


def record(ws, session, **fields):
    here = common.active(ws, session)
    return approve(ws, here[0], fields) if here else None


def ask(ws, data, gate, key, text, **fields):
    also, since, action, used = fields.pop('also', ()), fields.pop('since', 0), fields.pop('action', ()), fields.pop('used', ())
    accept, seen, home = fields.pop('accept', None), fields.pop('seen', {}), fields.pop('home', ws)
    cfg, anywhere = approval.approved_config(ws), fields.pop('anywhere', False)
    # a yes from another window is what such a command could type
    anywhere = anywhere and not common.same(gate, common.TYPING)
    asked = window_ask(ws, data, gate, key, cfg, fields.get('head'), action) if anywhere and window.on(cfg) else None
    approval.keep_folder(ws, data.get('transcript_path'))
    pending = [line for reading in READING for w, _, line in reading.yeses if w == ws]
    fits, line = binding.reader(ws, gate, key, fields.pop('outside', None), pending), binding.line_for(gate, key)
    why, by, via, ref, proof = approval.decide(ws, key, person_rows(data), text, cfg, also=also, since=since, action=action, accept=accept, fits=fits, line=line, windows=asked,
                                               lasts=approval.CONTROL_YES_LASTS if gate == 'control file' else None)
    if window.on(cfg):
        window.begin(ws)
    if not why and (proof.get('msg_sha') in used or proof.get('msg_at') in used or ref in used):
        why = (f'that yes for {key} was already used, or given at another state of it: an approver types a new yes naming {key} '
               'for what it is now')
    if not why:
        why = record(home, data.get('session_id'), gate=gate, by=by, via=via, ref=ref, key=key, asker=data.get('session_id') if proof.get('code') else None,
                     **{'sitting': data.get('session_id'), **proof}, **fields, **seen, **{binding.MARK: True})
        if not why and gate == 'control file' and not common.active(home, data.get('session_id')):
            UNRECORDED_YES.append(f'The yes for {key} opened this change, but no approval was recorded: this session is not open in the workspace {home}. Open it first '
                                  f'({open_line(home)}) and make the change again there, or its commit has no approve record to cite')
    if asked and READING and (not why or common.is_approver(ws, common.identity(ws), cfg)):
        READING[0].asks.append((asked, why, proof.get('code')))
    return why


def window_ask(ws, data, gate, key, cfg, head, action):
    return window.Ask(ws, data, gate, key, slot.head_of(ws, key) if gate == event.OWNER_GATE else head, action)


NOT_A_WORD = re.compile(r'\d?>&\s*\d(?=[\s;&|)]|$)|\d?>>?\s*[^\s;&|<>()"\']+')


def names_team_branch(cmd):
    # only `prepush.py branch <workspace>`, spelled out, is known to choose nothing
    for _, toks in shellread.calls(NOT_A_WORD.sub(' ', shellread.live(cmd))) if 'prepush' in cmd and 'branch' in cmd else ():
        at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'prepush.py'), None)
        rest = toks[at + 1:] if at is not None else ['install']
        if rest and rest[0] not in ('install', 'run', 'adopt', 'message') and (len(rest) > 2 or 'xargs' in toks or re.search(r'[$`*?{\[]', ' '.join(rest))):
            return True
    return False


def leads_into(path, top):
    # following links costs time for each folder of the path, and a path that isn't there leads nowhere by another name
    return f'{path}/'.startswith(f'{top}/') or os.path.lexists(path) and inside(path, top)


def takes_away(cmd, cwd, kept):
    # by where each command runs, as for a control file; the folder that holds it counts too
    placed = [found for read in (shellread.placed_within, shellread.placed_if_cd_fails) for found in read(cmd, cwd)]
    gone = {os.path.normpath(os.path.join(at, os.path.expanduser(p))) for folder, toks in placed for at, p in removals(folder or '', toks)}
    return any(re.search(r'[*?[]', g) and fnmatch.fnmatch(str(kept), g) or f'{kept}/'.startswith(f'{g}/') or leads_into(g, kept)
               or os.path.lexists(g) and inside(kept, g) for g in gone if os.path.isabs(g) and len(g) <= shellread.LONGEST_PATH)


def declared_why(cmd, path, cwd='/'):
    said = ('who is at the keyboard, which folders are working areas, which branch is the team branch, where each sitting\'s transcript is and which ask each code answers are declared by a '
            f'person or the runtime, in {common.config_dir()}: the assistant never writes them. Ask the person to do it')
    if path and inside(path, common.config_dir()):
        return said
    if cmd and (DECLARES.search(shellread.live(cmd)) or shellread.shell_write(cmd, DECLARED_FILES)
                or shellread.shell_write(cmd, [str(common.config_dir() / n) for n in ('user', 'areas')])
                or shellread.shell_write(cmd, [r'trampo/(?:pinned|versions|branches|sittings|bound|open-asks)(?:/[^\s;&|<>"\']*)?'], raw=True)
                or takes_away(cmd, cwd, common.config_dir())
                or re.search(r'trampo/(?:pinned|sittings|bound|open-asks)(?![\w-])', cmd) and writer_named(cmd)
                or any(folder and leads_into(folder, common.config_dir()) for folder, _ in shellread.placed_within(cmd, cwd))
                and (writer_named(cmd) or shellread.shell_write(re.sub(r'\d?>(?:&\s*\d|\s*/dev/null)', '', cmd), [r'(?:sittings/|bound/|open-asks/)?[\w.-]+'], raw=True))
                or names_team_branch(cmd)):
        return said
    if cmd and (shellread.sets_git_name(cmd) or shellread.shell_write(cmd, GIT_CONFIG_FILES, raw=True)):
        return ('who is at the keyboard is the git user name, declared by a person: the assistant never changes it, in the '
                'repository, the global config or the files behind them. Ask the person to do it')
    return None


POWERSHELL_READS = re.compile(r'^\s*(?:get-content|select-string|type|cat|gc|get-childitem|gci|ls|dir|test-path)\b[^>|;&]*$', re.I)
PROOF_NAMED = re.compile(r'state[\\/]+(?:proof|p\S*[*?])', re.I)


def folds(folder):
    for up in (Path(folder), *Path(folder).parents):
        other = up.name.swapcase()
        if other == up.name or not up.exists():
            continue
        try:
            return os.path.samefile(up, up.parent / other)
        except OSError:
            return False
    return False


def writer_named(cmd):
    # quotes and backslashes join what the shell joins: "t"ouch and t\ouch both run touch
    bare = re.sub(r'''[\\"']''', '', cmd)
    toks = re.findall(r'[^\s;&|()<>`{}$=:.,\[\]]+', bare)
    acts = {'find': '|'.join(FIND_ACTS), 'sed': r'-[a-zA-Z]*i\S*|--in-place\S*', 'tar': r'-[a-wyzA-Z]*x[a-zA-Z]*|--extract|--get'}
    last = {program: max((i for i, w in enumerate(toks) if re.fullmatch(act, w)), default=-1) if program in bare else -1 for program, act in acts.items()}
    calls = shellread.INTERPRETER.search(cmd)
    for i, tok in enumerate(toks):
        name = tok if '/' not in tok else ('' if re.search(r'state/p', tok, re.I) else tok.rsplit('/', 1)[1])
        name = name[1:] if name[:1] == '-' and name[1:] in WRITE_PROGRAMS else name
        if name in WRITE_PROGRAMS or (calls and name in WRITE_CALLS) or last.get(name, -1) > i \
                or (name == 'tar' and i + 1 < len(toks) and re.fullmatch(r'[a-wyzA-Z]*x[a-zA-Z]*', toks[i + 1])):
            return True
    return False


def with_records_marked(cmd):
    # in a long word that names the folder many times, HOOK_RECORD would take the square of its length
    def respelled(m):
        end = max(m[0].rfind('*'), m[0].rfind('?')) + 1
        return m[0][:end] + re.sub(r'(?i)state(?=[\\/]+p(?!roof(?![\w-])))', 'stote', m[0][end:])
    return re.sub(r'\S{256,}+', respelled, cmd)


def records_why(ws, cmd, path, tool='', cwd='/'):
    asks = common.state_dir(ws) / 'ask'
    names = {f.name for f in approval.bridge_files(ws)} | set(ASK_FILE.findall(cmd or ''))
    if (path and inside(path, asks)) or (cmd and names and shellread.shell_write(cmd, sorted(names))) \
            or cmd and (shellread.shell_write(cmd, [r'state/ask(?![\w-])\S*'], raw=True) or asks.exists() and takes_away(cmd, cwd, asks)):
        return ('the ask-a-person records are written only by the team\'s bridge adapter: an answer a session could write '
                'would be a yes it gave itself. Read them, never write them')
    state = common.state_dir(ws)
    case = re.I if folds(state) else 0
    marked = with_records_marked(cmd or '')
    powershell = tool.lower() == 'powershell' and cmd and (PROOF_NAMED.search(marked) or re.search(r'(?i)state[\\/]+proof', cmd)) \
        and not all(POWERSHELL_READS.match(seg) for seg in re.split(r'[;\n]|\|\||&&', cmd) if seg.strip())
    if (path and inside(path, common.proof_dir(ws))) or powershell \
            or (cmd and ((re.search(HOOK_RECORD, marked, case) and writer_named(cmd))
                         or shellread.shell_write(marked, [f'(?i:{HOOK_RECORD})' if case else HOOK_RECORD], raw=True)
                         or re.search(REMOVES.pattern, marked, case))):
        return ('the record of who wrote a QA report and the snapshot of the card check are written only by the hooks '
                'and checks that read them: a record the session could write or remove would prove nothing. Read them, never change them')
    if (path and ((inside(path, state) and Path(path).name.startswith('agent-')) or inside(path, state.parent / 'agents')
                  or inside(path, Path(ws) / 'sessions' / 'agents'))) \
            or (cmd and shellread.shell_write(cmd, [AGENT_STATE], raw=True)):
        return ('an unattended agent\'s state is written only by its own tick and by agent.py: a worker leaves its commit, '
                'proof or question as files in its record and says so with agent.py handover <agent> <item>')
    return None


def given_transcripts(data):
    p = data.get('transcript_path')
    return [os.path.realpath(p)] if isinstance(p, str) and os.path.isabs(p) and p.lower().endswith('.jsonl') else []


def transcripts_why(cmd, path, cwd, data=None):
    # only .jsonl files: the runtime keeps other files of its own in the same folders, and sessions write those
    said = 'the runtime writes its own transcripts, and a person\'s yes is read from them: a session never writes one'
    given = given_transcripts(data or {})
    tops = {os.path.realpath(t) for t in approval.transcripts_dirs()}
    beside = {os.path.dirname(g) for g in given}
    # case is ignored throughout: a file system that ignores it opens the same file under another spelling
    under, files, flat = tuple(t.lower() + os.sep for t in tops), {g.lower() for g in given}, {b.lower() for b in beside}

    def guarded(p):
        resolved = str(here.then(p)).lower()
        return resolved.endswith('.jsonl') and (resolved in files or os.path.dirname(resolved) in flat or resolved.startswith(under))
    here = Place(cwd)
    if path and guarded(os.path.abspath(path)):
        return said
    if not cmd:
        return None
    roots = {s for t in tops for s in (str(t), os.path.realpath(t))}
    names = [jsonl_under(t) for t in (*map(re.escape, roots), r'\.claude/projects')]
    names += [re.escape(b) + r'''/[^/\s;&|<>"']*\.jsonl''' for b in beside]
    names += [re.escape(g) for g in given]
    names += [re.escape(t) for t in dict.fromkeys(RELATIVE_JSONL.findall(cmd)) if guarded(t)]
    return said if shellread.shell_write(cmd, [f'(?i:{n})' for n in names], raw=True) else None


def stub_why(ws, cmd, path, cwd):
    said = ('git\'s hook is installed by the session start step, or by a person: it names where the runtime\'s transcripts '
            'are read, so a session never writes it, and never runs its installer with a home or config folder of its own')
    flat = re.sub(r'''['"\\]''', '', shellread.spoken(cmd)).lower() if cmd else ''
    if SETS_HOME.search(flat) and 'prepush' in flat and 'install' in flat:
        return said
    bare = re.sub(r'''['"\\]''', '', cmd or '').casefold()
    if (path and re.search(STUB_TEXT + '$', os.path.realpath(path).casefold())) or shellread.shell_write(bare, [STUB_TEXT], raw=True):
        return said
    try:
        import prepush
    except Exception:
        return None
    passing = prepush.passing(ws) if re.search('|'.join(prepush.HOOK_NAMES), f'{bare} {path or ""}') else []
    name = re.compile('|'.join([STUB_NAME.pattern] + passing), re.I)
    if not name.search(f'{bare} {path or ""}'):
        return None
    cmd = bare
    try:
        # case folded as the file system may fold it
        stubs = {os.path.realpath(folder / n).casefold() for folder in prepush.guarded(ws) for n in prepush.STUBS}
        stubs |= {os.path.realpath(prepush.hooks_dir(ws) / n).casefold() for n in passing}
    except Exception:
        return None

    here = Place(cwd)

    def is_stub(p):
        return str(here.then(p)).casefold() in stubs
    if path and is_stub(os.path.abspath(path)):
        return said
    named = [re.escape(t) for t in dict.fromkeys(PATH_WORD.findall(cmd or '')) if name.search(t) and is_stub(t)]
    return said if named and shellread.shell_write(cmd, [f'(?i:{n})' for n in named], raw=True) else None


def script_note(named):
    return ('. This line runs an interpreter with a write call, and an interpreter on this line could write any file the '
            'line names, so the call is refused whatever the rest of it does. If the interpreter writes another file, run '
            f'it and the command that names {named} as separate calls, or write a text that only names it with the file tool')


# any other field, or another tool, may join texts or bring a shell with quotes of its own
ONE_COMMAND = {'command', 'description', 'timeout', 'run_in_background', 'dangerouslyDisableSandbox'}


def one_command(tool, given):
    return tool.lower() == 'bash' and set(given) <= ONE_COMMAND and isinstance(given.get('command'), str)


def ledger_why(ws, cmd, path, one=False):
    cmd = shellread.messages_apart(cmd) if cmd and one else cmd
    if (path and inside(path, Path(ws) / 'telemetry' / 'events')) or (cmd and shellread.shell_write(cmd, [LEDGER_FILE], raw=True)):
        why = ('the session ledger is written only by event.py and by the hooks that read a person\'s yes: a line a session '
               'wrote itself, an approve line most of all, would be a yes it gave itself. Read it, never write it')
        if cmd and shellread.text_only(cmd, [LEDGER_FILE], raw=True):
            why += script_note('the ledger')
        return why
    return None


def control_patterns(ws):
    roots = '|'.join(f'(?<={re.escape(str(r))}/)' for r in {Path(ws), Path(os.path.realpath(ws))})
    out = []
    for rel in (f for f in approval.CONTROL_FILES if f not in approval.INSTRUCTIONS):
        out.append((approval.control_label(rel), rf'(?i:(?<![\w.-]){re.escape(rel if rel.startswith(".") else Path(rel).name)})'))
    folders = {}
    for d in approval.CONTROL_DIRS:
        start = r'(?<![\w.-])' if d.startswith('.') else rf'(?:(?<=[\s"\'=<>(])|(?<=\./)|{roots})'
        folders[f'{d}/'] = rf'(?i:{start}{re.escape(d)}/)'
    return out, folders


SKILLS = r'(?i:(?<![\w.-])\.(?:claude|agents)/skills/)'
SKILL_PATH = re.compile(SKILLS + r'[^\s;&|<>"\']*')


INSTRUCTION_PATH = re.compile(rf'(?i)(?<![^\s;&|<>"\'=(),])[^\s;&|<>"\'=(),]*(?<![\w.-])(?:{"|".join(map(re.escape, approval.INSTRUCTIONS))})(?![\w-]|\.\w)')


# what a program does to a link it writes onto: opens the file it leads to, or puts another file in its place
OPENS, REPLACES = ('tee', 'truncate', 'dd', 'curl', 'wget', 'cp'), ('ln', 'mv', 'install', 'rsync', 'sed', 'perl')
REDIRECT = '\1'
INTO = {'-t', '--target-directory'}
UNPLACED = ('the path of the folder this command changes to is too long to tell which instruction file (AGENTS.md, CLAUDE.md) it writes. Give `cd` a '
            'short path, or name the file by its full path, and run it again')


MAY_OPEN = re.compile(rf'>|(?<![\w-])(?:{"|".join(OPENS)})(?![\w-])')


def led_to_control(ws, path):
    # the look at the checkouts asks git, and a control file's own path is read by its name elsewhere
    real = os.path.realpath(path)
    if not any(approval.control_label(real[m.end():]) for m in re.finditer('/', real)):
        return None
    tops = [f'{top}/' for top in (os.path.abspath(ws), *approval.checkouts(str(ws))) if path.startswith(f'{top}/')]
    return None if any(approval.control_label(path[len(top):]) for top in tops) else approval.control_at(ws, real)


def opened_to_write(toks):
    ends = [n for n, tok in enumerate(toks) if tok == REDIRECT]
    beside = {at for n in ends for at in (n, n + 1, *([n - 1] if n and toks[n - 1].isdigit() else []))}
    rest = [tok for n, tok in enumerate(toks) if n not in beside]
    rest = rest[shellread.program_at(rest):] or ['']
    program, (opts, paths) = os.path.basename(rest[0]), shellread.options(rest[1:], INTO)
    out = [toks[n + 1] for n in ends if n + 1 < len(toks)]
    if program == 'cp':
        into = [opts[o] for o in INTO if o in opts] or paths[-1:]
        out += [path for d in into for path in (d, *(os.path.join(d, os.path.basename(p)) for p in paths))]
    elif program == 'dd':
        out += [p[3:] for p in paths if p.startswith('of=')]
    elif program in ('tee', 'truncate'):
        out += paths
    elif program in ('curl', 'wget'):
        out += [path for option, path in zip(rest, rest[1:]) if option in ('-o', '-O')]
    return out


def instruction_writes(ws, cmd, cwd, read=shellread.placed_within):
    bare = re.sub(r"""[\\"']""", '', cmd).casefold()
    if not any(f.casefold() in bare for f in approval.INSTRUCTIONS):
        if not MAY_OPEN.search(cmd):
            return []
    # a redirect stands as a word of its own, since placed_within() leaves redirects out
    line = re.sub(r'[&<]?>+[|&]?(?!\()', f' {REDIRECT} ', shellread.joined_outputs_split(cmd) + shellread.downloads_spelled_out(cmd))
    whole = shellread.write_texts(cmd)
    piped = shellread.PIPED_TO_A_RUNNER.search(cmd)
    placed = [(folder, toks, whole if piped else None) for folder, toks in read(line, str(cwd))]
    # a heredoc may hold another language: its paths count from the last folder
    placed += [(placed[-1][0] if placed else str(cwd), [body], whole) for body in shellread.split_heredocs(line)[1] if placed or read is shellread.placed_within]
    values, gone, out = {}, set(), []
    for folder, toks, text in placed:
        values.update([('PWD', '$PWD' if not folder or shellread.too_long(folder) else folder), *(t.split('=', 1) for t in toks if re.match(r'\w+=', t))])
        # what a shell is given is judged on its own, and what is printed or recorded is no command
        said = text is None and (shellread.ONLY_READS.search(' '.join(toks)) or shellread.COMMIT.search(' '.join(toks)))
        given = set(shellread.texts_to_run(toks))
        toks = [re.sub(r'\$\{?(\w+)\}?', lambda m: values.get(m[1], m[0]), t) for t in toks if t not in given and not (said and re.search(r'\s', t))]
        words = toks[shellread.program_at(toks):] or ['']
        program = os.path.basename(words[0])
        command = shellread.Split(' '.join(toks).replace(REDIRECT, '>')) if text is None else text
        at = lambda word: os.path.normpath(os.path.join(folder, os.path.expanduser(word)))
        if folder is not None and (program in ('rm', 'unlink', 'mv') or words[:2] in (['git', 'rm'], ['git', 'mv']) and not {'--cached', '-n', '--dry-run'} & set(words)):
            gone.update(map(at, words[1:]))
        for path in map(at, opened_to_write(toks)) if folder is not None and not shellread.too_long(folder) else ():
            out.append({None if path in gone else led_to_control(ws, path)})
        for word, redirected in dict.fromkeys((m[0], n > 0 and toks[n - 1] == REDIRECT) for n, t in enumerate(toks) if folder is not None for m in INSTRUCTION_PATH.finditer(t)):
            to = os.path.expanduser(word)
            lost = shellread.too_long(folder) and not os.path.isabs(to)
            path = to if lost else os.path.normpath(os.path.join(folder, to))
            own = UNPLACED if lost else approval.control_at(ws, path)
            target = own if lost else approval.control_at(ws, os.path.realpath(path)) or own
            if not target or not shellread.shell_write(command, [rf'(?<![^\s;&|<>"\'=(,]){re.escape(word)}(?![\w-]|\.\w)'], raw=True):
                continue
            onto = redirected or program in OPENS and not (program == 'cp' and any(re.match(r'-\w*[adPR]|--', t) for t in toks))
            replaced = path in gone or program in REPLACES and not redirected
            out.append({own} if replaced else {target} if onto else {own, target})
    return [labels - {None} for labels in out if labels != {None}]


REMOVERS = ('rm', 'rmdir', 'unlink', 'mv', 'git rm', 'git mv')


def removals(folder, toks):
    rest = toks[shellread.program_at(toks):] or ['']
    program, (opts, paths) = os.path.basename(rest[0]), shellread.options(rest[1:], (*shellread.GIT_VALUE_OPTIONS, *INTO))
    if program == 'git':
        program, paths, folder = ' '.join(['git', *paths[:1]]), paths[1:], os.path.join(folder or '', os.path.expanduser(opts.get('-C', '')))
    if program not in REMOVERS or program.startswith('git') and {'--cached', '-n', '--dry-run'} & set(opts):
        return []
    return [(folder, path) for path in (paths[:-1] if program.endswith('mv') and not INTO & set(opts) else paths)]


def controls_in(ws):
    readable_names = lambda folder: [name for found in next(os.walk(folder), ())[1:] for name in found]
    tops = dict.fromkeys([os.path.abspath(ws), *approval.checkouts(str(ws))])
    held = [(top, os.path.join(top, rel), f'{rel}/' if rel in approval.CONTROL_DIRS else approval.control_label(rel)) for top in tops for rel in
            (*approval.CONTROL_FILES, *approval.CONTROL_DIRS, *(f'{d}/{name}' for d in approval.SKILL_DIRS for name in readable_names(os.path.join(top, d)))) if os.path.lexists(os.path.join(top, rel))]
    labels_of = lambda path: {approval.control_label(path[len(top) + 1:]) for top in tops if path.casefold().startswith(top.casefold() + '/')} - {None}
    @functools.lru_cache(maxsize=None)
    def inside_of(start, wild):
        out = {name.casefold(): (start + name, labels_of(start + name)) for name in (readable_names(start) if wild and labels_of(start + 'x') else ())}
        for top, path, label in held:
            if path.casefold().startswith(start.casefold()):
                name = path.split('/')[start.count('/')]
                out.setdefault(name.casefold(), (start + name, set()))[1].update({label} if start.count('/') > top.count('/') else ())
        return out
    def reached(folder, part):
        start, wild = folder.rstrip('/') + '/', part == '.' or bool(re.search(r'[*?\[]', part))
        names = inside_of(start, wild)
        if not wild:
            return [names.get(part.casefold()) or (start + part, labels_of(start + part))] if os.path.lexists(start + part) else []
        # reading a pattern takes the square of its length, so one longer than any name counts as matching them all
        pattern = '*' if part == '.' or len(part) > 255 else part.casefold().replace('[^', '[!')
        return [names[name] for name in fnmatch.filter(names, pattern) if part[0] == '.' or name[0] != '.']
    return reached


TAKERS = {'clean': ('-e', '--exclude'), 'checkout': ('-b', '-B', '--orphan'), 'switch': ('-c', '-C', '--create', '--force-create', '--orphan'), 'restore': ('-s', '--source'), 'reset': (), 'stash': ('-m', '--message')}
# for all the git commands of one line: the other checks share the hook's time
TAKES_SECONDS = 2.0


def git_takes(ws, folder, toks, ends):
    words = list(toks[shellread.program_at(toks):])
    name = next(iter(shellread.options(words[1:], shellread.GIT_VALUE_OPTIONS)[1]), '') if words and os.path.basename(words[0]) == 'git' else ''
    if name not in TAKERS or time.monotonic() > ends:
        return []
    at = words.index(name, 1)
    folder, given = os.path.join(folder or '', os.path.expanduser(shellread.options(words[1:at], shellread.GIT_VALUE_OPTIONS)[0].get('-C', ''))), words[at + 1:]
    opts, args = shellread.options(given, TAKERS[name])
    has, ref, clean, paths = (lambda *names: not opts.keys().isdisjoint(names)), None, None, []
    if name == 'clean' and has('-f', '--force') and not has('-n', '--dry-run'):
        kept = [*opts.items(), *zip(given, given[1:]), *(word.partition('=')[::2] for word in given)]
        clean, paths = [*(o for o in ('-d', '-x', '-X') if has(o)), *(f'--exclude={value}' for o, value in kept if o in TAKERS[name])], args
    elif name == 'stash' and (not given or given[0] == 'push' or given[0].startswith('-')):
        ref, paths = None if has('-k', '--keep-index') else 'HEAD', args[given[:1] == ['push']:]
        clean = ['-d', '-x'] if has('-a', '--all') else ['-d'] if has('-u', '--include-untracked') else None
    elif name == 'restore' and args and not has('--overlay') and (has('-W', '--worktree') or not has('-S', '--staged')):
        ref, paths = opts.get('-s') or opts.get('--source') or ('HEAD' if has('-S', '--staged') else None), args
    elif name == 'reset' and has('--hard', '--merge'):
        ref = (args or ['HEAD'])[0]
    elif name in ('checkout', 'switch') and has('-f', '--force', '--discard-changes') and '--' not in given[:-1] and len(args) < 2 and not any(os.path.lexists(os.path.join(folder, a)) for a in args) and (args or name == 'checkout'):
        ref = 'HEAD'

    def answer(*question):
        # a missing object is not fetched: the repository's own config names the program that would fetch it
        said = subprocess.run([*common.GIT, '-c', 'core.quotePath=false', '-C', folder, *question, '--', *map(os.path.expanduser, paths)], capture_output=True,
                              timeout=max(0.001, ends - time.monotonic()), env={**os.environ, 'LC_ALL': 'C', 'GIT_NO_LAZY_FETCH': '1'})
        return os.fsdecode(said.stdout) if said.returncode == 0 else ''
    try:
        real = Path(os.path.realpath(folder))
        top = next((str(p) for p in (real, *real.parents) if os.path.lexists(p / '.git')), None)
        if not (ref or clean is not None) or not os.path.isabs(folder) or not os.path.isdir(folder) or top not in approval.checkouts(str(ws)):
            return []
        # a stash with no path takes the whole repository, from any folder of it
        folder = folder if paths or name == 'clean' else top
        found = [(folder, line[13:]) for line in answer('clean', '-n', *clean).splitlines() if line.startswith('Would remove ')] if clean is not None else []
        # a word that starts with a dash would be an option to git, and one of those writes a file
        if ref and ref[0] != '-':
            found += [(top, line) for line in answer('diff-index', '--cached', '--diff-filter=A', '--name-only', '-z', ref + '^{commit}').split('\0') if line]
        return [(where, glob.escape(path)) for where, path in found]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def removed_controls(ws, cmd, cwd):
    placed, ends = [found for read in (shellread.placed_within, shellread.placed_if_cd_fails) for found in read(cmd, cwd)], time.monotonic() + TAKES_SECONDS
    by_git = guarded(ws, 'git_takes', lambda: dict.fromkeys(found for folder, toks in placed for found in git_takes(ws, folder, toks, ends))) or {}
    paths = {**by_git, **dict.fromkeys(found for folder, toks in placed for found in removals(folder, toks) if found[1])}
    reached, real, labels, taken = controls_in(ws) if paths else None, functools.lru_cache(maxsize=None)(os.path.realpath), set(), set()
    for folder, path in paths:
        head, rest = re.match(r'(?s)((?:[^*?\[]*/)?(?:\.\.\Z)?)(.*)', os.path.expanduser(path).rstrip('/')).groups()
        head = os.path.join(os.path.normpath(folder) if folder else '', head)
        if os.path.isabs(head) and len(head) < shellread.LONGEST_PATH and os.path.isdir(head):
            # as typed too: a control folder may be a link that leads out of the workspace
            found = [(at, ()) for at in {os.path.normpath(head), real(head)}]
            for part in os.path.normpath(rest).split('/'):
                found = [f for at, _ in found for f in reached(at, part)]
            labels.update(*(gone for _, gone in found))
            taken.update((label, os.path.relpath(real(at), real(ws))) for at, gone in found if (folder, path) in by_git for label in gone)
    return labels, sorted(taken)


def label_pattern(ws, label):
    if label in approval.INSTRUCTIONS:
        return re.escape(label)
    if label.startswith('skills/'):
        return SKILLS + re.escape(label[len('skills/'):])
    (patterns, folders), folder = control_patterns(ws), approval.folder_of(label)
    return folders[folder] + f'(?i:{re.escape(label[len(folder):].strip())})' if folder else dict(patterns).get(label)


PYTHON_WORDS = re.compile(r'python[\d.]*(?: -[BEIsSu]+)*')
WHOLE_STRING = re.compile(r""" *(?:"[^"$`]*"|'[^']*')""")
QUOTED_DELIMITER = re.compile(r"""-?[ \t]*(["'])(\w+)\1 *""")


def one_script(cmd):
    if len(cmd) > COPY_APART_LIMIT:
        return False
    cmd = cmd.strip()
    head, _, body = cmd.partition('\n')
    before, _, delimiter = head.partition('<<')
    m = QUOTED_DELIMITER.fullmatch(delimiter)
    if m:
        *lines, last = body.split('\n')
        whole = lines and last == m[2] and m[2] not in map(str.strip, lines)
        before = before.rstrip().removesuffix('-')
    else:
        before, _, given = cmd.partition(' -c ')
        whole = '\n' not in before and WHOLE_STRING.fullmatch(given)
    return bool(whole and PYTHON_WORDS.fullmatch(' '.join(before.split())))


def script_names(ws, cmd, labels, only_in_text):
    if len(cmd) > COPY_APART_LIMIT:
        return [False]
    texts, patterns = shellread.write_texts(cmd), [label_pattern(ws, label) for label in labels]
    read = shellread.text_only if only_in_text else lambda *call, **kw: shellread.write_rules(*call, **kw) == (False, True)
    return [bool(p) and read(texts, [p], raw=True) for p in patterns]


def written_controls(ws, cmd, cwd=None):
    instructions = instruction_writes(ws, cmd, cwd or ws)
    stayed = instruction_writes(ws, cmd, cwd or ws, shellread.placed_if_cd_fails)
    if any(UNPLACED in labels for labels in instructions + stayed):
        return set(), UNPLACED
    removed, taken = guarded(ws, 'removed_controls', lambda: removed_controls(ws, cmd, str(cwd or ws))) or ((), ())
    typed, cmd = cmd, shellread.write_texts(cmd)
    patterns, folders = control_patterns(ws)
    labels = {l for l, pat in patterns if shellread.shell_write(cmd, [pat], raw=True)}.union(*instructions, *stayed, removed)
    for folder, start in folders.items():
        within_it = start + r'[^\s;&|<>"\']*'
        written = {path.rstrip('),`') for path in shellread.written_among(cmd, {m[0] for m in re.finditer(within_it, cmd)}, start)}
        up = next((path for path in sorted(written) if '..' in path.split('/')), None)
        if up:
            return labels, f'{shown(up, 80)} reaches a file through "..": name the file\'s own path'
        # a quoted name may go on after a space, where the path read here ends
        cut = {path for path in written if re.search(rf'''(["'])[^\s"';&|<>]*{re.escape(path)}\s[^"']*\1''', cmd)}
        labels |= {(folder if path.endswith('/') else approval.control_label(path)) or folder for path in written - cut} | {f'{path} ' for path in cut}
        if not written and shellread.shell_write(cmd, [within_it], raw=True):
            labels.add(folder)
    for path in shellread.written_among(cmd, {m.group(0) for m in SKILL_PATH.finditer(cmd)}, SKILLS):
        if '..' in path.split('/'):
            return labels, f'{shown(path, 80)} reaches a skill through "..": name the skill\'s own path'
        label = approval.control_label(path)
        if label:
            labels.add(label)
    if len(dict(taken)) > 1:
        return labels, f'git would take these control files off the disk together: {shown(", ".join(sorted({path for _, path in taken})), 600)}. A yes covers one, so a person runs this command'
    if len(labels) > 1 and labels not in instructions:
        by_script = any(script_names(ws, typed, labels - set(removed), False))
        asks = not by_script and len(typed) <= COPY_APART_LIMIT and common.storage_of(ws) != 'files'
        line = guarded(ws, 'one_line', lambda: approval.one_line(ws, sorted(labels))) if asks else None
        return labels, (f'this command changes more than one control file ({", ".join(sorted(labels))}). Each changes on its '
                        'own yes: one command for each' + (ONE_BY_SCRIPT if by_script else '')
                        + (f'. One typed message can say yes to all of them: when you ask, show the line "{line}" by itself' if line else ONE_AT_A_TIME if asks else ''))
    return labels, None


ONE_AT_A_TIME = '. Ask for them one at a time, and make each change before the next line is typed'
ONE_BY_SCRIPT = ('. An interpreter on this line could write any file the line names, so a file it only reads or compares counts too. '
                 'If it changes one of them, change that one with the file tool')
ONLY_IN_TEXT = '\nOnly the text of a script on this line names it. If the script writes another file, no yes is needed: write that text with the file tool.'
COPY_APART = '\nIf you only change a copy of a program from slots/, no yes is needed: copy it in a call of its own, then edit the copy.'
# the sentence must never cost the refusal its time: a longer command goes without it
COPY_APART_LIMIT = 10000


def copies_out_of_slots(ws, cmd, cwd):
    if len(cmd) > COPY_APART_LIMIT or 'cp' not in cmd:
        return False
    slots = tuple(os.path.join(top, 'slots', '').casefold() for top in {os.path.abspath(ws), os.path.realpath(ws)})

    def in_slots(folder, path):
        path = os.path.expanduser(path) if path.startswith('~/') else path
        return (os.path.normpath(os.path.join(folder, path)) + '/').casefold().startswith(slots)
    out = False
    for folder, toks in shellread.placed_within(cmd, cwd):
        words = toks[shellread.program_at(toks):]
        if not folder or not words or os.path.basename(words[0]) != 'cp':
            continue
        opts, paths = shellread.options(words[1:], INTO)
        if not paths or INTO & set(opts):
            return False
        *sources, to = paths
        if in_slots(folder, to):
            return False
        out = out or any(in_slots(folder, source) for source in sources)
    return out


def control_why(ws, data, cmd, path):
    labels, rel = set(), None
    if path and inside(path, ws):
        rel = within(path, ws).as_posix()
        labels = {approval.control_label(rel)} - {None}
    elif cmd:
        labels, why = written_controls(ws, cmd, data.get('cwd'))
        if why:
            return why
    why = '\n'.join(filter(None, [label_why(ws, data, cmd, rel, label) for label in sorted(labels)])) or None
    if why and cmd and any(approval.folder_of(label) == 'slots/' for label in labels) and guarded(ws, 'copies_out_of_slots', lambda: copies_out_of_slots(ws, cmd, str(data.get('cwd') or ws))):
        why += COPY_APART
    if why and cmd and guarded(ws, 'script_names', lambda: one_script(cmd) and all(script_names(ws, cmd, labels, True))):
        why += ONLY_IN_TEXT
    return why


OWN_FILE = "If this is a code repository's own file, write it with the file tool, which tells the two apart. "


def label_why(ws, data, cmd, rel, label):
    if approval.skill_problem(label):
        return approval.skill_problem(label)
    own = OWN_FILE if cmd and (approval.folder_of(label) or label) in approval.COMMON_IN_CODE else ''
    if common.storage_of(ws) == 'files':
        return (f'{own}{label} is a control file: on a shared folder it changes only through `event.py journal --approval '
                'proposals/<file>.md`, after an approver said yes to that proposal by name')
    if approval.folder_problem(ws, label):
        return own + approval.folder_problem(ws, label)
    why = ask(ws, data, 'control file', label, cmd or '', subject=subject_of_active(ws, data), path=rel or label)
    return why and (f'{own}{label} is a control file (it decides what the assistant may do). It changes on an approver\'s yes naming '
                    f'{label}, and its commit carries "Approved-by: <approver> <reference>", checked at push. '
                    f'When you ask, show the line "{approval.shortest_yes(label)}" by itself: an explanation on that line with a refusal '
                    f'or condition word in it reads as a no (`approval.py check` tells you how a line reads). '
                    'An ask for more control files gets one line that names each of them, ten at most, with a comma or "and" between.'
                    f'\n{why}'
                    + (f'\n{note}' if (note := common.branch_note(ws)) else ''))


TEAM_COPY = 'team copy'
STORE_FILE = re.compile(r'(?i)refs/.*|packed-refs|config(?:\.worktree)?|worktrees/[^/]+/(?:refs/.*|config\.worktree)')
REF_WORDS = r'''(?i:(?<![\w.-])(?:\.git/(?:refs/|packed-refs|config)|refs/(?:remotes|replace|tags/origin|heads/origin)/|packed-refs)[^\s;&|<>"']*)'''


def store_write(ws, cwd, cmd, path):
    runs = shellread.write_texts(cmd) if cmd and not path else ''
    if not re.search(r'(?i)refs|config', runs or str(path or '')) or not path and not any(shellread.write_forms(runs)):
        return False, False
    found = [common.git(f, 'rev-parse', '--path-format=absolute', '--git-common-dir') for f in (ws, cwd)]
    stores = [Place(d) for ok, d in found if ok and d]

    here = Place(cwd)

    def kept(p):
        if re.search(REF_WORDS + '$', os.path.join(cwd, os.path.expanduser(p))):
            return True
        p = here.then(p)
        folders = {n.casefold() for n in p.names}
        return any(s.names[-1].casefold() in folders and (rel := within(str(p), str(s))) is not None and STORE_FILE.fullmatch(rel.as_posix())
                   for s in stores)
    if path:
        return kept(str(path)), False
    # a part that only reads, such as a grep filtering a commit's output, names a ref file as a pattern, not a target
    names = [REF_WORDS, *(re.escape(t) for t in dict.fromkeys(PATH_WORD.findall(runs)) if kept(t))]
    return shellread.shell_write(runs, names, raw=True), shellread.text_only(runs, names, raw=True)


def team_copy_why(ws, data, cmd, path, cwd):
    if common.storage_of(ws) != 'git':
        return None
    did = cmd and (shellread.moves_team_copy(cmd) or shellread.leads_own_git(cmd, str(cwd)))
    if not did:
        writes, text_only = store_write(ws, cwd, cmd, path)
        did = writes and "it writes into git's refs or config" + (script_note('the ref file') if text_only else '')
    if not did:
        return None
    why = ask(ws, data, TEAM_COPY, TEAM_COPY, cmd or '', subject=subject_of_active(ws, data), path=str(path or ''))
    return why and (f'{did}. What the team agreed (approvers, gates, grants) is read from {common.team_ref(ws)}, origin\'s branch '
                    f'as last fetched, and this changes what that holds or where it comes from. Fetch and push plainly; this runs '
                    f'on an approver\'s yes naming {TEAM_COPY}{binding.such_as(TEAM_COPY, TEAM_COPY)}.\n{why}')


def subject_of_active(ws, data):
    here = common.active(ws, data.get('session_id'))
    return subject_of(ws, here[0]) if here else None


def journal_proposals(cmd):
    found = []
    for _, toks in shellread.calls(cmd):
        for i, t in enumerate(toks):
            if t.rsplit('/', 1)[-1] != 'event.py' or toks[i + 1:i + 2] != ['journal']:
                continue
            rest = toks[i + 2:]
            found += [rest[j + 1] for j, a in enumerate(rest[:-1]) if a == '--approval']
            found += [a.split('=', 1)[1] for a in rest if a.startswith('--approval=')]
            break  # the words after a second call are among these already
    return found


def journal_why(ws, data, cmd):
    for value in journal_proposals(cmd):
        m = PROPOSAL.fullmatch(value)
        f = common.real(ws, value) if m else None
        if not f:
            return f'{shown(value, 80)} is not a proposal file in this workspace (proposals/<date>-<slug>.md)'
        why = ask(ws, data, 'control file', m.group(1), cmd, proposal=value, text_sha=approval.sha(f.read_text(encoding='utf-8')),
                  subject=subject_of_active(ws, data))
        if why:
            return why
    return None


def agent_names(ws):
    names = set()
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')) if ws else []:
        try:
            cfg = common.parse_yaml(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        names |= {f.stem, str(cfg.get('assignee') or f.stem)} if isinstance(cfg, dict) else {f.stem}
    if not names:
        return '(?!)'
    # a word the shell has yet to work out could be any of them
    return ('(?:(?i:["\']?(?:' + '|'.join(r'\s+'.join(map(re.escape, n.split())) for n in sorted(names) if n.strip()) + r')(?![\w-]))'
            + r'|\S*[$`*?\[{~]\S*)')


def slot_call(toks):
    at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'slot.py'), None)
    rest = list(toks[at + 1:]) if at is not None else []
    if '--timeout' in rest[3:]:
        cut = rest.index('--timeout', 3)
        del rest[cut:cut + 2]
    return ['slot.py', 'WS', *rest[1:]] if len(rest) >= 3 else []


def subject_words(pattern, text, toks):
    if pattern.search(text):
        program = shellread.program_at(toks)
        words = [w for n, w in enumerate(toks) if n >= program or not re.match(r'\w+=', w)] or toks
    else:
        words = slot_call(toks)
        if not pattern.search(' '.join(words)):
            return None
    matched = pattern.search(' '.join(words))
    start, end = matched.span() if matched else (0, 0)
    named, at, beside, options, may_be_value = [], 0, False, True, False
    for word in words:
        if at < end and at + len(word) > start:
            named.append(word)
            options, may_be_value = True, False
        elif options and word == '--':
            options, may_be_value = False, False
        elif options and word.startswith('-') and len(word) > 1:
            may_be_value = '=' not in word
        elif may_be_value or at < start and re.match(r'\w+=', word):
            may_be_value = False
        else:
            named.append(word)
            beside = beside or bool(matched) and at >= end
        at += len(word) + 1
    return named if beside else words


def gate_patterns(cfg, ws=None):
    gates = cfg.get('gated_commands') if isinstance(cfg.get('gated_commands'), dict) else {}
    out = []
    for gate, pattern in gates.items():
        try:
            if isinstance(pattern, str) and pattern.strip():
                out.append((gate, re.compile(pattern.replace('<agents>', agent_names(ws)) if '<agents>' in pattern else pattern)))
        except re.error:
            pass
    return out + (slot.team_gates(ws) if ws else [])


def skip_close_why(ws, data, cmd):
    import event
    for _, toks in shellread.calls(cmd):
        at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'event.py' and toks[i + 1:i + 2] == ['close']), None)
        rest = toks[at + 2:] if at is not None else []
        if at is None or not ('--outcome=done' in rest or any(a == '--outcome' and b == 'done' for a, b in zip(rest, rest[1:]))):
            continue
        here = common.active(ws, data.get('session_id'))
        subject = subject_of(ws, here[0]) if here and here[1] == 'card' else ''
        if not subject or event.qa_verdict(ws, subject)[1] != 'SKIPPED' or event.skip_approved(ws, subject):
            continue
        why = ask(ws, data, event.SKIP_GATE, subject, cmd, subject=subject)
        if why:
            return (f'QA for {subject} was recorded as skipped, so closing it as done waits for an approver\'s yes naming '
                    f'{subject}{binding.such_as(event.SKIP_GATE, subject)}, or for a QA pass that ends '
                    f'"Verdict: PASS".\n{why}{event.not_counted(ws, event.SKIP_GATE, subject)}')
    return None


HEAD_WORDS = 12


def review_named(toks):
    at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'run.py'), None)
    rest = toks[at + 1:] if at is not None else []
    while rest and rest[0].startswith('-'):
        rest = rest[1 if '=' in rest[0] or rest[0] in ('-h', '--help') else 2:]
    if rest[:1] == ['validate']:
        return event.OWNER_GATE, rest[2 if rest[1:2] == ['--'] else 1:]
    words = slot_call(toks)
    return (event.MERGE_GATE, [w for w in words[4:] if w != '--rows']) if words[2:4] == ['code-host', 'merge'] else None


def names_commit(said, key, gate, head):
    named = approval.commit_named(said, key, gate)
    return bool(named) and head.lower().startswith(named)


def note_validation(ws, data, key, cmd):
    # a validation counts without a commit, so words that name none, or another one, are no reason to refuse
    import event
    import run
    import slot
    given, seen, texts = event.approvals_of(ws, event.OWNER_GATE, key), {}, list(run.other_ledgers(ws))
    # by its time a message is recorded once, and one typed later again: `run.py` says which of them counts in which run
    strict, used = not run.plain_request(key, texts), {e[k] for e in given for k in ('msg_at', 'ref') if e.get(k)}

    def accept(said):
        names = approval.validates(said, key)
        if strict and not (names and all(run.known(n, texts) for n in names if n != key)):
            return f'a yes that names {key} is no validation of it unless it says so: an approver types "Yes, validate {key}", with nothing else in that sentence'
        head = slot.head_of(ws, key) if approval.commit_named(said, key, event.OWNER_GATE) else None
        if head and names_commit(said, key, event.OWNER_GATE, head):
            seen['head'] = head
            if head not in {e.get('head') for e in given}:
                used.clear()
        if strict and not head:
            seen['validates'] = True
        return None
    why = ask(ws, data, event.OWNER_GATE, key, cmd, anywhere=True, accept=accept, seen=seen, used=used)
    return None if any(not e.get('code') for e in given) else why


def review_yes_why(ws, data, cmd):
    import event
    import slot
    for _, toks in shellread.calls(cmd):
        gate, operands = review_named(toks) or (None, [])
        if not gate:
            continue
        if len(operands) != 1 or not slot.FINDING_ID.fullmatch(operands[0]):
            return (f'{gate}: the command names no single review request that can be read, so no yes is asked for. Write its id '
                    'plainly, as the only word after the verb: no variable, substitution or heredoc')
        key = operands[0]
        if gate == event.OWNER_GATE:
            why = note_validation(ws, data, key, cmd)
        else:
            head = slot.head_of(ws, key)
            if head is None:
                return (f'{gate}: the head commit of {key} could not be read from the code-host slot (status), and a merge yes is '
                        'given at the head the approver saw')
            given = event.merge_yes(ws, key)
            if given and given.get('head') == head and not given.get('code'):
                continue
            words = f'Yes, merge {key} at {head[:HEAD_WORDS]}'

            def accept(said, head=head, key=key, words=words):
                if names_commit(said, key, event.MERGE_GATE, head):
                    return None
                return (f'a merge yes names the head commit it is given at, at least {HEAD_WORDS} characters of it, right after the review it is for, so that nobody '
                        f'approves a commit pushed after they looked. {key} is at {head} now: an approver types, for example, "{words}"')
            fields = {'accept': accept, 'head': head, 'used': {x for e in event.used_merge_yeses(ws, key) for x in (e.get('msg_sha'), e.get('ref')) if x}}
            why = ask(ws, data, gate, key, cmd, anywhere=True, **fields)
        if why:
            return f'{gate}{binding.such_as(gate, key)}: {why}{event.not_counted(ws, gate, key)}'
    return None


def adopt_why(ws, data, cmd):
    for _, toks in shellread.calls(cmd):
        at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'prepush.py' and toks[i + 1:i + 2] == ['adopt']), None)
        if at is None:
            continue
        said = 'recording an approval for a commit already made'
        key = (toks[at + 3] if len(toks) > at + 3 else '').lower()
        ok, full = common.git(ws, 'rev-parse', '--verify', '--quiet', f'{key}^{{commit}}') if re.fullmatch(r'[0-9a-f]{7,64}', key) else (False, '')
        if not ok:
            return f'{said}: name the commit by at least 7 characters of its id, as `prepush.py adopt <workspace> <commit>`'
        import prepush
        full = full.strip()
        if not prepush.needs_yes(ws, full):
            return f'{said}: commit {key} changes no control file, so it needs no approval'
        here = common.active(ws, data.get('session_id'))
        if not here:
            return f'{said}: no session is open here, so there is nothing to tie the yes to. Open a session first'
        if any(e.get('gate') == prepush.ADOPTED and e.get('commit') == full for e in common.session_events(ws, here[0], (b'approve',))):
            continue
        why, by, via, _, proof = approval.decide(ws, key, person_rows(data))
        if why or via != 'typed':
            return (f'{said} is an approval, so it needs the approver\'s own typed yes naming the commit, for example '
                    f'"Yes, I approve commit {key}". Show them what the commit changes first (git show {key}).\n'
                    + (why or 'A reply through the bridge does not count for this'))
        why = approve(ws, here[0], {'gate': prepush.ADOPTED, 'by': by, 'via': via, 'key': key, 'commit': full,
                                    'sitting': data.get('session_id'), **proof})
        if why:
            return why
    return None


def waiting_in(ws, data):
    store = common.state_dir(ws) / ('waiting.' + re.sub(r'[^\w-]', '', str(data.get('session_id'))) + '.json')
    held = READING[0].waits if READING else {}
    return store, held[ws, store] if (ws, store) in held else waits_at(store)


def waits_at(store):
    try:
        waiting = json.loads(common.read_record(store) or '')
    except (ValueError, RecursionError):
        waiting = {}
    return {k: v for k, v in waiting.items() if isinstance(v, int)} if isinstance(waiting, dict) else {}


def keep_waiting(ws, store, waiting):
    if READING:
        READING[0].waits[ws, store] = waiting
        return
    common.keep_note(ws, store.name, json.dumps(waiting))


SLOT_RUNNER = Path(__file__).resolve().parent / 'slot.py'
RUNS_A_FILE = re.compile(r'(?:ba|da|z|k)?sh|python[\d.]*|perl|ruby|node|source|\.')


def direct_slot_why(ws, data, cmd, places=None, slots=None):
    cwd, top = data.get('cwd') or ('' if places else str(ws)), str(Path(ws) / 'slots')
    places = places or (Place(os.path.abspath(cwd), links=False), Place(cwd))
    slots = slots or (Place(os.path.abspath(top), links=False), Place(top))

    def why(cwd, places, toks, lost=False):
        if '-c' in toks[1:-1] and RUNS_A_FILE.fullmatch(toks[0].rsplit('/', 1)[-1]):
            return direct_slot_why(ws, {**data, 'cwd': cwd}, toks[toks.index('-c') + 1], places, slots)
        if toks and RUNS_A_FILE.fullmatch(toks[0].rsplit('/', 1)[-1]):
            toks = [t for t in toks[1:] if not t.startswith('-')]
        prog = toks[0] if toks else ''
        built = '/' in prog and (lost and prog[0] not in '/~' or re.search(r'[$`*?\[]', prog)) and re.search(r'(?:^|/)slots/', prog)
        if built or '/' in prog and any(p.leads(prog, s) for p in places for s in slots):
            return (f'{prog} is a slot program run directly. Call it through the slot runner, which checks the call as the '
                    f'shell expanded it: python3 -B {SLOT_RUNNER} . <slot> <verb> [arguments]')
        return None
    for said in (shellread.typed_words(cmd), [toks for _, toks in shellread.calls(cmd)]):
        here, typed = [p.then() for p in places], cwd
        for toks in map(shellread.unwrapped, said):
            if toks[:1] == ['cd'] and len(toks) > 1:
                here, typed = [p.go(toks[1]) for p in here], shellread.step(typed, os.path.expanduser(toks[1])) or typed
            elif found := why(typed, here, toks, shellread.too_long(typed)):
                return found
    at = {'': [Place('/', links=False), Place('/')], cwd: places}
    for folder, toks, in_group in [*shellread.placed(cmd, cwd), *((*c, True) for c in shellread.placed_if_cd_fails(cmd, cwd))]:
        toks = shellread.unwrapped(toks) if in_group and folder is not None else []
        if toks and toks[0] != 'cd' and (found := why(folder, places_from(at, folder), toks, shellread.too_long(folder))):
            return found
    return None


def opener(name, words):
    yes = binding.line_for('', name)
    if yes:
        return f'the yes that opens it is "{yes}"'
    return f'a yes sent between turns may use other words ({", ".join(words) or "none here"}): the name {name} reads as a no'


def session_home(ws, data, cmd):
    # a session has its record in one checkout of a workspace, and `ws` still judges by its own rules
    session, cwd = data.get('session_id'), data.get('cwd') or os.getcwd()
    if common.active(ws, session):
        return ws
    here = common.find_workspace(cwd)
    near = dict.fromkeys(filter(None, [here, *common.seen_in(session), *common.workspaces_named(cmd, [cwd])]))
    # a record that names no session counts only from inside its checkout, or a command could borrow it
    held = [w for w in near if common.active(w, session) and (w == here or common.read_record(common.state_dir(w) / f'active-sid.{session}'))]
    mine, *theirs = [held and common.git(w, *common.CHECKOUT) for w in (ws, *held)]
    return next((w for w, its in zip(held, theirs) if mine[0] and its == mine), ws)


def times(chosen, typed, own):
    # the parts as typed and the commands in them are the same ones twice, and a shell that runs a text is none of its own
    return max(sum(chosen[:typed]), sum(map(bool.__and__, chosen[typed:], own)), 1)


def grant_closed(g, why):
    return f'The grant "{shown(g["title"], 100)}" does not open it: {why}.\n'


def use_grants(ws, home, sid, gate, subject, each):
    # one line for each command under a ceiling, numbered so that a call read twice is still counted once
    import merge_grant
    for g, n in each:
        for reading in READING if g['most'] else ():
            reading.uses.append((ws, home, g, n))
        for nth in range(1, n + 1 if g['most'] else 2):
            why = approve(home, sid, {'gate': gate, 'by': 'grant', 'via': 'grant', 'subject': subject, 'ref': shown(g['title'], 100),
                                      'grant_id': merge_grant.ident(g['title']), 'nth': nth if nth > 1 else None})
            if why:
                return why
    return None


def gated_why(ws, cfg, data, cmd):
    why = direct_slot_why(ws, data, cmd)
    if why:
        return why
    parts, commands = shellread.run(cmd), shellread.calls(cmd)
    parts = [(text, words, ' '.join(slot_call(words))) for text, words in parts]
    for gate, pattern in gate_patterns(cfg, ws):
        runs = [words for text, words, slot_line in parts if pattern.search(text) or pattern.search(slot_line)]
        typed, found = len(runs), [(subject_words(pattern, *c), not shellread.texts_to_run(c[1])) for c in commands]
        own = [its for words, its in found if words is not None]
        runs += [words for words, _ in found if words is not None]
        if not runs:
            continue
        home = session_home(ws, data, cmd)
        here = common.active(home, data.get('session_id'))
        if not here:
            return (f'"{gate}" is a gated action and no session is open here, so there is nothing to tie a yes to: open a session first '
                    f'({open_line(ws)})')
        sid, kind = here
        subject = subject_of(home, sid)
        closed = {}

        def room(g, mine):
            import merge_grant
            if g['title'] not in closed:
                closed[g['title']] = merge_grant.full(ws, home, g, times(mine, typed, own)) or ''
                closed[g['title']] = closed[g['title']] and grant_closed(g, closed[g['title']])
            return not closed[g['title']]
        grants = approval.granted(ws, gate, kind, sid, data.get('cwd') or str(ws), runs, cfg, room)
        spent = ''.join(closed.values())
        if all(grants):
            each = {g['title']: g for g in grants}.values()
            why = use_grants(ws, home, sid, gate, subject, [(g, times([its is g for its in grants], typed, own)) for g in each])
            if why:
                return why
            continue
        if not all(g or approval.names(' '.join(args), subject) for g, args in zip(grants, runs)):
            for reading in READING:
                reading.unnamed = ws, gate
            return (f'{spent}"{gate}" is a gated action and this command names no {subject}: a yes is for one subject, and each gated '
                    f'command on the line must name it. Write {subject}, or a path that holds it, as a plain argument: a variable, '
                    "a substitution, a redirect's file or an option's value beside another argument does not count. The word after an "
                    f'option is read as its value: write {subject} before the options, or after a `--` where the program takes one')
        store, waiting = waiting_in(ws, data)
        mine, words = f'{gate}: {subject}', approval.action_words(gate)
        alone = set(waiting) <= {mine}
        why = ask(ws, data, gate, subject, cmd, home=home, anywhere=True, subject=subject, action=words, also=words if alone else (),
                  since=waiting.get(mine, len(approval.typed(person_rows(data)))))
        if why:
            waiting.setdefault(mine, len(approval.typed(person_rows(data))))
        else:
            waiting.pop(mine, None)
        keep_waiting(ws, store, waiting)
        if why:
            how = (f'It is the one gated action waiting in this sitting, so '
                   f'{opener(subject, words)}' if len(waiting) == 1 and words else
                   f'{len(waiting)} gated actions are waiting in this sitting ({"; ".join(sorted(waiting))}), so the yes must '
                   f'name {subject}{binding.such_as(gate, subject)}')
            return f'{spent}"{gate}" is a gated action.\n{why}.\n{how}'
    return None



def spawn_why(cmd, ws):
    # a split line is found joined and compared as written, so its first reading names the line to type
    typed = (toks for form in {cmd, shellread.joined(cmd)} for toks in shellread.words(form))
    starts = (toks for toks in map(shellread.unwrapped, typed) if toks and toks[0].rsplit('/', 1)[-1] == 'claude')
    if not any('--bg' in toks or '--background' in toks for toks in starts):
        return None
    import run
    try:
        return run.start_why(ws, cmd)
    except Exception as e:
        return f'whether this is the start dispatch prepared cannot be worked out ({str(e) or type(e).__name__}): dispatch the item again'


areas = common.areas


def temp_dirs():
    return [tempfile.gettempdir(), '/tmp']


def outside_why(ws, cfg, data, path):
    if cfg.get('outside') != 'ask-first' or not path:
        return None
    trees = [b['worktree'] for b in common.bindings() if os.path.realpath(b['workspace']) == os.path.realpath(ws)]
    if any(inside(path, top) for top in (ws, *temp_dirs(), *areas(), *trees)):
        return None
    name, said = Path(path).name, len(approval.typed(person_rows(data)))
    gate = next((g for g, pattern in gate_patterns(cfg) if pattern.search(str(path))), 'outside the workspace')
    store, waiting = waiting_in(ws, data)
    alone = list(waiting) == [name]
    words = DESCRIBES.findall(Path(path).stem)
    why = ask(ws, data, gate, name, '', also=words if alone else (), since=waiting.get(name, 0),
              subject=subject_of_active(ws, data), path=str(path), outside=str(path))
    if why:
        waiting.setdefault(name, said)
    else:
        waiting.pop(name, None)
    keep_waiting(ws, store, waiting)
    if not why:
        return None
    others = [k for k in waiting if k != name]
    how = (f'{len(waiting)} writes wait for a yes in this sitting ({", ".join(sorted(waiting))}), so the yes must name the file{binding.such_as(gate, name)}'
           if others else 'It is the one write waiting in this sitting, so ' + opener(name, words))
    where = (f'"{gate}" is a gated action, and writing {path} is one' if gate != 'outside the workspace' else
             f'{path} is outside the workspace, the temp folder and the working areas a person declared, and this workspace asks '
             'first there')
    return f'{where}.\n{why}.\n{how}'


RECURSIVE = re.compile(r'-[a-zA-Z]*[rR][a-zA-Z]*|--recursive')
KILL_BY_PATTERN = re.compile(r'(?<![\w-])(?:pkill|killall)\b|' + after_first('pgrep', r';&\n') + r'\|\s*xargs\s+kill\b|'
                             + after_first('kill') + r'(?:\$\(|`)\s*pgrep\b')


def spawned(data):
    import reader
    return data.get('permission_mode') == 'bypassPermissions' or bool(os.environ.get(reader.ENV))


def worker_item(ws, data):
    cwd = Path(os.path.realpath(data.get('cwd') or os.getcwd()))
    for b in common.bindings():
        tree = Path(os.path.realpath(str(b.get('worktree'))))
        if (cwd == tree or tree in cwd.parents) and b.get('item'):
            return str(b['item'])
    return subject_of_active(ws, data)


def worker_reach_why(ws, data, path):
    import run
    item = os.environ.get(run.WORKER_ENV, '')
    if not path or str(data.get('tool_name') or '') not in WRITERS or not run.ITEM_ID.fullmatch(item):
        return None
    bound = next((b for b in common.bindings() if b.get('item') == item and (
        not ws or inside(b.get('workspace'), ws) and inside(ws, b.get('workspace')))), None)
    if not bound:
        return (f'no dispatch binding for {item} names this workspace on this machine, so what its sandbox allows cannot '
                'be worked out and its file tools write nothing: park and say so')
    git = bound.get('git')
    if not (isinstance(git, list) and len(git) == 2):
        return (f'the binding of the worker on {item} was written before dispatch recorded its git folders, so its file tools '
                'write nothing: park and say so; a person dispatches it again')
    try:
        box = run.sandbox(ws or Path(str(bound.get('workspace'))), item, bound['worktree'], bound.get('hosts') or [], git)['filesystem']
    except run.Refused as e:
        return f'the sandbox of the worker on {item} cannot be worked out ({e}), so its file tools write nothing'
    # a file tool has no business in a git folder but its own, nor in the .git file that tells git which one that is
    own, shared = git

    # a name that does not exist yet matches no other spelling on disk, yet a case-blind disk creates it as that name
    def under(top):
        mine, theirs = ([p.casefold() for p in Path(os.path.realpath(x)).parts] for x in (path, top))
        return inside(path, top) or mine[:len(theirs)] == theirs
    if own == shared:
        in_git = any(under(os.path.join(shared, f)) for f in run.CLONE_GIT_DENIED)
    else:
        tree = str(bound['worktree'])
        in_git = inside(path, shared) and not inside(path, own) and not inside(path, tree) or \
            any(under(p) for p in (os.path.join(tree, '.git'), *(os.path.join(own, f) for f in ('commondir', 'gitdir', 'config.worktree'))))
    if not in_git and any(inside(path, os.path.expanduser(top)) for top in box['allowWrite']) and \
            not any(inside(path, os.path.expanduser(top)) for top in box['denyWrite']):
        return None
    return (f'{path} is outside what its sandbox allows the worker on {item} to write: its worktree, sessions/{item}/ and '
            'the folders under run: writable_dirs. Write there, or park with what you needed to write')


def guard_why(ws, data, cmd, path):
    # the sandbox stops most of these already: a hit says where a brief or a sandbox is short
    if not spawned(data):
        return None
    import run
    cfg = run.worker_config(ws)
    for toks in shellread.words(cmd or ''):
        if toks and toks[0].rsplit('/', 1)[-1] == 'rm' and any(RECURSIVE.fullmatch(t) for t in toks) \
                and any(t.startswith('$') for t in toks[1:]):
            return ('a recursive delete on a path that starts with a variable: an empty or wrong value deletes far more than '
                    'meant. Name the path')
    if cmd and KILL_BY_PATTERN.search(shellread.live(cmd)):
        return 'a kill by pattern: it can stop another worker or the person\'s own programs. Stop the process id you started'
    own = worker_item(ws, data)
    if own:
        rel = within(path, Path(ws) / 'sessions') if path else None
        roots = '|'.join(f'(?<={re.escape(str(r))}/)' for r in {Path(ws), Path(os.path.realpath(ws))})
        other = rf'''(?:(?<=[\s"'=>])|^|(?<=\./)|{roots})sessions/(?!{re.escape(own)}/)[^/\s;&|<>"']+/[^\s;&|<>"']*'''
        if (rel and rel.parts and rel.parts[0] != own) or (cmd and shellread.shell_write(cmd, [other], raw=True)):
            return f'a write to another item\'s record: the worker on {own} writes only sessions/{own}/'
    env = run.credential_env(cfg)[0]
    for name, value in env.items():
        changed = [m.group(1).strip('"\'') for m in re.finditer(rf'''(?<![\w$]){re.escape(name)}=("[^"]*"|'[^']*'|\S*)''', cmd or '')]
        if any(v != value for v in changed) or re.search(
                rf"{after_first('unset')}\b{name}\b|{after_first('env')}\s-u\s*{name}\b", cmd or ''):
            return f'a call without the scoped credential: it changes or drops {name}, which run: credential_env sets for workers'
    clears = re.search(r'(?<![\w-])env\s+', cmd or '') if env else None
    if clears and re.compile(r'(?<!\S)(?:-i|--ignore-environment)\b').search(cmd, clears.end()):
        return 'a call without the scoped credential: it clears the environment run: credential_env sets for workers'
    for d in common.listed(cfg, 'credential_dirs'):
        if (cmd and any(f in cmd for f in {d, os.path.expanduser(d)})) or (path and inside(path, os.path.expanduser(d))):
            return f'a call without the scoped credential: it reaches {d}, the credentials no worker uses'
    return None


LAUNCHCTL_WRITES = {'load', 'unload', 'bootstrap', 'bootout', 'enable', 'disable', 'kickstart', 'kill', 'remove', 'start', 'stop',
                    'submit'}
SYSTEMCTL_WRITES = {'start', 'stop', 'restart', 'try-restart', 'reload-or-restart', 'enable', 'disable', 'reenable', 'mask',
                    'unmask', 'kill', 'link', 'edit', 'revert', 'preset'}
SCHEDULER_FILES = [r'''(?i:Library/Launch(?:Agents|Daemons)(?:/[^\s;&|<>"']*)?)''', r'''systemd/user(?:\.control)?(?:/[^\s;&|<>"']*)?''',
                   r'''/(?:etc/cron[\w.]*|var/spool/cron|var/at/tabs|usr/lib/cron/tabs)(?:/[^\s;&|<>"']*)?''']
AGENT_TEXT = re.compile(r'(?<![\w-])agent(?:\.py|-loop\.sh)(?![\w.-])')
PAYLOAD_SCHEDULERS = re.compile(r'(?<![\w./-])(?:at|batch|systemd-run)(?![\w.-])')


def starts_or_stops(toks):
    import agent
    if any(any(starts_or_stops(w) for w in shellread.typed_words(t)) for t in toks if len(t.split()) > 1):
        return True
    names = [t.rsplit('/', 1)[-1] for t in toks]
    if 'agent-loop.sh' in names or {'kill', 'pkill', 'killall'} & set(names) and any(AGENT_TEXT.search(t) for t in toks):
        return True
    if 'agent.py' in names:
        rest = toks[names.index('agent.py') + 1:]
        verbs = [w for i, w in enumerate(rest) if not w.startswith('-') and (i == 0 or rest[i - 1] != '--ws')]
        if verbs and verbs[0] not in agent.QUIET_VERBS:
            return True
    # read from the end, so what follows each program is known without reading it again
    first, schedules, background = None, False, False
    for at in range(len(toks) - 1, -1, -1):
        prog, word = names[at], toks[at]
        background = background or word in ('--bg', '--background')
        if (prog == 'launchctl' and first in LAUNCHCTL_WRITES or prog == 'systemctl' and first in SYSTEMCTL_WRITES
                or prog == 'crontab' and toks[at + 1:at + 3] != ['-l'] or prog == 'schtasks' and schedules or prog == 'claude' and background):
            return True
        schedules = schedules or word.lower() in ('/create', '/delete', '/change', '/run', '/end')
        first = first if word.startswith('-') else word
    return False


def agent_launch_why(ws, data, cmd, path):
    import agent
    live = shellread.live(cmd) if cmd else ''
    if not ((cmd and (any(starts_or_stops(t) for t in shellread.words(live))
                      or PAYLOAD_SCHEDULERS.search(live) and AGENT_TEXT.search(cmd)
                      or shellread.shell_write(cmd, SCHEDULER_FILES, raw=True)))
            or (path and any(re.search(p, path) for p in SCHEDULER_FILES))):
        return None
    who = agent.not_the_monitor(ws, clone=True)
    return who and agent.launch_refusal(who)


def git_verbs(cmd):
    # a word that only mentions git counts too: a read worker can spare it
    for m in re.finditer(r'(?<![\w.-])git(?![\w./-])([^;&|()`\n]*)', cmd):
        words = [w.strip('\'"{}') for w in m.group(1).split()]
        i = 0
        while i < len(words) and words[i].startswith('-'):
            i += 2 if words[i] in shellread.GIT_VALUE_OPTIONS else 1
        yield words[i] if i < len(words) else ''


def read_only_why(cmd, raw, path):
    # in every hook mode: the folder comes from the runtime's environment, which nothing the worker runs can change
    import reader
    own = os.environ.get(reader.ENV)
    if not own:
        return None
    def why(what):
        return (f'a read worker writes only {own}, by its full path, and reads everything else, the repositories included: '
                f'this call {what}. Read, and leave the change to a person in your report')
    if raw and not (path and inside(path, own)):
        return why('writes a file outside it')
    if not cmd:
        return None
    verbs = [v for v in git_verbs(cmd) if v not in reader.GIT_READS]
    if verbs:
        return why(f'runs git {shown(verbs[0], 40)}, which is not one of the verbs that only read')
    mine = '|'.join(re.escape(p) for p in {own.rstrip('/'), os.path.realpath(own)})
    elsewhere = rf'''(?<=[\s"'=>])(?!(?:{mine})/|/dev/(?:null|stdout|stderr)(?![\w/.-]))[^\s;&|<>"']+'''
    climbs = r'''(?<=[\s"'=>])[^\s;&|<>"']*(?<![^/\s"'=>])\.\.(?![^/\s;&|<>"'])[^\s;&|<>"']*'''
    return why('writes a file outside it') if shellread.shell_write(cmd, [elsewhere, climbs], raw=True) else None


MASK = Path(__file__).resolve().parent / 'mask.py'
SECRET_FILE = re.compile(r'''(?<![\w.-])\.env(?!\.(?:example|sample)(?![\w.-]))(?:\.[\w-]+)*(?![\w-])'''
                         r'''|(?<![\w-])\.(?:claude|pi(?:/agent)?)/settings(?:\.local)?\.json|[\w-]\.settings\.json''', re.I)
NAMED_IN_A_NOTE = re.compile(SECRET_FILE.pattern + r'|settings(?:\.local)?\.json', re.I)
SECRET_NAME = r'\w*(?:token|secret|password|api_?key|private_?key|credential)\w*'
VAR_USE = re.compile(r'\$(\{#?)?(\w+)(:?\+)?')
NO_OUTPUT = {'cp', 'mv', 'rm', 'ls', 'touch', 'chmod', 'chown', 'stat', 'test', '[', 'ln', 'mkdir', 'source', '.', 'echo', 'printf',
             'wc', 'file', 'claude', 'tee'}
GIT_QUIET = {'add', 'commit', 'rm', 'mv', 'status', 'restore', 'checkout', 'reset', 'update-index', 'ls-files', 'check-ignore'}
COMMIT_READS = ('-F', '-t', '--file', '--template', '--pathspec-from-file')
COMMIT_TAKES = (*COMMIT_READS, '-m', '-C', '-c', '--message', '--author', '--date', '--fixup', '--squash', '--reuse-message', '--reedit-message',
                '--cleanup', '--trailer')
COMMIT_SHOWS = ('--dry-run', '--short', '--porcelain', '--long', '--null', '--patch')
KEY_PATH = re.compile(r'(?:\.[A-Za-z_]\w*(?:\[-?\d+\])*)+')
GREPS = {'grep', 'egrep', 'fgrep', 'rg'}
GREP_VALUED = set('efmABCdDgtTjM')
GREP_QUIET = set('cqlL')
RG_QUIET = set('cql')
EXPANDS = re.compile(r'[$*?\[{`~\\(]|^=')
JQ_FLAGS = 'nrjascCMSeRh'
JQ_FLAGS_LONG = {'--null-input', '--raw-input', '--slurp', '--compact-output', '--tab', '--color-output',
                 '--monochrome-output', '--ascii-output', '--unbuffered', '--sort-keys', '--raw-output',
                 '--join-output', '--raw-output0', '--exit-status', '--seq', '--stream', '--stream-errors'}
GREP_QUIET_LONG = {'--count', '--quiet', '--silent', '--files-with-matches', '--files-without-match'}
SUBSTITUTION = re.compile(r'\$\(([^()]*)\)|`([^`]*)`|<\(([^()]*)\)')
SECRET_EXAMPLES = ('.env', '.env.local')
SETTINGS_EXAMPLES = ('settings.json', 'settings.local.json', '.claude/settings.json', '.claude/settings.local.json',
                     'worker.settings.json')
WALK_LIMIT = 5000
UNKNOWN_FOLDER = ('what a search finds in a folder the command works out as it runs (write the path of the folder, alone on the line: '
                  '`cd /full/path && grep -rn <word> <folder>`)')
SECRET_READ = 'a file that holds secrets'
LISTING = 'the whole environment'
FOUND_BY_SEARCH = 'a file that holds secrets, which a search of the whole folder reads'
GIT_GREP = "git grep -n <word> -- <folder> ':!/.*' ':!/*/.*' ':(top,exclude,icase)*.json'"
TOO_LONG = 'a search on a line with more folders and commands than this check reads (split the line)'
MOVES = {'cd', 'chdir', 'pushd', 'popd'}
MOVE = re.compile(r'(?<![\w./-])(?:cd|chdir|pushd|popd)(?![\w./-])')
SETS_WHERE_CD_GOES = re.compile(r'(?<![$\w{])(?:CDPATH|HOME|OLDPWD|PWD|DIRSTACK)\b')
RUNS_AGAIN = re.compile(r'(?<![\w./-])(?:for|while|until|select|function)(?![\w./-])|\(\s*\)')
OPENING = re.compile(r'^(?:[({!]\s*|(?:if|then|elif|else|while|until|do|time)\s+|[\w-]+\s*\(\)\s*)+')
SEARCHES = re.compile(r'(?<![\w-])(?:[ef]?grep|rg)(?![\w-])')
FOLDER_LIMIT = 16
JUDGED_LIMIT = 1000
# the one line a refusal may be lifted for: every word literal, every option listed, nothing for the shell to work out
PLAIN = r'[\w./][\w./@+,:-]*'
GLOB = r'\*?[\w.-]*\w'
OPTION = rf"""(?:-[EFGHhinrlcovwxsI]+|-[ABCm] ?\d+|--include=(?:{GLOB}|'{GLOB}'|"{GLOB}"|\*\.\{{\w+(?:,\w+)+\}}))"""
PATTERN = rf"""(?:'[^'\n-][^'\n]*'|"(?!-)(?:[^"$`\\!\n]|\\[^"$`\\\n])+"|{PLAIN})"""
QUIET_ERRORS = r'(?: +2>(?: ?/dev/null|&1))?'
SEARCH = rf'[ef]?grep(?: +{OPTION})* +{PATTERN}(?: +(?:{OPTION}|{PLAIN}))*'
# a word more in either would be a file it reads in place of the pipe
CUTS = r'''cut(?: +(?:-[bcf] ?[\d,-]+|-d ?(?:'[^'\n]'|"[^"$`\\!\n]"|[:,./@+-](?= ))|-s))+'''
FILTERS = rf'[ef]?grep(?: +-[EFHhinowvxc]+)* +{PATTERN}'
SHORTENS = rf'(?:(?:head|tail)(?: -\d+| -[nc] ?\d+)?|wc(?: -[lwcm]+)?|sort(?: -[nrufbh]+)?|uniq(?: -[cdiu]+)?|{CUTS}|{FILTERS})'
ECHO = rf'''echo(?: +(?:{PLAIN}|'[^'\n]*'|"[^"$`\\!\n]*"))*+'''
TOP = r'(?P<top>"\$\(git rev-parse --show-toplevel\)")'
CD = rf"""(?:cd +(?:{TOP}|(?P<folder>{PLAIN}|'[^'\n-][^'\n]*'|"[^"$`\\!\n-][^"$`\\!\n]*")) *(?:&&|(?P<apart>[;\n])) *)?"""
ONE_SEARCH = re.compile(rf'(?:{ECHO} *(?:&&|[;\n]) *)*+{CD}'
                        rf'(?P<search>{SEARCH}){QUIET_ERRORS}(?: *\| *{SHORTENS}{QUIET_ERRORS})*(?: *(?:&&|\|\||[;\n]) *{ECHO})*')
INCLUDE_COUNTS = ('; `--include` counts in a call that is one plain `grep -rn`, with patterns such as `*.py` that match no secret file '
                  'and no path that leads to one')
SEARCHED_TEXT = re.compile(rf'(?:git +grep|[ef]?grep)(?: +{OPTION})* +{PATTERN}(?: +(?:--|{OPTION}|{PLAIN}))*{QUIET_ERRORS}')
APPROVAL = Path(__file__).resolve().parent / 'approval.py'
QUOTED = r"""(?:'[^']*'|"[^"$`\\!]*")"""
CHECK_OF_A_YES = re.compile(rf'python3(?:\.[0-9]+)?(?: +-B)? +(?P<script>{PLAIN}|{QUOTED}) +check +(?:{PLAIN}|{QUOTED}) +{QUOTED}')
TOP_SECONDS = 2.0
SECRET_NAMES = (*SECRET_EXAMPLES, 'settings.json', 'settings.local.json', 'worker.settings.json',
                *(f'.env.{end}' for end in ('development', 'dev', 'production', 'prod', 'staging', 'stage', 'test', 'qa', 'uat', 'ci',
                                            'preview', 'docker', 'backup', 'bak', 'old')))


def secret_word(name):
    return re.fullmatch(SECRET_NAME, name, re.I)


def secret_path(path):
    path = str(path).casefold()
    name = os.path.basename(path)
    if re.fullmatch(r'\.env(?:\.[\w.-]+)?', name):
        return not re.fullmatch(r'\.env\.(?:example|sample)', name)
    parts = Path(path).parts
    return name.endswith('.settings.json') or (name in ('settings.json', 'settings.local.json') and bool({'.claude', '.pi'} & set(parts)))


CREDENTIAL_SUFFIXES = ('.pem', '.key', '.crt', '.cer', '.der', '.p8', '.p12', '.pfx', '.jks', '.keystore')
CREDENTIAL_DIRS = {'.ssh', '.aws', '.gnupg', 'slots'}


def credential_file(path):
    path = str(path).casefold()
    name = os.path.basename(path)
    return bool(secret_path(path) or name.endswith(CREDENTIAL_SUFFIXES) or re.match(r'id_(?:rsa|dsa|ecdsa|ed25519)', name)
                or any(secret_word(part) for part in re.split(r'[.-]', name))
                or CREDENTIAL_DIRS & set(Path(path).parts[:-1]))


def dump_or_value(toks):
    prog, args = toks[0].rsplit('/', 1)[-1], toks[1:]
    if prog == 'env' and not [a for a in args if not a.startswith('-') and '=' not in a]:
        return LISTING
    if prog in ('printenv', 'set') and not args or prog == 'export' and args in ([], ['-p']):
        return LISTING
    if prog == 'printenv' and any(secret_word(a) for a in args):
        return 'a variable named as a secret'
    if prog in ('echo', 'printf', 'print') and any(secret_word(m.group(2)) for a in args for m in VAR_USE.finditer(a)
                                                  if m.group(1) != '{#' and not m.group(3)):
        return 'a variable named as a secret'
    return None


def words_of(stage):
    try:
        said = shellread.split_words(stage, comments=True)
    except ValueError:
        said = stage.split()
    return said, shellread.unwrapped(said)


def grep_options(toks):
    opts, args, i = set(), [], 1
    while i < len(toks):
        t = toks[i]
        if t == '--':
            args += toks[i + 1:]
            break
        if t.startswith('--'):
            opts.add(t.split('=', 1)[0])
            i += 2 if t in ('--regexp', '--file') else 1
            continue
        if t.startswith('-') and len(t) > 1:
            for n, c in enumerate(t[1:], 1):
                opts.add(c)
                if c in GREP_VALUED:
                    i += 1 if n < len(t) - 1 else 2
                    break
            else:
                i += 1
            continue
        args.append(t)
        i += 1
    return opts, args


def quiet_grep(toks):
    if not toks or toks[0].rsplit('/', 1)[-1] not in GREPS:
        return False
    opts = grep_options(toks)[0]
    quiet = RG_QUIET if toks[0].rsplit('/', 1)[-1] == 'rg' else GREP_QUIET
    return bool(opts & quiet or opts & GREP_QUIET_LONG)


def named_key(toks):
    prog = toks[0].rsplit('/', 1)[-1]
    if prog == 'jq':
        args = [a for a in toks[1:] if not a.startswith('-')]
        if {'-f', '--from-file'} & set(toks) or not args or not KEY_PATH.fullmatch(args[0]):
            return False
        # an option before the filter that takes a value would make that value look like the filter
        before = toks[1:toks.index(args[0])]
        if not all(t in JQ_FLAGS_LONG or re.fullmatch(r'-[%s]+' % JQ_FLAGS, t) for t in before):
            return False
        return not any(k in ('env', 'headers') or secret_word(k) for k in re.findall(r'\.([A-Za-z_]\w*)', args[0]))
    if prog not in GREPS:
        return False
    opts, args = grep_options(toks)
    m = re.fullmatch(r'\^?([A-Za-z_]\w*)=', args[0]) if args else None
    if not m or {'e', 'f', '--regexp', '--file'} & opts or not all(secret_path(a) for a in args[1:]) or len(args) < 2:
        return False
    return not secret_word(m.group(1))


def recurses_dirs(toks):
    for i, t in enumerate(toks[1:], 1):
        nxt = toks[i + 1] if i + 1 < len(toks) else ''
        if t == '--directories=recurse' or t == '--directories' and nxt == 'recurse':
            return True
        m = re.fullmatch(r'-([A-Za-z]*)', t)
        if m:
            cluster = m.group(1)
            valued = next((n for n, c in enumerate(cluster) if c in GREP_VALUED), None)
            if valued is not None and cluster[valued] == 'd':
                if (cluster[valued + 1:] or nxt) == 'recurse':
                    return True
    return False


def search_reaches_secret(toks, cwd):
    prog = toks[0].rsplit('/', 1)[-1] if toks else ''
    if prog not in GREPS:
        return None
    opts, args = grep_options(toks)
    follows = prog != 'rg' and bool({'R', '--dereference-recursive'} & opts)
    walks = prog == 'rg' or follows or bool({'r', '--recursive'} & opts) or recurses_dirs(toks)
    unrestricted = sum(t.count('u') for t in toks if re.fullmatch(r'-[A-Za-z.]+', t)) + toks.count('--unrestricted')
    hidden = prog != 'rg' or bool({'--hidden', '.'} & opts) or unrestricted >= 2
    paths = args if {'e', 'f', '--regexp', '--file'} & opts else args[1:]
    named = [p for before, p in zip(['', *paths], paths) if not re.match(r'\d*[<>&]', p) and not re.fullmatch(r'\d*[<>&]+', before)]
    for raw in paths + ([] if named or not walks else ['.']):
        if cwd is None and walks and hidden and (raw in named or raw == '.') and not raw.startswith('/') and not EXPANDS.search(raw):
            return FOUND_BY_SEARCH
        path = normal_path(raw, cwd or '/')
        # a word the shell would still expand is left to the check of the whole text
        if not path or EXPANDS.search(raw) or not os.path.exists(path):
            continue
        real = os.path.realpath(path)
        if secret_path(real):
            return SECRET_READ
        if walks and os.path.isdir(real):
            found = secrets_under(real, follows, assume_past_limit=False)
            if any(hidden or not any(part.startswith('.') for part in f.split(os.sep)) for f in found):
                return FOUND_BY_SEARCH
    return None


def without_words_searched_for(stage):
    # `process\.env` is a word in code, while a pattern that starts at the dot may stand for the file's own name
    return re.sub(r'(?<=\w)\\\.env(?![\w-])', '_', stage) if SEARCHED_TEXT.fullmatch(stage) else stage


def names_secret_file(text, toks, cwd):
    return bool(SECRET_FILE.search(text)) or any(secret_path(normal_path(t, cwd) or '') for t in dict.fromkeys(toks) if not t.startswith('-'))


def commit_leak(toks, cwd):
    if 'commit' not in toks[1:3]:
        return False
    whole = lambda t: next((o + t[len(t.partition('=')[0]):] for o in (*COMMIT_READS, *COMMIT_SHOWS, '--verbose')
                            if len(t.partition('=')[0]) > 3 and o.startswith(t.partition('=')[0])), t)
    opts, named = shellread.options([whole(t) for t in toks[toks.index('commit') + 1:]], COMMIT_TAKES)
    read = [opts[o] for o in COMMIT_READS if o in opts]
    read += [t.partition('<')[2] or after for t, after in zip(named, [*named[1:], '']) if re.match(r'\d*<(?![<(&])', t)]
    if {'-p', '--patch'} & set(opts) or {'-v', '--verbose'} & set(opts) and {*COMMIT_SHOWS, '-z'} & set(opts):
        read += named
    return any(names_secret_file(f, [f], cwd) for f in read)


def substituted_leak(stage, cwd):
    # what it reads may reach the screen through the command around it, so no exemption of that command applies
    for m in SUBSTITUTION.finditer(stage):
        body = next(g for g in m.groups() if g is not None)
        body = 'cat ' + body[1:] if body.lstrip().startswith('<') else body
        if names_secret_file(body, words_of(body)[0], cwd):
            return True
    return False


@functools.lru_cache(maxsize=None)
def stage_leak(stage, cwd, listings=True):
    said, toks = words_of(stage)
    # env is a wrapper too: with no program after it, it is the dump
    found = next((what for what in (dump_or_value(t) for t in (said, toks) if t) if what and (listings or what != LISTING)), None)
    if found:
        return found
    if substituted_leak(stage, cwd):
        return SECRET_READ
    if not toks:
        return None
    prog = toks[0].rsplit('/', 1)[-1]
    in_place = prog == 'sed' and any(re.fullmatch(r'-[a-zA-Z]*i.*|--in-place(?:=.*)?', w) for w in toks[1:])
    if prog == 'git' and commit_leak(toks, cwd):
        return SECRET_READ
    if prog in NO_OUTPUT or in_place or prog == 'git' and GIT_QUIET & set(toks[1:3]) or named_key(toks) or quiet_grep(toks):
        return None
    if names_secret_file(without_words_searched_for(stage), toks[1:], cwd):
        return SECRET_READ
    return search_reaches_secret(toks, cwd)


def safe_sink(stage, cwd):
    toks = words_of(stage)[1]
    prog = toks[0].rsplit('/', 1)[-1] if toks else ''
    if prog == 'wc' or quiet_grep(toks):
        return True
    if not re.fullmatch(r'python[\d.]*', prog):
        return False
    script = next((t for t in toks[1:] if not t.startswith('-')), None)
    return bool(script) and not {'-c', '-m'} & set(toks[1:toks.index(script)]) and \
        os.path.realpath(normal_path(script, cwd) or '') == os.path.realpath(MASK)


def one_check_of_a_yes(tool, given, cwd):
    cmd = given.get('command') if tool == 'Bash' else None
    m = CHECK_OF_A_YES.fullmatch(cmd) if isinstance(cmd, str) and cmd.isprintable() else None
    script = shellread.split_words(m['script'])[0] if m else '-'
    return not script.startswith('-') and os.path.realpath(os.path.join(cwd, script)) == os.path.realpath(APPROVAL)


def glob_takes(glob, rel):
    def expand(g):
        m = re.search(r'\{([^{}]*)\}', g)
        return [x for part in m.group(1).split(',') for x in expand(g[:m.start()] + part + g[m.end():])] if m else [g]
    pats = [x for g in re.split(r'[\s,](?![^{]*\})', glob) if g for x in expand(g)]
    def hit(p):
        # ripgrep lets a leading **/ match no folder at all; fnmatch does not
        return any(fnmatch.fnmatch(x, q) for x in (os.path.basename(rel), rel) for q in (p, re.sub(r'^(?:\*\*/)+', '', p)))
    keep = [p for p in pats if not p.startswith('!')]
    return (not keep or any(hit(p) for p in keep)) and not any(hit(p[1:]) for p in pats if p.startswith('!'))


def plain_worker_file(path, top):
    if not path.endswith('.settings.json'):
        return False
    try:
        import worker_file
    except Exception:
        return False
    return worker_file.plain(path, top)


@functools.lru_cache(maxsize=None)
def secrets_under(top, follow=False, assume_past_limit=True, skip=('.git', 'node_modules')):
    found, seen = [], 0
    for here, dirs, files in os.walk(top, followlinks=follow):
        dirs[:] = [d for d in dirs if d not in skip]
        found += [os.path.relpath(f, top) for f in (os.path.join(here, f) for f in files) if secret_path(f) and not plain_worker_file(f, top)]
        seen += 1
        if seen > WALK_LIMIT:
            found += list(SECRET_EXAMPLES) if assume_past_limit else []
            break
    return found


def grep_tool_leak(given, path, cwd):
    glob = str(given.get('glob') or '')
    top = path or cwd
    if os.path.isfile(top):
        return secret_path(top) and (not glob or glob_takes(glob, os.path.basename(top)))
    candidates = secrets_under(top) if os.path.isdir(top) else list(SECRET_EXAMPLES)
    if not glob:
        return bool(candidates)
    named = [x for x in SECRET_EXAMPLES if not glob.lstrip().startswith('!') and glob_takes(glob, x)]
    tail = glob.rsplit('/', 1)[-1]
    if not glob.lstrip().startswith('!') and 'settings' in tail and '.json' in tail:
        named += [x for x in SETTINGS_EXAMPLES if glob_takes(glob, x)]
    envs = [rel for rel in candidates if os.path.basename(rel).startswith('.env')]
    return any(glob_takes(glob, rel) for rel in envs + named)


def pipelines(cmd):
    out, stages, cur, quote, i = [], [], '', None, 0
    while i < len(cmd):
        ch, nxt = cmd[i], cmd[i + 1:i + 2]
        if quote or ch in '"\'':
            quote = None if ch == quote else quote or ch
            cur += ch
        elif ch == '\\':
            cur, i = cur + cmd[i:i + 2], i + 1
        elif ch == '|' and nxt != '|' and not cur.endswith('>'):
            stages.append(cur)
            cur = ''
            i += nxt == '&'
        elif ch in ';\n|' or ch == '&' and not (nxt == '>' or cur.endswith('>')):
            out.append([*stages, cur])
            stages, cur = [], ''
            i += ch == nxt and ch in '&|'
        else:
            cur += ch
        i += 1
    return [[s.strip() for s in p] for p in [*out, [*stages, cur]]]


SHELL_C = re.compile(r'''(?<![\w./-])(?:ba|z|da|k)?sh\s+(?:-\w+\s+)*-c\s+(["'])(.*?)\1''', re.S)


def shell_leak(cmd, cwd, listings=True):
    for stages in pipelines(cmd):
        found = next(filter(None, (stage_leak(s, cwd, listings) for s in stages)), None)
        if found and not (len(stages) > 1 and safe_sink(stages[-1], cwd)):
            return found
    inner = [next(g for g in m.groups() if g is not None) for m in SUBSTITUTION.finditer(cmd)] + [m.group(2) for m in SHELL_C.finditer(cmd)]
    return next(filter(None, (shell_leak(body, cwd, listings) for body in inner if body != cmd)), None)


def moved_to(stage, folders, moved):
    words = words_of(stage)[0]
    if {'eval', 'trap'} & set(words):
        words = ' '.join(words).split()
    at = next((i for i, w in enumerate(words) if w.lstrip('({') in MOVES), None)
    if at is None or shellread.ONLY_READS.search(stage) or shellread.COMMIT.search(stage):
        return [], False
    names = [re.split('[<>]', w)[0].rstrip(')`') for w in words[at + 1:] if w == '-' or not w.startswith(('-', '+'))]
    back = '-' in names or words[at].lstrip('({') == 'popd'
    out = [None] if back and not moved else []
    for name in [n for n in names if n not in ('', '-')] or ([] if back else ['~']):
        name = re.sub(r'^(?:~|\$HOME|\$\{HOME\})(?=/|$)', lambda _: os.path.expanduser('~'), name)
        out += [None] if EXPANDS.search(name) else []
        for folder in folders:
            path = os.path.join(folder or '/', name)
            out += [p for p in (os.path.normpath(path), os.path.realpath(path)) if (folder or name.startswith('/')) and os.path.isdir(p)]
    return out, True


def leak_after_a_move(cmd, folders, judged, listings=True):
    folders, moved, lines = list(folders), False, pipelines(cmd.replace('\\\n', ''))
    astray = [None] if SETS_WHERE_CD_GOES.search(cmd) or os.environ.get('CDPATH') else []
    for _ in range(2 if RUNS_AGAIN.search(cmd) else 1):
        for stages in lines:
            for stage in stages:
                if MOVE.search(stage) and (stage, len(folders)) not in judged:
                    judged.add((stage, len(folders)))
                    to, moves = moved_to(stage, folders, moved)
                    moved = moved or moves
                    to += astray if moves else []
                    folders += [f for f in dict.fromkeys(to) if f not in folders]
                bare = OPENING.sub('', stage)
                bare = bare.rstrip(') ') if bare.count(')') > bare.count('(') else bare
                for folder in folders if len(folders) > 1 or bare != stage else ():
                    if (bare, folder, stages[-1]) in judged:
                        continue
                    judged.add((bare, folder, stages[-1]))
                    if len(judged) > JUDGED_LIMIT or len(folders) > FOLDER_LIMIT:
                        return TOO_LONG if SEARCHES.search(cmd) else None
                    found = stage_leak(bare, folder, listings) if folder else unknown_folder_leak(bare)
                    if found and not (len(stages) > 1 and safe_sink(stages[-1], folder or '/')):
                        return found
    inner = [next(g for g in m.groups() if g is not None) for m in SUBSTITUTION.finditer(cmd)] + [m.group(2) for m in SHELL_C.finditer(cmd)]
    return next(filter(None, (leak_after_a_move(body, folders, judged, listings) for body in dict.fromkeys(inner) if body != cmd)), None)


def unknown_folder_leak(stage):
    m = ONE_SEARCH.fullmatch(stage)
    if m and included(shellread.split_words(m['search'])) and not takes_a_secret(shellread.split_words(m['search']), SECRET_NAMES):
        return None
    return UNKNOWN_FOLDER if search_reaches_secret(words_of(stage)[1], None) else None


def included(toks):
    globs = [t.split('=', 1)[1] for t in toks if t.startswith('--include=')]
    return [f'*.{end}' for g in globs if '{' in g for end in g[3:-1].split(',')] + [g for g in globs if '{' not in g]


def takes_a_secret(toks, names):
    return any(fnmatch.fnmatchcase(os.path.basename(n).casefold(), g.casefold()) for g in included(toks) for n in names)


def top_folder(cwd):
    # read as bytes, less the newlines the shell drops, so that an odd name is never taken for its neighbour's
    try:
        said = subprocess.run([*common.GIT, '-C', cwd, 'rev-parse', '--show-toplevel'], capture_output=True, timeout=TOP_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    return os.fsdecode(said.stdout.rstrip(b'\n')) or None if said.returncode == 0 else None


def in_brackets(cmd):
    line = cmd.strip(' \n')
    inner = line[1:-1].lstrip(' ')
    return 'cd ' + inner[3:].rstrip(' ') if line[:1] == '(' and line[-1:] == ')' and inner.startswith('cd ') else None


def unbracketed(cmd, cwd):
    inner = in_brackets(cmd)
    one = inner and ONE_SEARCH.fullmatch(inner)
    return inner if one and (not one['apart'] or one_clean_search(inner, cwd)) else cmd


def one_clean_search(cmd, cwd):
    m = ONE_SEARCH.fullmatch(cmd.strip(' \n'))
    if not m or not (m['top'] or m['folder'] or '--include=' in m['search']) or os.environ.get('CDPATH') or os.environ.get('GREP_OPTIONS'):
        return False
    if m['apart'] and not one_clean_search(m['search'], cwd):
        return False
    here = os.path.realpath(cwd)
    if m['top'] or m['folder']:
        to = top_folder(cwd) if m['top'] else os.path.join(cwd, shellread.split_words(m['folder'])[0])
        if not to:
            return False
        here = os.path.realpath(to)
        # the shell follows `..` by name and grep by the disk: a folder the two read differently is not a plain one
        if os.path.realpath(os.path.normpath(to)) != here or not os.path.isdir(here) or not os.access(here, os.X_OK):
            return False
    toks = shellread.split_words(m['search'])
    opts, args = grep_options(toks)
    if SECRET_FILE.search(without_words_searched_for(m['search'])) or takes_a_secret(toks, SECRET_NAMES):
        return False
    for path in args[1:] or ['.']:
        real = os.path.realpath(os.path.join(here, path))
        if secret_path(real):
            return False
        if 'r' in opts and os.path.isdir(real):
            found = secrets_under(real, skip=())
            if found and (not included(toks) or takes_a_secret(toks, found)):
                return False
    return True


def data_bodies_muted(cmd):
    data = shellread.heredoc_data(cmd)

    def mute(m):
        if not data(m):
            return m.group(0)
        head, body = m.group(0).split('\n', 1)
        return head + '\n' + re.sub(r'[$<>](?=\()|`', ' ', body)
    return shellread.HEREDOC.sub(mute, cmd)


NOTE_OPENER = re.compile(r"""<<-? *(['"])[A-Za-z0-9_]+\1""")
NOTE_CHAR = r'[\w./@%+,:=-]'
# a note written over one of these programs would be run by the next part
NOT_A_PROGRAM = ''.join(rf"""(?<![\s/>'"](?i:{name}))""" for name in ('cat', 'tee', 'mkdir', 'ls', 'git'))
NOTE_WORD = rf"""(?:(?!=){NOTE_CHAR}++{NOT_A_PROGRAM}|'(?:{NOTE_CHAR}| )*+{NOT_A_PROGRAM}'|"(?:{NOTE_CHAR}| )*+{NOT_A_PROGRAM}")"""
NOTE_PART = re.compile(rf'(?:cd|cat|tee|mkdir|echo|ls|true)(?:[ \t]++(?:>>?[ \t]*+)?{NOTE_WORD})*+', re.A)
COMMIT_FLAGS = r'(?:[ \t]++(?:-q|--quiet|-a|-s|--allow-empty))*'
NOTE_COMMIT = re.compile(rf'git[ \t]++(?:commit{COMMIT_FLAGS}[ \t]++(?:-F[ \t]++-|--file=-){COMMIT_FLAGS}(?:[ \t]++--(?:[ \t]++{NOTE_WORD})++)?'
                         rf'|tag[ \t]++-a[ \t]++(?!-){NOTE_CHAR}++[ \t]++-F[ \t]++-)', re.A)


def notes_apart(cmd):
    found = shellread.HEREDOC.found(cmd)
    if not found or '\0' in cmd:
        return None
    for m in found:
        head = m.group(0).split('\n', 1)[0]
        opener = head[len(m.group(1)):len(head) - len(m.group(4))]
        if not NOTE_OPENER.fullmatch(opener) or m.group(1)[-1:] not in (' ', '\t'):
            return None
    rest = shellread.HEREDOC.sub(lambda m: m.group(1) + m.group(4), cmd)
    parts = [part.strip(' \t') for part in re.split(r'&&|[;\n]', rest)]
    commits = [part for part in parts if part and not NOTE_PART.fullmatch(part)]
    if commits and (len(commits) > 1 or len(found) > 1 or not NOTE_COMMIT.fullmatch(commits[0]) or NAMED_IN_A_NOTE.search(commits[0])
                    or any('>' in part or part.startswith('tee') for part in parts)):
        return None
    starts = [m.start() + m.group(0).index('\n') + 1 for m in found]
    if [(at, m.end()) for at, m in zip(starts, found)] != [(start, closed) for _, start, _, closed in shellread.read_shell(cmd)[1]]:
        return None
    halves = lambda m: m.group(0).split('\n', 1)
    with_notes = shellread.HEREDOC.sub(lambda m: halves(m)[0] + '\n' + NAMED_IN_A_NOTE.sub('x', halves(m)[1]), cmd)
    without = shellread.HEREDOC.sub(lambda m: halves(m)[0], cmd)
    return with_notes, without


def secret_what(tool, given, cwd):
    cmd = shell_text(tool, given)
    if cmd:
        for read in (secrets_under, stage_leak):
            read.cache_clear()
        if one_check_of_a_yes(tool, given, cwd):
            return None
        cmd = unbracketed(cmd, cwd)
        if one_clean_search(cmd, cwd):
            return None
        # another tool may join several texts or hold another language, where these lines are no heredoc
        one_text = tool.lower() == 'bash' and not given.get('code') and not given.get('commands')
        misread = (said for text in shell_texts(tool, given) for said in shellread.as_shells_read(text, stages=True))
        # lazily, so that an error in a later reading never drops the answer of the first
        note = one_text and notes_apart(cmd)
        # a misread text may be a part of the call, and what that part writes the rest may run, unless the whole call is a note
        again = ((half, True) for text in misread for half in (note and notes_apart(text) or [text]))
        readings = ((data_bodies_muted(half), listings) for half, listings in
                    itertools.chain([(note[0], False), (note[1], True)] if note else [(cmd, True)], again))
        return next(filter(None, (shell_leak(c, cwd, listings) or (leak_after_a_move(c, [cwd], set(), listings) if MOVE.search(c) else None)
                                  for c, listings in readings)), None)
    low = tool.lower().rsplit('__', 1)[-1]
    path = normal_path(given.get('file_path') or given.get('path'), cwd) if isinstance(given, dict) else None
    if low in ('read', 'ctx_execute_file') and path and secret_path(path):
        return SECRET_READ
    if low == 'grep' and (tool == 'grep' or given.get('output_mode') == 'content') and grep_tool_leak(given, path, cwd):
        return FOUND_BY_SEARCH if os.path.isdir(path or cwd) else SECRET_READ
    return None


def basis_why(data, cwd, path=None, named=()):
    look = lambda: common.unreadable_basis(data.get('session_id'), cwd, path, bool(os.environ.get('TRAMPO_WORKER')), named)
    # a sync or a cloud drive may be putting the file back
    f, said = look() and (time.sleep(0.1) or look()) or (None, None)
    way = ('If the person moved it, a new session in the new place works. If it was removed for good, a new session works too, or a person makes the folder again with its workspace.yaml' if said == 'the folder is gone' else
           f'They look at it with `ls -ld {shlex.quote(str(f))}`, then make it readable (`chmod u+rwX`) or put the right one back from git or a copy')
    return f and (f'{shown(str(f), 300)}: {said}. The checks rely on it, so no command and no write runs until it is right; Read and Grep go on. Leave it '
                  f'and tell the person, who sets it right in a terminal of their own. {way}. This session then goes on without a restart')


def basis_news(data):
    # beside the sitting's record, since the workspace may be what can't be written
    note = common.config_dir() / 'faults' / re.sub(r'[^\w-]', '', str(data.get('session_id')))
    why = basis_why(data, data.get('cwd') or os.getcwd()) or ''
    if why == (common.read_record(note) or ''):
        return None
    common.write_record(note, why)
    return why and f"Trampo refuses this session's commands and writes. {why}"


def secret_why(data, cwd, basis=None, named=()):
    tool, given = str(data.get('tool_name') or ''), data.get('tool_input') or {}
    what = secret_what(tool, given, cwd)
    if not what:
        return None

    def blocks(w):
        mode = hook_mode(w, 'secret-read')
        if mode != 'off':
            common.hook_log(w, {'hook': 'secret-read', 'tool': tool, 'session': data.get('session_id'), 'what': what,
                                'blocked': mode == 'block'})
        return mode == 'block'
    ws = None if basis else common.find_workspace(cwd)
    tracked = f'search the files git tracks with {GIT_GREP}, ' if what in (FOUND_BY_SEARCH, UNKNOWN_FOLDER, TOO_LONG) else ''
    mentioned = 'file' if what == SECRET_READ else 'command' if what in (LISTING, FOUND_BY_SEARCH, UNKNOWN_FOLDER, TOO_LONG) and '<<' in (shell_text(tool, data.get('tool_input') or {}) or '') else ''
    note = INCLUDE_COUNTS if tracked and '--include' in (shell_text(tool, given) or '') else ''
    note += f"; a text that only mentions such a {mentioned} is written with the runtime's file tool" if mentioned else ''
    return (f'this call would print {what} into the transcript: {tracked}read one named non-secret key instead (jq \'.<key>\' <file>, '
            f'grep \'^<NAME>=\' <file>), or pipe that one command into python3 -B {MASK} as the last stage, with no '
            f'{{ }} group in front and nothing after{note}') if not ws or in_turn(SECRET_SECONDS, ws, sum(judges(data, ws, cwd, None, named), [])[1:], blocks, raises=True) else None


PENDING = []


def gate(data):
    # the push check runs last, so that it never delays a refusal or a later check
    return decided(GATE_ENDS, lambda: gate_why(data, push_check))


def gate_said(data):
    try:
        why = gate(data)
    except OutOfTime:
        intime.broken(data, 'OutOfTime', intime.REFUSAL)
    return {'refuse': why} if why else {'tell': UNRECORDED_YES[0], 'context': UNRECORDED_YES[0]} if UNRECORDED_YES else None


def gate_why(data, last=lambda *call: None):
    PENDING.clear()
    FAILED.clear()
    UNRECORDED_YES.clear()
    window.CALL.clear()
    window.CALL.update(data)
    began, one, held = time.monotonic(), guarded(None, 'as_shells_read', lambda: joined_call(data)), []
    misread = guarded(None, 'as_shells_read', lambda: misread_calls(data)) or []
    same = guarded(None, 'respelled', lambda: [call for call in map(respelled, filter(None, (data, one, *misread))) if call]) or []

    def read(call):
        READING[:] = [Reading()]
        held.extend(READING)
        try:
            return read_call(call)
        finally:
            READING.clear()

    def read_again(call):
        try:
            return True, limited(JOINED_BY - (time.monotonic() - began), lambda: guarded(None, 'read_again', lambda: read(call)))
        except OutOfTime:
            if time.monotonic() - began < JOINED_BY - 0.1:
                raise
            return False, None

    common.LOGGED = set() if one or misread or same else None
    why = read(data)
    # both forms, since joining can make a << and the end of a text is stripped
    exact = one and not shellread.CONFUSES.search('\n'.join(shell_text(call['tool_name'], call['tool_input']) for call in (data, one)))
    if exact and why and held[0].unnamed:
        done, said = read_again(one)
        why = said or (None if done and held[0].unnamed in [(ws, line['gate']) for ws, _, line in held[1].yeses] else why)
    elif one and not why:
        why = read_again(one)[1]
    for call in misread:
        why = why or read_again(call)[1]
    for call in same:
        why = why or guarded(None, 'read_again', lambda: read(call))
    why = why or fault(data)
    common.LOGGED = None
    if not why and PENDING:
        ws, *others = dict.fromkeys(p[0] for p in PENDING)
        cmds, cwd = [*dict.fromkeys(p[2] for p in PENDING)], PENDING[0][3]
        why = in_turn(PUSH_SECONDS, ws, others, lambda w: last(w, data, cmds, cwd), raises=True)
    PENDING.clear()
    common.HEAL_LEFT = min(common.HEAL_LEFT, GATE_ENDS - (time.monotonic() - began))
    return settle(why, held)


def settle(why, held):
    uses = [] if why else [use for r in held for use in r.uses]
    if not uses:
        return settled(why, held)
    import merge_grant
    # counted again under a lock, since calls of one moment each saw the same uses
    with contextlib.ExitStack() as locks:
        try:
            for ws in {str(use[0]): use[0] for use in uses}.values():
                locks.enter_context(merge_grant.alone(ws, USE_SECONDS))
            whys = [(use, merge_grant.full(*use)) for use in uses]
        except merge_grant.Unknown as e:
            whys = [(use, str(e)) for use in uses]
        why = next((grant_closed(use[2], said) + 'An approver\'s typed yes opens it instead' for use, said in whys
                    if said and hook_mode(use[0], 'gate') != 'log'), None)
        return settled(why, held)


def settled(why, held):
    # a refused call uses up no yes, and one read more than once uses each once
    yeses = [] if why else {json.dumps([str(y[0]), *y[1:]]): y for r in held for y in r.yeses}.values()
    # every ledger is tried before the first line, or a refused call would leave the yes used in one of them
    for ws, sid, _ in yeses:
        lost = common.ledger_refusal(ws, sid)
        why = why or (UNRECORDED + shown(lost, 500) if lost and hook_mode(ws, 'gate') != 'log' else None)
    if not why:
        answered = {a.name: (a, code) for r in held for a, its, code in r.asks if not its}
        gone = [a for a, code in answered.values() if not a.over(code)]
        why = window.USED if gone and hook_mode(gone[0].ws, 'gate') != 'log' else None
    for ws, sid, line in [] if why else yeses:
        lost = None if why else approve(ws, sid, line)
        why = why or (lost if hook_mode(ws, 'gate') != 'log' else None)
    for (ws, store), now in [w for r in held for w in r.waits.items()]:
        was = waits_at(store)
        keep_waiting(ws, store, {**now, **was} if why else {k: v for k, v in was.items() if k in now})
    printed = guarded(None, 'window_line', lambda: next((a.printed() for r in held for a, its, _ in r.asks if its and its in why), '')) if why else ''
    return why + printed if printed else why


def push_check(ws, data, cmds, cwd):
    # unlike in `guarded`, an error here refuses the push when the mode is block
    pushing, named = False, re.search(r'(?<![\w-])push(?![\w-])', '\n'.join(cmds))
    try:
        here = common.active(ws, data.get('session_id'))
        subject = here and here[1] in (None, 'card') and subject_of(ws, here[0])
        if subject and named:
            pushing = True
            mode = common.hook_mode(ws, 'push-proof', 'log')
            refused = pushcheck.run(ws, subject, cmds, cwd, mode=mode)
            return ' '.join(refused) if refused else None
    except (Exception, OutOfTime) as e:
        common.hook_log(ws, {'hook': 'push-check', 'error': type(e).__name__})
        if (pushing or named and isinstance(e, OutOfTime)) and 'block' in (_mode_or_block(ws, 'push-proof'), _mode_or_block(ws, 'card-check')):
            return f'the push check failed with {type(e).__name__}, so this push is refused until it runs: tell the person'
    return None


def _mode_or_block(ws, name):
    try:
        return common.hook_mode(ws, name, 'log')
    except Exception:
        return 'block'


# a shell command or a write is refused when one of these fails; any other check that fails lets the call through
MUST_ANSWER = {**dict.fromkeys(('as_shells_read', 'respelled', 'named', 'judges'), intime.EVERYTHING), 'read_again': intime.EVERYTHING, 'answer_of': intime.EVERYTHING, 'secret_why': 'secrets',
               **dict.fromkeys(('records_why', 'ledger_why'), 'writes to the ledger'),
               **dict.fromkeys(('control_why', 'git_takes', 'removed_controls', 'team_copy_why', 'journal_why', 'adopt_why'), 'control files'),
               **dict.fromkeys(('gated_why', 'skip_close_why', 'review_yes_why', 'outside_why'), 'gated actions')}
FAILED = []


def fault(data):
    return intime.FAULT % ' and '.join(dict.fromkeys(FAILED)) if FAILED and data.get('tool_name') not in intime.ONLY_READ else None


def guarded(ws, name, check):
    # `ws` may be a callable, looked up only to log: a lookup that raises must not run ahead of a check
    try:
        return check()
    except Exception as e:
        FAILED.extend([MUST_ANSWER[name]] if name in MUST_ANSWER else [])
        try:
            ws = ws() if callable(ws) else ws
        except Exception:
            ws = None
        with contextlib.suppress(Exception):
            common.hook_log(ws, {'hook': 'gate', 'skipped': name, 'error': type(e).__name__})
        return None


def first(ws, checks):
    for name, check in checks:
        why = guarded(ws, name, check)
        if why:
            return why
    return None


PUSH_BYPASS = ('this skips git\'s own hooks, where the team\'s boundary check runs, names another git folder or work tree, or sets a variable that moves the runtime\'s or git\'s own configuration. '
               'Push plainly; if the check refuses, fix what it names or hand it to an approver')
SENDS = re.compile(r'(?<![\w-])(?:git-)?(?:send-pack|http-push)(?![\w.-])')
MOVES_PUSH = {'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'TRAMPO_PASS_PRE_PUSH'}
CONFIG_TAKES = ('-f', '--file', '--type', '--default', '--comment', '--value', '--url', '--blob')


def moves_hooks(ws, args, folder):
    # None when the caller has to ask which repository it is run in
    import prepush
    opts, words = shellread.options(args, CONFIG_TAKES)
    verb = words.pop(0) if words[:1] in (['set'], ['unset'], ['get'], ['list']) else ''
    if not words or words[0].lower() != 'core.hookspath' or verb in ('get', 'list') or any(o.startswith('--get') for o in opts):
        return False
    if verb == 'unset' or {'--unset', '--unset-all'} & set(opts):
        outside = prepush.hooks_paths(ws)[1]
        if not outside or prepush.same_folder(outside, prepush.hooks_dir(ws)) or {'--global', '--system'} & set(opts):
            return False
    elif len(words) < 2:
        return False
    file = opts.get('--file') or opts.get('-f')
    return prepush.same_folder(os.path.dirname(os.path.join(folder, file)), prepush.common_git_dir(ws)) if file else None


def push_skips(cmd, ws, cwd):
    import prepush
    kept, names = set(), lambda words: {w.partition('=')[0] for w in words if '=' in w} & MOVES_PUSH
    for folder, toks in shellread.placed_within(cmd, str(cwd)) + shellread.placed_if_cd_fails(cmd, str(cwd)):
        # an unknown folder is no repository: only a full path on the command still names one
        folder, start = folder or os.sep, shellread.program_at(toks)
        rest = toks[start:] or ['']
        if rest[0] in ('', 'export', 'declare', 'typeset', 'readonly') or shellread.texts_to_run(toks):
            kept |= names(toks)
        if rest[0] == 'unset':
            kept -= set(rest)
        program, at, place, aliases = os.path.basename(rest[0]), 1, [], {}
        while program == 'git' and at < len(rest) and rest[at].startswith('-'):
            option = rest[at:at + (2 if rest[at] in shellread.GIT_VALUE_OPTIONS else 1)]
            folder = os.path.join(folder, os.path.expanduser(option[-1])) if option[0] == '-C' else folder
            place += option if option[0].partition('=')[0] in ('--git-dir', '--work-tree') else []
            if option[0] == '-c' and option[-1].lower().startswith('alias.'):
                key, _, value = option[-1].partition('=')
                aliases[key.lower().split('.')[1]] = value
            at += len(option)
        call = rest[at:] if program == 'git' else [program[4:], *rest[1:]] if program.startswith('git-') else []
        if not call or call[1:2] in (['--help'], ['-h']):
            continue
        sends = call[0] in ('send-pack', 'http-push') or call[0].lower() in aliases and any(map(SENDS.search, aliases.values()))
        moved = kept | names(toks[:start]) or place
        hooks_moved = call[0] == 'config' and moves_hooks(ws, call[1:], folder)
        if hooks_moved:
            return True
        if sends or call[0] == 'push' and moved or hooks_moved is None:
            # a full path in --git-dir leads there from any folder, also from one that git can't open
            ok, here = common.git(folder if os.path.isdir(folder) else os.sep, *place, 'rev-parse', '--path-format=absolute', '--git-common-dir')
            if ok and os.path.samefile(here, prepush.common_git_dir(ws)):
                return True
    return False


CD_MAY_FAIL = ('\nA folder this line changes to can\'t be entered now. If the change fails, the shell goes on in the folder it was in, so what follows '
               'is judged there too. If that is the reason, write `cd <folder> && ...`, or use full paths')
PIPED_PUSH = ('this push, or the pre-push check run by hand, is piped into another program, and the shell then reports that program\'s exit status, '
              'so a refusal does not stop the line. Redirect the output to a file and read it in a second call, or run `set -o pipefail` first')


def own_record_why(data, cwd):
    f = common.own_no_record(data.get('session_id'), cwd)
    if not f:
        return None
    way = ('takes it away and dispatches the item again' if f.parent.name == 'bound'
           else 'takes it away, or starts a new session')
    return (f'{shown(str(f), 300)} is larger than any record the hooks write, or no plain file, so what this session belongs to is not known and '
            f'the call did not run. Leave it as it is and tell the person, who looks at it in a terminal of their own and {way}')


def read_call(data):
    tool, given = str(data.get('tool_name') or ''), data.get('tool_input') or {}
    cwd = data.get('cwd') or os.getcwd()
    here = lambda: common.find_workspace(cwd)
    cmd, raw = shell_text(tool, given), file_tool_path(tool, given)
    path = normal_path(raw, cwd) if raw else None
    above = guarded(None, 'above', lambda: common.workspaces_above(cwd, *([path] if path else []))) or []
    if len(above) > MOST_WORKSPACES:
        return CROWDED + ', '.join(shown(str(w), 200) for w in above[:MOST_WORKSPACES]) + ', ...'
    named = guarded(None, 'named', lambda: common.workspaces_named(cmd or str(given.get('file_path') or given.get('path') or ''),
                                                                      [cwd, *filter(os.path.isdir, dict.fromkeys(f for f, _ in shellread.placed_within(cmd or '', cwd) if f))])) or []
    basis = guarded(None, 'basis_why', lambda: basis_why(data, cwd, path, named))
    why = guarded(here, 'secret_why', lambda: secret_why(data, cwd, basis, named))
    if why:
        return why
    if not cmd and not raw:
        return None
    if basis:
        return basis
    why = guarded(here, 'own_record_why', lambda: own_record_why(data, cwd))
    if why:
        return why
    unreadable = ('this file tool names a path that does not read as one file on this machine (another host, an encoded slash, '
                  'a list or a number): write to a path spelled out in full') if raw and not path else None
    why = first(here, [('read_only_why', lambda: read_only_why(cmd, raw, path)), ('declared_why', lambda: declared_why(cmd, path, cwd))])
    if why:
        return why
    ws = (guarded(None, 'lookup', here) or (path and guarded(None, 'lookup', lambda: common.find_workspace(Path(path).parent)))
          or guarded(None, 'lookup', lambda: common.bound_workspace(cwd)))
    if ws:
        guarded(None, 'sitting', lambda: common.sitting_workspace(data.get('session_id'), ws))
    runtime = ('transcripts_why', lambda: transcripts_why(cmd, path, cwd, data))
    whole, far = guarded(ws, 'judges', lambda: judges(data, ws, cwd, path, named)) or ([ws] if ws else [], [])
    if len(whole) > MOST_WORKSPACES + 1:
        return CROWDED + ', '.join(shown(str(w), 200) for w in whole)

    def ask(w):
        had = len(FAILED)
        # settings that can't be read are no fault of Trampo, and other tools have a file of this name
        why = guarded(w, 'answer_of' if common.names_a_workspace(w) else 'settings', lambda: answer_of(w, data, cmd, path, cwd, unreadable, w in far))
        if FAILED[had:] and hook_mode(w, 'gate', cfg=approval.approved_config(w)) != 'block':
            del FAILED[had:]
        return why and (why if w == ws else f'{w} is a workspace with a say on this call too, and it answers: {why}')
    if whole or far:
        guarded(ws, 'mark_worker', lambda: mark_worker(data))
        first_asked, *others = whole + far
        return in_turn(GATE_SECONDS, first_asked, others, ask, raises=True)
    return first(None, [('worker_reach_why', lambda: worker_reach_why(None, data, path)), ('unreadable', lambda: unreadable), runtime])


def note_origin(ws):
    name = common.team_branch(ws) if common.storage_of(ws) == 'git' else ''
    common.ruled_by_origin(ws, common.NOT_SETTLED if name is None and any((common.named_branches(ws)[0] or {}).values()) else name)


def answer_of(ws, data, cmd, path, cwd, unreadable, away):
    tool = str(data.get('tool_name') or '')
    runtime = ('transcripts_why', lambda: transcripts_why(cmd, path, cwd, data))
    guarded(ws, 'note_origin', lambda: note_origin(ws))
    guarded(ws, 'filed', lambda: filed(ws, data.get('session_id')))
    guarded(ws, 'gated', lambda: gated(ws, data.get('session_id')))
    try:
        card = worker_item(ws, data)
        if card and data.get('tool_use_id'):
            event.qa_note(ws, data['tool_use_id'], card)
    except Exception as e:
        common.hook_log(ws, {'hook': 'qa-note', 'error': type(e).__name__})
    reach = guarded(ws, 'worker_reach_why', lambda: worker_reach_why(ws, data, path))
    if reach:
        return reach
    cfg = approval.approved_config(ws)
    if cmd:
        PENDING.append((ws, data, cmd, cwd))
    try:
        flagged = guard_why(ws, data, cmd, path)
    except Exception as e:
        common.hook_log(ws, {'hook': 'worker-guard', 'error': type(e).__name__, 'tool': tool})
        flagged = None
    guard = hook_mode(ws, 'worker-guard', 'log', cfg=cfg) if flagged else 'off'
    if guard == 'block':
        return flagged
    if guard == 'log':
        common.hook_log(ws, {'hook': 'worker-guard', 'would_block': True, 'tool': tool, 'session': data.get('session_id'),
                             'why': flagged[:200]})
    launch = guarded(ws, 'agent_launch_why', lambda: agent_launch_why(ws, data, cmd, path))
    launch_mode = hook_mode(ws, 'agent-launch', cfg=cfg) if launch else 'off'
    if launch_mode == 'block':
        return launch
    if launch_mode == 'log':
        common.hook_log(ws, {'hook': 'agent-launch', 'would_block': True, 'tool': tool, 'session': data.get('session_id'),
                             'why': launch[:200]})
    mode = hook_mode(ws, 'gate', cfg=cfg)
    if mode == 'off':
        return None
    team_copy = ('team_copy_why', lambda: team_copy_why(ws, data, cmd, path, cwd))
    gated_action = ('gated_why', lambda: cmd and gated_why(ws, cfg, data, cmd))
    if away:
        why = first(ws, [('unreadable', lambda: unreadable), runtime, team_copy, gated_action])
        if why and mode == 'log':
            common.hook_log(ws, {'hook': 'gate', 'would_block': True, 'tool': tool, 'why': why[:200]})
            return None
        return why or None
    why = first(ws, [
        ('unreadable', lambda: unreadable),
        ('records_why', lambda: records_why(ws, cmd, path, tool, cwd)),
        ('ledger_why', lambda: ledger_why(ws, cmd, path, one_command(tool, data.get('tool_input') or {}))),
        runtime,
        ('stub_why', lambda: stub_why(ws, cmd, path, cwd)),
        ('spawn_why', lambda: cmd and spawn_why(cmd, ws)),
        ('push_bypass', lambda: cmd and shellread.push_bypass(cmd) and PUSH_BYPASS),
        ('push_skips', lambda: cmd and push_skips(cmd, ws, cwd) and PUSH_BYPASS),
        ('piped_push', lambda: cmd and shellread.piped_push(cmd) and PIPED_PUSH),
        ('control_why', lambda: control_why(ws, data, cmd, path)),
        team_copy,
        ('journal_why', lambda: cmd and journal_why(ws, data, cmd)),
        ('adopt_why', lambda: cmd and adopt_why(ws, data, cmd)),
        ('skip_close_why', lambda: cmd and skip_close_why(ws, data, cmd)),
        ('review_yes_why', lambda: cmd and review_yes_why(ws, data, cmd)),
        gated_action,
        ('outside_why', lambda: outside_why(ws, cfg, data, path)),
    ])
    if why and cmd and guarded(ws, 'cd_may_fail', lambda: shellread.placed_if_cd_fails(cmd, cwd)):
        why += CD_MAY_FAIL
    if why and mode == 'log':
        common.hook_log(ws, {'hook': 'gate', 'would_block': True, 'tool': tool, 'why': why[:200]})
        return None
    return why or None

WRITERS = ('Edit', 'Write', 'MultiEdit', 'NotebookEdit')
# left to ledger_news, since hooks append to these between turns
HOOK_APPENDED = re.compile(r'^telemetry/events/[^/]+\.jsonl$')
SYNC_SCRIPT = Path(__file__).resolve().parent / 'sync.py'


def _tool_calls_in_line(line):
    if '"tool_use"' not in line:
        return ()
    try:
        content = (json.loads(line).get('message') or {}).get('content')
    except (ValueError, AttributeError):
        return ()
    if not isinstance(content, list):
        return ()
    out = []
    for b in content:
        if not isinstance(b, dict):
            continue
        if b.get('type') == 'tool_use':
            out.append((str(b.get('name') or ''), b.get('input') or {}))
    return out


def _workspace_rel(path, ws, prefix):
    abs_path = normal_path(path, ws)
    for candidate in dict.fromkeys((abs_path, os.path.realpath(abs_path))) if abs_path else ():
        if candidate.startswith(prefix):
            return candidate[len(prefix):]
    return None


def own_paths(transcript, ws):
    prefix, seen = str(ws).rstrip('/') + '/', []
    for line in transcript.split('\n'):
        for name, given in _tool_calls_in_line(line):
            if name not in WRITERS or not isinstance(given, dict):
                continue
            rel = _workspace_rel(file_tool_path(name, given), ws, prefix)
            if rel and not HOOK_APPENDED.match(rel) and rel not in seen:
                seen.append(rel)
    return seen


def changed(ws, *paths):
    out = common.git(ws, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--', *paths)[1]
    # the first record of a file changed but not staged opens with a space, and the output arrives stripped
    recs = [rec if rec[2:3] == ' ' else ' ' + rec for rec in out.split('\0') if rec]
    return [rec[3:] for rec in recs if len(rec) > 3 and not rec.startswith('R')]


def filed(ws, session):
    # noted while each is open: once a session is closed, nothing else says which sitting its ledger belonged to
    store = common.state_dir(ws) / ('filed.' + re.sub(r'[^\w-]', '', str(session)))
    sids = (common.read_record(store) or '').split()
    here = common.active(ws, session)
    if here and here[0] not in sids:
        sids.append(here[0])
        common.afterwards(lambda: common.keep_note(ws, store.name, '\n'.join(sids)))
    return sids


def gated(ws, session):
    # the controller reads this mark: a worker may have loaded the gates and never opened a record of its own
    name = re.sub(r'[^\w-]', '', str(session or ''))
    store = common.state_dir(ws) / f'gated.{name}'
    if name and not store.exists():
        common.afterwards(lambda: common.keep_note(ws, store.name, ''))


def worker_of(data):
    import run
    item = os.environ.get(run.WORKER_ENV, '')
    if not run.ITEM_ID.fullmatch(item):
        return None
    cwd = data.get('cwd') or os.getcwd()
    bound = guarded(None, 'lookup', lambda: common.bound_workspace(cwd))
    ws = (guarded(None, 'lookup', lambda: common.find_workspace(cwd)) or bound
          or guarded(None, 'lookup', lambda: common.sitting_workspace(data.get('session_id'))))
    every = [*([ws] if ws else []), *also_asked(ws, cwd)]
    # dispatch wrote the bindings where no session writes, so they tell the workspace that sent it from a planted one
    sent = {common.folder_id(b['workspace']): Path(b['workspace']) for b in common.bindings() if b.get('item') == item}
    sender = bound or next((w for w in every if common.folder_id(w) in sent), None) or (next(iter(sent.values())) if len(sent) == 1 else None)
    every = [sender] if sender else every
    return (every, item) if every else None


def mark_worker(data, prompted=False):
    # written again at each prompt, since the mark's date is read as the time of the last one
    import claims
    import run
    import runtime
    here, name = worker_of(data), re.sub(r'[^\w-]', '', str(data.get('session_id') or ''))
    if here and name:
        every, item = here

        def put(ws):
            mark = run.worker_marks(ws, item) / name
            if prompted or not mark.exists():
                try:
                    copy = claims.copy_of(ws)
                except SystemExit as e:
                    raise OSError(str(e)) from None
                text = json.dumps({'copy': copy, 'config': runtime.config_home()})
                common.afterwards(lambda: common.write_record(mark, text))
        in_turn(MARK_SECONDS, every[0], every[1:], put)


RESUMED = ('Trampo: this session is a worker that was resumed, and its start settings may be gone (settings file, added folders, plugin folder, '
           'refused tools). Look once: if AskUserQuestion is among your tools, or TRAMPO_WORKER is empty in your shell, they are. Then stop and '
           'tell the person: reopen it from the runtime\'s list of background sessions, or dispatch the item again. Otherwise go on.')


def resumed(data):
    import run
    name = re.sub(r'[^\w-]', '', str(data.get('session_id') or ''))
    if data.get('source') != 'resume' or os.environ.get(run.WORKER_ENV) or not name:
        return None

    def is_marked():
        cwd = data.get('cwd') or os.getcwd()
        whole, far = judges(data, common.find_workspace(cwd), cwd)
        return in_turn(MARK_SECONDS, None, whole + far,
                       lambda w: any(f.name == name for f in run.worker_marks(w, '').glob('*/[!.]*')))
    try:
        return {'say': RESUMED} if limited(MARK_SECONDS, is_marked) else None
    except OutOfTime:
        return None


def ledger_news(ws, rel):
    # the prompt count is appended at every prompt, so a ledger with nothing else new waits for the next line that is
    ok, theirs = common.git(ws, 'show', f'{common.team_ref(ws)}:{rel}')
    have = set(theirs.splitlines()) if ok else set()
    try:
        lines = common.plain_text(Path(ws) / rel, 'replace').splitlines()
    except OSError:
        return False
    return any(l.strip() and l.strip() not in have and '"ev": "touch"' not in l for l in lines)


def scripted(ws, transcript, session):
    out = {f'telemetry/events/{sid}.jsonl': "this session's ledger" for sid in filed(ws, session)
           if ledger_news(ws, f'telemetry/events/{sid}.jsonl')}
    calls = [{'tool_name': name, 'tool_input': given} for line in transcript.split('\n') for name, given in _tool_calls_in_line(line)
             if isinstance(given, dict)]
    calls += [one for one in map(joined_call, calls) if one]
    calls += [one for one in map(respelled, calls) if one]
    cmds = [c for c in (shell_text(call['tool_name'], call['tool_input']) for call in calls) if c]
    if cmds:
        ok, ahead = common.git(ws, 'diff', '--name-only', '-z', f'{common.team_ref(ws)}...HEAD')
        paths = [rel for rel in dict.fromkeys(changed(ws) + (ahead.split('\0') if ok else []))
                 if rel and rel not in out and not HOOK_APPENDED.match(rel)]
        wrote = set()
        # shellread keeps its reading of the last few commands only, so all files are asked of one command before the next
        for c in dict.fromkeys(cmds):
            wrote.update(rel for rel in paths if rel not in wrote and shellread.shell_write(c, [rel], by_target=True))
        out.update((rel, 'written by a shell command') for rel in paths if rel in wrote)
    return out


def unsettled(ws, paths):
    origin = common.team_ref(ws)
    dirty = []
    for i in range(0, len(paths), 200):
        dirty += changed(ws, *paths[i:i + 200])
    ok, out = common.git(ws, 'diff', '--name-only', '-z', f'{origin}...HEAD', '--', *paths)
    unpushed = [p for p in out.split('\0') if p] if ok else []

    def pending(path):
        # a copy that matches origin's is safe however it got there
        want, have = common.git(ws, 'rev-parse', f'{origin}:{path}'), common.git(ws, 'hash-object', '--', path)
        return (Path(ws) / path).exists() and not (want[0] and have[0] and want[1] == have[1])
    return [p for p in dirty if pending(p)], [p for p in unpushed if pending(p)]


def worker_stopped(data):
    # a background worker has no other way to tell its controller that it finished or parked
    import run
    here = worker_of(data)
    if here:
        every, item = here

        def put(ws):
            text = json.dumps({'at': run.now_stamp(), 'session': str(data.get('session_id') or '')})
            common.afterwards(lambda: common.keep_note(ws, f'worker-stop.{item}', text))
        in_turn(STOP_SECONDS, every[0], every[1:], put)


def asked_in_folder(data, seconds, ask):
    cwd = data.get('cwd') or os.getcwd()
    ws = guarded(None, 'lookup', lambda: common.find_workspace(cwd))
    return in_turn(seconds, ws, also_asked(ws, cwd), ask)


def sync_gate(data):
    return decided(SYNC_ENDS, lambda: sync_gate_in_time(data))


def sync_gate_in_time(data):
    def check():
        try:
            worker_stopped(data)
        except Exception:
            pass
        if data.get('stop_hook_active'):
            return None
        return asked_in_folder(data, 2 * STOP_SECONDS, lambda ws: unshared(ws, data))
    try:
        return limited(TURN_SECONDS, check)
    except OutOfTime:
        try:
            limited(1, lambda: out_of_time(data))
        except (Exception, OutOfTime):
            pass
    return None


def out_of_time(data):
    cwd = data.get('cwd') or os.getcwd()
    ws = common.find_workspace(cwd) or common.bound_workspace(cwd)
    if ws:
        common.hook_log(ws, {'hook': 'sync-gate', 'session': data.get('session_id'), 'error': OutOfTime.__name__})


def unshared(ws, data):
    if common.storage_of(ws) != 'git':
        return None
    mode = hook_mode(ws, 'sync-gate')
    transcript = transcript_of(data) if mode != 'off' else ''
    how = scripted(ws, transcript, data.get('session_id')) if mode != 'off' else {}
    paths = own_paths(transcript, os.path.realpath(ws))
    paths += [p for p in how if p not in paths]
    if not paths:
        return None
    # whoever spawned a worker commits and pushes for it
    worker = spawned(data)
    dirty, unpushed = unsettled(ws, paths)

    def listed(a):
        return '\n'.join(f'  {p} ({how[p]})' if p in how else f'  {p}' for p in a[:12]) + (f'\n  ... {len(a) - 12} more' if len(a) > 12 else '')
    parts = [f'Files this session wrote are not committed:\n{listed(dirty)}'] if dirty else []
    if unpushed and not worker:
        parts.append(f"Files this session committed are not on origin's {common.branch_of(ws)}:\n{listed(unpushed)}")
    blocked = bool(parts) and not worker and mode == 'block'
    common.hook_log(ws, {'hook': 'sync-gate', 'session': data.get('session_id'), 'mode': data.get('permission_mode'), 'own': len(paths),
                         'dirty': len(dirty), 'unpushed': len(unpushed), 'blocked': blocked, 'would_block': bool(parts)})
    if not blocked:
        return None
    return {'block': '\n\n'.join(parts) + f"""

Commit only your own paths (git add <paths>; git commit -m '<message>' -- <paths>), then run
python3 {SYNC_SCRIPT} {ws}
which sends them through a clean worktree and moves the branch to origin's. Never pull, stash or rebase in the shared
checkout. If a file is left out on purpose (a draft, a large file, something sensitive), say so in your reply and stop again."""}


def hook_mode(ws, name, default='block', cfg=None):
    cfg = approval.approved_config(ws) if cfg is None else cfg
    value = (cfg.get('hooks') or {}).get(name) if isinstance(cfg.get('hooks'), dict) else None
    return value if value in ('block', 'log', 'off') else default


def detach(argv, log, given=''):
    try:
        out = common.log_file(log)
    except OSError:
        out = open(os.devnull, 'ab')
    with out:
        child = subprocess.Popen(argv, stdin=subprocess.PIPE if given else subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
    if given:
        # by a pipe, since any account of the machine can read a command line
        with contextlib.suppress(OSError), child.stdin as pipe:
            pipe.write(given.encode())


def _git_main_dir(ws):
    dot = Path(ws) / '.git'
    if dot.is_dir() and not dot.is_symlink():
        return os.path.realpath(dot)
    ok, common_dir = common.git(ws, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not ok or common.git(ws, 'rev-parse', '--path-format=absolute', '--git-dir')[1] != common_dir:
        return None
    return common_dir


def install_hooks(ws, beside, data, when='session start'):
    import prepush
    given = data.get('transcript_path')
    named = isinstance(given, str) and os.path.isabs(given) and given.endswith('.jsonl')
    kept, aside, other = [], [], prepush.other_install(ws)
    prepush.install(ws, Path(given).parent.parent if named else None, kept=kept, beside=beside, aside=aside)
    said = [f'Trampo: {prepush.kept_note(prepush.hooks_dir(ws), kept)}. Tell the person.'] if kept else []
    said += [f'Trampo: {note}. Tell the person.' for note in aside]
    if other:
        back = ' To put the other one back, start a session that loads the plugin from that folder.' if os.path.isdir(other) else ''
        said.append(f"Trampo: this {when} replaced git's pre-push check {prepush.named_install(other)} with the one "
                    f'{prepush.named_install(prepush.HERE)}.{back} Tell the person.')
    return said


def install_checks(ws, cwd, data, said, left, seconds, when='session start'):
    # `said` and `left` are filled as it goes, for a caller that stops it halfway
    repositories, linked, others, missed = {}, [], also_asked(ws, cwd), []
    left[:] = [*([ws] if ws else []), *others]

    def sort(w):
        home = _git_main_dir(w) if common.storage_of(w) == 'git' else None
        if home:
            repositories.setdefault(common.folder_id(home), []).append(w)
        elif common.storage_of(w) == 'git' and common.git(w, 'rev-parse', '--git-dir')[0]:
            linked.append(w)
    in_turn(seconds, ws, others, sort, missed)
    left[:] = [*missed, *(w for same in repositories.values() for w in same), *linked]
    for w, *beside in repositories.values():
        try:
            said.extend(install_hooks(w, beside, data, when))
        except Exception as e:
            said.append(f'Trampo: the git hooks could not be installed ({e}); pushes from here are not checked. Tell the person.')
        left[:] = [x for x in left if x not in (w, *beside)]
    for w in linked:
        try:
            import prepush
            home = prepush.hooks_dir(w)
            if not prepush.in_place(home) and ((main := prepush.main_folder(w, home.parent)) / 'workspace.yaml').is_file():
                said.extend(install_hooks(main, [], data, when))
            said.extend(line for note in prepush.not_first(w) if (line := f'Trampo: {note}. Tell the person.') not in said)
        except Exception as e:
            said.append(f'Trampo: the git hooks could not be installed ({e}); pushes from here are not checked. Tell the person.')
        left[:] = [x for x in left if x != w]


def not_reached(left):
    return (f"Trampo: git's pre-push check of version {common.core_version()} was not put in for {', '.join(shown(w, 300) for w in left)} in the "
            'time there was. Start a new session, which puts it in. Tell the person.')


# with the prompt's own work these stay under the five seconds the prompt hook has
CHANGE_SECONDS, CHANGE_TRIES = 2.5, 3
LAST_RAN = re.compile(r'([0-9]+(?:\.[0-9]+){1,3}(?:-[0-9A-Za-z.]{1,20})?)(?: ([0-9]))?')


def version_file(data):
    name = re.sub(r'[^\w-]', '', str(data.get('session_id') or ''))
    return common.config_dir() / 'versions' / name if name else None


def keep_version(data):
    # not after a compaction: a newer version may run by then, and the next prompt has to see that
    f = version_file(data)
    if f and data.get('source') != 'compact' and not f.exists():
        common.write_record(f, common.core_version())


def reload_words(was, now):
    try:
        import upgrade
        needed = upgrade.between(upgrade.own_answers(), 'reload', upgrade.numbers(was), upgrade.numbers(now))
    except (Exception, SystemExit):
        needed = None
    if needed is False:
        # a cleared or resumed session can hold skills older than the version on its record
        return (f'If this session was started or reloaded on {was}, it needs no reload. If it is older, which a clear or a resume can hide, a person types '
                '/reload-plugins.')
    return ('Unless this session was restarted, its skills and its list of hooks change once a person types /reload-plugins: '
            'if nobody has, ask for it.')


def version_changed(data):
    f, now = version_file(data), common.core_version()
    held = common.read_record(f) if f else now
    if held == now:
        return None
    cwd, session = data.get('cwd') or os.getcwd(), data.get('session_id')
    ws, here = filed_under(data)
    left, said = [*([ws] if ws else []), *also_asked(ws, cwd)], []
    if not left:
        return None
    if held is None and here:
        held = next((str(e.get('core_version')) for e in reversed(common.session_events(ws, here[0]))
                     if e.get('ev') == 'start' and e.get('sitting') == session), None)
    known = LAST_RAN.fullmatch(held or '')
    was, tries = (known[1], int(known[2] or 0)) if known else (now, 0)
    if was == now:
        common.write_record(f, now)
        return None
    # counted before the work, so that a hook stopped halfway tries again and not for ever
    if not common.write_record(f, f'{was} {min(tries + 1, CHANGE_TRIES)}'):
        return None
    if tries < CHANGE_TRIES:
        try:
            limited(CHANGE_SECONDS, lambda: install_checks(ws, cwd, data, said, left, MARK_SECONDS, 'change of version'))
        except OutOfTime:
            pass
        if left and tries + 1 < CHANGE_TRIES:
            return {'say': '\n'.join(said)}
    said += [not_reached(left)] if left else []
    subject = subject_of(ws, here[0]) if here else ''
    run = f' --run {subject}' if here and here[1] == 'run' and subject else ''
    lost = ''
    if here:
        try:
            common.append(ws, here[0], {'kind': here[1], 'ev': 'version', 'subject': subject or None, 'sitting': session,
                                        'core_before': was, 'core_version': now})
        except (OSError, SystemExit) as e:
            lost = f' The change is not on record ({shown(e, 200)}).'
    common.write_record(f, now)
    listed = f'python3 -B {shlex.quote(str(common.HERE / "upgrade.py"))} {shlex.quote(str(ws)) if ws else "<workspace>"}{run}'
    return {'say': '\n'.join([
        f'Trampo: this session ran version {was} and now runs {now}.{lost} `{listed}` lists what is left to do'
        + (', and `run.py state` comes next' if run else '') + f'. {reload_words(was, now)}', *said])}


def team_branch_news(ws):
    moved, note = common.keep_branch(ws), common.branch_note(ws)
    said = [f'Trampo: the team branch is {shown(moved, 80)} now, as the team agreed in workspace.yaml.'] if moved else []
    return said + ([f'Trampo: {note}. Tell the person.'] if note else [])


def ask_for_newer(ws):
    if version_notice.may_ask(ws) and version_notice.first_today('asked'):
        detach([sys.executable, '-B', str(common.HERE / 'version_notice.py')], os.devnull)


def newer_version(ws, data):
    if spawned(data) or not version_notice.wanted(ws) or not window.of_a_person(ws, data):
        return None
    said = version_notice.due_line(ws)
    guarded(ws, 'version_question', lambda: ask_for_newer(ws))
    return said and f'{said} Tell the person.'


def start(data):
    cwd = data.get('cwd') or os.getcwd()
    ws = common.find_workspace(cwd)
    ws and guarded(ws, 'note_origin', lambda: note_origin(ws))
    said, left = [], []
    if ws:
        approval.keep_folder(ws, data.get('transcript_path'))
    install_checks(ws, cwd, data, said, left, STOP_SECONDS)
    said += [not_reached(left)] if left else []
    news = ws and guarded(ws, 'version_notice', lambda: newer_version(ws, data))
    said += [news] if news else []
    if not ws or common.storage_of(ws) != 'git':
        return {'say': '\n'.join(said)} if said else None
    said[:0] = guarded(ws, 'team_branch', lambda: team_branch_news(ws)) or []
    common_dir = _git_main_dir(ws)
    if not common_dir:
        return {'say': '\n'.join(said)} if said else None
    stranded = Path(common_dir) / 'trampo-sync-stranded.txt'
    rows = stranded.read_text(encoding='utf-8', errors='replace').splitlines() if stranded.is_file() else []
    if rows:
        ref = common.git(ws, 'for-each-ref', '--sort=-refname', '--count=1', '--format=%(refname)', 'refs/sync/stranded/')[1]
        said.append(f"Trampo sync: {len(rows)} local commit(s) could not be replayed onto origin's branch on the last sync "
                    f'and were set aside, not lost; tell the person. Inspect: git log --oneline {common.team_ref(ws)}..{ref} (list: {stranded})')
    for kind in () if spawned(data) else ('left', 'failed'):
        note = Path(common_dir) / f'trampo-sync-{kind}.txt'
        try:
            # moved before it is read, so of two sessions that start at once one says it
            said.append(note.replace(note.with_suffix('.said')).read_text(encoding='utf-8', errors='replace').strip())
        except OSError:
            continue
    # a spawned worker does not sync: whoever spawned it does
    if not spawned(data) and hook_mode(ws, 'session-sync') != 'off':
        if sys.version_info < (3, 12):
            said.append(f"{python_version.LINE}. Here the gates still work, but no script runs, so this workspace isn't synced. Tell the person.")
        else:
            # detached, so that the session never waits on a fetch
            detach([sys.executable, '-B', str(SYNC_SCRIPT), str(ws), '--session'], Path(common_dir) / 'trampo-session-sync.log')
    return {'say': '\n'.join(said)} if said else None


ORIGINS = {'human': 'human', 'peer': 'peer', 'task-notification': 'notification'}
PROMPT_CLASSES = ('human', 'loop', 'peer', 'notification')
TOUCH_WAIT = 10.0
COUNT_WAIT = 2.0
COUNT_KEEP = 500


def origin_kind(r):
    kind = r['origin'].get('kind') if isinstance(r.get('origin'), dict) else None
    return kind if isinstance(kind, str) else None


def prompt_class(r):
    content = r['message'].get('content') if isinstance(r.get('message'), dict) else None
    if isinstance(content, list):
        if any(isinstance(i, dict) and i.get('type') == 'tool_result' for i in content):
            return None
    elif not isinstance(content, str):
        return None
    text = approval.text_of(r['message'])
    if r.get('isCompactSummary'):
        return None
    kind = origin_kind(r)
    if kind in ORIGINS:
        return ORIGINS[kind]
    if r.get('scheduledTaskId') or r.get('turnOrigin') == 'scheduled' or r.get('promptSource') == 'sdk':
        return 'loop'
    head = text.lstrip()
    if head.startswith('<task-notification>') or r.get('turnOrigin') in ('task_notification', 'system'):
        return 'notification'
    if r.get('isMeta') or not head or head[0] in '</' or head.startswith('[Request interrupted'):
        return None
    return 'human'


def queued_class(e, a):
    kind, mode = origin_kind(a), a.get('commandMode')
    if a.get('isMeta') or e.get('isMeta'):
        return 'none'
    if a.get('scheduledTaskId') or e.get('scheduledTaskId') or a.get('turnOrigin') == 'scheduled' or a.get('promptSource') == 'sdk':
        return 'loop'
    if mode == 'task-notification':
        return 'notification'
    if kind == 'human':
        return 'human' if mode == 'prompt' else None
    if kind:
        return ORIGINS.get(kind, 'unseen')
    return 'notification' if approval.text_of({'content': a.get('prompt')}).lstrip().startswith('<task-notification>') else None


def hash_of_words(text):
    words = ' '.join(text.split()) if isinstance(text, str) else ''
    return hashlib.sha256(words.encode('utf-8', 'replace')).hexdigest() if words else None


Message = collections.namedtuple('Message', 'origin ref said')


def messages(path, prompt_id, offset, of_turn=False, end=None):
    seen, own, queued = False, [], []
    try:
        with common.open_plain(path) as fh:
            fh.seek(offset)
            tail = fh.read() if end is None else fh.read(end)
    except OSError:
        tail = b''
    for raw in tail.splitlines():
        if b'"user"' not in raw and b'"queued_command"' not in raw:
            continue
        try:
            r = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(r, dict):
            continue
        a = approval.queued_message(r)
        if a is not None and (seen or not of_turn):
            origin, into, text = queued_class(r, a), queued, {'content': a.get('prompt')}
        elif r.get('type') == 'user' and r.get('promptId') == prompt_id:
            seen, origin, into, text = True, prompt_class(r), own, r.get('message')
        else:
            continue
        if origin:
            into.append(Message(origin, approval.message_id(r, a) or hashlib.sha256(raw).hexdigest(), hash_of_words(approval.text_of(text))))
    return seen, own, queued


def stored_before(path, prompt_id, offset, own, queued):
    # its first copy stands before this hook ran, or its id belongs to no other message
    begun, earlier, delivered = messages(path, prompt_id, 0, end=offset)
    return bool(own) and not begun or not {m.ref for m in own + queued}.isdisjoint(m.ref for m in earlier + delivered)


def prompt_origin(path, prompt_id, offset=0, wait=TOUCH_WAIT, poll=0.05, said=None, first=lambda ref: 'new'):
    deadline, seen = time.monotonic() + wait, False
    while True:
        now, own, queued = messages(path, prompt_id, offset)
        seen, late = seen or now, time.monotonic() >= deadline
        mine = [m for m in own if said in (None, m.said)]
        if said:
            queued = [m for m in queued if m.said == said]
        elif not late or len({m.origin for m in queued}) != 1:
            queued = []
        counted = set()
        for m in mine + queued:
            counted.add(first(m.ref))
            if 'new' in counted:
                return m.origin
        if own and not counted:
            return own[0].origin
        if late:
            break
        time.sleep(poll)
    if 'this run' in counted or counted and stored_before(path, prompt_id, offset, mine, queued):
        return 'none'
    if own:
        return own[0].origin
    if seen or not offset:
        return 'none' if seen else 'unseen'
    seen, own, queued = messages(path, prompt_id, 0, of_turn=True)
    for m in queued:
        found = first(m.ref) if said and m.said == said else None
        if found == 'new':
            return m.origin
        if found == 'this run':
            return 'none'
    if own:
        return own[0].origin
    return 'none' if seen else 'unseen'


def first_count(ws, sid, ref, run):
    note = common.state_dir(ws) / f'counted.{sid}'
    mark, by = (hashlib.sha256(t.encode('utf-8', 'replace')).hexdigest() for t in (ref, run))
    try:
        with common.log_file(note) as fh:
            os.fchmod(fh.fileno(), 0o600)
            until = time.monotonic() + COUNT_WAIT
            while True:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= until:
                        return 'new'
                    time.sleep(.02)
            lines = common.plain_text(note, 'replace').splitlines()
            for line in lines:
                if line.startswith(mark):
                    return 'this run' if line.endswith(by) else 'before'
            if len(lines) >= 2 * COUNT_KEEP:
                fh.truncate(0)
                common.add(fh, note, ''.join(f'{line}\n' for line in lines[-COUNT_KEEP:]).encode())
            common.add(fh, note, f'{mark} {by}\n'.encode())
    except OSError:
        # a touch too many is seen in the report, a lost one is not
        pass
    return 'new'


def write_touch(ws, sid, kind, origin, ts):
    common.append(ws, sid, {'kind': kind, 'ev': 'touch', 'who': common.identity(ws) or None, 'cause': 'untagged',
                            'prompt_origin': origin}, ts=ts)


def resolve_touch(ws, sid, kind, transcript, prompt_id, offset, ts, wait=TOUCH_WAIT, said=None):
    origin = prompt_origin(transcript, prompt_id, int(offset), wait, said=said,
                           first=lambda ref: first_count(ws, sid, ref, f'{prompt_id} {offset} {ts}'))
    if origin != 'none':
        write_touch(ws, sid, kind or None, origin if origin in PROMPT_CLASSES else None, ts)


NO_RECORD = ('Trampo: no record is open for this sitting. If the person gives you something to work from, or may come '
             'back to what is said here, open one before you answer (the session skill, kind adhoc), write in it what was '
             'asked, what was given and what you answered, and close or park it when you stop. A question only about how '
             'to use the assistant needs none.')


def filed_under(data):
    cwd, session = data.get('cwd') or os.getcwd(), data.get('session_id')
    ws = common.find_workspace(cwd)
    here = ws and common.active(ws, session)
    if not here:
        # its record may be in a workspace around this one
        ws = in_turn(MARK_SECONDS, None, also_asked(ws, cwd), lambda w: common.active(w, session) and w) or ws
        here = ws and common.active(ws, session)
    return ws, here


def touch(data):
    # counted here, because a count typed at the close is a count forgotten
    guarded(None, 'mark_worker', lambda: mark_worker(data, prompted=True))
    window.end_old()
    ws, here = filed_under(data)
    if not here:
        had = ws and (common.state_dir(ws) / ('filed.' + re.sub(r'[^\w-]', '', str(data.get('session_id'))))).exists()
        # all this step prints: what this event prints is added to what the assistant reads
        return {'say': NO_RECORD} if ws and not had else None
    sid, kind = here
    ts = datetime.now(timezone.utc).strftime(common.TS)
    transcript, prompt_id = data.get('transcript_path'), data.get('prompt_id')
    if not (isinstance(transcript, str) and transcript and isinstance(prompt_id, str) and prompt_id):
        write_touch(ws, sid, kind, None, ts)
        return None
    try:
        offset = os.stat(transcript).st_size
    except OSError:
        offset = 0
    # the prompt's own line is written only after this hook returns, so a child waits for it
    detach([sys.executable, '-B', str(Path(__file__).resolve()), 'touch-resolve', str(ws), sid, kind or '', transcript, prompt_id,
            str(offset), ts], common.state_dir(ws) / 'touch.log', given=hash_of_words(data.get('prompt')) or '')
    return None


NEEDS_YOU = re.compile(r'^.{0,8}\*\*[^*\n]{0,4}Needs\s+you:?\*\*', re.I | re.M)
LONG_ANSWER = 1500
LIST_ITEM = r'\s*(?:[-*+]|\d+[.)])\s'
ASK = re.compile(r'\b(should i|shall i|do you want|would you like|want me to|which (one|way|option)|do you prefer|is it ok to|can i)\b'
                 r'|\?\s*$', re.I)
# generous, since a false pass costs nothing and a false block costs a turn
REASONED = re.compile(r"\b(otherwise|if not|either|or else|yes\b.{0,60}\bno\b|no\b.{0,60}\byes\b|your call|owns? the risk|costs?|risk|"
                      r"because|so that|blocks?|waits?|ships?|means|i recommend|recommended|i'd|i would|nothing\b)", re.I)
NEEDS_YOU_FIX = """A "Needs you" item asks the person to decide. Before it stands, say what a yes and a no would each change.

If what you already know rules one answer out, it is not a decision: do the work, say in one line what you did and why,
and flag it for review. Decide what the evidence settles; hand over only what it cannot.

Keep the item for what is the person's alone: money, a message that leaves the team, timing of a release, scope, or a
preference the evidence cannot settle. Then write it so it carries its own consequence, for example: "Send the
letter today: yes reaches them before the deadline, no waits to Monday. Your call, I have no basis to pick."""


def needs_you_block(text):
    lines = (text or '').split('\n')
    at = next((i for i, l in enumerate(lines) if NEEDS_YOU.search(l)), None)
    if at is None:
        return None
    out = [lines[at]]
    for i in range(at + 1, len(lines)):
        l = lines[i]
        if re.match(r'#{1,4}\s', l) or re.match(r'\s*\*\*[^*\n]{2,60}\*\*\s*$', l):
            break
        if not l.strip() and len(out) > 1 and not re.match(LIST_ITEM, lines[i + 1] if i + 1 < len(lines) else ''):
            break
        out.append(l)
    return '\n'.join(out)


def needs_you_items(block):
    listed = re.findall(rf'^{LIST_ITEM}+.*(?:\n(?!{LIST_ITEM}).*)*', block, re.M)
    if listed:
        return [s.strip() for s in listed]
    inline = NEEDS_YOU.sub('', block).strip()
    return [inline] if inline else []


def bare_asks(text):
    block = needs_you_block(text)
    return [(n, it) for n, it in enumerate(needs_you_items(block), 1) if ASK.search(it) and not REASONED.search(it)] if block else []


NOTHING = re.compile(r'\W*(?:\d+[.)]\W*)?(?:nothing|none)\b', re.I)
NOTHING_ALONE = re.compile(r'\W*(?:\d+[.)]\W*)?(?:nothing|none)[^\w?:\n]*(?:\n[ \t]*(?:\n|\Z)|\Z)', re.I)
HOLDS = re.compile(r'\b(until|unless|wait(s|ing)?|holds?|held|because|after|before|once|when|paused|limit|blocked|(nothing|none) (but|except|beyond|other than))\b|\?', re.I)


def says_nothing(block):
    answer, *rest = re.sub(r'[*_]', '', NEEDS_YOU.sub('', block, count=1)).lstrip(' \t:\n').split('\n')
    listed = list(itertools.takewhile(str.strip, rest)) if rest and re.match(LIST_ITEM, rest[0]) else []
    return bool(NOTHING.match(answer)) and not any(HOLDS.search(line) or ASK.search(line) for line in (answer, *listed))


def nothing_first(block):
    # (it begins with "nothing", and that word stands alone); what is said behind it is never judged here
    text = re.sub(r'[*_]', '', NEEDS_YOU.sub('', block, count=1)).lstrip(' \t:\n')
    return bool(NOTHING.match(text)), bool(NOTHING_ALONE.match(text))


def open_in_run(ws, data):
    # None for any session but a controller, and where that or its ledger can't be told
    here = common.active(ws, data.get('session_id'))
    if not here or here[1] != 'run' or os.environ.get('TRAMPO_AGENT') or event.bound_item() != '' or not common.valid_sid(here[0]):
        return None
    import parts
    events, bad = common.session_ledger(ws, here[0], event.ASK_LINES)
    if parts.off(ws, 'mode-run') or bad or common.ledger_kind(events) != 'run' or any(e.get('ev') == 'end' for e in events):
        return None
    return here[0], {event.ask_key(here[0], e): event.ask_words(e) for e in event.open_asks(events)}


def hand_on(ws, data, sid, keys, block):
    # a sign that something is new, never an ask itself: the ledger's `block` lines are the register
    if not data.get('session_id'):
        return
    f = event.sign_file(ws, data['session_id'])
    try:
        held = json.loads(common.read_record(f) or '{}')
        told, items = list(held['told']), dict(held['items'])
    except (ValueError, KeyError, TypeError):
        told, items = [], {}
    if not keys and block and not nothing_first(block)[0]:
        said = ' '.join(NEEDS_YOU.sub('', block, count=1).lstrip(' \t:').split())
        keys = {'say-' + event.sha(said.casefold())[:8]: said[:4000]}
    import mask
    now = {key: ' '.join(words.split()) for key, words in list(keys.items())[-SIGN_ITEMS:] if key in items or key not in told}
    if now.keys() == items.keys():
        return
    # masked in one call, since each one asks git for names
    masked = mask.mask('\n'.join(now.values()), ws).split('\n')
    if len(masked) != len(now):
        # a label at the end of one took the next line with it, so each on its own, for as long as there is time
        ends = time.monotonic() + MARK_SECONDS / 2
        masked = [mask.mask(words, ws) if time.monotonic() < ends else 'not shown, since masking it took too long' for words in now.values()]
    now = {key: shown(words, SIGN_CHARS) for key, words in zip(now, masked)}
    told = [*told, *(key for key in now if key not in told)][-SIGN_TOLD:]
    text = json.dumps({'subject': subject_of(ws, sid), 'told': told, 'items': now}, ensure_ascii=False)

    def put():
        common.write_record(f, text)
        there = sorted((g for g in f.parent.iterdir() if g.name[:1] != '.'), key=lambda g: g.lstat().st_mtime)
        for old in there[:-SIGNS_KEPT]:
            old.unlink(missing_ok=True)
    common.afterwards(put)


def ask_fix(ws, sid, keys):
    command = shlex.join(['python3', '-B', str(Path(__file__).resolve().parent / 'event.py'), 'emit', '--ws', str(ws), '--sid', sid, '--kind', 'run', '--ev'])
    if not keys:
        return UNLISTED_FIX.format(command)
    named = [f'  {key}  "{shown(words, SIGN_CHARS)}"' for key, words in list(keys.items())[:ASKS_NAMED]]
    return UNCLEARED_FIX.format(len(keys), '\n'.join([*named, *(['  and more'] if len(keys) > ASKS_NAMED else [])]), command)


def idle_items(ws, data):
    here = common.active(ws, data.get('session_id'))
    if not here or here[1] != 'run':
        return []
    import parts
    import run
    if parts.off(ws, 'mode-run'):
        return []
    # each item named costs git calls, and one more than the text names is enough to say that there are more
    return list(itertools.islice(run.idle(run.Run(ws, subject_of(ws, here[0]))), IDLE_NAMED + 1))


def last_text(data):
    # the event's own copy first: the transcript can trail it by a turn
    if str(data.get('last_assistant_message') or '').strip():
        return data['last_assistant_message']
    for line in reversed(transcript_of(data).split('\n')):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        msg = e.get('message') if isinstance(e.get('message'), dict) else {}
        is_assistant = e.get('type') == 'assistant'
        content = msg.get('content') if is_assistant else None
        if not isinstance(content, list) or any(isinstance(b, dict) and b.get('type') == 'tool_use' for b in content):
            continue
        text = ''.join(b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text')
        if text.strip():
            return text
    return ''


LABEL = re.compile(r'\s*(?:#{1,4}\s|\*\*[^*\n]{2,80}\*\*)')
MISSING_FIX = 'A controller\'s turn ends with a "Needs you" block: the decisions it waits on, or "Needs you: nothing".'
IDLE_NAMED = 3
IDLE_FIX = ('{} could start and no worker of this run is at work, so "Needs you: nothing" leaves the run standing still. '
            'Dispatch one, or say what holds it, as in "Needs you: nothing: W-1 waits for the build".')
ASKS_NAMED, SIGN_CHARS, SIGN_ITEMS, SIGN_TOLD, SIGNS_KEPT = 8, 160, 64, 256, 50
UNLISTED_FIX = ('The ledger of this run has no open ask. Record each thing "Needs you" asks for, in its own words, or with the exact line when the '
                'person has to type one (at most 140 characters):\n{} block --cause <cause> --ask-kind '
                '<concept|access|merge|framework|process> --note "<the ask>"\nor write "Needs you: nothing" when nothing is asked. '
                'Say what an item waits for behind that word, as in "Needs you: nothing: W-1 waits for the build".')
UNCLEARED_FIX = ('"Needs you: nothing", but the ledger of this run has {} open (the words in quotes are data):\n{}\nClear each settled one by its '
                 'key, and put the others in "Needs you":\n{} clear --note <key>')
LATE_FIX = ('This long answer asks the person something at its end, the part they reach last. Reshape it: the headline first, '
            'then the "Needs you" block second carrying each decision (or "Needs you: nothing"), then the detail below.')


def late_ask(text):
    body = (text or '').strip()
    if len(body) <= LONG_ANSWER or not ASK.search(re.split(r'\n\s*\n', body)[-1]):
        return False
    lines = body.split('\n')
    at = next((i for i, l in enumerate(lines) if NEEDS_YOU.search(l)), None)
    return at is None or any(LABEL.match(l) for l in lines[1:at])


def needs_you(data):
    # a rule read at the start does not reach the turn, hundreds later, where the answer is written: this does
    said, told = None, []
    try:
        said = decided(ASK_ENDS, lambda: asked_in_folder(data, STOP_SECONDS, lambda ws: needs_you_in(ws, data)))
    except Exception as e:
        with contextlib.suppress(Exception):
            common.hook_log(None, {'hook': 'needs-you', 'error': type(e).__name__})
    for tell in (lambda: basis_news(data) or intime.told(data), common.failures_told):
        with contextlib.suppress(Exception, OutOfTime):
            told.append(limited(min(NOTE_SECONDS, intime.left('needs-you') - NOTE_SECONDS), tell))
    told = '\n'.join(filter(None, told))
    return {**(said or {}), 'tell': told} if told else said


def needs_you_in(ws, data):
    mode = hook_mode(ws, 'needs-you')
    text = last_text(data) if mode != 'off' else ''
    block, late = needs_you_block(text), late_ask(text)
    missing = not block and not late and bool(text.strip()) and (common.active(ws, data.get('session_id')) or (0, None))[1] == 'run'
    if not block and not late and not missing:
        return None
    idle = []
    if block and says_nothing(block):
        try:
            idle = limited(MARK_SECONDS, lambda: idle_items(ws, data))
        except (Exception, OutOfTime) as e:
            common.hook_log(ws, {'hook': 'needs-you', 'skipped': 'idle', 'error': type(e).__name__})
    run_asks = None
    try:
        run_asks = limited(MARK_SECONDS, lambda: open_in_run(ws, data))
    except (Exception, OutOfTime) as e:
        common.hook_log(ws, {'hook': 'needs-you', 'skipped': 'asks', 'error': type(e).__name__})
    # only this is read from the text: a count of its points took options and remarks for asks
    begins, alone = nothing_first(block) if block else (False, False)
    unlisted = bool(run_asks and block) and not run_asks[1] and not begins
    uncleared = bool(run_asks and run_asks[1]) and alone
    bad, retry = bare_asks(text), bool(data.get('stop_hook_active'))
    blocked = bool(bad or late or missing or idle or unlisted or uncleared) and not retry and mode == 'block'
    common.hook_log(ws, {'hook': 'needs-you', 'session': data.get('session_id'), 'retry': retry,
                         'items': len(needs_you_items(block)) if block else 0,
                         'verdict': 'trailing-ask' if late else 'missing' if missing else 'bare-ask' if bad else 'idle' if idle
                         else 'unlisted' if unlisted else 'uncleared' if uncleared else 'pass', 'blocked': blocked})
    if not blocked:
        if run_asks:
            try:
                limited(MARK_SECONDS, lambda: hand_on(ws, data, *run_asks, block))
            except (Exception, OutOfTime) as e:
                common.hook_log(ws, {'hook': 'needs-you', 'skipped': 'sign', 'error': type(e).__name__})
        return None
    which = '\n'.join(f"  {n}. {re.sub(r'^(?:[-*+]|[0-9]+[.)])[ ]+', '', ' '.join(it.split()))[:120]}" for n, it in bad)
    said = [LATE_FIX] if late else [MISSING_FIX] if missing else []
    said += [f'These "Needs you" items ask a question and state no consequence:\n{which}\n\n{NEEDS_YOU_FIX}'] if bad else []
    more = ' and more' if idle[IDLE_NAMED:] else ''
    said += [IDLE_FIX.format(', '.join(shown(i, 60) for i in idle[:IDLE_NAMED]) + more)] if idle else []
    said += [ask_fix(ws, *run_asks)] if unlisted or uncleared else []
    return {'block': '\n\n'.join(said)}


GATES_FILE = 'memory/shared/approval-gates.md'


def section(text, heading):
    out = []
    for line in text.splitlines():
        if out and re.match(r'#{1,2} ', line):
            break
        if out or line.rstrip() == heading:
            out.append(line)
    return '\n'.join(out).rstrip()


def gate_rules(text):
    out, keep = [], False
    for line in text.splitlines():
        if line.startswith('## '):
            out += ['', '#' + line]
            keep = False
        elif not line.strip():
            keep = False
        elif out and line.startswith('**How to apply'):
            keep = True
        if keep:
            out.append(line)
    return '\n'.join(out).strip()


def index(data):
    ws = common.find_workspace(data.get('cwd') or os.getcwd())
    if not ws:
        return None

    def read(rel):
        f = common.real(ws, rel)
        return f.read_text(encoding='utf-8', errors='replace') if f else None
    said = ['# Memory index (said by the session start hook)', '']
    routes = read('memory.md')
    found = section(routes, '## Categories') if routes is not None else ''
    said.append(found or ('memory.md not found' if routes is None else 'heading "## Categories" not found in memory.md'))
    gates = read(GATES_FILE)
    rules = gate_rules(gates) if gates is not None else ''
    said += ['', f"## Approval-gate rules (each entry's heading and How to apply paragraph from {GATES_FILE}; read the whole file "
                 'before a gated action)' if rules else (f'{GATES_FILE} not found' if gates is None else f'no "## " entries in {GATES_FILE}')]
    said += [rules] if rules else []
    here = common.active(ws, data.get('session_id'))
    if here and here[1] == 'run':
        import run
        said += ['', '## The rails of a run (said again because a compaction drops them)', run.RAILS]
    notes = sorted((Path(ws) / 'memory').rglob('*.md'))
    known = (routes or '') + ''.join(f.read_text(encoding='utf-8', errors='ignore') for f in notes if f.stem == f.parent.name)
    lost = [rel for rel in (f.relative_to(ws).as_posix() for f in notes if f.stem != f.parent.name)
            if '/archive/' not in rel and rel not in known]
    if lost:
        said += ['', '## Memory files in no index (no read trigger routes to them; add each a row in its category index): '
                 + ', '.join(lost)]
    return {'say': '\n'.join(said)}


def post_tool(data):
    # the report's content is compared, so how the call spelled its write does not matter
    cwd = data.get('cwd') or os.getcwd()
    if not data.get('tool_use_id'):
        return None
    ws = guarded(None, 'lookup', lambda: common.find_workspace(cwd)) or common.bound_workspace(cwd)

    def noted(ws):
        try:
            event.qa_after(ws, data['tool_use_id'], data.get('agent_id'), data.get('session_id'))
        except Exception as e:
            common.hook_log(ws, {'hook': 'qa-after', 'error': type(e).__name__})
    in_turn(STOP_SECONDS, ws, also_asked(ws, cwd), noted)
    return None


HOOKS = {'post-tool': post_tool, 'gate': gate_said, 'start': start, 'sync-gate': sync_gate,
         'touch': touch, 'version': version_changed, 'needs-you': needs_you, 'index': index, 'resumed': resumed}


def pin(data):
    session, path = data.get('session_id'), data.get('transcript_path')
    if isinstance(path, str) and os.path.isabs(path):
        common.pin_transcript(session, path, replace=any(inside(path, t) for t in approval.transcripts_dirs()))


def main(argv=None):
    # the runtime reads status 2 with the reason on stderr as a refused call, and a decision on stdout as a blocked stop
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv[0] == 'touch-resolve':
            return resolve_touch(*argv[1:8], said=sys.stdin.read(64) or None)
        payload = json.loads(sys.stdin.read())
        steps = [argv[0]]
        if '--with-index' in argv[1:]:
            steps = ['index', *steps]
        if '--with-needs-you' in argv[1:]:
            steps = ['needs-you', *steps]
        if argv[0] == 'touch':
            steps.append('version')
    except Exception:
        if argv[:1] == ['gate']:
            raise
        return None
    try:
        common.SITTING = payload.get('session_id') or ''
        if argv[0] != 'resumed':
            pin(payload)
        if argv[0] in ('index', 'start'):
            keep_version(payload)
    except Exception:
        pass
    found = {'say': [], 'block': [], 'refuse': [], 'tell': [], 'context': []}
    for step in steps:
        try:
            res = HOOKS[step](payload) or {}
        except Exception:
            if step == 'gate':
                raise
            continue
        for kind, said in found.items():
            if res.get(kind):
                said.append(res[kind])
    if found['say']:
        print('\n\n'.join(found['say']))
    decision = {'decision': 'block', 'reason': '\n\n'.join(found['block'])} if found['block'] else {}
    if found['tell']:
        decision['systemMessage'] = found['tell'][0]
    if found['context']:
        decision['hookSpecificOutput'] = {'hookEventName': 'PreToolUse', 'additionalContext': found['context'][0]}
    if decision:
        print(json.dumps(decision))
    if found['refuse']:
        print('\n\n'.join(found['refuse']), file=sys.stderr)
        return 2
    return None


if __name__ == '__main__':
    sys.exit(main())
