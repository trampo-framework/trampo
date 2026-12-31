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
import contextlib
import errno
import functools
import hashlib
import json
import os
import re
import stat
from datetime import date, datetime, timezone
from pathlib import Path

import common
from common import git, listed, parse_yaml, same, state_dir, storage_of
from untrusted import shown

YES = re.compile(r'\b(yes|go ahead|approved?|do it|run it)\b', re.I)
REFUSAL = (r"(?:no|not|never|cannot|nope|nah|none|neither|nor|nobody|(?:do|does|did|ca|wo|is|was|are|were|has|have|had|should|could|would|must|need|ai|sha)n'?t"
           r'|wait|hold|stop)')
NO = re.compile(rf'\b{REFUSAL}\b', re.I)
SOFT = dict.fromkeys([0xad, *range(0x200b, 0x2010), 0x2060, 0xfeff])
LEVEL = str.maketrans({**dict.fromkeys('\u2018\u2019\u201b\u02bb\u02bc\u02b9\u2032\ua78c\uff07\u00b4`', "'"), **SOFT})
# what may stand in front of a yes: a list mark, a greeting, a courtesy
LEAD = (r'[\W_]*(?:(?:\d+|[a-z]|q\d+)[.):]\W*)?(?:(?:hi|hello|hey)\s+\w+\s*,\s*)?'
        r'(?:(?:ok|okay|fine|sure|great|good|looks good(?: to me)?|all good|lgtm|perfect|right|yep|yeah|hi|hello|hey|thanks|thank you|please|and|so)\W+)*')
SAYS_YES = r"(?:i\s+approve|yes|(?:(?:let'?s|you can)\s+)?(?:go ahead|do it|run it)|approved?)"
AGREES = re.compile(LEAD + SAYS_YES + r'\b(?![-.]\w|[/|]|\s+[/|]\s|\s+or\b)', re.I)
BARE_YES = re.compile(rf'{LEAD}(?:(?:{SAYS_YES}|and|please|thanks)\b\W*)*', re.I)
TAKE = r'(?:cancel|revoke|reject|refuse|decline|withdraw|skip)(?:l?ed|d|n)?'
TAKES_BACK = re.compile(rf'{LEAD}(?:i\s+)?{TAKE}\b', re.I)
THEN_TAKES_BACK = re.compile(rf'(?:[,;:.\u2013\u2014]|\b(?:and|then))\s+(?:i\s+)?{TAKE}\b', re.I)
TAKES_IT_BACK = re.compile(rf'{LEAD}(?:i\s+)?(?:{TAKE}|scratch|undo|forget|ignore|take)\s+(?:it|that|this)(?:\s+back)?\W*', re.I)
LEAVES_OUT = re.compile(r'\b(?:without|instead of|rather than|leaving out|leave out)\b', re.I)
EXCEPTS = re.compile(r'\b(?:except|excepting|excluding|besides|apart from|other than|all but)\b', re.I)
QUESTION = re.compile(r'[?\u2047-\u2049](?!\w)|[\uff1f\u061f]')
ASKS = re.compile(r"\W*(?:is|are|was|were|does|did|can|could|should|would|will|has|which|what|who|where|why|how)(?:'s)?\s", re.I)
CROSSED = re.compile(r'\[ \]|[\u2610\u274c\u2717\u2718\U0001f44e\U0001f6ab]')
# a false refusal costs one more ask and a false pass runs the action; no word list names every condition
SAID_YES = {'yes', 'y', 'approve', 'approved', 'ok', 'okay', 'agreed', 'agree', 'yep', 'yeah', 'sure'}
SAID_NO = {'no', 'n', 'nope', 'decline', 'declined'}
FILLER = {'please', 'go', 'ahead', 'run', 'it', 'thanks', 'for', 'and'}
WORD = re.compile(r"[a-z0-9']+")
BARE_MARKS = re.compile(r'^[\s,.!]*$')
CITE = re.compile(r'#\s*ask-yes\s+([\w.-]+)')
REPLIES = ('answer', 'note', 'objection')

INSTRUCTIONS = ('AGENTS.md', 'CLAUDE.md', 'CLAUDE.local.md', '.claude/CLAUDE.md')
INSTRUCTION_DIRS = ('.claude/rules', '.claude/output-styles')
CONTROL_FILES = (*INSTRUCTIONS, 'workspace.yaml', 'constitution.md', '.trampo/records_check.py', 'memory/shared/grants.md', 'memory/shared/approval-gates.md',
                 '.claude/settings.json', '.claude/settings.local.json', '.mcp.json', '.claude/launch.json')
CONTROL_DIRS = ('slots', 'agents', 'findings', '.claude/hooks', '.claude/agents', '.claude/commands', '.claude/workflows', *INSTRUCTION_DIRS)
# a code repository commonly holds these as ordinary files of its own
COMMON_IN_CODE = ('.claude/settings.local.json', '.mcp.json', '.claude/launch.json', '.claude/commands/', '.claude/workflows/', *(f'{d}/' for d in INSTRUCTION_DIRS))
SKILL_DIRS = ('.claude/skills', '.agents/skills')
SKILL_NAME = re.compile(r'[a-z0-9][a-z0-9-]{2,}')
GRANTS = 'memory/shared/grants.md'
MERGE_GATE = 'merge a review request'


def folder_of(key):
    return next((f'{d}/' for d in CONTROL_DIRS if str(key).startswith(f'{d}/')), None)


def covers(key, label):
    # records of older versions carry the folder of the file their yes named
    return bool(key) and key in (label, folder_of(label))


