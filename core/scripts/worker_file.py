#!/usr/bin/env python3
"""Whether a search may print a worker's settings file; what this does not know counts as secret."""
import functools
import json
import os
import re

import common
import mask

PLACE = re.compile(r'(/.*)/sessions/[^/]+/workers/([^/]+)\.settings\.json')
CAP = 256 * 1024
ENV = re.compile(r'TRAMPO_PORTS=\d{1,5}-\d{1,5}|XDG_CACHE_HOME=/.*/trampo-cache|PIP_CACHE_DIR=/.*/trampo-cache/pip|GIT_CONFIG_COUNT=\d{1,3}|'
                 r'GIT_CONFIG_KEY_\d{1,3}=rebase\.backend|GIT_CONFIG_VALUE_\d{1,3}=apply', re.ASCII)
BOX, ANY = '.sandbox', re.compile(r'.*')
LISTS = [f'{BOX}.filesystem.{k}[]' for k in ('allowWrite', 'denyWrite', 'denyRead', 'allowRead')] + \
    [f'{BOX}.network.{k}[]' for k in ('allowedDomains', 'deniedDomains', 'allowUnixSockets')]
SWITCHES = {f'{BOX}.{k}' for k in ('enabled', 'autoAllowBashIfSandboxed', 'allowUnsandboxedCommands', 'enableWeakerNetworkIsolation',
                                   'failIfUnavailable', 'network.strictAllowlist', 'network.allowLocalBinding')}
TEXTS = {**dict.fromkeys([*LISTS, '.permissions.deny[]', '.claudeMdExcludes[]', f'{BOX}.credentials.files[].path'], ANY),
         f'{BOX}.credentials.envVars[].name': re.compile(r'[A-Za-z_]\w*', re.ASCII), '.worktree.bgIsolation': re.compile('none'),
         **dict.fromkeys([f'{BOX}.credentials.{k}[].mode' for k in ('envVars', 'files')], re.compile('deny')), '.crossSessionInbound': re.compile('accept')}
HOLDERS = {key[:m.start()] for key in (*TEXTS, *SWITCHES) for m in re.finditer(r'\.|\[', key)}
TEXT_MAX = 1000
NAMED = re.compile(rf'''(?i)(?:{mask.SECRET_WORDS}|(?:access|signing)[_-]?key|passphrase)[\w-]*["']?[\s:=]+[^\s:=]''')
FLAG = re.compile(r'(?i)(?<!\S)--?[\w-]*(?:pass|pwd|auth|key|cred)[\w-]*[\s=]+\S')
LOGIN = re.compile(r'(?<!\S)(?:-u|--(?:proxy-)?user)[\s=]*[^\s:]+:\S|[^\s/:@]+:[^\s/]*@|://[^/\s]*@')
ISSUED = re.compile(r'\b(?:(?:glpat-|github_pat_|xox[a-z]-|xapp-|AIza|npm_|[sr]k_(?:live|test)_)[\w-]{6}|ASIA[0-9A-Z]{16})')
SECRETS = (*(rx for _, rx in mask.SECRET_PATTERNS), mask.LABELLED, mask.AUTHORIZATION, mask.JWT, NAMED, FLAG, LOGIN, ISSUED)


def plain(path, top):
    """Whether the file a walk from `top` met at `path` is one; anything that cannot be told is not."""
    if not PLACE.fullmatch(path):
        return False
    try:
        real = os.path.realpath(path)
        ws, item = PLACE.fullmatch(real).groups()
        if real != os.path.normpath(os.path.join(os.path.realpath(top), os.path.relpath(path, top))) or os.lstat(real).st_nlink != 1 \
                or not os.path.isfile(os.path.join(ws, 'workspace.yaml')):
            return False
        said = json.loads(common.read_record(real, CAP), object_pairs_hook=once)
        env = said.pop('env', {})
        return known(said) and all(isinstance(v, str) and (harmless(f'{k}={v}', ENV) or k == 'TRAMPO_WORKER' and v in (item, '1'))
                                   for k, v in env.items())
    except Exception:
        return False


def once(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError('a name given twice hides the first value')
    return dict(pairs)


@functools.lru_cache(maxsize=None)
def harmless(text, form):
    return len(text) <= TEXT_MAX and bool(form.fullmatch(text)) and not any(rx.search(text) for rx in SECRETS)


def known(node, at=''):
    if isinstance(node, dict):
        return at in HOLDERS and all(known(below, f'{at}.{key}') for key, below in node.items())
    if isinstance(node, list):
        return at in HOLDERS and all(known(below, f'{at}[]') for below in node)
    return at in SWITCHES if isinstance(node, bool) else harmless(node, TEXTS[at])
