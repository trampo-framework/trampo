#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import common
from untrusted import DATA, shown

MAX_GAPS = 3
MIN_CRITERIA, MAX_CRITERIA, MAX_SIZE = 3, 5, 200
SURFACES = ('gate', 'approval', 'sandbox', 'path-check', 'untrusted-input', 'sign-in', 'access', 'public-endpoint', 'signed-in-endpoint')
PROVED = ('money', 'personal-data')
FULL = ('gate', 'approval', 'sandbox', 'path-check', 'sign-in', 'access', 'public-endpoint', 'money')
# the older surfaces are left out: a record written before the Area column must still pass
NAMED = ('sign-in', 'access', 'public-endpoint', 'money')
CARD = re.compile(r'[\w#][\w.#:-]*')
CELL = re.compile(r'(?<!\\)\|')
CLOSED_COMMENT = re.compile(r'<!--.*?-->')
OPEN_COMMENT = re.compile(r'\s*<!--')
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
SEPARATOR = re.compile(r':?-+:?')
SIZE = re.compile(r'(\d{1,3}(?:,\d{3})+|\d+)(?:\s*lines?)?', re.I)
PLACEHOLDER = re.compile(r'<[^<>]*>')
PLACEHOLDER_PART = re.compile(r'<\s*/?[^\W\d][^<>]*>|<[^\W\d][^<>]*')
EMPTY_WORDS = {'-', 'n/a', 'na', 'tbd', 'todo', 'none', '?'}
READ = {'goal list': 'Goal list', 'requirement-to-test map': 'Requirement-to-test map', 'misuse table': 'Misuse table'}
RANK = ('no-slice', 'no-requirement', 'no-test', 'misuse', 'oversize', 'criteria-count', 'no-size', 'touches-unknown')
WHO = {'no-slice': 'implementer', 'no-requirement': 'implementer', 'no-test': 'implementer', 'misuse': 'card author',
       'oversize': 'approver', 'criteria-count': 'implementer', 'no-size': 'implementer', 'touches-unknown': 'implementer'}


class Unreadable(Exception):
    pass


class Result:
    def __init__(self, code, gaps=(), reason='', security=(None, ())):
        self.code, self.gaps, self.reason = code, list(gaps), reason
        self.level, self.areas = security

    def lines(self):
        return self.verdict() + ([f'Security check: {self.level} ({", ".join(self.areas)})'] if self.areas else [])

    def verdict(self):
        if self.code == 0:
            return ['PASS']
        if self.code == 2:
            return [f'UNREADABLE: {self.reason}']
        return [f'GAPS ({len(self.gaps)}):'] + [f'{n}. {g["anchor"]} | answers: {g["who"]} | {g["question"]}'
                                                 for n, g in enumerate(self.gaps, 1)]

    def data(self):
        out = {'verdict': ('PASS', 'GAPS', 'UNREADABLE')[self.code], 'gaps': self.gaps, 'security': self.level}
        return {**out, 'reason': self.reason} if self.code == 2 else out


def cell(text):
    text = ''.join(c for c in unicodedata.normalize('NFKC', text) if unicodedata.category(c) != 'Cf').strip()
    return '' if PLACEHOLDER.fullmatch(text) or text.lower() in EMPTY_WORDS else text


def q(text, limit=80):
    return shown(text, limit).replace('"', "'")


def row_cells(line):
    line = line.strip()
    return [c.strip() for c in CELL.split(line[1:-1] if len(line) > 1 and line.endswith('|') else line[1:])]