def control_label(rel):
    given = Path(str(rel)).as_posix()
    rel = given.casefold()
    for f in CONTROL_FILES:
        if rel == f.casefold():
            return f if f.startswith('.') else Path(f).name
    for d in CONTROL_DIRS:
        if rel.startswith(d.casefold() + '/'):
            return f"{d}/{given.split('/', d.count('/') + 1)[-1]}"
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
    here = os.path.join(os.path.realpath(folder), name)
    return next((label for top in checkouts(str(ws)) if here.casefold().startswith(f'{top}/'.casefold())
                 and (label := control_label('/'.join(here.split('/')[top.count('/') + 1:])))), None)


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


PLAIN_NAME = re.compile(r'[A-Za-z0-9_./-]*[A-Za-z0-9_-]')


def folder_problem(ws, label):
    if not folder_of(label):
        return None
    at = Path(ws) / label
    if label.endswith('/') or at.is_dir():
        return (f'{label} is a control folder, and a yes opens one file of it, never the folder. Name the one file by its plain path '
                f'({folder_of(label)}<file>, no pattern or variable), in a command of its own for each file: the refusal of that command shows the line to '
                'type. To take a whole folder away, a person runs the command')
    if not PLAIN_NAME.fullmatch(label):
        return (f'{shown(label, 80)} is a control file whose name no yes can name: letters a to z, digits, dots, hyphens and underscores '
                'only, and no dot at the end. Give the file such a name, or write the path without a pattern or a variable')
    try:
        twin = next((n for n in os.listdir(at.parent) if n != at.name and n.casefold() == at.name.casefold()), None)
    except OSError:
        twin = None
    return twin and (f'{label} differs only in letter case from {shown(twin, 80)}, which is there, and a yes to one would read as a yes to the other: '
                     'use the name as it stands on the disk')


def is_label(key):
    return key.startswith('skills/') or bool(folder_of(key)) or key in set(map(control_label, CONTROL_FILES))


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
CONTROL_YES_LASTS = 24 * 3600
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
    if common.team_copy(ws):
        ok, out = git(ws, 'show', f'{common.team_ref(ws)}:{rel}', strip=False)
        # the blank lines on top stay, so that a line number is the file's own
        return '\n' * out[:len(out) - len(out.lstrip())].count('\n') + out.strip() + '\n' if ok else ''
    f = Path(ws) / rel
    return f.read_text(encoding='utf-8') if f.is_file() else ''


def approved_names(ws, folder):
    if common.team_copy(ws):
        ok, out = git(ws, 'ls-tree', '--name-only', common.team_ref(ws), f'{folder}/')
        return [Path(line).name for line in out.splitlines()] if ok else []
    top = Path(ws) / folder
    return [f.name for f in top.iterdir()] if top.is_dir() else []


# what can only hold an action back, so it counts from the checkout too where the team's copy cannot be read
HOLDS_BACK = ('gated_commands', 'strong_gates', 'outside')


def approved_config(ws):
    text = approved_text(ws, 'workspace.yaml')
    if not text.strip() and common.team_copy(ws):
        return {k: v for k, v in common.config(ws).items() if k in HOLDS_BACK}
    return parse_yaml(text)


def approver(ws, rel):
    approvers = listed(approved_config(ws), 'approvers')
    if storage_of(ws) == 'git':
        said = git(ws, 'log', '-1', '--format=%B', common.team_ref(ws), '--', rel)[1]
        return next((a for line in TRAILER.findall(said) for a in approvers
                     if f'{line} '.casefold().startswith(f'{a} '.casefold())), None)
    events, bad = common.load_events(ws, naming=(b'approve', b'write', b'remove'))
    if common.skipped_files(bad):
        return None
    last = next((e for e in reversed(events) if e.get('ev') in ('write', 'remove') and e.get('path') == rel), {})
    if last.get('ev') != 'write' or last.get('text') != approved_text(ws, rel):
        return None
    said = [e.get('by') for e in events if e.get('ev') == 'approve' and e.get('proposal') == last.get('approval')
            and e.get('text_sha') == last.get('approval_sha') and proof_problem(ws, e, approvers, strict=False) is None]
    return next((a for b in said for a in approvers if same(b, a)), None)


# W-1 is not named by W-1.2
ENDS_NAME = r'(?![\w-]|\.\d)'


# lists what may follow a file's path: any other sign makes it the start of another path
PATH_ENDS = r"""(?=$|\s|'s\b|[#,;!)\]}>"'`*|\u2013\u2014\u2018-\u201d\u2026]|[.:?]+(?:$|[\s)\]}>"'`*|\u2018-\u201d]))"""


def spelled(key):
    if key.endswith('/'):
        return re.escape(key)
    return re.escape(key) + (PATH_ENDS if folder_of(key) else ENDS_NAME)


def names(text, key):
    # a path under .claude/, .pi/ or .agents/ is not in the workspace's own folder of that name
    before = r'(?<![\w-])' + (r'(?<!\.claude/)(?<!\.pi/)(?<!\.agents/)' if folder_of(key) and not key.startswith('.') else '')
    return bool(key) and bool(re.search(before + spelled(key), text, re.I))


CONDITION = re.compile(r'\b(if|unless|until|till|once|after|when|whenever|provided|providing|assuming|pending|only|first|before|but|yet|as long as|as soon as|subject to|depending on)\b', re.I)
OPENS_CONDITION = re.compile(r'^\W*(?:and |actually )?(?:if|unless|until|till|once|after|when|whenever|provided|providing|assuming|pending|only|but|as long as|as soon as|subject to|depending on)\b', re.I)
SENTENCE = re.compile(r'(?<=[.!?])\s+')
# a refusal with fewer other words than this is about nothing else, so it is about the subject
ABOUT_SOMETHING = 4


def described(text, also):
    return any(re.search(rf'(?<![\w-]){re.escape(a)}' + (r'(?![\w-])' if re.search(r'\d', a) else ''), text, re.I) for a in also)


