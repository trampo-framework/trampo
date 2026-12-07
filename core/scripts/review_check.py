#!/usr/bin/env python3
"""The evidence rules of a review, applied in code to a findings file before anything is posted.

  review_check.py FINDINGS.json --worktree DIR --diff DIFF [--comments COMMENTS.json] [--post-cap N] [--suppressions FILE]

Prints one line per finding, KEEP or DROP with the rule that dropped it, and exits 1 when any finding was dropped.
A finding is kept only when its path is a file inside the worktree at the head commit, reached without a link and
at most 8 MB, its line quotes the file exactly, it sits within 10 lines of a changed hunk (or names the other end of a
cross-file defect, held to the same reach) and a claim of absence carries the search that proved it. Unless it is a security finding, it must also not have been refuted earlier on code that has not
changed since, and not repeat an open finding (same path and category, within 3 lines). The team's suppressions table
then drops or downgrades a class of finding people rejected before; a security finding is never suppressed or
downgraded. A nit is never posted and at
most N findings are (default 12), worst rank first and security first at equal rank; a security finding is posted over the
cap, never traded for time. BLOCKER, MAJOR, MINOR and NIT rank critical, high, medium and low on the core's scale; a team's
own label ranks as its workspace.yaml maps it, and a label mapped to no rank ranks critical and is named once.

  review_check.py --security DIFF

Prints the security section a review worker's brief gets for a change with this diff, or nothing for a change that
touches no marked area: sign-in and sessions, access checks, money, personal data, input handling, or a dependency
manifest or lock file. A word marks a change where a changed path or a changed line holds it at a word's start; a
manifest is marked by its file name. The team adds its own under `security_marks:` in workspace.yaml, one list per area.
"""
import argparse
import fnmatch
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath

import severity
from common import config, find_workspace
from untrusted import read_held, walked

CODE = {'BLOCKER': 'critical', 'MAJOR': 'high', 'MINOR': 'medium', 'NIT': 'low'}
SEVERITY = tuple(CODE)
TABLE = severity.table(None, CODE)
NIT_CLASSES = ('naming', 'formatting', 'style', 'preference')
ABSENCE = re.compile(r'(?i)\b(does not exist|doesn\'t exist|never called|is not handled|not validated|is not validated|was removed|is missing|no caller)\b')
NEAR = 10
HUNK = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@')
SAME_SPOT = 3
COLUMNS = ('id', 'action', 'category', 'path', 'title', 'reason')
FILE_MAX = 8 * 1024 * 1024
MARKS = {
    'sign-in and sessions': ('authent', 'authn', 'oauth', 'openid', 'saml', 'sso', 'login', 'logon', 'logout', 'signin', 'sign_in',
                             'sign-in', 'signup', 'session', 'cookie', 'password', 'passwd', 'passphrase', 'credential', 'token',
                             'jwt', 'mfa', 'two_factor', 'csrf'),
    'access checks': ('authoriz', 'authz', 'permission', 'privilege', 'role', 'acl', 'policy', 'policies', 'admin', 'superuser',
                      'access_control', 'forbidden', 'allowlist', 'denylist'),
    'money': ('payment', 'billing', 'invoice', 'refund', 'payout', 'ledger', 'wallet', 'checkout', 'price', 'pricing', 'charge',
              'currency', 'money', 'amount', 'discount', 'subscription', 'card_number', 'iban', 'bank'),
    'personal data': ('personal', 'email', 'phone', 'birth', 'passport', 'address', 'postcode', 'postal', 'surname', 'first_name',
                      'last_name', 'full_name', 'gender', 'national_id', 'tax_id', 'medical', 'consent', 'privacy', 'pii'),
    'input handling': ('parse', 'deserializ', 'unmarshal', 'query', 'sql', 'execute', 'cursor', 'upload', 'download', 'filename',
                       'filepath', 'file_path', 'subprocess', 'popen', 'spawn', 'shell', 'exec', 'eval', 'template', 'render',
                       'redirect', 'sanitiz'),
}
DEPENDENCIES = 'dependency manifests'
MANIFESTS = ('package.json', '*lock.json', '*-lock.yaml', '*.lock', 'go.mod', 'go.sum', 'cargo.toml', 'pyproject.toml',
             'requirements*.txt', 'constraints*.txt', 'pipfile', 'setup.py', 'setup.cfg', 'gemfile', '*.gemspec', 'pom.xml',
             'build.gradle', 'build.gradle.kts', 'gradle.lockfile', 'composer.json', '*.csproj', 'packages.config', 'mix.exs',
             'package.swift', 'package.resolved', 'pubspec.yaml')
