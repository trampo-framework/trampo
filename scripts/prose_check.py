#!/usr/bin/env python3
"""Hold the length of comments and docstrings in the scripts to what scripts/prose_baseline.txt already allows, and refuse any in a test."""
import argparse
import ast
import hashlib
import io
import re
import sys
import tokenize
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = 'scripts/prose_baseline.txt'
COMMAND = 'python3 -B scripts/prose_check.py --update'
FOLDERS = ('core/scripts', 'modules/*/scripts', 'scripts')
WIDTH = 120
MODULE = '<module>'
# scripts/deny-scan.sh reads twelve digits in a row as an account id
LETTERS = str.maketrans('0123456789abcdef', 'abcdefghijklmnop')
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
COUNTED = f'Each {WIDTH} characters count as a line.'
USAGE = 'Usage text that the module prints with __doc__ is not counted. '
MARKER = re.compile(r'#\s*noqa(?::\s*[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*)?', re.I)
CODING = re.compile(r'#\s*(?:coding[:=]\s*[-\w.]+|-\*-\s*coding[:=]\s*[-\w.]+\s*-\*-)')
DO = 'delete it, rename the code so it needs no comment, or move the fact to docs/ and keep one line'
DO_IN_TEST = 'delete it, or let the name of the test say it. A marker a tool reads, such as # noqa: E402, stays when nothing follows it'

Block = namedtuple('Block', 'path owner kind lines text at')
Match = namedtuple('Match', 'kept over spare')


class Unreadable(Exception):
    pass


def is_test(path):
    name = path.rsplit('/', 1)[-1]
    return name.startswith('test_') or name == 'testenv.py'


def read_by_a_tool(comment):
    return MARKER.fullmatch(comment.string) or (comment.start[0] <= 2 and CODING.fullmatch(comment.string))


