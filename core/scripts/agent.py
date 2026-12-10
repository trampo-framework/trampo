#!/usr/bin/env python3
"""The timed loop an unattended agent runs: one tick, deterministic, with the decisions in code and the thinking in a launched worker.

  agent.py --ws W run NAME        one tick of agent NAME, of the kind agents/NAME.yaml names; what a timer runs
  agent.py --ws W new NAME KIND   write agents/NAME.yaml with the fields KIND takes and their defaults
  agent.py --ws W tick|monitor|release|review NAME
                                  one tick of the card agent, agents monitor, release monitor or review agent NAME
  agent.py --ws W reviewed NAME REVIEW --findings FILE --diff FILE
  agent.py --ws W not-reviewed NAME REVIEW WHY   a review worker's last word (review_agent.py)
  agent.py --ws W monitor|release NAME --dry-run
                                  a trial tick: prints what it would tell; posts, shares and remembers nothing
  agent.py --ws W handover NAME ITEM  a card worker's last word: its commit, proof or question are files in sessions/ITEM/,
                                  and the next tick does every outward act from them (outward.py)
  agent.py --ws W wait NAME ITEM KEY   a worker's own word that ITEM waits on the answer to the question it asked as KEY
  agent.py --ws W pause NAME      stop NAME's ticks until `resume`; a person's switch
  agent.py --ws W resume NAME
  agent.py --ws W last NAME       the one word the last tick left

agents/NAME.yaml:
  kind: card | monitor | release | review, or a kind an installed part declares (`declared`), such as findings
  assignee: the tracker name the agent's items are assigned to, and for a review agent the name the code host shows on its
            comments (default NAME)
  cap: most units worked at once (default 1)
  interval: minutes between ticks (default 15)
  launch: a program in the workspace that starts one worker for a unit (args: UNIT), run by the tick
  review_minutes / intake_hours / max_comments: (review) see review_agent.py
  watches: (monitor) one agent name per line
  stuck_hours / dirty_hours: (monitor) limits, default 8 and 1
  claim_hours: (monitor) a claim taken this many hours before its holder's last tick is told to a person once (default 8)
  systems / window_hours: (release) the systems whose checks are read, and how long an item is watched after it is done (default 24)
  undeployed_days: (release) how long a done item waits for the production deploy the code host reports before it is left
                   unwatched and a person told (default 14); only with the code host's deploys step

The foundation every agent goes through: `begin` (definition, beat, pause), `start` (one worker under the cap), `tell`
(a person told at most once per subject per window), `question` and `replies` (a question whose answer is read from the
ask slot's records), `item_rows` (a read of the tracker), `ledger`, `diary` (the agent's one ledger a day), `candidate`
(a memory entry a person accepts or declines), `share` and `finish`. A kind is a tick function, here or in a core module
named in KINDS, or a module a part declares under agent_kinds: in its module.md, with the fields its definition takes.
Workers of the card agent and the findings agents share one pool when the team sets run: pool, items first (`start`,
`room`). The contract is in docs/agents.md.

The card agent picks up items assigned to it, claims an open one, starts a worker through `launch` while under the cap, and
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
import stat
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import approval
import claims
import common
import event
import outward
import prepush
import severity
from run import ITEM_ID, WORKER_ENV, collides, credential_env, credentials_unproven, ported, slot_rows, worker_config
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
OPTIONS_MAX = 5
DAY = 24 * 3600
# an idle agent shares its beat this often: each share is a commit, and a tick comes every few minutes
BEAT_SHARED = 3600
SYNC = Path(__file__).resolve().parent / 'sync.py'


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
         'declined', 'reported', 'scanned', 'questions')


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


def level(ws):
    """Bring this clone level with the team's copy, when it has one. A failure is the caller's to mention, never to stop on."""
    if common.storage_of(ws) != 'git' or not common.git(ws, 'remote', 'get-url', 'origin')[0]:
        return True
    try:
        return subprocess.run([sys.executable, '-B', str(SYNC), str(ws)], capture_output=True, text=True, timeout=300).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def share(ws, name, now, also=()):
    """Write the agent's state into the tracked file and send it: one commit for a tick that changed something, none
    for one that did not. The beat alone is shared once an hour. Every claim the agent holds for a unit that left its
    pool is released first: at ready, at a park and at a takeover alike."""
    outward.release(ws, holder=f'agent {name}', keep=set(load(ws, name, 'pool')))
    f, old = shared(ws, name)
    state = {'pool': load(ws, name, 'pool'), 'waits': load(ws, name, 'waits'), 'paused': mark(ws, name, 'pause').exists()}
    if {k: old.get(k) for k in state} != state or now - when(old.get('beat')) >= BEAT_SHARED:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({**state, 'beat': stamp(now)}, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    if common.storage_of(ws) != 'git':
        return []
    paths = [str(p) for p in (f, *also) if Path(p).exists()]
    common.git(ws, 'add', '--', *paths)
    if common.git(ws, 'diff', '--cached', '--quiet', '--', *paths)[0]:
        return []
    if not common.git(ws, 'commit', '-q', '-m', f'agent {name}: state', '--', *paths)[0]:
        return [f'{name}: its state could not be committed']
    return [] if level(ws) else [f'{name}: its state is committed and was not shared this tick']


def stamp(now):
    return datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def launched_file(ws, name):
    return mark(ws, name, 'launched')


def holds(ws, name):
    """Every unit whose sessions/<unit>/ this agent's workers may write: working, waiting on an answer, or launched and not
    yet stopped. Damaged when a state file cannot be read."""
    return {u for suffix in ('pool', 'waits', 'launched') for u in load(ws, name, suffix)}


def program(ws, cfg, field, item, env=None):
    """(True, the last line it printed) when the team's program ran, else (False, why)."""
    why = collides(ws, item, agent=cfg['name'])
    if why:
        return False, why
    prog = Path(ws) / str(cfg.get(field) or '')
    if not cfg.get(field) or not prog.is_file():
        return False, f'the agent definition names no {field} program in the workspace'
    r = subprocess.run([str(prog), '--', item], cwd=ws, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                       env=env)
    if r.returncode == 0:
        return True, (r.stdout.strip().splitlines() or [''])[-1][:4096]
    return False, shown((r.stderr or r.stdout).strip(), NOTICE_CHARS)


