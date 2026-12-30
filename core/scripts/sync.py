#!/usr/bin/env python3
"""Bring this checkout's team branch level with origin without touching anyone's uncommitted work (storage: git).

  sync.py <workspace>             fetch, send local commits, move the branch to origin's
  sync.py <workspace> --continue  after resolving a replay conflict in the folder it printed; refused, before
                                  anything is pushed, while a person's git worktree lock is on that folder
  sync.py <workspace> --abort     drop the replay and every conflict settled in it; the branch is left as it was
  sync.py <workspace> --no-wait   as the default, for a script with a time limit of its own
  sync.py <workspace> --strand    as the default, but a commit that cannot be replayed is skipped and kept on
                                  refs/sync/stranded/<time>; the branch still moves

Exit: 0 level or a dispatched worker, 1 not finished: the text says why, and what was shared before that, 2 a replay is
waiting for a person, 3 another sync is still running.

While another sync runs, this one waits up to 60 seconds for it to end, says so once and then goes on. --strand and
--no-wait do not wait.

A push that is refused while origin did not move is not tried again. Its text is shown once and the replay is removed:
settle it, commit, sync again. When it asks for a yes that names a commit, the text names the commit in this checkout and
the steps that share it from here with a plain git push: each sync gives it a new id, and the yes covers one id.
A replay that holds a conflict someone settled is kept until --continue or --abort. There the yes is for the commit in its
folder, and the text says how --continue shares it.
Commits that land on the branch during a sync are sent by the same call, up to 4 rounds, unless it settled a conflict or
set a commit aside: then it names what it shared and exits 1, and the next sync sends the rest.

Local commits are replayed onto origin's branch in a throwaway worktree and pushed from there, so the checkout
itself is never pulled, stashed or rebased: several sessions share it, and each of those would move or hide another
session's uncommitted files. The checkout moves only by `reset --keep`, which refuses to overwrite a local edit.
"""
import contextlib
import errno
import fcntl
import fnmatch
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import common
import intime
from untrusted import walked

PUSH_ATTEMPTS = 3
ROUNDS = 4
WAIT_SECONDS, GUARD_SECONDS, POLL = 60, 2, .5
# for all that a session start's sync asks of origin: nobody sees it wait, and its lock keeps every other sync out
SESSION_SECONDS = 300
NET_LIMIT = ('-c', 'http.lowSpeedLimit=1', '-c', 'http.lowSpeedTime=40')
REFUSAL_MAX = 4000
ADOPTS = re.compile(r'prepush\.py adopt <workspace> ([0-9a-f]{10})\b')
# the session start's own --abort: it leaves a replay that holds what a person settled
DROP_UNSETTLED = '--drop-unsettled'
EVENT_LOGS = 'telemetry/events/*.jsonl'
LINE_LOGS = ('.jsonl', '.tsv')
NAME = 'trampo-sync'
FILE_MODES = {'000000', '100644', '100755'}
# without it git reads a name such as [a].md as a pattern, which matches other files too
LITERAL = '--literal-pathspecs'
# a commit's message is kept as it is: git's own cleanup drops lines that start with #
AS_IS = ('-c', 'commit.cleanup=verbatim')
# long enough that no line of a file reads as one of these conflict markers
MARK = 97
HUNK = re.compile(rb'(?ms)^<{%d} o\r?\n(.*?)^\|{%d} b\r?\n(.*?)^={%d}\r?\n(.*?)^>{%d} m\r?\n' % ((MARK,) * 4))


class Stop(Exception):
    def __init__(self, code, text, settle=False):
        super().__init__(text)
        self.code = code
        # the replay folder is left as it is, for a person to settle
        self.settle = settle or code == 2


def say(text):
    print(f'sync: {text}', flush=True)


def git(cwd, *args, call=None):
    # a sync only moves text, so no large file is fetched on the way
    return (call or subprocess.run)([*common.GIT, '-C', str(cwd), *args], capture_output=True,
                                    env={**os.environ, 'GIT_LFS_SKIP_SMUDGE': '1', 'GIT_EDITOR': 'true', 'LC_ALL': 'C'})


def run(cwd, *args, binary=False):
    r = git(cwd, *args)
    return r.returncode, r.stdout if binary else r.stdout.decode('utf-8', 'replace')


def raw(cwd, *args):
    r = git(cwd, *args)
    if r.returncode:
        raise Stop(1, f'git {" ".join(args[:3])} failed{said(r, cwd)}')
    return r.stdout


def out(cwd, *args):
    return raw(cwd, *args).decode('utf-8', 'replace').strip()


def fields(cwd, *args):
    # for a call made with -z: without it git quotes and escapes names
    return os.fsdecode(raw(cwd, *args)).split('\0')[:-1]


def shown(text):
    try:
        text.encode(sys.stdout.encoding or 'utf-8')
    except UnicodeEncodeError:
        return ascii(text)
    return text if text.isprintable() else ascii(text)


def said(r, folder):
    import mask
    text = '\n'.join(mask.mask(r.stderr.decode('utf-8', 'replace'), folder).strip().splitlines()[-5:])
    return f': {text[-1500:]}' if text else ''


def has_change(base, ours, mine):
    b, o, m = Counter(base), Counter(ours), Counter(mine)
    order = iter(base)
    return all(l in order for l in mine if l in b) and all(o[l] >= m[l] for l in m - b) and all(o[l] <= m[l] for l in b - m)


def lines_of(data):
    return data.removesuffix(b'\n').split(b'\n') if data else []


def ok(cwd, *args):
    return run(cwd, *args)[0] == 0


def blob(cwd, name):
    code, data = run(cwd, 'cat-file', 'blob', name, binary=True)
    return data if code == 0 else None


def workers_item(folder):
    # the variable or the binding alone may be a person's session
    import run as runs
    item = os.environ.get(runs.WORKER_ENV)
    if not item:
        return None
    here = Path(os.path.realpath(folder))
    for b in common.bindings():
        tree = Path(os.path.realpath(str(b.get('worktree'))))
        if b.get('item') == item and (here in (tree, Path(os.path.realpath(str(b['workspace'])))) or tree in here.parents):
            return item
    return None


# the sync runs git in the C locale, so the lock git sets while it adds a sync's worktree always reads this
ADDING = 'initializing'
# the sync's own lock on its replay worktree until setup is done, so a kill at any step of it leaves a sign
SETTING_UP = 'trampo-sync setup'
LEFTOVER_AGE = 3600
LOCKS = ('index.lock', 'HEAD.lock')


