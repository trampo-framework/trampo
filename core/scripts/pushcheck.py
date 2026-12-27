#!/usr/bin/env python3
import fnmatch
import os
import re
import time
from pathlib import Path

import card_check
import common
import event
import shellread

STUB_WORDS = ['mock', 'fake', 'stub']
TEST_NAMES = ['test*', '*test', '*tests', '*spec']
EMPTY_TREE = '4b825dc642cb6eb9a060e54bf8d69288fbd09b2c'
PLACES = 10
BUDGET = 5
FIXED_MAX = 20
PUSH_TAKES = ('--repo', '-o', '--push-option', '--receive-pack', '--exec')
PART = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+')
WRITTEN = ('.md', '.rst', '.txt')
# ponytail: common web frameworks only; upgrade path: a team setting for its own shapes
ENDPOINT = re.compile(r'''(?x)
    @[\w.]+\.(?:get|post|put|patch|delete|route|websocket|api_route)\(\s*(?:$|["']["'/])
    | \b(?:add_api_route|include_router|add_url_rule|HandleFunc)\(
    | \b(?:app|router|server|api|routes?)\.(?:get|post|put|patch|delete|all|use)\(\s*["'`]/
    | \b\w+\.(?:Get|Post|Put|Patch|Delete)\(\s*"/
    | \bRoute::(?:get|post|put|patch|delete|any|match)\(
    | \bexport\s+(?:async\s+)?(?:function|const)\s+(?:GET|POST|PUT|PATCH|DELETE)\b
    | @(?:Get|Post|Put|Patch|Delete|Request)Mapping\b
    | ^\s*@(?:Get|Post|Put|Patch|Delete)\(
    | \[Http(?:Get|Post|Put|Patch|Delete)\b
    | (?<![.\w])(?:re_)?path\(\s*r?["'][^"']*["']\s*,
''')
HUNK = re.compile(r'^@@ -\S+ \+(\d+)')


class Unread(Exception):
    pass


def git(deadline, repo, *args):
    left = deadline - time.monotonic()
    if left <= 0:
        raise Unread('the check ran out of time')
    return common.git(repo, *args, timeout=min(8, left))


def settings(ws):
    cfg = common.config(ws).get('push_check')
    cfg = cfg if isinstance(cfg, dict) else {}
    return common.listed(cfg, 'stub_words') or STUB_WORDS, common.listed(cfg, 'test_names') or TEST_NAMES


def is_test(path, names):
    parts = path.split('/')
    parts[-1] = Path(parts[-1]).stem
    return any(fnmatch.fnmatchcase(p.lower(), n.lower()) for p in parts for n in names)


def added(deadline, repo, base, sha, names):
    ok, diff = git(deadline, repo, 'diff', '-U0', '--no-color', '--no-ext-diff', '--no-renames', base, sha)
    if not ok:
        raise Unread('git could not read the change')
    rows, name, line = [], '', 0
    for row in diff.split('\n'):
        if row.startswith('+++ '):
            name = row[6:] if row.startswith('+++ b/') else ''
        elif HUNK.match(row):
            line = int(HUNK.match(row).group(1))
        elif row.startswith('+') and name:
            if not is_test(name, names):
                rows.append((name, line, row[1:]))
            line += 1
    return rows


def stubs(rows, words):
    words = {w.lower() for w in words}
    return [f'{name}:{line}' for name, line, text in rows if words & {p.lower() for p in PART.findall(text)}]


def endpoints(rows):
    return [f'{name}:{line}' for name, line, text in rows if not name.lower().endswith(WRITTEN) and ENDPOINT.search(text)]


def names_endpoint(ws, subject):
    got = card_check.facts(ws, subject)
    return any(w in ('public-endpoint', 'signed-in-endpoint') for w in (got and got[0]) or ())


