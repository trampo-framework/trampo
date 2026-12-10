#!/usr/bin/env python3
"""The review agent: the first agent built on the agent foundation in agent.py. It reviews each open change request at
its head commit, one worker per change, and comments; it never approves, merges, pushes or resolves.

  agent.py --ws W run NAME            one tick (agents/NAME.yaml says kind: review)
  agent.py --ws W reviewed NAME REVIEW --findings FILE --diff FILE
                                      a worker's last word: the next tick checks its findings and posts what passes
  agent.py --ws W not-reviewed NAME REVIEW WHY
                                      a worker's word that it could not review the change, and why

agents/NAME.yaml (kind: review): assignee (the name the code host shows on the agent's comments), cap, interval, launch
(a program that makes a worktree for one review request, starts its worker, and prints the worktree as its last line),
review_minutes, intake_hours, max_comments.

A change whose diff touches a marked area (review_check.py --security) gets the security pass. The tick reads that diff
from the code host, never the one a worker hands over: the worker traces each marked file, a secret in the diff is posted
under its variable's name and its value is left out of all the review posts and keeps, and for a dependency manifest the
tick reads the findings slot `at` the change's base and head. A critical or high finding at head that base does not have
blocks the change, with a proof extract under sessions/agents/extracts/. Whatever stopped the pass is said on the change
as not a pass.
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path

import event
import review_check
import severity
from agent import (DAY, NOT_A_PASS, answered, begin, candidate, findings_answer, finish, forget, heard, ledger, load, mark, outside, say,
                   share, spec, stamp, start, tell, unranked, when)
from common import same
from run import slot_rows
from slot import diff_text
from untrusted import read_held, shown, walked

KIND = 'review'
FIELDS = '''assignee: {name}
cap: 1
interval: 15
launch: agents/launch-{name}.sh
review_minutes: 60
intake_hours: 2
max_comments: 20
'''
LESSONS = 'memory/review/lessons.md'
SUPPRESSIONS = 'memory/review/suppressions.md'
SEEDS = Path(__file__).resolve().parent.parent / 'seeds'
# a person's word on one of the agent's findings: "reject F2: why", "accept F1"; correct and overrule are rejections
DECIDED = re.compile(r'^\s*(accept|reject|overrule|correct)\w*\s+([\w.-]+)[\s:.,-]*(.*)', re.I | re.S)
SPOT = re.compile(r'\(([^()\s]+):(\d+)\)\s*$')
POST_CAP = 12
REPORT_MAX = 8 * 1024 * 1024
BLOCKING = ('critical', 'high')
EXTRACTS = Path('sessions') / 'agents' / 'extracts'


class Unread(ValueError):
    """A worker's file the tick will not read, said in words that quote nothing of the worker's."""


def tree_of(ws, said):
    """The worktree the launch program made for a change, from the last line it printed, or None: an existing absolute folder
    that is neither the workspace nor one holding it or the home folder. Recorded at launch, it is where the evidence is
    checked, whatever folder a worker's word names."""
    p = Path(str(said).strip())
    if not p.is_absolute() or not p.is_dir():
        return None
    real = Path(os.path.realpath(p))
    if any(real == b or real in b.parents for b in (Path(os.path.realpath(ws)), Path(os.path.realpath(Path.home())))):
        return None
    return str(real)


def from_unit(ws, ref, tree, path, what):
    """The bytes of the file a worker's word names as its `what`, read only from the change's own folders, sessions/<ref>/
    and the worktree recorded at launch, and never through a link. The tick runs outside every sandbox, so a word naming
    any other file would have it read, and post from, whatever the tick can read."""
    p = os.path.abspath(str(path or ''))
    real = Path(os.path.realpath(os.path.dirname(p))) / os.path.basename(p)
    for base, lead in ((Path(os.path.realpath(Path(ws) / 'sessions')), (ref,)), (Path(tree) if tree else None, ())):
        parts = real.relative_to(base).parts if base and base in real.parents else ()
        if parts[:len(lead)] == lead and len(parts) > len(lead):
            break
    else:
        raise Unread(f'its {what} lies outside sessions/{ref}/ and the worktree the launch program named')
    try:
        fd = walked(base, parts[:-1])
    except OSError:
        raise Unread(f'its {what} lies behind a link or a folder that is not there')
    try:
        raw, why = read_held(fd, parts[-1], REPORT_MAX)
    finally:
        os.close(fd)
    if why:
        raise Unread(f'its {what} {why}')
    return raw


