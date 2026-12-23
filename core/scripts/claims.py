#!/usr/bin/env python3
"""Agent claims: what an item's worker holds while it works, kept in the workspace's shared state so every copy of the
workspace, on every machine, sees them.

  area   the work area an item changes: a repository or a folder (a document folder, a data project), and the paths in
         it the item touches; no paths is all of it
  ports  a block of ports for the worker's local services, from the range under run: ports
  env    a test environment's one exclusive lock, with the commit deployed under it: its shared half, beside the file on
         the machine that outward.py takes first
  worker a place in the one worker pool the agents share (run: pool), held while the unit's worker works: an item's
         place is its own, a finding's is one of the pool's numbered places
  browser a replay's one named browser session: the key is the session's name, so two replays never share one

Each claim is one file under sessions/agents/claims/, naming its workspace, its item, its holder, the copy that took it
and when. Two claims clash when they are of one kind and one key and, for an area, their paths overlap; and when they
name one item from two copies, so two machines never work one item. Of two that clash, the one shared first holds, by
the store's own order: on storage: git, the order the files landed on the team's branch (origin's, or the branch itself
in a workspace with no origin); on storage: files, the order of an exclusive create in the shared folder. A claim
written only in this copy holds nothing: the copy that lost removes its own and waits.
"""
import contextlib
import hashlib
import json
import os
import posixpath
import re
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import common
from untrusted import read_held, shown, walked

DIR = 'sessions/agents/claims'
KINDS = ('area', 'ports', 'env', 'worker', 'browser')
PLAIN = re.compile(r'[\w#][\w.#:+-]{0,79}')
UNSHARED = {'item': None, 'unshared': True}
ANOTHER_SYNC_RUNS = 3
SAID_LINES, SAID_CHARS = 15, 2000
CLAIM_MAX = 64 * 1024
# ponytail: a fixed block size; a team setting when a worker runs more local services than this
BLOCK = 10
RANGE = re.compile(r'(\d+)-(\d+)')


def stamp():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def copy_of(ws):
    """This copy of the workspace: one machine's folder of it. Two clones, or one shared folder opened on two machines,
    are two copies."""
    f = common.config_dir() / 'machine'
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, secrets.token_hex(8).encode())
        os.close(fd)
    except FileExistsError:
        pass
    return hashlib.sha256(f'{f.read_text().strip()}:{Path(ws).resolve()}'.encode()).hexdigest()[:16]


def paths_of(paths):
    """The paths of an area, normalised, or ValueError for one that is not a plain path inside it."""
    out = set()
    for p in paths:
        p = posixpath.normpath(str(p).strip())
        if p.startswith('/') or p == '..' or p.startswith('../'):
            raise ValueError('a path is not inside the area')
        if p != '.':
            out.add(p)
    return sorted(out)


def overlap(a, b):
    return not a or not b or any(x == y or x.startswith(y + '/') or y.startswith(x + '/') for x in a for y in b)


def clash(a, b):
    if a.get('item') == b.get('item'):
        return a.get('copy') != b.get('copy')
    return (a.get('kind') == b.get('kind') and a.get('key') == b.get('key')
            and (a.get('kind') != 'area' or overlap(a.get('paths') or [], b.get('paths') or [])))


def who(rec):
    return shown(rec.get('item'), 60) if rec.get('item') else "no one: this copy's claim is not shared yet, so it is tried again"


def parsed(text):
    try:
        rec = json.loads(text)
    except ValueError:
        return None
    if not (isinstance(rec, dict) and rec.get('kind') in KINDS):
        return None
    paths = rec.get('paths') or []
    return rec if isinstance(paths, list) and all(isinstance(p, str) for p in paths) else None


def on_git(ws):
    return common.storage_of(ws) == 'git'


def level(ws):
    import agent
    return agent.level(ws)


def store(ws):
    """The ref whose history orders the claims: origin's branch when the workspace has an origin, else its own branch."""
    return common.team_ref(ws) if common.git(ws, 'remote', 'get-url', 'origin')[0] else 'HEAD'


