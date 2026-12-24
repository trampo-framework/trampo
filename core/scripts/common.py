#!/usr/bin/env python3
"""What every Trampo script shares: where the workspace is, what it is set up to do, who is at the keyboard,
and the ledger in <ws>/telemetry/events/<sid>.jsonl (one file per session, appended, never rewritten)."""
import json
import os
import re
import stat
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from untrusted import SID_RE, clean, shown

HERE = Path(__file__).resolve().parent
TS = '%Y-%m-%dT%H:%M:%SZ'
SESSION_VARS = ('CLAUDE_CODE_SESSION_ID', 'TRAMPO_SESSION_ID')
IDENTITY_HINT = ('nobody is declared on this machine: on storage: git a person sets `git config user.name`; on storage: '
                 'files a person puts their name on the first line of ~/.config/trampo/user. Never the assistant')
# The one list: the seeded verification method names each, and any check that accepts a proof reads it from here.
PROOF_SHAPES = ('test first', 'reproduction', 'measured query', 'cited source', 'second reader')


def runtime_session_id():
    return next((os.environ[v] for v in SESSION_VARS if os.environ.get(v)), '')


def core_version():
    return json.loads((HERE.parent.parent / '.claude-plugin' / 'plugin.json').read_text())['version']


def known_zone(name):
    """Whether `name` is an IANA zone Python's zoneinfo knows."""
    from zoneinfo import ZoneInfo
    try:
        ZoneInfo(str(name))
    except (ValueError, OSError, LookupError):
        return False
    return bool(name)


def machine_zone():
    """The IANA name of this machine's time zone, from TZ or the system's zone link, or '' when neither names one."""
    name = os.environ.get('TZ', '').lstrip(':')
    if known_zone(name):
        return name
    at = re.search(r'/zoneinfo/(.+)$', os.path.realpath('/etc/localtime'))
    return at[1] if at and known_zone(at[1]) else ''


# what a setting may read as before anything is written under it
NOTHING_YET = (None, '', [], '{}', 'null', '~')
# the lists under run: that hold a worker back: an item lost from one leaves it less guarded than the team believes
GUARD_LISTS = ('credential_dirs', 'credential_env', 'denied_env', 'forbidden_domains', 'outward_tools', 'probe_must_fail', 'probe_must_pass')
AGAIN = ' (before line {})'


def parse_yaml(text, aside=None):
    """The subset workspace.yaml uses: scalars, one level of nested maps, lists of scalars, and a list of scalars under
    a key of a nested map. A line that does not fit takes no gate and no guard away. Of a name given twice the last counts, since
    an earlier one could allow more, but what only holds a session back is joined: the GUARD_LISTS, `gated_commands` and
    `strong_gates`. `aside` gets (number, block) of each such line."""
    out, key, sub, column = {}, None, None, 0
    aside = [] if aside is None else aside
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split(' #', 1)[0].rstrip()
        body = line.strip()
        if not body or body.startswith('#'):
            continue
        k, colon, v = (part.strip() for part in line.partition(':'))
        held, depth = out.get(key), len(line) - len(line.lstrip())
        table = held if isinstance(held, dict) else {}
        # under approvers a stray dash ends the list as any name does: an item below it could become an approver
        dash = body[0] == '-' and line != '---' and key != 'approvers'
        odd = not colon or body[0] == '-' or key is None
        if not line.startswith(' '):
            odd = (not colon or body[0] == '-' or line[0] == '\t' or k in out) and (line != '---' or bool(out))
            if not dash:
                key, sub = k, None
                kept = out.get(k) if k in ('gated_commands', 'strong_gates', 'run') and isinstance(out.get(k), (dict, list)) else {}
                if k == 'run':
                    kept = {g: kept[g] for g in GUARD_LISTS if g in kept and isinstance(kept[g], list)} if isinstance(kept, dict) else {}
                out[k] = kept or (scalar(v) if v else None)
        elif body.startswith('- ') or body == '-' and takes_items(held, sub):
            into, at = (table, sub) if sub in table and (table[sub] == '' or isinstance(table[sub], list)) else (out, key)
            odd = key is None or into is out and not isinstance(held, list) and held not in NOTHING_YET
            if not odd or key in ('approvers', 'strong_gates'):
                into[at] = into[at] if isinstance(into.get(at), list) else []
                into[at].append(scalar(body[2:].strip()))
        elif key == 'strong_gates':
            odd = True
        else:
            before = table.get(k)
            odd = (odd or k in table or held is not table and held not in NOTHING_YET
                   or isinstance(table.get(sub), list) and depth > column)
            out[key] = table
            if key == 'gated_commands' and isinstance(before, str) and before:
                table[k + AGAIN.format(n)] = before
            if key != 'run' or k not in GUARD_LISTS or not (before and isinstance(before, list)):
                table[k] = scalar(v)
            if not dash:
                sub, column = k, depth
        if odd:
            aside.append((n, key))
    return out