def pushes(cmd, cwd):
    # a push not read in full is (repo folder, None, Unread), so its repository is still known
    out = []
    typed = [(None, toks) for toks in shellread.typed_words(shellread.spoken(cmd))]
    for folder, toks in typed + [(f, toks) for f, toks, grouped in shellread.placed(cmd, cwd) if grouped and f]:
        toks = shellread.unwrapped(toks)
        if folder is None and toks[:1] == ['cd'] and len(toks) == 2:
            cwd = os.path.join(cwd, os.path.expanduser(toks[1]))
        if not toks or os.path.basename(toks[0]) != 'git':
            continue
        rest, repo = toks[1:], cwd if folder is None else folder
        while rest and rest[0].startswith('-'):
            value = rest[1] if rest[0] in shellread.GIT_VALUE_OPTIONS and len(rest) > 1 else ''
            repo = os.path.join(repo, value) if rest[0] == '-C' else repo
            rest = rest[2:] if rest[0] in shellread.GIT_VALUE_OPTIONS else rest[1:]
        if rest[:1] == ['push']:
            opts, ops = shellread.options(rest[1:], PUSH_TAKES)
            if '--delete' in opts or '-d' in opts:
                continue
            specs = [o for o in ops[1:] if not o.startswith(':')]
            if len(ops) > 1 and not specs:
                continue
            if set(opts) & {'--all', '--mirror', '--tags'}:
                out.append((repo, None, Unread('the push names no one branch')))
            else:
                out.append((repo, ops[0] if ops else None, specs))
    return out


def resolve(deadline, repo, specs):
    ok, here = git(deadline, repo, 'symbolic-ref', '--short', 'HEAD')
    out = []
    for spec in specs or ['HEAD']:
        if re.search(r'[$`*]', spec):
            raise Unread('the push target is built at run time')
        src, _, dst = spec.lstrip('+').partition(':')
        if src in ('', 'HEAD') and not (ok or dst):
            raise Unread('the push is from a detached head')
        branch = (dst or (here if src == 'HEAD' else src)).removeprefix('refs/heads/')
        good, sha = git(deadline, repo, 'rev-parse', '--verify', '-q', f'{src or "HEAD"}^{{commit}}')
        if not good:
            raise Unread(f'git could not read {src}')
        out.append((branch, sha))
    return out


def once(line):
    return (line.startswith('Pushed') and ' The card check ' in line) or line.startswith('QA independence:')


def where(deadline, ws, repo):
    try:
        ok, top = git(deadline, repo, 'rev-parse', '--show-toplevel') if repo else (False, '')
    except Unread:
        return 'none'
    if not ok:
        return 'none'
    return 'own' if os.path.realpath(top) == os.path.realpath(ws) else 'repo'


def run(ws, subject, cmds, cwd, deadline=None, mode='log'):
    # `cmds` are the forms one command is read in, so a push found in two of them counts once
    rel = f'sessions/{subject}/push-log.md'
    deadline = time.monotonic() + BUDGET if deadline is None else deadline
    refused = []
    if common.path_problem(ws, rel):
        return refused
    found, said = {}, set()
    for cmd in cmds:
        try:
            read = pushes(cmd, cwd)
        except Exception as e:
            read = [(None, None, Unread(str(e) if isinstance(e, Unread) else type(e).__name__))]
        found.update((repr(push), push) for push in read)
    found = list(found.values())
    card = common.hook_mode(ws, 'card-check', 'log')
    problem = card_check.refusal(ws, subject) if card != 'off' and found else None
    for repo, remote, specs in found:
        unread = specs if isinstance(specs, Unread) else None
        place = where(deadline, ws, repo) if problem else 'own'
        # the check is a property of the card, so a push read only partly or carrying nothing new is refused too
        if place != 'own' and card == 'block':
            if problem not in refused:
                refused.append(problem)
            text = [f'Refused a push{f" read only partly ({unread})" if unread else ""}: {problem}']
        else:
            text = [f'Pushed. {problem}'] if place == 'repo' and (Path(ws) / 'sessions' / subject / 'session.md').is_file() else []
            try:
                if unread:
                    raise unread
                text += review(deadline, ws, subject, repo, remote, specs, mode=mode, refused=refused)
            except Exception as e:
                if not isinstance(e, Unread):
                    common.hook_log(ws, {'hook': 'push-check', 'error': type(e).__name__, 'subject': subject})
                text.append(f'Pushed with no check read: {e if isinstance(e, Unread) else type(e).__name__}.')
        for t in text:
            f = Path(ws) / rel
            if t in said:
                continue
            said.add(t)
            if once(t) and f.is_file() and t in f.read_text(encoding='utf-8').splitlines():
                continue
            f.parent.mkdir(parents=True, exist_ok=True)
            with f.open('a', encoding='utf-8') as fh:
                fh.write(t + '\n')
            common.hook_log(ws, {'hook': 'push-check', 'subject': subject, 'what': t[:200]})
    return list(dict.fromkeys(refused))


def proof(ws, subject, sha):
    head, line = event.qa_head(ws, subject)
    if line == 'PASS' and head and sha.lower().startswith(head):
        gap = event.mutation_gap(ws, subject)
        return ('mutation', gap) if gap else ('pass', None)
    skipped = event.SKIPPED.fullmatch(line or '')
    if skipped and event.skip_approved(ws, subject):
        return 'skip', skipped.group(1).strip()
    return 'none', head


