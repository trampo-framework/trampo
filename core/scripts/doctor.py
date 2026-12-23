#!/usr/bin/env python3
"""Check a Trampo workspace's health.

  doctor.py WORKSPACE [--rebuild]

Exit 1 on any FAIL. On storage: files the journal in telemetry/events/ is what a missing or changed memory file
is checked against, and --rebuild puts back what is missing. Size and routing only warn: a team tunes the caps.
"""
import json
import math
import os
import re
import sys
import time
from pathlib import Path

import checks
import common
import hours
import handover
import instructions
from common import config, listed, load_events, path_problem
from instructions import TEAM_RULES
from slot import team_names, team_slot, used
from untrusted import shown, suggest

SYNC_ROOT_MARKERS = ('/dropbox', '/onedrive', '/library/cloudstorage/', '/mobile documents/', '/google drive', '/icloud')
SECRET_PATTERNS = [
    ('a cloud access key', re.compile(r'\bAKIA[0-9A-Z]{16}\b')),
    ('a private key', re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----')),
    ('a code-host token', re.compile(r'\bgh[pousr]_[A-Za-z0-9]{36,}\b')),
    ('an api key', re.compile(r'\bsk-[A-Za-z0-9_-]{20,}\b')),
    ('a password assignment', re.compile(r'(?i)\b(password|passwd|secret|token)\s*[:=]\s*\S{6,}')),
]
# ponytail: regex guesses, not detection. English street words and common phone shapes only, and a
# person's name is never caught. Upgrade path: a per-team pattern list in workspace.yaml, or a PII library.
PERSONAL_PATTERNS = [
    ('an email address', re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b')),
    ('a phone number', re.compile(r'(?<![\w.+-])(?:\+\d[\d ()-]{7,}\d|\(?0\d[\d ()-]{6,}\d|\d{3}[ .-]\d{3}[ .-]\d{4})(?![\w-])')),
    ('a street address', re.compile(r'\b\d{1,5}[A-Za-z]? (?:[A-Z][a-z]+ ){1,3}'
                                    r'(?:Street|St|Road|Rd|Lane|Ln|Court|Ct|Avenue|Ave|Drive|Dr|Close|Place|Pl|Way)\b')),
]
# Dates and times are digits and dashes too, and every record is full of them
TIMESTAMP = re.compile(r'\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?')
TEXT_SUFFIXES = ('.md', '.yaml', '.yml', '.json', '.txt')
LIVE_STATE = re.compile(r'(?i)\b(enabled|disabled|deployed|turned (on|off)|switched (on|off)|is (on|off)|scheduled|runs every|current version)\b')
STAMP = re.compile(r'(?m)^As of \d{4}-\d{2}-\d{2} \([^)]+\); re-check: (.+)$')
SENSITIVE_SHOWN = 10
# Documents, archives, screenshots and recordings: where exports of real data and pictures of real screens end up
NOT_FOR_GIT = ('pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'key', 'numbers', 'pages', 'zip', 'tar', 'gz', 'tgz', '7z',
               'png', 'jpg', 'jpeg', 'gif', 'heic', 'webp', 'mov', 'mp4', 'har')


def words(path):
    return len(path.read_text(encoding='utf-8', errors='ignore').split())


OWN_FOLDERS = ('.git', '.trampo')


def walk(ws):
    """(real files, links) under the workspace. A link is listed and never followed, so no scan reads anything
    outside the workspace. `.git` and this copy's own state are not the team's text."""
    files, links = [], []
    for here, dirs, names in os.walk(ws):
        for name in list(dirs):
            if name in OWN_FOLDERS or (Path(here) / name).is_symlink():
                dirs.remove(name)
                if name not in OWN_FOLDERS:
                    links.append(Path(here) / name)
        for name in names:
            (links if (Path(here) / name).is_symlink() else files).append(Path(here) / name)
    return sorted(files), sorted(links)


def entries(text):
    """(heading, body) of each `## ` entry of a memory file."""
    parts = re.split(r'(?m)^## +(.+)$', text)
    return list(zip(parts[1::2], parts[2::2]))


def unstamped_claims(text):
    """Headings that claim live state with no `As of <date> (<source>); re-check: <command>` line under them. The claim
    is the heading: matching the body would flag every How to apply that mentions a deploy."""
    return [head for head, body in entries(text) if LIVE_STATE.search(head) and not STAMP.search(body)]


def check_sensitive(ws, files, patterns):
    hits = []
    for f in files:
        if f.suffix not in TEXT_SUFFIXES:
            continue
        for n, line in enumerate(f.read_text(encoding='utf-8', errors='ignore').splitlines(), 1):
            plain = TIMESTAMP.sub(' ', line)
            for kind, pat in patterns:
                if pat.search(plain):
                    hits.append(f'{f.relative_to(ws).as_posix()}:{n} looks like {kind}. Nothing sensitive lives in the workspace: '
                                'take it out, or keep a reference to where the real thing is stored')
    return hits[:SENSITIVE_SHOWN] + ([f'... and {len(hits) - SENSITIVE_SHOWN} more lines that look sensitive'] if len(hits) > SENSITIVE_SHOWN else [])


def loaded_at_start(ws, files):
    """The workspace files the runtime loads at a session's start: its instruction files and what they import."""
    return instructions.imported(ws, instructions.loaded_by_itself(ws, files)) & set(files)


def start_hook_names(ws, files, name):
    """True when a start hook in the workspace's own settings names the file."""
    f = ws / '.claude' / 'settings.json'
    try:
        return f in files and name in json.dumps(json.loads(f.read_text(encoding='utf-8'))['hooks']['SessionStart'])
    except (ValueError, KeyError, TypeError):
        return False


def check_team_rules(ws, files):
    if ws / TEAM_RULES not in files or ws / TEAM_RULES in loaded_at_start(ws, files) or start_hook_names(ws, files, TEAM_RULES):
        return []
    fix = (f'Add the line `@{TEAM_RULES}` at the end of CLAUDE.md' if ws / 'CLAUDE.md' in files else
           f'Create CLAUDE.md with the lines `@AGENTS.md` and `@{TEAM_RULES}`')
    return [f"the team's own rules in {TEAM_RULES} are not in force: nothing a session loads at its start brings them in. {fix}, with an "
            "approver's yes naming CLAUDE.md, since it is a control file"]


def check_planted(ws):
    """What would steer a session, where workers write: one that takes it follows a worker's words as the team's."""
    return [f'{folder}/{shown(rel)} is {instructions.STEERS}, in a folder workers write: a person reads it and removes it'
            for folder in instructions.WORKERS_WRITE for rel in instructions.planted(ws / folder)]


def check_excludes(ws):
    """Whether the team's settings keep a session from loading instructions out of the folders workers write."""
    line = f'"claudeMdExcludes": {json.dumps(instructions.SHARED_EXCLUDES)}'
    try:
        has = handover.value(handover.team_settings(ws), 'claudeMdExcludes')
    except (OSError, ValueError) as e:
        return [f'{handover.SETTINGS} cannot be read ({shown(str(e))}): no worker starts until a person fixes it, and it needs the line {line}']
    if not set(instructions.SHARED_EXCLUDES) <= set(has):
        return [f'a session that reads a record would load an instruction file left there: add the line {line} to {handover.SETTINGS}']
    if 'sessions' in ws.parent.parts:
        return [f'{ws} is under a folder named sessions, so the claudeMdExcludes line in {handover.SETTINGS} hides the workspace\'s own rules '
                'too: move the workspace']
    return []


def check_journal(ws, events, rebuild):
    import event
    fails = []
    state, conflicts = event.replay(events)
    fails += [f'concurrent edit, merge by hand from the journal: {shown(c)}' for c in conflicts]
    for p, text in state.items():
        why = path_problem(ws, p)
        if why:
            fails.append(f'journal: {shown(why)}')
            continue
        f = ws / p
        if rebuild and text is not None and not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding='utf-8')
        if (f.read_text(encoding='utf-8') if f.exists() else None) != text:
            fails.append(f'{shown(p)} differs from its journal: a person may have edited it by hand, or a sync client kept another '
                         f"copy. Read the difference ({suggest('event.py journal --ws . --sid <sid> --path {p} --diff', p=p)}), show "
                         'it to a person in plain words and ask whether to keep it. Yes: --adopt --accepted-by "<who said yes>". '
                         'No: --restore. Never overwrite it unseen')
    return fails


def check_file_types(ws):
    """Files git would take that the workspace never keeps by default. Only what the ignore file lets through is named."""
    ok, out = common.git(ws, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', *(f'*.{x}' for x in NOT_FOR_GIT))
    return [f'{shown(p, 120)}: documents, archives, screenshots and recordings never go into git by default. Put one derived '
            'from production in the evidence slot (slot.py . evidence put <file> <subject>) and commit only the row it prints, '
            'add its type to .gitignore, or, when it is meant for the workspace, a person says so and adds it by name'
            for p in out.split('\0') if ok and p]


def alert_hours_problem(cfg):
    try:
        ok = float(cfg.get('alert_action_hours', 24)) > 0
    except (TypeError, ValueError):
        ok = False
    return None if ok else 'alert_action_hours is a number of hours above 0'


def check_incidents(ws):
    """An incident folder is a record only with its three files and its row in the index every triage is found by."""
    top = ws / 'incidents'
    index = (top / 'index.md').read_text(encoding='utf-8', errors='ignore') if (top / 'index.md').is_file() else ''
    fails = []
    for d in sorted(x for x in top.iterdir() if x.is_dir() and not x.is_symlink()) if top.is_dir() else []:
        fails += [f'incidents/{d.name}/{name} is missing: an incident folder holds README.md, analysis.md and actions.md'
                  for name in ('README.md', 'analysis.md', 'actions.md') if not (d / name).is_file()]
        why = checks.closed_problem(ws, d.name)
        if why:
            fails.append(f'incidents/{d.name}/README.md says status: closed and {why}')
        if d.name not in index:
            fails.append(f'incidents/{d.name}/ has no row in incidents/index.md: every triage gets one, in the commit that creates the folder')
    return fails


def check_runbook_watch(ws):
    """A check title written twice in a system runbook's watch section: the first entry is used, so a person removes the other."""
    fails = []
    for f in sorted((ws / 'runbooks' / 'systems').glob('*.md')) if (ws / 'runbooks' / 'systems').is_dir() else []:
        dup = checks.duplicates(f.read_text(encoding='utf-8', errors='replace'))
        if dup:
            fails.append(f'runbooks/systems/{f.name}: the Production watch section has more than one entry titled '
                         f'{", ".join(repr(d) for d in dup)}; only the first is used, so remove or rename the others')
    return fails


def check_runbook_runs(ws):
    """A watch entry whose `run:` line still holds a placeholder or a _(verify)_ mark: it would fail for ever."""
    warns = []
    for f in sorted((ws / 'runbooks' / 'systems').glob('*.md')) if (ws / 'runbooks' / 'systems').is_dir() else []:
        for title, entry in checks.watch_parts(f.read_text(encoding='utf-8', errors='replace')):
            run = entry.get('run', '')
            if run and ('_(verify)_' in run or checks.PLACEHOLDER.search(run)):
                warns.append(f'runbooks/systems/{f.name}: the check {title!r} still has a placeholder in its run line, so the monitor cannot start it '
                             'and the release watch reads it as unknown: finish the command or remove the entry')
            flag = entry.get('security')
            if flag is not None and any(v.strip().strip('"\'').strip().casefold() not in ('yes', 'no', 'true', 'false') for v in flag.split('\n')):
                warns.append(f'runbooks/systems/{f.name}: the check {title!r} has a `security:` value that is not yes, no, true or false: '
                             'any value but no or false counts as security, so it is never proposed for removal')
        body = checks.section(checks.plain(f.read_text(encoding='utf-8', errors='replace')), checks.WATCH) or ''
        if re.search(rf'(?mi)^[ \t]*[-*+][ \t]+(?:{"|".join(checks.KEYS)}):', body):
            warns.append(f'runbooks/systems/{f.name}: a Production watch entry writes a key as a bullet (`- run: ...`): it is read, '
                         'but write it as a plain `key: value` line so every reader agrees')
    return warns


# The totals line of `event.py stats`, as a review file quotes it. It names its own window, so it is counted again
STATS_LINE = re.compile(r'stats (?:all dates|since (\d{4}-\d{2}-\d{2})), as of (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z): '
                        r'[^\n`]*?counted by session')
REVIEW_SECTIONS = ('Repeated causes', 'Standing warnings')


def check_reviews(ws, events, files):
    """Every review file holds both required sections, and the newest quotes a totals line the ledger still gives."""
    fails = []
    reviews = sorted(f for f in files if f.parent == ws / 'retros' and f.suffix == '.md')
    for f in reviews:
        rel, text = f.relative_to(ws).as_posix(), f.read_text(encoding='utf-8', errors='ignore')
        for name in REVIEW_SECTIONS:
            if not re.search(rf'(?ims)^##\s+{re.escape(name)}\s*$\s*\S', text):
                fails.append(f'{rel} has no "{name}" section, or it is empty: '
                             + ('each repeat with its sessions and what would stop it, or that none was found and how many '
                                'sessions were compared' if name == REVIEW_SECTIONS[0] else
                                'each health check warning that outlived a review window, with the fix made or the person asked'))
        if f != reviews[-1]:
            continue
        quoted = STATS_LINE.search(text)
        true = common.stats_lines(events, quoted.group(1) or '', quoted.group(2))[0] if quoted else ''
        if not quoted:
            fails.append(f'{rel} quotes no totals line. Every number in a review comes from a command: run '
                         'event.py stats --ws . and copy its first line into the file, word for word')
        elif quoted.group(0) != true:
            fails.append(f'{rel}: the totals line it quotes does not match the ledger, which gives: {true}. '
                         "Work written before that time may have arrived from a colleague's copy since the review. "
                         'Run event.py stats --ws . again and copy its first line word for word; correct every number '
                         'in the file that was taken from the old one')
    return fails


IMPROVEMENTS = 'memory/dev/improvements.md'
IMPROVEMENT_COLUMNS = ('edit', 'date', 'measure', 'by how much', 'verdict', 'cohorts')
IMPROVEMENT_VERDICTS = ('too-early', 'confounded', 'helped', 'no observed effect', 'hurt')


def check_improvements(ws, files):
    """Every row of the improvements table the weekly review keeps carries its date, the measure the edit should move, by how
    much, a verdict and the cohort sizes on both sides of it: a row without them says nothing a later review can judge."""
    fails = []
    for f in (f for f in files if f.relative_to(ws).as_posix() == IMPROVEMENTS):
        rows = [[c.strip() for c in l.strip().strip('|').split('|')] for l in f.read_text(encoding='utf-8', errors='ignore').splitlines()
                if l.lstrip().startswith('|')]
        if [c.lower() for c in rows[0]] != list(IMPROVEMENT_COLUMNS) if rows else True:
            fails.append(f"{IMPROVEMENTS}: its table has the columns {', '.join(IMPROVEMENT_COLUMNS)}, in that order")
            continue
        for row in rows[1:]:
            if not set(''.join(row)) - set('-: '):
                continue
            edit, day, measure, amount, verdict, cohorts = (row + [''] * 6)[:6]
            lacks = [word for word, ok in (
                ('its date', re.fullmatch(r'\d{4}-\d{2}-\d{2}', day)), ('the measure it should move', measure), ('by how much', amount),
                (f"a verdict ({', '.join(IMPROVEMENT_VERDICTS)})", verdict in IMPROVEMENT_VERDICTS),
                ('the cohort sizes on both sides', len(re.findall(r'\d+', cohorts)) >= 2)) if not ok]
            if lacks:
                fails.append(f'{IMPROVEMENTS}: the row "{shown(edit, 60)}" lacks {", ".join(lacks)}')
    return fails


NO_BACKSTOP = re.compile(r'(?i)(?:nothing|none|no|not yet|n/?a|tbd|todo|unknown|\?+)(?: yet| so far| for now)?[\s.!]*')


def extra_checks(ws, cfg, events, files):
    """(fails, warns) from the modules that own a file's rules."""
    import approval
    fails, warns = approval.grant_findings(ws, cfg)
    gated = cfg.get('gated_commands') if isinstance(cfg.get('gated_commands'), dict) else {}
    backstops = cfg.get('backstops') if isinstance(cfg.get('backstops'), dict) else {}
    slots = used(ws)
    for g, pattern in gated.items():
        try:
            blank = not isinstance(pattern, str) or not pattern.strip() or not re.compile(pattern)
        except re.error:
            blank = True
        if blank:
            fails.append(f'gated_commands: "{shown(g, 80)}" has no pattern the hook can read, so it gates nothing: a person writes '
                         'the pattern over the words of the command that performs the action, or removes the line')
            continue
        for slot in slots:
            f = Path(ws) / 'slots' / slot
            if 'slot' in pattern and slot in pattern and (not f.is_file() or 'is not filled in' in f.read_text(encoding='utf-8', errors='ignore')):
                warns.append(f'the gated action "{shown(g, 80)}" is written over the {slot} slot, and the {slot} slot is not filled in: '
                             'nothing performs the action through it, so the pattern gates nothing. Fill the slot, or write the '
                             'pattern over the command or the file path the action really uses')
    warns += [f'the gated action "{shown(g, 80)}" names no backstop: its hook is a check against a confused assistant, and a '
              'reworded command gets past it. An approver says what stops the action outside the hook (a credential the '
              'assistant does not hold, a rule on the other system) and adds it under backstops: in workspace.yaml'
              for g in gated if not str(backstops.get(g) or '').strip()]
    warns += [f'the backstop of the gated action "{shown(g, 80)}" is recorded as "{shown(str(backstops[g]).strip(), 40)}": that is an '
              'honest answer and not a backstop. Until an approver names what stops the action outside the hook, a reworded '
              'command is stopped by nothing'
              for g in gated if NO_BACKSTOP.fullmatch(str(backstops.get(g) or '').strip())]
    import run
    on, bad = run.owner_gate(ws)
    if bad:
        fails.append(bad)
    elif str(cfg.get('owner_validation', 'on')).strip().lower() == 'off' and on:
        warns.append('owner validation is off with no recorded decision: the gate stays on until an approver records why under '
                     'decisions: owner_validation: in workspace.yaml')
    fails += [f'slots/{name}.yaml: {why}. The {name} slot is refused until a person fixes its contract'
              for name in team_names(ws) for why in team_slot(ws, name)[1]]
    return fails + approval.unapproved_control_writes(ws, events), warns


def check_findings(ws):
    """(fails, warns) of the team's findings setups: each that fails a check is not used, and for each that is, the sources
    the findings slot lists and it classes nowhere are named once."""
    import agent
    import findings_setup
    read = {n: findings_setup.read(ws, n) for n in findings_setup.names(ws)}
    fails = [f'findings/{n}.yaml: {why}. The setup is not used until a person fixes it' for n, (_, whys) in read.items() for why in whys]
    used = {n: s for n, (s, _) in read.items() if s}
    if not used:
        return fails, []
    warns = [f'findings/{n}.md reads the published versions the packages slot gives a worker, and the packages slot is not '
             'filled in: each finding\'s worker gets none, and a reached finding is escalated. Fill slots/packages'
             for n in used if 'packages slot' in ' '.join(findings_setup.method(ws, n).split()) and not packages_filled(ws)]
    rows, why = agent.findings_sources(ws, time.time())
    if why:
        return fails, warns + [f'the findings slot did not answer its sources ({why}), so no unmapped source was counted']
    unmapped = {n: findings_setup.unmapped(s, [r['source'] for r in rows]) for n, s in used.items()}
    return fails, warns + [findings_setup.unmapped_line(n, u) for n, u in unmapped.items() if u]


def packages_filled(ws):
    f = Path(ws) / 'slots' / 'packages'
    return f.is_file() and 'is not filled in' not in f.read_text(encoding='utf-8', errors='ignore')


def part_health(name):
    """The scripts/health.py of an installed part, loaded, or None."""
    import importlib.util
    import setup
    top = setup.installed_parts().get(name)
    f = top / 'scripts' / 'health.py' if top else None
    if not f or not f.is_file():
        return None
    spec = importlib.util.spec_from_file_location('health_' + re.sub(r'\W', '_', name), f)
    part = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(part)
    return part


def part_checks(ws):
    """(fails, warns, names) from each installed part that ships scripts/health.py. Only parts under modules/ beside
    the core at the core's version load."""
    import setup
    fails, warns, names = [], [], []
    for name in sorted(setup.installed_parts()):
        part = part_health(name)
        if not part:
            continue
        f2, w2 = part.check(ws)
        fails, warns, names = fails + f2, warns + w2, names + [name]
    return fails, warns, names


PART_NAME = re.compile(r'[a-z][a-z0-9-]{0,39}')
# a suggestion a person copies; a longer list on one line is a mistake to look at, not to copy whole
SUGGESTED_MAX = 20


def block_lines(key, names):
    """The lines of a block list a person writes in place of a list on one line, safe names only."""
    safe = [n for n in names if PART_NAME.fullmatch(n)][:SUGGESTED_MAX]
    return ', '.join([f'`{key}:`'] + [f'`  - {n}`' for n in safe]) if safe else ''


def parts_warnings(cfg):
    """Where the parts list reads differently from what a person meant. Each part's skills check this list and let the
    part run whenever it cannot tell, so these are warnings: the doctor is where a person learns of them."""
    warns = []
    for key in ('parts', 'modes'):
        value = cfg.get(key)
        if value is None or isinstance(value, list) or value == '':
            continue
        names = [n.strip().strip('\'"') for n in str(value).strip('[]').split(',')]
        names = names if key == 'parts' else [f'mode-{n}' for n in names]
        lines = block_lines('parts', names)
        warns.append(f'{key}: in workspace.yaml is not a list with one "- name" per line ({shown(value, 60)}): the slots and '
                     'the parts check skip it, so it turns no part off and counts no part\'s slots'
                     + (f'. A person writes: {lines}' if lines else '') + (', and removes `modes:`' if key == 'modes' and lines else ''))
    listed_parts, modes = listed(cfg, 'parts'), listed(cfg, 'modes')
    try:
        import setup
        shipped = sorted(setup.installed_parts())
    except Exception:  # a broken install: doctor says elsewhere that the parts are missing
        shipped = []
    if shipped:
        import difflib
        unknown = [n for n in listed_parts if n != 'core' and n not in shipped]
        for name in unknown[:SUGGESTED_MAX]:
            guess = f'mode-{name}' if f'mode-{name}' in shipped else next(iter(difflib.get_close_matches(name, shipped, 1)), None)
            warns.append(f'parts: in workspace.yaml lists {shown(name, 40)}, which is not a part this install ships, so it turns '
                         'nothing on: the part it was meant to name stays off, unless another listed part depends on it, so a mode\'s '
                         'or the runbooks part\'s skills stop'
                         + (f'; did you mean {guess}?' if guess else ''))
        if len(unknown) > SUGGESTED_MAX:
            warns.append(f'parts: in workspace.yaml lists {len(unknown) - SUGGESTED_MAX} more names this install does not ship')
    if modes and not listed_parts:
        lines = block_lines('parts', [f'mode-{m}' for m in modes])
        warns.append('modes: in workspace.yaml still works for one release, for the slots, but it turns no skill off. A person '
                     'renames it to `parts:`, with each mode\'s `mode-` prefix' + (f': {lines}' if lines else '')
                     + ', and removes `modes:`; workspace.yaml is a control file, so an approver approves the change')
    return warns

RECORD_FOLDERS = ('sessions', 'memory', 'drafts', 'proposals', 'runbooks', 'incidents')
PATH_END = r'[^\s`\'"()<>\[\],;|*]+'


def check_stale_paths(ws, files, home=None):
    """Warnings for absolute paths in the records that start in the home folder, outside this workspace, and lead
    nowhere, grouped by the first folder on the way that is gone. Records name files by their full path, so moving or renaming the workspace or a
    repository leaves every one of them pointing at the old place. Only existence is looked at, never content."""
    home = str(Path(home or Path.home()))
    pattern = re.compile(rf'(?<![\w.~/-]){re.escape(home)}/{PATH_END}')
    gone = {}
    for f in files:
        rel = f.relative_to(ws)
        if rel.parts[0] not in RECORD_FOLDERS or f.suffix != '.md':
            continue
        for found in set(pattern.findall(f.read_text(encoding='utf-8', errors='ignore'))):
            path = Path(found.rstrip('.:'))
            if path.exists() or path == Path(ws) or Path(ws) in path.parents:
                continue  # a path in this workspace that is not there yet is usually one a step will write
            missing = path
            while missing.parent != missing and not missing.parent.exists():
                missing = missing.parent
            if missing.parent.exists() and str(missing.parent) != '/':
                gone.setdefault(str(missing), set()).add(rel.as_posix())
    return [f'{len(names)} record file{"s" if len(names) > 1 else ""} name paths under {shown(root, 120)}, which does not exist '
            f'(first: {shown(sorted(names)[0], 80)}). If the folder moved, a person rewrites the paths in one commit'
            for root, names in sorted(gone.items())]


def check_unshared(ws):
    """Warnings for a git workspace whose team branch is not on origin yet. Until it is, control files are read from this
    copy, the stop hook has nothing to compare a push with, and the first push of the branch is not checked, so a
    control-file change committed here with no recorded yes reaches the team unread. Read-only: it fetches nothing."""
    branch = common.branch_of(ws)
    if common.git(ws, 'rev-parse', '--verify', '-q', common.team_ref(ws))[0]:
        return []
    out = []
    has_origin = common.git(ws, 'remote', 'get-url', 'origin')[0]
    if has_origin:
        out.append(f"origin has no {branch} branch as this checkout last fetched it: nothing this workspace holds is shared, control "
                   'files are read from this copy, and the first push of the branch is not checked. Run sync.py to share it, or '
                   'fetch if it was shared from another machine')
    ok, root = common.git(ws, 'rev-list', '--first-parent', '--max-parents=0', 'HEAD')
    if not ok or not root:
        return out
    import approval
    import prepush  # here, not at the top: prepush imports this file
    try:
        said = prepush.problems(ws, root, 'HEAD')
    except Exception:
        # The typed yeses cannot be read here (no transcript folder): name the commits that carry no yes at all
        said = []
        for commit in common.git(ws, 'rev-list', '--reverse', f'{root}..HEAD')[1].split():
            paths = prepush.control_changes(ws, commit)
            if paths and not approval.TRAILER.search(common.git(ws, 'log', '-1', '--format=%B', commit)[1]):
                said.append(f'commit {commit[:10]} changes {", ".join(shown(p, 80) for p in paths)}, a control file, and carries no '
                            '"Approved-by:" line')
    return out + [f'not shared yet, and the push will not catch it: {line}' for line in said]


def check(ws, rebuild=False):
    ws = Path(ws).resolve()
    fails, warns = [], []
    if not (ws / 'workspace.yaml').exists():
        return [f'no workspace.yaml in {ws}'], []
    size = (ws / 'workspace.yaml').stat().st_size
    if size > common.SETTINGS_CAP:
        warns.append(f'workspace.yaml is {size} bytes, over the {common.SETTINGS_CAP} the hooks read when another folder above a '
                     'call holds one too: its gates say nothing on that call, so a person shortens it')
    cfg = config(ws)
    storage, caps = cfg.get('storage'), cfg.get('caps') if isinstance(cfg.get('caps'), dict) else {}
    if storage not in ('files', 'git'):
        fails.append(f'storage must be files or git, got {storage!r}')
    if storage == 'git' and any(m in str(ws).lower() + '/' for m in SYNC_ROOT_MARKERS):
        fails.append('storage: git inside a synced folder; sync clients corrupt .git, use storage: files')
    pinned = str(cfg.get('core_version', ''))
    if pinned != common.core_version():
        fails.append(f'core version mismatch: workspace pins {pinned!r}, installed {common.core_version()!r}; on storage: files '
                     'memory writes are refused until they match. After an upgrade, `upgrade.py .` lists what to change')
    for name in common.shared_names(cfg):
        warns.append(f'repositories share the short name {name}: a review id {name}#<number> cannot tell them apart, so it '
                     'is refused until a person gives one a distinct name')
    warns += parts_warnings(cfg)
    if 'timezone' in cfg and not common.known_zone(cfg['timezone']):
        warns.append(f"timezone: {shown(cfg['timezone'], 60)} in workspace.yaml is not an IANA zone, such as Europe/Paris: a "
                     'person sets it, and the times people read are wrong until then')
    fails += [p for p in dict.fromkeys(hours.problem(cfg, k) for k in ('people_hours', 'agent_hours', 'release_days')) if p]
    import learning
    fails += [p for p in [learning.problem(cfg)] if p]
    for key in ('gates', 'approvers', 'strong_gates'):
        fails += [f'{key}: in workspace.yaml, entry {n}, is not filled in: a person writes it or removes the line'
                  for n, v in common.entries(cfg, key) if not v]
        if cfg.get(key) is not None and not isinstance(cfg[key], list):
            fails.append(f'{key}: in workspace.yaml must be a list, one "- item" per line; a person fixes it')
    if (cfg.get('gates') or cfg.get('gated_commands')) and not listed(cfg, 'approvers'):
        fails.append('workspace.yaml has gates and no approvers:, so nobody can approve a gated action; a person adds '
                     '`approvers:` with one name per line')

    for f in sorted((ws / 'agents').glob('*.yaml')):
        spec = common.parse_yaml(f.read_text(encoding='utf-8'))
        who = {f.stem, str(spec.get('assignee', ''))}
        if spec.get('kind') == 'release':
            fails += [f'agents/{f.name}: {why}' for why in (common.checkpoints(spec)[1], alert_hours_problem(spec)) if why]
            if not listed(spec, 'systems'):
                fails.append(f'agents/{f.name}: a release agent lists no systems:, so its watch would read nothing and could never call a release passing')
            points = common.checkpoints(spec)[0]
            try:
                gap = float(spec.get('interval', 15))
            except (TypeError, ValueError):
                gap = 15.0
            if any((b - a) * 60 < gap for a, b in zip(points, points[1:])):
                warns.append(f'agents/{f.name}: checkpoints_hours has checkpoints closer together than the {gap:g} minutes between its ticks: '
                             'one tick would read them both, so the earlier is recorded as missed')
        fails += [f'{a} is an approver and also an agent (agents/{f.name}): an agent never gives the yes that gates its own actions'
                  for a in listed(cfg, 'approvers') if any(common.same(a, w) for w in who if w)]
        if str(spec.get('kind')) == 'review' and spec.get('reviewer') is not None and str(spec['reviewer']) not in ('single', 'lens'):
            fails.append(f"agents/{f.name}: reviewer: is {shown(spec['reviewer'], 40)}, and must be single or lens")
    if 'review_daily_cost_cap' in cfg:
        try:
            positive = math.isfinite(float(str(cfg['review_daily_cost_cap']))) and float(str(cfg['review_daily_cost_cap'])) > 0
        except ValueError:
            positive = False
        if not positive:
            fails.append('review_daily_cost_cap: in workspace.yaml must be a positive number of dollars; a person fixes it')
        elif not isinstance(cfg.get('prices'), dict) or not cfg['prices']:
            warns.append('review_daily_cost_cap: is set in workspace.yaml and no prices: are, so the day\'s review spend cannot be '
                         'read and the cap holds nothing; a person adds the prices')

    files, links = walk(ws)
    fails += [f'{shown(l.relative_to(ws).as_posix())} is a symbolic link. A link can point anywhere on the machine that opens it, so nothing '
              'behind it was read. A person replaces it with the real file or folder; only a link outside telemetry/ may just be removed' for l in links]
    events, bad = load_events(ws)
    skipped = common.skipped_files(bad)
    fails += [f'ledger file skipped: {b}. Until then other results here that read the ledger may be wrong' if b in skipped
              else f'unreadable ledger line {b}' for b in bad]
    # a journal with a file missing would restore an older text over a newer one
    if storage == 'files' and not skipped:
        fails += check_journal(ws, events, rebuild)
        files = walk(ws)[0] if rebuild else files
    files = [f for f in files if f.parent != ws / 'telemetry' / 'events' or f.is_file() and os.access(f, os.R_OK)]

    warns += [f'{shown(f.relative_to(ws).as_posix())} is left from a write that was stopped: a person compares it with the file it is named for, then deletes it'
              for f in files if re.fullmatch(r'\..+\.\d+\.tmp', f.name)]
    index = ws / 'memory.md'
    if index not in files:
        fails.append('memory.md, the index of the category indexes, is missing')
    in_memory = [f for f in files if f.relative_to(ws).parts[0] == 'memory' and f.suffix == '.md']
    # a category index is memory/<category>/<category>.md, routed to from memory.md
    indexes = [index] * (index in files) + [f for f in in_memory if f.stem == f.parent.name]
    known = ''.join(i.read_text(encoding='utf-8', errors='ignore') for i in indexes)
    for f in indexes:
        if 'index_words' in caps and words(f) > caps['index_words']:
            warns.append(f"{f.relative_to(ws).as_posix()} has {words(f)} words, over the {caps['index_words']} the team set for an "
                         'index: move rows into a category index before compressing any prose')
    for f in in_memory:
        rel = f.relative_to(ws).as_posix()
        if f in indexes:
            continue
        if 'file_words' in caps and words(f) > caps['file_words'] and '/archive/' not in rel:
            warns.append(f"{rel} has {words(f)} words, over the {caps['file_words']} the team set: when three or more entries share "
                         'a subject the file is not named for, move them out unchanged; compress prose only with a person\'s yes')
        if rel not in known and '/archive/' not in rel:
            warns.append(f'{rel} is in no index, so no read trigger routes to it: add its row to its category index')
        fails += [f'{rel}: "{shown(head, 120)}" claims live state without an "As of <date> (<source>); re-check: <command>" line'
                  for head in unstamped_claims(f.read_text(encoding='utf-8', errors='ignore'))]

    secrets = check_sensitive(ws, files, SECRET_PATTERNS)
    (fails if storage == 'files' else warns).extend(secrets)
    warns += check_sensitive(ws, files, PERSONAL_PATTERNS)
    warns += check_stale_paths(ws, files)
    warns += check_team_rules(ws, files)
    fails += check_planted(ws)
    warns += check_excludes(ws)
    if storage == 'git':
        warns += check_unshared(ws)
        warns += check_file_types(ws)
        try:
            import prepush  # here, not at the top: prepush imports this file
            warns += prepush.strays(ws)
        except Exception:
            pass
    fails += check_incidents(ws)
    fails += check_runbook_watch(ws)
    warns += check_runbook_runs(ws)
    fails += check_reviews(ws, events, files)
    fails += check_improvements(ws, files)
    import run
    fails += common.unplaced((ws / 'workspace.yaml').read_text(encoding='utf-8'))
    fails += run.team_problems(cfg.get('run') if isinstance(cfg.get('run'), dict) else {})
    try:
        run.worker_model(cfg)
    except run.Refused as e:
        fails.append(str(e))
    f2, w2 = extra_checks(ws, cfg, events, files)
    f4, w4 = check_findings(ws)
    f2, w2 = f2 + f4, w2 + w4
    f3, w3, parts = part_checks(ws)
    import telemetry
    w3 += telemetry.doctor_warnings(ws)
    import agent
    f3 += [f'agent kind {kind}: {why}. No agent of that kind runs until the parts are fixed' for kind, why in agent.declared()[1].items()]
    if (ws / 'runbooks').is_dir() and 'runbooks' not in parts:
        w3.append('runbooks/ exists and the runbooks part is missing from this install or at another version, so no runbook was '
                  'checked. Reinstall Trampo, or run the part\'s own scripts/health.py on this folder')
    return fails + f2 + f3, warns + w2 + w3


def main(argv):
    if not argv or argv[0].startswith('-'):
        print(__doc__)
        return 2
    import telemetry
    print(telemetry.status(argv[0]))
    fails, warns = check(argv[0], rebuild='--rebuild' in argv[1:])
    for w in warns:
        print(f'WARN  {w}')
    for f in fails:
        print(f'FAIL  {f}')
    print(f'{len(fails)} failures, {len(warns)} warnings')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
