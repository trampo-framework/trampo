#!/usr/bin/env python3
"""The card check: reads a card's record, `sessions/<card>/session.md`, and returns PASS or at most three gaps, ranked by
how surely each would stop the build. It reads the first table under three headings and the `Touches` rows of the header
table, never the prose, and text in a cell is shown as data. Fenced code and HTML comments are not read. Exit 0 on PASS,
1 on gaps, 2 on a record it cannot read, which includes two headings of a table it reads."""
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
SURFACES = ('gate', 'approval', 'sandbox', 'path-check', 'untrusted-input')
PROVED = ('money', 'personal-data')
CARD = re.compile(r'[\w#][\w.#:-]*')
CELL = re.compile(r'(?<!\\)\|')
CLOSED_COMMENT = re.compile(r'<!--.*?-->')
OPEN_COMMENT = re.compile(r'\s*<!--')
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
SEPARATOR = re.compile(r':?-+:?')
SIZE = re.compile(r'(\d{1,3}(?:,\d{3})+|\d+)(?:\s*lines?)?', re.I)
PLACEHOLDER = re.compile(r'<[^<>]*>')
EMPTY_WORDS = {'-', 'n/a', 'na', 'tbd', 'todo', 'none', '?'}
READ = {'goal list': 'Goal list', 'requirement-to-test map': 'Requirement-to-test map', 'misuse table': 'Misuse table'}
RANK = ('no-slice', 'no-requirement', 'no-test', 'misuse', 'oversize', 'criteria-count', 'no-size', 'touches-unknown')
WHO = {'no-slice': 'implementer', 'no-requirement': 'implementer', 'no-test': 'implementer', 'misuse': 'card author',
       'oversize': 'approver', 'criteria-count': 'implementer', 'no-size': 'implementer', 'touches-unknown': 'implementer'}


class Unreadable(Exception):
    pass


class Result:
    def __init__(self, code, gaps=(), reason=''):
        self.code, self.gaps, self.reason = code, list(gaps), reason

    def lines(self):
        if self.code == 0:
            return ['PASS']
        if self.code == 2:
            return [f'UNREADABLE: {self.reason}']
        return [f'GAPS ({len(self.gaps)}):'] + [f'{n}. {g["anchor"]} | answers: {g["who"]} | {g["question"]}'
                                                 for n, g in enumerate(self.gaps, 1)]

    def data(self):
        out = {'verdict': ('PASS', 'GAPS', 'UNREADABLE')[self.code], 'gaps': self.gaps}
        return {**out, 'reason': self.reason} if self.code == 2 else out


def cell(text):
    """A table cell's text, or '' when it is empty, one <placeholder> or a word that stands for nothing, after width variants
    are folded and invisible format characters (zero width, soft hyphen) are removed."""
    text = ''.join(c for c in unicodedata.normalize('NFKC', text) if unicodedata.category(c) != 'Cf').strip()
    return '' if PLACEHOLDER.fullmatch(text) or text.lower() in EMPTY_WORDS else text


def q(text, limit=80):
    """Record text as one short line that cannot close the quotes it is placed in."""
    return shown(text, limit).replace('"', "'")


def row_cells(line):
    line = line.strip()
    return [c.strip() for c in CELL.split(line[1:-1] if len(line) > 1 and line.endswith('|') else line[1:])]


def sections(text):
    """({heading in lower case: rows of the first table under it, header first, separator dropped}, headings seen twice).
    The key '' holds the table before the first heading. A table ends at the first line that is not a table row; fenced
    code and HTML comments are skipped; a comment is one that closes, or that opens at the start of a line."""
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
    """[{column: cell}] of a table, or raises Unreadable when it lacks a heading, a table or a column."""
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
    """The words of a cell, lower case, with backticks, asterisks, quotes and trailing punctuation taken off each, and
    `personal data` and `personal_data` read as personal-data."""
    text = re.sub(r'personal[\s_]+data', 'personal-data', text.lower())
    return [w for w in (w.strip(EDGE) for w in re.split(r'[\s,;]+', text)) if w]


def label_of(row):
    """The label of a table row, read the way its value is: decoration, invisible characters and a trailing colon do not matter."""
    return ' '.join(words_of(cell(row[0]))) if row else ''


def touch_words(secs):
    """Every word of the Touches rows, normalised by words_of, or None when there is no Touches row."""
    words, seen = [], False
    for row in secs[''][1:]:
        if label_of(row) == 'touches':
            seen = True
            words += words_of(' '.join(row[1:])) or ['?']
    return words if seen else None


def touches(secs):
    """True when any Touches row names a surface, False when they all say none, money or personal-data, None when there is none
    or a word is unknown. Money and personal data need no misuse table."""
    words = touch_words(secs)
    if words is None or any(w not in KNOWN for w in words):
        return None
    return any(w in SURFACES for w in words)