SECRET_NAME = re.compile(r'(?i)secret|passw(?:or)?d|passphrase|token|api_?key|access_?key|private_?key|credential|signing_?key')
# ponytail: a literal with letters and digits assigned to a name that says secret; a secret in another shape is missed.
# Upgrade path: the team's own secret scanner as a findings source.
ASSIGNED = re.compile(r'''([A-Za-z_][\w.-]*)["']?\s*(?::=|=>|=|:)\s*(?:["']([^"'\s]{8,})["']|([^\s"'(){}\[\],;]{12,}))''')
LEFT_OUT = '[secret left out]'


def suppressions(text):
    """The rows of the team's suppressions table: | id | action | category | path | title | reason |, where action is
    suppress or downgrade:<SEVERITY>, category and path take *, path is a glob and title a regular expression in which a
    literal bar is written \\|."""
    rules = []
    for line in str(text).splitlines():
        cells = [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', line.strip())[1:-1]]
        if len(cells) != len(COLUMNS) or cells[0] in ('id', '') or set(cells[0]) <= set('-: '):
            continue
        rule = dict(zip(COLUMNS, cells))
        if rule['action'] == 'suppress' or rule['action'].removeprefix('downgrade:') in SEVERITY:
            rules.append(rule)
    return rules


def nit(f):
    return severity.word(f.get('severity')) == 'nit'


def goal(f):
    return 'security' if f.get('category') == 'security' else 'quality'


def ruled(f, rules, rank):
    """(the rule that suppresses f, f as the first matching downgrade leaves it). Security is outside every rule."""
    if f.get('category') == 'security':
        return None, f
    def fits(r):
        try:
            title = r['title'] == '*' or re.search(r['title'], str(f.get('title', '')), re.I)
        except re.error:
            return False
        return (r['category'] in ('*', f.get('category')) and (r['path'] == '*' or fnmatch.fnmatch(str(f.get('path', '')), r['path']))
                and bool(title))
    hits = [r for r in rules if fits(r)]
    stop = next((r for r in hits if r['action'] == 'suppress'), None)
    if stop:
        return stop, f
    for r in hits:
        lower = r['action'].removeprefix('downgrade:')
        if rank(lower) > rank(f.get('severity')):
            return None, {**f, 'severity': lower}
    return None, f


def changed(diff):
    """{path: [(first, last)]} of the new-side line ranges each file's hunks cover."""
    out, path = {}, None
    for line in diff.splitlines():
        if line.startswith('+++ '):
            path = line[4:].removeprefix('b/') if line[4:] != '/dev/null' else None
        elif path and (m := HUNK.match(line)):
            start, n = int(m[1]), int(m[2] or 1)
            out.setdefault(path, []).append((start, start + max(n, 1) - 1))
    return out


def walked_diff(diff):
    """({path: [changed line]}, [(path, line at head, text)] of the added lines): a deleted file keeps its old path."""
    files, added, path, at = {}, [], None, 0
    lines = diff.splitlines()
    for n, line in enumerate(lines):
        if line.startswith('--- ') and n + 1 < len(lines) and lines[n + 1].startswith('+++ '):
            old, new = (s[4:].split('\t')[0] for s in (line, lines[n + 1]))
            name = new if new != '/dev/null' else old
            path = name[2:] if name[:2] in ('a/', 'b/') else name
            files.setdefault(path, [])
        elif line.startswith('+++ ') and n and lines[n - 1].startswith('--- '):
            continue
        elif m := HUNK.match(line):
            at = int(m[1])
        elif path and line[:1] in ('+', '-'):
            files[path].append(line[1:])
            if line[0] == '+':
                added.append((path, at, line[1:]))
                at += 1
        elif path and line[:1] == ' ':
            at += 1
    return files, added


def marks(ws):
    """{area: [word, or for the dependency manifests a file name glob]}: the shipped marks with the team's own added."""
    out = {area: list(words) for area, words in (*MARKS.items(), (DEPENDENCIES, MANIFESTS))}
    team = config(ws).get('security_marks') if ws else None
    for area, words in team.items() if isinstance(team, dict) else ():
        out.setdefault(str(area), []).extend(str(w).strip() for w in (words if isinstance(words, list) else [words]) if str(w or '').strip())
    return out


def at_word_start(word):
    return re.compile(rf'(?:(?<![A-Za-z0-9])|(?<=[a-z0-9])(?=[A-Z]))(?i:{re.escape(word)})')


def marked(diff, marks):
    """{area: [path]} of each marked area the diff touches and the changed files that touch it."""
    files, out = walked_diff(diff)[0], {}
    for area, words in marks.items():
        if area == DEPENDENCIES:
            hits = [p for p in files if any(fnmatch.fnmatchcase(PurePosixPath(p).name.lower(), w.lower()) for w in words)]
        else:
            found = [at_word_start(w) for w in words]
            hits = [p for p, changed in files.items() if any(f.search(t) for f in found for t in (p, *changed))]
        if hits:
            out[area] = sorted(hits)
    return out


def traced_files(areas):
    return sorted({p for area, paths in areas.items() if area != DEPENDENCIES for p in paths})


def security_section(diff, marks):
    """The section a review worker's brief gets for a change that touches a marked area, or ''."""
    areas = marked(diff, marks)
    if not areas:
        return ''
    files, where = traced_files(areas), '; '.join(f"{a} in {', '.join(p)}" for a, p in areas.items())
    text = f'## Security pass\n\nThis change touches {where}.\n'
    if files:
        text += ('\nTrace each entry point in these files (a route, a handler, a command, a job, anything a caller outside the file '
                 'reaches) into the code it reaches:\n\n' + ''.join(f'- {p}\n' for p in files) +
                 '\nReport each exploitable path as a finding in category security, with the path, the input that reaches it and '
                 'the effect. A secret seen in the diff is a security finding that names the variable, never the value. In the '
                 'findings file, record the pass as "security_pass": {"traced": [each file above you traced], "untraced": '
                 '[{"path": a file you could not trace, "why": what stopped you}]}. A file you could not trace makes the review '
                 '"not a pass", never a silent pass.\n')
    if DEPENDENCIES in areas:
        text += ('\nA dependency manifest or lock file changed: the tick sets the findings at the change\'s head against its base '
                 'itself, and a critical or high one that base does not have blocks the change.\n')
    return text


def untraced(record, areas):
    """Why the worker's security pass over the files it was given is not a pass, one reason per file, or []."""
    given = traced_files(areas)
    if not given:
        return []
    if not isinstance(record, dict):
        return ['the worker reported no security pass']
    traced = {str(p) for p in record.get('traced') or [] if isinstance(p, str)}
    stopped = {str(u.get('path')): str(u.get('why') or 'no reason given') for u in record.get('untraced') or [] if isinstance(u, dict)}
    return [f'{p} could not be traced ({stopped[p]})' if p in stopped else f'{p} was not traced' for p in given
            if p in stopped or p not in traced]


def secrets(diff):
    """(path, line at head, variable, value) of each secret an added line writes."""
    found = []
    for path, line, text in walked_diff(diff)[1]:
        for m in ASSIGNED.finditer(text):
            value = m[2] or m[3]
            if (SECRET_NAME.search(m[1]) and value[0] not in '$%{<' and re.search(r'\d', value)
                    and re.search(r'[A-Za-z]', value)):
                found.append((path, line, m[1], value))
    return found


def hidden(text, values):
    for v in values:
        text = str(text).replace(v, LEFT_OUT)
    return text


def norm(text):
    return ' '.join(str(text).split())


def held_lines(tree, path):
    """The lines of a file inside the worktree, or None for a path that is absolute, climbs out, passes through a link,
    is not a regular file or is over FILE_MAX. A worker wrote the path, so every one of these reads alike and none
    tells it what exists outside the worktree."""
    parts = PurePosixPath(str(path or '')).parts
    if not parts or parts[0] == '/' or '..' in parts:
        return None
    try:
        fd = walked(tree, parts[:-1])
    except (OSError, ValueError):
        return None
    try:
        raw, why = read_held(fd, parts[-1], FILE_MAX)
    except ValueError:
        return None
    finally:
        os.close(fd)
    return None if why else raw.decode('utf-8', errors='replace').splitlines()


def judge(f, tree, hunks, refuted, opened=()):
    path, line = str(f.get('path', '')), f.get('line')
    if not nit(f) and f.get('category') in NIT_CLASSES:
        return 'a naming, formatting, style or preference finding is a nit, not ' + str(f.get('severity'))
    if nit(f) and f.get('category') not in NIT_CLASSES:
        return 'a nit carries a nit class as its category'
    lines = held_lines(tree, path)
    if lines is None:
        return 'anchored at head: the path is not a readable file in the worktree at the head commit'
    end = int(f.get('end_line') or line or 0)
    if not isinstance(line, int) or line < 1 or end > len(lines) or end < line:
        return 'anchored at head: the line is not in the file at head'
    if norm(f.get('evidence_quote', '')) != norm('\n'.join(lines[line - 1:end])):
        return 'quoted: evidence_quote is not the text of the cited lines at head'
    if not any(a - NEAR <= line <= b + NEAR for a, b in hunks.get(path, [])):
        other = f.get('cross_file')
        if not (isinstance(other, dict) and held_lines(tree, other.get('path')) is not None):
            return 'near the change: the cited line is more than 10 lines from every hunk'
    if ABSENCE.search(f"{f.get('title', '')} {f.get('body', '')}") and not f.get('grep_evidence'):
        return 'absence is proven by a search: a claim that something does not exist carries grep_evidence'
    if f.get('category') == 'security':
        return None
    if (path, line) in refuted:
        return 'a finding already refuted on this code is not raised again'
    if any(c.get('open') and c.get('path') == path and c.get('category') == f.get('category') and isinstance(c.get('line'), int)
           and abs(c['line'] - line) <= SAME_SPOT for c in opened):
        return 'duplicates an open finding at the same spot'
    return None


def refuted_spots(comments, tree):
    """(path, line) of earlier findings a reply refuted, kept only while the line still reads as it did."""
    spots = set()
    for c in comments:
        if c.get('refuted') and c.get('path') and isinstance(c.get('line'), int):
            lines = held_lines(tree, c['path'])
            if lines is not None:
                if c['line'] <= len(lines) and norm(lines[c['line'] - 1]) == norm(c.get('quote', '')):
                    spots.add((c['path'], c['line']))
    return spots


def check(findings, tree, diff, comments=(), cap=12, rules=(), table=TABLE, unranked=None):
    """Each label a finding carries that maps to no rank goes into unranked, for the caller to tell a person once."""
    tree, hunks = os.path.realpath(tree), changed(diff)
    refuted = refuted_spots(comments, tree)
    unranked = set() if unranked is None else unranked
    rank = lambda label: severity.rank(label, table, unranked)
    rows, kept = [], []
    for i, f in enumerate(findings.get('findings', []), 1):
        rank(f.get('severity'))
        why = judge(f, tree, hunks, refuted, comments)
        if not why:
            stop, f = ruled(f, rules, rank)
            why = f"suppressed by {stop['id']}: {stop['reason']}" if stop else None
        rows.append((i, f, why))
        if not why and not nit(f):
            kept.append((i, f))
    kept.sort(key=lambda t: (*severity.key(t[1].get('severity'), goal(t[1]), table, unranked), t[0]))
    post = {i for i, _ in kept[:cap]} | {i for i, f in kept if f.get('category') == 'security'}
    return [(i, f, why or ('KEEP' if i in post else 'over the cap' if not nit(f) else 'a nit is recorded, never posted'))
            for i, f, why in rows], post


def main(argv=None):
    p = argparse.ArgumentParser(prog='review_check.py')
    p.add_argument('findings', nargs='?')
    p.add_argument('--worktree')
    p.add_argument('--diff')
    p.add_argument('--comments')
    p.add_argument('--post-cap', type=int, default=12)
    p.add_argument('--suppressions')
    p.add_argument('--security', metavar='DIFF', help='print the security section a change with this diff gets, or nothing')
    a = p.parse_args(argv)
    if a.security:
        print(security_section(Path(a.security).read_text(encoding='utf-8', errors='replace'), marks(find_workspace(Path.cwd()))), end='')
        return 0
    if not (a.findings and a.worktree and a.diff):
        p.error('give FINDINGS --worktree DIR --diff DIFF, or --security DIFF')
    comments = json.loads(Path(a.comments).read_text(encoding='utf-8')) if a.comments else []
    rules = suppressions(Path(a.suppressions).read_text(encoding='utf-8')) if a.suppressions else []
    unranked = set()
    rows, post = check(json.loads(Path(a.findings).read_text(encoding='utf-8')), a.worktree,
                       Path(a.diff).read_text(encoding='utf-8'), comments, a.post_cap, rules,
                       severity.table(find_workspace(Path.cwd()), CODE), unranked)
    dropped = 0
    for i, f, why in rows:
        verdict = 'KEEP' if why == 'KEEP' else 'DROP'
        dropped += verdict == 'DROP' and not nit(f)
        print(f"{i}: {verdict} {f.get('path')}:{f.get('line')} {f.get('severity')}" + ('' if verdict == 'KEEP' else f' ({why})'))
    for label in sorted(unranked):
        print(severity.unmapped(label))
    return 1 if dropped else 0


if __name__ == '__main__':
    sys.exit(main())
