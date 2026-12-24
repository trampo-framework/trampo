#!/usr/bin/env python3
from pathlib import Path

import run
from untrusted import shown

FILE_CAP = 200
HEAD = '| id | missing | items | owner | resume | status |\n| --- | --- | --- | --- | --- | --- |\n'


def folder(ws, name):
    return Path(ws) / 'sessions' / 'agents' / name


def table(head, rows):
    cells = [h.strip() for h in head.strip('|\n ').split('|')]
    return f"| {' | '.join(cells)} |\n| {' | '.join('---' for _ in cells)} |\n" + ''.join(
        f"| {' | '.join(run.cell(shown(c, 120)) for c in r)} |\n" for r in rows[:FILE_CAP])


def write(ws, name, files):
    out = []
    for leaf, text in files.items():
        f = folder(ws, name) / leaf
        if f.is_file() and f.read_text(encoding='utf-8') == text:
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding='utf-8')
        out.append(f)
    return out


def blockers(held, name):
    rows = sorted(held.values(), key=lambda b: (bool(b['cleared']), b['id']))
    return (f'# Blockers: {name}\n\nOne row per missing thing, never per finding.\n\n' + HEAD + ''.join(
        '| ' + ' | '.join(str(b[k]) for k in ('id', 'missing', 'items', 'owner', 'resume')) + ' | '
        + (f"cleared {b['cleared']}" if b['cleared'] else f"open {b['opened']}{' cause=' + b['cause'] if b.get('cause') else ''} ask={b['ask']}")
        + ' |\n' for b in rows))


def block(held, key, ask, now_day, log, cause=None, **cells):
    if key in held and not held[key]['cleared']:
        return False
    row = {k: run.cell(cells[k]) for k in run.CELLS}
    if len(' | '.join(row.values())) > run.REG_CAP:
        row['missing'] = row['missing'][:run.REG_CAP // 2]
    held[key] = {'id': max([b['id'] for b in held.values()] or [0]) + 1, **row, 'ask': ask, 'opened': now_day, 'cleared': '',
                 **({'cause': cause} if cause else {})}
    log('block', cause=cause or 'approval-gate', ask=ask, note=key)
    return True


def clear(held, key, now_day, log):
    if key not in held or held[key]['cleared']:
        return False
    held[key]['cleared'] = now_day
    log('clear', note=key)
    return True