def launch(ws, cfg, item, ports=(), brief=None):
    """Run the definition's launch program for one unit. With a brief, its worker is a read worker (reader.py): the program
    gets the line that starts one in TRAMPO_START, and no variable of run: credential_env, even one this tick holds."""
    if brief is None:
        return program(ws, cfg, 'launch', item, env={**os.environ, **credential_env(worker_config(ws))[0], **ported(ports),
                                                     AGENT_ENV: cfg['name']})
    import reader
    scoped = credential_env(worker_config(ws))[0]
    env = {**{k: v for k, v in os.environ.items() if k not in scoped}, AGENT_ENV: cfg['name']}
    ok, said = program(ws, cfg, 'launch', item, env={**env, 'TRAMPO_START': reader.start(ws, item, brief, kept(ws) / 'workers')})
    return ok, said if ok else reader.refusal(said)


AGENT_ENV = 'TRAMPO_AGENT'
STARTS = ('run', 'tick', 'monitor', 'release', 'review', 'pause', 'resume')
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


def launch_refusal(who):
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
        return cfg, 'paused' if mark(ws, name, 'pause').exists() else None
    if not dry and not told.exists() and notify(ws, name, 'stopped, and acts on nothing until a person repairs or removes the '
                                                          'file. Removing it forgets what it held. ' + ' '.join(bad)):
        mark(ws, name, 'damaged', stamp(now))
    return cfg, 'damaged'


def start(ws, cfg, pool, unit, now, lane=None, brief=None):
    """One worker for one unit through the definition's launch program; the unit holds a place under the cap, and in the
    one worker pool when the agent's workers share it (`lane`). With a brief it is a read worker, which needs no port.
    Nothing starts while the worker credentials are not proven."""
    unproven = credentials_unproven(ws)
    if unproven:
        return False, shown('; '.join(unproven), NOTICE_CHARS)
    why = place(ws, cfg, unit, lane)
    if why:
        return False, why
    ports = claims.ports(ws, unit, f"agent {cfg['name']}") if brief is None and claims.port_range(worker_config(ws)) else ()
    if ports is None:
        return False, 'no block of ports under run: ports is free and shared for its worker yet'
    ok, said = launch(ws, cfg, unit, ports, brief)
    if ok:
        pool[unit] = stamp(now)
    return ok, said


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
    return 'its place in the worker pool is not shared yet' if over is claims.UNSHARED else \
        f'its place in the worker pool is held by {claims.who(over)}'


UNPROVEN = 'credentials-unproven'


