#!/usr/bin/env python3
"""A worker writes no outward state. It leaves its commit, its proof and its question as files in its own record, and
this is the one place that acts on them, for the controller (`run.py publish`) and for an agent's tick alike.

  sessions/<item>/report.md   a line `Commit: <id>`: the commit, or the version a team's publish program takes
  sessions/<item>/proof.md    the proof for the item, from the card mode's proof template
  sessions/<item>/ask.md      one question for a person: one line, then its option lines
  sessions/<item>/area.md     the work area the item changes, claimed before the worker edits it: its first line names
                              the repository or folder, each later line a path in it (none: all of it)
  sessions/<item>/outward.md  written here, never by the worker: each act done for the item, and how to undo a deploy

Under run: in workspace.yaml:
  outward_tools   the team's own tools that write to the tracker or the chat; every worker's start denies them
  publish         a program under a control path, given `-- ITEM COMMIT`: shares the commit (a push and a review
                  request, or a published document) and prints the review reference or the link as its last line
  deploy          a program under a control path, given `-- ITEM COMMIT ENV`: starts the commit on the test environment
                  and prints how to undo that as its last line
  test_env        that environment's name, and the name of its one lock
  ports           FIRST-LAST: each worker starts holding a block of ports from this range, in TRAMPO_PORTS

The work area and the port block are claims in the workspace's shared state (claims.py). The test environment's lock is
two: a file per environment on this machine, which keeps out every other workspace here, and a claim in the shared
state, which keeps out every other machine.
"""
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import approval
import claims
import common
from untrusted import read_held, shown, walked

WRITES = {'tracker': ('claim', 'assign', 'move', 'comment', 'create'), 'ask': ('ask', 'withdraw', 'notify'),
          'code-host': ('open-review', 'describe', 'comment', 'resolve')}
REPORT, PROOF, ASK, AREA, RECORD = 'report.md', 'proof.md', 'ask.md', 'area.md', 'outward.md'
HANDED_MAX = 256 * 1024
COMMIT = re.compile(r'(?m)^Commit:[ \t]*(\S+)[ \t]*$')
# a commit, an environment or an item given to a program as one argument: never an option or a path
NAME = re.compile(r'[\w#][\w.#:+-]{0,79}')
ACT_SECONDS = 300
NAME_MAX = 200
LOCK_MAX = 4096
# a take writes its lock on this machine before its shared claim, and levelling the copy between the two can run for
# minutes, so the monitor leaves a younger lock alone
TAKING_SECONDS = 900


class Unread(ValueError):
    """A worker's file that is not read, said without quoting the worker."""


def denied(ws):
    """What a worker's start denies: every slot verb that writes outward, a push, the team's publish and deploy programs
    and the team's own outward tools. A rail the runtime keeps; the backstop is the credential the worker never holds."""
    import run
    cfg = run.worker_config(ws)
    rails = [r for slot, verbs in WRITES.items() for verb in verbs
             for r in (f'Bash(*slot.py * {slot} {verb}*)', f'Bash(*slots/{slot} {verb}*)')]
    rails += ['Bash(git push*)', 'Bash(* git push*)', 'Bash(git * push*)']
    rails += [f'Bash(*{cfg[k]}*)' for k in ('publish', 'deploy') if isinstance(cfg.get(k), str) and cfg[k].strip()]
    return rails + [t.strip() for t in common.listed(cfg, 'outward_tools') if t.strip()]


def stamp():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def locks(ws):
    """Every test environment's lock in the workspace's shared claims, as {'env', 'item', ...}, the first shared first."""
    return [{**rec, 'env': rec.get('key')} for _, rec in claims.shared(ws) if rec.get('kind') == 'env']


def here(ws):
    return str(Path(ws).resolve())


def locks_dir():
    return common.config_dir() / 'locks'


def folder():
    """This machine's lock folder, made when missing, as a descriptor never opened through a link: every workspace's
    workers on the machine may reach it."""
    locks_dir().mkdir(parents=True, exist_ok=True)
    return walked(locks_dir(), ())


def on_machine(fd):
    """Every test environment's lock on this machine, one file per environment whichever workspace took it, as {'env',
    'item', 'workspace', 'since', ...}. One that is a link, not a small regular file or not a lock record is held by no
    one known: it carries 'unread', why, and nothing here frees it."""
    out = []
    for name in sorted(os.listdir(fd)):
        env = name.removesuffix('.json')
        if env == name or not NAME.fullmatch(env):
            continue
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        raw, why = read_held(fd, name, LOCK_MAX)
        try:
            rec = None if why else json.loads(raw.decode('utf-8', errors='replace'))
        except ValueError:
            rec = None
        if not isinstance(rec, dict):
            rec = {'item': None, 'unread': why or 'is not a lock record'}
        out.append({**rec, 'env': env, 'since': st.st_mtime, 'ino': st.st_ino, 'machine': True})
    return out


