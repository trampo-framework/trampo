#!/usr/bin/env python3
"""git's pre-push hook for a workspace on storage: git: the one check that refuses when it cannot tell.

  prepush.py install <workspace>      put the hook in place (a hook already there is kept and run after this one)
  prepush.py run <workspace> <remote> what the installed hook calls, with git's ref lines on stdin
  prepush.py adopt <workspace> <commit>
                                      run in a session by an approver's word: says whether their yes for a control-file
                                      commit made outside any session is on record. The gate hook writes the record when
                                      it reads their typed yes naming the commit; this command writes nothing

It reads the team branch only. A commit that changes a control file carries `Approved-by: <approver> <reference>`,
and the approver is one the team's copy named before this push. A memory entry that claims live state carries its
date and re-check line. A person who must push past it uses git's own switch; the assistant's sessions are stopped
from that by the gate hook, and docs/decisions.md says what stands behind both.
"""
import ast
import functools
import itertools
import operator
import os
import re
import json
import shlex
import stat
import string
import subprocess
import sys
import unicodedata
from pathlib import Path

import approval
import common
import doctor
from records_check import REFUSED, SHARED as records_check_path
from untrusted import shown

HERE = Path(__file__).resolve().parent
ZERO = re.compile(r'0{40,64}')
SHA = re.compile(r'[0-9a-f]{40,64}')
TRAILER = approval.TRAILER
MARK = 'trampo pre-push'
# isolated, so nothing on the pusher's Python path runs; that drops PYTHONUTF8 too, so UTF-8 is asked for
SHEBANG = f'#!{sys.executable} -IBXutf8'
# The runtime's transcript folder, written into the installed hook. The process that runs the hook never chooses it:
# its environment is the pushing session's to set.
TRANSCRIPTS = None


# what git hands its hooks about the place a push was run from: a path given to git is read from there
PLACES = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_IMPLICIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_PREFIX')


class CannotTell(Exception):
    pass


def own_env(ws):
    """The environment for a git call on the workspace's repository from its top, wherever and however the push was run."""
    env = {k: v for k, v in os.environ.items() if k not in PLACES and not k.endswith('_PATHSPECS')}
    dot = Path(os.path.abspath(ws)) / '.git'
    if dot.exists():
        env.update(GIT_DIR=str(dot), GIT_WORK_TREE=str(dot.parent))
    return {**env, 'GIT_GRAFT_FILE': os.devnull}


def call(ws, *args, **how):
    """One git call whose answer rests on the objects alone: no replace ref, graft, commit graph or pathspec setting counts."""
    # a name handed to git stays as it is: on some machines git joins a letter and its accent first
    return subprocess.run([*common.GIT, '-c', 'core.commitGraph=false', '-c', 'core.precomposeUnicode=false', '-C', str(ws), *args],
                          capture_output=True, timeout=60, env=own_env(ws), **how)


def git(ws, *args):
    r = call(ws, *args)
    if r.returncode != 0:
        raise CannotTell(f'git {" ".join(args[:2])} failed: {os.fsdecode(r.stderr).strip()[:200]}')
    return r.stdout.decode('utf-8', 'surrogateescape')


def message_text(raw):
    """A commit message as text, the same on every machine: the commit's own encoding header and git's settings are not read."""
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        text = raw.decode('latin-1')
    return text.replace('\r\n', '\n').replace('\r', '\n')


def messages(ws, *span):
    """{commit: its whole message} for the commits `git rev-list` gives for this span, oldest first."""
    commits = git(ws, 'rev-list', '--reverse', '--topo-order', *span).split()
    held, out, at = call(ws, 'cat-file', '--batch', input='\n'.join(commits).encode()).stdout, {}, 0
    for commit in commits:
        body = held.find(b'\n', at) + 1
        head = held[at:body].split()
        if len(head) != 3 or not head[2].isdigit():
            raise CannotTell(f'commit {commit[:10]} could not be read')
        at = body + int(head[2]) + 1
        out[commit] = message_text(held[body:at - 1].partition(b'\n\n')[2])
    return out


def at(ws, commit, rel):
    """The file as that commit holds it, or '' when it does not hold it."""
    r = call(ws, 'show', f'{commit}:{rel}', encoding='utf-8')
    return r.stdout if r.returncode == 0 else ''


def records_check(ws, old, new):
    """The refusals of the records check, run from the copy the team branch holds as it stood before this push: a fix to
    the check reaches a checkout it is refusing, and a push cannot swap the check it is judged by. A team branch that holds
    none yet is judged by the copy that ships with the core."""
    source = at(ws, old, records_check_path) or (Path(__file__).resolve().parent / 'records_check.py').read_text(encoding='utf-8')
    r = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', '-', str(ws), old, new], input=source, capture_output=True,
                       encoding='utf-8', timeout=120, env=own_env(ws))
    if r.returncode not in (0, REFUSED):
        raise CannotTell(f'the records check could not run: {(r.stderr or r.stdout).strip()[-200:]}')
    return r.stdout.splitlines() if r.returncode else []


def records(ws, tip):
    """The approve lines in the pushed ledger, by id. Only the gate hook writes one, and each ties to a typed message."""
    found = {}
    for name in filter(None, git(ws, 'ls-tree', '-r', '-z', '--name-only', tip, '--', 'telemetry/events').split('\0')):
        for line in git(ws, 'cat-file', 'blob', f'{tip}:{name}').splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get('ev') == 'approve' and e.get('event_id'):
                found[str(e['event_id'])] = e
    return found


def unproven(ws, ref, e, approvers, standing):
    """Why this record cannot be tied to a person's yes, or None. A typed record the team's copy already holds passed
    here once, on the machine that had its transcript. Any other typed one is read in the folder the hook was
    installed with."""
    if e.get('via') != 'typed':
        return approval.proof_problem(ws, e, approvers)
    if ref in standing:
        return approval.proof_problem(ws, e, approvers, strict=False, transcripts=os.devnull)
    if not TRANSCRIPTS:
        raise CannotTell('this hook names no transcript folder, so a typed yes cannot be read: open a session in the '
                         'workspace, or a person runs prepush.py install <workspace>')
    return approval.proof_problem(ws, e, approvers, transcripts=TRANSCRIPTS)