def proven_or_told(ws, name, now):
    """Why the worker credentials are not proven, told to a person once until the probes hold again; empty when they hold."""
    unproven = credentials_unproven(ws)
    told_until(ws, name, UNPROVEN, unproven and f'{name} claims and starts nothing until the worker credentials are proven: '
               + '; '.join(unproven), now)
    return unproven


def told_until(ws, name, key, text, now):
    """Tell a person once while `text` says what is wrong, and again only after a call with no text says it holds."""
    if text:
        tell(ws, name, [key], text, now, every=float('inf'))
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
        tell(ws, name, [f'words:{name}:{unit}'], f'took no word from the worker on {unit}: sessions/{unit}/agent-words/{name} is a '
             f'link or not a folder ({e.strerror}). A worker could have put it there: a person removes it.', now, every=float('inf'))
        return []
    taken = []
    try:
        for entry in sorted(e for e in os.listdir(fd) if e.endswith('.json')):
            raw, why = read_held(fd, entry, WORD_MAX)
            if why:
                tell(ws, name, [f'word:{name}:{unit}:{entry}'], f'left a word from the worker on {unit} unread: {shown(entry, 60)} in '
                     f'sessions/{unit}/agent-words/{name} {why}. A worker could have put it there: a person removes it.', now,
                     every=float('inf'))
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


def tell(ws, name, keys, text, now, every=DAY):
    """Tell a person through the ask slot, unless every subject in keys was told within `every` seconds. True when sent."""
    told = load(ws, name, 'told')
    if all(k in told and now - told[k] < every for k in keys) or not notify(ws, name, text):
        return False
    mark(ws, name, 'told', json.dumps({**told, **dict.fromkeys(keys, now)}))
    return True


def unranked(ws, name, labels, now):
    """Tell a person once of each severity label that ranked critical because it maps to no rank."""
    for label in sorted(labels):
        tell(ws, name, [f'unranked:{shown(label, 40)}'], severity.unmapped(label), now, every=float('inf'))


def question(ws, name, subject, text):
    """Put one question to the approvers through the ask slot, as one line naming the sender like a notice: its key, which
    `replies` reads the answers by, or None when the slot took none."""
    asked = mark(ws, name, 'question', shown(f'{name}: {text}', NOTICE_CHARS) + '\n')
    rows = slot_rows(ws, 'ask', 'ask', str(subject), str(asked))
    key = str(rows[0].get('key') or '')[:200] if rows else ''
    return key or None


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


def notify(ws, name, text):
    """The one way anything here tells the team, as one line naming the sender. A notice says which thing, its state and one
    line of why: it reaches a channel more people read than the item, so no body, comment, reply or payload goes in, and the
    line and its cap bound whatever a caller lets slip."""
    note = mark(ws, name, 'note', shown(f'{name}: {text}', NOTICE_CHARS) + '\n')
    return slot_rows(ws, 'ask', 'notify', str(note)) is not None


def unfit(text, asking=False):
    """Why a notice, or a question with its option lines, written under an agent's name holds more than one line, or None."""
    lines = [l for l in str(text).splitlines() if l.strip()]
    prose = [l for l in lines if not (asking and OPTION.match(l))]
    if len(prose) > 1:
        return (f'it holds {len(prose)} lines, and under an agent\'s name a {"question" if asking else "notice"} is one line: which '
                'thing, its state and why, never a body or a comment; the detail stays in the record it names')
    if len(lines) - len(prose) > OPTIONS_MAX:
        return f'it offers {len(lines) - len(prose)} options, and a question under an agent\'s name offers at most {OPTIONS_MAX}'
    if any(len(l) > NOTICE_CHARS for l in lines):
        return f'a line runs over {NOTICE_CHARS} characters, and a notice is one short line'
    return None


def ledger(ws, sid, kind, ev, **fields):
    """One line in the session ledger `sid`; the path, so the tick shares it."""
    event.emit(ws, event.emit_args(sid=sid, kind=kind, ev=ev, **fields))
    return Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl'


def day_ledger(ws, name, kind, now):
    """The sid of the agent's ledger of the day, opened with its start line when the caller has a line to write."""
    sid = f'{name}-{datetime.fromtimestamp(now, timezone.utc):%Y%m%d}'
    if not any(e.get('ev') == 'start' for e in common.session_events(ws, sid)):
        ledger(ws, sid, kind, 'start', subject=name)
    return sid


def diary(ws, name, kind, now, ev, **fields):
    """One line in the agent's ledger of the day, which the day's first line opens, so a tick that writes none opens none.
    Its workers keep no ledger of their own: their start, end and usage go here. The path, so the tick shares it."""
    return ledger(ws, day_ledger(ws, name, kind, now), kind, ev, **fields)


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


