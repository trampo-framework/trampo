#!/usr/bin/env python3
import contextlib
import errno
import fcntl
import hashlib
import io
import json
import os
import re
import shlex
import stat
import subprocess
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

from untrusted import SID_RE, clean, shown

HERE = Path(__file__).resolve().parent
TS = '%Y-%m-%dT%H:%M:%SZ'
clock = time.time
SESSION_VARS = ('CLAUDE_CODE_SESSION_ID', 'TRAMPO_SESSION_ID')
IDENTITY_HINT = ('nobody is declared on this machine: on storage: git a person sets `git config user.name`; on storage: '
                 'files a person puts their name on the first line of ~/.config/trampo/user. Never the assistant')
# The one list: the seeded verification method names each, and any check that accepts a proof reads it from here.
PROOF_SHAPES = ('test first', 'reproduction', 'measured query', 'cited source', 'second reader')


def runtime_session_id():
    return next((os.environ[v] for v in SESSION_VARS if os.environ.get(v)), '')


def core_version():
    return json.loads((HERE.parent.parent / '.claude-plugin' / 'plugin.json').read_text())['version']


def known_zone(name):
    from zoneinfo import ZoneInfo
    try:
        ZoneInfo(str(name))
    except (ValueError, OSError, LookupError):
        return False
    return bool(name)


def machine_zone():
    name = os.environ.get('TZ', '').lstrip(':')
    if known_zone(name):
        return name
    at = re.search(r'/zoneinfo/(.+)$', os.path.realpath('/etc/localtime'))
    return at[1] if at and known_zone(at[1]) else ''


TYPING = 'type into another window'
NOTHING_YET = (None, '', [], '{}', 'null', '~')
# the lists under run: that hold a worker back: an item lost from one leaves it less guarded than the team believes
GUARD_LISTS = ('credential_dirs', 'credential_env', 'denied_env', 'forbidden_domains', 'outward_tools', 'probe_must_fail', 'probe_must_pass')
AGAIN = ' (before line {})'


def parse_yaml(text, aside=None):
    # of a name given twice the last counts, as an earlier one could allow more; what only holds back is joined
    out, key, sub, column = {}, None, None, 0
    aside = [] if aside is None else aside
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split(' #', 1)[0].rstrip()
        body = line.strip()
        if not body or body.startswith('#'):
            continue
        k, colon, v = (part.strip() for part in line.partition(':'))
        held, depth = out.get(key), len(line) - len(line.lstrip())
        table = held if isinstance(held, dict) else {}
        # under approvers a stray dash ends the list as any name does: an item below it could become an approver
        dash = body[0] == '-' and line != '---' and key != 'approvers'
        odd = not colon or body[0] == '-' or key is None
        if not line.startswith(' '):
            odd = (not colon or body[0] == '-' or line[0] == '\t' or k in out) and (line != '---' or bool(out))
            if not dash:
                key, sub = k, None
                kept = out.get(k) if k in ('gated_commands', 'strong_gates', 'run') and isinstance(out.get(k), (dict, list)) else {}
                if k == 'run':
                    kept = {g: kept[g] for g in GUARD_LISTS if g in kept and isinstance(kept[g], list)} if isinstance(kept, dict) else {}
                out[k] = kept or (scalar(v) if v else None)
        elif body.startswith('- ') or body == '-' and takes_items(held, sub):
            into, at = (table, sub) if sub in table and (table[sub] == '' or isinstance(table[sub], list)) else (out, key)
            odd = key is None or into is out and not isinstance(held, list) and held not in NOTHING_YET
            if not odd or key in ('approvers', 'strong_gates'):
                into[at] = into[at] if isinstance(into.get(at), list) else []
                into[at].append(scalar(body[2:].strip()))
        elif key == 'strong_gates':
            odd = True
        else:
            before = table.get(k)
            odd = (odd or k in table or held is not table and held not in NOTHING_YET
                   or isinstance(table.get(sub), list) and depth > column)
            out[key] = table
            if key == 'gated_commands' and isinstance(before, str) and before:
                table[k + AGAIN.format(n)] = before
            if key != 'run' or k not in GUARD_LISTS or not (before and isinstance(before, list)):
                table[k] = scalar(v)
            if not dash:
                sub, column = k, depth
        if odd:
            aside.append((n, key))
    return out


def takes_items(value, sub):
    # an item among a table's settings would replace the whole table
    return not isinstance(value, dict) or sub != '-' and (value.get(sub) == '' or isinstance(value.get(sub), list))


def unplaced(text, copy=''):
    # says no text of a line: a person may have pasted a secret there
    aside = []
    parse_yaml(text, aside)
    seed = (HERE.parent / 'seeds' / 'workspace.yaml').read_text(encoding='utf-8') if aside else ''
    known = {'gates', 'strong_gates', *re.findall(r'(?m)^(?:# )?([a-z_]+):', seed)}
    return [f'workspace.yaml{copy}, line {n}, ' + (f'under {block}:, ' if block in known else '')
            + 'does not fit what stands above it or names a setting again: no worker starts until a person fixes it' for n, block in aside]


def scalar(v):
    v = v.strip('"\'')
    if v == '[]':
        return []
    return int(v) if re.fullmatch(r'-?\d+', v) else v


def find_workspace(start):
    for d in [Path(start), *Path(start).parents]:
        if (d / 'workspace.yaml').exists():
            return d
    return None


def folder_id(folder):
    try:
        st = os.stat(folder)
        return st.st_dev, st.st_ino
    except (OSError, ValueError):
        return str(folder)


def workspaces_above(*starts):
    found = {}
    for way in (w for start in starts for w in (Path(start), Path(os.path.realpath(start)))):
        for d in (way, *way.parents):
            if os.path.exists(d / 'workspace.yaml'):
                found.setdefault(folder_id(d), d)
    return list(found.values())


# many times a real one, and small enough to read several times within a hook's time
SETTINGS_CAP = 65536


def small_settings(ws):
    try:
        f = os.stat(Path(ws) / 'workspace.yaml')
        return stat.S_ISREG(f.st_mode) and f.st_size <= SETTINGS_CAP
    except (OSError, ValueError):
        return False


def names_a_workspace(ws):
    # another tool can have a file of this name
    try:
        return bool({'storage', 'approvers'} & set(config(ws)))
    except (OSError, ValueError):
        return False


# dispatch names each binding by a hash of its worktree's path, so a file of another name was never a binding
BINDING_NAME = re.compile(r'[0-9a-f]{24}')


def binding_files():
    # a dot file is a write under way or the file system's own
    folder = config_dir() / 'bound'
    return sorted(f for f in folder.iterdir() if not f.name.startswith('.')) if folder.is_dir() else []


def read_binding(f):
    text = read_record(f)
    try:
        b = json.loads(text) if text else None
    except ValueError:
        return None
    return b if isinstance(b, dict) else None


def bindings():
    return [b for b in map(read_binding, binding_files()) if b and (Path(str(b.get('workspace'))) / 'workspace.yaml').exists()]


def unread_bindings():
    return [f for f in binding_files() if read_binding(f) is None]


def bound_workspace(start):
    # without this a worker's hooks would find no workspace from a code worktree and check nothing
    here = Path(os.path.realpath(start))
    for b in bindings():
        tree = Path(str(b.get('worktree')))
        if here == tree or tree in here.parents:
            return Path(b['workspace'])
    return None


def sitting_workspace(session, ws=None):
    # without this the hooks of a shell that moved to another folder would find no workspace and check nothing
    name = re.sub(r'[^\w-]', '', str(session or ''))
    if not name:
        return None
    known = seen_in(name)
    if ws is None:
        return next((w for w in known if os.path.exists(w / 'workspace.yaml')), None)
    if Path(ws) not in known and not another_tools(ws):
        # the first stays, so that a folder this sitting made takes the place of none
        store = config_dir() / 'sittings' / (f'{name}.also' if known else name)
        write_record(store, '\n'.join(map(str, [*known[1:], ws])), 0o666)
    return Path(ws)


