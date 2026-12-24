#!/usr/bin/env python3
import argparse
import fnmatch
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath

import severity
from common import config, find_workspace
from untrusted import read_held, shown, walked

CODE = {'BLOCKER': 'critical', 'MAJOR': 'high', 'MINOR': 'medium', 'NIT': 'low'}
SEVERITY = tuple(CODE)
TABLE = severity.table(None, CODE)
NIT_CLASSES = ('naming', 'formatting', 'style', 'preference')
# the last word holds what fits none of the others, so a repeat within it means nothing
FAMILIES = ('absence', 'bound', 'bad-input', 'two-rules', 'client-state', 'weak-check', 'other')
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
# ponytail: misses a secret in any other shape; upgrade path: the team's own secret scanner as a findings source
ASSIGNED = re.compile(r'''([A-Za-z_][\w.-]*)["']?\s*(?::=|=>|=|:)\s*(?:["']([^"'\s]{8,})["']|([^\s"'(){}\[\],;]{12,}))''')
LEFT_OUT = '[secret left out]'


def suppressions(text):
    rules = []
    for line in str(text).splitlines():
        cells = [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', line.strip())[1:-1]]
        if len(cells) != len(COLUMNS) or cells[0] in ('id', '') or set(cells[0]) <= set('-: '):
            continue
        rule = dict(zip(COLUMNS, cells))
        if rule['action'] == 'suppress' or rule['action'].removeprefix('downgrade:') in SEVERITY:
            rules.append(rule)
    return rules


def family_of(value):
    word = re.sub(r'[\s_]+', '-', str(value or '').strip(' `').lower())
    return None if word in ('', '-') else word if word in FAMILIES else FAMILIES[-1]


def nit(f):
    return severity.word(f.get('severity')) == 'nit'


def goal(f):
    return 'security' if f.get('category') == 'security' else 'quality'


def ruled(f, rules, rank):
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


def text_lines(text):
    # not splitlines: it also splits inside a line, and the line numbers git counts are lost
    lines = str(text).split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    return [l[:-1] if l.endswith('\r') else l for l in lines]


C_ESCAPES = {'a': 7, 'b': 8, 't': 9, 'n': 10, 'v': 11, 'f': 12, 'r': 13, '"': 34, '\\': 92}


def unquoted(name):
    if not (len(name) >= 2 and name[0] == name[-1] == '"'):
        return name
    raw, body, i = bytearray(), name[1:-1], 0
    while i < len(body):
        c = body[i]
        if c == '\\' and i + 1 < len(body):
            m = re.match(r'[0-7]{1,3}', body[i + 1:])
            if m:
                raw.append(int(m[0], 8) & 255)
                i += 1 + len(m[0])
            else:
                raw.append(C_ESCAPES.get(body[i + 1], 63))
                i += 2
            continue
        raw.extend(c.encode('utf-8'))
        i += 1
    return raw.decode('utf-8', errors='replace')


def header_path(text):
    name = unquoted(text[4:].split('\t')[0])
    return None if name == '/dev/null' else (name[2:] if name[:2] in ('a/', 'b/') else name)


def changed(diff):
    out, path = {}, None
    for line in text_lines(diff):
        if line.startswith('+++ '):
            path = header_path(line)
        elif path and (m := HUNK.match(line)):
            start, n = int(m[1]), int(m[2] or 1)
            out.setdefault(path, []).append((start, start + max(n, 1) - 1))
    return out


FULL_HUNK = re.compile(r'^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@')


def walk(diff):
    # read by each hunk header's counts, so a line inside a hunk is never taken for a file header
    lines, out, path, hunk, i = text_lines(diff), [], None, 0, 0
    while i < len(lines):
        line = lines[i]
        if line.startswith('--- ') and i + 1 < len(lines) and lines[i + 1].startswith('+++ '):
            path = header_path(lines[i + 1]) or header_path(line)
            out.append(('file', path, 0, '', hunk))
            i += 2
            continue
        m = FULL_HUNK.match(line)
        i += 1
        if not (m and path):
            continue
        old_n = int(m[1]) if m[1] is not None else 1
        new_n = int(m[3]) if m[3] is not None else 1
        at, hunk = int(m[2]), hunk + 1
        out.append(('hunk', path, at, new_n, hunk))
        while i < len(lines) and (old_n > 0 or new_n > 0):
            text, c = lines[i], lines[i][:1]
            if c == '+':
                out.append(('add', path, at, text[1:], hunk))
                at, new_n = at + 1, new_n - 1
            elif c == '-':
                out.append(('del', path, at, text[1:], hunk))
                old_n -= 1
            elif c in (' ', ''):
                out.append(('ctx', path, at, text[1:], hunk))
                at, old_n, new_n = at + 1, old_n - 1, new_n - 1
            elif c != '\\':
                break
            i += 1
    return out


def walked_diff(diff):
    files, added = {}, []
    for kind, path, at, text, hunk in walk(diff):
        if kind == 'file':
            files.setdefault(path, [])
        elif kind in ('add', 'del'):
            files[path].append(text)
            if kind == 'add':
                added.append((path, at, text, hunk))
    return files, added


def marks(ws):
    out = {area: list(words) for area, words in (*MARKS.items(), (DEPENDENCIES, MANIFESTS))}
    team = config(ws).get('security_marks') if ws else None
    for area, words in team.items() if isinstance(team, dict) else ():
        out.setdefault(str(area), []).extend(str(w).strip() for w in (words if isinstance(words, list) else [words]) if str(w or '').strip())
    return out


def at_word_start(word):
    return re.compile(rf'(?:(?<![A-Za-z0-9])|(?<=[a-z0-9])(?=[A-Z]))(?i:{re.escape(word)})')


def marked(diff, marks):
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


def marked_path(path, marks):
    path = str(path)
    return any(fnmatch.fnmatchcase(PurePosixPath(path).name.lower(), w.lower()) if area == DEPENDENCIES else bool(at_word_start(w).search(path))
               for area, words in marks.items() for w in words)


def traced_files(areas):
    return sorted({p for area, paths in areas.items() if area != DEPENDENCIES for p in paths})


def security_section(diff, marks):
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
    found = []
    for path, line, text, _ in walked_diff(diff)[1]:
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
    # a worker wrote the path, so no answer may tell it what exists outside the worktree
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
    return None if why else text_lines(raw.decode('utf-8', errors='replace'))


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
    spots = set()
    for c in comments:
        if c.get('refuted') and c.get('path') and isinstance(c.get('line'), int):
            lines = held_lines(tree, c['path'])
            if lines is not None:
                if c['line'] <= len(lines) and norm(lines[c['line'] - 1]) == norm(c.get('quote', '')):
                    spots.add((c['path'], c['line']))
    return spots


def check(findings, tree, diff, comments=(), cap=12, rules=(), table=TABLE, unranked=None, trusted=()):
    # `trusted` holds the caller's own objects, built in code, never read from a worker's file
    tree, hunks = os.path.realpath(tree), changed(diff)
    refuted = refuted_spots(comments, tree)
    unranked = set() if unranked is None else unranked
    rank = lambda label: severity.rank(label, table, unranked)
    rows, kept, own = [], [], set()
    for i, f in enumerate(findings.get('findings', []), 1):
        rank(f.get('severity'))
        mine = any(f is t for t in trusted)
        why = None if mine else judge(f, tree, hunks, refuted, comments)
        if not why and not mine:
            stop, f = ruled(f, rules, rank)
            why = f"suppressed by {stop['id']}: {stop['reason']}" if stop else None
        rows.append((i, f, why))
        if mine:
            own.add(i)
        elif not why and not nit(f):
            kept.append((i, f))
    kept.sort(key=lambda t: (*severity.key(t[1].get('severity'), goal(t[1]), table, unranked), t[0]))
    post = {i for i, _ in kept[:cap]} | {i for i, f in kept if f.get('category') == 'security'} | own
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
        if family_of(f.get('family')) == 'other' and 'other' not in str(f['family']).lower():
            print(f'{i}: family "{shown(f["family"], 40)}" is read as other: use one of {", ".join(FAMILIES)}')
    for label in sorted(unranked):
        print(severity.unmapped(label))
    return 1 if dropped else 0


if __name__ == '__main__':
    sys.exit(main())
