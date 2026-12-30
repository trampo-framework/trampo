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
                               setup adds the gate "type into another window" with its backstop to these
  outside: ask-first           slots: mock | stub           mock_home: <shared folder of the mock>
  rules: (list, the team's own rules, in their words)
  repository_facts: workspace | repository, where lasting facts about a code repository are kept (workspace when left out);
                               it decides the first paragraph under "Memory" in the AGENTS.md setup writes. One that is there
                               already keeps its own text, and that text decides
  findings: <a ready-made findings setup, one of core/findings/*.yaml: only when the chosen parts use the findings slot>
  telemetry: <the address of the team's own collector, only on the person's yes; anything else leaves it off>
  version_notice: <on or off: whether one line tells when a newer version of Trampo is out; off when left out>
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
import collections
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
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
FACTS_IN_WORKSPACE = "**This workspace's `memory/` is the only memory"
FACTS_IN_REPOSITORY = CORE / 'templates' / 'memory-in-repository.md'
KEY = 'setup'
AGREE = 'Yes, go ahead with the setup.'
TYPING = common.TYPING
SHIPPED = {
    'gated_commands': {TYPING: (
        r'^((env|sudo)\s+)?(\w+=\S*\s+)*([\w.~/-]*/)?'
        r'(tmux(\s+-[LSf]\s*\S+)*\s+(send-keys|send|paste-buffer|pasteb)(?!\S)'
        r'|screen\s(.*\s)?-X\s+(stuff|paste)(?!\S)'
        r'|osascript\s[\s\S]*\b(keystroke\s+\S|key code\s+\d))')},
    'backstops': {TYPING: 'none in the record itself, where such a line looks like one a person typed'},
}
# each lite default keeps every gate the full interview keeps for a person with no second reviewer
LITE_ASKS = ('setup', 'team', 'approvers', 'repositories', 'your_name', 'telemetry', 'version_notice')
LITE_PARTS = ('mode-card', 'runbooks')
NOTICE_LINE = '# At most once a day, a session start says when a newer version of Trampo is out.\nversion_notice: on\n'
# Seeded in lite when installed, not required: the session skill routes any work that is not a card to modes/adhoc.md
LITE_EXTRAS = ('mode-adhoc',)


class Refused(Exception):
    pass


