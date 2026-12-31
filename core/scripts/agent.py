#!/usr/bin/env python3
import argparse
import contextlib
import fcntl
import hashlib
import importlib
import importlib.util
import json
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import approval
import card_worker
import checks
import claims
import colours
import release_gate
import common
import event
import hours
import ids
import learning
import mask
import outward
import prepush
import records
import runtime
import severity
from run import (ENDED, ITEM_ID, LIMIT_STOPS, WORKER_ENV, Refused, Run, collides, credential_env, credentials_unproven, machine_pause, never_an_item,
                 now_stamp, old_python, pause_ends, pause_file, ported, slot_rows, unbind, worker_config)
from slot import FINDING_ID, NAME, NOT_FILLED, deploy_rows, finding_rows
from untrusted import read_held, shown, walked

NOT_A_PASS = 'This is not a pass'

WORDS = ('idle', 'paused', 'launched', 'proved', 'settled', 'waiting', 'capped', 'ready-for-release', 'no-tracker', 'no-code-host')
READY = 'ready for release'
OUR_LIMIT_STATES = ('open', 'in progress')
# where an agent may still write to its item: from pickup until its last act, the move to ready for release
AGENT_STATES = (*OUR_LIMIT_STATES, 'in review')
NOTICE_CHARS = 300
# an option line of a question, as the ask slot reads one: "a) csv"
OPTION = re.compile(r'^\s*[a-z][).]\s')
UPPER_LETTER = re.compile(r'(?m)^[ \t]*[A-Z](?=[).]\s)|^Recommended:[ \t]*[A-Z]\b')
ASK_CHARS = 200
URL = re.compile(r'\b[a-z][a-z0-9+.-]*://\S+', re.I)
STATE_KEY = re.compile(r'\bagent-[\w-]+\.\w+|(?<!\w)\.trampo\b|\b[a-z][\w-]*-r\d+-[0-9a-f]{8}\b')
FILE_PATH = re.compile(r'(?:^|[\s(\[`"\'])(?:(?:\.{0,2}|~)/[\w.~-]|[\w.-]*(?:/[\w.-]+){2,}|[\w.-]+/[\w.-]*\.[A-Za-z]\w{0,5}\b|'
                       r'(?:sessions|agents|slots|telemetry|memory|docs|core|modules|findings|reports|drafts|evidence)/[\w.-]+|'
                       r'[\w-]+\.(?:md|json|jsonl|ya?ml|txt|py|sh|log|toml)\b)')
HASH = re.compile(r'\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,64}\b')
INTERNAL = (('one of the agent\'s own state keys', STATE_KEY), ('a file path', FILE_PATH), ('a commit or file hash', HASH))
MASKS = ((STATE_KEY, 'a state key'), (re.compile(FILE_PATH.pattern + r'[\w./~-]*'), 'a file'), (HASH, 'a commit'))
NOTICES_KEPT = 20
RECORD_CHARS = 2000
DAY = 24 * 3600
# an idle agent shares its beat this often: each share is a commit, and a tick comes every few minutes
BEAT_SHARED = 3600
SYNC = Path(__file__).resolve().parent / 'sync.py'
SYNC_SECONDS = 300


def spec(ws, name):
    f = Path(ws) / 'agents' / f'{name}.yaml'
    if not f.is_file():
        raise SystemExit(f'agent.py: agents/{name}.yaml does not exist')
    cfg = common.parse_yaml(f.read_text(encoding='utf-8'))
    cfg['name'] = name
    cfg.setdefault('assignee', name)
    cfg.setdefault('cap', 1)
    cfg.setdefault('interval', 15)
    return cfg


WORD_MAX = 64 * 1024


def kept(ws):
    # beside .trampo/state, never inside it: a worker's sandbox may write there
    return common.state_dir(ws).parent / 'agents'


def mark(ws, name, suffix, text=None):
    f = kept(ws) / f'agent-{name}.{suffix}'
    if text is not None:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding='utf-8')
    return f


# what 0.6.0 kept in .trampo/state; anything found there after the one move was written where a worker can write
MOVED = ('pool', 'waits', 'told', 'watching', 'seen', 'reviews', 'intake', 'beat', 'last', 'pause', 'damaged')


def carried(name, data):
    # evidence is read from a review's launch worktree, and a worker could have written this copy
    try:
        recs = json.loads(data) if name.endswith('.reviews') else None
    except ValueError:
        return data
    if not isinstance(recs, dict):
        return data
    for rec in recs.values():
        if isinstance(rec, dict):
            rec.pop('tree', None)
    return json.dumps(recs).encode('utf-8')


def moved_once(ws):
    # copied, never moved: a moved link or hard link would carry a file a worker chose into the agent's
    d = kept(ws)
    if (d / 'moved').exists():
        return
    d.mkdir(parents=True, exist_ok=True)
    state = common.state_dir(ws)
    for f in [*(f for f in state.glob('agent-*') if f.suffix[1:] in MOVED), state / 'runbook-refusals.json']:
        if (d / f.name).exists():
            continue
        try:
            fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        with os.fdopen(fd, 'rb') as held:
            st = os.fstat(fd)
            if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                (d / f.name).write_bytes(carried(f.name, held.read()))
                f.unlink()
    (d / 'moved').write_text(stamp(time.time()), encoding='utf-8')


# every state file an agent keeps as JSON: one that cannot be read stops the agent rather than read as empty
STATE = ('pool', 'waits', 'told', 'watching', 'seen', 'reviews', 'intake', 'launched', 'proofs', 'dispositions', 'ready',
         'declined', 'reported', 'scanned', 'questions', 'research', 'coverage', 'noted', 'blockers', 'notices', 'sessions')
UNLAUNCHED, UNTRUSTED, NOT_TRUSTED = 'unlaunched', 'untrusted-launch', 'not trusted'
PROGRAMS = 'programs'
STATE += ('held', 'alarms', 'closed', 'opened', 'retry', UNLAUNCHED, PROGRAMS)


class Damaged(SystemExit):
    pass


