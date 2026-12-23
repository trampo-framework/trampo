#!/usr/bin/env python3
"""A worker writes no outward state. It leaves its commit, its proof and its question as files in its own record, and
this is the one place that acts on them, for the controller (`run.py publish`) and for an agent's tick alike.

  sessions/<item>/report.md   a line `Commit: <id>`: the commit, or the version a team's publish program takes
  sessions/<item>/proof.md    the proof for the item, from the card mode's proof template, posted only once its last line
                              is `Status: final`, which is left out of the post
  sessions/<item>/ask.md      one question for a person, in the shape agent.unfit checks, its letters in either case
  sessions/<item>/area.md     the work area the item changes, claimed before the worker edits it: its first line names
                              the repository or folder, each later line a path in it (none: all of it)
  sessions/<item>/outward.md  written here, never by the worker: each act done for the item, and how to undo a deploy

Under run: in workspace.yaml:
  outward_tools   the team's own tools that write to the tracker or the chat; every worker's start denies them
  publish         a program under a control path, given `-- ITEM COMMIT`, and REPOSITORY after them when the team
                  declares more than one: shares the commit (a push and a review request, or a published document) and
                  prints the review reference or the link as its last line, as <repository>#<number> when given one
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
import time
from datetime import datetime, timezone
from pathlib import Path

import approval
import claims
import common
import hours
from untrusted import read_held, shown, walked

WRITES = {'tracker': ('claim', 'assign', 'move', 'comment', 'create', 'attach', 'colour'), 'ask': ('ask', 'withdraw', 'notify'),
          'code-host': ('open-review', 'describe', 'comment', 'resolve', 'merge')}
REPORT, PROOF, ASK, AREA, RECORD, REPLY = 'report.md', 'proof.md', 'ask.md', 'area.md', 'outward.md', 'reply.md'
HANDED_MAX = 256 * 1024
COMMIT = re.compile(r'(?m)^Commit:[ \t]*(\S+)[ \t]*$')
FINAL = 'Status: final'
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
    # a claim still the item's under its last holder keeps this half: only the new holder's name did not go out
    if other and not claims.holding(ws, 'env', env, item):
        unlock(ws, lambda r: r['env'] == env and r.get('item') == str(item))
    return other


def deployed(ws, env, item, commit):
    """Write the commit into the lock the item holds: the item counts as deployed only while that lock says so."""
    claims.update(ws, 'env', env, item, commit=commit)


def release(ws, item=None, holder=None, keep=(), kinds=claims.KINDS, hold=None):
    """Free this copy's claims the item holds, or every one the holder holds for an item not in `keep`, its locks among
    them, both halves; the environments freed. A claim whose release git refused keeps its machine half too."""
    freed = [key for kind, key in claims.release(ws, item, holder, keep, kinds, hold) if kind == 'env']
    if 'env' in kinds:
        free = unlock(ws, lambda r: ((item and r.get('item') == item) or (holder and r.get('holder') == holder and r.get('item') not in keep))
                      and not claims.own(ws, 'env', r.get('item'), r['env']))
        standing = {r.get('key') for _, r in claims.shared(ws) if r.get('kind') == 'env'} if free else ()
        freed += [env for env in free if env not in freed and env not in standing]
    return freed


def swept(ws, closed, hours, now, dry=False):
    """The monitor's sweep of this machine's locks: (lines, stale). This workspace's lock is freed, and a line says
    so, when no claim of this copy backs it and `closed(item)` says its item is closed or it is past taking. Another workspace's lock on this workspace's test environment, held over `hours`, is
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
            if not backed and (closed(item) or now - rec['since'] > TAKING_SECONDS):
                gone.add((rec['ino'], rec['since']))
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


def final_proof(text):
    """The proof to post, without its last line, or None when that line does not mark it final or nothing is above it."""
    body = unmarked(text)
    return body + '\n' if body.strip() and body != (text or '').rstrip() else None


def unmarked(text):
    """The proof without the marks and the blank lines at its end."""
    body = (text or '').rstrip()
    while body.rpartition('\n')[2].strip() == FINAL:
        body = body.rpartition('\n')[0].rstrip()
    return body