def git(ws, *args, timeout=60):
    try:
        r = subprocess.run(['git', '-c', 'core.fsmonitor=false', '-C', str(ws), *args], capture_output=True, text=True, errors='replace',
                           timeout=timeout, stdin=subprocess.DEVNULL, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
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


def checked_notice(a):
    said = str(a.get('version_notice') or '').strip().lower()
    if said not in ('', 'on', 'yes', 'off', 'no'):
        raise Refused(f'version_notice takes on or off, not {shown(said, 40)!r}')
    a['version_notice'] = said in ('on', 'yes')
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
        a[key] = {**SHIPPED[key], **(a[key] if isinstance(a.get(key), dict) else {})}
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
    return checked_notice(checked_telemetry(a))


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


def tied_elsewhere(ws, remote):
    ok, origin = git(ws, 'config', 'remote.origin.url')
    others = git(ws, 'config', '--get-regexp', r'^remote\..*\.url$')[1].splitlines()
    for url in [origin] if ok else [line.partition(' ')[2] for line in others]:
        if remote and url.rstrip('/') != str(remote).rstrip('/'):
            return (f'this folder is already tied to another shared repository ({shown(url, 120)}), and for a new address setup starts in a new folder'
                    + ('' if ok else '. If the folder came from the given address, a person takes the other remote out with `git remote remove <name>` instead'))
    return None


def refuse_part(ws):
    if (Path(ws) / '.git').exists() and git(ws, 'config', '--bool', 'core.sparseCheckout')[1] == 'true':
        raise Refused('this folder holds only a part of the shared files (a sparse checkout), and setup needs them all. A person runs '
                      '`git sparse-checkout disable` in it, or setup starts in a new folder. Then show the summary again')


def not_new(ws, a):
    # never told only from a file in the folder, which a session could empty
    ws = Path(ws)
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
        ok, origin = git(ws, 'config', 'remote.origin.url')
        elsewhere = tied_elsewhere(ws, a.get('remote'))
        if elsewhere:
            return elsewhere
        a['remote'] = origin if ok else a.get('remote')
    if a.get('remote'):
        state = remote_state(ws, a)
        if state == 'workspace':
            return (f"the shared repository at {shown(a['remote'], 120)} already holds a workspace: each person clones it, and its "
                    'control files change on an approver\'s approval')
    return None


def seed_files(a):
    files = {p.relative_to(CORE / 'seeds').as_posix(): p for p in sorted((CORE / 'seeds').rglob('*')) if p.is_file()}
    for part in (*LITE_PARTS, *(p for p in LITE_EXTRAS if p in installed_parts())) if a.get('setup') == 'lite' else ():
        top = installed_parts()[part]
        for rel in common.listed(common.parse_yaml((top / 'module.md').read_text(encoding='utf-8').split('---')[1]), 'seeds'):
            files.setdefault(Path(rel).relative_to('seeds').as_posix(), top / rel)
    return files


def written_anew(a):
    slots = [f'slots/{name}' for name in (*slot.needed_by(a['parts']), 'mock-home')] if a.get('slots') == 'mock' else []
    findings = [f"findings/{a['findings']}{end}" for end in ('.yaml', '.md') if a.get('findings') and (READY / f"{a['findings']}{end}").is_file()]
    return ['workspace.yaml', 'constitution.md', 'memory/shared/approval-gates.md', records_check.SHARED, *slots, *findings]


def refuse_links(ws, a):
    if_missing = [*seed_files(a), *(f'slots/{name}' for name in slot.needed_by(a['parts']))]
    for rel in (*written_anew(a), 'AGENTS.md', '.trampo/state/setup-shown', 'telemetry/events/setup.jsonl',
                *(rel for rel in if_missing if not (Path(ws) / rel).exists())):
        why = common.path_problem(ws, rel)
        if why:
            raise Refused(why)


CONTROL_TOPS = (*approval.CONTROL_DIRS, *approval.SKILL_DIRS)
CONTROL_PARENTS = {folder.as_posix() for rel in (*approval.CONTROL_FILES, *(f'{top}/x' for top in CONTROL_TOPS)) for folder in Path(rel).parents} - {'.'}
LINK = 'link to '


def stamp(path):
    # its kind, rights and content, so that a file which changed after the summary was shown is told apart
    try:
        mode = os.lstat(path).st_mode
        if stat.S_ISLNK(mode):
            return LINK + os.readlink(path)
        return f'{mode & 0o111:o} {hashlib.sha256(path.read_bytes()).hexdigest()}' if stat.S_ISREG(mode) else 'no file'
    except OSError:
        return 'not readable'


def control_files(ws):
    ws = Path(ws)
    found = {rel for rel in approval.CONTROL_FILES if os.path.lexists(ws / rel)}
    found |= {rel for rel in CONTROL_PARENTS if (ws / rel).is_symlink() or (ws / rel).is_file()}
    for top in CONTROL_TOPS:
        for folder, folders, files in os.walk(ws / top) if top not in found else ():
            found |= {(Path(folder) / n).relative_to(ws).as_posix() for n in (*files, *(d for d in folders if (Path(folder) / d).is_symlink()))}
    return {rel: stamp(ws / rel) for rel in found}


def control_tree(repo, commit='HEAD'):
    def ask(*args):
        return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, timeout=60).stdout
    found = {}
    for line in filter(None, ask('ls-tree', '-r', '-z', commit).split(b'\0')):
        (mode, _, name), rel = line.split(b'\t', 1)[0].split(), os.fsdecode(line.split(b'\t', 1)[1])
        if approval.is_control(rel) or rel.casefold() in CONTROL_PARENTS:
            found[rel] = LINK + os.fsdecode(ask('cat-file', 'blob', name.decode())) if mode == b'120000' else f'{mode.decode()} {name.decode()}'
    return found