def sections(text):
    out, twice, name, fence, state, comment = {'': []}, set(), '', None, 'before', False
    for line in text.splitlines():
        fenced = FENCE.match(line)
        if fence:
            if fenced and fenced.group(1)[0] == fence[0] and len(fenced.group(1)) >= fence[1] and not line.strip().strip(fence[0]):
                fence = None
            continue
        if comment:
            if '-->' not in line:
                continue
            line, comment = line.split('-->', 1)[1], False
        line = CLOSED_COMMENT.sub('', line)
        if OPEN_COMMENT.match(line):
            comment = True
            continue
        fenced = FENCE.match(line)
        if fenced:
            fence, state = (fenced.group(1)[0], len(fenced.group(1))), ('done' if state == 'in' else state)
        elif line.startswith('## '):
            name, state = line[3:].strip().lower(), 'before'
            if name in out:
                twice.add(name)
            out.setdefault(name, [])
        elif line.startswith('|'):
            if state != 'done':
                state = 'in'
                out[name].append(row_cells(line))
        elif state == 'in':
            state = 'done'
    for key, rows in out.items():
        if rows:
            out[key] = rows[:1] + rows[2:] if len(rows) > 1 and all(SEPARATOR.fullmatch(c) for c in rows[1]) else []
    return out, twice


def table(rows, heading, columns):
    if rows is None:
        raise Unreadable(f'no "## {heading}" heading')
    if not rows:
        raise Unreadable(f'the {heading} heading has no table')
    head = [c.lower() for c in rows[0]]
    missing = [c for c in columns if c.lower() not in head]
    if missing:
        raise Unreadable(f'the {heading} table has no {", ".join(missing)} column')
    return [{c: cell(r[head.index(c.lower())]) if head.index(c.lower()) < len(r) else '' for c in columns} for r in rows[1:]]


EDGE = '`*_"\'.,;:!?()[]'
KNOWN = SURFACES + PROVED + ('none',)
SESSION_CAP = 4 * 1024 * 1024
FIRM = re.compile(r'Touches: [\w-]+|bug item')


def words_of(text):
    text = re.sub(r'personal[\s_]+data', 'personal-data', text.lower())
    return [w for w in (w.strip(EDGE) for w in re.split(r'[\s,;]+', text)) if w]


def label_of(row):
    return ' '.join(words_of(cell(row[0]))) if row else ''


def touch_words(secs):
    words, seen = [], False
    for row in secs[''][1:]:
        if label_of(row) == 'touches':
            seen = True
            words += words_of(' '.join(row[1:])) or ['?']
    return words if seen else None


def security(words):
    if words is None or any(w not in KNOWN for w in words):
        return None, ()
    areas = [w for w in dict.fromkeys(words) if w != 'none']
    full = [w for w in areas if w in FULL]
    return ('full', full) if full else ('light', areas) if areas else ('none', ())


def facts(ws, card):
    try:
        rel = f'sessions/{card}/session.md'
        if not CARD.fullmatch(str(card)) or common.path_problem(ws, rel):
            return None
        text = common.read_record(Path(ws) / rel, SESSION_CAP)
        if text is None:
            return None
        secs, _ = sections(text)
    except OSError:
        return None
    kinds = [words_of(cell(' '.join(row[1:]))) for row in secs[''][1:] if label_of(row) == 'kind']
    return touch_words(secs), ([w for k in kinds for w in k] if any(kinds) else [] if kinds else None)


def unknown(words):
    import mask
    word, text = next(w for w in words if w not in KNOWN), ' '.join(words)
    return f'{q(word, 40) if mask.mask(text) == text else "a word in the field"} is not a known word'


def reason_of(touches, kind):
    for word in touches or []:
        if word in SURFACES + PROVED:
            return f'Touches: {word}'
    for word in touches or []:
        if word not in KNOWN:
            return f'Touches: {unknown(touches)} ({", ".join(KNOWN)})'
    if any(w.startswith('bug') or w == 'defect' for w in kind or []):
        return 'bug item'
    return 'Kind is not set' if kind == [] else None


def snapshot_path(ws, item):
    return common.proof_dir(ws) / 'card-check' / (re.sub(r'[^\w.-]', '', str(item)) + '.json')


def shaped(got):
    def words(v):
        return v is None or isinstance(v, list) and all(isinstance(w, str) for w in v)
    return (('code' not in got or type(got['code']) is int and got['code'] in (0, 1, 2))
            and words(got.get('touches')) and words(got.get('kind')) and words(got.get('reasons'))
            and ('firm' not in got or isinstance(got['firm'], str) and bool(FIRM.fullmatch(got['firm']))))


