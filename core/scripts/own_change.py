#!/usr/bin/env python3
import atexit
import collections
import contextlib
import functools
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time

import common
import learning

OBJECT = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
HUNK = re.compile(rb'@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@')
SUBMODULE = '160000'
LEFT_SECONDS = 24 * 3600
MAINS = ('refs/remotes/origin/main', 'refs/remotes/origin/master', 'refs/heads/main', 'refs/heads/master')
# --text keeps every attribute, and so a person's diff driver, out of what git compares
PLAIN = ('--text', '--no-ext-diff', '--no-textconv', '--no-color', '-U0', '--inter-hunk-context=0', '--diff-algorithm=myers',
         '--no-indent-heuristic')

ELSEWHERE = ('GIT_DIFF_OPTS', 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY',
             'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_SHALLOW_FILE', 'GIT_GRAFT_FILE')

File = collections.namedtuple('File', 'old_mode mode old blob status source')
Hunk = collections.namedtuple('Hunk', 'at removed added text')
Found = collections.namedtuple('Found', 'files main commits')


class Unread(Exception):
    pass


class SeveralBases(Unread):
    pass


class Altered(Unread):
    pass


class NoCommit(Exception):
    pass


def git(repo, *args, data=None):
    env = {k: v for k, v in os.environ.items() if k not in ELSEWHERE}
    given = {'stdin': subprocess.DEVNULL} if data is None else {'input': data}
    try:
        r = subprocess.run([*common.GIT, '-C', str(repo), *args], capture_output=True, timeout=60, **given,
                           env={**common.read_only_git(env), 'GIT_NO_LAZY_FETCH': '1'})
    except (OSError, subprocess.SubprocessError) as e:
        raise Unread(f'git could not run in {repo}: {type(e).__name__}')
    if r.returncode:
        raise Unread(f"git {args[0]} failed on what {getattr(repo, 'clone', repo)} holds")
    return r.stdout


def words(repo, *args, data=None):
    return os.fsdecode(git(repo, *args, data=data)).split()


def raw_rows(out):
    parts = os.fsdecode(out).split('\0')[:-1]
    rows = [(meta[1:].split(' '), path) for meta, path in zip(parts[::2], parts[1::2])]
    if len(parts) % 2 or any(len(meta) != 5 for meta, _ in rows):
        raise Unread('what git says of the changed files cannot be read')
    return rows


class Copy:
    # git names each object it takes in by its content, and git reading a clone does not: only what is in here is read
    def __init__(self, clone, ws=None):
        self.clone, self.walked, self.cuts = str(clone), [], set()
        try:
            # a worker may write in the temporary folder, and not in the one its sandbox keeps from it
            if ws:
                common.proof_dir(ws).mkdir(parents=True, exist_ok=True)
                for left in common.proof_dir(ws).glob('copy-*'):
                    with contextlib.suppress(OSError):
                        if time.time() - left.lstat().st_mtime > LEFT_SECONDS:
                            shutil.rmtree(left, ignore_errors=True)
            self.folder = tempfile.mkdtemp(prefix='copy-', dir=ws and common.proof_dir(ws))
        except OSError as e:
            raise Unread(f'no folder to read {clone} in could be made ({e.strerror or e})')
        atexit.register(shutil.rmtree, self.folder, ignore_errors=True)
        git(self, 'init', '-q', '--template=', f"--object-format={words(clone, 'rev-parse', '--show-object-format')[0]}")

    def __str__(self):
        return self.folder

    def take(self, names, *how):
        pack = git(self.clone, 'pack-objects', '--quiet', '--stdout', '--window=0', *how, data='\n'.join([*names, '']).encode())
        git(self, 'index-pack', '--stdin', data=pack)

    def held(self, where, names):
        said = git(where, 'cat-file', '--batch-check=%(objectname)', data='\n'.join([*names, '']).encode()).decode().splitlines()
        return {name for name in said if ' ' not in name}

    def need(self, names):
        names = set(names)
        lacking = names - self.held(self, names) if names else ()
        here = self.held(self.clone, lacking) if lacking else ()
        if here:
            self.take(sorted(here))
            if self.held(self, here) != here:
                raise Altered(f'{self.clone} holds an object whose content is not what its name says')

    def shallow(self):
        named = os.path.join(self.clone, os.fsdecode(git(self.clone, 'rev-parse', '--git-path', 'shallow')).rstrip('\n'))
        try:
            # a pipe in its place would hold git, and this read, until a writer comes
            with open(named, encoding='ascii', errors='replace', opener=lambda path, flags: os.open(path, flags | os.O_NONBLOCK)) as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    raise Unread(f'{named} is no file')
                return [i for i in f.read().split() if OBJECT.fullmatch(i)]
        except FileNotFoundError:
            return []
        except OSError as e:
            raise Unread(f'{named} cannot be read ({e.strerror or e})')

    def commits(self, *ids):
        new = [i for i in dict.fromkeys(ids) if i not in self.walked]
        if not new:
            return
        cuts = self.shallow()
        self.take([*new, *(f'^{i}' for i in self.walked)], '--revs', '--filter=tree:0')
        if cuts:
            self.cuts = self.held(self, cuts)
            try:
                with open(os.path.join(str(self), '.git', 'shallow'), 'w', encoding='ascii') as f:
                    f.writelines(f'{i}\n' for i in sorted(self.cuts))
            except OSError as e:
                raise Unread(f'the copy of {self.clone} could not be written ({e.strerror or e})')
        if len(self.held(self, new)) != len(new):
            raise Unread(f'{self.clone} does not hold what its commits name')
        self.walked += new

    def roots(self, commits):
        self.need(commits)
        return words(self, 'rev-list', '--no-walk=unsorted', '--stdin', '--format=%T', data='\n'.join([*commits, '']).encode())[2::3]

    def folders(self, *commits):
        tops = self.roots(commits)
        self.need(tops)
        self.need(words(self.clone, 'rev-list', '--objects', '--no-object-names', '--no-walk', '--filter=blob:none', '--stdin',
                        data='\n'.join([*tops, '']).encode()))