def lock_reason(entry):
    try:
        return (entry / 'locked').read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        return None


def held(entry):
    # any other lock is a person's (git worktree lock)
    return lock_reason(entry) not in (None, ADDING, SETTING_UP)


def vacant(folder):
    try:
        return not os.path.lexists(folder) or folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir())
    except OSError:
        return False


def until(ends):
    def call(argv, timeout=SESSION_SECONDS, env=None, **_):
        seconds = min(timeout, ends - time.monotonic())
        if seconds <= 0:
            raise subprocess.TimeoutExpired(argv, 0)
        with subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as p:
            try:
                out, err = p.communicate(timeout=seconds)
            except BaseException:
                # with the program that holds the connection, which would wait on without git
                intime.end(p.pid)
                raise
        return subprocess.CompletedProcess(argv, p.returncode, out, err)
    return call


class Sync:
    def __init__(self, ws, strand=False, ends=None):
        self.ws = Path(ws).resolve()
        self.strand = strand
        self.call = None if ends is None else until(ends)
        self.common_dir = Path(out(self.ws, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        self.state = self.common_dir / NAME
        self.lock = self.common_dir / f'{NAME}.lock'
        self.list = self.common_dir / f'{NAME}-stranded.txt'
        # the session start hook says both to the person, each once
        self.left, self.failed = (self.common_dir / f'{NAME}-{kind}.txt' for kind in ('left', 'failed'))
        self.w, self.start, self.local, self.stranded = None, '', [], []
        self.set_aside, self.pushed, self.by_hand = [], '', False
        self.carry, self.keep, self.picking = None, None, False
        self.covered, self.mine = {}, {}
        self.todo, self.at, self.moved, self.asked, self.stranding = None, '', None, '', False
        self.made = {}

    # Every session's git shares one lock on origin's ref, so a fetch can lose a race it would win seconds later
    def fetch(self):
        for _ in range(5):
            try:
                if git(self.ws, *NET_LIMIT, 'fetch', '-q', 'origin', **({'call': self.call} if self.call else {})).returncode == 0:
                    return
            except subprocess.TimeoutExpired:
                raise Stop(1, f'fetch from origin ended with the {SESSION_SECONDS} seconds that the sync of a session start has for origin '
                              '(does the network work, and does origin answer?)')
            time.sleep(2)
        raise Stop(1, 'fetch from origin failed 5 times (does the network work, and does origin answer?)')

    @contextlib.contextmanager
    def one_at_a_time(self):
        guard, until = self.lock.with_suffix('.guard'), time.monotonic() + GUARD_SECONDS
        with contextlib.ExitStack() as stack:
            # a file system without locks, or another user's guard, still leaves the lock folder
            with contextlib.suppress(OSError):
                f = stack.enter_context(guard.open('a'))
                while True:
                    with contextlib.suppress(BlockingIOError):
                        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    if time.monotonic() >= until:
                        raise Stop(3, f'another sync is running and holds {guard}; nothing changed')
                    time.sleep(.02)
            yield

    def running(self):
        # the pid that holds the lock; None means that this process has taken it
        with self.one_at_a_time():
            with contextlib.suppress(OSError, ValueError):
                owner = int((self.lock / 'pid').read_text().strip())
                with contextlib.suppress(PermissionError):
                    os.kill(owner, 0)
                return owner
            shutil.rmtree(self.lock, ignore_errors=True)
            try:
                self.lock.mkdir()
            except FileExistsError:
                raise Stop(3, 'another sync took the lock; nothing changed')
            (self.lock / 'pid').write_text(str(os.getpid()))

    def take_lock(self, seconds):
        until, told = time.monotonic() + seconds, False
        while owner := self.running():
            if time.monotonic() >= until:
                raise Stop(3, f'another sync is running (pid {owner}); nothing changed. If no sync runs, remove {self.lock}')
            if not told:
                say(f'waits up to {seconds} seconds for another sync to end (pid {owner})')
                told = True
            time.sleep(POLL)

    def release_lock(self):
        # a lock left here is free once this process ends
        with contextlib.suppress(Stop), self.one_at_a_time():
            shutil.rmtree(self.lock, ignore_errors=True)

    def read_state(self):
        if self.state.is_file():
            pairs = dict(l.split('=', 1) for l in self.state.read_text().splitlines() if '=' in l)
            self.w, self.start = Path(pairs['worktree']) if pairs.get('worktree') else None, pairs.get('head', '')
            self.picking = pairs.get('picking') == 'yes'
            self.todo, self.at = pairs['todo'].split() if 'todo' in pairs else None, pairs.get('at', '')
            self.asked, self.stranding = pairs.get('asked', ''), pairs.get('strand') == 'yes'
            # an older sync did not record it, and what may be a person's is kept
            self.by_hand = pairs.get('by_hand', 'no' if self.stranding else 'yes') == 'yes'

    def save(self):
        new = self.state.with_name(f'{NAME}.new')
        new.write_text(f'worktree={self.w}\nhead={self.start}\npicking=yes\nat={self.at}\ntodo={" ".join(self.todo)}\n'
                       f'asked={self.asked}\nstrand={"yes" if self.strand else "no"}\nby_hand={"yes" if self.by_hand else "no"}\n')
        os.replace(new, self.state)

    def remove_worktree(self):
        if self.w:
            entry = self.entry_of(self.w)
            # a lock on a folder that is gone, or with no head yet, is stale or git's own from an older sync's locale
            if entry and held(entry) and self.w.is_dir() and ok(self.w, 'rev-parse', '-q', '--verify', 'HEAD^{commit}'):
                raise Stop(1, f'{self.w} is locked (git worktree lock): run git worktree unlock {self.w}, then --abort')
            if not vacant(self.w):
                self.check_own()
            if entry:
                (entry / 'locked').unlink(missing_ok=True)
            run(self.ws, 'worktree', 'remove', '--force', str(self.w))
            shutil.rmtree(self.w, ignore_errors=True)
        run(self.ws, 'worktree', 'prune')
        self.state.unlink(missing_ok=True)
        self.w = None

    def entry_of(self, folder):
        want = os.path.realpath(Path(folder) / '.git')
        for entry in (self.common_dir / 'worktrees').glob('*'):
            try:
                if os.path.realpath(entry / (entry / 'gitdir').read_text(encoding='utf-8').strip()) == want:
                    return entry
            except (OSError, ValueError):
                continue
        return None

    def own(self, folder):
        # the name alone proves nothing: the folder and its worktree entry point at each other
        entry = self.entry_of(folder)
        try:
            link = os.fsdecode((folder / '.git').read_bytes()).rstrip('\n')
            return bool(entry) and folder.name.startswith(f'{NAME}.') and not folder.is_symlink() and \
                link.startswith('gitdir: ') and os.path.samefile(folder / link[len('gitdir: '):], entry)
        except (OSError, ValueError):
            return False

    def check_own(self):
        if not self.own(self.w):
            # forgotten, so that no later step of this run touches it either
            w, self.w, ws = self.w, None, shlex.quote(str(self.ws))
            raise Stop(1, f'{w} is not provably the folder this sync made: its .git file is gone or wrong, or something else is '
                          f'there. Nothing was touched. To go on with it: git -C {ws} worktree repair, then sync.py {ws} --continue. '
                          f'To drop it, or if that says this again: rm {shlex.quote(str(self.state))}, then sync.py {ws}: it starts over from the '
                          'branch and leaves that folder as it is')

    def head(self, cwd=None):
        return out(cwd or self.ws, 'rev-parse', 'HEAD')

    def unmerged(self):
        return fields(self.w, 'diff', '--name-only', '-z', '--diff-filter=U')

    def row(self, c):
        return shown(out(self.ws, 'log', '-1', '--format=%h %s', c))

    def stop_on_conflict(self, c):
        lines = [f'conflict replaying local commits onto {self.origin}. The branch is untouched.', f'commit: {self.row(c)}',
                 f'worktree: {self.w}',
                 *[f'  conflicted: {shown(p)}' for p in self.unmerged()],
                 f"resolve there, 'git -C {self.w} add <path>', then: sync.py {self.ws} --continue  (or --abort)"]
        raise Stop(2, '\nsync: '.join(lines))

    def patch(self, c):
        # git's own patch id also ignores spaces
        text = raw(self.ws, 'diff-tree', '-p', '--root', '--binary', '--no-color', '--no-commit-id', '--no-ext-diff', '--no-textconv', c)
        return re.sub(rb'(?m)^(index|@@) .*', b'', text)

    def to_send(self, tip):
        theirs, mine = ([l.split() for l in out(self.ws, 'rev-list', '--reverse', '--topo-order', '--parents', '--cherry-mark', side,
                                                f'{self.origin}...{tip}').splitlines()] for side in ('--left-only', '--right-only'))
        shared, send = [self.patch(c[1:]) for c, *_ in theirs if c[0] == '='], []
        self.moved = self.moved_since({p for _, *ps in mine for p in ps} - {c[1:] for c, *_ in mine})
        for mark, c, parents in ((c[0], c[1:], ps) for c, *ps in mine):
            patch = self.patch(c) if mark == '=' else None
            if patch in shared:
                shared.remove(patch)
                say(f'skipped, already shared: {self.row(c)}')
            elif len(parents) > 1 and not raw(self.ws, 'diff-tree', '--cc', '--no-commit-id', c):
                say(f'skipped, it changes nothing of its own: {self.row(c)}')
            else:
                send.append(c)
        return send

    def is_in(self, commit, tip):
        return ok(self.ws, 'merge-base', '--is-ancestor', commit, tip)

    def moved_since(self, starts):
        code, base = run(self.ws, 'merge-base', '--octopus', self.origin, *starts)
        return None if code else set(fields(self.ws, 'diff', '--name-only', '-z', '--no-renames', base.strip(), self.origin))

    def paths_of(self, c):
        code, names = run(self.ws, 'diff', '--name-only', '-z', '--no-renames', f'{c}~1', c, binary=True)
        return [] if code else os.fsdecode(names).split('\0')[:-1]

    def git_dir(self):
        return Path(out(self.w, 'rev-parse', '--absolute-git-dir'))

    def is_append_only(self, path):
        return any(fnmatch.fnmatchcase(path, pat) for pat in self.append_only)

    # two logs that hold the same lines in another order can merge clean, with a second copy of a line
    def merge_ledgers(self, c, clean):
        changed = False
        for path in self.paths_of(c):
            if not self.is_append_only(path) or clean and self.moved is not None and path not in self.moved:
                continue
            base, mine = blob(self.ws, f'{c}~1:{path}'), blob(self.ws, f'{c}:{path}')
            ours, merged = blob(self.w, f'{self.at}:{path}'), blob(self.w, f':{path}')
            if mine is None or ours is None:
                continue
            old, have, new = lines_of(base), lines_of(ours), lines_of(mine)
            if new[:len(old)] != old:
                continue
            short, missing = Counter(new) - Counter(have), []
            for l in new[len(old):]:
                if short[l] > 0:
                    short[l] -= 1
                    missing.append(l)
            if merged is None and missing and Counter(old) - Counter(have):
                continue
            if merged is not None and Counter(lines_of(merged)) == Counter(have + missing):
                continue
            self.take(path, b''.join(l + b'\n' for l in have + missing) if missing else ours)
            changed = True
            if missing:
                say(f"kept both sides' appended lines, origin's first: {shown(path)}")
        return changed

    def take(self, path, data):
        (self.w / path).write_bytes(data)
        # a file origin renamed is outside the paths checked out here, and git then refuses to add it
        out(self.w, '-c', 'core.sparseCheckout=false', LITERAL, 'add', '--', path)

    # The same change shared once from another worktree has other context, so its replay conflicts on its own lines.
    def drop_shared_hunks(self):
        for path in self.unmerged():
            stages = {e[2]: e for e in (l.split('\t', 1)[0].split() for l in fields(self.w, LITERAL, 'ls-files', '-u', '-z', '--', path))}
            modes = [stages[n][0] if n in stages else None for n in '123']
            if None in modes[1:] or not {*modes} <= {*FILE_MODES, None} or modes[2] not in modes[:2]:
                continue
            ours = raw(self.w, 'cat-file', 'blob', stages['2'][1])
            with tempfile.TemporaryDirectory() as tmp:
                for n in '123':
                    (Path(tmp) / n).write_bytes(raw(self.w, 'cat-file', 'blob', stages[n][1]) if n in stages else b'')
                r = git(tmp, 'merge-file', '-p', '-q', '--diff3', f'--marker-size={MARK}', '-L', 'o', '-L', 'b', '-L', 'm', '2', '1', '3')
            hunks = HUNK.findall(r.stdout)
            if r.returncode != len(hunks) or not all(has_change(*map(lines_of, (b, o, m))) for o, b, m in hunks):
                continue
            merged = HUNK.sub(lambda h: h[1], r.stdout)
            self.take(path, ours if merged == ours + b'\n' else merged)

    def replay(self):
        # each commit in todo ends replayed, named as skipped or stranded; anything else stops the sync before the push
        if not self.at:
            self.check_own()
            out(self.w, 'reset', '-q', '--hard', self.origin)
            self.at = self.head(self.w)
            self.save()
        else:
            self.go_on()
        first, failed = self.at, []
        merges = out(self.ws, 'rev-list', '--no-walk', '--min-parents=2', *self.todo).split() if self.todo else []
        while self.todo:
            c = self.todo[0]
            try:
                self.pick(c, c in merges)
            except Stop as e:
                if not self.w:
                    raise
                if self.strand or not e.settle:
                    self.undo(run)
                    if self.picking_now() or self.head(self.w) != self.at or not self.strand and self.changes():
                        raise
                if not self.strand:
                    self.asked = c
                    self.save()
                    raise
                if e.code == 1:
                    failed.append(e)
                self.stranded.append(c)
            self.settled()
        if failed and len(failed) == len(self.stranded) and self.at == first:
            raise failed[0]
        for e in failed:
            say(f'set aside: {e}')

    def picking_now(self):
        return (self.git_dir() / 'CHERRY_PICK_HEAD').exists()

    def settled(self):
        c, before = self.todo.pop(0), self.at
        self.at = self.head(self.w)
        if self.at != before:
            self.made[self.at] = c
        self.save()
        if self.picking_now():
            self.undo(out)

    def changes(self):
        return fields(self.w, 'status', '--porcelain', '-z', '--no-renames', '--untracked-files=all', '--ignored=matching')

    def undo(self, call):
        self.check_own()
        call(self.w, 'reset', '-q', '--hard', self.at)
        call(self.w, 'clean', '-ffdxq')

    def found(self):
        # only 'half done' may be thrown away
        c = self.todo[0] if self.todo else None
        if c and self.asked != c:
            return 'half done'
        if c and self.unmerged():
            return 'unsettled'
        changes, moved = self.changes(), self.head(self.w) != self.at
        # what is only staged can still become the commit that was asked for, unless that one is made already
        if any(e[1] != ' ' for e in changes) or changes and (moved or not c):
            return 'uncommitted'
        if c and (changes or self.picking_now()):
            return 'added'
        return 'committed' if c and moved else 'dropped'

    def go_on(self):
        found, c = self.found(), self.todo[0] if self.todo else None
        if found == 'half done':
            self.check_own()
            for name in LOCKS:
                (self.git_dir() / name).unlink(missing_ok=True)
            self.undo(out)
        elif found == 'unsettled':
            self.stop_on_conflict(c)
        elif found == 'uncommitted':
            w = shlex.quote(str(self.w))
            raise Stop(1, '\n'.join([f'{self.w} holds work that is in no commit; nothing was pushed or thrown away:',
                                     *(f'  {shown(e[3:])}' for e in self.changes()),
                                     f"for each: 'git -C {w} add -f --sparse <path>' to share it, or keep a copy elsewhere and "
                                     f"undo it there. Then 'git -C {w} commit' what you added, and sync.py {self.ws} --continue"]))
        elif found != 'dropped':
            if found == 'added':
                self.commit(c)
            self.by_hand = True
            self.settled()
        elif not c and self.head(self.w) != self.at:
            self.by_hand, self.at = True, self.head(self.w)
            self.save()

    def pick(self, c, merge):
        r = git(self.w, *AS_IS, 'cherry-pick', '--allow-empty-message', *(['-m', '1'] if merge else []), c)
        clean = r.returncode == 0
        if not clean and not self.picking_now():
            self.stop_on_failure(c, r)
        if not self.merge_ledgers(c, clean) and clean:
            return
        if clean:
            out(self.w, 'reset', '-q', '--soft', self.at)
        self.drop_shared_hunks()
        if self.unmerged():
            self.stop_on_conflict(c)
        # git runs no commit hook that refuses for a clean pick, and runs them for a settled one
        self.commit(c, *(['-n'] if clean else []))

    def commit(self, c, *flags):
        if ok(self.w, 'diff', '--cached', '--quiet'):
            say(f'skipped, replaying it changes nothing: {self.row(c)}')
            return
        r = git(self.w, *AS_IS, 'commit', '-q', '--allow-empty-message', *flags, '-C', c)
        if r.returncode:
            self.stop_on_failure(c, r, settle=True)

    def stop_on_failure(self, c, r, settle=False):
        text = f'git could not replay {self.row(c)}{said(r, self.ws)}'
        if self.strand:
            raise Stop(1, text)
        text += '\nThe branch is untouched. Settle that, then run '
        # a replay this run started holds nothing settled by hand
        if self.local:
            self.remove_worktree()
            raise Stop(1, f'{text}sync.py {self.ws} again')
        locks = ''.join(f'\nlock file: {self.git_dir() / n}' for n in LOCKS if (self.git_dir() / n).exists())
        raise Stop(1, f'{text}sync.py {self.ws} --continue  (or --abort); worktree: {self.w}{locks}', settle)

    def begin(self, todo):
        self.todo, self.at, self.asked, self.stranded, self.made = list(todo), '', '', [], {}
        self.save()
        self.replay()

    def push_worktree(self):
        for attempt in range(1, PUSH_ATTEMPTS + 1):
            head = self.head(self.w)
            argv = ['git', '-C', str(self.w), *NET_LIMIT, 'push', '-q', 'origin', f'HEAD:{self.branch}']
            try:
                r = (self.call or subprocess.run)(argv, capture_output=True)
            except subprocess.TimeoutExpired:
                r = subprocess.CompletedProcess(argv, 1, b'', b'the push, with the checks this machine runs before it, did not end in time')
            if r.returncode == 0:
                return
            text = (r.stderr + r.stdout).decode('utf-8', 'replace').strip()
            try:
                self.fetch()
            except Stop as e:
                then = 'They are still on the branch, and the next sync sends what origin lacks' if self.strand else \
                    f'The replay is kept in {self.w}: run sync.py {self.ws} --continue once origin answers'
                raise Stop(1, f'push failed, and then the {e}, so it is not known whether origin has these commits:\n{text[:REFUSAL_MAX]}\n{then}')
            if self.is_in(head, self.origin):
                return
            if self.is_in(self.origin, head):
                self.stop_on_refusal(f'push rejected, and {self.origin} had not moved', text)
            if attempt == PUSH_ATTEMPTS:
                self.stop_on_refusal(f'push rejected {attempt} times, and {self.origin} moved each time', text)
            say(f'origin moved during the push; replaying again (attempt {attempt + 1})')
            # after --continue the worktree's commits hold what a person settled; the local ones do not
            self.begin(self.to_send(self.start if self.local else self.head(self.w)))

    def own_ids(self, asked):
        # a replay this call did not make from start to end can hold a person's work, which no commit on the branch has
        own = {new[:10]: c for new, c in self.made.items()} if self.local else {}
        return {n: own[n][:10] for n in asked} if all(n in own and self.is_in(own[n], 'HEAD') for n in asked) else {}

    def way_to_share(self, ids):
        ws, script, ledger = shlex.quote(str(self.ws)), Path(__file__).resolve().with_name('prepush.py'), 'telemetry/events/<sid>.jsonl'
        steps = [step for c in ids for step in (f'an approver types in a session: Yes, I approve commit {c}',
                                                f'python3 -B {shlex.quote(str(script))} adopt {ws} {c}')]
        steps += [f"git -C {ws} add {ledger} && git -C {ws} commit -m 'Record the yes' -- {ledger}   (that session's ledger, if it is not committed yet)",
                  f'git -C {ws} fetch origin',
                  f'git -C {ws} merge --no-edit {shlex.quote(self.origin)}   (settle and commit a conflict it names)',
                  f'git -C {ws} push origin {shlex.quote(self.branch)}']
        return ('A yes covers one exact commit, and each sync writes the commits again under new ids, so another sync is refused too. '
                'The ids named here are those in your own copy, as git log shows them. Settle anything else the check names in a commit '
                'there, then share from there:\n' + '\n'.join(f'{n}. {step}' for n, step in enumerate(steps, 1)) +
                '\nWhen adopt says that the commit changes no control file, go on with the next step: the push then names the commit that needs the yes.'
                f'\nIf the last step is refused because the team branch moved again, repeat from step {len(steps) - 2}.'
                '\nA merge of two different changes to one control file needs a yes of its own: the refused push names it.')

    def stop_on_refusal(self, why, text):
        asked, settled = dict.fromkeys(ADOPTS.findall(text)), self.by_hand or self.head(self.w) != self.at
        own = {} if settled else self.own_ids(asked)
        text = re.sub(r'\b[0-9a-f]{10}\b', lambda m: own.get(m[0], m[0]), text)[:REFUSAL_MAX]
        text = f'{why}:\n{text}\nThe commits of this replay were not shared. '
        if settled:
            w = shlex.quote(str(self.w))
            way = ('\nFor a yes that names a commit: once prepush.py adopt is run for the id above, commit the session ledger in your own copy, '
                   'take every commit of that ledger made since this replay began into the folder, oldest first and none twice, with the '
                   'cherry-pick above, then --continue. If the team branch moved meanwhile, the '
                   'replay gives the commit a new id and the next refusal asks for a yes to that one') if asked else ''
            raise Stop(1, f'{text}A conflict someone settled is in it, so it is kept in {self.w}. Settle what is named above in a commit '
                          f"there ('git -C {w} cherry-pick <commit>' takes one from the branch), then: sync.py {self.ws} --continue  "
                          f'(--abort drops the settled conflict too){way}')
        self.remove_worktree()
        if own:
            raise Stop(1, f'{text}They are still on the branch. {self.way_to_share(own.values())}')
        way = ('\nGive no yes to a commit id above: it went with this replay. The next refusal names the commit in your own copy, '
               'with the steps that share it') if asked else ''
        raise Stop(1, f'{text}They are still on the branch. Settle what is named above, commit, then run sync.py {self.ws} again{way}')

    def send(self):
        self.push_worktree()
        head = self.head(self.w)
        # git moved its copy of origin's branch with the push, so a fetch that fails now leaves nothing unknown
        with contextlib.suppress(Stop):
            self.fetch()
        if not self.is_in(head, self.origin):
            raise Stop(1, f'pushed {head} is not on {self.origin}; worktree kept at {self.w}')
        self.pushed, self.set_aside = self.start, self.stranded
        self.remove_worktree()

    def shared_so_far(self):
        if not self.pushed:
            return ''
        but = f', but for {len(self.set_aside)} that could not be replayed and are still on the branch' if self.set_aside else ''
        return f'\nBefore that, this sync shared the commits up to {self.row(self.pushed)}{but}'

    def report_stranded(self):
        if not self.stranded:
            self.list.unlink(missing_ok=True)
            return
        ref = f"refs/sync/stranded/{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        out(self.ws, 'update-ref', ref, self.start)
        rows = [out(self.ws, 'log', '-1', '--format=%H %s', c) for c in self.stranded]
        self.list.write_text(''.join(r + '\n' for r in rows), encoding='utf-8')
        say(f'stranded {len(rows)} local commit(s) that could not be replayed onto {self.origin}; kept on {ref}:')
        for r in rows:
            say(f'  {shown(r)}')
        say(f'inspect: git log --oneline {self.origin}..{ref}')

    def aside(self, kind):
        top = self.common_dir / f'{NAME}-{kind}' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        # two rounds of one sync can fall in one second
        return next(p for p in (top, *(top.with_name(f'{top.name}-{n}') for n in range(2, 100))) if not p.exists())

    # a dirty path that origin also changed blocks `reset --keep`: it goes only when origin holds it or a copy is kept
    def clear_overlaps(self):
        # the files stay aside until the caller runs restore_carried, once the branch moved, or put_back
        changed = set(fields(self.ws, 'diff', '--name-only', '-z', 'HEAD', self.origin))
        entries = fields(self.ws, 'status', '--porcelain', '-z', '--untracked-files=all')
        untracked, tracked, superseded, carried, kept, blockers = [], [], [], [], [], []
        covered, mine = {}, {}
        skip = False
        for entry in entries:
            if skip or len(entry) < 4:
                skip = False
                continue
            status, path = entry[:2], entry[3:]
            skip = status[0] in 'RC'
            if path not in changed:
                continue
            f = self.ws / path
            data = f.read_bytes() if f.is_file() else None
            whole = data, f.stat().st_mode & 0o777 if data is not None else 0
            theirs = blob(self.ws, f'{self.origin}:{path}')
            have = out(self.ws, 'hash-object', '--', path) if data is not None else ''
            want = run(self.ws, 'rev-parse', '-q', '--verify', f'{self.origin}:{path}')[1].strip()
            bucket = untracked if status == '??' else tracked
            if want == have or self.origin_held(path, have) or (theirs is not None and data and (
                    theirs.startswith(data) or (path.endswith(LINE_LOGS) and set(data.split(b'\n')) <= set(theirs.split(b'\n'))))):
                bucket.append(path)
                covered[path] = whole
            elif fnmatch.fnmatchcase(path, EVENT_LOGS) and theirs is not None and data:
                carried.append((path, [l for l in data.split(b'\n') if l and l not in set(theirs.split(b'\n'))]))
                bucket.append(path)
                mine[path] = whole
            elif theirs is not None and data is not None and len(data) > len(theirs) and data.startswith(theirs):
                kept.append(path)
                bucket.append(path)
                mine[path] = whole
            elif self.landed_after_written(path):
                superseded.append(path)
                if status != '??':
                    tracked.append(path)
            else:
                blockers.append(path)
        # refuse before setting anything aside: a refusal skips the reset, so a restored file would stay at the older copy
        if blockers:
            raise Stop(1, ''.join(f'  {shown(p)}\n' for p in blockers) + 'uncommitted edits above differ from '
                       f"{self.origin}'s change to the same path; commit or resolve them first. The branch is untouched.")
        self.covered, self.mine = covered, mine
        if carried:
            self.carry = self.aside('carry')
            for path, lines in carried:
                (self.carry / path).parent.mkdir(parents=True, exist_ok=True)
                (self.carry / path).write_bytes(b''.join(l + b'\n' for l in lines))
        if kept:
            self.keep = self.aside('keep')
            for path in kept:
                (self.keep / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.ws / path, self.keep / path)
        for path in untracked:
            self.drop(path)
        if superseded:
            aside = self.aside('aside')
            say(f'sets aside {len(superseded)} draft(s) origin landed after they were written: {aside}')
            for path in superseded:
                (aside / path).parent.mkdir(parents=True, exist_ok=True)
                self.put_aside(path, aside / path)
        if tracked:
            out(self.ws, LITERAL, 'restore', '--source=HEAD', '--staged', '--worktree', '--', *tracked)

    def drop(self, path):
        *folders, name = Path(path).parts
        with contextlib.suppress(FileNotFoundError):
            top = walked(self.ws, folders)
            try:
                os.unlink(name, dir_fd=top)
            finally:
                os.close(top)

    def put_aside(self, path, to):
        # a rename, so what a session still writes to the draft is kept too
        *folders, name = Path(path).parts
        top = walked(self.ws, folders)
        try:
            os.rename(name, to, src_dir_fd=top)
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
            shutil.copy2(self.ws / path, to, follow_symlinks=False)
            os.unlink(name, dir_fd=top)
        finally:
            os.close(top)

    def origin_held(self, path, have):
        if not have:
            return False
        log = run(self.ws, LITERAL, 'log', '--raw', '--no-abbrev', '--no-renames', '--format=', self.origin, '--', path)[1]
        return any(len(l.split()) > 3 and l.split()[3] == have for l in log.splitlines())

    def landed_after_written(self, path):
        landed = run(self.ws, LITERAL, 'log', '-1', '--format=%ct', self.origin, '--', path)[1].strip()
        f = self.ws / path
        return bool(landed) and f.is_file() and f.stat().st_mtime < int(landed)

    def restore_carried(self):
        for top, verb in ((self.keep, "kept uncommitted appends to origin's copy"), (self.carry, 'kept uncommitted event lines origin lacks')):
            if not top:
                continue
            for f in (p for p in top.rglob('*') if p.is_file()):
                if top is self.keep:
                    self.replace(f.relative_to(top), f.read_bytes(), f.stat().st_mode & 0o777)
                else:
                    self.add_lines(f.relative_to(top), f.read_bytes())
            say(f'{verb}: {top}')
        self.keep = self.carry = None
        self.covered, self.mine = {}, {}

    def put_back(self):
        # by what each file holds now: a file still whole is left alone, and a line another session added stays
        for path, (data, mode) in self.covered.items():
            # origin holds it, so the next sync brings what this cannot write
            with contextlib.suppress(OSError):
                if data is not None and not os.path.lexists(self.ws / path):
                    self.append(path, data, mode)
        # git may have written the file with other line ends than the person's copy has
        lost, plain = [], lambda b: b.replace(b'\r\n', b'\n')
        for path, (data, mode) in self.mine.items():
            try:
                f = self.ws / path
                now = f.read_bytes() if os.path.lexists(f) else b''
                if plain(now).startswith(plain(data)):
                    continue
                if data.startswith(now):
                    self.append(path, data[len(now):], mode)
                elif plain(data).startswith(plain(now)):
                    self.replace(path, data, mode)
                elif fnmatch.fnmatchcase(path, EVENT_LOGS):
                    there = set(plain(now).split(b'\n'))
                    self.add_lines(path, b''.join(l + b'\n' for l in data.split(b'\n') if l and l.removesuffix(b'\r') not in there))
                else:
                    lost.append(f'{shown(path)}: could not be put back, as it changed meanwhile')
            except OSError as e:
                lost.append(f'{shown(path)}: could not be put back ({e.strerror})')
        if lost:
            raise Stop(1, '\n'.join([*lost, *(f'the copy is in {top}' for top in (self.keep, self.carry) if top)]))
        self.keep = self.carry = None
        self.covered, self.mine = {}, {}

    def add_lines(self, path, lines):
        now = (self.ws / path).read_bytes()
        self.append(path, b'\n' * (lines != b'' and now[-1:] not in (b'', b'\n')) + lines)

    def replace(self, path, data, mode):
        path = Path(path)
        tmp = path.with_name(f'.{path.name}.{secrets.token_hex(8)}.tmp')
        top = walked(self.ws, path.parts[:-1], make=True)
        try:
            self.append(tmp, data, mode, new=True)
            os.replace(tmp.name, path.name, src_dir_fd=top, dst_dir_fd=top)
        except FileExistsError:
            raise
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp.name, dir_fd=top)
            raise
        finally:
            os.close(top)

    def append(self, path, data, mode=None, new=False):
        # another session may have put a link there, and what it points at is not this workspace's
        *folders, name = Path(path).parts
        top = walked(self.ws, folders, make=True)
        try:
            flags, made = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, True
            try:
                fd = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=top)
            except FileExistsError:
                if new:
                    raise
                fd, made = os.open(name, flags, dir_fd=top), False
        finally:
            os.close(top)
        with os.fdopen(fd, 'ab') as f:
            os.umask(mask := os.umask(0o077))
            # any other mode than git's own is one that another session set
            if mode is not None and (made or os.fstat(fd).st_mode & 0o777 in (0o666 & ~mask, 0o777 & ~mask)):
                os.fchmod(fd, mode)
            f.write(data)

    # another session can commit here at any point of a sync, and the reset would drop a commit that is not on origin
    def align(self, expected):
        # False: the branch gained commits that are still to be sent, so the caller goes another round
        self.fetch()
        if self.head() == out(self.ws, 'rev-parse', self.origin):
            return True
        if self.head() != expected:
            return False
        try:
            self.clear_overlaps()
            if self.head() != expected:
                self.put_back()
                return False
            out(self.ws, 'reset', '-q', '--keep', self.origin)
            # origin's own files are in place now, so none it deleted may come back
            covered, self.covered = self.covered, {}
            # a commit that landed inside the reset itself is put back
            before = out(self.ws, 'rev-parse', 'ORIG_HEAD')
            if before != expected:
                if self.head() != out(self.ws, 'rev-parse', self.origin) or not ok(self.ws, 'reset', '-q', '--keep', before):
                    raise Stop(1, f'a commit landed during the reset; the branch is at {self.head()[:10]}, the commit is {before}')
                self.covered = covered
                self.put_back()
                return False
            self.restore_carried()
        except (Stop, OSError, KeyboardInterrupt) as e:
            ends = run(self.ws, 'rev-parse', 'HEAD', self.origin)[1].split()
            if ends[:1] == ends[1:]:
                self.covered = {}
            try:
                self.put_back()
            except Stop as lost:
                raise Stop(1, f'{str(e) or "interrupted"}\n{lost}' if str(lost) != str(e) else str(e)) from e
            if isinstance(e, OSError):
                raise Stop(1, str(e)) from e
            raise
        return True

    def abandoned(self, folder):
        # the caller removes the folder on a yes, so any sign of a person's work in it is a no
        if vacant(folder):
            return True
        if self.picking:
            return False
        code, shared = run(folder, 'rev-parse', '--path-format=absolute', '--git-common-dir')
        top = run(folder, 'rev-parse', '--show-toplevel')[1].strip()
        if code or not top or os.path.realpath(shared.strip()) != os.path.realpath(self.common_dir) or \
                os.path.realpath(top) != os.path.realpath(folder):
            return False
        gd = Path(out(folder, 'rev-parse', '--absolute-git-dir'))
        if held(gd) or any((gd / n).exists() for n in ('CHERRY_PICK_HEAD', 'sequencer', 'rebase-merge', 'rebase-apply', 'MERGE_HEAD')):
            return False
        code, head = run(folder, 'rev-parse', '-q', '--verify', 'HEAD^{commit}')
        if code or not ok(self.ws, 'merge-base', '--is-ancestor', head.strip(), self.origin):
            return False
        code, said = run(folder, 'status', '--porcelain', '--untracked-files=all', '--ignored=matching')
        return not code and not said.strip()

    # a sync killed at setup left no record, only its setup lock; an hour later no git of it is still writing there
    def clear_leftovers(self):
        waiting = os.path.realpath(self.w) if self.w else None
        cleared = False
        for entry in sorted((self.common_dir / 'worktrees').glob('*')):
            try:
                folder = Path(os.path.abspath(entry / (entry / 'gitdir').read_text(encoding='utf-8').strip())).parent
                age = time.time() - (entry / 'locked').stat().st_mtime
            except (OSError, ValueError):
                continue
            if not folder.name.startswith(f'{NAME}.') or os.path.realpath(folder) == waiting or \
                    lock_reason(entry) not in (ADDING, SETTING_UP) or age < LEFTOVER_AGE or not (vacant(folder) or self.own(folder)):
                continue
            (entry / 'locked').unlink(missing_ok=True)
            shutil.rmtree(folder, ignore_errors=True)
            cleared = True
            say(f'cleared the worktree of a replay setup that was killed: {folder}')
        if cleared:
            run(self.ws, 'worktree', 'prune')

    def set_up_worktree(self):
        add = ('worktree', 'add', '-q', '--no-checkout', '--detach', '--force', '--lock')
        made = git(self.ws, *add, '--reason', SETTING_UP, str(self.w), self.origin)
        # git before 2.33 refuses --reason on add as a usage error, and its plain --lock reads as a person's
        older = made.returncode == 129
        if older:
            made = git(self.ws, *add, str(self.w), self.origin)
        if made.returncode:
            raise Stop(1, f'git worktree add -q failed{said(made, self.ws)}')
        if older:
            entry = self.entry_of(self.w)
            if entry is None:
                raise Stop(1, f'git made no worktree entry for {self.w}')
            fd = os.open(entry / 'locked', os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(SETTING_UP + '\n')
        # a full checkout per sync fills the disk on a large workspace: only the paths the local commits touch are needed
        paths = {p for c in self.local for p in self.paths_of(c)}
        # a pattern cannot hold a line break, and ? stands for any one byte
        patterns = sorted('/' + re.sub(r'[\\*?\[\s]', '?', p, flags=re.ASCII) for p in paths)
        subprocess.run(['git', '-C', str(self.w), 'sparse-checkout', 'set', '--no-cone', '--stdin'],
                       input=os.fsencode('\n'.join(patterns) + '\n'), capture_output=True)
        out(self.w, 'checkout', '-q')

    def start_replay(self):
        self.clear_leftovers()
        if self.strand and self.w and not vacant(self.w) and not self.own(self.w):
            with self.left.open('a', encoding='utf-8', errors='replace') as f:
                f.write(f'Trampo sync: {self.w} is not provably the folder a waiting sync made: the workspace was moved, or files there '
                        'were deleted. It is left as it is, and the local commits are replayed again in a new folder. A conflict '
                        'settled by hand in the old folder is not in that replay: tell the person to copy what they need from it.\n')
            self.state.unlink()
            self.w = None
        if self.w and self.abandoned(self.w):
            gone = self.w
            self.remove_worktree()
            say(f'cleared the record of a replay that never started: {gone}')
        if self.w:
            settled = ', which drops the conflict someone settled in it too' if self.todo is not None and self.by_hand else ''
            raise Stop(2, f'a replay is already waiting in {self.w}\nsync: run --continue or --abort{settled}')
        self.fetch()
        if not ok(self.ws, 'rev-parse', '-q', '--verify', self.origin):
            raise Stop(1, f"the team's copy has no {self.branch} yet: the first share of a new workspace is made by setup "
                          '(setup.py <workspace> share), which needs no command from a person')
        self.replay_local()

    def replay_local(self):
        self.start, self.by_hand = self.head(), False
        self.local = self.to_send(self.start)
        if not self.local:
            return
        self.w = Path(tempfile.mkdtemp(prefix=f'{NAME}.'))
        try:
            self.set_up_worktree()
        except BaseException:
            self.remove_worktree()
            raise
        self.state.write_text(f'worktree={self.w}\nhead={self.start}\nby_hand=no\n')
        out(self.ws, 'worktree', 'unlock', str(self.w))
        say(f'replaying {len(self.local)} local commit(s) onto {self.origin}')
        # past this line a person may settle a pick by hand, even back to the team's copy, so the record is never cleared
        self.begin(self.local)

    def holds_settled(self):
        if self.todo is None or vacant(self.w) or not self.own(self.w):
            return False
        return self.by_hand or self.found() in ('added', 'committed', 'uncommitted')

    def go(self, mode):
        if out(self.ws, 'rev-parse', '--path-format=absolute', '--git-dir') != str(self.common_dir):
            raise Stop(1, 'this is a linked worktree: the sync serves the main checkout')
        self.take_lock(WAIT_SECONDS if mode in ('', '--continue', '--abort') else 0)
        try:
            common.keep_branch(self.ws) if common.kept_branch(common.git_store(self.ws))[1] else common.ask_origin(self.ws, run=self.call)
            if common.team_branch(self.ws) is None:
                raise Stop(1, common.branch_note(self.ws))
            self.branch, self.origin = common.branch_of(self.ws), common.team_ref(self.ws)
            self.append_only = [EVENT_LOGS, *common.listed(common.config(self.ws), 'append_only')]
            if run(self.ws, 'symbolic-ref', '--short', '-q', 'HEAD')[1].strip() != self.branch:
                note = common.branch_note(self.ws)
                raise Stop(1, f'checkout is not on {self.branch}' + (f': {note}' if note else ''))
            self.read_state()
            if mode in ('--abort', DROP_UNSETTLED):
                if not self.w:
                    raise Stop(1, 'no sync in progress')
                if mode == DROP_UNSETTLED and self.holds_settled():
                    say(f'left as it is, because someone settled a conflict in it: {self.w}')
                    return
                self.remove_worktree()
                if self.failed.is_file():
                    with self.failed.open('a', encoding='utf-8') as f:
                        f.write('That replay is dropped since, with any conflict settled in it: the next sync starts over.\n')
                say(f'replay dropped; the branch is left at {self.head()[:10]}')
                return
            if mode == '--continue':
                if not self.w:
                    raise Stop(1, 'no sync in progress')
                if vacant(self.w):
                    raise Stop(1, f'{self.w} is gone or empty: run sync.py {self.ws}, which starts over from the branch')
                self.check_own()
                # the replay's worktree is removed once it is pushed, and a person's lock stops that removal
                entry = self.entry_of(self.w)
                if entry and held(entry):
                    raise Stop(1, f'{self.w} is locked (git worktree lock): run git worktree unlock {self.w}, then --continue; '
                                  'nothing was pushed')
                if self.todo is None:
                    raise Stop(1, f'an older sync started the replay in {self.w} and did not record which commits are left; '
                                  'nothing was pushed: run --abort, which also discards what you settled there, then sync again')
                if self.stranding:
                    # what a killed --strand run set aside is on no record, and nobody settled anything in it
                    self.local = self.to_send(self.start)
                    self.begin(self.local)
                else:
                    self.replay()
            else:
                self.start_replay()
            for turn in range(ROUNDS):
                if turn:
                    self.replay_local()
                if self.w:
                    self.send()
                if self.strand:
                    self.report_stranded()
                if self.align(self.start):
                    break
                # another round compares every local commit with origin again, and one that conflicted can conflict anew
                if self.by_hand or self.set_aside:
                    raise Stop(1, f'the branch gained commits during the sync; run sync.py {self.ws} again to send them. It can ask about '
                                  'the same conflict once more')
            else:
                raise Stop(1, f'the branch gained commits in each of {ROUNDS} rounds; run sync.py {self.ws} again to send the last ones')
            self.failed.unlink(missing_ok=True)
            say(f"{self.branch} = {self.origin} = {self.row('HEAD')}")
        except Stop as e:
            e = Stop(e.code, f'{e}{self.shared_so_far()}', e.settle)
            if self.strand:
                with contextlib.suppress(OSError):
                    self.failed.write_text(f'Trampo sync: the last unattended sync did not finish, so local commits may not be '
                                           f'shared; tell the person. It said: {e}\n', encoding='utf-8', errors='replace')
            # nobody is there to continue a --strand run, and a replay left behind would make the next run report a conflict
            if self.strand and e.code != 2 and self.w:
                self.remove_worktree()
            elif self.w and self.todo and self.asked != self.todo[0]:
                raise Stop(e.code, f'{e}\nkeep nothing of yours in {self.w}: a sync stopped half-way there, and --continue does it again')
            raise e
        finally:
            self.release_lock()


def main(argv=None, ends=None):
    argv = sys.argv[1:] if argv is None else argv
    mode = argv[1] if len(argv) > 1 else ''
    if mode == '--session':
        # the session start step: nobody is there to continue a replay, so what a stranding run cannot settle is dropped
        print(f"== {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}", flush=True)
        ends = time.monotonic() + SESSION_SECONDS
        code = main([argv[0], '--strand'], ends)
        if code == 2:
            main([argv[0], DROP_UNSETTLED], ends)
        print(f'exit={code}', flush=True)
        return code
    if not argv or argv[0].startswith('-') or mode not in ('', '--continue', '--abort', '--strand', '--no-wait', DROP_UNSETTLED):
        print(__doc__)
        return 1
    item = workers_item(argv[0])
    if item:
        say(f'you are the dispatched worker on {item}: your commits are kept in your worktree and the controller shares them')
        return 0
    if not (Path(argv[0]) / 'workspace.yaml').is_file():
        print(f'sync: {argv[0]} is not a workspace (no workspace.yaml there): give the workspace folder')
        return 1
    if common.storage_of(argv[0]) != 'git':
        print('sync: this workspace is not on storage: git; a shared folder is synced by its own client')
        return 1
    try:
        Sync(argv[0], strand=mode == '--strand', ends=ends).go(mode)
    except Stop as e:
        print(f'sync: {e}', file=sys.stderr if e.code == 1 else sys.stdout, flush=True)
        return e.code
    return 0


if __name__ == '__main__':
    sys.exit(main())
