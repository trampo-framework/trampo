#!/usr/bin/env python3
"""Measures a team can trust: the label check, escapes and the card-or-build split of a finding.

  learning.py WORKSPACE due             say whether the label check is due; changes nothing
  learning.py WORKSPACE labels          show 10 inferred labels at random, one at a time, for a person to confirm or correct
  learning.py WORKSPACE labels --anyway the same before it is due

The label check is for a person at a keyboard: an agent's tick and a session start only say it is due.
"""
import argparse
import os
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import common
import event

CADENCES = {'daily': 1, 'weekly': 7, 'monthly': 30, 'ad hoc': None}
DRAW, WINDOW_DAYS = 10, 28
CORRECTED = 'corrected in the label check'
WHAT_HAPPENED = {'fixed': 'a later head changed the cited line', 'accepted': 'a person accepted it or marked it resolved',
                 'accepted-risk': 'a person accepted the risk', 'rejected': 'a person rejected it',
                 'ignored': 'the change closed and nobody answered it'}
FIX_DAYS, SCAN_DAYS, MEANINGFUL = 14, 30, 4
COMMIT = re.compile(r'[0-9a-f]{7,64}')


def named(cfg):
    return str(cfg.get('label_check')).strip().lower().replace('-', ' ') if 'label_check' in cfg else 'weekly'


def problem(cfg):
    if named(cfg) not in CADENCES:
        return 'label_check: in workspace.yaml is daily, weekly, monthly or ad hoc: a person sets it'


def epoch(ts):
    try:
        return datetime.strptime(str(ts), common.TS).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0


def check_sids(events):
    return {e.get('sid') for e in events if e.get('ev') == 'start' and e.get('subject') == 'label-check'}


def last_checked(events):
    sids = check_sids(events)
    times = [epoch(e.get('ts')) for e in events if e.get('ev') == 'end' and e.get('sid') in sids and e.get('outcome') == 'done']
    return max(times) if times else None


def due(ws, now):
    days = CADENCES.get(named(common.config(ws)))
    if days is None:
        return False
    last = last_checked(common.load_events(ws)[0])
    return last is None or now - last >= days * 86400


def day(now, back=0):
    return (datetime.fromtimestamp(now, timezone.utc) - timedelta(days=back)).strftime('%Y-%m-%d')


def draw(ws, since, until, rng, count=DRAW):
    events = common.load_events(ws)[0]
    checked = {tuple(e['refs']) for e in events if e.get('ev') == 'labelcheck' and e.get('refs')}
    where = {tuple(e['refs']): e['note'] for e in events if event.measured(e) and e.get('verdict') == 'posted' and e.get('refs')
             and e.get('note')}
    pool = [{**e, 'where': where.get(tuple(e['refs']), e.get('note') if e.get('note') != CORRECTED else '')}
            for e in event.settled(events)
            if event.label_key(e) and event.in_window(e, since, until) and tuple(e['refs']) not in checked]
    return rng.sample(pool, min(count, len(pool)))


def due_notice(ws, now):
    if not due(ws, now) or not draw(ws, day(now, WINDOW_DAYS), None, random.Random(0), 1):
        return None
    return (f"the label check is due ({named(common.config(ws))}): a person runs `python3 -B core/scripts/learning.py . labels` "
            'and confirms or corrects the inferred labels it shows. Nothing runs it for them.')


def shown_label(e):
    return (f"{e['refs'][0]} ({e.get('rank') or 'no rank'}, {e.get('category') or 'no class'})\n"
            f"  finding: {e.get('where') or 'not kept for this one'}\n"
            f"  inferred outcome: {e['verdict']} ({WHAT_HAPPENED[e['verdict']]})\n"
            f"  enter if it is right, or the right outcome ({', '.join(event.LABELLED)}): ")


