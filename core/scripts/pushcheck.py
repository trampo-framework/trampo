#!/usr/bin/env python3
import fnmatch
import os
import re
import signal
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
CODE = ('.py', '.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts', '.go', '.java', '.kt', '.cs', '.php')
MOST_LINES, MOST_WIDE, RECORD_MOST = 20000, 300, 512 * 1024
SEARCH_SECONDS, SEARCH_NEEDS = 0.3, 1.0
# ponytail: common web frameworks only; upgrade path: a team setting for its own shapes
ENDPOINT = re.compile(r'''(?x)
    @[\w.]+\.(?:get|post|put|patch|delete|route|websocket|api_route)\(\s*(?:$|["']["'/])
    | \b(?:add_api_route|include_router|add_url_rule|HandleFunc)\(
    | \b(?:app|router|server|routes?)\.(?:get|post|put|patch|delete|all|use)\(\s*["'`]/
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


def added(deadline, repo, base, sha, words, names, code):
    ok, diff = git(deadline, repo, 'diff', '-U0', '--no-color', '--no-ext-diff', '--no-renames', base, sha)
    if not ok:
        raise Unread('git could not read the change')
    words, places, name, line, kept = {w.lower() for w in words}, [], '', 0, False
    for row in diff.split('\n'):
        if row.startswith('+++ '):
            name = row[6:] if row.startswith('+++ b/') else ''
            kept = name.lower().endswith(CODE)
        elif HUNK.match(row):
            line = int(HUNK.match(row).group(1))
        elif row.startswith('+') and name:
            if words & {p.lower() for p in PART.findall(row[1:])} and not is_test(name, names):
                places.append(f'{name}:{line}')
            if kept and len(code) <= MOST_LINES:
                code.append((name, line, row[1:MOST_WIDE + 1]))
            line += 1
    return places


def time_left(deadline):
    # the alarm is the limit of a workspace's turn, and running into it refuses the push under block
    return min(deadline - time.monotonic(), signal.getitimer(signal.ITIMER_REAL)[0] or BUDGET)


def endpoints(rows, names):
    ends, places, tests = time.monotonic() + SEARCH_SECONDS, [], {}
    for n, (name, line, text) in enumerate(rows[:MOST_LINES]):
        if n % 200 == 0 and time.monotonic() > ends:
            return places, False
        if ENDPOINT.search(text) and not tests.setdefault(name, is_test(name, names)):
            places.append(f'{name}:{line}')
    return places, len(rows) <= MOST_LINES


def names_endpoint(ws, subject):
    got = card_check.facts(ws, subject)
    return any(w in ('public-endpoint', 'signed-in-endpoint') for w in (got and got[0]) or ())


def endpoint_lines(ws, subject, branch, short, code, deadline):
    pushed, places, whole = f'Pushed {branch} at {short}', [], False
    if not code:
        return []
    try:
        record = Path(ws) / 'sessions' / subject / 'session.md'
        if time_left(deadline) > SEARCH_NEEDS and not (record.is_file() and record.stat().st_size > RECORD_MOST):
            if names_endpoint(ws, subject):
                return []
            places, whole = endpoints(code, settings(ws)[1])
    except Exception as e:
        common.hook_log(ws, {'hook': 'push-check', 'error': type(e).__name__, 'subject': subject})
    out = [f'{pushed} adding or changing endpoints in {len(places)} places: {", ".join(places[:PLACES])}. '
           'The record names no endpoint under Touches.'] if places else []
    return out + ([] if whole else [f'{pushed}: the search for endpoints did not finish. Look for them in the change by hand.'])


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


NOTE_CAP = 8 * 1024 * 1024


def note(ws, subject, rel, text):
    # what the check answers never depends on whether its log can be read or written
    f, lines = None if common.path_problem(ws, rel) else Path(ws) / rel, list(dict.fromkeys(text))
    if f and any(map(once, lines)):
        had = set((common.read_record(f, NOTE_CAP) or '').splitlines())
        lines = [t for t in lines if not (once(t) and t in had)]
    if f and lines:
        common.log_line(f, ''.join(t + '\n' for t in lines).encode('utf-8', 'replace'))
    for t in lines:
        common.hook_log(ws, {'hook': 'push-check', 'subject': subject, 'what': t[:200]})


def run(ws, subject, cmds, cwd, deadline=None, mode='log'):
    lines = []
    try:
        return refusals(ws, subject, cmds, cwd, deadline, mode, lines)
    finally:
        common.afterwards(lambda: note(ws, subject, f'sessions/{subject}/push-log.md', lines))


def refusals(ws, subject, cmds, cwd, deadline, mode, lines):
    # `cmds` are the forms one command is read in, so a push found in two of them counts once
    deadline = time.monotonic() + BUDGET if deadline is None else deadline
    refused = []
    found, later = {}, []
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
                text += review(deadline, ws, subject, repo, remote, specs, mode=mode, refused=refused, later=later)
            except Exception as e:
                if not isinstance(e, Unread):
                    common.hook_log(ws, {'hook': 'push-check', 'error': type(e).__name__, 'subject': subject})
                text.append(f'Pushed with no check read: {e if isinstance(e, Unread) else type(e).__name__}.')
        lines += text
    for branch, short, code in later:
        try:
            lines += endpoint_lines(ws, subject, branch, short, code, deadline)
        except Exception as e:
            common.hook_log(ws, {'hook': 'push-check', 'error': type(e).__name__, 'subject': subject})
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


def review(deadline, ws, subject, repo, remote, specs, mode='log', refused=None, later=None):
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
        code = []
        stubs = added(deadline, repo, base, sha, words, names, code)
        if stubs:
            out.append(f'Pushed {branch} at {short} adding stubs in {len(stubs)} places: {", ".join(stubs[:PLACES])}.')
        if later is not None:
            later.append((branch, short, code))
    return out