def beside(text, key):
    if key.endswith('/') or not (NO.search(key) or CONDITION.search(key)) or NO.fullmatch(key) or CONDITION.fullmatch(key):
        return text
    rest = re.sub(rf'(?<![\w-]){spelled(key)}', '_', text, flags=re.I)
    return rest if re.search(r'[^\W_]', rest) else text


# the subject's own name is read as one word, so that no word inside it counts as an answer
SUBJECT = 'thesubject'
IN_WORD = r"""[^\s"'`()\[\]{}<>*,;:]"""


def masked(text, key, also=()):
    if key:
        text = re.sub(rf'(?<![\w-]){spelled(key)}' + rf'{IN_WORD}*' * key.endswith('/'), SUBJECT, text, flags=re.I)
        text = re.sub(rf'(?<!{IN_WORD}){IN_WORD}*/{SUBJECT}', SUBJECT, text)
    for a in also:
        text = re.sub(rf'(?<![\w-]){re.escape(a)}', SUBJECT, text, flags=re.I)
    return text


def left_out(m):
    last, past, first = m.rfind(SUBJECT), BARE_YES.match(m).end(), LEAVES_OUT.search(m)
    return bool(EXCEPTS.search(m) or first and first.start() < last or re.search(rf'{SUBJECT}\s+(?:is\s+|was\s+)?{TAKE}(?<=[dn])\b', m, re.I)
                or any(x.start() < last for x in THEN_TAKES_BACK.finditer(m, past)))


# a refusal that points back at the thing just agreed to: "don't send it", "not that one", "hold this"
POINTS_BACK = re.compile(rf"\b{REFUSAL}\b(?:\W+\w+(?:'\w{{1,2}}\b)?){{0,2}}?\W+(?:it|that|this)\b", re.I)


def action_words(gate):
    name = re.sub(re.escape(common.AGAIN).replace(r'\{\}', r'\d+') + '$', '', str(gate))
    return tuple(w for w in WORD.findall(name.lower()) if len(w) > 3)


# what a message only shows: a line with a > in front, an indented line, words in quotation marks, struck words
SHOWN = re.compile(r'(?m)^[ \t]*(?:[-*][ \t]*)?>.*$|^(?: {4}|\t).*$|[\u00ab\u201e][^\u00ab\u00bb\u201e\u201c\u201d]*[\u00bb\u201c\u201d]|["\u201c][^"\u201c\u201d]*["\u201d]'
                   r"|(?<!\w)['\u2018][^'\u2018\u2019\n]*['\u2019](?!\w)|~~[^~\n]+~~")
UNCLOSED = re.compile(r'(?m)^[ \t]*["\u201c\u00ab\u201e].*$')
COMMENT = re.compile(r'(?s)<!--.*?(?:-->|\Z)')
WHOLLY_QUOTED = re.compile(r"""^\s*(?:["\u201c]([^"\u201c\u201d\n]*)["\u201d]|['\u2018]([^'\u2018\u2019\n]*)['\u2019]|`([^`\n]*)`)\.?\s*$""")


def own_words(text, shown=lambda quoted: True):
    import checks
    def out(m):
        return '|' if shown(m[0]) else m[0]
    text = WHOLLY_QUOTED.sub(lambda m: m[1] or m[2] or m[3] or '', text)
    text = SHOWN.sub(out, checks.FENCE.sub('|', COMMENT.sub('|', text)))
    return UNCLOSED.sub(out, text)


def verdict(text, key, also=(), action=()):
    # a refusal counts wherever it stands, a yes only in the person's own words
    text, name = str(text), str(key).translate(LEVEL)
    also, action = (tuple(str(w).translate(LEVEL) for w in words) for words in (also, action))
    said = sentences_say(text, name, also, action)
    if said != 'yes':
        return said

    def agrees(quoted):
        return bool(YES.search(masked(quoted.translate(LEVEL), name, also)))
    own = re.sub(r'`[^`\n]*`', lambda m: '|' if agrees(m[0]) else m[0], own_words(text, agrees))
    return said if sentences_say(own, name, also, action) == 'yes' else None


def sentences_say(text, key, also, action):
    text = text.translate(LEVEL)
    alone = re.compile(rf'{LEAD}(?:for\s+)?{SUBJECT}[\W_]+(?:is\s+)?(?:approved|yes|go ahead)(?:\W+(?:thanks|thank you|please))?[\W_]*', re.I)
    about = re.compile(rf'{LEAD}(?:for\s+)?{SUBJECT}[\W_]*[:,\u2013\u2014-]\s*', re.I)

    def named(s):
        return names(s, key) or described(s, also)

    def parts(s):
        # what follows a colon in the agreeing sentence is the terms agreed to, not a condition, unless it opens as one
        head, colon, terms = s.partition(': ')
        return (head, terms) if colon and YES.search(head) and named(head) else (s, '')

    def refuses(s):
        head, terms = (beside(p, key) for p in parts(s))
        return bool(NO.search(head) or CONDITION.search(head) or NO.search(terms) or OPENS_CONDITION.search(terms) or takes_back(masked(s, key, also)))

    def takes_back(m):
        # a yes to cancelling or rejecting the subject is a yes when that is the action asked for
        return left_out(m) or bool(TAKES_BACK.match(m))

    def opens(s):
        if QUESTION.search(s) or CROSSED.search(s):
            return False
        m = masked(s, key, also)
        first = about.match(m)
        return bool(AGREES.match(m[first.end():] if first else m) or alone.fullmatch(m))

    def agrees(s, after):
        return opens(s) and bool(YES.search(parts(s)[0])) and not refuses(s) and (named(s) or named(after) and not QUESTION.search(after) and not ASKS.match(after))

    def length(s):
        return len([w for w in WORD.findall(s.lower()) if w.strip("'") and not NO.fullmatch(w)])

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
        if named(s) and (refuses(s) or TAKES_IT_BACK.fullmatch(after) or ((NO.search(beside(after, key)) or OPENS_CONDITION.search(beside(after, key))) and not elsewhere(s, after))):
            return 'no'
        if (NO.search(beside(s, key)) and length(s) < ABOUT_SOMETHING or TAKES_IT_BACK.fullmatch(s)) and not (i < ours and not described(s, action)):
            return 'no'
    if any(agrees(s, after) for s, after in pairs):
        return 'yes'
    return None