def local(ws):
    """[(name, claim)] in this copy's folder, shared or not. A shared folder can hold a link to anywhere on the machine that
    opens it, so a link or anything but a small regular file is never read."""
    try:
        fd = walked(Path(ws) / 'sessions', ('agents', 'claims'))
    except OSError:
        return []
    try:
        held = [(n, read_held(fd, n, CLAIM_MAX)) for n in sorted(os.listdir(fd)) if n.endswith('.json')]
    finally:
        os.close(fd)
    return [(n, rec) for n, (raw, why) in held if not why and (rec := parsed(raw.decode('utf-8', errors='replace')))]


def shared(ws):
    """[(name, claim)] of every claim in the store, the first shared first."""
    if not on_git(ws):
        return sorted(((n, r) for n, r in local(ws) if n[:-5].isdigit()), key=lambda c: int(c[0][:-5]))
    at = store(ws)
    names = [p for p in common.git(ws, 'ls-tree', '-r', '--name-only', at, '--', f'{DIR}/')[1].splitlines() if p.endswith('.json')]
    added = common.git(ws, 'log', '--topo-order', '--diff-filter=A', '--name-only', '--format=', at, '--', f'{DIR}/')[1].split()
    rank = {p: n for n, p in reversed(list(enumerate(added)))}
    names.sort(key=lambda p: (-rank.get(p, -1), p))
    return [(posixpath.basename(p), rec) for p, text in zip(names, blobs(ws, [f'{at}:{p}' for p in names])) if (rec := parsed(text))]


def blobs(ws, names):
    """The text of each object git names so, in order, from one git call; '' for one it cannot give."""
    try:
        left = subprocess.run([*common.GIT, '-C', str(ws), 'cat-file', '--batch'], input='\n'.join(names).encode(), capture_output=True,
                              timeout=30).stdout if names else b''
    except (OSError, subprocess.SubprocessError):
        left = b''
    out = []
    for _ in names:
        head, _, left = left.partition(b'\n')
        given = re.fullmatch(rb'[0-9a-f]+ ([a-z]+) ([0-9]+)', head)
        size = int(given[2]) if given else 0
        out.append(left[:size].decode('utf-8', errors='replace') if given and given[1] == b'blob' else '')
        left = left[size + 1:] if given else left
    return out


def standing(ws, name, order=None):
    """UNSHARED while the claim is not in the store; else the first shared claim that clashes with it, or None when it
    holds."""
    order = shared(ws) if order is None else order
    names = [n for n, _ in order]
    if name not in names:
        return UNSHARED
    mine = order[names.index(name)][1]
    return next((r for _, r in order[:names.index(name)] if clash(r, mine)), None)


def holder_state(ws, rec, rows, order=None):
    """Whether the session that holds a claim is `live`, `gone` or `unclear`, from the runtime's session list `rows`. The
    session is the claim's own, else its holder's worker claim's for the item. A session the list does not name is gone only
    for a claim of this copy: the list is this machine's, so another copy's holder may run elsewhere. A list that could not
    be read, no session recorded, a session a person has open and any other an agent may not act on (`runtime.may_act`) are
    all unclear."""
    import runtime
    order = shared(ws) if order is None else order
    ident = rec.get('session') or next((r.get('session') for _, r in order if r.get('kind') == 'worker' and r.get('session')
                                        and (r.get('item'), r.get('holder')) == (rec.get('item'), rec.get('holder'))), None)
    if runtime.may_act(rows, ident)[0] != 'yes':
        return 'unclear'
    row = runtime.find(rows, ident)
    if not row:
        return 'gone' if rec.get('copy') == copy_of(ws) else 'unclear'
    return 'live' if row['state'] in runtime.RUNNING else 'gone'


def own(ws, kind, item, key=None, paths=None, held=None):
    """This copy's claim files of the item, of the kind, and of the key and paths when given."""
    me = copy_of(ws)
    return [n for n, r in (local(ws) if held is None else held) if r.get('copy') == me and r.get('item') == item and r.get('kind') == kind
            and (key is None or r.get('key') == key) and (paths is None or (r.get('paths') or []) == paths)]


def last_lines(text):
    return '\n'.join(text.strip().splitlines()[-SAID_LINES:])[-SAID_CHARS:]