def known_issue(ws, name, kind, now, fingerprint, failure, evidence, recheck, apply, seen='seen again', urgent=False, worker=False):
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
    n = max(map(int, ISSUE.findall(text)), default=0) + 1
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
- `urgent`: `true` only for a live exposure, data at risk or what the approval rules call urgent, else `false`.

This is for defects outside your item only. Never fix one, and never raise an item for it. Your reasons go in the evidence
file, never in the list. A list in any other shape is refused whole and a person is told it was refused.
"""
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


def next_issue(ws):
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
         f'the tick goes on and tries it again. A person looks at sessions/{unit}/.', now, every=float('inf'))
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
                return tell(ws, name, [f'urgent:{f[3]}' for f in fresh], f'{text} and {len(rest) - k} more in {KNOWN}.', now, every=float('inf'))
            text += f" {other}{',' if k < len(rest) - 1 else '.'}"
    return tell(ws, name, [f'urgent:{f[3]}' for f in fresh], text, now, every=float('inf'))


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
        refused = refused or outside_fault(entries, fd)
        if refused:
            tell(ws, name, [f'outside:{unit}'], f'{unit}: the outside list its worker left is refused, as {refused}. Nothing of it is '
                 f'in the register; a person reads sessions/{unit}/outside.refused.', now, every=float('inf'))
            taken('outside.refused')
            return [], [f'{unit}: its outside list is refused, as {refused}'], None
        files, told, held = [], load(ws, name, 'told'), False
        for e in entries:
            fp = worker_fingerprint(name, e['fingerprint'])
            known = entry_of(ws, fp)
            number = known[0] if known else next_issue(ws)
            path = f"sessions/{unit}/{e['evidence']}.txt" if e['evidence'] else None
            new = e['urgent'] and f'urgent:{fp}' not in told and (not known or known[2].startswith('for review') and 'escalated' not in known[2])
            wrote = known_issue(ws, name, cfg['kind'], now, fp, e['failure'],
                                f"unverified, reported by the worker of {name} on {unit}, seen outside its item; evidence {path or 'none given'}",
                                f'read {path}' if path else 'look where the failure says',
                                'leave it unfixed in the item that found it: a person decides from For review',
                                seen=f'seen again by the worker of {name} on {unit}, unverified',
                                urgent=bool(new) and ('pending' if fresh else True), worker=True)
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
    pool, waits, notes, wrote, handed_units = load(ws, name, 'pool'), load(ws, name, 'waits'), [], [], []
    for item, entry, said in heard(ws, name, list(pool), now):
        key, handed = str(said.get('key')), False
        if said.get('verb') == 'wait' and item in pool and key in asked(ws):
            waits[item] = key
            del pool[item]
        elif said.get('verb') == 'handover' and item in pool:
            if not handed_over(ws, name, cfg, item, pool, waits, notes, now):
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
        else:
            waits = {i: k for i, k in waits.items() if i not in held}
    by_id, ran = {r['id']: r for r in mine}, load(ws, name, 'launched')
    for item in [i for i in ran if i not in by_id]:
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
    word, promoted, unproven = 'idle', [], None
    for row in mine:
        item, state = row['id'], row['state']
        if state == 'ready for release':
            word = 'ready-for-release' if word == 'idle' else word
            done = event.promote_runbooks(ws, item)[0]
            notes += [f'{item}: promoted {p}' for p in done]
            promoted += [Path(ws) / p for p in done] + ([Path(ws) / 'telemetry' / 'events' / f'{event.card_sid(ws, item)}.jsonl'] if done else [])
            continue
        if state not in OUR_LIMIT_STATES or item in pool:
            continue
        if item in waits:
            word = 'waiting' if word in ('idle', 'capped') else word
            continue
        if len(pool) + len(waits) >= int(cfg['cap']) or not items_room(ws):
            word = 'capped' if word == 'idle' else word
            continue
        why = collides(ws, item, agent=name)
        if why:
            tell(ws, name, [f'odd-id:{item}'], f'leaves the item {shown(item, 60)!r} alone: {why}, and its worker could write '
                 'there. Rename it or hand it to one agent or a person.', now, every=float('inf'))
            continue
        unproven = proven_or_told(ws, name, now) if unproven is None else unproven
        if unproven:
            notes.append(f'{item}: left unclaimed, the worker credentials are not proven')
            continue
        why = written(ws, cfg, 'claim', item)[1] if state == 'open' else not_ours(ws, cfg['assignee'], item)
        if why:
            notes.append(f'{item}: no worker started, {why}')
            continue
        ok, said = start(ws, cfg, pool, item, now, lane='item')
        if ok:
            ran[item] = pool[item]
            word = 'launched'
            notes.append(f'{item}: worker started')
        else:
            notes.append(f'{item}: the worker did not start ({said})')
    mark(ws, name, 'pool', json.dumps(pool))
    mark(ws, name, 'waits', json.dumps(waits))
    mark(ws, name, 'launched', json.dumps(ran))
    records = [Path(ws) / 'sessions' / i / outward.RECORD for i in by_id]
    return finish(ws, name, word, notes + share(ws, name, now, promoted + records + wrote))


def handed_over(ws, name, cfg, item, pool, waits, notes, now):
    """Apply a card worker's handover: every outward act from its files, through the one place that does them. False when
    its commit waits for the test environment's lock, so its word stays for the next tick."""
    word, value, said = outward.deliver(ws, item, f'agent {name}', lambda verb, *args: written(ws, cfg, verb, item, *args))
    notes += said
    if word == 'waiting':
        return False
    if word == 'asked':
        waits[item] = value
    elif word == 'ready':
        why = written(ws, cfg, 'move', item, *READY.split())[1]
        if why:
            notes.append(f'{item}: its proof is posted and it was not moved to {READY}: {why}')
    if word in ('failed', 'nothing'):
        tell(ws, name, [f'handover:{item}:{said[-1]}'], f'{item}: the worker\'s handover went nowhere. {said[-1]}', now,
             every=float('inf'))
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
    """The claims sweep: released lines for claims whose item is done, and (subject, line) for each stale claim. This
    machine's test-environment locks go first, so a done item's lock goes before its claim, whose release says it."""
    hours, done = float(cfg.get('claim_hours', 8)), lambda item: closed(ws, item)
    lines, stale = outward.swept(ws, done, hours, now, dry)
    more, later = claims.swept(ws, done, lambda holder: holder_ticked(ws, holder), hours, now, dry)
    return lines + more, stale + later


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
    ok, out = common.git(ws, 'log', '--reverse', '--format=%H%x1f%an', *span, timeout=60)
    return tip, [tuple(line.split('\x1f', 1)) for line in out.splitlines()] if ok else []


