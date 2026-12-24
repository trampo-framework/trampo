#!/usr/bin/env python3
import argparse
import ast
import io
import json
import os
import re
import sys
import tokenize
from collections import namedtuple
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from untrusted import read_held, walked  # noqa: E402

Flag = namedtuple('Flag', 'path line rule text lines', defaults=((),))
Measure = namedtuple('Measure', 'added comments flags')
LONG = 2
FILE_MAX = 8 * 1024 * 1024
HUNK = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@')
PREFIX = re.compile(r'^[a-z]/')
PLAIN_PATH = re.compile(r'[\w./@+-]+')
UNIT = re.compile(r'(?<![\w.])\d+(?:\.\d+)?\s?(?:ms|s|MiB|GiB|%)(?![\w%])')
LONE_CR = re.compile(r'\r(?!\n)')
CONSTANT = re.compile(r'[A-Z][A-Z0-9_]+')
SAYS = {'long': 'an added comment of {n} lines', 'unit': 'an added comment holds a measure ({m})',
        'constants': 'a docstring names {n} constants of its module ({m})'}


def added_lines(diff):
    # an added line that starts with `++ ` must not be read as a file header
    out, path, at, left, before = {}, None, 0, 0, ''
    for line in diff.split('\n'):
        line = line.removesuffix('\r')
        if left <= 0 and line.startswith('+++ ') and before.startswith('--- '):
            old, name = before[4:].split('\t')[0], line[4:].split('\t')[0]
            path = None if name.startswith('"') or name == '/dev/null' else name
            if path and PREFIX.match(path) and (PREFIX.match(old) or old == '/dev/null'):
                path = path[2:]
        elif left <= 0 and (m := HUNK.match(line)):
            at, left = int(m[1]), int(m[2] if m[2] is not None else 1)
        elif left > 0 and line[:1] in ('+', ' '):
            if path and line[0] == '+':
                out.setdefault(path, set()).add(at)
            at, left = at + 1, left - 1
        before = line
    return out


def head_text(tree, path):
    # the whole file is read: a hunk can start inside a string, so a diff cannot tell a comment from its body
    parts = PurePosixPath(path).parts
    if not parts or parts[0] == '/' or '..' in parts:
        return None
    try:
        fd = walked(tree, parts[:-1])
    except (OSError, ValueError):
        return None
    try:
        raw, why = read_held(fd, parts[-1], FILE_MAX)
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)
    try:
        # the parser's columns leave out a leading byte order mark, so the lines must too
        return None if why else raw.decode('utf-8').removeprefix('\ufeff')
    except UnicodeDecodeError:
        return None


def python_comments(text):
    # Python and git count the lines of such a file apart
    if LONE_CR.search(text):
        return None
    try:
        tree = ast.parse(text)
        tokens = list(tokenize.generate_tokens(io.StringIO(text, newline='').readline))
    except (SyntaxError, ValueError, tokenize.TokenError, MemoryError, RecursionError):
        return None
    alone = sorted(t.start[0] for t in tokens if t.type == tokenize.COMMENT and not t.line[:t.start[1]].strip()
                   and not (t.start[0] == 1 and t.string.startswith('#!')))
    runs = []
    for n in alone:
        if runs and runs[-1][-1] + 1 == n:
            runs[-1].append(n)
        else:
            runs.append([n])
    docs = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                v = first.value
                docs.append((v.lineno, v.col_offset, v.end_lineno, v.end_col_offset))
    constants = set()
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        constants |= {t.id for t in targets if isinstance(t, ast.Name) and CONSTANT.fullmatch(t.id)}
    return [(r, None) for r in runs] + [(list(range(d[0], d[2] + 1)), d) for d in docs], constants


def own_text(line, n, span):
    # the parser's columns count UTF-8 bytes
    if span is None:
        return line
    raw = line.encode('utf-8')
    start, end = (span[1] if n == span[0] else 0), (span[3] if n == span[2] else len(raw))
    return raw[start:end].decode('utf-8', errors='replace')


def measure(diff, tree, budget=None):
    added_total, comment_total, out, spent = 0, 0, [], 0
    for path, added in sorted(added_lines(diff).items()):
        if Path(path).suffix.lower() != '.py':
            continue
        text = head_text(os.path.realpath(tree), path)
        spent += len(text or '')
        if budget is not None and spent > budget:
            return None
        read = python_comments(text) if text is not None else None
        if read is None:
            continue
        lines, (runs, constants) = [l.removesuffix('\r') for l in text.split('\n')], read
        added = {n for n in added if n <= len(lines)}
        added_total += len(added)
        comment_total += len(added & {n for run, _ in runs for n in run})
        for run, doc in sorted(runs, key=lambda r: r[0][0]):
            mine = [n for n in run if n in added]
            if not mine:
                continue
            own = {n: own_text(lines[n - 1], n, doc) for n in mine}
            body = '\n'.join(own.values())
            quoted = next((own[n].strip() for n in mine if own[n].strip().strip('"\'rRuUbBfF')), '')
            flag = lambda rule, said: out.append(Flag(path, mine[0], rule, said + f': {quoted}', tuple(mine)))
            if len(mine) > LONG and not doc:
                flag('long', SAYS['long'].format(n=len(mine)))
            if m := UNIT.search(body):
                flag('unit', SAYS['unit'].format(m=m[0]))
            if doc:
                named = sorted(c for c in constants if re.search(rf'\b{re.escape(c)}\b', body))
                if len(named) >= 3:
                    flag('constants', SAYS['constants'].format(n=len(named), m=', '.join(named[:5])))
    return Measure(added_total, comment_total, out)


def flags(diff, tree):
    return measure(diff, tree).flags


def shown(path):
    return path if PLAIN_PATH.fullmatch(path) else json.dumps(path)


def render(found):
    return ''.join(f'MINOR std-01 {shown(f.path)}:{f.line} {f.rule}: {json.dumps(f.text[:160])}\n' for f in found)


def main(argv=None):
    p = argparse.ArgumentParser(prog='comment_flags.py')
    p.add_argument('diff')
    p.add_argument('--worktree', required=True)
    a = p.parse_args(argv)
    try:
        text = Path(a.diff).read_bytes().decode('utf-8')
    except (OSError, UnicodeDecodeError):
        return 0
    print(render(flags(text, a.worktree)), end='')
    return 0


if __name__ == '__main__':
    sys.exit(main())
