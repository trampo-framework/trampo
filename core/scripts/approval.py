#!/usr/bin/env python3
"""How a gated action gets its yes.

Three things open a gate, and the assistant can write none of them: a message an approver typed in this session
that names the subject and says yes; an approver's bare yes through the team's ask-a-person bridge, read from the
bridge's own records; a standing grant an approver agreed to once. Who is an approver, what is gated and which
grants stand are read from the team's copy of the control files (origin's branch on storage: git), so an edit in
one working copy opens nothing until it has been approved and shared.

The typed-yes test is loose on purpose and is not a parse of the decision: verdict() reads the sentence that names
the subject and the sentences beside it, and the latest message with a verdict decides.

  approval.py check SUBJECT TEXT   how the gate reads TEXT as a typed answer about SUBJECT: yes, no or none, and the
                                   shortest yes. Run it on any approval line before asking a person to type it.
"""
import functools
import hashlib
import json
import os
import re
from datetime import date, datetime
from pathlib import Path

import common
from common import git, listed, parse_yaml, same, state_dir, storage_of
from untrusted import shown

YES = re.compile(r'\b(yes|go ahead|approved?|do it|run it)\b', re.I)
NO = re.compile(r"\b(no|not|don'?t|wait|hold|stop)\b", re.I)
# a false refusal costs one more ask and a false pass runs the action; no word list names every condition
SAID_YES = {'yes', 'y', 'approve', 'approved', 'ok', 'okay', 'agreed', 'agree', 'yep', 'yeah', 'sure'}
SAID_NO = {'no', 'n', 'nope', 'decline', 'declined'}
FILLER = {'please', 'go', 'ahead', 'run', 'it', 'thanks', 'for', 'and'}
WORD = re.compile(r"[a-z0-9']+")
BARE_MARKS = re.compile(r'^[\s,.!]*$')
CITE = re.compile(r'#\s*ask-yes\s+([\w.-]+)')
REPLIES = ('answer', 'note', 'objection')

INSTRUCTIONS = ('AGENTS.md', 'CLAUDE.md')
CONTROL_FILES = (*INSTRUCTIONS, 'workspace.yaml', 'constitution.md', '.trampo/records_check.py', 'memory/shared/grants.md', 'memory/shared/approval-gates.md',
                 '.claude/settings.json')
CONTROL_DIRS = ('slots', 'agents', 'findings', '.claude/hooks', '.claude/agents')
SKILL_DIRS = ('.claude/skills', '.agents/skills')
SKILL_NAME = re.compile(r'[a-z0-9][a-z0-9-]{2,}')
GRANTS = 'memory/shared/grants.md'
MERGE_GATE = 'merge a review request'


def control_label(rel):
    rel = Path(str(rel)).as_posix().casefold()
    rel = rel[2:] if rel.startswith('./') else rel
    for f in CONTROL_FILES:
        if rel == f.casefold():
            return f if f.startswith('.') else Path(f).name
    for d in CONTROL_DIRS:
        if rel.startswith(d.casefold() + '/'):
            return d + '/'
    for skills_dir in SKILL_DIRS:
        if rel.startswith(skills_dir + '/'):
            first = rel[len(skills_dir) + 1:].split('/')[0]
            return 'skills/' + (first[:-3] if first.endswith('.md') else first)
    return None


@functools.lru_cache(maxsize=8)
def checkouts(ws):
    listed_by_git = git(ws, 'worktree', 'list', '--porcelain')[1].splitlines()
    return [os.path.realpath(ws), *(os.path.realpath(line[9:]) for line in listed_by_git if line.startswith('worktree '))]


def control_at(ws, path):
    # a link counts as itself, so only the folder is resolved
    folder, name = os.path.split(path)
    here = os.path.join(os.path.realpath(folder), name).casefold()
    return next((label for top in checkouts(str(ws)) if (label := control_label(os.path.relpath(here, top.casefold())))), None)


def skill_problem(label):
    name = label[len('skills/'):] if label.startswith('skills/') else None
    if name is None or SKILL_NAME.fullmatch(name):
        return None
    why = (f'{name!r} is not a name a skill can have: a skill is named in lower-case letters, digits and hyphens, three '
           'characters or more, so that a yes naming it cannot be a yes about something else')
    if name != name.rstrip('`,)') and SKILL_NAME.fullmatch(name.rstrip('`,)')):
        why += (f". This looks like the path skills/{name.rstrip('`,)')} mentioned in text: write that text with the file "
                'tool, or name the skill path without the trailing character')
    return why


def is_control(rel):
    return control_label(rel) is not None

NEVER = re.compile(r'(?i)\b(approv(?:e|es|al|als|ing)|granting|standing grants?|grants? file|gates?|approvers?|agents?|adapters?|slots?|'
                   r'constitution|core rules?|hooks?|settings)\b')
