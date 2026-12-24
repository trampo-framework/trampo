#!/usr/bin/env python3
# the runtime reads project settings and follows imports only for the folder a session starts in
import json
import os
import re
import shlex
from pathlib import Path

import common
import instructions

SETTINGS = '.claude/settings.json'
PATH_RULE = re.compile(r'(Read|Edit|Write|MultiEdit|NotebookEdit|Grep|Glob)\((.+)\)')
SHAPE = {'env': dict, 'permissions': dict, 'permissions.deny': list, 'permissions.ask': list, 'hooks': dict, 'sandbox': dict,
         'sandbox.filesystem': dict, 'sandbox.filesystem.denyRead': list, 'sandbox.filesystem.allowRead': list, 'sandbox.filesystem.denyWrite': list,
         'sandbox.network': dict, 'sandbox.network.deniedDomains': list, 'sandbox.credentials': dict, 'sandbox.credentials.files': list,
         'sandbox.credentials.envVars': list, 'claudeMdExcludes': list}
RULES = """# The team's rules, handed to this worker

You start in your own record folder, so the runtime does not load these files by itself. Follow them as if it had.
Every relative path in them, in a skill and in modes/ is from {ws}, never from the folder your shell is in: write the
full path.
"""


def value(settings, key):
    for part in key.split('.'):
        settings = settings.get(part) if isinstance(settings, dict) else None
    return SHAPE[key]() if settings is None else settings


def is_group(group):
    hooks = group.get('hooks', []) if isinstance(group, dict) else None
    return isinstance(hooks, list) and all(isinstance(h, dict) and (h.get('type') != 'command' or isinstance(h.get('command'), str)
                                                                    and isinstance(h.get('args', []), list)) for h in hooks)


def team_settings(ws):
    # raises when they cannot be read, so no hook of the team is lost unseen
    f = Path(ws) / SETTINGS
    # a link to nothing goes on to the read, which says so
    if not f.exists() and not f.is_symlink() and (f.parent.exists() or not f.parent.is_symlink()):
        return {}
    team = json.loads(f.read_text(encoding='utf-8'))
    if not isinstance(team, dict):
        raise ValueError('it is not a JSON object')
    for key, kind in SHAPE.items():
        if not isinstance(value(team, key), kind):
            raise ValueError(f'{key} is not {"an object" if kind is dict else "a list"}')
    if not all(isinstance(groups, list) and all(is_group(g) for g in groups) for groups in value(team, 'hooks').values()):
        raise ValueError('hooks holds something that is not a hook')
    return team


def rules(ws):
    ws = Path(ws).resolve()
    files = [f for f in (ws / 'CLAUDE.md', ws / '.claude' / 'CLAUDE.md', ws / 'AGENTS.md', *(ws / '.claude' / 'rules').rglob('*.md')) if f.is_file()]
    starts = instructions.loaded_by_itself(ws, files)
    names = sorted(f.relative_to(ws).as_posix() for f in instructions.imported(ws, starts) - starts)
    texts = (f'\n## {n}\n\n' + (ws / n).read_text(encoding='utf-8', errors='replace').strip() + '\n' for n in names if common.real(ws, n))
    return RULES.format(ws=ws) + ''.join(texts)


def rule_from(ws, rule):
    m = PATH_RULE.fullmatch(rule) if isinstance(rule, str) else None
    if not m or m[2].startswith(('//', '~')):
        return rule
    path = m[2] if '/' in m[2].rstrip('/') else f'**/{m[2]}'
    return f'{m[1]}(/{instructions.literal(ws)}/{path.removeprefix(".").removeprefix("/") if path.startswith(("./", "/")) else path})'


def path_from(ws, path):
    return path if str(path).startswith(('/', '~')) else f'{ws}/{str(path).removeprefix("./")}'


def covers(denial, path):
    # a wildcard is read as any text, so a doubt stays denied
    wide = re.compile('.*'.join(map(re.escape, re.split(r'\*+|\?|\[[^]]*\]', denial))), re.I)
    return any(wide.fullmatch(str(p)) for p in (Path(path), *Path(path).parents))


def spellings(path):
    path = os.path.normpath(os.path.expanduser(path))
    return path, os.path.realpath(path)


def reopened(ws, box, paths):
    denied, out = [s for d in box['denyRead'] for s in spellings(d)], []
    # in a folder the worker writes, it could put a link to a denied file at the path
    writable = [Path(s) for d in box['allowWrite'] for s in spellings(d)]
    for path in (spellings(path_from(ws, p).removesuffix('/**')) for p in map(str, paths)):
        if not set(path[0]) & set('*?[') and not any(covers(d, s) for d in denied for s in path) \
                and not any(w in Path(s).parents for w in writable for s in path):
            out.append(path[0])
    return out


def close(ws, box, team):
    # the runtime takes the narrower of a denial and an allowance to read, so a folder may be opened again around a denial
    box['filesystem']['allowRead'] += reopened(ws, box['filesystem'], value(team, 'sandbox.filesystem.allowRead'))
    for key in ('denyWrite', 'denyRead'):
        box['filesystem'][key] += [path_from(ws, p) for p in value(team, f'sandbox.filesystem.{key}')]
    domains = value(team, 'sandbox.network.deniedDomains')
    if domains:
        box['network']['deniedDomains'] = domains
    # the runtime takes no other mode than deny from a project's settings
    for key in ('envVars', 'files'):
        hidden = [c for c in value(team, f'sandbox.credentials.{key}') if isinstance(c, dict) and c.get('mode') == 'deny']
        if hidden:
            box['credentials'][key] = [*box['credentials'].get(key, []), *({**c, 'path': path_from(ws, c['path'])} if 'path' in c else c for c in hidden)]
    if value(team, 'sandbox').get('failIfUnavailable') is True:
        box['failIfUnavailable'] = True
    return box


def hook_from(ws, hook):
    if hook.get('type') != 'command':
        return hook

    def named(text):
        return str(text).replace('${CLAUDE_PROJECT_DIR}', str(ws))
    if 'args' in hook:
        run = 'cd "$0" && export CLAUDE_PROJECT_DIR="$0" && exec "$@"'
        return {**hook, 'command': 'sh', 'args': ['-c', run, str(ws), named(hook['command']), *map(named, hook['args'])]}
    top = shlex.quote(str(ws))
    return {**hook, 'command': f'cd {top} && export CLAUDE_PROJECT_DIR={top} || exit 1\n{named(hook["command"])}'}


def settings(ws, own, team):
    ws = Path(ws).resolve()
    out = {k: v for k, v in team.items() if k not in ('sandbox', 'permissions', 'hooks')} | own
    out['env'] = {**value(team, 'env'), **own['env']}
    out['permissions'] = {'deny': [*own['permissions']['deny'], *(rule_from(ws, r) for r in value(team, 'permissions.deny'))]}
    ask = [rule_from(ws, r) for r in value(team, 'permissions.ask')]
    if ask:
        out['permissions']['ask'] = ask
    out['claudeMdExcludes'] = [*instructions.excludes(ws), *(p for p in value(team, 'claudeMdExcludes') if p not in instructions.SHARED_EXCLUDES)]
    hooks = value(team, 'hooks')
    if hooks:
        out['hooks'] = {event: [{**g, 'hooks': [hook_from(ws, h) for h in g.get('hooks', [])]} for g in groups] for event, groups in hooks.items()}
    return out
