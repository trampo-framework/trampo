#!/usr/bin/env python3
import argparse
import re
import sys
from pathlib import Path

import common

# workspace.yaml is a few kilobytes; a bigger one is not read whole by a step that runs before every part's skill
CAP = 1 << 20
NAME = re.compile(r'[a-z][a-z0-9-]{0,39}')


def listed(ws):
    # only `parts:` turns a part off: the older `modes:` never listed every part
    text = common.read_record(Path(ws) / 'workspace.yaml', cap=CAP)
    if text is None:
        return None
    try:
        cfg = common.parse_yaml(text)
    except Exception:  # a file the parser chokes on says nothing about the part
        return None
    names = common.listed(cfg, 'parts') if isinstance(cfg, dict) else []
    return names or None


def off(ws, part):
    if not NAME.fullmatch(part):
        return None
    names = listed(ws)
    if names is None:
        return None
    try:
        import setup
        if part not in setup.installed_parts() or part in setup.needs(names):
            return None
    except Exception:
        return None
    return (f'The {part} part is not turned on in this workspace: workspace.yaml lists the parts it uses under `parts:`, '
            f'and {part} is not there. Stop here. To use it, a person adds the line `  - {part}` under `parts:` in '
            'workspace.yaml; it is a control file, so an approver approves the change. Do not edit workspace.yaml yourself.')


def main(argv=None):
    p = argparse.ArgumentParser(description='Whether a workspace turned a part on.')
    p.add_argument('--ws', default='.')
    p.add_argument('verb', choices=['check'])
    p.add_argument('part')
    a = p.parse_args(argv)
    said = off(a.ws, a.part)
    if said:
        print(said)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
