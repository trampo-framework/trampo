#!/usr/bin/env python3
"""Whether an item's own change, less what came from the main branch, is the same at two commits."""
import collections
import os
import re
import subprocess

import common
import learning

HUNK = re.compile(rb'@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@')
SUBMODULE = '160000'
MAINS = ('refs/remotes/origin/main', 'refs/remotes/origin/master', 'refs/heads/main', 'refs/heads/master')
# --text keeps every attribute, and so a person's diff driver, out of what git compares
PLAIN = ('--text', '--no-ext-diff', '--no-textconv', '--no-color', '-U0', '--inter-hunk-context=0', '--diff-algorithm=myers',
         '--no-indent-heuristic')

File = collections.namedtuple('File', 'old_mode mode old blob status source')
Hunk = collections.namedtuple('Hunk', 'at removed added text')
Found = collections.namedtuple('Found', 'files main commits')


class Unread(Exception):
    pass


class SeveralBases(Unread):
    pass


class NoCommit(Exception):
    pass


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if k != 'GIT_DIFF_OPTS'}
    try:
        r = subprocess.run([*common.GIT, '-C', str(repo), *args], capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                           env={**common.read_only_git(env), 'GIT_NO_LAZY_FETCH': '1'})
    except (OSError, subprocess.SubprocessError) as e:
        raise Unread(f'git could not run in {repo}: {type(e).__name__}')
    if r.returncode:
        raise Unread(f'git {args[0]} failed in {repo}')
    return r.stdout


def words(repo, *args):
    return os.fsdecode(git(repo, *args)).split()


def repositories(ws, item):
    """The git folder dispatch recorded for the item, which outlives its worktree, and the repositories the team lists."""
    bound = [b['git'][1] for b in common.bindings() if b.get('item') == item and isinstance(b.get('git'), list) and len(b['git']) == 2
             and os.path.realpath(str(b.get('workspace'))) == os.path.realpath(ws)]
    return [r for r in dict.fromkeys([*bound, *learning.clones(ws)]) if os.path.isdir(r)]


def objects(repo, said):
    """{id: type} of what has an id that starts so: a branch of that name is never read for one."""
    return {i: words(repo, 'cat-file', '-t', i)[0] for i in words(repo, 'rev-parse', f'--disambiguate={said}')}


def main_of(repo):
    known = words(repo, 'for-each-ref', '--format=%(refname)', 'refs/remotes/origin', 'refs/heads')
    named = words(repo, 'for-each-ref', '--format=%(symref)', 'refs/remotes/origin/HEAD')
    for ref in (*named, *MAINS):
        if ref in known:
            return ref
    raise Unread(f'{repo} names no main branch')


def left_main(repo, main, commit):
    try:
        found = words(repo, 'merge-base', '--all', main, commit)
    except Unread:
        found = []
    if len(found) > 1:
        raise SeveralBases(f'{commit[:12]} has more than one merge base with the main branch')
    if not found:
        raise Unread(f'{commit[:12]} has no merge base with the main branch')
    return found[0]


def main_before(repo, main, head):
    """The main branch, or once it holds the head, the main branch as it was before the merge that brought the head in."""
    if words(repo, 'merge-base', '--all', main, head) != [head]:
        return main
    holds = set(words(repo, 'rev-list', '--ancestry-path', f'{head}..{main}'))
    brought = [c for c in words(repo, 'rev-list', '--first-parent', f'{head}..{main}') if c in holds]
    before = words(repo, 'rev-parse', f'{brought[-1]}^1')[0] if brought else head
    if before == head:
        raise Unread(f'the main branch holds {head[:12]} and no merge commit shows where the item\'s change began')
    return before


def files(repo, a, b):
    """{path: File} of what differs between two commits."""
    out = os.fsdecode(git(repo, 'diff-tree', '-r', '-z', '--raw', '--no-abbrev', '-M50%', '-l1000', '--ignore-submodules=none', a, b))
    parts, found = iter(out.split('\0')), {}
    for row in parts:
        if row:
            old_mode, mode, old, blob, status = row[1:].split(' ')
            source = next(parts)
            path = next(parts) if status[0] in 'RC' else source
            found[path] = File(old_mode, mode, old, blob, status[0], source)
    return found


