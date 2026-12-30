#!/usr/bin/env python3
"""Check a workspace's slot adapters against their contracts: protocols/slots.md for a core slot, slots/<slot>.yaml for
a slot the team declares itself.

  slot_contract.py <workspace> [--slot NAME]... [--write] [--foreign ID]

It checks the slots the workspace uses (what the core and the parts of its modes declare, and the team's own), or
those --slot names. Without --write only the reading verbs are called. With --write it also creates one item, one
question, one notice and one review request, each titled "contract check", keeps two versions of one file under the
subject contract-check, and settles the first open finding until tomorrow under the rule contract-check, after trying
to settle it without each part: point it at a test project, a test store and a test source, never at the team's live
ones. A team slot's writing verbs are never called. --foreign names an item that exists in another test project: every
tracker verb that takes an id must refuse it, reads included, and --write needs it. An optional verb the team left out
(exit 3) is a note, never a failure, and so is a slot no part in use needs that answers 3 to every verb or is not
there. Every program an adapter starts is watched for a credential in its arguments. The product's mock adapter passes
the same checks in the product's tests, so an adapter that passes here can stand where the mock stood.

A team may run with no tracker or no code host: when every agent the workspace defines is of a kind that calls neither
(the monitor, the findings agent), the slot is reported as not used, a note and never a failure.

Exit: 0 every check passed, 1 at least one failed (one line each), 2 the call itself is wrong.
"""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import common
import severity
from doctor import SECRET_PATTERNS
from slot import NAME, NOT_FILLED, OPTIONAL, SETTLE_DAYS, SLOTS, deploy_row, diff_text, finding_rows, team_names, team_slot, used, version_rows

ITEM = ('id', 'state', 'assignee', 'title', 'needs')
ATTACHMENT = ('attachment', 'name', 'bytes', 'type')
CLAIMED = (*ITEM, 'iteration', 'blocked')
CHECK_STATES = ('passed', 'failed', 'pending')
REVIEW = ('review', 'branch', 'state', 'author', 'approvals', 'checks', 'open_findings', 'behind', 'head')
ASK_RECORD = {'ask': ('key', 'subject', 'options', 'recommended', 'at'), 'answer': ('key', 'id', 'by', 'text', 'at'), 'withdrawn': ('key', 'at')}
CHECK_OPTIONS = [['a', 'yes: nothing happens.'], ['b', 'no: nothing happens.']]
CHECK_QUESTION = ('Is the contract check reaching you?\nRisk: none, this is a test of the adapter.\nFlagged: the contract check.\n'
                  + ''.join(f'{letter}) {text}\n' for letter, text in CHECK_OPTIONS) + 'Recommended: a, it only checks the adapter.\n')
# agents read these rows unattended, and a notice reaches more people than its item
BODY = ('body', 'comments', 'attachments', 'payload')


# ponytail: ps is read every 70 ms, so a shorter program goes unseen; upgrade path: run it under an exec tracer
CREDENTIAL_ARGS = [*SECRET_PATTERNS,
                   ('an authorization header', re.compile(r'(?i)\bauthorization:|\bbearer\s+\S{8,}')),
                   ('a user and password', re.compile(r'(?:^|\s)(?:-u|--user)[=\s]*[^\s:]+:\S+')),
                   ('a credential option', re.compile(r'(?i)(?:^|\s)--?(?:password|passwd|token|api-?key|secret)[=\s]+\S'))]


def credentials_in_arguments(root):
    r = subprocess.run(['ps', '-A', '-o', 'pid=,ppid=,args='], capture_output=True, text=True)
    rows = [(int(p[0]), int(p[1]), p[2] if len(p) > 2 else '') for p in (l.split(None, 2) for l in r.stdout.splitlines())
            if len(p) > 1 and p[0].isdigit() and p[1].isdigit()]
    tree, size = {root}, 0
    while len(tree) != size:
        size = len(tree)
        tree |= {pid for pid, parent, _ in rows if parent in tree}
    return {name for pid, _, args in rows if pid in tree for name, pattern in CREDENTIAL_ARGS if pattern.search(args)}


