#!/usr/bin/env python3
"""Which gate a yes opens: the first gated act that uses it decides, for each subject it names."""
import json
import os
import re

import approval
import common
import event
from untrusted import shown

# in the ledger it marks the records this rule reads: one of an older version binds nothing
MARK, FIRST = 'one_gate', 'first-gate'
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


def first_record(ws, yes, key):
    return common.proof_dir(ws) / FIRST / approval.sha(json.dumps([*which(yes), str(key).strip().casefold()]))


def keep_first(ws, line):
    # the times in the ledger are only what a line says, so the hook writes down once which gate used the yes first
    if not line.get(MARK):
        return
    f = first_record(ws, line, line.get('key'))
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, 'x', encoding='utf-8') as fh:
            fh.write(str(line.get('gate')))
    except (OSError, ValueError):
        pass


def first_gate(ws, yes, key, on_disk, pending=()):
    # None when no gate used the yes; without its record several gates leave none of them first
    held = common.read_record(first_record(ws, yes, key))
    if held:
        return held
    # another workspace this session ran in keeps its own record of the same yes
    beside = [] if on_disk else filter(None, (common.read_record(first_record(w, yes, key)) for w in common.seen_in(common.SITTING)))
    gates = list(dict.fromkeys(on_disk)) or list(beside)[:1] or list(pending)[:1]
    return gates[0] if len(gates) == 1 else 'several, with no record of the first' if gates else None


def gate_problem(text, gate, key, first):
    if gate in SAYS and not names_gate(text, gate, key):
        return f'a yes to this says "{"without QA" if gate == event.SKIP_GATE else "validate"}"'
    if first and first != gate and gate != event.MERGE_GATE and not names_gate(text, gate, key):
        return f'that yes was used for another gate already ("{shown(first, 60)}"), and one yes opens one gate'
    return None


def marked(ws, key):
    events, _ = common.read_events(ws, common.ledger_files(ws), (MARK.encode(),))
    return [e for e in events if e.get('ev') == 'approve' and e.get(MARK) and approval.same(e.get('key'), key)]


def borrowed(ws, e, text, at):
    # `at` is when the yes was given: from this rule's first hook on, a record without the mark is held to it too
    gate, key = e.get('gate'), str(e.get('key') or '')
    if e.get('validates') and key not in approval.validates(text, key):
        return f'the message it points to validates nothing named {shown(key, 60)}'
    since = approval.when({'at': common.read_record(common.proof_dir(ws) / approval.RULE_SINCE)})
    if not e.get(MARK) and not 0 < since < at < float('inf'):
        return None
    return gate_problem(text, gate, key, first_gate(ws, e, key, [x.get('gate') for x in marked(ws, key) if which(x) == which(e)]))


def reader(ws, gate, key, path, pending):
    # why a yes does not open this gate, or None; the ledger is read once for all the yeses of one ask
    used = []

    def why(yes, text):
        if path and elsewhere(text, path, key):
            return f'that yes names another path than {shown(path, 200)}'
        if not used:
            used.extend((marked(ws, key), [e for e in pending if e.get(MARK) and approval.same(e.get('key'), key)]))
        return gate_problem(text, gate, key, first_gate(ws, yes, key, *([e.get('gate') for e in lines if which(e) == which(yes)] for lines in used)))
    return why
