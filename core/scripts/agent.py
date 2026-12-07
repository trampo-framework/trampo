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
import severity
from run import ITEM_ID, collides, credential_env, credentials_unproven, ported, slot_rows, worker_config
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
         'declined', 'reported')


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
        return program(ws, cfg, 'launch', item, env={**os.environ, **credential_env(worker_config(ws))[0], **ported(ports)})
    import reader
    scoped = credential_env(worker_config(ws))[0]
    env = {k: v for k, v in os.environ.items() if k not in scoped}
    ok, said = program(ws, cfg, 'launch', item, env={**env, 'TRAMPO_START': reader.start(ws, item, brief, kept(ws) / 'workers')})
    return ok, said if ok else reader.refusal(said)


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


def findings_answer(ws, now, verb, *args, unranked=None):
    """(rows, '', what it printed) of the findings slot's answer to one read verb now, each row checked as data and ranked by
    the team's mapping, an unmapped label added to unranked; or (None, why, '') when it gave no answer that is read. The
    agents' one way to read the slot."""
    text, why = answered(ws, 'findings', verb, *args)
    if text is None:
        # a slot that has no sources is one the team has not filled in, as the stub answers
        return None, 'it is not filled in' if why == 'it has no sources' else why, ''
    rows, why = finding_rows(verb, text, now, severity.table(ws), set() if unranked is None else unranked)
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
ISSUE = re.compile(r'^## issue-(\d+):', re.M)


def known_issue(ws, name, kind, now, fingerprint, failure, evidence, recheck, apply):
    """A new entry in the known-issues register under the agent's ledger of the day, as the register's write rules say,
    and its line at the top of For review: the path, or None when an entry carries the fingerprint already. The entry
    claims live state, so it carries its stamp."""
    text = memory_text(ws, KNOWN, Path(__file__).resolve().parent.parent / 'seeds' / KNOWN)
    if f'\nFingerprint: {fingerprint}\n' in text:
        return None
    sid, day = day_ledger(ws, name, kind, now), f'{datetime.fromtimestamp(now, timezone.utc):%Y-%m-%d}'
    n = max(map(int, ISSUE.findall(text)), default=0) + 1
    entry = (f'## issue-{n}: {failure} ({day}, {sid})\nFingerprint: {fingerprint}\nStatus: for review\n'
             f'As of {day} ({sid}); re-check: {recheck}\nEvidence: {evidence}\n**How to apply:** {apply}\n\n')
    top, head, review = text.partition('## For review\n')
    if not head:
        return remembered(ws, sid, KNOWN, text.rstrip('\n') + '\n\n' + entry)
    review = re.sub(r'^- none yet\n', '', review, count=1, flags=re.M)
    first = re.search(r'^- ', review, re.M)
    at = first.start() if first else len(review)
    return remembered(ws, sid, KNOWN, top + entry + head + review[:at] + f'- issue-{n}: {failure}\n' + review[at:])


def tick(ws, name, now=None):
    now = now or time.time()
    cfg, held = begin(ws, name, now)
    if held:
        return finish(ws, name, held, share(ws, name, now) if held == 'paused' else [])
    mine = slot_rows(ws, 'tracker', 'list', '--assignee', str(cfg['assignee']))
    if mine is None:
        return finish(ws, name, 'no-tracker', ['the tracker slot gave no answer: nothing is picked up this tick'])
    pool, waits, notes = load(ws, name, 'pool'), load(ws, name, 'waits'), []
    for item, entry, said in heard(ws, name, list(pool), now):
        key = str(said.get('key'))
        if said.get('verb') == 'wait' and item in pool and key in asked(ws):
            waits[item] = key
            del pool[item]
        elif said.get('verb') == 'handover' and item in pool:
            if not handed_over(ws, name, cfg, item, pool, waits, notes, now):
                continue
        else:
            notes.append(f'{item}: a word that is not a wait on a question asked from here was set aside')
        mark(ws, name, 'pool', json.dumps(pool))
        mark(ws, name, 'waits', json.dumps(waits))
        forget(ws, name, item, entry)
    approvers = common.listed(approval.approved_config(ws), 'approvers')
    for row in replies(ws):
        held = [i for i, k in waits.items() if k == row.get('key')]
        if not any(common.same(str(row.get('by') or ''), a) for a in approvers):
            notes += [f"{i}: {shown(row.get('by'), 60)} replied to {row.get('key')} and is not an approver, so the wait stays"
                      for i in held]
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
    return finish(ws, name, word, notes + share(ws, name, now, promoted + records))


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


def findings(ws, name, now, fetch=True):
    cfg = spec(ws, name)
    found = []
    if fetch:
        level(ws)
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
            f'would tell: {text}' for _, text, _ in findings(ws, name, now, fetch=False)]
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
    return 0


if __name__ == '__main__':
    sys.exit(main())
