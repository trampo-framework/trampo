#!/usr/bin/env python3
import os
import re
from pathlib import Path

import checks
import common

# what the runtime loads from any folder, by its documentation: code.claude.com/docs/en/memory and /en/claude-directory
RUNTIME = ('CLAUDE.md', 'CLAUDE.local.md', 'AGENTS.md', '.claude', '.mcp.json')
# its name alone makes the folder that holds it a workspace
WORKSPACE = 'workspace.yaml'
STEERS = 'a file that would steer a later session (its instructions, or a second workspace.yaml)'
TEAM_RULES = 'constitution.md'
WORKERS_WRITE = ('sessions', 'telemetry/events', '.trampo')
SCOPED_RULE = re.compile(r'(?ms)\A---\n(?:(?!^---).)*^paths:')
IMPORT = re.compile(r'(?<!\S)@((?:\\ |[^\s\\])+)')
CODE_SPAN = re.compile(r'(`+)(?!`).+?(?<!`)\1(?!`)')
# the runtime's own limit on imports of imports
IMPORT_HOPS = 4


def imports_of(ws, f):
    there = common.real(ws, f.relative_to(ws).as_posix())
    text = CODE_SPAN.sub('', checks.plain(there.read_text(encoding='utf-8', errors='ignore'))) if there else ''
    paths = (Path(os.path.normpath(f.parent / os.path.expanduser(n.replace('\\ ', ' ')))) for n in IMPORT.findall(text))
    return {p for p in paths if ws in p.parents and not p.is_dir()}


def loaded_by_itself(ws, files):
    known, rules = set(files), ws / '.claude' / 'rules'
    # the runtime reads AGENTS.md by itself only where there is no CLAUDE.md
    top = known & {ws / 'CLAUDE.md', ws / '.claude' / 'CLAUDE.md'} or known & {ws / 'AGENTS.md'}
    return top | {f for f in known if rules in f.parents and f.suffix == '.md'
                  and not SCOPED_RULE.match(f.read_text(encoding='utf-8', errors='ignore'))}


def imported(ws, starts):
    found = level = set(starts)
    for _ in range(IMPORT_HOPS):
        level = {p for f in level for p in imports_of(ws, f)} - found
        found = found | level
    return found


def any_case(name):
    # a disk that ignores case loads the file in any case
    return ''.join(f'[{c.lower()}{c.upper()}]' if c.isalpha() else c for c in name)


PATTERNS = [f'**/{any_case(n)}' for n in (*RUNTIME, WORKSPACE)]


def literal(path):
    return re.sub(r'([\\\[\]*?])', r'\\\1', str(path))


def deny_write(record, *others):
    # a path written from the workspace's top would otherwise land in a second sessions folder that nobody reads
    named = [f'{record}/{n}' for n in (*RUNTIME, 'sessions')]
    # Linux blocks a missing folder whole for a name in it, and leaves an empty file at a denied name while a command runs
    return [*named, *(f'{top}/{p}' for top in (record, *others) for p in PATTERNS)]


def edit_rules(record):
    # the runtime's own file tools run outside the sandbox
    return [f'Edit(/{literal(record)}/{p})' for p in (*RUNTIME, 'sessions/**', *PATTERNS)]


def excludes(ws):
    # a moved folder passes a write denial
    return [f'{literal(ws)}/{d}/**' for d in WORKERS_WRITE]


# the same for the team's own settings, which every copy of the workspace shares whatever its folder
SHARED_EXCLUDES = [f'**/{d}/**' for d in WORKERS_WRITE]


def planted(top):
    names, found = {n.casefold() for n in (*RUNTIME, WORKSPACE)}, []
    for folder, dirs, files in os.walk(top):
        for name in [*files, *(d for d in dirs if d.casefold() == WORKSPACE or os.path.islink(os.path.join(folder, d)))]:
            f = Path(folder, name)
            rel = f.relative_to(top)
            # a Linux sandbox leaves an empty file where it denies a name
            if names & {p.casefold() for p in rel.parts} and (name.casefold() == WORKSPACE or f.is_symlink() or f.stat().st_size):
                found.append(rel.as_posix())
    return sorted(found)