def named_files(ws, a):
    # a file of the folder stays when the shared repository holds one of its name
    shared = {} if not a.get('remote') else (Path(ws) / '.git').exists() and control_tree(ws) or a.get('arriving', {})
    return {**shared, **control_files(ws)}


def found_lines(ws, a):
    names, anew = named_files(ws, a), written_anew(a)
    if not names:
        return []

    def happens(rel):
        if rel in anew:
            return 'written anew'
        return 'kept, and only `<team name>` and `<core>` in it are filled in' if rel == 'AGENTS.md' else 'kept as it is'
    return ['', 'Control files that are already in this folder or in the shared repository. They decide what the assistant may do, what it is told '
            'or which programs run, and your yes covers them too. Look into each one you did not put there before you agree:',
            *(f"  - {shown(rel, 200)}{f', a {shown(as_is, 200)}' if as_is.startswith(LINK) else ''}: {happens(rel)}" for rel, as_is in sorted(names.items()))]


def refuse_unnamed(now, named):
    late = sorted(rel for rel, as_is in now.items() if named.get(rel) != as_is)
    if late:
        raise Refused(f"the summary did not name {', '.join(shown(rel, 200) for rel in late[:20])}{' and others' if late[20:] else ''} as it is now: a control "
                      'file came or changed after the summary was shown. Run `show`, read the whole summary out to the person, and wait for their answer')


NOT_WRITTEN = 'its name or its content could not be written here'
OWN_COMMIT = 'a commit made in this folder changed or removed it'
OTHER_FORM = 'a .gitattributes file makes git store it in another form'


def in_the_way(ws, rel):
    for part in (*reversed(Path(rel).parents[:-1]), Path(rel)):
        here, name = ws / part, shown(part, 200)
        if here.is_symlink():
            return f'{name} is a link'
        if part != Path(rel) and os.path.lexists(here) and not here.is_dir():
            return f'{name} is no folder'
        if here.is_dir() and part == Path(rel):
            return f'{name} is a folder'
        if here.is_dir() and not os.access(here, os.W_OK | os.X_OK):
            return f'{name} takes no new file'
    return NOT_WRITTEN


def why_changed(ws, base, rel, kind):
    shared = git(ws, 'rev-parse', f'{base}:{rel}')
    if git(ws, 'rev-parse', f'HEAD:{rel}') != shared:
        return OWN_COMMIT
    if kind == 'D':
        return in_the_way(ws, rel)
    runs = git(ws, 'ls-tree', base, '--', rel)[1].startswith('100755')
    if kind == 'M' and git(ws, 'hash-object', '--no-filters', rel) == shared and runs == os.access(Path(ws) / rel, os.X_OK):
        return OTHER_FORM
    return 'this folder holds a different one'


