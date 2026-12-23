#!/usr/bin/env python3
"""The ready-for-release gate: what must hold before an item goes out, and the one place that says so.

A person signs every item before release, whatever its colour. The signature names the commit and the base branch it was
measured against, and it survives a merge of that base branch and nothing else: the carry compares the change the item makes
on top of its base at the signed commit with the one it makes at the head, so a second update round keeps it too. The record
of an item is sessions/agents/releases/<item>.json, where no worker's sandbox may write.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import colours  # noqa: E402
import common  # noqa: E402
import event  # noqa: E402
from untrusted import state_note  # noqa: E402

Refused = colours.Refused
CHECKS = ('tests', 'review', 'proof')
REMOTE = 'origin'
SESSION = re.compile(r'[0-9a-f]{8}[0-9a-f-]*')
COMMIT = re.compile(r'[0-9a-f]{7,64}')
BASE = re.compile(r'[\w][\w./-]{0,99}')
HUNK = re.compile(rb'(?m)^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@')
INDEX = re.compile(rb'(?m)^index [0-9a-f]+\.\.[0-9a-f]+(?: \d+)?\n')


def now_stamp(now=None):
    return datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if now else \
        datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def path(ws, item):
    if not colours.ITEM.fullmatch(str(item)):
        raise Refused(f'{str(item)[:60]!r} is not an item id')
    return Path(ws) / 'sessions' / 'agents' / 'releases' / f'{item}.json'


def load(ws, item):
    rec = {'signature': None, 'evidence': None, 'raised': None}
    f = path(ws, item)
    if f.is_file():
        rec.update(json.loads(f.read_text(encoding='utf-8')))
    return rec


def save(ws, item, rec):
    f = path(ws, item)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps(rec, indent=1, sort_keys=True), encoding='utf-8')
    os.replace(tmp, f)


def git(repo, *args, data=None, raw=False):
    try:
        r = subprocess.run([*common.GIT, '-C', str(repo), *args], capture_output=True, text=not raw, input=data, timeout=60,
                           env=common.read_only_git(os.environ))
    except (OSError, subprocess.SubprocessError) as e:
        raise Refused(f'git could not run in {repo}: {type(e).__name__}')
    if r.returncode:
        why = r.stderr.decode('utf-8', 'replace') if raw else r.stderr or r.stdout
        raise Refused(f'git {args[0]} failed: {why.strip()[:120]}')
    return r.stdout


def resolve(repo, ref):
    """The full commit id `ref` names, never read as an option."""
    return git(repo, 'rev-parse', '--verify', '--quiet', '--end-of-options', f'{ref}^{{commit}}').strip()


def trusted(repo, base):
    """The tip of the base branch as the team's shared remote has it, after a fetch. A local branch of the same name is never
    read: whoever holds the clone can move it."""
    if not BASE.fullmatch(str(base)):
        raise Refused(f'{str(base)[:60]!r} is not a branch name')
    try:
        git(repo, 'fetch', '-q', '--end-of-options', REMOTE, f'refs/heads/{base}')
    except Refused:
        pass
    try:
        return resolve(repo, f'refs/remotes/{REMOTE}/{base}')
    except Refused:
        raise Refused(f'{REMOTE}/{base} is not known here: the base is read as the team shared it, never from a local branch')


def shared(repo, commit):
    """Refuse a commit the team's remote does not hold: only what everyone can see is measured."""
    if not git(repo, 'for-each-ref', '--contains', commit, '--format=%(refname)', f'refs/remotes/{REMOTE}').strip():
        raise Refused(f'{commit[:12]} is not on the shared remote {REMOTE}, so nothing is measured from it')


def own_diff(repo, tip, commit):
    """(the commit the change is measured from, a digest of the change `commit` makes on top of `tip`). Every byte of the
    diff counts but the line numbers of its hunks and the blob ids of its index lines, which move when the base does."""
    mb = git(repo, 'merge-base', '--end-of-options', tip, commit).strip()
    diff = git(repo, 'diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--binary', '--end-of-options', mb, commit, raw=True)
    return mb, hashlib.sha256(HUNK.sub(b'@@ @@', INDEX.sub(b'', diff))).hexdigest()


def sign(ws, item, repo, commit, base, by, now=None):
    if by != 'person':
        raise Refused('a person signs a release: an agent never does')
    path(ws, item)
    commit = resolve(repo, commit)
    shared(repo, commit)
    mb, patch = own_diff(repo, trusted(repo, base), commit)
    rec = load(ws, item)
    seen = rec['evidence'] or {}
    rec['signature'] = {'commit': commit, 'base': base, 'merge_base': mb, 'patch': patch, 'by': by, 'at': now_stamp(now),
                        'checks': seen.get('checks', {}) if seen.get('head') == commit else {}}
    warning = outside_days(ws, rec['signature']['at'])
    if warning:
        tell(ws, item, warning)
    save(ws, item, rec)
    if colours.in_colour(ws, item) == 'green':
        event.green_step(ws, event.SIGNATURES, 'card', 'signed', item, head=commit, unchanged=seen.get('head') == commit)
    return [warning] if warning else []