def self_review_problem(deadline, ws, subject, repo, sha, short):
    # finding text is never quoted: the record is the implementer's to write
    record = event.self_review(ws, subject)
    if not record or not sha.lower().startswith(record.head):
        return f'No self review at {short}. Run the self review on this head and record it in sessions/{subject}/self-review.md.'
    if record.unanswered:
        n = record.unanswered
        return (f'The self review at {short} leaves {n} finding{"" if n == 1 else "s"} with no verdict. Under `Findings:` end each '
                f'finding with `: fixed <commit>`, `: refuted (<evidence>)` or `: asked`, and each standard with `: pass` or '
                f'`: not applicable, <why>`; with nothing found write `Findings: none`.')
    if len(record.fixed) > FIXED_MAX:
        return (f'The self review at {short} names {len(record.fixed)} fixed commits, over {FIXED_MAX}. Name the commit that '
                f'holds each fix once; one commit can carry several fixes.')
    for commit in record.fixed:
        if not git(deadline, repo, 'merge-base', '--is-ancestor', commit, sha)[0]:
            return (f'The self review at {short} names fixed {commit}, which is not in the history of {short}. Name the commit '
                    f'that holds the fix, or change the verdict.')
    return None


def logged(problem, short):
    if not problem or problem.startswith('No self review'):
        return f'no self review at {short}'
    first = problem.split('. ')[0].rstrip('.')
    return first[0].lower() + first[1:]


def review(deadline, ws, subject, repo, remote, specs, mode='log', refused=None):
    ok, top = git(deadline, repo, 'rev-parse', '--show-toplevel')
    if not ok:
        raise Unread('the push is not from a repository')
    if os.path.realpath(top) == os.path.realpath(ws):
        return []
    words, names = settings(ws)
    checking = common.hook_mode(ws, 'push-proof', 'log') != 'off'
    out = []
    for branch, sha in resolve(deadline, repo, specs):
        good, new = git(deadline, repo, 'rev-list', sha, '--not', '--remotes')
        if not good:
            raise Unread('git could not list the commits')
        if not new:
            continue
        oldest = new.split('\n')[-1]
        base = oldest + '^' if git(deadline, repo, 'rev-parse', '--verify', '-q', oldest + '^')[0] else EMPTY_TREE
        short = git(deadline, repo, 'rev-parse', '--short', sha)[1] or sha
        state, seen = proof(ws, subject, sha) if checking else ('pass', None)
        unreviewed = self_review_problem(deadline, ws, subject, repo, sha, short) if checking else None
        said = logged(unreviewed, short)
        missing = [m for m, bad in ((said, unreviewed), (f'no passing check at {short}', state in ('none', 'mutation'))) if bad]
        if missing and mode == 'block':
            if unreviewed:
                refused.append(unreviewed)
            if state in ('none', 'mutation'):
                why = f' The pass at this head shows no mutation proof ({seen}).' if state == 'mutation' else ''
                refused.append(f'No passing check at {short}. Run QA on this head, or record a skip and get an approver\'s yes.{why}')
            out.append(f'Refused {branch} at {short}: ' + ', '.join(missing) + '.')
            continue
        if checking:
            flag = event.qa_flag(ws, subject)
            if flag:
                out.append(flag)
        if state == 'skip':
            out.append(f'Pushed {branch} at {short} on an approved skip: {seen}.')
        elif state == 'mutation':
            out.append(f'Pushed {branch} at {short} with no passing check on record: the pass shows no mutation proof ({seen}).')
        elif state == 'none':
            checked = f' The last pass checked {seen[:7]}.' if seen else ''
            out.append(f'Pushed {branch} at {short} with no passing check on record.{checked}')
        if unreviewed:
            out.append(f'Pushed {branch} at {short} with no self review on record.' if said.startswith('no self review')
                       else f'Pushed {branch} at {short}: {said}.')
        rows = added(deadline, repo, base, sha, names)
        found = stubs(rows, words)
        if found:
            out.append(f'Pushed {branch} at {short} adding stubs in {len(found)} places: {", ".join(found[:PLACES])}.')
        found = endpoints(rows)
        if found and not names_endpoint(ws, subject):
            out.append(f'Pushed {branch} at {short} adding or changing endpoints in {len(found)} places: {", ".join(found[:PLACES])}. '
                       'The record names no endpoint under Touches.')
    return out
