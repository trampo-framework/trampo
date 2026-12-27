#!/usr/bin/env python3
import re
from pathlib import Path

FORMS = 'test <path>, runbook <runbook>#<section>, review-check <id or heading>, alert <runbook>#<section>, or none: <reason of three words or more>'
WATCH = 'production watch'
KEYS = ('run', 'query', 'threshold', 'action', 'security', 'timeout')
HEADING = re.compile(r'^(#{1,6})[ \t]+(.+?)[ \t#]*$', re.M)
PLACEHOLDER = re.compile(r'<[^<>\n]*>')
RECORDS = ('incidents', 'sessions')
SAFE = re.compile(r'[\w][\w.-]{0,79}')
FENCE = re.compile(r'(?ms)^[ \t]*(```+|~~~+).*?(?:^[ \t]*\1[`~]*[ \t]*$|\Z)')
COMMENT = re.compile(r'(?s)<!--.*?-->')
CONTROL = re.compile(r'[\x00-\x1f\x7f]')
BULLET = r'(?:[-*+][ \t]+)?'
DECOR = r'[*_`]*'
TEST_WORD = re.compile(r'(?:^|[^a-z0-9])(?:test|tests|spec|specs)(?:[^a-z0-9]|$)')
STANDARD_ID = re.compile(r'std-\d+', re.I)
TEST_DIRS = ('test', 'tests', 'spec', 'specs', '__tests__')
STANDARDS = 'memory/review/standards.md'
NOT_INCIDENTS = ('planned-maintenance', 'migration')


def runbook_file(ws, name):
    name = str(name).strip()
    if name.endswith('.md') and name.startswith('runbooks/') and '..' not in name.split('/'):
        found = [Path(ws) / name]
    elif SAFE.fullmatch(name):
        found = [Path(ws) / 'runbooks' / kind / f'{name}.md' for kind in ('systems', 'flows')]
    else:
        return None
    return next((f for f in found if f.is_file() and not linked(ws, f)), None)


def linked(ws, f):
    # what a link points at is not what a person reviewed
    ws, p = Path(ws), Path(f)
    while p != ws and p != p.parent:
        if p.is_symlink():
            return True
        p = p.parent
    return False


def slug(title):
    return re.sub(r'[^a-z0-9]+', '-', str(title).casefold()).strip('-')


def section(text, title):
    heads = list(HEADING.finditer(text))
    for i, h in enumerate(heads):
        if h.group(2).strip().casefold() == str(title).strip().casefold():
            end = next((n.start() for n in heads[i + 1:] if len(n.group(1)) <= len(h.group(1))), len(text))
            return text[h.end():end]
    return None


def comments(text):
    # with no end after it, each opening mark would cost a read of the whole rest
    return COMMENT.finditer(text, 0, text.rfind('-->') + 3)


def without(text, spans):
    out, at = [], 0
    for start, end in spans:
        out.append(text[at:start])
        at = end
    return ''.join(out) + text[at:]


def uncommented(text):
    return without(text, (m.span() for m in comments(text)))


def plain(text):
    # an entry hidden from the page, or shown only as an example, is never a live check
    return FENCE.sub('', uncommented(text))


def fields(body):
    # core/adapters/monitoring-local keeps its own copy of this reader, as an adapter is one file
    out = {}
    for m in re.finditer(rf'(?mi)^[ \t]*{BULLET}{DECOR}({"|".join(KEYS)}){DECOR}[ \t]*:{DECOR}[ \t]*(.*)$', body):
        key, value = m.group(1).lower(), m.group(2).strip()
        # a later `security: no` must not hide an earlier flag
        out[key] = out[key] + '\n' + value if key == 'security' and key in out else value
    return out


def secure(entry):
    # the flag fails closed
    value = (entry or {}).get('security')
    return value is not None and any(v.strip().strip('"\'').strip().casefold() not in ('no', 'false') for v in value.split('\n'))


def entries(text):
    found, seen = {}, set()
    for title, entry in watch_parts(text):
        if not keys(title) & seen:
            found[title] = entry
        seen |= keys(title)
    return found


def keys(title):
    return {k for k in (str(title).strip().casefold(), slug(title)) if k}


def watch_parts(text):
    parts = re.split(r'(?m)^###[ \t]+(.+?)[ \t#]*$', section(plain(text), WATCH) or '')
    return [(parts[i].strip(), fields(parts[i + 1])) for i in range(1, len(parts) - 1, 2)]


def duplicates(text):
    seen, dup = set(), set()
    for title, _ in watch_parts(text):
        if keys(title) & seen:
            dup.add(title.strip().casefold())
        seen |= keys(title)
    return sorted(dup)


def watch_entry(ws, system, *names):
    # the order of `names` is their priority: an id beats the title the monitor gave it
    f = runbook_file(ws, system)
    if not f:
        return None, None, None
    found = entries(f.read_text(encoding='utf-8', errors='replace'))
    for name in (str(n).casefold() for n in names if n):
        for title, entry in found.items():
            if name in (title.casefold(), slug(title)):
                return entry, f, title
    return None, f, None


def candidates(ws, system, *names):
    # for a decision that must fail closed: no entry that could be the one is passed over
    f = runbook_file(ws, system)
    wanted = set().union(*(keys(str(n)) for n in names if n))
    parts = watch_parts(f.read_text(encoding='utf-8', errors='replace')) if f else []
    return [entry for title, entry in parts if wanted & keys(title)]