def mine(ws, rec, item):
    """A lock on this machine is a workspace's and an item's: another team here may use the same item keys."""
    return 'unread' not in rec and rec.get('workspace') == here(ws) and rec.get('item') == str(item)


def machine_lock(env):
    fd = folder()
    try:
        return next((r for r in on_machine(fd) if r['env'] == env), None)
    finally:
        os.close(fd)


def unlock(ws, picks):
    """Free this workspace's locks on this machine that `picks(lock)` chooses: the environments freed."""
    fd, freed = folder(), []
    try:
        for rec in on_machine(fd):
            if 'unread' in rec or rec.get('workspace') != here(ws) or not picks(rec):
                continue
            try:
                os.unlink(f"{rec['env']}.json", dir_fd=fd)
                freed.append(rec['env'])
            except FileNotFoundError:
                pass
    finally:
        os.close(fd)
    return freed


def who(ws, rec):
    """What holds the lock a take waits on, for a person."""
    if not rec.get('machine'):
        return claims.who(rec)
    if 'unread' in rec:
        return f"a lock file on this machine that {shown(rec['unread'], 80)}, which a person removes"
    there = '' if rec.get('workspace') == here(ws) else \
        f" of the workspace {shown(Path(str(rec.get('workspace'))).name, 60)} on this machine"
    return f"{shown(rec.get('item'), 60)}{there}"


def holding(ws, env, item):
    """The environment's lock record while this copy's item holds both its halves, else None: the lock on this machine and
    the claim in the workspace's shared claims, which another team using the same item keys neither sees nor frees."""
    rec = claims.holding(ws, 'env', env, item)
    return {**rec, 'env': env} if rec and mine(ws, machine_lock(env) or {}, item) else None


def take(ws, env, item, holder):
    """None when the item holds the environment's lock now, taken here or before; else the lock record of what holds it:
    another item, of this workspace or of another on this machine, or the claim whose `item` is None while this copy's
    claim is not shared yet. The lock on this machine is taken first, by one exclusive create, so two workspaces here never
    both hold it; then the shared claim, so two machines never do. The first is given up when the claim does not hold, so
    a waiting item never holds one half."""
    if not NAME.fullmatch(str(env)):
        raise ValueError(f'{shown(env, 80)} is not a plain environment name')
    fd = folder()
    try:
        draft = f'.{env}.{os.getpid()}.{secrets.token_hex(4)}.draft'
        f = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=fd)
        with os.fdopen(f, 'w', encoding='utf-8') as out:
            json.dump({'item': str(item), 'holder': str(holder), 'workspace': here(ws), 'at': stamp()}, out)
        try:
            while True:
                try:
                    os.link(draft, f'{env}.json', src_dir_fd=fd, dst_dir_fd=fd)
                    break
                except FileExistsError:
                    rec = next((r for r in on_machine(fd) if r['env'] == env), None)
                    if rec is not None:
                        if not mine(ws, rec, item):
                            return rec
                        break
        finally:
            os.unlink(draft, dir_fd=fd)
    finally:
        os.close(fd)
    other = claims.take(ws, 'env', env, item, holder)
    if other:
        unlock(ws, lambda r: r['env'] == env and r.get('item') == str(item))
    return other


def deployed(ws, env, item, commit):
    """Write the commit into the lock the item holds: the item counts as deployed only while that lock says so."""
    claims.update(ws, 'env', env, item, commit=commit)


def release(ws, item=None, holder=None, keep=(), kinds=claims.KINDS):
    """Free this copy's claims the item holds, or every one the holder holds for an item not in `keep`, its locks among
    them, both halves; the environments freed."""
    freed = [key for kind, key in claims.release(ws, item, holder, keep, kinds) if kind == 'env']
    if 'env' in kinds:
        freed += [env for env in unlock(ws, lambda r: (item and r.get('item') == item) or (
            holder and r.get('holder') == holder and r.get('item') not in keep)) if env not in freed]
    return freed


