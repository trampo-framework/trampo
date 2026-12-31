#!/usr/bin/env python3
"""Take Trampo's own text out of a workspace's modes/<name>.md, so that only what the team wrote stays there.

  mode_texts.py WORKSPACE [NAME ...]           three lists for each full copy (NAME is card, run, ...; all when left out): what is
                                               Trampo's and goes, what is the team's and stays, and what of Trampo's present
                                               text the copy lacks or words otherwise. Writes nothing. Of a named file that is
                                               no full copy it shows the last list
  mode_texts.py WORKSPACE [NAME ...] --write [--read NAME=HASH ...]   the same, and then writes the files. A file with nothing of the
                                               team's is removed. --read says that the places of one file were read, see below

Setup copied each text into the workspace up to 0.27.0. Since then a session reads Trampo's text from the product and the
workspace's file after it, and the file wins: a full copy also wins over every newer sentence of Trampo's.

A passage is a sentence, a heading, a table row or a block of code. It counts as Trampo's when a release up to 0.27.0 or this
one has it word for word, wherever it stands now; line breaks don't count. Every other one stays as it is written, under its
headings. So a sentence of Trampo's that the team changed by one word stays, and one the team took out applies again: the third
list names both. A person reads that list before --write, and writes in the file what the team decided otherwise.

A file with 10 passages of Trampo's or more is a full copy: the shortest text a release seeded has 16. In a file with fewer they
are the team's, which repeats them on purpose, and nothing here touches it.

Words of the team's can switch off Trampo's text around them, such as a heading "Not used here". That text then applies
everywhere again. So a file where the team's words stood beside Trampo's is not written until --read names it
with the hash the call before printed for that text. Once the file has changed, the hash is another one.

Exit 0: no full copy is left. 1: one is left, and was not written. 2: refused or failed: a file that git doesn't hold as it
stands, since the old text could not be brought back, or one that can't be read or written. Each file is changed in one step, and
its line says what happened to it.
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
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
FULL = 10
HEADING = re.compile(r'[ \t]*(#{1,6})[ \t]+\S')
ITEM = re.compile(r'[ \t]*(?:[-*+]|\d+[.)])[ \t]+')
RULE = re.compile(r'[ \t]*\|[ \t|:-]+\s*')
FENCE = re.compile(r'[ \t]*(```|~~~)')
GAP = re.compile(r'''(?<=[^\s.!?][.!?])["')\]*_`]*\s+''')
Passage = namedtuple('Passage', 'start end key headings table')


class Refused(Exception):
    pass


def ours():
    return {f.name: f for f in sorted(ROOT.glob('modules/*/modes/*.md'), key=lambda f: f.name)}


def flat(text):
    return ' '.join(text.split())


def sha(text):
    return hashlib.sha256(flat(text).encode('utf-8')).hexdigest()[:13]


def shown_as(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:10]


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
    found, above, table, row_end = [], [], None, None
    for start, end, kind in blocks(text):
        first = kind == 'row' and start != row_end
        if first:
            table = (start, start + len(text[start:end].rstrip())) if '\n' in text[start:end].rstrip() else None
        row_end = end if kind == 'row' else None
        if kind == 'heading':
            depth = len(HEADING.match(text, start)[1])
            above = [h for h in above if h[0] < depth] + [(depth, start, end)]
        for a, b, words in sentences(text, start, end) if kind == 'words' else [(start, end, text[start:end])]:
            alone = kind != 'heading' and len(flat(words)) < SHORT and above
            key = sha(text[above[-1][1]:above[-1][2]] + words if alone else words)
            found.append(Passage(a, a + len(text[a:b].rstrip()), key, tuple(h[1:] for h in above),
                                 table if kind == 'row' else None))
    return found


def heads(passage):
    return bool(passage.headings) and passage.headings[-1][0] == passage.start


def known(name):
    now = {p.key for p in passages(ours()[name].read_text(encoding='utf-8'))}
    return now | set(json.loads(SEEDED.read_text(encoding='utf-8')).get(name, []))


class Copy:
    def __init__(self, name, text):
        self.text, self.all, self.theirs = text, passages(text), known(name)
        self.gone = [p for p in self.all if p.key in self.theirs and not heads(p)]
        self.full = len(self.gone) >= FULL
        now, here = ours()[name].read_text(encoding='utf-8'), {p.key for p in self.all}
        self.lacks = [now[p.start:p.end] for p in passages(now) if p.key not in here and not heads(p)]

    def line(self, passage):
        return self.text.count('\n', 0, passage.start) + 1

    def places(self):
        found, ours_before = [], 0
        for p in self.all:
            if p.key not in self.theirs:
                found.append([p, ours_before, 0])
                ours_before = 0
            elif not heads(p):
                ours_before += 1
                if found:
                    found[-1][2] += 1
        for place in found:
            if heads(place[0]):
                under = [p for p in self.gone if place[0].headings[-1] in p.headings]
                place[2] = max(place[2], len(under))
        return [place for place in found if place[1] or place[2]] if self.full else []

    def left(self):
        out, told, last, table = '', set(), None, None
        for n, p in enumerate(self.all):
            if p.key in self.theirs:
                continue
            above = [h for h in p.headings if h not in told]
            for start, end in above:
                told.add((start, end))
                out += ('\n\n' if out else '') + self.text[start:end].rstrip()
                last = None
            if heads(p):
                continue
            if p.table and p.table != table and p.start != p.table[0]:
                out += ('\n\n' if out else '') + self.text[slice(*p.table)]
                table, last = p.table, None
            beside = last is not None and last == n - 1
            gap = '\n' if p.table and p.table == table else '\n\n' if out else ''
            out += (self.text[self.all[last].end:p.start] if beside else gap) + self.text[p.start:p.end]
            last, table = n, p.table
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
        if copy and copy.full:
            found[name] = copy
    return found


def command(ws, names):
    return shlex.join(['python3', '-B', str(common.HERE / 'mode_texts.py'), str(ws), *(n.removesuffix('.md') for n in names)])


def reads(found):
    return ''.join(f" --read {n.removesuffix('.md')}={shown_as(c.text)}" for n, c in found.items() if c.places())


def advice(ws):
    names = list(copies(ws))
    if not names:
        return None
    files = ', '.join(f'modes/{n}' for n in names)
    return (f"{files}: {'each still holds' if len(names) > 1 else 'it still holds'} Trampo's own text beside the team's, and wins over the "
            f'newer text in the product. `{command(ws, names)}` shows what is whose and what the copy lacks, '
            "and with --write leaves only the team's")


def back(ws, head, names):
    return shlex.join(['git', '-C', str(ws), 'checkout', head, '--', *(f'modes/{n}' for n in names)])


def warned(how):
    return ('First everybody who uses this workspace updates Trampo: an older version reads only the file here, and has almost no instructions left '
            f'after the split. Before anybody goes back to an older version, bring the old files back: {how}')


def unsafe(ws, name):
    if common.storage_of(ws) != 'git':
        return 'on storage: files no git keeps the old text, so a person takes the lines of the first list out by hand'
    rel = f'modes/{name}'
    ok, there = common.git(ws, 'rev-parse', '--verify', f'HEAD:./{rel}')
    if not ok:
        return 'no commit holds it, so the old text could not be brought back: commit it first'
    ok, here = common.git(ws, 'hash-object', '--', rel)
    if not (ok and here == there):
        return 'it has changes that are not committed: commit them first'
    f = Path(ws) / rel
    return None if os.access(f, os.W_OK) and os.access(f.parent, os.W_OK) else 'it may not be written here'


def replace(f, left):
    if not left:
        return f.unlink()
    new = f.with_name(f'.{f.name}.{os.getpid()}.tmp')
    try:
        new.write_bytes(left.encode('utf-8'))
        shutil.copymode(f, new)
        os.replace(new, f)
    finally:
        new.unlink(missing_ok=True)


def split(ws, ready):
    head, names, done = common.git(ws, 'rev-parse', '--short', 'HEAD')[1], list(ready), []
    try:
        for n, (name, copy) in enumerate(ready.items()):
            print(f'modes/{name}: starting. The old file: `git show {head}:./modes/{name}`', flush=True)
            left = copy.left()
            try:
                now = held(ws, name)
                if not now or now.text != copy.text:
                    raise OSError('it changed during this call')
                replace(ws / 'modes' / name, left)
            except (OSError, Refused) as e:
                print(f'modes/{name}: failed ({shown(e, 200)}), so the file was not touched', flush=True)
                for later in names[n + 1:]:
                    print(f'modes/{later}: not reached, so the file is as it was')
                return False
            done.append(name)
            print(f"modes/{name}: {'now holds only what the team wrote' if left else 'is removed'}", flush=True)
        return True
    finally:
        if done:
            print('Commit the change, and write in the file what of list 3 the team decided otherwise.')
            print(warned(f'`{back(ws, head, done)}`'), flush=True)


def third(copy):
    return ["3. In Trampo's present text and not in this copy: new since, taken out by the team, or worded otherwise in list 2. Each applies "
            'afterwards, unless the file says otherwise' if copy.lacks else "3. In Trampo's present text and not in this copy: nothing",
            *(f'  > {flat(words)}' for words in copy.lacks)]


def place_lines(name, copy):
    found = copy.places()
    return found and [f"modes/{name}: the team's words stood beside passages of Trampo's here. If they switched those off "
                      'or limited them, that is over: they now apply everywhere. So write in the file what shall not:',
                      *(f'  line {copy.line(p)}: "{shown(copy.text[p.start:p.end], 100)}": {before} of Trampo\'s before it, {after} after it'
                        for p, before, after in found)]


def told(name, copy):
    n, left = len(copy.gone), copy.left()
    return ['', f'modes/{name}', '', f"1. Trampo's, and goes: {n} passages, each shown by its first words",
            *(f'  line {copy.line(p)}: {shown(copy.text[p.start:p.end], 100)}' for p in copy.gone),
            '', "2. The team's, and stays: this is the whole file afterwards" if left else
            "2. The team's, and stays: nothing, so the file goes, and all of Trampo's text will apply everywhere",
            *(f'  | {line}' for line in lines(left)), '', *place_lines(name, copy), '', *third(copy)]


def own(name, copy):
    n = len(copy.gone)
    return ['', f"modes/{name} is the team's own text"
            + (f", with {n} passage{'s' if n > 1 else ''} of Trampo's that it repeats" if n else '') 
            + ', so it stays as it is. Trampo\'s text applies beside it.',
            '', *third(copy)]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    p.add_argument('workspace')
    p.add_argument('names', nargs='*', metavar='NAME')
    p.add_argument('--write', action='store_true')
    p.add_argument('--read', action='append', default=[], metavar='NAME')
    a = p.parse_args(argv)
    ws = Path(a.workspace).resolve()
    try:
        if not (ws / 'workspace.yaml').is_file():
            raise Refused(f'{ws} has no workspace.yaml')
        asked = [f"{n.removesuffix('.md')}.md" for n in a.names]
        read = {f"{n.removesuffix('.md')}.md": text for n, _, text in (word.partition('=') for word in a.read)}
        strange = [n for n in [*asked, *read] if n not in ours()]
        if strange:
            raise Refused(f"no text of Trampo's is named {shown(strange[0], 60)}: name one of {', '.join(n.removesuffix('.md') for n in ours())}")
        there = {n: c for n in dict.fromkeys(asked or ours()) if (c := held(ws, n))}
        found = {n: c for n, c in there.items() if c.full}
        for name, copy in there.items():
            if copy.full or asked:
                print('\n'.join((told if copy.full else own)(name, copy)))
        if not found:
            print('No file here is a full copy: there is nothing to split.')
            return 0
        unread = [n for n, c in found.items() if c.places() and read.get(n) != shown_as(c.text)]
        again = f'{command(ws, found)} --write' + reads(found)
        if not a.write:
            print(f'\nNothing was written. Read the places named under list 2, and list 3, with the person. Then:\n{again}\n'
                  + warned('that command prints how.'))
            return 1
        ready = {n: c for n, c in found.items() if n not in unread}
        for name in ready:
            why = unsafe(ws, name)
            if why:
                raise Refused(f'modes/{name}: {why}')
        print()
        for name in unread:
            why = 'This is not the text that was shown to whoever wrote --read, or no hash was given. ' if name in read else ''
            print(f'modes/{name}: not written. {why}A person reads the places again, decides, and writes in the file what shall not apply:\n'
                  + '\n'.join(place_lines(name, found[name])[1:]))
        if unread:
            print('Commit what was written in a file and run this without --write to see it as it is then. For the text shown here: '
                  f'{command(ws, unread)} --write{reads({n: found[n] for n in unread})}')
        if not split(ws, ready):
            return 2
        return 1 if unread else 0
    except (Refused, OSError, ValueError) as e:
        print(f'Nothing was written: {shown(e, 400)}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
