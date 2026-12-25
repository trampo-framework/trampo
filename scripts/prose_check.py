#!/usr/bin/env python3
"""Refuse a comment block or docstring over one line in a script, and any comment or docstring in a test."""
import argparse
import ast
import io
import re
import sys
import tokenize
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = ('core/scripts', 'modules/*/scripts', 'scripts')
WIDTH = 120
MODULE = '<module>'
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
COUNTED = f'Each {WIDTH} characters count as a line.'
USAGE = 'Usage text that the module prints with __doc__ is not counted. '
MARKER = re.compile(r'#\s*noqa(?::\s*[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*)?', re.I)
CODING = re.compile(r'#\s*(?:coding[:=]\s*[-\w.]+|-\*-\s*coding[:=]\s*[-\w.]+\s*-\*-)')
DO = 'delete it, rename the code so it needs no comment, or move the fact to docs/ and keep one line'
DO_IN_TEST = 'delete it, or let the name of the test say it. A marker a tool reads, such as # noqa: E402, stays when nothing follows it'

Block = namedtuple('Block', 'path owner kind lines at')


class Unreadable(Exception):
    pass


def is_test(path):
    name = path.rsplit('/', 1)[-1]
    return name.startswith('test_') or name == 'testenv.py'


def read_by_a_tool(comment):
    return MARKER.fullmatch(comment.string) or (comment.start[0] <= 2 and CODING.fullmatch(comment.string))


def measured(path, owner, kind, rows, span, at):
    wrapped = sum(max(0, len(r.strip()) - 1) // WIDTH for r in rows)
    return Block(path, owner, kind, span + wrapped, at)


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
    return sorted((b for f in files for b in blocks(f.relative_to(root).as_posix(), source_of(root, f))),
                  key=lambda b: (b.path, b.at))


def refusal(b):
    if is_test(b.path):
        return f'{b.path}:{b.at} a test holds no {b.kind}: {DO_IN_TEST}.'
    usage = USAGE if (b.owner, b.kind) == (MODULE, 'docstring') else ''
    return f'{b.path}:{b.at} the {b.kind} in {b.owner} has {b.lines} lines, and it may have 1: {DO}. {usage}{COUNTED}'


def check(root):
    try:
        return [refusal(b) for b in scan(root)]
    except Unreadable as e:
        return [str(e)]


def main(argv=None, root=ROOT):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    problems = check(root)
    print('\n'.join(problems) or 'OK')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