def commit_named(text, key, gate):
    # `<action> ... <review> at <commit>` in the sentence that holds the yes, and nothing looser
    act, found = str(gate).split()[0], set()
    text = own_words(str(text))
    text = re.sub(r'`[^`\n]*`', lambda m: '|' if ' ' in m[0] else m[0], text).lower()
    for s in (s for line in text.split('\n') for s in SENTENCE.split(line) if YES.search(s) and '?' not in s):
        words = re.split(r'(?<![\w#.:-])(merge|validate)(?![\w#-])', s)
        for said, rest in zip(words[1::2], words[2::2]):
            if said == act:
                found |= set(re.findall(rf'(?<![\w#.:/-]){re.escape(key.lower())}[ \t`,]+at[ \t`,]+([0-9a-f]{{12,64}})(?![\w-])', rest))
    longest = max(found, key=len, default=None)
    return longest if all(longest.startswith(c) for c in found) else None


ONE_NAME = r'`?[\w#][\w.#:-]*`?(?:\s+at\s+`?[0-9a-f]{12,64}`?)?'
VALIDATES = re.compile(rf'(?:yes|approved|go ahead)[\s,:!.-]+(?:(?:i|we)\s+)?validate\s+(?:(?:the\s+)?items?\s+)?({ONE_NAME}(?:(?:\s*,\s*and\s+|\s*,\s*|\s+and\s+){ONE_NAME})*)'
                       r'(?:\s+as\s+(?:the|its|their)\s+owner)?[\s,]*(?:now|thanks|thank you)?[\s.!]*', re.I)


def validates(text, key):
    # `later` reads as a name too, so the caller checks that the other names are known
    said = [VALIDATES.fullmatch(s.strip()) for line in own_words(str(text)).split('\n') for s in SENTENCE.split(line)]
    listed_names = [[n.strip('`').rstrip('.:') for n in re.split(r'\s*,\s*(?:and\s+)?|\s+and\s+|\s+at\s+\S+', m[1]) if n] for m in said if m]
    return next((names for names in listed_names if key in names), [])


PATH_IN_TEXT = re.compile(rf"""(?<!{IN_WORD}){IN_WORD}*/{IN_WORD}*""")


def own_paths_short(ws, text):
    # the workspace's own path is read first: a space in it would cut it in two
    tops, home = {str(ws), *checkouts(str(ws))}, os.path.expanduser('~')
    tops |= {'~' + top[len(h):] for top in tops for h in (home, os.path.realpath(home)) if top.startswith(h + '/')}
    spelled = '|'.join(re.escape(top).replace('\\ ', r'\\?\ ') for top in tops)
    return re.sub(rf"""(?<![^\s"'`(\[<*:,;@\u201c\u2018])(?:{spelled})/""", './', text, flags=re.I)


def names_own(ws, said, key):
    word = re.split('[#\u2026\u2014\u2019\u201d]', said.lstrip('@\u201c\u2018'))[0].rstrip('.!?')
    path = os.path.join(ws, os.path.expanduser(word))
    there = control_at(ws, path + 'x' * path.endswith('/')) or ''
    if folder_of(key):
        return (folder_of(there) if key.endswith('/') else there.casefold()) == key.casefold()
    return word.casefold().startswith(key.casefold()) or there == key


def read_yes(ws, text, key, also=(), action=()):
    said = verdict(text, key, also, action)
    if said != 'yes' or not is_label(key):
        return said
    own = PATH_IN_TEXT.sub(lambda m: m[0] if names_own(ws, m[0], key) else '_', own_paths_short(ws, text))
    return said if verdict(own, key, also, action) == 'yes' else None


def names_another_file(ws, text, key, action=()):
    if not is_label(key) or verdict(text, key, (), action) != 'yes':
        return False
    return any(names(m[0], key) and not names_own(ws, m[0], key) for m in PATH_IN_TEXT.finditer(own_paths_short(ws, text)))


def queued_message(e):
    a = e.get('attachment') if e.get('type') == 'attachment' else None
    return a if isinstance(a, dict) and a.get('type') == 'queued_command' else None


def message_id(e, queued=None):
    ref = queued and queued.get('source_uuid') or e.get('uuid')
    return ref if isinstance(ref, str) else None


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
        a = queued_message(e)
        midturn = a is not None and a.get('commandMode') == 'prompt'
        origin = a.get('origin') if midturn else e.get('origin') if e.get('type') == 'user' else None
        if not isinstance(origin, dict) or origin.get('kind') != 'human':
            continue
        ref = message_id(e, midturn and a)
        if ref is not None:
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
        for line in common.plain_text(f, 'replace').splitlines():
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


def thread_refusal(rid, key, threads, approvers, line=None):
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
        if not says_yes(str(reply.get('text', '')), ask.get('options') or [], key) and str(reply.get('text', '')).strip().rstrip('.').casefold() != str(line).casefold():
            return (f"reply {rid}, {json.dumps(str(reply.get('text', ''))[:80])}, is not a yes: a reply approves only as a bare "
                    'yes, and a yes with a condition is a new question')
        return None
    return f'there is no reply {rid} in the bridge records'


NOBODY = ('nobody yet. A new workspace gets its approvers and its other control files from setup: `setup.py <workspace> show '
          "<answers>`, the person's typed agreement to that summary, then `setup.py <workspace> build <answers>`. Never ask a "
          'person to edit the file or type a command')


