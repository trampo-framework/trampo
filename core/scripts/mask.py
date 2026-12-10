"""Take what names a team out of text that is about to leave the machine.

  mask(text, ws=None) -> text

Allow by shape: a version, a date, a count and a path inside the workspace stay; a name, an address, a key, a secret and
any absolute path go, and what a rule cannot tell is masked. With a workspace it also masks that team's own names: the
workspace path, the home folder, its repositories and remotes, its approvers, the person at the keyboard and the team.
"""
import re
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
REMOTE_FORM = re.compile(r'^(?:[A-Za-z][A-Za-z0-9+.-]*://)?(?:[^@/\s]+@)?([^:/\s]+)(?::\d+)?[:/](.+)$')


def names(ws):
    """[(literal, placeholder)] for what only this workspace knows, longest first."""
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
        leaf = re.split(r'[/\\:]', r.rstrip('/\\'))[-1].removesuffix('.git')
        found.append((leaf, '<repo>'))
    people = common.listed(cfg, 'approvers') + [common.identity(ws)]
    for p in people:
        found.append((p, '<person>'))
        found += [(w, '<person>') for w in re.findall(r'\w+', p) if len(w) >= NAME_PART]
    found.append((str(cfg.get('team') or ''), '<team>'))
    found.append((Path(ws).name, '<path>'))
    return sorted({(lit, ph) for lit, ph in found if len(lit.strip()) >= NAME_PART and lit != '/'}, key=lambda x: -len(x[0]))


def mask(text, ws=None):
    text = str(text)
    for rx in (AUTHORIZATION, LABELLED, *(rx for _, rx in SECRET_PATTERNS)):
        text = rx.sub('<secret>', text)
    own = names(ws) if ws is not None else []
    paths = [(l, p) for l, p in own if p == '<path>' and l.startswith(('/', '~')) or re.match(r'[A-Za-z]:\\', l)]
    for lit, ph in paths:
        text = re.sub(re.escape(lit) + r'[^\s\'"`<>(),;]*', ph, text)
    text = SCP_REMOTE.sub('<repo>', text)
    text = URL.sub(lambda m: '<repo>' if m.group(0).endswith('.git') else '<url>', text)
    text = PERSONAL['an email address'].sub('<email>', text)
    for lit, ph in (o for o in own if o[1] == '<repo>' and o[0] not in dict(paths)):
        text = text.replace(lit, ph)
    text = ABS_PATH.sub('<path>', text)
    for lit, ph in (o for o in own if o[1] not in ('<repo>',) and o not in paths):
        text = re.sub(r'(?<![\w<])' + re.escape(lit) + r'(?![\w>])', ph, text, flags=re.I)
    text = KEY.sub(lambda m: m.group(0) if m.group(1) in NOT_KEYS else '<key>', text)
    text = PHONE.sub(lambda m: m.group(1) or '<phone>', text)
    text = PERSONAL['a street address'].sub('<address>', text)
    return TOKEN.sub('<secret>', JWT.sub('<secret>', text))


if __name__ == '__main__':
    import sys
    sys.stdout.write(mask(sys.stdin.read(), common.find_workspace(Path.cwd())))