class Check:
    def __init__(self, ws, slot, foreign=None):
        self.ws, self.slot, self.foreign, self.problems, self.notes, self.codes = Path(ws), slot, foreign, [], [], []

    def run(self, *args):
        said = f"{self.slot} {' '.join(args)}"
        with tempfile.TemporaryFile('w+') as out, tempfile.TemporaryFile('w+') as err:
            try:
                p = subprocess.Popen([str(self.ws / 'slots' / self.slot), *args], cwd=self.ws, stdin=subprocess.DEVNULL,
                                     stdout=out, stderr=err, text=True)
            except OSError as e:
                self.problems.append(f'{said}: could not be run ({e})')
                self.codes.append(None)
                return None
            seen, deadline = set(), time.monotonic() + 60
            while p.poll() is None:
                seen |= credentials_in_arguments(p.pid)
                if time.monotonic() > deadline:
                    p.kill()
                    p.wait()
                    self.problems.append(f'{said}: could not be run (no answer in 60 seconds)')
                    self.codes.append(None)
                    return None
                time.sleep(0.02)
            self.codes.append(p.returncode)
            if seen:
                self.problems.append(f"{said}: {', '.join(sorted(seen))} in the arguments of a program it ran, where any user of "
                                     'the machine can read it: pass a credential on standard input or in a file only the adapter reads')
            out.seek(0)
            err.seek(0)
            return subprocess.CompletedProcess(p.args, p.returncode, out.read(), err.read())

    def call(self, *args, status=0, fields=None, one=False, bare=False, read=None):
        said = f"{self.slot} {' '.join(args)}"
        r = self.run(*args)
        if r is None:
            return []
        if r.returncode == NOT_FILLED and (self.slot, args[0]) in OPTIONAL:
            self.notes.append(f'{said}: not filled in, which the contract allows, so {OPTIONAL[(self.slot, args[0])]}')
            return []
        if r.returncode != status:
            self.problems.append(f'{said}: exit {r.returncode}, the contract says {status}: {r.stderr.strip()[:120]}')
            return []
        rows, why = read(r.stdout) if read and status == 0 else ([], None)
        if why:
            self.problems.append(f'{said}: what it answers cannot be used: {why}')
            return []
        for line in r.stdout.splitlines() if status == 0 and not read else []:
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if not isinstance(row, dict):
                self.problems.append(f'{said}: prints a line that is not one JSON object: {line[:80]!r}')
                return []
            rows.append(row)
        for row in rows:
            missing = [f for f in fields or () if f not in row]
            if missing:
                self.problems.append(f'{said}: a row lacks {", ".join(missing)}')
            carried = [f for f in BODY if bare and f in row]
            if carried:
                self.problems.append(f'{said}: a row carries {", ".join(carried)}: it holds ids, state, title, link and one line, never a body')
        if one and len(rows) != 1:
            self.problems.append(f'{said}: prints {len(rows)} rows, the contract says exactly one')
        return rows

    def draft(self, text):
        f = tempfile.NamedTemporaryFile('w', suffix='.md', delete=False, encoding='utf-8')
        f.write(text)
        f.close()
        return f.name

    def expect(self, ok, what):
        if not ok:
            self.problems.append(f'{self.slot}: {what}')

    def refuses(self, *args):
        r = self.run(*args)
        if r is not None and (r.returncode == 0 or r.stdout.strip()):
            self.problems.append(f"{self.slot} {' '.join(args)}: answers for an item outside the team's project; the contract "
                                 'says refuse it, reads included')