def proof_digest(text):
    """The digest of what the proof says: a mark, a blank line around it or other line ends do not make an old proof a new one."""
    return digest(unmarked(text).strip().replace('\r\n', '\n'))


def is_posted(mine, text):
    """Whether this proof text is the one on the item. An earlier version kept the digest of the whole posted file."""
    return mine.get('proof') in (proof_digest(text), digest(text), digest(unmarked(text) + '\n'))


def undelivered(ws, item):
    """Whether the item has something handed over that the tick has not delivered: a question, a final proof or a commit
    whose digest or name is not yet in the tick's record. Unread when the files or the record cannot be read."""
    files, (_, done) = handed(ws, item), progress(ws)
    mine = done.get(item) or {}
    final = final_proof(files['proof']) is not None and proof_digest(files['proof'])
    return any((files['ask'] is not None and digest(files['ask']) != mine.get('ask'),
                final and final != mine.get('proof') and not proof_gap(mine, final),
                bool(files['commit']) and files['commit'] != mine.get('commit')))


def free_gone(ws, rows, dry=False):
    """The sweep of claims by their holders' liveness, `rows` being the runtime's session list: (lines, unclear). A claim
    whose holder's session is gone or ended is released, a test environment's lock in both halves, said in one line each. A
    holder in an unclear state is (subject, line) in unclear, for a person: its claim is never broken. A list that could not
    be read changes nothing. A worker's own place in the pool is the agents' recovery's, not this sweep's."""
    if rows is None:
        return [], []
    order, unclear, gone = claims.shared(ws), [], []
    for name, rec in order:
        if rec.get('kind') == 'worker':
            continue
        what, item = f"{rec.get('kind')} {shown(rec.get('key'), 80)}", shown(rec.get('item'), 60)
        state = claims.holder_state(ws, rec, rows, order)
        if state == 'gone':
            try:
                if undelivered(ws, str(rec.get('item'))):
                    continue
            except Unread:
                state = 'unclear'
        if state == 'gone':
            gone.append((name, rec, f"the claim on {what} for {item} was held by a session that is gone or ended: "))
        elif state == 'unclear':
            unclear.append((f'holder:{name}', f"the claim on {what} for {item} has a holder whose session a person has open or whose "
                                              'state is unclear. Nothing breaks it: a person checks the holder and releases it.'))
    if gone and not dry:
        import agent
        rows = agent.listed(ws)[0]
        gone = [g for g in gone if claims.holder_state(ws, g[1], rows, order) == 'gone']
    became = claims.let_go(ws, [n for n, *_ in gone], 'claims released: their holders are gone', dry)
    lines = [f'{line}{became[n]}.' for n, _, line in gone]
    if gone and not dry:
        unlock(ws, lambda lock: any(r.get('kind') == 'env' and r.get('key') == lock['env'] and r.get('item') == lock.get('item')
                                    for n, r, _ in gone if became[n] == 'released'))
    return lines, unclear


def park_check(ws, text, item, rows):
    """(why, notes) for a park reason: why is non-empty when it cites a test-environment lock that is not a reason to wait,
    because no one holds it, the item holds it itself, or every holder's session is gone or ended. A reason that cites no
    lock is not checked. A lock cited without an environment's name is the team's `test_env`. A holder in an unclear state
    is a note, and the park goes ahead: the lock is neither confirmed nor broken here."""
    import run
    text = str(text or '')
    if not re.search(r'(?i)\block', text):
        return '', []
    order, team_env = claims.shared(ws), str(run.worker_config(ws).get('test_env') or '').strip()
    fd = folder()
    try:
        on_here = [r for r in on_machine(fd) if 'unread' not in r]
    finally:
        os.close(fd)
    known = {r.get('key') for _, r in order if r.get('kind') == 'env'} | {r['env'] for r in on_here} | {team_env}
    cited = [e for e in sorted(known - {None, ''}) if re.search(rf'(?<![\w.#:+-]){re.escape(e)}(?![\w.#:+-])', text)] or (
        [team_env] if team_env else [])
    notes = []
    for env in cited:
        holders = [r for _, r in order if r.get('kind') == 'env' and r.get('key') == env] + [r for r in on_here if r['env'] == env]
        others = [h for h in holders if h.get('item') != str(item)]
        if not holders:
            return f'no one holds the lock on {env}: check it again and read its runbook before parking on it', notes
        if not others:
            return f'this item holds the lock on {env} itself, so it is no reason to wait', notes
        states = {claims.holder_state(ws, h, rows, order) for h in others}
        if states == {'gone'}:
            return (f'every holder of the lock on {env} has a session that is gone or ended, so the lock is free: take it, '
                    'and check it again before parking'), notes
        if 'live' not in states:
            notes.append(f'the lock on {env} is held by {shown(others[0].get("item"), 60)}, whose session state is unclear: '
                         'not confirmed, and not broken')
    return '', notes


