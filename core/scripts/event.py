#!/usr/bin/env python3
"""The Trampo ledger and the journal.

  event.py open    --ws DIR --kind KIND --subject NAME [--session ID] [--source S] [--parent SID] [--note TEXT]
                   (start a ledger for this subject, or pick up the one left open, and name it for the prompt hook)
  event.py close   --ws DIR [--session ID] (--outcome O [--goal-met HOW] [--fp F] [--prior P] [--refs a,b] | --park --cause C [--ask A]) [--note TEXT]
                   (end the ledger, or park it on a person with no end; safe to run twice)
  event.py emit    --ws DIR --sid SID --kind KIND --ev EV [--subject NAME] [--parent SID] [--cause TAG] [--subtag TEXT]
                   [--ask CLASS] [--ask-kind concept|access|merge|framework|process] [--by agent|review] [--source S] [--risk R] [--prior P] [--fp SYSTEM:CLASS]
                   [--outcome O] [--goal-met HOW] [--refs a,b] [--min N] [--note TEXT] [--usage JSON]
                   [--worker ID] [--model NAME] [--effort LEVEL] [--what W] [--severity S] [--verdict V] [--rank R]
  event.py report  --ws DIR [--since DAY] [--until DAY]   (sessions, touches by cause, blocks, outcomes, repeated failure classes)
  event.py waiting --ws DIR                               (every block nobody has cleared, oldest first)
  event.py whoami  --ws DIR                               (who this machine says is at the keyboard)
  event.py journal --ws DIR --sid SID --path REL (--from FILE | --remove | --diff | --restore | --adopt --accepted-by NAME)
                   [--approval proposals/X.md]            (storage: files only: every memory write, with its whole text)

The lists each field takes are in core/schemas/event.schema.json; the rules are in protocols/write.md.
"""
import argparse
import collections
import difflib
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import card_check
import checks
import common
import hours
import severity
from common import append, config, identity, load_events, path_problem, session_events, state_dir, stats_lines, storage_of
from untrusted import DATA, FILE_LINE_CHARS, SID_RE, lines as file_lines, outlast_reader, shown

KINDS = ('adhoc', 'card', 'triage', 'run', 'review', 'monitor')
EVS = ('start', 'touch', 'block', 'clear', 'spawn', 'end', 'usage', 'wrong')
# Written only by the code that checks them: the gate hook records a person's yes, the journal its own writes
OWN_WRITER = {'approve': "the gate hook, when it reads an approver's own yes", 'write': 'event.py journal', 'remove': 'event.py journal',
              'spend': 'slot.py, when a merge uses an approver\'s yes',
              'settle': 'the rule book, when an approved rule settles findings or a rule runs dry (findings_rules.py)',
              'finding': 'the review agent, from what it posted and what people said of it (review_agent.py)',
              'comments': "the review agent, from the code host's diff of a change it reviewed (review_agent.py)",
              'promoted': 'the review agent, on the day its daily pass first reads a candidate as accepted (review_agent.py)',
              'replay': 'the review agent, when a person has it replay the held-out set (review_judge.py)',
              'judged': 'the review agent, when a person has it judge a reviewer change (review_judge.py)',
              'escape': 'the release monitor, from a failed release watch or a fix within 14 days of a release (learning.py)',
              'version': 'the prompt hook, when the version of Trampo changed under a running session (hooks.py)',
              'labelcheck': 'the label check, when a person confirms or corrects an inferred label (learning.py)'}
# `untagged` is what the prompt hook writes before the close gives a touch its cause
CAUSES = ('criteria', 'direction', 'verification', 'tooling', 'collision', 'approval-gate', 'prompt', 'intake', 'other', 'untagged')
ASKS = ('grant', 'secret', 'access', 'direction', 'scope', 'environment', 'reviewer', 'ci')
# what an ask to the owner is about, beside what it asks the person for: a concept ask is one the specification should
# have settled, so its count per run is the measure readiness is judged by
ASK_KINDS = ('concept', 'access', 'merge', 'framework', 'process')
BYS = ('agent', 'review')
# A class of work is channel plus fp, so a free-text channel would split one class in two
SOURCES = ('tracker', 'chat', 'email', 'monitoring', 'person', 'other')
RISKS = ('low', 'medium', 'high')
PRIORS = ('found', 'missed', 'none')
OUTCOMES = ('done', 'parked', 'abandoned', 'no-action', 'card-raised', 'handed-off')
EFFORTS = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'unknown')
WHATS = ('direction', 'action')
SEVERITIES = ('safety', 'quality', 'velocity')
# what became of one review finding: posted by the agent, then decided by a person or left undecided when the change
# closed, or a change the agent could not review. fixed: a later head changed the lines it cites. missed: first posted on
# lines unchanged since a head the review had already been reported at
FINDING_VERDICTS = ('posted', 'accepted', 'accepted-risk', 'fixed', 'rejected', 'ignored', 'missed', 'not-reviewed')
LABELLED = ('fixed', 'accepted', 'accepted-risk', 'rejected', 'ignored')
# who missed a finding that proved real: the card's criteria did not cover it, or they did and the build missed it
GAPS = ('criterion-gap', 'build-miss')
ESCAPE_STAGES = ('review', 'qa')
ESCAPE_WHYS = ('watch-failed', 'fix-within-14-days')
SCAN_STATES = ('not-scanned', 'scanned')
NOTE_CAP, SUBTAG_CAP = 140, 40
CATEGORY = re.compile(r'[a-z0-9][a-z0-9_.-]{0,39}')
FORMS = ('check', 'standard', 'suppression')
NOT_A_PERSON = ('loop', 'peer', 'notification')
SPAWN_FIELDS = ('worker', 'model', 'effort')
FIELDS = ('parent', 'subject', 'cause', 'subtag', 'ask', 'ask_kind', 'by', 'source', 'risk', 'prior', 'fp', 'outcome', 'refs', 'min', 'note',
          'usage', *SPAWN_FIELDS, 'what', 'severity', 'verdict', 'rank')
GREEN_BAR = (14, 20)
SIGNATURES = 'release-signatures'
SUBJECT = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,59}')
SESSION_VAR = 'CLAUDE_CODE_SESSION_ID'


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest() if text is not None else ''


def stamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M')


def modes_sha(ws):
    """A short hash of the team's working instructions, so a review can compare sessions before and after an edit."""
    h = hashlib.sha256()
    for f in sorted((Path(ws) / 'modes').glob('*.md')):
        if not path_problem(ws, f'modes/{f.name}'):
            h.update(f.name.encode() + b'\0' + f.read_bytes() + b'\0')
    return h.hexdigest()[:12]


def fp_type(s):
    if not re.fullmatch(r'[\w.-]+:[\w.-]+', s):
        raise argparse.ArgumentTypeError(f'--fp is <system>:<failure-class>, got {s!r}')
    return s


def usage_type(s):
    try:
        obj = json.loads(s)
    except ValueError:
        obj = None
    flat = (str, int, float, bool, type(None))
    if not isinstance(obj, dict) or not all(isinstance(v, flat) or (isinstance(v, list) and all(isinstance(x, flat) for x in v))
                                            for v in obj.values()):
        raise argparse.ArgumentTypeError('--usage is a flat JSON object: values are scalars or lists of scalars')
    return obj


def day_type(s):
    try:
        datetime.strptime(s, '%Y-%m-%d')
    except ValueError:
        raise argparse.ArgumentTypeError(f'a day is YYYY-MM-DD, got {s!r}')
    return s


def emit_problem(ws, a):
    """Why this event may not be written, or None."""
    if a.ev in OWN_WRITER:
        return f'{a.ev} is never written by hand: only {OWN_WRITER[a.ev]} writes it'
    if a.note is not None and len(a.note) > NOTE_CAP:
        return f'--note is at most {NOTE_CAP} characters, got {len(a.note)}; the detail belongs in the session record'
    if a.subtag is not None and (a.ev not in ('touch', 'block') or len(a.subtag) > SUBTAG_CAP):
        return f'--subtag sharpens a cause: it goes on a touch or a block and is at most {SUBTAG_CAP} characters'
    if a.ask is not None and a.ev != 'block':
        return '--ask classes the human ask a block records, so it goes on a block'
    if a.ask_kind is not None and a.ev != 'block':
        return f"--ask-kind ({', '.join(ASK_KINDS)}) says what an ask to the owner is about, so it goes on a block"
    if a.min is not None and a.min < 0:
        return '--min is minutes, 0 or more'
    if (a.ev == 'usage') != (a.usage is not None):
        return '--usage goes on a usage event, and a usage event needs it'
    if a.ev != 'spawn' and any(getattr(a, k) is not None for k in SPAWN_FIELDS):
        return '--worker, --model and --effort describe what a spawn opened, so they go on a spawn'
    if (a.ev == 'wrong') != (a.what is not None) or (a.ev == 'wrong') != (a.severity is not None):
        return '--what and --severity describe a wrong direction or action: a wrong needs both and nothing else takes them'
    if (a.ev == 'finding') != (a.verdict is not None):
        return '--verdict says what became of a review finding: a finding needs it and nothing else takes it'
    if a.rank is not None and a.ev != 'finding':
        return '--rank is where a finding stands on the severity scale, so only a finding takes it'
    if a.ev == 'block' and a.cause in (None, 'untagged'):
        return f"a block needs --cause ({', '.join(c for c in CAUSES if c != 'untagged')}): a wait nobody can attribute is not counted"
    if a.ev == 'end':
        events = session_events(ws, a.sid)
        mine = [e.get('ev') for e in events]
        if 'start' not in mine:
            return (f'no start under sid {a.sid}, so there is nothing to end. A session that never opened a ledger is '
                    'backfilled first: event.py open, with --note backfilled')
        if 'end' in mine:
            return f'sid {a.sid} was already ended. More work on the subject opens a new ledger: event.py open'
        if a.outcome not in OUTCOMES:
            return f"an end needs --outcome, one of: {', '.join(OUTCOMES)}"
        opened = common.ledger_kind(events)
        if opened and a.kind != opened:
            return f'sid {a.sid} was opened as a {opened} ledger and a ledger keeps its kind: end it with --kind {opened}, not {a.kind}'
        if opened == 'triage' and a.outcome in INCIDENT_CLOSES:
            subject = next((e['subject'] for e in events if e.get('subject')), '')
            why = checks.incident_problem(ws, subject, a.sid)
            if why:
                return why
    done = a.ev == 'end' and a.outcome == 'done'
    if a.goal_met is not None and not done:
        return '--goal-met goes only on an end with --outcome done'
    if done and not (a.goal_met or '').strip():
        return ('a done end needs --goal-met "<how it was checked>": done means the goal in the record, in the '
                "requester's words, is met. If the work delivered less, park it and say what remains, or the requester "
                'narrows the goal on the record first')
    return None


def bound_item():
    """The item whose worker, or a helper of it, is writing, '' when none is, None when it cannot be told."""
    import run
    if os.environ.get(run.WORKER_ENV):
        return os.environ[run.WORKER_ENV]
    try:
        here = Path(os.path.realpath(os.getcwd()))
        trees = [(Path(os.path.realpath(folder)), str(b.get('item'))) for b in common.bindings()
                 for folder in (str(b.get('worktree')), Path(str(b.get('workspace')), 'sessions', str(b.get('item'))))]
        return next((item for tree, item in trees if tree in (here, *here.parents)), None if common.unread_bindings() else '')
    except (OSError, ValueError):
        return None


def replies(session):
    """(model, effort) of each reply in the session's own transcript, in order; 'unknown' where it does not say."""
    seen = {}
    for raw in (common.pinned_transcript(session) or '').split('\n'):
        try:
            e = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        msg = e.get('message') if isinstance(e, dict) and e.get('type') == 'assistant' and not e.get('isSidechain') else None
        model = msg.get('model') if isinstance(msg, dict) else None
        # the runtime's own notices stand in the transcript as replies of this model
        if isinstance(model, str) and model != '<synthetic>':
            seen[str(msg.get('id') or len(seen))] = (model if re.fullmatch(r'[\w.:/@\[\]-]{1,80}', model) else 'unknown',
                                                     e.get('effort') if e.get('effort') in EFFORTS else 'unknown')
    return list(seen.values())