def tracker(c, write):
    shown = c.call('list', fields=ITEM) + c.call('search', 'contract', fields=ITEM)
    for row in shown[:1]:
        c.call('attachments', str(row.get('id')), fields=ATTACHMENT, bare=True)
    if c.foreign:
        c.refuses('read', c.foreign)
        c.expect(c.foreign not in {r.get('id') for r in shown}, f"list or search shows {c.foreign}, an item outside the team's project")
    if not write:
        return
    c.expect(c.foreign, "--write also checks that an id outside the team's project is refused: give --foreign <the id of an item "
                        'in another test project>')
    made = c.call('create', c.draft('title: contract check\nblocked: yes\n\nMade by the contract check. Safe to close.\n'),
                  fields=('id',), one=True)
    key = made[0]['id'] if made and 'id' in made[0] else None
    if not key:
        return
    read = c.call('read', key, fields=(*CLAIMED, 'body', 'comments'), one=True)
    c.expect(read and read[0].get('blocked') is True, 'create does not set the blocked flag a draft asks for ("blocked: yes")')
    claimed = (c.call('claim', key, fields=CLAIMED, one=True) or [{}])[0]
    c.expect(claimed.get('assignee'), 'claim leaves the item with no assignee')
    c.expect(claimed.get('blocked') is False, 'claim leaves the blocked flag set')
    c.expect(str(claimed.get('iteration') or '').strip(), 'claim leaves the item in no iteration ("none" when the team works without them)')
    back = (c.call('read', key, one=True) or [{}])[0]
    c.expect(all(back.get(f) == claimed.get(f) for f in CLAIMED), 'what claim prints is not what a read shows after it: print the item read back')
    c.call('comment', key, c.draft('a comment from the contract check\n'), one=True)
    attachments(c, key)
    read = c.call('read', key, one=True)
    c.expect(read and any('contract check' in str(x.get('text')) for x in read[0].get('comments') or []), 'a comment posted is not read back')
    states = {r.get('state') for r in c.call('list', fields=ITEM)}
    moved = c.call('move', key, 'done', fields=ITEM, one=True)
    c.expect(moved and moved[0].get('state') != claimed.get('state'), f'move does not change the state (states seen: {sorted(map(str, states))})')
    c.expect(any(r.get('id') == key for r in c.call('list', '--assignee', str(claimed.get('assignee')))), 'list --assignee does not find the item claimed')
    c.expect(any(r.get('id') == key for r in c.call('search', 'contract', fields=ITEM)),
             'search does not find the item just moved to done: the prior-art search needs closed items (a search index that '
             'lags shows the same way: run the check again)')
    if c.foreign:
        for args in (('claim', c.foreign), ('assign', c.foreign, 'contract-check'), ('move', c.foreign, 'done'),
                     ('comment', c.foreign, c.draft('a comment from the contract check\n')), ('attachments', c.foreign),
                     ('attach', c.foreign, c.draft('a file from the contract check\n')),
                     ('fetch', c.foreign, 'contract-check', str(Path(tempfile.mkdtemp()) / 'refused'))):
            c.refuses(*args)


def attachments(c, key):
    tmp = Path(tempfile.mkdtemp())
    small, text = tmp / 'contract-check.txt', 'contract check, attached\n'
    small.write_text(text, encoding='utf-8')
    c.call('attach', key, str(small), fields=('attachment',), one=True)
    listed = c.call('attachments', key, fields=ATTACHMENT, bare=True)
    c.expect(any(r.get('name') == small.name and r.get('bytes') == len(text.encode()) for r in listed),
             'an attachment posted is not listed with its name and its size in bytes')
    if listed:
        back = tmp / 'back.txt'
        got = c.call('fetch', key, str(listed[0].get('attachment')), str(back), fields=('path', 'bytes', 'sha256'), one=True)
        stored = back.read_bytes() if back.is_file() else None
        c.expect(stored is not None, 'fetch leaves no file at the path it is given')
        c.expect(not got or stored is None or got[0].get('sha256') == hashlib.sha256(stored).hexdigest(),
                 'fetch prints a sha256 that is not the sha256 of the file it wrote')
        c.expect(stored is None or any(r.get('attachment') == listed[0].get('attachment') and r.get('bytes') == len(stored) for r in listed),
                 'fetch writes a file whose size is not the bytes the list shows')
        again = c.run('fetch', key, str(listed[0].get('attachment')), str(back))
        c.expect(again is None or again.returncode != 0, 'fetch writes over a file that exists')
    secret = tmp / '.env'
    secret.write_text('contract-check\n', encoding='utf-8')
    before = len(c.call('attachments', key, fields=ATTACHMENT, bare=True))
    refused = c.run('attach', key, str(secret))
    c.expect(refused is None or refused.returncode in (1, NOT_FILLED), 'attaching a file named like a credential is not refused')
    c.expect(len(c.call('attachments', key, fields=ATTACHMENT, bare=True)) == before, 'a file named like a credential was attached')