def swept(ws, closed, hours, now, dry=False):
    """The monitor's sweep of this machine's locks: (lines, stale). This workspace's lock is freed when `closed(item)`
    says its item is closed, or when no claim of this copy backs it once it is past taking; a line says so unless the
    claim's own release does. Another workspace's lock on this workspace's test environment, held over `hours`, is
    (subject, line) in stale, for a person and never freed."""
    import run
    env_here, lines, stale, gone = str(run.worker_config(ws).get('test_env') or '').strip(), [], [], set()
    fd = folder()
    try:
        held = on_machine(fd)
    finally:
        os.close(fd)
    for rec in held:
        env, item = rec['env'], str(rec.get('item') or '')
        if 'unread' not in rec and rec.get('workspace') == here(ws):
            backed = claims.own(ws, 'env', item, env)
            if closed(item) or (not backed and now - rec['since'] > TAKING_SECONDS):
                gone.add((rec['ino'], rec['since']))
                if not backed:
                    lines.append(f"the lock on the test environment {env} on this machine was still held for {shown(item, 60)}, "
                                 f"with no claim of this copy behind it: {'it would be released' if dry else 'released'}. Its "
                                 f"holder ({shown(rec.get('holder'), 60)}) missed the release at ready, park or takeover.")
        elif env == env_here and now - rec['since'] > hours * 3600:
            stale.append((f"machine-lock:{env}:{rec['since']:.0f}",
                          f"the lock on the test environment {env} on this machine has been held by {who(ws, rec)} for over "
                          f"{hours:g} hours. Nothing here takes it over: its workspace releases it, or a person does."))
    if gone and not dry:
        unlock(ws, lambda r: (r['ino'], r['since']) in gone)
    return lines, stale


def handed(ws, item):
    """{'commit', 'proof', 'ask', 'area'}: what the worker on the item left in its record, None for each it did not. The
    worker can write that folder, so each file is opened without following a link, and one that is not plainly a file is
    Unread."""
    out = dict.fromkeys(('commit', 'proof', 'ask', 'area'))
    try:
        fd = walked(Path(ws) / 'sessions', (item,))
    except FileNotFoundError:
        return out
    except OSError:
        raise Unread(f'sessions/{item}/ is a link or not a folder')
    try:
        for key, name in (('commit', REPORT), ('proof', PROOF), ('ask', ASK), ('area', AREA)):
            try:
                os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raw, why = read_held(fd, name, HANDED_MAX)
            if why:
                raise Unread(f'sessions/{item}/{name} {why}')
            out[key] = raw.decode('utf-8', errors='replace')
    finally:
        os.close(fd)
    found = COMMIT.search(out['commit'] or '')
    if found and not NAME.fullmatch(found[1]):
        raise Unread(f'the Commit: line in sessions/{item}/{REPORT} could read as an option or a path')
    out['commit'] = found[1] if found else None
    return out


def noted(ws, item, line):
    """One line in sessions/<item>/outward.md, which the worker reads when it starts again. It can write that folder, so
    the file is opened without following a link and written only when it is a regular file with one name."""
    try:
        fd = walked(Path(ws) / 'sessions', (item,))
    except OSError:
        return
    try:
        f = os.open(RECORD, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644, dir_fd=fd)
    except OSError:
        return
    finally:
        os.close(fd)
    with os.fdopen(f, 'a', encoding='utf-8') as held:
        st = os.fstat(f)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
            held.write(f'- {stamp()} {line}\n')


def act(ws, key, item, *args):
    """(True, the last line it printed) when the team's program under run: KEY ran, (None, None) when the team names
    none, else (False, why). It runs with this process's own environment, which no worker holds."""
    import run
    rel = str(run.worker_config(ws).get(key) or '').strip()
    if not rel:
        return None, None
    if not approval.is_control(rel) or common.path_problem(ws, rel) or not (Path(ws) / rel).is_file():
        return False, f'run: {key} names {shown(rel, 80)}, which is not a program under a control path (agents/ or slots/)'
    try:
        r = subprocess.run([str(Path(ws) / rel), '--', item, *args], cwd=ws, capture_output=True, text=True,
                           timeout=ACT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f'run: {key} did not finish ({type(e).__name__})'
    if r.returncode:
        return False, f'run: {key} exited {r.returncode}: {shown(r.stderr or r.stdout, 160)}'
    return True, shown((r.stdout.strip().splitlines() or [''])[-1], 160)


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def progress(ws):
    import agent
    f = agent.kept(ws) / 'outward.json'
    try:
        held = json.loads(f.read_text(encoding='utf-8'))
    except FileNotFoundError:
        held = {}
    except (OSError, ValueError):
        raise Unread(f'{f} cannot be read: a person repairs or removes it')
    return f, held if isinstance(held, dict) else {}


def kept_copy(ws, item, kind, text):
    """The text a slot is given, copied out of the worker's reach first, so it cannot be swapped once checked."""
    import agent
    f = agent.kept(ws) / f'outward-{kind}-{item}.md'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding='utf-8')
    return str(f)