SITTING, NOT_SETTLED = '', 'not settled'


def ruled_by_origin(ws, name=None):
    # beside the sitting's own file, whose one line an older install reads whole; the name is never taken back in a sitting
    sid, key = re.sub(r'[^\w-]', '', str(SITTING or runtime_session_id())), folded(os.path.realpath(ws))
    store = config_dir() / 'sittings' / f'{sid}.origin'
    try:
        held = dict(json.loads(sid and read_record(store) or '{}'))
    except (ValueError, TypeError, RecursionError):
        held = {}
    if sid and name and held.get(key) != name and not (key in held and name == NOT_SETTLED):
        write_record(store, json.dumps({**held, key: name}), 0o666)
    return held.get(key)


def seen_in(session):
    name = re.sub(r'[^\w-]', '', str(session or '')) or 'none'
    first, later = (machine_record(f'sittings/{f}').split('\n') for f in (name, f'{name}.also'))
    return [Path(line) for line in (first[0].strip(), *later) if os.path.isabs(line)]


def another_tools(ws):
    # another tool, or a session, can put a file of this name anywhere
    return os.access(ws, os.X_OK) and not any(os.path.lexists(Path(ws) / own) for own in ('constitution.md', 'telemetry/events'))


BETWEEN_PATHS = r'''[\s;&|<>"'=()`,]+'''
SHELL_WORD = r'''(?:"[^"]*"|'[^']*'|\\.|[^\s;&|<>"'=()`\\])+'''


def workspaces_named(text, folders):
    # each word as a path, whatever the shell does with it: one too many only adds a judge
    found, seen = {}, {str(d) for d in (Path(folders[0]), *Path(folders[0]).parents)}
    for word in {w for t in (text, os.path.expandvars(text)) for w in (*re.split(BETWEEN_PATHS, t), *(re.sub(r'''\\(.)|["']''', r'\1', w) for w in re.findall(SHELL_WORD, t)))}:
        word = os.path.expanduser(word) if len(word) < 4096 and '\0' not in word else '.'
        paths = {os.path.normpath(os.path.join(f, word)) for f in (folders[:1] if os.path.isabs(word) else folders)} - seen
        for d in (way for path in paths for way in (path, os.path.realpath(path))):
            while d not in seen:
                seen.add(d)
                if os.path.lexists(os.path.join(d, 'workspace.yaml')):
                    found.setdefault(folder_id(d), Path(d))
                d = os.path.dirname(d)
    return list(found.values())


def closed(path, folder=False, boxed=False):
    # nothing there is no fault, and a worker's sandbox answers EPERM for what it hides from the worker
    try:
        os.scandir(path).close() if folder else open_plain(path).close()
    except FileNotFoundError:
        return 'it is a link into nothing' if os.path.islink(path) else None
    except OSError as e:
        return None if boxed and e.errno == errno.EPERM else e.strerror
    return None if not folder or os.access(path, os.X_OK) else "the folder can't be entered"


def bad_settings(ws, boxed=False):
    f, aside = Path(ws) / 'workspace.yaml', []
    try:
        if said := closed(f, boxed=boxed):
            return said
        lines = [line for line in plain_text(f).splitlines() if line.split(' #', 1)[0].strip() and line.strip()[0] != '#']
        parse_yaml('\n'.join(lines), aside)
        return f'it is no settings file, or over {SETTINGS_CAP} bytes' if os.path.getsize(f) > SETTINGS_CAP or lines and len(aside) >= len(lines) else None
    except (OSError, ValueError) as e:
        return 'it is gone' if isinstance(e, FileNotFoundError) else None if boxed else f"it can't be read as settings ({type(e).__name__})"


def stood_before(ws, moment):
    # a link, a copy and a file moved in all carry a later change time, which no program can set back
    held = [os.lstat(Path(ws) / own) for own in ('workspace.yaml', 'constitution.md') if os.path.lexists(Path(ws) / own)]
    return len(held) == 2 and all(stat.S_ISREG(f.st_mode) and f.st_ctime < moment for f in held)


def unreadable_basis(session, cwd, path=None, boxed=False, named=()):
    # (what the checks rely on and can't read, what is wrong with it), or None
    top, here = config_dir(), Path(os.path.realpath(cwd))
    record = top / 'sittings' / (re.sub(r'[^\w-]', '', str(session or '')) or 'none')
    for f in (top, record.parent, top / 'bound', *(record.with_name(record.name + more) for more in ('', '.origin', '.also'))):
        if said := closed(f, f.parent != record.parent, boxed):
            return f, said
    known = plain_text(record, 'replace').split('\n')[0].strip() if os.path.isfile(record) and not (boxed and closed(record)) else None
    if known is not None and not os.path.isabs(known):
        return record, 'it names no folder'
    bound = [b.get('workspace') for b in map(read_binding, binding_files()) if b and Path(str(b.get('worktree'))) in (here, *here.parents)]
    ways = [Path(way) for start in (cwd, path) if start for way in (start, os.path.realpath(start))]
    roots = [d for way in ways for d in (way, *way.parents) if os.path.lexists(d / 'workspace.yaml')]
    first, *later = seen_in(session) or [None]
    inside = [ws for ws in map(Path, filter(None, (known, *bound))) if not roots or ws in (here, *here.parents)]
    roots = [*roots, *named, *inside, *([first] if first else []), *(w for w in later if os.path.lexists(w / 'workspace.yaml') or os.path.lexists(w) and not os.access(w, os.X_OK))]
    for ws in dict.fromkeys(roots):
        if not os.path.lexists(ws):
            began = min((os.stat(f).st_mtime for f in (record, top / 'pinned' / record.name) if os.path.exists(f)), default=0)
            if ws == first and any(stood_before(d, began) for d in (here, *here.parents)):
                continue
            return ws, 'the folder is gone'
        if another_tools(ws) and ws not in (first, *later):
            continue
        for rel in ('workspace.yaml', 'slots', '.trampo/state/ask', 'memory/shared/grants.md'):
            if said := bad_settings(ws, boxed) if rel == 'workspace.yaml' else closed(ws / rel, not rel.endswith('.md'), boxed):
                return ws / rel, said
    return None


def pin_transcript(session, path, replace=False):
    # `path` comes only from the runtime's own hook payload: setup reads a person's yes from the pinned file
    name = re.sub(r'[^\w-]', '', str(session or ''))
    if not name or not isinstance(path, str) or not os.path.isabs(path) or not path.endswith('.jsonl'):
        return
    store = config_dir() / 'pinned' / name
    # the gate refuses on it until a person has looked, so it stays
    if no_record(store):
        return
    held = machine_record(f'pinned/{name}')
    if held == path:
        return
    # the kept path is written again: its new time says that the session goes on where nobody reads it
    write_record(store, held if held and not replace and os.path.isfile(held) else path, 0o666)


def transcript_numbers(text):
    # the text is a worker's own: only numbers leave here, and each model's name, which nothing has checked
    stamps, seen = [], {}
    for raw in str(text).split('\n'):
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        try:
            stamps.append(datetime.fromisoformat(str(e.get('timestamp')).replace('Z', '+00:00')).timestamp())
        except ValueError:
            pass
        msg = e.get('message')
        u = msg.get('usage') if isinstance(msg, dict) else None
        if isinstance(u, dict):
            n = lambda k: u[k] if isinstance(u.get(k), int) and not isinstance(u.get(k), bool) and u[k] >= 0 else 0
            made = u.get('cache_creation')
            hour = made.get('ephemeral_1h_input_tokens') if isinstance(made, dict) else None
            hour = hour if isinstance(hour, int) and not isinstance(hour, bool) and hour >= 0 else 0
            seen[str(msg.get('id') or len(seen))] = (str(msg.get('model') or 'unknown')[:80], n('input_tokens'), n('output_tokens'),
                                                     n('cache_read_input_tokens'), n('cache_creation_input_tokens'), hour)
    models = {}
    for model, *tokens in seen.values():
        row = models.setdefault(model, dict.fromkeys(('input', 'output', 'cache_read', 'cache_write', 'cache_write_1h'), 0))
        for k, v in zip(row, tokens):
            row[k] += v
    return {'first': min(stamps), 'last': max(stamps), 'models': models} if stamps else None