def emit(ws, a):
    why = emit_problem(ws, a)
    if why:
        sys.exit(why)
    ev = {'kind': a.kind, 'ev': a.ev, **{k: getattr(a, k) for k in FIELDS}, 'who': identity(ws) or None,
          'dispatched': getattr(a, 'dispatched', None)}
    if a.goal_met:
        ev['goal_met'] = a.goal_met.strip()
    if a.ev in ('start', 'end', 'spawn'):
        ev.update(sitting=getattr(a, 'session', None) or common.runtime_session_id() or None, bound=bound_item())
    if a.kind == 'run' and a.ev in ('start', 'end'):
        ev['model'], ev['effort'] = (replies(ev['sitting']) or [('unknown', 'unknown')])[-1]
    if a.ev == 'start':
        ev.update(core_version=common.core_version(), modes_sha=modes_sha(ws))
    return append(ws, a.sid, ev)


def category_of(value):
    """A finding's category as a class name, or None when it is not a plain word: it is a worker's text."""
    word = str(value or '').strip().lower()
    return word if CATEGORY.fullmatch(word) else None


def write_finding(ws, sid, verdict, subject=None, refs=None, rank=None, note=None, category=None, review=None, head=None, gap=None):
    """The one place a finding line is written, as OWN_WRITER says. A verdict, rank or note the scales do not hold is refused
    with ValueError, the way the command line would have refused it."""
    if verdict not in FINDING_VERDICTS:
        raise ValueError(f'a finding verdict is one of {", ".join(FINDING_VERDICTS)}, got {verdict!r}')
    if rank is not None and rank not in severity.RANKS:
        raise ValueError(f'a finding rank is one of {", ".join(severity.RANKS)}, got {rank!r}')
    if note is not None and len(note) > NOTE_CAP:
        raise ValueError(f'a note is at most {NOTE_CAP} characters, got {len(note)}')
    if category is not None and category_of(category) != category:
        raise ValueError(f'a finding category is a lower-case word of at most 40 characters, got {category!r}')
    if gap is not None and gap not in GAPS:
        raise ValueError(f'a finding gap is one of {", ".join(GAPS)}, got {gap!r}')
    return append(ws, sid, {'kind': 'review', 'ev': 'finding', 'subject': subject, 'verdict': verdict, 'refs': refs, 'rank': rank,
                            'note': note, 'category': category, 'review': review, 'head': head, 'gap': gap, 'who': identity(ws) or None})


def write_escape(ws, sid, kind, item, why, stages=ESCAPE_STAGES):
    """The one place an escape line is written: a change that shipped and failed its watch or was fixed soon after, against the
    stages that let it through. A scan state (not-scanned, scanned) names no stage: it says whether the change's history could
    be read."""
    if why not in (*ESCAPE_WHYS, *SCAN_STATES):
        raise ValueError(f'an escape is one of {", ".join(ESCAPE_WHYS)}, got {why!r}')
    if why in SCAN_STATES:
        stages = ()
    elif not set(stages) <= set(ESCAPE_STAGES):
        raise ValueError(f'a stage is one of {", ".join(ESCAPE_STAGES)}, got {list(stages)!r}')
    return append(ws, sid, {'kind': kind, 'ev': 'escape', 'subject': item, 'note': why, 'refs': list(stages)})


def write_label_check(ws, sid, subject, ref, shown_verdict, matched):
    """The one place a label-check line is written: one inferred label a person saw, and whether they agreed."""
    return append(ws, sid, {'kind': 'review', 'ev': 'labelcheck', 'subject': subject, 'refs': [ref], 'verdict': shown_verdict,
                            'outcome': 'matched' if matched else 'corrected', 'who': identity(ws) or None})


def write_promoted(ws, sid, category, form):
    """The one place a promoted line is written: the day a person's acceptance of a class's candidate was first read."""
    if form not in FORMS or category_of(category) != category:
        raise ValueError(f'a promotion is a class name and one of {", ".join(FORMS)}, got {category!r} and {form!r}')
    return append(ws, sid, {'kind': 'review', 'ev': 'promoted', 'subject': category, 'note': form, 'who': identity(ws) or None})


COUNTS = ('added', 'comments', 'flags', 'confirmed', 'std01')


def write_comments(ws, sid, subject, review, head, counts):
    """The one place a comments line is written: the Python lines a reviewed change adds at one head, the comment and
    docstring lines among them, its std-01 flags, the flags a posted std-01 finding confirmed, and its posted std-01 findings."""
    return append(ws, sid, {'kind': 'review', 'ev': 'comments', 'subject': subject, 'review': review, 'head': head,
                            'usage': {k: counts[k] for k in COUNTS}, 'who': identity(ws) or None})


def write_replay(ws, sid, run, role, fp, refs, usage, outcome, note):
    """The one place a replay line is written: which changes a replay of the held-out set covered, at which fingerprint of the
    reviewer, what it spent and why it stopped."""
    return append(ws, sid, {'kind': 'review', 'ev': 'replay', 'subject': run, 'subtag': role, 'fp': fp, 'refs': refs, 'usage': usage,
                            'outcome': outcome, 'note': note[:NOTE_CAP], 'who': identity(ws) or None})


def write_judged(ws, sid, run, verdict, refs, usage, note):
    """The one place a judged line is written: the verdict on a reviewer change, the runs it was set against and every score."""
    return append(ws, sid, {'kind': 'review', 'ev': 'judged', 'subject': run, 'verdict': verdict, 'refs': refs, 'usage': usage,
                            'note': note[:NOTE_CAP], 'who': identity(ws) or None})


def emit_args(**given):
    """An emit as the other commands write one: every field the parser would set, None unless given."""
    return argparse.Namespace(**{**dict.fromkeys((*FIELDS, 'goal_met')), **given})


def waiting(ws):
    """Every block nobody has cleared, oldest first. An end, or a clear with no note, settles the blocks of its session; a clear with a note settles the blocks with that note."""
    open_now, subject = {}, {}
    for e in load_events(ws)[0]:
        if e.get('ev') == 'start':
            subject[e.get('sid')] = e.get('subject')
        if e.get('ev') == 'block':
            open_now.setdefault(e.get('sid'), []).append(e)
        elif e.get('ev') == 'clear' and e.get('note'):
            open_now[e.get('sid')] = [b for b in open_now.get(e.get('sid'), []) if b.get('note') != e.get('note')]
        elif e.get('ev') in ('clear', 'end'):
            open_now.pop(e.get('sid'), None)
    now = datetime.now(timezone.utc)

    def days(e):
        try:
            return (now - datetime.strptime(e.get('ts', ''), common.TS).replace(tzinfo=timezone.utc)).days
        except ValueError:
            return 0
    out = [{'sid': e.get('sid'), 'subject': e.get('subject') or subject.get(e.get('sid')), 'cause': e.get('cause'), 'ask': e.get('ask'),
            'note': e.get('note'), 'since': e.get('ts'), 'who': e.get('who'), 'days': days(e)} for es in open_now.values() for e in es]
    return sorted(out, key=lambda w: w['since'] or '')


def active_file(ws, session):
    return state_dir(ws) / (f'active-sid.{session}' if session and SID_RE.fullmatch(session) else 'active-sid')


def open_session(ws, a):
    if not SUBJECT.fullmatch(a.subject):
        sys.exit('--subject is a short plain name (letters, digits, _ . -): it becomes the ledger file name and the folder of the record')
    events = load_events(ws)[0]
    now = common.active(ws, a.session)
    if now:
        filed = next((e.get('subject') for e in events if e.get('sid') == now[0] and e.get('ev') == 'start'), None)
        if filed == a.subject:
            return f'open {now[0]} {now[1] or a.kind}'
        sys.exit(f'this assistant session already files under {now[0]} ({filed}). Close it first (event.py close), or keep '
                 'working under it. Never overwrite it, or the prompt hook files this work under the other subject')
    starts = [e for e in events if e.get('ev') == 'start' and e.get('subject') == a.subject]
    last = starts[-1]['sid'] if starts else None
    # its own file holds its end, and takes its next line
    lost = last and common.skipped_files(common.session_ledger(ws, last)[1])
    left_open = last and not lost and not any(e.get('ev') == 'end' for e in events if e.get('sid') == last)
    if left_open:
        sid, said = last, f'resumed {last} {a.kind} (left open, nothing written)'
    else:
        sid = f'{a.subject}-{stamp()}'
        while (Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl').exists():
            sid += 'x'
        note = ' '.join(x for x in (f'resumes {last}' if last else '', a.note or '') if x) or None
        emit(ws, emit_args(sid=sid, kind=a.kind, ev='start', subject=a.subject, source=a.source, parent=a.parent, note=note, session=a.session))
        said = f'opened {sid} {a.kind}' + (f' (after {last})' if last else '')
    f = active_file(ws, a.session)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'{sid} {a.kind}\n', encoding='utf-8')
    if a.kind == 'card':
        card_check.snapshot(ws, a.subject)
    return said


def untagged(events):
    """A person's prompts the hook counted that the close has not given a cause yet: each tagged touch stands for one of
    them. A loop wake, another agent's message and a notification are counted and never wait for a cause."""
    c = Counter(e.get('cause') or 'untagged' for e in events if e.get('ev') == 'touch' and e.get('prompt_origin') not in NOT_A_PERSON)
    return max(0, c['untagged'] - (sum(c.values()) - c['untagged']))


VERDICT_LINE = re.compile(r'(?m)^Verdict:(.*)$')
VERDICTS = ('PASS', 'FAIL', 'CANNOT-VERIFY')
# any reason reads as a skip: older records say "no local path", newer ones "no way to check it now"
SKIPPED = re.compile(r'SKIPPED: *(\S.*)')
SKIP_GATE = 'close a card with QA skipped'
OWNER_GATE = 'validate an item as its owner'
MERGE_GATE = 'merge a review request'


def qa_verdict(ws, subject):
    """(path, last verdict word or None, whether the report exists). A skip with its reason reads as SKIPPED."""
    rel = f'sessions/{subject}/qa-report.md'
    report = Path(ws) / rel
    if not report.is_file():
        return rel, None, False
    lines = VERDICT_LINE.findall(report.read_text(encoding='utf-8', errors='replace'))
    last = lines[-1].strip() if lines else None
    return rel, ('SKIPPED' if last and SKIPPED.fullmatch(last) else 'SKIPPED with no reason' if last == 'SKIPPED' else last), True


PASS_HEADING = re.compile(r'(?m)^## Pass\b.*$')
PASS_HEAD = re.compile(r'(?m)^## Pass\b.*?\bhead +`?([0-9a-fA-F]{7,64})\b')


def qa_last_pass(text):
    """(the text of the pass the last Verdict line closes, from its `## Pass` heading through that line, or None; the head
    that heading names, or None; the Verdict line's text, or None). Only that pass counts and its own heading must carry the
    head, so an earlier pass for another commit proves nothing about a later one."""
    last = list(VERDICT_LINE.finditer(text))
    if not last:
        return None, None, None
    headings = list(PASS_HEADING.finditer(text[:last[-1].start()]))
    if not headings:
        return None, None, last[-1].group(1).strip()
    found = PASS_HEAD.search(headings[-1].group(0))
    return text[headings[-1].start():last[-1].end()], (found[1].lower() if found else None), last[-1].group(1).strip()


def qa_head_of(text):
    """(the head the pass the last Verdict line closes names, or None; that line's text), from qa_last_pass."""
    return qa_last_pass(text)[1:]


def qa_head(ws, subject):
    """qa_head_of the subject's QA report, or (None, None) when it has none."""
    report = Path(ws) / f'sessions/{subject}/qa-report.md'
    return qa_head_of(report.read_text(encoding='utf-8', errors='replace')) if report.is_file() else (None, None)