def keep_shared_files(ws, base, named):
    # compares the two trees and not the folder, so it holds for what is staged or committed too
    with tempfile.TemporaryDirectory() as tmp:
        def ask(*args):
            return subprocess.run(['git', '-c', 'core.fsmonitor=false', '-C', str(ws), *args], capture_output=True, timeout=60,
                                  env={**os.environ, 'GIT_INDEX_FILE': str(Path(tmp) / 'index')})
        ask('read-tree', 'HEAD')
        said = ask('checkout-index', '-q', '-a').stderr
        added = ask('add', '-A')
        found = ask('diff-tree', '-r', '-z', '--no-renames', '--name-status', '--diff-filter=a', base, os.fsdecode(ask('write-tree').stdout.strip()))
        held = ask('ls-tree', '-r', '-z', '--name-only', base).stdout.split(b'\0')
    if added.returncode or found.returncode:
        raise Refused(f'git could not take this folder in, so nothing was committed or shared. What git said: {shown(os.fsdecode(added.stderr or found.stderr), 300)}')
    parts = [os.fsdecode(part) for part in found.stdout.split(b'\0')]
    changed = [(kind, rel) for kind, rel in zip(parts[::2], parts[1::2]) if kind == 'D' or rel not in named]
    if not changed:
        return
    whys = [f'{shown(rel, 200)}: {why_changed(ws, base, rel, kind)}' for kind, rel in changed[:20]]
    folds = collections.Counter(unicodedata.normalize('NFC', os.fsdecode(rel)).casefold() for rel in held)
    # git stops at the first file it cannot write, so the ones after it were not tried
    whys = [why for why in whys if not why.endswith(NOT_WRITTEN)] or whys
    settle = [cause for cause, applies in (
        ('this disk refuses that name', any(why.endswith(NOT_WRITTEN) for why in whys)),
        ('this disk holds only one of two names that differ in letter case', any(folds[unicodedata.normalize('NFC', rel).casefold()] > 1 for _, rel in changed)),
        ('the .gitattributes file is a shared one', any(why.endswith(OTHER_FORM) for why in whys))) if applies]
    own = [why.endswith(OWN_COMMIT) for why in whys]
    raise Refused(f"the first share would remove or replace {len(changed)} of the shared repository's files. {'; '.join(whys)}{'; and others' if changed[20:] else ''}. "
                  'Nothing was committed or shared.'
                  + ('' if all(own) else ' A person decides for each: keep the shared one, or move their own, and what else stands in the way, out of this folder and '
                     'bring it in as a change after setup.')
                  + (' Where a commit did it, they share that commit themselves first, or take it back with a new commit.' if any(own) else '')
                  + ' Then show the summary again and wait for their answer.'
                  + (f" When {' or '.join(settle)}, they settle that in the shared repository and setup starts in a new folder." if settle else '')
                  + (f' What git said: {shown(os.fsdecode(said), 300)}' if said else ''))


def remote_state(ws, a):
    probe = ws if Path(ws).is_dir() else Path.cwd()
    ok, refs = git(probe, 'ls-remote', str(a['remote']), f"refs/heads/{a['branch']}")
    if not ok:
        return 'unreachable'
    if not refs.strip():
        return 'empty'
    tmp = Path(common.state_dir(ws)) / 'setup-probe.git'
    if common.path_problem(ws, '.trampo/state/setup-probe.git'):
        raise Refused(common.path_problem(ws, '.trampo/state/setup-probe.git'))
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        if not git(tmp.parent, 'init', '-q', '--bare', str(tmp))[0] or not git(tmp, 'fetch', '-q', '--depth', '1', str(a['remote']), a['branch'])[0]:
            return 'unreachable'
        if git(tmp, 'cat-file', '-e', 'FETCH_HEAD:workspace.yaml')[0]:
            return 'workspace'
        a['arriving'] = control_tree(tmp, 'FETCH_HEAD')
        return 'branch'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def slots_line(ws, a):
    use = slot.needed_by(a['parts'])
    folds, names = os.path.exists(str(ws).swapcase()), named_files(ws, a)
    there = [s for s in use if any((rel.casefold() if folds else rel) == f'slots/{s}' for rel in names)]
    said = [f"{', '.join(s for s in use if use[s] is needed)} {word}" for needed, word in ((True, 'needed'), (False, 'optional'))
            if needed in use.values()]
    return (f"Slots the chosen ways of working use ({'; '.join(said)}): "
            + ('the practice versions that ship with the product' if a.get('slots') == 'mock' else 'not connected yet'
               + (f", except {', '.join(there)}: the file in this folder runs as it is" if there else '')))