def cited(texts, ledger):
    """The ids an Approved-by line of these messages holds in any shape, so nothing `signed` ever took is left unspent."""
    lines = '\n'.join(line for text in texts for line in TRAILER.findall(text))
    return {ref for ref in ledger if ref in lines}


def used(texts, ledger):
    """The ids these messages cite and the yes behind each, so a copy under another id is spent with it."""
    refs = cited(texts, ledger)
    return refs | {approval.yes_of(ledger[ref]) for ref in refs}


def not_covered(ws, message, path, approvers, ledger, standing, spent, landed=False):
    """Why this commit message does not carry a recorded yes for a change to this control path, or None. Each
    "Approved-by: <approver> <reference>" line names an approver of the team's copy and the id of the approve line the
    gate hook wrote when that approver typed their yes: a name and a reference a session typed itself are not enough.
    A yes stands for one commit: one another commit already cites is spent, and so is a copy of its record."""
    label = control_label(path)
    if not label:
        return ('no yes names what stands in place of a folder: an approver types "Yes, I approve commit <commit>" and '
                'prepush.py adopt <workspace> <commit> is run')
    lines = TRAILER.findall(message)
    if not lines:
        return 'carries no "Approved-by: <approver> <reference>" line'
    why = None
    for line in lines:
        named, ref = approval.signed(line, approvers, landed) or (None, '')
        if not named:
            why = (f'its line "Approved-by: {shown(line, 60)}" is not an approver of the team\'s copy ({", ".join(approvers) or "nobody yet"}), '
                   'a space and the id of the approve line, with nothing after it (event.py approvals lists the ids)')
        elif ref not in ledger:
            why = (f'there is no approve record {shown(ref, 40)} in the pushed ledger (commit the session ledger '
                   'telemetry/events/<sid>.jsonl that holds it)')
        elif ref in spent or approval.yes_of(ledger[ref]) in spent:
            why = (f'the yes in approve record {ref[:10]} already stood for another commit: one yes covers one commit. Either the approver '
                   'types "Yes, I approve commit <commit>" and prepush.py adopt <workspace> <commit> is run, or they type a new yes '
                   f'for {label}, the edit is made again under it and the commit is amended to cite that record')
        else:
            e = ledger[ref]
            if not same_name(e.get('by'), named):
                why = f"approve record {ref[:10]} is {shown(e.get('by'), 40)}'s, not {named}'s"
            elif e.get('gate') != 'control file':
                why = f"approve record {ref[:10]} is for {shown(e.get('gate'), 40)}, not for a control file"
            elif e.get('key') != label:
                why = f"approve record {ref[:10]} is for {shown(e.get('key'), 40)}, not {label}"
            else:
                why = unproven(ws, ref, e, approvers, standing)
                if why is None:
                    return None
    return why


ADOPTED = 'control commit'


def adopted(ws, commit, approvers, ledger, standing):
    """Whether an approver's typed yes naming this exact commit is on record: the way a control-file commit made by
    hand, outside any session, is approved without rewriting it."""
    for ref, e in ledger.items():
        key = str(e.get('key') or '').lower()
        if e.get('gate') == ADOPTED and e.get('commit') == commit and len(key) >= 7 and commit.startswith(key) \
                and e.get('via') == 'typed' and any(same_name(e.get('by'), a) for a in approvers) \
                and unproven(ws, ref, e, approvers, standing) is None:
            return True
    return False


def same_name(a, b):
    return common.same(a or '', b or '')


# the letters git itself lists in either case: a name with any other look-alike letter keeps a history of its own
PLAIN = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def one_file(path):
    return path.translate(PLAIN)


def control_label(path):
    """The name a yes carries for a changed path: '' in place of a folder no yes names, None when ordinary."""
    here = path.casefold() + '/'
    if here[:-1] in approval.CONTROL_DIRS:
        return here
    held = (*approval.CONTROL_FILES, *(f'{folder}/' for folder in (*approval.CONTROL_DIRS, *approval.SKILL_DIRS)))
    return '' if any(name.casefold().startswith(here) for name in held) else approval.control_label(path)


def control_paths(paths):
    return {path for path in paths if control_label(path) is not None}


LISTED = ('-r', '-z', '--no-renames', '--no-relative', '--ignore-submodules=none')


def changed(ws, old, new):
    """Every path whose text, mode or kind differs between two commits or trees, a rename under both names."""
    names = git(ws, 'diff-tree', '--name-only', *LISTED, old, new)
    return set(names.split('\0')) - {''}


def empty_tree(ws):
    return git(ws, 'hash-object', '-t', 'tree', os.devnull).strip()


def parents_of(ws, commit):
    """The parents git itself reads: the lines right after the tree, never one an author's name spells."""
    lines = git(ws, 'cat-file', 'commit', commit).split('\n')[1:]
    return [line[len('parent '):] for line in itertools.takewhile(lambda line: line.startswith('parent '), lines)]