def takes_items(value, sub):
    """Whether a bare `-` is an empty item here: an item among a table's settings would replace the whole table."""
    return not isinstance(value, dict) or sub != '-' and (value.get(sub) == '' or isinstance(value.get(sub), list))


def unplaced(text, copy=''):
    """Why no worker may start under this workspace.yaml: each line that does not fit, with no text of it and no block name
    Trampo does not know, since a person may have pasted a secret there."""
    aside = []
    parse_yaml(text, aside)
    seed = (HERE.parent / 'seeds' / 'workspace.yaml').read_text(encoding='utf-8') if aside else ''
    known = {'gates', 'strong_gates', *re.findall(r'(?m)^(?:# )?([a-z_]+):', seed)}
    return [f'workspace.yaml{copy}, line {n}, ' + (f'under {block}:, ' if block in known else '')
            + 'does not fit what stands above it or names a setting again: no worker starts until a person fixes it' for n, block in aside]


def scalar(v):
    v = v.strip('"\'')
    if v == '[]':
        return []
    return int(v) if re.fullmatch(r'-?\d+', v) else v


def find_workspace(start):
    for d in [Path(start), *Path(start).parents]:
        if (d / 'workspace.yaml').exists():
            return d
    return None


def folder_id(folder):
    """What tells one folder from another however its path is spelled."""
    try:
        st = os.stat(folder)
        return st.st_dev, st.st_ino
    except (OSError, ValueError):
        return str(folder)


def workspaces_above(*starts):
    """Every folder with a workspace.yaml above one of these paths, nearest first, as given and as links resolve."""
    found = {}
    for way in (w for start in starts for w in (Path(start), Path(os.path.realpath(start)))):
        for d in (way, *way.parents):
            if os.path.exists(d / 'workspace.yaml'):
                found.setdefault(folder_id(d), d)
    return list(found.values())


# many times a real one, and small enough to read several times within a hook's time
SETTINGS_CAP = 65536


def small_settings(ws):
    """Whether its workspace.yaml is a plain file of at most SETTINGS_CAP bytes, told without opening it."""
    try:
        f = os.stat(Path(ws) / 'workspace.yaml')
        return stat.S_ISREG(f.st_mode) and f.st_size <= SETTINGS_CAP
    except (OSError, ValueError):
        return False


def names_a_workspace(ws):
    """Whether its workspace.yaml reads as Trampo's: with neither key it is another tool's file of that name."""
    try:
        return bool({'storage', 'approvers'} & set(config(ws)))
    except (OSError, ValueError):
        return False


# dispatch names each binding by a hash of its worktree's path, so a file of another name was never a binding
BINDING_NAME = re.compile(r'[0-9a-f]{24}')


def binding_files():
    """The bindings folder's files, less dot files: a binding is named by a hash, and a dot file is a write under way or
    the file system's own."""
    folder = config_dir() / 'bound'
    return sorted(f for f in folder.iterdir() if not f.name.startswith('.')) if folder.is_dir() else []


def read_binding(f):
    """A dispatch binding as a dict, or None when it is not one every reader can read: the one reader of them all."""
    text = read_record(f)
    try:
        b = json.loads(text) if text else None
    except ValueError:
        return None
    return b if isinstance(b, dict) else None


def bindings():
    """What `run.py dispatch` tied to a workspace on this machine: [{worktree, workspace, run, item}]."""
    return [b for b in map(read_binding, binding_files()) if b and (Path(str(b.get('workspace'))) / 'workspace.yaml').exists()]


def unread_bindings():
    """The binding files no reader can read, which only a person can tell the meaning of."""
    return [f for f in binding_files() if read_binding(f) is None]


def bound_workspace(start):
    """The workspace a dispatched worker's folder was tied to, or None: a worker in a code worktree is still the
    workspace's, and without this its hooks would find no workspace and check nothing."""
    here = Path(os.path.realpath(start))
    for b in bindings():
        tree = Path(str(b.get('worktree')))
        if here == tree or tree in here.parents:
            return Path(b['workspace'])
    return None