def approved(ws, commit, paths):
    """Whether the commit carries the yes the push hook accepts for each control path it changes. Its records are on the
    team's copy already, so each is read as the hook reads a standing one."""
    try:
        approvers = common.listed(common.parse_yaml(prepush.at(ws, f'{commit}^', 'workspace.yaml')), 'approvers')
        ledger, message = prepush.records(ws, commit), prepush.git(ws, 'log', '-1', '--format=%B', commit)
        spent = prepush.cited(prepush.git(ws, 'log', '-i', '--grep=^Approved-by:', '--format=%B', f'{commit}^'))
        standing = set(ledger)
        return prepush.adopted(ws, commit, approvers, ledger, standing) or all(
            prepush.not_covered(ws, message, p, approvers, ledger, standing, spent) is None for p in paths)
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
    for commit, author in commits:
        try:
            paths = prepush.control_changes(ws, commit)
        except prepush.CannotTell:
            flagged[f'never:{commit}'] = f'commit {commit[:10]} could not be read; check it by hand'
            continue
        if paths and not approved(ws, commit, paths):
            flagged[f'never:{commit}'] = (f'{shown(author, 60)}: commit {commit[:10]} changes '
                                          f'{", ".join(shown(p, 80) for p in paths)}, which no agent may change. '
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
        for item, at in pool.items():
            launched = when(at)
            if now - launched > stuck * 3600:
                found.append((2, f'{watched}: {item} has been in progress over {cfg.get("stuck_hours", 8)} hours with no report', f'stuck:{item}'))
        if mark(ws, watched, 'pause').exists() or (not here and far.get('paused')):
            found.append((4, f'{watched} is paused', f'paused:{watched}'))
    ok, status = common.git(ws, 'status', '--porcelain')
    old = [l[3:] for l in status.splitlines() if age_hours(ws, l[3:], now) > dirty] if ok else []
    if old:
        found.append((3, f'{len(old)} files uncommitted for over {cfg.get("dirty_hours", 1)} hours, such as {old[0]}', 'dirty'))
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
        if tell(ws, name, [key], text, now):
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
    return {'since': rows[-1]['at'], 'last_good': list(dict.fromkeys(r['last_good'] for r in rows if r['last_good'] not in builds))}, None


def release(ws, name, now=None, dry=False):
    now = now or time.time()
    cfg, held = begin(ws, name, now, dry)
    if held and not dry:
        return finish(ws, name, held, [])
    watching, seen, notes = load(ws, name, 'watching'), load(ws, name, 'seen'), []
    told, started = load(ws, name, 'told'), mark(ws, name, 'seen').exists()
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
        bad = []
        for system in common.listed(cfg, 'systems'):
            checks = slot_rows(ws, 'monitoring', 'checks', system)
            if not checks:
                bad.append(f'{system}: the monitoring slot reports no checks, so nothing can be called passing')
            bad += [f"{shown(system, 60)}/{shown(c.get('check'), 60)}: {shown(c.get('detail') or c.get('state'), 120)}"
                    for c in checks or [] if c.get('state') != 'passing']
        over = now - since > float(cfg.get('window_hours', 24)) * 3600
        verdict = 'FAIL' if bad else 'PASS' if over else 'WATCHING'
        if dry:
            notes += [f'would tell: {item}: {b}' for b in bad if f'{item}:{b}' not in told] or [f'{item}: {verdict}, nothing to tell']
            continue
        rec.parent.mkdir(parents=True, exist_ok=True)
        rec.write_text(f'# Release watch: {item}\n\nVerdict: {verdict}\n\nWindow opened: {stamp(since)}\n\n'
                       + (f"Last good build: {', '.join(good)}\n\n" if good else '') + ''.join(f'- {b}\n' for b in bad), encoding='utf-8')
        # the build to go back to comes first, so the notice's length cap never cuts it
        fail = f"{item}: release watch FAIL{', last good build ' + ', '.join(good) if good else ''}: "
        if bad and tell(ws, name, [f'{item}:{b}' for b in bad], fail + '; '.join(bad), now, every=float('inf')):
            notes.append(f'{item}: FAIL told')
        if over and not bad:
            del watching[item]
    if dry:
        return 'dry-run', notes
    mark(ws, name, 'watching', json.dumps(watching))
    mark(ws, name, 'seen', json.dumps(seen))
    records = sorted((Path(ws) / 'sessions' / 'release-monitor').glob('*.md'))
    said = share(ws, name, now, records)
    return finish(ws, name, 'told' if notes else 'quiet', notes + said)


# the core's own kinds: a tick here, or the core module that holds tick and FIELDS. A part declares the rest (`declared`).
KINDS = {'card': tick, 'monitor': monitor, 'release': release, 'review': 'review_agent'}
FIELDS = {'card': 'assignee: {name}\ncap: 1\ninterval: 15\nlaunch: agents/launch-{name}.sh\nstop: agents/stop-{name}.sh\n',
          'monitor': 'interval: 15\nwatches:\n  - <agent name>\nstuck_hours: 8\ndirty_hours: 1\n',
          'release': 'interval: 15\nsystems:\n  - <system name>\nwindow_hours: 24\nundeployed_days: 14\n'}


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
    p.add_argument('verb', choices=('run', 'new', 'tick', 'monitor', 'release', 'review', 'reviewed', 'not-reviewed', 'wait',
                                    'handover', 'pause', 'resume', 'last'))
    p.add_argument('name')
    p.add_argument('rest', nargs='*', help='new: KIND; wait: ITEM KEY; handover: ITEM; reviewed: REVIEW; not-reviewed: REVIEW WHY')
    for flag in ('--findings', '--diff'):
        p.add_argument(flag, help='reviewed: what the review worker wrote, in its worktree or sessions/REVIEW/')
    p.add_argument('--worktree', help='reviewed: ignored; the evidence is checked in the worktree the launch program named')
    p.add_argument('--dry-run', action='store_true', help='monitor, release: a trial tick that posts, shares and remembers nothing')
    a = p.parse_args(argv)
    ws = Path(a.ws).resolve()
    who = not_the_monitor(ws) if a.verb in STARTS else None
    if who:
        print(f'agent.py: {launch_refusal(who)}', file=sys.stderr)
        return 2
    if a.verb == 'wait':
        if len(a.rest) != 2:
            p.error('wait takes NAME ITEM KEY')
        print(wait(ws, a.name, *a.rest)[1][0])
    elif a.verb == 'handover':
        if len(a.rest) != 1:
            p.error('handover takes NAME ITEM')
        print(handover(ws, a.name, a.rest[0]))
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