# a word taken out leaves every gate named with it weak, so a grant on it may name no target and any holder
STRONG_CLASSES = {
    'send outside the team': r'send(?:s|ing)?|sent|e-?mail(?:s|ed|ing)?|mail(?:s|ed|ing)?|shar(?:e|es|ed|ing)|'
                             r'repl(?:y|ies|ied|ying)|notif(?:y|ies|ied|ying)',
    'publish': r'publish(?:es|ed|ing)?|post(?:s|ed|ing)?',
    'change live data': r'live|production|prod',
    'delete data': r'delet(?:e|es|ed|ing)|purg(?:e|es|ed|ing)|eras(?:e|es|ed|ing)|wip(?:e|es|ed|ing)|'
                   r'truncat(?:e|es|ed|ing)|drop(?:s|ped|ping)?|remov(?:e|es|ed|ing)|destroy(?:s|ed|ing)?',
    'release': r'releas(?:e|es|ed|ing)|merg(?:e|es|ed|ing)|ship(?:s|ped|ping)?',
    'create a tracker item': r'creat(?:e|es|ed|ing|ion)|rais(?:e|es|ed|ing)',
}
FIELD = re.compile(r'(?m)^(Gate|Scope|Holder|Target|Ceiling|Expires|Reviewed|Approved-by|Data-paths|Merge-releases):[ \t]*(.*)$')
DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
REVIEW_DAYS = 90
TRAILER = re.compile(r'(?mi)^Approved-by:[ \t]*(.+)$')


def signed(line, approvers, landed=False):
    # `landed` also takes the shapes older versions did
    name, ref = (line.rsplit(None, 1) + ['', ''])[:2]
    by = next((a for a in approvers if same(name, a)), None)
    if landed and not by:
        by = next((a for a in approvers if line.casefold().startswith(a.casefold())), None)
        ref = (line[len(by or ''):].split() or [''])[0]
    return (by, ref) if by and ref else None


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def approved_text(ws, rel):
    if storage_of(ws) == 'git' and git(ws, 'rev-parse', '--verify', '-q', common.team_ref(ws))[0]:
        ok, out = git(ws, 'show', f'{common.team_ref(ws)}:{rel}', strip=False)
        # the blank lines on top stay, so that a line number is the file's own
        return '\n' * out[:len(out) - len(out.lstrip())].count('\n') + out.strip() + '\n' if ok else ''
    f = Path(ws) / rel
    return f.read_text(encoding='utf-8') if f.is_file() else ''


def approved_names(ws, folder):
    if storage_of(ws) == 'git' and git(ws, 'rev-parse', '--verify', '-q', common.team_ref(ws))[0]:
        ok, out = git(ws, 'ls-tree', '--name-only', common.team_ref(ws), f'{folder}/')
        return [Path(line).name for line in out.splitlines()] if ok else []
    top = Path(ws) / folder
    return [f.name for f in top.iterdir()] if top.is_dir() else []


def approved_config(ws):
    return parse_yaml(approved_text(ws, 'workspace.yaml'))


def approver(ws, rel):
    approvers = listed(approved_config(ws), 'approvers')
    if storage_of(ws) == 'git':
        said = git(ws, 'log', '-1', '--format=%B', common.team_ref(ws), '--', rel)[1]
        return next((a for line in TRAILER.findall(said) for a in approvers
                     if f'{line} '.casefold().startswith(f'{a} '.casefold())), None)
    events, bad = common.load_events(ws)
    if common.skipped_files(bad):
        return None
    last = next((e for e in reversed(events) if e.get('ev') in ('write', 'remove') and e.get('path') == rel), {})
    if last.get('ev') != 'write' or last.get('text') != approved_text(ws, rel):
        return None
    said = [e.get('by') for e in events if e.get('ev') == 'approve' and e.get('proposal') == last.get('approval')
            and e.get('text_sha') == last.get('approval_sha') and proof_problem(ws, e, approvers, strict=False) is None]
    return next((a for b in said for a in approvers if same(b, a)), None)


def names(text, key):
    # a path under .claude/, .pi/ or .agents/ is not in the workspace's own folder of that name
    before = r'(?<![\w-])' + (r'(?<!\.claude/)(?<!\.pi/)(?<!\.agents/)' if key.endswith('/') and not key.startswith('.') else '')
    return bool(key) and bool(re.search(rf'{before}{re.escape(key)}' + ('' if key.endswith('/') else r'(?![\w-])'), text, re.I))


CONDITION = re.compile(r'\b(if|unless|until|once|after|when|provided|only|first|before|but|yet|as long as)\b', re.I)
OPENS_CONDITION = re.compile(r'^\W*(?:and |actually )?(?:if|unless|until|once|after|when|provided|only|but|as long as)\b', re.I)
SENTENCE = re.compile(r'(?<=[.!?])\s+')
# a refusal with fewer other words than this is about nothing else, so it is about the subject
ABOUT_SOMETHING = 4


def described(text, also):
    return any(re.search(rf'(?<![\w-]){re.escape(a)}' + (r'(?![\w-])' if re.search(r'\d', a) else ''), text, re.I) for a in also)