def sitting_workspace(session, ws=None):
    """Remember, or with no ws say, the workspace a sitting was last seen in. A shell that moves to another folder is
    still that sitting's, and without this its hooks would find no workspace there and check nothing."""
    name = re.sub(r'[^\w-]', '', str(session or ''))
    if not name:
        return None
    store = config_dir() / 'sittings' / name
    try:
        known = store.read_text(encoding='utf-8').strip()
    except OSError:
        known = ''
    if ws is None:
        return Path(known) if known and (Path(known) / 'workspace.yaml').exists() else None
    if known != str(ws):
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(str(ws), encoding='utf-8')
    return Path(ws)


def pin_transcript(session, path, replace=False):
    """Keep, for a sitting, the transcript path the runtime handed a hook for it. Only the runtime's own hook payload names
    one, and only a person's declared folder holds the pins, so a setup that reads a yes from a pinned file reads the
    sitting's own. A pin whose file is still there stays unless `replace` says the new path is as trusted."""
    name = re.sub(r'[^\w-]', '', str(session or ''))
    if not name or not isinstance(path, str) or not os.path.isabs(path) or not path.endswith('.jsonl'):
        return
    store = config_dir() / 'pinned' / name
    try:
        held = store.read_text(encoding='utf-8')
    except OSError:
        held = None
    if held == path or (held and not replace and os.path.isfile(held)):
        return
    try:
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(path, encoding='utf-8')
    except OSError:
        pass


def transcript_numbers(text):
    """The numbers of a session transcript, and nothing else of it: {'first', 'last'} the epoch seconds of its first and last
    timestamped lines, and {'models'} each model's summed input, output, cache_read and cache_write tokens, and of the cache_write the cache_write_1h the
    transcript says were 1-hour writes. Its text is a
    worker's own, so no word of it is read: a message that streamed in several lines counts once, by its id."""
    stamps, seen = [], {}
    for raw in str(text).split('\n'):
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        try:
            stamps.append(datetime.fromisoformat(str(e.get('timestamp')).replace('Z', '+00:00')).timestamp())
        except ValueError:
            pass
        msg = e.get('message')
        u = msg.get('usage') if isinstance(msg, dict) else None
        if isinstance(u, dict):
            n = lambda k: u[k] if isinstance(u.get(k), int) and not isinstance(u.get(k), bool) and u[k] >= 0 else 0
            made = u.get('cache_creation')
            hour = made.get('ephemeral_1h_input_tokens') if isinstance(made, dict) else None
            hour = hour if isinstance(hour, int) and not isinstance(hour, bool) and hour >= 0 else 0
            seen[str(msg.get('id') or len(seen))] = (str(msg.get('model') or 'unknown')[:80], n('input_tokens'), n('output_tokens'),
                                                     n('cache_read_input_tokens'), n('cache_creation_input_tokens'), hour)
    models = {}
    for model, *tokens in seen.values():
        row = models.setdefault(model, dict.fromkeys(('input', 'output', 'cache_read', 'cache_write', 'cache_write_1h'), 0))
        for k, v in zip(row, tokens):
            row[k] += v
    return {'first': min(stamps), 'last': max(stamps), 'models': models} if stamps else None


def pinned_sessions(session):
    """The sittings with a pinned transcript that `session` names: itself when it is pinned, else, for a short id of 8 or
    more hex characters, every pinned sitting whose id starts with it."""
    name = re.sub(r'[^\w-]', '', str(session or ''))
    pins = config_dir() / 'pinned'
    if not name:
        return []
    if (pins / name).is_file():
        return [name]
    if not re.fullmatch(r'[0-9a-f]{8,}', name):
        return []
    try:
        return sorted(p.name for p in pins.iterdir() if p.name.startswith(name) and p.is_file())
    except OSError:
        return []


def pinned_file(session):
    """The transcript pinned for this sitting, or None when none is, it is no plain file, or a short id names several."""
    found = pinned_sessions(session)
    if len(found) != 1:
        return None
    try:
        f = Path((config_dir() / 'pinned' / found[0]).read_text(encoding='utf-8').strip())
        return f if f.is_file() and not f.is_symlink() else None
    except (OSError, ValueError):
        return None


def pinned_transcript(session):
    """The text of the transcript pinned for this sitting, or None when there is none to read."""
    f = pinned_file(session)
    try:
        return f and f.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None


BLOCK = 256 * 1024


def lines_back(path):
    """The lines of a file as bytes, the last one first, read in blocks from its end."""
    with open(path, 'rb') as f:
        at, parts = f.seek(0, os.SEEK_END), []
        while at:
            size = min(BLOCK, at)
            at -= size
            f.seek(at)
            head, *lines = f.read(size).split(b'\n')
            if lines:
                yield b''.join([lines.pop(), *reversed(parts)])
                yield from reversed(lines)
                parts = []
            parts.append(head)
        yield b''.join(reversed(parts))


