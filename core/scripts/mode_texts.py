#!/usr/bin/env python3
"""Take Trampo's own text out of a workspace's modes/<name>.md, so that only what the team wrote stays there.

  mode_texts.py WORKSPACE [NAME ...]           three lists for each full copy (NAME is card, run, ...; all when left out): what is
                                               Trampo's and goes, what is the team's and stays, and what of Trampo's present
                                               text the copy lacks or words otherwise. Writes nothing
  mode_texts.py WORKSPACE [NAME ...] --write   the same, and then writes the files. A file with nothing of the team's is removed

Setup copied each text into the workspace up to 0.27.0. Since then a session reads Trampo's text from the product and the
workspace's file after it, and the file wins: a full copy also wins over every newer sentence of Trampo's.

A passage is a sentence, a heading, a table row or a block of code. It counts as Trampo's when a release up to 0.27.0 or this
one has it word for word, wherever it stands now; line breaks don't count. Every other one stays as it is written, under its
headings. So a sentence of Trampo's that the team changed by one word stays, and one the team took out applies again: the third
list names both. A person reads that list before --write, and writes in the file what the team decided otherwise.

Exit 0: no copy holds a passage of Trampo's, or it was written. 1: one does, and nothing was written. 2: refused, and nothing was
written: a file that git doesn't hold as it stands, since the old text could not be brought back, or one that can't be read.
"""
import argparse
import hashlib
import json
import re
import shlex
import sys
from collections import namedtuple
from pathlib import Path

import common
from untrusted import held_text, lines, shown

ROOT = Path(__file__).resolve().parent.parent.parent
# setup copied no text after 0.27.0, so this list never grows; a change in `passages` would make it useless
SEEDED = ROOT / 'core' / 'seeded_passages.json'
# a shorter sentence, such as "Never.", could be the team's own by chance, so it counts only with the one beside it
SHORT = 40
HEADING = re.compile(r'[ \t]*(#{1,6})[ \t]+\S')
ITEM = re.compile(r'[ \t]*(?:[-*+]|\d+[.)])[ \t]+')
RULE = re.compile(r'[ \t]*\|[ \t|:-]+\s*')
FENCE = re.compile(r'[ \t]*(```|~~~)')
GAP = re.compile(r'''(?<=[^\s.!?][.!?])["')\]*_`]*\s+''')
Passage = namedtuple('Passage', 'start end key headings')


class Refused(Exception):
    pass


def ours():
    return {f.name: f for f in sorted(ROOT.glob('modules/*/modes/*.md'), key=lambda f: f.name)}


def flat(text):
    return ' '.join(text.split())


def sha(text):
    return hashlib.sha256(flat(text).encode('utf-8')).hexdigest()[:13]


def blocks(text):
    found, at, fence, begin = [], 0, None, True
    for line in text.splitlines(keepends=True):
        start, at = at, at + len(line)
        mark = FENCE.match(line)
        if fence:
            found[-1][1] = at
            fence = None if mark and mark[1] == fence else fence
            begin = not fence
        elif not line.strip():
            begin = True
        elif mark:
            found.append([start, at, 'code'])
            fence = mark[1]
        elif RULE.fullmatch(line) and found and found[-1][1:] == [start, 'row']:
            found[-1][1] = at
        elif HEADING.match(line) or line.lstrip().startswith('|'):
            found.append([start, at, 'heading' if HEADING.match(line) else 'row'])
            begin = True
        elif begin or ITEM.match(line):
            found.append([start, at, 'words'])
            begin = False
        else:
            found[-1][1] = at
    return found


def sentences(text, start, end):
    marker = ITEM.match(text, start, end)
    first = marker.end() if marker else start
    cuts = [first, *(m.end() for m in GAP.finditer(text, first, end)), end]
    parts = [[a, b] for a, b in zip(cuts, cuts[1:]) if text[a:b].strip()]
    joined = []
    for part in parts:
        if joined and (len(flat(text[slice(*part)])) < SHORT or len(flat(text[slice(*joined[-1])])) < SHORT):
            joined[-1][1] = part[1]
        else:
            joined.append(part)
    return [(start if a == first else a, b, text[a:b]) for a, b in joined] or [(start, end, text[start:end])]


def passages(text):
    found, above = [], []
    for start, end, kind in blocks(text):
        if kind == 'heading':
            depth = len(HEADING.match(text, start)[1])
            above = [h for h in above if h[0] < depth] + [(depth, start, end)]
        for a, b, words in sentences(text, start, end) if kind == 'words' else [(start, end, text[start:end])]:
            alone = kind != 'heading' and len(flat(words)) < SHORT and above
            key = sha(text[above[-1][1]:above[-1][2]] + words if alone else words)
            found.append(Passage(a, a + len(text[a:b].rstrip()), key, tuple(h[1:] for h in above)))
    return found


def heads(passage):
    return bool(passage.headings) and passage.headings[-1][0] == passage.start


def known(name):
    now = {p.key for p in passages(ours()[name].read_text(encoding='utf-8'))}
    return now | set(json.loads(SEEDED.read_text(encoding='utf-8')).get(name, []))


