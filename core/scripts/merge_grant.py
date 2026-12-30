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
PREFORMATTED = re.compile(r'(?is)<pre\b.*?(?:</pre\s*>|\Z)')
# any other name with a dot in front may hold a tool's instructions or a build's definition
PLAIN_DOTFILES = {'.gitignore', '.gitkeep', '.editorconfig'}
LOCK_SECONDS, FETCH_SECONDS, NAMED = 10, 60, 5
# neither exists on any code host; 0 would read as "none given" to many programs
NO_REVIEW, NO_COMMIT, ASK_SECONDS = '2147483647', '0' * 40, 20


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
    # a quoted fence nobody closed, and what a page shows as it is, hold no entry either
    text = PREFORMATTED.sub('', re.sub(r'(?m)^[ \t]*(?:>[ \t]*)+(?=```|~~~)', '', text))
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
        ask = lambda *args: subprocess.run([*common.GIT, '-C', str(ws), *args], capture_output=True, timeout=FETCH_SECONDS, stdin=subprocess.DEVNULL)
        folders = [ask('ls-tree', '-z', common.team_ref(ws), path) for path in ('telemetry', 'telemetry/events')]
        there = ask('ls-tree', '-z', common.team_ref(ws), 'telemetry/events/')
        r = ask('grep', '-h', '-a', '--no-color', '--no-line-number', '--no-column', '-e', '', common.team_ref(ws), '--', ':(glob)telemetry/events/*.jsonl')
        whole = all(a.returncode == 0 for a in (*folders, there)) and r.returncode in (0, 1) and all(
            a.stdout.startswith(b'040000 tree ') or not a.stdout for a in folders) and all(row.startswith(b'100') for row in there.stdout.split(b'\0')[:-1])
    except (OSError, subprocess.SubprocessError):
        whole = False
    lines = [common.ledger_event(line) for line in r.stdout.decode('utf-8', 'replace').split('\n') if line.strip()] if whole else [None]
    if None in lines:
        raise Unknown("the ledgers on the team's branch cannot be read whole, so how many merges were made is unknown")
    return lines


def used(ws, g):
    # a merge another copy made counts from the moment the team's branch has it
    seen = {}
    for n, e in enumerate([*ledger(ws), *shared_lines(ws)]):
        if e.get('ev') == 'spend' and e.get('grant_id') == ident(g['title']) and not e.get('use'):
            seen[e.get('event_id') or n] = e
    return len(seen)


def settle(ws):
    if common.storage_of(ws) == 'git' and not common.ask_origin(ws, FETCH_SECONDS):
        note = common.branch_note(ws)
        raise Unknown("the team's branch could not be fetched, so whether the grant still stands is unknown" + (f': {note}' if note else ''))


def of_run(run):
    return [g for g in approval.grants(run.ws) if common.same(g['gate'], approval.MERGE_GATE) and g['target'] == run.name]


def repository(cfg, review):
    names, found = [common.repository_name(r) for r in common.listed(cfg, 'repositories')], common.REVIEW_ID.fullmatch(review)
    if found:
        return found[1] if found[1] in names else None
    return names[0] if len(names) == 1 else None


def one_review(cfg, a, b):
    names = [common.repository_name(r).casefold() for r in common.listed(cfg, 'repositories')]

    def parts(review):
        text = str(review).strip().casefold()
        found = common.REVIEW_ID.fullmatch(text)
        repo, local = (found[1], found[2]) if found else (names[0] if len(names) == 1 else None, text)
        return repo, local.lstrip('0') if local.isdigit() else local
    (repo, local), (other, its) = parts(a), parts(b)
    # an id that names no repository could be in any of them
    return local == its and (repo == other or None in (repo, other))


def rows_of(run):
    import run as runs
    seen = set()
    for n, line in enumerate(run.text('run-ledger').splitlines(), 1):
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if not line.strip() or line.startswith('#') or runs.SINCE.fullmatch(line) or cells in (['item', *runs.LEDGER_CELLS], ['---'] * (len(runs.LEDGER_CELLS) + 1)):
            continue
        if not line.startswith('| ') or not line.rstrip().endswith('|') or len(runs.ledger_of(line)) != 1 or cells[0] in seen:
            raise Unknown(f'line {n} of sessions/{run.name}/run-ledger.md cannot be read as the one row of an item, and that item may be behind the review request')
        seen.add(cells[0])
    return run.ledger()


def behind(run, item, review):
    import run as runs
    cfg = approval.approved_config(run.ws)
    others = [other for other in runs.trusted_runs(run.ws)[0] if other.name != run.name]
    found = [(r, i) for r in (run, *others) for i, row in rows_of(r).items() if one_review(cfg, row.get('review'), review)]
    return list(dict.fromkeys([(run, item), *found]))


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
        sid = (common.read_record(common.state_dir(run.ws) / f'active-sid.{session}') or '').split()[0]
    except IndexError:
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
    if not one_review(approval.approved_config(ws), row.get('review'), review):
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