def pinned_sessions(session):
    name = re.sub(r'[^\w-]', '', str(session or ''))
    pins = config_dir() / 'pinned'
    if not name:
        return []
    if (pins / name).is_file():
        return [name]
    if not re.fullmatch(r'[0-9a-f]{8,}', name):
        return []
    try:
        return sorted(p.name for p in pins.iterdir() if p.name.startswith(name) and p.is_file())
    except OSError:
        return []


def pinned_file(session):
    found = pinned_sessions(session)
    if len(found) != 1:
        return None
    try:
        f = Path(machine_record(f'pinned/{found[0]}').strip())
        return f if f.is_file() and not f.is_symlink() else None
    except (OSError, ValueError):
        return None


def pinned_transcript(session):
    f = pinned_file(session)
    try:
        return f and plain_text(f, 'replace')
    except OSError:
        return None


BLOCK = 256 * 1024


def lines_back(path):
    with open(path, 'rb') as f:
        at, parts = f.seek(0, os.SEEK_END), []
        while at:
            size = min(BLOCK, at)
            at -= size
            f.seek(at)
            head, *lines = f.read(size).split(b'\n')
            if lines:
                yield b''.join([lines.pop(), *reversed(parts)])
                yield from reversed(lines)
                parts = []
            parts.append(head)
        yield b''.join(reversed(parts))


LIMIT_LONGEST, LIMIT_UNKNOWN = 8 * 86400, 30 * 60


def limit_stop(session, reply_only=False, before=()):
    # `before`: resets counted in an earlier transcript, which a resume under a new id leaves behind
    f, stop, resets = pinned_file(session), None, []
    try:
        for raw in lines_back(f) if f else ():
            if not raw.strip():
                continue
            e = json.loads(raw.decode('utf-8', 'replace'))
            if e.get('isSidechain') or e.get('type') not in ('assistant', 'user') or e['type'] == 'user' and (resets or reply_only):
                continue
            if e.get('isApiErrorMessage') is True and e.get('error') == 'rate_limit':
                at = datetime.fromisoformat(e['timestamp'].replace('Z', '+00:00')).timestamp()
                if not 0 <= at <= time.time():
                    break
                quota = e.get('quotaLimits')
                said = quota.get('resetsAt') if isinstance(quota, dict) else None
                stop = stop or at
                resets.append(said if type(said) is int and at <= said <= at + LIMIT_LONGEST else at + LIMIT_UNKNOWN)
            elif not resets or any(b.get('type') == 'tool_use' for b in e['message']['content'] if isinstance(b, dict)):
                break
        else:
            resets += before if resets else ()
    except (AttributeError, KeyError, OSError, OverflowError, RecursionError, TypeError, ValueError):
        pass
    return (stop, resets[0], len(set(resets))) if resets else None


def config(ws, text=None):
    f = Path(ws) / 'workspace.yaml'
    if text is None:
        text = f.read_text(encoding='utf-8') if f.exists() else ''
    return parse_yaml(text)


def storage_of(ws):
    said = config(ws).get('storage')
    # what the team shared on git stays on git, whatever this checkout says
    alone = not os.path.lexists(Path(ws) / '.git') and not ruled_by_origin(ws)
    return said if said == 'git' or alone or team_branch(ws) == '' else 'git'


def folded(name):
    return unicodedata.normalize('NFD', unicodedata.normalize('NFD', name).casefold())


# what git hands its hooks: they would name another repository than the folder asked about
GIT_PLACES = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_IMPLICIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_PREFIX')


def git_in(ws, *args, timeout=8, text='', run=None):
    env = {k: v for k, v in os.environ.items() if k not in GIT_PLACES}
    try:
        r = (run or subprocess.run)([*GIT, '-C', str(ws), *args], capture_output=True, timeout=timeout, env={**env, 'GIT_TERMINAL_PROMPT': '0'},
                                    input=text.encode('utf-8', 'surrogateescape'))
    except (OSError, subprocess.SubprocessError) as e:
        return None if isinstance(e, subprocess.TimeoutExpired) else False, b''
    return r.returncode == 0, r.stdout


def unreadable(ws):
    # git says so itself: no answer in time is not that
    return git_in(ws, 'rev-parse', '--git-dir')[0] is False


STORES = {}


def git_store(ws):
    dot = Path(ws) / '.git'
    if dot.is_dir() and not dot.is_symlink():
        return os.path.realpath(dot)
    key = str(ws), folder_id(dot)
    if not os.path.isdir(STORES.get(key, '')):
        ok, out = git_in(ws, 'rev-parse', '--path-format=absolute', '--git-common-dir')
        STORES[key] = os.path.realpath(os.fsdecode(out).rstrip('\n')) if ok and out.strip() else ''
    return STORES[key]


BRANCH_NAME = re.compile(r'(?!-)(?!.*(?:\.\.|//|@\{))[^\s\x00-\x1f\x7f~^:?*\[\\]+')


def branch_file(store):
    return config_dir() / 'branches' / hashlib.sha256(folded(store).encode('utf-8', 'surrogateescape')).hexdigest()[:24]


def kept_branch(store):
    # the folder's own number tells a clone put in the place of another one
    try:
        held = json.loads(read_record(branch_file(store)) or 'null')
        if (held['branch'] == '' or BRANCH_NAME.fullmatch(held['branch'])) and held['store'] == os.stat(store).st_ino:
            return held['branch'], held.get('asked') is True
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return None, False


def keep(store, name, asked):
    if kept_branch(store) == (name, asked):
        return True
    try:
        return write_record(branch_file(store), json.dumps({'branch': name, 'store': os.stat(store).st_ino, 'asked': asked, 'clone': store}))
    except OSError:
        return False


ORIGIN = 'refs/remotes/origin/'


def named_branches(ws):
    # origin's branches, each with the team branch its workspace.yaml names: '' where that is not on git, None with no file
    ok, out = git_in(ws, 'for-each-ref', '--format=%(refname) %(symref)', ORIGIN)
    rows = [row.partition(' ') for row in out.decode('utf-8', 'surrogateescape').splitlines()]
    head = next((to.removeprefix(ORIGIN) for ref, _, to in rows if ref == ORIGIN + 'HEAD'), None)
    names = [ref.removeprefix(ORIGIN) for ref, _, _ in rows if ref != ORIGIN + 'HEAD']
    held, out = git_in(ws, 'cat-file', '--batch', text=''.join(f'{ORIGIN}{n}:workspace.yaml\n' for n in names))
    if not ok or not held:
        return None, head
    said, read, at = {}, {}, 0
    for name in names:
        end = out.index(b'\n', at)
        first, at = out[at:end].split(), end + 1
        said[name] = None
        if first[-1:] != [b'missing']:
            size = int(first[-1])
            if first[0] not in read:
                cfg = parse_yaml(out[at:at + size].decode('utf-8', 'replace')) if first[-2] == b'blob' else {}
                read[first[0]] = str(cfg.get('branch') or 'main') if cfg.get('storage') == 'git' else ''
            said[name], at = read[first[0]], at + size + 1
    return said, head