def beside(text, key):
    if key.endswith('/') or not (NO.search(key) or CONDITION.search(key)) or NO.fullmatch(key) or CONDITION.fullmatch(key):
        return text
    rest = re.sub(rf'(?<![\w-]){re.escape(key)}(?![\w-])', '_', text, flags=re.I)
    return rest if re.search(r'[^\W_]', rest) else text


# a refusal that points back at the thing just agreed to: "don't send it", "not that one", "hold this"
POINTS_BACK = re.compile(r"\b(?:no|not|don'?t|wait|hold|stop)\b(?:\W+[\w']+){0,2}?\W+(?:it|that|this)\b", re.I)


def action_words(gate):
    name = re.sub(re.escape(common.AGAIN).replace(r'\{\}', r'\d+') + '$', '', str(gate))
    return tuple(w for w in WORD.findall(name.lower()) if len(w) > 3)


def verdict(text, key, also=(), action=()):
    def named(s):
        return names(s, key) or described(s, also)

    def parts(s):
        # what follows a colon in the agreeing sentence is the terms agreed to, not a condition, unless it opens as one
        head, colon, terms = s.partition(': ')
        return (head, terms) if colon and YES.search(head) and named(head) else (s, '')

    def refuses(s):
        head, terms = (beside(p, key) for p in parts(s))
        return bool(NO.search(head) or CONDITION.search(head) or NO.search(terms) or OPENS_CONDITION.search(terms))

    def agrees(s, after):
        return bool(YES.search(parts(s)[0])) and not refuses(s) and (named(s) or named(after))

    def length(s):
        return len([w for w in WORD.findall(s.lower()) if not NO.fullmatch(w)])

    def elsewhere(s, other):
        # one subject can have several gated actions, so a sentence with none of this one's words may be about another
        return bool(action) and described(s, action) and not described(other, action) and not POINTS_BACK.search(other) \
            and not OPENS_CONDITION.search(other) and length(other) >= ABOUT_SOMETHING

    lines = [[s for s in SENTENCE.split(line.strip()) if s] for line in str(text).split('\n')]
    pairs = [(s, sents[i + 1] if i + 1 < len(sents) else '') for sents in lines for i, s in enumerate(sents)]
    if not also and not any(named(s) for s, _ in pairs):
        return None
    ours = max((i for i, (s, after) in enumerate(pairs) if action and agrees(s, after) and described(s, action)), default=-1)
    for i, (s, after) in enumerate(pairs):
        if named(s) and (refuses(s) or ((NO.search(beside(after, key)) or OPENS_CONDITION.search(beside(after, key))) and not elsewhere(s, after))):
            return 'no'
        if NO.search(beside(s, key)) and length(s) < ABOUT_SOMETHING and not (i < ours and not described(s, action)):
            return 'no'
    if any(agrees(s, after) for s, after in pairs):
        return 'yes'
    return None


TOKEN = re.compile(r"[\w#](?:[\w.#:'/-]*\w)?|[^\w\s]|\n")
HEX = re.compile(r'[0-9a-f]{7,64}')
REVIEW_ACTS = {'merge': 'merge', 'merging': 'merge', 'validate': 'validate', 'validating': 'validate'}
MARKS = {'`', '*', '"', "'", '\u201c', '\u201d', '(', ')', '<', '>', '_'}
# the only words that may stand in each place: after any other word a commit is tied to nothing
GREETS = {'ok', 'okay', 'sure', 'great', 'good', 'fine', 'thanks', ',', '-', '\u2022', '*', '_'}
OPENS = {'yes', 'approve', 'approved', 'go', 'do', 'run'}
LEADS = {'ahead', 'it', 'please', 'and', 'i', 'we', 'you', 'can', 'may', 'now', 'to', 'the', ',', ':', ';', '.', '!', '-', '\n'} | MARKS
OBJECTS = {'the', 'of', 'review', 'request', 'change', 'both', 'and', '&', ',', ';', ':', '-', '\u2022', '\n'} | MARKS
ASIDES = {'as', 'the', 'owner', 'please', 'now', ',', ':'} | MARKS
COMMIT_WORDS = {'the', 'its', 'full', 'head', 'commit', 'newest', ':'} | MARKS


def own_words(text):
    # a quoted line, a code block and a hidden comment are not what the person says: the bar breaks a statement there
    import checks
    text = checks.FENCE.sub('\n|\n', checks.COMMENT.sub('|', str(text)))
    # the words a refusal gives, typed with its quotation marks and nothing else, are the person's own
    lines = re.sub(r'^\s*["\u201c]([^\n]*)["\u201d]\.?\s*$', r'\1', text).split('\n')
    return '\n'.join('|' if re.match(r'\s*(?:[-*]\s*)?>|(?: {4}|\t)\s*\S', line) else line if line.strip() else '|' for line in lines)