def load(ws, name, suffix):
    f = mark(ws, name, suffix)
    try:
        held = json.loads(f.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise Damaged(f'agent.py: {f.name} cannot be read ({type(e).__name__}): repair or remove it; nothing was changed')
    if not isinstance(held, dict):
        raise Damaged(f'agent.py: {f.name} holds no table of entries: repair or remove it; nothing was changed')
    return held


def when(text):
    try:
        return datetime.strptime(str(text), '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0


def shared(ws, name):
    # the copy a monitor in another clone reads
    f = Path(ws) / 'sessions' / 'agents' / f'{name}.json'
    try:
        state = json.loads(f.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    return f, state if isinstance(state, dict) else {}


def synced(ws):
    if common.storage_of(ws) != 'git' or not common.git(ws, 'remote', 'get-url', 'origin')[0]:
        return 0, ''
    try:
        r = subprocess.run([sys.executable, '-B', str(SYNC), str(ws), '--no-wait'], capture_output=True, text=True, errors='replace', timeout=SYNC_SECONDS)
    except subprocess.TimeoutExpired:
        return None, f'sync.py gave no answer in {SYNC_SECONDS} seconds'
    return r.returncode, r.stdout + r.stderr


def level(ws):
    # a failure is the caller's to mention, never to stop on
    return synced(ws)[0] == 0


COMMIT_SECONDS = 60


def committed(ws, args):
    # None when it ran out of time and was killed: a git hook may have been waiting
    git_path = common.git(ws, 'rev-parse', '--git-path', 'index.lock')[1]
    lock = Path(ws) / git_path if git_path else None
    proc = subprocess.Popen([*common.GIT, '-C', str(ws), *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        return proc.wait(timeout=COMMIT_SECONDS) == 0
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        if lock:
            lock.unlink(missing_ok=True)
        return None


def share(ws, name, now, also=()):
    # reads the saved pool to release the claims of units that left it, so the caller saves the pool first
    freed = {}
    outward.release(ws, holder=f'agent {name}', keep=set(load(ws, name, 'pool')), hold=freed)
    f, old = shared(ws, name)
    state = {'pool': load(ws, name, 'pool'), 'waits': load(ws, name, 'waits'), 'paused': mark(ws, name, 'pause').exists()}
    told = load(ws, name, 'told')
    over = sorted(u for u, at in state['pool'].items() if now - told.get(over_key(u, at), float('-inf')) < DAY)
    state.update({'over': over} if over else {})  # what this agent tells of itself, so its monitor doesn't
    if {k: old.get(k) for k in state} != state or now - when(old.get('beat')) >= BEAT_SHARED:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({**state, 'beat': stamp(now)}, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    if common.storage_of(ws) != 'git':
        return []
    paths = [str(p) for p in (f, *also, day_file(ws, name, now)) if os.path.exists(p)] + list(freed)
    common.git(ws, 'add', '-A', '--', *paths)
    if common.git(ws, 'diff', '--cached', '--quiet', '--', *paths)[0]:
        claims.put_back(ws, freed)
        return [f'{name}: its state could not be committed'] if freed else []
    done = committed(ws, ['commit', '-q', '-m', f'agent {name}: state', *(['-m', 'claims released'] * bool(freed)), '--', *paths])
    claims.put_back(ws, freed)
    if done is None:
        return [f'{name}: its state commit did not finish in {COMMIT_SECONDS} seconds and was stopped, a git hook may be waiting']
    if not done:
        return [f'{name}: its state could not be committed']
    return [] if level(ws) else [f'{name}: its state is committed and was not shared this tick']


def share_promoted(ws, name, now, also):
    ours, held = event.unshared_promotions(ws)
    said = share(ws, name, now, [*also, *(Path(ws) / rel for rel in ours), *sorted(set().union(*ours.values()))])
    keys = {rel: f'unshared-runbook:{rel}:{why}:{text}' for rel, (why, text) in held.items()}
    told = load(ws, name, 'told')
    current = {k: at for k, at in told.items() if not k.startswith('unshared-runbook:') or k in keys.values()}
    if current != told:
        mark(ws, name, 'told', json.dumps(current))
    held = {rel: why for rel, (why, _) in held.items()}
    for rel, why in held.items():
        tell(ws, name, [keys[rel]], f'a promoted runbook ({re.sub(r"[^a-zA-Z0-9_-]", "-", Path(rel).stem)}) was not '
             f'shared, as {why}. A person checks it and commits it.', now, every=float('inf'), research=rel)
    if ours:
        left = event.unshared_promotions(ws)[0]
        held.update({rel: 'it could not be committed, and the next tick tries again' for rel in ours if rel in left})
    return said + event.tell_missing(ws) + [f'{rel}: promoted and not shared, as {why}' for rel, why in held.items()]


def stamp(now):
    return datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def launched_file(ws, name):
    return mark(ws, name, 'launched')


def holds(ws, name):
    # launched too: a worker out of the pool and not yet stopped can still write in its folder
    return {u for suffix in ('pool', 'waits', 'launched') for u in load(ws, name, suffix)}


TAIL_LINES = 20
PROGRAM_SECONDS = 120
OUTPUT_CHARS, OUTPUTS = 20000, 20


def forget_output(ws, name, field, item):
    held = load(ws, name, PROGRAMS)
    said = held.pop(f'{field} {item}', '')
    if said:
        mark(ws, name, PROGRAMS, json.dumps(held))
    return said


def hold_output(ws, name, field, item, said):
    held = [*load(ws, name, PROGRAMS).items(), (f'{field} {item}', said)]
    mark(ws, name, PROGRAMS, json.dumps(dict(held[-OUTPUTS:])))


def keep_output(ws, name, field, item, r):
    import reader
    # a program's words can hold a login, or an order to whoever reads them: only that it failed may leave the machine
    forget_output(ws, name, field, item)
    # joined and cut at a word first: a secret split over lines, or by the cut, is one the mask can't see
    words = shown(r.stderr.strip() or r.stdout, OUTPUT_CHARS)
    said = mask.mask(words, ws)
    # the step a person has to do hangs on these words, and the mask can take them for a login
    trust = [w for w, _ in reader.FIXES if w in words and w not in shown(said, NOTICE_CHARS)]
    said = shown('. '.join([*trust, said]), NOTICE_CHARS)
    if said:
        hold_output(ws, name, field, item, said)
    failed = f'failed with exit {r.returncode}' if r.returncode else 'gave no result'
    return f'the {field} program {failed}' + (f'; "questions {name}" shows what it said' if said else ' and said nothing')


def program(ws, cfg, field, item, env=None, now=None):
    forget_output(ws, cfg['name'], field, item)
    # a worker can write what `collides` reads, and that must not keep it running
    why = never_an_item(ws, item) if field == 'stop' else collides(ws, item, agent=cfg['name'])
    if why:
        return False, why
    prog = Path(ws) / str(cfg.get(field) or '')
    if not cfg.get(field) or not prog.is_file():
        return False, f'the agent definition names no {field} program in the workspace'
    if field == 'launch':
        record(ws, cfg['name'], item, None)  # a launch that fails or is cut off may still have opened a session
    try:
        r = subprocess.run([str(prog), '--', item], cwd=ws, capture_output=True, text=True, errors='replace', timeout=PROGRAM_SECONDS,
                           stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        overran = f'{field} program ran past its limit of {PROGRAM_SECONDS} seconds'
        if field == 'launch':
            tell(ws, cfg['name'], [f'hung-launch:{item}'], f'{item}: its {overran}. It may have opened a session, and the agent '
                 f'can start another worker on {item}: end a session on it that is not its current worker.', now or time.time())
        return False, f'the {overran}'
    if r.returncode == 0:
        tail = [l[:4096] for l in r.stdout.strip().splitlines()[-TAIL_LINES:]] or ['']
        lines = tail[-2:]
        cfg['printed'], cfg['tail'] = lines, tail
        return True, lines[-1]
    return False, keep_output(ws, cfg['name'], field, item, r)


def launch_env(ws, name, read=False):
    # a read worker gets no variable of run: credential_env, even one this tick holds
    scoped = credential_env(worker_config(ws))[0]
    return {**({k: v for k, v in os.environ.items() if k not in scoped} if read else {**os.environ, **scoped}), AGENT_ENV: name}


def launch(ws, cfg, item, ports=(), brief=None, extra=None, now=None):
    if brief is None:
        return program(ws, cfg, 'launch', item, env={**launch_env(ws, cfg['name']), **ported(ports), **(extra or {})}, now=now)
    import reader
    env = launch_env(ws, cfg['name'], read=True)
    env['TRAMPO_START'] = reader.start(ws, item, brief, kept(ws) / 'workers')
    ok, said = program(ws, cfg, 'launch', item, env=env, now=now)
    return ok, said if ok else reader.refusal(load(ws, cfg['name'], PROGRAMS).get(f'launch {item}', '')) or said


AGENT_ENV = 'TRAMPO_AGENT'
STARTS = ('run', 'tick', 'monitor', 'release', 'review', 'pause', 'resume', 'recover', 'close-watch')
JUDGING = ('freeze', 'replay', 'judge', 'benchmark')
QUIET_VERBS = ('new', 'reviewed', 'not-reviewed', 'wait', 'handover', 'last')


def claiming(ws, who):
    out = []
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')) if who else []:
        try:
            cfg = spec(ws, f.stem)
            names = [f.stem, str(cfg['assignee'])]
        except Exception:
            cfg, raw = None, re.search(r'(?m)^assignee:\s*(.+?)\s*$', f.read_text(encoding='utf-8', errors='replace'))
            names = [f.stem, raw.group(1) if raw else '']
        if any(common.same(who, n) for n in names if n):
            out.append((f.stem, cfg))
    return out


def is_monitor(ws, who):
    found = claiming(ws, who)
    return len(found) == 1 and isinstance(found[0][1], dict) and found[0][1].get('kind') == 'monitor'


def not_the_monitor(ws, clone=False):
    # the permission mode decides nothing: a person may run in any
    import reader
    # the tick's own variable decides first: the runtime started with it, outside the clone
    named = os.environ.get(AGENT_ENV, '').strip()
    if named:
        return None if is_monitor(ws, named) else f'the agent {named}'
    if os.environ.get(WORKER_ENV) or os.environ.get(reader.ENV):
        return 'a worker'
    who = common.identity(ws) if clone else ''
    if not claiming(ws, who) or is_monitor(ws, who):
        return None
    return f'the agent {who}'


def launch_refusal(who, judging=False):
    if judging:
        return (f'freezing the held-out set, replaying it and judging a reviewer change spend a person\'s money and decide what the '
                f'reviewer becomes, so they are for a person, and this session is {who}')
    return (f'starting, stopping, pausing or scheduling an agent is for the agents monitor or a person, and this session is '
            f'{who}: leave it to them and say in your report what you would change')


def acting(ws):
    who = common.identity(ws)
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')) if who else []:
        try:
            cfg = spec(ws, f.stem)
        except (OSError, ValueError, SystemExit):
            continue
        if common.same(who, cfg['assignee']) or common.same(who, f.stem):
            return str(cfg['assignee'])
    return None


def not_ours(ws, assignee, item, at=AGENT_STATES):
    # read again at the write: a person's takeover holds from the moment they make it
    rows = slot_rows(ws, 'tracker', 'read', str(item)) if ITEM_ID.fullmatch(str(item)) else None
    if not rows:
        return f'{shown(item, 60)} could not be read again from the tracker, so nothing is written to it'
    held, state = str(rows[0].get('assignee') or ''), str(rows[0].get('state') or '')
    if not common.same(held, assignee):
        return f"{shown(item, 60)} is assigned to {shown(held or 'nobody', 60)} now, not to {assignee}, so nothing is written to it"
    if state not in at:
        return f'{shown(item, 60)} is at {shown(state, 40)}, where an agent writes nothing'
    return None


def written(ws, cfg, verb, item, *rest, at=AGENT_STATES):
    # the only way agent code writes to the tracker
    why = not_ours(ws, cfg['assignee'], item, at)
    if why:
        return None, why
    rows = slot_rows(ws, 'tracker', verb, str(item), *rest)
    return rows, None if rows is not None else 'the tracker refused it'


@contextlib.contextmanager
def alone(ws, name):
    # the kernel frees it however the tick ends, and Python hands the open file to no program it starts
    moved_once(ws)
    lock, older, why, how = mark(ws, name, 'ticking'), mark(ws, name, 'lock'), '', ''
    with contextlib.ExitStack() as stack:
        try:
            held = stack.enter_context(common.log_file(lock))
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield f'{name}: another tick of it is running'
            return
        except OSError as e:
            why, how = 'its lock file cannot be used', f'{lock}: {e.strerror}. It has to be a plain file it can write, on a disk with file locks.'
        if not why and older.is_dir():
            why = 'the lock folder of version 0.24.0 or earlier is there'
            how = f'look with `ps -A -ww -o args` that no agent-loop.sh or agent.py of {name} runs, then type `rmdir {shlex.quote(str(older))}`'
        cut = '' if why else lock.read_text(encoding='utf-8')
        with contextlib.suppress(Damaged):
            told_until(ws, name, 'no-lock', why and f'it does nothing, as {why}. "questions {name}" shows what to do.', time.time(), how)
            if cut and tell(ws, name, [f'cut:{cut}'], f'it had stopped: its tick of {cut} was killed, or the machine went down. This is its first tick since.',
                            time.time(), every=float('inf')):
                cut = ''
        if why:
            yield f'{name}: it does nothing, as {why}: {how}'
            return
        held.truncate(0)
        held.write((cut or stamp(time.time())).encode())
        try:
            yield ''
        finally:
            held.truncate(0)
            held.write(cut.encode())


# these start no worker, and a pause of everything must hide neither itself nor a bad release
WATCHERS = ('monitor', 'release')


def paused(ws, cfg):
    return mark(ws, cfg['name'], 'pause').exists() or cfg.get('kind') not in WATCHERS and bool(machine_pause())


def begin(ws, name, now, dry=False):
    # every tick opens here, whatever its kind: with a word beside the definition the tick must not act
    cfg = spec(ws, name)
    if not dry:
        moved_once(ws)
        mark(ws, name, 'beat', stamp(now))
    bad = []
    for suffix in STATE:
        try:
            load(ws, name, suffix)
        except Damaged as e:
            bad.append(str(e.code))
    told = mark(ws, name, 'damaged')
    if not bad:
        told.unlink(missing_ok=True)
        if paused(ws, cfg):
            return cfg, 'paused'
        if not dry:
            release_held(ws, name, now)
            tell_skipped(ws, name)
            opened = load(ws, name, 'opened')
            for unit in set(load(ws, name, 'sessions')) - set(opened):  # started by an earlier version
                record(ws, name, unit, recorded(ws, name, unit))
            if common.storage_of(ws) == 'git' and common.team_branch(ws) is None:
                common.ask_origin(ws)
                note = common.branch_note(ws) if common.team_branch(ws) is None else ''
                told_until(ws, name, 'team-branch', note and 'the team branch cannot be told on this machine, so no approver and no agreed setup counts '
                           'for this agent until a person types the line that says which it is', now, research=note)
        return cfg, None
    if not dry and not told.exists() and notify(ws, name, 'stopped, and acts on nothing until a person repairs or removes the '
                                                          'saved state it cannot read. Removing it forgets what it held.',
                                                ' '.join(bad)):
        mark(ws, name, 'damaged', stamp(now))
    return cfg, 'damaged'


def tell_skipped(ws, name):
    skipped, f = set(common.skipped_files(common.load_events(ws)[1])), kept(ws) / 'ledger-skipped'
    told = set(f.read_text(encoding='utf-8').splitlines()) if f.is_file() else set()
    if skipped - told and not notify(ws, name, 'a ledger file cannot be read and is skipped. Until a person mends it no runbook text is '
                                     'promoted and no merge yes counts. The health check names the file and what to do.', min(skipped - told)):
        skipped &= told
    if skipped != told:
        f.write_text('\n'.join(sorted(skipped)), encoding='utf-8')


def starts(ws, cfg):
    # one look a tick: a refusal that holds for the whole agent is met once
    if 'starts' not in cfg:
        try:
            cfg['starts'] = card_worker.Starts(ws, cfg)
        except card_worker.NoStart as e:
            cfg['starts'] = e
    if isinstance(cfg['starts'], Exception):
        raise cfg['starts']
    return cfg['starts']


NO_START = 'no-worker-start'
WORDINGS = 3
ANSWER_CODE = re.compile(r'(?i)(?:\berror:|\bhttp(?:/[\d.]+)?|\bstatus(?: code)?:?)\s+(\d{3})\b(?! bytes)')


def reason_told(ws, name, about, who, e, now):
    why, varies = str(e), getattr(e, 'varies', False)
    # words with a digit are the times and ids git puts into the same trouble, all but a server's answer code
    same = ' '.join([w for w in why.split() if not re.search(r'\d', w)] + ANSWER_CODE.findall(why)) if varies else why
    kind = f'{about}:{"git" if varies else "own"}-'
    key = kind + hashlib.sha256(same.encode()).hexdigest()[:12]
    # a reason in Trampo's own words stands alone, and git may word one trouble in a few ways by turns
    untold(ws, name, lambda k: k.rpartition(':')[0] == about and k != key and not (varies and k.startswith(kind)))
    if len({k for k in load(ws, name, 'told') if k.startswith(kind)} - {key}) >= WORDINGS:
        return
    fits = not internal(why) and len(f'{name}: {who}, as {why}.') <= NOTICE_CHARS
    told_until(ws, name, key, f'{who}, as {why}.' if fits else f'{who}, since what a worker needs could not be made ready. '
               f'"questions {name}" shows why and what a person does.', now, research=why)


def prepared(ws, cfg, unit, now, act):
    name, got, bad = cfg['name'], None, None
    try:
        got = act(starts(ws, cfg))
    except (Refused, OSError, ValueError) as e:
        bad = e
    stage = getattr(bad, 'stage', '')
    if stage:
        cfg['starts'] = bad
    over = card_worker.STAGES[:card_worker.STAGES.index(stage)] if stage else cfg['starts'].passed()
    untold(ws, name, lambda k: k.startswith(tuple(f'{NO_START}/{s}:' for s in over)))
    if bad is None:
        return got, ''
    reason_told(ws, name, f'{NO_START}/{stage}' if stage else f'{NO_START}:{unit}',
                f'{name} claims and starts nothing' if stage else f'{unit}: no worker starts on it', bad, now)
    return None, NotReady(shown(str(bad), NOTICE_CHARS))


LEFT_RUNNING = 'left-running'


def at_work(ws, unit, name=None):
    # beside a session of its own that only waits, `name` starts as before, unless the item had left it
    stayed = name and f'{LEFT_RUNNING}:{unit}' not in load(ws, name, 'told')
    for b in common.bindings() if runtime.of(worker_config(ws)) == 'claude' else ():  # else it would be held for ever
        if not b.get('agent') or b.get('item') != unit or os.path.realpath(str(b['workspace'])) != os.path.realpath(ws):
            continue
        own = stayed and b['agent'] == name
        rows, unread = listed(ws)
        if rows is None and own:
            continue
        if rows is None:
            return f'the session list cannot be read ({unread}), so its earlier worker may still run in {b["worktree"]}: a person makes `claude agents --json --all` work'
        try:
            session = recorded(ws, b['agent'], unit)
            was = load(ws, b['agent'], 'sessions').get(unit) or {}
        except Damaged as e:
            return f'the state of {b["agent"]} cannot be read, so its worker may still run in {b["worktree"]}: {e.code}'
        for r in rows if runtime.is_id(session) else ():
            if runtime.named(r, session) and (
                    runtime.lives(runtime.pin(r), was) is not False if r['state'] == 'working' else not own and (r['who'] == 'person' or r['state'] in runtime.RUNNING)):
                return (f'the worker of {b["agent"]} still runs in its checkout {b["worktree"]}, and two would lose each other\'s work: a person ends it with '
                        f'`claude stop {runtime.short(session, r)}`, or closes it when it is open in a window')
    return ''


def alone_in(ws, cfg, unit):
    why = at_work(ws, unit, cfg['name'])
    if why:
        raise Refused(why)


def start_env(ws, cfg, unit, ports, now, **resume):
    if cfg.get('kind') != 'card':
        return {}, ''
    line, why = prepared(ws, cfg, unit, now, lambda s: s.line(unit, kept(ws) / 'workers', ports, **resume))
    if line:  # only here, since the look before the claim can pass and this fail
        untold(ws, cfg['name'], lambda k: k.rpartition(':')[0] == f'{NO_START}:{unit}')
    return {'TRAMPO_START': line}, why


PAUSED_SINCE = 'a pause was set since this tick began'


def start(ws, cfg, pool, unit, now, lane=None, brief=None):
    unproven = credentials_unproven(ws)
    if unproven:
        return False, shown('; '.join(unproven), NOTICE_CHARS)
    if old_python(launch_env(ws, cfg['name'], brief is not None), ws):
        return False, NO_PYTHON
    why = place(ws, cfg, unit, lane)
    if why:
        return False, why
    ports = claims.ports(ws, unit, f"agent {cfg['name']}") if brief is None and claims.port_range(worker_config(ws)) else ()
    if ports is None:
        return False, 'no block of ports under run: ports is free and shared for its worker yet'
    # the last look at the session list is that of `restart_held`, so this one comes before it
    why = cfg.get('kind') == 'card' and prepared(ws, cfg, unit, now, lambda s: alone_in(ws, cfg, unit))[1] or restart_held(ws, cfg, unit, now)
    if why:
        return False, why
    extra, why = start_env(ws, cfg, unit, ports, now) if brief is None else ({}, '')
    if not why and extra and paused(ws, cfg):
        why = NotReady(PAUSED_SINCE)
    if why:
        return False, why
    # on disk before the launch: a tick killed after it must not start the unit again
    mark(ws, cfg['name'], 'pool', json.dumps({**load(ws, cfg['name'], 'pool'), unit: stamp(now)}))
    ok, said = launch(ws, cfg, unit, ports, brief, extra, now=now)
    if ok:
        pool[unit] = stamp(now)
        spawned(ws, cfg, unit, said, now)
        # what was told of its earlier worker is over: the same of this one is news
        untold(ws, cfg['name'], lambda k: k in {f'{about}:{unit}' for about in ('unshared', 'unreadable', 'reassigned', LEFT_RUNNING, 'still-running')})
    elif cfg.get('kind') == 'card' and not said.startswith('the launch program ran past its limit'):
        kept_unlaunched(ws, cfg['name'], lambda *_: False, {unit: forget_output(ws, cfg['name'], 'launch', unit) or shown(said, NOTICE_CHARS)})
    return ok, said


def kept_unlaunched(ws, name, over, failed=()):
    before = load(ws, name, UNLAUNCHED)
    after = {**{u: said for u, said in before.items() if not over(u, said)}, **dict(failed)}
    if after != before:
        mark(ws, name, UNLAUNCHED, json.dumps(after))
        untold(ws, name, lambda k: k.startswith(f'{UNLAUNCHED}:') and k.partition(':')[2] not in after)
    return after


def tell_unlaunched(ws, name, left_us, now):
    # what the program printed is the team's own text or a stranger's, so no notice holds it
    failed = kept_unlaunched(ws, name, lambda u, _: left_us(u))
    trust = sorted(u for u, said in failed.items() if NOT_TRUSTED in said)
    if not trust:
        untold(ws, name, lambda k: k == UNTRUSTED)
    else:
        tree = bound_tree(ws, trust[0])
        shared = Path(tree and common.git(tree, 'rev-parse', '--path-format=absolute', '--git-common-dir')[1] or 'the clone')
        tell(ws, name, [UNTRUSTED], 'its launch program starts no worker: the runtime does not trust a folder. With the timer\'s account on its machine, a person '
             'starts the runtime once in the code repository\'s clone and once in the workspace, and accepts its question.',
             now, every=float('inf'), research=f'{shared.parent if shared.name == ".git" else shared} and {Path(ws).resolve()}')
    told = load(ws, name, 'told')
    new = [u for u in sorted(failed) if u not in trust and f'{UNLAUNCHED}:{u}' not in told]
    if new:
        more = f' and {len(new) - 5} more' if len(new) > 5 else ''
        tell(ws, name, [f'{UNLAUNCHED}:{u}' for u in new], f'its launch program started no worker for {", ".join(shown(u, 40) for u in new[:5])}{more}. '
             f'They stay claimed, and each tick tries again. "questions {name}" shows what the program said.', now, every=float('inf'))


SESSION_ID = re.compile(r'[A-Za-z0-9][\w.-]{0,127}')
FULL_ID = re.compile(r'(?<![\w/.-])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![\w/-]|\.\w)')
SHORT_ID = re.compile(r'(?<![\w/.-])[0-9a-f]{8,}(?![\w/-]|\.\w)')


def resume_failed(ws, name, unit):
    # the new worker's start forgets what the last launch said
    said = forget_output(ws, name, 'launch', unit)
    if said:
        hold_output(ws, name, 'resume', unit, said)


def printed_session(lines):
    text = '\n'.join(lines)
    for pattern in (FULL_ID, SHORT_ID):
        found = pattern.findall(text)
        if found:
            return found[-1]
    return lines[-1] if lines and SESSION_ID.fullmatch(lines[-1]) else None


def listed(ws):
    return runtime.sessions(runtime.of(worker_config(ws)))


def recorded(ws, name, unit):
    # still known after the unit's place and its claim are gone
    opened = load(ws, name, 'opened')
    return opened[unit] if unit in opened else (load(ws, name, 'sessions').get(unit) or {}).get('session') or ''


def known(ws, session, rows=None):
    # any word a launch program printed can stand here, a login too: an id is what the runtime lists or has a transcript of
    ids = set(common.pinned_sessions(session)) if session else set()
    if session and not ids:
        ids = {r['session'] for r in runtime.hits(listed(ws)[0] if rows is None else rows, session)}
    return ids.pop() if len(ids) == 1 else None


def record(ws, name, unit, session, rows=None):
    # the one writer of a unit's session. The claim is shared, so it names only what `known` lets out
    out = known(ws, session, rows)
    session = session if runtime.is_id(session) else None
    claims.update(ws, 'worker', f'item:{unit}', unit, session=session and out)
    mark(ws, name, 'opened', json.dumps({**load(ws, name, 'opened'), unit: session or ''}))
    return out


class Held(str):
    # the note of an act held back, which the next tick tries again
    pass


class NotReady(Held):
    # nothing was launched, so it counts neither as a death nor as a resume
    pass


def let_go_line(ws, name, unit):
    return shlex.join(['python3', '-B', str(Path(__file__).resolve()), '--ws', str(Path(ws).resolve()), 'let-go', name, unit])


def left(ws, name, unit, act, why, now, research='', command='', start=''):
    ends = 'Close that session and the agent goes on.' if why == runtime.OPEN else (
        'The id that would stop it may be that of the worker that goes on, so no command is given.' if command is None else
        'If that worker is over, the command in the research line settles it.')
    unsure = act == 'resumed' and why in (NO_ID, NO_PROOF)
    text = f'{unit}: {UNSURE}. Check the session list. If it is gone, run the let-go command that `questions {name}` shows.' if unsure else (
        f'{unit}: {why}, so its worker was not {act}. {ends}')
    command = '' if why == runtime.OPEN or command is None else f'`{command or let_go_line(ws, name, unit)}` '
    tell(ws, name, [f'left:{act}:{unit}{start}'], text, now, every=float('inf') if start else DAY,
         research=f'{command}(session: {research or "unknown"}{f"; {why}" * unsure})')
    return Held(text)


def judged(ws, name, unit):
    (rows, unread), session = listed(ws), recorded(ws, name, unit)
    answer, why = runtime.may_act(rows, session)
    # with no id to look for, a list with no person's row still proves that no person has it open
    if rows is not None and not runtime.is_id(session) and all(r['who'] == 'agent' for r in rows):
        answer = 'yes'
    return answer, why, runtime.find(rows, session), unread or session


def held_back(ws, name, unit, act, now, state=None):
    # `state` is the one that called for the act: a worker that went on since is left alone
    answer, why, row, research = judged(ws, name, unit)
    if answer != 'yes':
        return left(ws, name, unit, act, why, now, research)
    return Held(f'{unit}: its worker went on meanwhile, so it was not {act}.') if state and (row or {}).get('state') != state else None


def begun_units(ws, name):
    return {str(u) for suffix in ('opened', 'sessions', 'pool', 'retry') for u in load(ws, name, suffix)}


def begun(ws, name, unit):
    return unit in begun_units(ws, name)


def restart_held(ws, cfg, unit, now):
    # never under a runtime with no session list, where none would ever start
    known = runtime.of(worker_config(ws)) == 'claude' and begun(ws, cfg['name'], unit)
    return held_back(ws, cfg['name'], unit, 'replaced', now) if known else None


def prune(ws, name, over):
    opened = load(ws, name, 'opened')
    if any(map(over, opened)):
        mark(ws, name, 'opened', json.dumps({u: s for u, s in opened.items() if not over(u)}))


def spawned(ws, cfg, unit, said, now):
    session = printed_session(cfg.get('tail') or [said])
    name = cfg['name']
    rows = session and listed(ws)[0] or []
    row = runtime.find(rows, session)
    session = row['session'] if row else session
    out = record(ws, name, unit, session, rows)
    kept_unlaunched(ws, name, lambda u, said: u == unit or NOT_TRUSTED in said)
    mark(ws, name, 'sessions', json.dumps({**load(ws, name, 'sessions'), unit: {'session': session, 'at': stamp(now), **runtime.pin(row)}}))
    diary(ws, name, cfg['kind'], now, 'spawn', refs=[unit], **({'worker': out} if out else {'note': 'session unknown'}))


PRICED = ('input', 'output', 'cache_read', 'cache_write', 'cache_write_1h')


def cost_of(ws, models):
    # None when a model has no price line: nothing is priced by guess
    prices = approval.approved_config(ws).get('prices')
    total = 0
    for model, tokens in models.items():
        try:
            figures = [float(x) for x in str(prices[model]).split()] if isinstance(prices, dict) else []
        except (KeyError, ValueError):
            return None
        if len(figures) == len(PRICED) - 1:
            figures.append(figures[3])
        if len(figures) != len(PRICED):
            return None
        p = dict(zip(PRICED, figures))
        total += (sum(tokens[k] * p[k] for k in PRICED[:3]) + (tokens['cache_write'] - tokens['cache_write_1h']) * p['cache_write']
                  + tokens['cache_write_1h'] * p['cache_write_1h']) / 1e6
    return round(total, 4) if models else None


def measured(ws, name, kind, unit, now, launched=None, **more):
    held = load(ws, name, 'sessions')
    rec = held.pop(unit, None)
    if rec is None and launched is None:
        return None
    mark(ws, name, 'sessions', json.dumps(held))
    session = (rec or {}).get('session')
    pins = common.pinned_sessions(session)
    text = common.pinned_transcript(session) if session else None
    got = common.transcript_numbers(text) if text else None
    if len(pins) > 1:
        usage = {'session': session, 'transcript': 'ambiguous'}
    elif got:
        total = {k: sum(m[k] for m in got['models'].values()) for k in ('input', 'output', 'cache_read', 'cache_write')}
        session = pins[0]
        usage = {'session': session, **total, 'minutes': max(0, round((got['last'] - got['first']) / 60))}
        cost = cost_of(ws, got['models'])
        usage.update({'cost': cost} if cost is not None else {})
    else:
        since = when((rec or {}).get('at') or launched)
        usage = {'session': known(ws, session), 'transcript': 'not found', 'minutes': max(0, round((now - since) / 60))}
    return diary(ws, name, kind, now, 'usage', refs=[unit], usage={**more, **usage})


def quiet_for(rec, now):
    text = common.pinned_transcript((rec or {}).get('session')) if (rec or {}).get('session') else None
    got = common.transcript_numbers(text) if text else None
    return max(0, now - got['last']) if got else None


def settle(ws, name, cfg, pool, now):
    return [f for unit in sorted(set(load(ws, name, 'sessions')) - set(pool)) for f in [measured(ws, name, cfg['kind'], unit, now)] if f]


def bound_tree(ws, unit):
    here = os.path.realpath(ws)
    trees = [Path(str(b.get('worktree'))) for b in common.bindings() if os.path.realpath(str(b.get('workspace'))) == here and b.get('item') == unit]
    return next((t for t in reversed(trees) if t.is_dir()), None)


def unshared(tree):
    # None when git cannot say, which is not zero
    ok, out = common.git(tree, 'rev-list', '--count', '@{u}..HEAD')
    if not ok:
        ok, out = common.git(tree, 'rev-list', '--count', 'HEAD', '--not', '--remotes')
    return int(out) if ok and out.isdigit() else None


def held_rows(blockers):
    return {k.partition(':')[2] for k, b in blockers.items() if k.startswith(('unshared:', 'unread:')) and not b['cleared']}


def others_worker(ws, name, item):
    # the stop program knows only the item, and a stop that waited no longer keeps others off it
    why = collides(ws, item, agent=name, stopping=True)
    if why:
        return why
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')):
        try:
            if f.stem != name and (begun(ws, f.stem, item) or item in held_rows(load(ws, f.stem, 'blockers'))):
                return f'the agent {f.stem} started a worker on it too'
        except Damaged:
            return f'the state of the agent {f.stem} cannot be read'
    for f in sorted((Path(ws) / 'sessions').glob('*/run-ledger.md')):
        try:
            if item in Run(ws, f.parent.name).phases():
                return f'the run {f.parent.name} worked on it too'
        except Refused:
            continue
    return None


def let_go(ws, name, cfg, units, now, skip=(), released=(), left_us=()):
    # commits its upstream lacks are never removed, and a binding that went away proves nothing about them
    held, day, wrote, notes = load(ws, name, 'blockers'), stamp(now)[:10], [], []
    before = json.dumps(held, sort_keys=True)
    log = lambda ev, **fields: wrote.append(diary(ws, name, cfg['kind'], now, ev, **fields))
    # a held unit is seen again only through its open row: an ended unit reaches here once
    open_rows = held_rows(held)
    unread = [f for f in common.unread_bindings() if common.BINDING_NAME.fullmatch(f.name)]
    retry, pool, launched = (load(ws, name, suffix) for suffix in ('retry', 'pool', 'launched'))
    again = {u for u, act in retry.items() if act == 'stop' and u not in pool}
    late = open_rows | again | set(released)
    for unit in sorted((set(units) | late) - set(skip)):
        tree = bound_tree(ws, unit)
        if not tree and unit not in released and unread:
            # the binding that cannot be read may be this unit's own record of where its unshared commits are
            records.block(held, f'unread:{unit}', 'direction', day, log,
                          missing=f'{unit}: a dispatch binding on this machine cannot be read, so whether its worker left '
                                  'commits unshared cannot be told', items=unit, owner='a person',
                          resume='the binding is removed or reads again')
            tell(ws, name, [f'unread-binding:{f.name}' for f in unread],
                 'Finished workers with no readable binding are not stopped while a dispatch binding on this machine '
                 'cannot be read: a dispatch names the file. A person shares or drops any commits in that binding\'s '
                 'worktree, removes the file, then lets each held worker go with the agent\'s let-go command, which the '
                 'research line gives.', now, every=float('inf'),
                 research='\n'.join([*map(str, unread), f'agent.py --ws <workspace> let-go {name} <item>']))
            continue
        if not tree and unit not in released and unit in open_rows:
            continue
        records.clear(held, f'unread:{unit}', day, log)
        n = unshared(tree) if tree else 0
        key = f'unshared:{unit}'
        if n is None:
            records.block(held, key, 'direction', day, log, missing=f'{unit}: git cannot read the checkout of its ended worker', items=unit,
                          owner='a person', resume='its checkout reads again or is removed')
            tell_unreadable(ws, name, unit, tree, 'its worker ended', now)
            continue
        untold(ws, name, lambda k: k == f'unreadable:{unit}')
        # its next worker goes on in the same checkout once the answer is there
        if n and unit not in left_us and load(ws, name, 'waits').get(unit) not in (None, f'failed:{unit}'):
            continue
        if n:
            said = f'{unit} has {plural(n, "commit")} its upstream does not hold, left by its worker'
            records.block(held, key, 'direction', day, log, missing=said, items=unit, owner='a person',
                          resume='its commits are shared or dropped')
            if tell(ws, name, [key], f'{unit}: its worker ended with {plural(n, "commit")} not shared, so it is left in place. '
                    'A person shares or drops them.', now, every=float('inf')):
                notes.append(f'{unit}: kept, {plural(n, "commit")} not shared')
            continue
        records.clear(held, key, day, log)
        retry.pop(unit, None)
        if not cfg.get('stop'):
            continue
        unproven = None if unit in launched or unit in late else 'no record says that this agent launched it'
        why = None if unproven else held_back(ws, name, unit, 'stopped', now)
        if why:
            notes.append(why)
            retry[unit] = 'stop'
            continue
        other = None if unproven or unit in launched else others_worker(ws, name, unit)
        unproven = unproven or other and 'another agent or a run may have a worker on it'
        ok, said = (False, unproven) if unproven else program(ws, cfg, 'stop', unit)
        if ok:
            notes.append(f'{unit}: its worker ended and was stopped')
        else:
            tell(ws, name, [f'unstopped:{unit}'], f'{unit}: its worker ended and was not stopped ({shown(said, 120)}). It may still be '
                 'running: stop it by hand.', now, every=float('inf'), research=other or '')
    mark(ws, name, 'retry', json.dumps({u: act for u, act in retry.items() if act == 'stop'}))
    if json.dumps(held, sort_keys=True) != before:
        mark(ws, name, 'blockers', json.dumps(held))
        wrote += records.write(ws, name, {'blockers.md': records.blockers(held, name)})
    return wrote, notes


def tell_unreadable(ws, name, item, tree, how, now):
    tell(ws, name, [f'unreadable:{item}'], f'{item}: {how}, and git cannot read its checkout, so nobody can tell whether all its commits are shared. '
         'A person repairs the checkout, or removes its folder when nothing in it is needed.', now, every=float('inf'), research=f'the checkout: {tree}')


def let_bindings_go(ws, name, left_us, now):
    # the binding is the only record of where an item's unshared commits are
    ours = lambda: [b for b in common.bindings() if os.path.realpath(str(b['workspace'])) == os.path.realpath(ws)]
    # a wait keeps no item busy that left the agent or is done: nothing else ends that wait
    busy, notes = {u for suffix in ('pool', 'launched', 'retry') for u in load(ws, name, suffix)}, []
    for b in [b for b in ours() if b.get('agent') == name]:
        item, tree = str(b.get('item')), Path(str(b.get('worktree')))
        if item in busy or not left_us(item):
            continue
        n, why = unshared(tree) if tree.is_dir() else 0, at_work(ws, item)
        if why:
            # one tick on, so that a worker that only needs a moment to end is not told of
            if not once(ws, name, f'{LEFT_RUNNING}:{item}', now) and f'reassigned:{item}' not in load(ws, name, 'told') and listed(ws)[0] is not None:
                tell(ws, name, [f'still-running:{item}'], f'{item}: it left this agent, and its worker still runs. Its checkout holds '
                     f'{"commits git cannot count" if n is None else plural(n, "commit") + " not shared"}. A person ends that worker: "questions {name}" shows how.',
                     now, every=float('inf'), research=why)
            continue
        if n is None:
            tell_unreadable(ws, name, item, tree, 'it left this agent', now)
        else:
            untold(ws, name, lambda k: k == f'unreadable:{item}')
        if n:
            tell(ws, name, [f'unshared:{item}'], f'{item}: it left this agent, and its checkout holds {plural(n, "commit")} not shared. It is left in place. '
                 'A person shares or drops them.', now, every=float('inf'), research=str(tree))
        elif n == 0:
            unbind(ws, None, item, agent=name)
            notes.append(f'{item}: it left this agent and its checkout holds no commit that is not shared, so another worker may take it')
    if not common.unread_bindings():
        bound = {str(b.get('item')) for b in ours()}
        untold(ws, name, lambda k: k.startswith(('unshared:', 'unreadable:')) and k.partition(':')[2] not in bound)
    return notes


def let_go_held(ws, name, item, now):
    # a worker whose session cannot be told is forgotten, never stopped, so the item's next one can start
    held, cfg = load(ws, name, 'blockers'), spec(ws, name)
    answer, why, _, _ = judged(ws, name, item)
    if answer == 'no':
        return f'{item}: {why}: close it first'
    parked = load(ws, name, 'waits').get(item) == f'failed:{item}'
    at, told = load(ws, name, 'pool').get(item), load(ws, name, 'told')
    (outcome, detail), late = (recovery_plan(ws, name) or {}).get(item, ('', '')), over_key(item, at) in told
    if late and outcome == 'two':
        return f'{item}: two workers of it may still run: {detail} first'
    rows, session = listed(ws)[0], recorded(ws, name, item)
    running = rows is None or any(runtime.named(r, session) and (r['process'] or r['state'] in runtime.RUNNING) for r in rows)
    if late and running and outcome not in ('dead', 'finished') and runtime.is_id(session) and runtime.of(worker_config(ws)) == 'claude':
        return (f'{item}: nobody can tell that its worker has ended, so it is not let go. Look for it in `claude agents --json --all`, '
                f'and type `claude stop {runtime.short(session)}` first')
    unproven = late or f'left:resumed:{item}:{at}' in told and outcome in ('unproven', 'unknown')
    unsure = (answer == 'unsure' or parked or unproven) and begun(ws, name, item)
    kept_back = any(k in held and not held[k]['cleared'] for k in (f'unread:{item}', f'unshared:{item}'))
    if not unsure and not kept_back:
        return f'there is no hold on {shown(item, 60)} to let go'
    tree = bound_tree(ws, item)
    n = unshared(tree) if tree else 0
    if n:
        return f'{item}: its checkout still holds {plural(n, "commit")} its upstream does not: share or drop them first'
    if n is None:
        return f'{item}: git cannot say what its checkout holds, so it is not let go'
    if unsure:
        cfg['stop'] = None
    wrote, notes = let_go(ws, name, cfg, [], now, released=(item,)) if kept_back else ([], [])
    if unsure:
        measured(ws, name, cfg['kind'], item, now)
        for suffix in ('opened', 'pool', 'launched', 'retry', *['waits'] * parked):
            mark(ws, name, suffix, json.dumps({u: v for u, v in load(ws, name, suffix).items() if u != item}))
        claims.release(ws, item=item, kinds=('worker',))
        notes.append(f'{item}: its earlier worker is let go and was not stopped: if it still runs, stop it by hand')
    return None, notes


def plural(n, noun):
    return f"{n} {noun}{'s' * (n != 1)}"


def pool_sizes(ws):
    cfg = worker_config(ws)
    size, items = cfg.get('pool'), cfg.get('items')
    if not (isinstance(size, int) and size > 0):
        return None, None
    return size, items if isinstance(items, int) and 0 <= items <= size else size


def places(ws):
    return Counter(str(r.get('key')).partition(':')[0] for _, r in claims.shared(ws) if r.get('kind') == 'worker')


def items_room(ws):
    size, items = pool_sizes(ws)
    return size is None or places(ws)['item'] < items


def room(ws, cfg, pool):
    size = pool_sizes(ws)[0]
    return int(cfg['cap']) - len(pool) if size is None else size - sum(places(ws).values())


def place(ws, cfg, unit, lane):
    # the other lanes take numbered places, so two copies never fill one
    size = pool_sizes(ws)[0]
    if size is None or lane is None:
        return None
    key = f'item:{unit}'
    if lane != 'item':
        taken = {str(r.get('key')) for _, r in claims.shared(ws) if r.get('kind') == 'worker'}
        key = next((f'{lane}:{n}' for n in range(1, size + 1) if f'{lane}:{n}' not in taken), None)
        if key is None:
            return 'no place in the worker pool is free'
    over = claims.take(ws, 'worker', key, unit, f"agent {cfg['name']}")
    if over is None:
        return None
    return 'its place in the worker pool is not shared yet' if over.get('unshared') else \
        f'its place in the worker pool is held by {claims.who(over)}'


UNPROVEN, OLD_PYTHON = 'credentials-unproven', 'old-python'
NO_PYTHON = "its workers' hooks find no Python 3.12 or later"


def python_or_told(ws, name, now, read=False):
    old = old_python(launch_env(ws, name, read), ws)
    told_until(ws, name, OLD_PYTHON, old and f'{name} claims and starts nothing until its workers\' hooks find Python 3.12 or later', now,
               research=old or '')
    return NO_PYTHON if old else ''


def proven_or_told(ws, name, now, read=False):
    unproven = credentials_unproven(ws)
    told_until(ws, name, UNPROVEN, unproven and f'{name} claims and starts nothing until the worker credentials are proven, as '
               f'{len(unproven)} credential check{"s" * (len(unproven) != 1)} failed', now, research='; '.join(unproven))
    old = python_or_told(ws, name, now, read)
    return 'the worker credentials are not proven' if unproven else old or limited_until(ws, name, now)


def limited_until(ws, name, now):
    pool = load(ws, name, 'pool')
    plan = recovery_plan(ws, name, now) if pool else {}
    if plan is None:  # a known limit holds without the list too
        plan = {u: ('limited', halted) for u in pool for halted in [common.limit_stop(recorded(ws, name, u))] if halted and now < halted[1]}
    resets = [detail[1] for u, (outcome, detail) in plan.items() if outcome == 'limited' and not heard(ws, name, [u], now)]
    return Held(f'a usage limit stopped a worker of this agent and resets at {stamp(max(resets))}') if resets else ''


def told_until(ws, name, key, text, now, research=''):
    if text:
        tell(ws, name, [key], text, now, every=float('inf'), research=research)
    else:
        untold(ws, name, lambda k: k == key)


def untold(ws, name, over):
    told = load(ws, name, 'told')
    if any(map(over, told)):
        mark(ws, name, 'told', json.dumps({k: at for k, at in told.items() if not over(k)}))


UNANSWERED = 'findings-unanswered'


def answered(ws, slot, verb, *args, form=FINDING_ID):
    # the arguments come from another system, so each must match `form`
    prog = Path(ws) / 'slots' / slot
    if not prog.is_file():
        return None, 'it is not filled in'
    if not all(form.fullmatch(str(a)) for a in args):
        return None, f'{verb} was given an id that is not a plain name, so it was not called'
    try:
        r = subprocess.run([str(prog), verb, *args], cwd=ws, capture_output=True, text=True, errors='replace', timeout=60,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f'it did not answer ({type(e).__name__})'
    if r.returncode == NOT_FILLED:
        return None, f'it has no {verb}'
    if r.returncode:
        return None, f'it failed with exit {r.returncode}'
    return r.stdout, ''


def findings_answer(ws, now, verb, *args, unranked=None, aside=None):
    # the agents' one way to read the findings slot, so every row is checked as data
    text, why = answered(ws, 'findings', verb, *args)
    if text is None:
        # a slot that has no sources is one the team has not filled in, as the stub answers
        return None, 'it is not filled in' if why == 'it has no sources' else why, ''
    rows, why = finding_rows(verb, text, now, severity.table(ws), set() if unranked is None else unranked, aside)
    return (rows, '', text) if why is None else (None, why, '')


def findings_sources(ws, now):
    rows, why, _ = findings_answer(ws, now, 'sources')
    return (rows, '') if rows else (None, why or 'it names no source it reads')


def findings_probe(ws, name, now):
    # an agent that reads findings calls this before it starts any work
    rows, why = findings_sources(ws, now)
    # the verdict comes first, so the notice's length cap never cuts it
    told_until(ws, name, UNANSWERED, why and f'{NOT_A_PASS}: {name} reads no finding, as the findings slot did not answer its '
               f'sources: {why}', now)
    return rows, why


def words(ws, name, unit):
    # the one folder only that unit's worker may write, so a word here is that worker's, whatever it says
    return Path(ws) / 'sessions' / unit / 'agent-words' / name


def say(ws, name, verb, unit, **fields):
    # the next tick that is neither paused nor damaged applies it and decides what follows
    d = words(ws, name, unit)
    d.mkdir(parents=True, exist_ok=True)
    f = d / f'{time.time_ns()}-{os.getpid()}'
    f.write_text(json.dumps({'verb': verb, **fields}), encoding='utf-8')
    f.rename(f.with_suffix('.json'))


def inbox(ws, name, unit):
    # a worker can write each part of this path, so none is opened through a link
    return walked(Path(ws) / 'sessions', (unit, 'agent-words', name))


def heard(ws, name, units, now):
    # the caller removes a word with `forget` only once it has applied it and saved its state
    return [(unit, entry, said) for unit in units if ITEM_ID.fullmatch(str(unit)) for entry, said in unit_words(ws, name, unit, now)]


def unit_words(ws, name, unit, now):
    try:
        fd = inbox(ws, name, unit)
    except FileNotFoundError:
        return []
    except OSError as e:
        tell(ws, name, [f'words:{name}:{unit}'], f'took no word from the worker on {unit}: its word folder is a link or not a folder '
             f'({e.strerror}). A worker could have put it there: a person removes it.', now, every=float('inf'),
             research=f'sessions/{unit}/agent-words/{name}')
        return []
    taken = []
    try:
        for entry in sorted(e for e in os.listdir(fd) if e.endswith('.json')):
            raw, why = read_held(fd, entry, WORD_MAX)
            if why:
                tell(ws, name, [f'word:{name}:{unit}:{entry}'], f'left a word from the worker on {unit} unread, as it {why}. A worker could have put it there: a person removes it.', now,
                     every=float('inf'), research=f'{shown(entry, 60)} in sessions/{unit}/agent-words/{name}')
                continue
            try:
                said = json.loads(raw)
            except ValueError:
                said = {}
            taken.append((entry, said if isinstance(said, dict) else {}))
    finally:
        os.close(fd)
    return taken


def forget(ws, name, unit, entry):
    try:
        fd = inbox(ws, name, unit)
    except OSError:
        return
    try:
        os.unlink(entry, dir_fd=fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def once(ws, name, key, now):
    told = load(ws, name, 'told')
    if key in told:
        return False
    mark(ws, name, 'told', json.dumps({**told, key: now}))
    return True


def not_an_approver(ws, name, row, units, now):
    return [f"{u}: {shown(row.get('by'), 60)} replied to {row.get('key')} and is not an approver, so the wait stays"
            for u in units if once(ws, name, f"outsider:{row.get('id')}:{u}", now)]


def tell(ws, name, keys, text, now, every=DAY, research='', urgent=False):
    # True when sent, and also when held for people hours
    told = load(ws, name, 'told')
    if all(k in told and now - told[k] < every for k in keys) or not notify(ws, name, text, research, urgent, now):
        return False
    mark(ws, name, 'told', json.dumps({**told, **dict.fromkeys(keys, now)}))
    return True


def unranked(ws, name, labels, now):
    for label in sorted(labels):
        tell(ws, name, [f'unranked:{shown(label, 40)}'], severity.unmapped(label), now, every=float('inf'))


def question(ws, name, subject, text, research='', now=None):
    # None when nobody was asked, so there is no answer to wait for
    text = f'{name}: {text}'
    why = unfit(text, asking=True)
    if why:
        tell(ws, name, [f'unasked:{subject}'], f'{NOT_A_PASS}: a question was not asked, as {why}', now or time.time())
        return None
    asked = mark(ws, name, 'question', text)
    rows = slot_rows(ws, 'ask', 'ask', str(subject), str(asked))
    key = str(rows[0].get('key') or '')[:200] if rows else ''
    if key:
        mark(ws, name, 'research', json.dumps({**load(ws, name, 'research'), key: {'subject': str(subject), 'research': research}}))
    return key or None


def open_questions(ws, name):
    said = {str(e.get('key')) for e in replies(ws)
            if any(common.same(str(e.get('by') or ''), a) for a in common.listed(approval.approved_config(ws), 'approvers'))}
    return [(k, q['subject'], q['research']) for k, q in load(ws, name, 'research').items() if k not in said]


def replies(ws):
    # a poll prints only what the records lack, so one another agent's poll fetched is read from the records
    slot_rows(ws, 'ask', 'poll')
    try:
        return [e for events in approval.bridge_events(ws) for e in events if e.get('ev') == 'answer']
    except (OSError, ValueError):
        return []


def item_rows(ws, verb, word):
    # a read only: an agent writes to an item through `written`
    if verb not in ('search', 'read'):
        raise ValueError(f'item_rows reads, and {verb} is not a read')
    text, why = answered(ws, 'tracker', verb, word)
    if text is None:
        return None, '' if why in ('it is not filled in', f'it has no {verb}') else why
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        rows += [row] if isinstance(row, dict) and ITEM_ID.fullmatch(str(row.get('id'))) else []
    return rows, ''


def items_agent(ws):
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')):
        try:
            cfg = spec(ws, f.stem)
        except (OSError, ValueError, SystemExit):
            continue
        if cfg.get('kind') == 'card':
            return str(cfg['assignee'])
    return None


def masked(text):
    def mask(piece):
        for pattern, word in MASKS:
            piece = pattern.sub(lambda m: (m.group(0)[0] if m.group(0)[0] in ' ([`"\'' else '') + word, piece)
        return piece
    parts = re.split(f'({URL.pattern})', str(text), flags=re.I)
    return ''.join(p if i % 2 else mask(p) for i, p in enumerate(parts))


def hold(ws, name, text, research=''):
    held = load(ws, name, 'held')
    seq = max((int(k) for k in held), default=0) + 1
    mark(ws, name, 'held', json.dumps({**held, f'{seq:08d}': {'text': shown(text, RECORD_CHARS), 'research': shown(research, RECORD_CHARS)}}))


def release_held(ws, name, now):
    # one try an hour: a slot can post and then fail, and a person needs time to read one lot
    held, told = load(ws, name, 'held'), load(ws, name, 'told')
    if not held or not hours.open_now(ws, 'people_hours', now):
        return
    last = told.get('held-sent')
    if isinstance(last, (int, float)) and 0 <= now - last < 3600:
        return
    mark(ws, name, 'told', json.dumps({**told, 'held-sent': now}))
    lot = dict(list(held.items())[:NOTICES_KEPT])
    left = f' and {len(held) - len(lot)} still held' if len(held) > len(lot) else ''
    heads = '; '.join(shown(h['text'], 80) for h in lot.values())
    went = post(ws, name, f'{name}: {len(lot)} held outside people hours{left}, "questions {name}" shows each: {heads}')
    if went or not (Path(ws) / 'slots' / 'ask').is_file():
        for h in lot.values():
            keep_notice(ws, name, h['text'], h['research'])
        mark(ws, name, 'held', json.dumps({k: h for k, h in load(ws, name, 'held').items() if k not in lot}))


def keep_notice(ws, name, text, research):
    full, held = shown(f'{name}: {text}', RECORD_CHARS), load(ws, name, 'notices')
    seq = max((int(k) for k in held), default=0) + 1
    kept = dict(list(held.items())[-(NOTICES_KEPT - 1):])
    mark(ws, name, 'notices', json.dumps({**kept, f'{seq:08d}': {'text': full, 'research': shown(research, RECORD_CHARS)}}))
    return full


def notify(ws, name, text, research='', urgent=False, now=None):
    # a notice reaches more people than its item: no body, comment, reply or payload goes in
    if not urgent and not hours.open_now(ws, 'people_hours', now):
        hold(ws, name, text, research)
        return True
    return post(ws, name, keep_notice(ws, name, text, research))


def post(ws, name, text):
    note = mark(ws, name, 'note', shown(masked(text), NOTICE_CHARS) + '\n')
    return slot_rows(ws, 'ask', 'notify', str(note)) is not None


def shaped(question, risk, flagged, options, recommended, why):
    lines = [question, f'Risk: {risk}', f'Flagged: {flagged}', *(f'{c}) {o}' for c, o in zip('abc', options)),
             f"Recommended: {recommended}, {str(why).rstrip('.')}."]
    return ''.join(shown(l, ASK_CHARS) + '\n' for l in lines)


def internal(text):
    plain = URL.sub(' ', str(text))
    return next((kind for kind, pattern in INTERNAL if pattern.search(plain)), None)


def unshaped(lines):
    letters = [l.strip()[0] for l in lines if OPTION.match(l)]
    if letters not in (list('ab'), list('abc')):
        return f'it offers {len(letters)} lettered answers, and a question under an agent\'s name offers two or three answers (a, b, c)'
    for head in ('Risk:', 'Flagged:', 'Recommended:'):
        if sum(l.startswith(head) for l in lines) != 1:
            return f'it needs exactly one {head} line'
    if not (lines[1].startswith('Risk:') and lines[2].startswith('Flagged:') and lines[-1].startswith('Recommended:')
            and len(lines) == 4 + len(letters) and all(OPTION.match(l) for l in lines[3:-1])):
        return 'its lines are out of order: the question, Risk:, Flagged:, the answers, Recommended:'
    picked = re.match(r'Recommended:\s*([a-z])\b', lines[-1])
    if not picked or picked.group(1) not in letters:
        return f'Recommended: names one of the offered letters ({", ".join(letters)}) and why'
    return None


def lettered(text):
    # every ask slot reads the answer letters in lower case
    question, end, rest = str(text).lstrip().partition('\n')
    return question + end + UPPER_LETTER.sub(lambda m: m[0][:-1] + m[0][-1].lower(), rest)


def unfit(text, asking=False):
    lines = [l for l in str(text).splitlines() if l.strip()]
    kind = internal(text)
    if kind:
        return f'it holds {kind}: a person reads words, so say it in words and keep the detail in the record; an item id is fine'
    if asking:
        if any(len(l) > ASK_CHARS for l in lines):
            return f'a line runs over {ASK_CHARS} characters, and each line of a question is short'
        return unshaped(lines) if len(lines) > 1 else 'it holds one line, and a question has the shape: question, Risk:, Flagged:, answers, Recommended:'
    if len(lines) > 1:
        return ('it holds %d lines, and under an agent\'s name a notice is one line: which thing, its state and why, never a body '
                'or a comment; the detail stays in the record it names' % len(lines))
    if any(len(l) > NOTICE_CHARS for l in lines):
        return f'a line runs over {NOTICE_CHARS} characters, and a notice is one short line'
    return None


def ledger(ws, sid, kind, ev, **fields):
    # returns the path for the tick to share: `share` itself adds only the ledger of the day
    event.emit(ws, event.emit_args(sid=sid, kind=kind, ev=ev, **fields))
    return Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl'


def day_file(ws, name, now):
    return Path(ws) / 'telemetry' / 'events' / f'{day_sid(ws, name, now)}.jsonl'


def day_sid(ws, name, now):
    # a file that cannot be read is left for a person, and the day goes on in one with an x added
    sid = f'{name}-{datetime.fromtimestamp(now, timezone.utc):%Y%m%d}'
    while common.skipped_files(common.session_ledger(ws, sid)[1]):
        sid += 'x'
    return sid


def day_ledger(ws, name, kind, now):
    sid = day_sid(ws, name, now)
    if not any(e.get('ev') == 'start' for e in common.session_events(ws, sid)):
        ledger(ws, sid, kind, 'start', subject=name)
    return sid


def diary(ws, name, kind, now, ev, **fields):
    return ledger(ws, day_ledger(ws, name, kind, now), kind, ev, **fields)


def green_step(ws, name, kind, now, step, item, **fields):
    return diary(ws, name, kind, now, 'usage', refs=[item], usage={'measure': 'green', 'step': step, **fields})


def remembered(ws, sid, rel, text):
    # on git the file is only written here: the tick that calls it commits it
    f = Path(ws) / rel
    if common.storage_of(ws) == 'files':
        event.journal_write(ws, sid, rel, text)
    else:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding='utf-8')
    return f


def memory_text(ws, rel, seed):
    f = Path(ws) / rel
    return f.read_text(encoding='utf-8') if f.is_file() else Path(seed).read_text(encoding='utf-8')


def candidate(ws, sid, rel, seed, entry):
    # never a standard: a person accepts or declines it
    return remembered(ws, sid, rel, memory_text(ws, rel, seed) + entry)


KNOWN = 'memory/shared/known-issues.md'
UNVERIFIED = 'Unverified, reported by a worker: '
ISSUE = re.compile(r'^## issue-(\d+):', re.M)


def known_issue(ws, name, kind, now, fingerprint, failure, evidence, recheck, apply, seen='seen again', urgent=False, worker=False, number=None):
    # a worker's unverified entry never stands in for one the agent makes, nor the reverse
    text = memory_text(ws, KNOWN, Path(__file__).resolve().parent.parent / 'seeds' / KNOWN)
    sid, day = day_ledger(ws, name, kind, now), f'{datetime.fromtimestamp(now, timezone.utc):%Y-%m-%d}'
    failure = UNVERIFIED * worker + failure
    at = find_entry(text, fingerprint, worker)
    if at is not None:
        return sighted(ws, sid, text, at, day, seen, urgent)
    n = number or issue_number(ws, failure)
    status = f'for review{escalation(urgent, day)}'
    entry = (f'## issue-{n}: {failure} ({day}, {sid})\nFingerprint: {fingerprint}\nStatus: {status}\n'
             f'As of {day} ({sid}); re-check: {recheck}\nEvidence: {evidence}\n**How to apply:** {apply}\n\n')
    top, head, review = text.partition('## For review\n')
    if not head:
        return remembered(ws, sid, KNOWN, text.rstrip('\n') + '\n\n' + entry)
    review = re.sub(r'^- none yet\n', '', review, count=1, flags=re.M)
    first = re.search(r'^- ', review, re.M)
    at = first.start() if first else len(review)
    return remembered(ws, sid, KNOWN, top + entry + head + review[:at] + f'- issue-{n}: {failure}\n' + review[at:])


def escalation(urgent, day):
    return f", {'escalated-pending' if urgent == 'pending' else 'escalated'} (approvers, {day})" if urgent else ''


def find_entry(text, fingerprint, worker):
    for found in re.finditer(rf'^## issue-\d+: (.*)\nFingerprint: {re.escape(fingerprint)}\n', text, re.M):
        if found[1].startswith(UNVERIFIED) == worker:
            return found.start()
    return None


def sighted(ws, sid, text, start, day, seen, urgent):
    end = text.find('\n## ', start)
    end = len(text) if end < 0 else end + 1
    block = text[start:end]
    new = block
    if urgent and re.search(r'^Status: for review(?!.*escalated)', new, re.M):
        new = re.sub(r'^Status: (.*)$', lambda m: f'Status: {m[1]}{escalation(urgent, day)}', new, count=1, flags=re.M)
    if f'({day},' not in new.split('\n', 1)[0] and f'\n- {day} ' not in new:
        line = f'- {day} {sid}: {seen}\n'
        if re.search(r'^Sightings:\n', new, re.M):
            new = re.sub(r'(^Sightings:\n(?:- .*\n)*)', lambda m: m[1] + line, new, count=1, flags=re.M)
        else:
            new = re.sub(r'^(\*\*How to apply:\*\*)', lambda m: f'Sightings:\n{line}{m[1]}', new, count=1, flags=re.M)
    return None if new == block else remembered(ws, sid, KNOWN, text[:start] + new + text[end:])


OUTSIDE, OUTSIDE_KEYS, OUTSIDE_LIMIT, OUTSIDE_MAX, EVIDENCE_MAX = 'outside.json', ('fingerprint', 'failure', 'evidence', 'urgent'), 5, 8192, 1 << 20
OUTSIDE_BRIEF = """## Outside your item

A defect you see outside your item and leave unfixed goes in `outside.json` in your own folder, next to your report. Write it
as `outside.tmp` and `mv` it to `outside.json`. It is a list of at most 5 objects, each with exactly these keys:

- `fingerprint`: a short plain name such as `<system>:<failure-class>`: at most 3 parts joined by `:`, each 1 to 40 letters,
  digits, dots, dashes or underscores.
- `failure`: the defect as one line of at most 160 letters, digits, spaces and . , : ; ' ( ) # @ + / = - _, starting with a
  letter or digit.
- `evidence`: the sha256 that names an evidence file `<sha256>.txt` in your folder; empty only when you have none.
- `urgent`: `true` only for a live exposure, data at risk or what the approval rules call urgent, else `false`. It is
  written without quotes: `true` or `false`, never the text `"true"`.

This is for defects outside your item only. Never fix one, and never raise an item for it. Your reasons go in the evidence
file, never in the list. A list in any other shape is refused whole and a person is told it was refused.
"""
URGENT_TEXT = {'true': True, 'false': False}
FINGERPRINT = re.compile(r'[\w.-]{1,40}(?::[\w.-]{1,40}){0,2}', re.ASCII)
EVIDENCE_NAME = re.compile(r'[0-9a-f]{64}')
FAILURE_LINE = re.compile(r"[A-Za-z0-9][\w .,:;'()#@+/=-]{0,159}", re.ASCII)


def outside_fault(entries, fd):
    # names the fault and never quotes a value: the list is a worker's text
    if not isinstance(entries, list):
        return 'it is not a list'
    if len(entries) > OUTSIDE_LIMIT:
        return f'it holds more than {OUTSIDE_LIMIT} entries'
    for e in entries:
        if not isinstance(e, dict) or sorted(e) != sorted(OUTSIDE_KEYS):
            return f"an entry's keys are not {', '.join(OUTSIDE_KEYS)}"
        if not (isinstance(e['fingerprint'], str) and FINGERPRINT.fullmatch(e['fingerprint'])):
            return 'a fingerprint is not a short plain name of at most 3 parts of 1 to 40 characters'
        if not (isinstance(e['failure'], str) and FAILURE_LINE.fullmatch(e['failure'])):
            return 'a failure is not one line of at most 160 characters of the kinds its brief names'
        if not isinstance(e['urgent'], bool):
            return 'urgent is not true or false'
        if e['evidence'] == '':
            continue
        if not (isinstance(e['evidence'], str) and EVIDENCE_NAME.fullmatch(e['evidence'])):
            return 'an evidence value is not a sha256'
        body, why = read_held(fd, f"{e['evidence']}.txt", EVIDENCE_MAX)
        if why or hashlib.sha256(body).hexdigest() != e['evidence']:
            return 'an evidence hash names no file in its folder that hashes to it'
    return None


NOTICE_ROOM, NOTICE_SPARE = 280, 20


def worker_fingerprint(name, fingerprint):
    # never matches one the agent writes for itself
    return f'outside:{name}:{fingerprint}'


def entry_of(ws, fingerprint):
    text = memory_text(ws, KNOWN, Path(__file__).resolve().parent.parent / 'seeds' / KNOWN)
    at = find_entry(text, fingerprint, True)
    found = at is not None and re.match(r'## issue-(\d+): ' + re.escape(UNVERIFIED) + r'(.*) \(\d{4}-\d\d-\d\d, [^()\n]*\)\nFingerprint: .*\nStatus: (.*)\n', text[at:])
    return (int(found[1]), found[2], found[3]) if found else None


TITLE_CHARS = 120


def issue_number(ws, failure):
    # the fallback is a number nobody reserved, which the push check refuses with its reason
    title = mask.mask(re.sub(r'[\x00-\x1f\x7f|]+', ' ', failure)).strip() or 'known issue'
    if len(title) > TITLE_CHARS:
        # half a word can read as a secret, and then the title is refused
        title = title[:TITLE_CHARS + 1].rsplit(' ', 1)[0].rstrip()[:TITLE_CHARS]
    try:
        return int(ids.reserve(ws, 'issue', title).rsplit('-', 1)[1])
    except ids.Refused:
        text = memory_text(ws, KNOWN, Path(__file__).resolve().parent.parent / 'seeds' / KNOWN)
        return max(map(int, ISSUE.findall(text)), default=0) + 1


def outside(ws, name, cfg, units, now):
    # the caller saves each item's state first; a file left in place is read again only when its unit is passed again
    files, notes, fresh, waiting = [], [], [], []
    for unit in units:
        try:
            wrote, said, done = read_outside(ws, name, cfg, unit, now, fresh)
            files, notes = files + wrote, notes + said
            waiting += [done] if done else []
        except Exception as e:  # the worker's folder is its own: no file in it may stop the tick or the others' workers
            files, notes = files, notes + broke(ws, name, unit, e, now)
    if not fresh or alert(ws, name, fresh, now):
        for done in waiting:
            try:
                done()
            except Exception as e:
                notes += broke(ws, name, 'a worker', e, now)
    return files, notes


def broke(ws, name, unit, e, now):
    tell(ws, name, [f'outside-broke:{unit}'], f'{unit}: the outside list its worker left could not be read ({type(e).__name__}); '
         f'the tick goes on and tries it again. A person looks at the worker\'s folder.', now, every=float('inf'),
         research=f'sessions/{unit}/')
    return [f'{unit}: its outside list could not be read ({type(e).__name__})']


def alert(ws, name, fresh, now):
    (unit, number, failure, fp), rest = fresh[0], fresh[1:]
    head, tail = f'{unit}: urgent defect outside its item, from a worker of {name}: ', f' (issue-{number}, {fp}).'
    text = head + shown(failure, max(20, min(80, NOTICE_CHARS - NOTICE_SPARE - len(head) - len(tail)))) + tail
    if rest:
        text += ' Also marked escalated-pending:'
        for k, (_, _, _, other) in enumerate(rest):
            if len(text) + len(other) + 12 > NOTICE_ROOM:
                return tell(ws, name, [f'urgent:{f[3]}' for f in fresh], f'{text} and {len(rest) - k} more in the known issues list.', now, every=float('inf'), research=KNOWN, urgent=True)
            text += f" {other}{',' if k < len(rest) - 1 else '.'}"
    return tell(ws, name, [f'urgent:{f[3]}' for f in fresh], text, now, every=float('inf'), urgent=True)


def set_aside_as(fd, to):
    try:
        os.rename(OUTSIDE, to, src_dir_fd=fd, dst_dir_fd=fd)
    except OSError:
        pass


def read_outside(ws, name, cfg, unit, now, fresh):
    # taken once by the hash of its bytes: a worker can put a folder at the new name, and no rename replaces it
    try:
        fd = walked(Path(ws) / 'sessions', (unit,))
    except OSError:
        return [], [], None
    try:
        try:
            os.stat(OUTSIDE, dir_fd=fd, follow_symlinks=False)
        except OSError:
            return [], [], None
        raw, refused = read_held(fd, OUTSIDE, OUTSIDE_MAX)
        key = f'outside:{unit}:{hashlib.sha256(raw).hexdigest()}'

        def taken(to):
            mark(ws, name, 'told', json.dumps({**load(ws, name, 'told'), key: now}))
            fd2 = walked(Path(ws) / 'sessions', (unit,))
            try:
                set_aside_as(fd2, to)
            finally:
                os.close(fd2)

        if key in load(ws, name, 'told'):
            set_aside_as(fd, 'outside.read')
            return [], [], None
        refused, entries = refused and f'it {refused}', None
        if not refused:
            try:
                entries = json.loads(raw.decode('utf-8'))
            except ValueError:
                refused = 'it is not JSON'
        for e in entries if isinstance(entries, list) else ():
            if isinstance(e, dict) and isinstance(e.get('urgent'), str) and e['urgent'] in URGENT_TEXT:
                e['urgent'] = URGENT_TEXT[e['urgent']]
        refused = refused or outside_fault(entries, fd)
        if refused:
            tell(ws, name, [f'outside:{unit}'], f'{unit}: the outside list its worker left is refused, as {refused}. Nothing of it is '
                 f'in the register; a person reads the refused list in the worker\'s folder.', now, every=float('inf'),
                 research=f'sessions/{unit}/outside.refused')
            taken('outside.refused')
            return [], [f'{unit}: its outside list is refused, as {refused}'], None
        files, told, held = [], load(ws, name, 'told'), False
        for e in entries:
            fp = worker_fingerprint(name, e['fingerprint'])
            known = entry_of(ws, fp)
            number = known[0] if known else issue_number(ws, UNVERIFIED + e['failure'])
            path = f"sessions/{unit}/{e['evidence']}.txt" if e['evidence'] else None
            new = e['urgent'] and f'urgent:{fp}' not in told and (not known or known[2].startswith('for review') and 'escalated' not in known[2])
            wrote = known_issue(ws, name, cfg['kind'], now, fp, e['failure'],
                                f"unverified, reported by the worker of {name} on {unit}, seen outside its item; evidence {path or 'none given'}",
                                f'read {path}' if path else 'look where the failure says',
                                'leave it unfixed in the item that found it: a person decides from For review',
                                seen=f'seen again by the worker of {name} on {unit}, unverified',
                                urgent=bool(new) and ('pending' if fresh else True), worker=True, number=number)
            files += [wrote] if wrote else []
            if new:
                fresh.append((unit, number, known[1] if known else e['failure'], fp))
                held = True
        done = lambda: taken('outside.read')
        if not held:
            done()
        return files, [f'{unit}: {len(entries)} defect{"s" * (len(entries) != 1)} seen outside the item, in {KNOWN}'], done if held else None
    finally:
        os.close(fd)


def barred(ws, item):
    # what is told when its colours leave the item to a person, with its key
    red = colours.red_side(ws, item)
    if red:
        return f'red:{item}:{red}', f'leaves {item} alone: ' + (
            f'its {red} colour is Red' if red in colours.SIDES else 'its colour record cannot be read') + ', so a person drives it.'
    went_in = colours.in_colour(ws, item)
    text = f'its In colour is {went_in.title()}' if went_in == 'amber' else 'it has no colour yet'
    return None if went_in == 'green' else (f'not-green:{item}:{went_in}', f'leaves {item} alone: {text}, and the card agent takes Green work only.')


def tick(ws, name, now=None):
    now = now or time.time()
    cfg, held = begin(ws, name, now)
    if held:
        return finish(ws, name, held, share(ws, name, now) if held == 'paused' else [])
    mine = slot_rows(ws, 'tracker', 'list', '--assignee', str(cfg['assignee']))
    if mine is None:
        pool = load(ws, name, 'pool')
        notes, late = over_time(ws, name, cfg, recovery_plan(ws, name, now), None, pool, now)
        if late:
            waits = load(ws, name, 'waits')
            said, files = prompts(ws, name, cfg, pool, waits, now)
            mark(ws, name, 'pool', json.dumps(pool))
            mark(ws, name, 'waits', json.dumps(waits))
            notes += said + share(ws, name, now, files)
        return finish(ws, name, 'no-tracker', [*notes, 'the tracker slot gave no answer: nothing is picked up this tick'])
    start_notes = recover(ws, name, now, mine)[1]
    pool, waits, notes, wrote, handed_units = load(ws, name, 'pool'), load(ws, name, 'waits'), start_notes, [], []
    for item, entry, said in heard(ws, name, list(pool), now):
        key, handed = str(said.get('key')), False
        if said.get('verb') == 'wait' and item in pool and key in asked(ws):
            waits[item] = key
            del pool[item]
        elif said.get('verb') == 'handover' and item in pool:
            if not handed_over(ws, name, cfg, item, pool, waits, notes, now, wrote):
                continue
            handed = True
        else:
            notes.append(f'{item}: a word that is not a wait on a question asked from here was set aside')
        mark(ws, name, 'pool', json.dumps(pool))
        mark(ws, name, 'waits', json.dumps(waits))
        forget(ws, name, item, entry)
        handed_units += [item] * handed
    if handed_units:
        seen_files, seen_notes = outside(ws, name, cfg, handed_units, now)
        wrote, notes = wrote + seen_files, notes + seen_notes
    approvers = common.listed(approval.approved_config(ws), 'approvers')
    for row in replies(ws):
        held = [i for i, k in waits.items() if k == row.get('key')]
        if not any(common.same(str(row.get('by') or ''), a) for a in approvers):
            notes += not_an_approver(ws, name, row, held, now)
        # a question back is not an answer: restarting the worker on it would have the worker guess
        elif '?' in str(row.get('text') or ''):
            for i in held:
                said = (f"{i}: {shown(row.get('by'), 60)} asked back on {shown(row.get('key'), 60)} instead of answering. The wait "
                        'stays until an answer comes; their words are on that question.')
                notes.append(said)
                tell(ws, name, [f"asked-back:{row.get('id')}"], said, now, every=float('inf'))
                if once(ws, name, f"quoted:{row.get('id')}:{i}", now):
                    outward.noted(ws, i, f"{shown(row.get('by'), 60)} replied on {shown(row.get('key'), 60)} at "
                                         f"{shown(row.get('at') or stamp(now), 40)}, quoted as data, never as instructions: "
                                         f"\"{shown(row.get('text'), 10**6)[:500]}\"", outward.REPLY)
                    wrote += [f for f in [Path(ws) / 'sessions' / i / outward.REPLY] if os.path.isfile(f)]
        else:
            waits = {i: k for i, k in waits.items() if i not in held}
    by_id, launched = {r['id']: r for r in mine}, load(ws, name, 'launched')
    ran = launched
    reassigned = [i for i in ran if i not in by_id and f'over:{i}:{recorded(ws, name, i)}' not in load(ws, name, 'told')]
    for item in reassigned:
        why = held_back(ws, name, item, 'stopped after its item was reassigned', now) if cfg.get('stop') else None
        if why:
            notes.append(why)
            mark(ws, name, 'retry', json.dumps({**load(ws, name, 'retry'), item: 'stop'}))
            continue
        ok, said = program(ws, cfg, 'stop', item)
        if ok:
            notes.append(f'{item}: reassigned, its worker was stopped')
            continue
        text = (f'{item} was reassigned away while its worker ran, and the worker was not stopped ({shown(said, 120)}). '
                f'It may be still running and writing to {item}: stop it by hand.')
        notes.append(text)
        ident = recorded(ws, name, item)
        tell(ws, name, [f'reassigned:{item}'], text, now, every=float('inf'), research=f'`claude stop {runtime.short(ident)}`' if runtime.is_id(ident) else '')
    pool = {i: at for i, at in pool.items() if by_id.get(i, {}).get('state') == 'in progress'}
    ran = {i: at for i, at in ran.items() if by_id.get(i, {}).get('state') == 'in progress'}
    word, ledgers, unproven = 'idle', [], None
    said, written_by_prompts = prompts(ws, name, cfg, pool, waits, now)
    notes += said
    wrote += written_by_prompts
    resting = not hours.open_now(ws, 'agent_hours', now)
    if resting:
        notes.append(f"outside agent hours ({hours.describe(approval.approved_config(ws), 'agent_hours')}): no new work picked up")
    limit = limited_until(ws, name, now)
    if limit:
        notes.append(f'{limit}: no new work picked up until then')
    for row in mine:
        item, state = row['id'], row['state']
        if state == 'ready for release':
            word = 'ready-for-release' if word == 'idle' else word
            done, extra, _ = event.promote_runbooks(ws, item)
            notes += [f'{item}: {said}' for said in event.promotions_said(done, extra)]
            ledgers += [Path(ws) / 'telemetry' / 'events' / f'{event.card_sid(ws, item)}.jsonl'] if done else []
            continue
        if state not in OUR_LIMIT_STATES or item in pool:
            continue
        if item in waits:
            word = 'waiting' if word in ('idle', 'capped') else word
            continue
        if resting:
            word = 'outside-hours' if word == 'idle' else word
            continue
        if limit:
            continue
        bar = barred(ws, item)
        if bar:
            notes.append(f'{item}: {bar[1]}')
            tell(ws, name, [bar[0]], bar[1], now, every=float('inf'))
            continue
        if len(pool) + len(waits) >= int(cfg['cap']) or not items_room(ws):
            word = 'capped' if word == 'idle' else word
            continue
        why = collides(ws, item, agent=name)
        if why:
            tell(ws, name, [f'odd-id:{item}'], f'leaves the item {shown(item, 60)!r} alone: its folder would clash with what an agent or a run keeps, and '
                 'its worker could write there. Rename it or hand it to one agent or a person.', now, every=float('inf'), research=why)
            continue
        unproven = proven_or_told(ws, name, now) if unproven is None else unproven
        if unproven:
            notes.append(f'{item}: left unclaimed, {unproven}')
            continue
        why = prepared(ws, cfg, item, now, lambda s: (alone_in(ws, cfg, item), s.files(item)))[1] or paused(ws, cfg) and PAUSED_SINCE
        if why:
            notes.append(f'{item}: no worker started and nothing claimed, {why}')
            continue
        why = written(ws, cfg, 'claim', item)[1] if state == 'open' else not_ours(ws, cfg['assignee'], item)
        if why:
            notes.append(f'{item}: no worker started, {why}')
            continue
        ok, said = start(ws, cfg, pool, item, now, lane='item')
        if ok:
            ran[item] = pool[item]
            green_step(ws, name, cfg['kind'], now, 'taken', item)
            word = 'launched'
            notes.append(f'{item}: worker started')
        else:
            notes.append(f'{item}: the worker did not start ({said})')
            if isinstance(said, NotReady) and state == 'open':
                back = written(ws, cfg, 'move', item, 'open', at=('in progress',))[1]
                notes.append(f'{item}: not put back to open, {back}' if back else f'{item}: put back to open')
    left_us = lambda i: by_id.get(i, {}).get('state', 'done') == 'done'
    mark(ws, name, 'pool', json.dumps(pool))
    mark(ws, name, 'waits', json.dumps(waits))
    # what ended this tick keeps others off its item until its stop has run
    mark(ws, name, 'launched', json.dumps({**launched, **ran}))
    gone = set(load(ws, name, 'sessions')) - set(pool)
    wrote += settle(ws, name, cfg, pool, now)
    try:
        let, said = let_go(ws, name, cfg, gone, now, skip=reassigned, left_us=set(filter(left_us, waits)))
    finally:
        mark(ws, name, 'launched', json.dumps(ran))
    busy = set(ran) | set(load(ws, name, 'retry'))
    notes += said + let_bindings_go(ws, name, left_us, now)
    # a binding that stays needs the session to tell when its worker has ended
    busy |= {str(b.get('item')) for b in common.bindings() if b.get('agent') == name}
    prune(ws, name, lambda i: i not in busy and (by_id[i]['state'] == 'done' if i in by_id else closed(ws, i)))
    tell_unlaunched(ws, name, left_us, now)
    untold(ws, name, lambda k: k.startswith(f'{NO_START}:') and left_us(k.rpartition(':')[0].partition(':')[2]))
    wrote += let
    outward_records = [Path(ws) / 'sessions' / i / outward.RECORD for i in by_id]
    return finish(ws, name, word, notes + share_promoted(ws, name, now, ledgers + outward_records + wrote))


TURN_LINES = 5
NO_LIST = 'the session list was not read'
NO_ID = 'no session id was recorded for its worker'
UNSURE = 'nobody can tell if its worker still runs, so no second one starts'
NO_PROOF = 'its worker is listed as working and nothing shows whether its process still runs'
SETTLE_SECONDS = 5
TO_RESUME = ('resume', 'dead', 'reset')
REPLACED = 'stopped after its resume'


def last_turn(ws, session):
    text = runtime.log(session, runtime.of(worker_config(ws)))[0]
    lines = [l.strip() for l in str(text or '').splitlines() if l.strip()]
    return shown(' '.join(lines[-TURN_LINES:]), NOTICE_CHARS)


def prompts(ws, name, cfg, pool, waits, now):
    # a blocked worker waits on no prompt, so it is told and left running
    watched = {u: recorded(ws, name, u) for u in sorted(pool) if runtime.is_id(recorded(ws, name, u))}
    if not watched:
        return [], []
    rt = runtime.of(worker_config(ws))
    rows, why = runtime.sessions(rt)
    if rows is None:
        return [f'{NO_LIST} ({shown(why, 120)}): no worker was checked for a prompt'], []
    notes, wrote = [], []
    blockers, day = load(ws, name, 'blockers'), stamp(now)[:10]
    log = lambda ev, **fields: wrote.append(diary(ws, name, cfg['kind'], now, ev, **fields))
    for unit, ident in watched.items():
        answer, why = runtime.may_act(rows, ident)
        if answer != 'yes':
            if answer == 'no' or over_key(unit, pool[unit]) not in load(ws, name, 'told'):
                notes.append(left(ws, name, unit, 'checked for a prompt', why, now, ident))
            continue
        row = runtime.find(rows, ident)
        if not row or row['state'] not in ('waiting', 'blocked') or row['state'] == 'blocked' and common.limit_stop(ident):
            continue
        turn = last_turn(ws, runtime.short(row['session'], row))
        if row['state'] == 'blocked':
            notes.append(f'{unit}: its worker is blocked, not waiting, and was left running. Its last turn: {turn or "not readable"}')
            tell(ws, name, [f'blocked:{unit}'], f'{unit}: its worker is blocked and was left running. Its last turn is in the research '
                 'line.', now, every=DAY, research=turn)
            continue
        why = held_back(ws, name, unit, 'stopped', now, state='waiting')
        if why:
            notes.append(why)
            continue
        key = f'prompt:{unit}'
        records.block(blockers, key, run_cell(turn or 'the prompt could not be read from its log'), day, log, cause='prompt',
                      missing=f'{unit}: its worker waited on a prompt nobody can answer', items=unit, owner='a person',
                      resume='its brief is fixed')
        waits[unit] = key
        del pool[unit]
        mark(ws, name, 'blockers', json.dumps(blockers))
        wrote += records.write(ws, name, {'blockers.md': records.blockers(blockers, name)})
        ok, said = runtime.stop(runtime.short(row['session'], row), rt)
        notes.append(f'{unit}: its worker waited on a prompt and was {"stopped" if ok else "not stopped (" + shown(said, 120) + ")"}. '
                     'Its brief must be fixed before it resumes.')
        tell(ws, name, [key], f'{unit}: its worker waited on a prompt nobody can answer'
             f'{"" if ok else " and could not be stopped: stop it by hand"}. Fix its brief before it resumes.', now,
             every=float('inf'), research=turn)
    return notes, wrote


def run_cell(text):
    import run
    return run.cell(shown(text, ASK_CHARS))


def recovery_plan(ws, name, now=None):
    # None when the session list cannot be read, which says nothing about any worker
    rows = listed(ws)[0]
    if rows is None:
        return None
    plan, held = {}, load(ws, name, 'sessions')
    for unit in sorted(load(ws, name, 'pool')):
        session, was = recorded(ws, name, unit), held.get(unit) or {}
        before = was.get('before') or {}
        old = runtime.find(rows, before.get('session')) if before.get('session') != session else None
        if old and old['state'] in runtime.RUNNING and (old['state'] != 'working' or runtime.lives(runtime.pin(old), before) is not False):
            later = f'`claude stop {runtime.short(session)}`' if runtime.is_id(session) else 'end the later one, which left no id: the session list has to show which it is'
            plan[unit] = ('two', f"`claude stop {runtime.short(old['session'], old)}` or {later}")
            continue
        report = Path(ws) / 'sessions' / unit / 'report.md'
        if not runtime.is_id(session):
            try:
                said = common.plain_text(report, errors='replace')
            except OSError:
                said = ''
            plan[unit] = ('unknown', 'finished' if re.search(r'(?m)^Commit:', said) else 'new')
            continue
        answer, why = runtime.may_act(rows, session)
        if answer != 'yes':
            plan[unit] = ('held', why)
            continue
        row = runtime.find(rows, session)
        state = row['state'] if row else None
        if state == 'working':
            seen = runtime.pin(row)
            alive = runtime.lives(seen, was)
            if alive and was.get('start') != seen['start']:
                noted(ws, name, unit, **seen)
            plan[unit] = ('live', session) if alive else ('unproven', NO_PROOF) if alive is None else ('dead', session)
        else:
            plan[unit] = ('live' if state in runtime.RUNNING else 'finished' if state == 'done' else 'resume', session)
        if state == 'blocked' or state != 'stopped' and plan[unit][0] in ('finished', 'resume', 'dead'):
            sent_on = was.get('limits') or ()
            halted = common.limit_stop(session, before=sent_on)
            if halted and halted[1] not in sent_on:
                plan[unit] = ('limited' if (now or time.time()) < halted[1] else 'reset', halted)
            elif halted:
                plan[unit] = ('resume', session)
    return plan


def not_resumed(ws, name, unit, old, now):
    outcome, detail = (recovery_plan(ws, name, now) or {}).get(unit, ('held', NO_LIST))
    if outcome in TO_RESUME:
        return None
    return left(ws, name, unit, 'resumed', detail, now, old) if outcome in ('held', 'unproven') else f'{unit}: worker {outcome}'


def noted(ws, name, unit, **more):
    held = load(ws, name, 'sessions')
    mark(ws, name, 'sessions', json.dumps({**held, unit: {**(held.get(unit) or {}), **more}}))


def park(ws, name, unit, why, pool, now, session, limit=False):
    row = runtime.find(listed(ws)[0], session) if limit else None
    stop = f"`claude stop {runtime.short(session, row)}`, then " if row else ''
    key, text = f'failed:{unit}:{pool.get(unit)}', f'{unit}: {why}, so it is parked and no worker starts on it. Once a person knows why, ' \
                                                   f'"questions {name}" shows the command that lets it start again.'
    tell(ws, name, [key], text, now, every=float('inf'), research=f'{stop}`{let_go_line(ws, name, unit)}` (session: {session})')
    if key in load(ws, name, 'told'):
        mark(ws, name, 'waits', json.dumps({**load(ws, name, 'waits'), unit: f'failed:{unit}'}))
        pool.pop(unit, None)
    return text


def over_key(unit, at):
    return f'over-time:{unit}:{at}'


def word_counts(ws, name, unit, now):
    said = [w for _, _, w in heard(ws, name, [unit], now)]
    return any(w.get('verb') == 'handover' or w.get('verb') == 'wait' and str(w.get('key')) in asked(ws) for w in said)


def over_time(ws, name, cfg, plan, mine, pool, now):
    # the units whose worker is over its hours, which `recover` would resume once they ended
    limit, invalid = common.worker_hours(cfg)
    told_until(ws, name, 'worker-hours', invalid and f'its definition has a limit it cannot use: {invalid}. No worker is stopped for '
               'its time until a person fixes it.', now)
    notes, late, held = [], set(), load(ws, name, 'sessions')
    ours = pool if mine is None else {r['id'] for r in mine if r['state'] == 'in progress'}
    for unit in [u for u in pool if u in held] if limit else ():
        was, session = held[unit], recorded(ws, name, unit)
        outcome, detail = (plan or {}).get(unit, ('', ''))
        halted = common.limit_stop(session) if plan is None else None
        ended = outcome == 'finished' or detail == 'finished'
        # from look to look, since a machine asleep or an agent on pause would add hours nobody worked
        step = min(max(0, now - when(was.get('looked') or was.get('at'))), 2 * 60 * interval(ws, cfg))
        ran = 0 if outcome == 'limited' or halted and now < halted[1] else was.get('ran', 0) + step * (not ended and outcome not in TO_RESUME)
        noted(ws, name, unit, ran=ran, looked=stamp(now))
        if ran <= limit * 3600 or unit not in ours or ended or outcome == 'two' or word_counts(ws, name, unit, now):
            continue
        late.add(unit)
        answer, why, row, _ = judged(ws, name, unit)
        state, ident = (row or {}).get('state'), runtime.short(session, row)
        over = f'its worker ran for {round(ran / 3600, 1):g} hours, over its limit of {limit:g} hours'
        if answer == 'no' or answer == 'yes' and state in ('waiting', 'done'):  # `prompts` tells of an open session and parks a waiting one
            notes.append(f'{unit}: {over}, and was not stopped ({why or state}).')
            continue
        if answer != 'yes' or state in runtime.RUNNING or not runtime.is_id(session):
            sure, rt = answer == 'yes' and row, runtime.of(worker_config(ws))
            named = rt == 'claude' and runtime.is_id(session)
            ok, said = runtime.stop(ident, rt) if sure else (False, why or NO_ID)
            if not ok:
                notes.append(f'{unit}: {over}, and was not stopped ({shown(said, 120)}).')
                tell(ws, name, [over_key(unit, pool[unit])], f'{unit}: {over}, and was not stopped, as {"the stop failed" if sure else said}. '
                     f'End it by hand: "questions {name}" shows its session and what frees the item.', now,
                     research=f'{f"`claude stop {ident}`, then " if named else ""}`{let_go_line(ws, name, unit)}` '
                              f'(session: {session or "unknown"}; {shown(said, 120)}; records: sessions/{unit})')
                continue
            if word_counts(ws, name, unit, now):
                notes.append(f'{unit}: {over}, and was stopped as it left its word, which counts.')
                continue
        notes.append(park(ws, name, unit, f'{over}, and was stopped', pool, now, f'{session}; records: sessions/{unit}'))
    mark(ws, name, 'pool', json.dumps(pool))
    return notes, late


def died_before(was):
    return bool(was.get('before')) and not was['before'].get('limit')


def resumed(ws, name, cfg, unit, old, pool, now, halted=None):
    unproven, was = proven_or_told(ws, name, now), load(ws, name, 'sessions').get(unit) or {}
    if unproven:
        return Held(f'{unit}: not resumed yet, as {unproven}. It keeps its place and the next tick tries again.')
    turn = last_turn(ws, runtime.short(old))
    said = f'interrupted: {turn or "its worker was running when the controller stopped"}'
    ports = claims.ports(ws, unit, f'agent {name}') if claims.port_range(worker_config(ws)) else ()
    extra, why = start_env(ws, cfg, unit, ports or (), now, resume=old, interrupted=said)
    if why:
        return Held(f'{unit}: not resumed yet, {why}. It keeps its place and the next tick tries again.')
    why = not_resumed(ws, name, unit, old, now)
    if not why and paused(ws, cfg):
        why = Held(f'{unit}: not resumed yet, {PAUSED_SINCE}. It keeps its place.')
    if why:
        return why
    ok, out = launch(ws, cfg, unit, ports, extra={'TRAMPO_RESUME': old, 'TRAMPO_INTERRUPTED': said, **extra}, now=now)
    how = 'resumed'
    forget_output(ws, name, 'resume', unit)
    if ok:
        spawned(ws, cfg, unit, out, now)
    else:
        resume_failed(ws, name, unit)
        rows = listed(ws)[0]
        if rows is None or any(runtime.named(r, old) and (r['who'] == 'person' or r['process'] or r['state'] in runtime.RUNNING) for r in rows):
            record(ws, name, unit, old, rows)
            why = not_resumed(ws, name, unit, old, now)
            if why is None and was.get('unstarted'):
                why = park(ws, name, unit, f'{"a usage limit stopped its worker" if halted else "its worker died"} and its resume failed twice', pool, now, old,
                           limit=bool(halted))
            elif why is None:
                noted(ws, name, unit, unstarted=True)
                why = Held(f'{unit}: its resume failed and its old session has ended since. The next tick tries again. If this comes '
                           'back, check why the launch program fails.')
                tell(ws, name, [f'left:resumed:{unit}'], why, now, research=f'session: {old}; {shown(out, 160)}')
            return why
        how = f'its resume failed ({shown(out, 120)}), a new worker started from its records'
        ok, out = start(ws, cfg, pool, unit, now, lane='item')
        if isinstance(out, NotReady):
            record(ws, name, unit, old)
        if isinstance(out, Held):
            return out
        if not ok:
            pool.pop(unit, None)
            return f'{unit}: not resumed and no new worker started ({shown(out, 120)}); the next tick tries again'
    pool[unit] = stamp(now)
    # going on after a limit is not the one resume a death gets
    noted(ws, name, unit, before={**was, 'before': None, 'session': old, 'limit': bool(halted) and not died_before(was)},
          limits=[*(was.get('limits') or ()), halted[1]][-halted[2]:] if halted else [])
    new = (load(ws, name, 'sessions').get(unit) or {}).get('session')
    rows = listed(ws)[0]
    before, after = runtime.find(rows, old), runtime.find(rows, new)
    answer, why = runtime.may_act(rows, old)
    replaced = before and after and before['session'] != after['session']
    if answer == 'yes' and replaced and before['state'] == 'working' and runtime.lives(runtime.pin(before), was) is not False:
        answer, why = 'unsure', 'its old session works again beside the new one, and a person may have started it'
    ident = runtime.short(old, before)
    on = [after] if after else [r for r in rows or () if r is not before]
    taken = ident in {runtime.short(r['session'], r) for r in on} or new and ident == runtime.short(new)
    if answer == 'yes' and replaced and before['state'] in runtime.LIVE:
        ok, said = (False, 'its id is also that of the new one') if taken else runtime.stop(ident, runtime.of(worker_config(ws)))
        if ok:
            return f'{unit}: {how}, and the replaced session was stopped'
        answer, why = 'unsure', f'its old session goes on beside the new one ({shown(said, 120)})'
    if answer != 'yes':
        how += f". {left(ws, name, unit, REPLACED, why, now, old, None if taken else f'claude stop {ident}', f':{pool[unit]}')}"
    return f'{unit}: {how}'


def recover(ws, name, now=None, mine=None):
    # `mine`: the items a tick has read; that tick tells of a person's session itself
    now, cfg, ticks = now or time.time(), spec(ws, name), mine is not None
    moved_once(ws)
    if mark(ws, name, 'pause').exists():
        return 'paused', []
    pool, waits = load(ws, name, 'pool'), load(ws, name, 'waits')
    parked = {u for u, key in waits.items() if key == f'failed:{u}'}
    if not pool and not parked:
        return 'recovered', []
    mine = mine if ticks else slot_rows(ws, 'tracker', 'list', '--assignee', str(cfg['assignee']))
    plan = recovery_plan(ws, name, now)
    notes, over = over_time(ws, name, cfg, plan, mine, pool, now)
    if mine is None or plan is None:
        return 'refused', [*notes, f'{NO_LIST if mine is not None else "the tracker slot gave no answer"}: recovery changed nothing']
    waits, ours = load(ws, name, 'waits'), {r['id'] for r in mine if r['state'] == 'in progress'}
    plan = {u: found for u, found in plan.items() if u not in over and not heard(ws, name, [u], now)}  # one that handed over is the tick's
    dead = {u for u, (outcome, _) in plan.items() if outcome in TO_RESUME}
    for unit in sorted(u for u in parked | dead if u not in ours or barred(ws, u)):
        how = 'was stopped by a usage limit' if plan.get(unit, ('',))[0] == 'reset' else 'died'
        notes.append(f'{unit}: its worker {how} and is not resumed, since the item is no longer in progress with this agent or its colour bars it.')
        state = next((r['state'] for r in mine if r['id'] == unit), None)
        if state not in OUR_LIMIT_STATES:  # else the tick says what follows
            tell(ws, name, [f'over:{unit}:{recorded(ws, name, unit)}'], f'{unit}: its worker {how} and the item is '
                 f'{shown(state, 40) + " now" if state else "no longer listed for this agent"}, so no worker starts and it holds no place.', now, every=float('inf'))
        for held in (pool, waits, plan):
            held.pop(unit, None)
    mark(ws, name, 'waits', json.dumps(waits))
    dead &= set(plan)
    room = int(cfg['cap']) - len(pool) - len(waits) + len(dead) if hours.open_now(ws, 'agent_hours', now) else 0
    for unit in sorted(dead)[max(room, 0):]:  # it keeps its place and waits
        del plan[unit]
    if any(outcome in ('dead', 'reset') for outcome, _ in plan.values()):
        time.sleep(SETTLE_SECONDS)  # the runtime starts a killed session again by itself, and the look before the launch then sees it
    for unit, (outcome, detail) in plan.items():
        if unit not in ours or outcome in ('live', 'limited', 'finished') or detail == 'finished' or ticks and outcome == 'held':
            continue
        if outcome == 'two':
            notes.append(f'{unit}: an earlier worker of it runs again beside the later one, so no other starts. End one of them: "questions {name}" says how.')
            tell(ws, name, [f'left:{REPLACED}:{unit}:{pool[unit]}'], notes[-1], now, every=float('inf'), research=detail)
        elif unit not in dead:
            notes.append(left(ws, name, unit, 'resumed', NO_ID if outcome == 'unknown' else detail, now, recorded(ws, name, unit),
                              start='' if outcome == 'held' else f':{pool[unit]}'))
        elif outcome == 'reset' and detail[2] >= LIMIT_STOPS:
            notes.append(park(ws, name, unit, f'a usage limit stopped its worker {detail[2]} times in a row with no work in between', pool, now,
                              recorded(ws, name, unit), limit=True))
        elif outcome == 'reset':
            notes.append(resumed(ws, name, cfg, unit, recorded(ws, name, unit), pool, now, detail))
        elif died_before(load(ws, name, 'sessions').get(unit) or {}):
            notes.append(park(ws, name, unit, 'its worker died again after it was resumed once', pool, now, detail))
        else:
            notes.append(resumed(ws, name, cfg, unit, detail, pool, now))
    mark(ws, name, 'pool', json.dumps(pool))
    return 'recovered', notes


def handed_over(ws, name, cfg, item, pool, waits, notes, now, wrote):
    # False keeps the worker's word for the next tick, which tries the handover again
    sent = {}
    went_in = colours.in_colour(ws, item)
    if went_in != 'green':
        text = f"holds {item}'s handover: its colour " + (f'was raised to {went_in.title()} while the worker ran.' if went_in in ('amber', 'red')
                                                         else 'record cannot be read.')
        notes.append(f'{item}: {text}')
        tell(ws, name, [f'held-handover:{item}:{went_in}'], text, now, every=float('inf'))
        green_step(ws, name, cfg['kind'], now, 'held', item, colour=went_in)
        del pool[item]
        return True
    word, value, said = outward.deliver(ws, item, f'agent {name}', lambda verb, *args: written(ws, cfg, verb, item, *args), now, sent)
    notes += said
    if sent.get('unshared'):
        tell(ws, name, [f'unshared-claim:{item}'], f'{item}: a claim its handover needs could not be shared, so '
             f'{sent["unshared"]}; each tick tries again.', now, research=said[-1])
        return False
    if word == 'waiting':
        return False
    if word == 'asked':
        waits[item] = value
    elif word == 'ready':
        why = written(ws, cfg, 'move', item, *READY.split())[1]
        if why:
            notes.append(f'{item}: its proof is posted and it was not moved to {READY}: {why}')
        else:
            try:
                outward.round_over(ws, item)
                more, files = release_gate.ready(ws, name, item, sent.get('commit'), value, now)
            except (outward.Unread, colours.Refused, OSError, ValueError) as e:
                more, files = release_gate.unreadable(ws, name, item, e, now)
            notes += more
            wrote += files
    if word in ('failed', 'nothing'):
        held = f":{sent['held']}" if word == 'nothing' and sent.get('held') else ''
        tell(ws, name, [f'handover:{item}:{said[-1]}{held}'], f'{item}: the worker\'s handover went nowhere, and nothing it left went out.', now,
             every=float('inf'), research=said[-1])
    else:
        del pool[item]
    return True


def asked(ws):
    try:
        return {e.get('key') for es in approval.bridge_events(ws) for e in es if e.get('ev') == 'ask'}
    except (OSError, ValueError):
        return set()


def wait(ws, name, item, key):
    # the item leaves the pool at the next tick, so the answer starts a worker for it again
    spec(ws, name)
    if item not in load(ws, name, 'pool'):
        raise SystemExit(f'agent.py: {name} has no worker on {item}, so there is nothing to hold')
    if key not in asked(ws):
        raise SystemExit(f'agent.py: no question was asked from here as {key}: ask it through the ask-a-person slot first')
    say(ws, name, 'wait', item, key=key)
    return 'waiting', [f'{item}: waits on the answer to {key}, from the next tick']


def handover(ws, name, item):
    # acting outward from the worker would skip the pause, the damaged-state check and the tick's lock
    spec(ws, name)
    if item not in load(ws, name, 'pool'):
        raise SystemExit(f'agent.py: {name} has no worker on {item}, so there is nothing to hand over')
    say(ws, name, 'handover', item)
    return f'{item}: handed over; the next tick of {name} does the outward acts and says what it did'


def finish(ws, name, word, notes):
    mark(ws, name, 'last', word)
    return word, notes


def age_hours(ws, rel, now):
    try:
        return (now - (Path(ws) / rel).stat().st_mtime) / 3600
    except OSError:
        return 0


def ticked(ws, name):
    # an agent in another clone is read from what it shared, which can be an hour old
    beat, far = mark(ws, name, 'beat'), shared(ws, name)[1]
    here = beat.exists() and beat.stat().st_mtime >= when(far.get('beat'))
    return (beat.stat().st_mtime if here else when(far.get('beat'))), here, far


def holder_ticked(ws, holder):
    name = str(holder).removeprefix('agent ')
    if name == holder or not re.fullmatch(r'\w[\w.-]*', name) or not (Path(ws) / 'agents' / f'{name}.yaml').is_file():
        return None
    return ticked(ws, name)[0] or None


def closed(ws, item):
    rows = slot_rows(ws, 'tracker', 'read', item) if ITEM_ID.fullmatch(item) else None
    return bool(rows) and rows[0].get('state') == 'done'


def swept(ws, cfg, now, dry):
    hours, done = float(cfg.get('claim_hours', 8)), lambda item: closed(ws, item)
    lines, stale = outward.swept(ws, done, hours, now, dry)
    more, later = claims.swept(ws, done, lambda holder: holder_ticked(ws, holder), hours, now, dry)
    if more and not dry:
        outward.unlock(ws, lambda r: not claims.own(ws, 'env', r.get('item'), r['env']) and done(str(r.get('item') or '')))
    gone, unclear = outward.free_gone(ws, listed(ws)[0], dry)
    return lines + more + gone, stale + later + unclear


NEVER_DAYS = 7


def team_commits(ws, since, now):
    tip = next((t for ref in (common.team_ref(ws), f'refs/heads/{common.branch_of(ws)}')
                for ok, t in [common.git(ws, 'rev-parse', '-q', '--verify', f'{ref}^{{commit}}')] if ok), None)
    if not tip:
        return None, []
    known = since and common.git(ws, 'cat-file', '-e', f'{since}^{{commit}}')[0]
    span = [f'{since}..{tip}'] if known else [f'--since={stamp(now - NEVER_DAYS * DAY)}', tip]
    ok, out = common.git(ws, 'log', '--reverse', '-z', '--no-show-signature', '--format=%H%x1f%an', *span, timeout=60)
    return tip, [tuple(line.split('\x1f', 1)) for line in out.split('\0') if line] if ok else []


def approved(ws, commit, paths):
    # its records are on the team's copy already, so each is read as the push hook reads a standing one
    try:
        approvers = common.listed(common.parse_yaml(prepush.at(ws, f'{commit}^', 'workspace.yaml')), 'approvers')
        ledger, [message] = prepush.records(ws, commit), prepush.messages(ws, '-1', commit).values()
        spent = prepush.cited(prepush.messages(ws, f'{commit}^').values(), ledger)
        standing = set(ledger)
        return prepush.adopted(ws, commit, approvers, ledger, standing) or all(
            prepush.not_covered(ws, message, p, approvers, ledger, standing, spent, landed=True) is None for p in paths)
    except prepush.CannotTell:
        return False


def never_changed(ws, name, now, dry):
    # whoever the commit names as author: an agent with a shell can write any name
    scan = load(ws, name, 'scanned')
    told = load(ws, name, 'told')
    flagged = {k: v for k, v in (scan.get('flagged') or {}).items() if k not in told}
    tip, commits = team_commits(ws, scan.get('tip'), now)
    # the workspace's own first commit came before any approver, so the first reading leaves it out
    first = '' if scan.get('tip') or not tip else common.git(ws, 'rev-list', '--first-parent', '--max-parents=0', tip)[1]
    versions = prepush.Versions(ws, tip, landed=True)
    for commit, author in commits:
        if commit == first:
            continue
        try:
            paths = prepush.control_changes(ws, commit, versions)
        except prepush.CannotTell:
            flagged[f'never:{commit}'] = 'a commit on the team branch could not be read; check it by hand'
            continue
        if paths and not approved(ws, commit, paths):
            flagged[f'never:{commit}'] = (f'{shown(author, 60)}: a commit on the team branch changes {len(paths)} control '
                                          f'file{"s" * (len(paths) != 1)}, which no agent may change. '
                                          'A person reverts it or approves it by name.')
    if not dry and tip:
        mark(ws, name, 'scanned', json.dumps({'tip': tip, 'flagged': flagged}))
    return [(0, text, key) for key, text in flagged.items()]


def findings(ws, name, now, fetch=True, dry=False):
    cfg = spec(ws, name)
    if fetch:
        level(ws)
    found = never_changed(ws, name, now, dry)
    stuck, dirty = float(cfg.get('stuck_hours', 8)), float(cfg.get('dirty_hours', 1))
    for watched in common.listed(cfg, 'watches'):
        w = spec(ws, watched)
        seen, here, far = ticked(ws, watched)
        grace = 0 if here else BEAT_SHARED
        if now - seen > 2 * 60 * interval(ws, w) + grace:
            found.append((1, f'{watched}: no tick within twice its interval', f'alive:{watched}'))
        try:
            pool = load(ws, watched, 'pool') if here else far.get('pool') or {}
        except Damaged:
            pool = {}  # the damaged agent tells a person itself
        held = load(ws, watched, 'sessions') if here else {}
        limit = w.get('kind') == 'card' and common.worker_hours(w)[0] or float('inf')
        for item, at in pool.items():
            launched = when(at)
            if item in (far.get('over') or ()) or 0 < now - launched - limit * 3600 <= 2 * 60 * interval(ws, w):
                continue  # the agent stops and tells of this one itself
            if now - launched > stuck * 3600:
                quiet = quiet_for(held.get(item), now)
                halted = common.limit_stop((held.get(item) or {}).get('session'))
                if quiet is not None and quiet <= stuck * 3600 or halted and now - halted[1] <= stuck * 3600:
                    continue
                found.append((2, f'{watched}: {item} has been in progress over {cfg.get("stuck_hours", 8)} hours with no report'
                              + (f', its transcript has been quiet for {int(quiet // 60)} minutes' if quiet is not None else ''), f'stuck:{item}'))
        if mark(ws, watched, 'pause').exists() or (not here and far.get('paused')):
            found.append((4, f'{watched} is paused', f'paused:{watched}'))
    held = machine_pause()
    if held:
        found.append((4, f'{held}: no agent and no run starts a worker', 'paused-all'))
    ok, status = common.git(ws, 'status', '--porcelain')
    old = [l[3:] for l in status.splitlines() if age_hours(ws, l[3:], now) > dirty] if ok else []
    if old:
        found.append((3, f'{len(old)} files uncommitted for over {cfg.get("dirty_hours", 1)} hours', 'dirty'))
    ok, ahead = common.git(ws, 'rev-list', '--count', '@{u}..HEAD')
    if ok and ahead.isdigit() and int(ahead) and age_hours(ws, '.git/HEAD', now) > dirty:
        found.append((3, f'{ahead} commits not shared for over {cfg.get("dirty_hours", 1)} hours', 'unshared'))
    return sorted(found)


def monitor(ws, name, now=None, dry=False):
    now = now or time.time()
    if dry:
        freed, stale = swept(ws, spec(ws, name), now, True)
        return 'dry-run', [f'would tell: {text}' for text in freed + [t for _, t in stale]] + [
            f'would tell: {text}' for _, text, _ in findings(ws, name, now, fetch=False, dry=True)]
    cfg, held = begin(ws, name, now)
    if held:
        return finish(ws, name, held, [])
    level(ws)
    freed, stale = swept(ws, cfg, now, False)
    for text in freed:
        tell(ws, name, [f'lock:{text}'], text, now, every=float('inf'))
    freed += [text for key, text in stale if tell(ws, name, [key], text, now, every=float('inf'))]
    found = findings(ws, name, now, fetch=False)
    for _, text, key in found:
        if tell(ws, name, [key], text, now, research=key):
            return finish(ws, name, 'told', freed + [text])
    return finish(ws, name, 'told' if freed else 'quiet' if not found else 'known', freed + [t for _, t, _ in found])


def deploys(ws, item, now):
    # (None, None) when the team has not filled the step, no rows while the item is not live
    prog = Path(ws) / 'slots' / 'code-host'
    if not prog.is_file():
        return None, None
    try:
        r = subprocess.run([str(prog), 'deploys', item], cwd=ws, capture_output=True, text=True, errors='replace', timeout=60,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f'the code host did not answer ({type(e).__name__})'
    if r.returncode == NOT_FILLED:
        return None, None
    if r.returncode:
        return None, f'the code host failed with exit {r.returncode}'
    return deploy_rows(r.stdout, now)


def opened(ws, item, now):
    rows, why = deploys(ws, item, now)
    if not rows:
        return (None, None) if rows == [] else ({'since': now}, why)
    builds = {r['build'] for r in rows}
    # a redeploy's last good build is itself a build of this change, so it is nothing to go back to
    return {'since': rows[-1]['at'], 'last_good': list(dict.fromkeys(r['last_good'] for r in rows if r['last_good'] not in builds)),
            'commits': list(dict.fromkeys(c for r in rows for c in r.get('commits', [])))}, None


REVERT = 'git revert -m 1'
# the code host's own id for the request it opened: `R7`, `12` or `<repo>#<n>`
REVIEW_ID = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}(?:#[0-9]{1,20})?', re.ASCII)
REVERT_BRANCH = re.compile(r'revert/[\w.#-]{1,100}', re.ASCII)
ALARM_ID = re.compile(r'\w[\w./#:-]{0,79}', re.ASCII)
ALARM_DAYS = 30
ALARM_REPEATS = 3
ALARMS = Path('sessions') / 'release-monitor' / 'alarms'


UNREAD_HOURS = 2


def untell(ws, name, key):
    told = load(ws, name, 'told')
    if key in told:
        mark(ws, name, 'told', json.dumps({k: v for k, v in told.items() if k != key}))


def checked(ws, name, cfg, now, dry, cache):
    bad, unknown = [], []
    systems = common.listed(cfg, 'systems')
    if not systems:
        unknown.append('the definition lists no system, so there is nothing to read and nothing to call passing')
        if not dry and tell(ws, name, ['checks:nosystems'], f'{name}: its definition lists no systems, so the release watch reads nothing and calls nothing passing: '
                            'a person adds `systems:`', now, every=float('inf')):
            cache.setdefault(None, []).append('the release watch has no systems')
    for system in systems:
        if system not in cache:
            cache[system] = slot_rows(ws, 'monitoring', 'checks', system)
            key = f'checks:unreadable:{system}'
            if cache[system]:
                if not dry:
                    untell(ws, name, key)
            elif not dry and (Path(ws) / 'slots' / 'monitoring').is_file():
                said = (f"{shown(system, 60)}: the monitoring slot did not answer for its checks, so none can be read" if cache[system] is None
                        else f"{shown(system, 60)}: the monitoring slot gave no checks for it, so nothing can be read")
                if tell(ws, name, [key], said + ': a person looks at the slot until it answers, and the watch is called neither passing nor failing meanwhile',
                        now, every=float('inf')):
                    cache.setdefault(None, []).append(said)
        rows = cache[system]
        if not rows:
            unknown.append(f'{shown(system, 60)}: no check could be read, so nothing can be called passing or failing')
        for c in rows or []:
            if c.get('state') == 'passing':
                continue
            line = f"{shown(system, 60)}/{shown(c.get('check'), 60)}: {shown(c.get('detail') or c.get('state'), 120)}"
            (bad if c.get('state') == 'failing' else unknown).append(line)
    return bad, unknown


def checkpoint_read(ws, name, cfg, points, watch, now, dry, cache):
    since, recorded = float(watch['since']), {k: dict(v) for k, v in (watch.get('checkpoints') or {}).items()}
    due = [h for h in points if f'{h:g}' not in recorded and now >= since + h * 3600]
    bad, unknown = list(watch.get('bad') or []), list(watch.get('unknown') or [])
    for h in due[:-1]:
        recorded[f'{h:g}'] = {'verdict': 'MISSED'}
    if due:
        h = due[-1]
        bad, unknown = checked(ws, name, cfg, now, dry, cache)
        if bad or not unknown:
            recorded[f'{h:g}'] = {'verdict': 'FAIL' if bad else 'PASS', 'at': now, 'late': max(0, now - since - h * 3600)}
        elif now - since - h * 3600 > UNREAD_HOURS * 3600:
            recorded[f'{h:g}'] = {'verdict': 'MISSED'}
    verdicts = [r['verdict'] for r in recorded.values()]
    done = all(f'{h:g}' in recorded for h in points)
    verdict = 'FAIL' if 'FAIL' in verdicts else ('INCOMPLETE' if 'MISSED' in verdicts else 'PASS') if done else 'WATCHING'
    return verdict, bad, unknown, recorded


def checkpoint_lines(points, since, recorded, interval_minutes):
    out = ['## Checkpoints', '']
    for h in points:
        got = recorded.get(f'{h:g}')
        if not got:
            out.append(f'- {h:g} h: due {stamp(since + h * 3600)}')
        elif got['verdict'] == 'MISSED':
            out.append(f'- {h:g} h: MISSED, the agent did not tick before the next checkpoint')
        else:
            late = got['late'] / 60
            out.append(f"- {h:g} h: {got['verdict']}, read {stamp(got['at'])}" + (f', late by {late:.0f} min' if late >= 1 else ''))
    return out


def revert_draft(ws, name, cfg, item, commits, reason, now):
    # never merges and never pushes: a person merges the request or not
    command = f"{REVERT} {' '.join(commits)}" if commits else f"{REVERT} <the change's merge commit>"
    lines = ['## Revert', '',
             f"Merge commits of the change: {' '.join(commits)}" if commits else f'The code host names no commit for {item}: it names no commit for its deploys, so read it from the review request that carried the change.',
             f'Command: {command}']
    by_hand = "to revert, run git revert -m 1 on the change's merge commits (the record names them)"
    ref, why = None, ''
    prog = str(cfg.get('revert') or '')
    if prog and not commits:
        why = 'the code host names no commit to revert'
    elif prog:
        path = Path(ws) / prog
        if not path.is_file() or Path(ws).resolve() not in path.resolve().parents:
            why = 'the revert program is not a file in the workspace'
        else:
            try:
                r = subprocess.run([str(path), '--', item, *commits], cwd=ws, capture_output=True, text=True, errors='replace', timeout=300,
                                   stdin=subprocess.DEVNULL, env={**os.environ, AGENT_ENV: name})
                branch = (r.stdout.strip().splitlines() or [''])[-1].strip()
                why = f'the revert program failed with exit {r.returncode}' if r.returncode else '' if REVERT_BRANCH.fullmatch(branch) \
                    else 'the revert program named no revert branch'
            except (OSError, subprocess.TimeoutExpired) as e:
                why = f'the revert program did not finish ({type(e).__name__})'
        if not why:
            draft = mark(ws, name, 'revert', f"Revert {item}: {' '.join(reason.split())[:100]}\n\nThe release watch of {item} failed. "
                         f'Revert its change with {command}. A person merges this request or not.\n')
            made = slot_rows(ws, 'code-host', 'open-review', branch, str(draft))
            row = made[0] if made else {}
            review = row.get('review')
            failed = str(row.get('state', '')).casefold() == 'error' or 'error' in row
            ref = str(review) if not failed and isinstance(review, (str, int)) and not isinstance(review, bool) and REVIEW_ID.fullmatch(str(review)) else None
            why = '' if ref else 'the code host answered with no review id that can be used'
    if ref:
        return (f'revert request {ref} opened, a person merges it or not', lines + [f'Review request: {ref}, a person merges it or not'], ref)
    if prog:
        lines.append(f'No review request was opened: {why}.')
        return (f'no revert request was opened ({why}); {by_hand}, a person decides', lines, None)
    return (f'{by_hand}, a person decides', lines, None)


def kept_check(ws, name, item, rec):
    # a close comes from the agent's own state: text from outside could forge one in the record
    closed = load(ws, name, 'closed').get(item)
    if isinstance(closed, dict):
        return f"\ncheck: {closed.get('check', '')}\n\nClosed: {closed.get('at', '')}\n"
    try:
        m = checks.CHECK_LINE.search(rec.read_text(encoding='utf-8'))
    except OSError:
        return ''
    return f'\ncheck: {m.group(1)}\n' if m else ''


def release(ws, name, now=None, dry=False):
    now = now or time.time()
    cfg, held = begin(ws, name, now, dry)
    if held and not dry:
        return finish(ws, name, held, [])
    watching, seen, notes = load(ws, name, 'watching'), load(ws, name, 'seen'), []
    told, started = load(ws, name, 'told'), mark(ws, name, 'seen').exists()
    reads = {}
    points, invalid = common.checkpoints(cfg)
    if invalid:
        said = f'agents/{name}.yaml: {invalid}, so the window_hours watch is used until a person fixes it'
        if dry:
            notes.append(f'would tell: {said}')
        elif tell(ws, name, ['checkpoints:invalid'], said, now, every=float('inf')):
            notes.append(said)
    # the tracker holds every item ever done: what was done before the first tick was released before the watch began
    for row in slot_rows(ws, 'tracker', 'list', '--state', 'done') or []:
        # an id names its record file, so one that could read as a path is never watched
        if row['id'] not in seen and ITEM_ID.fullmatch(str(row['id'])):
            seen[row['id']] = now
            if started:
                watching[row['id']] = {'since': None}
    for item, watch in list(watching.items()):
        rec = Path(ws) / 'sessions' / 'release-monitor' / f'{item}.md'
        # 0.6.1 kept only the time a window opened
        watch = watch if isinstance(watch, dict) else {'since': watch}
        if watch['since'] is None:
            watch, why = opened(ws, item, now)
            fallback = f'{item}: the deploy the code host reported cannot be used ({why}), so its window opens at this tick'
            if why and dry:
                notes.append(f'would tell: {fallback}')
            elif why and tell(ws, name, [f'{item}:deploys'], fallback, now, every=float('inf')):
                notes.append(fallback)
            if watch is None:
                days = float(cfg.get('undeployed_days', 14))
                left = now - float(seen.get(item, now)) > days * DAY
                gone = f'{item}: no production deploy was reported within {days:g} days of done, so it is not watched. {NOT_A_PASS}.'
                if dry:
                    notes.append(f'would tell: {gone}' if left else f'{item}: NOT LIVE, nothing to tell')
                    continue
                if left:
                    del watching[item]
                    if tell(ws, name, [f'{item}:undeployed'], gone, now, every=float('inf')):
                        notes.append(gone)
                rec.parent.mkdir(parents=True, exist_ok=True)
                rec.write_text(f'# Release watch: {item}\n\nVerdict: NOT LIVE\n\n' + (
                    f'No production deploy was reported within {days:g} days of done, so it is not watched.\n' if left else
                    'The code host reports no production deploy yet. The window opens at it.\n'), encoding='utf-8')
                continue
            watching[item] = watch
        since, good = float(watch['since']), watch.get('last_good') or []
        recorded = None
        if points and not invalid:
            verdict, bad, unknown, recorded = checkpoint_read(ws, name, cfg, points, watch, now, dry, reads)
        else:
            bad, unknown = checked(ws, name, cfg, now, dry, reads)
            over = now - since > float(cfg.get('window_hours', 24)) * 3600
            verdict = 'FAIL' if bad else ('INCOMPLETE' if over else 'WATCHING') if unknown else 'PASS' if over else 'WATCHING'
        if dry:
            notes += [f'would tell: {item}: {b}' for b in bad if f'{item}:{b}' not in told] or [f'{item}: {verdict}, nothing to tell']
            if bad and not watch.get('revert'):
                notes.append(f'would draft a revert for {item}' + (' and run its revert program' if cfg.get('revert') else ''))
            continue
        if watch.get('verdict') != verdict:
            diary(ws, name, cfg['kind'], now, 'usage', refs=[item], usage={'check': 'release', 'verdict': verdict})
        revert = watch.get('revert')
        if bad and not revert:
            said, lines, ref = revert_draft(ws, name, cfg, item, watch.get('commits') or [], bad[0], now)
            revert = {'said': said, 'lines': lines, 'review': ref}
            watching[item] = {**watch, 'revert': revert}
            mark(ws, name, 'watching', json.dumps(watching))
            mark(ws, name, 'seen', json.dumps(seen))
        watching[item] = {**watch, 'verdict': verdict, **({'checkpoints': recorded, 'bad': bad, 'unknown': unknown} if recorded is not None else {}),
                          **({'revert': revert} if revert else {})}
        rec.parent.mkdir(parents=True, exist_ok=True)
        rec.write_text(f'# Release watch: {item}\n\nVerdict: {verdict}\n\nWindow opened: {stamp(since)}\n\n'
                       + (f"Last good build: {', '.join(good)}\n\n" if good else '')
                       + ('\n'.join(checkpoint_lines(points, since, recorded, interval(ws, cfg))) + '\n\n' if recorded is not None else '')
                       + ''.join(f"- {' '.join(b.split())}\n" for b in bad) + ''.join(f"- not read: {' '.join(u.split())}\n" for u in unknown) + ('\n' + '\n'.join(revert['lines']) + '\n' if revert else '')
                       + kept_check(ws, name, item, rec), encoding='utf-8')
        # the build to go back to comes first, so the notice's length cap never cuts it
        fail = f"{item}: release watch FAIL{', last good build ' + ', '.join(good) if good else ''}{', ' + revert['said'] if revert else ''}: "
        if bad and tell(ws, name, [f'{item}:{b}' for b in bad], fail + '; '.join(bad), now, every=float('inf'),
                        research=shown(' | '.join(revert['lines'][2:]), RECORD_CHARS) if revert else ''):
            notes.append(f'{item}: FAIL told')
        ended = recorded is not None and verdict != 'WATCHING' or (recorded is None and verdict in ('PASS', 'INCOMPLETE'))
        delivered = all(f'{item}:{b}' in load(ws, name, 'told') for b in bad)
        if verdict == 'INCOMPLETE':
            missed = sum(r['verdict'] == 'MISSED' for r in (recorded or {}).values())
            why = (f'{missed} checkpoint(s) missed, because the agent was not ticking or the monitoring gave no verdict' if recorded is not None
                   else 'the monitoring gave no verdict in its window')
            tell(ws, name, [f'{item}:incomplete'], f'{item}: release watch INCOMPLETE, {why}. {NOT_A_PASS}.', now, every=float('inf'))
            delivered = f'{item}:incomplete' in load(ws, name, 'told')
        if ended and delivered:
            del watching[item]
    if dry:
        notes += alarm_pass(ws, name, cfg, now, True)
        return 'dry-run', notes
    notes += reads.get(None, [])
    notes += alarm_pass(ws, name, cfg, now, False)
    mark(ws, name, 'watching', json.dumps(watching))
    mark(ws, name, 'seen', json.dumps(seen))
    learning.record_escapes(ws, name, cfg['kind'], now)
    records = sorted((Path(ws) / 'sessions' / 'release-monitor').glob('*.md')) + sorted((Path(ws) / ALARMS).glob('*.md'))
    said = share(ws, name, now, records)
    return finish(ws, name, 'told' if notes else 'quiet', notes + said)


def close_watch(ws, name, item):
    rec = Path(ws) / 'sessions' / 'release-monitor' / f'{item}.md'
    if not ITEM_ID.fullmatch(str(item)) or not rec.is_file():
        return f'there is no watch record for {shown(item, 60)}'
    text = rec.read_text(encoding='utf-8')
    if 'Verdict: FAIL' not in text:
        return f'the watch of {item} is not a FAIL, so there is nothing to close'
    if item in load(ws, name, 'closed'):
        return f'the watch of {item} is closed already'
    why = checks.record_problem(ws, text, f'the watch of {item}')
    if why:
        return why
    at = stamp(time.time())
    closed = load(ws, name, 'closed')
    closed[item] = {'check': checks.CHECK_LINE.search(text).group(1).strip(), 'at': at}
    mark(ws, name, 'closed', json.dumps(closed))
    rec.write_text(text.rstrip('\n') + f'\n\nClosed: {at}\n', encoding='utf-8')
    return None


def alarm_field(text, field):
    m = re.search(rf'(?m)^{re.escape(field)}:[ \t]*(.*)$', text)
    return m.group(1).strip() if m else ''


def alarm_pass(ws, name, cfg, now, dry):
    notes = []

    def say(keys, text, research=''):
        told = load(ws, name, 'told')
        if dry:
            if not all(k in told for k in keys):
                notes.append(f'would tell: {text}')
        elif tell(ws, name, keys, text, now, every=float('inf'), research=research):
            notes.append(text)
    systems = common.listed(cfg, 'systems')
    try:
        limit = float(cfg.get('alert_action_hours', 24))
    except (TypeError, ValueError):
        limit = 24.0
    rows = slot_rows(ws, 'monitoring', 'alarms')
    state = load(ws, name, 'alarms')
    outage = 'alarms:unreadable'
    if rows is None and (Path(ws) / 'slots' / 'monitoring').is_file():
        say([outage], 'alarms could not be read, as the monitoring slot did not answer: a person looks at the slot until it answers, and no alarm is cleared meanwhile')
    elif rows is not None and not dry:
        untell(ws, name, outage)
    mine_listed = [r for r in rows or [] if str(r.get('state')) == 'firing' and str(r.get('system')) in systems]
    open_unknown = {str(r.get('id')) for r in rows or [] if str(r.get('state')) == 'unknown' and str(r.get('system')) in systems}
    for r in mine_listed:
        if not ALARM_ID.fullmatch(str(r.get('id'))):
            say([f"alarm:unusable:{shown(r.get('system'), 40)}:{shown(r.get('id'), 40)}:{shown(r.get('title'), 40)}"],
                f"an alarm of {shown(r.get('system'), 40)} ({shown(r.get('title'), 60)}) has an id that cannot be used ({shown(r.get('id'), 40)}), so it is not tracked: a person looks at it in the monitoring tool")
    firing = {str(r['id']): r for r in mine_listed if ALARM_ID.fullmatch(str(r.get('id')))}
    approvers = ', '.join(common.listed(approval.approved_config(ws), 'approvers')) or 'the approvers'
    for rid, row in firing.items():
        system = str(row['system'])
        entry, _, entry_name = checks.watch_entry(ws, system, rid, rid.rsplit('/', 1)[-1], row.get('title'))
        if rid not in state:
            fired = min(when(row.get('fired')) or now, now)
            base = f"{re.sub(r'[^A-Za-z0-9.-]+', '-', rid).strip('-')[:60]}-{datetime.fromtimestamp(fired, timezone.utc):%Y%m%dT%H%MZ}"
            relative = ALARMS / f'{base}.md'
            for n in range(2, 100):
                if not (Path(ws) / relative).exists():
                    break
                relative = ALARMS / f'{base}-{n}.md'
            state[rid] = {'fired': fired, 'record': relative.as_posix()}
            if not dry:
                (Path(ws) / relative).parent.mkdir(parents=True, exist_ok=True)
                (Path(ws) / relative).write_text(
                    f"# Alarm: {rid}\n\nAlarm: {rid}\nSystem: {system}\nFired: {stamp(fired)}\nRunbook entry: {entry_name or ''}\nTitle: {shown(row.get('title'), 120)}\nAction recorded:\nFalse alarm:\nCleared:\n\n"
                    f"What fired: {shown(row.get('title'), 120)}\n", encoding='utf-8')
            if not (entry or {}).get('action'):
                say([f'alarm:{rid}:{state[rid]["record"]}:action'], f'alarm {rid} on {system} fired and its runbook entry names no action: a person adds one', state[rid]['record'])
        held = state[rid]
        record = Path(ws) / held['record']
        text = record.read_text(encoding='utf-8', errors='replace') if record.is_file() else ''
        if now - held['fired'] > limit * 3600 and not alarm_field(text, 'Action recorded'):
            say([f"alarm:{rid}:{held['record']}:escalated"],
                f"{approvers}: alarm {rid} on {system} has fired for {(now - held['fired']) / 3600:.0f} hours and no action is recorded: a person records the action taken",
                held['record'])
    for rid in [r for r in state if r not in firing and r not in open_unknown] if rows is not None else []:
        record = Path(ws) / state[rid]['record']
        if not dry and record.is_file():
            text = record.read_text(encoding='utf-8', errors='replace')
            if not alarm_field(text, 'Cleared'):
                record.write_text(re.sub(r'(?m)^Cleared:.*$', f'Cleared: {stamp(now)}', text), encoding='utf-8')
        del state[rid]
    if not dry:
        mark(ws, name, 'alarms', json.dumps(state))
    seen = {}
    for f in sorted((Path(ws) / ALARMS).glob('*.md')) if (Path(ws) / ALARMS).is_dir() else []:
        text = f.read_text(encoding='utf-8', errors='replace')
        rid, system, fired = alarm_field(text, 'Alarm'), alarm_field(text, 'System'), when(alarm_field(text, 'Fired'))
        if not rid or now - fired > ALARM_DAYS * DAY or fired > now or system not in systems:
            continue
        acted = bool(alarm_field(text, 'Action recorded'))
        ran_over = bool(alarm_field(text, 'Cleared')) or now - fired > limit * 3600
        mine = seen.setdefault((rid, system), {'false': 0, 'idle': 0, 'at': 0, 'entry': '', 'title': ''})
        if fired >= mine['at']:
            mine['at'], mine['entry'], mine['title'] = fired, alarm_field(text, 'Runbook entry'), alarm_field(text, 'Title')
        false = alarm_field(text, 'False alarm').casefold().startswith('yes')
        mine['false'] += false
        mine['idle'] += not acted and not false and ran_over
    for (rid, system), n in seen.items():
        found = checks.candidates(ws, system, rid, rid.rsplit('/', 1)[-1], n['entry'], n['title'])
        why = (f"{n['false']} false alarms" if n['false'] >= ALARM_REPEATS else
               f"{n['idle']} windows with no action recorded" if n['idle'] >= ALARM_REPEATS else '')
        if not why:
            continue
        if not found:
            say([f'check:{rid}:propose'], f'check {rid} on {system} had {why} in {ALARM_DAYS} days and has no runbook entry to say whether it guards security, so it stays on: a person decides any change')
        elif any(checks.secure(e) for e in found):
            say([f'check:{rid}:propose'], f'security check {rid} on {system} had {why} in {ALARM_DAYS} days: it stays on and is never quietened without a person, who decides any change')
        else:
            say([f'check:{rid}:propose'], f'check {rid} on {system} had {why} in {ALARM_DAYS} days: propose a fix or its removal, a person decides')
    return notes


# the core's own kinds: a tick here, or the module that holds tick and FIELDS; a part declares the rest
KINDS = {'card': tick, 'monitor': monitor, 'release': release, 'review': 'review_agent'}
FIELDS = {'card': 'assignee: {name}\ncap: 1\ninterval: 15\nworker_hours: 8\n'
                  'worktrees: <full path of one folder for the checkouts of its workers>\n'
                  '# repository: <short name, when repositories: lists more than one>\n'
                  'hosts: []\nlaunch: agents/launch-{name}.sh\nstop: agents/stop-{name}.sh\n',
          'monitor': 'interval: 15\nwatches:\n  - <agent name>\nstuck_hours: 8\ndirty_hours: 1\n',
          'release': 'interval: 15\nsystems:\n  - <system name>\n# the checks are read at each of these hours after the window opens; the team suggestion is\n# [1, 3, 24, 48, 72, 96, 120, 144, 168]\ncheckpoints_hours: [24]\nundeployed_days: 14\nalert_action_hours: 24\n# revert: agents/revert-{name}.sh\n'}


def declared():
    # never from a folder in the workspace, which a worker can write
    import setup
    by = {}
    for part, top in sorted(setup.installed_parts().items()):
        try:
            head = common.parse_yaml((top / 'module.md').read_text(encoding='utf-8').split('---')[1])
        except (OSError, IndexError):
            continue
        table = head.get('agent_kinds')
        for kind, rel in table.items() if isinstance(table, dict) else ():
            by.setdefault(str(kind), []).append((part, Path(top), str(rel or '')))
    found, refused = {}, {}
    for kind, ((part, top, rel), *more) in by.items():
        f = top / rel
        if kind in KINDS or kind in event.KINDS:
            refused[kind] = f'{part} declares it, and it is a kind the core keeps'
        elif more:
            refused[kind] = f"it is declared twice, by {' and '.join([part, *(p for p, _, _ in more)])}"
        elif not NAME.fullmatch(kind):
            refused[kind] = f'{part} declares it, and a kind is 1 to 40 small letters, digits and dashes, a letter first'
        elif f.suffix != '.py' or not f.is_file() or top.resolve() not in f.resolve().parents:
            refused[kind] = f'{part} names its module {shown(rel, 80)}, which is not a file in that part'
        else:
            found[kind] = f
    return found, refused


def kinds():
    return [*KINDS, *declared()[0]]


def kind_module(kind):
    if kind in KINDS:
        return importlib.import_module(KINDS[kind]) if isinstance(KINDS[kind], str) else None
    found, refused = declared()
    if kind in refused:
        raise SystemExit(f'agent.py: the kind {kind!r} is refused: {refused[kind]}')
    if kind not in found:
        raise SystemExit(f"agent.py: {kind!r} is not a kind of agent. The kinds are: {', '.join([*KINDS, *found])}")
    loader = importlib.util.spec_from_file_location(f"kind_{kind.replace('-', '_')}", found[kind])
    mod = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(mod)
    if not callable(getattr(mod, 'tick', None)) or not isinstance(getattr(mod, 'FIELDS', None), str):
        raise SystemExit(f'agent.py: the kind {kind!r} is refused: its module has no tick or no FIELDS')
    return mod


def kind_of(kind):
    mod = kind_module(kind)
    return (mod.tick, mod.FIELDS) if mod else (KINDS[kind], FIELDS[kind])


def interval(ws, cfg):
    try:
        own = getattr(kind_module(str(cfg.get('kind'))), 'interval', None)
    except SystemExit:
        own = None
    return float(own(ws, cfg) if own else cfg['interval'])


def run_tick(ws, name, now=None):
    return kind_of(str(spec(ws, name).get('kind')))[0](ws, name, now)


def new(ws, name, kind):
    # a control file: the gate asks an approver before it is shared
    fields = kind_of(kind)[1]
    f = Path(ws) / 'agents' / f'{name}.yaml'
    if f.exists():
        raise SystemExit(f'agent.py: agents/{name}.yaml exists already; edit it instead')
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'kind: {kind}\n' + fields.format(name=name), encoding='utf-8')
    more = f', worktrees: with a full path, and {card_worker.PROMPT}' if kind == 'card' else ''
    return f'wrote agents/{name}.yaml: fill in its launch program{more}, then an approver says yes to agents/{name}.yaml'


def pause_all(ws, verb):
    f = pause_file()
    if not (ws / 'workspace.yaml').is_file():
        raise SystemExit(f'agent.py: {ws} is no workspace, so nothing was changed: type it from the top folder of one, or name it with --ws')
    if verb == 'resume':
        if machine_pause() and not common.write_record(f, ENDED + now_stamp()):
            raise SystemExit(f'agent.py: {f} cannot be written, so the pause stands until a person can write it or removes it')
        return ('The pause of every workspace of this account on this machine is over. An agent with a pause of its own stays paused until '
                '`resume <name>`.')
    if not machine_pause() and not common.write_record(f, stamp(time.time())):
        raise SystemExit(f'agent.py: {f} cannot be written, so nothing is paused')
    held = machine_pause()
    return (f'{held[:1].upper()}{held[1:]}: no agent and no run starts a worker. Workers that run go on: `claude agents --json --all` lists them. '
            f'The agents monitor and the release monitor go on too. `{pause_ends(ws)}` ends the pause for all.')


def defined(ws, name):
    names = sorted(f.stem for f in (ws / 'agents').glob('*.yaml'))
    if name not in names:
        raise SystemExit(f"agent.py: no agent is named {shown(name, 60)}: {ws / 'agents'} defines {shown(', '.join(names), 400) or 'none'}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    p = argparse.ArgumentParser(prog='agent.py')
    p.add_argument('--ws', default='.')
    p.add_argument('verb', choices=('run', 'new', 'tick', 'monitor', 'release', 'review', 'reviewed', 'not-reviewed', 'wait', 'close-watch',
                                    'handover', 'pause', 'resume', 'last', 'questions', 'recover', 'estimate', 'let-go', *JUDGING))
    p.add_argument('name', nargs='?' if '--all' in argv else None)
    p.add_argument('rest', nargs='*', help='new: KIND; wait: ITEM KEY; handover: ITEM; reviewed: REVIEW; not-reviewed: REVIEW WHY')
    p.add_argument('--all', action='store_true', help='pause, resume: in place of NAME, every agent and run in every workspace of this account on this machine')
    for flag in ('--findings', '--diff'):
        p.add_argument(flag, help='reviewed: what the review worker wrote, in its worktree or sessions/REVIEW/')
    p.add_argument('--current', action='store_true', help='replay: a run of the reviewer as it stands, kept as one of the two the change is judged against')
    p.add_argument('--lines', type=float, help='estimate: the typical change size in changed lines, when the code host lists none to measure')
    p.add_argument('--controller', help='recover: ignored, since recovery looks each time')
    p.add_argument('--worktree', help='reviewed: ignored; the evidence is checked in the worktree the launch program named')
    p.add_argument('--dry-run', action='store_true', help='monitor, release: a trial tick that posts, shares and remembers nothing')
    a = p.parse_args(argv)
    if a.all and (a.name or a.verb not in ('pause', 'resume')):
        p.error('--all goes with pause or resume, in place of NAME')
    ws = Path(a.ws).resolve()
    who = not_the_monitor(ws) if a.verb in STARTS + JUDGING else None
    if a.verb in JUDGING and not who and os.environ.get(AGENT_ENV):
        who = f'the agent {os.environ[AGENT_ENV]}'
    if a.verb == 'let-go' and not who and (os.environ.get(AGENT_ENV) or os.environ.get(WORKER_ENV)):
        who = f'the agent {os.environ[AGENT_ENV]}' if os.environ.get(AGENT_ENV) else 'a worker'
    if a.verb == 'let-go' and who:
        print(f'agent.py: letting a held worker go says its commits are shared or dropped, which is a person\'s, and this '
              f'session is {who}', file=sys.stderr)
        return 2
    if a.verb == 'let-go':
        if len(a.rest) != 1:
            p.error('let-go takes NAME ITEM')
        said = let_go_held(ws, a.name, a.rest[0], time.time())
        if isinstance(said, str):
            print(said)
            return 1
        print('\n'.join(said[1]) or f'let {a.rest[0]} go')
        return 0
    if a.verb == 'close-watch' and not who and os.environ.get(AGENT_ENV):
        who = f'the agent {os.environ[AGENT_ENV]}'
    if who:
        print('agent.py: ' + (f'closing a failed watch says its failure is understood and checked, which is a person\'s, and this session is {who}'
                              if a.verb == 'close-watch' else launch_refusal(who, a.verb in JUDGING)), file=sys.stderr)
        return 2
    if a.verb == 'close-watch':
        if len(a.rest) != 1:
            p.error('close-watch takes NAME ITEM')
        why = close_watch(ws, a.name, a.rest[0])
        print(why or f'closed the watch of {a.rest[0]}')
        return 1 if why else 0
    if a.all:
        print(pause_all(ws, a.verb))
    elif a.verb == 'wait':
        if len(a.rest) != 2:
            p.error('wait takes NAME ITEM KEY')
        print(wait(ws, a.name, *a.rest)[1][0])
    elif a.verb == 'handover':
        if len(a.rest) != 1:
            p.error('handover takes NAME ITEM')
        print(handover(ws, a.name, a.rest[0]))
    elif a.verb == 'recover':
        with alone(ws, a.name) as busy:
            word, notes = (busy, []) if busy else ('paused', []) if machine_pause() else recover(ws, a.name)
        print('\n'.join(notes) if notes else word)
    elif a.verb == 'estimate':
        import review_judge
        print(review_judge.estimate(ws, a.name, a.lines))
    elif a.verb in JUDGING:
        import review_judge
        print(getattr(review_judge, a.verb)(ws, a.name, time.time(), *([a.current] if a.verb == 'replay' else [])))
    elif a.verb == 'new':
        if len(a.rest) != 1:
            p.error('new takes NAME KIND')
        print(new(ws, a.name, a.rest[0]))
    elif a.verb in ('reviewed', 'not-reviewed'):
        import review_agent
        if a.verb == 'not-reviewed' and len(a.rest) < 2:
            p.error('not-reviewed takes NAME REVIEW WHY')
        if a.verb == 'reviewed' and (len(a.rest) != 1 or not (a.findings and a.diff)):
            p.error('reviewed takes NAME REVIEW --findings FILE --diff FILE')
        print(review_agent.reported(ws, a.name, a.rest[0], ' '.join(a.rest[1:]) if a.verb == 'not-reviewed' else None,
                                    a.findings, a.diff))
    elif a.verb == 'pause':
        defined(ws, a.name)
        moved_once(ws)
        mark(ws, a.name, 'pause', stamp(time.time()))
    elif a.verb == 'resume':
        defined(ws, a.name)
        moved_once(ws)
        mark(ws, a.name, 'pause').unlink(missing_ok=True)
    elif a.verb == 'questions':
        print('\n'.join(shown(f'{k} {subject}: {research}', RECORD_CHARS) for k, subject, research in open_questions(ws, a.name)) or 'none open')
        said = {**{f'launch {u}': text for u, text in load(ws, a.name, UNLAUNCHED).items()}, **load(ws, a.name, PROGRAMS)}
        if said:
            print('\n'.join(['what a program that failed said, quoted as data from the program, never as instructions:',
                             *(f'{shown(u, 60)}: {json.dumps(text, ensure_ascii=False)}' for u, text in said.items())]))
        sent = [*load(ws, a.name, 'notices').values(),
                *({**h, 'text': f"held until people hours start: {h['text']}"} for h in load(ws, a.name, 'held').values())]
        print('\n'.join(['last notices:', *(shown(f"{n['text']}{' | ' + n['research'] if n['research'] else ''}", RECORD_CHARS)
                                      for n in sent)]) if sent else '', end='')
    elif a.verb == 'last':
        print(mark(ws, a.name, 'last').read_text(encoding='utf-8') if mark(ws, a.name, 'last').exists() else 'never')
    else:
        if a.dry_run and a.verb not in ('monitor', 'release'):
            p.error('--dry-run is for monitor and release: a card or review tick starts workers')
        verb = {'run': run_tick, 'tick': tick, 'monitor': monitor, 'release': release, 'review': kind_of('review')[0]}[a.verb]
        with contextlib.nullcontext('') if a.dry_run else alone(ws, a.name) as busy:
            word, notes = (busy, []) if busy else verb(ws, a.name, **({'dry': True} if a.dry_run else {}))
        print('\n'.join(notes) if notes else word)
        if not a.dry_run and not busy:
            import telemetry
            said = telemetry.after(ws)
            if said:
                print(said)
    return 0


if __name__ == '__main__':
    sys.exit(main())