def facts(ws, card):
    """(Touches words or None, Kind words or None) of the record, each None when the record has no such row, or None when the
    record cannot be read. A Kind row that is empty or unedited gives an empty list."""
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
    """The first unknown word of the Touches field, named unless the mask takes something out of the field."""
    import mask
    word, text = next(w for w in words if w not in KNOWN), ' '.join(words)
    return f'{q(word, 40) if mask.mask(text) == text else "a word in the field"} is not a known word'


def reason_of(touches, kind):
    """The reason Touches and Kind give: `Touches: <word>` for a word that is money, personal-data or a security surface,
    `Touches: <word> is not a known word`, `bug item` for a Kind word that starts with bug (or is defect), `Kind is not set`
    for a Kind row that is empty or unedited, else None."""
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
    """Whether a state file has the fields of one this module wrote: anything else is no record."""
    def words(v):
        return v is None or isinstance(v, list) and all(isinstance(w, str) for w in v)
    return (('code' not in got or type(got['code']) is int and got['code'] in (0, 1, 2))
            and words(got.get('touches')) and words(got.get('kind')) and words(got.get('reasons'))
            and ('firm' not in got or isinstance(got['firm'], str) and bool(FIRM.fullmatch(got['firm']))))


def state_of(ws, item):
    """The raw state file of an item's card check: the snapshot fields, once taken, and `firm`, the reason that only rises."""
    try:
        got = json.loads(common.read_record(snapshot_path(ws, item)) or '')
    except ValueError:
        return {}
    return got if isinstance(got, dict) and shaped(got) else {}


def snapshot_of(ws, item):
    """The snapshot of the item's card check, {code, reasons, touches, kind, at, ...}, or None when none was taken."""
    got = state_of(ws, item)
    return got if 'code' in got else None


def put_state(ws, item, state):
    """The only writer of an item's state. Whatever it writes, `firm` is raised from the Touches and Kind it holds when it
    holds none, so a state written with a snapshot cannot lack the reason the snapshot shows."""
    firm = reason_of(state.get('touches'), state.get('kind'))
    if not FIRM.fullmatch(str(state.get('firm') or '')) and firm and FIRM.fullmatch(firm):
        state = {**state, 'firm': firm}
    common.write_record(snapshot_path(ws, item), json.dumps(state))


def ratchet(ws, item):
    """The firm mutation reason of the item, which only rises. Every read of the card check, in any context, records the
    firm reason it sees in the item's state when none is kept, and nothing lowers it: the record is a file the worker
    writes, and lowering Touches or Kind later must not lift a proof. The reason comes from the kept `firm`, else from the
    Touches and Kind of a kept snapshot, else from the record. What protects the file is the gate, which refuses the
    session's own writes to that folder."""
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
    """Whether this process is neither a worker nor an agent. Only a trusted path sets the card-check result of an item,
    since a worker could set one for an item it does not work on, from a record it has written."""
    import telemetry
    return not telemetry.in_worker()


def snapshot(ws, item):
    """Take the snapshot of the item's card check where work on it starts (a dispatch, a person's card session start), and
    keep the first one. The mutation reason is recorded here too, as in every read. A record that cannot be read, or a call
    made inside a worker or an agent, returns the snapshot and keeps no result. Never raises."""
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
    """Why a PASS on this card needs a mutation proof, or None: the firm reason the item has had (a Touches word of money,
    personal-data or a security surface, or a bug Kind), else the record as it is now, where an unknown word or an unset
    Kind lifts when the record is fixed."""
    firm = ratchet(ws, card)
    if firm:
        return firm
    got = facts(ws, card)
    return reason_of(*got) if got else None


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
    needs, words = touches(secs), touch_words(secs)
    if needs is None:
        gap('touches-unknown', 'Field table, row Touches', 'Does the item touch a gate, approval, sandbox, path check, untrusted input, money or personal data? '
            + (f'{unknown(words)}. ' if words else '') +
            f'Set the Touches field to none, or to those it touches ({", ".join(SURFACES)}, {", ".join(PROVED)}).')
    elif needs:
        misuse = secs.get('misuse table')
        rows = table(misuse, 'Misuse table', ['Who', 'Input they control', 'What the code must refuse', 'Test']) if misuse else []
        if not rows:
            gap('misuse', 'Misuse table', 'List who could misuse the rule, the input they control and what the code must refuse, '
                                          'one row each with its test.')
        for n, row in enumerate(rows, 1):
            if not all(row.values()):
                gap('misuse', f'Misuse table, row {n}', f'Row {n} lacks its who, its input, what the code must refuse or its test: '
                                                       'which are they?')
    found.sort(key=lambda g: RANK.index(g['kind']))
    return found[:MAX_GAPS]


def check(ws, card):
    """The card check of `sessions/<card>/session.md`, which also records the item's firm mutation reason. Never raises."""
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
        return Result(1 if gaps else 0, gaps)
    except Unreadable as e:
        return Result(2, reason=str(e))


def refusal(ws, card):
    """Why the card check is not PASS, in one line naming each gap, or None when it passes. The record's own words in it are
    marked as data."""
    r = check(ws, card)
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
