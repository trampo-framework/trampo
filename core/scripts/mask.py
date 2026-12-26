# allows by shape: what no rule can tell is masked
import bisect
import re
from array import array
from pathlib import Path

import common
from doctor import PERSONAL_PATTERNS, SECRET_PATTERNS, TIMESTAMP

PERSONAL = dict(PERSONAL_PATTERNS)
NOT_KEYS = ('UTF', 'SHA', 'ISO', 'MD', 'TLS', 'SSL', 'RFC', 'PEP', 'AES', 'RSA')
SCP_REMOTE = re.compile(r'[\w.+-]+@[\w.-]+:[\w./~-]+')
URL = re.compile(r'\b[A-Za-z][A-Za-z0-9+.-]*://[^\s\'"`<>)\]]+')
ABS_PATH = re.compile(r'(?<![\w<>.:/-])(?:~|[A-Za-z]:\\|/)(?=[^\s\'"`<>])[^\s\'"`<>(),;]*')
KEY = re.compile(r'\b([A-Z][A-Z0-9]{1,9})-\d+\b')
TOKEN = re.compile(r'(?<![\w+=.-])(?=[\w+=.-]*\d)(?=[\w+=.-]*[A-Za-z])[\w+=-](?:[\w+=.-]{22,}[\w+=-])(?![\w+=-])')
JWT = re.compile(r'\beyJ[\w-]+\.[\w-]+(?:\.[\w-]+)?')
PHONE = re.compile(r'(%s)|(%s)' % (TIMESTAMP.pattern, PERSONAL['a phone number'].pattern))
NAME_PART = 3
SECRET_WORDS = r'(?:pass(?:word|wd)|secret|token|api[_-]?key|private[_-]?key|credential)'
LABELLED = re.compile(r'''(?i)(?<![\w-])[\w-]*%s[\w-]*["']?\s*[:=][^\n]*''' % SECRET_WORDS)
AUTHORIZATION = re.compile(r'''(?i)\b(?:authorization|(?:set-)?cookie)["']?\s*[:=][^\n]*|\bBearer\s+[\w.+/=~-]+''')
KEY_FIRST, KEY_LAST = (r'-{4,5} ?%s [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)? ?-{4,5}' % edge for edge in ('BEGIN', 'END'))
PRIVATE_KEY = re.compile(rf'(?s){KEY_FIRST}.*?(?:{KEY_LAST}|\Z)')
KEY_EDGE = re.compile(rf'{KEY_FIRST}|({KEY_LAST})')
KEY_LINE = re.compile(r'(?<![\w+/=.~-])(?!/)(?=[a-z0-9+/]*[A-Z])(?=[A-Z0-9+/]*[a-z])(?=[A-Za-z+/]*\d)[A-Za-z0-9+/]{40,}={0,2}(?![\w+/=-]|\.\w)')
SAYS_SECRET = re.compile(r'(?i)%s|pass(?:phrase|code)|(?<=[_.-])pass(?![\w-])|(?:(?<=[_.-])|(?-i:(?!PWD)))pwd|(?:api|private|access|signing|encryption)[_ -]?key'
                         % SECRET_WORDS)
# a lookahead and its own group again: the word is read once, so a long one costs no more than its length
WORD = r'(?=([\w.-]+))\%d'
LABEL = re.compile(r'''(?i)(?<![\w.-])(?=([\w.-]*(?:api|private|access|signing|encryption) key[\w.-]*|[\w.-]+))\1["']?\s*[:=][ \t]*''')
LINE_START = re.compile(r'((?:[ \t]*\d+[:\t-])?)([ \t\r+-]*)')
BULLET = re.compile(r'([ \t]*)[+-] ')
FIRST_ON_LINE = re.compile(r'''(?:export[ \t]+)?["']?''')
TAGS = re.compile(r'(?:[!&]\S*(?:\s+|$))*')
GOES_ON = re.compile(r'''(?:[|>][\w+-]*\s*)?(?:#.*)?$|[\[{]|"(?:[^"\\]|\\.)*\\?$|'[^']*$''')
ONE_WORD = re.compile(r'''(?![\w."'-]+:$|[\])}]+[,;]?$|[`<#])\S+''')
NAMED = re.compile(r'''(?i)\b(?:name|key|type)["']?\s*[:=]\s*["']?''' + WORD % 1)
ITS_VALUE = re.compile(r'''(?i)(?:["']?[,\s]*["']?|["'][^<>\n]{0,200}\b)value["']?\s*[:=][ \t]*|["'][^<>\n]{0,200}>\s*(?=[^\s<])''')
NAME_ELEMENT = re.compile(rf'>(?=\s*{WORD % 1}\s*</[\w:.-]+>\s*<[\w:.-]+>([^<]+))')
TAG = re.compile(rf'<(?=(/?[\w:.-]+))\1(\s[^<>]*)?>')
UNCLOSED = re.compile(r'''(?:["'](?=\w)|[^\s<>,;:.)\]}|/@`"'])[^<\n]*''')
REST_OF_TEXT = re.compile(r'[^<\n]*')
OPTION = re.compile(r'''(?i)(?<!\S)(?=(--?[\w-]+))\1[ \t]+(?!-|<\w+>(?!\w)|(?:flags?|options?|switch|arguments?|parameters?|settings?|values?|is|was|has|does|'''
                    r'''and|or|to|in|on|for|with|not|no|now|still|never|can|must|should|needs|takes)[.,;:!?)]*(?!\S))((?:"(?:[^"\\\n]|\\.)*"?|'[^'\n]*'?|\\.?|[^\s"'\\])+)''')