LIMIT_LONGEST, LIMIT_UNKNOWN = 8 * 86400, 30 * 60
LAST_SANE = 2 ** 32


def limit_stop(session, reply_only=False):
    """(stop, reset, limits in a row with no tool call between) when a usage limit is what the sitting ended on, or None."""
    f, stop, resets = pinned_file(session), None, []
    try:
        for raw in lines_back(f) if f else ():
            if not raw.strip():
                continue
            e = json.loads(raw.decode('utf-8', 'replace'))
            if e.get('isSidechain') or e.get('type') not in ('assistant', 'user') or e['type'] == 'user' and (resets or reply_only):
                continue
            if e.get('isApiErrorMessage') is True and e.get('error') == 'rate_limit':
                at = datetime.fromisoformat(e['timestamp'].replace('Z', '+00:00')).timestamp()
                if not 0 <= at <= LAST_SANE:
                    break
                quota = e.get('quotaLimits')
                said = quota.get('resetsAt') if isinstance(quota, dict) else None
                stop = stop or at
                resets.append(said if type(said) is int and at <= said <= at + LIMIT_LONGEST else at + LIMIT_UNKNOWN)
            elif not resets or any(b.get('type') == 'tool_use' for b in e['message']['content'] if isinstance(b, dict)):
                break
    except (AttributeError, KeyError, OSError, OverflowError, RecursionError, TypeError, ValueError):
        pass
    return (stop, resets[0], len(set(resets))) if resets else None


def config(ws, text=None):
    f = Path(ws) / 'workspace.yaml'
    if text is None:
        text = f.read_text(encoding='utf-8') if f.exists() else ''
    return parse_yaml(text)


def storage_of(ws):
    return config(ws).get('storage')


def branch_of(ws):
    return str(config(ws).get('branch') or 'main')


def entries(cfg, key):
    """[(position, text or '' for an empty item)] of a list setting; a setting in another form has none."""
    value = cfg.get(key)
    return [(n, str(v) if str(v).strip() else '') for n, v in enumerate(value, 1)] if isinstance(value, list) else []


def listed(cfg, key):
    return [v for _, v in entries(cfg, key) if v]


# named one by one because the sandbox takes no pattern; the key agent's socket is here since it lends the person's keys
DENIED_ENV = ('GITHUB_TOKEN', 'GH_TOKEN', 'GITHUB_ENTERPRISE_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITLAB_TOKEN', 'SSH_AUTH_SOCK',
              'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_CUSTOM_HEADERS', 'ANTHROPIC_AWS_API_KEY',
              'ANTHROPIC_FOUNDRY_API_KEY', 'ANTHROPIC_FOUNDRY_AUTH_TOKEN', 'AWS_BEARER_TOKEN_BEDROCK', 'CLAUDE_API_KEY',
              'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_OAUTH_REFRESH_TOKEN', 'CLAUDE_CODE_CLIENT_KEY_PASSPHRASE', 'MCP_CLIENT_SECRET',
              'OPENAI_API_KEY', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'NPM_TOKEN',
              'NODE_AUTH_TOKEN', 'TWINE_PASSWORD', 'PGPASSWORD', 'MYSQL_PWD', 'DATABASE_URL')


def env_denials(names):
    return {'envVars': [{'name': n, 'mode': 'deny'} for n in names]}


CREDENTIAL_WORDS = {'TOKEN', 'TOKENS', 'SECRET', 'SECRETS', 'PASS', 'PASSWORD', 'PASSWD', 'PASSPHRASE', 'KEY', 'KEYS', 'APIKEY',
                    'SESSION', 'CREDENTIAL', 'CREDENTIALS', 'AUTH', 'PAT'}
# credential-like in name only: git's settings, a terminal's or a desktop's session, the runtime's limits and switches
NOT_CREDENTIALS = re.compile(r'GIT_CONFIG_\w+|(?:TERM|ITERM|DESKTOP|DBUS)_SESSION\w*|DESKTOP_SESSION|(?:\w+_)?MAX_(?:\w+_)?TOKENS|'
                             r'CLAUDE_CODE_(?:(?:MAX|SKIP|DISABLE|EMIT|FORCE)_\w+|(?:\w+_)?SESSION_ID|SESSION_ATTENDED)')