def deliver(ws, item, holder, tracker):
    """(word, value, notes): the worker's files for the item, applied in order. `tracker(verb, *args)` is the caller's
    own gateway for one write to the item and gives (rows, why). The words:
      asked     its question went to a person (value: the ask key); the item waits and holds no claim
      waiting   its work area, or its commit's test environment, is held by another item (value: that item); try again
                later
      ready     its proof is on the item, posted while the item held the lock with its commit deployed; its claims are
                released
      continue  its work area is claimed, or its commit is shared and deployed now, under the lock (value: the review);
                its worker goes on
      nothing   it handed nothing new
      failed    an act failed, and the notes say which; nothing after it was done"""
    import agent
    import run
    try:
        files = handed(ws, item)
        store, done = progress(ws)
    except Unread as e:
        return 'failed', None, [f'{item}: nothing went out: {e}']
    mine, notes = done.setdefault(item, {}), []

    def save():
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps(done, indent=1, sort_keys=True), encoding='utf-8')

    if files['ask'] is not None and digest(files['ask']) != mine.get('ask'):
        why = agent.unfit(files['ask'], asking=True)
        rows = None if why else run.slot_rows(ws, 'ask', 'ask', item, kept_copy(ws, item, 'ask', files['ask']))
        key = str(rows[0].get('key') or '') if rows else ''
        if not key:
            return 'failed', None, [f'{item}: its question was not asked: {why or "the ask slot refused it"}']
        mine['ask'] = digest(files['ask'])
        save()
        release(ws, item=item)
        noted(ws, item, f'asked a person, as {key}; its claims are released, so hand over its work area again before the '
                        'next edit')
        return 'asked', key, [f'{item}: asked a person, as {key}']
    if files['area'] is not None:
        lines = [l.strip().removeprefix('- ').strip() for l in files['area'].splitlines() if l.strip()]
        try:
            root, paths = lines[0], claims.paths_of(lines[1:])
        except IndexError:
            root, paths = None, 'it names no repository or folder'
        except ValueError as e:
            root, paths = None, str(e)
        if root is not None and len(root) > NAME_MAX:
            root, paths = None, f'its first line runs over {NAME_MAX} characters, and it names one repository or folder'
        if root is None:
            return 'failed', None, [f'{item}: its work area in {AREA} was not claimed: {paths}']
        if not claims.holding(ws, 'area', root, item, paths):
            claims.release(ws, item=item, kinds=('area',))
            other = claims.take(ws, 'area', root, item, holder, paths)
            where = f"{shown(root, 80)}{' (' + ', '.join(shown(p, 60) for p in paths) + ')' if paths else ''}"
            if other:
                return 'waiting', other.get('item'), [f'{item}: waits for the work area {where}, held by {claims.who(other)}']
            noted(ws, item, f'the work area {where} is yours: edit there and nowhere else')
            notes.append(f'{item}: claimed the work area {where}')
    commit, cfg = files['commit'], run.worker_config(ws)
    if commit and mine.get('commit') != commit:
        ok, said = act(ws, 'publish', item, commit)
        if ok is False:
            return 'failed', None, [f'{item}: {commit} was not shared: {said}']
        mine.update(commit=commit, review=said if ok else None)
        save()
        notes.append(f'{item}: shared {commit}' + (f', {said}' if said else '') if ok else
                     f'{item}: run: publish names no program, so {commit} is not shared: a person shares it')
        noted(ws, item, notes[-1].split(': ', 1)[1])
    env = str(cfg.get('test_env') or '').strip()
    if str(cfg.get('deploy') or '').strip() and (commit or files['proof'] is not None):
        if not NAME.fullmatch(env):
            return 'failed', None, notes + [f'{item}: run: test_env names no environment by a plain name, and the lock is '
                                            'that name, so nothing is deployed']
        if not commit:
            return 'failed', None, notes + [f'{item}: its proof names no deployed commit (no Commit: line in {REPORT}), '
                                            'so it is not posted']
        if (holding(ws, env, item) or {}).get('commit') != commit:
            other = take(ws, env, item, holder)
            if other:
                return 'waiting', other.get('item'), notes + [f'{item}: waits for the lock on {env}, held by {who(ws, other)}']
            ok, said = act(ws, 'deploy', item, commit, env)
            if not ok:
                release(ws, item=item, kinds=('env',))
                return 'failed', None, notes + [f'{item}: {commit} was not deployed to {env}: {said}']
            deployed(ws, env, item, commit)
            noted(ws, item, f'deployed {commit} to {env}, holding its lock; undo: {said or "not given"}')
            return 'continue', mine.get('review'), notes + [f'{item}: deployed {commit} to {env}']
    if files['proof'] is not None:
        if digest(files['proof']) != mine.get('proof'):
            rows, why = tracker('comment', kept_copy(ws, item, 'proof', files['proof']))
            if why:
                return 'failed', None, notes + [f'{item}: its proof was not posted: {why}']
            mine['proof'] = digest(files['proof'])
            save()
            noted(ws, item, 'proof posted on the item')
        release(ws, item=item)
        return 'ready', mine.get('review'), notes + [f'{item}: proof posted']
    return ('continue' if notes else 'nothing'), mine.get('review'), notes or [f'{item}: handed over nothing new']