HEAD_IN = re.compile(r'\bhead +`?([0-9a-fA-F]{7,64})\b')
SELF_HEADING = re.compile(r'(?m)^## Self review\b.*$')
SELF_STATUS = re.compile(r'(?m)^Self review: *(ran|not run\b.*)$')
READ_LINE = re.compile(r'(?m)^Read:(.*)$')
FINDINGS_LINE = re.compile(r'(?m)^Findings:(.*)$')
FINDINGS_END = re.compile(r'(?:Read|Self review):')
ITEM = re.compile(r'[ \t]*(?:[-*+]|\d+[.)])[ \t]+(.*)$')
VERDICT = re.compile(r'(?i):\s*(?:pass|(?:not applicable|n/a)\b.*|fixed\s+([0-9a-f]{7,64})|refuted\s*\(\s*\S.*\)|asked)\s*\.?\s*$')
NO_FINDINGS = re.compile(r'(?i)(?:pass|none|nothing|(?:not applicable|n/a)\b.*?)\s*\.?\s*')
SELF_REVIEW_CAP = 4 * 1024 * 1024
SelfReview = collections.namedtuple('SelfReview', 'head unanswered fixed')
BULLET = re.compile(r'[ \t]*[-*] +(.*)$')
MUTATION = re.compile(r'(?mi)^(?:[-*] )?Mutation: *([^|\n]+?) *\| *([^|\n]+?) *\| *applied: *(yes|no) *\| *([^|\n]+?) *\| *(\w[\w-]*) *$')


FENCE_LINE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
CLOSED_COMMENT = re.compile(r'<!--.*?-->')
INLINE_CODE = re.compile(r'(`+)(?:(?!\1).)+\1')


def visible(text):
    """The text with fenced code blocks and HTML comments left out, as a record shows it. An unclosed fence or comment hides
    the rest. What a record only quotes or hides proves nothing."""
    out, fence, comment = [], None, False
    for line in text.split('\n'):
        if comment:
            if '-->' not in line:
                continue
            line, comment = line.split('-->', 1)[1], False
        elif fence:
            m = FENCE_LINE.match(line)
            if m and m[1][0] == fence[0] and len(m[1]) >= len(fence) and not line.strip().strip(fence[0]):
                fence = None
            continue
        mask = INLINE_CODE.sub(lambda m: 'x' * len(m[0]), line)
        for m in reversed(list(CLOSED_COMMENT.finditer(mask))):
            line, mask = line[:m.start()] + line[m.end():], mask[:m.start()] + mask[m.end():]
        if '<!--' in mask:
            line, comment = line[:mask.index('<!--')], True
        m = FENCE_LINE.match(line)
        if m:
            fence = m[1]
            continue
        out.append(line)
    return '\n'.join(out)


def read_files(section):
    """The files a self review section names after `Read:`, on that line or as the bullets under it."""
    found = READ_LINE.search(section)
    if not found:
        return []
    items, rest = [found[1]], section[found.end():].split('\n')[1:]
    for line in rest:
        bullet = BULLET.fullmatch(line)
        if not bullet:
            break
        items.append(bullet[1])
    listed = re.split(r'[,;]|\n', re.sub(r'<[^<>]*>', '', ' , '.join(items)))
    return [f for f in (card_check.cell(i) for i in listed) if f and f.lower() != 'nothing']


def findings_of(section):
    """(unanswered, fixed commits) of a self review section's `Findings:` block. The block runs from the `Findings:` line to
    the `Read:` or `Self review:` line or the section's end; each bullet, numbered or plain line is one item and an indented
    line joins the item above. An item is answered when it ends in `: <verdict>`. With no `Findings:` line, or an empty
    block, nothing says what was found, so it counts as one item with no verdict."""
    found = FINDINGS_LINE.search(section)
    if not found:
        return 1, ()
    inline = found[1].strip()
    items = [] if not inline or NO_FINDINGS.fullmatch(inline) else [inline]
    for line in section[found.end():].split('\n')[1:]:
        if FINDINGS_END.match(line):
            break
        if not line.strip():
            continue
        item = ITEM.match(line)
        if item:
            items.append(item[1].strip())
        elif line[:1] in ' \t' and items:
            items[-1] += ' ' + line.strip()
        else:
            items.append(line.strip())
    if not items and not inline:
        return 1, ()
    verdicts = [VERDICT.search(i) for i in items]
    fixed = dict.fromkeys(v[1].lower() for v in verdicts if v and v[1])
    return sum(1 for v in verdicts if not v), tuple(fixed)