def state_of(ws, item):
    try:
        got = json.loads(common.read_record(snapshot_path(ws, item)) or '')
    except ValueError:
        return {}
    return got if isinstance(got, dict) and shaped(got) else {}


def snapshot_of(ws, item):
    got = state_of(ws, item)
    return got if 'code' in got else None


def put_state(ws, item, state):
    # a state written with a snapshot must not lack the reason the snapshot shows
    firm = reason_of(state.get('touches'), state.get('kind'))
    if not FIRM.fullmatch(str(state.get('firm') or '')) and firm and FIRM.fullmatch(firm):
        state = {**state, 'firm': firm}
    common.write_record(snapshot_path(ws, item), json.dumps(state))


def ratchet(ws, item):
    # only rises: the worker writes the record, and lowering Touches or Kind later must not lift a proof
    state = state_of(ws, item)
    if FIRM.fullmatch(str(state.get('firm') or '')):
        return state['firm']
    reason = reason_of(state.get('touches'), state.get('kind'))
    if not (reason and FIRM.fullmatch(reason)):
        got = facts(ws, item)
        reason = reason_of(*got) if got else None
    if reason and FIRM.fullmatch(reason):
        put_state(ws, item, {**state, 'firm': reason})
        return reason
    return None


def trusted():
    # a worker could set a result for an item it does not work on, from a record it has written
    import telemetry
    return not telemetry.in_worker()