def problem(ws, value):
    value = str(value or '').strip()
    if CONTROL.search(value):
        return 'a check is one line of plain text: it holds a control character, so it names no check'
    if not value or PLACEHOLDER.search(value):
        return f'name the check that would catch this next time, as `check:` with one of {FORMS}'
    if value.startswith('none:'):
        return None if len(value[5:].split()) >= 3 else 'none: needs its reason in at least three words: say why no check can hold it'
    m = re.fullmatch(r'(test|runbook|review-check|alert)[ \t]+(\S.*)', value)
    if not m:
        return f'"{value[:60]}" is not a check: write one of {FORMS}'
    kind, ref = m.groups()
    if kind == 'review-check':
        return review_problem(ws, ref)
    if kind == 'test':
        try:
            path = Path(ws) / ref.strip()
            root = Path(ws).resolve()
            real = path.resolve()
            ok = '..' not in ref.split('/') and not ref.startswith('/') and path.is_file() and root in real.parents \
                and real.relative_to(root).parts[0].casefold() not in RECORDS and reads_as_test(real.relative_to(root))
        except (OSError, ValueError):
            ok = False
        return None if ok else f'test {ref[:80]} is not a test file in the workspace (it sits under a test, tests, spec, specs or __tests__ folder or is named for one, and a record under incidents/ or sessions/ is no test): write its path, or write the test first'
    name, _, title = ref.partition('#')
    f = runbook_file(ws, name)
    if not f:
        return f'{kind} {ref[:80]}: there is no runbook {name.strip()[:60]!r} under runbooks/systems or runbooks/flows'
    wanted = keys(title)
    entry = next((e for t, e in watch_parts(f.read_text(encoding='utf-8', errors='replace')) if wanted & keys(t)), None)
    if entry is None:
        return f'{kind} {ref[:80]}: the runbook has no section {title.strip()[:60]!r} among the entries of its Production watch'
    if kind == 'runbook' and not entry.get('run'):
        return f'runbook {ref[:80]}: that entry has no `run:` line, so it is not a check that runs'
    if kind == 'alert':
        lacks = [k for k in ('query', 'threshold', 'action') if not entry.get(k) or PLACEHOLDER.search(entry[k])]
        if lacks:
            return f'alert {ref[:80]}: its section lacks {", ".join(lacks)}: an alert is drafted in the runbook with its query, threshold and action'
    return None


def reads_as_test(rel):
    parts = [p.casefold() for p in Path(rel).parts]
    return any(p in TEST_DIRS for p in parts[:-1]) or bool(TEST_WORD.search(parts[-1]))


def review_problem(ws, ref):
    f = Path(ws) / STANDARDS
    if not f.is_file() or linked(ws, f):
        return f'review-check cannot be used: no review checks are kept in this workspace ({STANDARDS})'
    wanted = ' '.join(ref.split()).casefold()
    for h in HEADING.finditer(f.read_text(encoding='utf-8', errors='replace')):
        head = re.sub(r'\s*\([^()]*\)$', '', ' '.join(h.group(2).split()))
        ident, _, title = head.partition(' ')
        if len(h.group(1)) > 1 and STANDARD_ID.fullmatch(ident) and wanted in (ident.casefold(), title.casefold(), head.casefold()):
            return None
    return f'review-check {ref.strip()[:80]}: there is no standard by that id or heading (std-<n>) in {STANDARDS}'


CHECK_LINE = re.compile(r'(?mi)^check:[ \t]*(.*)$')


def record_problem(ws, text, what):
    m = CHECK_LINE.search(text)
    why = problem(ws, m.group(1) if m else '')
    return f'{what} closes only when it names its check: {why}' if why else None


def front(f):
    if f.is_symlink():
        return ''
    m = re.match(r'---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)', f.read_text(encoding='utf-8', errors='replace'), re.S)
    return m.group(1) if m else ''


def incident_head(ws, subject):
    f = Path(ws) / 'incidents' / str(subject) / 'README.md'
    if '/' in str(subject) or str(subject) in ('', '.', '..') or not f.is_file():
        return None
    head = front(f)
    kind = re.search(r'(?m)^kind:[ \t]*["\']?([^\s"\']+)', head)
    return None if kind and kind.group(1).casefold() in NOT_INCIDENTS else head


def ledger_folders(ws, sid):
    top = Path(ws) / 'incidents'
    if not sid or not top.is_dir():
        return []
    found = []
    for d in sorted(x for x in top.iterdir() if x.is_dir() and not x.is_symlink() and (x / 'README.md').is_file()):
        m = re.search(r'(?m)^ledger:[ \t]*["\']?([^\s"\']+)', front(d / 'README.md'))
        if m and m.group(1) == str(sid):
            found.append(d.name)
    return found


def incident_problem(ws, subject, sid=None):
    if str(subject) in ('', '.', '..') or '/' in str(subject):
        return f'incident {str(subject)[:60]!r} closes only when it names its check: its subject cannot name an incident folder, so no check can be read'
    for name in dict.fromkeys([str(subject), *ledger_folders(ws, sid)]):
        head = incident_head(ws, name)
        why = None if head is None else record_problem(ws, head, f'incident {name[:60]}')
        if why:
            return why
    return None


def closed_problem(ws, subject):
    head = incident_head(ws, subject)
    if head is None or not re.search(r'(?mi)^status:[ \t]*["\']?closed\b', head):
        return None
    return record_problem(ws, head, f'incident {str(subject)[:60]}')