def facts_lines(a):
    written = 'in that repository' if a['repository_facts'] == 'repository' else 'in this workspace'
    return [f'Lasting facts about a code repository are kept {written}: setup writes this into a new AGENTS.md. What each choice means:',
            '  - in this workspace: they go in its `memory/`, for the people who can read the workspace, and every later session here finds them '
            '(the default)',
            '  - in that repository: they go in its own memory file, so everyone who can read the repository can read them. Facts about the '
            'team, its process and its systems stay in this workspace',
            '  An AGENTS.md that is already in this folder, or that setup takes over from the shared repository, keeps its own text on this, and '
            'that text decides instead. Where both have one, the one in this folder stays',
            "  It can be changed later, on an approver's yes naming AGENTS.md"]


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
                            ' (nothing stops it outside the assistant yet)') for g in a['gated_commands']]
    lines += [f"A file change outside the workspace waits for an approver: {'yes' if a.get('outside') == 'ask-first' else 'no'}",
              f"Parts to start with (the core is always on): {', '.join(a['parts']) or 'none chosen'}",
              f"The team's code repositories: {', '.join(a['repositories']) or 'none listed'}",
              *facts_lines(a),
              slots_line(ws, a),
              *([f"The findings setup to start from: {a['findings']}, written to findings/{a['findings']}.yaml"
                 + (f", its method to findings/{a['findings']}.md" if (READY / f"{a['findings']}.md").is_file() else '')
                 + ". It acts on no source until the team classes the sources its findings slot lists"] if a.get('findings') else []),
              *([f"Folders on this machine where the assistant edits without asking: {', '.join(a['repositories'])}"]
                if a.get('setup') == 'lite' else []),
              f"Weekly usage counts sent to the team's own collector: {'yes, to ' + a['telemetry'] if a.get('telemetry') else 'no'}",
              f"One line when a newer version of Trampo is out, asked of its public repository once a day: {'yes' if a.get('version_notice') else 'no'}",
              "The team's own rules:"]
    lines += [f'  - {r}' for r in a['rules']] or ['  - none yet']
    lines += found_lines(ws, a)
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
    refuse_part(ws)
    refuse_links(ws, a)
    text = summary(ws, a)
    f = shown_file(ws)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({'sha': approval.sha(text), 'at': now or time.time(), 'named': named_files(ws, a)}), encoding='utf-8')
    return text


