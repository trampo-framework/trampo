#!/usr/bin/env python3
"""The rule book: the rules of a findings setup, decided mechanically over the fields of each finding row.

  findings_rules.py WORKSPACE SETUP ROWS
                     what each finding in ROWS (a file of rows as the findings slot prints them) would get from the rules
                     of findings/SETUP.yaml: a settle under an agreed rule, a dry match, or a person. It calls no slot.

A rule in the setup as the team agreed it (findings_setup.agreed) is approved, and its approver is the one the record of
that agreement names. It settles, unattended and through the findings slot, each open finding it matches, for its
`days:`, and the agent's ledger gets a `settle` line for each, naming the rule, the approver, the finding (`refs`) and
the expiry. A rule only in this copy runs dry: the ledger gets the count of what it would settle, and nothing is written. A rule settles only an
open finding at a rank the setup acts on, from a source classed in, platform or narrow (narrow at critical only), that
no protect condition holds for, in the agreed setup and in this copy. What no rule settles goes to a person.
"""
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import common
import findings_setup
import severity
import slot

ACTED = ('in', 'platform', 'narrow')


def value(v):
    return json.dumps(v) if isinstance(v, bool) else str(v)


def holds(tests, finding, unknown):
    """Whether each field test holds on the finding; a field it lacks, or holds empty, counts as `unknown`."""
    return all(value(finding[f]) in values if finding.get(f) not in (None, '') else unknown for f, values in tests.items())


def open_to(setup, finding):
    """Whether any rule of this setup may settle the finding at all."""
    cls = findings_setup.source_class(setup, finding.get('source'))
    return (finding.get('status') == 'open' and finding.get('rank') in setup['ranks'] and cls in ACTED
            and (cls != 'narrow' or finding.get('rank') == 'critical')
            and not any(holds(c, finding, True) for c in setup['protect']))


def decide(setup, approved, finding, today):
    """{'outcome': 'settle', 'rule', 'approver', 'expires'} under a rule the team agreed, {'outcome': 'dry', 'rule'} under
    a rule only in this copy, or None for a person. `setup` is this copy, `approved` the agreed one with its `approver`;
    with no agreed setup, or none naming an approver, every rule runs dry."""
    approved = approved if approved and approved.get('approver') else None
    if approved and open_to(approved, finding) and open_to(setup, finding):
        for rule in approved['rules']:
            if holds(rule['when'], finding, False):
                return {'outcome': 'settle', 'rule': rule['id'], 'approver': approved['approver'],
                        'expires': (today + timedelta(days=rule['days'])).isoformat()}
    if open_to(setup, finding):
        agreed_rules = approved['rules'] if approved else []
        for rule in setup['rules']:
            if rule not in agreed_rules and holds(rule['when'], finding, False):
                return {'outcome': 'dry', 'rule': rule['id']}
    return None


def line(ws, sid, kind, **fields):
    """One settle line on the ledger `sid`: the one place this event is written, as event.OWN_WRITER says. The path, so
    the tick shares it."""
    common.append(ws, sid, {'kind': kind, 'ev': 'settle', **fields})
    return Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl'


def settled(ws, args, today):
    """Why the findings slot did not settle a finding as `settle <id> <rule> <approver> <expires>` asks, or ''."""
    why = slot.settle_refusal(args, today) or common.path_problem(ws, 'slots/findings')
    if why:
        return why
    prog = Path(ws) / 'slots' / 'findings'
    try:
        r = subprocess.run([str(prog), 'settle', *args], cwd=ws, capture_output=True, text=True, errors='replace', timeout=60,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f'the findings slot did not answer ({type(e).__name__})'
    if r.returncode:
        return f'the findings slot answered exit {r.returncode}'
    rows, why = slot.finding_rows('settle', r.stdout, time.time(), {}, set())
    back = [[row.get(f) for f in ('id', 'rule', 'approver', 'expires', 'status')] for row in rows or []]
    return why or ('' if back == [[*args, 'settled']] else 'the findings slot did not read it back settled as asked')


def apply(ws, log, setup, approved, rows, today):
    """Settle what the agreed rules settle and count what the rules only in this copy would, each as `log(**fields)`: (the
    rows left for a person, {finding id: why its rule did not settle it} for each settle the slot refused). A settle's
    line is logged as soon as the slot reads it back, so a tick stopped partway leaves no settle unrecorded."""
    dry, left, refused = Counter(), [], {}
    for row in rows:
        d = decide(setup, approved, row, today)
        if d and d['outcome'] == 'settle':
            why = settled(ws, [row['id'], d['rule'], d['approver'], d['expires']], today)
            if not why:
                log(rule=d['rule'], approver=d['approver'], refs=[row['id']], expires=d['expires'])
                continue
            refused[row['id']] = f"its rule {d['rule']} did not settle it: {why}"
        elif d:
            dry[d['rule']] += 1
        left.append(row)
    for rule, n in dry.items():
        log(rule=rule, dry=n)
    return left, refused


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    ws, name, rows_file = argv
    setup, why = findings_setup.read(ws, name)
    if why:
        print(f'findings/{name}.yaml is not used: ' + '; '.join(why), file=sys.stderr)
        return 2
    try:
        text = Path(rows_file).read_text(encoding='utf-8')
    except (OSError, ValueError) as e:
        print(f'{rows_file} cannot be read ({type(e).__name__})', file=sys.stderr)
        return 2
    rows, why = slot.finding_rows('list', text, time.time(), severity.table(ws), set())
    if why:
        print(f'{rows_file} cannot be used: {why}', file=sys.stderr)
        return 1
    approved, today = findings_setup.agreed(ws, name)[0], datetime.now(timezone.utc).date()
    for row in rows:
        print(json.dumps({'id': row['id'], **(decide(setup, approved, row, today) or {'outcome': 'person'})}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