def ran(ws, what, *args):
    """'' when the git call went through; else what stopped it, and any lock file that git found or left."""
    import agent
    import sync
    try:
        r = subprocess.run([*common.GIT, '-C', str(ws), *args], capture_output=True, text=True, errors='replace', timeout=agent.COMMIT_SECONDS)
        if not r.returncode:
            return ''
        why = f'git did not {what}:\n{last_lines(r.stdout + r.stderr)}'
    except subprocess.TimeoutExpired:
        why = f'git did not {what} in {agent.COMMIT_SECONDS} seconds'
    locks = [f for n in sync.LOCKS if (f := Path(ws) / common.git(ws, 'rev-parse', '--git-path', n)[1]).is_file()]
    return why + ''.join(f'\nlock file: {f}\nOnce no git process and no commit hook runs in this workspace, remove it and try again.' for f in locks)


def committed(ws, what, rels, message):
    """'' once the files, or their removal, are committed and nothing else is; else what stopped it."""
    there = [r for r in rels if (Path(ws) / r).exists()]
    why = (ran(ws, what, 'add', '--', *there) if there else '') or ran(ws, what, 'commit', '-q', '-m', message, '--', *rels)
    return '' if why and landed(ws, rels) else why


def landed(ws, rels):
    """Whether this copy's last commit has each file as it is here, and none that is gone."""
    there = [r for r in rels if (Path(ws) / r).exists()]
    return sorted(in_head(ws, rels)) == sorted(there) and (not there or common.git(ws, 'diff', '--quiet', 'HEAD', '--', *there)[0])


def in_head(ws, rels):
    """Those of the files this copy's last commit holds; all of them when git cannot say."""
    ok, out = common.git(ws, 'ls-tree', '-z', '--name-only', 'HEAD', '--', *rels) if on_git(ws) and rels else (True, '')
    unborn = not ok and common.git(ws, 'symbolic-ref', '-q', 'HEAD')[0] and not common.git(ws, 'rev-parse', '-q', '--verify', 'HEAD')[0]
    return [r for r in rels if not (ok or unborn) or r in out.split('\0')]


def sent(ws, name, rec):
    """(exit code, last lines) of committing this copy's claim, unless it is committed, and one sync."""
    import agent
    rel = f'{DIR}/{name}'
    if on_git(ws) and not landed(ws, [rel]):
        message = f"claim: {rec['kind']} {shown(rec['key'], 60)} for {shown(rec['item'], 60)}"
        why = committed(ws, 'commit the claim', [rel], message)
        if why:
            return 1, why
    code, said = agent.synced(ws)
    return code, last_lines(said) or f'sync.py ended with code {code} and said nothing'


def put(ws, rec):
    """Write the claim into this copy: a file `sent` commits on git, an exclusive create in the shared folder. The name."""
    d = Path(ws) / DIR
    d.mkdir(parents=True, exist_ok=True)
    text = json.dumps(rec, indent=1, sort_keys=True) + '\n'
    if on_git(ws):
        name = f'{secrets.token_hex(8)}.json'
        (d / name).write_text(text, encoding='utf-8')
        return name
    # ponytail: the create is ordered by the folder that takes it, which a mounted share does for every machine; a sync
    # client that copies files later cannot order two creates, so two machines there can both hold until it settles
    draft = d / f'.{os.getpid()}.{secrets.token_hex(4)}.draft'
    draft.write_text(text, encoding='utf-8')
    try:
        while True:
            n = max((int(f.stem) for f in d.glob('*.json') if f.stem.isdigit()), default=0) + 1
            try:
                os.link(draft, d / f'{n:06d}.json')
                return f'{n:06d}.json'
            except FileExistsError:
                continue
    finally:
        draft.unlink(missing_ok=True)


