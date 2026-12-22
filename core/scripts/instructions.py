#!/usr/bin/env python3
"""What a later session loads from a workspace as its instructions, and the denials that keep a worker off it."""
import os
import re
from pathlib import Path

import checks
import common

# what the runtime loads from any folder, by its documentation: code.claude.com/docs/en/memory and /en/claude-directory
RUNTIME = ('CLAUDE.md', 'CLAUDE.local.md', 'AGENTS.md', '.claude', '.mcp.json')
TEAM_RULES = 'constitution.md'
# what the seeded CLAUDE.md imports and what the start hook says, all at the top of the workspace
OURS = (TEAM_RULES, 'memory.md', 'memory/shared/approval-gates.md')
IMPORT = re.compile(r'(?<!\S)@((?:\\ |[^\s\\])+)')
CODE_SPAN = re.compile(r'(`+)(?!`).+?(?<!`)\1(?!`)')
# the runtime's own limit on imports of imports
IMPORT_HOPS = 4


def imports_of(ws, f):
    """The paths inside the workspace one file imports, there yet or not; a folder or a pattern is never one."""
    there = common.real(ws, f.relative_to(ws).as_posix())
    text = CODE_SPAN.sub('', checks.plain(there.read_text(encoding='utf-8', errors='ignore'))) if there else ''
    named = (os.path.expanduser(n.replace('\\ ', ' ')) for n in IMPORT.findall(text) if not set(n) & set('*?['))
    paths = (Path(os.path.normpath(f.parent / n)) for n in named)
    return {p for p in paths if ws in p.parents and not p.is_dir()}


def imported(ws, starts):
    """The start files and what they import, followed as far as the runtime follows it."""
    found = level = set(starts)
    for _ in range(IMPORT_HOPS):
        level = {p for f in level for p in imports_of(ws, f)} - found
        found = found | level
    return found


def team_imports(ws):
    """What the workspace's own instruction files import, as paths from its top."""
    ws = Path(ws).resolve()
    starts = {ws / n for n in (*RUNTIME, '.claude/CLAUDE.md', '.claude/AGENTS.md')} | set((ws / '.claude' / 'rules').rglob('*.md'))
    return sorted(p.relative_to(ws).as_posix() for p in imported(ws, starts) - starts)


def any_case(name):
    """The name as a pattern in either letter case, since a new file on a disk that ignores case is loaded in any."""
    return ''.join(f'[{c.lower()}{c.upper()}]' if c.isalpha() else c for c in name)


def patterns():
    return [*(f'**/{any_case(n)}' for n in RUNTIME), *map(any_case, OURS)]


def deny_write(ws, record):
    """The sandbox's denials: plain names, all that Linux takes, then patterns for other folders and letter cases."""
    ws = Path(ws).resolve()
    # Linux blocks a missing folder whole for a name in it, and a worker's start makes only its record folder
    named = [f'{top}/{n}' for top in (ws, record) for n in RUNTIME] + [f'{ws}/{n}' for n in (*OURS, *team_imports(ws))]
    return list(dict.fromkeys([*named, *(f'{ws}/{p}' for p in patterns())]))


def edit_rules(ws):
    """The same files as rules for the runtime's own file tools, which run outside the sandbox."""
    ws = Path(ws).resolve()
    top = re.sub(r'([\\\[\]*?])', r'\\\1', str(ws))
    return [f'Edit(/{top}/{p})' for p in dict.fromkeys([*RUNTIME, *OURS, *team_imports(ws), *patterns()])]