def run_check(ws, now, ask, rng=None, since=None, until=None, count=DRAW):
    import telemetry
    if telemetry.in_worker():
        sys.exit('the label check is a person\'s: an agent or a worker never answers it')
    rng, since = rng or random.Random(), since or day(now, WINDOW_DAYS)
    drawn = draw(ws, since, until, rng, count)
    if not drawn:
        return 'no inferred label to check in this window'
    import agent
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime('%Y%m%dT%H%M%S')
    sid = f'label-check-{stamp}'
    event.emit(ws, event.emit_args(sid=sid, kind='review', ev='start', subject='label-check'))
    matched = done = 0
    try:
        for e in drawn:
            while True:
                answer = ask(shown_label(e)).strip().lower()
                if answer in ('', *event.LABELLED):
                    break
            right = answer in ('', e['verdict'])
            if not right:
                event.write_finding(ws, sid, verdict=answer, subject=e.get('subject'), refs=e['refs'], rank=e.get('rank'),
                                    note=CORRECTED, category=e.get('category'))
            event.write_label_check(ws, sid, e.get('subject'), e['refs'][0], e['verdict'], right)
            matched, done = matched + right, done + 1
    except EOFError:
        pass
    complete = done == len(drawn)
    event.emit(ws, event.emit_args(sid=sid, kind='review', ev='end', outcome='done' if complete else 'parked',
                                   **({'goal_met': f'{done} of {len(drawn)} drawn labels checked by a person'} if complete else {})))
    return f'labels checked: {done}, matched {matched}, corrected {done - matched}'


def lines_of(diff):
    import review_agent
    added, removed, old, new, hunk = set(), set(), None, None, False
    for line in diff.splitlines():
        if line.startswith('diff --git '):
            hunk = False
        elif hunk and line[:1] in '+-':
            text = line[1:]
            if len(re.sub(r'\W', '', text)) >= MEANINGFUL:
                (added if line[0] == '+' else removed).add((new if line[0] == '+' else old, review_agent.line_key(text)))
        elif line.startswith('@@'):
            hunk = True
        elif line.startswith('--- '):
            old = line[4:].split('\t')[0].removeprefix('a/')
        elif line.startswith('+++ '):
            new = line[4:].split('\t')[0].removeprefix('b/')
    return added, removed


def touched(release_diff, fix_diff):
    added, removed = lines_of(fix_diff)
    return bool(lines_of(release_diff)[0] & (removed - added))


def copies(declared, areas):
    entry, found = os.path.expanduser(declared.rstrip('/')), []
    if os.path.isabs(entry):
        return [entry] if os.path.isdir(entry) else []
    name = common.repository_name(entry)
    for area in (Path(os.path.realpath(a)) for a in areas):
        for folder in [area, *(sorted(area.iterdir()) if area.is_dir() else [])]:
            if folder.is_dir() and (folder.name == name or common.git(folder, 'config', '--get', 'remote.origin.url')[1].rstrip('/') == entry) \
                    and common.git(folder, 'rev-parse', '--git-dir')[0]:
                found.append(str(folder))
    return found


def clones(ws):
    areas = common.areas()
    return [folder for entry in common.listed(common.config(ws), 'repositories') for folder in copies(entry, areas)]