def follow(said, start):
    # the team moves its branch by the line in the copy it agreed on, and only to a branch that says the same
    name, seen = start, set()
    while name and name not in seen:
        seen.add(name)
        to = said.get(name)
        if to and folded(to) == folded(name):
            return name
        name = to if to in said else next((n for n in said if to and folded(n) == folded(to)), None)
    return start


def fetches_a_part(ws):
    specs = git_in(ws, 'config', '--get-all', 'remote.origin.fetch')[1].decode('utf-8', 'surrogateescape').split()
    return any(s.startswith('^') for s in specs) or bool(specs) and not any(re.match(r'\+?refs/(?:heads/)?\*:', s) for s in specs)


def origin_says(ws, asked=None):
    # '' where the checkout is all there is, None where it cannot be told
    said, heard = named_branches(ws)
    if said is None:
        return '' if unreadable(ws) else None
    own = [n for n, to in said.items() if to and folded(to) == folded(n)]
    main = said.get(asked or heard)
    if main:
        name = follow(said, asked or heard)
        return name if asked or name in own else None
    if not said:
        # '' is kept once origin itself said that it has no branch
        return None if git_in(ws, 'config', '--get-regexp', r'^remote\.origin\.(push)?url$')[1] and kept_branch(git_store(ws))[0] != '' else ''
    if main == '':
        return ''
    if own:
        return own[0] if len(own) == 1 and not fetches_a_part(ws) else None
    return '' if (asked or heard) in said and not any(to is not None for to in said.values()) else None


UNSETTLED = {}


def team_branch(ws):
    # '' where the checkout is all there is, None where it cannot be told
    name = found_branch(ws)
    return None if name == '' and ruled_by_origin(ws) else name


def found_branch(ws):
    store = git_store(ws)
    if not store:
        return '' if not os.path.lexists(Path(ws) / '.git') or unreadable(ws) else None
    name = kept_branch(store)[0]
    if name:
        return name
    seen = [name]
    for part in ('packed-refs', 'reftable', 'refs/remotes/origin', 'config'):
        try:
            st = os.stat(os.path.join(store, part))
            seen.append((part, st.st_mtime_ns, st.st_size, st.st_ino))
        except OSError:
            pass
    if UNSETTLED.get(store, (None,))[0] != seen:
        name = origin_says(ws)
        if name and keep(store, name, False):
            return name
        UNSETTLED[store] = seen, name
    return UNSETTLED[store][1]


def branch_of(ws):
    # '' is the name of no branch: what cannot be told is never what the checkout says
    name = team_branch(ws)
    return str(config(ws).get('branch') or 'main') if name == '' else name or ''


def team_copy(ws):
    # True also where that copy cannot be read here: the checkout never stands in for it
    return storage_of(ws) == 'git' and (team_branch(ws) != '' or git(ws, 'rev-parse', '--verify', '-q', team_ref(ws))[0])


def keep_branch(ws):
    # returns the new name when the team's own copy moved it
    name, store = team_branch(ws), git_store(ws)
    if not name:
        return None
    to = follow(named_branches(ws)[0] or {}, name)
    return to if to != name and keep(store, to, kept_branch(store)[1]) else None


def ask_origin(ws, timeout=60, run=None):
    # True once origin itself was asked and the team branch was fetched and kept
    def fetch(name):
        return git_in(ws, 'fetch', '-q', 'origin', f'+refs/heads/{name}:{ORIGIN}{name}', timeout=timeout, run=run)[0]
    store = git_store(ws)
    if not store:
        return False
    start, asked = kept_branch(store)
    if not asked:
        ok, out = git_in(ws, 'ls-remote', '--symref', 'origin', 'HEAD', timeout=timeout, run=run)
        found = re.search(r'(?m)^ref: refs/heads/(\S+)\tHEAD$', out.decode('utf-8', 'surrogateescape')) if ok else None
        if not found:
            if git_in(ws, 'ls-remote', '--heads', 'origin', timeout=timeout, run=run) == (True, b''):
                keep(store, '', False)
            return False
        start = found[1]
    fetched, step = set(), start
    while step and step not in fetched and fetch(step):
        fetched.add(step)
        step = (named_branches(ws)[0] or {}).get(step)
    if start not in fetched:
        return False
    if not asked:
        git_in(ws, 'symbolic-ref', f'{ORIGIN}HEAD', f'{ORIGIN}{start}')
    name = follow(named_branches(ws)[0] or {}, start) if asked else origin_says(ws, start)
    return bool(name) and keep(store, name, True) and (not step or step in fetched) and (name in fetched or fetch(name))


def choose_branch(ws, name, timeout=60):
    # returns what stands in the way
    store = git_store(ws)
    if not store or not BRANCH_NAME.fullmatch(name):
        return f'{shown(name, 80)} is not the name of a branch here'
    if not git_in(ws, 'fetch', '-q', 'origin', f'+refs/heads/{name}:{ORIGIN}{name}', timeout=timeout)[0]:
        return f'origin did not answer, or has no branch {shown(name, 80)}'
    to = (named_branches(ws)[0] or {}).get(name)
    if not to or folded(to) != folded(name):
        return f"workspace.yaml on origin's {shown(name, 80)} " + (f'names {shown(to, 80)} as the team branch' if to else 'is missing or not on storage: git')
    return None if keep(store, name, True) else f'{branch_file(store)} could not be written'


CHOICES = 5


def branch_command(ws, name=''):
    return f'`{shlex.join(["python3", "-B", str(HERE / "prepush.py"), "branch", str(ws), *([name] if name else [])])}`'


def branch_choices(ws, kept=None):
    said = named_branches(ws)[0] or {}
    names = [n for n, to in said.items() if to and folded(to) == folded(n) and n != kept and n.isprintable() and BRANCH_NAME.fullmatch(n)]
    if not names:
        return ''
    more = f' (and {len(names) - CHOICES} more branches that name themselves)' if len(names) > CHOICES else ''
    return ((f'If the team works on another branch than {shown(kept, 80)}' if kept else 'If that does not settle it')
            + ', a person who knows which one it is types the line for it in their own terminal: '
            + ' or '.join(branch_command(ws, n) for n in names[:CHOICES]) + more)


def change_branch(name):
    return (f'To change the team branch, an approver agrees to the new branch: line in workspace.yaml, that commit is pushed to {shown(name, 80)}, '
            'and then the new branch is pushed with the same line')


def branch_note(ws):
    name = team_branch(ws) if storage_of(ws) == 'git' else ''
    if name == '':
        return None
    ask, choices = branch_command(ws), branch_choices(ws, name)
    more = f'. {choices}' if choices else ''
    if name is None and ruled_by_origin(ws) and not named_branches(ws)[0]:
        return (f"this session began under the rules of origin (team branch: {shown(ruled_by_origin(ws), 80)}), and git's records of origin are gone here, so no approver "
                f'counts: a person puts .git back, or runs {ask} where it still names origin. Whoever took origin away on purpose starts a new session')
    if name is None:
        return f'the team branch cannot be told from what this clone holds of origin, so no approver counts here: {ask} asks origin{more}'
    if not git(ws, 'rev-parse', '--verify', '-q', team_ref(ws))[0]:
        return (f'this clone has no copy of the team branch {shown(name, 80)}, so no approver counts here: {ask} fetches it. If origin has '
                f'no such branch any more, or was taken away on purpose, a person removes {branch_file(git_store(ws))} and starts a new session{more}')
    cfg = config(ws)
    said = str(cfg.get('branch') or 'main')
    if cfg.get('storage') == 'git' and folded(said) == folded(name):
        return None
    what = f'names {shown(said, 80)} as the team branch' if cfg.get('storage') == 'git' else 'does not say storage: git'
    unsure = '' if kept_branch(git_store(ws))[1] else f' ({ask} compares that with origin)'
    return (f"workspace.yaml in this checkout {what}, and the team's rules are still read from {shown(name, 80)}{unsure}: switch back to "
            f'{shown(name, 80)} or correct the file. {change_branch(name)}{more}')