def self_review_of(text):
    """SelfReview(head, unanswered, fixed) of the last section of a self review record that ran: its last `Self review:`
    line says `ran` and its `Read:` names at least one file. A section that read no file is not run whatever it says. Only
    line starts count, and fenced or commented text is left out. None when no section ran."""
    text = visible(text)
    heads = list(SELF_HEADING.finditer(text))
    out = None
    for i, m in enumerate(heads):
        body = text[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        head, status = HEAD_IN.search(m.group(0)), SELF_STATUS.findall(body)
        if head and status and status[-1] == 'ran' and read_files(body):
            out = SelfReview(head[1].lower(), *findings_of(body))
    return out


def self_review_head_of(text):
    """The head of the last section of a self review record that ran, as self_review_of reads it."""
    record = self_review_of(text)
    return record.head if record else None


def self_review(ws, subject):
    """self_review_of the subject's self review record, or None when it has none or it cannot be read: a link, not a
    regular file, over SELF_REVIEW_CAP bytes or not text."""
    text = common.read_record(Path(ws) / f'sessions/{subject}/self-review.md', SELF_REVIEW_CAP)
    return self_review_of(text) if text is not None else None


def self_review_head(ws, subject):
    """The head self_review gives, or None."""
    record = self_review(ws, subject)
    return record.head if record else None


def qa_writes(ws, card):
    return common.proof_dir(ws) / 'qa-writes' / re.sub(r'[^\w.-]', '', str(card))


def report_hash(ws, card):
    """The sha256 of the card's QA report, 'none' when it has none, 'unreadable' when it is not a regular file we may read."""
    f = Path(ws) / f'sessions/{card}/qa-report.md'
    if not os.path.lexists(f):
        return 'none'
    text = common.read_record(f, 4 * 1024 * 1024)
    return 'unreadable' if text is None else hashlib.sha256(text.encode('utf-8')).hexdigest()


def note_path(ws, call):
    return common.proof_dir(ws) / 'qa-notes' / re.sub(r'[^\w.-]', '', str(call))[:120]


def qa_note(ws, call, card):
    """Before a tool call: note the hash of the card's QA report under the call's id."""
    common.write_record(note_path(ws, call), json.dumps({'card': str(card), 'sha256': report_hash(ws, card)}))


def qa_after(ws, call, agent, session):
    """After the tool call: when the QA report's hash differs from the noted one, record the change as the helper's when the
    call ran inside a helper (`agent_id` in the runtime's hook input), else as the session's own. The note is dropped."""
    f = note_path(ws, call)
    try:
        note = json.loads(common.read_record(f) or '')
        card, before = str(note['card']), note['sha256']
    except (ValueError, KeyError, TypeError):
        card = None
    try:
        f.unlink()
    except OSError:
        pass
    now = report_hash(ws, card) if card else None
    if not card or now == before:
        return
    by = 'helper' if agent else 'self'
    r = qa_writes(ws, card)
    rows = (common.read_record(r) or '').splitlines()[-49:]
    rows.append(json.dumps({'by': by, 'sha256': now, 'agent': str(agent or '')[:80], 'session': str(session or '')[:80], 'at': stamp()}))
    common.write_record(r, '\n'.join(rows) + '\n')


def qa_independence(ws, card):
    """Who wrote the QA report now on disk: the `by` of the latest recorded change when the report still has the hash that
    change left, 'helper' or 'self'. 'unchecked' when none was recorded, the report changed since,
    or the report has no hash to compare: a link or an oversized file can change without its hash changing."""
    rows = []
    for line in (common.read_record(qa_writes(ws, card)) or '').splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    last = rows[-1] if rows and isinstance(rows[-1], dict) else {}
    now = report_hash(ws, card)
    return last['by'] if last.get('by') in ('self', 'helper') and now not in ('none', 'unreadable') and last.get('sha256') == now \
        else 'unchecked'


def qa_flag(ws, card):
    """The line for the push log and the close when the QA report's independence is not shown, or None."""
    if not (Path(ws) / f'sessions/{card}/qa-report.md').is_file():
        return None
    how = qa_independence(ws, card)
    if how == 'self':
        return 'QA independence: the QA report was written by the implementer\'s own calls, not a helper\'s. Independence is not shown.'
    if how == 'unchecked':
        return ('QA independence: not checkable. No write of the QA report by a helper was seen, so the pass\'s own '
                '"Written by:" line is the only record of who wrote it.')
    return None


def mutation_gap(ws, card):
    """The reason (`Touches: money`, `bug item`, `Kind is not set`) when the card needs a mutation proof and the last QA pass has none, else None.
    A proof is one `Mutation:` line of that pass with `applied: yes` and a result of `failed`."""
    reason = card_check.mutation_reason(ws, card)
    if not reason:
        return None
    report = Path(ws) / f'sessions/{card}/qa-report.md'
    body = qa_last_pass(report.read_text(encoding='utf-8', errors='replace'))[0] if report.is_file() else None
    proved = any(m[3].lower() == 'yes' and m[5].lower() == 'failed' and all(map(card_check.cell, (m[1], m[2], m[4])))
                 for m in MUTATION.finditer(visible(body or '')))
    return None if proved else reason


def approvals_of(ws, gate, key):
    """Every approver's yes to `gate` naming `key` on record, oldest first. Only the gate hook writes approve lines, so
    this is the same trust as any other approval."""
    import approval
    approvers = common.listed(approval.approved_config(ws), 'approvers')
    return [e for e in load_events(ws)[0] if e.get('ev') == 'approve' and e.get('gate') == gate and e.get('key') == key
            and any(common.same(e.get('by') or '', a) for a in approvers)]


def approver_of(ws, gate, key):
    """The approver who gave the latest yes to `gate` naming `key`, or None."""
    given = approvals_of(ws, gate, key)
    return given[-1].get('by') if given else None


def merge_yes(ws, review):
    """The newest approver's yes to merging this review request that no merge has used, or None. It carries the head commit
    the approver saw."""
    import approval
    events, bad = load_events(ws)
    if common.skipped_files(bad):
        return None
    events = [e for e in events if common.same(e.get('key'), review)]
    ids = {e.get('approval') for e in events if e.get('ev') == 'spend'}
    spent = {mark for e in events if e.get('ev') == 'approve' and e.get('gate') == MERGE_GATE and e.get('event_id') in ids
             for mark in approval.marks_of(e)}
    # a use is recorded by the line's id, so a line with none could be used again and again
    left = [e for e in approvals_of(ws, MERGE_GATE, review) if e.get('event_id') and not approval.marks_of(e) & spent]
    return left[-1] if left else None


def spent_merge_approver(ws, review, head):
    """The approver whose yes a merge of this review request used, or None: the spend must be at the head the yes was given
    at and at the head the code host reports now."""
    spent = [e for e in load_events(ws)[0] if e.get('ev') == 'spend' and e.get('key') == review and e.get('head') == head]
    by = [y.get('by') for y in approvals_of(ws, MERGE_GATE, review)
          if y.get('head') == head and any(e.get('approval') == y.get('event_id') for e in spent)]
    return by[-1] if by else None


def spend_merge_yes(ws, given, head):
    """A merge used this yes: it never opens another one. Only the slot runner writes it."""
    return common.append(ws, given['sid'], {'ev': 'spend', 'kind': 'run', 'gate': MERGE_GATE, 'key': given['key'],
                                            'approval': given['event_id'], 'head': head})


def skip_approved(ws, subject):
    """Whether an approver's yes to closing this card with QA skipped is on record."""
    return approver_of(ws, SKIP_GATE, subject) is not None


def qa_problem(ws, subject):
    """Why a card may not close as done: the last "Verdict:" line of its QA report is not PASS. This reads one line of a
    file the session itself can write. It cannot tell whether QA ran or who ran it."""
    rel, last, there = qa_verdict(ws, subject)
    park = 'If QA cannot be run now, park the card and say what it waits on (close --park): do not close it as done'
    if not there:
        return (f'{rel} is missing, and a card closes as done only on a QA verdict of PASS. Have an independent helper check '
                f'the card against its criteria and append its pass to that file, ending with the line "Verdict: PASS". {park}')
    if last == 'PASS':
        gap = mutation_gap(ws, subject)
        return None if not gap else (
            f'{subject} needs a mutation proof ({gap}), and a PASS on it counts only with a mutation line in its pass in {rel}: '
            '"Mutation: <file> | <what was removed> | applied: yes | <test> | failed", a test that failed with the guarded '
            'behaviour removed. A mutation that did not apply, or that no test failed on, is no proof')
    if last == 'SKIPPED' and skip_approved(ws, subject):
        return None
    if last == 'SKIPPED':
        return (f'QA for {subject} was recorded as skipped ("Verdict: SKIPPED: <reason>") in {rel}, and no approver\'s yes to closing it that way is on '
                'record. Either QA runs and its last line is "Verdict: PASS", or an approver says yes to closing '
                f'{subject} as done with QA skipped, typed in this session (the close command then asks for it). {park}')
    if last is None:
        return (f'{rel} holds no line "Verdict: PASS": each QA pass ends with one line, "Verdict: " and one of '
                f'{", ".join(VERDICTS)}, at the start of the line. {park}')
    if last not in VERDICTS:
        return (f'the last "Verdict:" line of {rel} is not one of {", ".join(VERDICTS)} written exactly, or SKIPPED: '
                '<reason>, so it cannot be read. '
                'The QA helper writes the line again as its last line')
    return (f'the last QA verdict in {rel} is {last}, and a card closes as done only on PASS. '
            + ('Fix what failed and have QA run again' if last == 'FAIL' else
               'QA could not check it: update the runbook it lacked and have QA run again') + f'. {park}')


RUNBOOK_LINE = re.compile(r'(?mi)^runbook:[ \t]*([^<\s].*)$')
RUNBOOK_PATH = re.compile(r'(?<![\w./-])(?:sessions/[\w.-]+/)?runbooks/[\w./-]+\.md')
RUNBOOK_LABEL = re.compile(r'(?i)[ \t>#*+`_\d.)\[\]x-]*runbooks?[*_`]*:[*_`]*')
# a path or a link to one that ends its item, or that a remark follows
RUNBOOK_ITEM = re.compile(r'(?:\d+[.)]\s+)?(?:\[[^\]]*\]\()?[`*<]*([\w./-]+\.\w+)[`*>)]*(?:(?P<whole>(?:\.[`*]*)?\s*$)|(?P<topic>[.:][`*]*(?:\s|$))|\s+[(\[\u2013\u2014-])')
LIST_BULLET = re.compile(r'(?:[-*+]|\d+[.)])\s')


def runbook_line(ws, sid):
    """(refusal, warning) for a card closing as done, from the "runbook:" line of its record. A line that names a runbook
    that is not a file is a false statement and refuses; a forgotten line only warns (owner's decision). Whether the
    facts are in the files is the mode's rule, not read here."""
    subject = next((e['subject'] for e in session_events(ws, sid) if e.get('subject')), '')
    record = Path(ws) / 'sessions' / subject / 'session.md'
    if not subject or not record.is_file():
        return None, None
    m = RUNBOOK_LINE.search(record.read_text(encoding='utf-8', errors='replace'))
    said = m.group(1).strip() if m else ''
    paths = RUNBOOK_PATH.findall(said)
    waiting = waiting_paths(ws, subject)
    lost = [p for p in paths if '..' in p.split('/') or not (Path(ws) / p).is_file() and p not in waiting]
    if lost:
        return (f'the "runbook:" line of {record.relative_to(ws)} names what is not a file here: {", ".join(lost)}. Write the '
                'fact into the runbook, or correct the line, then close'), None
    if said.lower().rstrip('.') == 'none learned' or paths or named_runbooks(ws, subject) & {Path(p).name for p in waiting} or (said and not (Path(ws) / 'runbooks').is_dir()):
        return None, None
    return None, (f'warning: {record.relative_to(ws)} has no "runbook:" line that says where this card\'s system facts went. '
                  'Write "runbook: <paths of the runbooks changed>" or "runbook: none learned" in its close-out'
                  + ('' if (Path(ws) / 'runbooks').is_dir() else ', or "runbook: left in <where>" since there is no runbooks folder'))


def waiting_paths(ws, item):
    """The paths a record may name for each staged text that waits for its promotion or whose runbook is there."""
    folder, done, out = f'sessions/{item}/runbooks/', {e.get('note') for e in load_events(ws)[0]}, set()
    for name, text, _ in staged(ws, item):
        dest, base = runbook_path(staged_home(name, text)), Path(name).name
        if (text or '').strip() and (f'{PROMOTION}{folder}{name} {sha(text)}' not in done or (Path(ws) / dest).is_file()):
            out |= {dest, f'runbooks/{base}', folder + base, f'{folder}systems/{base}'}
    return out


def named_runbooks(ws, item):
    """The file names listed in the "runbook:" entries of the item's record; a remark ends its own bullet, other words the list."""
    record = Path(ws) / 'sessions' / item / 'session.md'
    try:
        text = record.read_text(encoding='utf-8', errors='replace') if record.is_file() else ''
    except OSError:
        text = ''
    names, listing, remark, key = set(), False, None, -1
    for line in text.splitlines():
        label = RUNBOOK_LABEL.match(line)
        indent = len(line) - len(line.lstrip(' \t>'))
        if not label and remark is not None and indent > remark and line[indent:]:
            continue
        # a wrapped remark may put a path first on its line, and a bullet beside a bulleted key may be another topic
        key = key if not label else indent if LIST_BULLET.match(line, indent) else -1
        listing = bool(label or line[indent:] and (listing or indent == remark and LIST_BULLET.match(line, indent)))
        listed, remark = False, None
        for part in re.split(r'[,;]|(?:^|\s)and\s', line[label.end() if label else 0:]) if listing else ():
            part = part.lstrip(' \t>*+`<-')
            found = RUNBOOK_ITEM.match(part)
            if found and found['topic'] and not label and indent <= key:
                found = None
            listed = listed or bool(found)
            path = found and Path(found[1])
            if path and path.parent.name in ('', 'runbooks', 'systems') and ('sessions' not in path.parts or f'sessions/{item}/' in path.as_posix()):
                names.add(path.name)
            if part and not (found and found['whole'] is not None):
                listing, remark = False, indent if listed and indent > key else None
                break
    return names


SYSTEM_FILE = re.compile(r'(?!(?i:readme)\.md\Z)\w[\w.-]*\.md')
FLOW_FILE = re.compile(r'\w[\w.-]{0,79}\.md')
STAGED_FOLDERS = {'flows': (FLOW_FILE, 'is not a flow file name'), 'systems': (SYSTEM_FILE, 'is neither a system file nor the flows folder')}
SAFE_ITEM = re.compile(r'[\w.-]+')
# a staged runbook fact file: anything bigger is not a card's notes
STAGED_MAX = 64 * 1024
NOT_TEXT = 'is not plain text: save it as UTF-8 with no NUL byte'


def card_sid(ws, item, events=None):
    events = load_events(ws)[0] if events is None else events
    return next((e['sid'] for e in reversed(events) if e.get('ev') == 'start' and e.get('subject') == item), f'runbooks-{item}')


def staged_file(dfd, name):
    """(text, why) for one entry of a staged folder, opened without following a link and checked on the descriptor."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    except OSError as e:
        return None, ('is a link, and only a file the card wrote is promoted' if e.errno == errno.ELOOP
                      else f'could not be opened ({e.strerror})')
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, 'is not a regular file'
        if st.st_nlink != 1:
            return None, 'has more than one name (a hard link), so it may be a file from outside the card'
        raw = os.read(fd, STAGED_MAX + 1)
        if len(raw) > STAGED_MAX:
            return None, f'is larger than {STAGED_MAX} bytes'
        return (None, NOT_TEXT) if b'\0' in raw else (raw.decode('utf-8'), None)
    except UnicodeDecodeError:
        return None, NOT_TEXT
    finally:
        os.close(fd)


def staged(ws, item):
    """(name, text, why) of each staged entry, read on its open descriptor: a worker still running may swap in a link."""
    if not item or '/' in item or item in ('.', '..'):
        return []
    folder = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fds = []
    try:
        fds.append(os.open(Path(ws) / 'sessions', folder))
        for part in (item, 'runbooks'):
            fds.append(os.open(part, folder, dir_fd=fds[-1]))
    except OSError:
        for fd in fds:
            os.close(fd)
        return []
    out = []
    try:
        for name in sorted(os.listdir(fds[-1])):
            if name in STAGED_FOLDERS:
                out += staged_folder(fds[-1], name)
            elif not SYSTEM_FILE.fullmatch(name):
                out.append((name, None, STAGED_FOLDERS['systems'][1]))
            else:
                out.append((name, *staged_file(fds[-1], name)))
    finally:
        for fd in fds:
            os.close(fd)
    places = f': a system is staged as sessions/{item}/runbooks/<system>.md and a flow as sessions/{item}/runbooks/flows/<flow>.md'
    return [(name, text, why + places if why in [said for _, said in STAGED_FOLDERS.values()] else why) for name, text, why in out]


def staged_folder(parent, folder):
    pattern, said = STAGED_FOLDERS[folder]
    try:
        dfd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError:
        return [(folder, None, 'is a link or not a folder, and only a folder the card wrote is promoted')]
    try:
        return [(f'{folder}/{n}', *(staged_file(dfd, n) if pattern.fullmatch(n) else (None, said))) for n in sorted(os.listdir(dfd))]
    finally:
        os.close(dfd)


FRONT_MATTER = re.compile(r'\A\s*---\n.*?\n---[ \t]*(?:\n|\Z)', re.S)
OPEN_FRONT = re.compile(r'\A\s*---\n(?:status|basis)[ \t]*:')
SYSTEM_BASIS = re.compile(r'(?m)^basis[ \t]*:')
FLOW_STATUS = re.compile(r'(?m)^status[ \t]*:[ \t]*(?:not-yet-replayed|verified)\b')


def front_matter(text):
    found = FRONT_MATTER.match(text or '')
    return found[0] if found else ''


def staged_home(name, text):
    """The staged name this file belongs under: a flow lies in flows/, or has a flow's status and numbered steps."""
    folder, base = os.path.split(name)
    front = front_matter(text)
    flow = FLOW_STATUS.search(front) and not SYSTEM_BASIS.search(front) and re.search(r'(?m)^### +\d+\.', text)
    return f'flows/{base}' if folder == 'flows' or flow and FLOW_FILE.fullmatch(base) else base


def placing_step(item, name, home, named, taken, settled):
    """(what to do before this staged file is promoted, the same with no path for a notice), or None."""
    folder = f'sessions/{item}/runbooks/'
    if home != name and home in taken - settled:
        return f'waits for {folder}{home}, staged for the same runbook: settle that one first', 'wait for the other file staged under this name'
    line, short = ('', '') if named else (f'write "runbook: {folder}{home}" in sessions/{item}/session.md', 'name it on the "runbook:" line of the item\'s record')
    if home == name:
        return line and (f'is not named in the item\'s record, so it may be a note: for a new system\'s runbook, {line}; a flow goes in {folder}flows/',
                         f'if it is a runbook and not a note, {short}') or None
    clear = f'delete {folder}{home}, whose text is in the runbook, then ' if home in settled else ''
    return (f'is staged in the wrong place: {clear}move it to {folder}{home}' + (f' and {line}' if line else ''),
            ('delete the promoted file of this name, then ' if clear else '')
            + f'move it to {"the flows folder of the" if "/" in home else "the top of the"} item\'s staged runbooks' + (f' and {short}' if line else ''))


def runbook_path(home):
    return f'runbooks/{"" if home.startswith("flows/") else "systems/"}{home}'


def new_runbook(name, item, day, text):
    if name.startswith('flows/'):
        return f'---\nstatus: not-yet-replayed\nwaits: none\nlast-replay: none\nfrom: {item} {day}\n---\n\n{text.strip()}\n'
    return (f'---\nbasis: documents\n---\n\n# {name[:-3]}\n\n_Written {day} from documents at {item}@{day}; not yet replayed._\n'
            f'\n## From {item} ({day})\n\n{text.strip()}\n')


PROMOTION = 'runbook promotion: '
PROMOTED_FROM = re.compile(PROMOTION + r'(sessions/(?!\.+/)[\w.-]+/runbooks/(?:flows/)?\w[\w.-]*\.md) [0-9a-f]{64}')
PROMOTED_FILE = re.compile(r'runbooks/(?:systems|flows)/\w[\w.-]*\.md')
STEERS = re.compile(r'(?mi)^[\s>*`-]*(?:#+\s*production\s+watch\b|(?:run|timeout|action|security|query|threshold)\s*:)')


def flow_problems(name, text):
    """What the runbooks health check fails in this flow; a missing part or a broken check holds nothing back."""
    try:
        import doctor
        part = doctor.part_health('runbooks')
        return [said for level, said in part.file_problems(name, text) if level == 'FAIL'] if part else []
    except (Exception, SystemExit) as e:
        print(f'{name} was not checked: the runbooks health check did not run ({shown(e)})', file=sys.stderr)
        return []


# file names of 255 characters give an entry below MISSING_ENTRY; the entries, the words around them and the notice fit in one
# line of `questions`, which is cut at 2,000 characters
MISSING_NAMED, MISSING_ENTRY, MISSING_ROOM = 5, 900, 1500


def tell_missing(ws):
    """Tell a person of each promotion that what follows for its runbook, the next line or the disk, started without: one
    notice a day at most, since a worker can write false lines, and what it does not name waits for a later day. Refusals held
    outside people hours go out here too."""
    from agent import Damaged, release_held
    try:
        # no agent ticks under this name, and a refusal of a closed card never comes again
        release_held(ws, 'runbooks', time.time())
    except (Exception, Damaged):  # a damaged record must not stop a promotion with nothing to tell
        pass
    day = f'runbook missing: {datetime.fromtimestamp(time.time(), timezone.utc):%Y-%m-%d}'
    told = told_before(ws)[1]
    if not isinstance(told, dict) or day in told or not hours.open_now(ws, 'people_hours'):
        return []
    events, bad = load_events(ws)
    paths, missing = {}, {}
    for e in events if not common.skipped_files(bad) else ():
        if e.get('ev') in ('write', 'remove') and PROMOTED_FILE.fullmatch(str(e.get('path'))):
            paths.setdefault(e['path'], []).append(e)
    for rel, lines in paths.items():
        now = common.read_record(Path(ws) / rel, 1 << 24)
        disk = sha(now and newlines(now)) if now is not None or not os.path.lexists(Path(ws) / rel) else None
        for e, after in zip(lines, [*lines[1:], None]):
            at, source, key = epoch(e.get('ts')), PROMOTED_FROM.fullmatch(str(e.get('note'))), f'runbook missing: {rel} {e.get("note")}'
            # with no next line, a promotion this young may still be moving its text into place
            if source and key not in told and at is not None and (
                    after.get('prev_sha') if after else disk if at < time.time() - 60 else None) == e.get('prev_sha', ''):
                entry = f'{rel} lacks the text promoted from {source[1]} at {e["ts"]}'
                missing.update({key: (rel, entry)} if len(entry) < MISSING_ENTRY else {})
    if not missing:
        return []
    count, named = len(missing), list(missing)[:MISSING_NAMED]
    while sum(len(missing[k][1]) for k in named) > MISSING_ROOM:
        named.pop()
    first = re.sub('[^a-zA-Z0-9_-]', '-', Path(missing[named[0]][0]).stem)[:40]
    text = (f'{missing[named[0]][1]}: a person removed it, or it never arrived. If it never arrived, read that file and add by hand what is missing' if count == 1 else
            f'{count} promoted texts are not in their runbooks: a person removed them, or they never arrived. If they never arrived, read the staged files and '
            f'add by hand what is missing: {"; ".join(missing[k][1] for k in named)}' + (f' and {count - len(named)} more, named on a later day' if count > len(named) else ''))
    short = (f'the runbook {first} lacks a promoted text: a person removed it, or it never arrived. "questions runbooks" names the staged file.' if count == 1 else
             f'{count} promoted texts are not in their runbooks, the first in {first}: a person removed them, or they never arrived. "questions runbooks" names the staged files.')
    return [text] if told_once(ws, day, short, text, named) else []


def promote_runbooks(ws, item):
    """(promoted paths, {path: note}, refusals) once the card's session ended; docs/agents.md says what is taken and refused."""
    ws, promoted, notes, refused = Path(ws), [], {}, tell_missing(ws)
    events = load_events(ws)[0]
    sid = card_sid(ws, item, events)
    if not any(e.get('ev') == 'end' and e.get('sid') == sid for e in events):
        return promoted, notes, refused
    done = {e.get('note') for e in events if e.get('ev') == 'write'}
    day = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    # a misplaced file comes last: the step it is given depends on what was just promoted
    files = sorted(staged(ws, item), key=lambda f: staged_home(*f[:2]) != f[0])
    named, taken, settled = named_runbooks(ws, item), {f[0] for f in files}, set()
    for name, text, why in files:
        rel = f'sessions/{item}/runbooks/{name}'
        home = staged_home(name, text)
        flow = home.startswith('flows/')
        dest = runbook_path(home)
        target = ws / dest
        if text is not None and f'{PROMOTION}{rel} {sha(text)}' in done:
            settled.add(name)
            continue
        # a worker may have read untrusted item text: what it stages may add facts, never steer how a runbook is trusted,
        # so its own front matter is dropped and the promoter writes the one a new file gets
        body = FRONT_MATTER.sub('', text, count=1) if text is not None else None
        dropped = body is not None and body != text
        why = why or (None if text is None or not STEERS.search(text) else
                      'holds a production watch heading or a run, timeout, action, security, query or threshold line, which only a person writes')
        why = why or (f'names {dest}, which exists, and a promotion never changes a flow' if flow and os.path.lexists(target) else
                      'comes from an item name that cannot head a runbook' if not os.path.lexists(target) and not SAFE_ITEM.fullmatch(item) else None)
        why = why or ('holds no text to promote: write the runbook in it, or delete it' if not body.strip() else
                      'has front matter with no closing --- line: add it' if OPEN_FRONT.match(body) else None)
        try:
            old = target.read_text(encoding='utf-8') if not why and os.path.lexists(target) else None
        except UnicodeDecodeError:
            old, why = None, 'is not valid UTF-8, which a promotion never rewrites'
        except OSError:
            break
        failed, step = [], None
        try:
            if why is None:
                new = (old.rstrip('\n') + f'\n\n## From {item} ({day})\n\n{body.strip()}\n') if old is not None else new_runbook(home, item, day, body)
                if checks.watch_parts(new) != checks.watch_parts(old or ''):
                    why = 'would change the runbook\'s production watch entries, which only a person writes'
                elif flow:
                    failed = flow_problems(home, new)
                    why = shown(f'fails the runbooks health check: {"; ".join(failed)}', FILE_LINE_CHARS) if failed else None
        except OSError:
            break
        if why is None:
            known = flow or old is not None or SYSTEM_BASIS.search(front_matter(text)) or Path(name).name in named
            step = placing_step(item, name, home, known, taken, settled)
            why = step and step[0]
            taken.add(home)
        if why:
            refused.append(f'{rel} {why}')
            # the check's message quotes what a worker wrote, and the notice reaches a channel
            stem = re.sub(r'[^a-zA-Z0-9_-]', '-', Path(name).stem)[:40]
            reason = (f'its flow {stem} fails the runbooks health check' if failed else
                      f'{stem} needs a step: {step[1]}' if step else
                      f'{stem} {why}' if why == NOT_TEXT or why.startswith(('holds no text', 'has front matter')) else
                      f'{stem} is not in a folder or under a name a runbook is staged in' if ': a system is staged as' in why else
                      'its flow already has a runbook, which a promotion never changes' if 'which exists' in why else
                      'it would change what a check runs or alerts on, which only a person writes' if 'only a person writes' in why else
                      'the runbook is not valid UTF-8, and a promotion never rewrites what it cannot read' if 'UTF-8' in why else
                      'the staged file could not be used safely')
            told_once(ws, f'runbook refusal: {rel} {why}', f'{item}: a runbook fact was not promoted, as {reason}. '
                      'It stays staged for a person to judge: "questions runbooks" shows the full text.', f'{rel} {why}')
            continue
        try:
            journal_write(ws, sid, dest, new, extra={'note': f'{PROMOTION}{rel} {sha(text)}', 'subject': item})
        except OSError:
            # a worker's own close runs in its sandbox, where the runbooks are not writable: the tick or the controller promotes
            break
        promoted.append(dest)
        settled.add(name)
        if dropped:
            notes[dest] = 'staged front matter dropped: the promoter writes its own'
    return promoted, notes, refused


def promotions_said(promoted, notes):
    return [f'promoted {p}' + (f' ({notes[p]})' if p in notes else '') for p in promoted]


def newlines(text):
    return text.replace('\r\n', '\n').replace('\r', '\n')


def unshared_promotions(ws):
    """({path: ledger files} for runbooks only promotions changed since HEAD, {path: (why, text id)} for the rest)."""
    ws, writes, ours, held = Path(ws), {}, {}, {}
    if storage_of(ws) != 'git':
        return ours, held
    for e in load_events(ws)[0]:
        if e.get('ev') == 'write' and str(e.get('note')).startswith(PROMOTION) and PROMOTED_FILE.fullmatch(str(e.get('path'))):
            made = writes.setdefault(e['path'], [])
            made += [e] if all(isinstance(e.get(k), str) for k in ('ts', 'text', 'prev_sha')) else []
    tracked, changed = (common.git(ws, *args, '-z', 'HEAD', '--', 'runbooks')
                        for args in (('ls-tree', '-r', '--name-only'), ('diff', '--relative', '--name-only')))
    in_head = set(tracked[1].split('\0'))
    clean = in_head - set(changed[1].split('\0')) if changed[0] else set()
    for rel, made in writes.items():
        if rel in clean or not os.path.lexists(ws / rel):
            continue
        why, ledgers = path_problem(ws, rel) and 'it is or passes through a link', set()
        if not why:
            why, ledgers = promoted_whole(ws, rel, made, rel in in_head)
        if not why and rel not in in_head and common.git(ws, 'check-ignore', '-q', '--', rel)[0]:
            why = 'git ignores it'
        if why:
            held[rel] = why, sha(made[-1]['text']) if made else ''
        elif ledgers:
            ours[rel] = ledgers
    return ours, held


def promoted_whole(ws, rel, made, in_head):
    """(why disk is not HEAD plus promotions alone, their ledgers); (None, empty) when there is nothing to commit."""
    import subprocess
    import prepush
    try:
        now = sha(newlines((ws / rel).read_text(encoding='utf-8')))
        before = sha(newlines(prepush.at(ws, 'HEAD', f'./{rel}')) if in_head else None)
    except (OSError, UnicodeDecodeError, subprocess.SubprocessError):
        return 'it could not be read', set()
    steps, ledgers = {sha(newlines(e['text'])): e for e in made}, set()
    if now == before:
        return None, ledgers
    while now != before and now in steps:
        step = steps.pop(now)
        now = step['prev_sha']
        ledgers.add(ws / 'telemetry' / 'events' / f'{step["sid"]}.jsonl')
    if now == before:
        return None, ledgers
    committed = common.git(ws, 'log', '-1', '--format=%ct', '--', rel)[1]
    # a promotion already in git leaves only a person's own edit here
    if in_head and made and (sha(newlines(made[-1]['text'])) == before or int(committed or 0) > (epoch(made[-1]['ts']) or 0)):
        return None, set()
    return 'it holds text no promotion wrote', set()


def told_before(ws):
    """(the file that keeps what a person was told, what it holds: a table of keys, unless it is damaged)."""
    from agent import kept
    f = kept(ws) / 'runbook-refusals.json'
    try:
        told = json.loads(f.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        told = {}
    return f, told


def told_once(ws, key, text, research='', also=()):
    """Tell a person through the ask slot, once per key, from where agents keep their state so no worker can silence it. A
    store that cannot be read tells again rather than stay silent; a worker's own close cannot write there, and leaves the
    telling to the tick or the controller. `also` are the keys of what the text names: a slot that fails leaves them untold, and
    counts the key alone, so a day's notice is not tried again that day."""
    from agent import notify
    f, told = told_before(ws)
    if not isinstance(told, dict) or key in told:
        return
    try:
        sent = notify(ws, 'runbooks', text, research)
    except OSError:
        return
    sent = sent or not (Path(ws) / 'slots' / 'ask').is_file()
    if sent or also:
        f.write_text(json.dumps({**told, **dict.fromkeys([key, *(also if sent else ())], stamp())}), encoding='utf-8')
    return True


def close_session(ws, a):
    now = common.active(ws, a.session)
    if not now:
        return ('nothing to close: this assistant session files under no open ledger. Either it was closed already, or it never '
                'opened one: ask the person once whether to backfill it (event.py open --note backfilled)')
    sid, kind = now[0], now[1] or 'adhoc'
    if a.refs and (a.park or kind != 'review'):
        sys.exit(f'nothing was closed: --refs names what a review read, so it goes on the end of a review session, and {sid} is '
                 f'{"parked, not ended" if kind == "review" else "a " + kind + " ledger"}. A review by a helper is one line in the '
                 'ledger of the session that started it: event.py emit --ev spawn --kind review --worker <id> --outcome done --refs <review>,<head>')
    left = untagged(session_events(ws, sid))
    tags = f' {left} untagged touches: tag each prompt that changed the work (emit --ev touch --cause <cause> --by agent).' if left else ''
    if a.park:
        emit(ws, emit_args(sid=sid, kind=kind, ev='block', cause=a.cause, ask=a.ask, note=a.note))
        return f'parked {sid}: no end is written, the ledger stays open and the same subject picks it up.{tags}'
    card_done = kind == 'card' and a.outcome == 'done'
    subject = next((e['subject'] for e in session_events(ws, sid) if e.get('subject')), '')
    why, warn = (qa_problem(ws, subject), None) if card_done else (None, None)
    if card_done and not why:
        why, warn = runbook_line(ws, sid)
    if why:
        sys.exit(why)
    emit(ws, emit_args(sid=sid, kind=kind, ev='end', outcome=a.outcome, goal_met=a.goal_met, fp=a.fp, prior=a.prior, note=a.note,
                       refs=a.refs, session=a.session))
    active_file(ws, a.session).unlink(missing_ok=True)
    promoted, notes, refused = promote_runbooks(ws, subject) if card_done else ([], {}, [])
    flag = qa_flag(ws, subject) if card_done else None
    said = promotions_said(promoted, notes) + [f'not promoted: {r}' for r in refused] + ([warn] if warn else []) + ([flag] if flag else [])
    return f'closed {sid} ({a.outcome}).{tags}' + ''.join(f'\n{s}' for s in said)


INCIDENT_CLOSES = ('done', 'no-action', 'card-raised')
DATED_SUBJECT = re.compile(r'\d{4}-\d{2}-\d{2}-(.+)')


def in_window(e, since, until):
    return (not since or e.get('ts', '') >= since) and (not until or e.get('ts', '') < until)


def failure_classes(events):
    """{failure class: the sessions it was seen in}."""
    seen = {}
    for e in events:
        if e.get('fp'):
            seen.setdefault(re.sub(r'[\s_]+', '-', str(e['fp']).strip().casefold()), set()).add(e.get('sid'))
        # an incident is named for its day and its failure: the same failure on another day is the same class
        dated = DATED_SUBJECT.fullmatch(str(e.get('subject') or '')) if e.get('ev') == 'start' else None
        if dated:
            seen.setdefault(dated.group(1).casefold(), set()).add(e.get('sid'))
    return seen


SNAPSHOTS = Path('sessions') / 'agents' / 'snapshots'
QUICK = (1, 7)


def epoch(text):
    try:
        return datetime.strptime(str(text), common.TS).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def measures(ws, events, since='', asof=''):
    """The line the weekly review quotes after the totals line: of the critical and high findings the findings agent's daily
    snapshots first saw in the window, the share that got a verdict within 1 day and within 7 days, counting only those old
    enough to have had that long; and the fixes in the wrong place the review agent's ledgers count, a finding met again in a
    later run after the change was updated. A medium or low finding is in neither share."""
    end = epoch(asof) if asof else time.time()
    first = {}
    for f in sorted((Path(ws) / SNAPSHOTS).glob('*.json')):
        try:
            snap = json.loads(f.read_text(encoding='utf-8'))
            at = epoch(snap['at'])
            rows = [r for r in snap['findings'] if r['rank'] in severity.RANKS[:2]]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for r in rows:
            first.setdefault(str(r['id']), at)
    first = {i: at for i, at in first.items() if at is not None and str(datetime.fromtimestamp(at, timezone.utc))[:10] >= since}
    got, wrong = {}, 0
    for e in events:
        u = e.get('usage') if e.get('ev') == 'usage' and isinstance(e.get('usage'), dict) else {}
        at = epoch(e.get('ts'))
        if u.get('measure') == 'wrong-place' and isinstance(u.get('count'), int) and str(e.get('ts', ''))[:10] >= since:
            wrong += u['count']
        if u.get('verdict') and u.get('check') != 'release' and at is not None:
            for ref in e.get('refs') or []:
                got[str(ref)] = min(got.get(str(ref), at), at)
    shares = []
    for days in QUICK:
        cohort = [i for i, at in first.items() if end - at >= days * 86400]
        hit = sum(1 for i in cohort if i in got and got[i] - first[i] <= days * 86400)
        shares.append(f"within {days} day{'s' * (days != 1)}: {hit} of {len(cohort)} ({round(100 * hit / len(cohort)) if cohort else 0}%)")
    return f"measures: critical and high findings with a verdict {', '.join(shares)}; fixes in the wrong place: {wrong}"


def green_step(ws, sid, kind, step, item, **fields):
    """One step of a Green item, as a usage line the report reads back: measure green, the step, the item in refs."""
    return emit(ws, emit_args(sid=sid, kind=kind, ev='usage', refs=[item], usage={'measure': 'green', 'step': step, **fields}))


def green_line(events, since=None, until=None):
    """The delivery line for the Green items in the window, read against GREEN_BAR."""
    def usage(e):
        return e['usage'] if e.get('ev') == 'usage' and isinstance(e.get('usage'), dict) else {}
    steps = [(e, usage(e)) for e in events if usage(e).get('measure') == 'green' and in_window(e, since, until)]
    def last(name):
        """{item: (event, usage)} of the item's last step of this name in the window."""
        got = {}
        for e, u in sorted(((e, u) for e, u in steps if u.get('step') == name), key=lambda eu: eu[0].get('ts', '')):
            got[e['refs'][0]] = (e, u)
        return got
    taken, held, ready, raised, signed = (last(n) for n in ('taken', 'held', 'ready', 'raised', 'signed'))
    if not taken:
        return 'green delivery: none in this window'
    passing = sum(all(u.get(c) is True for c in ('tests', 'review', 'proof')) for _, u in ready.values())
    failed = Counter(c for _, u in raised.values() for c in str(u.get('failed') or '').split(','))
    order = sorted(signed.values(), key=lambda eu: eu[0].get('ts', ''))
    spans = [(epoch(ready[e['refs'][0]][0].get('ts')), epoch(e.get('ts'))) for e, _ in order if e['refs'][0] in ready]
    hours = [(end - start) / 3600 for start, end in spans if None not in (start, end)]
    items = set(taken)
    cost = Counter()
    for e in events:
        c = usage(e).get('cost')
        if isinstance(c, (int, float)) and e.get('refs') and e['refs'][0] in items:
            cost[e['refs'][0]] += c
    need, of_n = GREEN_BAR
    unchanged = [u.get('unchanged') is True for _, u in order]
    if len(order) >= of_n:
        got = sum(unchanged[:of_n])
        bar = f"bar: {need} of the first {of_n} signed unchanged; this window {got} of {of_n}, {'kept' if got >= need else 'not kept'}"
    else:
        bar = f'bar: {len(order)} of {of_n} signed so far, too early to judge'
    return (f"green delivery: taken {len(taken)}, ready with all checks passing {passing}, raised to Amber {len(raised)} "
            f"(tests {failed['tests']}, review {failed['review']}, proof {failed['proof']}), held {len(held)}, "
            f"signed {len(order)} (unchanged {sum(unchanged)}), hours from ready to signature median "
            f"{f'{statistics.median(hours):g}' if hours else 'none'}, "
            f"{f'worker cost per item median ${statistics.median(cost.values()):.2f}' if cost else 'worker cost: no prices set'}, {bar}")


FINDINGS = Path('memory') / 'review' / 'findings.md'
FINDINGS_COLUMNS = ('Item', 'Class', 'Severity', 'Caught by the self review')
TABLE_RULE = re.compile(r':?-+:?')
TICK_CATEGORY = 'verification'
LABELS_SHOWN, LABEL_CHARS = 12, 60


def measured(e):
    """A finding event that counts for or against the reviewer. The tick's own proof gap is its check, not the reviewer's
    work, so it counts for neither."""
    return e.get('ev') == 'finding' and e.get('category') != TICK_CATEGORY


def item_moves(ws):
    """({item: [(at, to)]} from every run's phase log in time order, the folders left out, the records that could not be
    read). A worker may write sessions/<item>/, so run.trusted_runs decides which folders are runs and which are in
    conflict; a folder in conflict is left out and counted."""
    import run
    got = {}
    trusted, conflicts, unread = run.trusted_runs(ws)
    for r in trusted:
        if r.name in conflicts:
            continue
        for at, item, _, to, _ in run.held_moves(ws, r.name):
            got.setdefault(item, []).append((at, to))
    return {i: sorted(m, key=lambda m: m[0]) for i, m in got.items()}, len(conflicts), unread


def pushes(moves):
    """How many times the item entered the stretch from Review request on, out of a phase before it, Open or Abandoned. A
    parked item comes back where it was, so parking is not a push."""
    import run
    count, before = 0, True
    for _, to in moves:
        if to in run.LADDER:
            past = run.LADDER.index(to) >= run.BACK_FROM
            count += past and before
            before = not past
        elif to != 'parked':
            before = True
    return count


def escapes(ws, items):
    """([(label, family, item)], how many had no known severity, the columns its table lacks) of the rows of
    memory/review/findings.md on these items that the self review did not catch and whose severity ranks critical or high. A
    severity the scale does not know ranks critical."""
    import review_check
    f = Path(ws) / FINDINGS
    lines = f.read_text(encoding='utf-8', errors='replace').splitlines() if f.is_file() else []
    cells = [[c.strip() for c in l.strip().strip('|').split('|')] for l in lines if l.startswith('|')]
    if not cells:
        return [], 0, []

    def column(head, name):
        return name if name in head else next((c for c in head if c.casefold() == name.casefold()), None)

    def like_the_header(n):
        found = sum(column(cells[n], c) is not None for c in FINDINGS_COLUMNS)
        whole = found == len(FINDINGS_COLUMNS)
        ruled = n + 1 < len(cells) and all(TABLE_RULE.fullmatch(c) for c in cells[n + 1])
        return whole and set(FINDINGS_COLUMNS) <= set(cells[n]), whole, not whole and ruled, found
    at = max(range(len(cells)), key=like_the_header)
    head = cells[at]
    item, label, grade, caught, family = (column(head, c) for c in (*FINDINGS_COLUMNS, 'Family'))
    missing = [c for c in FINDINGS_COLUMNS if column(head, c) is None]
    if missing:
        return [], 0, missing
    table, got, unknown = severity.table(ws, review_check.CODE), [], 0
    for row in cells[at + 1:]:
        r = dict(zip(head, row))
        if r.get(item) not in items or not r.get(caught, '').casefold().startswith('no'):
            continue
        unranked = set()
        if severity.rank(r.get(grade, ''), table, unranked) < 2:
            got.append((shown(r.get(label, ''), LABEL_CHARS) or 'no class', review_check.family_of(r.get(family)), r[item]))
            unknown += bool(unranked)
    return got, unknown, []


def labels_text(labels):
    """The labels behind a family's number, the most common first."""
    more = f' and {len(labels) - LABELS_SHOWN} more' if len(labels) > LABELS_SHOWN else ''
    return ', '.join(f'{c} {k}' for c, k in sorted(labels.items(), key=lambda l: (-l[1], l[0]))[:LABELS_SHOWN]) + more


def by_family(got):
    """The findings of escapes, each counted once: under its family when that is on two or more items, else by its label."""
    count = Counter(family for _, family, _ in got)
    items = {f: len({i for _, family, i in got if family == f}) for f in count if f not in (None, 'other')}
    back = sorted((f for f in items if items[f] > 1), key=lambda f: (-count[f], f))
    return ', '.join([f'{f} {count[f]} on {items[f]} items [{labels_text(Counter(c for c, g, _ in got if g == f))}]' for f in back]
                     + [f'{c} {n}' for c, n in sorted(Counter(c for c, f, _ in got if f not in back).items())])


def review_rounds(ws, since=None, until=None):
    """({item: rounds after its first push up to its last move to Ready for release in the window}, phase logs left out,
    records that could not be read)."""
    rounds, (all_moves, out, unread) = {}, item_moves(ws)
    for item, moves in all_moves.items():
        reached = [at for at, to in moves if to == 'Ready for release' and in_window({'ts': at}, since, until)]
        if reached:
            rounds[item] = max(pushes([m for m in moves if m[0] <= reached[-1]]) - 1, 0)
    return rounds, out, unread


def review_line(ws, since=None, until=None):
    """The review measure, per item that reached Ready for release in the window, counted once at its last such move there:
    the rounds after its first push up to that move, across every run that holds it, and its important escapes."""
    rounds, out, unread = review_rounds(ws, since, until)
    left = (f'; {out} phase logs left out: each folder holds a run ledger and is also named as an item, so a worker may have '
            'written it') if out else ''
    left += (f"; {', '.join(unread)} could not be read, so a folder they name as an item may be counted as a run"
             if unread else '')
    if not rounds:
        return 'review: none in this window' + left
    got, unknown, missing = escapes(ws, rounds)
    note = f'; {unknown} with no known severity, counted as important' if unknown else ''
    return (f'review: items {len(rounds)}, rounds after the first push median {statistics.median(rounds.values()):g}, '
            f'most {max(rounds.values())}, important findings past the self review '
            + (f"not counted: the table in {FINDINGS.as_posix()} has no column {', '.join(missing)}" if missing else str(len(got)))
            + (f' ({by_family(got)}{note})' if got else '') + left)


PRECISE = ('fixed', 'accepted', 'accepted-risk')
KNOWN_MIN, BAND_WINDOWS = 20, 4


def label_key(e):
    return (e.get('subject'), tuple(e['refs'])) if measured(e) and e.get('verdict') in LABELLED and e.get('refs') else None


def settled(events):
    """The events with each finding's labels folded into one: the latest label's verdict, at the time of the first, and the
    gap tag any of the finding's lines carries on a finding that proved real. A correction replaces the label before it."""
    first, last, tags = {}, {}, {}
    for e in events:
        k = label_key(e)
        if k:
            first.setdefault(k, e)
            last[k] = e
        elif measured(e) and e.get('refs') and e.get('gap') in GAPS:
            tags[(e.get('subject'), tuple(e['refs']))] = e['gap']
    out = []
    for e in events:
        k = label_key(e)
        if not k:
            out.append(e)
        elif e is first[k]:
            tag = tags.get(k) or last[k].get('gap')
            out.append({**last[k], 'ts': first[k].get('ts', ''), 'gap': tag if last[k]['verdict'] in PRECISE and tag in GAPS else None})
    return out


def labelled_counts(events, since, until):
    return Counter(e.get('verdict') for e in settled(events)
                   if measured(e) and e.get('verdict') in LABELLED and in_window(e, since, until))


def precision(events, since, until):
    """(findings fixed or accepted, findings with a known outcome) in the window; an ignored finding is in neither."""
    got = labelled_counts(events, since, until)
    good = sum(got[v] for v in PRECISE)
    return good, good + got['rejected']


def ignored_text(events, since, until):
    """The share of the window's labelled findings that were ignored, beside precision, which leaves them out."""
    got = labelled_counts(events, since, until)
    total = sum(got.values())
    return f"ignored {round(100 * got['ignored'] / total)}% ({got['ignored']} of {total} labelled)" if total else 'ignored: none labelled'


def precision_text(events, since, until):
    """Precision of the window, and the lowest and highest of the BAND_WINDOWS windows of its length before it that hold
    enough findings of known outcome to read."""
    good, known = precision(events, since, until)
    if known < KNOWN_MIN:
        return f'precision: too few to read ({known})'
    text = f'precision {round(100 * good / known)}% ({good} of {known}, ignored left out)'
    if not since:
        return text
    start = datetime.strptime(since, '%Y-%m-%d')
    end = datetime.strptime(until, '%Y-%m-%d') if until else datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    span, day = end - start, lambda d: d.strftime('%Y-%m-%d')
    rates = [100 * g / k for g, k in (precision(events, day(start - span * n), day(start - span * (n - 1)))
                                       for n in range(1, BAND_WINDOWS + 1)) if k >= KNOWN_MIN]
    if not rates:
        return text + f', no window before it has {KNOWN_MIN} findings of known outcome'
    return text + f', the {BAND_WINDOWS} windows before it: lowest {round(min(rates))}% and highest {round(max(rates))}%'


def label_check_line(everything, since, until):
    """How many inferred labels a person checked in the window, and how many they confirmed; None when none were."""
    checked = [e for e in everything if e.get('ev') == 'labelcheck' and in_window(e, since, until)]
    if not checked:
        return None
    return f"labels checked: {len(checked)}, matched {sum(e.get('outcome') == 'matched' for e in checked)}"


def release_times(everything):
    """{item: when its release watch first wrote a verdict}: the change was live from then."""
    got = {}
    for e in everything:
        u = e.get('usage')
        if e.get('ev') == 'usage' and isinstance(u, dict) and u.get('check') == 'release' and e.get('refs'):
            got.setdefault(e['refs'][0], e.get('ts', ''))
    return got


def not_scanned(everything, released):
    """The released changes whose last scan state says their history could not be read and that no stage escape covers."""
    state, escaped = {}, set()
    for e in everything:
        if e.get('ev') != 'escape' or e.get('subject') not in released:
            continue
        if e.get('note') in SCAN_STATES:
            state[e['subject']] = e['note']
        elif e.get('refs'):
            escaped.add(e['subject'])
    return {i for i, v in state.items() if v == 'not-scanned'} - escaped


def escape_line(everything, since, until):
    """Per stage, the released changes of the window that escaped it, out of those released; None when none were released."""
    released = {i for i, ts in release_times(everything).items() if in_window({'ts': ts}, since, until)}
    if not released:
        return None
    escapes = [e for e in everything if e.get('ev') == 'escape' and e.get('subject') in released]
    names = {'review': 'review', 'qa': 'QA'}
    parts = []
    for stage in ESCAPE_STAGES:
        n = len({e['subject'] for e in escapes if stage in (e.get('refs') or [])})
        parts.append(f'{names[stage]} {n} of {len(released)} ({round(100 * n / len(released))}%)')
    unread = len(not_scanned(everything, released))
    return f"escapes of released changes: {', '.join(parts)}, n={len(released)}" + (f', {unread} not scanned' if unread else '')


def gap_line(everything, since, until):
    """Of the window's findings that proved real, how many the card's criteria did not cover and how many the build missed."""
    got = Counter(e.get('gap') for e in settled(everything) if measured(e) and e.get('verdict') in LABELLED and in_window(e, since, until) and e.get('gap') in GAPS)
    return ('review findings missed by: ' + ', '.join(f'{g} {got[g]}' for g in GAPS)) if got else None


COMMENT_ROWS = 20


def comment_lines(everything, since, until):
    """The comment measure of the window, each change counted at the last head measured in it: the total, then one line
    per change, newest first, past COMMENT_ROWS counted and not listed. No line when no change was measured."""
    last = {}
    for e in everything:
        if e.get('ev') == 'comments' and in_window(e, since, until):
            last.pop(e.get('subject'), None)
            last[e.get('subject')] = e
    if not last:
        return []
    count = lambda e, k: v if isinstance(u := e.get('usage'), dict) and type(v := u.get(k)) is int and v >= 0 else 0
    sum_of = lambda k: sum(count(e, k) for e in last.values())
    rate = lambda c, a: f'{round(1000 * c / a)} per 1,000 ({c:,} of {a:,})' if a else 'none added'
    share = lambda c, f: f'flags confirmed {c} of {f}' + (f' ({round(100 * c / f)}%)' if f else '')
    rows = list(reversed(last.values()))
    out = [f"comments in added Python lines: {rate(sum_of('comments'), sum_of('added'))}, std-01 findings posted {sum_of('std01')}, "
           f"{share(sum_of('confirmed'), sum_of('flags'))}, changes {len(rows)}"]
    out += [f"  {shown(e.get('subject'), 60)} at {shown(e.get('head'), 40)[:7]}: {rate(count(e, 'comments'), count(e, 'added'))}, "
            f"std-01 {count(e, 'std01')}, flags confirmed {count(e, 'confirmed')} of {count(e, 'flags')}" for e in rows[:COMMENT_ROWS]]
    return out + ([f'  and {len(rows) - COMMENT_ROWS} more'] if len(rows) > COMMENT_ROWS else [])


def asks_by_kind(sids, by_sid):
    """One line per run that asked its owner anything: the asks by kind, an ask written before kinds as unkinded."""
    out = []
    for sid in sids:
        asks = Counter(e.get('ask_kind') or 'unkinded' for e in by_sid[sid] if e.get('ev') == 'block')
        if asks:
            name = next((e['subject'] for e in by_sid[sid] if e.get('subject')), sid)
            out.append(f"  run {shown(name, 60)} asks to the owner by kind: {', '.join(f'{k} {v}' for k, v in sorted(asks.items()))}")
    return out


def report(ws, since=None, until=None):
    everything = load_events(ws)[0]
    events = [e for e in everything if e.get('ev') != 'usage' and in_window(e, since, until)]
    label_checks = {e.get('sid') for e in everything if e.get('ev') == 'start' and e.get('subject') == 'label-check'}
    by_sid = {}
    for e in events:
        if e.get('sid') not in label_checks:
            by_sid.setdefault(e.get('sid'), []).append(e)
    kinds = common.ledger_kinds(everything)
    kind_of = {sid: kinds[sid] for sid in by_sid}
    fmt = lambda c: ', '.join(f'{k} {v}' for k, v in sorted(c.items())) or 'none'
    out = []
    for kind in [*KINDS, *sorted({k for k in kind_of.values() if k and k not in KINDS})]:
        sids = [s for s, k in kind_of.items() if k == kind]
        if not sids:
            continue
        causes = []
        for s in sids:
            c = Counter(e.get('cause') or 'untagged' for e in by_sid[s] if e.get('ev') == 'touch')
            c['untagged'] = untagged(by_sid[s])
            causes.append(+c)
        touches = [sum(c.values()) for c in causes]
        mine = [e for s in sids for e in by_sid[s]]
        out += [f'{kind}: sessions {len(sids)}, touches/session mean {sum(touches) / len(touches):.2f} median '
                f"{statistics.median(touches):g}, blocks {sum(e.get('ev') == 'block' for e in mine)}, "
                f"spawns {sum(e.get('ev') == 'spawn' for e in mine)}",
                f'  touches by cause: {fmt(sum(causes, Counter()))}',
                f"  prompts by origin: {fmt(Counter(e.get('prompt_origin') or 'unknown' for e in mine if e.get('ev') == 'touch' and e.get('cause') == 'untagged'))}",
                f"  outcomes: {fmt(Counter(e['outcome'] for e in mine if e.get('ev') == 'end' and e.get('outcome')))}"]
        if kind == 'run':
            out += asks_by_kind(sids, by_sid)
    repeats = [f"  {fp}: {len(sids)} sessions ({', '.join(sorted(map(str, sids)))})"
               for fp, sids in sorted(failure_classes(events).items()) if len(sids) > 1]
    verdicts = Counter(e.get('verdict') for e in settled(everything) if measured(e) and in_window(e, since, until))
    if verdicts:
        decided = verdicts['accepted'] + verdicts['rejected']
        out.append(f"review findings: posted {verdicts['posted']}, accepted {verdicts['accepted']}, rejected {verdicts['rejected']}, "
                   f"ignored {verdicts['ignored']}, not reviewed {verdicts['not-reviewed']}; people accepted {verdicts['accepted']} of the {decided} they decided; "
                   f"{precision_text(everything, since, until)}; {ignored_text(everything, since, until)}; missed {verdicts['missed']}")
    moved = {f: {e.get('subject') for e in events if e.get('ev') == 'promoted' and e.get('note') == f} for f in FORMS}
    if verdicts or any(moved.values()):
        out.append(f"review classes moved: accepted as checks {len(moved['check'])}, as standards {len(moved['standard'])}, "
                   f"as suppressions {len(moved['suppression'])}")
    ranked = Counter(severity.RANKS[severity.rank(e['rank'], {}, set())] for e in events
                     if measured(e) and e.get('verdict') == 'posted' and 'rank' in e)
    if ranked:
        out.append('review findings posted by rank: ' + ', '.join(f'{r} {ranked[r]}' for r in severity.RANKS))
    out += [l for l in (gap_line(everything, since, until), label_check_line(everything, since, until),
                        escape_line(everything, since, until)) if l]
    out += comment_lines(everything, since, until)
    if repeats:
        out += [f'repeats, one failure class in more than one session ({DATA}):', *repeats]
    lines = [green_line(everything, since, until), review_line(ws, since, until)]
    return out + lines if out or not all(l.endswith('none in this window') for l in lines) else ['no events']


def replay(events):
    """Fold the journal's write and remove lines into {path: text}. A prev_sha that does not match the replayed
    state means two sessions edited from the same base: a sync client's conflict."""
    state, conflicts = {}, []
    for e in events:
        if e.get('ev') not in ('write', 'remove') or not e.get('path'):
            continue
        p, cur = e['path'], state.get(e['path'])
        if (p in state or not e.get('prev_sha')) and e.get('prev_sha', '') != sha(cur):
            conflicts.append(f"{p} (session {e.get('sid')} at {e.get('ts')})")
        state[p] = e.get('text') if e['ev'] == 'write' else None
    return state, conflicts


def journal_write(ws, sid, rel, new_text, extra=None, prior_from_journal=False):
    target, extra = Path(ws) / rel, extra or {}
    if str(extra.get('note')).startswith(PROMOTION):
        events, bad = load_events(ws)
        if common.skipped_files(bad) or any(e.get('ev') == 'write' and e.get('note') == extra['note'] for e in events):
            raise OSError('this text was promoted before, or a skipped ledger file may say so')
    prior = replay(load_events(ws)[0])[0].get(rel) if prior_from_journal else (target.read_text(encoding='utf-8') if target.exists() else None)
    if new_text is None and os.path.lexists(target) and not os.access(target.parent, os.W_OK | os.X_OK):
        raise PermissionError(errno.EACCES, 'the folder does not permit a removal', str(target))
    base = {'path': rel, 'prev_sha': sha(prior), 'who': identity(ws) or None, **extra}
    place = Path(os.path.realpath(target))
    tmp = place.with_name(f'.{place.name}.{os.getpid()}.tmp')
    try:
        if new_text is not None:
            place.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(new_text, encoding='utf-8')
        if tmp.exists() and place.exists():
            place.open('r+').close()
            shutil.copymode(place, tmp)
        # the line first: a text on disk with no line would be promoted again
        line = append(ws, sid, {**base, 'ev': 'remove'} if new_text is None else {**base, 'ev': 'write', 'text': new_text})
        target.unlink(missing_ok=True) if new_text is None else tmp.replace(place)
        return line
    finally:
        tmp.unlink(missing_ok=True)


def control_approval(ws, sid, rel, approval):
    import approval as rules
    return rules.control_approval(ws, sid, rel, approval)


def approvals(ws):
    """The approve lines the gate hook wrote, newest last: the reference a commit's Approved-by line carries is the id."""
    rows = [e for e in load_events(ws)[0] if e.get('ev') == 'approve' and e.get('via') in ('typed', 'bridge')][-20:]
    return '\n'.join(f"{e.get('event_id')}  {e.get('ts')}  {shown(e.get('by'), 40)}  {shown(e.get('gate'), 40)}  {shown(e.get('key'), 60)}"
                     for e in rows) or 'no approvals recorded in this workspace: a yes usually comes here at the first try of its action, not before'


def journal(ws, a):
    if storage_of(ws) != 'files':
        sys.exit('the journal is for storage: files, where no git keeps the history. On storage: git, edit the file and commit it')
    why = path_problem(ws, a.path)
    if why:
        sys.exit(why)
    rel = Path(a.path).as_posix()
    held = replay(common.whole_ledger(ws) if a.diff or a.adopt or a.restore else load_events(ws)[0])[0]
    kept, disk = held.get(rel), Path(ws) / rel
    now = disk.read_text(encoding='utf-8') if disk.exists() else None
    if a.diff:
        diff = file_lines('\n'.join(difflib.unified_diff((kept or '').splitlines(), (now or '').splitlines(), 'journal', 'on disk', lineterm='')))
        return '\n'.join([f'(The lines of {rel} below are {DATA}.)', *diff] if diff else [f'no difference: {rel} on disk is what the journal holds'])
    want, have = str(config(ws).get('core_version') or ''), common.core_version()
    if want != have:
        sys.exit(f'refused, nothing was written: this workspace pins core_version {want or "nothing"} and the running core is {have}. '
                 'A person updates the plugin or follows the upgrade note; memory writes wait until they match')
    if a.restore:
        if rel not in held:
            sys.exit(f'the journal never held {rel}, so there is nothing to restore it to; the file is left as it is')
        if kept is None:
            disk.unlink(missing_ok=True)
        else:
            disk.parent.mkdir(parents=True, exist_ok=True)
            disk.write_text(kept, encoding='utf-8')
        return f'restored {rel} from the journal'
    extra = control_approval(ws, a.sid, rel, a.approval)
    if a.adopt:
        if kept == now:
            sys.exit(f'nothing to adopt: {rel} on disk is what the journal holds')
        if not (a.accepted_by or '').strip():
            sys.exit('--adopt needs --accepted-by "<name>": the person who was shown the difference (journal --diff) and said keep '
                     'it. Without a person who saw it, restore or leave the file and ask')
        journal_write(ws, a.sid, rel, now, {**extra, 'adopt': True, 'accepted_by': a.accepted_by.strip()}, prior_from_journal=True)
        return f'adopted {rel}'
    journal_write(ws, a.sid, rel, None if a.remove else Path(a.src).read_text(encoding='utf-8'), extra)
    return f'journaled {rel}'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0], allow_abbrev=False)
    sub = p.add_subparsers(dest='cmd', required=True)
    e, o, c, r, j = (sub.add_parser(n, allow_abbrev=False) for n in ('emit', 'open', 'close', 'report', 'journal'))
    st = sub.add_parser('stats', allow_abbrev=False)
    st.add_argument('--since', type=day_type)
    w, me, ap = (sub.add_parser(n, allow_abbrev=False) for n in ('waiting', 'whoami', 'approvals'))
    for s in (e, o, c, r, j, w, me, ap, st):
        s.add_argument('--ws', required=True)
    for s in (e, j):
        s.add_argument('--sid', required=True)
    for s in (e, o):
        s.add_argument('--kind', required=True, choices=KINDS)
        s.add_argument('--subject')
        s.add_argument('--parent')
        s.add_argument('--source', choices=SOURCES)
    for s in (e, o, c):
        s.add_argument('--note', help=f'at most {NOTE_CAP} characters; the detail belongs in the session record')
    for s in (o, c):
        s.add_argument('--session', default=common.runtime_session_id() or None,
                       help='the assistant session id; the prompt hook files under the ledger named for it')
    for s in (e, c):
        s.add_argument('--cause', choices=CAUSES)
        s.add_argument('--ask', choices=ASKS)
        s.add_argument('--outcome')
        s.add_argument('--goal-met')
        s.add_argument('--fp', type=fp_type)
        s.add_argument('--prior', choices=PRIORS)
        s.add_argument('--refs', type=lambda s: [x.strip() for x in s.split(',') if x.strip()])
    e.add_argument('--ev', required=True, choices=(*EVS, *OWN_WRITER))
    e.add_argument('--ask-kind', choices=ASK_KINDS)
    e.add_argument('--subtag')
    e.add_argument('--by', choices=BYS)
    e.add_argument('--risk', choices=RISKS)
    e.add_argument('--min', type=int)
    e.add_argument('--usage', type=usage_type)
    e.add_argument('--worker')
    e.add_argument('--model')
    e.add_argument('--effort', choices=EFFORTS)
    e.add_argument('--what', choices=WHATS)
    e.add_argument('--severity', choices=SEVERITIES)
    e.add_argument('--verdict', choices=FINDING_VERDICTS)
    e.add_argument('--rank', choices=severity.RANKS)
    c.add_argument('--park', action='store_true', help='the session waits on a person: a block is written and no end')
    r.add_argument('--since', type=day_type)
    r.add_argument('--until', type=day_type)
    j.add_argument('--path', required=True)
    j.add_argument('--approval', help='the approved proposal a write to a control file applies')
    g = j.add_mutually_exclusive_group(required=True)
    g.add_argument('--from', dest='src')
    g.add_argument('--remove', action='store_true')
    g.add_argument('--diff', action='store_true', help='what differs between the journal and the file on disk; changes nothing')
    g.add_argument('--adopt', action='store_true', help='keep the file on disk, after a person saw the difference and said so')
    g.add_argument('--restore', action='store_true', help="put the journal's text back, after a person saw the difference and said no")
    j.add_argument('--accepted-by')
    a = p.parse_args(argv)

    if a.cmd == 'emit':
        emit(a.ws, argparse.Namespace(**{**vars(emit_args()), **vars(a)}))
    elif a.cmd == 'open':
        if not a.subject:
            sys.exit('open needs --subject')
        print(open_session(a.ws, a))
        import learning
        due = learning.due_notice(a.ws, time.time())
        if due:
            print(due)
    elif a.cmd == 'close':
        if a.park == bool(a.outcome):
            sys.exit('close takes --outcome <outcome>, or --park --cause <what it waits on>, never both')
        print(close_session(a.ws, a))
        import telemetry
        said = telemetry.after(a.ws)
        if said:
            print(said)
    elif a.cmd == 'stats':
        events = load_events(a.ws)[0]
        totals = stats_lines(events, a.since or '')
        print('\n'.join(totals + [measures(a.ws, events, a.since or '')] + report(a.ws, a.since)))
    elif a.cmd == 'report':
        print('\n'.join(report(a.ws, a.since, a.until)))
    elif a.cmd == 'waiting':
        for q in waiting(a.ws):
            print(f"waiting {q['days']} days, since {str(q['since'])[:10]}: {q['subject'] or q['sid']}, {q['cause']}"
                  f"{', ' + str(q['note']) if q['note'] else ''} ({DATA})")
    elif a.cmd == 'whoami':
        if not identity(a.ws):
            sys.exit(common.IDENTITY_HINT)
        print(identity(a.ws))
    elif a.cmd == 'approvals':
        print(approvals(a.ws))
    elif a.cmd == 'journal':
        print(journal(a.ws, a))


if __name__ == '__main__':
    outlast_reader()
    main()