class Versions:
    """The history the merges of a push are judged by: every commit up to `tip`, and each control file read in it."""

    def __init__(self, ws, tip, team=None, landed=False, said=lambda commit, path: False):
        self.ws, self.tip, self.team, self.landed, self.said = ws, tip, team, landed, said
        self.commits, self.files, self.steps, self.empty, self.pushed = {}, {}, {}, '', []

    def load(self):
        """Every commit with its tree and parents, parents first and the team's own history before the rest."""
        self.empty = empty_tree(self.ws)
        for span in ([self.team], [self.tip, f'^{self.team}']) if self.team else ([self.tip],):
            for line in git(self.ws, 'rev-list', '--topo-order', '--reverse', '--encoding=UTF-8', '--format=%H %T %P', *span, '--').splitlines():
                if not line.startswith('commit '):
                    commit, tree, *parents = line.split()
                    self.commits[commit] = tree, parents
                    if span[0] == self.tip:
                        self.pushed.append(commit)

    def before(self, parents):
        return self.commits[parents[0]][0] if parents else self.empty

    def read(self, paths):
        """{path: its FileHistory, one for all its spellings}. One reading of git lists every control file."""
        new = sorted({one_file(path) for path in paths} - self.files.keys())
        if new and not self.commits:
            self.load()
            self.steps = self.listed([*approval.CONTROL_FILES, *approval.CONTROL_DIRS, *approval.SKILL_DIRS])
        rest = [name for name in new if name not in self.steps]
        if rest:
            self.steps.update({**dict.fromkeys(rest, {}), **self.listed(rest)})
        self.files.update({name: FileHistory(self, name, self.steps[name]) for name in new})
        return {path: self.files[one_file(path)] for path in paths}

    def listed(self, names):
        """{file: {(tree before, tree after): {spelling: mode and object after}}} at and under these names, each commit against its first parent."""
        pairs = {(self.before(parents), tree) for tree, parents in self.commits.values()}
        asked, pair = {f'{old} {new}': (old, new) for old, new in pairs if old != new}, None
        r = call(self.ws, 'diff-tree', '--stdin', '--raw', '--no-abbrev', *LISTED, '--', *(f':(icase,literal){name}' for name in names),
                 input=''.join(f'{line}\n' for line in asked).encode())
        if r.returncode:
            raise CannotTell(f'git diff-tree failed: {os.fsdecode(r.stderr).strip()[:200]}')
        out, parts = {}, iter(r.stdout.decode('utf-8', 'surrogateescape').split('\0'))
        for part in parts:
            while part.partition('\n')[0] in asked:
                head, _, part = part.partition('\n')
                pair = asked[head]
            if part:
                _, mode, _, blob, _ = part.split()
                path = next(parts)
                out.setdefault(one_file(path), {}).setdefault(pair, {})[path] = None if mode == '000000' else (mode, blob)
        return out

    @functools.lru_cache(maxsize=None)
    def bases(self, a, b):
        r = call(self.ws, 'merge-base', '--all', a, b)
        if r.returncode > 1:
            raise CannotTell(f'git merge-base failed: {os.fsdecode(r.stderr).strip()[:200]}')
        return r.stdout.decode().split()

    def parents(self, commit):
        return self.commits[commit][1] if commit in self.commits else parents_of(self.ws, commit)

    def holds_team(self):
        return self.bases(self.team, self.tip) == [self.team]

    def overtook(self, commit, path):
        return one_file(path) in self.files and commit in self.files[one_file(path)].overtaken

    def asked(self, commit, paths):
        return {path for path, file in self.read(paths).items() if commit in file.asks}


class FileHistory:
    """One control file: its text at each commit under every spelling, the commits that wrote that text, and the merges that need a yes for it."""

    def __init__(self, history, path, steps, named=()):
        self.history, self.path, self.steps, self.named, self.asks, self.overtaken = history, path, steps, named, set(), set()
        self.text, self.wrote, self.held, self.bits = {}, {}, {}, {}
        for commit, (tree, parents) in history.commits.items():
            held, step = self.text[parents[0]] if parents else {}, steps.get((history.before(parents), tree))
            self.text[commit] = {name: now for name, now in {**held, **step}.items() if now} if step else held
        for commit, (_, parents) in history.commits.items():
            self.held[commit] = functools.reduce(operator.or_, (self.held[p] for p in parents), 0)
            kept = [p for p in parents if self.text[p] == self.text[commit]]
            left = [p for p in parents if p not in kept]
            by = set().union(*(self.wrote[p] for p in kept))
            by = {one for one in by if not any(one != other and self.holds(other, [one]) for other in by)}
            decides, asks = self.ruling(commit, by, kept, left) if kept else (bool(left or self.text[commit]), False)
            if asks:
                self.asks.add(commit)
                if any(self.gives_way(by, p) for p in left):
                    self.overtaken.add(commit)
            if decides:
                by, self.bits[commit] = {commit}, 1 << len(self.bits)
                self.held[commit] |= self.bits[commit]
            self.wrote[commit] = by

    def holds(self, commit, writers):
        """Whether the commit has all these writers of a text in its history."""
        return all(self.held[commit] & self.bits[one] for one in writers)

    def after(self, by, older):
        return any(self.holds(one, older) for one in by)

    def ruling(self, commit, by, kept, left):
        """(whether a merge that keeps a parent's text is a decision of its own, whether it needs a yes)."""
        if all(self.after(by, self.wrote[p]) for p in left):
            return False, False
        if self.history.landed:
            undone = any(self.holds(p, by) for p in left)
            return undone, undone
        if not self.history.team or self.said(commit):
            return True, True
        if all(self.free(by, kept, p) for p in left):
            return False, False
        return True, self.text[commit] != self.text[self.history.team]

    def free(self, by, kept, p):
        """Whether the kept text may replace the one of parent `p` unasked: a later one, the team's, or git's own answer."""
        team = self.history.team
        if self.after(by, self.wrote[p]):
            return True
        if self.gives_way(by, p):
            return False
        teams = [one for one in by if team not in self.held or self.holds(team, [one])]
        return any(not self.holds(p, [one]) for one in teams) or any(self.unchanged(p, other) for other in kept)

    def gives_way(self, by, p):
        """Whether parent `p` reads as the team does now, by a change the writers `by` did not have in their history."""
        team = self.history.team
        now = self.wrote.get(team)
        return bool(team) and self.text[p] == self.text[team] and (now is None or self.holds(p, now) and not self.after(by, now))

    def unchanged(self, p, other):
        """Whether `p` reads as it did where the two split, which is when git takes the other side."""
        bases = self.history.bases(p, other)
        return bool(bases) and all(self.text[base] == self.text[p] for base in bases)

    def said(self, commit):
        return commit in self.named or self.history.said(commit, self.path)

    def follows(self, commit=None):
        """Whether the text at this commit, or at the pushed one, was written after the team's last change to the file, by a commit of the push."""
        team = self.history.team
        return self.after([one for one in self.wrote[commit or self.history.tip] if not self.holds(team, [one])], self.wrote[team])

    def waiting(self):
        """The merges of the push that stand in the way of the pushed text, oldest first."""
        now, fine = self.wrote[self.history.team], self.follows()
        return [one for one in self.history.pushed if len(self.history.commits[one][1]) > 1 and (
            one in self.asks and not self.said(one)
            or not fine and self.holds(one, now) and not now <= self.wrote[one] and not self.follows(one))]

    def with_yes(self, named):
        return FileHistory(self.history, self.path, self.steps, named)

    def to_approve(self):
        """Merges whose yes by name lets the pushed text stand, oldest first: few, though not always the fewest."""
        named, left = [], self.waiting()
        while left:
            named.append(left[0])
            left = [one for one in self.with_yes(named).waiting() if one not in named]
        for one in named[:-1]:
            fewer = [other for other in named if other != one]
            named = named if self.with_yes(fewer).waiting() else fewer
        return named