def entries(cfg, key):
    value = cfg.get(key)
    return [(n, str(v) if str(v).strip() else '') for n, v in enumerate(value, 1)] if isinstance(value, list) else []


def listed(cfg, key):
    return [v for _, v in entries(cfg, key) if v]


# named one by one because the sandbox takes no pattern; the key agent's socket is here since it lends the person's keys
DENIED_ENV = ('GITHUB_TOKEN', 'GH_TOKEN', 'GITHUB_ENTERPRISE_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITLAB_TOKEN', 'SSH_AUTH_SOCK',
              'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_CUSTOM_HEADERS', 'ANTHROPIC_AWS_API_KEY',
              'ANTHROPIC_FOUNDRY_API_KEY', 'ANTHROPIC_FOUNDRY_AUTH_TOKEN', 'AWS_BEARER_TOKEN_BEDROCK', 'CLAUDE_API_KEY',
              'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_OAUTH_REFRESH_TOKEN', 'CLAUDE_CODE_CLIENT_KEY_PASSPHRASE', 'MCP_CLIENT_SECRET',
              'OPENAI_API_KEY', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'NPM_TOKEN',
              'NODE_AUTH_TOKEN', 'TWINE_PASSWORD', 'PGPASSWORD', 'MYSQL_PWD', 'DATABASE_URL')


def env_denials(names):
    return {'envVars': [{'name': n, 'mode': 'deny'} for n in names]}


CREDENTIAL_WORDS = {'TOKEN', 'TOKENS', 'SECRET', 'SECRETS', 'PASS', 'PASSWORD', 'PASSWD', 'PASSPHRASE', 'KEY', 'KEYS', 'APIKEY',
                    'SESSION', 'CREDENTIAL', 'CREDENTIALS', 'AUTH', 'PAT'}
# credential-like in name only: git's settings, a terminal's or a desktop's session, the runtime's limits and switches
NOT_CREDENTIALS = re.compile(r'GIT_CONFIG_\w+|(?:TERM|ITERM|DESKTOP|DBUS)_SESSION\w*|DESKTOP_SESSION|(?:\w+_)?MAX_(?:\w+_)?TOKENS|'
                             r'CLAUDE_CODE_(?:(?:MAX|SKIP|DISABLE|EMIT|FORCE)_\w+|(?:\w+_)?SESSION_ID|SESSION_ATTENDED)')


def credential_like(name):
    return bool(CREDENTIAL_WORDS & set(name.upper().split('_'))) and not NOT_CREDENTIALS.fullmatch(name)


# the files hooks.secret_path calls secret, as sandbox globs; test_secretsandbox keeps the two in step
SECRET_GLOBS = ('.env', '.env.*', '*.settings.json', '.claude/settings.json', '.claude/settings.local.json',
                '.claude/**/settings.json', '.claude/**/settings.local.json', '.pi/settings.json', '.pi/settings.local.json',
                '.pi/**/settings.json', '.pi/**/settings.local.json')


def secret_globs(root):
    # Linux takes no wildcard before the root
    root = str(root).rstrip('/')
    return [*(f'{root}/{g}' for g in SECRET_GLOBS), *(f'{root}/**/{g}' for g in SECRET_GLOBS)]


# the names hooks.secret_path leaves readable; the sandbox's allowRead re-opens a path its denyRead holds
EXAMPLE_NAMES = ('.env.example', '.env.sample')


def example_globs(root):
    root = str(root).rstrip('/')
    return [*(f'{root}/{n}' for n in EXAMPLE_NAMES), *(f'{root}/**/{n}' for n in EXAMPLE_NAMES)]


def secret_reads(root):
    # Read rules match the gitignore way, so a glob character in the root is escaped
    root = re.sub(r'([\\\[\]*?])', r'\\\1', str(root).rstrip('/'))
    return [f'Read(/{root}/{g})' for g in (*SECRET_GLOBS, *(f'**/{g}' for g in SECRET_GLOBS))]


def chosen_parts(cfg):
    # an empty `parts:` beside a filled `modes:` is a copy of the seed's line, not a choice of no parts
    return listed(cfg, 'parts') or [f'mode-{m}' for m in listed(cfg, 'modes')]


REVIEW_ID = re.compile(r'([A-Za-z0-9_][A-Za-z0-9_.-]{0,79})#([0-9]{1,20})', re.ASCII)
UNNAMED_REVIEW = 'name the repository: <repository>#<number>'


def repository_name(entry):
    return re.split(r'[/\\:]', str(entry).rstrip('/\\'))[-1].removesuffix('.git')


def repository_names(cfg):
    return {repository_name(r) for r in listed(cfg, 'repositories')}


def shared_names(cfg):
    names = [repository_name(r) for r in listed(cfg, 'repositories')]
    return sorted({n for n in names if names.count(n) > 1})


def review_unnamed(cfg, ref):
    if len(listed(cfg, 'repositories')) < 2:
        return None
    found = REVIEW_ID.fullmatch(str(ref))
    if not (found and found[1] in repository_names(cfg)):
        taken = sorted(n for n in repository_names(cfg) - set(shared_names(cfg)) if REVIEW_ID.fullmatch(f'{n}#0'))
        return UNNAMED_REVIEW + (f", the repository one of: {', '.join(taken)}" if taken else '')
    if found[1] in shared_names(cfg):
        return (f'two declared repositories are named {found[1]}, so {found[1]}#<number> could name a review in either: '
                'a person gives one of them a distinct name in repositories:')
    return None


def same(a, b):
    return str(a).strip().casefold() == str(b).strip().casefold()


# a hook must never start a daemon, and a local `git replace` could stand in for an object origin holds
GIT = ('git', '--no-optional-locks', '--no-replace-objects', '-c', 'core.fsmonitor=false', '-c', 'diff.autoRefreshIndex=false')


def read_only_git(env):
    # no-optional-locks does not stop `git diff` from rewriting the index
    out = {'GIT_OPTIONAL_LOCKS': '0', **env}
    n = int(out.get('GIT_CONFIG_COUNT', 0)) if str(out.get('GIT_CONFIG_COUNT', 0)).isdigit() else 0
    if not any(out.get(f'GIT_CONFIG_KEY_{i}') == 'diff.autoRefreshIndex' for i in range(n)):
        out.update({'GIT_CONFIG_COUNT': str(n + 1), f'GIT_CONFIG_KEY_{n}': 'diff.autoRefreshIndex', f'GIT_CONFIG_VALUE_{n}': 'false'})
    return out


# a list of what may stay, since a setting nobody thought of could name another address or another file of settings
KEPT_SETTINGS = re.compile(r'(?is)safe\.directory|(?:user|author|committer)\.\w+|(?:commit|tag)\.gpgsign|gpg\.(?:format|(?:\w+\.)?program)|credential\..+|core\.sshcommand|'
                           r'http\.(?:.+\.)?(?:extraheader|proxy\w*|ssl\w+)|rebase\.backend|diff\.autorefreshindex')
IN_QUOTES = r"'[^']*'(?:\\['!]'[^']*')*"
GIVEN_SETTING = re.compile(rf'{IN_QUOTES}(?:=(?:{IN_QUOTES})?)?')
# from `git help git`: each names another repository, store, history or settings, or changes which paths are meant
LEADS_AWAY = {*GIT_PLACES, 'GIT_CONFIG', 'GIT_CONFIG_PARAMETERS', 'GIT_CONFIG_COUNT', 'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES',
              'GIT_NAMESPACE', 'GIT_REPLACE_REF_BASE', 'GIT_GRAFT_FILE', 'GIT_SHALLOW_FILE', 'GIT_EXTERNAL_DIFF',
              'GIT_LITERAL_PATHSPECS', 'GIT_GLOB_PATHSPECS', 'GIT_NOGLOB_PATHSPECS', 'GIT_ICASE_PATHSPECS'}