def commit_named(text, key, gate):
    """The one commit an approver's own statement ties to this review and this action, or None."""
    act, said = REVIEW_ACTS[str(gate).split()[0]], [t.casefold() for t in TOKEN.findall(own_words(text))]
    found = []

    def skip(i, words, breaks=1):
        while i < len(said) and said[i] in words | {'\n'} and (said[i] != '\n' or breaks):
            breaks -= said[i] == '\n'
            i += 1
        return i

    def commit(i):
        at = skip(i, ASIDES)
        if said[at:at + 1] not in (['at'], ['@']):
            return i, None
        at = skip(at + 1, COMMIT_WORDS)
        return (skip(at + 1, MARKS, 0), said[at]) if at < len(said) and HEX.fullmatch(said[at]) else (i, None)

    def statement(i):
        acts, last = set(), None
        while i < len(said):
            start = i
            i = skip(i, OBJECTS)
            if i == len(said):
                break
            if said[i] in REVIEW_ACTS:
                acts = acts if start and said[start - 1] in REVIEW_ACTS else set()
                acts.add(REVIEW_ACTS[said[i]])
                i += 1
                continue
            if last and (said[i] in ('at', '@') or HEX.fullmatch(said[i])):
                last[2] = None
                break
            after, named = commit(i + 1)
            if '\n' in said[start:i] and last and not named:
                return start
            if not re.match(r'[\w#]', said[i]):
                break
            if named:
                last = [frozenset(acts), said[i].lstrip('#'), named]
                found.append(last)
            i = after
            if said[i:i + 1] and said[i] not in OBJECTS and not named:
                break
            if named and said[i:i + 1] and said[i] not in (',', ';', 'and', '&', '\n'):
                break
        end = next((n for n in range(i, len(said)) if said[n] in '.!?\n|'), len(said))
        rest = [t for t in said[i:end] if HEX.fullmatch(t)]
        if last and (said[end:end + 1] == ['?'] or any(not one(t, last[2]) for t in rest)):
            last[2] = None
        elif last and rest:
            last[2] = max([last[2], *rest], key=len)
        return end

    def one(a, b):
        return bool(b) and (a.startswith(b) or b.startswith(a))

    i = 0
    while i < len(said):
        at = skip(i, GREETS, 0)
        if at < len(said) and said[at] in OPENS:
            at = skip(at + 1, LEADS)
            if at < len(said) and said[at] in REVIEW_ACTS:
                i = max(statement(at), at)
        i = next((n for n in range(i, len(said)) if said[n] in '.!?\n|'), len(said)) + 1
    mine = [c for acts, review, c in found if act in acts and review == str(key).casefold()]
    longest = max((c for c in mine if c), key=len, default=None)
    return longest if longest and all(c and one(c, longest) for c in mine) else None


PATH_IN_TEXT = re.compile(r"""[^\s"'`()\[\]{}<>*,;:]*/[^\s"'`()\[\]{}<>*,;:]*""")
CONTROL_KEYS = {control_label(p) for p in (*CONTROL_FILES, *(f'{d}/x' for d in CONTROL_DIRS))}


def read_yes(ws, text, key, also=(), action=()):
    said = verdict(text, key, also, action)
    if said != 'yes' or not (key in CONTROL_KEYS or key.startswith('skills/')):
        return said

    def own(m):
        word = re.split('[#\u2026\u2014\u2019\u201d]', m[0].lstrip('@\u201c\u2018'))[0].rstrip('.!?')
        path = os.path.join(ws, os.path.expanduser(word))
        return m[0] if word.casefold().startswith(key.casefold()) or control_at(ws, path + 'x' * path.endswith('/')) == key else '_'
    # the workspace's own path is read first: a space in it would cut it in two
    tops, home = {str(ws), *checkouts(str(ws))}, os.path.expanduser('~')
    tops |= {'~' + top[len(h):] for top in tops for h in (home, os.path.realpath(home)) if top.startswith(h + '/')}
    spelled = '|'.join(re.escape(top).replace('\\ ', r'\\?\ ') for top in tops)
    text = re.sub(rf"""(?<![^\s"'`(\[<*:,;@\u201c\u2018])(?:{spelled})/""", './', text, flags=re.I)
    return said if verdict(PATH_IN_TEXT.sub(own, text), key, also, action) == 'yes' else None


def said_by_person(transcript):
    out, seen, turn = [], set(), 0
    for line in transcript.split('\n'):
        if '"user"' not in line and '"queued_command"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        a = e.get('attachment') if e.get('type') == 'attachment' else None
        midturn = isinstance(a, dict) and a.get('type') == 'queued_command' and a.get('commandMode') == 'prompt'
        origin = a.get('origin') if midturn else e.get('origin') if e.get('type') == 'user' else None
        if not isinstance(origin, dict) or origin.get('kind') != 'human':
            continue
        ref = midturn and a.get('source_uuid') or e.get('uuid')
        if isinstance(ref, str):
            if ref in seen:
                continue
            seen.add(ref)
        at, sent = when({'at': e.get('timestamp')}), e.get('sentAtMs')
        out.append({'text': text_of({'content': a.get('prompt')} if midturn else e.get('message')), 'at': at,
                    'sent': min(at, sent / 1000) if isinstance(sent, (int, float)) and not isinstance(sent, bool) else at,
                    'stamp': e.get('timestamp'), 'sitting': e.get('sessionId'), 'midturn': midturn, 'turn': turn})
        turn += not midturn
    return out