def credential_like(name):
    return bool(CREDENTIAL_WORDS & set(name.upper().split('_'))) and not NOT_CREDENTIALS.fullmatch(name)


# the files hooks.secret_path calls secret, as sandbox globs; test_secretsandbox keeps the two in step
SECRET_GLOBS = ('.env', '.env.*', '*.settings.json', '.claude/settings.json', '.claude/settings.local.json',
                '.claude/**/settings.json', '.claude/**/settings.local.json', '.pi/settings.json', '.pi/settings.local.json',
                '.pi/**/settings.json', '.pi/**/settings.local.json')


def secret_globs(root):
    """The secret files under `root`, as absolute sandbox paths with no wildcard before the root, which Linux needs."""
    root = str(root).rstrip('/')
    return [*(f'{root}/{g}' for g in SECRET_GLOBS), *(f'{root}/**/{g}' for g in SECRET_GLOBS)]


# the names hooks.secret_path leaves readable inside `.env.*`; the sandbox's allowRead re-opens a path its denyRead holds
EXAMPLE_NAMES = ('.env.example', '.env.sample')


def example_globs(root):
    root = str(root).rstrip('/')
    return [*(f'{root}/{n}' for n in EXAMPLE_NAMES), *(f'{root}/**/{n}' for n in EXAMPLE_NAMES)]


def secret_reads(root):
    """`secret_globs` as Read rules, which match the gitignore way, so a glob character in the root is taken as it is."""
    root = re.sub(r'([\\\[\]*?])', r'\\\1', str(root).rstrip('/'))
    return [f'Read(/{root}/{g})' for g in (*SECRET_GLOBS, *(f'**/{g}' for g in SECRET_GLOBS))]


def chosen_parts(cfg):
    """The parts a workspace lists, by part name: `parts:`, or while it names none the older `modes:`, which named
    modes without their `mode-` prefix. An empty `parts:` beside a filled `modes:` is a copy of the seed's line, not a
    choice of no parts."""
    return listed(cfg, 'parts') or [f'mode-{m}' for m in listed(cfg, 'modes')]


REVIEW_ID = re.compile(r'([A-Za-z0-9_][A-Za-z0-9_.-]{0,79})#([0-9]{1,20})', re.ASCII)
UNNAMED_REVIEW = 'name the repository: <repository>#<number>'


def repository_name(entry):
    """A repository's short name, as a code host shows it: the last part of its folder or address, without .git."""
    return re.split(r'[/\\:]', str(entry).rstrip('/\\'))[-1].removesuffix('.git')


def repository_names(cfg):
    return {repository_name(r) for r in listed(cfg, 'repositories')}


def shared_names(cfg):
    """The short names more than one declared repository has: an id cannot say which of them it means."""
    names = [repository_name(r) for r in listed(cfg, 'repositories')]
    return sorted({n for n in names if names.count(n) > 1})


def review_unnamed(cfg, ref):
    """UNNAMED_REVIEW when the team declares more than one repository and `ref` is not <repository>#<number> naming one
    of them exactly, why when the name it gives is one two repositories share, else None. One review number is ambiguous
    across repositories."""
    if len(listed(cfg, 'repositories')) < 2:
        return None
    found = REVIEW_ID.fullmatch(str(ref))
    if not (found and found[1] in repository_names(cfg)):
        taken = sorted(n for n in repository_names(cfg) - set(shared_names(cfg)) if REVIEW_ID.fullmatch(f'{n}#0'))
        return UNNAMED_REVIEW + (f", the repository one of: {', '.join(taken)}" if taken else '')
    if found[1] in shared_names(cfg):
        return (f'two declared repositories are named {found[1]}, so {found[1]}#<number> could name a review in either: '
                'a person gives one of them a distinct name in repositories:')
    return None


def same(a, b):
    return str(a).strip().casefold() == str(b).strip().casefold()


# fsmonitor is off: a hook must never start a daemon. Replace objects are off: a local `git replace` stands another
# object in for one origin holds, under every name, so no read here honours one.
GIT = ('git', '--no-optional-locks', '--no-replace-objects', '-c', 'core.fsmonitor=false', '-c', 'diff.autoRefreshIndex=false')