NUMBERED = re.compile(r'GIT_CONFIG_(?:KEY|VALUE)_\d+')


def given_settings(env):
    # the number of the variable, its name and its value, as far as git itself would read them
    count = env.get('GIT_CONFIG_COUNT', '')
    held = sorted(int(k[15:]) for k in env if re.fullmatch(r'GIT_CONFIG_KEY_\d{1,6}', k))
    return [(n, env[f'GIT_CONFIG_KEY_{n}'], env[f'GIT_CONFIG_VALUE_{n}']) for n in held
            if count.isdecimal() and n < int(count) and f'GIT_CONFIG_VALUE_{n}' in env]


def own_git_env(env):
    out = {k: v for k, v in env.items() if k not in LEADS_AWAY and not NUMBERED.fullmatch(k)}
    kept = [(key, value) for _, key, value in given_settings(env) if KEPT_SETTINGS.fullmatch(key)]
    for n, (key, value) in enumerate(kept):
        out.update({'GIT_CONFIG_COUNT': str(len(kept)), f'GIT_CONFIG_KEY_{n}': key, f'GIT_CONFIG_VALUE_{n}': value})
    given = env.get('GIT_CONFIG_PARAMETERS', '')
    words = GIVEN_SETTING.findall(given)
    words = [w for w in words if KEPT_SETTINGS.fullmatch(shlex.split(w)[0].partition('=')[0])] if ' '.join(words) == given.strip() else []
    return {**out, 'GIT_CONFIG_PARAMETERS': ' '.join(words)} if words else out


def left_out(env):
    # names of variables only: a key can hold an address with a password in it
    dropped = {f'GIT_CONFIG_KEY_{n}' for n, key, _ in given_settings(env) if not KEPT_SETTINGS.fullmatch(key)}
    return sorted(dropped | {k for k in env if k in LEADS_AWAY and k != 'GIT_CONFIG_COUNT' and env[k] != own_git_env(env).get(k)})


AS_GIVEN = {k: v for k, v in os.environ.items() if k in LEADS_AWAY or NUMBERED.fullmatch(k)}
for _name in AS_GIVEN:
    del os.environ[_name]
# every git call of this process, and every program it starts (slots, launch programs, a worker's start), inherits it
os.environ.update(read_only_git(own_git_env({**os.environ, **AS_GIVEN})))


def env_as_given():
    # a git hook asks about the push or the commit that git runs it for, and hands git's own words on to the hook after it
    return {**os.environ, **AS_GIVEN}


def team_ref(ws):
    # named in full: git resolves a short origin/<branch> to a local branch or tag of that name first
    return f'refs/remotes/origin/{branch_of(ws)}'