def typed(transcript):
    # an open sitting keeps a count of these, so no other kind may join them
    return [t for t in said_by_person(transcript) if not t['midturn']]


def latest(said):
    last = sorted(said, key=lambda t: t['at'])[-1] if said else None
    if last and last['yes']:
        return next((t for t in said if not t['yes'] and t.get('sent', t['at']) > last.get('sent', last['at'])), last)
    return last


def text_of(message):
    c = (message if isinstance(message, dict) else {}).get('content')
    return c if isinstance(c, str) else ' '.join(b['text'] for b in c if isinstance(b, dict) and b.get('type') == 'text'
                                                  and isinstance(b.get('text'), str)) if isinstance(c, list) else ''


def when(e):
    try:
        return datetime.fromisoformat(str(e.get('at')).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0


def bridge_files(ws):
    return sorted((state_dir(ws) / 'ask').glob('*.jsonl'))


def bridge_events(ws):
    out = []
    for f in bridge_files(ws):
        events = []
        for line in f.read_text(encoding='utf-8', errors='replace').splitlines():
            e = json.loads(line) if line.strip() else None
            if isinstance(e, dict) and e.get('ev'):
                events.append(e)
        out.append(events)
    return out


def opens_yes(option):
    first = WORD.search(str(option[1]).lower()) if len(option) > 1 else None
    return bool(first) and first.group(0) in SAID_YES


def says_yes(text, options, key):
    # a letter counts only when its option alone opens with a yes; any mark but , . ! may make it a question
    rest = re.sub(rf'(?<![\w-]){re.escape(key)}(?![\w-])', ' ', text.lower())
    words = WORD.findall(rest)
    if not words or not BARE_MARKS.match(WORD.sub(' ', rest)):
        return False
    picked = next((o for o in options if o and str(o[0]).lower() == words[0]), None)
    opens = opens_yes(picked) and sum(map(opens_yes, options)) == 1 if picked else words[0] in SAID_YES
    return opens and all(w in SAID_YES or w in FILLER for w in words[1:])


def says_no(text, key):
    # a no with a reason or a question is a word to a person, and a false no drops what it refuses for good
    rest = re.sub(rf'(?<![\w-]){re.escape(key.lower())}(?![\w-])', ' ', str(text).lower())
    words = WORD.findall(rest)
    return bool(words) and bool(BARE_MARKS.match(WORD.sub(' ', rest))) and words[0] in SAID_NO and \
        all(w in SAID_NO or w == 'thanks' for w in words)


def thread_refusal(rid, key, threads, approvers):
    for events in threads:
        reply = next((e for e in events if e.get('ev') == 'answer' and str(e.get('id')) == rid), None)
        if not reply:
            continue
        ask = next((e for e in events if e.get('ev') == 'ask' and e.get('key') == reply.get('key')), None)
        if not ask:
            return f'reply {rid} answers no ask for one subject'
        if not same(ask.get('subject', ''), key):
            return f"reply {rid} is on {shown(ask.get('subject'), 60)}'s ask, not {key}'s"
        if any(e.get('ev') == 'withdrawn' and e.get('key') == ask.get('key') for e in events):
            return f'reply {rid} answers an ask that was withdrawn'
        if not any(same(reply.get('by', ''), a) for a in approvers):
            return f"reply {rid} is {shown(reply.get('by'), 60)}'s, who is not an approver"
        last = sorted((e for e in events if e.get('ev') == 'answer' and e.get('key') == reply.get('key')
                       and same(e.get('by', ''), reply.get('by', ''))), key=when)[-1]
        if last.get('id') != reply.get('id'):
            return f"reply {rid} was followed by {last.get('id')} on the same ask; cite that one if it is a yes"
        if not says_yes(str(reply.get('text', '')), ask.get('options') or [], key):
            return (f"reply {rid}, {json.dumps(str(reply.get('text', ''))[:80])}, is not a yes: a reply approves only as a bare "
                    'yes, and a yes with a condition is a new question')
        return None
    return f'there is no reply {rid} in the bridge records'


NOBODY = ('nobody yet. A new workspace gets its approvers and its other control files from setup: `setup.py <workspace> show '
          "<answers>`, the person's typed agreement to that summary, then `setup.py <workspace> build <answers>`. Never ask a "
          'person to edit the file or type a command')


def decide(ws, key, transcript, text='', cfg=None, also=(), since=0, action=(), accept=None):
    # before message number `since` the names in `also` don't count, and a yes that names the subject itself does
    approvers = listed(cfg if cfg is not None else approved_config(ws), 'approvers')
    me = common.identity(ws)
    mine = any(same(me, a) for a in approvers)
    read = [(t, read_yes(ws, t['text'], key, (also if t['turn'] >= since else ()) or ((key,) if t['midturn'] else ()), action))
            for t in said_by_person(transcript)]
    unnamed = [t for t, v in read if t['midturn'] and v == 'yes' and verdict(t['text'], key, (), action) != 'yes']
    read = [(t, v) for t, v in read if t not in unnamed]
    said = [{**t, 'yes': v == 'yes', 'who': me or 'the person here', 'via': 'typed'} for t, v in read if v]
    # an untimed typed line cannot be placed against a bridge reply, so it is placed where it fails closed
    said = [t if t['at'] else {**t, 'at': 0 if t['yes'] else float('inf')} for t in said]
    handed = [t for t in said if t['yes']] if not mine else []
    said = [t for t in said if mine or not t['yes']]
    why, rid = None, (CITE.search(text) or [None, None])[1]
    try:
        threads = bridge_events(ws)
        why = thread_refusal(rid, key, threads, approvers) if rid else None
        if rid and not why:
            reply = next(e for es in threads for e in es if e.get('ev') == 'answer' and str(e.get('id')) == rid)
            said.append({'text': reply.get('text'), 'at': when(reply), 'yes': True, 'who': reply.get('by'), 'via': 'bridge', 'ref': rid})
        for es in threads:
            asked = {e.get('key') for e in es if e.get('ev') == 'ask' and same(e.get('subject', ''), key)}
            said += [{'text': e.get('text'), 'at': when(e), 'yes': False, 'who': e.get('by')} for e in es
                     if e.get('ev') in REPLIES and e.get('key') in asked and NO.search(beside(str(e.get('text', '')), key))
                     and any(same(e.get('by', ''), a) for a in approvers)]
    except (OSError, ValueError, StopIteration):
        why = f'reply {rid} could not be read from the bridge records'
    last = latest(said)
    if last and last['yes'] and not why and accept:
        why = accept(str(last['text']))
    if last and last['yes'] and not why:
        proof = {'msg_sha': sha(str(last['text'])), 'msg_at': last.get('stamp')} if last['via'] == 'typed' else {}
        return None, last['who'], last['via'], last.get('ref'), proof
    if last and not last['yes'] and not why:
        why = (f"{shown(last['who'], 60)}'s latest message on {key}, {json.dumps(str(last['text'])[:80])}, is a no; it decides "
               'over any earlier yes')
    if unnamed and not why:
        why = f'a yes typed while the assistant was working counts only when it names {key}'
    who = ', '.join(shown(a, 60) for a in approvers) or NOBODY
    if handed:
        why = (f"{shown(me, 60) or 'The person here'} is not an approver, so their yes does not open this gate. Hand over the "
               f'exact draft, say who can approve ({who}), and park the session: event.py close --park --cause approval-gate')
    return ((f'{why}.\n' if why else '') + f'This needs a yes for {key} from an approver ({who}): typed by them in this session, or '
            'their reply through the ask-a-person bridge, cited by ending the command with `# ask-yes <reply id>`. An '
            'unanswered ask is a no. Put it in your Needs you, with what a yes and a no would each change. A yes that '
            'carries a condition is a new question once the condition is met'), None, None, None, {}


def strong_class(gate, cfg):
    said = next((c for c in STRONG_CLASSES if str(gate).casefold().startswith(f'{c}:')), None)
    said = said or next((c for c, words in STRONG_CLASSES.items() if re.search(rf'(?i)\b(?:{words})\b', gate)), None)
    return said or ('listed under strong_gates' if any(same(s, gate) for s in listed(cfg, 'strong_gates')) else None)


def grants(ws, cfg=None, text=None):
    cfg = cfg if cfg is not None else approved_config(ws)
    text = approved_text(ws, GRANTS) if text is None else text
    approvers, out = listed(cfg, 'approvers'), []
    parts = re.split(r'(?m)^## +(.+)$', text)
    for title, body in zip(parts[1::2], parts[2::2]):
        f = {k.lower(): v.strip() for k, v in FIELD.findall(body)}
        g = {'title': title.strip(), 'gate': f.get('gate', ''), 'target': f.get('target', ''), 'ceiling': f.get('ceiling', ''),
             'scope': [s.strip() for s in f.get('scope', '').split(',') if s.strip()],
             'holder': [s.strip().casefold() for s in f.get('holder', '').split(',') if s.strip()],
             'expires': (DAY.search(f.get('expires', '')) or [''])[0],
             'reviewed': (DAY.search(f.get('reviewed', '')) or DAY.search(title) or [''])[0], 'problems': []}
        by = f.get('approved-by', '')
        named = next((a for a in approvers if by.casefold().startswith(a.casefold())), None)
        for missing, word in ((not g['gate'], 'Gate'), (not g['scope'], 'Scope'), (not g['holder'], 'Holder')):
            if missing:
                g['problems'].append(f'it has no "{word}:" line; a grant names the gate it opens, its scope and its holder')
        if not named:
            g['problems'].append('its "Approved-by:" line names no approver; a grant stands only on an approver\'s recorded yes')
        elif not by[len(named):].strip():
            g['problems'].append('its "Approved-by:" line carries no reference (the session or the reply where they said yes)')
        if NEVER.search(g['gate']):
            g['problems'].append('it grants something on the never list (approving or granting, or changing the gates, approvers, '
                                 'agents, grants, adapters or core rules): a person does these through an approved proposal')
        cls = strong_class(g['gate'], cfg)
        if cls:
            if not g['target']:
                g['problems'].append(f'a strong action ({cls}) needs a "Target:" line naming the exact target')
            if 'any' in g['holder']:
                g['problems'].append(f'a strong action ({cls}) names its exact holder, never "any"')
        if same(g['gate'], MERGE_GATE):
            import merge_grant
            merge_grant.complete(g, body, text, cfg)
        out.append(g)
    return out


def has_path(token, item):
    have, want = [x for x in token.split('/') if x], [x for x in item.split('/') if x]
    return bool(want) and any(have[i:i + len(want)] == want for i in range(len(have) - len(want) + 1))


def in_scope(ws, item, cwd, args):
    if item.startswith(('/', '~', './')):
        top = Path(os.path.realpath(os.path.expanduser(item if not item.startswith('./') else str(Path(ws) / item))))
        here = Path(os.path.realpath(cwd))
        return here == top or top in here.parents
    return any(has_path(t, item) for t in args)


def standing(ws, cfg=None):
    today = date.today().isoformat()
    return [g for g in grants(ws, cfg) if not g['problems'] and not (g['expires'] and g['expires'] < today)]


def granted(ws, gate, kind, sid, cwd, commands, cfg=None):
    if same(gate, MERGE_GATE):
        # only `run.py merge` has the proof such an entry asks for
        return [None for _ in commands]
    holders = ('any', str(kind).casefold(), str(sid).casefold(), common.identity(ws).casefold())
    held = [g for g in standing(ws, cfg) if same(g['gate'], gate) and any(h in holders for h in g['holder'])]

    def covers(g, args):
        return any(in_scope(ws, s, cwd, args) for s in g['scope']) and (
            not g['target'] or any(t.rstrip('/') == g['target'].rstrip('/') for t in args))
    return [next((g for g in held if covers(g, args)), None) for args in commands]


def grant_findings(ws, cfg):
    fails, warns = [], []
    days = (cfg.get('grants') or {}).get('review_days', REVIEW_DAYS) if isinstance(cfg.get('grants'), dict) else REVIEW_DAYS
    for g in grants(ws, cfg):
        fails += [f'{GRANTS}: "{shown(g["title"], 100)}": {p}. Until then it opens nothing' for p in g['problems']]
        try:
            age = (date.today() - date.fromisoformat(g['reviewed'])).days
        except ValueError:
            age = None
        if not g['problems'] and not g['ceiling'] and not g['expires'] and (age is None or age > days):
            warns.append(f'{GRANTS}: "{shown(g["title"], 100)}" has no ceiling and no expiry and has not been reviewed for '
                         f'{age if age is not None else "an unknown number of"} days (the team reviews at {days}): an approver '
                         'reads it and adds a "Reviewed: <date>" line, a ceiling or an expiry')
    return fails, warns


def proposal_targets(text):
    line = re.search(r'(?m)^target:[ \t]*(.+)$', text)
    return [t.strip() for t in line.group(1).split(',')] if line else []


def transcripts_dir():
    return Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects'


def transcripts_dirs(top=None):
    return [Path(os.path.realpath(top if top is not None else transcripts_dir()))]


def project_dirs(ws, top=None):
    # ponytail: the runtime shortens a very long path its own way, so a yes there is not found and the push is refused
    spellings = list(dict.fromkeys((os.path.realpath(ws), os.path.abspath(ws))))
    out = []
    for root in transcripts_dirs(top):
        for path in spellings:
            d = root / re.sub(r'[^A-Za-z0-9]', '-', path)
            if d not in out:
                out.append(d)
    return out


def sitting_transcripts(ws, sitting, top=None):
    if not re.fullmatch(r'[\w-]{1,100}', sitting):
        return []
    exact = f'{sitting}.jsonl'
    out = []
    for d in project_dirs(ws, top):
        if not d.is_dir() or d.is_symlink():
            continue
        try:
            entries = os.listdir(d)
        except OSError:
            continue
        for name in sorted(entries):
            if name == exact:
                f = d / name
                if f.is_file() and not f.is_symlink():
                    out.append(f.read_text(encoding='utf-8', errors='replace'))
    return out


POINTS_TO = {'typed': ('msg_sha', 'msg_at'), 'bridge': ('ref',)}
ELSEWHERE = 'cannot be read on this machine'


def yes_of(e):
    told = [e.get(k) for k in POINTS_TO.get(str(e.get('via')), (None,))]
    if any(v in (None, '') for v in told):
        return str(e.get('event_id'))
    return tuple(map(str, (e.get('via'), *told, e.get('gate'), e.get('key'))))


def marks_of(e):
    return {(k, str(e[k])) for k in ('event_id', 'msg_sha', 'ref') if e.get(k) not in (None, '')}


def proof_problem(ws, e, approvers, strict=True, transcripts=None):
    # `transcripts` is for a caller that must not take the folder from its environment
    if e.get('ev') != 'approve':
        return 'it is not an approve line'
    if e.get('via') == 'bridge':
        try:
            return thread_refusal(str(e.get('ref')), str(e.get('key', '')), bridge_events(ws), approvers)
        except (OSError, ValueError):
            return 'its bridge reply cannot be read from the bridge records'
    if e.get('via') != 'typed':
        return f"an approval of a control file is a typed yes or a bridge reply, not {shown(e.get('via'), 20)!r}"
    digest = str(e.get('msg_sha') or '')
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        return 'the approve line is not tied to a typed message: it carries no hash of one'
    sitting = str(e.get('sitting') or '')
    try:
        texts = sitting_transcripts(ws, sitting, transcripts)
    except OSError:
        texts = []
    # without `strict` a missing transcript passes: never turn it off to open a gate on a line new to the team's copy
    if not texts:
        return (f'the approve line cannot be tied to a typed message: the transcript of its sitting {ELSEWHERE} (looked in '
                f'{project_dirs(ws, transcripts)[0]})') if strict else None
    for t in (t for text in texts for t in said_by_person(text)):
        if t['sitting'] == sitting and sha(t['text']) == digest and e.get('msg_at', None if strict else t['stamp']) == t['stamp'] \
                and read_yes(ws, t['text'], str(e.get('key') or '')) == 'yes':
            return None
    return 'no message a person typed in that sitting matches the text and time in the approve line, so it is not a typed message'


def by_approver(e, approvers):
    return any(same(e.get('by', ''), a) for a in approvers)


def control_approval(ws, sid, rel, approval):
    if not is_control(rel) and not approval:
        return {}
    if not approval:
        raise SystemExit(f'{rel} was not written: it is a control file, and it changes only as an approved proposal says. Write '
                         'proposals/<date>-<slug>.md with a "target:" line, show it to an approver, and journal with --approval '
                         'once they said yes to it by name')
    f = common.real(ws, approval)
    if not f or not re.fullmatch(r'proposals/[\w.-]+\.md', approval):
        raise SystemExit(f'{approval} is not a proposal file in this workspace (proposals/<date>-<slug>.md)')
    text = f.read_text(encoding='utf-8')
    if rel not in proposal_targets(text):
        raise SystemExit(f'{rel} was not written: {approval} does not name it under target:, and applying a proposal writes only '
                         'the files it names')
    approvers = listed(approved_config(ws), 'approvers')
    lines = [e for e in common.load_events(ws)[0] if e.get('ev') == 'approve' and e.get('proposal') == approval
             and e.get('text_sha') == sha(text) and by_approver(e, approvers)]
    problems = [proof_problem(ws, e, approvers) for e in lines]
    if not any(p is None for p in problems):
        why = f'; the approve line there says: {problems[-1]}' if problems else ''
        raise SystemExit(f'{rel} was not written: no approver has said yes to {approval} as it reads now{why}. Show them the whole '
                         'file; their typed yes naming it is read when the journal command runs. A changed proposal is shown again')
    return {'approval': approval, 'approval_sha': sha(text)}


# the last version whose journal took the instruction files with no proposal
LAST_WITHOUT = [0, 12, 0]


def unapproved_control_writes(ws, events):
    approvers = listed(approved_config(ws), 'approvers')
    said = {(e.get('proposal'), e.get('text_sha')) for e in events if e.get('ev') == 'approve' and by_approver(e, approvers)
            and proof_problem(ws, e, approvers, strict=False) is None}
    before = {e.get('sid') for e in events if e.get('ev') == 'start'
              and [] < [int(n) for n in re.findall(r'\d+', str(e.get('core_version') or ''))] <= LAST_WITHOUT}
    return [f"{shown(e.get('path'), 120)} was written at {shown(e.get('ts'), 30)} with no approved proposal behind it, or one whose "
            'approve line is not tied to a typed message. It is a control file: a person reads the change and either restores '
            'the file or approves a proposal for it'
            for e in events if e.get('ev') in ('write', 'remove') and is_control(str(e.get('path', '')))
            and (e.get('approval'), e.get('approval_sha')) not in said
            and not (e.get('sid') in before and control_label(e.get('path')) in INSTRUCTIONS)]


def shortest_yes(key):
    # shown on a line of its own: an explanation beside it that holds a refusal or condition word reads as a no
    return f'Approved {key}'


TRY_IT = 'Once it is typed, try the action: its approve line is written at that first try, not before.'


def check(key, text):
    said = read_yes(os.getcwd(), text, key)
    tail = f'. The shortest yes: "{shortest_yes(key)}", typed on its own line with nothing after it.'
    if said == 'yes':
        return 0, f'yes: the gate reads this as agreeing to {key}. {TRY_IT}'
    if said == 'no':
        return 1, (f'no: the gate reads this as a refusal or a condition on {key}, because a sentence naming it, or the one '
                   f'after it on its line, holds a refusal or condition word{tail}')
    return 1, f'none: nothing in this text names {key}, so it opens nothing{tail}'


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 4 or sys.argv[1] != 'check':
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    code, said = check(sys.argv[2], sys.argv[3])
    print(said)
    sys.exit(code)