def subject_of(ref):
    """The code host's name for a change as a ledger subject and file name: it is someone else's text."""
    return re.sub(r'[^A-Za-z0-9_.-]', '-', str(ref))[:40] or 'unnamed'


def log(ws, rec, ev, **fields):
    return ledger(ws, rec['sid'], KIND, ev, **fields)


def post(ws, ref, name, text):
    return slot_rows(ws, 'code-host', 'comment', ref, str(mark(ws, name, 'post', text))) is not None


def not_reviewed(ws, name, ref, rec, why, now):
    """Said on the change itself, so nobody reads the agent's silence as a pass; a person is told when even that fails."""
    text = (f'Not reviewed by {name}: {shown(why, 200)}. {NOT_A_PASS}: a person reviews this change, or {name} tries again '
            'in a day.')
    said = [] if post(ws, ref, name, f'severity: note\n{text}\n') else [f'{ref}: the code host refused the note too']
    if said:
        tell(ws, name, [f'not-reviewed:{ref}'], f'{ref}: {text}', now)
    rec.update(state='not-reviewed', at=now)
    return log(ws, rec, 'finding', verdict='not-reviewed', subject=rec['subject'], note=shown(why, 140)), said


def no_head(ws, name, ref, now):
    """Without a head commit a new commit cannot be told from none, so the review stops counting for anything later."""
    said = [] if post(ws, ref, name, f'severity: note\n{name} reviewed this change once. Later pushes cannot be re-reviewed '
                      f'because the code-host adapter gives no head commit: anything pushed after this review is not reviewed. '
                      f'{NOT_A_PASS}.\n') else [f'{ref}: the code host refused the note']
    tell(ws, name, [f'no-head:{ref}'], f'the code-host adapter gives no head commit, so commits added after a review of '
         f'{ref} are not reviewed. The adapter needs to return head on list and status.', now, every=float('inf'))
    return [f'{ref}: the adapter gives no head, said on the change and told', *said]


def lesson(ws, rec, finding, why, now):
    """A candidate only. The heading quotes nothing, because the health check reads a heading as a claim, and the entry
    names no account: the change on the code host says who."""
    spot = SPOT.search(str(finding.get('text') or ''))
    entry = (f"\n## candidate: finding {shown(finding.get('id'), 20)} on {rec['subject']} overruled ({stamp(now)[:10]}, {rec['sid']})\n"
             'Status: candidate\n'
             f"Finding: {rec['subject']} {shown(finding.get('id'), 20)}, {shown(finding.get('severity'), 20)}"
             f"{', at ' + shown(spot[1], 120) if spot else ''}: {shown(finding.get('text'), 300)}\n"
             f'Overruled by a person: {shown(why, 400)}\n'
             '**How to apply:** none yet. A person accepts or declines it; until then no review checks against it.\n')
    return candidate(ws, rec['sid'], LESSONS, SEEDS / LESSONS, entry)