def git(ws, *args, timeout=8, strip=True):
    try:
        r = subprocess.run([*GIT, '-C', str(ws), *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, ValueError, subprocess.SubprocessError):  # ValueError: a worker can make git say what is no text
        return False, ''
    return r.returncode == 0, r.stdout.strip() if strip else r.stdout


CHECKOUT = ('rev-parse', '--path-format=absolute', '--git-common-dir', '--show-prefix')


def checkout_of(ws):
    # the same for each checkout of one workspace, and another one for a clone
    ok, said = git(ws, *CHECKOUT)
    return said if ok else os.path.realpath(ws)


def config_dir():
    base = os.environ.get('XDG_CONFIG_HOME', '')
    return (Path(base) if os.path.isabs(base) else Path.home() / '.config') / 'trampo'


def areas():
    return [l.strip() for l in machine_record('areas').splitlines() if os.path.isabs(l.strip())]


def identity(ws):
    if storage_of(ws) != 'files':
        return git(ws, 'config', 'user.name')[1]
    name = os.environ.get('TRAMPO_USER', '').strip()
    if name:
        return name
    return next((l.strip() for l in machine_record('user').splitlines() if l.strip()), '')


def is_approver(ws, name, cfg=None):
    return bool(name) and any(same(name, a) for a in listed(cfg if cfg is not None else config(ws), 'approvers'))


def path_problem(ws, rel):
    rel = Path(str(rel)).as_posix()
    if rel.startswith('/') or '..' in Path(rel).parts:
        return f'path must stay inside the workspace: {rel}'
    # A link in a shared folder can point anywhere on the machine that opens it, so no part of the path may be one
    step = Path(ws)
    for part in Path(rel).parts:
        step = step / part
        if step.is_symlink():
            return (f'{rel} is or passes through a symbolic link ({step.relative_to(ws).as_posix()}): refused, nothing was '
                    'read or changed. A person replaces the link with the real file or folder')
    if Path(ws).resolve() not in (Path(ws) / rel).resolve().parents:
        return f'path must stay inside the workspace: {rel}'
    return None


def real(ws, rel):
    f = Path(ws) / str(rel)
    return f if rel and not path_problem(ws, rel) and f.is_file() else None


def state_dir(ws):
    return Path(ws) / '.trampo' / 'state'


def proof_dir(ws):
    return state_dir(ws) / 'proof'


def open_plain(path):
    # O_NONBLOCK: a pipe or a device in its place must not hold the reader
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    if stat.S_ISREG(os.fstat(fd).st_mode):
        return os.fdopen(fd, 'rb')
    os.close(fd)
    raise OSError(errno.EINVAL, 'it is not a plain file', str(path))


def plain_text(path, errors='strict', cap=None):
    with open_plain(path) as fh:
        data = fh.read() if cap is None else fh.read(cap + 1)
    if cap is not None and len(data) > cap:
        raise OSError(errno.EFBIG, 'it is larger than such a record can be', str(path))
    with io.TextIOWrapper(io.BytesIO(data), encoding='utf-8', errors=errors) as fh:
        return fh.read()


RECORD_CAP = 65536


def machine_record(name):
    # a person may keep one behind a link, which read_record would not follow
    try:
        return plain_text(config_dir() / name, cap=RECORD_CAP)
    except (OSError, ValueError):
        return ''


def no_record(path):
    # one that can't be looked at is not judged here: a missing one is ordinary
    try:
        f = os.lstat(path)
    except (OSError, ValueError):
        return False
    return not stat.S_ISREG(f.st_mode) or f.st_size > RECORD_CAP


def binding_name(tree):
    return hashlib.sha256(str(tree).encode('utf-8', 'surrogatepass')).hexdigest()[:24]


def own_no_record(session, cwd):
    name = re.sub(r'[^\w-]', '', str(session or ''))
    for f in (config_dir() / kind for kind in (f'sittings/{name}', f'pinned/{name}', f'sittings/{name}.also') if name):
        if no_record(f):
            return f
    here = Path(os.path.realpath(cwd))
    # a bad one for the root or the home folder would else stop every session of the machine
    top = next((d for d in (here, *here.parents) if os.path.lexists(d / '.git')), None)
    f = top and config_dir() / 'bound' / binding_name(top)
    return f if f and no_record(f) else None


def read_record(path, cap=None):
    # O_NONBLOCK: a pipe or a device in its place must not hold the reader
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        cap = cap or RECORD_CAP
        data = os.read(fd, cap + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        return data.decode('utf-8') if len(data) <= cap else None
    except UnicodeDecodeError:
        return None


def write_record(path, text, mode=0o600):
    # a new file, so a link in its place is replaced and not written through
    path = Path(path)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(text)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def keep_note(ws, name, text):
    # False when it can't be written, never an error: a check must not end on its own bookkeeping
    return write_record(state_dir(ws) / name, text, 0o666)


HEAL_PIECE, HEAL_TAIL, APPEND_TRIES = 2 ** 20, 2 ** 20, 5
# seconds: all ledgers one process gives a file of their own share them, so that a hook ends in its time
HEAL_LEFT = 2.0


def one_name(path):
    # a second name may be another file of the machine, so the text moves to a new file and that name is left alone
    global HEAL_LEFT
    began = time.monotonic()
    until = began + HEAL_LEFT

    def in_time():
        if time.monotonic() >= until:
            raise OSError(errno.ETIMEDOUT, 'it has a second name, and there was no time to give it a file of its own', str(path))

    def pieces():
        while piece := held.read(HEAL_PIECE):
            in_time()
            yield piece
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb', buffering=0) as held:
            while True:
                in_time()
                try:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(.02)
                except OSError:
                    # a file system without locks
                    break
            st = os.fstat(held.fileno())
            if st.st_nlink <= 1 or not same_file(path, st):
                return
            new = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
            try:
                with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as out:
                    out.writelines(pieces())
                    os.fchmod(out.fileno(), st.st_mode & 0o777)
                os.replace(new, path)
            finally:
                new.unlink(missing_ok=True)
            # a session that had the file open may have added a line since it was read
            late = b''.join(pieces())
    finally:
        HEAL_LEFT -= time.monotonic() - began
    if late:
        append_line(path, late)


def same_file(path, st):
    try:
        now = os.lstat(path)
    except FileNotFoundError:
        return False
    return (now.st_dev, now.st_ino) == (st.st_dev, st.st_ino)


def plain_file(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o666), 'ab', buffering=0)
    if stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
        return fh
    fh.close()
    raise OSError(errno.EINVAL, 'it is not a plain file', str(path))


def second_name(fh):
    # some shared folders report 0 names for every file
    return os.fstat(fh.fileno()).st_nlink > 1


def log_file(path):
    fh = plain_file(path)
    if not second_name(fh):
        return fh
    fh.close()
    raise OSError(errno.EMLINK, 'it has a second name', str(path))


def appendable(path):
    for _ in range(APPEND_TRIES):
        fh = plain_file(path)
        if not second_name(fh):
            return fh
        fh.close()
        one_name(Path(path))
    raise OSError(errno.EBUSY, 'it keeps getting a second name', str(path))


def add(fh, path, line):
    done = fh.write(line)
    if done != len(line):
        end = fh.tell()
        # a line another session added since then stays
        if fh.seek(0, os.SEEK_END) == end:
            fh.truncate(end - done)
        raise OSError(errno.ENOSPC, 'it took only part of a line: is the disk full?', str(path))


def log_line(path, line):
    # no wait and no copy: a log that can't take the line goes without it
    with contextlib.suppress(OSError), log_file(path) as fh:
        add(fh, path, line)


def ends_with(path, line):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as fh:
            size = os.fstat(fh.fileno()).st_size
            fh.seek(max(0, size - HEAL_TAIL - len(line)))
            return line in fh.read(HEAL_TAIL + len(line))
    except FileNotFoundError:
        return False


def append_line(path, line):
    for _ in range(APPEND_TRIES):
        with appendable(path) as fh:
            add(fh, path, line)
            if same_file(path, os.fstat(fh.fileno())):
                return
        # another call may have replaced the file meanwhile, or this file system numbers a file anew at each look
        if ends_with(path, line):
            return
    raise OSError(errno.EBUSY, 'it keeps being replaced', str(path))


def active(ws, session=None):
    # one file per assistant session, so two in one checkout never file each other's prompts
    if os.environ.get('TRAMPO_SID'):
        return os.environ['TRAMPO_SID'], None
    own = [f'active-sid.{session}'] if session and SID_RE.fullmatch(str(session)) else []
    for name in [*own, 'active-sid']:
        sid, _, kind = (read_record(state_dir(ws) / name) or '').strip().partition(' ')
        if sid:
            return sid, kind.strip() or None
    return None


def ledger_files(ws):
    return sorted((Path(ws) / 'telemetry' / 'events').glob('*.jsonl'))


class SkippedFile(str):
    pass


def skipped_files(bad):
    return [b for b in bad if isinstance(b, SkippedFile)]


# json can write any letter as \\u and four digits, so a line with one is read whatever it names
SPELLED = b'\\u'
EVENT_ID = re.compile(rb'"event_id"\s*:\s*"([^"]*)"')
PIECE = 2 ** 20


def ledger_bytes(f, naming=(), ids=frozenset()):
    def holds(part):
        return SPELLED in part or any(word in part for word in naming) or bool(ids) and not ids.isdisjoint(EVENT_ID.findall(part))
    with open_plain(f) as fh:
        if not naming:
            return fh.read()
        kept = []
        while piece := fh.read(PIECE):
            piece += fh.readline()
            if holds(piece):
                kept += [line for line in piece.split(b'\n') if holds(line)]
        return b'\n'.join(kept)


def ledger_text(ws, f, naming=(), ids=frozenset()):
    why = 'it is a link, is in a linked folder or is not a file'
    try:
        if not path_problem(ws, f'telemetry/events/{f.name}') and stat.S_ISREG(f.stat().st_mode):
            return ledger_bytes(f, naming, ids).decode('utf-8', 'replace')
    except OSError as e:
        why = f'it could not be read ({e.strerror})'
    return SkippedFile(shown(f'{f.name}: {why}. A person makes it a ledger this account can read again, with all its lines (from git '
                             'or a copy), and takes it away only if no ledger ever had this name', 800))


EVENT_TYPES = {'ts': str, 'ns': (int, float), 'event_id': str}


def valid_sid(sid):
    return isinstance(sid, str) and SID_RE.fullmatch(sid) is not None and not sid.startswith('.')


def well_formed(event):
    given = ((event[k], t) for k, t in EVENT_TYPES.items() if k in event)
    # NaN is the one value not equal to itself, and as a sort key it leaves the lines around it out of order
    return valid_sid(event.get('sid')) and all(isinstance(v, t) and not isinstance(v, bool) and v == v for v, t in given)


def ledger_event(line):
    try:
        e = json.loads(line)
        return clean(e) if isinstance(e, dict) and well_formed(e) else None
    except (ValueError, RecursionError):
        return None


def load_events(ws, files=None, naming=()):
    # with `naming` a line that holds none of the words may be left out, so ask for every word an event of interest has
    files = ledger_files(ws) if files is None else files
    events, bad = read_events(ws, files, naming)
    ids = {e['event_id'] for e in events if e.get('event_id')} if naming else set()
    if not ids:
        return events, bad
    # an earlier line of any kind takes the id from a later one, so those are read too
    plain = all(map(SID_RE.fullmatch, ids))
    return read_events(ws, files, naming if plain else (), {i.encode() for i in ids})


def read_events(ws, files, naming=(), ids=frozenset()):
    events, bad, seen = [], [], set()
    for f in files:
        text = ledger_text(ws, f, naming, ids)
        if isinstance(text, SkippedFile):
            bad.append(text)
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            e = ledger_event(line)
            if e is None:
                bad.append(f'{shown(f.name)}:{n}')
                continue
            # a sync client can copy a line twice
            if e.get('event_id') and e['event_id'] in seen:
                continue
            seen.add(e.get('event_id'))
            events.append(e)
    events.sort(key=lambda e: (e.get('ts', ''), e.get('ns', 0)))
    return events, bad


def whole_ledger(ws):
    # for a reader that would allow or repeat something when a line is missing
    events, bad = load_events(ws)
    for skipped in skipped_files(bad):
        raise SystemExit(f'a ledger file was skipped, so what it records is unknown: {skipped}')
    return events


def session_files(ws, sid):
    direct = Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl'
    if storage_of(ws) != 'files':
        return [direct] if os.path.lexists(direct) else []
    return [f for f in ledger_files(ws) if str(sid) in f.stem]


def session_ledger(ws, sid, naming=()):
    if not sid:
        return [], []
    events, bad = load_events(ws, session_files(ws, sid), naming)
    return [e for e in events if e.get('sid') == sid], bad


def ledger_kind(events):
    # the kind on a spawn line is the helper's
    said = [(e.get('ev'), e['kind']) for e in events if e.get('kind') and e.get('ev') != 'spawn']
    return next((kind for ev, kind in said if ev == 'start'), said[0][1] if said else None)


def ledger_kinds(events):
    # takes whole ledgers: one cut to a window can lack the start that names its kind
    by_sid = {}
    for e in events:
        by_sid.setdefault(e.get('sid'), []).append(e)
    return {sid: ledger_kind(es) for sid, es in by_sid.items()}


def session_events(ws, sid, naming=()):
    return session_ledger(ws, sid, naming)[0]


SUBJECTS = {}


def first_subject(ws, sid):
    # asked several times for one call, and a ledger can be large
    seen = [str(ws), str(sid)]
    for f in session_files(ws, sid) if sid else []:
        with contextlib.suppress(OSError):
            st = os.lstat(f)
            seen.append((f.name, st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode))
    if tuple(seen) not in SUBJECTS:
        SUBJECTS[tuple(seen)] = next((e['subject'] for e in session_events(ws, sid, (b'"subject"',)) if e.get('subject')), '')
    return SUBJECTS[tuple(seen)]


class Unwritten(OSError):
    pass


def ledger_unwritten(ws, sid, e):
    return Unwritten(e.errno, f'the ledger telemetry/events/{sid}.jsonl takes no new line ({e.strerror or e}), so nothing was recorded. A person '
                     'makes it a plain file this account can write, with all its lines, and then this can run again')


def ledger_refusal(ws, sid):
    # before an act that can't be taken back, and that has to be on record afterwards
    try:
        why = path_problem(ws, f'telemetry/events/{sid}.jsonl')
        if not why:
            appendable(Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl').close()
        return why
    except OSError as e:
        return ledger_unwritten(ws, sid, e).strerror


def append(ws, sid, event, ts=None):
    if not valid_sid(sid):
        raise SystemExit(f'a sid is a file name: letters, digits, _ . - only, got {sid!r}')
    meta = {'ts': ts or datetime.now(timezone.utc).strftime(TS), 'ns': time.time_ns(), 'event_id': uuid.uuid4().hex, 'sid': sid}
    # meta is spread twice: first for key order, last so no caller sets when or which session
    event = {**meta, **{k: v for k, v in event.items() if v is not None}, **meta}
    why = path_problem(ws, f'telemetry/events/{sid}.jsonl')
    if why:
        raise SystemExit(why)
    try:
        append_line(Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl', (json.dumps(event, ensure_ascii=False) + '\n').encode('utf-8'))
    except OSError as e:
        raise ledger_unwritten(ws, sid, e) from e
    return event


# the checks already logged for a call the gate reads twice, or None
LOGGED = None


# what a check writes once its answer is known, or None where each is written at once
LATER = None


def afterwards(write):
    write() if LATER is None else LATER.append(write)


# whose turn a failed check is told at the end of
SITTING = None


def failures(add=None):
    # kept in the machine's folder, so that a failure outside a workspace is told too
    name = re.sub(r'[^\w-]', '', str(SITTING or ''))
    try:
        held = json.loads(machine_record(f'failed/{name}') or '{}')
        held = {k: v for k, v in held.items() if isinstance(v, int)}
    except (ValueError, AttributeError):
        held = {}
    # 0 stands for told, and it stays
    return held, bool(name and add) and write_record(config_dir() / 'failed' / name, json.dumps({**held, **add(held)}), 0o666)


def failures_told():
    held, kept = failures(lambda held: dict.fromkeys(held, 0))
    new = {k: n for k, n in held.items() if n}
    after = 'It is not told again in this session.' if kept else f"It is told again at each turn, since {config_dir() / 'failed'} can't be written."
    return new and ('A check of Trampo failed with an error: ' + ', '.join(f'{shown(k, 60)}, {n} time{"s" * (n != 1)}' for k, n in new.items())
                    + '. That is a fault of Trampo: /trampo:report-issue writes it up. Where it was one of the checks for secrets, the ledger, control '
                      'files or a gated action, the call was refused, and any other call ran without that check. ' + after)


def hook_log(ws, row):
    if LOGGED is not None:
        check = (str(ws), row.get('hook'), row.get('skipped'))
        if check in LOGGED:
            return
        LOGGED.add(check)
    failed = row.get('error') not in (None, 'OutOfTime') and (row['skipped'] if row.get('hook') == 'gate' and row.get('skipped') else row.get('hook'))
    if failed:
        afterwards(lambda: failures(lambda held: {failed: held.get(failed, 0) + (held.get(failed) != 0)}))
    if not ws:
        return
    line = json.dumps({'ts': datetime.now(timezone.utc).strftime(TS), **row}) + '\n'
    afterwards(lambda: log_line(state_dir(ws) / 'hook-log.jsonl', line.encode('utf-8')))


def hook_mode(ws, name, default='block'):
    value = (config(ws).get('hooks') or {}).get(name) if isinstance(config(ws).get('hooks'), dict) else None
    return value if value in ('block', 'log', 'off') else default


def stats_lines(events, since='', asof=''):
    # the line names its window and its moment, so any copy of the ledger can count it again
    asof = asof or (str(events[-1].get('ts', '')) if events else '')
    events = [e for e in events if str(e.get('ts', '')) <= asof and e.get('sid')]
    final, said = {}, lambda c: ', '.join(f'{k} {n}' for k, n in sorted(c.items())) or 'none'
    for e in events:
        if e.get('ev') == 'end' and str(e.get('ts', ''))[:10] >= since:
            final[e['sid']] = e
    started = {e['sid'] for e in events if str(e.get('ts', ''))[:10] >= since}
    stopped = {e['sid'] for e in events if e.get('ev') == 'block'} & set(final)
    outcomes = {}
    for e in final.values():
        outcomes[str(e.get('outcome'))] = outcomes.get(str(e.get('outcome')), 0) + 1
    people = {str(e['who']).casefold() for e in events if e.get('who') and e['sid'] in started}
    n = len(final)
    return [f"stats {'since ' + since if since else 'all dates'}, as of {asof or 'an empty ledger'}: {n} sessions ended "
            f'({said(outcomes)}), {len(stopped)} of {n} stopped at least once, {len(started - set(final))} still open, '
            f'by {len(people)} named people, counted by session']



MAX_CHECKPOINT_HOURS = 24 * 30


def worker_hours(cfg):
    if 'worker_hours' not in cfg:
        return None, None
    try:
        hours = float(cfg['worker_hours'])
    except (OverflowError, TypeError, ValueError):
        hours = 0
    return (hours, None) if 0 < hours < float('inf') else (None, 'worker_hours is a number of hours above 0, or left out for no limit')


def checkpoints(cfg):
    raw = cfg.get('checkpoints_hours')
    if raw is None:
        return [], None
    if isinstance(raw, str):
        raw = [p for p in re.split(r'[\s,]+', raw.strip().strip('[]')) if p]
    elif not isinstance(raw, list):
        raw = [raw]
    try:
        hours = [float(h) for h in raw]
    except (TypeError, ValueError):
        return [], 'checkpoints_hours is a list of hours such as [1, 3, 24]'
    if not hours:
        return [], 'checkpoints_hours is empty: name at least one hour, or leave it out and use window_hours'
    if any(not 0 < h <= MAX_CHECKPOINT_HOURS for h in hours) or hours != sorted(set(hours)):
        return [], f'checkpoints_hours is hours above 0 and up to {MAX_CHECKPOINT_HOURS}, each larger than the one before'
    return hours, None