def proof_of(said):
    return {'via': said['via'], **{k: said[k] for k in ('sitting', 'code') if said.get('code')}, **({'msg_sha': sha(str(said['text'])), 'msg_at': said.get('stamp')} if said['via'] == 'typed' else {'ref': said.get('ref')})}


def read_as(said):
    # a line with a code may have been wrapped by the terminal
    return str(said.get('line') or said['text'])


def decide(ws, key, transcript, text='', cfg=None, also=(), since=0, action=(), accept=None, fits=lambda proof, said: None, line=None, windows=None, lasts=None):
    # before message number `since` the names in `also` don't count, and a yes that names the subject itself does
    import window
    cfg = cfg if cfg is not None else approved_config(ws)
    approvers = listed(cfg, 'approvers')
    me = common.identity(ws)
    mine = any(same(me, a) for a in approvers)
    read = [(t, read_yes(ws, t['text'], key, (also if t['turn'] >= since else ()) or ((key,) if t['midturn'] else ()), action))
            for t in said_by_person(transcript)]
    if window.on(cfg):
        read = list(window.screened(read, windows))
    unnamed = [t for t, v in read if t['midturn'] and not t.get('code') and v == 'yes' and verdict(t['text'], key, (), action) != 'yes']
    read = [(t, v) for t, v in read if t not in unnamed]
    said = [{**t, 'yes': v == 'yes', 'who': me or 'the person here', 'via': 'typed'} for t, v in read if v]
    # an untimed typed line cannot be placed against a bridge reply, so it is placed where it fails closed
    said = [t if t['at'] else {**t, 'at': 0 if t['yes'] else float('inf')} for t in said]
    handed = [t for t in said if t['yes']] if not mine else []
    said = [t for t in said if mine or not t['yes']]
    why, rid = None, (CITE.search(text) or [None, None])[1]
    try:
        threads = bridge_events(ws)
        why = thread_refusal(rid, key, threads, approvers, line) if rid else None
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
    said = windows.beside(said, me) if windows and mine else said
    # a time a day ahead is no clock running a little fast
    ended = [t for t in said if t['yes'] and lasts and abs(common.clock() - t['at']) > lasts]
    said = [t for t in said if t not in ended]
    last = latest(said)
    if last and last['yes'] and not why:
        # every yes since the last no still stands, so one used up hides no older one
        why = fits(proof_of(last), read_as(last))
        standing = sorted((t for t in said if t['yes'] and latest([t, *(n for n in said if not n['yes'])]) is t), key=lambda t: -t['at']) if why else ()
        last, why = next(((t, None) for t in standing if not fits(proof_of(t), read_as(t))), (last, why))
    if last and last['yes'] and not why and accept:
        why = accept(read_as(last))
    if last and last['yes'] and not why:
        proof = {k: v for k, v in proof_of(last).items() if k in ('msg_sha', 'msg_at', 'sitting', 'code')}
        return None, last['who'], last['via'], last.get('ref'), proof
    if last and not last['yes'] and not why and all(t['at'] < last['at'] for t in ended):
        why = (f"{shown(last['who'], 60)}'s latest message on {key}, {json.dumps(str(last['text'])[:80])}, is a no; it decides "
               'over any earlier yes')
    if ended and not why:
        why = f'the yes for {key} is not from the last {lasts // 3600} hours, and one for a control file lasts no longer: an approver types a new one'
    if unnamed and not why:
        why = f'a yes typed while the assistant was working counts only when it names {key}'
    if mine and not why and any(names_another_file(ws, t['text'], key, action) for t, v in read if not v):
        why = f'a typed yes here {ANOTHER_FILE.format(key)}: if it was meant for this change, ask for the line "{shortest_yes(key)}"'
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


CEILING_LINE = re.compile(r'(?im)^(?:[^\w\n]|[\d_])*ceilings?\b')
CEILING = re.compile(r'[1-9][0-9]{0,8}')


def ceiling_problems(g, body, titles):
    import merge_grant
    lines, most = CEILING_LINE.findall(body), CEILING.fullmatch(g['ceiling'])
    g['most'] = int(most[0]) if most else 0
    if not lines:
        return []
    out = [] if most and len(lines) == 1 else ['its "Ceiling:" is not one plain line with a whole number above zero and nothing else, such as "Ceiling: 10", the most '
                                               'uses it covers']
    if [merge_grant.ident(t) for t in titles].count(merge_grant.ident(g['title'])) > 1:
        out.append('another entry has the same heading, so their uses cannot be counted apart')
    return out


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
        else:
            g['problems'] += ceiling_problems(g, body, parts[1::2])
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


def granted(ws, gate, kind, sid, cwd, commands, cfg=None, room=lambda g, mine: False):
    # `room` says whether a grant with a ceiling still has uses left for the commands that are `mine`
    if same(gate, MERGE_GATE):
        # only `run.py merge` has the proof such an entry asks for
        return [None for _ in commands]
    holders = ('any', str(kind).casefold(), str(sid).casefold(), common.identity(ws).casefold())
    held = [g for g in standing(ws, cfg) if same(g['gate'], gate) and any(h in holders for h in g['holder'])]

    def covers(g, args):
        return any(in_scope(ws, s, cwd, args) for s in g['scope']) and (
            not g['target'] or any(t.rstrip('/') == g['target'].rstrip('/') for t in args))
    covered = [(g, [covers(g, args) for args in commands]) for g in held]
    return [next((g for g, mine in covered if mine[n] and (not g['most'] or room(g, mine))), None) for n in range(len(commands))]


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


# the kind `said_by_person` looks for as JSON writes it: plain, or with any of its letters escaped
MARKS_A_PERSON = (b'"human"', b'\\u006', b'\\u0075')