def outcomes(ws, name, cfg, rec, now):
    """Ledger lines for what the agent posted and what people said of it, and the runaway check."""
    rows = slot_rows(ws, 'code-host', 'findings', rec['ref'])
    if rows is None:
        return [], []
    seen, posted, touched, notes = rec.setdefault('seen', {}), rec.setdefault('posted', {}), [], []
    table, labels = severity.table(ws, review_check.CODE), set()
    rank = lambda r: severity.rank(r.get('severity'), table, labels)
    by_me = [r for r in rows if same(r.get('by') or '', cfg['assignee'])]
    mine = {str(r.get('id')): r for r in by_me if str(r.get('severity')).lower() != 'note'}
    ref_of = lambda i: [f"{rec['subject']}:{shown(i, 20)}"]
    for i in mine:
        if i not in seen:
            seen[i] = 'posted'
            touched.append(log(ws, rec, 'finding', verdict='posted', subject=rec['subject'], refs=ref_of(i),
                               rank=severity.RANKS[rank(mine[i])]))
    for r in rows:
        m = DECIDED.match(str(r.get('text') or ''))
        i = m[2].rstrip('.') if m else None
        # a rejection keeps a finding from being raised again, so the change's author deciding would silence its own review
        if r in by_me or not m or seen.get(i) != 'posted' or not rec.get('author') or same(r.get('by') or '', rec['author']):
            continue
        verdict = 'accepted' if m[1].lower() == 'accept' else 'rejected'
        seen[i] = verdict
        touched.append(log(ws, rec, 'finding', verdict=verdict, subject=rec['subject'], refs=ref_of(i)))
        if verdict == 'rejected':
            spot = SPOT.search(str(mine[i].get('text') or ''))
            if spot and spot[0].strip('() ') in posted:
                posted[spot[0].strip('() ')]['refuted'] = True
            touched.append(lesson(ws, rec, mine[i], m[3] or 'no reason given', now))
            if severity.RANKS[rank(mine[i])] == 'critical':
                label = shown(str(mine[i].get('severity')).upper(), 20)
                tell(ws, name, [f'refuted-blocker:{rec["ref"]}:{i}'], f'a person rejected its {label} {shown(i, 20)} on {rec["ref"]}, '
                     'with their reason on the change. Worth a look at what the agent got wrong.', now, every=float('inf'))
                notes.append(f"{rec['ref']}: a rejected {label} told")
    for i, r in mine.items():
        if seen[i] == 'posted' and r.get('state') == 'resolved':
            seen[i] = 'accepted'
            touched.append(log(ws, rec, 'finding', verdict='accepted', subject=rec['subject'], refs=ref_of(i)))
    if len(by_me) > int(cfg.get('max_comments', 20)) and not rec.get('ceiling'):
        rec['ceiling'] = True
        mark(ws, name, 'pause', stamp(now))
        tell(ws, name, [f'ceiling:{rec["ref"]}'], f'paused itself: {len(by_me)} of its comments on {rec["ref"]}, over its '
             f'limit of {cfg.get("max_comments", 20)}. A person reads the change, then resumes it with agent.py resume {name}.',
             now, every=float('inf'))
        notes.append(f"{rec['ref']}: over {cfg.get('max_comments', 20)} comments, paused")
    unranked(ws, name, labels, now)
    return touched, notes