def handed(ws, item, only=None):
    """{'commit', 'proof', 'ask', 'area'}: what the worker on the item left in its record, None for each it did not, and for
    each but `only` when it is given, so a fault in another file does not count. The
    worker can write that folder, so each file is opened without following a link, and one that is not plainly a file is
    Unread."""
    out = dict.fromkeys(('commit', 'proof', 'ask', 'area'))
    try:
        fd = walked(Path(ws) / 'sessions', (item,))
    except FileNotFoundError:
        return out
    except OSError:
        raise Unread(f'sessions/{item}/ is a link or not a folder, or cannot be opened')
    try:
        for key, name in (('commit', REPORT), ('proof', PROOF), ('ask', ASK), ('area', AREA)):
            if only not in (None, key):
                continue
            try:
                os.stat(name, dir_fd=fd, follow_symlinks=False)
                raw, why = read_held(fd, name, HANDED_MAX)
            except FileNotFoundError:
                continue
            except OSError as e:
                why = f'cannot be read ({e.strerror})'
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


def noted(ws, item, line, record=RECORD):
    """One line in sessions/<item>/outward.md (or `record`), which the worker reads when it starts again. It can write that
    folder, so the file is opened without following a link and written only when it is a regular file with one name."""
    try:
        fd = walked(Path(ws) / 'sessions', (item,))
    except OSError:
        return
    try:
        f = os.open(record, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644, dir_fd=fd)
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


def whole(held):
    """Whether the hand-over record has the shape `deliver` writes: for each item a table of texts, and `proofs` one of its own."""
    def texts(table):
        return isinstance(table, dict) and all(v is None or isinstance(v, str) for v in table.values())
    return isinstance(held, dict) and all(
        isinstance(mine, dict) and texts({**mine, 'proofs': None}) and texts(mine.get('proofs', {})) for mine in held.values())


def progress(ws):
    """(the hand-over record's file, what it holds). Unread when any of it is damaged, so no reader takes it for an empty one."""
    import agent
    f = agent.kept(ws) / 'outward.json'
    try:
        held = json.loads(f.read_text(encoding='utf-8'))
    except FileNotFoundError:
        held = {}
    except (OSError, ValueError, RecursionError):
        held = None
    if not whole(held):
        raise Unread(f'{f} cannot be read: a person repairs it. Removing it makes Trampo forget what every item asked, shared and posted')
    return f, held


def proof_gap(mine, proof):
    """Why the proof with this digest does not cover the item's newest shared commit in this round, or None when it does."""
    proofs, commit, posted = mine.get('proofs') or {}, mine.get('commit'), proof == mine.get('proof')
    if commit and posted and proof not in proofs:
        return 'no record says which commit it was posted for'
    if commit and proofs.get(proof, commit) != commit:
        return f"it was first handed over with {proofs[proof] or 'no commit'}, and {commit} is the newest shared commit"
    return 'its work area was claimed again after it was posted' if posted and mine.get('round') == 'new' else None