def control_changes(ws, commit, versions=None):
    """Control paths the commit answers for, a merge by the rule `Versions` holds."""
    parents = parents_of(ws, commit)
    if len(parents) < 2:
        return sorted(control_paths(changed(ws, *(parents or [empty_tree(ws)]), commit)))
    differs = [control_paths(changed(ws, p, commit)) for p in parents]
    every, shared = set.union(*differs), set.intersection(*({one_file(path) for path in paths} for paths in differs))
    own = {path for path in every if one_file(path) in shared}
    return sorted(own | (versions or Versions(ws, commit)).asked(commit, every - own))


def judged(ws, old, new, texts, known):
    """The history a push is judged by, with the yeses its messages and its ledger hold."""
    def said(commit, path):
        """Whether the commit names a yes for this file, or a record approves it by its own name."""
        refs = cited([texts[commit]], known)
        return any(known[ref].get('key') == control_label(path) for ref in refs) or any(
            e.get('gate') == ADOPTED and e.get('commit') == commit for e in known.values())

    return Versions(ws, new, team=old, said=said)


def needs_yes(ws, commit):
    """Whether the push check asks a yes for this commit, alone or against the team branch as last fetched."""
    if control_changes(ws, commit):
        return True
    team, parents = call(ws, 'rev-parse', '--verify', '--quiet', f'{common.team_ref(ws)}^{{commit}}').stdout.decode().strip(), parents_of(ws, commit)
    if not team or len(parents) < 2 or call(ws, 'merge-base', '--is-ancestor', commit, team).returncode == 0:
        return False
    versions = judged(ws, team, commit, messages(ws, commit, team), {**records(ws, team), **records(ws, 'HEAD')})
    files = versions.read(set().union(*(control_paths(changed(ws, p, commit)) for p in parents)))
    return bool(control_changes(ws, commit, versions)) or any(commit in file.to_approve() for file in files.values() if not file.follows())


def way_out(versions, path, commit=None, why=''):
    """The refusal of a file, in one commit (`why` empty when the team overtook it) or in the whole push, with what a person does next."""
    name = shown(path, 80)
    merges = [commit] if commit else versions.files[one_file(path)].to_approve() if versions.holds_team() else []
    if not merges:
        return f"this push leaves {name}, a control file, without the team's own change to it: merge the team branch into this one, then push again"
    kind = 'merge commit' if len(versions.parents(merges[0])) > 1 else 'commit'
    yes = ', and "'.join(f'Yes, I approve commit {one[:10]}" in a session and prepush.py adopt <workspace> {one[:10]} is run' for one in merges)
    said = f'{kind} {commit[:10]} changes {name}, a control file, and ' if commit else (
        f"this push leaves {name}, a control file, without the team's own change to it. "
        f'The version came in with {kind} '
        f'{" and ".join(one[:10] for one in merges)}, and ')
    if why:
        why = why.replace('<commit>', commit[:10])
        return said + why + ('' if 'prepush.py adopt' in why else f'. To keep this {kind.split()[0]} as it is, an approver types "{yes}')
    return (f'{said}the team changed {name} after the yes for the version this merge keeps, or where its branch had not seen it. To let '
            f'this version stand, an approver types "{yes}. {"That yes covers this one commit" if len(merges) == 1 else "Each yes covers one commit"}: '
            'commit the session ledger that holds it and push again')


