#!/usr/bin/env python3
"""A findings setup: findings/<name>.yaml, a control file the team keeps, saying what a findings agent acts on.

  sources:      each source the findings slot lists, under its class
    in:         acted on
    platform:   backs more than one product: acted on, and its items say so
    narrow:     only critical findings, and only when narrow_when holds
    retired:    counted, never made an item, until a person moves it
    out:        never touched
  narrow_when:  the sentence a narrow source's finding must meet; needed once any source is narrow
  later:        sources, each also classed under sources:, that take no worker or draft while a finding from any other
                source the setup acts on still waits; optional
  ranks:        the ranks acted on, from the one scale (severity.RANKS)
  guards:       what the agent never does whatever a rule says, from GUARDS
  proof:        one of the proof shapes (common.PROOF_SHAPES): a finding's worker gets the core's brief for it
                (`proof_brief`) and the team's own method, findings/<name>.md, when it keeps one (`method`)
  output:       item, ask or report
  report:       the file under reports/ a report output writes; needed for one
  interval:     minutes between runs
  cap:          at most this many findings taken up in one run
  rules:        each `- id:` a rule: `when:` the field tests a finding must meet, `reason:`, and `days:` it stays settled
  protect:      each `- ` a condition, field tests as in `when:`, under which no rule settles a finding

A field test is one line, `field: value` or `field: [value, value]`, over a field the findings slot's rows carry. A
rule matches only when every field it tests is on the finding and holds; in protect, a field the finding lacks counts
as holding, so unknown protects. findings_rules.py decides with them.

A list is one `- name` per line, or one line of names split by commas. A source the slot lists and the setup classes
nowhere is unmapped: counted, never touched, and told to a person once until it is classed. A setup that fails any check
is not used at all.
"""
import re
from pathlib import Path

import approval
import common
import severity
from slot import FIELD, NAME, SETTLE_DAYS, plain
from untrusted import shown

CLASSES = ('in', 'platform', 'narrow', 'retired', 'out')
UNMAPPED = 'unmapped'
GUARDS = {'no-major-upgrade': "a change of major version waits for a person's yes",
          'no-production': 'never reads or changes production',
          'no-source-writes': "its only write to where the findings come from is an approved rule's settle through the slot: "
                              'no ignore file, setting or other write',
          'no-item-work': 'drafts items and never works one'}
OUTPUTS = ('item', 'ask', 'report')
NEEDED = ('sources', 'ranks', 'guards', 'proof', 'output', 'interval', 'cap')
KEYS = (*NEEDED, 'narrow_when', 'later', 'rules', 'protect', 'report')
RULE_KEYS = ('id', 'when', 'reason', 'days')
INSTRUCTION_FILES = ('claude.md', 'claude.local.md', 'agents.md', 'skill.md')


def items(value):
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [x.strip().strip('"\'') for x in str(value or '').strip().strip('[]').split(',') if x.strip()]


