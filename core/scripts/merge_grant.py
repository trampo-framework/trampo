#!/usr/bin/env python3
import contextlib
import fnmatch
import os
import re
import subprocess
import unicodedata
from datetime import date, timedelta

import approval
import common
from untrusted import SID_RE, shown

LONGEST = timedelta(days=14)
CEILING = re.compile(r'([1-9][0-9]{0,2})(?: merges?)?')
# letters, digits and `*` within one name; `**`, `?`, brackets and words such as "unknown" are no path
DATA_PATH = re.compile(r'(?=.*[/*.])(?=.*[^\W\d_]{2})(?:\./)?(?!.*\*\*)(?!(?:.*/)?\.\.?(?:/|$))[\w.*@+ -]+(?:/[\w.*@+ -]+)*/?')
COMMIT = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
SUBMODULE = '160000'
# any other name with a dot in front may hold a tool's instructions or a build's definition
PLAIN_DOTFILES = {'.gitignore', '.gitkeep', '.editorconfig'}
LOCK_SECONDS, FETCH_SECONDS, NAMED = 10, 60, 5


class Unknown(Exception):
    pass


def ident(title):
    return approval.sha(' '.join(str(title).split()).casefold())[:16]


def read_day(text):
    try:
        return date.fromisoformat(text) if approval.DAY.fullmatch(text) else None
    except ValueError:
        return None


def visible(text):
    import checks
    return checks.plain(text).partition('<!--')[0]


def entries_of(text):
    parts = re.split(r'(?m)^## +(.+)$', text)
    return [(title.strip(), approval.FIELD.findall(body)) for title, body in zip(parts[1::2], parts[2::2])]


def complete(g, body, text, cfg):
    # what only an entry for merging holds, and what it lacks: any problem and it opens nothing
    said = approval.FIELD.findall(body)
    names = [name for name, _ in said]
    f, out = {name: value.strip() for name, value in said}, g['problems']
    out += [f'its "{n}:" line is there twice, so what it says is unclear' for n in dict.fromkeys(names) if names.count(n) > 1]
    if [ident(title) for title, _ in entries_of(text)].count(ident(g['title'])) > 1:
        out.append('another entry has the same heading, so their merges cannot be counted apart')
    if (g['title'], said) not in entries_of(visible(text)):
        out.append('it stands in a comment or an example, so it is no entry')
    days = approval.DAY.findall(g['title'])
    begun, until = read_day(days[0]) if len(days) == 1 else None, read_day(f.get('Expires', ''))
    if not begun or begun > date.today():
        out.append('its heading names no single date of its own that is today or earlier')
    if not until:
        out.append('it has no "Expires:" line that is one date and nothing else, such as 2026-01-15')
    elif begun and not begun <= until <= begun + LONGEST:
        out.append(f'its "Expires:" date is before the entry\'s own date or more than {LONGEST.days} days after it')
    if g['holder'] != ['run']:
        out.append('its "Holder:" is not `run`: only the controller of the run named under "Target:" merges under it, never an agent or a worker')
    known = common.repository_names(cfg) - set(common.shared_names(cfg))
    out += [f'its "Scope:" names {shown(s, 60)}, which is not the short name of one repository under repositories:' for s in g['scope'] if s not in known]
    most = CEILING.fullmatch(g['ceiling'])
    if not most:
        out.append('it has no "Ceiling:" line that is a whole number from 1 to 999, the most merges it covers')
    paths = [p.strip() for p in f.get('Data-paths', '').split(',') if p.strip()]
    none = [p.casefold() for p in paths] == ['none']
    if not paths or not none and not all(map(DATA_PATH.fullmatch, paths)):
        out.append('it has no "Data-paths:" line that names the paths with database migrations or steps on production data in those repositories, '
                   'such as db/migrations/, *.sql, or that is `none`')
    if f.get('Merge-releases', '').casefold() != 'no':
        out.append('its "Merge-releases:" line is not `no`: where a merge releases to production, or nobody said, each merge needs a typed yes')
    g.update(until=until, most=int(most[1]) if most else 0, data=[] if none else paths, sha=approval.sha(repr((g['title'], said))),
             by=f.get('Approved-by', ''))