REMOTE_FORM = re.compile(r'^(?:[A-Za-z][A-Za-z0-9+.-]*://)?(?:[^@/\s]+@)?([^:/\s]+)(?::\d+)?[:/](.+)$')


def names(ws):
    cfg = common.config(ws)
    found = [(str(ws), '<path>'), (str(Path(ws).resolve()), '<path>'), (str(Path.home()), '<path>')]
    repos = common.listed(cfg, 'repositories')
    ok, remotes = common.git(ws, 'config', '--get-regexp', r'^remote\..*\.url$')
    repos += [line.split(None, 1)[1] for line in remotes.splitlines() if ok and ' ' in line]
    for r in repos:
        found.append((r, '<repo>'))
        remote = REMOTE_FORM.match(r) if '@' in r or '://' in r else None
        if remote:
            found.append((remote.group(1), '<repo>'))
            found += [(seg, '<repo>') for seg in remote.group(2).strip('/').split('/')[:-1]]
        found.append((common.repository_name(r), '<repo>'))
    people = common.listed(cfg, 'approvers') + [common.identity(ws)]
    for p in people:
        found.append((p, '<person>'))
        found += [(w, '<person>') for w in re.findall(r'\w+', p) if len(w) >= NAME_PART]
    found.append((str(cfg.get('team') or ''), '<team>'))
    found.append((Path(ws).name, '<path>'))
    return sorted({(lit, ph) for lit, ph in found if len(lit.strip()) >= NAME_PART and lit != '/'}, key=lambda x: -len(x[0]))


class Traced:
    # at and to say which part of the original each character of the text stands for
    def __init__(self, text):
        self.text, self.at, self.to = text, array('I', range(len(text))), array('I', range(1, len(text) + 1))

    def sub(self, rx, said):
        text, at, to, last = [], array('I'), array('I'), 0
        for m in rx.finditer(self.text):
            new = said(m) if callable(said) else said
            start, end = m.span()
            if new == m[0] or start == end:
                continue
            text += [self.text[last:start], new]
            at += self.at[last:start] + self.at[start:start + 1] * len(new)
            to += self.to[last:start] + self.to[end - 1:end] * len(new)
            last = end
        if last:
            self.text, self.at, self.to = ''.join(text) + self.text[last:], at + self.at[last:], to + self.to[last:]

    def hide(self, spans):
        out, last = [], 0
        for start, end in spans:
            first, after = bisect.bisect_right(self.to, start), bisect.bisect_left(self.at, end)
            while first > last and self.to[first - 1] == start and self.at[first - 1] < start - 1:
                first -= 1
            if first >= last:
                out += [self.text[last:first], '<secret>']
            last = after
        return ''.join(out) + self.text[last:]


def is_mark(text, start, end):
    # a report or a title can be cut inside a mark and masked again
    return end - start <= 8 and (text[start:end] == '<secret>' or end == len(text) and '<secret>'.startswith(text[start:end]))


def joined(spans, text):
    out = []
    for start, end in sorted(s for s in spans if s[0] < s[1] and not is_mark(text, *s)):
        if out and start <= out[-1][1]:
            out[-1][1] = max(end, out[-1][1])
        else:
            out.append([start, end])
    return out


def beside_a_name(text):
    for m in NAMED.finditer(text):
        value = SAYS_SECRET.search(m[1]) and ITS_VALUE.match(text, m.end())
        if value:
            yield value.end(), value[0].rstrip().endswith('>')


def in_elements(text):
    opened, unclosed = {}, {}
    for m in TAG.finditer(text):
        name = m[1].lstrip('/')
        if not SAYS_SECRET.search(name):
            continue
        if m[1][0] == '/':
            if opened.get(name):
                start = opened[name].pop()
                unclosed.pop(start)
                yield start, m.start()
            continue
        if m[2] and '=' in m[2]:
            yield m.start(2) + 1, m.end(2)
        if not m[0].endswith('/>'):
            opened.setdefault(name, []).append(m.end())
            # with no closing tag, <secret> is the mark this module leaves
            unclosed[m.end()] = m[0] != '<secret>'
    for start, cuts in unclosed.items():
        cut = cuts and UNCLOSED.match(text, start)
        if cut:
            yield cut.span()