def ask(c, write):
    c.call('poll', fields=('id', 'key', 'by', 'text'), bare=True)
    if not write:
        return
    made = c.call('ask', 'contract-check', c.draft(CHECK_QUESTION), fields=('key',), one=True, bare=True)
    key = made[0].get('key') if made else None
    c.call('notify', c.draft('A notice from the contract check. No answer is needed.\n'), one=True, bare=True)
    if key:
        c.call('withdraw', key)
    events = []
    for f in sorted((c.ws / '.trampo/state/ask').glob('*.jsonl')):
        events += [json.loads(l) for l in f.read_text(encoding='utf-8').splitlines() if l.strip()]
    for ev, fields in ASK_RECORD.items():
        mine = [e for e in events if e.get('ev') == ev and (ev == 'answer' or e.get('key') == key)]
        c.expect(ev == 'answer' or mine, f'no "{ev}" line for the ask in .trampo/state/ask/: the gate hook reads its answers there')
        for e in mine:
            c.expect(all(f in e for f in fields), f'a "{ev}" record lacks one of {", ".join(fields)}')
    asked = [e for e in events if e.get('ev') == 'ask' and e.get('key') == key]
    c.expect(not asked or asked[0].get('options') == CHECK_OPTIONS, 'the ask record does not carry the options as [letter, text] pairs')
    c.expect(not asked or asked[0].get('recommended') == 'a', 'the ask record does not carry the recommended letter')


def check_states(c, verb, rows):
    # the close-out and the release gate count only `passed`
    for row in rows:
        checks = row.get('checks') if isinstance(row.get('checks'), dict) else {}
        for name, state in checks.items():
            c.expect(state in CHECK_STATES, f'code-host {verb}: checks state {name} is "{state}"; the contract\'s states are '
                     'passed, failed or pending, so map the host\'s own words to them')


def code_host(c, write):
    listed = c.call('list', fields=REVIEW)
    check_states(c, 'list', listed)
    for row in listed[:1]:
        c.call('diff', str(row.get('review')), read=lambda text: ([], diff_text(text)[1]))
    for row in c.call('deploys', 'contract-check'):
        why = deploy_row(row, time.time())[1]
        c.expect(not why, f'deploys prints a row the release monitor cannot use: {why}')
    has = [str(row.get('verb')) for row in c.call('steps', fields=('verb',))]
    odd, left = [v for v in has if not NAME.fullmatch(v)], [v for v in ('list', 'status') if v not in has]
    c.expect(not odd, f'steps: {odd[:1]} is no verb: small letters, digits and dashes')
    c.expect(not has or not left, f"steps leaves out {' and '.join(left)}, which every code host slot has")
    if not write:
        return
    made = c.call('open-review', 'contract-check', c.draft('contract check\n\nOpened by the contract check. Safe to close.\n'), fields=('review',), one=True)
    ref = made[0].get('review') if made else None
    if not ref:
        return
    check_states(c, 'status', c.call('status', ref, fields=REVIEW, one=True))
    c.call('describe', ref, c.draft('contract check, described\n\nSecond text.\n'))
    c.call('comment', ref, c.draft('severity: note\nA finding from the contract check.\n'), one=True)
    c.call('diff', ref, read=lambda text: ([], diff_text(text)[1]))
    found = c.call('findings', ref, fields=('id', 'by', 'state', 'severity', 'text'))
    c.expect(found, 'a finding posted is not read back')
    c.expect(any(r.get('review') == ref for r in c.call('list', fields=REVIEW)), 'list does not show the review request just opened')