def snapshot(ws, item):
    kept = snapshot_of(ws, item)
    if kept:
        ratchet(ws, item)
        return kept
    r = _check(ws, item)
    got = facts(ws, item)
    ratchet(ws, item)
    snap = {'code': r.code, 'reasons': [g['kind'] for g in r.gaps] or ([r.reason] if r.reason else []),
            'touches': got[0] if got else None, 'kind': got[1] if got else None,
            'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    if r.code != 2 and trusted():
        put_state(ws, item, {**state_of(ws, item), **snap})
    return snap


def mutation_reason(ws, card):
    firm = ratchet(ws, card)
    if firm:
        return firm
    got = facts(ws, card)
    return reason_of(*got) if got else None


def has_area(misuse):
    return 'area' in [c.lower() for c in misuse[0]]


def covered(misuse):
    if not has_area(misuse):
        return set()
    rows = table(misuse, 'Misuse table', ['Area', 'Who', 'Input they control', 'What the code must refuse', 'Test'])
    return {w for r in rows if all(r.values()) for w in words_of(PLACEHOLDER_PART.sub(' ', r['Area']))}


def gaps_of(text):
    secs, twice = sections(text)
    for key, title in READ.items():
        if key in twice:
            raise Unreadable(f'two "## {title}" headings: keep one')
    if 'goal list' not in secs:
        raise Unreadable('no "## Goal list" heading')
    goal = table(secs['goal list'], 'Goal list', ['Slice', 'Requirement', 'Criteria', 'Expected size'])
    goal = [r for r in goal if any(r.values())]
    tests = secs.get('requirement-to-test map')
    tests = table(tests, 'Requirement-to-test map', ['Requirement', 'Test']) if tests else []
    found = []

    def gap(kind, anchor, question):
        found.append({'kind': kind, 'anchor': anchor, 'who': WHO[kind], 'question': question})

    if not goal:
        gap('no-slice', 'Goal list', 'Which vertical slices does the card cut into? The goal list has none.')
    wanted = []
    for n, row in enumerate(goal, 1):
        name, where = q(row['Slice']), f'Goal list, row {n}'
        count = len([c for c in row['Criteria'].split(';') if c.strip()])
        if not MIN_CRITERIA <= count <= MAX_CRITERIA:
            gap('criteria-count', where, f'Slice "{name}" lists {count} criteria: which {MIN_CRITERIA} to {MAX_CRITERIA} criteria '
                                         'define it, separated by semicolons?')
        size = SIZE.fullmatch(row['Expected size'])
        size = int(size.group(1).replace(',', '')) if size else 0
        if size < 1:
            gap('no-size', where, f'What is the expected size of slice "{name}" in changed lines outside tests, as one number?')
        elif size > MAX_SIZE:
            gap('oversize', where, f'Slice "{name}" is expected at {size} changed lines outside tests, over {MAX_SIZE}: '
                                   'how is it split before slice one?')
        reqs = [r.strip() for r in row['Requirement'].split(';') if cell(r)]
        if not reqs:
            gap('no-requirement', where, f'Which requirement of the card does slice "{name}" deliver?')
        wanted += reqs
    wanted += [r['Requirement'] for r in tests if r['Requirement']]
    proved = {re.sub(r'\s+', ' ', r['Requirement'].lower()) for r in tests if r['Test']}
    for req in dict.fromkeys(wanted):
        if re.sub(r'\s+', ' ', req.lower()) not in proved:
            gap('no-test', f'Requirement-to-test map, requirement "{q(req, 40)}"', f'Which test proves requirement "{q(req)}"?')
    words = touch_words(secs)
    level = security(words)[0]
    if level is None:
        gap('touches-unknown', 'Field table, row Touches', 'Which of these does the item touch, if any? '
            + (f'{unknown(words)}. ' if words else '') +
            f'Set the Touches field to none, or to those it touches ({", ".join(SURFACES)}, {", ".join(PROVED)}).')
    elif level != 'none':
        misuse = secs.get('misuse table')
        rows = table(misuse, 'Misuse table', ['Who', 'Input they control', 'What the code must refuse', 'Test']) if misuse else []
        named = covered(misuse) if rows else ()
        left = ', '.join(w for w in dict.fromkeys(words) if w in NAMED and w not in named)
        if not rows:
            gap('misuse', 'Misuse table', 'List who could misuse the rule, the input they control and what the code must refuse, '
                                          'one row each with its test.' + (f' It needs an Area column, with a complete row that names {left}.' if left else ''))
        elif left:
            gap('misuse', 'Misuse table, column Area', ('' if has_area(misuse) else 'The table has no Area column: add it. ') +
                f'No complete row names {left} in its Area cell: who could misuse it, with which input, what must the code refuse, '
                'and which test proves it?')
        for n, row in enumerate(rows, 1):
            if not all(row.values()):
                gap('misuse', f'Misuse table, row {n}', f'Row {n} lacks its who, its input, what the code must refuse or its test: '
                                                       'which are they?')
    found.sort(key=lambda g: RANK.index(g['kind']))
    return found[:MAX_GAPS]


def check(ws, card):
    r = _check(ws, card)
    ratchet(ws, card)
    return r


def _check(ws, card):
    rel = f'sessions/{card}/session.md'
    try:
        if not CARD.fullmatch(str(card)):
            raise Unreadable(f'{shown(card, 40)!r} is not a card id')
        problem = common.path_problem(ws, rel)
        if problem:
            raise Unreadable(problem)
        f = Path(ws) / rel
        if not f.is_file():
            raise Unreadable(f'{rel} does not exist')
        try:
            text = f.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError) as e:
            raise Unreadable(f'{rel} cannot be read as text ({type(e).__name__})')
        try:
            gaps = gaps_of(text)
        except Unreadable as e:
            raise Unreadable(f'{rel}: {e}')
        return Result(1 if gaps else 0, gaps, security=security(touch_words(sections(text)[0])))
    except Unreadable as e:
        return Result(2, reason=str(e))


def refusal(ws, card, keep=True):
    # a caller that only looks keeps nothing: what `check` keeps of a draft record never goes down again
    r = check(ws, card) if keep else _check(ws, card)
    if r.code == 0:
        return None
    if r.code == 2:
        return f'The card check could not read the record: {r.reason}. A card check that cannot read is not a pass.'
    return f'The card check is not PASS (words in quotes are {DATA}): ' + \
        '; '.join(f'{g["anchor"]} ({g["who"]}): {g["question"]}' for g in r.gaps)


def main(argv=None):
    p = argparse.ArgumentParser(prog='card_check.py', description='PASS, or at most three gaps, for a card record.')
    p.add_argument('card')
    p.add_argument('--ws', default='.')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    r = check(args.ws, args.card)
    print(json.dumps(r.data(), indent=1) if args.json else '\n'.join(r.lines()))
    return r.code


if __name__ == '__main__':
    sys.exit(main())
