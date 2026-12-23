#!/usr/bin/env python3
"""Whether a worker's settings file holds only what run.py dispatch writes itself, so that a search may print it."""
import json
import os
import re

import common
import instructions
import outward

PLACE = re.compile(r'(/.*)/sessions/[^/]+/workers/([^/]+)\.settings\.json')
CAP = 256 * 1024
PORTS = re.compile(r'\d{1,5}-\d{1,5}', re.ASCII)
SWITCHES = {'failIfUnavailable', 'enableWeakerNetworkIsolation'}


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
        text = common.read_record(real, CAP)
        said = json.loads(text)
        # a name given twice, or text around the object, would hide a value from the comparison
        return json.dumps(said, indent=1) == text and own(said, ws, item)
    except Exception:
        return False


def own(said, ws, item):
    """Whether every part is dispatch's own. Paths are taken from the file, since another copy's folder may differ."""
    box = said['sandbox']
    files, net = box['filesystem'], box['network']
    tree, record, gitdir, objects = files['allowWrite'][:4]
    top, shared = record.removesuffix(f'/sessions/{item}'), objects.removesuffix('/objects')
    if not (os.path.isabs(tree) and os.path.isabs(top) and gitdir in (shared, f'{shared}/worktrees/{os.path.basename(gitdir)}')
            and os.path.isabs(shared)):
        return False
    env = {'TRAMPO_WORKER': item, 'XDG_CACHE_HOME': f'{gitdir}/trampo-cache', 'PIP_CACHE_DIR': f'{gitdir}/trampo-cache/pip',
           'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'rebase.backend', 'GIT_CONFIG_VALUE_0': 'apply'}
    if 'TRAMPO_PORTS' in said['env'] and PORTS.fullmatch(said['env']['TRAMPO_PORTS']):
        env['TRAMPO_PORTS'] = said['env']['TRAMPO_PORTS']
    whole = {'sandbox': {'enabled': True, 'autoAllowBashIfSandboxed': True, 'allowUnsandboxedCommands': False,
                         'filesystem': {k: files[k] for k in ('allowWrite', 'denyWrite', 'denyRead', 'allowRead')},
                         'network': {'strictAllowlist': True, 'allowLocalBinding': True,
                                     **{k: net[k] for k in ('allowedDomains', 'allowUnixSockets') if k in net}},
                         'credentials': {'envVars': [{'name': c['name'], 'mode': 'deny'} for c in box['credentials']['envVars']]},
                         **{k: True for k in SWITCHES & box.keys()}},
             'permissions': {'deny': said['permissions']['deny']}, 'env': env, 'worktree': {'bgIsolation': 'none'},
             **({'crossSessionInbound': 'accept'} if 'crossSessionInbound' in said else {}), 'claudeMdExcludes': instructions.excludes(top)}
    if json.dumps(said, sort_keys=True) != json.dumps(whole, sort_keys=True):
        return False
    state, events, roots = f'{top}/.trampo/state', f'{top}/telemetry/events', (tree, top)
    git = [f'{shared}/{f}' for f in common.CLONE_GIT_DENIED] if gitdir == shared else \
        [f'{tree}/.git', *(f'{gitdir}/{f}' for f in ('commondir', 'gitdir', 'config.worktree'))]
    known = ((files['allowWrite'], [tree, record, gitdir, *(f'{shared}/{d}' for d in ('objects', 'refs', 'logs')), events, state]),
             (files['denyWrite'], ['~/.ssh', *(f'{state}/{d}' for d in ('ask', 'items', 'proof')), *git,
                                   *instructions.deny_write(record, events, state)]),
             (files['denyRead'], [g for r in roots for g in common.secret_globs(r)]),
             (files['allowRead'], [g for r in roots for g in common.example_globs(r)]),
             (said['permissions']['deny'], [*outward.rails(), *(r for root in roots for r in common.secret_reads(root)),
                                            *instructions.edit_rules(record)]),
             ([c['name'] for c in box['credentials']['envVars']], common.DENIED_ENV),
             ([*net['allowedDomains'], *net.get('allowUnixSockets', [])], ()))
    rest = {text for texts, ours in known for text in set(texts) - set(ours)}
    return not rest or rest <= in_workspace_yaml(ws)


def in_workspace_yaml(ws):
    """The texts dispatch copies from `run:` in workspace.yaml, a file every search prints; credential_env is not among them."""
    cfg = common.config(ws).get('run')
    cfg = cfg if isinstance(cfg, dict) else {}
    lists = ('credential_dirs', 'writable_dirs', 'unix_sockets', 'allowed_domains', 'outward_tools', 'denied_env')
    given = [t for key in lists for v in common.listed(cfg, key) for t in (v, v.strip(), v.strip().lower())]
    homes = [os.path.expanduser(t) for t in given]
    return {*given, *homes, *map(os.path.realpath, homes), *outward.programs(cfg)}