def area_named(text):
    """(root, paths) of the work area a worker wrote down; ValueError says why it is none, by line and never in its words."""
    lines = [(n, l.strip().removeprefix('- ').strip()) for n, l in enumerate(text.splitlines(), 1) if l.strip()]
    if not lines:
        raise ValueError('it names no repository or folder')
    if len(lines[0][1]) > NAME_MAX:
        raise ValueError(f'its first line runs over {NAME_MAX} characters, and it names one repository or folder')
    for n, path in lines[1:]:
        try:
            claims.paths_of([path])
        except ValueError:
            raise ValueError(f'line {n} is not a path inside the area') from None
    return lines[0][1], claims.paths_of([path for _, path in lines[1:]])


def needs_no_area(ws, item, mine, commit, text, stage):
    """Whether the round's proof, by its digest, is posted and nothing opened a new round. `stage` is run.stage's."""
    # an earlier version kept no stage, so there only a way back in the phase log opens a round
    back = stage and (mine['stage'] != stage if mine.get('stage') else not stage.endswith(' 0'))
    return (text is not None and text == mine.get('proof') and commit in (None, mine.get('commit')) and not proof_gap(mine, text)
            and not back and not rewritten(ws, item))


def rewritten(ws, item):
    """Whether the area is newer than the proof: only then does an item whose proof is posted ask for a new round."""
    try:
        area, proof = (os.lstat(Path(ws) / 'sessions' / item / name).st_mtime_ns for name in (AREA, PROOF))
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return area > proof


def area_waits(ws, item, publish, seen, stage=None):
    """What the command `publish` would do for a work area its worker waits on, or None, without writing a thing."""
    try:
        if handed(ws, item, only='area')['area'] is None:
            return None
        files, mine = handed(ws, item), progress(ws)[1].get(item) or {}
    except Unread as e:
        return f'whether its work area waits to be claimed cannot be told: {e}'
    try:
        root, paths = area_named(files['area'])
    except ValueError as e:
        return f'its work area cannot be claimed as written in sessions/{item}/{AREA}: {e}'
    text = None if files['proof'] is None else proof_digest(files['proof'])
    if text and is_posted(mine, files['proof']):
        mine = {**mine, 'proof': text}
    if needs_no_area(ws, item, mine, files['commit'], text, stage):
        return None
    (order, held), want = seen(), {'kind': 'area', 'key': root, 'paths': paths, 'item': item, 'copy': claims.copy_of(ws)}
    claim = claims.holding(ws, 'area', root, item, paths, order, held)
    if claim and str(claim.get('holder')).startswith('agent '):
        what, then = f"its work area is still claimed by {shown(claim['holder'], 60)}, which frees it once it let the item go", 'claims it for this run'
    elif claim:
        if mine.get('area') != 'asked':
            return None
        what, then = 'its work area is claimed and its worker not told yet', 'tells it'
    elif any(claims.clash(rec, want) for _, rec in order):
        return None
    else:
        names = claims.own(ws, 'area', item, held=held)
        had = [(rec.get('key'), set(rec.get('paths') or [])) for name, rec in held if name in names]
        added = next((len(set(paths) - old) for key, old in had if key == root and old and old < set(paths)), 0)
        if (root, set(paths)) in had:
            what, then = 'the claim on its work area is not shared yet', 'tries again'
        elif added:
            what, then = f"{added} path{'s were' if added > 1 else ' was'} added to its claimed work area", 'claims the new one'
        else:
            what, then = f"its work area {'differs from the claimed one' if had else 'waits to be claimed'}", 'claims it'
    if files['ask'] is not None and digest(files['ask']) != mine.get('ask'):
        return f'{what}, and its question goes first: `{publish}` puts it to a person'
    return f'{what}: `{publish}` {then}'


def round_over(ws, item):
    """The item went on to ready, so a work area it claims from here on opens a new round, which needs its own proof."""
    store, done = progress(ws)
    done.setdefault(item, {})['round'] = 'over'
    store.write_text(json.dumps(done, indent=1, sort_keys=True), encoding='utf-8')


