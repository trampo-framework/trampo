#!/usr/bin/env python3
"""The timed loop an unattended agent runs: one tick, deterministic, with the decisions in code and the thinking in a launched worker.

  agent.py --ws W run NAME        one tick of agent NAME, of the kind agents/NAME.yaml names; what a timer runs
  agent.py --ws W new NAME KIND   write agents/NAME.yaml with the fields KIND takes and their defaults
  agent.py --ws W tick|monitor|release|review NAME
                                  one tick of the card agent, agents monitor, release monitor or review agent NAME
  agent.py --ws W reviewed NAME REVIEW --findings FILE --diff FILE
  agent.py --ws W not-reviewed NAME REVIEW WHY   a review worker's last word (review_agent.py)
  agent.py --ws W freeze|replay|judge NAME [--current]
                                  judge a change to the reviewer before it lands (review_judge.py): a person's verbs, never a worker's
  agent.py --ws W monitor|release NAME --dry-run
                                  a trial tick: prints what it would tell; posts, shares and remembers nothing
  agent.py --ws W handover NAME ITEM  a card worker's last word: its commit, proof or question are files in sessions/ITEM/,
                                  and the next tick does every outward act from them (outward.py)
  agent.py --ws W wait NAME ITEM KEY   a worker's own word that ITEM waits on the answer to the question it asked as KEY
  agent.py --ws W recover NAME --controller ID
                                  once per controller start: resume each worker the runtime no longer runs from its recorded session
  agent.py --ws W close-watch NAME ITEM  close a failed release watch: its record needs a `check:` line (checks.py)
  agent.py --ws W pause NAME      stop NAME's ticks until `resume`; a person's switch
  agent.py --ws W resume NAME
  agent.py --ws W last NAME       the one word the last tick left
  agent.py --ws W questions NAME  each question still open, with the paths and ids it rests on (its research), then its last 20 notices in full
                                  and what it holds until people hours start

agents/NAME.yaml:
  kind: card | monitor | release | review, or a kind an installed part declares (`declared`), such as findings
  assignee: the tracker name the agent's items are assigned to, and for a review agent the name the code host shows on its
            comments (default NAME)
  cap: most units worked at once (default 1)
  interval: minutes between ticks (default 15)
  launch: a program in the workspace that starts one worker for a unit (args: UNIT), run by the tick
  review_minutes / intake_hours / max_comments: (review) see review_agent.py
  replay / replay_minutes / judges / judge_minutes: (review) the programs that replay the held-out set and grade it, see review_judge.py
  watches: (monitor) one agent name per line
  stuck_hours / dirty_hours: (monitor) limits, default 8 and 1
  claim_hours: (monitor) a claim taken this many hours before its holder's last tick is told to a person once (default 8)
  systems / window_hours: (release) the systems whose checks are read, and how long an item is watched after it is done (default 24)
  checkpoints_hours: (release) a sorted list of hours after the window opens: the checks are read at each, and it replaces window_hours
  revert: (release) a program in the workspace that prepares a revert branch (args: ITEM COMMIT...); a failed watch opens a review request for it
  alert_action_hours: (release) how long an alarm may fire with no action recorded before the approvers are told (default 24)
  undeployed_days: (release) how long a done item waits for the production deploy the code host reports before it is left
                   unwatched and a person told (default 14); only with the code host's deploys step

The foundation every agent goes through: `begin` (definition, beat, pause), `start` (one worker under the cap), `tell`
(a person told at most once per subject per window), `question` and `replies` (a question whose answer is read from the
ask slot's records), `item_rows` (a read of the tracker), `ledger`, `diary` (the agent's one ledger a day), `candidate`
(a memory entry a person accepts or declines), `share` and `finish`. A kind is a tick function, here or in a core module
named in KINDS, or a module a part declares under agent_kinds: in its module.md, with the fields its definition takes.
Workers of the card agent and the findings agents share one pool when the team sets run: pool, items first (`start`,
`room`). The contract is in docs/agents.md.

The card agent picks up items assigned to it (never one whose approval colour is Red on either side: it skips it and tells a
person once, colours.py), claims an open one, starts a worker through `launch` while under the cap, and
records its tick. Its worker writes no outward state: the tick shares the commit the worker hands over, deploys it to the test
environment under that environment's lock, posts the proof and the question, and moves the item to ready for release. It never
merges, approves, moves an item to done, reads production or creates an item: this script has no code path that does, and the
slots' own rules refuse the rest. A tick with nothing to do writes one word to
.trampo/agents/agent-NAME.last and prints nothing else.
"""
import argparse
import hashlib
import importlib
import importlib.util
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import approval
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
from run import ITEM_ID, WORKER_ENV, collides, credential_env, credentials_unproven, old_python, ported, slot_rows, worker_config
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
    """Where every file an agent keeps lives: beside .trampo/state, which a worker's sandbox may write, never inside it."""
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
    """A review's launch worktree is where its evidence is read from, and a worker could have written this copy: the review
    loses it, so its evidence is never read from a folder a worker chose."""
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
    """Copied into fresh files, never moved: a moved link or hard link would carry a file a worker chose into the agent's."""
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
STATE += ('held', 'alarms', 'closed', 'opened', 'retry')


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
    """The agent's state as the team's repository carries it, for a monitor that runs in another clone."""
    f = Path(ws) / 'sessions' / 'agents' / f'{name}.json'
    try:
        state = json.loads(f.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    return f, state if isinstance(state, dict) else {}


def synced(ws):
    """(sync.py's exit code, what it printed): 0 with nothing to sync with, None when it ran out of time."""
    if common.storage_of(ws) != 'git' or not common.git(ws, 'remote', 'get-url', 'origin')[0]:
        return 0, ''
    try:
        r = subprocess.run([sys.executable, '-B', str(SYNC), str(ws), '--no-wait'], capture_output=True, text=True, errors='replace', timeout=SYNC_SECONDS)
    except subprocess.TimeoutExpired:
        return None, f'sync.py gave no answer in {SYNC_SECONDS} seconds'
    return r.returncode, r.stdout + r.stderr


def level(ws):
    """Bring this clone level with the team's copy, when it has one. A failure is the caller's to mention, never to stop on."""
    return synced(ws)[0] == 0


COMMIT_SECONDS = 60


def committed(ws, args):
    """True when the git call succeeded, False when it failed, None when it ran past COMMIT_SECONDS: then it and everything
    it started are killed, and the index lock it left is removed."""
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
    """Write the agent's state into the tracked file and send it: one commit for a tick that changed something, none
    for one that did not. The beat alone is shared once an hour. Every claim the agent holds for a unit that left its
    pool is released first: at ready, at a park and at a takeover alike."""
    freed = {}
    outward.release(ws, holder=f'agent {name}', keep=set(load(ws, name, 'pool')), hold=freed)
    f, old = shared(ws, name)
    state = {'pool': load(ws, name, 'pool'), 'waits': load(ws, name, 'waits'), 'paused': mark(ws, name, 'pause').exists()}
    if {k: old.get(k) for k in state} != state or now - when(old.get('beat')) >= BEAT_SHARED:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({**state, 'beat': stamp(now)}, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    if common.storage_of(ws) != 'git':
        return []
    paths = [str(p) for p in (f, *also, day_file(ws, name, now)) if Path(p).exists()] + list(freed)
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
    """`share` plus every runbook a promotion left uncommitted; the notes name each one it could not share."""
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
    """Every unit whose sessions/<unit>/ this agent's workers may write: working, waiting on an answer, or launched and not
    yet stopped. Damaged when a state file cannot be read."""
    return {u for suffix in ('pool', 'waits', 'launched') for u in load(ws, name, suffix)}


TAIL_LINES = 20


def program(ws, cfg, field, item, env=None):
    """(True, the last line it printed) when the team's program ran, else (False, why)."""
    why = collides(ws, item, agent=cfg['name'])
    if why:
        return False, why
    prog = Path(ws) / str(cfg.get(field) or '')
    if not cfg.get(field) or not prog.is_file():
        return False, f'the agent definition names no {field} program in the workspace'
    if field == 'launch':
        record(ws, cfg['name'], item, None)  # a launch that fails or is cut off may still have opened a session
    r = subprocess.run([str(prog), '--', item], cwd=ws, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                       env=env)
    if r.returncode == 0:
        tail = [l[:4096] for l in r.stdout.strip().splitlines()[-TAIL_LINES:]] or ['']
        lines = tail[-2:]
        cfg['printed'], cfg['tail'] = lines, tail
        return True, lines[-1]
    return False, shown((r.stderr or r.stdout).strip(), NOTICE_CHARS)


def launch_env(ws, name, read=False):
    """What a launch program is given: the tick's own environment with run: credential_env, or for a read worker without it."""
    scoped = credential_env(worker_config(ws))[0]
    return {**({k: v for k, v in os.environ.items() if k not in scoped} if read else {**os.environ, **scoped}), AGENT_ENV: name}


def launch(ws, cfg, item, ports=(), brief=None, extra=None):
    """Run the definition's launch program for one unit. With a brief, its worker is a read worker (reader.py): the program
    gets the line that starts one in TRAMPO_START, and no variable of run: credential_env, even one this tick holds. `extra`
    is more variables for a worker that is not a read worker: a resume's id and its interrupted line."""
    if brief is None:
        return program(ws, cfg, 'launch', item, env={**launch_env(ws, cfg['name']), **ported(ports), **(extra or {})})
    import reader
    env = launch_env(ws, cfg['name'], read=True)
    ok, said = program(ws, cfg, 'launch', item, env={**env, 'TRAMPO_START': reader.start(ws, item, brief, kept(ws) / 'workers')})
    return ok, said if ok else reader.refusal(said)


AGENT_ENV = 'TRAMPO_AGENT'
STARTS = ('run', 'tick', 'monitor', 'release', 'review', 'pause', 'resume', 'recover', 'close-watch')
JUDGING = ('freeze', 'replay', 'judge', 'benchmark')
QUIET_VERBS = ('new', 'reviewed', 'not-reviewed', 'wait', 'handover', 'last')


def claiming(ws, who):
    """[(file stem, its definition, or None when it cannot be read)] of every agent definition that names `who`."""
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
    """Who the caller is when it may not start, stop, pause or schedule an agent, else None (a person, or the agents
    monitor). The variable a tick gives its worker decides first: the runtime started with it, outside the clone. Then the
    mark a dispatched or read worker's settings give it; then, for a session, the identity its clone declares. What no one
    definition proves to be the monitor is not the monitor. The permission mode decides nothing: a person may run in any."""
    import reader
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
    """The tracker name of the agent this clone acts as, by the identity it declares, or None in a person's clone."""
    who = common.identity(ws)
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')) if who else []:
        try:
            cfg = spec(ws, f.stem)
        except (OSError, ValueError, SystemExit):
            continue
        if common.same(who, cfg['assignee']) or common.same(who, f.stem):
            return str(cfg['assignee'])
    return None


def not_ours(ws, assignee, item):
    """Why the agent `assignee` must not write to this item now, read again from the tracker at the moment of the write, or
    None. A person's takeover holds from the moment they make it, not from the next tick that stops the worker."""
    rows = slot_rows(ws, 'tracker', 'read', str(item)) if ITEM_ID.fullmatch(str(item)) else None
    if not rows:
        return f'{shown(item, 60)} could not be read again from the tracker, so nothing is written to it'
    held, state = str(rows[0].get('assignee') or ''), str(rows[0].get('state') or '')
    if not common.same(held, assignee):
        return f"{shown(item, 60)} is assigned to {shown(held or 'nobody', 60)} now, not to {assignee}, so nothing is written to it"
    if state not in AGENT_STATES:
        return f'{shown(item, 60)} is at {shown(state, 40)}, where an agent writes nothing'
    return None


def written(ws, cfg, verb, item, *rest):
    """(rows, None) of one write to a tracker item, or (None, why): the only way agent code writes to the tracker."""
    why = not_ours(ws, cfg['assignee'], item)
    if why:
        return None, why
    rows = slot_rows(ws, 'tracker', verb, str(item), *rest)
    return rows, None if rows is not None else 'the tracker refused it'


def begin(ws, name, now, dry=False):
    """Every tick opens here: its definition, the beat the monitor reads, and why it must not act: 'damaged' when a state
    file cannot be read (a person is told once), 'paused' when a person paused it, else None."""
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
        if mark(ws, name, 'pause').exists():
            return cfg, 'paused'
        if not dry:
            release_held(ws, name, now)
            tell_skipped(ws, name)
            opened = load(ws, name, 'opened')
            for unit in set(load(ws, name, 'sessions')) - set(opened):  # started by an earlier version
                record(ws, name, unit, recorded(ws, name, unit))
        return cfg, None
    if not dry and not told.exists() and notify(ws, name, 'stopped, and acts on nothing until a person repairs or removes the '
                                                          'saved state it cannot read. Removing it forgets what it held.',
                                                ' '.join(bad)):
        mark(ws, name, 'damaged', stamp(now))
    return cfg, 'damaged'


def tell_skipped(ws, name):
    """Tell a person of each skipped ledger file once for all agents here, and again when it was mended and breaks anew."""
    skipped, f = set(common.skipped_files(common.load_events(ws)[1])), kept(ws) / 'ledger-skipped'
    told = set(f.read_text(encoding='utf-8').splitlines()) if f.is_file() else set()
    if skipped - told and not notify(ws, name, 'a ledger file cannot be read and is skipped. Until a person mends it no runbook text is '
                                     'promoted and no merge yes counts. The health check names the file and what to do.', min(skipped - told)):
        skipped &= told
    if skipped != told:
        f.write_text('\n'.join(sorted(skipped)), encoding='utf-8')


def start(ws, cfg, pool, unit, now, lane=None, brief=None):
    """One worker for one unit through the definition's launch program; the unit holds a place under the cap, and in the
    one worker pool when the agent's workers share it (`lane`). With a brief it is a read worker, which needs no port.
    Nothing starts while the worker credentials are not proven."""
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
    why = restart_held(ws, cfg, unit, now)
    if why:
        return False, why
    ok, said = launch(ws, cfg, unit, ports, brief)
    if ok:
        pool[unit] = stamp(now)
        spawned(ws, cfg, unit, said, now)
    return ok, said


SESSION_ID = re.compile(r'[A-Za-z0-9][\w.-]{0,127}')
FULL_ID = re.compile(r'(?<![\w/.-])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![\w/-]|\.\w)')
SHORT_ID = re.compile(r'(?<![\w/.-])[0-9a-f]{8,}(?![\w/-]|\.\w)')


def printed_session(lines):
    """The session id in what a launch program printed: a full UUID when one is there, else a short id of 8 or more hex
    characters standing as its own word, else a last line that is itself an id. Later lines win over earlier ones."""
    text = '\n'.join(lines)
    for pattern in (FULL_ID, SHORT_ID):
        found = pattern.findall(text)
        if found:
            return found[-1]
    return lines[-1] if lines and SESSION_ID.fullmatch(lines[-1]) else None


def listed(ws):
    """(the runtime's background sessions, why not): rows is None when the list cannot be read."""
    return runtime.sessions(runtime.of(worker_config(ws)))


def recorded(ws, name, unit):
    """The session of the unit's last start or resume, kept after its place and its claim are gone; '' when it is not known."""
    opened = load(ws, name, 'opened')
    return opened[unit] if unit in opened else (load(ws, name, 'sessions').get(unit) or {}).get('session') or ''


def record(ws, name, unit, session):
    """The one writer of a unit's session, in `opened` and in its worker claim: unknown when it has not the shape of an id."""
    session = session if runtime.is_id(session) else None
    claims.update(ws, 'worker', f'item:{unit}', unit, session=session)
    mark(ws, name, 'opened', json.dumps({**load(ws, name, 'opened'), unit: session or ''}))


class Held(str):
    """The note of an act held back, which the next tick tries again."""


def left(ws, name, unit, act, why, now, research='', command=''):
    """Tell a person, once a day, that the unit's worker was left alone, why, and what settles it, unless `command` is None."""
    ends = 'Close that session and the agent goes on.' if why == runtime.OPEN else (
        'The id that would stop it may be that of the worker that goes on, so no command is given.' if command is None else
        'If that worker is over, the command in the research line settles it.')
    text = f'{unit}: {why}, so its worker was not {act}. {ends}'
    command = '' if why == runtime.OPEN or command is None else f"`{command or f'agent.py --ws <workspace> let-go {name} {unit}'}` "
    tell(ws, name, [f'left:{act}:{unit}'], text, now, research=f'{command}(session: {research or "unknown"})')
    return Held(text)


def judged(ws, name, unit):
    """(answer, why, row, research) of `runtime.may_act` for the unit's last recorded start, on a list read now."""
    (rows, unread), session = listed(ws), recorded(ws, name, unit)
    answer, why = runtime.may_act(rows, session)
    # with no id to look for, a list with no person's row still proves that no person has it open
    if rows is not None and not runtime.is_id(session) and all(r['who'] == 'agent' for r in rows):
        answer = 'yes'
    return answer, why, runtime.find(rows, session), unread or session


def held_back(ws, name, unit, act, now, state=None):
    """Why the agent must not act on the unit's session now, or None; `state` is the one that called for the act."""
    answer, why, row, research = judged(ws, name, unit)
    if answer != 'yes':
        return left(ws, name, unit, act, why, now, research)
    return Held(f'{unit}: its worker went on meanwhile, so it was not {act}.') if state and (row or {}).get('state') != state else None


def begun(ws, name, unit):
    """Whether a start of the unit is on record, whatever id it left."""
    return any(unit in load(ws, name, suffix) for suffix in ('opened', 'sessions', 'pool', 'retry'))


def restart_held(ws, cfg, unit, now):
    """`held_back` for a unit's next worker; never a first one, nor under a runtime with no list, where none would ever start."""
    known = runtime.of(worker_config(ws)) == 'claude' and begun(ws, cfg['name'], unit)
    return held_back(ws, cfg['name'], unit, 'replaced', now) if known else None


def prune(ws, name, over):
    """Forget the recorded start of each unit that is `over`."""
    opened = load(ws, name, 'opened')
    if any(map(over, opened)):
        mark(ws, name, 'opened', json.dumps({u: s for u, s in opened.items() if not over(u)}))


def spawned(ws, cfg, unit, said, now):
    """Keep the runtime's session id the launch program printed, as the runtime's list names it in full when the list can,
    beside the worker's place and in its worker claim, and say it in the agent's day ledger. A program that printed no id
    leaves the session unknown, which the line says."""
    session = printed_session(cfg.get('tail') or [said])
    name = cfg['name']
    row = runtime.find(listed(ws)[0], session) if session else None
    session = row['session'] if row else session
    record(ws, name, unit, session)
    mark(ws, name, 'sessions', json.dumps({**load(ws, name, 'sessions'), unit: {'session': session, 'at': stamp(now)}}))
    diary(ws, name, cfg['kind'], now, 'spawn', refs=[unit], **({'worker': session} if session else {'note': 'session unknown'}))


PRICED = ('input', 'output', 'cache_read', 'cache_write', 'cache_write_1h')


def cost_of(ws, models):
    """What `models` (each one's tokens) cost at the prices the team set under prices: in workspace.yaml, one line per model
    giving its dollars per million tokens for input, output, cache read and cache write, in that order, and optionally a
    fifth figure for a 1-hour cache write: with four, every write is priced at the cache write figure. None when any model
    it used has no such line: nothing is priced by guess."""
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
    """The one usage line of a worker that ended, in the agent's day ledger: its session, the tokens and the minutes its own
    transcript gives, and a cost when the team set prices. A worker whose transcript is not found is said so, with the minutes
    since its launch. The path, or None when the agent kept no record of this worker."""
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
        usage = {'session': session, 'transcript': 'not found', 'minutes': max(0, round((now - since) / 60))}
    return diary(ws, name, kind, now, 'usage', refs=[unit], usage={**more, **usage})


def quiet_for(rec, now):
    """Seconds since the last line of the worker's own transcript, or None when its session or transcript is not known."""
    text = common.pinned_transcript((rec or {}).get('session')) if (rec or {}).get('session') else None
    got = common.transcript_numbers(text) if text else None
    return max(0, now - got['last']) if got else None


def settle(ws, name, cfg, pool, now):
    """A usage line for each worker the agent kept a session for whose place has left the pool: the ledger files written."""
    return [f for unit in sorted(set(load(ws, name, 'sessions')) - set(pool)) for f in [measured(ws, name, cfg['kind'], unit, now)] if f]


def bound_tree(ws, unit):
    """The checkout `run.py dispatch` tied to this item in this workspace on this machine, or None."""
    here = os.path.realpath(ws)
    trees = [Path(str(b.get('worktree'))) for b in common.bindings() if os.path.realpath(str(b.get('workspace'))) == here and b.get('item') == unit]
    return next((t for t in reversed(trees) if t.is_dir()), None)


def unshared(tree):
    """How many commits the checkout's branch holds that its upstream does not, or that no remote holds when it has no
    upstream; None when git cannot say."""
    ok, out = common.git(tree, 'rev-list', '--count', '@{u}..HEAD')
    if not ok:
        ok, out = common.git(tree, 'rev-list', '--count', 'HEAD', '--not', '--remotes')
    return int(out) if ok and out.isdigit() else None


def let_go(ws, name, cfg, units, now, skip=(), released=()):
    """Stop each ended worker in `units` through the launch program's `stop`, unless its checkout holds commits its upstream
    does not: those are never removed, a blocker row names the item and the count, and a person is told once. A row clears,
    and the worker is stopped, once the commits are shared. A worker with no readable binding is held under its own row
    while a file named as a binding cannot be read. A held worker is let go only on evidence: its checkout reads again, or
    a person's word through `let-go` (the units in `released`); a binding that went away proves nothing about its commits.
    (the ledger and record files written, the notes)"""
    held, day, wrote, notes = load(ws, name, 'blockers'), stamp(now)[:10], [], []
    before = json.dumps(held, sort_keys=True)
    log = lambda ev, **fields: wrote.append(diary(ws, name, cfg['kind'], now, ev, **fields))
    # a held unit is seen again only through its open row: an ended unit reaches here once
    open_rows = {k.partition(':')[2] for k, b in held.items() if k.startswith(('unshared:', 'unread:')) and not b['cleared']}
    unread = [f for f in common.unread_bindings() if common.BINDING_NAME.fullmatch(f.name)]
    retry, pool = load(ws, name, 'retry'), load(ws, name, 'pool')
    again = {u for u, act in retry.items() if act == 'stop' and u not in pool}
    for unit in sorted((set(units) | open_rows | again | set(released)) - set(skip)):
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
        why = held_back(ws, name, unit, 'stopped', now)
        if why:
            notes.append(why)
            retry[unit] = 'stop'
            continue
        ok, said = program(ws, cfg, 'stop', unit)
        if ok:
            notes.append(f'{unit}: its worker ended and was stopped')
        else:
            tell(ws, name, [f'unstopped:{unit}'], f'{unit}: its worker ended and was not stopped ({shown(said, 120)}). It may still be '
                 'running: stop it by hand.', now, every=float('inf'))
    mark(ws, name, 'retry', json.dumps(retry))
    if json.dumps(held, sort_keys=True) != before:
        mark(ws, name, 'blockers', json.dumps(held))
        wrote += records.write(ws, name, {'blockers.md': records.blockers(held, name)})
    return wrote, notes


def let_go_held(ws, name, item, now):
    """A person's word that the held worker of `item` has no commits left to keep: its hold rows clear and it is stopped.
    Refused when nothing holds it, or when its checkout reads and still holds commits its upstream does not. A worker whose
    session cannot be told is forgotten and never stopped, so the item's next one can start."""
    held, cfg = load(ws, name, 'blockers'), spec(ws, name)
    answer, why, _, _ = judged(ws, name, item)
    if answer == 'no':
        return f'{item}: {why}: close it first'
    unsure = answer == 'unsure' and begun(ws, name, item)
    kept_back = any(k in held and not held[k]['cleared'] for k in (f'unread:{item}', f'unshared:{item}'))
    if not unsure and not kept_back:
        return f'there is no hold on {shown(item, 60)} to let go'
    tree = bound_tree(ws, item) if kept_back else None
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
        for suffix in ('opened', 'pool', 'launched', 'retry'):
            mark(ws, name, suffix, json.dumps({u: v for u, v in load(ws, name, suffix).items() if u != item}))
        claims.release(ws, item=item, kinds=('worker',))
        notes.append(f'{item}: its earlier worker is let go and was not stopped: if it still runs, stop it by hand')
    return None, notes


def plural(n, noun):
    return f"{n} {noun}{'s' * (n != 1)}"


def pool_sizes(ws):
    """(the one worker pool's size, the most of it items take) as the team agreed them under run: in workspace.yaml, or
    (None, None) when it sets no pool. Items may take the whole pool unless `items` says less."""
    cfg = worker_config(ws)
    size, items = cfg.get('pool'), cfg.get('items')
    if not (isinstance(size, int) and size > 0):
        return None, None
    return size, items if isinstance(items, int) and 0 <= items <= size else size


def places(ws):
    """{lane: places held} in the one worker pool now, every copy's, as the shared claims say."""
    return Counter(str(r.get('key')).partition(':')[0] for _, r in claims.shared(ws) if r.get('kind') == 'worker')


def items_room(ws):
    """Whether an item may take one more place in the pool: always while the team sets no pool."""
    size, items = pool_sizes(ws)
    return size is None or places(ws)['item'] < items


def room(ws, cfg, pool):
    """How many more workers an agent whose units are not items may start now: items first, so the pool's size less
    every place held; with no pool set, its own cap less its workers."""
    size = pool_sizes(ws)[0]
    return int(cfg['cap']) - len(pool) if size is None else size - sum(places(ws).values())


def place(ws, cfg, unit, lane):
    """None when the unit's worker holds a place in the one pool now, or there is no pool or lane; else why it holds none.
    An item's place is its own; the other lanes take numbered places, so two copies never fill one."""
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
    """NO_PYTHON while it holds, told to a person once with the path kept for `questions`, else empty."""
    old = old_python(launch_env(ws, name, read), ws)
    told_until(ws, name, OLD_PYTHON, old and f'{name} claims and starts nothing until its workers\' hooks find Python 3.12 or later', now,
               research=old or '')
    return NO_PYTHON if old else ''


def proven_or_told(ws, name, now, read=False):
    """Why no worker may be claimed for now, each reason told to a person once until it no longer holds; empty when none does."""
    unproven = credentials_unproven(ws)
    told_until(ws, name, UNPROVEN, unproven and f'{name} claims and starts nothing until the worker credentials are proven, as '
               f'{len(unproven)} credential check{"s" * (len(unproven) != 1)} failed', now, research='; '.join(unproven))
    old = python_or_told(ws, name, now, read)
    return 'the worker credentials are not proven' if unproven else old


def told_until(ws, name, key, text, now, research=''):
    """Tell a person once while `text` says what is wrong, and again only after a call with no text says it holds."""
    if text:
        tell(ws, name, [key], text, now, every=float('inf'), research=research)
        return
    told = load(ws, name, 'told')
    if key in told:
        mark(ws, name, 'told', json.dumps({k: v for k, v in told.items() if k != key}))


UNANSWERED = 'findings-unanswered'


def answered(ws, slot, verb, *args, form=FINDING_ID):
    """(what the slot printed, '') to one read verb now, or (None, why) when it gave no answer. Every argument matches
    `form`, a plain id by default, since it comes from another system."""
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
    """(rows, '', what it printed) of the findings slot's answer to one read verb now, each row checked as data and ranked by
    the team's mapping, an unmapped label added to unranked; or (None, why, '') when it gave no answer that is read. The
    agents' one way to read the slot. With a list as `aside`, a row that cannot be used is left out and named there
    (`slot.finding_rows`) instead of refusing the answer."""
    text, why = answered(ws, 'findings', verb, *args)
    if text is None:
        # a slot that has no sources is one the team has not filled in, as the stub answers
        return None, 'it is not filled in' if why == 'it has no sources' else why, ''
    rows, why = finding_rows(verb, text, now, severity.table(ws), set() if unranked is None else unranked, aside)
    return (rows, '', text) if why is None else (None, why, '')


def findings_sources(ws, now):
    """(rows, '') of the sources the findings slot answered now, checked as data, or (None, why) when it did not answer
    with one it reads."""
    rows, why, _ = findings_answer(ws, now, 'sources')
    return (rows, '') if rows else (None, why or 'it names no source it reads')


def findings_probe(ws, name, now):
    """(the sources the findings slot answered now, ''), or (None, why it did not), told to a person once as not a pass
    until it answers again. An agent that reads findings calls it before it starts any work."""
    rows, why = findings_sources(ws, now)
    # the verdict comes first, so the notice's length cap never cuts it
    told_until(ws, name, UNANSWERED, why and f'{NOT_A_PASS}: {name} reads no finding, as the findings slot did not answer its '
               f'sources: {why}', now)
    return rows, why


def words(ws, name, unit):
    """Where the worker on a unit leaves its word: in sessions/<unit>/, the one folder only that unit's worker may write, so a
    word found there is that worker's, about that unit, whatever it says."""
    return Path(ws) / 'sessions' / unit / 'agent-words' / name


def say(ws, name, verb, unit, **fields):
    """A worker's word for the next tick that is neither paused nor damaged, which applies it and decides what follows."""
    d = words(ws, name, unit)
    d.mkdir(parents=True, exist_ok=True)
    f = d / f'{time.time_ns()}-{os.getpid()}'
    f.write_text(json.dumps({'verb': verb, **fields}), encoding='utf-8')
    f.rename(f.with_suffix('.json'))


def inbox(ws, name, unit):
    """A descriptor on a unit's words folder, each part a worker can write opened without following a link."""
    return walked(Path(ws) / 'sessions', (unit, 'agent-words', name))


def heard(ws, name, units, now):
    """(unit, entry, word) of each word the workers on these units left, oldest first per unit. Each folder is in its worker's
    reach, so each entry is checked on its open descriptor: a link, a hard link, anything but a regular file or one over
    WORD_MAX is never read, stays where it is, and is told to a person once. A word is removed with `forget` once the tick
    has applied it and saved its state."""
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
    """True the first time `key` is asked about, and never again: for a note the agent writes once."""
    told = load(ws, name, 'told')
    if key in told:
        return False
    mark(ws, name, 'told', json.dumps({**told, key: now}))
    return True


def not_an_approver(ws, name, row, units, now):
    """The note that a reply to a question a unit waits on is not an approver's, so the wait stays: one for each unit, on the tick
    that first reads that reply and never again for it."""
    return [f"{u}: {shown(row.get('by'), 60)} replied to {row.get('key')} and is not an approver, so the wait stays"
            for u in units if once(ws, name, f"outsider:{row.get('id')}:{u}", now)]


def tell(ws, name, keys, text, now, every=DAY, research='', urgent=False):
    """Tell a person through the ask slot, unless every subject in keys was told within `every` seconds. True when sent, or
    held for people hours when it is not urgent."""
    told = load(ws, name, 'told')
    if all(k in told and now - told[k] < every for k in keys) or not notify(ws, name, text, research, urgent, now):
        return False
    mark(ws, name, 'told', json.dumps({**told, **dict.fromkeys(keys, now)}))
    return True


def unranked(ws, name, labels, now):
    """Tell a person once of each severity label that ranked critical because it maps to no rank."""
    for label in sorted(labels):
        tell(ws, name, [f'unranked:{shown(label, 40)}'], severity.unmapped(label), now, every=float('inf'))


def question(ws, name, subject, text, research='', now=None):
    """Put one question, in the shape `shaped` builds, to the approvers through the ask slot: its key, which `replies` reads
    the answers by, or None when the slot took none or the question is out of its form, and then a person is told once that
    it was not asked. `research` is what the question rests on, paths and ids a person is not shown: `questions` prints it."""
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
    """[(key, subject, research)] of the questions asked under this agent's name that no approver has replied to."""
    said = {str(e.get('key')) for e in replies(ws)
            if any(common.same(str(e.get('by') or ''), a) for a in common.listed(approval.approved_config(ws), 'approvers'))}
    return [(k, q['subject'], q['research']) for k, q in load(ws, name, 'research').items() if k not in said]


def replies(ws):
    """Every reply in the ask slot's records, oldest first, once `ask poll` has fetched the new ones into them. A poll prints
    only what the records lack, so a reply another agent's poll fetched first is read here, never lost."""
    slot_rows(ws, 'ask', 'poll')
    try:
        return [e for events in approval.bridge_events(ws) for e in events if e.get('ev') == 'answer']
    except (OSError, ValueError):
        return []


def item_rows(ws, verb, word):
    """(rows, '') of one tracker read, `search <word>` or `read <id>`, each row with a plain id; (None, '') when the team
    fills no tracker; (None, why) when it did not answer. A read only: an agent writes to an item through `written`."""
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
    """The tracker name of the agent that works this workspace's items, or None when it runs none."""
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')):
        try:
            cfg = spec(ws, f.stem)
        except (OSError, ValueError, SystemExit):
            continue
        if cfg.get('kind') == 'card':
            return str(cfg['assignee'])
    return None


def masked(text):
    """`text` with each file path, hash and state key of it named by its kind; links stay."""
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
    """What was held outside people hours goes out as one notice when they start, and each is kept in full for `questions`. It
    stays held when the ask slot fails; with no ask slot the record is all there is. One try an hour, of no more than that
    record holds: a slot can post and then fail, and a person needs time to read one lot before the next pushes it out."""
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
    """The full text as sent, in the record `questions` prints."""
    full, held = shown(f'{name}: {text}', RECORD_CHARS), load(ws, name, 'notices')
    seq = max((int(k) for k in held), default=0) + 1
    kept = dict(list(held.items())[-(NOTICES_KEPT - 1):])
    mark(ws, name, 'notices', json.dumps({**kept, f'{seq:08d}': {'text': full, 'research': shown(research, RECORD_CHARS)}}))
    return full


def notify(ws, name, text, research='', urgent=False, now=None):
    """How anything here tells the team, as one line naming the sender; only `release_held` sends besides it, what was held.
    A notice says which thing, its state and one line of why: it reaches a channel more people read than the item, so no body, comment, reply or payload goes in, and the
    line and its cap bound whatever a caller lets slip. A file path, hash or state key in it goes out as its kind in words:
    the full text and its `research` stay in the record `questions` prints."""
    if not urgent and not hours.open_now(ws, 'people_hours', now):
        hold(ws, name, text, research)
        return True
    return post(ws, name, keep_notice(ws, name, text, research))


def post(ws, name, text):
    note = mark(ws, name, 'note', shown(masked(text), NOTICE_CHARS) + '\n')
    return slot_rows(ws, 'ask', 'notify', str(note)) is not None


def shaped(question, risk, flagged, options, recommended, why):
    """The text of a question in the one shape: the question, `Risk:`, `Flagged:`, two or three lettered answers and
    `Recommended:`, each line cut to what `unfit` allows."""
    lines = [question, f'Risk: {risk}', f'Flagged: {flagged}', *(f'{c}) {o}' for c, o in zip('abc', options)),
             f"Recommended: {recommended}, {str(why).rstrip('.')}."]
    return ''.join(shown(l, ASK_CHARS) + '\n' for l in lines)


def internal(text):
    """What kind of internal name `text` holds, or None: a state key, a file path or a hash. Item ids and links are not."""
    plain = URL.sub(' ', str(text))
    return next((kind for kind, pattern in INTERNAL if pattern.search(plain)), None)


def unshaped(lines):
    """Why a question's lines are out of the shape, or None."""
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
    """A question with its answer letters, and the recommended one, in lower case, as every ask slot reads them."""
    question, end, rest = str(text).lstrip().partition('\n')
    return question + end + UPPER_LETTER.sub(lambda m: m[0][:-1] + m[0][-1].lower(), rest)


def unfit(text, asking=False):
    """Why a notice, or a question, written under an agent's name is out of its form, or None. A notice is one line. A
    question is the question, `Risk:`, `Flagged:`, two or three lettered answers and `Recommended:`, each line at most
    ASK_CHARS. Neither holds a file path, a hash or the agent's own state key."""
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
    """One line in the session ledger `sid`; the path, so the tick shares it."""
    event.emit(ws, event.emit_args(sid=sid, kind=kind, ev=ev, **fields))
    return Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl'


def day_file(ws, name, now):
    return Path(ws) / 'telemetry' / 'events' / f'{day_sid(ws, name, now)}.jsonl'


def day_sid(ws, name, now):
    """The name of the agent's ledger of the day, with an x added while a file of that name cannot be read."""
    sid = f'{name}-{datetime.fromtimestamp(now, timezone.utc):%Y%m%d}'
    while common.skipped_files(common.session_ledger(ws, sid)[1]):
        sid += 'x'
    return sid


def day_ledger(ws, name, kind, now):
    """The sid of the agent's ledger of the day, opened with its start line when the caller has a line to write."""
    sid = day_sid(ws, name, now)
    if not any(e.get('ev') == 'start' for e in common.session_events(ws, sid)):
        ledger(ws, sid, kind, 'start', subject=name)
    return sid


def diary(ws, name, kind, now, ev, **fields):
    """One line in the agent's ledger of the day, which the day's first line opens, so a tick that writes none opens none.
    Its workers keep no ledger of their own: their start, end and usage go here. The path, so the tick shares it."""
    return ledger(ws, day_ledger(ws, name, kind, now), kind, ev, **fields)


def green_step(ws, name, kind, now, step, item, **fields):
    return diary(ws, name, kind, now, 'usage', refs=[item], usage={'measure': 'green', 'step': step, **fields})


def remembered(ws, sid, rel, text):
    """Write a memory file through the write rules: the journal on a shared folder, a file the tick commits on git."""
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
    """Append a candidate entry to a memory file. A candidate is never a standard: a person accepts or declines it."""
    return remembered(ws, sid, rel, memory_text(ws, rel, seed) + entry)


KNOWN = 'memory/shared/known-issues.md'
UNVERIFIED = 'Unverified, reported by a worker: '
ISSUE = re.compile(r'^## issue-(\d+):', re.M)


def known_issue(ws, name, kind, now, fingerprint, failure, evidence, recheck, apply, seen='seen again', urgent=False, worker=False, number=None):
    """A new entry in the known-issues register under the agent's ledger of the day, as the register's write rules say,
    and its line at the top of For review: the path. When an entry carries the fingerprint already it gets one dated
    sighting line naming the ledger, at most one a day and none on the day it was made, and its status and its For review
    line stay as they are: the path, or None when there is no sighting to add. `urgent` marks the entry escalated, on a new
    entry and on an existing one. A `worker` entry says it is a worker's unverified report, and an entry that says so never
    stands in for one the agent makes, nor the reverse. The entry claims live state, so it carries its stamp."""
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
    """The words an urgent entry adds to its status line: `escalated`, or `escalated-pending` for one whose notice shares the tick's
    one notice with another."""
    return f", {'escalated-pending' if urgent == 'pending' else 'escalated'} (approvers, {day})" if urgent else ''


def find_entry(text, fingerprint, worker):
    """Where the entry that carries `fingerprint` starts, or None: of a worker's unverified reports when `worker`, else of the
    entries the agent made."""
    for found in re.finditer(rf'^## issue-\d+: (.*)\nFingerprint: {re.escape(fingerprint)}\n', text, re.M):
        if found[1].startswith(UNVERIFIED) == worker:
            return found.start()
    return None


def sighted(ws, sid, text, start, day, seen, urgent):
    """The register's `text` with one sighting added to the entry that starts at `start`, written; None when the entry
    already has one that day or was made that day and is not newly escalated. Only an entry still for review is escalated."""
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
    """Why a worker's outside list is refused, in words that quote none of its values, else None. `fd` is its folder, where
    each evidence hash must name a file that hashes to it."""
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
    """A worker's fingerprint under the agent's own namespace, so it never matches one the agent writes for itself."""
    return f'outside:{name}:{fingerprint}'


def entry_of(ws, fingerprint):
    """(number, failure, status) of the worker's unverified entry that carries the fingerprint, or None."""
    text = memory_text(ws, KNOWN, Path(__file__).resolve().parent.parent / 'seeds' / KNOWN)
    at = find_entry(text, fingerprint, True)
    found = at is not None and re.match(r'## issue-(\d+): ' + re.escape(UNVERIFIED) + r'(.*) \(\d{4}-\d\d-\d\d, [^()\n]*\)\nFingerprint: .*\nStatus: (.*)\n', text[at:])
    return (int(found[1]), found[2], found[3]) if found else None


def issue_number(ws, failure):
    """The number of a new known-issues entry, reserved the way a session reserves one. A reservation the team branch refuses
    leaves the highest local number plus one, which the push check then refuses with its reason."""
    title = mask.mask(re.sub(r'[\x00-\x1f\x7f|]+', ' ', failure)).strip()[:120] or 'known issue'
    try:
        return int(ids.reserve(ws, 'issue', title).rsplit('-', 1)[1])
    except ids.Refused:
        text = memory_text(ws, KNOWN, Path(__file__).resolve().parent.parent / 'seeds' / KNOWN)
        return max(map(int, ISSUE.findall(text)), default=0) + 1


def outside(ws, name, cfg, units, now):
    """(register files written, notes) of the defects the workers of these units saw outside their items, read from
    `sessions/<unit>/outside.json` after the tick saved each item's own state. Every entry and sighting says it is a worker's
    unverified report. At most one urgent notice goes per call: the first new urgent entry is escalated and named in it with its
    one plain failure line, the others are recorded `escalated-pending` and listed in it by fingerprint. Nothing in a worker's
    folder stops the tick: whatever breaks is told once, never with a value of the file, and the file is left in place, read
    again only when a caller passes its unit again (an agent passes a unit on the tick its worker hands over)."""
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
    """True when the one urgent notice of the tick is sent, naming the first new urgent entry and listing the rest by fingerprint."""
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
    """(register files written, notes, what to do once the urgent notice is sent or None) of one worker's outside list: each
    entry a known-issues entry or, when its fingerprint is there, a dated sighting that changes nothing else of that entry; an
    urgent one escalates an entry only while it is still for review, and a new urgent one is appended to `fresh` for the notice.
    A file that is not valid is refused whole, told once without a value of it, and kept as `outside.refused`; the item's own
    report is never touched. A file is taken once by the hash of its bytes, kept in the agent's state, so a name the worker
    made a folder, which no rename can replace, never has it taken twice. The file is worker text: only its plain fields go
    anywhere, and nothing in it is run."""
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


def tick(ws, name, now=None):
    now = now or time.time()
    cfg, held = begin(ws, name, now)
    if held:
        return finish(ws, name, held, share(ws, name, now) if held == 'paused' else [])
    mine = slot_rows(ws, 'tracker', 'list', '--assignee', str(cfg['assignee']))
    if mine is None:
        return finish(ws, name, 'no-tracker', ['the tracker slot gave no answer: nothing is picked up this tick'])
    controller = os.environ.get('TRAMPO_CONTROLLER') or common.runtime_session_id()
    start_notes = recover(ws, name, controller, now)[1] if controller or 'recover' in load(ws, name, 'retry').values() else []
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
                    wrote += [f for f in [Path(ws) / 'sessions' / i / outward.REPLY] if f.is_file()]
        else:
            waits = {i: k for i, k in waits.items() if i not in held}
    by_id, ran = {r['id']: r for r in mine}, load(ws, name, 'launched')
    reassigned = [i for i in ran if i not in by_id]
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
        tell(ws, name, [f'reassigned:{item}'], text, now, every=float('inf'))
    pool = {i: at for i, at in pool.items() if by_id.get(i, {}).get('state') == 'in progress'}
    ran = {i: at for i, at in ran.items() if by_id.get(i, {}).get('state') == 'in progress'}
    word, ledgers, unproven = 'idle', [], None
    said, written_by_prompts = prompts(ws, name, cfg, pool, waits, now)
    notes += said
    wrote += written_by_prompts
    resting = not hours.open_now(ws, 'agent_hours', now)
    if resting:
        notes.append(f"outside agent hours ({hours.describe(approval.approved_config(ws), 'agent_hours')}): no new work picked up")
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
        red = colours.red_side(ws, item)
        if red:
            text = f'leaves {item} alone: ' + (f'its {red} colour is Red' if red in colours.SIDES else 'its colour record cannot be read') + ', so a person drives it.'
            notes.append(f'{item}: {text}')
            tell(ws, name, [f'red:{item}:{red}'], text, now, every=float('inf'))
            continue
        went_in = colours.in_colour(ws, item)
        if went_in != 'green':
            text = f"leaves {item} alone: its In colour is {went_in.title()}" if went_in == 'amber' else f'leaves {item} alone: it has no colour yet'
            text += ', and the card agent takes Green work only.'
            notes.append(f'{item}: {text}')
            tell(ws, name, [f'not-green:{item}:{went_in}'], text, now, every=float('inf'))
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
    mark(ws, name, 'pool', json.dumps(pool))
    mark(ws, name, 'waits', json.dumps(waits))
    mark(ws, name, 'launched', json.dumps(ran))
    gone = set(load(ws, name, 'sessions')) - set(pool)
    wrote += settle(ws, name, cfg, pool, now)
    let, said = let_go(ws, name, cfg, gone, now, skip=reassigned)
    busy = set(ran) | set(load(ws, name, 'retry'))
    prune(ws, name, lambda i: i not in busy and (by_id[i]['state'] == 'done' if i in by_id else closed(ws, i)))
    notes += said
    wrote += let
    outward_records = [Path(ws) / 'sessions' / i / outward.RECORD for i in by_id]
    return finish(ws, name, word, notes + share_promoted(ws, name, now, ledgers + outward_records + wrote))


TURN_LINES = 5
NO_LIST = 'the session list was not read'


def last_turn(ws, session):
    """What a session last said, from the runtime's log of it: its last few lines as one line a person reads, or ''."""
    text = runtime.log(session, runtime.of(worker_config(ws)))[0]
    lines = [l.strip() for l in str(text or '').splitlines() if l.strip()]
    return shown(' '.join(lines[-TURN_LINES:]), NOTICE_CHARS)


def prompts(ws, name, cfg, pool, waits, now):
    """A worker the runtime lists as waiting is waiting on a prompt nobody is there to answer: what it asked is read from its
    log and parked on its item, a blocker row of cause `prompt` and a `block` line in one step, and the worker is stopped. The
    item waits until a person fixes its brief. A blocked worker is no such wait: its last turn is read and told, and it is left
    running. A list that cannot be read changes nothing. (the notes, the ledger and record files written)"""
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
            notes.append(left(ws, name, unit, 'checked for a prompt', why, now, ident))
            continue
        row = runtime.find(rows, ident)
        if not row or row['state'] not in ('waiting', 'blocked'):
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


def recovery_plan(ws, name):
    """{unit: (outcome, detail)} for each unit that holds a worker: `live` (its session runs), `finished` (the runtime says it
    is done), `resume` (stopped, or the list no longer names it), `held` (not an agent's to act on, detail why) or `unknown`
    (no id recorded, judged from the unit's records: detail `finished` when its report names a commit, else `new`). None
    when the session list cannot be read."""
    rows = listed(ws)[0]
    if rows is None:
        return None
    plan = {}
    for unit in sorted(load(ws, name, 'pool')):
        session = recorded(ws, name, unit)
        report = Path(ws) / 'sessions' / unit / 'report.md'
        if not runtime.is_id(session):
            plan[unit] = ('unknown', 'finished' if report.is_file() and re.search(r'(?m)^Commit:', report.read_text(
                encoding='utf-8', errors='replace')) else 'new')
            continue
        answer, why = runtime.may_act(rows, session)
        if answer != 'yes':
            plan[unit] = ('held', why)
            continue
        row = runtime.find(rows, session)
        state = row['state'] if row else None
        plan[unit] = ('live' if state in runtime.RUNNING else 'finished' if state == 'done' else 'resume', session)
    return plan


def not_resumed(ws, name, unit, old, now):
    """The note of a worker that a list read now does not call for resuming, or None."""
    outcome, detail = (recovery_plan(ws, name) or {}).get(unit, ('held', NO_LIST))
    if outcome == 'resume':
        return None
    return left(ws, name, unit, 'resumed', detail, now, old) if outcome == 'held' else f'{unit}: worker {outcome}'


def resumed(ws, name, cfg, unit, old, pool, now):
    """The note for one worker relaunched from its recorded session: with the interrupted line, the id recorded anew, and the
    replaced session stopped when the runtime still lists it running under another id. A resume that fails starts a new worker
    from the unit's records."""
    if python_or_told(ws, name, now):
        return Held(f'{unit}: not resumed yet, as {NO_PYTHON}. It keeps its place and the next tick tries again.')
    turn = last_turn(ws, runtime.short(old))
    said = f'interrupted: {turn or "its worker was running when the controller stopped"}'
    ports = claims.ports(ws, unit, f'agent {name}') if claims.port_range(worker_config(ws)) else ()
    why = not_resumed(ws, name, unit, old, now)
    if why:
        return why
    ok, out = launch(ws, cfg, unit, ports, extra={'TRAMPO_RESUME': old, 'TRAMPO_INTERRUPTED': said})
    how = 'resumed'
    if ok:
        spawned(ws, cfg, unit, out, now)
    else:
        rows = listed(ws)[0]
        if rows is None or any(runtime.named(r, old) and (r['who'] == 'person' or r['state'] in runtime.RUNNING) for r in rows):
            record(ws, name, unit, old)
            why = not_resumed(ws, name, unit, old, now)
            if why is None:
                why = Held(f'{unit}: its resume failed and its old session has ended since. The next tick tries again. If this comes '
                           'back, check why the launch program fails.')
                tell(ws, name, [f'left:resumed:{unit}'], why, now, research=f'session: {old}; launch program: {shown(out, 120) or "printed nothing"}')
            return why
        how = f'its resume failed ({shown(out, 120)}), a new worker started from its records'
        ok, out = start(ws, cfg, pool, unit, now, lane='item')
        if isinstance(out, Held):
            return out
        if not ok:
            pool.pop(unit, None)
            return f'{unit}: not resumed and no new worker started ({shown(out, 120)}); the next tick tries again'
    pool[unit] = stamp(now)
    new = (load(ws, name, 'sessions').get(unit) or {}).get('session')
    rows = listed(ws)[0]
    before, after = runtime.find(rows, old), runtime.find(rows, new)
    answer, why = runtime.may_act(rows, old)
    replaced = before and after and before['session'] != after['session']
    if answer == 'yes' and replaced and before['state'] == 'working':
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
        how += f". {left(ws, name, unit, 'stopped after its resume', why, now, old, None if taken else f'claude stop {ident}')}"
    return f'{unit}: {how}'


def recover(ws, name, controller, now=None):
    """Once per controller start, sort each unit that holds a worker into resume, finished, live or unknown and act on it: a
    `resume` relaunches the worker from its recorded session (`resumed`), an unknown one with no finished work in its records
    is left for the tick to start fresh. A list that cannot be read refuses and changes nothing. (the word, the notes)"""
    now = now or time.time()
    spec(ws, name)
    moved_once(ws)
    done = mark(ws, name, 'recovered')
    retry, again = load(ws, name, 'retry'), not controller or done.exists() and done.read_text(encoding='utf-8') == str(controller)
    if again and 'recover' not in retry.values():
        return 'already-recovered', []
    plan = recovery_plan(ws, name)
    if plan is None:
        if not again:
            mark(ws, name, 'retry', json.dumps({**retry, **dict.fromkeys(load(ws, name, 'pool'), 'recover')}))
        return 'refused', [f'{NO_LIST} ({shown(listed(ws)[1], 120)}): recovery changed nothing']
    cfg, pool, notes = spec(ws, name), load(ws, name, 'pool'), []
    for unit, (outcome, detail) in plan.items():
        if again and retry.get(unit) != 'recover':
            continue
        retry.pop(unit, None)
        why = restart_held(ws, cfg, unit, now) if (outcome, detail) == ('unknown', 'new') else None
        if why:
            notes.append(why)
        elif outcome == 'held':
            notes.append(left(ws, name, unit, 'resumed', detail, now, recorded(ws, name, unit)))
        elif outcome == 'resume':
            notes.append(resumed(ws, name, cfg, unit, detail, pool, now))
        elif outcome == 'unknown' and detail == 'new':
            del pool[unit]
            notes.append(f'{unit}: no session was recorded for its worker and its records show no finished work: a new worker starts from them')
        else:
            notes.append(f'{unit}: worker {outcome}')
        if isinstance(notes[-1], Held):
            retry[unit] = 'recover'
    mark(ws, name, 'retry', json.dumps({u: act for u, act in retry.items() if act == 'stop' or u in pool}))
    mark(ws, name, 'pool', json.dumps(pool))
    if controller:
        mark(ws, name, 'recovered', str(controller))
    return 'recovered', notes


def handed_over(ws, name, cfg, item, pool, waits, notes, now, wrote):
    """Apply a card worker's handover: every outward act from its files, through the one place that does them. False when
    its commit waits for the test environment's lock, so its word stays for the next tick."""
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
    """A worker's word that its item waits on a person, left for the tick. The item then leaves the pool, so the answer
    starts a worker for it again, and keeps its place under the cap until then."""
    spec(ws, name)
    if item not in load(ws, name, 'pool'):
        raise SystemExit(f'agent.py: {name} has no worker on {item}, so there is nothing to hold')
    if key not in asked(ws):
        raise SystemExit(f'agent.py: no question was asked from here as {key}: ask it through the ask-a-person slot first')
    say(ws, name, 'wait', item, key=key)
    return 'waiting', [f'{item}: waits on the answer to {key}, from the next tick']


def handover(ws, name, item):
    """A card worker's last word, left for the tick: its commit, proof and question are already files in its record, and
    acting outward from the worker would skip the pause, the damaged-state check and the lock the tick holds."""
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
    """(when agent `name` last ticked, whether it ticks in this clone, the state it shared). An agent in this clone is read
    from its own files; one in another clone from what it shared, an hour coarser."""
    beat, far = mark(ws, name, 'beat'), shared(ws, name)[1]
    here = beat.exists() and beat.stat().st_mtime >= when(far.get('beat'))
    return (beat.stat().st_mtime if here else when(far.get('beat'))), here, far


def holder_ticked(ws, holder):
    """When the agent that holds a claim last ticked, or None for a holder that is not one of this workspace's agents."""
    name = str(holder).removeprefix('agent ')
    if name == holder or not re.fullmatch(r'\w[\w.-]*', name) or not (Path(ws) / 'agents' / f'{name}.yaml').is_file():
        return None
    return ticked(ws, name)[0] or None


def closed(ws, item):
    rows = slot_rows(ws, 'tracker', 'read', item) if ITEM_ID.fullmatch(item) else None
    return bool(rows) and rows[0].get('state') == 'done'


def swept(ws, cfg, now, dry):
    """The claims sweep: released lines for claims whose item is done, and (subject, line) for each stale claim. A done
    item's test-environment lock on this machine goes once its claim is released, and that line says it."""
    hours, done = float(cfg.get('claim_hours', 8)), lambda item: closed(ws, item)
    lines, stale = outward.swept(ws, done, hours, now, dry)
    more, later = claims.swept(ws, done, lambda holder: holder_ticked(ws, holder), hours, now, dry)
    if more and not dry:
        outward.unlock(ws, lambda r: not claims.own(ws, 'env', r.get('item'), r['env']) and done(str(r.get('item') or '')))
    gone, unclear = outward.free_gone(ws, listed(ws)[0], dry)
    return lines + more + gone, stale + later + unclear


NEVER_DAYS = 7


def team_commits(ws, since, now):
    """(tip, [(commit, author)]) of the team branch's commits after `since`, or in the last NEVER_DAYS days when there is
    none to start from, oldest first. (None, []) when the branch cannot be read."""
    tip = next((t for ref in (common.team_ref(ws), f'refs/heads/{common.branch_of(ws)}')
                for ok, t in [common.git(ws, 'rev-parse', '-q', '--verify', f'{ref}^{{commit}}')] if ok), None)
    if not tip:
        return None, []
    known = since and common.git(ws, 'cat-file', '-e', f'{since}^{{commit}}')[0]
    span = [f'{since}..{tip}'] if known else [f'--since={stamp(now - NEVER_DAYS * DAY)}', tip]
    ok, out = common.git(ws, 'log', '--reverse', '-z', '--no-show-signature', '--format=%H%x1f%an', *span, timeout=60)
    return tip, [tuple(line.split('\x1f', 1)) for line in out.split('\0') if line] if ok else []


def approved(ws, commit, paths):
    """Whether the commit carries the yes the push hook accepts for each control path it changes. Its records are on the
    team's copy already, so each is read as the hook reads a standing one."""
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
    """(rank, text, key) for each commit on the team branch that changes a control path with no approver's yes, whoever
    it names as author: an agent with a shell can write any author name. Each commit is read once: the last one read,
    and those found and not yet told, stay in the monitor's own state, where no worker writes."""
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
        for item, at in pool.items():
            launched = when(at)
            if now - launched > stuck * 3600:
                quiet = quiet_for(held.get(item), now)
                if quiet is not None and quiet <= stuck * 3600:
                    continue
                found.append((2, f'{watched}: {item} has been in progress over {cfg.get("stuck_hours", 8)} hours with no report'
                              + (f', its transcript has been quiet for {int(quiet // 60)} minutes' if quiet is not None else ''), f'stuck:{item}'))
        if mark(ws, watched, 'pause').exists() or (not here and far.get('paused')):
            found.append((4, f'{watched} is paused', f'paused:{watched}'))
    ok, status = common.git(ws, 'status', '--porcelain')
    old = [l[3:] for l in status.splitlines() if age_hours(ws, l[3:], now) > dirty] if ok else []
    if old:
        found.append((3, f'{len(old)} files uncommitted for over {cfg.get("dirty_hours", 1)} hours', 'dirty'))
    ok, ahead = common.git(ws, 'rev-list', '--count', '@{u}..HEAD')
    if ok and ahead.isdigit() and int(ahead) and age_hours(ws, '.git/HEAD', now) > dirty:
        found.append((3, f'{ahead} commits not shared for over {cfg.get("dirty_hours", 1)} hours', 'unshared'))
    return sorted(found)


def monitor(ws, name, now=None, dry=False):
    """`dry` is a trial tick: it says what it would tell, and posts, shares and remembers nothing."""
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
    """(rows, None): the item's production deploys from the code host's optional step, oldest first, none while it is not
    live; (None, None) when the team has not filled the step; (None, why) when its answer cannot be used."""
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
    """(watch, why): the item's window opens at its latest production deploy and names the builds production ran before its
    change; at this tick when the team has not filled the step, or when its answer cannot be used, which `why` says. The
    watch is None while the item is not live."""
    rows, why = deploys(ws, item, now)
    if not rows:
        return (None, None) if rows == [] else ({'since': now}, why)
    builds = {r['build'] for r in rows}
    # a redeploy's last good build is itself a build of this change, so it is nothing to go back to
    return {'since': rows[-1]['at'], 'last_good': list(dict.fromkeys(r['last_good'] for r in rows if r['last_good'] not in builds)),
            'commits': list(dict.fromkeys(c for r in rows for c in r.get('commits', [])))}, None


REVERT = 'git revert -m 1'
# the code host answers open-review with its own request id: a bare name or number (`R7`, `12`) or `<repo>#<n>`; it starts with a letter or digit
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
    """(failing, unknown): one line each for the checks of every system the definition lists that are failing, and for those
    the monitoring could not give a verdict on (a check that never ran, a slot that gave no answer or no checks). A system is
    asked once for a tick: `cache` holds what it answered. A slot with no answer is told once per outage."""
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
    """(verdict, failing, unknown, the checkpoints now recorded) of one item at this tick. A checkpoint reached is read once;
    one a later checkpoint was reached before this tick is missed, never read late as if nothing was skipped. A read that gives
    no verdict (a check that never ran, a monitor that did not answer) records nothing and is read again at the next tick, until
    UNREAD_HOURS have passed and the checkpoint is missed."""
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
    """(what the notice says, the record's lines, the review request or None) of the revert a failed watch drafts. It runs the
    definition's revert program for a branch and opens a review request for it; it never merges and never pushes: a person
    merges the request or not."""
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
    """The close of a watch, written from the agent's own `closed` state, never read back from the record: the text a code
    host or a monitor sent cannot forge it. Before a close, the `check:` line a person wrote in the record is kept."""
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
    """None once the failed watch of `item` is closed, else why it is not: a close needs the `check:` line a person wrote in
    the record, naming the check that would catch the failure next time (checks.py)."""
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
    """The alarms of the systems this definition lists. Each firing gets a record a person writes the action taken in; an alarm
    whose runbook entry names no action is told once when it starts, and one that has fired over `alert_action_hours` with
    no action recorded goes to the approvers once. A check with 3 false alarms, or 3 windows with no action, in 30 days is
    proposed for a fix or removal once, unless its runbook entry says `security: yes`: that is only told, never removed."""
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


# the core's own kinds: a tick here, or the core module that holds tick and FIELDS. A part declares the rest (`declared`).
KINDS = {'card': tick, 'monitor': monitor, 'release': release, 'review': 'review_agent'}
FIELDS = {'card': 'assignee: {name}\ncap: 1\ninterval: 15\nlaunch: agents/launch-{name}.sh\nstop: agents/stop-{name}.sh\n',
          'monitor': 'interval: 15\nwatches:\n  - <agent name>\nstuck_hours: 8\ndirty_hours: 1\n',
          'release': 'interval: 15\nsystems:\n  - <system name>\n# the checks are read at each of these hours after the window opens; the team suggestion is\n# [1, 3, 24, 48, 72, 96, 120, 144, 168]\ncheckpoints_hours: [24]\nundeployed_days: 14\nalert_action_hours: 24\n# revert: agents/revert-{name}.sh\n'}


def declared():
    """({kind: its module file}, {kind: why it is refused}) of the agent kinds the installed parts declare under
    agent_kinds: in their module.md, each a kind and the file in the part that holds its tick and FIELDS. Only parts
    installed beside the core at its version count, never a folder in the workspace, which a worker can write."""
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
    """Every kind an agent can be now: the core's, then those the installed parts declare."""
    return [*KINDS, *declared()[0]]


def kind_module(kind):
    """The module that holds a kind's tick and FIELDS, None for a tick in this file; SystemExit saying why for a kind there
    is not, or one refused."""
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
    """(tick function, definition fields) of a kind, or SystemExit naming the kinds there are."""
    mod = kind_module(kind)
    return (mod.tick, mod.FIELDS) if mod else (KINDS[kind], FIELDS[kind])


def interval(ws, cfg):
    """Minutes between an agent's ticks: its kind's own reading of them when the kind has one (a findings agent's is its
    setup's), else its definition's."""
    try:
        own = getattr(kind_module(str(cfg.get('kind'))), 'interval', None)
    except SystemExit:
        own = None
    return float(own(ws, cfg) if own else cfg['interval'])


def run_tick(ws, name, now=None):
    return kind_of(str(spec(ws, name).get('kind')))[0](ws, name, now)


def new(ws, name, kind):
    """agents/NAME.yaml from the kind's fields. A control file: the gate asks an approver before it is shared."""
    fields = kind_of(kind)[1]
    f = Path(ws) / 'agents' / f'{name}.yaml'
    if f.exists():
        raise SystemExit(f'agent.py: agents/{name}.yaml exists already; edit it instead')
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'kind: {kind}\n' + fields.format(name=name), encoding='utf-8')
    return f'wrote agents/{name}.yaml: fill in its launch program, then an approver says yes to agents/'


def main(argv=None):
    p = argparse.ArgumentParser(prog='agent.py')
    p.add_argument('--ws', default='.')
    p.add_argument('verb', choices=('run', 'new', 'tick', 'monitor', 'release', 'review', 'reviewed', 'not-reviewed', 'wait', 'close-watch',
                                    'handover', 'pause', 'resume', 'last', 'questions', 'recover', 'estimate', 'let-go', *JUDGING))
    p.add_argument('name')
    p.add_argument('rest', nargs='*', help='new: KIND; wait: ITEM KEY; handover: ITEM; reviewed: REVIEW; not-reviewed: REVIEW WHY')
    for flag in ('--findings', '--diff'):
        p.add_argument(flag, help='reviewed: what the review worker wrote, in its worktree or sessions/REVIEW/')
    p.add_argument('--current', action='store_true', help='replay: a run of the reviewer as it stands, kept as one of the two the change is judged against')
    p.add_argument('--lines', type=float, help='estimate: the typical change size in changed lines, when the code host lists none to measure')
    p.add_argument('--controller', help='recover: the id of this controller start; recovery runs once for each id')
    p.add_argument('--worktree', help='reviewed: ignored; the evidence is checked in the worktree the launch program named')
    p.add_argument('--dry-run', action='store_true', help='monitor, release: a trial tick that posts, shares and remembers nothing')
    a = p.parse_args(argv)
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
    if a.verb == 'wait':
        if len(a.rest) != 2:
            p.error('wait takes NAME ITEM KEY')
        print(wait(ws, a.name, *a.rest)[1][0])
    elif a.verb == 'handover':
        if len(a.rest) != 1:
            p.error('handover takes NAME ITEM')
        print(handover(ws, a.name, a.rest[0]))
    elif a.verb == 'recover':
        controller = a.controller or os.environ.get('TRAMPO_CONTROLLER') or common.runtime_session_id()
        if not controller:
            p.error('recover takes --controller ID (or TRAMPO_CONTROLLER): the id of this controller start')
        word, notes = recover(ws, a.name, controller)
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
        moved_once(ws)
        mark(ws, a.name, 'pause', stamp(time.time()))
    elif a.verb == 'resume':
        moved_once(ws)
        mark(ws, a.name, 'pause').unlink(missing_ok=True)
    elif a.verb == 'questions':
        print('\n'.join(shown(f'{k} {subject}: {research}', RECORD_CHARS) for k, subject, research in open_questions(ws, a.name)) or 'none open')
        sent = [*load(ws, a.name, 'notices').values(),
                *({**h, 'text': f"held until people hours start: {h['text']}"} for h in load(ws, a.name, 'held').values())]
        print('\n'.join(['last notices:', *(shown(f"{n['text']}{' | ' + n['research'] if n['research'] else ''}", RECORD_CHARS)
                                      for n in sent)]) if sent else '', end='')
    elif a.verb == 'last':
        print(mark(ws, a.name, 'last').read_text(encoding='utf-8') if mark(ws, a.name, 'last').exists() else 'never')
    else:
        if a.dry_run and a.verb not in ('monitor', 'release'):
            p.error('--dry-run is for monitor and release: a card or review tick starts workers')
        word, notes = {'run': run_tick, 'tick': tick, 'monitor': monitor, 'release': release,
                       'review': kind_of('review')[0]}[a.verb](ws, a.name, **({'dry': True} if a.dry_run else {}))
        print('\n'.join(notes) if notes else word)
        if not a.dry_run:
            import telemetry
            said = telemetry.after(ws)
            if said:
                print(said)
    return 0


if __name__ == '__main__':
    sys.exit(main())