def monitoring(c, write):
    for alarm in c.call('alarms', fields=('id', 'system', 'state', 'fired', 'title'))[:1]:
        c.call('alarm', str(alarm.get('id')), fields=('id', 'system', 'state', 'fired'), one=True)
    c.call('checks', 'contract-check', fields=('system', 'check', 'state', 'at'))
    c.call('query', c.draft('system: contract-check\nsince: 2000-01-01T00:00:00Z\n'), fields=('system', 'at', 'text'))
    c.call('query', c.draft('contains: everything\n'), status=1)


def evidence(c, write):
    if not write:
        return
    tmp = Path(tempfile.mkdtemp())
    f, back, texts, rows = tmp / 'contract-check.txt', tmp / 'back.txt', ('contract check, first\n', 'contract check, second\n'), []
    for text in texts:
        f.write_text(text, encoding='utf-8')
        put = c.call('put', str(f), 'contract-check', fields=('key', 'version', 'sha256'), one=True)
        rows.append(put[0] if put else {})
        c.expect(not put or put[0].get('sha256') == hashlib.sha256(text.encode('utf-8')).hexdigest(),
                 'put prints a sha256 that is not the sha256 of the bytes stored')
    first, second = rows
    c.expect(first.get('key') == second.get('key') and first.get('version') != second.get('version'),
             'a second put of the same file under the same subject is not a new version of the same key: kept evidence is never replaced')
    c.call('get', str(first.get('key')), str(first.get('version')), str(back), fields=('key', 'version', 'sha256'), one=True)
    c.expect(back.is_file() and back.read_text(encoding='utf-8') == texts[0], 'get gives back other bytes than the version put')
    before = back.read_bytes() if back.is_file() else None
    r = c.run('get', str(first.get('key')), str(second.get('version')), str(back))
    c.expect(r is None or (r.returncode != 0 and (back.read_bytes() if back.is_file() else None) == before),
             'get writes over a file that exists: it must refuse and leave the file as it was')


def findings(c, write):
    table, unranked = severity.table(c.ws), set()

    def answer(*args, one=False):
        return c.call(*args, one=one, read=lambda text: finding_rows(args[0], text, time.time(), table, unranked))
    sources = answer('sources')
    found = answer('list')
    c.expect(all(r.get('status') == 'open' for r in found), 'list shows a finding that is not open')
    for s in sources[:1]:
        c.expect(all(r.get('source') == s['source'] for r in answer('list', s['source'])),
                 f"list {s['source']} shows a finding of another source")
    for r in found[:1]:
        answer('read', r['id'], one=True)
    answer('at', '0' * 40)
    c.problems += [f'{c.slot}: {severity.unmapped(label)}' for label in sorted(unranked)]
    if not write:
        return
    if not found:
        c.notes.append(f'{c.slot} settle: not checked, as no source lists an open finding to settle')
    else:
        today = datetime.now(timezone.utc).date()
        key, rule, until = found[0]['id'], 'contract-check', str(today + timedelta(days=1))
        for args, what in (((key, '', rule, until), 'no rule'), ((key, rule, '', until), 'no approver'), ((key, rule, rule), 'no expiry'),
                           ((key, rule, rule, str(today + timedelta(days=SETTLE_DAYS + 2))), f'an expiry over {SETTLE_DAYS} days out')):
            r = c.run('settle', *args)
            c.expect(r is None or (r.returncode != 0 and not r.stdout.strip()), f'settle with {what} is not refused')
        settled = answer('settle', key, rule, rule, until, one=True)
        for row in settled + (answer('read', key, one=True) if settled else []):
            c.expect([row.get(f) for f in ('status', 'rule', 'approver', 'expires')] == ['settled', rule, rule, until],
                     'settle does not leave the finding settled with its rule, approver and expiry, as read back')
    for s in sources[:1]:
        answer('recheck', s['source'], one=True)