def measured(path, owner, kind, rows, span, at):
    rows = [r.strip() for r in rows]
    wrapped = sum(max(0, len(r) - 1) // WIDTH for r in rows)
    text = hashlib.sha256('\n'.join(rows).encode()).hexdigest()[:12].translate(LETTERS)
    return Block(path, owner, kind, span + wrapped, text, at)


def prints_its_docstring(tree):
    return any(isinstance(n, ast.Name) and n.id == '__doc__' and isinstance(n.ctx, ast.Load) for n in ast.walk(tree))


def docstrings(path, tree):
    usage = tree if prints_its_docstring(tree) else None

    def walk(node, owner):
        first = node.body[0] if isinstance(node, (ast.Module, *DEFS)) and node.body else None
        if node is not usage and isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            doc = first.value
            yield measured(path, owner or MODULE, 'docstring', doc.value.split('\n'),
                           doc.end_lineno - doc.lineno + 1, doc.lineno)
        for child in ast.iter_child_nodes(node):
            yield from walk(child, f'{owner}.{child.name}'.lstrip('.') if isinstance(child, DEFS) else owner)
    return walk(tree, '')


def owner_at(tree, line):
    names, node = [], tree
    while node:
        node = next((n for n in ast.walk(node) if n is not node and isinstance(n, DEFS)
                     and n.lineno <= line <= n.end_lineno), None)
        names += [node.name] if node else []
    return '.'.join(names) or MODULE


def comments(path, source, tree):
    lines, runs, in_test = source.split('\n'), [], is_test(path)
    alone = lambda t: not lines[t.start[0] - 1][:t.start[1]].strip()
    for t in tokenize.generate_tokens(io.StringIO(source).readline):
        if t.type != tokenize.COMMENT or (t.start[0] == 1 and t.string.startswith('#!')) or (in_test and read_by_a_tool(t)):
            continue
        (row, column), last = t.start, runs[-1][-1] if runs else None
        joins = last and alone(t) and not any(l.strip() for l in lines[last.start[0]:row - 1]) and (
            column == last.start[1] or (row == last.start[0] + 1 and alone(last)))
        if joins:
            runs[-1].append(t)
        else:
            runs.append([t])
    for run in runs:
        at = run[0].start[0]
        yield measured(path, owner_at(tree, at), 'comment', [t.string for t in run], len(run), at)


def blocks(path, source):
    if source.startswith('\ufeff'):
        raise Unreadable(f'{path} starts with a byte-order mark: save it as plain UTF-8.')
    try:
        tree = ast.parse(source, path)
    except SyntaxError as e:
        raise Unreadable(f'{path}:{e.lineno or 1} cannot be parsed: {e.msg}. Fix it and run the check again.') from e
    return [b for b in (*docstrings(path, tree), *comments(path, source, tree)) if b.lines > 1 or is_test(path)]


def source_of(root, f):
    try:
        return f.read_text(encoding='utf-8')
    except UnicodeDecodeError as e:
        raise Unreadable(f'{f.relative_to(root).as_posix()} is not UTF-8: save it as plain UTF-8.') from e


def scan(root):
    files = {f for folder in FOLDERS for top in root.glob(folder) for f in top.rglob('*.py')}
    return sorted((b for f in files for b in blocks(f.relative_to(root).as_posix(), source_of(root, f))), key=place)


def owner_of(b):
    return b.path, b.owner, b.kind


def place(b):
    return *owner_of(b), b.at


def load(root):
    f = root / BASELINE
    rows = [r.split() for r in f.read_text(encoding='utf-8').splitlines()] if f.is_file() else []
    for n, row in enumerate(rows, 1):
        if len(row) != 5 or not row[3].isdecimal():
            raise Unreadable(f'{BASELINE}:{n} is not an entry. On a merge conflict, take either side and run: {COMMAND}')
    return [Block(path, owner, kind, int(lines), text, 0) for path, owner, kind, lines, text in rows]


def save(root, found):
    f = root / BASELINE
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(''.join(f'{b.path} {b.owner} {b.kind} {b.lines} {b.text}\n' for b in sorted(found, key=place)),
                 encoding='utf-8')


def fitted(mine, entries):
    left, pairs = sorted(entries, key=lambda e: e.lines), []
    for b in sorted(mine, key=lambda b: b.lines):
        entry = next((e for e in left if b.lines <= e.lines), None)
        if entry is None:
            return None
        left.remove(entry)
        pairs.append((b, entry))
    return pairs


def matched(found, entries):
    left, spare, kept, over = sorted(found, key=place), list(entries), [], []
    for names in (('path', 'owner'), ('path',), ()):
        for b in list(left):
            entry = next((e for e in spare if all(getattr(b, n) == getattr(e, n)
                                                  for n in ('text', 'kind', 'lines', *names))), None)
            if entry:
                spare.remove(entry)
                left.remove(b)
                kept.append((b, entry))
    for owner in sorted({owner_of(b) for b in left}):
        mine = [b for b in left if owner_of(b) == owner]
        allowed = [e for e in spare if owner_of(e) == owner]
        pairs = fitted(mine, allowed)
        if pairs is None:
            over.append((mine, allowed))
        else:
            kept += pairs
        used = allowed if pairs is None else [e for _, e in pairs]
        for e in used:
            spare.remove(e)
    return Match(kept, sorted(over, key=lambda group: (group[0][0].path, group[0][0].at)), spare)


def refusals(match):
    for mine, allowed in match.over:
        path, owner, kind = owner_of(mine[0])
        if is_test(path):
            yield from (f'{path}:{b.at} a test holds no {kind}: {DO_IN_TEST}.' for b in mine)
            continue
        sizes = [e.lines for e in allowed]
        if len(mine) == 1 and sizes:
            sizes = [max(sizes)]
        if sizes and len(sizes) != len(mine):
            places = ', '.join(f'line {b.at} ({b.lines} lines)' for b in mine)
            yield (f'{path} in {owner}, at least one {kind} is new or grew: {places}. {BASELINE} allows '
                   f'{", ".join(map(str, sizes))} lines there. For the new or longer one: {DO}. {COUNTED}')
            continue
        for b, was in zip(mine, sizes or [1] * len(mine)):
            if b.lines > was:
                said = (f'grew from {was} lines to {b.lines}: cut it back to {was}, or move the fact to docs/' if sizes else
                        f'has {b.lines} lines, and a new one may have 1: {DO}')
                usage = USAGE if (owner, kind) == (MODULE, 'docstring') else ''
                yield f'{path}:{b.at} the {kind} in {owner} {said}. {usage}{COUNTED}'


def report(match):
    allows = lambda e: f'{e.path} {e.owner}: {BASELINE} allows a {e.kind} of {e.lines} lines'
    slack = [f'{allows(e)}, the code has {b.lines}. Run: {COMMAND}' for b, e in match.kept if b.lines < e.lines]
    gone = [f'{allows(e)} that is gone or is printed as usage text. Run: {COMMAND}. If you renamed or moved the code and '
            f'edited the {e.kind} too, put the new path and name on that line instead' for e in match.spare]
    return [*refusals(match), *slack, *gone]


def check(root, update=False):
    try:
        match = matched(scan(root), load(root))
        if update and not match.over:
            save(root, [b for b, _ in match.kept])
            return []
        return report(match)
    except Unreadable as e:
        return [str(e)]


def main(argv=None, root=ROOT):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--update', action='store_true', help='drop and lower baseline entries; it never adds or raises one')
    problems = check(root, p.parse_args(argv).update)
    print('\n'.join(problems) or 'OK')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