def entries(text, key, problems):
    """The list under the top-level `key:`: each `- ` opens an entry of `name: value` lines, and a name with no value opens
    a map of the lines indented under it."""
    out, inside, dash, sub = [], False, None, None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split(' #', 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        depth, body = len(line) - len(line.lstrip()), line.strip()
        if not depth:
            name, _, rest = line.partition(':')
            inside = name.strip() == key
            if inside and rest.strip() not in ('', '[]'):
                problems.append(f'{key}: holds one entry per line, each opening with "- "')
            continue
        if not inside:
            continue
        if body.startswith('- ') and dash in (None, depth):
            out.append({})
            dash, sub, body = depth, None, body[2:].strip()
            depth += 2
        col = (dash or 0) + 2
        nested = bool(sub) and depth > col
        name, colon, value = (x.strip() for x in body.partition(':'))
        if not (out and colon and name and (depth == col or nested)):
            problems.append(f'line {n} of {key}: is not a "name: value" line of an entry; a list is written [a, b]')
            continue
        into = out[-1][sub] if nested else out[-1]
        if name in into:
            problems.append(f'{shown(name, 40)!r} is given twice in one entry of {key}:')
        elif not (nested or value):
            into[name], sub = {}, name
        else:
            into[name], sub = value, sub if nested else None
    return out


def report_problem(rel):
    """Why a setup's report: path is not a file the agent may write, or None. Only a file under reports/: anywhere else a
    session may read it as instructions, and no list of such places stays complete. Inside reports/, a runtime still
    loads its instruction file names and dot folders from any folder it works in."""
    path = Path(rel)
    if path.is_absolute() or '..' in path.parts or len(path.parts) < 2 or path.parts[0] != 'reports':
        return f'report: {shown(rel, 80)} is not under reports/; it names a file there, such as reports/findings.md'
    if path.name.casefold() in INSTRUCTION_FILES or any(part.startswith('.') for part in path.parts[1:]):
        return (f'report: {shown(rel, 80)} names a file a session reads as instructions; name it something else, '
                'such as reports/findings.md')
    return None


def tests(table, what, problems):
    """{field: [values]} of one set of field tests, each field a name the slot's rows may carry and each value plain."""
    if not isinstance(table, dict) or not table:
        problems.append(f'{what} tests no field: each test is a line `field: value` or `field: [value, value]`')
        return {}
    out = {}
    for field, raw in table.items():
        values = items(raw) if isinstance(raw, str) else []
        if not FIELD.fullmatch(field):
            problems.append(f'{shown(field, 40)!r} in {what} is not a field name: 1 to 40 small letters, digits and _')
        elif not values:
            problems.append(f'the test of {field} in {what} names no value')
        problems += [f'{shown(v, 40)!r} in {what} is not a plain value a row could hold' for v in values if not plain(field, v)]
        out[field] = values
    return out


def rules_of(text, problems):
    rules, seen = [], set()
    for e in entries(text, 'rules', problems):
        rid = e.get('id') if isinstance(e.get('id'), str) else ''
        what = f'rule {shown(rid, 40)!r}' if rid else 'a rule'
        problems += [f'{shown(k, 40)!r} is not a key of a rule: one of {", ".join(RULE_KEYS)}' for k in e if k not in RULE_KEYS]
        problems += [f'{what} has no {k}:' for k in RULE_KEYS if e.get(k) in (None, '', {})]
        problems += [f'{what} has {k}: over several lines, and it is one value' for k in ('id', 'reason', 'days')
                     if isinstance(e.get(k), dict) and e[k]]
        if rid and not NAME.fullmatch(rid):
            problems.append(f'{shown(rid, 40)!r} is not a rule id: 1 to 40 small letters, digits and dashes, a letter first')
        if rid in seen:
            problems.append(f'rule id {shown(rid, 40)!r} is used twice: each rule has its own')
        seen.add(rid)
        days = str(e.get('days') or '')
        if days and not (re.fullmatch(r'\d{1,3}', days) and 1 <= int(days) <= SETTLE_DAYS):
            problems.append(f'{what} has days: {shown(days, 20)}, and it is a whole number from 1 to {SETTLE_DAYS}')
        when = tests(e['when'], f'{what} when:', problems) if e.get('when') else {}
        rules.append({'id': rid, 'when': when, 'reason': str(e.get('reason') or ''), 'days': int(days) if days.isdigit() else 0})
    return rules


def parse(text):
    """(setup, []) when the text passes every check, else (None, every reason it cannot be used)."""
    head = common.parse_yaml(text)
    problems = [f'it has no {k}:' for k in NEEDED if head.get(k) in (None, '')]
    problems += [f"{shown(k, 40)!r} is not a key of a setup: one of {', '.join(KEYS)}" for k in head if k not in KEYS]
    rules = rules_of(text, problems)
    protect = [tests(e, 'a protect condition', problems) for e in entries(text, 'protect', problems)]
    raw = head.get('sources')
    if raw not in (None, '') and not isinstance(raw, dict):
        problems.append(f"sources: holds one line per class ({', '.join(CLASSES)}), each with its sources")
    sources = {}
    for cls, names in (raw.items() if isinstance(raw, dict) else ()):
        if cls not in CLASSES:
            problems.append(f"{shown(cls, 40)!r} is not a class: one of {', '.join(CLASSES)}")
            continue
        for s in items(names):
            if sources.setdefault(s, cls) != cls:
                problems.append(f'{shown(s, 80)!r} is under both {sources[s]} and {cls}: a source has one class')
    later = items(head.get('later'))
    problems += [f'{shown(s, 80)!r} is under later: and classed nowhere under sources:' for s in later if s not in sources]
    narrow_when = str(head.get('narrow_when') or '').strip()
    if 'narrow' in sources.values() and not narrow_when:
        problems.append('a source is narrow and narrow_when: is empty: a narrow source is acted on only when that sentence holds')
    ranks, guards = items(head.get('ranks')), items(head.get('guards'))
    if head.get('ranks') not in (None, '') and not ranks:
        problems.append('ranks: names no rank')
    problems += [f"{shown(r, 40)!r} is not a rank: one of {', '.join(severity.RANKS)}" for r in ranks if r not in severity.RANKS]
    problems += [f"{shown(g, 40)!r} is not a guard: one of {', '.join(GUARDS)}" for g in guards if g not in GUARDS]
    proof, output = str(head.get('proof') or ''), str(head.get('output') or '')
    if proof and proof not in common.PROOF_SHAPES:
        problems.append(f"{shown(proof, 40)!r} is not a proof: one of {', '.join(common.PROOF_SHAPES)}")
    if output and output not in OUTPUTS:
        problems.append(f"{shown(output, 40)!r} is not an output: one of {', '.join(OUTPUTS)}")
    report = str(head.get('report') or '').strip()
    if output == 'report' and not report:
        problems.append('it has output: report and no report: naming the file the findings go in')
    why = report_problem(report) if report else None
    problems += [why] if why else []
    for k in ('interval', 'cap'):
        v = head.get(k)
        if v not in (None, '') and not (isinstance(v, int) and v > 0):
            problems.append(f'{k}: is {shown(str(v), 20)}, and it is a whole number above 0')
    if problems:
        return None, problems
    return {'sources': sources, 'later': later, 'narrow_when': narrow_when, 'ranks': ranks, 'guards': guards, 'proof': proof,
            'output': output, 'report': report, 'interval': head['interval'], 'cap': head['cap'], 'rules': rules,
            'protect': protect}, []


def names(ws):
    return sorted(f.stem for f in (Path(ws) / 'findings').glob('*.yaml'))


def misnamed(name):
    if not NAME.fullmatch(str(name)):
        return [f'"{shown(name, 60)}" is not a setup name: 1 to 40 small letters, digits and dashes, a letter first']
    return []


def agreed(ws, name):
    """(setup, []) of findings/<name>.yaml as the team agreed it, never the copy here, else (None, every reason it cannot
    be used). What a findings agent acts on. The setup carries `approver`: the one the record of that agreement names, or
    None when none does, and then no rule settles anything."""
    if misnamed(name):
        return None, misnamed(name)
    rel = f'findings/{name}.yaml'
    text = approval.approved_text(ws, rel)
    if not text.strip():
        return None, [f'{rel} has no copy the team agreed']
    setup, why = parse(text)
    return ({**setup, 'approver': approval.approver(ws, rel)} if setup else None), why


def read(ws, name):
    """(setup, []) of findings/<name>.yaml as it stands here, else (None, every reason it cannot be used)."""
    rel = f'findings/{name}.yaml'
    if misnamed(name):
        return None, misnamed(name)
    why = common.path_problem(ws, rel)
    if why:
        return None, [why]
    try:
        text = (Path(ws) / rel).read_text(encoding='utf-8')
    except (OSError, ValueError):
        return None, [f'{rel} cannot be read here']
    return parse(text)


def proof_brief(shape):
    """The core's brief for a proof shape (common.PROOF_SHAPES): how a read worker proves a finding that way."""
    return (Path(__file__).resolve().parent.parent / 'findings' / 'proofs' / f"{shape.replace(' ', '-')}.md").read_text(encoding='utf-8')


def about_code(setup):
    """Whether the setup's findings are about code, whose changes are versions of packages: a reproduction or a test first
    proof. Any other proof shape is about something else, and its worker is told nothing of versions."""
    return setup['proof'] in ('reproduction', 'test first')


def method(ws, name):
    """The team's own method beside its setup, findings/<name>.md, as the team agreed it, or '' when it keeps none."""
    return approval.approved_text(ws, f'findings/{name}.md').strip()


def source_class(setup, source):
    return setup['sources'].get(str(source), UNMAPPED)


def unmapped(setup, listed):
    """The sources the slot lists that the setup classes nowhere, each once."""
    return sorted({str(s) for s in listed if source_class(setup, s) == UNMAPPED})


def unmapped_line(name, sources):
    """The one line a person is told of a setup's unmapped sources."""
    return (f"findings/{name}.yaml classes {len(sources)} of the findings slot's sources nowhere, so each is counted and never "
            f"touched until a person classes it under sources: {', '.join(shown(s, 80) for s in sources)}")