def problems(ws, old, new):
    """Why the commits old..new must not reach the team branch, as a list of lines."""
    cfg = common.parse_yaml(at(ws, old, 'workspace.yaml'))
    mode = (cfg.get('hooks') or {}).get('prepush') if isinstance(cfg.get('hooks'), dict) else None
    if mode == 'off':
        return []
    approvers, out = common.listed(cfg, 'approvers'), []
    ledger, before, covered, refused = records(ws, new), records(ws, old), set(), set()
    # A record the team's copy already holds, unchanged, passed this check on the machine that had its transcript.
    # Every other typed one is read against its transcript here, cited or not: a record pushed first and cited later
    # would otherwise reach the team's copy unread. A bridge record needs no transcript and is read when cited.
    standing = {ref for ref, e in ledger.items() if before.get(ref) == e}
    for ref, e in ledger.items():
        if ref not in standing and e.get('gate') in ('control file', ADOPTED) and e.get('via') == 'typed':
            why = unproven(ws, ref, e, approvers, standing)
            if why:
                then = ('It is pushed from the machine where the yes was typed' if approval.ELSEWHERE in why else
                        'A person takes its line out of the ledger, and the approver types the yes again')
                out.append(f'approve record {ref[:10]} is new to the team\'s copy and {why}. {then}')
    if git(ws, 'rev-parse', '--is-shallow-repository').strip() != 'false':
        out.append('this clone holds only part of the history, and which yes was already used is read from all of it: run '
                   'git fetch --unshallow origin, then push again')
    new, shared, pushed = git(ws, 'rev-parse', '--verify', f'{new}^{{commit}}').strip(), messages(ws, old), messages(ws, f'{old}..{new}')
    spent, known = used(shared.values(), {**ledger, **before}), {**before, **ledger}
    versions = judged(ws, old, new, {**shared, **pushed}, known)
    out += [f'this push removes or changes approve record {ref[:10]}, which a commit on the team branch cites: a used yes stays '
            'in the ledger as it was, so put its line back' for ref, e in before.items() if ref in spent and ledger.get(ref) != e]
    for commit, message in pushed.items():
        for path in control_changes(ws, commit, versions):
            why = not_covered(ws, message, path, approvers, ledger, standing, spent)
            if why and adopted(ws, commit, approvers, ledger, standing):
                why = None
            if why:
                overtaken = versions.overtook(commit, path) and not TRAILER.search(message)
                refused.add(path)
                out.append(way_out(versions, path, commit, '' if overtaken else why))
            else:
                covered.add(path)
        spent |= used([message], ledger)
    differs = changed(ws, old, new)
    left = sorted(control_paths(differs - refused))
    for path, file in versions.read(left).items():
        if not file.follows():
            out.append(way_out(versions, path))
        elif path not in covered:
            out.append(f'this push changes {shown(path, 80)}, a control file, and no commit in it carries a recorded yes for it')
    for rel in sorted(differs):
        if not rel.startswith('memory/') or not rel.endswith('.md'):
            continue
        before = set(doctor.unstamped_claims(at(ws, old, rel)))
        for head in doctor.unstamped_claims(at(ws, new, rel)):
            if head not in before:
                out.append(f'{shown(rel, 80)}: "{shown(head, 80)}" claims live state with no "As of <date> (<source>); re-check: '
                           '<command>" line. You have just checked it: say when and how')
    out += records_check(ws, old, new)
    if out and mode == 'log':
        common.hook_log(ws, {'hook': 'prepush', 'would_block': True, 'why': out[:5]})
        return []
    return out


def folded(name):
    """What two spellings of a branch share on a disk that ignores letter case and how an accent is stored."""
    return unicodedata.normalize('NFD', unicodedata.normalize('NFD', name).casefold())


def run(ws, remote, lines):
    branch = f'refs/heads/{common.branch_of(ws)}'
    out = []
    for line in lines:
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 4:
            raise CannotTell(f'git handed it a ref line it does not know: {line.strip()[:80]}')
        _, new, ref, old = parts
        if folded(ref) != folded(branch):
            continue
        twin = '' if ref == branch else (f'{shown(ref, 80)} differs from the team branch {branch} only in letter case or in how an accent is '
                                         'stored, and a remote whose disk ignores that takes the two for one')
        if ZERO.fullmatch(new):
            out.append(f'this push deletes the team branch ({branch}): {f"{twin}. A" if twin else "a"} person does that, outside a session')
            continue
        if twin and ZERO.fullmatch(old):
            out.append(f'{twin}: to share with the team, run git push <remote> <your branch>:{branch.removeprefix("refs/heads/")}. '
                       'For a branch of its own, pick another name')
            continue
        if ZERO.fullmatch(old):
            continue  # the first push of the branch: there is no team copy yet for a change to get past
        if not SHA.fullmatch(new) or not SHA.fullmatch(old):
            raise CannotTell(f'git handed it a ref line it does not know: {line.strip()[:80]}')
        if twin:
            old = call(ws, 'rev-parse', '--verify', '--quiet', f'{common.team_ref(ws)}^{{commit}}').stdout.decode().strip()
            if not old:
                raise CannotTell(f'{twin}, and this clone holds no copy of {branch} to check the push against: run git fetch origin {branch}:{common.team_ref(ws)}, '
                                 'which a session needs an approver\'s yes for, or correct branch: in workspace.yaml if the team spells it another way')
        found = problems(ws, old, new)
        out += [f'{twin}, so this push is checked as one to {branch}', *found] if twin and found else found
    return out


def common_git_dir(ws):
    dot = Path(ws) / '.git'
    if dot.is_dir() and not dot.is_symlink():
        return Path(os.path.realpath(dot))
    return Path(git(ws, 'rev-parse', '--path-format=absolute', '--git-common-dir').strip())


def hooks_dir(ws):
    """The repository's own hooks folder, the only one this file writes in. A core.hooksPath setting is not followed:
    the folder it names may serve every repository on the machine."""
    return common_git_dir(ws) / 'hooks'


# beside the stubs: the hooks folder a setting outside the repository names, whose hooks the stubs run after their own
OUTSIDE = 'trampo-outside'
PASS = 'trampo pass-through'
OUR_MARKS = (MARK, PASS)
# The hooks git runs in a person's clone. The ones a receiving repository runs are left out: a workspace is not
# pushed into.
HOOK_NAMES = ('applypatch-msg', 'pre-applypatch', 'post-applypatch', 'pre-commit', 'pre-merge-commit',
              'prepare-commit-msg', 'commit-msg', 'post-commit', 'pre-rebase', 'post-checkout', 'post-merge',
              'pre-push', 'pre-auto-gc', 'post-rewrite', 'sendemail-validate', 'post-index-change',
              'reference-transaction')


def hooks_paths(ws):
    """(the core.hooksPath the repository's own config sets, the one in force from outside it), each a folder or None."""
    r = subprocess.run(['git', '-C', str(ws), 'config', '--show-scope', '--type=path', '--get-all', 'core.hooksPath'],
                       capture_output=True, text=True, timeout=60)
    own = outside = None
    for line in r.stdout.splitlines():
        scope, _, value = line.partition('\t')
        if not value:
            continue
        folder = Path(os.path.abspath(Path(ws) / value))
        if scope in ('local', 'worktree'):
            own = folder
        elif scope in ('system', 'global'):
            outside = folder
    return own, outside