def read_only_git(env):
    """`env` with git set not to rewrite a repository's index on a read. `git status` refreshes the index unless optional locks
    are off, and `git diff` unless diff.autoRefreshIndex is false: no-optional-locks does not stop a diff. A value the
    environment already holds wins."""
    out = {'GIT_OPTIONAL_LOCKS': '0', **env}
    n = int(out.get('GIT_CONFIG_COUNT', 0)) if str(out.get('GIT_CONFIG_COUNT', 0)).isdigit() else 0
    if not any(out.get(f'GIT_CONFIG_KEY_{i}') == 'diff.autoRefreshIndex' for i in range(n)):
        out.update({'GIT_CONFIG_COUNT': str(n + 1), f'GIT_CONFIG_KEY_{n}': 'diff.autoRefreshIndex', f'GIT_CONFIG_VALUE_{n}': 'false'})
    return out


# every program this process starts (slots, launch programs, a worker's start) inherits it
os.environ.update(read_only_git(os.environ))


def team_ref(ws):
    """origin's branch as this checkout last fetched it: what the team agreed, on storage: git. Named in full, because
    git resolves a short origin/<branch> to a local branch or tag of that name first."""
    return f'refs/remotes/origin/{branch_of(ws)}'


def git(ws, *args, timeout=8, strip=True):
    """(ok, stdout) of one git call in the workspace."""
    try:
        r = subprocess.run([*GIT, '-C', str(ws), *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return False, ''
    return r.returncode == 0, r.stdout.strip() if strip else r.stdout


def config_dir():
    base = os.environ.get('XDG_CONFIG_HOME', '')
    return (Path(base) if os.path.isabs(base) else Path.home() / '.config') / 'trampo'


def areas():
    """The folders a person declared, by hand, as where they work on this machine: one full path per line."""
    try:
        lines = (config_dir() / 'areas').read_text(encoding='utf-8').splitlines()
    except OSError:
        return []
    return [l.strip() for l in lines if os.path.isabs(l.strip())]


def identity(ws):
    """Who is at the keyboard, as this machine says: the git user name on storage: git, and a name a person
    declared by hand where there is no git. Declared, never proven."""
    if storage_of(ws) != 'files':
        return git(ws, 'config', 'user.name')[1]
    name = os.environ.get('TRAMPO_USER', '').strip()
    if name:
        return name
    try:
        lines = (config_dir() / 'user').read_text(encoding='utf-8').splitlines()
    except OSError:
        return ''
    return next((l.strip() for l in lines if l.strip()), '')


def is_approver(ws, name, cfg=None):
    return bool(name) and any(same(name, a) for a in listed(cfg if cfg is not None else config(ws), 'approvers'))


def path_problem(ws, rel):
    """Why a workspace-relative path must not be read, written or removed, or None when it is safe."""
    rel = Path(str(rel)).as_posix()
    if rel.startswith('/') or '..' in Path(rel).parts:
        return f'path must stay inside the workspace: {rel}'
    # A link in a shared folder can point anywhere on the machine that opens it, so no part of the path may be one
    step = Path(ws)
    for part in Path(rel).parts:
        step = step / part
        if step.is_symlink():
            return (f'{rel} is or passes through a symbolic link ({step.relative_to(ws).as_posix()}): refused, nothing was '
                    'read or changed. A person replaces the link with the real file or folder')
    if Path(ws).resolve() not in (Path(ws) / rel).resolve().parents:
        return f'path must stay inside the workspace: {rel}'
    return None


def real(ws, rel):
    f = Path(ws) / str(rel)
    return f if rel and not path_problem(ws, rel) and f.is_file() else None


def state_dir(ws):
    """Per-machine state of one workspace copy: never committed, never synced on purpose."""
    return Path(ws) / '.trampo' / 'state'


def proof_dir(ws):
    """The records the hooks and checks keep for the proofs: written only by them, denied to a worker's sandbox."""
    return state_dir(ws) / 'proof'


RECORD_CAP = 65536


def read_record(path, cap=None):
    """The text of a record the hooks keep, or None when it is missing, a link, not a regular file, over RECORD_CAP bytes
    or not text. The cap is RECORD_CAP unless one is given. It never follows a link and never waits on a pipe or device."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        cap = cap or RECORD_CAP
        data = os.read(fd, cap + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        return data.decode('utf-8') if len(data) <= cap else None
    except UnicodeDecodeError:
        return None


def write_record(path, text):
    """Replace a record with this text through a new file in its folder, so a link in its place is replaced, not written
    through. Returns whether it was written."""
    path = Path(path)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(text)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def active(ws, session=None):
    """(sid, kind) of the ledger this assistant session files under, or None. One file per assistant session, so
    two sessions in one checkout never file each other's prompts; the shared file is the fallback."""
    if os.environ.get('TRAMPO_SID'):
        return os.environ['TRAMPO_SID'], None
    own = [f'active-sid.{session}'] if session and SID_RE.fullmatch(str(session)) else []
    for name in [*own, 'active-sid']:
        try:
            sid, _, kind = (state_dir(ws) / name).read_text(encoding='utf-8').strip().partition(' ')
        except OSError:
            continue
        if sid:
            return sid, kind.strip() or None
    return None


def ledger_files(ws):
    return sorted((Path(ws) / 'telemetry' / 'events').glob('*.jsonl'))


class SkippedFile(str):
    """What load_events reports for a ledger file it did not read: its name, why, and what a person does."""


def skipped_files(bad):
    return [b for b in bad if isinstance(b, SkippedFile)]


def ledger_text(ws, f):
    """The text of a ledger file, or the SkippedFile that stands for it."""
    why = 'it is a link, is in a linked folder or is not a file'
    try:
        if not path_problem(ws, f'telemetry/events/{f.name}') and stat.S_ISREG(f.stat().st_mode):
            return f.read_bytes().decode('utf-8', 'replace')
    except OSError as e:
        why = f'it could not be read ({e.strerror})'
    return SkippedFile(shown(f'{f.name}: {why}. A person makes it a ledger this account can read again, with all its lines (from git '
                             'or a copy), and takes it away only if no ledger ever had this name', 800))


EVENT_TYPES = {'ts': str, 'ns': (int, float), 'event_id': str}


def valid_sid(sid):
    """Whether this can name a session, and so its ledger file."""
    return isinstance(sid, str) and SID_RE.fullmatch(sid) is not None and not sid.startswith('.')


def well_formed(event):
    """Whether the line has a valid sid, and each field of EVENT_TYPES it holds has its type."""
    given = ((event[k], t) for k, t in EVENT_TYPES.items() if k in event)
    # NaN is the one value not equal to itself, and as a sort key it leaves the lines around it out of order
    return valid_sid(event.get('sid')) and all(isinstance(v, t) and not isinstance(v, bool) and v == v for v, t in given)


def ledger_event(line):
    """The event on one ledger line, or None when it is not a JSON object that is well_formed."""
    try:
        e = json.loads(line)
        return clean(e) if isinstance(e, dict) and well_formed(e) else None
    except (ValueError, RecursionError):
        return None


def load_events(ws, files=None):
    """(events in time order, what was not read: a line as `<file>:<line>`, a file as a SkippedFile). A line a sync client
    copied twice counts once, by its event_id."""
    events, bad, seen = [], [], set()
    for f in (ledger_files(ws) if files is None else files):
        text = ledger_text(ws, f)
        if isinstance(text, SkippedFile):
            bad.append(text)
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            e = ledger_event(line)
            if e is None:
                bad.append(f'{shown(f.name)}:{n}')
                continue
            if e.get('event_id') and e['event_id'] in seen:
                continue
            seen.add(e.get('event_id'))
            events.append(e)
    events.sort(key=lambda e: (e.get('ts', ''), e.get('ns', 0)))
    return events, bad


def whole_ledger(ws):
    """The events, for a reader that allows or repeats something when a line is missing: SystemExit when a file was skipped."""
    events, bad = load_events(ws)
    for skipped in skipped_files(bad):
        raise SystemExit(f'a ledger file was skipped, so what it records is unknown: {skipped}')
    return events


def session_ledger(ws, sid):
    """(the events of a session, what was not read of the files they come from)."""
    if not sid:
        return [], []
    direct = Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl'
    if storage_of(ws) != 'files':
        files = [direct] if os.path.lexists(direct) else []
    else:
        files = [f for f in ledger_files(ws) if str(sid) in f.stem]
    events, bad = load_events(ws, files)
    return [e for e in events if e.get('sid') == sid], bad


def ledger_kind(events):
    """The kind one ledger was opened with, from all its events in time order: its first start's, or with no start its first
    line's that is not a spawn, whose kind is the helper's. None when neither says."""
    said = [(e.get('ev'), e['kind']) for e in events if e.get('kind') and e.get('ev') != 'spawn']
    return next((kind for ev, kind in said if ev == 'start'), said[0][1] if said else None)


def ledger_kinds(events):
    """{sid: ledger_kind} of the events of many ledgers, which must not be cut to a window first."""
    by_sid = {}
    for e in events:
        by_sid.setdefault(e.get('sid'), []).append(e)
    return {sid: ledger_kind(es) for sid, es in by_sid.items()}


def session_events(ws, sid):
    return session_ledger(ws, sid)[0]


def append(ws, sid, event, ts=None):
    if not valid_sid(sid):
        raise SystemExit(f'a sid is a file name: letters, digits, _ . - only, got {sid!r}')
    meta = {'ts': ts or datetime.now(timezone.utc).strftime(TS), 'ns': time.time_ns(), 'event_id': uuid.uuid4().hex, 'sid': sid}
    # meta is spread twice: first for key order, last so no caller sets when or which session
    event = {**meta, **{k: v for k, v in event.items() if v is not None}, **meta}
    why = path_problem(ws, f'telemetry/events/{sid}.jsonl')
    if why:
        raise SystemExit(why)
    path = Path(ws) / 'telemetry' / 'events' / f'{sid}.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(event, ensure_ascii=False) + '\n').encode('utf-8')
    with path.open('ab', buffering=0) as fh:
        done = fh.write(line)
        if done != len(line):
            end = fh.tell()
            # a line another session added since then stays
            if fh.seek(0, os.SEEK_END) == end:
                fh.truncate(end - done)
            raise OSError(f'{path.name} took only part of a line: is the disk full?')
    return event


# the checks already logged for a call the gate reads twice, or None
LOGGED = None


def hook_log(ws, row):
    """One line per hook decision, so a check's hit rate can be read before, and after, it is allowed to block."""
    if LOGGED is not None:
        check = (str(ws), row.get('hook'), row.get('skipped'))
        if check in LOGGED:
            return
        LOGGED.add(check)
    try:
        state_dir(ws).mkdir(parents=True, exist_ok=True)
        with (state_dir(ws) / 'hook-log.jsonl').open('a', encoding='utf-8') as fh:
            fh.write(json.dumps({'ts': datetime.now(timezone.utc).strftime(TS), **row}) + '\n')
    except OSError:
        pass


def hook_mode(ws, name, default='block'):
    """block, log or off for one check, from `hooks:` in workspace.yaml. A new check ships as log."""
    value = (config(ws).get('hooks') or {}).get(name) if isinstance(config(ws).get('hooks'), dict) else None
    return value if value in ('block', 'log', 'off') else default


def stats_lines(events, since='', asof=''):
    """What `event.py stats` prints first: the totals line a review file quotes. Every count is of sessions, never of
    ledger lines: a session that ended twice is one session, under its last end. The line names its own window and
    the moment it was counted, so any copy of the ledger can count it again."""
    asof = asof or (str(events[-1].get('ts', '')) if events else '')
    events = [e for e in events if str(e.get('ts', '')) <= asof and e.get('sid')]
    final, said = {}, lambda c: ', '.join(f'{k} {n}' for k, n in sorted(c.items())) or 'none'
    for e in events:
        if e.get('ev') == 'end' and str(e.get('ts', ''))[:10] >= since:
            final[e['sid']] = e
    started = {e['sid'] for e in events if str(e.get('ts', ''))[:10] >= since}
    stopped = {e['sid'] for e in events if e.get('ev') == 'block'} & set(final)
    outcomes = {}
    for e in final.values():
        outcomes[str(e.get('outcome'))] = outcomes.get(str(e.get('outcome')), 0) + 1
    people = {str(e['who']).casefold() for e in events if e.get('who') and e['sid'] in started}
    n = len(final)
    return [f"stats {'since ' + since if since else 'all dates'}, as of {asof or 'an empty ledger'}: {n} sessions ended "
            f'({said(outcomes)}), {len(stopped)} of {n} stopped at least once, {len(started - set(final))} still open, '
            f'by {len(people)} named people, counted by session']



MAX_CHECKPOINT_HOURS = 24 * 30


def checkpoints(cfg):
    """(hours, why) of a release agent's `checkpoints_hours`: the sorted hours after its window opens at which its checks are
    read; ([], None) when the definition names none; ([], why) when the list cannot be used."""
    raw = cfg.get('checkpoints_hours')
    if raw is None:
        return [], None
    if isinstance(raw, str):
        raw = [p for p in re.split(r'[\s,]+', raw.strip().strip('[]')) if p]
    elif not isinstance(raw, list):
        raw = [raw]
    try:
        hours = [float(h) for h in raw]
    except (TypeError, ValueError):
        return [], 'checkpoints_hours is a list of hours such as [1, 3, 24]'
    if not hours:
        return [], 'checkpoints_hours is empty: name at least one hour, or leave it out and use window_hours'
    if any(not 0 < h <= MAX_CHECKPOINT_HOURS for h in hours) or hours != sorted(set(hours)):
        return [], f'checkpoints_hours is hours above 0 and up to {MAX_CHECKPOINT_HOURS}, each larger than the one before'
    return hours, None