def ended(g):
    return f"it ended on {g['until']}" if g['until'] < date.today() else None


def unshared(ws):
    storage = common.storage_of(ws)
    if storage == 'git':
        there = common.git(ws, 'rev-parse', '--verify', '-q', common.team_ref(ws))[0]
        return None if there else "the team's branch cannot be read here, and an entry stands only there"
    if storage == 'files' and approval.approver(ws, approval.GRANTS):
        return None
    return f"no approver's yes to {approval.GRANTS} as it reads now is on record"


def ledger(ws):
    events, bad = common.load_events(ws)
    if bad:
        raise Unknown(f'the ledger cannot be read whole, so what was merged is unknown: {bad[0]}')
    return events


def shared_lines(ws):
    if common.storage_of(ws) != 'git':
        return []
    try:
        r = subprocess.run([*common.GIT, '-C', str(ws), 'grep', '-h', '-a', '-F', '--no-color', '--no-line-number', '--no-column', '-e', '"grant_id"',
                            common.team_ref(ws), '--', 'telemetry/events'], capture_output=True, timeout=FETCH_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        r = None
    lines = [common.ledger_event(line) for line in r.stdout.decode('utf-8', 'replace').splitlines()] if r and r.returncode in (0, 1) else [None]
    if None in lines:
        raise Unknown("the ledgers on the team's branch cannot be read, so how many merges were made is unknown")
    return lines


def used(ws, g):
    # a merge another copy made counts from the moment the team's branch has it
    seen = {}
    for n, e in enumerate([*ledger(ws), *shared_lines(ws)]):
        if e.get('ev') == 'spend' and e.get('grant_id') == ident(g['title']) and not e.get('use'):
            seen[e.get('event_id') or n] = e
    return len(seen)


def of_run(run):
    return [g for g in approval.grants(run.ws) if common.same(g['gate'], approval.MERGE_GATE) and g['target'] == run.name]


def repository(cfg, review):
    names, found = [common.repository_name(r) for r in common.listed(cfg, 'repositories')], common.REVIEW_ID.fullmatch(review)
    if found:
        return found[1] if found[1] in names else None
    return names[0] if len(names) == 1 else None


def closed(run, review, g):
    why = [*g['problems']] or [w for w in (unshared(run.ws), ended(g)) if w]
    repo = repository(approval.approved_config(run.ws), review)
    if not why and repo not in g['scope']:
        why = [f"{review} is in {repo or 'a repository that cannot be told'}, and it names {', '.join(g['scope'])}"]
    if not why:
        spent = used(run.ws, g)
        why = [f"it covers {g['most']}, and {spent} {'was' if spent == 1 else 'were'} started under it"] if spent >= g['most'] else []
    return why


def controller(run):
    import agent
    import event
    import reader
    import run as runs
    session, folder = common.runtime_session_id(), common.proof_dir(run.ws) / 'workers'
    if any(os.environ.get(v) for v in (runs.WORKER_ENV, agent.AGENT_ENV, reader.ENV)) or event.bound_item() != '':
        return None, 'it is a worker or an agent, or stands where one writes'
    if not common.identity(run.ws) or agent.acting(run.ws):
        return None, 'this copy acts as an agent, or names nobody'
    if not SID_RE.fullmatch(session):
        return None, 'no assistant session makes this call'
    try:
        sid = (common.state_dir(run.ws) / f'active-sid.{session}').read_text(encoding='utf-8').split()[0]
    except (OSError, ValueError, IndexError):
        return None, 'this session holds no ledger open'
    events, items = ledger(run.ws), set(run.ledger())
    mine = [e for e in events if e.get('sid') == sid]
    begun = next((e for e in mine if e.get('ev') == 'start'), {})
    if (begun.get('kind'), begun.get('subject'), begun.get('bound')) != ('run', run.name, '') or any(e.get('ev') == 'end' for e in mine):
        return None, f'the ledger this session holds open is not the open one of the run {run.name}'
    if any(folder.glob(f'*/{session}')) or any(e.get('ev') == 'start' and e.get('sitting') == session and e.get('subject') in items for e in events):
        return None, 'this session worked on an item of the run'
    return sid, None


def grade(ws, item):
    import colours
    try:
        sides = colours.effective(colours.load(ws, item))
    except (colours.Refused, AttributeError, KeyError, OSError, TypeError, ValueError):
        sides = ('unreadable',)
    if 'red' in sides:
        return sides, f'{item} is graded Red, so a person drives it'
    if None in sides:
        return sides, f'{item} is not graded for both sides, before work and before release (colours.py)'
    if not set(sides) <= set(colours.COLOURS):
        return sides, f'the grade of {item} cannot be read'
    return sides, None


def stands(ws, review):
    import run as runs
    rows = runs.slot_rows(ws, 'code-host', 'status', review)
    if not rows or len(rows) != 1:
        return None, [f'the status of {review} could not be read from the code-host slot as one row']
    row, lacks = rows[0], []
    if row.get('review') != review:
        lacks.append(f"the code host answered for {shown(row.get('review'), 60)}, not for {review}")
    if row.get('state') != 'open':
        lacks.append(f"the state of {review} is {shown(row.get('state') or 'not given', 40)}, not open")
    for name, what in (('head', 'its newest commit'), ('base', 'the commit it is compared against')):
        if not (isinstance(row.get(name), str) and COMMIT.fullmatch(row[name])):
            lacks.append(f'the status of {review} gives no full {name}, {what}')
    if row.get('head') and row.get('head') == row.get('base'):
        lacks.append(f'{review} has the same head and base, so what it changes is unknown')
    ran = row.get('checks')
    if not isinstance(ran, dict):
        lacks.append(f'the checks of {review} could not be read')
    elif not ran:
        lacks.append(f'no check ran on {review}')
    else:
        odd = [f'{shown(n, 60)} is {shown(s, 40)}' for n, s in ran.items() if s != 'passed']
        lacks += [f"checks not passed on {review}: {', '.join(odd)}"] if odd else []
    if type(row.get('open_findings')) is not int or row['open_findings']:
        lacks.append(f"the open findings of {review} are {shown(row.get('open_findings', 'not given'), 40)}, not 0")
    return row, lacks


def folded(path):
    # a disk or a tool can take two spellings of one name for the same file
    text = unicodedata.normalize('NFKC', path)
    return ''.join(c for c in text if unicodedata.category(c) != 'Cf').casefold()


def steers(path):
    # wider than the workspace's own list: a product repository holds instructions, hooks and builds at any depth
    import instructions
    path = folded(path)
    names = {n.casefold() for n in (*instructions.RUNTIME, instructions.WORKSPACE, instructions.TEAM_RULES, 'SKILL.md', 'hooks.json', 'grants.md',
                                    'approval-gates.md')}
    parts = path.split('/')
    dotted = any(p.startswith('.') and not (p in PLAIN_DOTFILES and n == len(parts) - 1) for n, p in enumerate(parts))
    return approval.is_control(path) or approval.is_control(f'{path}/x') or dotted or parts[0] == 'hooks' or bool(names & set(parts))


def holds_data(path, patterns):
    parts = folded(path).split('/')
    for pattern in patterns:
        want = [w for w in folded(pattern).removeprefix('./').split('/') if w]
        if any(all(map(fnmatch.fnmatchcase, parts[i:], want)) for i in range(len(parts) - len(want) + 1)):
            return True
    return False


def changed(ws, item, base, head):
    # two commit ids name two trees whatever a worker did to the clone's branches, and no copy of the diff can be cut off
    import own_change
    why = f'no clone of the team\'s repositories here holds both {base[:12]} and {head[:12]}: fetch, so that the changed files can be read'
    for repo in own_change.repositories(ws, item):
        try:
            if any(own_change.words(repo, 'cat-file', '-t', c) != ['commit'] for c in (base, head)):
                continue
            out = os.fsdecode(own_change.git(repo, 'diff-tree', '-r', '-z', '--raw', '--no-abbrev', '--no-renames', '--no-relative', '--ignore-submodules=none',
                                             base, head))
        except own_change.Unread:
            continue
        parts = out.split('\0')[:-1]
        rows = [(meta[1:].split(' '), path) for meta, path in zip(parts[::2], parts[1::2])]
        if len(parts) % 2 or any(len(meta) != 5 for meta, _ in rows):
            return None, f'what git says of the changed files between {base[:12]} and {head[:12]} cannot be read'
        return ([(path, SUBMODULE in meta[:2]) for meta, path in rows], None) if rows else (None, f'{head[:12]} shows no changed file against {base[:12]}')
    return None, why


def named(paths):
    return ', '.join(shown(p, 120) for p in paths[:NAMED]) + (f' and {len(paths) - NAMED} more' if paths[NAMED:] else '')


def touched(files, g, review):
    told = (('what steers agents or the checks (instructions, hooks, gates, slots, grants, a build\'s definition)', [p for p, _ in files if steers(p)]),
            ('a path with migrations or steps on production data', [p for p, _ in files if holds_data(p, g['data'])]),
            ('a repository inside the repository, whose content cannot be read', [p for p, inner in files if inner]))
    return [f'{review} changes {what}, which needs a typed yes: {named(paths)}' for what, paths in told if paths]


def closed_out(run, item):
    import run as runs
    try:
        runs.apart(run, item)
        return runs.confirm(run, item, proven=True)
    except (Exception, SystemExit) as e:
        return [f'the close-out checklist could not be read ({shown(str(e) or type(e).__name__, 200)})']


def evidence(run, item, review, g):
    import event
    import run as runs
    sid, why = controller(run)
    lacks = [f'only the session that is the controller of the run {run.name} merges under it, and that is not shown: {why}'] if why else []
    lacks += closed_out(run, item)
    grades = {i: grade(run.ws, i) for i in dict.fromkeys([item, *(i for i, r in run.ledger().items() if r.get('review') == review)])}
    lacks += [w for _, w in grades.values() if w]
    gated, owner = runs.owner_gate(run.ws)[0], event.approver_of(run.ws, event.OWNER_GATE, review)
    if gated and not owner:
        lacks.append(f"{review} waits for its owner's validation")
    row, odd = stands(run.ws, review)
    lacks += [w for w in odd if w not in lacks]
    files, why = changed(run.ws, item, row['base'], row['head']) if row and not odd else (None, None)
    lacks += [why] if why else touched(files or [], g, review)
    if lacks:
        return None, lacks
    return Use(run, item, review, g, sid, row, [
        f'close-out checklist of {item}: nothing missing', f"checks passed at {row['head']}: {', '.join(row['checks'])}",
        'review by another session at that commit: on record, 0 open findings',
        f"{len(files)} changed file{'' if len(files) == 1 else 's'} against {row['base']}: none that needs a typed yes",
        *(f"grade of {i}: {'/'.join(sides)}" for i, (sides, _) in grades.items()),
        f"owner's validation: {'by ' + owner if gated else 'off for the team'}"]), []


@contextlib.contextmanager
def alone(ws):
    import run as runs
    f = common.proof_dir(ws) / 'merge-grants.lock'
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        lock = f.open('a')
    except OSError as e:
        raise Unknown(f'the count of its merges could not be held for this call ({e.strerror or e})')
    with lock:
        try:
            runs.hold(lock, LOCK_SECONDS)
        except OSError as e:
            raise Unknown(f'the count of its merges could not be held for this call ({e.strerror or e})')
        yield


class Use:
    def __init__(self, run, item, review, g, sid, row, proof):
        self.run, self.item, self.review, self.g, self.sid, self.row, self.proof = run, item, review, g, sid, row, proof
        self.head, self.line = row['head'], None

    def start(self):
        # the last look, then the use on record, then the merge: a call that dies in between has used one
        try:
            return self.moved() or self.spend()
        except Unknown as e:
            return str(e)
        except (OSError, SystemExit) as e:
            return f'the merge could not be put on record first ({shown(e, 200)})'

    def moved(self):
        import run as runs
        ws = self.run.ws
        # named in full: a clone set to fetch less would keep its old copy and say nothing
        team = f'+refs/heads/{common.branch_of(ws)}:{common.team_ref(ws)}'
        if common.storage_of(ws) == 'git' and not common.git(ws, 'fetch', '-q', 'origin', team, timeout=FETCH_SECONDS)[0]:
            return "the team's branch could not be fetched, so whether the grant still stands is unknown"
        now = runs.Run(ws, self.run.name)
        if now.phases().get(self.item) != 'Ready for release' or now.ledger().get(self.item, {}).get('review') != self.review or runs.outdated(now, self.item):
            return f'{self.item} is no longer at Ready for release with {self.review} and a proof of its newest commit'
        row, lacks = stands(ws, self.review)
        if not lacks and (row['head'], row['base']) != (self.head, self.row['base']):
            lacks = [f"{self.review} moved while its proof was read: it is at {row['head'][:12]} against {row['base'][:12]} now"]
        return '; '.join(lacks) or None

    def spend(self):
        ws = self.run.ws
        with alone(ws):
            g = next((g for g in of_run(self.run) if g.get('sha') == self.g['sha']), None)
            why = closed(self.run, self.review, g) if g else ["its entry no longer stands as it was read on the team's branch"]
            if why:
                return f"the grant \"{shown(self.g['title'], 100)}\" does not open it: {'; '.join(why)}"
            by = next((a for a in common.listed(approval.approved_config(ws), 'approvers') if g['by'].casefold().startswith(a.casefold())), None)
            self.line = common.append(ws, self.sid, {
                'ev': 'spend', 'kind': 'run', 'gate': approval.MERGE_GATE, 'subject': self.item, 'key': self.review, 'head': self.head,
                'grant': shown(g['title'], 200), 'grant_id': ident(g['title']), 'grant_sha': g['sha'], 'by': by, 'refs': self.proof})
        return None

    def done(self):
        with contextlib.suppress(OSError, SystemExit):
            common.append(self.run.ws, self.sid, {'ev': 'spend', 'kind': 'run', 'gate': approval.MERGE_GATE, 'key': self.review, 'head': self.head,
                                                  'grant_id': self.line['grant_id'], 'use': self.line['event_id'], 'outcome': 'merged'})


def proven(run, item, review):
    # the use to merge with, or what to add to the refusal: nothing where no entry names this run
    try:
        found = of_run(run)
        reasons = []
        for g in found:
            why = closed(run, review, g)
            if not why:
                use, why = evidence(run, item, review, g)
                if use:
                    return use, ''
            reasons.append(f". The grant \"{shown(g['title'], 100)}\" does not open it: {'; '.join(why)}")
        return None, ''.join(reasons)
    except Unknown as e:
        return None, f'. No grant opens it: {e}'


HEADING_CHARS = 40


def recorded(ws, review, head):
    events = common.load_events(ws)[0]
    mine = [e for e in events if e.get('ev') == 'spend' and e.get('grant_id') and (e.get('key'), e.get('head')) == (review, head)]
    use = next((e for e in reversed(mine) if not e.get('use')), None)
    if not use:
        return None
    name = shown(use.get('grant'), HEADING_CHARS)
    if any(e.get('use') == use.get('event_id') for e in mine):
        return f'merged on the code host under the grant "{name}"'
    return f'merged on the code host; a merge under the grant "{name}" has no recorded end'