def answer(ws, *call):
    try:
        return subprocess.run([str(ws / 'slots/code-host'), *call], cwd=ws, capture_output=True, timeout=ASK_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None


def merge_step(ws, repo):
    # what the code-host slot lacks for a merge, and what could not be told
    import slot
    if common.path_problem(ws, 'slots/code-host'):
        return [], [common.path_problem(ws, 'slots/code-host')]
    if not (ws / 'slots/code-host').is_file():
        return ['there is no program at slots/code-host'], []
    review = f'{repo}#{NO_REVIEW}' if len(common.listed(approval.approved_config(ws), 'repositories')) > 1 else NO_REVIEW
    try:
        said = answer(ws, 'status', review)
        if said and said.returncode == slot.NOT_FILLED:
            return ['slots/code-host has no `status` step (it answers 3, not filled in)'], []
        # an adapter that finds this request takes any id for one it knows, and could merge that one
        if not said or said.returncode == 0 and said.stdout.strip():
            return [], [f'its `status` {"answers for a request that does not exist" if said else f"did not answer in {ASK_SECONDS} seconds"}, so `merge` was not asked']
        if slot.unapproved(ws, 'code-host', ['merge', review], (approval.MERGE_GATE,)):
            return [], ['the team gates the call itself, so `merge` was not asked']
        said = answer(ws, 'merge', review, NO_COMMIT)
    except OSError as e:
        return [f'slots/code-host cannot be started ({e.strerror or e})'], []
    if not said:
        return [], [f'its `merge` did not answer in {ASK_SECONDS} seconds']
    if said.returncode == slot.NOT_FILLED:
        return ['slots/code-host has no `merge` step (it answers 3, not filled in)'], []
    return ['the `merge` step of slots/code-host says it merged a request that does not exist, so its word shows no merge'] if said.returncode == 0 else [], []


def status_lacks(run):
    import run as runs
    import slot
    rows = runs.slot_rows(run.ws, 'code-host', 'list') or []
    there = [r['review'] for r in rows if r.get('state') == 'open' and isinstance(r.get('review'), str) and slot.FINDING_ID.fullmatch(r['review'])]
    own = {row.get('review') for row in run.ledger().values()}
    review = next((r for r in there if r in own), next(iter(there), None))
    rows = runs.slot_rows(run.ws, 'code-host', 'status', review) if review else None
    if not rows or len(rows) != 1 or rows[0].get('state') != 'open':
        return []
    row = rows[0]
    usable = {'head': isinstance(row.get('head'), str) and COMMIT.fullmatch(row['head']), 'base': isinstance(row.get('base'), str) and COMMIT.fullmatch(row['base']),
              'checks': isinstance(row.get('checks'), dict), 'open_findings': type(row.get('open_findings')) is int}
    lacks = ', '.join(f'`{name}`' for name, there in usable.items() if not there)
    return [f'its `status` gives no usable {lacks} for {review}'] if lacks else []


STEP_HELP = (f'A person puts that right in slots/code-host as core/protocols/slots.md says, or takes the entry out of {approval.GRANTS} and merges on the code host, '
             'where `run.py state` then records it')


def readiness(run):
    # a run with no grant in force is asked nothing
    try:
        in_force = [g for g in of_run(run) if not g['problems'] and not ended(g)]
    except (OSError, ValueError):
        # a grants file nobody can read opens no merge
        in_force = []
    if not in_force or unshared(run.ws):
        return None, None
    lacks, unsure = merge_step(run.ws, in_force[0]['scope'][0])
    lacks = lacks or status_lacks(run)
    under = f"under the grant \"{shown(in_force[0]['title'], 100)}\""
    return (lacks and f"no merge {under} can go through: {'; '.join(lacks)}. {STEP_HELP}",
            unsure and f"whether a merge {under} can go through could not be told: {'; '.join(unsure)}")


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


def main_of(ws, item, repo):
    # asked of the repository's origin, since a worker can move any branch of a clone
    import own_change
    cfg = approval.approved_config(ws)
    entry = next((os.path.expanduser(r) for r in common.listed(cfg, 'repositories') if common.repository_name(r) == repo), '')
    clones = own_change.repositories(ws, item)
    if os.path.isabs(entry):
        asked, clones, origin = [entry], list(dict.fromkeys([entry, *clones])), 'origin'
    elif re.search('[:/]', entry):
        asked, origin = [ws], entry
    else:
        asked, origin = [c for c in clones if common.repository_name(c) == repo], 'origin'
    for folder in asked:
        try:
            said = os.fsdecode(own_change.git(folder, 'ls-remote', '--', origin, 'HEAD'))
        except own_change.Unread:
            continue
        tip = next((line.split('\t')[0] for line in said.splitlines() if line.endswith('\tHEAD')), '')
        if COMMIT.fullmatch(tip):
            return tip, clones
    raise Unknown(f'the main branch of {shown(repo, 60)} as its origin has it now could not be read')


def changed(ws, item, base, head, repo=None, main=None):
    # against main too: a base main has since taken back would hide what the merge puts there again
    import own_change
    repo = repo or repository(approval.approved_config(ws), '')
    try:
        tip, clones = main or main_of(ws, item, repo)
    except Unknown as e:
        return None, str(e)
    clone = next((c for c in clones if own_change.holds(c, base, head, tip)), None)
    if not clone:
        return None, (f"no clone of the team's repositories here holds all of {base[:12]}, {head[:12]} and {tip[:12]}, the main branch of {repo} now: "
                      'fetch, so that the changed files can be read')
    try:
        copy = own_change.copy_of(clone, ws)
        copy.commits(base, head, tip)
    except own_change.Unread as e:
        return None, f'the commits of {head[:12]} cannot be read: {e}'
    try:
        if own_change.merge_bases(copy, base, tip) != [base]:
            raise own_change.Unread
    except own_change.Unread:
        return None, f'{base[:12]}, which the code host compares against, is no commit of the main branch of {repo} as its origin has it now'
    files = {}
    try:
        for start in dict.fromkeys([base, *own_change.merge_bases(copy, tip, head)]):
            copy.folders(start, head)
            rows = own_change.raw_rows(own_change.git(copy, 'diff-tree', '-r', '-z', '--raw', '--no-abbrev', '--no-renames', '--no-relative',
                                                      '--ignore-submodules=none', start, head))
            for meta, path in rows:
                files[path] = files.get(path, False) or SUBMODULE in meta[:2]
    except own_change.Unread as e:
        return None, f'what git says of the changed files between {base[:12]} and {head[:12]} cannot be read{f": {e}" if str(e) else ""}'
    return (sorted(files.items()), None) if files else (None, f'{head[:12]} shows no changed file against {base[:12]}')


def unmatched(ws, item, repo, g):
    # one match in any repository of the scope is enough, since one line names the paths of all of them
    import own_change
    left, unread = list(g['data']), []
    for name in dict.fromkeys([repo, *g['scope']]) if left else ():
        try:
            tip, clones = main_of(ws, item, name)
            clone = next((c for c in clones if own_change.holds(c, tip)), None)
            if not clone:
                raise Unknown(f'no clone here holds {tip[:12]}, the main branch of {name} now: fetch')
            copy = own_change.copy_of(clone, ws)
            copy.folders(tip)
            names = os.fsdecode(own_change.git(copy, 'ls-tree', '-r', '-z', '--name-only', '--full-tree', tip)).split('\0')[:-1]
        except (Unknown, own_change.Unread) as e:
            unread.append(str(e))
            continue
        left = [p for p in left if not any(holds_data(n, [p]) for n in names)]
        if not left:
            break
    where = ' or '.join(g['scope'])
    return [f'its "Data-paths:" line protects nothing with a part of it: {shown(p, 120)} matches no file on the main branch of {where}'
            + (f" ({'; '.join(unread)})" if unread else '') for p in left]


def named(paths):
    return ', '.join(shown(p, 120) for p in paths[:NAMED]) + (f' and {len(paths) - NAMED} more' if paths[NAMED:] else '')


def touched(files, g, review):
    told = (('what steers agents or the checks (instructions, hooks, gates, slots, grants, a build\'s definition)', [p for p, _ in files if steers(p)]),
            ('a path with migrations or steps on production data', [p for p, _ in files if holds_data(p, g['data'])]),
            ('a repository inside the repository, whose content cannot be read', [p for p, inner in files if inner]))
    return [f'{review} changes {what}, which needs a typed yes: {named(paths)}' for what, paths in told if paths]


def closed_out(run, item, row):
    import run as runs
    try:
        runs.apart(run, item)
        phase = run.phases().get(item, 'Open')
        late = [] if phase == 'Ready for release' else [f'{item} is at {phase}, not at Ready for release']
        return late + runs.confirm(run, item, at=row)
    except (Exception, SystemExit) as e:
        return [f'the close-out checklist could not be read ({shown(str(e) or type(e).__name__, 200)})']


def validated(run, items, review, row):
    import event
    import hooks
    import run as runs
    if not runs.owner_gate(run.ws)[0]:
        return None, None
    ids = dict.fromkeys([review, *(r.ledger().get(i, {}).get('review') for r, i in items), (row or {}).get('review')])
    given = [e for i in ids if i for e in event.approvals_of(run.ws, event.OWNER_GATE, i)]
    at = [e for e in given if row and e.get('head') == row['head']]
    if at:
        return at[-1].get('by'), None
    last = given[-1].get('head') if given else None
    why = f"the one on record is for {shown(str(last)[:12], 40)}" if last else 'the one on record names no commit' if given else 'none is on record' + event.not_counted(run.ws, event.OWNER_GATE, review)
    head = row['head'][:hooks.HEAD_WORDS] if row else '<head>'
    return None, (f"{review} waits for its owner's validation at its newest commit ({why}): an approver types "
                  f'"Yes, validate {review} at {head}", and `{runs.typed(run)} validate {review}` then records it')


def evidence(run, item, review, g):
    sid, why = controller(run)
    lacks = [f'only the session that is the controller of the run {run.name} merges under it, and that is not shown: {why}'] if why else []
    # one status row for every piece of proof: read twice, the pieces could be of two commits
    row, odd = stands(run.ws, review)
    lacks += odd
    items, repo = behind(run, item, review), repository(approval.approved_config(run.ws), review)
    whole = row if row and all(isinstance(row.get(k), str) and COMMIT.fullmatch(row[k]) for k in ('head', 'base')) else None
    main = None
    if whole and not odd:
        try:
            main = main_of(run.ws, item, repo)
        except Unknown as e:
            lacks.append(str(e))
    at = {**(row or {}), 'review': str((row or {}).get('review')), 'main': main and main[0]}
    for its_run, i in items if whole and one_review(approval.approved_config(run.ws), row.get('review'), review) else ():
        where = '' if its_run is run else f' in the run {its_run.name}'
        lacks += [w if i in w and not where else f'{i}{where}: {w}' for w in closed_out(its_run, i, at) if w not in lacks]
    grades = {i: grade(run.ws, i) for _, i in items}
    lacks += [w for _, w in grades.values() if w]
    owner, why = validated(run, items, review, whole)
    lacks += [why] if why else []
    files, why = changed(run.ws, item, row['base'], row['head'], repo, main) if main else (None, None)
    lacks += [why] if why else touched(files or [], g, review)
    lacks += unmatched(run.ws, item, repo, g)
    if lacks:
        return None, lacks
    return Use(run, item, review, g, sid, row, items, [
        f"close-out checklist at {row['head']} of {', '.join(dict.fromkeys(i for _, i in items))}: nothing missing",
        f"checks passed at {row['head']}: {', '.join(row['checks'])}",
        'review by another session at that commit: on record, 0 open findings',
        f"{len(files)} changed file{'' if len(files) == 1 else 's'} against {row['base']} and the main branch: none that needs a typed yes",
        *(f"grade of {i}: {'/'.join(sides)}" for i, (sides, _) in grades.items()),
        f"owner's validation: {'by ' + owner if owner else 'off for the team'}"]), []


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
    def __init__(self, run, item, review, g, sid, row, items, proof):
        self.run, self.item, self.review, self.g, self.sid, self.row, self.items, self.proof = run, item, review, g, sid, row, items, proof
        self.head, self.line = row['head'], None

    def start(self):
        # the last look, then the use on record, then the merge: a call that dies in between has used one
        try:
            lacks = merge_step(self.run.ws, repository(approval.approved_config(self.run.ws), self.review))[0]
            return f"{'; '.join(lacks)}. {STEP_HELP}" if lacks else self.moved() or self.spend()
        except Unknown as e:
            return str(e)
        except (OSError, SystemExit) as e:
            return f'the merge could not be put on record first ({shown(e, 200)})'

    def moved(self):
        import run as runs
        ws = self.run.ws
        settle(ws)
        now = runs.Run(ws, self.run.name)
        if [(r.name, i) for r, i in behind(now, self.item, self.review)] != [(r.name, i) for r, i in self.items]:
            return f'the items behind {self.review} changed while its proof was read'
        for r, i in self.items:
            r = runs.Run(ws, r.name)
            if r.phases().get(i) != 'Ready for release' or runs.outdated(r, i):
                return f'{i} is no longer at Ready for release with {self.review} and a proof of its newest commit'
            held = r.merge_waits(i)
            if held:
                return f"the merge of {i} waits for {'; '.join(held)}"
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
        if of_run(run) or not common.listed(approval.approved_config(run.ws), 'approvers'):
            settle(run.ws)
        reasons = []
        for g in of_run(run):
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
    mine = [e for e in events if e.get('ev') == 'spend' and e.get('grant_id') and e.get('head') == head
            and one_review(approval.approved_config(ws), e.get('key'), review)]
    use = next((e for e in reversed(mine) if not e.get('use')), None)
    if not use:
        return None
    name = shown(use.get('grant'), HEADING_CHARS)
    if any(e.get('use') == use.get('event_id') for e in mine):
        return f'merged on the code host under the grant "{name}"'
    return f'merged on the code host; a merge under the grant "{name}" has no recorded end'