def outside_days(ws, at):
    """A warning when the time `at` is not within the team's release days, else None."""
    import approval
    import hours
    cfg = approval.approved_config(ws)
    when = datetime.strptime(at, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()
    if hours.is_open(cfg, 'release_days', when):
        return None
    return f"it was signed outside release days ({hours.describe(cfg, 'release_days')})"


def tell(ws, item, text):
    """The warning on the item and in the notice. A slot that is not filled in leaves the warning in the verdict alone."""
    import run
    try:
        f = state_note(ws, 'release-note.txt', f'{item}: {text}\n')
    except OSError as e:
        raise Refused(f'the note for {item} was not written: {str(e)[:100]}')
    run.slot_rows(ws, 'tracker', 'comment', str(item), f)
    notice(ws, f'{item}: {text}')


def notice(ws, text):
    """The team is told through the card agent's own notice, the one sender of notices; a workspace with none is not told."""
    import agent
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')):
        try:
            if agent.spec(ws, f.stem)['kind'] == 'card':
                agent.notify(ws, f.stem, text)
                return
        except (OSError, ValueError, SystemExit):
            continue


def carried(repo, signature, head):
    """(True, '') while the change the item makes on the shared base is the one that was signed, else (False, why). The
    carry is measured from the signed commit's own base, which must still be part of the shared base branch."""
    if head == signature['commit']:
        return True, ''
    try:
        head = resolve(repo, head)
        shared(repo, head)
        tip = trusted(repo, signature['base'])
        try:
            git(repo, 'merge-base', '--is-ancestor', '--end-of-options', signature['merge_base'], tip)
        except Refused:
            return False, 'the base it was signed against is no longer part of the shared base branch'
        same = own_diff(repo, tip, head)[1] == signature['patch']
    except Refused as e:
        return False, str(e)
    return (True, '') if same else (False, 'the change itself moved since it was signed')


def record(ws, item, head, checks, now=None):
    rec = load(ws, item)
    rec['evidence'] = {'head': head, 'at': now_stamp(now), 'checks': checks}
    save(ws, item, rec)


def verdict_of(ok, why):
    return {'pass': ok, 'why': '' if ok else why}


def at_head(row, head):
    if row is None:
        return 'the code host does not list the review request'
    if row.get('head') != head:
        return 'the review request is at another commit than the one released'
    return None


def tests_check(row, head):
    why = at_head(row, head)
    if why:
        return verdict_of(False, why)
    ran = row.get('checks') or {}
    odd = [f'{n} is {s}' for n, s in sorted(ran.items()) if s != 'passed']
    return verdict_of(bool(ran) and not odd, 'no check ran' if not ran else 'check ' + ', '.join(odd))


def reviewed_at(ws, review, head):
    """Whether a review agent finished its review of `review` at exactly `head`. The code host's approvals carry no head,
    so an approval on its own never counts."""
    import agent
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')):
        try:
            if agent.spec(ws, f.stem).get('kind') != 'review':
                continue
            rec = agent.load(ws, f.stem, 'reviews').get(str(review)) or {}
        except (OSError, ValueError, SystemExit):
            continue
        if rec.get('state') == 'reviewed' and head and rec.get('head') == head:
            return True
    return False


def same_session(a, b):
    """Whether two ids name one session: the runtime prints a short id and stamps the full one."""
    short, full = sorted((str(a), str(b)), key=len)
    return short == full or bool(SESSION.fullmatch(short)) and full.startswith(short)


def other_review(ws, item, review, head):
    """(whether a session other than the item's own finished a review of `review` at `head`, what the records say if none did)."""
    events, earlier, why = common.whole_ledger(ws), '', ''
    opened = [e for e in events if e.get('ev') == 'start' and e.get('subject') == item and e.get('kind') != 'review']
    wrote = {e['sid'] for e in opened}
    own = {x for e in events if e['sid'] in wrote for x in (e['sid'], e.get('worker' if e.get('ev') == 'spawn' else 'sitting')) if x}
    for done in reversed([e for e in events if e.get('kind') == 'review' and e.get('ev') in ('end', 'spawn') and e.get('outcome') == 'done']):
        ledger = [e for e in events if e['sid'] == done['sid'] and e.get('ev') in ('start', 'end')]
        helper, said = done.get('worker'), ledger if done['ev'] == 'end' else [done]
        ref, at = [*(done.get('refs') or [said[0].get('subject')]), ''][:2]
        if ref != str(review):
            continue
        # a helper's free name may be the name of another session's helper too
        ids = {done['sid'], helper if SESSION.fullmatch(str(helper)) else None, *(e.get(k) for e in (*ledger, done) for k in ('sitting', 'parent'))}
        if item in {e.get('bound') for e in (*ledger, done)} or any(same_session(a, b) for a in ids - {None} for b in own):
            why = why or ("the review on record is by the item's own session, a helper of it, or a session in the item's record "
                          'folder or checkout: review it from another folder')
        elif not opened or not opened[-1].get('sitting'):
            why = why or (f'no start line says which assistant session did {item} last (one from before the upgrade cannot): the session '
                          'that did it closes its record and opens the item again (event.py close, open, and close again before confirm), and a review of this head '
                          'then counts. If that session is gone, do the item again in a new one and have it reviewed again')
        elif any(e.get('bound') is None or not e.get('sitting') for e in said) or done['ev'] == 'spawn' and not helper:
            why = why or 'the records do not show which session reviewed it'
        elif not COMMIT.fullmatch(str(at)):
            why = why or 'a review of it ended without naming the head it read'
        elif head and head.startswith(at):
            return True, ''
        else:
            earlier = earlier or f"reviewed at {at[:7]}, not at the head {(head or 'unknown')[:7]}"
    return False, earlier or why


def review_agents(ws):
    """(whether the workspace keeps a review agent, the specs that cannot be read or name no kind)."""
    import agent
    found, odd = False, []
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')):
        try:
            kind = agent.spec(ws, f.stem).get('kind')
        except (OSError, ValueError, SystemExit):
            kind = None
        if not isinstance(kind, str) or not kind.strip():
            odd.append(f'agents/{f.name}')
        found = found or kind == 'review'
    return found, odd


def review_check(ws, row, head):
    why = at_head(row, head)
    if why:
        return verdict_of(False, why)
    if not reviewed_at(ws, row.get('review'), head):
        return verdict_of(False, f'no review finished at {head[:7]}')
    open_findings = row.get('open_findings') or 0
    return verdict_of(not open_findings, f'{open_findings} open finding(s) on the review request')


def proof_check(ws, item, head):
    import outward
    try:
        proof = outward.handed(ws, item)['proof']
        posted = outward.progress(ws)[1].get(item, {})
    except outward.Unread as e:
        return verdict_of(False, str(e))
    if proof is None:
        return verdict_of(False, 'no proof was handed over')
    text = outward.proof_digest(proof)
    if posted.get('commit') != head or posted.get('proof') != text or outward.proof_gap(posted, text):
        return verdict_of(False, 'the proof on the item is not this commit\'s')
    return verdict_of(head[:7] in proof, 'the proof does not name the head')


def evidence(ws, item, head, review, now=None):
    """The one writer of what the gate reads: read the three checks at `head` from the code host and the item's proof, and
    record each pass or fail. The ready step runs it; the gate reads nothing else."""
    import run
    rows = run.slot_rows(ws, 'code-host', 'list')
    row = next((r for r in rows or [] if str(r.get('review')) == str(review)), None)
    checks = {'tests': tests_check(row, head), 'review': review_check(ws, row, head), 'proof': proof_check(ws, item, head)}
    record(ws, item, head, checks, now)
    return checks


def decide(ws, item, head, repo=None, now=None):
    """{'release', 'waits', 'warnings', 'colour', 'failed'}: whether the item at `head` may go out, and what a person is
    waiting on when it may not. A failed Green check raises the item to Amber in its release record."""
    import outward
    rec = load(ws, item)
    colour = colours.effective(colours.load(ws, item))[1]
    old = outward.old_proof(ws, item, f", and `run.py publish {item}`, or its agent's hand-over, posts it")
    waits, warnings, failed = [old] if old else [], [], []
    if colour == 'green':
        seen = rec['evidence']
        if not seen or seen['head'] != head:
            waits.append('its release checks are not recorded at this head: the ready step records them')
        else:
            failed = [n for n in CHECKS if not seen['checks'].get(n, {}).get('pass')]
        if failed:
            rec['raised'] = {'head': head, 'to': 'amber', 'failed': failed}
            save(ws, item, rec)
            colour = 'amber'
            waits.append(f"{', '.join(failed)} failed, so it is raised to Amber")
    sig = rec['signature']
    if not sig:
        waits.append('no release signature yet: a person signs the item')
    else:
        ok, why = carried(repo, sig, head) if repo else (sig['commit'] == head, 'the head moved')
        if not ok:
            waits.append(f'it was signed at an earlier commit and {why}: a person signs it again')
        late = outside_days(ws, sig['at'])
        if late:
            warnings.append(late)
            waits.append(f'{late}: a person signs it again inside them.')
    return {'release': not waits, 'waits': waits, 'warnings': warnings, 'colour': colour, 'failed': failed}


def hand_over(ws, name, item, verdict, now):
    """(notes, files written) of what the gate does with a verdict for a person: a release it cannot let go is asked and
    written as a blocker row in the same step, a held ask outside people hours included, and once only while the row is open.
    A verdict that lets the release go clears the row."""
    import agent
    import hours
    import records
    cfg, key, wrote = agent.spec(ws, name), f'release:{item}', []
    held, day = agent.load(ws, name, 'blockers'), agent.stamp(now)[:10]
    log = lambda ev, **fields: wrote.append(agent.diary(ws, name, cfg['kind'], now, ev, **fields))
    if verdict['release']:
        if not records.clear(held, key, day, log):
            return [], []
        said = f'{item}: nothing waits on a person to release it'
    elif key in held and not held[key]['cleared']:
        return [], []
    else:
        why = '; '.join(verdict['waits'])
        if hours.open_now(ws, 'people_hours', now):
            ask = agent.question(ws, name, item, agent.shaped(
                f'{item} is ready for release. Do you sign it so it can go out?',
                'nothing goes out unsigned, so it waits until someone decides', why[:160], ('Sign it', 'Hold it'), 'b',
                'a signature is given on the exact change you have read'), research=why, now=now) or 'not asked'
        else:
            agent.hold(ws, name, f'{item} waits for a person to release it: {why}')
            ask = 'held until people hours'
        records.block(held, key, ask, day, log, missing=f'{item}: {why}', items=item, owner='a person', resume='a person signs it')
        said = f'{item}: handed to a person to release, {why}' + (f' (asked as {ask})' if ask not in ('not asked', 'held until people hours') else f' ({ask})')
    agent.mark(ws, name, 'blockers', json.dumps(held))
    return [said], wrote + records.write(ws, name, {'blockers.md': records.blockers(held, name)})


def ready(ws, name, item, head, review, now):
    """(notes, files written) of the ready step's part of the gate: the evidence is written by its one writer, then the
    verdict is read, and a person is asked at once for what is missing."""
    import agent
    if not head:
        verdict = {'release': False, 'waits': ['its hand-over names no commit, so a person releases it by hand'], 'warnings': [],
                   'colour': None, 'failed': []}
    else:
        evidence(ws, item, head, review, now)
        verdict = decide(ws, item, head, ws, now)
        kind = agent.spec(ws, name)['kind']
        seen = load(ws, item)['evidence']['checks']
        agent.green_step(ws, name, kind, now, 'ready', item, head=head, **{c: bool(seen.get(c, {}).get('pass')) for c in CHECKS})
        if verdict['failed']:
            agent.green_step(ws, name, kind, now, 'raised', item, head=head, failed=','.join(verdict['failed']))
    notes, wrote = hand_over(ws, name, item, verdict, now)
    return notes, [path(ws, item), *wrote]


def unreadable(ws, name, item, error, now):
    """(notes, files written) when the gate could not read what it needs: the item waits on a person, as a note and a blocker."""
    why = f'the release gate could not read what it needs ({str(error)[:100]})'
    verdict = {'release': False, 'waits': [why], 'warnings': [], 'colour': None, 'failed': []}
    try:
        notes, wrote = hand_over(ws, name, item, verdict, now)
    except (OSError, ValueError, Refused, SystemExit) as e:
        return [f'{item}: {why}, and it could not be handed to a person either ({str(e)[:80]})'], []
    return [f'{item}: {why}', *notes], wrote


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog='release_gate.py')
    p.add_argument('--ws', default='.')
    sub = p.add_subparsers(dest='verb', required=True)
    a = sub.add_parser('sign', help="a person's release signature on a commit the team's remote holds")
    a.add_argument('item')
    a.add_argument('commit')
    a.add_argument('--base', default='main')
    a.add_argument('--repo', default=None)
    c = sub.add_parser('check', help="whether the item at a commit may go out, and what it waits on")
    c.add_argument('item')
    c.add_argument('head')
    c.add_argument('--repo', default=None)
    args = p.parse_args(argv)
    ws = Path(args.ws).resolve()
    try:
        if args.verb == 'sign':
            import agent
            by = 'agent' if agent.acting(ws) else 'person'
            for line in sign(ws, args.item, args.repo or ws, args.commit, args.base, by):
                print(f'warning: {line}')
            print(f'{args.item}: signed at {args.commit[:12]}')
        else:
            v = decide(ws, args.item, args.head, args.repo or ws)
            print(json.dumps(v))
            return 0 if v['release'] else 1
    except Refused as e:
        print(f'release_gate.py: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