def tick(ws, name, now=None):
    now = now or time.time()
    cfg, held = begin(ws, name, now)
    if held:
        return finish(ws, name, held, share(ws, name, now) if held == 'paused' else [])
    rows = slot_rows(ws, 'code-host', 'list')
    if rows is None:
        said = 'the code-host slot gave no answer, so no change is reviewed this tick and none counts as reviewed'
        tell(ws, name, ['code-host'], said, now)
        return finish(ws, name, 'no-code-host', [f'{name}: {said}'])
    pool, recs, intake = load(ws, name, 'pool'), load(ws, name, 'reviews'), load(ws, name, 'intake')
    notes, touched, word, reported = [], [], 'idle', []
    for ref, entry, said in heard(ws, name, list(pool), now):
        had = ref in pool and ref in recs and said.get('verb') in ('reviewed', 'not-reviewed')
        t, n = report(ws, name, ref, said, pool, recs, now)
        touched, notes = touched + t, notes + n
        mark(ws, name, 'pool', json.dumps(pool))
        mark(ws, name, 'reviews', json.dumps(recs))
        forget(ws, name, ref, entry)
        reported += [ref] * had
    if reported:
        t, n = outside(ws, name, cfg, reported, now)
        touched, notes = touched + t, notes + n
    still = {str(r.get('review')): str(r.get('author') or '') for r in rows}
    for ref, rec in list(recs.items()):
        rec['author'] = still.get(ref) or rec.get('author')
        t, said = outcomes(ws, name, cfg, rec, now)
        touched, notes = touched + t, notes + said
        if ref in pool and now - when(pool[ref]) > float(cfg.get('review_minutes', 60)) * 60:
            del pool[ref]
            t, said = not_reviewed(ws, name, ref, rec, f"the worker did not report within {cfg.get('review_minutes', 60)} minutes", now)
            touched.append(t)
            notes += [f'{ref}: not reviewed, the worker did not report in time', *said]
        if ref not in still:
            pool.pop(ref, None)
            intake.pop(ref, None)
            for i, verdict in rec.get('seen', {}).items():
                if verdict == 'posted':
                    touched.append(log(ws, rec, 'finding', verdict='ignored', subject=rec['subject'], refs=[f"{rec['subject']}:{shown(i, 20)}"]))
            done = rec['state'] == 'reviewed'
            touched.append(log(ws, rec, 'end', outcome='done' if done else 'abandoned',
                               goal_met='reviewed, and every finding left with the people' if done else None))
            del recs[ref]
    paused = mark(ws, name, 'pause').exists()
    for row in rows:
        ref, head = str(row.get('review')), str(row.get('head') or '')
        rec = recs.get(ref)
        if str(row.get('author') or '').strip().casefold() == str(cfg['assignee']).strip().casefold():
            continue
        if rec and rec['state'] == 'reviewed' and not head and not rec.get('headless'):
            rec['headless'] = True
            notes += no_head(ws, name, ref, now)
        moved = rec and head and rec.get('head') and head != rec['head'] and rec['state'] != 'working'
        if rec and not moved and (rec['state'] != 'not-reviewed' or now - rec['at'] < DAY):
            continue
        if intake.get(ref, [None])[0] != head:
            intake[ref] = [head, now]
        if paused:
            continue
        if len(pool) >= int(cfg['cap']):
            word = 'capped' if word == 'idle' else word
            if now - intake[ref][1] > float(cfg.get('intake_hours', 2)) * 3600 and tell(
                    ws, name, [f'intake:{ref}:{head}'], f'{ref} has waited over {cfg.get("intake_hours", 2)} hours for a '
                    f'review at its head, with every worker busy. It is not reviewed yet; {NOT_A_PASS}.', now, every=float('inf')):
                notes.append(f'{ref}: waiting for a review, told')
            continue
        if not rec:
            subject = subject_of(ref)
            rec = recs[ref] = {'ref': ref, 'subject': subject, 'sid': f'{subject}-{event.stamp()}', 'seen': {}, 'author': still[ref]}
            touched.append(log(ws, rec, 'start', subject=subject))
        rec['head'], rec['base'] = head, str(row.get('base') or '')
        ok, said = start(ws, cfg, pool, ref, now)
        if ok:
            rec.update(state='working', at=now, tree=tree_of(ws, said))
            intake.pop(ref, None)
            word = 'launched'
            notes.append(f'{ref}: review worker started')
        else:
            t, told = not_reviewed(ws, name, ref, rec, f'the worker did not start ({said or "no reason given"})', now)
            touched.append(t)
            notes += [f"{ref}: not reviewed, the worker did not start ({shown(said or 'no reason given', 120)})", *told]
    mark(ws, name, 'pool', json.dumps(pool))
    mark(ws, name, 'reviews', json.dumps(recs))
    mark(ws, name, 'intake', json.dumps(intake))
    return finish(ws, name, word, notes + share(ws, name, now, sorted(set(map(str, touched)))))


