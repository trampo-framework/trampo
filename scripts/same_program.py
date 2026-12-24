#!/usr/bin/env python3
"""Prove that a branch changed only comments and docstrings in its Python files.
    scripts/same_program.py [BASE]     BASE is origin/main unless given
Compares the working tree with the commit where the branch left BASE. A file passes when both sides parse to the same
program without docstrings, print the same help text and keep the markers a tool reads. An added, deleted or renamed
file fails. A Python file is one that ends in .py or starts with a Python shebang; the others are listed and not
compared. Exits 1 when a file fails."""
import argparse
import ast
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OWN = ('scripts/same_program.py', 'core/scripts/test_same_program.py')
OWNERS = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
READERS = ('getdoc', 'getsource', 'getcomments', 'help')
MARKER = re.compile(r'#\s*(noqa\b(?::\s*[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*)?|type:\s*\S+|pragma\b.*|(?:ruff|fmt|pylint):.*|nosec\b.*|'
                    r'(?:-\*-\s*)?coding[:=]\s*[-\w.]+)', re.I)
PYTHON = re.compile(rb'#!.*\bpython')


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True).stdout


def reaches_any_docstring(node):
    if isinstance(node, ast.Constant):
        return node.value == '__doc__'
    if isinstance(node, ast.Attribute):
        return node.attr in ('__doc__', *READERS)
    return isinstance(node, ast.Name) and node.id in READERS


def program_and_help(source):
    tree = ast.parse(source)
    nodes = list(ast.walk(tree))
    own = any(isinstance(n, ast.Name) and n.id == '__doc__' for n in nodes)
    through = any(map(reaches_any_docstring, nodes))
    printed = []
    for n in nodes:
        if isinstance(n, OWNERS):
            doc = ast.get_docstring(n, clean=False)
            if through or (own and n is tree):
                printed.append(doc)
            if doc is not None:
                n.body = n.body[1:] or [ast.Pass()]
    return ast.dump(tree), printed


def markers(source):
    found = []
    for t in tokenize.tokenize(io.BytesIO(source).readline):
        if t.type == tokenize.COMMENT:
            found += [(t.line[:t.start[1]].strip(), m) for m in MARKER.findall(t.string)]
    return found


def shebang(source):
    first = source.split(b'\n')[0]
    return first if first.startswith(b'#!') else b''


def differences(old, new):
    try:
        (was, helped), (now, helps) = program_and_help(old), program_and_help(new)
        before, after = markers(old), markers(new)
    except (SyntaxError, ValueError, tokenize.TokenError) as e:
        return [f'cannot be parsed: {e}']
    moved = [('lost', m) for m in sorted(set(before)) if before.count(m) > after.count(m)]
    moved += [('added', m) for m in sorted(set(after)) if after.count(m) > before.count(m)]
    return [*(['is not the same program'] if was != now else []),
            *(['prints another help text'] if helped != helps else []),
            *(['lost or changed its shebang'] if shebang(old) != shebang(new) else []),
            *(f'{what} the marker "{marker}" on: {code or "a line of its own"}' for what, (code, marker) in moved)]


def changed(root, base):
    rows = git(root, 'diff', '--raw', '--no-renames', '-z', base).decode().split('\0')
    for about, path in zip(rows[::2], rows[1::2]):
        was, now, _, _, status = about.lstrip(':').split()
        yield path, {'A': 'was added', 'D': 'was deleted'}.get(status, '' if was == now else 'changed its file mode')
    for path in git(root, 'ls-files', '--others', '--exclude-standard', '-z').decode().split('\0'):
        if path:
            yield path, 'was added'


def check(root, base):
    left = git(root, 'merge-base', base, 'HEAD').decode().strip()
    compared, skipped, problems = [], [], []
    for path, state in changed(root, left):
        old = b'' if state == 'was added' else git(root, 'show', f'{left}:{path}')
        new = (root / path).read_bytes() if (root / path).is_file() else b''
        if not (path.endswith('.py') or PYTHON.match(old) or PYTHON.match(new)):
            skipped.append(path)
        elif state:
            problems += [f'{path} {state}'] if path not in OWN else []
        else:
            compared.append(path)
            problems += [f'{path} {d}' for d in differences(old, new)]
    return compared, skipped, problems


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('base', nargs='?', default='origin/main')
    compared, skipped, problems = check(ROOT, p.parse_args(argv).base)
    print(*(f'not compared: {f}' for f in skipped), *problems,
          f'{"FAILED" if problems else "OK"}: {len(compared)} files compared', sep='\n')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