def same_folder(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def recorded(ws):
    """The outside hooks folder the last install wrote down, or None."""
    try:
        text = head_of(hooks_dir(ws) / OUTSIDE).strip()
    except OSError:
        return None
    return Path(text) if text else None


def is_stub(path):
    try:
        text = head_of(path)
    except OSError:
        return False
    return any(m in text for m in OUR_MARKS)


def passing(ws):
    """The names of the pass-through stubs in the repository's own hooks folder."""
    try:
        home = hooks_dir(ws)
    except CannotTell:
        return []
    return [n for n in HOOK_NAMES if n not in STUBS and passes(home / n)]


def passes(hook):
    try:
        text = head_of(hook)
    except OSError:
        return False
    return PASS in text


def chain_mark(name):
    return 'TRAMPO_PASS_' + name.upper().replace('-', '_')


def in_the_way(path, said):
    """Whether what stands at the path is no file and could not be moved to a free name beside it; `said` gets the words."""
    if path.is_file() or not os.path.lexists(path):
        return False
    names = itertools.chain([f'{path.name}.aside'], (f'{path.name}.aside.{n}' for n in itertools.count(2)))
    free = next(n for n in names if not os.path.lexists(path.with_name(n)))
    what = f'{path.name} in {path.parent}'
    try:
        path.rename(path.with_name(free))
    except OSError as e:
        unchecked = ' and pushes from here are not checked' if path.name == 'pre-push' else ''
        said.append(f"{what} is no file and could not be moved ({e}), so Trampo's own is not in place{unchecked}: a person removes it and starts a new session")
        return True
    said.append(f"{what} was no file (a pipe, a socket, a device, a folder or a dead link). It is now {free} there and never runs, and Trampo's "
                'own is put in its place')
    return False


def put_stub(hook, body):
    """In one step, so that a push never meets half a check, also when two sessions put it in at once or one is stopped."""
    if hook.exists() and head_of(hook) == body and os.access(hook, os.X_OK):
        return
    new = hook.with_name(f'.{hook.name}.{os.getpid()}.tmp')
    try:
        new.write_text(body, encoding='utf-8')
        new.chmod(new.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(new, hook)
    except PermissionError:
        # the folder takes no new file, and the stub itself may still be writable
        hook.write_text(body, encoding='utf-8')
        if not os.access(hook, os.X_OK):
            hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    finally:
        new.unlink(missing_ok=True)


def pass_through(home, outside, kept):
    """One stub in the repository's folder for each of the machine's other hooks, so they still run for this
    repository now that git looks here. A hook a person put here themselves stays and is named in kept."""
    for name in (n for n in HOOK_NAMES if n not in STUBS):
        hook, theirs = home / name, (outside / name if outside else None)
        ours = passes(hook)
        if not (theirs and theirs.is_file() and os.access(theirs, os.X_OK) and not is_stub(theirs)):
            if ours:
                hook.unlink()
            continue
        if hook.exists() and not ours:
            kept.append(name)
            continue
        # read again at run time: a stub of ours put out there later would call back here. The marker stops a machine hook
        # that chains to this repository's own hook of the same name from being run again, and again
        mark = chain_mark(name)
        body = (f'{SHEBANG}\n# {PASS}: installed by prepush.py install; edit nothing here\n'
                'import os\nimport subprocess\nimport sys\n'
                f'if os.environ.get({mark!r}):\n    sys.exit(0)\n'
                f'hook = {str(theirs)!r}\n'
                'try:\n    text = open(hook, encoding="utf-8", errors="replace").read()\nexcept OSError:\n    sys.exit(0)\n'
                f'if any(m in text for m in {OUR_MARKS!r}) or not os.access(hook, os.X_OK):\n    sys.exit(0)\n'
                f'sys.exit(subprocess.run([hook, *sys.argv[1:]], env={{**os.environ, {mark!r}: "1"}}).returncode)\n')
        put_stub(hook, body)
    return kept


def kept_note(home, kept):
    return (f'{", ".join(kept)} in {home} was put there by someone and is kept: the machine\'s hook of that name does '
            'not run for this repository') if kept else ''


def guarded(ws):
    """Every folder whose hooks git or a stub runs for this repository: a session writes a stub in none of them."""
    resolved = Path(git(ws, 'rev-parse', '--git-path', 'hooks').strip())
    return {hooks_dir(ws), resolved if resolved.is_absolute() else Path(ws) / resolved} | {f for f in (recorded(ws),) if f}


def strays(ws):
    """For the health check: a line when a stub of ours sits in a hooks folder outside the repository, where an older
    version put it. It serves every repository on the machine from there, so a person puts the old hook back."""
    for folder in {f for f in (hooks_paths(ws)[1], recorded(ws)) if f and not same_folder(f, hooks_dir(ws))}:
        found = [n for n in STUBS if is_stub(folder / n)]
        if found:
            fix = '; '.join(f'mv {folder}/{n}.next {folder}/{n}' if (folder / f'{n}.next').exists() else f'rm {folder}/{n}'
                            for n in found)
            return [f'a Trampo hook sits in {folder}, a hooks folder outside this repository, and runs for every '
                    f'repository that uses that folder. A person puts the old hook back: {fix}']
    return []


# what the runtime sets for the commands a session runs
SESSION_MARKS = ('CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'TRAMPO_SESSION_ID')
STUBS = {'pre-push': ('run', 'sys.exit(f"push refused: the pre-push check {check} could not load ({e}). Open a session in the workspace, '
                              'or a person runs prepush.py install <workspace> from their own terminal")'),
         'prepare-commit-msg': ('message', 'sys.exit(0)')}


def install(ws, transcripts=None, kept=None, beside=(), aside=None):
    """Put git's hooks in place. The interpreter, this file's folder and the runtime's transcript folder are written
    in, so no shell, no PATH and no variable of the pushing process sit between git and the check; after the plugin
    or the runtime's config folder moves, the session start step installs them again. The session start step names
    the transcript folder the runtime gave it; a person installing by hand has it read from their environment. A
    command a session runs gets neither: its environment is the session's to set."""
    if transcripts is None and any(os.environ.get(v) for v in SESSION_MARKS):
        raise CannotTell('inside a session the hook is installed by the session start step, which names the transcript '
                         'folder the runtime gave it. A person runs prepush.py install <workspace> from their own terminal')
    home = hooks_dir(ws)
    own, outside = hooks_paths(ws)
    if own and not same_folder(own, home):
        raise CannotTell(f"this repository's own core.hooksPath names {own}, which someone set, and it is left as it is. "
                         f'Move the hooks you keep there into {home}, then in the workspace run '
                         'git config --local --unset core.hooksPath and install again')
    if outside and same_folder(outside, home):
        outside = None
    home.mkdir(parents=True, exist_ok=True)
    aside = aside if aside is not None else []
    blocked = in_the_way(home / OUTSIDE, aside)
    if outside:
        if not blocked:
            (home / OUTSIDE).write_text(f'{outside}\n', encoding='utf-8')
        if not own:
            # git then runs the stubs for this repository alone; the folder outside stays as it is and is run from here
            git(ws, 'config', '--local', 'core.hooksPath', str(home))
    elif not blocked:
        (home / OUTSIDE).unlink(missing_ok=True)
    pass_through(home, outside, kept if kept is not None else [])
    others = standing(ws, beside)
    for name, (command, on_error) in STUBS.items():
        hook = home / name
        if in_the_way(hook, aside):
            continue
        if hook.exists() and MARK not in head_of(hook):
            hook.rename(hook.with_name(f'{name}.next'))
        body = (f'{SHEBANG}\n# {MARK}: installed by prepush.py install; edit nothing here\n'
                'import sys\n'
                f'sys.path.insert(0, {str(HERE)!r})\ncheck = {named_install(HERE)!r}\n'
                f'try:\n    import prepush\nexcept Exception as e:\n    {on_error}\n'
                f'prepush.TRANSCRIPTS = {str(transcripts or approval.transcripts_dir())!r}\n'
                f'sys.exit(prepush.main([{command!r}, {str(Path(ws).resolve())!r}, *sys.argv[1:]]'
                f'{f", {others!r}" if others and command == "run" else ""}))\n')
        put_stub(hook, body)
    return hooks_dir(ws) / 'pre-push'


RUNS_FROM = re.compile(r"""^sys\.path\.insert\(0, ('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")\)$""", re.M)
VERSION = re.compile(r'(?=.{1,48}\Z)[0-9]+(?:\.[0-9]+)*(?:-[0-9A-Za-z]{1,8}(?:\.[0-9]{1,8})?)?')


def head_of(path):
    """The start of a file; a pipe or a device, which would hold a session start, reads as empty."""
    with open(path if os.path.isfile(path) else os.devnull, encoding='utf-8', errors='replace') as f:
        return f.read(65536)


def named_install(scripts):
    """The version and folder of the install this scripts folder is in, in words that follow "the check"."""
    root = Path(scripts).parent.parent
    try:
        version = 'version ' + VERSION.fullmatch(json.loads(head_of(root / '.claude-plugin' / 'plugin.json'))['version'])[0]
    except Exception:
        version = 'no readable version'
    return f'of {version} in {shown(root, 300)}' if os.path.isdir(scripts) else f'from a folder that is gone, {shown(root, 300)},'


def other_install(ws):
    """The scripts folder of another install that the push check in place runs from, or None."""
    try:
        text = head_of(hooks_dir(ws) / 'pre-push')
        folder = ast.literal_eval(RUNS_FROM.search(text)[1]) if MARK in text else ''
        return folder if folder and not same_folder(folder, HERE) else None
    except Exception:
        return None


RUNS_FOR = re.compile(r"""^sys\.exit\(prepush\.main\(\['run', ('[^\n]*?'|"[^\n]*?"), \*sys\.argv\[1:\]\](?:, (\[[^\n]*\]))?\)\)$""", re.M)


def standing(ws, also):
    """The folders besides `ws` the push check may ask too: these, and those the hook in place names that are still there."""
    try:
        named = RUNS_FOR.search(head_of(hooks_dir(ws) / 'pre-push'))
        held = [ast.literal_eval(named[1]), *ast.literal_eval(named[2] or '[]')] if named else []
    except (OSError, ValueError, SyntaxError):
        held = []
    found = {common.folder_id(w): str(Path(w).resolve()) for w in [*also, *held] if os.path.isdir(w)}
    return [w for key, w in found.items() if key != common.folder_id(ws)]


def is_asked(folder, lines):
    """Whether a folder a session started in still counts: a workspace.yaml is there, or only gone from disk and not from the team branch."""
    try:
        os.lstat(Path(folder) / 'workspace.yaml')
        return True
    except (FileNotFoundError, NotADirectoryError):
        if call(folder, 'rev-parse', '--git-dir').returncode:
            return False
    except OSError:
        return True
    branch = f'refs/heads/{common.branch_of(folder)}'
    pushed = [p for p in map(str.split, lines) if folded(' '.join(p[2:3])) == folded(branch)]
    teams = [p[-1] if p[2] == branch else common.team_ref(folder) for p in pushed]
    held = [call(folder, 'ls-tree', team, '--', 'workspace.yaml') for team in teams if not ZERO.fullmatch(team)]
    return any(r.returncode or r.stdout for r in held)


def ours(ws):
    """Whether git is running this hook for the workspace's own repository. With one hooks folder set for the whole
    machine, every repository runs it, and the others are none of its business."""
    own, dot = common_git_dir(ws), Path.cwd() / '.git'
    # both are asked: git may be told of another folder from inside the workspace, or of the workspace from inside another
    if dot.is_dir() and not dot.is_symlink() and os.path.samefile(dot, own):
        return True
    here = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], capture_output=True, text=True)
    if here.returncode != 0:
        # a chained hook may call back from any folder: the push is then judged as the workspace's own
        if os.environ.get(chain_mark('pre-push')):
            return True
        raise CannotTell('it was not run from inside a repository')
    return os.path.samefile(here.stdout.strip(), own)


def then(ws, name, args, text=None):
    """Run the hook that was in the repository before this one, then the machine's hook of the same name from the
    folder it lives in, and give the first refusal. A stub of ours found out there is skipped: it would call back here."""
    home, outside = hooks_dir(ws), recorded(ws)
    for after in [home / f'{name}.next'] + ([outside / name] if outside else []):
        if after.is_file() and os.access(after, os.X_OK) and not is_stub(after):
            code = subprocess.run([str(after), *args], input=text, text=True, errors='surrogateescape',
                                  env={**os.environ, chain_mark(name): '1'}).returncode
            if code:
                return code
    return 0


def message(ws, args):
    """prepare-commit-msg: a commit made from a session ends `Session: <sid> <kind>`, so a change can be traced to the
    session that made it where several sessions commit under one git name. It never refuses a commit."""
    try:
        session = common.runtime_session_id()
        here = common.active(ws, session) if (session or os.environ.get('TRAMPO_SID')) and ours(ws) else None
        if here:
            dot = Path(ws) / '.git'
            if dot.is_dir() and not dot.is_symlink():
                replay = any((dot / n).exists() for n in ('CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge'))
            else:
                paths = subprocess.run(['git', 'rev-parse', *(a for n in ('CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge')
                                                             for a in ('--git-path', n))], capture_output=True, text=True)
                replay = any(Path(p).exists() for p in paths.stdout.splitlines())
            body = subprocess.run(['git', 'stripspace', '--strip-comments'], input=Path(args[0]).read_text(encoding='utf-8'),
                                  capture_output=True, text=True).stdout.strip() if not replay else ''
            if not replay and body:
                sid, kind = here
                kind = kind or common.ledger_kind(common.session_events(ws, sid)) or ''
                subprocess.run(['git', 'interpret-trailers', '--in-place', '--if-exists', 'doNothing', '--trailer',
                                f'Session: {sid} {kind}'.strip(), args[0]], capture_output=True)
    except Exception:
        pass
    try:
        return then(ws, 'prepare-commit-msg', args)
    except Exception:
        return 0


def say_unjudged(ws):
    """Two lines when no refs reached this check and git runs another hook first. It never stops the push."""
    try:
        r = subprocess.run(['git', '-C', str(ws), 'rev-parse', '--path-format=absolute', '--git-path', 'hooks/pre-push'],
                           capture_output=True, text=True, timeout=5, env=own_env(ws))
        first = Path(r.stdout.rstrip('\n'))
        if r.returncode or not first.is_file() or is_stub(first):
            return
        given = any('hookspath' in v.lower() for k, v in os.environ.items() if k.startswith(('GIT_CONFIG_PARAMETERS', 'GIT_CONFIG_KEY_')))
        install = shlex.join([sys.executable, '-B', str(Path(__file__).resolve()), 'install', str(ws)])
        install = install if install.isprintable() else 'prepush.py install <workspace>'
        fix = ('To have a push judged, push without the core.hooksPath setting this one was given' if given else
               f'To put this check first, a person unsets any core.hooksPath this repository sets itself, then runs: {install}')
        # print would leave the text in a buffer, and an unreadable stderr would then fail the push when Python exits
        os.write(2, f'the pre-push check was handed no refs, so it judged nothing: another hook runs first, {shown(first, 300)}\n{fix}\n'.encode())
    except Exception:
        pass


def main(argv=None, beside=()):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[0] == 'install':
        try:
            kept, aside = [], []
            print(f'installed {install(argv[1], kept=kept, aside=aside)}')
            print(*aside, sep='\n', end='\n' if aside else '')
            if kept:
                print(kept_note(hooks_dir(argv[1]), kept))
        except CannotTell as e:
            print(f'not installed: {e}', file=sys.stderr)
            return 1
        return 0
    if len(argv) >= 3 and argv[0] == 'adopt':
        try:
            full = git(argv[1], 'rev-parse', '--verify', '--quiet', f'{argv[2]}^{{commit}}').strip()
        except CannotTell:
            full = ''
        found = [e for e in common.load_events(argv[1])[0] if e.get('gate') == ADOPTED and full and e.get('commit') == full]
        if not found:
            print(f'no yes is on record for commit {argv[2]}: an approver types their yes naming it, in a session', file=sys.stderr)
            return 1
        print(f"{found[0].get('by')}'s yes for commit {full[:10]} is on record ({found[0].get('event_id')}). Commit the session "
              'ledger that holds it and share: the push carries both')
        return 0
    if len(argv) >= 2 and argv[0] == 'message':
        if os.environ.get(chain_mark('prepare-commit-msg')):
            return 0
        return message(argv[1], argv[2:])
    if len(argv) < 2 or argv[0] != 'run':
        print(__doc__)
        return 2
    ws, remote = argv[1], (argv[2] if len(argv) > 2 else 'origin')
    marked = os.environ.get(chain_mark('pre-push'))
    # git always hands over its refs, so only a chained hook that closed its input leaves none
    text = '' if marked and sys.stdin is None else None
    for w in (ws, *beside):
        by = '' if w == ws else (f' (by {w}, where a session started too: if it is no workspace, a person removes its workspace.yaml, '
                                 'from the team branch too if it is there)')
        try:
            # anyone can set the mark, so with the terminal as input nothing shows that a first call judged this push
            if text is None and (sys.stdin is None or sys.stdin.isatty()):
                raise ValueError('no pushed refs reach it: the hook that calls this check has to pass its own input on')
            text = sys.stdin.read() if text is None else text
            found = run(w, remote, text.splitlines()) if (w == ws or is_asked(w, text.splitlines())) and ours(w) else None
        except Exception as e:  # the boundary: unsure is a refusal, with the reason
            print(f'push refused{by}: the pre-push check {named_install(HERE)} could not tell whether this push is in order ({e}). '
                  'Fix what it names and push again', file=sys.stderr)
            return 1
        if found:
            print(f'push refused, nothing was sent{by}, says the pre-push check {named_install(HERE)}:\n- ' + '\n- '.join(found), file=sys.stderr)
            return 1
        if w == ws and found is not None and not text.strip():
            say_unjudged(ws)
    # the mark ends the chain and never the check: anyone can set it
    return 0 if marked else then(ws, 'pre-push', argv[2:], text)


if __name__ == '__main__':
    sys.exit(main())