def take(ws, kind, key, item, holder, paths=()):
    """None when this copy's item holds the claim now, taken here or before. Else the claim that holds over it, which the
    caller waits on, or UNSHARED while this copy's claim is not in the store, plus `refused`, what stopped it said last."""
    import agent
    code, said, old = 0, '', None
    want = {'kind': kind, 'key': str(key), 'paths': paths_of(paths) if kind == 'area' else [], 'item': str(item),
            'copy': copy_of(ws)}

    def mine():
        held = local(ws)
        return next(((n, r) for n, r in held if n in own(ws, kind, want['item'], want['key'], want['paths'], held)), (None, {}))
    name, rec = mine()
    if name and rec.get('holder') != str(holder):
        # another copy may have freed it already, and a change to a file origin deleted stops every later sync
        code, said = agent.synced(ws)
        if code != 0:
            return UNSHARED if code == ANOTHER_SYNC_RUNS else {**UNSHARED, 'refused': last_lines(said)}
        name, rec = mine()
    f = Path(ws) / DIR / str(name)
    if name and rec.get('holder') != str(holder):
        old = f.read_text(encoding='utf-8')
        # the holder before this one frees its claims by its own name, and its session says nothing of the new one
        rec = {**{k: v for k, v in rec.items() if k != 'session'}, 'holder': str(holder), 'at': stamp()}
        f.write_text(json.dumps(rec, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    order = shared(ws)
    if name is None or dict(order).get(name, {}).get('holder') != str(holder):
        if name is None:
            level(ws)
        else:
            code, said = sent(ws, name, want)
            if code != 0 and old and not landed(ws, [f'{DIR}/{name}']):
                f.write_text(old, encoding='utf-8')
                ran(ws, 'restore the claim', 'reset', '-q', '--', f'{DIR}/{name}')
        order = shared(ws)
    if name is None:
        over = next((r for _, r in order if clash(r, want)), None)
        if over:
            return over
        name = put(ws, {**want, 'holder': str(holder), 'workspace': str(common.config(ws).get('team') or Path(ws).resolve().name),
                        'at': stamp()})
        code, said = sent(ws, name, want)
        order = shared(ws)
    over = standing(ws, name, order)
    if over is None and dict(order)[name].get('holder') != str(holder):
        over = UNSHARED
    if over is UNSHARED:
        return UNSHARED if code in (0, ANOTHER_SYNC_RUNS) else {**UNSHARED, 'refused': said}
    if over:
        drop(ws, [name], f'claim: {kind} {shown(key, 60)} lost to {who(over)}')
    return over


def browser(ws, name, item, holder):
    """None when the item holds the browser session `name` now; else the claim that holds it. ValueError for a name that
    is not a plain name, since it reaches the browser's command line."""
    if not PLAIN.fullmatch(str(name)):
        raise ValueError(f'{shown(name, 80)} is not a plain browser session name')
    return take(ws, 'browser', name, item, holder)


def holding(ws, kind, key, item, paths=None, order=None, held=None):
    """This copy's claim of the item while it holds, as the store last read says; else None."""
    order = shared(ws) if order is None else order
    for name in own(ws, kind, str(item), str(key), None if paths is None else paths_of(paths), held):
        if standing(ws, name, order) is None:
            return dict(order)[name]
    return None


def update(ws, kind, key, item, **fields):
    """Write fields into the claim this copy's item holds, such as the commit deployed under a lock."""
    for name in own(ws, kind, str(item), str(key)):
        f = Path(ws) / DIR / name
        rec = parsed(f.read_text(encoding='utf-8')) or {}
        if all(rec.get(k) == v for k, v in fields.items()):
            continue
        f.write_text(json.dumps({**rec, **fields}, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        if on_git(ws) and not committed(ws, 'commit the claim', [f'{DIR}/{name}'],
                                        f'claim: {kind} {shown(key, 60)} for {shown(item, 60)}: {", ".join(fields)}'):
            level(ws)


def drop(ws, names, message, hold=None):
    """Remove the claims: '', or why they still stand. The commit that says so is made here or, with a dict as `hold`, left to
    the caller, who commits the paths added to it with the result that released them, or gives it to `put_back`."""
    rels, kept = [f'{DIR}/{n}' for n in names], {} if hold is None else hold
    # git refuses a whole commit that names a file it never had, so a claim that was only staged leaves the index first
    why = ran(ws, 'release the claims', 'reset', '-q', '--', *rels) if on_git(ws) and rels else ''
    if why:
        return why
    known = in_head(ws, rels)
    was = dict(zip(known, blobs(ws, [f'HEAD:{r}' for r in known])))
    for rel in rels:
        f = Path(ws) / rel
        if rel in was and f.is_file():
            kept[rel] = f.read_text(encoding='utf-8', errors='replace'), was[rel]
        elif rel in was:
            kept[rel] = None
        f.unlink(missing_ok=True)
    if hold is None and rels:
        why = committed(ws, 'commit the release of the claims', known, message) if known else ''
        put_back(ws, kept)
        if not why:
            level(ws)
    return why


def put_back(ws, kept):
    """Write back each claim of `kept`, {path: (text, the last commit's)}, that is still committed and that no one wrote since."""
    back = [r for r in in_head(ws, list(kept)) if kept[r]]
    for rel, now in zip(back, blobs(ws, [f'HEAD:{r}' for r in back])):
        text, was = kept[rel]
        (Path(ws) / rel).parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError), (Path(ws) / rel).open('x', encoding='utf-8') as f:
            f.write(text if now in ('', was) else now)
    if back:
        ran(ws, 'restore the claims', 'reset', '-q', '--', *back)


def let_go(ws, names, message, dry):
    """Drop the claims, unless `dry`: {name: what became of it}, by what the store says afterwards."""
    done = bool(names) and not dry
    if done:
        drop(ws, names, message)
    left = dict([*shared(ws), *local(ws)]) if done else {}
    return {n: 'it would be released' if dry else 'released' if n not in left else
            'not released yet, as git or the sync refused it: the next check tries again' for n in names}


def release(ws, item=None, holder=None, keep=(), kinds=KINDS, hold=None):
    """Free this copy's claims of the item, or every one the holder holds for an item not in `keep`: [(kind, key)] of
    those gone from the store and this copy. With a dict as `hold` the claims go into it, not into a commit (see `drop`)."""
    me, gone = copy_of(ws), []
    for name, rec in local(ws):
        if rec.get('copy') != me or rec.get('kind') not in kinds:
            continue
        if (item and rec.get('item') == item) or (holder and rec.get('holder') == holder and rec.get('item') not in keep):
            gone.append((name, rec))
    drop(ws, [n for n, _ in gone], f"claims released: {', '.join(sorted({shown(r.get('item'), 60) for _, r in gone}))}", hold)
    left = dict([*shared(ws), *local(ws)]) if gone else {}
    return [(r['kind'], r.get('key')) for n, r in gone if n not in left]


def port_range(cfg):
    """(first, last) of `ports` in the team's run: settings, or None when it gives none or one that is not a range."""
    m = RANGE.fullmatch(str(cfg.get('ports') or '').strip())
    first, last = (int(m[1]), int(m[2])) if m else (0, 0)
    return (first, last) if 1024 <= first and first + BLOCK - 1 <= last <= 65535 else None


def ports(ws, item, holder):
    """(first, last) of the block of ports this copy's item holds, claimed now when it holds none; None while no block is
    free or its claim is not shared."""
    import run
    first, last = port_range(run.worker_config(ws))
    mine = own(ws, 'ports', str(item))
    if not mine:
        level(ws)
    taken = {r.get('key') for _, r in shared(ws) if r.get('kind') == 'ports'}
    key = (parsed((Path(ws) / DIR / mine[0]).read_text(encoding='utf-8')) or {}).get('key') if mine else next(
        (str(p) for p in range(first, last - BLOCK + 2, BLOCK) if str(p) not in taken), None)
    if key is None or take(ws, 'ports', key, item, holder):
        return None
    return int(key), int(key) + BLOCK - 1


def swept(ws, closed, last_tick, hours, now, dry=False):
    """The monitor's sweep: (lines, stale). Each claim whose item `closed(item)` says is closed is released, or said
    not to be, in one line; each claim taken more than `hours` before its holder's last tick, `last_tick(holder)` (now when
    it cannot be read), is (subject, line) in stale, for a person and never released."""
    lines, stale, order = [], [], shared(ws)
    became = let_go(ws, [n for n, r in order if closed(str(r.get('item') or ''))], 'claims released: their items are done', dry)
    for name, rec in order:
        item, what = str(rec.get('item') or ''), f"{rec.get('kind')} {shown(rec.get('key'), 80)}"
        if name in became:
            lines.append(f"the claim on {what} was still held for {shown(item, 60)}, which is done: "
                         f"{became[name]}. Its holder ({shown(rec.get('holder'), 60)}) missed "
                         'the release at ready, park or takeover.')
            continue
        tick = last_tick(str(rec.get('holder') or '')) or now
        taken = datetime.strptime(str(rec.get('at')), '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp() \
            if re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', str(rec.get('at'))) else 0
        if tick - taken > hours * 3600:
            stale.append((f'claim:{name}', f"the claim on {what} for {shown(item, 60)} was taken over {hours:g} hours before its "
                                           f"holder ({shown(rec.get('holder'), 60)}) last ticked and is still held. Nothing "
                                           'takes it over: its holder releases it, or a person does.'))
    return lines, stale