def old_proof(ws, item, then='', publish=''):
    """Why the item may not count as ready on the proof posted on it, or None. A claim alone changes nothing it proved.
    `then` is what a caller adds on a new proof, which mends nothing when the record cannot be read. `publish` is the
    command that posts a proof: a caller that has none, as for a proof a person posts by hand, asks nothing of the file."""
    try:
        mine = progress(ws)[1].get(item) or {}
        text = handed(ws, item, only='proof')['proof'] if publish else None
    except Unread as e:
        return str(e)
    gap = mine.get('proof') and proof_gap({**mine, 'round': None}, mine['proof'])
    why = [f'the proof on the item does not cover its newest shared commit: {gap}; its worker writes it anew{then}'] if gap else []
    if text is not None and not is_posted(mine, text):
        why.append(f'the present text of sessions/{item}/{PROOF} was never posted on the item from this copy of the workspace. '
                   f'`{publish}` posts it, or says what it still needs')
    return '. Also, '.join(why) or None


def kept_copy(ws, item, kind, text):
    """The text a slot is given, copied out of the worker's reach first, so it cannot be swapped once checked."""
    import agent
    f = agent.kept(ws) / f'outward-{kind}-{item}.md'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding='utf-8')
    return str(f)


def not_shared(item, what, other, sent, left='nothing it left went out'):
    """deliver's answer when the item's own claim did not go out: no other item holds it, so nothing here waits."""
    if sent is not None:
        sent['unshared'] = left
    return 'failed', None, [f"{item}: the claim on {what} could not be shared, so {left}. The last lines of what stopped it:\n{other['refused']}"]


