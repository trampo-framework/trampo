#!/usr/bin/env python3
import hashlib
import json
import os
import re
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path

import approval

COLOURS = ('green', 'amber', 'red')
SIDES = ('in', 'out')
WRITERS = ('agent', 'person')
ITEM = re.compile(r'[\w#][\w.#:-]*')


# what a fact lifts each side to whatever the answers were; None leaves the side alone
FACTS = {'hand-change': (None, 'amber'), 'agent-controls': ('red', 'red'), 'open-finding': (None, 'amber'),
         'failed-gate': (None, 'amber')}
QUESTION_ID = re.compile(r'[a-z][a-z0-9-]{0,39}')
Question = namedtuple('Question', 'id yes no text')


class Refused(Exception):
    pass


def rank(colour):
    return COLOURS.index(colour)


def path(ws, item):
    if not ITEM.fullmatch(str(item)):
        raise Refused(f'{str(item)[:60]!r} is not an item id')
    return Path(ws) / 'sessions' / 'agents' / 'colours' / f'{item}.json'


def load(ws, item):
    f = path(ws, item)
    rec = {'in': None, 'out': None, 'asked': [], 'told': []}
    if f.is_file():
        rec.update(json.loads(f.read_text(encoding='utf-8')))
    return rec


def save(ws, item, rec):
    f = path(ws, item)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps(rec, indent=1, sort_keys=True), encoding='utf-8')
    os.replace(tmp, f)