copy_of = functools.lru_cache(maxsize=8)(Copy)


def repositories(ws, item):
    # the git folder dispatch recorded outlives the item's worktree
    bound = [b['git'][1] for b in common.bindings() if b.get('item') == item and isinstance(b.get('git'), list) and len(b['git']) == 2
             and os.path.realpath(str(b.get('workspace'))) == os.path.realpath(ws)]
    return [r for r in dict.fromkeys([*bound, *learning.clones(ws)]) if os.path.isdir(r)]


def holds(clone, *commits):
    try:
        return all(words(clone, 'cat-file', '-t', c) == ['commit'] for c in commits)
    except Unread:
        return False


def objects(repo, said):
    # a branch can have a name that reads as an id, and must not be taken for one
    return {i: words(repo, 'cat-file', '-t', i)[0] for i in words(repo, 'rev-parse', f'--disambiguate={said}')}


def main_of(repo):
    known = words(repo, 'for-each-ref', '--format=%(refname)', 'refs/remotes/origin', 'refs/heads')
    named = words(repo, 'for-each-ref', '--format=%(symref)', 'refs/remotes/origin/HEAD')
    for ref in (*named, *MAINS):
        if ref in known:
            return ref
    raise Unread(f'{repo} names no main branch')


def merge_bases(repo, a, b):
    found = words(repo, 'merge-base', '--all', a, b)
    # what a shallow clone lacks could join the two again, unless both hold the commit where it is cut
    if repo.cuts and found not in ([a], [b]) and repo.cuts & set(words(repo, 'rev-list', f'{a}...{b}')):
        raise Unread(f'{repo.clone} is a shallow clone that does not show where {a[:12]} and {b[:12]} parted')
    return found


def left_main(repo, main, commit):
    try:
        found = merge_bases(repo, main, commit)
    except Unread:
        if repo.cuts:
            raise
        found = []
    if len(found) > 1:
        raise SeveralBases(f'{commit[:12]} has more than one merge base with the main branch')
    if not found:
        raise Unread(f'{commit[:12]} has no merge base with the main branch')
    return found[0]


def main_before(repo, main, head):
    if merge_bases(repo, main, head) != [head]:
        return main
    holds = set(words(repo, 'rev-list', '--ancestry-path', f'{head}..{main}'))
    brought = [c for c in words(repo, 'rev-list', '--first-parent', f'{head}..{main}') if c in holds]
    before = words(repo, 'rev-parse', f'{brought[-1]}^1')[0] if brought else head
    if before == head:
        raise Unread(f'the main branch holds {head[:12]} and no merge commit shows where the item\'s change began')
    return before


def files(repo, a, b):
    repo.folders(a, b)
    rows = raw_rows(git(repo, 'diff-tree', '-r', '-z', '--raw', '--no-abbrev', '--no-renames', '--no-relative', '--ignore-submodules=none', a, b))
    gone, come = {m[2] for m, _ in rows if m[4] == 'D'}, {m[3] for m, _ in rows if m[4] == 'A'}
    if gone and come - gone:
        repo.need(gone | come)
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
    paths, found = set(), []
    commits = words(repo, 'rev-list', '--no-merges', f'{seen}...{head}', f'^{main}')
    if commits:
        repo.folders(*dict.fromkeys(words(repo, 'rev-list', '--no-walk', '--parents', *commits)))
    for commit in commits:
        out = git(repo, 'diff-tree', '-r', '-z', '--root', '--no-commit-id', '--name-only', '--no-renames', '--ignore-submodules=none', commit)
        touched = [p for p in os.fsdecode(out).split('\0') if p]
        paths.update(touched)
        found += [commit] if touched else []
    return paths, found


def compared(repo, ref, main, seen, head):
    main = main_before(repo, main, head)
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
    repo.need(name for p in {*before} & {*after} if before[p] != after[p] and before[p].status in 'MR' and after[p].status in 'MR'
              for f in (before[p], after[p]) for name in (f.old, f.blob))
    return Found(sorted(p for p in {*before, *after} if p not in before or p not in after or not same_file(repo, before[p], after[p])), ref, [])


def differing(ws, clone, seen, head, main=None):
    # a branch of a clone can be moved, so the commit origin names is used where the caller has asked for it
    ref = f'origin at {main[:12]}' if main else main_of(clone)
    if main and not holds(clone, main):
        raise Unread(f'{clone} does not hold {main[:12]}, the main branch as its origin has it now: fetch')
    main, repo = main or words(clone, 'rev-parse', '--verify', ref)[0], copy_of(clone, ws)
    repo.commits(main, seen, head)
    return compared(repo, ref, main, seen, head)


def since(ws, item, seen, head, main=None):
    # a stale clone shows too much, so one that shows no difference settles it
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
                results.append(differing(ws, repo, ids[seen][0], ids[head][0], main))
        except Unread as e:
            why = e if isinstance(e, Altered) else why or e
    if results:
        return min(results, key=lambda r: bool(r.files))
    if other and seen in missing:
        raise NoCommit(f'{seen[:12]} is no commit but a {other}')
    if why:
        raise why
    raise Unread(' and '.join(f'{c[:12]} is in no repository of the team on this machine' for c in (seen, head) if c in missing)
                 or 'no one repository on this machine holds both commits')