def hunks(repo, a, b):
    found = []
    for line in git(repo, 'diff', *PLAIN, a, b).split(b'\n') if a != b else []:
        head = HUNK.match(line)
        if head:
            at, removed, added = (int(n) if n else 1 for n in head.groups())
            found.append(Hunk(at if removed else at + 1, removed, added, []))
        elif found:
            found[-1].text.append(line)
    return found


def same_file(repo, seen, now):
    if seen == now:
        return True
    if (seen.status, seen.source) != (now.status, now.source) or seen.status not in 'MR' or SUBMODULE in (seen.mode, now.mode):
        return False
    modes = [(f.old_mode, f.mode) if f.old_mode != f.mode else None for f in (seen, now)]
    if modes[0] != modes[1]:
        return False
    moved = hunks(repo, seen.old, now.old)
    expected = [(h.at + sum(m.added - m.removed for m in moved if m.at + m.removed <= h.at), h.text) for h in hunks(repo, seen.old, seen.blob)]
    return expected == [(h.at, h.text) for h in hunks(repo, now.old, now.blob)]


def unshared(repo, main, seen, head):
    """The files and ids of the commits, merges left out, that only one of the two holds and main doesn't."""
    paths, found = set(), []
    for commit in words(repo, 'rev-list', '--no-merges', f'{seen}...{head}', f'^{main}'):
        out = git(repo, 'diff-tree', '-r', '-z', '--root', '--no-commit-id', '--name-only', '--no-renames', '--ignore-submodules=none', commit)
        touched = [p for p in os.fsdecode(out).split('\0') if p]
        paths.update(touched)
        found += [commit] if touched else []
    return paths, found


def differing(repo, seen, head):
    """What of the item's own change is not the same at the two commits, by its commits where it has no one merge base."""
    ref = main_of(repo)
    main = main_before(repo, words(repo, 'rev-parse', '--verify', f'{ref}^{{commit}}')[0], head)
    try:
        bases = [left_main(repo, main, c) for c in (seen, head)]
    except SeveralBases as why:
        paths, found = unshared(repo, main, seen, head)
        if not found:
            raise Unread(f'{why}, and no commit but merges lies between the two: a person compares the two, since a merge can hold an edit of its own')
        return Found(sorted(paths), ref, found)
    renamed = {f.source: path for path, f in files(repo, *bases).items() if f.status == 'R'}
    before = {renamed.get(p, p): f._replace(source=renamed.get(f.source, f.source)) for p, f in files(repo, bases[0], seen).items()}
    after = files(repo, bases[1], head)
    return Found(sorted(p for p in {*before, *after} if p not in before or p not in after or not same_file(repo, before[p], after[p])), ref, [])


def since(ws, item, seen, head):
    """differing() in a repository that holds both commits, one that shows no difference first: a stale clone shows too much."""
    here = repositories(ws, item)
    if not here:
        raise Unread('no repository of the team is on this machine')
    missing, results, why, other = {seen, head}, [], None, None
    for repo in here:
        try:
            here_too = {c: objects(repo, c) for c in (seen, head)}
            ids = {c: [i for i, kind in found.items() if kind == 'commit'] for c, found in here_too.items()}
            other = other or next(iter(here_too[seen].values()), None)
            missing -= {c for c, found in ids.items() if found}
            for c, found in ids.items():
                if len(found) > 1:
                    raise Unread(f'{c} is short for more than one commit')
            if all(ids.values()):
                results.append(differing(repo, ids[seen][0], ids[head][0]))
        except Unread as e:
            why = why or e
    if results:
        return min(results, key=lambda r: bool(r.files))
    if other and seen in missing:
        raise NoCommit(f'{seen[:12]} is no commit but a {other}')
    if why:
        raise why
    raise Unread(' and '.join(f'{c[:12]} is in no repository of the team on this machine' for c in (seen, head) if c in missing)
                 or 'no one repository on this machine holds both commits')