def write(ws, item, side, colour, by, rules):
    if side not in SIDES or colour not in COLOURS or by not in WRITERS:
        raise Refused(f'a colour is one of {", ".join(COLOURS)} on the side in or out, written by an agent or a person')
    rec = load(ws, item)
    old = rec[side]
    if old and rank(colour) < rank(old['colour']):
        raise Refused(f"{item} is {old['colour']} {side}: a colour only goes up")
    if old and by != 'person':
        raise Refused(f"{item} is already {old['colour']} {side}: an agent writes only into an empty colour")
    rec[side] = {'colour': colour, 'by': by, 'rules': rules, 'at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}
    save(ws, item, rec)
    import run
    return run.slot_rows(ws, 'tracker', 'colour', str(item), side, colour, by, rules) is not None


def effective(rec):
    went_in, out = (rec[s]['colour'] if rec[s] else None for s in SIDES)
    return went_in, out or (went_in if went_in in ('amber', 'red') else None)


def cell(text, line):
    sides = text.strip().split(':')
    if len(sides) == 1:
        sides *= 2
    if len(sides) != 2 or any(s not in COLOURS for s in sides):
        raise Refused(f'{line!r}: {text.strip()!r} is not green, amber, red or IN:OUT of those')
    return tuple(sides)


def questions(ws):
    block = approval.approved_config(ws).get('colours')
    lines = block.get('questions') if isinstance(block, dict) else None
    out = []
    for line in lines if isinstance(lines, list) else []:
        parts = [p.strip() for p in str(line).split('|', 3)]
        if len(parts) != 4 or not QUESTION_ID.fullmatch(parts[0]) or not parts[3]:
            raise Refused(f'{line!r}: a question is `id | colours on yes | colours on no | text`')
        if parts[0] in (q.id for q in out):
            raise Refused(f'{parts[0]!r} names two questions')
        out.append(Question(parts[0], cell(parts[1], line), cell(parts[2], line), parts[3]))
    return out


def rules_version(ws):
    body = json.dumps([[list(q) for q in questions(ws)], sorted(FACTS.items())], sort_keys=True)
    return 'r' + hashlib.sha256(body.encode()).hexdigest()[:8]


def yes_no(value):
    if value == 'yes' and isinstance(value, str):
        return True
    if value == 'no' and isinstance(value, str):
        return False
    raise Refused(f'{str(value)[:40]!r} is not yes or no, and an answer is never guessed')


def facts_for_paths(paths):
    # a changed path names no repository, and most code repositories hold instruction files of their own
    return ['agent-controls'] if any((label := approval.control_label(p)) not in (None, *approval.INSTRUCTIONS) and approval.folder_of(label) not in {f'{d}/' for d in approval.INSTRUCTION_DIRS} for p in paths) else []


def grade(qs, answers, facts=()):
    known = {q.id for q in qs}
    stray = sorted(set(answers) - known)
    if stray:
        raise Refused(f'{stray[0][:40]!r} is not a question of the rules')
    unknown = [f for f in facts if f not in FACTS]
    if unknown:
        raise Refused(f'{str(unknown[0])[:40]!r} is not a fact the rules know')
    said = {q.id: yes_no(answers[q.id]) for q in qs if q.id in answers}
    gap = next((q for q in qs if q.id not in said), None)
    if gap:
        return None, gap
    ranks = {'in': 0, 'out': 0}
    for q in qs:
        for n, side in enumerate(SIDES):
            ranks[side] = max(ranks[side], rank((q.yes if said[q.id] else q.no)[n]))
    for f in facts:
        for n, side in enumerate(SIDES):
            if FACTS[f][n]:
                ranks[side] = max(ranks[side], rank(FACTS[f][n]))
    return {side: COLOURS[r] for side, r in ranks.items()}, None


def red_side(ws, item):
    try:
        went_in, out = effective(load(ws, item))
    except (Refused, ValueError, OSError, KeyError, TypeError):
        return 'unreadable'
    return next((s for s, c in zip(SIDES, (went_in, out)) if c == 'red'), None)


def in_colour(ws, item):
    try:
        return effective(load(ws, item))[0]
    except (Refused, ValueError, OSError, KeyError, TypeError):
        return 'unreadable'


def live(ws):
    block = approval.approved_config(ws).get('colours')
    return isinstance(block, dict) and block.get('live') == 'on'


def posted(ws, item, text):
    import outward
    import run
    try:
        f = outward.kept_copy(ws, item, 'colour', text + '\n')
    except OSError as e:
        raise Refused(f'the note for {item} was not written: {str(e)[:100]}')
    return run.slot_rows(ws, 'tracker', 'comment', str(item), f) is not None


def answers_of(answers_dir, item):
    f = Path(answers_dir) / f'{item}.json'
    if not f.is_file():
        return {}, []
    try:
        data = json.loads(f.read_text(encoding='utf-8'))
    except ValueError:
        raise Refused(f'{f.name} is not JSON')
    if not isinstance(data, dict):
        raise Refused(f'{f.name} is an object with answers, and optionally facts and changed')
    answers, facts, changed = data.get('answers', {}), data.get('facts', []), data.get('changed', [])
    if not isinstance(answers, dict) or not isinstance(facts, list) or not isinstance(changed, list):
        raise Refused(f'{f.name} holds answers (an object), and optionally facts and changed (lists)')
    return answers, [*facts, *(x for x in facts_for_paths([str(p) for p in changed]) if x not in facts)]


def sweep(ws, answers_dir):
    import run
    go, qs, rules = live(ws), questions(ws), rules_version(ws)
    rows = run.slot_rows(ws, 'tracker', 'list')
    if rows is None:
        return ['the tracker slot gave no answer: nothing is graded']
    said = []
    for row in rows:
        item = str(row.get('id'))
        if row.get('state') == 'done':
            continue
        try:
            said += one(ws, item, answers_of(answers_dir, item), qs, rules, go)
        except Refused as e:
            said.append(f'{item}: refused, {e}')
    return said


def one(ws, item, given, qs, rules, go):
    answers, facts = given
    rec, said = load(ws, item), []
    empty = [s for s in SIDES if not rec[s]]
    if empty:
        colour, gap = grade(qs, answers, facts)
        if gap and gap.id not in rec['asked']:
            text = f'[colours {rules}] The item text does not answer: {gap.text} ({gap.id}). Answer it in the item and the next sweep grades it.'
            if not go:
                said.append(f'{item}: would ask {gap.id}: {gap.text}')
            elif posted(ws, item, text):
                rec['asked'].append(gap.id)
                save(ws, item, rec)
                said.append(f'{item}: asked {gap.id}')
        elif colour:
            what = ', '.join(f'{s} {colour[s]}' for s in empty)
            if not go:
                said.append(f'{item}: would write {what} (rules {rules})')
            else:
                copied = [write(ws, item, s, colour[s], 'agent', rules) for s in empty]
                said.append(f'{item}: wrote {what}' + ('' if all(copied) else ' (the tracker has no colour field)'))
            rec = load(ws, item)
    for fact in facts:
        for n, side in enumerate(SIDES):
            held, floor = rec[side], FACTS[fact][n]
            key = f'{fact}:{side}'
            if not (held and floor and rank(floor) > rank(held['colour'])) or key in rec['told']:
                continue
            text = f'[colours {rules}] {fact} asks for at least {floor} {side}, and {item} is {held["colour"]}: a person changes a filled colour.'
            if not go:
                said.append(f'{item}: would tell a person that {fact} asks for at least {floor} {side}')
            elif posted(ws, item, text):
                rec['told'].append(key)
                save(ws, item, rec)
                said.append(f'{item}: told a person that {fact} asks for at least {floor} {side}')
    return said


def main(argv=None):
    import argparse
    import sys
    p = argparse.ArgumentParser(prog='colours.py')
    p.add_argument('--ws', default='.')
    sub = p.add_subparsers(dest='verb', required=True)
    sub.add_parser('sweep', help='grade the open items from a folder of answers; dry until colours: live: on').add_argument('--answers', required=True)
    a = sub.add_parser('set', help='write one colour: an agent only into an empty one, a person also upward')
    a.add_argument('item')
    a.add_argument('side', choices=SIDES)
    a.add_argument('colour', choices=COLOURS)
    sub.add_parser('show', help='the colours of an item').add_argument('item')
    args = p.parse_args(argv)
    ws = Path(args.ws).resolve()
    try:
        if args.verb == 'sweep':
            print('\n'.join(sweep(ws, args.answers)) or 'nothing to grade')
        elif args.verb == 'set':
            import agent
            by = 'agent' if agent.acting(ws) else 'person'
            write(ws, args.item, args.side, args.colour, by, rules_version(ws))
            print(f'{args.item}: {args.side} {args.colour}, written by {by}')
        else:
            rec = load(ws, args.item)
            print(json.dumps({**{s: rec[s] for s in SIDES}, 'effective': effective(rec)}))
    except Refused as e:
        print(f'colours.py: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
