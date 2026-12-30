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

Each release brings its steps in core/upgrades/<version>.json: `text` (words in a file of the workspace that change), `copy`
(words the workspace's own copy of a seed or template lacks) and `person` (what no script can see). Words that are there
already, and a file the workspace doesn't have, are no step. A `copy` with "missing": "add"
names a file every workspace has to have, so there a missing file is one.

Words that a release up to the pinned one brought and the workspace still lacks come in a part of their own. A team may
have decided otherwise, so they don't count as something to do.

For a workspace that pins an older version, the last line says which open sessions have to reload, from core/releases.json. When
that can't tell, all of them have to.

Exit 0: nothing to do, also when such words are listed. 1: something to do. 2: it can't tell, because there is no
workspace or no such run, the version can't be read, or the workspace is newer than this Trampo. With --switch, 0: LINK points
here. 2: refused, and LINK is as it was.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import approval
import common
import run as runs
from untrusted import held_text, shown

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
    return {version: {answer: row[answer] if isinstance(row.get(answer), bool) else None for answer in ANSWERS} for version, row in zip(versions, rows)}


def own_answers():
    try:
        return answers(RELEASES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def between(told, answer, was, core):
    if not (was and core):
        return None
    # a version newer than this copy is known only from the file, and test_releases.py keeps that without gaps
    known = {*told, *(version for version, _ in releases())}
    said = [told.get(version, {}).get(answer) for version in known if min(was, core) < version <= max(was, core)]
    if True in said:
        return True
    return False if said and None not in said and {was, core} <= known else None


def reload_line(was, core):
    needed = between(own_answers(), 'reload', was, core)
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


def step_line(version, step, words):
    name = approval.control_label(step['file']) if 'file' in step else None
    head = step.get('file', '') + (f", waits for an approver's typed yes naming {name}" if name else '')
    return f"[{dotted(version)}] {head}{': ' if head else ''}{words}", name


def older_words(ws, was, brought):
    lines = [step_line(version, step, words)[0] for version, steps in brought if version <= was
             for step in steps if step['kind'] != 'person' and (words := left(ws, step))]
    return lines and ['', f'Words that releases up to {dotted(was)} brought and this workspace lacks. Leave out what your team decided '
                      'otherwise: this list does not count as something to do.', *(f'  - {line}' for line in lines)]


def step_lines(ws, was, core):
    brought = releases()
    if core not in [version for version, _ in brought]:
        raise CannotTell(f'this Trampo is {dotted(core)} and core/upgrades has no file for it: the install is not whole')
    older = older_words(ws, was, brought)
    where = f'Files named with core/, modules/ or docs/ in front are in {ROOT}.'
    if was == core:
        return [f'This workspace pins {dotted(core)}, the version that runs this.', *([where] if older else []), *older], 0, bool(older)
    todo, waiting, done, absent = [], [], 0, 0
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


def no_switch(ws, link, core):
    folder = Path(os.path.realpath(link.parent))
    if common.folder_id(ws) in map(common.folder_id, (folder, *folder.parents)):
        return f'{link} is inside the workspace, where no link may be: name one outside it'
    if os.path.lexists(link) and not link.is_symlink():
        return f'{link} is no link, and it is left as it is: name the link your sessions are started from with --plugin-dir, or a new one'
    if link.is_symlink() and not trampo_in(link):
        return f'{link} points to {shown(os.readlink(link), 300)}, which is no Trampo folder: name another link, or a person removes this one'
    if replay_waits(ws):
        return f'a sync replay waits in {ws}: finish it with `sync.py {ws} --continue`, or drop it with --abort, then switch'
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


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    p.add_argument('workspace')
    p.add_argument('--run')
    p.add_argument('--switch', metavar='LINK')
    a = p.parse_args(argv)
    ws, core = Path(a.workspace).resolve(), numbers(common.core_version())
    link = Path(os.path.abspath(a.switch)) if a.switch else None
    out, count, older, said = [], 0, False, []
    try:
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
        print(f"{'Not switched' if link else 'Cannot tell what to do'}: {shown(e, NEED_CHARS)}")
        return 2
    if link:
        print('\n'.join(said))
        return 0
    return 1 if count else 0


if __name__ == '__main__':
    sys.exit(main())
