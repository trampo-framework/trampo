#!/usr/bin/env python3
"""Which gate a yes opens: the first gated act that uses it decides, for each subject it names."""
import os
import re

import approval
import common
import event
from untrusted import shown

# in the ledger it marks the records this rule reads: one of an older version binds nothing
MARK = 'one_gate'
SAYS = {event.OWNER_GATE: 'validat(?:e|es|ed|ing|ion)',
        event.SKIP_GATE: r'(?:(?:without|skip)\s+(?:the\s+)?QA|QA\s+(?:is\s+|was\s+)?skipped)(?=\s*(?:$|[,.;:!)]|(?:and|please|for|this|now|as|today)\b))'}
LINES = {event.OWNER_GATE: ('Yes, validate {}', 'Approved {}: validate'), event.SKIP_GATE: ('Yes, close {} as done without QA', 'Approved {}: close it, QA skipped')}


def names_gate(text, gate, key):
    name = SAYS.get(gate) or r'\s+'.join(map(re.escape, re.sub(re.escape(common.AGAIN).replace(r'\{\}', r'\d+') + '$', '', str(gate)).split()))
    said, once = re.compile(rf'(?<![\w./-]){name}(?![\w/-]|\.\w)', re.I), bool(re.fullmatch(f'without|skip|skipped|QA|{name}', key, re.I))
    return any(said.search(re.sub(rf'(?<![\w-]){re.escape(key)}(?![\w-])', ' ', s, count=once, flags=re.I)) and approval.verdict(s, key) == 'yes'
               for line in approval.own_words(text).split('\n') for s in approval.SENTENCE.split(line))


def line_for(gate, key):
    if gate == event.MERGE_GATE:
        return None
    lines = [line.format(key) for line in LINES.get(gate, ('Yes, go ahead with {}', 'Approved {}', '{} approved', 'For {}: yes'))]
    return next((line for line in lines if approval.verdict(line, key) == 'yes' and (gate not in SAYS or names_gate(line, gate, key))), None)


def such_as(gate, key):
    line = line_for(gate, key)
    return f', such as "{line}"' if line else ''


def which(yes):
    return ('ref', str(yes.get('ref'))) if yes.get('via') == 'bridge' else (str(yes.get('msg_sha')), str(yes.get('msg_at') or ''))


def paths_named(text, path):
    # for each path in the text that ends with this file's name, whether it is this path
    name = re.escape(os.path.basename(path))
    if re.search(rf"""(?<![^\s"'`(<\[]){re.escape(path)}(?![\w-]|\.\w)""", text):
        return [True]
    found = []
    for m in re.finditer(rf"""[^\s"'`(<\[]*/{name}(?![\w-]|\.\w)""", text, re.I):
        said, in_front = os.path.expanduser(m[0]), text[:m.start()].split('\n')[-1].split(' ')[-2:]
        found.append(os.path.realpath(said) == os.path.realpath(path) if said.startswith('/') else
                     not any('/' in w or '\\' in w for w in in_front) and path.endswith('/' + said.removeprefix('./')))
    return found


def elsewhere(text, path, key):
    said = approval.own_words(text, lambda quoted: approval.verdict(quoted.strip('"\u201c\u201d'), key) == 'yes')
    agreeing = [s for line in said.split('\n') for s in approval.SENTENCE.split(line) if approval.verdict(s, key) == 'yes']
    named = [here for s in agreeing for here in paths_named(s, path)] or paths_named(said, path)
    return bool(named) and not any(named)


def reader(ws, gate, key, path, pending):
    # why a yes does not open this gate, or None; the ledger is read once for all the yeses of one ask
    used = []

    def why(yes, text):
        if gate in SAYS and not names_gate(text, gate, key):
            return f'a yes to this says "{"without QA" if gate == event.SKIP_GATE else "validate"}"'
        if path and elsewhere(text, path, key):
            return f'that yes names another path than {shown(path, 200)}'
        if not used:
            events, _ = common.read_events(ws, common.ledger_files(ws), (MARK.encode(),))
            used.append([e for e in [*events, *pending] if e.get(MARK) and approval.same(e.get('key'), key)])
        gates = [e.get('gate') for e in used[0] if which(e) == which(yes)]
        if gates and gate not in gates and gate != event.MERGE_GATE and not names_gate(text, gate, key):
            return f'that yes was used for another gate already ("{shown(gates[0], 60)}"), and one yes opens one gate'
        return None
    return why
