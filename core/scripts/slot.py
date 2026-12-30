#!/usr/bin/env python3
"""Call one of the team's slots: the only way a mode reaches a tracker, a person, a code host, monitoring, the evidence store,
the team's findings or a system the team declares a slot of its own for.

  slot.py WORKSPACE SLOT VERB [ARG...] [--timeout SECONDS] [--rows]

Runs the team's own program at <workspace>/slots/<slot> with the verb and arguments, in the workspace, and prints what
it answers marked as data. --rows is for a script that reads the answer: the data mark goes to standard error and
standard output carries only the answer's lines, one JSON row each for the verbs that answer rows. The contract of each core slot is in protocols/slots.md; a team slot's is its own
slots/<slot>.yaml, read as the team agreed it. Exit: the slot's own status, 3 when the slot is not filled in, 124 when
it did not answer in time, 2 when the call itself is refused, 1 when what the findings slot answered, or a code host's
diff, cannot be used.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import approval
import common
import severity
from untrusted import DATA, lines, shown

SLOTS = ('tracker', 'ask', 'code-host', 'monitoring', 'evidence', 'findings', 'packages')
CORE = Path(__file__).resolve().parent.parent
NAME = re.compile(r'[a-z][a-z0-9-]{0,39}')
STUB = ('#!/bin/sh\n# Stub. The team replaces this file with its own program for the {0} slot.\n'
        '# The contract (verbs, what to print, exit status) is in core/protocols/slots.md of the trampo plugin.\n'
        'echo "the {0} slot is not filled in: the team writes slots/{0}" >&2\nexit 3\n')
NOT_FILLED, TIMED_OUT = 3, 124
TIMEOUT = 60
# the tracker verbs that change an item that exists; under an agent's name each waits for the ownership re-read
ITEM_WRITES = ('claim', 'assign', 'move', 'comment', 'attach', 'colour')
# verbs a team may leave out: each exits 3, and what reads it keeps its behaviour from before
OPTIONAL = {('tracker', 'attachments'): "a session reads the item's own text and nothing it carries",
            ('tracker', 'fetch'): 'a person hands a session the file an item carries',
            ('tracker', 'attach'): 'a person attaches the file to the item',
            ('code-host', 'deploys'): 'the release monitor opens each window at the tick that first sees an item done',
            ('findings', 'settle'): 'a person settles a finding in its source',
            ('findings', 'recheck'): 'each source is read again on its own schedule',
            ('findings', 'at'): 'the review of a change to a dependency manifest is not a pass, as its findings at head '
                                'cannot be set against its base',
            ('code-host', 'merge'): 'a person merges on the code host, and the run records it',
            ('code-host', 'steps'): 'a run with a grant for merging is not told before its start whether the slot can merge',
            ('code-host', 'diff'): "the review agent says on every change that its security pass is not a pass, as the "
                                   "worker's own diff decides nothing"}
DEPLOY = ('deploy', 'at', 'build', 'last_good')
DEPLOYS_MAX, DEPLOYS_CHARS = 20, 16 * 1024
COMMITS_MAX = 20
COMMIT = re.compile(r'[0-9a-f]{7,64}')
DIFF_CHARS = 8 * 1024 * 1024
DEPLOY_NAME = re.compile(r'[\w#@][\w .#@:+/-]{0,79}', re.ASCII)
# a clock that runs ahead of the code host's by a little still reads its deploy as past
CLOCK_SKEW = 300
# no deploy is older, and the record could not write a time before year 1 back as a date
SINCE_2000 = 946684800
SOURCE = ('source', 'covers', 'read_at')
FINDING = ('id', 'label', 'subject', 'status', 'link', 'source')
FINDING_FIELDS = {'sources': SOURCE, 'recheck': SOURCE, 'list': FINDING, 'read': FINDING, 'settle': FINDING, 'at': FINDING}
STATUSES = ('open', 'settled', 'closed')
FINDINGS_MAX, FINDINGS_CHARS, FIELDS_MAX = 500, 256 * 1024, 24
FIELD = re.compile(r'[a-z][a-z0-9_]{0,39}')
FINDING_ID = re.compile(r'[\w#][\w.#:-]{0,79}', re.ASCII)
# a value a rule may test, a package or a version: one short line, never a sentence with its punctuation
PLAIN = re.compile(r'(?!.*\.(?: |$))[\w#@.^~=][\w .#@:+/^~=-]{0,79}', re.ASCII)
LINK = re.compile(r'[a-z][a-z0-9+.-]{0,15}://[^\s"\'<>`\\]{1,280}', re.ASCII)
SETTLE_DAYS = 90
VERSION = ('version', 'published')
VERSIONS_CHARS = 256 * 1024
ATTACH_DIR, ATTACH_MAX = '.trampo/attachments', 25 * 1024 * 1024
SETTLE = ('the finding id', 'the rule id', 'the approver', 'the expiry date')


def stub(name):
    return STUB.format(name)


def declared(manifest):
    parts = manifest.split('---')
    head = common.parse_yaml(parts[1]) if len(parts) > 2 else {}
    out = {}
    for key, needed in (('optional_slots', False), ('slots', True)):
        table = head.get(key) if isinstance(head.get(key), dict) else {}
        out.update({(name, verb): needed for name, verbs in table.items() for verb in str(verbs or '').split()})
    return out


def needed_by(parts):
    import setup
    shipped = setup.installed_parts()
    try:
        texts = [(CORE / 'module.md').read_text(encoding='utf-8')] + [
            (shipped[name] / 'module.md').read_text(encoding='utf-8') for name in setup.needs(parts)]
    except (KeyError, OSError):
        # a part that cannot be read declares nothing anyone can trust
        return dict.fromkeys(SLOTS, True)
    out = {}
    for (name, _), needed in (call for text in texts for call in declared(text).items()):
        out[name] = out.get(name, False) or needed
    return {name: out[name] for name in [*SLOTS, *sorted(set(out) - set(SLOTS))] if name in out}


def team_names(ws):
    # with the agreed names: a contract deleted or renamed here keeps its gates
    here = [f.name for f in (Path(ws) / 'slots').glob('*.yaml')]
    return sorted({n[:-len('.yaml')] for n in [*here, *approval.approved_names(ws, 'slots')] if n.endswith('.yaml')})


def used(ws):
    out = needed_by(common.chosen_parts(common.config(ws)))
    out.update(dict.fromkeys(team_names(ws), True))
    return out


def team_slot(ws, name, agreed=False):
    rel = f'slots/{name}.yaml'
    if not NAME.fullmatch(str(name)):
        return None, [f'"{shown(name, 60)}" is not a slot name: 1 to 40 small letters, digits and dashes, a letter first']
    f = Path(ws) / rel
    try:
        if not (f.is_file() or f.is_symlink()):
            return None, [f'{rel}, which the team agreed, is not in this copy'] if approval.approved_text(ws, rel).strip() else []
        why = common.path_problem(ws, rel)
        if why:
            return None, [why]
        head = common.parse_yaml(approval.approved_text(ws, rel) if agreed else f.read_text(encoding='utf-8', errors='replace'))
    except (OSError, ValueError) as e:
        return None, [f'{rel} cannot be read here: {getattr(e, "strerror", None) or type(e).__name__}']
    table = {k: head[k] if isinstance(head.get(k), dict) else {} for k in ('reads', 'writes')}
    reads = {verb: [x.strip() for x in str(fields or '').split(',') if x.strip()] for verb, fields in table['reads'].items()}
    classes = {c.casefold(): c for c in approval.STRONG_CLASSES}
    named = ', '.join(approval.STRONG_CLASSES)
    problems = []
    if name in SLOTS:
        problems.append(f'it takes the name of the core slot {name}: a team slot has a name of its own')
    if str(head.get('slot') or '') != name:
        problems.append(f'its "slot:" line names {shown(str(head.get("slot") or ""), 40)!r}, and the file is named for {name}: '
                        'the two agree')
    if not reads and not table['writes']:
        problems.append('it declares no verb: each goes under reads: with the fields its rows carry, or under writes: with '
                        'the effect class of what it does')
    problems += [f'the verb {shown(v, 40)!r} is not a name of small letters, digits and dashes' for v in [*reads, *table['writes']]
                 if not NAME.fullmatch(v)]
    problems += [f'{v} is both a read and a write' for v in reads if v in table['writes']]
    problems += [f'the read verb {v} names no field its rows carry' for v, fields in reads.items() if not fields]
    for verb, cls in table['writes'].items():
        if not str(cls or '').strip():
            problems.append(f'the write verb {verb} declares no effect class, and a write of unknown effect is refused: name '
                            f'one of {named}')
        elif str(cls).strip().casefold() not in classes:
            problems.append(f'{shown(str(cls), 40)!r}, the class of the write verb {verb}, is not an effect class: name one of {named}')
    writes = {verb: classes.get(str(cls or '').strip().casefold()) for verb, cls in table['writes'].items()}
    return {'reads': reads, 'writes': writes}, problems


def team_gates(ws):
    out = {}
    for name in team_names(ws):
        readings = [team_slot(ws, name, agreed) for agreed in (True, False)]
        if any(why for _, why in readings):
            # no standing grant opens a gate whose name says slot
            out[f'{name} slot calls, its contract not in force here'] = re.compile(rf'slot\.py \S+ {re.escape(name)}(?![\w-])')
        for contract, _ in readings:
            for verb, cls in ((contract or {}).get('writes') or {}).items():
                if cls:
                    out[f'{cls}: {name} {verb}'] = re.compile(rf'(?:slot\.py \S+ |slots/){re.escape(name)} {re.escape(verb)}(?![\w-])')
    return list(out.items())


def team_refusal(ws, name, call):
    contract, why = team_slot(ws, name, agreed=True)
    if contract is None and name not in team_names(ws):
        return f"{name!r} is not a slot. The slots are: {', '.join([*SLOTS, *team_names(ws)])}" + ''.join(f' ({w})' for w in why)
    if why:
        return (f'the {name} slot is refused until a person fixes slots/{name}.yaml, as the team agreed it on its branch: '
                + '; '.join(why))
    verbs = [*contract['reads'], *contract['writes']]
    if not call or call[0] not in verbs:
        return (f"{shown(call[0] if call else '', 40)!r} is not a verb of the {name} slot: slots/{name}.yaml, as the team agreed "
                f"it, declares {', '.join(verbs)}")
    return None


def past(at, now):
    try:
        t = datetime.fromisoformat(at.replace('Z', '+00:00')) if isinstance(at, str) and len(at) <= 40 else None
    except ValueError:
        t = None
    return t.timestamp() if t is not None and t.tzinfo is not None and SINCE_2000 <= t.timestamp() <= now + CLOCK_SKEW else None


def deploy_row(row, now):
    if not isinstance(row, dict):
        return None, 'a line is not one JSON object'
    names = [f for f in ('deploy', 'build', 'last_good') if not (isinstance(row.get(f), str) and DEPLOY_NAME.fullmatch(row[f]))]
    if names:
        return None, f"{', '.join(names)} is not a name of 1 to 80 letters, digits, spaces and _#@.:+/-"
    at = past(row.get('at'), now)
    if at is None:
        return None, 'at is not a past time with its offset, such as 2026-11-30T01:02:03Z'
    commits = row.get('commits', [])
    commits = [commits] if isinstance(commits, str) else commits
    if not isinstance(commits, list) or len(commits) > COMMITS_MAX or not all(isinstance(c, str) and COMMIT.fullmatch(c) for c in commits):
        return None, f'commits is up to {COMMITS_MAX} commit ids, each 7 to 64 hexadecimal characters'
    return {**{f: row[f] for f in DEPLOY}, 'at': at, 'commits': commits}, None


def deploy_rows(text, now):
    if len(text) > DEPLOYS_CHARS:
        return None, f'it printed over {DEPLOYS_CHARS} characters'
    rows = []
    for line in filter(str.strip, text.splitlines()):
        try:
            row, why = deploy_row(json.loads(line), now)
        except (ValueError, RecursionError):
            row, why = None, 'a line is not one JSON object'
        if why:
            return None, why
        rows.append(row)
    if len(rows) > DEPLOYS_MAX:
        return None, f'it reported {len(rows)} deploys, over the {DEPLOYS_MAX} read for one item'
    return sorted(rows, key=lambda r: r['at']), None


def diff_text(text):
    return (None, f'it answered over {DIFF_CHARS} characters') if len(text) > DIFF_CHARS else (text, None)


def plain(field, value):
    if field in ('id', 'source'):
        return isinstance(value, str) and bool((FINDING_ID if field == 'id' else PLAIN).fullmatch(value))
    return value in (None, '') or isinstance(value, (bool, int, float)) or isinstance(value, str) and bool(PLAIN.fullmatch(value))


def finding_fault(verb, row, now):
    # a name from outside is never repeated
    if not isinstance(row, dict):
        return '', 'a line is not one JSON object'
    missing = [f for f in FINDING_FIELDS[verb] if f not in row]
    if missing:
        return missing[0], f"a row lacks {', '.join(missing)}"
    if len(row) > FIELDS_MAX:
        return '', f'a row carries {len(row)} fields, over the {FIELDS_MAX} a finding has'
    for k, v in row.items():
        if not (isinstance(k, str) and FIELD.fullmatch(k)):
            return '', 'a field name is not a name of 1 to 40 small letters, digits and _'
        if k == 'link':
            if not (v == '' or isinstance(v, str) and LINK.fullmatch(v)):
                return k, 'link is not an address with its scheme, or empty'
        elif k == 'read_at':
            if not (v in (None, '') or past(v, now) is not None):
                return k, 'read_at is not a past time with its offset, such as 2026-11-30T01:02:03Z, or null'
        elif k == 'stale' and FINDING_FIELDS[verb] is SOURCE:
            if not (v in (None, '') or isinstance(v, bool) or isinstance(v, str) and PLAIN.fullmatch(v)):
                return k, 'stale is not true, false, null or a plain reason why the source no longer covers what it says'
        elif not plain(k, v):
            return k, (f'{k} is not a plain value: one line of at most 80 letters, digits, spaces and _#@.:+/^~=-, no sentence; '
                       'free text, advice and nested values are never read')
    if 'status' in FINDING_FIELDS[verb] and row['status'] not in STATUSES:
        return 'status', f"status is not one of {', '.join(STATUSES)}"
    return None


def finding_row(verb, row, now):
    fault = finding_fault(verb, row, now)
    return fault and fault[1]


def finding_rows(verb, text, now, table, unranked, aside=None):
    if len(text) > FINDINGS_CHARS:
        return None, f'it printed over {FINDINGS_CHARS} characters'
    parsed = []
    for line in filter(str.strip, text.splitlines()):
        try:
            parsed.append(json.loads(line))
        except (ValueError, RecursionError):
            return None, 'a line is not one JSON object'
    if len(parsed) > FINDINGS_MAX:
        return None, f'it printed {len(parsed)} rows, over the {FINDINGS_MAX} read at once'
    rows = []
    for at, row in enumerate(parsed, 1):
        fault = finding_fault(verb, row, now)
        if fault and aside is None:
            return None, fault[1]
        if fault:
            known = isinstance(row, dict) and plain('id', row.get('id'))
            aside.append((row['id'] if known else f'row {at}', *fault))
        else:
            rows.append(row)
    for row in rows:
        if 'label' in FINDING_FIELDS[verb]:
            row['rank'] = severity.RANKS[severity.rank(row['label'], table, unranked)]
    return rows, None


def version_rows(text):
    if len(text) > VERSIONS_CHARS:
        return None, f'it printed over {VERSIONS_CHARS} characters'
    rows = []
    for line in filter(str.strip, text.splitlines()):
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            row = None
        if not isinstance(row, dict):
            return None, 'a line is not one JSON object'
        if not (isinstance(row.get('version'), str) and PLAIN.fullmatch(row['version'])):
            return None, 'version is not a plain value: one line of at most 80 letters, digits, spaces and _#@.:+/^~=-'
        if row.get('published') not in (None, '') and not iso_date(row['published']):
            return None, 'published is not an ISO 8601 date, such as 2026-11-30 or 2026-11-30T01:02:03Z, or empty'
        for k, v in row.items():
            if not (isinstance(k, str) and FIELD.fullmatch(k)):
                return None, f'"{shown(k, 40)}" is not a field name of 1 to 40 small letters, digits and _'
            if not plain(k, v):
                return None, f'{k} is not a plain value: free text, advice and nested values are never read'
        rows.append({k: row[k] for k in VERSION if row.get(k) not in (None, '')})
    return rows, None


def iso_date(value):
    try:
        return isinstance(value, str) and bool(PLAIN.fullmatch(value)) and bool(datetime.fromisoformat(value.replace('Z', '+00:00')))
    except ValueError:
        return False


def versions_refusal(args):
    if len(args) == 1 and PLAIN.fullmatch(args[0]):
        return None
    return 'versions needs one package name of at most 80 letters, digits, spaces and _#@.:+/^~=-, never an option'


def settle_refusal(args, today):
    named = [*args, '', '', '', ''][:4]
    for what, a, form in zip(SETTLE, named, (FINDING_ID, PLAIN, PLAIN)):
        if not form.fullmatch(a):
            return (f'settle needs <id> <rule> <approver> <expires>, and {what} is '
                    + ('missing' if not a.strip() else 'not a plain name of at most 80 letters, digits, spaces and _#@.:+/^~=-'))
    try:
        until = datetime.strptime(named[3], '%Y-%m-%d').date()
    except ValueError:
        return f'settle needs its expiry as a date, such as {today + timedelta(days=30)}'
    if not today < until <= today + timedelta(days=SETTLE_DAYS):
        return f'settle needs an expiry after today and at most {SETTLE_DAYS} days out, by {today + timedelta(days=SETTLE_DAYS)}'
    return None


def head_of(ws, review):
    try:
        r = subprocess.run([str(Path(ws) / 'slots' / 'code-host'), 'status', review], cwd=ws, capture_output=True, text=True,
                           timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        row = json.loads(r.stdout.splitlines()[0]) if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None
    head = row.get('head') if isinstance(row, dict) else None
    return head if isinstance(head, str) and FINDING_ID.fullmatch(head) else None


def merge_check(ws, args, use=None):
    # a commit pushed after the approval was never approved
    import event
    if len(args) != 1 or not FINDING_ID.fullmatch(args[0]):
        return 'merge needs one review request id of at most 80 letters, digits and _#.:-, never an option or a path', None, None
    review = args[0]
    unnamed = common.review_unnamed(approval.approved_config(ws), review)
    if unnamed:
        return f'merge of {review}: {unnamed}. Nothing was merged', None, None
    if use:
        return (None, None, use.head) if review == use.review else (f'merge of {review}: its proof is for {use.review}', None, None)
    given = event.merge_yes(ws, review)
    if given is None:
        skipped = common.skipped_files(common.load_events(ws)[1])
        if skipped:
            return f'merge of {review}: a ledger file was skipped, and it may hold a used yes: {skipped[0]}. Nothing was merged', None, None
        again = (f'. A yes for it is on record and used, and the same words are the same yes, whoever types them: the approver types it '
                 f'in other words, for example "Yes, merge {review} at <the full head commit>"') if event.used_merge_yeses(ws, review) else event.not_counted(ws, event.MERGE_GATE, review)
        return (f"merge needs an approver's yes naming the review request {review} that no merge has used yet: they type it in a "
                f'session and the gate hook records it, with the head commit they saw, when the merge command is run{again}. Nothing was merged'), None, None
    head = head_of(ws, review)
    if head is None:
        return (f'the head commit of {review} could not be read from the code-host slot (status), and a yes binds to the head the '
                'approver saw. Nothing was merged'), None, None
    if given.get('head') != head:
        return (f"the yes for {review} was given at {given.get('head') or 'a head that was not recorded'} and {review} is now at {head}: "
                'a new yes is needed. Nothing was merged'), None, None
    return None, given, head


def merge_refusal(ws, args):
    return merge_check(ws, args)[0]


def at_refusal(args):
    if len(args) == 1 and FINDING_ID.fullmatch(args[0]):
        return None
    return 'at needs one commit id of at most 80 letters, digits and _#.:-, never an option or a path'


def fetch_refusal(ws, args):
    if len(args) != 2 or not all(FINDING_ID.fullmatch(a) for a in args):
        return ('fetch needs one item id and one attachment id, each of at most 80 letters, digits and _#.:-, never an option or '
                'a path: one attachment per call')
    rel = f'{ATTACH_DIR}/{args[0]}/{args[1]}'
    why = common.path_problem(ws, rel)
    if why:
        return why
    if os.path.lexists(Path(ws) / rel):
        return f'{rel} already exists: fetch never writes over a file'
    if (Path(ws) / '.git').exists() and not common.git(ws, 'check-ignore', '-q', rel)[0]:
        return f'git would take {rel}: add {ATTACH_DIR}/ to .gitignore first, so a fetched file never reaches history'
    return None


def fetched_row(ws, args):
    rel = f'{ATTACH_DIR}/{args[0]}/{args[1]}'
    f = Path(ws) / rel
    if f.is_symlink() or not f.is_file():
        f.unlink(missing_ok=True)
        return None, f'the tracker slot did not leave a file at {rel}'
    if f.stat().st_size > ATTACH_MAX:
        f.unlink()
        return None, f'the attachment is over 25 MB, so it was not kept'
    data = f.read_bytes()
    return {'path': rel, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}, None


def attach_refusal(ws, args):
    if len(args) != 2 or not FINDING_ID.fullmatch(args[0]):
        return 'attach needs one item id and one file', None
    base = Path(ws).absolute()
    rel = os.path.relpath(Path(args[1]) if Path(args[1]).is_absolute() else base / args[1], base)
    why = common.path_problem(ws, rel)
    if why:
        return why, None
    import hooks
    if hooks.credential_file(rel):
        return f'{rel} is named like a credential, so it is not attached: a credential never leaves the machine', None
    if not (base / rel).is_file():
        return f'{rel} is not a file of the workspace', None
    return None, str(base / rel)


def not_agents(ws, name, call):
    tracked, asked = name == 'tracker' and call[0] in ITEM_WRITES, name == 'ask' and call[0] in ('notify', 'ask')
    if not (tracked or asked):
        return None
    import agent
    who = agent.acting(ws)
    if not who:
        return None
    if tracked:
        why = agent.not_ours(ws, who, call[1] if len(call) > 1 else '')
        return why and f'{why}. This clone acts as the agent {who}, which writes only to an item assigned to it in one of its states'
    try:
        text = (Path(ws) / call[1 if call[0] == 'notify' else 2]).read_text(encoding='utf-8')
    except (IndexError, OSError, ValueError) as e:
        return (f'This clone acts as the agent {who}, and the {call[0]} is refused: its text could not be read to check it '
                f'holds one line ({type(e).__name__})')
    why = agent.unfit(text, asking=call[0] == 'ask')
    return why and f'This clone acts as the agent {who}, and the {call[0]} is refused: {why}'


def unapproved(ws, name, call, opened=(), left_out=None):
    # the gate hook reads the line as typed; these are the arguments the shell made of it, variables included
    import event
    import hooks
    import merge_grant
    import prepush
    import window
    if not any(os.environ.get(v) for v in prepush.SESSION_MARKS) or hooks.hook_mode(ws, 'gate') != 'block':
        return None
    said = ' '.join(call)
    here = common.active(ws, os.environ.get('CLAUDE_CODE_SESSION_ID'))
    lines = [e for e in (common.session_events(ws, here[0]) if here else [])
             if e.get('ev') == 'approve' and approval.names(said, str(e.get('key') or e.get('subject') or ''))]
    held = approval.standing(ws) if any(e.get('via') == 'grant' for e in lines) else ()
    for gate, pattern in hooks.gate_patterns(approval.approved_config(ws), ws):
        if gate in opened or not (pattern.search(f'slot.py WS {name} {said}') or pattern.search(f'slots/{name} {said}')):
            continue
        # the hook also takes a yes that names the action and not the subject
        words, mine = approval.action_words(gate), [e for e in lines if e.get('gate') == gate]
        # one from another window is used up here, so any other comes first
        whys = []
        for e in sorted(mine, key=lambda e: bool(e.get('code'))):
            whys.append(approval.line_problem(ws, e, words, words) or e.get('code') and window.slot_problem(ws, e, [name, *call])
                        or e.get('via') == 'grant' and merge_grant.claim(ws, held, e))
            if not whys[-1]:
                break
        if not whys or whys[-1]:
            if whys and left_out is not None:
                left_out.append(event.left_out_said(mine[-1].get('key') or mine[-1].get('subject'), whys, *([window.IN_SESSION] if e.get('code') else [])))
            return gate
    return None


def main(argv=None, use=None):
    # `use` is a merge that merge_grant.py proved, and no command line can give one
    argv = list(sys.argv[1:] if argv is None else argv)
    timeout = TIMEOUT
    if '--timeout' in argv[3:]:
        at = argv.index('--timeout', 3)
        timeout = int(argv[at + 1])
        del argv[at:at + 2]
    rows_only = '--rows' in argv[3:]
    if rows_only:
        del argv[argv.index('--rows', 3)]
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    ws, name, *call = argv
    why = team_refusal(ws, name, call) if name not in SLOTS else None
    if name == 'findings' and call[0] == 'settle':
        why = settle_refusal(call[1:], datetime.now(timezone.utc).date())
    if name == 'findings' and call[0] == 'at':
        why = at_refusal(call[1:])
    if name == 'packages' and call[0] == 'versions':
        why = versions_refusal(call[1:])
    spending = None
    if name == 'code-host' and call[0] == 'merge':
        why, given, head = merge_check(ws, call[1:], use)
        spending = (given, head)
        lost = given and not why and common.ledger_refusal(ws, given['sid'])
        why = why or lost and f'{lost}. Nothing was merged'
    fetching, to_run = name == 'tracker' and call[0] == 'fetch', list(call)
    if spending and not why:
        to_run.append(spending[1])
    if fetching:
        why = fetch_refusal(ws, call[1:])
    if name == 'tracker' and call[0] == 'attach':
        why, full = attach_refusal(ws, call[1:])
        to_run = [*call[:2], full]
    if why:
        print(why, file=sys.stderr)
        return 2
    rel = f'slots/{name}'
    why = common.path_problem(ws, rel)
    if why:
        print(why, file=sys.stderr)
        return 2
    if not (Path(ws) / rel).is_file():
        print(f'the {name} slot is not filled in: the team writes {rel} (contract: protocols/slots.md). Until then, ask the '
              'person to do this step and tell you the result', file=sys.stderr)
        return NOT_FILLED
    left_out = []
    gate = unapproved(ws, name, call, (approval.MERGE_GATE,) if use else (), left_out)
    if gate:
        print(f'"{gate}" is a gated action and this session holds no recorded yes for it that names what this call names. '
              'Type the command plainly so the gate can ask an approver, and run it again after their yes' + ''.join(left_out), file=sys.stderr)
        return 2
    why = not_agents(ws, name, call)
    if why:
        print(why, file=sys.stderr)
        return 2
    if fetching:
        landing = Path(ws) / ATTACH_DIR / call[1] / call[2]
        landing.parent.mkdir(parents=True, exist_ok=True)
        to_run.append(str(landing))
    why = use and use.start()
    if why:
        print(why, file=sys.stderr)
        return 2
    if spending:
        import event
    once = spending and not use and spending[0].get('code')
    if once:
        # a yes from another window opens one try, so it is used before the call
        try:
            event.spend_merge_yes(ws, *spending)
        except (OSError, SystemExit) as e:
            print(f'the yes could not be recorded as used, so nothing was merged: {shown(getattr(e, "strerror", None) or e, 500)}', file=sys.stderr)
            return 2
    try:
        r = subprocess.run([str(Path(ws) / rel), *to_run], cwd=ws, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        print(f'the {name} slot did not answer in {timeout} seconds and was stopped. Nothing it may have done is known: check '
              'before running it again', file=sys.stderr)
        return TIMED_OUT
    except OSError as e:
        print(f'the {name} slot could not be run ({e}): {rel} must be a program the machine can start', file=sys.stderr)
        return 2
    if spending and r.returncode == 0 and not once:
        try:
            use.done() if use else event.spend_merge_yes(ws, *spending)
        except (OSError, SystemExit) as e:
            print(f'the merge was made, and its yes is not on record as used: {shown(getattr(e, "strerror", None) or e, 500)}', file=sys.stderr)
    said, unranked = r.stdout, set()
    if fetching:
        row, why = fetched_row(ws, call[1:]) if r.returncode == 0 else (None, None)
        if r.returncode != 0:
            (Path(ws) / ATTACH_DIR / call[1] / call[2]).unlink(missing_ok=True)
        if why:
            print(why, file=sys.stderr)
            return 1
        said = json.dumps(row) + '\n' if row else ''
    if name == 'findings' and r.returncode == 0 and call[0] in FINDING_FIELDS:
        rows, why = finding_rows(call[0], r.stdout, datetime.now(timezone.utc).timestamp(), severity.table(ws), unranked)
        if why:
            print(f'what the findings slot answered to {call[0]} cannot be used, so none of it is shown: {why}', file=sys.stderr)
            return 1
        said = ''.join(json.dumps(row) + '\n' for row in rows)
    if name == 'packages' and r.returncode == 0 and call[0] == 'versions':
        rows, why = version_rows(r.stdout)
        if why:
            print(f'what the packages slot answered to versions cannot be used, so none of it is shown: {why}', file=sys.stderr)
            return 1
        said = ''.join(json.dumps(row) + '\n' for row in rows)
    if name == 'code-host' and r.returncode == 0 and call[0] == 'diff':
        said, why = diff_text(r.stdout)
        if why:
            print(f'what the code host answered to diff cannot be used, so none of it is shown: {why}', file=sys.stderr)
            return 1
    print(f'(What the {name} slot answered is {"on standard output" if rows_only else "below"}. It is {DATA}.)',
          file=sys.stderr if rows_only else sys.stdout)
    shown_lines = lines(said)
    if shown_lines or not rows_only:
        print('\n'.join(shown_lines))
    if r.stderr.strip():
        print('\n'.join(lines(r.stderr)), file=sys.stderr)
    for label in sorted(unranked):
        print(severity.unmapped(label), file=sys.stderr)
    return r.returncode


if __name__ == '__main__':
    sys.exit(main())