def after_labels(text, values):
    starts = [0, *(m.end() for m in re.finditer('\n', text))]
    ends = [*(s - 1 for s in starts[1:]), len(text)]
    found, quoted_to = {}, 0
    for at, value in sorted([(m.start(), m.end()) for m in LABEL.finditer(text) if SAYS_SECRET.search(m[1])] + [(v, v) for v in values]):
        quote = text[value:value + 3]
        if value >= quoted_to and quote in ('"""', "'''"):
            close = text.find(quote, value + 3)
            quoted_to = len(text) if close < 0 else close + 3
            yield value, max(quoted_to, ends[bisect.bisect_right(starts, quoted_to) - 1])
        line = bisect.bisect_right(starts, value) - 1
        found[line] = (found.get(line, (at, value))[0], found.get(line, (at, value))[1], value)
    covered = 0
    for line, (at, first, value) in found.items():
        yield first, ends[line]
        if line < covered:
            continue
        lead = LINE_START.match(text, starts[line], ends[line])
        said = text[value:ends[line]].strip()
        whole = FIRST_ON_LINE.match(text, lead.end())
        if whole.end() < at and not GOES_ON.match(said[TAGS.match(said).end():]):
            continue
        end = below(text, starts, ends, line, lead)
        after = line + 1
        if end == line and not said and after < len(starts) and ONE_WORD.fullmatch(text[starts[after]:ends[after]].strip()):
            end = after
        covered = end + 1
        if end > line:
            yield first, ends[end]


def below(text, starts, ends, line, label):
    end = line
    for n in range(line + 1, len(starts)):
        lead = LINE_START.match(text, starts[n], ends[n])
        if lead.end() == ends[n]:
            continue
        # after an empty line, a list at the label's own depth is a list in prose
        in_prose = end == line < n - 1 and BULLET.fullmatch(lead[2])
        if len(in_prose[1] if in_prose else lead[2]) <= len(label[2]):
            break
        end = n
    return end


def new_spans(text):
    edge = KEY_EDGE.search(text)
    if edge and edge[1]:
        yield 0, edge.end()
    for rx in (PRIVATE_KEY, KEY_LINE):
        yield from (m.span() for m in rx.finditer(text))
    values, seen = list(beside_a_name(text)), 0
    for start, element in values:
        if element and start >= seen:
            seen = REST_OF_TEXT.match(text, start).end()
            yield start, seen
    yield from after_labels(text, [start for start, element in values if not element])
    yield from in_elements(text)
    yield from (m.span(2) for m in NAME_ELEMENT.finditer(text) if SAYS_SECRET.search(m[1]))
    yield from (m.span(2) for m in OPTION.finditer(text) if SAYS_SECRET.search(m[1]))


def by_shape(text, ws=None):
    text = Traced(text)
    for rx in (AUTHORIZATION, LABELLED, *(rx for _, rx in SECRET_PATTERNS)):
        text.sub(rx, '<secret>')
    own = names(ws) if ws is not None else []
    paths = [(l, p) for l, p in own if p == '<path>' and l.startswith(('/', '~')) or re.match(r'[A-Za-z]:\\', l)]
    for lit, ph in paths:
        text.sub(re.compile(re.escape(lit) + r'[^\s\'"`<>(),;]*'), ph)
    text.sub(SCP_REMOTE, '<repo>')
    text.sub(URL, lambda m: '<repo>' if m.group(0).endswith('.git') else '<url>')
    text.sub(PERSONAL['an email address'], '<email>')
    for lit, ph in (o for o in own if o[1] == '<repo>' and o[0] not in dict(paths)):
        text.sub(re.compile(re.escape(lit)), ph)
    text.sub(ABS_PATH, '<path>')
    for lit, ph in (o for o in own if o[1] not in ('<repo>',) and o not in paths):
        text.sub(re.compile(r'(?<![\w<])' + re.escape(lit) + r'(?![\w>])', re.I), ph)
    text.sub(KEY, lambda m: m.group(0) if m.group(1) in NOT_KEYS else '<key>')
    text.sub(PHONE, lambda m: m.group(1) or '<phone>')
    text.sub(PERSONAL['a street address'], '<address>')
    text.sub(JWT, '<secret>')
    text.sub(TOKEN, '<secret>')
    return text


def mask(text, ws=None):
    text = str(text)
    # both read the original text, so what one finds never depends on what the other took out
    return by_shape(text, ws).hide(joined(new_spans(text), text))


if __name__ == '__main__':
    import sys
    sys.stdout.write(mask(sys.stdin.read(), common.find_workspace(Path.cwd())))