def without(value, secrets):
    """The worker's value with each secret the diff writes left out, before any of it is cut short, posted or kept."""
    if isinstance(value, str):
        return review_check.hidden(value, secrets)
    if isinstance(value, list):
        return [without(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: without(v, secrets) for k, v in value.items()}
    return value


def checked(ws, rec, findings, diff, labels, now):
    """(summary paragraph, finding paragraphs, what to remember of each posted finding, files written): the evidence rules,
    the team's suppressions and the security pass applied in code, so a worker cannot post past them. A label that maps to
    no rank goes into labels."""
    if not rec.get('tree'):
        raise Unread('the launch program named no worktree for this change, so its evidence cannot be checked')
    data = json.loads(from_unit(ws, rec['ref'], rec['tree'], findings, 'findings file'))
    diff = from_unit(ws, rec['ref'], rec['tree'], diff, 'diff').decode('utf-8', errors='replace')
    if not isinstance(data, dict) or not isinstance(data.get('findings', []), list) or not all(
            isinstance(f, dict) for f in data.get('findings', [])):
        raise ValueError('the findings file holds no table with a list of findings')
    rules_file = Path(ws) / SUPPRESSIONS
    rules = review_check.suppressions(rules_file.read_text(encoding='utf-8')) if rules_file.is_file() else []
    before = [{**p, 'open': not p.get('refuted')} for p in rec.get('posted', {}).values()]
    rows, keep = review_check.check(data, rec['tree'], diff, before, POST_CAP, rules, severity.table(ws, review_check.CODE), labels)
    # the worker read the change's own text, which can lead it to leave a file or a secret out of the diff it hands over
    hosted, unread = answered(ws, 'code-host', 'diff', rec['ref'])
    hosted, unread = diff_text(hosted) if hosted is not None else (None, unread)
    secrets = review_check.secrets(hosted or '')
    values = [s[3] for s in secrets + review_check.secrets(diff)]
    data, rows = without(data, values), [(i, without(f, values), why) for i, f, why in rows]
    kept = [f for i, f, _ in rows if i in keep]
    unchecked = [f"Unchecked security finding, dropped by the evidence rules: {shown(f.get('title'), 120)} "
                 f"({shown(f.get('path'), 120)}:{f.get('line')}): {why}." for i, f, why in rows if i not in keep and f.get('category') == 'security']
    found, passed, files = security(ws, rec, data, hosted, unread, kept, secrets, labels, now)
    summary = (f"Reviewed at {shown(data.get('head_commit'), 40)}: {shown(data.get('summary'), 1500)} Posted {len(kept)} of "
               f"{len(rows)} findings. {' '.join(unchecked + passed)} This is not an approval.")
    # an unmapped label is the worker's own text, so the code host gets its rank instead
    said = lambda f: 'critical' if severity.word(f.get('severity')) in labels else shown(f.get('severity'), 20).lower()
    paragraphs = [f"severity: {said(f)}\n{shown(f.get('category'), 30)}: {shown(f.get('title'), 160)}. "
                  f"{shown(f.get('body'), 1200)} ({shown(f.get('path'), 160)}:{f['line']})" for f in kept] + found
    remember = {f"{f['path']}:{f['line']}": {'path': f['path'], 'line': f['line'], 'category': f.get('category'),
                                             'quote': f.get('evidence_quote', '')} for f in kept}
    return summary, paragraphs, remember, files


def security(ws, rec, data, diff, unread, kept, secrets, labels, now):
    """(finding paragraphs, the summary's sentences, files written) of the security pass over the code host's diff of a
    change: each secret it writes named by its variable, each marked file traced, and the findings at a dependency change's
    head set against its base. Whatever stopped the pass, the diff not given included, is said as not a pass."""
    if diff is None:
        return [], [f'{NOT_A_PASS}: the code host gave no diff of this change to run the security pass on ({shown(unread, 200)}).'], []
    named = ' '.join(f"{f.get('title')} {f.get('body')}" for f in kept if f.get('category') == 'security')
    found = [f'severity: blocker\nsecurity: A secret is written into the change as {shown(name, 80)}. Its value is left out here: '
             f'take it out of the change and its history, and replace it. ({shown(path, 160)}:{line})'
             for path, line, name, _ in secrets if name not in named]
    areas = review_check.marked(diff, review_check.marks(ws))
    if not areas:
        return found, [], []
    stopped = [shown(why, 200) for why in review_check.untraced(data.get('security_pass'), areas)]
    blocks, fixed, files = [], [], []
    if review_check.DEPENDENCIES in areas:
        blocks, fixed, why, files = against_base(ws, rec, labels, now)
        stopped += [why] if why else []
    said = [f"Security pass over {', '.join(areas)}."]
    said += [f'Blocked: {len(blocks)} critical or high at head that base does not have.'] if blocks else []
    gone = ', '.join(f"{shown(r['id'], 80)} ({r['rank']})" for r in fixed)
    said += [f'Fixed at head: {gone}.'] if fixed else []
    said += [f"{NOT_A_PASS}: {'; '.join(stopped)}."] if stopped else [f'{NOT_A_PASS}.'] if blocks else ['Nothing found blocks it.']
    return found + blocks, said, files


def against_base(ws, rec, labels, now):
    """(blocking finding paragraphs, critical or high findings at base gone at head, why the comparison could not run or
    None, the extract written) of the findings slot's answers `at` the change's base and head. The tick asks, since a worker
    holds no credential, and keys each finding by its source and id."""
    seen = {}
    for side in ('base', 'head'):
        commit = str(rec.get(side) or '')
        if not commit:
            return [], [], f'the code host gave no {side} commit for this change', []
        rows, why, raw = findings_answer(ws, now, 'at', commit, unranked=labels)
        if rows is None:
            return [], [], f'the findings slot gave no findings at the {side} commit: {why}', []
        seen[side] = (commit, {(r['source'], r['id']): r for r in rows}, raw)
    before, after = seen['base'][1], seen['head'][1]
    new = [r for k, r in after.items() if k not in before and r['rank'] in BLOCKING]
    fixed = [r for k, r in before.items() if k not in after and r['rank'] in BLOCKING]
    if not new:
        return [], fixed, None, []
    rel = EXTRACTS / f"{rec['subject']}-{subject_of(seen['head'][0][:12])}.json"
    extract(Path(ws) / rel, rec['subject'], seen, new, fixed)
    return [f"severity: blocker\nsecurity: {r['rank']} finding {shown(r['id'], 80)} from {shown(r['source'], 80)} is at the change's "
            f"head and not at its base, so it blocks the change until a person resolves it. Its proof extract is {rel.as_posix()}."
            for r in new], fixed, None, [Path(ws) / rel]


def extract(f, review, seen, new, fixed):
    """The proof a later fix cites: ids, ranks and sources at base and head, and the hash of each raw answer. Never the
    rows' other fields, which may carry advice or a secret."""
    bare = lambda rows: [{'id': r['id'], 'rank': r['rank'], 'source': r['source']} for r in rows]
    side = lambda s: {'commit': seen[s][0], 'sha256': hashlib.sha256(seen[s][2].encode('utf-8')).hexdigest(),
                      'findings': bare(seen[s][1].values())}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({'review': review, 'base': side('base'), 'head': side('head'), 'new': bare(new), 'fixed': bare(fixed)},
                            indent=1) + '\n', encoding='utf-8')