def kept_by_state(read):
    # a push or a health check asks about each approve line, and one conversation can hold hundreds of MB
    kept = functools.lru_cache(maxsize=32)(lambda path, *state: read(path))

    def now(path):
        st = os.stat(path)
        return kept(str(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    return now


@kept_by_state
def person_rows(path):
    # decoding a whole conversation takes seconds, so only the rows that can hold such a message are; a \r ends a row too
    with common.open_plain(path) as fh:
        raw = fh.read()
    rows = {}
    for mark in MARKS_A_PERSON:
        at = raw.find(mark)
        while at >= 0:
            start, end = raw.rfind(b'\n', 0, at) + 1, raw.find(b'\n', at)
            end = len(raw) if end < 0 else end
            start, cut = raw.rfind(b'\r', start, at) + 1 or start, raw.find(b'\r', at, end)
            rows[start] = end = end if cut < 0 else cut
            at = raw.find(mark, end)
    return b'\n'.join(raw[start:end] for start, end in sorted(rows.items())).decode('utf-8', 'replace')


@kept_by_state
def said_in(path):
    return said_by_person(person_rows(path))


def sitting_transcripts(ws, sitting, top=None, read=lambda f: common.plain_text(f, 'replace')):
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
                    out.append(read(f))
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
            import binding
            threads, rid = bridge_events(ws), str(e.get('ref'))
            why = thread_refusal(rid, str(e.get('key', '')), threads, approvers, binding.line_for(e.get('gate'), str(e.get('key', ''))))
            return why or next(binding.borrowed(ws, e, str(x.get('text')), when(x)) for es in threads for x in es if x.get('ev') == 'answer' and str(x.get('id')) == rid)
        except (OSError, ValueError):
            return 'its bridge reply cannot be read from the bridge records'
    if e.get('via') != 'typed':
        return f"an approval of a control file is a typed yes or a bridge reply, not {shown(e.get('via'), 20)!r}"
    if e.get('code') or e.get('asker'):
        return 'a yes typed in another window opens no control file'
    digest = str(e.get('msg_sha') or '')
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        return 'the approve line is not tied to a typed message: it carries no hash of one'
    sitting = str(e.get('sitting') or '')
    try:
        texts = sitting_transcripts(ws, sitting, transcripts, said_in)
    except OSError:
        texts = []
    # without `strict` a missing transcript passes: never turn it off to open a gate on a line new to the team's copy
    if not texts:
        return (f'the approve line cannot be tied to a typed message: the transcript of its sitting {ELSEWHERE} (looked in '
                f'{project_dirs(ws, transcripts)[0]})') if strict else None
    for t in (t for said in texts for t in said):
        if t['sitting'] == sitting and sha(t['text']) == digest and e.get('msg_at', None if strict else t['stamp']) == t['stamp'] \
                and read_yes(ws, t['text'], str(e.get('key') or '')) == 'yes':
            import binding
            import window
            return window.problem(ws, e, t['text'], t['at']) or binding.borrowed(ws, e, t['text'], t['at'])
    return 'no message a person typed in that sitting matches the text and time in the approve line, so it is not a typed message'


FOLDERS, MOST_FOLDERS, RULE_SINCE = 'transcripts', 20, 'one-gate-since'


def folders_seen(ws):
    # what the runtime told the hooks of this workspace, never the environment: whoever starts a command can set that
    return [Path(f) for f in (common.read_record(common.proof_dir(ws) / FOLDERS) or '').splitlines() if os.path.isabs(f)]


def keep_folder(ws, transcript):
    since = common.proof_dir(ws) / RULE_SINCE
    if not os.path.lexists(since):
        common.write_record(since, datetime.now(timezone.utc).isoformat(timespec='milliseconds'))
    if not isinstance(transcript, str) or not os.path.isabs(transcript) or not transcript.endswith('.jsonl'):
        return
    folder, held = Path(os.path.realpath(Path(transcript).parent.parent)), folders_seen(ws)
    if folder.name == 'projects' and '\n' not in str(folder) and folder not in held:
        common.write_record(common.proof_dir(ws) / FOLDERS, ''.join(f'{f}\n' for f in [*held, folder][-MOST_FOLDERS:]))


def transcripts_named(ws, sitting):
    # in every project folder: a workspace can move, and a session can begin in another folder
    found, shut, name = [], [], f'{sitting}.jsonl'
    if not re.fullmatch(r'[\w-]{1,100}', sitting):
        return found, shut
    for root in folders_seen(ws):
        try:
            folders = sorted(os.listdir(root))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            shut.append(root)
            continue
        for folder in folders:
            f = root / folder / name
            try:
                kind = os.lstat(f).st_mode
                plain = stat.S_ISREG(kind) and not f.parent.is_symlink() and name in os.listdir(f.parent)
                (found if plain else shut).append(f)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                shut.append(f)
    return found, shut


def lines_with(path, mark):
    # only the lines that hold the mark are parsed: a transcript can be far larger than a check has time for
    with common.open_plain(path) as fh:
        raw = fh.read()
    lines, at = [], raw.find(mark.encode()) if mark else -1
    while at >= 0:
        end = raw.find(b'\n', at)
        end = len(raw) if end < 0 else end
        lines.append(raw[raw.rfind(b'\n', 0, at) + 1:end])
        at = raw.find(mark.encode(), end)
    return b'\n'.join(lines).decode('utf-8', 'replace')


def typed_at(path, stamp):
    return [t for t in said_by_person(lines_with(path, stamp)) if t['stamp'] == stamp]


def of_this_session(ws):
    # the session that would act now: a hook is told of it and a script has it in its environment
    import window
    handed, names = window.CALL.get('transcript_path'), (window.CALL.get('session_id'), common.runtime_session_id())
    found = [f for name in dict.fromkeys(filter(None, names)) for f in transcripts_named(ws, str(name))[0]]
    return found + ([Path(handed)] if isinstance(handed, str) and os.path.isfile(handed) else [])


def later_no(ws, yes, files, key, action, until=float('inf')):
    # read as `decide` reads a call that nothing asked for yet, so a record opens no more and no less than the gate
    heard = [t for f in dict.fromkeys([*files, *of_this_session(ws)]) for t in said_in(f)]
    noes = [{**t, 'at': t['at'] or float('inf'), 'yes': False} for t in heard if read_yes(ws, t['text'], key, (key,) if t['midturn'] else (), action) == 'no']
    last = latest([{**yes, 'yes': True}, *(t for t in noes if t['at'] <= until)])
    return None if last['yes'] else f'a later message typed in that sitting or in this session, {json.dumps(shown(last["text"], 80))}, is a no'


def in_team_copy(ws, e):
    sid, ident = str(e.get('sid') or ''), str(e.get('event_id') or '')
    if not common.valid_sid(sid) or not re.fullmatch(r'\w[\w.-]*', ident):
        return False
    lines = git(ws, 'grep', '-h', '--no-color', '--no-line-number', '--no-column', '--text', '-F', '-e', ident, common.team_ref(ws), '--',
                f':(literal)telemetry/events/{sid}.jsonl')[1].splitlines()
    return any(common.ledger_event(line) == e for line in lines)


OTHER_COMMIT = 'the message it points to does not name, for this act, the commit that the line carries'


def another(f, found):
    # a folder that is not known to hold the conversation is no reason to doubt the one that was found
    try:
        return f.suffix == '.jsonl' and os.path.lexists(f) and not any(os.path.samefile(f, g) for g in found)
    except OSError:
        return True


def names_head(text, e):
    # a merge yes names its commit, while a validation may name none
    if not e.get('head') and not same(str(e.get('gate')), MERGE_GATE):
        return True
    named = commit_named(text, str(e.get('key') or ''), str(e.get('gate') or '-'))
    return bool(named) and str(e.get('head') or '').lower().startswith(named)


def line_problem(ws, e, also=(), action=(), until=float('inf')):
    # the one rule for each reader that opens something on an approve line; the push check and the journal are stricter
    if e.get('via') == e.get('by') == 'grant':
        held = any(same(g['gate'], str(e.get('gate'))) and shown(g['title'], 100) == e.get('ref') for g in standing(ws))
        return None if held else f'no grant that stands now for this gate has the title it names, "{shown(e.get("ref"), 100)}"'
    found, shut = transcripts_named(ws, str(e.get('sitting') or ''))
    if e.get('via') == 'bridge':
        approvers, reply = listed(approved_config(ws), 'approvers'), str(e.get('ref'))
        why = proof_problem(ws, e, approvers)
        try:
            said = [str(x.get('text')) for thread in bridge_events(ws) for x in thread if x.get('ev') == 'answer' and str(x.get('id')) == reply]
            if said:
                return why or (None if names_head(said[0], e) else OTHER_COMMIT)
        except (OSError, ValueError):
            return why
    else:
        why = 'no message a person typed in that sitting matches its text and time and says yes to it'
        asked, unread = transcripts_named(ws, str(e.get('asker') or ''))
        unread = [f for f in unread if not asked or another(f, asked)]
        if unread:
            return f'a later no of the session that asked would not be seen: {shown(unread[0], 300)} can not be read, or is a link'
        for f in found:
            try:
                said = [t for t in typed_at(f, str(e.get('msg_at') or '')) if sha(t['text']) == e.get('msg_sha')
                        and (e.get('code') or read_yes(ws, t['text'], str(e.get('key') or ''), also, action) == 'yes')]
                import binding
                import window
                for t in said:
                    text = window.line_of(e) or t['text']
                    why = (window.problem(ws, e, t['text'], t['at']) or binding.borrowed(ws, e, text, t['at'])) if names_head(text, e) else OTHER_COMMIT
                    why = why or later_no(ws, t, dict.fromkeys([*found, *asked]), str(e.get('key') or ''), action, until)
                    if not why:
                        return None
            except OSError as err:
                shut.append(str(err.filename or f))
    if shut:
        return f'the transcript {shown(shut[0], 300)} is there and can not be read'
    if found:
        return why
    if storage_of(ws) == 'files' or in_team_copy(ws, e):
        try:
            return None if e.get('via') == 'bridge' else later_no(ws, {'at': when({'at': e.get('msg_at') or e.get('ts')})}, asked, str(e.get('key') or ''), action, until)
        except OSError as err:
            return f'what was typed since then in {shown(err.filename or "this session", 300)} can not be read ({err.strerror or err})'
    return ("the transcript of its sitting is not on this machine, in a folder that the runtime named to this workspace's hooks, "
            "and the line is not in the team's shared copy")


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


# the last version whose journal took a file with no proposal, for each one that joined the list later
LAST_WITHOUT = {**dict.fromkeys(('AGENTS.md', 'CLAUDE.md'), [0, 12, 0]),
                **dict.fromkeys(('CLAUDE.local.md', '.claude/CLAUDE.md', *COMMON_IN_CODE), [0, 18, 1])}


def unapproved_control_writes(ws, events):
    approvers = listed(approved_config(ws), 'approvers')
    said = {(e.get('proposal'), e.get('text_sha')) for e in events if e.get('ev') == 'approve' and by_approver(e, approvers)
            and proof_problem(ws, e, approvers, strict=False) is None}
    started = [(e.get('sid'), [int(n) for n in re.findall(r'\d+', str(e.get('core_version') or ''))]) for e in events if e.get('ev') == 'start']
    before = {(sid, label) for sid, version in started for label, last in LAST_WITHOUT.items() if [] < version <= last}
    return [f"{shown(e.get('path'), 120)} was written at {shown(e.get('ts'), 30)} with no approved proposal behind it, or one whose "
            'approve line is not tied to a typed message. It is a control file: a person reads the change and either restores '
            'the file or approves a proposal for it'
            for e in events if e.get('ev') in ('write', 'remove') and is_control(str(e.get('path', '')))
            and (e.get('approval'), e.get('approval_sha')) not in said
            and not {(e.get('sid'), label) for label in (control_label(e.get('path')), folder_of(control_label(e.get('path'))))} & before]


ANOTHER_FILE = "names {0} by a path that is not this workspace's own {0}, so it opens nothing"


def shortest_yes(*keys):
    # shown on a line of its own: an explanation beside it that holds a refusal or condition word reads as a no
    return f"Approved {' and '.join(filter(None, (', '.join(keys[:-1]), keys[-1])))}"


# more names than this are not read before they are agreed to, and each is checked against the whole line
MOST_IN_A_LINE, LONGEST_LINE = 10, 2000

LINK_ITSELF = '. For a command that changes the link itself, take the line from the refusal of that command'


def one_line(ws, labels):
    labels = list(dict.fromkeys(labels))
    if not 0 < len(labels) <= MOST_IN_A_LINE or len(shortest_yes(*labels)) > LONGEST_LINE or storage_of(ws) == 'files' \
            or any(skill_problem(k) or folder_problem(ws, k) for k in labels):
        return None
    line = shortest_yes(*labels)
    return line if all(read_yes(ws, line, k) == 'yes' for k in labels) else None


def label_asked(ws, name):
    import hooks
    path = os.path.normpath(own_paths_short(ws, name))
    path = f'.claude/{path}' if path.startswith('skills/') else next((f for f in CONTROL_FILES if control_label(f).casefold() == path.casefold()), path)
    if any(len(os.fsencode(part)) > 255 for part in path.split('/')):
        raise OSError(errno.ENAMETOOLONG, 'File name too long')
    with contextlib.suppress(FileNotFoundError, NotADirectoryError):
        os.lstat(Path(ws) / path)
    # as the gate resolves a write, so that the line names the file the gate asks for
    real = hooks.within(Path(ws) / path, ws)
    label, asked = control_label(path), real and control_label(real.as_posix())
    if label and real is None:
        return label, f'{name} leads out of the workspace, to {os.path.realpath(Path(ws) / path)}, so it gets no line here{LINK_ITSELF}'
    if asked != label:
        return label, f'{name} is a link to {real}' + (f': name {asked}' if asked else ', which is no control file: leave it out of "files"') + LINK_ITSELF
    if path in CONTROL_DIRS or label and folder_of(label) and name.endswith('/'):
        label = f'{label or path}/'
    if not label:
        return label, f'{shown(name, 80)} is no control file of this workspace, so no yes to it is needed: leave it out of "files", or write its path from the top of the workspace'
    return label, skill_problem(label) or storage_of(ws) != 'files' and folder_problem(ws, label)


def ask_line(ws, files):
    # what to print for the ask, or why these files get no line
    labels = []
    for name in dict.fromkeys(map(str, files)):
        try:
            label, why = label_asked(ws, name)
        except (OSError, ValueError) as e:
            why = f'{shown(name, 80)} cannot be looked up on this disk ({getattr(e, "strerror", None) or type(e).__name__})'
        if why:
            return None, shown(why, 600)
        labels += [label] * (label not in labels)
        if len(labels) > MOST_IN_A_LINE:
            return None, '"files" lists more files than one line names: name at most ten, and ask for the rest once these are changed'
    if not labels:
        return None, None
    if storage_of(ws) == 'files':
        return (f'On a shared folder {shown(", ".join(labels), 300)} changes only through `event.py journal --approval proposals/<file>.md`: ask for '
                'a yes that names that proposal'), None
    line = one_line(ws, labels)
    if line:
        return f'End the ask with this line for the approver to type, alone, with no ! in front and no quotes:\n{line}', None
    alone = ' and '.join(k for k in labels if not (one_line(ws, ['workspace.yaml', k]) and one_line(ws, [k, 'workspace.yaml'])))
    return None, f'these files do not share a line: ask for {alone} alone, since such a name reads as a refusal of the others' if alone else 'these names are too long for one line: name fewer files'


TRY_IT = 'Once it is typed, try the action: its approve line is written at that first try, not before.'


def check(key, text):
    key = control_label(os.path.normpath(key)) or key
    if skill_problem(key):
        return 1, f'no: {skill_problem(key)}'
    if is_label(key) and storage_of(os.getcwd()) == 'files':
        return 1, (f'no: on a shared folder {key} changes only through `event.py journal --approval proposals/<file>.md`, '
                   'after an approver said yes to that proposal by name')
    if folder_problem(os.getcwd(), key):
        return 1, f'no: {folder_problem(os.getcwd(), key)}'
    said = read_yes(os.getcwd(), text, key)
    tail = f'. The shortest yes: "{shortest_yes(key)}", typed on its own line with nothing after it.'
    if said == 'yes':
        return 0, f'yes: the gate reads this as agreeing to {key}. {TRY_IT}'
    if said == 'no':
        return 1, (f'no: the gate reads this as a refusal or a condition on {key}, because a sentence naming it, or the one '
                   f'after it on its line, holds a refusal or condition word{tail}')
    if names_another_file(os.getcwd(), text, key):
        return 1, f'none: this text {ANOTHER_FILE.format(key)}{tail}'
    if names(text.translate(LEVEL), key.translate(LEVEL)):
        return 1, f'none: this text names {key}, but no sentence of its own opens with a yes to it, so it opens nothing{tail}'
    return 1, f'none: nothing in this text names {key}, so it opens nothing{tail}'


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 4 or sys.argv[1] != 'check':
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    code, said = check(sys.argv[2], sys.argv[3])
    print(said)
    sys.exit(code)