class Copy:
    def __init__(self, name, text):
        self.text, self.all, theirs = text, passages(text), known(name)
        self.kept = [p for p in self.all if p.key not in theirs]
        self.gone = [p for p in self.all if p.key in theirs and not heads(p)]
        now, here = ours()[name].read_text(encoding='utf-8'), {p.key for p in self.all}
        self.lacks = [now[p.start:p.end] for p in passages(now) if p.key not in here and not heads(p)]

    def line(self, passage):
        return self.text.count('\n', 0, passage.start) + 1

    def left(self):
        out, told, last = '', set(), None
        for n, p in enumerate(self.all):
            if p not in self.kept:
                continue
            for start, end in (h for h in p.headings if h not in told):
                told.add((start, end))
                out += ('\n\n' if out else '') + self.text[start:end].rstrip()
                last = None
            if not heads(p):
                beside = last is not None and last == n - 1
                out += (self.text[self.all[last].end:p.start] if beside else '\n\n' if out else '') + self.text[p.start:p.end]
                last = n
        return out + '\n' if out else ''


def held(ws, name):
    text, why = held_text(ws, ('modes', name))
    if why == 'not there':
        return None
    if why:
        raise Refused(f'modes/{name} could not be read: {shown(why)}')
    if '\ufffd' in text:
        raise Refused(f'modes/{name} is not all UTF-8 text, and writing it would change those characters')
    return Copy(name, text)


def copies(ws):
    found = {}
    for name in ours():
        try:
            copy = held(ws, name)
        except (Refused, OSError, ValueError):
            continue
        if copy and copy.gone:
            found[name] = copy
    return found


def command(ws, names):
    return shlex.join(['python3', '-B', str(common.HERE / 'mode_texts.py'), str(ws), *(n.removesuffix('.md') for n in names)])


def advice(ws):
    names = list(copies(ws))
    if not names:
        return None
    files = ', '.join(f'modes/{n}' for n in names)
    return (f"{files}: {'each still holds' if len(names) > 1 else 'it still holds'} Trampo's own text beside the team's, and wins over the "
            f'newer text in the product. `{command(ws, names)}` shows what is whose and what the copy lacks, and with --write leaves only the team\'s')


def unsafe(ws, name):
    if common.storage_of(ws) != 'git':
        return 'on storage: files no git keeps the old text, so a person takes the lines of the first list out by hand'
    rel = f'modes/{name}'
    ok, there = common.git(ws, 'rev-parse', '--verify', f'HEAD:./{rel}')
    if not ok:
        return 'no commit holds it, so the old text could not be brought back: commit it first'
    ok, here = common.git(ws, 'hash-object', '--', rel)
    return None if ok and here == there else 'it has changes that are not committed: commit them first'


def told(name, copy):
    n = len(copy.gone)
    out = ['', f'modes/{name}', '', f"1. Trampo's, and goes: {n} passage{'s' if n > 1 else ''}, each shown by its first words"]
    out += [f'  line {copy.line(p)}: {shown(copy.text[p.start:p.end], 100)}' for p in copy.gone]
    left = copy.left()
    out += ['', "2. The team's, and stays: this is the whole file afterwards" if left else "2. The team's, and stays: nothing, so the file goes"]
    out += [f'  | {line}' for line in lines(left)]
    out += ['', "3. In Trampo's present text and not in this copy: new since, taken out by the team, or worded otherwise in list 2. Each applies "
            'afterwards, unless the file says otherwise' if copy.lacks else "3. In Trampo's present text and not in this copy: nothing"]
    return out + [f'  > {flat(words)}' for words in copy.lacks]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    p.add_argument('workspace')
    p.add_argument('names', nargs='*', metavar='NAME')
    p.add_argument('--write', action='store_true')
    a = p.parse_args(argv)
    ws = Path(a.workspace).resolve()
    try:
        if not (ws / 'workspace.yaml').is_file():
            raise Refused(f'{ws} has no workspace.yaml')
        names = [f"{n.removesuffix('.md')}.md" for n in a.names] or list(ours())
        strange = [n for n in names if n not in ours()]
        if strange:
            raise Refused(f"no text of Trampo's is named {shown(strange[0], 60)}: name one of {', '.join(n.removesuffix('.md') for n in ours())}")
        found = {n: c for n in dict.fromkeys(names) if (c := held(ws, n)) and c.gone}
        for name, copy in found.items():
            print('\n'.join(told(name, copy)))
        if not found:
            print("No file here holds a passage of Trampo's own text: there is nothing to split.")
            return 0
        if not a.write:
            print(f'\nNothing was written. Read list 3 with the person, then: {command(ws, found)} --write')
            return 1
        for name in found:
            why = unsafe(ws, name)
            if why:
                raise Refused(f'modes/{name}: {why}')
        head = common.git(ws, 'rev-parse', '--short', 'HEAD')[1]
        print()
        for name, copy in found.items():
            f, left = ws / 'modes' / name, copy.left()
            f.write_bytes(left.encode('utf-8')) if left else f.unlink()
            print(f"modes/{name} {'now holds only what the team wrote' if left else 'is removed'}. The old file: `git show {head}:./modes/{name}`")
        print('Commit the change, and write in the file what of list 3 the team decided otherwise.')
        return 0
    except (Refused, OSError, ValueError) as e:
        print(f'Nothing was written: {shown(e, 400)}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