def reported(ws, name, ref, why=None, findings=None, diff=None):
    """A worker's last word on its change, left for the tick: posting from the worker would skip the pause and the
    damaged-state check the tick opens with."""
    spec(ws, name)
    if ref not in load(ws, name, 'pool') or ref not in load(ws, name, 'reviews'):
        raise SystemExit(f'agent.py: {name} has no worker on {ref}, so there is nothing to report')
    files = {k: os.path.abspath(v) for k, v in (('findings', findings), ('diff', diff)) if v}
    say(ws, name, 'reviewed' if why is None else 'not-reviewed', ref, why=why, **files)
    return f'{ref}: reported; the next tick of {name} posts what passes, or says why it did not'


def report(ws, name, ref, said, pool, recs, now):
    """(ledger paths, notes) of one worker's word applied: its checked findings posted, or not reviewed and why."""
    if said.get('verb') not in ('reviewed', 'not-reviewed') or ref not in pool or ref not in recs:
        return [], [f'{shown(ref, 40)}: a report on a change {name} has no worker on was set aside']
    rec, why = recs[ref], None if said['verb'] == 'reviewed' else str(said.get('why') or 'no reason given')
    del pool[ref]
    files = []
    if why is None:
        labels = set()
        try:
            summary, paragraphs, remember, files = checked(ws, rec, said.get('findings'), said.get('diff'), labels, now)
        except Unread as e:
            why = str(e)
        except Exception as e:  # the worker's files are its own text: whatever breaks on them is this change's alone
            why = f'its findings or diff could not be read ({type(e).__name__})'
    if why is None:
        unranked(ws, name, labels, now)
        if not post(ws, ref, name, f'severity: note\n{summary}\n') or (paragraphs and not post(ws, ref, name, '\n\n'.join(paragraphs) + '\n')):
            why = 'the code host refused the comment'
        else:
            rec.setdefault('posted', {}).update(remember)
            rec.update(state='reviewed', at=now)
            return files, [f'{ref}: reviewed']
    t, told = not_reviewed(ws, name, ref, rec, why, now)
    return [t, *files], [f'{ref}: not reviewed, {shown(why, 140)}', *told]