def default_branch(repo):
    head = common.git(repo, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD')
    for name in ([head[1]] if head[0] and head[1] else []) + ['main', 'master']:
        if common.git(repo, 'rev-parse', '--verify', '--quiet', f'{name}^{{commit}}')[0]:
            return name
    return None


def whole_change(repo, commit):
    main = default_branch(repo)
    full = common.git(repo, 'rev-parse', commit)
    base = common.git(repo, 'merge-base', main, commit) if main and full[0] else (False, '')
    if not base[0]:
        return None
    start = f'{commit}^1' if base[1] == full[1] else base[1]
    ok, diff = common.git(repo, 'diff', '-U0', '--no-color', '--no-ext-diff', '--no-textconv', start, commit)
    return diff if ok else None


def fix_within(ws, commit, first_watch):
    for repo in clones(ws):
        if not common.git(repo, 'cat-file', '-e', f'{commit}^{{commit}}')[0]:
            continue
        release = whole_change(repo, commit)
        made = common.git(repo, 'show', '-s', '--format=%ct', commit)
        found, log = common.git(repo, 'log', '--no-merges', '--format=%H %ct', f'{commit}..HEAD')
        if release is None or not made[0] or not made[1].isdigit() or not found:
            return None
        for sha, when in (l.split() for l in log.splitlines()):
            if int(made[1]) <= int(when) <= first_watch + FIX_DAYS * 86400:
                shown, diff = common.git(repo, 'show', '-U0', '--no-color', '--no-ext-diff', '--no-textconv', '--format=', sha)
                if not shown:
                    return None
                if touched(release, diff):
                    return True
        return False
    return None


def passed_stages(ws, item, held, events):
    ref = held.get('review') if isinstance(held, dict) else None
    out = []
    if isinstance(ref, str) and any(e.get('kind') == 'review' and e.get('subject') == ref and e.get('verdict') != 'not-reviewed'
                                    for e in events):
        out.append('review')
    report = Path(ws) / 'sessions' / str(item) / 'qa-report.md'
    try:
        if re.fullmatch(r'[\w#][\w.#:-]*', str(item)) and not report.is_symlink() and report.is_file() \
                and event.qa_last_pass(report.read_text(encoding='utf-8', errors='replace'))[2] == 'PASS':
            out.append('qa')
    except OSError:
        pass
    return out


def record_escapes(ws, name, kind, now):
    # never raises: the release tick must not wait on it
    try:
        import agent
        import outward
        events = common.whole_ledger(ws)
        have = {e.get('subject') for e in events if e.get('ev') == 'escape' and e.get('refs')}
        state = {e.get('subject'): e.get('note') for e in events if e.get('ev') == 'escape' and e.get('note') in event.SCAN_STATES}
        failed = {e['refs'][0] for e in events if e.get('ev') == 'usage' and e.get('refs') and isinstance(e.get('usage'), dict)
                  and e['usage'].get('check') == 'release' and e['usage'].get('verdict') == 'FAIL'}
        try:
            held = outward.progress(ws)[1]
        except outward.Unread:
            held = {}
        day_sid = []

        def write(item, why):
            stages = [] if why in event.SCAN_STATES else passed_stages(ws, item, held.get(item), events)
            if not stages and why not in event.SCAN_STATES:
                return
            day_sid[:] = day_sid or [agent.day_ledger(ws, name, kind, now)]
            event.write_escape(ws, day_sid[0], kind, item, why, stages)
            if why in event.SCAN_STATES:
                state[item] = why
            else:
                have.add(item)

        for item in sorted(failed - have):
            write(item, 'watch-failed')
        for item, ts in event.release_times(events).items():
            commit = (held.get(item) or {}).get('commit') if isinstance(held.get(item), dict) else None
            if item in have or now - epoch(ts) > SCAN_DAYS * 86400:
                continue
            try:
                found = fix_within(ws, commit, epoch(ts)) if COMMIT.fullmatch(str(commit)) else None
            except Exception:  # noqa: BLE001
                found = None
            if found:
                write(item, 'fix-within-14-days')
            elif (found is None) != (state.get(item) == 'not-scanned') and (found is None or item in state):
                write(item, 'not-scanned' if found is None else 'scanned')
    except (Exception, SystemExit):  # noqa: BLE001
        pass


def card_gap(ws, items):
    # only the snapshot: the record is one a worker writes
    import card_check
    codes = [(card_check.snapshot_of(ws, i) or {}).get('code') for i in items or ()]
    return 'criterion-gap' if 1 in codes else 'build-miss' if codes and set(codes) == {0} else None


def main(argv):
    p = argparse.ArgumentParser(prog='learning.py', description=__doc__.split('\n\n')[0])
    p.add_argument('ws')
    p.add_argument('verb', choices=('due', 'labels'))
    p.add_argument('--anyway', action='store_true')
    p.add_argument('--since')
    a = p.parse_args(argv)
    now = datetime.now(timezone.utc).timestamp()
    if a.verb == 'due':
        print(due_notice(a.ws, now) or 'the label check is not due')
        return 0
    if not (due(a.ws, now) or a.anyway or named(common.config(a.ws)) == 'ad hoc'):
        print('the label check is not due; --anyway runs it now')
        return 0
    if not sys.stdin.isatty():
        print('the label check needs a person at the keyboard to answer')
        return 2
    print(run_check(a.ws, now, input, since=a.since))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