def agreed(ws, a, sitting):
    text, me = summary(ws, a), who(ws, a)
    try:
        seen = json.loads(shown_file(ws).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        seen = {}
    if seen.get('sha'):
        refuse_unnamed(named_files(ws, a), seen.get('named', {}))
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
    new_agents = not (ws / 'AGENTS.md').exists()
    for rel, src in seed_files(a).items():
        dst = ws / rel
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
    extra = ''.join(block(k, a[k]) for k in ('gated_commands', 'backstops'))
    extra += 'outside: ask-first\n' if a.get('outside') == 'ask-first' else ''
    extra += NOTICE_LINE if a.get('version_notice') else ''
    if a.get('telemetry'):
        text = re.sub(r'(?m)^telemetry: off$', f"telemetry:\n  endpoint: {a['telemetry']}", text)
    (ws / 'workspace.yaml').write_text(text.rstrip('\n') + ('\n\n' + extra if extra else '\n'), encoding='utf-8')

    rules = ''.join(f'- {r}\n' for r in a['rules'])
    const = (CORE / 'seeds' / 'constitution.md').read_text(encoding='utf-8').replace('<team name>', str(a['team']))
    (ws / 'constitution.md').write_text(const + rules, encoding='utf-8')
    agents = ws / 'AGENTS.md'
    text = agents.read_text(encoding='utf-8')
    if new_agents and a.get('repository_facts') == 'repository':
        paragraph = next(p for p in text.split('\n\n') if p.startswith(FACTS_IN_WORKSPACE))
        text = text.replace(paragraph, FACTS_IN_REPOSITORY.read_text(encoding='utf-8').rstrip('\n'))
    agents.write_text(text.replace('<team name>', str(a['team'])).replace('<core>', str(CORE)), encoding='utf-8')
    gates = (CORE / 'seeds' / 'memory' / 'shared' / 'approval-gates.md').read_text(encoding='utf-8').rstrip('\n') + '\n'
    for g in a['gated_commands']:
        stop = a['backstops'].get(g) or 'nothing yet; the health check warns until one is named'
        origin = 'Setup adds this for every team' if g in SHIPPED['gated_commands'] else 'The team chose this at setup'
        gates += (f'\n## {g} waits for an approver (setup)\n\n{origin}. What stops it outside the assistant: {stop}.\n\n'
                  f'**How to apply:** draft it, show the exact command, and wait for an approver to agree to "{g}".\n')
    (ws / 'memory' / 'shared' / 'approval-gates.md').write_text(gates, encoding='utf-8')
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
    elsewhere = None if ok else tied_elsewhere(ws, a.get('remote'))
    if elsewhere:
        return False, f'The workspace was not shared: {elsewhere}.'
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
    if git(ws, 'fetch', '-q', 'origin', branch)[0] and git(ws, 'merge-base', 'HEAD', 'FETCH_HEAD')[0] and not git(ws, 'merge-base', '--is-ancestor', 'FETCH_HEAD', 'HEAD')[0]:
        return False, (f'The workspace is built and saved on this machine, and it is not shared yet: the shared repository at {origin} changed since setup '
                       'took its copy. Nothing is lost on either side. Ask the assistant to sync the workspace: that puts it on top of the newer '
                       'state and shares it.')
    return False, (f'The workspace is built and saved on this machine, and the first share to {origin} did not go through. What a '
                   'person arranges: that the address is right, that the repository exists and is empty, and that this machine is '
                   f'allowed to write to it. Then ask the assistant to share again. What the code host said: {shown(said, 300)}')


def build(ws, a, sitting):
    ws = Path(ws)
    why = not_new(ws, a)
    if why:
        raise Refused(f'{why}. Setup builds a workspace only where there is none yet; from here a control file changes on an '
                      'approver\'s approval, as for any other change')
    refuse_part(ws)
    refuse_links(ws, a)
    me, said = agreed(ws, a, sitting)
    named, before = named_files(ws, a), control_files(ws)
    text_sha = approval.sha(summary(ws, a))
    ws.mkdir(parents=True, exist_ok=True)
    back = []
    if a['storage'] == 'git' and not (ws / '.git').exists():
        git(ws, 'init', '-q', '-b', a['branch'])
    if a['storage'] == 'git' and a.get('remote'):
        begun = git(ws, 'rev-parse', '-q', '--verify', 'HEAD')[0]
        if not begun and 'arriving' in a:
            # before the first file arrives, so that a stop or a crash leaves the folder tied to this address
            git(ws, 'remote', 'add', 'origin', str(a['remote']))
        fetched = git(ws, 'fetch', '-q', str(a['remote']), a['branch'])[0]
        if fetched and not begun:
            # the shared repository was made with a first file in it: build on that commit, keeping its files
            git(ws, 'reset', '-q', 'FETCH_HEAD')
        if fetched or begun:
            back = git(ws, 'diff-index', '-z', '--name-only', '--diff-filter=D', 'HEAD')[1].split('\0')[:-1] if begun else []
            ok, base = git(ws, 'merge-base', 'HEAD', 'FETCH_HEAD' if fetched else f"refs/remotes/origin/{a['branch']}")
            keep_shared_files(ws, base if ok else 'HEAD', before)
        refuse_unnamed({**control_tree(ws), **before}, named)
        refuse_links(ws, a)
        if fetched or begun:
            git(ws, 'read-tree', 'HEAD')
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
    if back:
        out.append(f"These shared files were missing in this folder and are back: {', '.join(shown(rel, 200) for rel in back[:20])}{' and others' if back[20:] else ''}. "
                   'To remove one, a person does so after setup.')
    if a['storage'] != 'git' or not git(ws, 'cat-file', '-e', 'HEAD:setup-answers.yaml')[0]:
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
