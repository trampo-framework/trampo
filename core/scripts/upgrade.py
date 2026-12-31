#!/usr/bin/env python3
"""List what a workspace changes to move to the version of Trampo that runs this. It changes no file of the workspace.

  upgrade.py WORKSPACE              the steps of each release after the version the workspace pins, in order, with the
                                    file, and which of them wait for an approver's typed yes
  upgrade.py WORKSPACE --run RUN    the same, and for each item of the run that is not done: its phase, the versions of
                                    its card sessions, and what the change of version asks for it. And the versions the run
                                    itself ran on, with the times, the sessions and the commit that carries the yes
  upgrade.py WORKSPACE --switch LINK   the list, and then LINK, the link sessions are started from with --plugin-dir, points to
                                    the folder of this upgrade.py. A person then types /reload-plugins in each session, or in those the
                                    output names. The same command from the older folder is the way back
  upgrade.py WORKSPACE --to VERSION|newest --switch LINK   the whole update, in two runs of one command. The first brings the version
                                    from the product's public repository into a folder beside the one LINK points to, named like that one
                                    (trampo-framework-0.25.0 gives trampo-framework-0.26.0) or else trampo-framework-<version>, compares it with
                                    its tag, shows its steps, read as data, and the line an approver types. Once core_version names the
                                    version, the second compares again and does the --switch. It takes --run too

Each release brings its steps in core/upgrades/<version>.json: `text` (words in a file of the workspace that change), `copy`
(words the workspace's own copy of a seed or template lacks) and `person` (what no script can see). Words that are there
already, and a file the workspace doesn't have, are no step. A `copy` with "missing": "add"
names a file every workspace has to have, so there a missing file is one.

A workspace that still holds a full copy of a mode's text, as setup wrote it before, gets one step for all of them: mode_texts.py. No
release asks to edit such a copy.

Words that a release up to the pinned one brought and the workspace still lacks come in a part of their own. A team may
have decided otherwise, so they don't count as something to do.

For a workspace that pins an older version, the last line says which open sessions have to reload, from core/releases.json. When
that can't tell, all of them have to.

Exit 0: nothing to do, also when such words are listed. 1: something to do. 2: it can't tell, because there is no
workspace or no such run, the version can't be read, or the workspace is newer than this Trampo. With --switch, 0: LINK points
here. 2: refused, and LINK is as it was. With --to, 1: the version is there and waits for core_version. 2: refused, and the
workspace, LINK and the version in use are as they were.
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import approval
import common
import mode_texts
import run as runs
from untrusted import held_text, lines, shown

ROOT = common.HERE.parent.parent
UPGRADES = ROOT / 'core' / 'upgrades'
RELEASES = ROOT / 'core' / 'releases.json'
ANSWERS = ('security', 'person', 'reload')
VERSION = re.compile(r'([0-9]{1,4})\.([0-9]{1,4})\.([0-9]{1,4})')
LAST_WITHOUT_FILE = (0, 11, 1)
# the start check refuses the settings an older version wrote for a worker
WORKERS_GO_ON_FROM = (0, 12, 0)
SAY_CHARS = 600
NEED_CHARS = 1000
LOAD_SECONDS = 20
ASK_SECONDS, FETCH_SECONDS = 20, 180
WORDS = {'kind', 'file', 'from', 'new', 'say'}
FIELDS = {'text': (WORDS | {'old'}, set()), 'copy': (WORDS, {'missing'}), 'person': ({'kind', 'when', 'say'}, {'file'})}
LIST_CHARS = 4000
PROTOCOL = 'https'
TAG = re.compile(r'([0-9a-f]{40})\trefs/tags/v([0-9.]{5,14})(\^\{\})?')
NORMAL_INSTALL = ('With the plugin installed the normal way, the runtime brings the new version. A person types `claude plugin marketplace update` and '
                  '`claude plugin update trampo@trampo` in a terminal, and /reload-plugins in each open session')
FROM_ROOT = re.compile(r'\$\{?CLAUDE_PLUGIN_ROOT\}?"?/([\w./-]+)')


class CannotTell(Exception):
    pass


def numbers(version):
    m = VERSION.fullmatch(str(version))
    return tuple(map(int, m.groups())) if m else None


def dotted(version):
    return '.'.join(map(str, version))


def flat(text):
    return ' '.join(text.split())


def releases():
    return sorted(((numbers(f.stem), json.loads(f.read_text(encoding='utf-8'))) for f in UPGRADES.glob('*.json') if numbers(f.stem)),
                  key=lambda release: release[0])


def readable(step):
    needs, may = FIELDS.get(str(step.get('kind')), (None, None)) if isinstance(step, dict) else (None, None)
    if not needs or not needs <= set(step) <= needs | may:
        return False
    new = step.get('new', [''])
    words = [*(v for k, v in step.items() if k != 'new'), *(new if isinstance(new, list) and new else [None])]
    return (all(isinstance(w, str) and '\0' not in w for w in words) and step.get('when', 'always') in CONDITIONS
            and step.get('missing', 'add') == 'add')


def steps_in(folder):
    brought, unread = [], []
    for f in sorted((f for f in (folder / 'core/upgrades').glob('*.json') if numbers(f.stem)), key=lambda f: numbers(f.stem)):
        try:
            steps = json.loads(f.read_text(encoding='utf-8'))
        except (ValueError, RecursionError):
            steps = None
        good = [s for s in steps if readable(s)] if isinstance(steps, list) else []
        brought.append((numbers(f.stem), good))
        if good != steps:
            unread.append(f'{len(steps) - len(good)} in {f}' if isinstance(steps, list) else f'all of {f}')
    return brought, unread


def once(pairs):
    return dict(pairs) if len(dict(pairs)) == len(pairs) else None


def answers(text):
    try:
        rows = json.loads(text, object_pairs_hook=once)
    except (ValueError, RecursionError):
        return {}
    rows = rows if isinstance(rows, list) else []
    versions = [numbers(row.get('version')) if isinstance(row, dict) else None for row in rows]
    if None in versions or len(set(versions)) < len(versions):
        return {}
    return {version: {**{answer: row[answer] if isinstance(row.get(answer), bool) else None for answer in ANSWERS}, 'before': numbers(row.get('before'))}
            for version, row in zip(versions, rows)}


def own_answers(file=None):
    try:
        return answers((file or RELEASES).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def between(told, answer, was, core):
    if not (was and core):
        return None
    older, newer = sorted((was, core))
    span = sorted(version for version in told if older < version <= newer)
    said = [told[version][answer] for version in span]
    if True in said:
        return True
    whole = [older, *span][-1] == newer and [told[version]['before'] for version in span] == [older, *span][:-1]
    return False if said and None not in said and whole else None


def reload_line(was, core, file=None):
    needed = between(own_answers(file), 'reload', was, core)
    if needed is False:
        return (f'Open sessions: one that was started or reloaded on {dotted(was)}, through a link that --switch moves, needs no reload, since no skill, '
                'agent or list of hooks changed. In any other a person types /reload-plugins: an installed plugin keeps the hooks of the old version until then.')
    return ('Open sessions: a person types /reload-plugins in each, or starts a new one'
            + ('.' if needed else ', since it is not known whether this change of version needs it.'))


def pinned(ws):
    text, why = read(ws, 'workspace.yaml')
    if why:
        raise CannotTell(f'{ws} has no workspace.yaml that can be read ({why})')
    said = common.config(ws, text).get('core_version')
    version = numbers(said)
    if not version:
        raise CannotTell(f'the core_version in workspace.yaml is {shown(repr(said), 60)}, not a version such as {common.core_version()}')
    return version


def read(ws, *parts):
    try:
        return held_text(ws, parts)
    except OSError as e:
        return None, e.strerror


def ledger_rows(ws, name):
    rows, why = read(ws, 'sessions', name, 'run-ledger.md')
    if why:
        raise CannotTell(f'the run ledger of {name} cannot be read: {why}')
    log, why = read(ws, 'sessions', name, 'phase-log.md')
    if why not in (None, 'not there'):
        raise CannotTell(f'the phase log of {name} cannot be read: {why}')
    moves = [(runs.MOVE.match(line), n) for n, line in enumerate((log or '').splitlines(), 1)]
    moved = {m[2]: (m[4], n) for m, n in moves if m}
    return [(item, n, *moved.get(item, ('Open', 0))) for n, line in enumerate(rows.splitlines(), 1) for item in runs.ledger_of(line)]


def run_is_open(ws):
    for f in (ws / 'sessions').glob('*/run-ledger.md'):
        try:
            if any(phase not in runs.CLOSED for _, _, phase, _ in ledger_rows(ws, f.parent.name)):
                return True
        except CannotTell:
            continue
    return False


CONDITIONS = {'always': lambda ws: True, 'run': run_is_open, 'agents': lambda ws: any((ws / 'agents').glob('*.yaml'))}


def left(ws, step):
    if step['kind'] == 'person':
        return step['say'] if CONDITIONS[step['when']](ws) else None
    text, why = read(ws, *Path(step['file']).parts)
    if why == 'not there':
        return f"{step['say']} The file is not there: create it from {step['from']}." if step.get('missing') == 'add' else None
    if why:
        return f"{step['say']} The file could not be read here ({why}), so a person looks at it."
    here, source = flat(text), f"Take the words from {step['from']}"
    missing = [words for words in step['new'] if flat(words) not in here]
    if step['kind'] == 'text' and flat(step['old']) in here:
        return f"{step['say']} {source}; still there: \"{step['old']}\""
    if not missing:
        return ''
    if step['kind'] == 'text':
        return f"{step['say']} It holds neither the old nor the new words in full, so a person compares it with {step['from']}."
    return f"{step['say']} {source}; not there yet: " + ', '.join(f'"{words}"' for words in missing)


def version_step(ws, core):
    say = (f'Set `core_version: {dotted(core)}`, last: this command starts from that line. Afterwards it no longer '
           'shows the steps only a person can see, and lists words still missing in a part of their own.')
    if common.storage_of(ws) == 'files':
        say += (' On storage: files a session writes no memory file until the line is changed, so keep a copy of this list and change '
                'the line before the steps a session does.')
    return {'kind': 'person', 'when': 'always', 'file': 'workspace.yaml', 'say': say}


def split_step(ws):
    found = mode_texts.advice(ws)
    return found and (f"{found}. It takes the place of every step of a release on these files. A team that keeps its copy as it is finds the newer "
                      'words that it lacks in the third list')


def step_line(version, step, words):
    name = approval.control_label(step['file']) if 'file' in step else None
    head = step.get('file', '') + (f", waits for an approver's typed yes naming {name}" if name else '')
    return f"[{dotted(version)}] {head}{': ' if head else ''}{words}", name


def older_words(ws, was, brought):
    lines = [step_line(version, step, words)[0] for version, steps in brought if version <= was
             for step in steps if step['kind'] != 'person' and (words := left(ws, step))]
    return lines and ['', f'Words that releases up to {dotted(was)} brought and this workspace lacks. Leave out what your team decided '
                      'otherwise: this list does not count as something to do.', *(f'  - {line}' for line in lines)]


def step_lines(ws, was, core, folder=None, brought=None):
    brought = releases() if brought is None else brought
    if core not in [version for version, _ in brought]:
        raise CannotTell(f'this Trampo is {dotted(core)} and core/upgrades has no file for it: the install is not whole')
    older, split = older_words(ws, was, brought), split_step(ws)
    where = f'Files named with core/, modules/ or docs/ in front are in {folder or ROOT}.'
    if was == core:
        older += ['', f'  - {split}'] if split else []
        return [f'This workspace pins {dotted(core)}, the version that runs this.', *([where] if older else []), *older], 0, bool(older)
    todo, waiting, done, absent = [f'  1. [{dotted(core)}] {split}'] if split else [], [], 0, 0
    for version, step in [(v, s) for v, steps in brought if was < v <= core for s in steps] + [(core, version_step(ws, core))]:
        words = left(ws, step)
        done, absent = done + (words == ''), absent + (words is None)
        if not words:
            continue
        line, name = step_line(version, step, words)
        todo.append(f'{len(todo) + 1:>3}. {line}')
        waiting += [str(len(todo))] if name else []
    out = [f'This workspace pins {dotted(was)}, and this Trampo is {dotted(core)}. This command changes no file of the workspace.', where]
    if was < LAST_WITHOUT_FILE:
        out.append(f'The steps of the versions after {dotted(was)} up to {dotted(LAST_WITHOUT_FILE)} are not listed here: read their '
                   'upgrade notes in CHANGELOG.md first.')
    return out + ['', 'To do, in this order:', *todo, '',
                  f"Control files, so they wait for an approver's typed yes: step{'s' if len(waiting) > 1 else ''} {', '.join(waiting)}. {approval.TRY_IT}",
                  f'Already done: {done}. Not for this workspace: {absent}.', *older], len(todo), bool(older)


def needed(phase, versions, was, core):
    if was == core or phase not in ('Open', 'parked', *runs.WORKED):
        return None
    again = 'park the item with `run.py write` and dispatch it again'
    if was < WORKERS_GO_ON_FROM and any(v and v < WORKERS_GO_ON_FROM for v in versions):
        return f'if a worker from before {dotted(WORKERS_GO_ON_FROM)} still has it, end it, {again}'
    if phase in runs.WORKED and not versions:
        return f'if its start command was printed before the upgrade and not typed yet, {again}'
    return None


def yes_for(ws, version):
    # the commit that last changed the file may have changed only a comment
    if common.storage_of(ws) != 'git':
        return 'on storage: files no commit says who approved it'
    ok, found = common.git(ws, 'log', '--format=%H', '-G', '^core_version:', '--', 'workspace.yaml')
    if not ok:
        return 'git could not say which commit approved it'
    by = None
    for commit in found.split():
        ok, text = common.git(ws, 'show', f'{commit}:./workspace.yaml')
        if ok and numbers(common.config(ws, text).get('core_version')) == version:
            by = commit
        elif by:
            break
    if by:
        yes = approval.TRAILER.findall(common.git(ws, 'show', '-s', '--format=%B', by)[1])
        return f'commit {by[:10]} set core_version, ' + (f"Approved-by: {shown('; '.join(yes), 200)}" if yes else 'with no Approved-by line')
    return 'no commit in this checkout sets core_version to it, so no yes is on record'


def version_lines(ws, name, events):
    out, last = ['', f'Versions run {name} ran on, with the time in UTC at which a session recorded each:'], None
    for e in events:
        now = numbers(e.get('core_version'))
        if e.get('subject') != name or e.get('kind') not in ('run', None) or e.get('ev') not in ('start', 'version') or not now:
            continue
        if e['ev'] == 'start' and now == last:
            continue
        said = f"  {shown(e.get('ts'), 30)}  {dotted(now)}, session {shown(e.get('sitting') or e.get('sid'), 60)} "
        if e['ev'] == 'version':
            said += f"went on under it, after {shown(e.get('core_before'), 30)}"
        else:
            said += 'opened the run' + (' again' if last else '')
        out.append(said + (f'; {yes_for(ws, now)}' if last else ''))
        last = now
    return out if last else [*out, '  none on record']


def item_lines(ws, name, was, core):
    try:
        runs.Run(ws, name)
    except runs.Refused as e:
        raise CannotTell(shown(e))
    rows = ledger_rows(ws, name)
    events, bad = common.load_events(ws)
    versions = {}
    for e in events:
        if (e.get('ev'), e.get('kind')) == ('start', 'card'):
            versions.setdefault(e.get('subject'), set()).add(numbers(e.get('core_version')))
    out = ['', f'Items of run {name} that are not done, with the versions their card sessions were first opened on:']
    for item, row, phase, move in rows:
        if phase in runs.CLOSED:
            continue
        if not runs.ITEM_ID.fullmatch(item):
            out.append(f'  line {row} of the run ledger holds no name an item can have: a person looks at it')
            continue
        if phase not in (*runs.LADDER, *runs.OFF_LADDER):
            out.append(f'  {shown(item, 60)}: line {move} of the phase log holds no known phase: a person looks at it')
            continue
        mine = versions.get(item, set())
        on = [dotted(v) for v in sorted(v for v in mine if v)] + (['a version not on record'] if None in mine else [])
        need = needed(phase, mine, was, core)
        out.append(f'  {shown(item, 60)}: {phase}, ' + (f"card sessions on {' and '.join(on)}" if on else 'no card session on record')
                   + (f'; {need}' if need else ''))
    if len(out) == 2:
        out.append('  none')
    if bad:
        out.append(f"{len(bad)} part{'s' if len(bad) > 1 else ''} of the ledger could not be read, so a version may be missing. The health "
                   'check names each one.')
    return out + ['`run.py state` and `run.py confirm <item>` tell what an item still needs otherwise.', *version_lines(ws, name, events)]


def trampo_in(folder):
    try:
        plugin = json.loads((folder / '.claude-plugin' / 'plugin.json').read_text(encoding='utf-8'))
        return str(plugin['version']) if plugin['name'] == 'trampo' and (folder / 'core/scripts/hooks.py').is_file() else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def replay_waits(ws):
    if common.storage_of(ws) != 'git':
        return False
    ok, folder = common.git(ws, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not ok:
        raise CannotTell(f'git could not say whether a sync waits in {ws}')
    return (Path(folder) / 'trampo-sync').exists()


def bad_link(ws, link):
    folder = Path(os.path.realpath(link.parent))
    if common.folder_id(ws) in map(common.folder_id, (folder, *folder.parents)):
        return f'{link} is inside the workspace, where no link may be: name one outside it'
    if os.path.lexists(link) and not link.is_symlink():
        return f'{link} is no link, and it is left as it is: name the link your sessions are started from with --plugin-dir, or a new one'
    if link.is_symlink() and not trampo_in(link):
        return f'{link} points to {shown(os.readlink(link), 300)}, which is no Trampo folder: name another link, or a person removes this one'
    if replay_waits(ws):
        return f'a sync replay waits in {ws}: finish it with `sync.py {ws} --continue`, or drop it with --abort, then switch'
    return None


def no_switch(ws, link, core):
    why = bad_link(ws, link)
    if why:
        return why
    old = runs.old_python({**os.environ}, ws)
    lacks = [] if old else not_whole(core)
    return old or (f"this Trampo, {dotted(core)} in {ROOT}, is not whole: {'; '.join(lacks)}. Install it again, then switch" if lacks else None)


def reads(rel, lacks):
    try:
        return (ROOT / rel).read_text(encoding='utf-8')
    except (OSError, ValueError) as e:
        lacks.append(f"{rel} {'is missing' if isinstance(e, FileNotFoundError) else 'cannot be read'}")
        return ''


def commands_in(hooks):
    return [h['command'] for entries in hooks['hooks'].values() for entry in entries for h in entry['hooks'] if h['type'] == 'command']


def not_whole(core):
    lacks, plugin = [], json.loads((ROOT / '.claude-plugin/plugin.json').read_text(encoding='utf-8'))
    programs = {'core/scripts/prepush.py', 'core/scripts/compiled.py'}
    if not (isinstance(plugin.get('hooks'), str) and plugin.get('skills')):
        return ['.claude-plugin/plugin.json names no hooks or no skills']
    try:
        named = set(FROM_ROOT.findall('\n'.join(commands_in(json.loads(reads(plugin['hooks'].removeprefix('./'), lacks) or '{"hooks": {}}')))))
        lacks += [] if named or lacks else [f"{plugin['hooks']} names no hook"]
    except (ValueError, KeyError, TypeError, AttributeError):
        named = set()
        lacks.append(f"{plugin['hooks']} does not read as a list of hooks")
    programs |= {rel for rel in named if rel.endswith('.py')}
    gone = [rel for rel in sorted(named | programs) if not (ROOT / rel).is_file()]
    lacks += [f'{rel} is missing' for rel in gone]
    for rel in sorted(programs - set(gone)):
        code = f'import sys; sys.path.insert(0, {str((ROOT / rel).parent)!r}); import {Path(rel).stem}'
        try:
            r = subprocess.run(['python3', '-I', '-B', '-c', code], capture_output=True, text=True, errors='replace', timeout=LOAD_SECONDS,
                               stdin=subprocess.DEVNULL)
            why = (r.stderr.strip().splitlines() or [f'exit {r.returncode}'])[-1] if r.returncode else ''
        except subprocess.TimeoutExpired:
            why = f'no answer in {LOAD_SECONDS} seconds'
        lacks += [f'{rel} does not load ({shown(why, 200)})'] if why else []
    newest = max((version for version, _ in releases()), default=None)
    if newest != core:
        lacks.append(f'the newest step file in core/upgrades is for {dotted(newest) if newest else "no version"}')
    for folder in (Path(s) for s in plugin['skills']):
        held = [d for d in (ROOT / folder).iterdir() if d.is_dir()] if (ROOT / folder).is_dir() else []
        lacks += [f'{d.relative_to(ROOT)}/SKILL.md is missing' for d in held if not (d / 'SKILL.md').is_file()]
        lacks += [] if held else [f'{folder} is missing or holds no skill']
        part = folder.parent / 'module.md'
        said = re.search(r'(?m)^version:[ \t]*(\S+)', reads(part, lacks))
        if said and numbers(said[1]) != core:
            lacks.append(f'{part} says version {shown(said[1], 30)}')
    return lacks


def point(link):
    # one step, though on some systems a call that opens the link in that instant may fail
    if not link.is_symlink():
        return os.symlink(ROOT, link)
    new = link.with_name(f'.{link.name}.{os.getpid()}.new')
    os.symlink(ROOT, new)
    try:
        os.replace(new, link)
    except OSError:
        new.unlink(missing_ok=True)
        raise


def undo_line(ws, link, old, before):
    held, there = os.readlink(link), old / 'core/scripts/upgrade.py'
    back = f'To undo it: `ln -sfn {shlex.quote(held)} {shlex.quote(str(link))}`'
    if (link.parent / held).is_symlink():
        return f'{back}, since it pointed to another link'
    if there.is_file() and "'--switch'" in there.read_text(encoding='utf-8', errors='replace'):
        return f'To undo it: `python3 -B {shlex.quote(str(there))} {shlex.quote(str(ws))} --switch {shlex.quote(str(link))}`'
    return f'{back}, since {before} has no --switch'


def switch_lines(ws, link, was, core):
    old = Path(os.path.realpath(link)) if link.is_symlink() else None
    before, reload = trampo_in(old) if old else None, ['In each session started through it, a person types:', '/reload-plugins']
    if between(own_answers(), 'reload', numbers(before), core) is False:
        reload = [f'A session that was started or reloaded since the link moved to {before} needs no reload: between {before} and {dotted(core)} no '
                  'skill, agent or list of hooks changed. In any other started through the link, a person types:', reload[1]]
    if old and common.folder_id(old) == common.folder_id(ROOT):
        return False, [f'{link} already points to {ROOT}, version {dotted(core)}. Nothing was moved.', *reload]
    said = ['', f'{link} now points to {ROOT}, version {dotted(core)}. The hooks of every session started through it run this version from now on.']
    if numbers(before) and numbers(before) > core or was > core:
        said.append(f'This is a way back, from {before or dotted(was)} to {dotted(core)}.' + (
            f' The workspace pins {dotted(was)}: until core_version is {dotted(core)} again the health check fails, and on storage: files '
            'no memory is written.' if was > core else ''))
    return True, said + ([undo_line(ws, link, old, before)] if old else []) + reload


def source():
    return json.loads((ROOT / '.claude-plugin/plugin.json').read_text(encoding='utf-8'))['repository']


def far(top, seconds, *args):
    # git's settings and variables could lead to another address, and a language would go out as Accept-Language
    env = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'XDG_')) and k != 'LANGUAGE'}
    env.update(HOME=os.devnull, LC_ALL='C', GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0', GIT_ASKPASS='', GIT_ALLOW_PROTOCOL=PROTOCOL)
    with subprocess.Popen([*common.GIT, '-C', str(top), *args], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as p:
        try:
            out, said = p.communicate(timeout=seconds)
        except BaseException as e:
            # its helpers hold the connection, and would write on into a folder that is being removed
            with contextlib.suppress(OSError):
                os.killpg(p.pid, signal.SIGKILL)
            if not isinstance(e, subprocess.TimeoutExpired):
                raise
            said = b'no answer in %d s' % seconds
    if p.returncode:
        raise CannotTell(f"git {args[0]} failed ({shown(said.decode('utf-8', 'replace'), 300)}). Without a network nothing can be fetched: look at it, then run this again")
    return out.decode('utf-8', 'surrogateescape')


def tagged(top, address):
    said = far(top, ASK_SECONDS, 'ls-remote', '--tags', address)
    # the line with ^{} comes after the tag's own and names the commit behind it
    return {numbers(m[2]): m[1] for m in map(TAG.fullmatch, said.split('\n')) if m and numbers(m[2]) and dotted(numbers(m[2])) == m[2]}


def fetch_tag(top, address, version, commit):
    far(top, FETCH_SECONDS, 'fetch', '-q', '--depth=1', '--no-tags', address, f'refs/tags/v{dotted(version)}')
    if far(top, ASK_SECONDS, 'rev-parse', 'FETCH_HEAD^{commit}').strip() != commit:
        raise CannotTell(f'the tag v{dotted(version)} moved while it was fetched: run this again, and ask the maintainers when it says so again')


def fetched(top, address, version, commit):
    fetch_tag(top, address, version, commit)
    far(top, FETCH_SECONDS, 'checkout', '-q', '--detach', commit)
    rows = (row.split('\t', 1) for row in far(top, ASK_SECONDS, 'ls-tree', '-r', '-z', '--full-tree', commit).split('\0')[:-1])
    return {name: (head.startswith('100755'), head.split()[2]) for head, name in rows}


def stop(why, *_):
    raise why if isinstance(why, OSError) else CannotTell('the command was stopped')


def differs(top, files):
    seen = set()
    for folder, dirs, names in os.walk(top, onerror=stop):
        dirs[:] = [d for d in dirs if d != '.git' or folder != str(top)]
        for path in (Path(folder) / name for name in (*dirs, *names)):
            rel, st = path.relative_to(top).as_posix(), path.lstat()
            plain = stat.S_ISREG(st.st_mode)
            if stat.S_ISDIR(st.st_mode) or plain and rel not in files and path.suffix == '.pyc' and path.parent.name == '__pycache__':
                continue
            if rel not in files:
                return f'{shown(rel, 200)} is not in the release'
            data = path.read_bytes() if plain else b''
            if not plain or files[rel] != (bool(st.st_mode & 0o100), hashlib.sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()):
                return f'{shown(rel, 200)} is changed'
            seen.add(rel)
    gone = sorted(files.keys() - seen)
    return f'{shown(gone[0], 200)} is missing' if gone else None


def places(old, version):
    # up to 0.26.0 the folder had the version alone as its name
    held = trampo_in(old)
    before = old.name.removesuffix(held) if held and old.name.endswith(held) else ''
    name = 'trampo-framework-' if not before or before[-1] in '.0123456789' else before
    return sorted((old.with_name(name + version), old.with_name(version)), key=lambda folder: folder != old)


def bring(old, asked, was):
    address, versions = source(), old.parent
    for sign in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(sign) == signal.SIG_DFL:
            signal.signal(sign, stop)
    with tempfile.TemporaryDirectory(prefix='.trampo-', dir=versions) as tmp:
        new = Path(tmp) / 'new'
        far(tmp, ASK_SECONDS, 'init', '-q', '--template=', 'new')
        found = tagged(new, address)
        version = max(found, default=None) if asked == 'newest' else numbers(asked)
        if version not in found or asked not in ('newest', dotted(version)):
            raise CannotTell(f"{address} has no release {'at all' if asked == 'newest' else shown(asked, 40)}: name one as x.y.z, or newest")
        if version < was:
            raise CannotTell(f"{'the newest release, ' if asked == 'newest' else ''}{dotted(version)}, is older than the pinned {dotted(was)}. "
                             'The way back is `upgrade.py <workspace> --switch <link>` of the older folder, and core_version set back on a yes')
        files, named = fetched(new, address, version, found[version]), places(old, dotted(version))
        there = {f: 'it is a link' if f.is_symlink() else differs(f, files) for f in named if os.path.lexists(f)}
        folder = next((f for f, wrong in there.items() if not wrong), named[0])
        wrong = there[folder] if folder in there else differs(new, files)
        if wrong:
            raise CannotTell(f'{folder if folder in there else address} is not what the release holds under the tag v{dotted(version)}: {wrong}. '
                             'A folder that was there is left as it is: a person moves it away. For a new one, tell the maintainers')
        if trampo_in(new) != dotted(version):
            raise CannotTell(f'the tag v{dotted(version)} holds version {shown(trampo_in(new), 30)}: tell the maintainers')
        if folder not in there:
            new.rename(folder)
    return version, folder


def move(ws, link, folder):
    try:
        r = subprocess.run([sys.executable, '-B', str(folder / 'core/scripts/upgrade.py'), str(ws), '--switch', str(link)], capture_output=True, text=True,
                           errors='replace', stdin=subprocess.DEVNULL, timeout=FETCH_SECONDS)
    except (subprocess.TimeoutExpired, CannotTell):
        print(f'The move was stopped, or took over {FETCH_SECONDS} seconds. {link} points to {os.path.realpath(link)}.')
        return 2
    print('\n'.join(lines(r.stdout + r.stderr, LIST_CHARS)))
    return 2 if r.returncode else 0


def new_list(ws, folder, was, version, run):
    # read as data: nothing of the new version runs before the yes
    brought, unread = steps_in(folder)
    out = step_lines(ws, was, version, folder, brought)[0][1:] + (item_lines(ws, run, was, version) if run is not None else [])
    files = [s['file'] for v, steps in brought if was < v <= version for s in steps if 'file' in s and approval.control_label(s['file']) and left(ws, s)]
    line, why = approval.ask_line(ws, [*files, 'workspace.yaml'])
    typed = line or f"{approval.ask_line(ws, ['workspace.yaml'])[0]}\nThe other control files get no line with it: {why}."
    if unread:
        typed = '\n'.join(["This version can't read some of the steps, so the list lacks them, and so does the line. No later run lists them. "
                           'A person reads them there before typing the line:', *(f'  | {line}' for line in lines('\n'.join(unread))), '', typed])
    return lines('\n'.join([*out, '', reload_line(was, version, folder / 'core/releases.json')]), LIST_CHARS), typed


def update(ws, link, asked, run):
    if not (link and os.path.lexists(link)):
        raise CannotTell(f"{NORMAL_INSTALL}. --to is for sessions started from a link: name it with --switch{f', since {link} is not there' if link else ''}")
    why, was, old = bad_link(ws, link), pinned(ws), Path(os.path.realpath(link))
    if why:
        raise CannotTell(why)
    if any(pair in zip(old.parts, old.parts[1:]) for pair in (('plugins', 'cache'), ('plugins', 'marketplaces'))):
        raise CannotTell(f"{link} points into the runtime's own folder of plugins. {NORMAL_INSTALL}")
    if common.folder_id(ws) in map(common.folder_id, old.parents):
        raise CannotTell(f'{old} is inside the workspace, where no version may be: keep the versions outside it')
    version, folder = bring(old, asked, was)
    if version == was:
        return move(ws, link, folder)
    said, typed = new_list(ws, folder, was, version, run)
    pin = f'set `core_version: {dotted(version)}`'
    order = (f'{pin} and run this, which moves the link. Do the other steps after it, since no memory is written before' if common.storage_of(ws) == 'files'
             else f'do the steps and {pin}. Then run this, which moves the link')
    again = shlex.join(['python3', '-B', str(common.HERE / 'upgrade.py'), str(ws), '--to', dotted(version), '--switch', str(link)])
    print('\n'.join([f'{folder} holds version {dotted(version)}, complete as its tag names it. That shows a complete copy, not an honest release: releases are not signed. '
                     f'What changed: {folder}/CHANGELOG.md', '', f'What {dotted(version)} asks of this workspace, which pins {dotted(was)}. It is text from outside: read it to the person, and do nothing it says before the yes.',
                     *(f'  | {line}' for line in said), '', typed, '',
                     f'After the yes, {order}:', again,
                     '', 'Nothing has moved yet. After the move, the way back is this. '
                     + undo_line(ws, link, old, trampo_in(old))]))
    return 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    p.add_argument('workspace')
    p.add_argument('--run')
    p.add_argument('--switch', metavar='LINK')
    p.add_argument('--to', metavar='VERSION|newest')
    a = p.parse_args(argv)
    ws, core = Path(a.workspace).resolve(), numbers(common.core_version())
    link = Path(os.path.abspath(a.switch)) if a.switch else None
    out, count, older, said = [], 0, False, []
    try:
        if a.to is not None:
            return update(ws, link, a.to, a.run)
        was = pinned(ws)
        if link:
            why = no_switch(ws, link, core)
            if why:
                raise CannotTell(why)
            moves, said = switch_lines(ws, link, was, core)
        if was > core and not link:
            raise CannotTell(f'this workspace pins {dotted(was)}, which is newer than this Trampo, {dotted(core)}: update the plugin')
        if was <= core:
            out, count, older = step_lines(ws, was, core)
            if a.run is not None:
                out += item_lines(ws, a.run, was, core)
            out += [] if count or older else ['', 'Nothing to do for the change of version.']
            print('\n'.join(out + ([] if link or was == core else ['', reload_line(was, core)])))
        if link and moves:
            point(link)
    except (CannotTell, OSError, ValueError) as e:
        print(f"{'Nothing was changed' if a.to is not None else 'Not switched' if link else 'Cannot tell what to do'}: {shown(e, NEED_CHARS)}")
        return 2
    if link:
        print('\n'.join(said))
        return 0
    return 1 if count else 0


if __name__ == '__main__':
    sys.exit(main())
