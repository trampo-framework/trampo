#!/usr/bin/env python3
"""Build a new workspace's first control files from the interview's answers, on the approval of the person running setup.

  setup.py WORKSPACE show ANSWERS      print the summary of what the control files will say; writes nothing
  setup.py WORKSPACE build ANSWERS     after the person typed their approval of that summary: write the control files,
                                       record the founding approval, make the first commit and the first share
  setup.py WORKSPACE share [ADDRESS]   the first share alone, when build could not reach the team's copy
  setup.py WORKSPACE name              the only workspace name setup may suggest: the folder's own name
  setup.py WORKSPACE telemetry         what the telemetry question says, with a sample export; writes nothing

This works only while there is no workspace yet: the team's copy holds none (on git, the shared repository has no
branch or no workspace.yaml on it and no commit here ever held one; on a shared folder, no workspace.yaml with
approvers and no ledger) and the folder names no approver. After that every control file changes on an approver's
approval, as protocols/gates.md says, and this command refuses.

ANSWERS is a file in the workspace.yaml subset:
  team: <name>                 storage: git | files        branch: main        remote: <address of the shared repository>
  approvers: (list)            parts: (list)                repositories: (list)
  gated_commands: (name: pattern)                           backstops: (name: what stops it outside the assistant)
  outside: ask-first           slots: mock | stub           mock_home: <shared folder of the mock>
  rules: (list, the team's own rules, in their words)
  repository_facts: workspace | repository, where lasting facts about a code repository are kept (workspace when left out);
                               it decides the first paragraph under "Memory" in AGENTS.md, the one place that holds the choice
  findings: <a ready-made findings setup, one of core/findings/*.yaml: only when the chosen parts use the findings slot>
  telemetry: <the address of the team's own collector, only on the person's yes; anything else leaves it off>
  people_hours: / agent_hours: / release_days:  see core/seeds/workspace.yaml; the working week, 09:00 to 17:00, and agents following it, when left out
  timezone: <an IANA zone, such as Europe/Paris; the machine's own when left out, and asked for when it names none>
  your_name: <the name of the person running setup, read only when the machine has no git user name>
  setup: lite                  one person, card mode with runbooks: only team, approvers (the person at the keyboard)
                               and repositories (folders on this machine) are read; the rest is set as LITE says below
parts: names the parts under modules/ the team starts with (mode-card, runbooks, ...); the core is always on. The older
modes: (card, run, ...) is read when parts: is not given. The workspace lists each chosen part and every part it
depends on.
The sitting is read from the runtime's own variable, or --session.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import approval
import common
import event
import hours
import records_check
import slot
from untrusted import shown

CORE = Path(__file__).resolve().parent.parent
READY = CORE / 'findings'
FACTS_IN_WORKSPACE = "**This workspace's `memory/` is the only memory, for every code repository it works on too.**"
FACTS_IN_REPOSITORY = CORE / 'templates' / 'memory-in-repository.md'
FACTS_KEPT = {'workspace': "in this workspace's `memory/`", 'repository': "in that repository's memory file"}
KEY = 'setup'
AGREE = 'Yes, go ahead with the setup.'
# each lite default keeps every gate the full interview keeps for a person with no second reviewer
LITE_ASKS = ('setup', 'team', 'approvers', 'repositories', 'your_name', 'telemetry')
LITE_PARTS = ('mode-card', 'runbooks')
# Seeded in lite when installed, not required: the session skill routes any work that is not a card to modes/adhoc.md
LITE_EXTRAS = ('mode-adhoc',)


class Refused(Exception):
    pass


def git(ws, *args, timeout=60):
    try:
        r = subprocess.run(['git', '-c', 'core.fsmonitor=false', '-C', str(ws), *args], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    except (OSError, subprocess.SubprocessError):
        return False, ''
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr).strip()


def module_head(top):
    try:
        return common.parse_yaml((Path(top) / 'module.md').read_text(encoding='utf-8').split('---')[1])
    except (OSError, IndexError, ValueError):
        return {}


def installed_parts():
    parts = {}
    for f in sorted(CORE.parent.glob('modules/*/module.md')):
        head = module_head(f.parent)
        if head.get('name') and str(head.get('version')) == common.core_version():
            parts[str(head['name'])] = f.parent
    return parts


def needs(names):
    parts, seen, todo = installed_parts(), [], list(names)
    while todo:
        name = todo.pop(0)
        if name in seen or name == 'core':
            continue
        seen.append(name)
        if name in parts:
            todo += [str(d) for d in common.listed(module_head(parts[name]), 'depends')]
    return seen


def lacking(names):
    parts = installed_parts()
    return [n for n in needs(names) if n not in parts]


def install_line(missing):
    return ('Reinstall Trampo (`claude plugin install trampo@trampo`) so ' + ', '.join(missing)
            + ' are present, start a new session and run setup again')


def lite(a):
    extra = sorted(k for k in a if k not in LITE_ASKS)
    if extra:
        raise Refused(f"lite takes only the team, the approver and the code repositories, not {', '.join(extra)}: run the full "
                      'interview to choose those')
    missing = lacking(LITE_PARTS)
    if missing:
        raise Refused('lite needs the card mode, the runbooks part and the parts they declare, and this install lacks '
                      + ', '.join(missing) + '. ' + install_line(missing))
    away = [r for r in common.listed(a, 'repositories') if not (os.path.isabs(str(r)) and Path(str(r)).is_dir())]
    if away:
        raise Refused(f'{shown(str(away[0]), 120)} is not a folder on this machine: lite names each code repository by the full path '
                      'of the folder it is kept in here')
    a.update(storage='git', branch='main', parts=[*LITE_PARTS, *(p for p in LITE_EXTRAS if p in installed_parts())],
             outside='ask-first', rules=[])
    return a


TELEMETRY_SAID = (
    'Trampo can send weekly counts to a collector your team runs: sessions, outcomes, blocks, health check fault classes '
    'and the version, under a random team id.',
    'No names, notes, paths or text are sent, and the project runs no collector, so nothing reaches it.',
    'It is off unless you say yes; telemetry.py off, TRAMPO_TELEMETRY=0 or DO_NOT_TRACK=1 turns it off at any time.')
TELEMETRY_ASK = "Send these counts to your team's own collector? (yes or no, default no)"
SAMPLE_TEAM = '0123456789abcdef'


def telemetry_step():
    import telemetry
    sample = Path(tempfile.mkdtemp(prefix='trampo-sample-'))
    try:
        text = telemetry.body(sample, SAMPLE_TEAM, time.time())
    finally:
        shutil.rmtree(sample, ignore_errors=True)
    return '\n'.join(TELEMETRY_SAID) + '\n\n' + json.dumps(json.loads(text), indent=1) + '\n\n' + TELEMETRY_ASK


def checked_telemetry(a):
    said = str(a.get('telemetry') or '').strip()
    if said.lower() in ('', 'no', 'off', 'none'):
        a['telemetry'] = ''
    elif re.fullmatch(r'https?://[^\s/]\S*', said):
        a['telemetry'] = said
    else:
        raise Refused(f"telemetry takes the address of the team's own collector (http or https), or no: not {shown(said, 40)!r}")
    return a


def answers_of(path):
    f = Path(path)
    if not f.is_file():
        raise Refused(f'{path} is not a file: the setup skill writes the interview\'s answers there first')
    aside = []
    a = common.parse_yaml(f.read_text(encoding='utf-8'), aside)
    if aside:
        raise Refused(f'line {aside[0][0]} of the answers fits nothing above it or names a setting again: write it where it belongs')
    if a.get('setup') == 'lite':
        a = lite(a)
    a['storage'] = a.get('storage') or 'git'
    a['branch'] = str(a.get('branch') or 'main')
    for key in ('approvers', 'repositories', 'rules'):
        a[key] = common.listed(a, key)
    a['parts'] = [p for p in common.chosen_parts(a) if p != 'core']
    for key in ('gated_commands', 'backstops'):
        a[key] = a[key] if isinstance(a.get(key), dict) else {}
    shipped = installed_parts()
    unknown = [p for p in a['parts'] if p not in shipped]
    if unknown:
        raise Refused(f"{shown(unknown[0], 40)!r} is not a part of this install: one of {', '.join(sorted(shipped))}")
    missing = lacking(a['parts'])
    if missing:
        raise Refused(f"the chosen parts need {', '.join(missing)}, and this install lacks them. " + install_line(missing))
    a['parts'] = sorted(needs(a['parts']))
    if a['storage'] not in ('git', 'files'):
        raise Refused(f"storage is git or files, not {shown(a['storage'], 30)!r}")
    if not a.get('team') or not a['approvers']:
        raise Refused('the answers name no team or no approver: a workspace needs at least one person who can approve')
    empty = [g for g, pattern in a['gated_commands'].items() if not str(pattern or '').strip()]
    if empty:
        raise Refused(f"the gated action {shown(empty[0], 60)!r} has no pattern over a command, so it would gate nothing")
    a['repository_facts'] = str(a.get('repository_facts') or 'workspace').strip()
    if a['repository_facts'] not in ('workspace', 'repository'):
        raise Refused(f"repository_facts is workspace or repository, not {shown(a['repository_facts'], 30)!r}")
    a['timezone'] = str(a.get('timezone') or '').strip() or common.machine_zone()
    if not a['timezone']:
        raise Refused('this machine does not say its time zone: ask the person for theirs as an IANA name, such as Europe/Paris, '
                      'and put it in the answers as timezone:')
    if not common.known_zone(a['timezone']):
        raise Refused(f"timezone is an IANA zone, such as Europe/Paris, not {shown(a['timezone'], 40)!r}")
    for key in hours.DEFAULTS:
        if hours.problem(a, key):
            raise Refused(hours.problem(a, key))
    a['findings'] = str(a.get('findings') or '').strip()
    ready = sorted(f.stem for f in READY.glob('*.yaml'))
    if a['findings'] and 'findings' not in slot.needed_by(a['parts']):
        raise Refused('a findings setup is for a team that fills the findings slot, and the chosen parts use no findings slot: '
                      'leave findings: out')
    if a['findings'] and a['findings'] not in ready:
        raise Refused(f"{shown(a['findings'], 40)!r} is not a ready-made findings setup: one of {', '.join(ready)}")
    return checked_telemetry(a)


def git_name(ws):
    # a folder not made yet has no repository of its own, and the one this process stands in is not it
    return git(ws, 'config', 'user.name')[1] if Path(ws).is_dir() else git(Path.cwd(), 'config', '--global', 'user.name')[1]


def who(ws, a):
    if a['storage'] == 'git':
        return git_name(ws) or str(a.get('your_name') or '').strip()
    name = os.environ.get('TRAMPO_USER', '').strip()
    try:
        return name or next((l.strip() for l in (common.config_dir() / 'user').read_text(encoding='utf-8').splitlines() if l.strip()), '')
    except OSError:
        return name


def not_new(ws, a):
    # never told only from a file in the folder, which a session could empty
    ws = Path(ws)
    a['brought'] = None
    local = ws / 'workspace.yaml'
    if local.is_file() and common.listed(common.config(ws), 'approvers'):
        return 'this folder already holds a workspace that names its approvers'
    if a['storage'] == 'files':
        if any((ws / 'telemetry' / 'events').glob('*.jsonl')):
            return 'this folder already holds a workspace\'s session ledger'
        return None
    if (ws / '.git').exists():
        if git(ws, 'log', '--all', '--format=%h', '-1', '--', 'workspace.yaml')[1]:
            return 'a commit in this folder already holds a workspace'
        ok, origin = git(ws, 'remote', 'get-url', 'origin')
        if ok and a.get('remote') and origin.rstrip('/') != str(a['remote']).rstrip('/'):
            return f'this folder is already tied to another shared repository ({shown(origin, 120)})'
        a['remote'] = origin if ok else a.get('remote')
    if a.get('remote'):
        state = remote_state(ws, a)
        if state == 'workspace':
            return (f"the shared repository at {shown(a['remote'], 120)} already holds a workspace: each person clones it, and its "
                    'control files change on an approver\'s approval')
    return None


def agents_fetched(repo):
    entry = git(repo, 'ls-tree', 'FETCH_HEAD', 'AGENTS.md')[1]
    if not entry:
        return None
    try:
        ok, text = git(repo, 'cat-file', 'blob', 'FETCH_HEAD:AGENTS.md') if entry.startswith('100') else (False, '')
    except UnicodeError:
        ok = False
    if not ok:
        raise Refused('the AGENTS.md in the shared repository cannot be read as text, or is a link: a person mends it there first')
    return text


def remote_state(ws, a):
    probe = ws if Path(ws).is_dir() else Path.cwd()
    ok, refs = git(probe, 'ls-remote', str(a['remote']), f"refs/heads/{a['branch']}")
    if not ok:
        return 'unreachable'
    if not refs.strip():
        return 'empty'
    tmp = Path(common.state_dir(ws)) / 'setup-probe.git'
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        if not git(tmp.parent, 'init', '-q', '--bare', str(tmp))[0] or not git(tmp, 'fetch', '-q', '--depth', '1', str(a['remote']), a['branch'])[0]:
            return 'unreachable'
        if git(tmp, 'cat-file', '-e', 'FETCH_HEAD:workspace.yaml')[0]:
            return 'workspace'
        a['brought'] = None if (Path(ws) / '.git').exists() else agents_fetched(tmp)
        return 'branch'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def slots_line(a):
    use = slot.needed_by(a['parts'])
    said = [f"{', '.join(s for s in use if use[s] is needed)} {word}" for needed, word in ((True, 'needed'), (False, 'optional'))
            if needed in use.values()]
    return (f"Slots the chosen ways of working use ({'; '.join(said)}): "
            + ('the practice versions that ship with the product' if a.get('slots') == 'mock' else 'not connected yet'))


def facts_choices(text):
    flat = ' '.join(text.split())
    repository = ' '.join(FACTS_IN_REPOSITORY.read_text(encoding='utf-8').split()).split('.**')[0] + '.**'
    return [name for name, words in (('workspace', FACTS_IN_WORKSPACE), ('repository', repository)) if words in flat]


def agents_place(ws, a):
    return 'in the shared repository' if a.get('brought') is not None and not (Path(ws) / 'AGENTS.md').exists() else 'already in this folder'


def facts_lines(ws, a):
    wanted, stated = a['repository_facts'], facts_choices(agents_text(ws, a))
    if stated not in ([wanted], []) or (not stated and wanted == 'repository'):
        says = ' and '.join(FACTS_KEPT[s] for s in stated) or "nothing on it in setup's words"
        raise Refused(f'by the answers, lasting facts about a code repository are kept {FACTS_KEPT[wanted]}, and the AGENTS.md {agents_place(ws, a)} '
                      f'says: {says}. Setup changes neither. Ask the person which one holds. Then the full interview\'s answers '
                      f'say it as `repository_facts:`, or a person edits the file (the two texts are {FACTS_IN_REPOSITORY} and the first '
                      f"paragraph under Memory in {CORE / 'seeds' / 'AGENTS.md'}) or moves it away. Then show the summary again")
    taken = {'workspace': 'in this workspace', 'repository': 'in that repository'}[wanted] if stated else (
        f"the AGENTS.md {agents_place(ws, a)} doesn't say it in setup's words, and it stays as it is")
    return [f'Lasting facts about a code repository are kept: {taken}. What each choice means:',
            '  - in this workspace: they go in its `memory/`, for the people who can read the workspace, and every later session here finds them '
            '(the default)',
            '  - in that repository: they go in its own memory file, so everyone who can read the repository can read them. Facts about the '
            'team, its process and its systems stay in this workspace',
            "  It can be changed later, on an approver's yes naming AGENTS.md"]


def agents_text(ws, a):
    seed = (CORE / 'seeds' / 'AGENTS.md').read_text(encoding='utf-8')
    own = Path(ws) / 'AGENTS.md'
    try:
        text = own.read_text(encoding='utf-8') if own.exists() else a.get('brought')
    except (OSError, UnicodeError):
        raise Refused('the AGENTS.md already in this folder cannot be read as text: a person mends it or moves it away')
    if text is None:
        text = seed
        if a.get('repository_facts') == 'repository':
            paragraph = next(p for p in seed.split('\n\n') if p.startswith(FACTS_IN_WORKSPACE))
            text = seed.replace(paragraph, FACTS_IN_REPOSITORY.read_text(encoding='utf-8').rstrip('\n'))
    return text.replace('<team name>', str(a['team'])).replace('<core>', str(CORE))


def summary(ws, a):
    me = who(ws, a)
    kept = (f"in git, shared at {a['remote']} (branch {a['branch']})" if a.get('remote') else
            'in git on this machine only, until the team has a shared repository') if a['storage'] == 'git' else 'in this shared folder'
    lines = [f"SETUP SUMMARY for {a['team']}", '',
             'This is what the workspace\'s control files will say. Nothing is written until you agree.', '',
             f'Where the work is kept: {kept}',
             f"The team's time zone: {a['timezone']}",
             *(f"{label}: {hours.describe({**hours.DEFAULTS, **a}, key)}" for label, key in (('People hours', 'people_hours'), ('Agent hours', 'agent_hours'), ('Release days', 'release_days'))),
             f"Who may approve an action that waits for a person: {', '.join(a['approvers'])}",
             'Actions that wait for an approver:']
    lines += [f"  - {g}" + (f" (what stops it outside the assistant: {a['backstops'][g]})" if a['backstops'].get(g) else
                            ' (nothing stops it outside the assistant yet)') for g in a['gated_commands']] or ['  - none yet']
    lines += [f"A file change outside the workspace waits for an approver: {'yes' if a.get('outside') == 'ask-first' else 'no'}",
              f"Parts to start with (the core is always on): {', '.join(a['parts']) or 'none chosen'}",
              f"The team's code repositories: {', '.join(a['repositories']) or 'none listed'}",
              *facts_lines(ws, a),
              slots_line(a),
              *([f"The findings setup to start from: {a['findings']}, written to findings/{a['findings']}.yaml"
                 + (f", its method to findings/{a['findings']}.md" if (READY / f"{a['findings']}.md").is_file() else '')
                 + ". It acts on no source until the team classes the sources its findings slot lists"] if a.get('findings') else []),
              *([f"Folders on this machine where the assistant edits without asking: {', '.join(a['repositories'])}"]
                if a.get('setup') == 'lite' else []),
              f"Weekly usage counts sent to the team's own collector: {'yes, to ' + a['telemetry'] if a.get('telemetry') else 'no'}",
              "The team's own rules:"]
    lines += [f'  - {r}' for r in a['rules']] or ['  - none yet']
    lines += ['', f"You are {me or 'not known to this machine by name'}. Only an approver named above can agree to this.", '',
              f'To agree, type a sentence that says yes to the setup, for example: "{AGREE}"',
              'To change something, say what to change, and you will be shown this summary again.']
    return '\n'.join(lines)


def shown_file(ws):
    return common.state_dir(ws) / 'setup-shown'


def show(ws, a, now=None):
    why = not_new(ws, a)
    if why:
        raise Refused(f'{why}. Setup builds a workspace only where there is none yet')
    text = summary(ws, a)
    f = shown_file(ws)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({'sha': approval.sha(text), 'at': now or time.time()}), encoding='utf-8')
    return text


def agreed(ws, a, sitting):
    text, me = summary(ws, a), who(ws, a)
    try:
        seen = json.loads(shown_file(ws).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        seen = {}
    if seen.get('sha') != approval.sha(text):
        raise Refused('the summary as it reads now has not been shown: run `show`, read the whole summary out to the person, and wait '
                      'for their answer. An answer given before the summary was shown, or to an earlier one, does not count')
    if not me:
        raise Refused('this machine does not say who is at the keyboard, so nobody can agree yet. On git, ask the person for their name, '
                      'write it in the answers as `your_name:`, and show the summary again; it is set for this workspace when it is '
                      'built. On a shared folder the person writes their name in their own `user` file')
    if not any(common.same(me, x) for x in a['approvers']):
        raise Refused(f"{shown(me, 60)} is running setup and is not one of the approvers in the answers ({', '.join(a['approvers'])}). "
                      'The first approval comes from an approver: add this person, or have an approver run setup')
    pinned = common.pinned_transcript(sitting)
    if pinned is None:
        raise Refused('the transcript the session start pinned for this sitting is not there, and setup reads the person\'s yes only '
                      'from it. Start a new session with the Trampo hooks installed, show the summary again and wait for their answer')
    said = [t for t in approval.said_by_person(pinned) if t['sitting'] == sitting and t['at'] > float(seen.get('at', 0))]
    read = [{**t, 'yes': v == 'yes'} for t in said if (v := approval.verdict(t['text'], KEY))]
    last = approval.latest(read)
    if not last or not last['yes']:
        if not said:
            why = 'they have not answered since it was shown'
        elif read:
            why = 'their latest answer about the setup is not an agreement (a refusal or condition word such as if, when, after or wait holds it back)'
        else:
            why = 'their latest answer about the setup is not an agreement (it needs an explicit yes phrase such as yes, go ahead or approve)'
        raise Refused(f'{shown(me, 60)} has not agreed to the summary: {why}. Show the summary and wait for a typed sentence that says '
                      f'yes to the setup, such as "{AGREE}"')
    return me, last


def write_control_files(ws, a):
    agents = agents_text(ws, a)
    for src in sorted(p for p in (CORE / 'seeds').rglob('*') if p.is_file()):
        dst = ws / src.relative_to(CORE / 'seeds')
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    shared = ws / records_check.SHARED
    shared.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(__file__).resolve().parent / 'records_check.py', shared)
    seed = (CORE / 'seeds' / 'workspace.yaml').read_text(encoding='utf-8')

    def block(key, value):
        if isinstance(value, dict):
            return f'{key}:\n' + ''.join(f'  {k}: {v}\n' for k, v in value.items())
        return f'{key}:\n' + ''.join(f'  - {v}\n' for v in value) if value else f'{key}: []\n'

    text = re.sub(r'(?m)^team:.*$', f"team: {a['team']}", seed)
    text = re.sub(r'(?m)^storage:.*$', f"storage: {a['storage']}", text)
    text = re.sub(r'(?m)^branch:.*$', f"branch: {a['branch']}", text)
    text = re.sub(r'(?m)^timezone: <[^>]*>', f"timezone: {a['timezone']}", text)
    text = re.sub(r'(?m)^core_version:.*$', f'core_version: {common.core_version()}', text)
    for key in ('approvers', 'repositories', 'parts'):
        text = re.sub(rf'(?m)^{key}: \[\]\n', lambda m: block(key, a[key]), text)
    for key in hours.DEFAULTS:
        if a.get(key):
            text = re.sub(rf'(?m)^{key}:.*\n(?:  .*\n)*', lambda m: block(key, a[key]) if isinstance(a[key], dict) else f'{key}: {a[key]}\n', text, 1)
    extra = ''.join(block(k, a[k]) for k in ('gated_commands', 'backstops') if a[k])
    extra += 'outside: ask-first\n' if a.get('outside') == 'ask-first' else ''
    if a.get('telemetry'):
        text = re.sub(r'(?m)^telemetry: off$', f"telemetry:\n  endpoint: {a['telemetry']}", text)
    (ws / 'workspace.yaml').write_text(text.rstrip('\n') + ('\n\n' + extra if extra else '\n'), encoding='utf-8')

    rules = ''.join(f'- {r}\n' for r in a['rules'])
    const = (CORE / 'seeds' / 'constitution.md').read_text(encoding='utf-8').replace('<team name>', str(a['team']))
    (ws / 'constitution.md').write_text(const + rules, encoding='utf-8')
    (ws / 'AGENTS.md').write_text(agents, encoding='utf-8')
    gates = (CORE / 'seeds' / 'memory' / 'shared' / 'approval-gates.md').read_text(encoding='utf-8').rstrip('\n') + '\n'
    for g in a['gated_commands']:
        stop = a['backstops'].get(g) or 'nothing yet; the health check warns until one is named'
        gates += (f'\n## {g} waits for an approver (setup)\n\nThe team chose this at setup. What stops it outside the assistant: {stop}.\n\n'
                  f'**How to apply:** draft it, show the exact command, and wait for an approver to agree to "{g}".\n')
    (ws / 'memory' / 'shared' / 'approval-gates.md').write_text(gates, encoding='utf-8')
    if a.get('setup') == 'lite':
        for part in (*LITE_PARTS, *(p for p in LITE_EXTRAS if p in installed_parts())):
            top = installed_parts()[part]
            for rel in common.listed(common.parse_yaml((top / 'module.md').read_text(encoding='utf-8').split('---')[1]), 'seeds'):
                dst = ws / Path(rel).relative_to('seeds')
                if not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(top / rel, dst)
    (ws / 'slots').mkdir(exist_ok=True)
    for name in slot.needed_by(a['parts']):
        f = ws / 'slots' / name
        if a.get('slots') == 'mock':
            shutil.copy2(CORE / 'mocks' / 'slot', f)
        elif not f.exists():
            f.write_text(slot.stub(name), encoding='utf-8')
            f.chmod(0o755)
    if a.get('findings'):
        (ws / 'findings').mkdir(exist_ok=True)
        for f in (READY / f"{a['findings']}.yaml", READY / f"{a['findings']}.md"):
            if f.is_file():
                shutil.copy2(f, ws / 'findings' / f.name)
    if a.get('slots') == 'mock':
        (ws / 'slots' / 'mock-home').write_text(f"{a.get('mock_home') or '.trampo/mock'}\n", encoding='utf-8')


def add_areas(folders):
    f = common.config_dir() / 'areas'
    have = f.read_text(encoding='utf-8').splitlines() if f.is_file() else []
    new = [str(x) for x in folders if str(x) not in (h.strip() for h in have)]
    if new:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(''.join(f'{line}\n' for line in have + new), encoding='utf-8')


def share(ws, a):
    branch = a['branch']
    ok, origin = git(ws, 'remote', 'get-url', 'origin')
    if not ok and a.get('remote'):
        ok = git(ws, 'remote', 'add', 'origin', str(a['remote']))[0]
        origin = str(a['remote'])
    if not ok:
        return False, ('The workspace is built and saved on this machine, and it is not shared with the team yet. What a person '
                       'arranges: an empty shared repository on the team\'s code host, and its address. Give the assistant the '
                       'address and it shares the workspace; nobody needs to type a command.')
    state = remote_state(ws, {'remote': origin, 'branch': branch})
    if state == 'workspace':
        ours = git(ws, 'rev-parse', 'HEAD')[1]
        if git(ws, 'ls-remote', origin, f'refs/heads/{branch}')[1].split('\t')[0] == ours:
            return True, f'The workspace is already shared at {origin}.'
        return False, (f'The shared repository at {origin} already holds another workspace, so this one was not shared over it. '
                       'A person decides which one the team uses.')
    done, said = git(ws, 'push', '-q', '-u', 'origin', branch, timeout=120)
    if done:
        return True, f'The workspace is shared at {origin}. Each other person gets their own copy from that address.'
    if 'hash algorithm' in said:
        mine = git(ws, 'rev-parse', '--show-object-format')[1] or 'sha1'
        theirs = 'sha256' if mine == 'sha1' else 'sha1'
        return False, (f'The workspace is built and saved on this machine, and the first share to {origin} did not go through: '
                       f'this workspace\'s git names its objects with {mine}, and the shared repository uses {theirs}. The two must '
                       f'match. What a person arranges: an empty shared repository made with {mine}, or, where the code host offers '
                       f'only {theirs}, a word to the assistant to build the workspace again with {theirs}. Then ask the assistant to '
                       'share again.')
    return False, (f'The workspace is built and saved on this machine, and the first share to {origin} did not go through. What a '
                   'person arranges: that the address is right, that the repository exists and is empty, and that this machine is '
                   f'allowed to write to it. Then ask the assistant to share again. What the code host said: {shown(said, 300)}')


def build(ws, a, sitting):
    ws = Path(ws)
    why = not_new(ws, a)
    if why:
        raise Refused(f'{why}. Setup builds a workspace only where there is none yet; from here a control file changes on an '
                      'approver\'s approval, as for any other change')
    me, said = agreed(ws, a, sitting)
    text_sha, facts = approval.sha(summary(ws, a)), facts_lines(ws, a)
    ws.mkdir(parents=True, exist_ok=True)
    if a['storage'] == 'git' and not (ws / '.git').exists():
        git(ws, 'init', '-q', '-b', a['branch'])
        a['brought'] = None
        try:
            on_branch = a.get('remote') and remote_state(ws, a) == 'branch'
            if on_branch and git(ws, 'fetch', '-q', str(a['remote']), a['branch'])[0]:
                a['brought'] = agents_fetched(ws)
            if facts_lines(ws, a) != facts:
                raise Refused('the AGENTS.md in the shared repository changed since the summary was shown, on facts about a code repository. '
                              'Nothing is built: show the summary again and wait for the person\'s answer')
        except Refused:
            shutil.rmtree(ws / '.git')
            raise
        if on_branch:
            # the shared repository was made with a first file in it: build on that commit, keeping its files
            git(ws, 'reset', '-q', 'FETCH_HEAD')
            git(ws, 'checkout-index', '-a')
    if a['storage'] == 'git' and not git_name(ws):
        git(ws, 'config', '--local', 'user.name', me)
    write_control_files(ws, a)
    if a.get('setup') == 'lite':
        add_areas(a['repositories'])
    if not common.active(ws, sitting):
        event.main(['open', '--ws', str(ws), '--kind', 'adhoc', '--subject', KEY, *(['--session', sitting] if sitting else [])])
    sid = common.active(ws, sitting)[0]
    common.append(ws, sid, {'ev': 'approve', 'gate': 'founding', 'by': me, 'via': 'typed', 'key': KEY, 'sitting': sitting,
                            'msg_sha': approval.sha(said['text']), 'msg_at': said.get('stamp'), 'text_sha': text_sha})
    ref = [e for e in common.session_events(ws, sid) if e.get('ev') == 'approve'][-1]['event_id']
    out = [f'The workspace for {a["team"]} is built. {me} agreed to the setup summary, and that is recorded as the founding approval.']
    (ws / 'setup-answers.yaml').unlink(missing_ok=True)
    if a['storage'] == 'git':
        git(ws, 'add', '-A')
        mail = [] if git(ws, 'config', 'user.email')[1] else ['-c', 'user.email=not-set@invalid']
        ok, err = git(ws, *mail, 'commit', '-q', '-m', f'Set up the workspace for {a["team"]}\n\nApproved-by: {me} {ref}')
        if not ok:
            raise Refused(f'the files are written and the first commit failed: {shown(err, 300)}')
        out.append(share(ws, a)[1])
    shown_file(ws).unlink(missing_ok=True)
    return '\n'.join(out)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    sitting = os.environ.get(event.SESSION_VAR) or common.runtime_session_id()
    if '--session' in argv[:-1]:
        at = argv.index('--session')
        sitting = argv[at + 1]
        del argv[at:at + 2]
    if len(argv) == 2 and argv[1] == 'name':
        print(Path(argv[0]).resolve().name)
        return 0
    if len(argv) == 2 and argv[1] == 'telemetry':
        print(telemetry_step())
        return 0
    if len(argv) < 2 or argv[1] not in ('show', 'build', 'share') or (argv[1] != 'share' and len(argv) != 3):
        print(__doc__)
        return 2
    ws = Path(argv[0]).resolve()
    try:
        if argv[1] == 'share':
            if not (ws / 'workspace.yaml').is_file() or not (ws / '.git').exists():
                raise Refused('there is no workspace on git in this folder to share')
            ok, said = share(ws, {'branch': common.branch_of(ws), 'remote': argv[2] if len(argv) > 2 else None})
            print(said)
            return 0 if ok else 1
        a = answers_of(argv[2])
        print(show(ws, a) if argv[1] == 'show' else build(ws, a, sitting))
    except Refused as e:
        print(f'setup: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