def deliver(ws, item, holder, tracker, now=None, sent=None, say=lambda line: None, stage=None):
    """(word, value, notes): the worker's files for the item, applied in order. `tracker(verb, *args)` is the caller's
    own gateway for one write to the item and gives (rows, why). The words:
      asked     its question went to a person (value: the ask key); the item waits and holds no claim
      waiting   its work area, or its commit's test environment, is held by another item (value: that item), or its claim
                waits for another sync (value: None); try again later
      ready     its final proof is on the item and covers its newest shared commit (proof_gap), posted while the item held
                the lock with that commit deployed; its claims are released
      settled   for a run only: its proof was posted already and nothing it left is new; nothing is claimed or deployed
      continue  its work area is claimed, or its commit shared and deployed under the lock (value: the review); it goes on
      nothing   it handed nothing new
      failed    an act failed, and the notes say which; nothing after it was done
    `sent`, when given, is filled for the caller's own steps: the commit this call validated, `held`, one value for each
    proof and reason it was not posted for, and `unshared` when its claim did not. `say(line)` hears what goes out and
    where, before each act that leaves the workspace."""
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

    commit, proof = files['commit'], final_proof(files['proof'])
    text = None if files['proof'] is None else proof_digest(files['proof'])
    if text and is_posted(mine, files['proof']):
        mine['proof'] = text
    on_item, held, fresh = text is not None and text == mine.get('proof'), [], False
    if text is not None and not on_item and text not in mine.get('proofs', {}):
        posted = {d: c for d, c in mine.get('proofs', {}).items() if d == mine.get('proof')}
        mine['proofs'] = {**posted, text: commit or mine.get('commit')}
        save()

    def hold(why):
        """The output says each time why the proof waits. The worker's record says it once for each text and reason."""
        nonlocal fresh
        held.append(f'{item}: {why}')
        notes.append(held[-1])
        key = digest(text + why)
        if sent is not None:
            sent['held'] = key
        if mine.get('held') != key:
            fresh, mine['held'] = True, key
            save()
            noted(ws, item, why)

    if files['ask'] is not None and digest(files['ask']) != mine.get('ask'):
        parked, said = park_check(ws, files['ask'], item, agent.listed(ws)[0])
        if parked:
            noted(ws, item, f'its question was not asked: {parked}')
            return 'failed', None, [f'{item}: its question was not asked: {parked}']
        notes += said
        if holder.startswith('agent ') and not hours.open_now(ws, 'people_hours', now):
            name = holder.removeprefix('agent ')
            if agent.once(ws, name, f"held-ask:{item}:{digest(files['ask'])}", now or time.time()):
                agent.hold(ws, name, f'{item} has a question for a person')
            return 'waiting', None, [f'{item}: its question is held until people hours start']
        question = agent.lettered(files['ask'])
        why = agent.unfit(question, asking=True)
        if not why:
            say(f'{item}: putting the question in sessions/{item}/{ASK} to a person through the ask slot')
        rows = None if why else run.slot_rows(ws, 'ask', 'ask', item, kept_copy(ws, item, 'ask', question))
        key = str(rows[0].get('key') or '') if rows else ''
        if not key:
            return 'failed', None, [f'{item}: its question was not asked: {why or "the ask slot refused it"}']
        mine['ask'] = digest(files['ask'])
        save()
        release(ws, item=item)
        noted(ws, item, f'asked a person, as {key}; its claims are released, so hand over its work area again before the '
                        'next edit')
        return 'asked', key, [f'{item}: asked a person, as {key}']
    root, granted = None, False
    by_agent = holder.startswith('agent ')
    settled = needs_no_area(ws, item, mine, commit, text, stage)
    if by_agent:
        # an agent's worker starts again only on an item someone sent back, so its hand-over opens the round
        settled = on_item and not mine.get('round') and commit in (None, mine.get('commit')) and not proof_gap(mine, text)
    if files['area'] is not None:
        try:
            root, paths = area_named(files['area'])
        except ValueError as e:
            root, paths = None, str(e)
        if root is None:
            return 'failed', None, [f'{item}: its work area in {AREA} was not claimed: {paths}']
        held_now = claims.holding(ws, 'area', root, item, paths)
        # any later sync can share a claim that was refused here, and its worker still has to be told
        ours = held_now and held_now.get('holder') == holder
        if not settled and (not ours or mine.get('area') == 'asked'):
            other = None
            if not held_now:
                mine['area'] = 'asked'
                save()
            if not ours:
                old = set(claims.own(ws, 'area', item)) - set(claims.own(ws, 'area', item, root, paths))
                why = claims.drop(ws, sorted(old), f'claims released: {shown(item, 60)}')
                other = {**claims.UNSHARED, 'refused': why} if why else claims.take(ws, 'area', root, item, holder, paths)
            where = f"{shown(root, 80)}{' (' + ', '.join(shown(p, 60) for p in paths) + ')' if paths else ''}"
            if other and other.get('refused'):
                return not_shared(item, f'the work area {where}', other, sent)
            if other:
                return 'waiting', other.get('item'), [f'{item}: waits for the work area {where}, held by {claims.who(other)}']
            if mine.get('area') == 'asked' or not held_now:
                noted(ws, item, f'the work area {where} is yours: edit there and nowhere else')
                notes.append(f'{item}: claimed the work area {where}')
                granted = True
                mine['area'] = 'granted'
                if on_item or mine.get('round') == 'over':
                    mine['round'] = 'new'
                save()
    if settled and not by_agent:
        return 'settled', mine.get('review'), notes + [f'{item}: its proof is on the item already, and it handed over nothing new']
    cfg = run.worker_config(ws)
    if sent is not None:
        sent['commit'] = commit
    if text is not None and not on_item and proof is None:
        hold(f'its proof is not posted: the last line of sessions/{item}/{PROOF} is not `{FINAL}`, which its worker adds '
             'once nothing in it will change')
    if granted:
        left = [f'its commit {commit}'] if commit and commit != mine.get('commit') else []
        left += ['its final proof'] if proof is not None and not on_item else []
        if left:
            why = f"{' and '.join(left)} did not go out with the claim: the next hand-over or publish sends what it left"
            noted(ws, item, why)
            notes.append(f'{item}: {why}')
        return 'continue', mine.get('review'), notes
    if commit and mine.get('commit') != commit:
        team, repository = approval.approved_config(ws), ()
        if str(cfg.get('publish') or '').strip() and len(common.listed(team, 'repositories')) > 1:
            name = common.repository_name(root) if root else ''
            if name not in common.repository_names(team) or not common.REVIEW_ID.fullmatch(f'{name}#0'):
                why = (f'its work area names {shown(name, 80)}, which is not a repository the team declares' if root else
                       f'its work area names no repository (sessions/{item}/{AREA})')
                why += ', and with more than one repository the publish program is told which'
                noted(ws, item, f'{commit} was not shared: {why}')
                return 'failed', None, notes + [f'{item}: {commit} was not shared: {why}']
            repository = (name,)
        if str(cfg.get('publish') or '').strip():
            say(f'{item}: sharing {commit} through the publish program')
        ok, said = act(ws, 'publish', item, commit, *repository)
        if ok is False:
            return 'failed', None, notes + [f'{item}: {commit} was not shared: {said}']
        unnamed = ok and said and common.review_unnamed(team, said)
        if unnamed:
            noted(ws, item, f'the publish program printed {said}: {unnamed}')
            return 'failed', None, notes + [f'{item}: the publish program printed {said}: {unnamed}']
        mine.update(commit=commit, review=said if ok else None)
        save()
        notes.append(f'{item}: shared {commit}' + (f', {said}' if said else '') if ok else
                     f'{item}: run: publish names no program, so {commit} is not shared: a person shares it')
        noted(ws, item, notes[-1].split(': ', 1)[1])
    posting = on_item or proof is not None
    gap = posting and proof_gap(mine, text)
    if gap:
        posting = False
        what = mine.get('commit') or 'the item'
        hold(f'its proof does not count for this round: {gap}. Its worker checks {what}, then writes the proof anew with '
             f'`{FINAL}` as its last line. When nothing the proof says has changed, the worker adds one line above that, naming '
             f'{what} as checked again')
    env = str(cfg.get('test_env') or '').strip()
    if str(cfg.get('deploy') or '').strip() and (commit or posting):
        if not NAME.fullmatch(env):
            return 'failed', None, notes + [f'{item}: run: test_env names no environment by a plain name, and the lock is '
                                            'that name, so nothing is deployed']
        if not commit:
            return 'failed', None, notes + [f'{item}: its proof names no deployed commit (no Commit: line in {REPORT}), '
                                            'so it is not posted']
        lock = holding(ws, env, item) or {}
        if (lock.get('commit'), lock.get('holder')) != (commit, holder):
            other = take(ws, env, item, holder)
            if other and other.get('refused'):
                word, value, said = not_shared(item, f'the test environment {env}', other, sent, (
                    'its commit is deployed' if lock.get('commit') == commit else
                    'its commit is shared but not deployed' if mine.get('review') is not None else 'its commit is not deployed') +
                    ', and no proof was posted')
                return word, value, notes + said
            if other:
                return 'waiting', other.get('item'), notes + [f'{item}: waits for the lock on {env}, held by {who(ws, other)}']
            lock = lock and holding(ws, env, item) or {}
        if lock.get('commit') != commit:
            say(f'{item}: deploying {commit} to {env}')
            ok, said = act(ws, 'deploy', item, commit, env)
            if not ok:
                release(ws, item=item, kinds=('env',))
                return 'failed', None, notes + [f'{item}: {commit} was not deployed to {env}: {said}']
            deployed(ws, env, item, commit)
            noted(ws, item, f'deployed {commit} to {env}, holding its lock; undo: {said or "not given"}')
            notes.append(f'{item}: deployed {commit} to {env}')
            if posting and not on_item:
                hold(f'its proof is not posted: {commit} was only just deployed, so its worker checks it there first')
            return 'continue', mine.get('review'), notes
    if posting:
        if not on_item:
            say(f'{item}: posting sessions/{item}/{PROOF} as a comment on the tracker item {item}')
            rows, why = tracker('comment', kept_copy(ws, item, 'proof', proof))
            if why:
                return 'failed', None, notes + [f'{item}: its proof was not posted: {why}']
            mine.update(proof=text, stage=stage or holder)
            mine.pop('round', None)
            save()
            noted(ws, item, 'proof posted on the item')
        release(ws, item=item)
        return 'ready', mine.get('review'), notes + [f"{item}: {'its proof is on the item already' if on_item else 'proof posted'}"]
    return ('continue' if fresh or notes != held else 'nothing'), mine.get('review'), notes or [f'{item}: handed over nothing new']