def packages(c, write):
    c.call('versions', 'contract-check', read=version_rows)
    r = c.run('versions')
    c.expect(r is None or (r.returncode != 0 and not r.stdout.strip()), 'versions with no package name is not refused')


# the slots an agent of each kind calls among those a team may run without; an unlisted kind is assumed to call both
AGENT_CALLS = {'card': {'tracker'}, 'release': {'tracker', 'code-host'}, 'review': {'code-host'}, 'monitor': set(), 'findings': set()}
OPTIONAL_FOR_AGENTS = ('tracker', 'code-host')


def unused_by_agents(ws):
    kinds = [str(common.parse_yaml(f.read_text(encoding='utf-8', errors='replace')).get('kind')) for f in sorted((Path(ws) / 'agents').glob('*.yaml'))]
    if not kinds or any(k not in AGENT_CALLS for k in kinds):
        return set()
    return set(OPTIONAL_FOR_AGENTS) - set().union(*(AGENT_CALLS[k] for k in kinds))


# a core slot's contract is the function named after it, so a new core slot is its entry in SLOTS and its contract
CHECKS = {slot: globals()[slot.replace('-', '_')] for slot in SLOTS}


def check(ws, slots=None, write=False, foreign=None, notes=None):
    problems, use = [], used(ws)
    use.update(dict.fromkeys(unused_by_agents(ws) & use.keys(), False))
    for slot in use if slots is None else slots:
        contract, refused = team_slot(ws, slot)
        problems += [f'{slot}: slots/{slot}.yaml is refused: {why}' for why in refused]
        if slot not in SLOTS and contract is None and not refused:
            problems.append(f'{slot}: there is no such slot, and no slots/{slot}.yaml declares one')
        if slot not in SLOTS and (refused or contract is None):
            continue
        c = Check(ws, slot, foreign)
        if not (Path(ws) / 'slots' / slot).is_file():
            if slots is not None or use.get(slot) is not False:
                problems.append(f'{slot}: slots/{slot} is not there')
            elif notes is not None:
                notes.append(f'{slot}: not there, which the parts in use allow: none of them needs it')
            continue
        c.call('no-such-verb', status=3)
        if slot in SLOTS:
            CHECKS[slot](c, write)
        else:
            for verb, fields in contract['reads'].items():
                c.call(verb, fields=fields)
        if not use.get(slot) and all(code == NOT_FILLED for code in c.codes):
            c.problems, c.notes = [], [f'{slot}: not filled in, which the parts in use allow: none of them needs it']
        problems += c.problems
        if notes is not None:
            notes += c.notes
    return problems


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    write, slots, foreign, rest, words = False, [], None, [], iter(argv)
    for a in words:
        if a == '--write':
            write = True
        elif a in ('--slot', '--foreign'):
            value = next(words, '')
            slots, foreign = (slots + [value], foreign) if a == '--slot' else (slots, value)
        else:
            rest.append(a)
    if len(rest) != 1 or any(s not in [*SLOTS, *team_names(rest[0])] for s in slots) or foreign == '':
        print(__doc__, file=sys.stderr)
        return 2
    notes = []
    problems = check(rest[0], slots or None, write, foreign, notes)
    slots = slots or list(used(rest[0]))
    print('\n'.join(problems) if problems else f"the {', '.join(slots)} adapters meet the contract"
          + ('' if write else ' (reading verbs only; --write and --foreign check the rest)'))
    for n in notes:
        print(f'note: {n}')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
