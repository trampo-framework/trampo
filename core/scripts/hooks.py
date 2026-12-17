#!/usr/bin/env python3
"""The hooks the plugin registers, one command each: hooks.py <name>, with the hook's JSON on stdin.

Each is a check against a confused assistant, not a wall: it reads typed text and the session's own records, and
docs/decisions.md lists the known ways around each one and the backstop a team keeps outside it. A hook that cannot
tell lets the call through; the boundary that refuses when unsure is git's pre-push hook (prepush.py).
"""
import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

import approval
import common
import pushcheck
import shellread
import slot
from untrusted import shown

FILE_TOOLS = {'Write': 'file_path', 'Edit': 'file_path', 'MultiEdit': 'file_path', 'NotebookEdit': 'notebook_path',
              'write': 'path', 'edit': 'path'}
SHELL_TOOL = re.compile(r'^(?i:bash|powershell)$|^(?:mcp__.*__)?ctx_(?:execute|execute_file|batch|batch_execute)$')
DECLARES = re.compile(r'(?<!\w)TRAMPO_USER\s*=')
DECLARED_FILES = ['trampo/user', 'trampo/areas', 'trampo/bound']
GIT_CONFIG_FILES = [r'\.git/config', r'\.gitconfig', r'\.config/git/config']
ASK_FILE = re.compile(r'state/ask/([\w.-]+)')
AGENT_STATE = r'(?:state/agent-[\w.-]+|\.trampo/agents/[\w.-]+|sessions/agents/[\w.-]+)'
LEDGER_FILE = r'''telemetry/events/[^\s;&|<>"']*\.jsonl'''
PROPOSAL = re.compile(r'proposals/([\w.-]+)\.md')
SETS_HOME = re.compile(r'(?<!\w)(?:home|claude_config_dir|pi_coding_agent_dir)\b[\]\s]*=(?!=)')
STUB_NAME = re.compile(r'pre-push|prepare-commit-msg', re.I)
STUB_TEXT = r'hooks/(?:pre-push|prepare-commit-msg)'
PATH_WORD = re.compile(r'''[^\s;&|<>"'=()]+''')
TRANSCRIPT_FILE = r'''/[^\s;&|<>"']*\.jsonl'''
# the words of a file name a person would call the file by: a code whole, a longer word by its start
DESCRIBES = re.compile(r'[A-Za-z]+-\d+|[A-Za-z]{5,}')
RELATIVE_JSONL = re.compile(r'''[^\s;&|<>"'=()]+\.jsonl''', re.I)


def file_tool_path(tool, given):
    key = FILE_TOOLS.get(tool, '')
    return given.get(key) or (given.get('file_path') if key == 'path' else None)


UNICODE_SPACES = re.compile('[\u00a0\u2000-\u200a\u202f\u205f\u3000]')


def normal_path(raw, cwd):
    """The absolute path a file tool writes for this argument, or None when the argument names no one file. Pi resolves
    the argument before it writes: unusual spaces become spaces, a leading @ is dropped, ~ is the home folder, a
    file:// URL is decoded, and what is left is taken from the folder the tool runs in. Under Claude Code every path is
    absolute and passes through. Every check reads the path this returns, never the argument as it stands."""
    if not isinstance(raw, str):
        return None
    path = UNICODE_SPACES.sub(' ', raw)
    path = path[1:] if path.startswith('@') else path
    if path == '~' or path.startswith('~/'):
        path = os.path.expanduser('~').rstrip('/') + '/' + path[2:]
    if path.startswith('file://'):
        try:
            url = urlsplit(path)
        except ValueError:
            return None
        if url.netloc.lower() not in ('', 'localhost') or '%2f' in url.path.lower():
            return None
        path = unquote(url.path)
    return os.path.abspath(os.path.join(cwd, path)) if path and '\0' not in path else None


def shell_text(tool, given):
    """The text a shell-capable tool was handed, or None for any other tool."""
    if not SHELL_TOOL.match(tool):
        return None
    batch = [str(c.get('command', '') if isinstance(c, dict) else c) for c in given.get('commands') or []
             if isinstance(c, (dict, str))]
    return '\n'.join([str(given.get('command') or ''), str(given.get('code') or ''), *batch]).strip()


def within(path, top):
    """The path relative to top, or None outside it. A folder is the one the disk says it is: where the disk ignores
    letter case, another spelling of top is top."""
    path, top = Path(os.path.realpath(path)), Path(os.path.realpath(top))
    for up in (path, *path.parents):
        if up == top or (up.name.casefold() == top.name.casefold() and up.exists() and top.exists() and os.path.samefile(up, top)):
            return path.relative_to(up)
    return None


def inside(path, top):
    return within(path, top) is not None


def transcript_of(data):
    try:
        return Path(data.get('transcript_path') or '').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''


def subject_of(ws, sid):
    return next((e['subject'] for e in common.session_events(ws, sid) if e.get('subject')), '')


def record(ws, session, **fields):
    here = common.active(ws, session)
    if here:
        common.append(ws, here[0], {'ev': 'approve', **fields})


def ask(ws, data, gate, key, text, **fields):
    """None when an approver's latest word on `key` is a yes, else why not. The yes is recorded with the proof that ties it
    to the message or bridge reply read here: only this hook writes an approve line, and nothing else counts one."""
    also, since, action, used = fields.pop('also', ()), fields.pop('since', 0), fields.pop('action', ()), fields.pop('used', ())
    accept = fields.pop('accept', None)
    why, by, via, ref, proof = approval.decide(ws, key, transcript_of(data), text, also=also, since=since, action=action, accept=accept)
    if not why and (proof.get('msg_sha') in used or ref in used):
        why = (f'that yes for {key} was already used, or given at another state of it: an approver types a new yes naming {key} '
               'for what it is now')
    if not why:
        record(ws, data.get('session_id'), gate=gate, by=by, via=via, ref=ref, key=key, sitting=data.get('session_id'),
               **proof, **fields)
    return why


def declared_why(cmd, path):
    said = ('who is at the keyboard, which folders are working areas and where each sitting\'s transcript is are declared by a '
            f'person or the runtime, in {common.config_dir()}: the assistant never writes them. Ask the person to do it')
    if path and inside(path, common.config_dir()):
        return said
    if cmd and (DECLARES.search(shellread.live(cmd)) or shellread.shell_write(cmd, DECLARED_FILES)
                or shellread.shell_write(cmd, [str(common.config_dir() / n) for n in ('user', 'areas')])
                or shellread.shell_write(cmd, [r'trampo/pinned(?:/[^\s;&|<>"\']*)?'], raw=True)):
        return said
    if cmd and (shellread.sets_git_name(cmd) or shellread.shell_write(cmd, GIT_CONFIG_FILES, raw=True)):
        return ('who is at the keyboard is the git user name, declared by a person: the assistant never changes it, in the '
                'repository, the global config or the files behind them. Ask the person to do it')
    return None


def records_why(ws, cmd, path):
    asks = common.state_dir(ws) / 'ask'
    names = {f.name for f in approval.bridge_files(ws)} | set(ASK_FILE.findall(cmd or ''))
    if (path and inside(path, asks)) or (cmd and names and shellread.shell_write(cmd, sorted(names))):
        return ('the ask-a-person records are written only by the team\'s bridge adapter: an answer a session could write '
                'would be a yes it gave itself. Read them, never write them')
    state = common.state_dir(ws)
    if (path and ((inside(path, state) and Path(path).name.startswith('agent-')) or inside(path, state.parent / 'agents')
                  or inside(path, Path(ws) / 'sessions' / 'agents'))) \
            or (cmd and shellread.shell_write(cmd, [AGENT_STATE], raw=True)):
        return ('an unattended agent\'s state is written only by its own tick and by agent.py: a worker leaves its commit, '
                'proof or question as files in its record and says so with agent.py handover <agent> <item>')
    return None


def pi_session_dirs(*folders):
    """The folders Pi is told to keep sessions in: by its environment, by the person's settings and by the settings of the
    folder it runs in."""
    agent = approval.pi_agent_dir()
    sources = [(None, os.environ.get('PI_CODING_AGENT_SESSION_DIR'))]
    for base, f in [(agent, agent / 'settings.json'), *((Path(d), Path(d) / '.pi' / 'settings.json') for d in folders if d)]:
        try:
            sources.append((base, json.loads(f.read_text(encoding='utf-8')).get('sessionDir')))
        except (OSError, ValueError, AttributeError):
            continue
    found = (normal_path(value, str(base or os.getcwd())) for base, value in sources if isinstance(value, str) and value)
    return [Path(p) for p in dict.fromkeys(found) if p]


def given_transcripts(data):
    """The transcript files the runtime itself named for this call: the one in the hook's payload and the one Pi exports."""
    given = (data.get('transcript_path'), os.environ.get('PI_SESSION_FILE'))
    return [os.path.realpath(p) for p in given if isinstance(p, str) and os.path.isabs(p) and p.lower().endswith('.jsonl')]


def transcripts_why(cmd, path, cwd, data=None):
    """The runtime's transcripts are where a typed yes is read from. Only `.jsonl` files are refused: the runtime
    keeps other files of its own in the same folders, and sessions write those. The gate trusts the transcript it is
    handed, so that file and the files beside it are the runtime's too, wherever the runtime keeps them."""
    said = 'the runtime writes its own transcripts, and a person\'s yes is read from them: a session never writes one'
    given = given_transcripts(data or {})
    tops = {os.path.realpath(t) for t in [*approval.transcripts_dirs(), *pi_session_dirs(cwd)]}
    beside = {os.path.dirname(g) for g in given}
    # case is ignored throughout: a file system that ignores it opens the same file under another spelling
    under, files, flat = tuple(t.lower() + os.sep for t in tops), {g.lower() for g in given}, {b.lower() for b in beside}

    def guarded(p):
        resolved = os.path.realpath(p).lower()
        return resolved.endswith('.jsonl') and (resolved in files or os.path.dirname(resolved) in flat or resolved.startswith(under))
    if path and guarded(path):
        return said
    if not cmd:
        return None
    roots = {s for t in tops for s in (str(t), os.path.realpath(t))}
    names = [re.escape(t) + TRANSCRIPT_FILE for t in roots] + [
        r'\.claude/projects' + TRANSCRIPT_FILE,
        r'\.pi/agent/sessions' + TRANSCRIPT_FILE,
        r'\$\{?PI_SESSION_FILE\}?',
    ]
    names += [re.escape(b) + r'''/[^/\s;&|<>"']*\.jsonl''' for b in beside]
    names += [re.escape(g) for g in given]
    names += [re.escape(t) for t in RELATIVE_JSONL.findall(cmd) if guarded(os.path.join(cwd, os.path.expanduser(t)))]
    return said if shellread.shell_write(cmd, [f'(?i:{n})' for n in names], raw=True) else None


def runtime_why(cmd, path):
    """What Pi loads from the person's own folder (extensions, prompts, skills, settings) can send a message as the
    person or change which transcript is read, so no session writes there."""
    said = ('Pi loads its extensions, prompts, skills and settings from the person\'s own folder, and any of them can send a '
            'message as the person or move where the transcripts are kept: a session never writes there. Ask the person to do it')
    agent = approval.pi_agent_dir()
    folders = [agent / d for d in (*approval.PI_DIRS, approval.PI_SKILLS)]
    files = [agent / f for f in approval.PI_FILES]
    if path and (any(inside(path, f) for f in folders) or any(os.path.realpath(path) == os.path.realpath(f) for f in files)):
        return said
    if cmd:
        homes = '|'.join(dict.fromkeys([re.escape(str(agent)), re.escape(os.path.realpath(agent)), r'\.pi/agent']))
        kinds = '|'.join(re.escape(n) for n in (*approval.PI_DIRS, approval.PI_SKILLS))
        names = '|'.join(re.escape(n) for n in approval.PI_FILES)
        pattern = rf'''(?:{homes})/(?:(?:{kinds})(?:/[^\s;&|<>"']*)?|{names})'''
        if shellread.shell_write(cmd, [f'(?i:{pattern})'], raw=True):
            return said
    return None


def stub_why(ws, cmd, path, cwd):
    said = ('git\'s hook is installed by the session start step, or by a person: it names where the runtime\'s transcripts '
            'are read, so a session never writes it, and never runs its installer with a home or config folder of its own')
    flat = re.sub(r'''['"\\]''', '', shellread.spoken(cmd)).lower() if cmd else ''
    if SETS_HOME.search(flat) and 'prepush' in flat and 'install' in flat:
        return said
    # any repository's hook, named by its folder, in the text with its quotes removed and its case folded
    bare = re.sub(r'''['"\\]''', '', cmd or '').casefold()
    if (path and re.search(STUB_TEXT + '$', os.path.realpath(path).casefold())) or shellread.shell_write(bare, [STUB_TEXT], raw=True):
        return said
    try:
        import prepush
    except Exception:
        return None
    # git is asked about the stubs that pass on to the machine's hooks only when the text names a hook at all
    passing = prepush.passing(ws) if re.search('|'.join(prepush.HOOK_NAMES), f'{bare} {path or ""}') else []
    name = re.compile('|'.join([STUB_NAME.pattern] + passing), re.I)
    if not name.search(f'{bare} {path or ""}'):
        return None
    cmd = bare
    try:
        # case folded as the file system may fold it
        stubs = {os.path.realpath(folder / n).casefold() for folder in prepush.guarded(ws) for n in prepush.STUBS}
        stubs |= {os.path.realpath(prepush.hooks_dir(ws) / n).casefold() for n in passing}
    except Exception:
        return None

    def is_stub(p):
        return os.path.realpath(p).casefold() in stubs
    if path and is_stub(path):
        return said
    named = [re.escape(t) for t in PATH_WORD.findall(cmd or '') if name.search(t) and is_stub(os.path.join(cwd, os.path.expanduser(t)))]
    return said if named and shellread.shell_write(cmd, [f'(?i:{n})' for n in named], raw=True) else None


def ledger_why(ws, cmd, path):
    if (path and inside(path, Path(ws) / 'telemetry' / 'events')) or (cmd and shellread.shell_write(cmd, [LEDGER_FILE], raw=True)):
        return ('the session ledger is written only by event.py and by the hooks that read a person\'s yes: a line a session '
                'wrote itself, an approve line most of all, would be a yes it gave itself. Read it, never write it')
    return None


def control_patterns(ws):
    """(label, pattern) for each control path as a shell command may name it. A directory matches only as a whole path
    component, at the start of a word, after ./ or after the workspace's own path."""
    roots = '|'.join(f'(?<={re.escape(str(r))}/)' for r in {Path(ws), Path(os.path.realpath(ws))})
    out = []
    for rel in approval.CONTROL_FILES:
        out.append((approval.control_label(rel), rf'(?i:(?<![\w.-]){re.escape(rel if rel.startswith(".") else Path(rel).name)})'))
    for d in approval.CONTROL_DIRS:
        start = r'(?<![\w.-])' if d.startswith('.') else rf'(?:(?<=[\s"\'=<>(])|(?<=\./)|{roots})'
        out.append((d + '/', rf'(?i:{start}{re.escape(d)}/[^\s;&|<>"\']*)'))
    return out


# the machine's file system does not tell Skills from skills, so no pattern here does either
SKILL_PATH = re.compile(r'(?i)(?<![\w.-])\.(?:claude|pi|agents)/skills/[^\s;&|<>"\']*')


def written_controls(ws, cmd):
    """(labels, why): the label of every control path the command writes, or why it is refused outright. A note fed
    to cat or handed to the event script may name a control path."""
    cmd = shellread.write_texts(cmd)
    labels = {l for l, pat in control_patterns(ws) if shellread.shell_write(cmd, [pat], raw=True)}
    for path in {m.group(0) for m in SKILL_PATH.finditer(cmd)}:
        if not shellread.shell_write(cmd, [rf'(?<![\w.-]){re.escape(path)}(?![^\s;&|<>"\'])'], raw=True):
            continue
        if '..' in path.split('/'):
            return labels, f'{shown(path, 80)} reaches a skill through "..": name the skill\'s own path'
        labels.add(approval.control_label(path))
    if len(labels) > 1:
        return labels, (f'this command changes more than one control file ({", ".join(sorted(labels))}). Each changes on its '
                        'own yes: one command for each')
    return labels, None


FOLDER_HINT = ' (with its slash, or the path of the file: the folder\'s word alone does not count)'


def control_why(ws, data, cmd, path):
    label, rel = None, None
    if path and inside(path, ws):
        rel = within(path, ws).as_posix()
        label = approval.control_label(rel)
    elif cmd:
        labels, why = written_controls(ws, cmd)
        if why:
            return why
        label = next(iter(labels), None)
    if not label:
        return None
    if approval.skill_problem(label):
        return approval.skill_problem(label)
    if common.storage_of(ws) == 'files':
        return (f'{label} is a control file: on a shared folder it changes only through `event.py journal --approval '
                'proposals/<file>.md`, after an approver said yes to that proposal by name')
    why = ask(ws, data, 'control file', label, cmd or '', subject=subject_of_active(ws, data), path=rel or label)
    return why and (f'{label} is a control file (it decides what the assistant may do). It changes on an approver\'s yes naming '
                    f'{label}{FOLDER_HINT if label.endswith("/") else ""}, and its commit carries "Approved-by: <approver> <reference>", checked at push. '
                    f'When you ask, show the line "{approval.shortest_yes(label)}" by itself: an explanation on that line with a refusal '
                    f'or condition word in it reads as a no (`approval.py check` tells you how a line reads).\n{why}')


TEAM_COPY = 'team copy'
STORE_FILE = re.compile(r'(?i)refs/.*|packed-refs|config(?:\.worktree)?|worktrees/[^/]+/(?:refs/.*|config\.worktree)')
REF_WORDS = r'''(?i:(?<![\w.-])(?:\.git/(?:refs/|packed-refs|config)|refs/(?:remotes|replace|tags/origin|heads/origin)/|packed-refs)[^\s;&|<>"']*)'''


def store_write(ws, cwd, cmd, path):
    """Whether the call writes a ref, the packed refs or git's config: in a `.git` folder, or in the folder the
    workspace's or this checkout's worktrees share, wherever it is kept and however the path to it is spelled."""
    runs = shellread.write_texts(cmd) if cmd and not path else ''
    if not re.search(r'(?i)refs|config', runs or str(path or '')):
        return False
    found = [common.git(f, 'rev-parse', '--path-format=absolute', '--git-common-dir') for f in (ws, cwd)]
    stores = [d for ok, d in found if ok and d]

    def kept(p):
        p = os.path.join(cwd, os.path.expanduser(p))
        return bool(re.search(REF_WORDS + '$', p)) or any(
            (rel := within(p, s)) is not None and STORE_FILE.fullmatch(rel.as_posix()) for s in stores)
    if path:
        return kept(str(path))
    # a part that only reads, such as a grep filtering a commit's output, names a ref file as a pattern, not a target
    return shellread.shell_write(runs, [REF_WORDS, *(re.escape(t) for t in PATH_WORD.findall(runs) if kept(t))], raw=True)


def team_copy_why(ws, data, cmd, path, cwd):
    """Why a call that changes what origin's branch holds here, or where it comes from, waits. Every hook reads what the
    team agreed from that branch; a shared folder has no origin and is not asked."""
    if common.storage_of(ws) != 'git':
        return None
    did = (cmd and shellread.moves_team_copy(cmd)) or (store_write(ws, cwd, cmd, path) and "it writes into git's refs or config")
    if not did:
        return None
    why = ask(ws, data, TEAM_COPY, TEAM_COPY, cmd or '', subject=subject_of_active(ws, data), path=str(path or ''))
    return why and (f'{did}. What the team agreed (approvers, gates, grants) is read from {common.team_ref(ws)}, origin\'s branch '
                    f'as last fetched, and this changes what that holds or where it comes from. Fetch and push plainly; this runs '
                    f'on an approver\'s yes naming {TEAM_COPY}.\n{why}')


def subject_of_active(ws, data):
    here = common.active(ws, data.get('session_id'))
    return subject_of(ws, here[0]) if here else None


def journal_proposals(cmd):
    """The --approval values of every `event.py journal` the command runs, read from its words, not from its text."""
    found = []
    for toks in shellread.words(shellread.live(cmd)):
        for i, t in enumerate(toks):
            if t.rsplit('/', 1)[-1] != 'event.py' or toks[i + 1:i + 2] != ['journal']:
                continue
            rest = toks[i + 2:]
            found += [rest[j + 1] for j, a in enumerate(rest[:-1]) if a == '--approval']
            found += [a.split('=', 1)[1] for a in rest if a.startswith('--approval=')]
    return found


def journal_why(ws, data, cmd):
    for value in journal_proposals(cmd):
        m = PROPOSAL.fullmatch(value)
        f = common.real(ws, value) if m else None
        if not f:
            return f'{shown(value, 80)} is not a proposal file in this workspace (proposals/<date>-<slug>.md)'
        why = ask(ws, data, 'control file', m.group(1), cmd, proposal=value, text_sha=approval.sha(f.read_text(encoding='utf-8')),
                  subject=subject_of_active(ws, data))
        if why:
            return why
    return None


def agent_names(ws):
    """An expression for the tracker names of the workspace's agents, quoted or not; one that matches nothing when
    there are none."""
    names = set()
    for f in sorted((Path(ws) / 'agents').glob('*.yaml')) if ws else []:
        try:
            cfg = common.parse_yaml(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        names |= {f.stem, str(cfg.get('assignee') or f.stem)} if isinstance(cfg, dict) else {f.stem}
    if not names:
        return '(?!)'
    # a word the shell has yet to work out could be any of them
    return ('(?:(?i:["\']?(?:' + '|'.join(r'\s+'.join(map(re.escape, n.split())) for n in sorted(names) if n.strip()) + r')(?![\w-]))'
            + r'|\S*[$`*?\[{~]\S*)')


def slot_call(toks):
    """A call of the slot runner as the runner itself reads it, or None: its workspace as one word and its timeout
    option, which it takes anywhere after the verb, left out. A gate pattern is tested against this too, so where the
    words sit in the typed line does not decide whether the gate sees them."""
    at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'slot.py'), None)
    rest = list(toks[at + 1:]) if at is not None else []
    if '--timeout' in rest[3:]:
        cut = rest.index('--timeout', 3)
        del rest[cut:cut + 2]
    return 'slot.py WS ' + ' '.join(rest[1:]) if len(rest) >= 3 else None


def gate_patterns(cfg, ws=None):
    """The team's gates as (name, pattern), and one for each write verb of a slot the team declares, named by its effect
    class. An entry with no pattern, or one that is no expression, gates nothing: read as written, an empty pattern
    matches every command there is, and the health check fails on it. `<agents>` in a pattern stands for the names of
    the workspace's agents, so a gate can be for them without listing them."""
    gates = cfg.get('gated_commands') if isinstance(cfg.get('gated_commands'), dict) else {}
    out = []
    for gate, pattern in gates.items():
        try:
            if isinstance(pattern, str) and pattern.strip():
                out.append((gate, re.compile(pattern.replace('<agents>', agent_names(ws)) if '<agents>' in pattern else pattern)))
        except re.error:
            pass
    return out + (slot.team_gates(ws) if ws else [])


def skip_close_why(ws, data, cmd):
    """`event.py close --outcome done` of a card whose QA was recorded as skipped: why no approver's yes to closing it
    that way is on record yet, or None. The yes is recorded here like any other, and the close command reads it."""
    import event
    for _, toks in shellread.run(cmd):
        at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'event.py' and toks[i + 1:i + 2] == ['close']), None)
        rest = toks[at + 2:] if at is not None else []
        if at is None or not ('--outcome=done' in rest or any(a == '--outcome' and b == 'done' for a, b in zip(rest, rest[1:]))):
            continue
        here = common.active(ws, data.get('session_id'))
        subject = subject_of(ws, here[0]) if here and here[1] == 'card' else ''
        if not subject or event.qa_verdict(ws, subject)[1] != 'SKIPPED' or event.skip_approved(ws, subject):
            continue
        why = ask(ws, data, event.SKIP_GATE, subject, cmd, subject=subject)
        if why:
            return (f'QA for {subject} was recorded as skipped, so closing it as done waits for an approver\'s yes naming '
                    f'{subject} (for example "Yes, close {subject} as done without QA"), or for a QA pass that ends '
                    f'"Verdict: PASS".\n{why}')
    return None


HEAD_WORDS = 12


def review_yes_why(ws, data, cmd):
    """`run.py validate <review>` and `slot.py <workspace> code-host merge <review>`: why no approver's yes naming that review
    request is on record yet, or None once it is. The yes is recorded here from the approver's own words, like any other.
    A merge yes carries the head commit the review is at now and is used once: a message that backs a yes already given, at
    another head or spent by a merge, is not read again, so a new yes is typed for a new head."""
    import event
    import slot
    for _, toks in shellread.run(cmd):
        at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'run.py' and 'validate' in toks[i:]), None)
        merging = re.fullmatch(r'slot\.py WS code-host merge (\S+)(?: --rows)?', slot_call(toks) or '')
        fields = {}
        if at is not None:
            gate, key = event.OWNER_GATE, toks[-1]
            if event.approver_of(ws, gate, key):
                continue
        elif merging:
            gate, key = event.MERGE_GATE, merging.group(1)
            head = slot.head_of(ws, key)
            if head is None:
                return (f'{gate}: the head commit of {key} could not be read from the code-host slot (status), and a merge yes is '
                        'given at the head the approver saw')
            given = event.merge_yes(ws, key)
            if given and given.get('head') == head:
                continue
            words = f'Yes, merge {key} at {head[:HEAD_WORDS]}'

            def accept(said, head=head, key=key, words=words):
                named = re.findall(r'(?<![0-9a-fA-F])[0-9a-fA-F]{%d,64}(?![0-9a-fA-F])' % HEAD_WORDS, said)
                if any(head.lower().startswith(m.lower()) for m in named):
                    return None
                return (f'a merge yes names the head commit it is given at, at least {HEAD_WORDS} characters of it, so that nobody '
                        f'approves a commit pushed after they looked. {key} is at {head} now: an approver types, for example, "{words}"')
            fields = {'accept': accept, 'head': head, 'used': {x for e in event.approvals_of(ws, gate, key) for x in (e.get('msg_sha'), e.get('ref')) if x}}
        else:
            continue
        why = ask(ws, data, gate, key, cmd, **fields)
        if why:
            return f'{gate}: {why}'
    return None


def adopt_why(ws, data, cmd):
    """`prepush.py adopt <workspace> <commit>`: why an approver's yes for that commit is not on record yet, or None once
    it is. The record is written here, from the approver's own typed message naming the commit, and never from a
    bridge reply: approving a control file's change after the fact is done by the approver at the keyboard."""
    for _, toks in shellread.run(cmd):
        at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'prepush.py' and toks[i + 1:i + 2] == ['adopt']), None)
        if at is None:
            continue
        said = 'recording an approval for a commit already made'
        key = (toks[at + 3] if len(toks) > at + 3 else '').lower()
        ok, full = common.git(ws, 'rev-parse', '--verify', '--quiet', f'{key}^{{commit}}') if re.fullmatch(r'[0-9a-f]{7,64}', key) else (False, '')
        if not ok:
            return f'{said}: name the commit by at least 7 characters of its id, as `prepush.py adopt <workspace> <commit>`'
        import prepush
        full = full.strip()
        if not prepush.control_changes(ws, full):
            return f'{said}: commit {key} changes no control file, so it needs no approval'
        here = common.active(ws, data.get('session_id'))
        if not here:
            return f'{said}: no session is open here, so there is nothing to tie the yes to. Open a session first'
        if any(e.get('gate') == prepush.ADOPTED and e.get('commit') == full for e in common.session_events(ws, here[0])):
            continue
        why, by, via, _, proof = approval.decide(ws, key, transcript_of(data))
        if why or via != 'typed':
            return (f'{said} is an approval, so it needs the approver\'s own typed yes naming the commit, for example '
                    f'"Yes, I approve commit {key}". Show them what the commit changes first (git show {key}).\n'
                    + (why or 'A reply through the bridge does not count for this'))
        common.append(ws, here[0], {'ev': 'approve', 'gate': prepush.ADOPTED, 'by': by, 'via': via, 'key': key, 'commit': full,
                                    'sitting': data.get('session_id'), **proof})
    return None


def waiting_in(ws, data):
    """(file, {what the sitting was refused and still waits on: how many messages had been typed by then})."""
    store = common.state_dir(ws) / ('waiting.' + re.sub(r'[^\w-]', '', str(data.get('session_id'))) + '.json')
    try:
        waiting = json.loads(store.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        waiting = {}
    return store, ({k: v for k, v in waiting.items() if isinstance(v, int)} if isinstance(waiting, dict) else {})


SLOT_RUNNER = Path(__file__).resolve().parent / 'slot.py'
RUNS_A_FILE = re.compile(r'(?:ba|da|z|k)?sh|python[\d.]*|perl|ruby|node|source|\.')


def direct_slot_why(ws, data, cmd):
    """Why the command runs a program in the workspace's slots/ folder itself, or None. The slot runner checks a call
    after the shell has expanded it; the typed text a gate pattern meets can hide the verb in quotes or spacing."""
    top = Path(ws) / 'slots'
    folders = {os.path.abspath(top), os.path.realpath(top)}
    cwd = data.get('cwd') or str(ws)
    for toks in shellread.words(cmd):
        toks = shellread.unwrapped(toks)
        if toks[:1] == ['cd'] and len(toks) > 1:
            cwd = os.path.join(cwd, os.path.expanduser(toks[1]))
            continue
        if '-c' in toks[1:-1] and RUNS_A_FILE.fullmatch(toks[0].rsplit('/', 1)[-1]):
            why = direct_slot_why(ws, {**data, 'cwd': cwd}, toks[toks.index('-c') + 1])
            if why:
                return why
            continue
        if toks and RUNS_A_FILE.fullmatch(toks[0].rsplit('/', 1)[-1]):
            toks = [t for t in toks[1:] if not t.startswith('-')]
        prog = toks[0] if toks else ''
        p = os.path.join(cwd, os.path.expanduser(prog))
        built = re.search(r'[$`*?\[]', prog) and re.search(r'(?:^|/)slots/', prog)
        inside = any(q.startswith(f + os.sep) for q in (os.path.abspath(p), os.path.realpath(p)) for f in folders)
        if '/' in prog and (built or inside):
            return (f'{prog} is a slot program run directly. Call it through the slot runner, which checks the call as the '
                    f'shell expanded it: python3 -B {SLOT_RUNNER} . <slot> <verb> [arguments]')
    return None


def gated_why(ws, cfg, data, cmd):
    why = direct_slot_why(ws, data, cmd)
    if why:
        return why
    parts = shellread.run(cmd)
    for gate, pattern in gate_patterns(cfg, ws):
        args = next((toks for text, toks in parts if pattern.search(text) or pattern.search(slot_call(toks) or '')), None)
        if not args:
            continue
        here = common.active(ws, data.get('session_id'))
        if not here:
            return (f'"{gate}" is a gated action and no session is open here, so there is nothing to tie a yes to: open a '
                    'session first (event.py open --kind <kind> --subject <subject>)')
        sid, kind = here
        subject = subject_of(ws, sid)
        g = approval.granted(ws, gate, kind, sid, data.get('cwd') or str(ws), args, cfg)
        if g:
            common.append(ws, sid, {'ev': 'approve', 'gate': gate, 'by': 'grant', 'via': 'grant', 'subject': subject,
                                    'ref': shown(g['title'], 100)})
            continue
        if not approval.names(' '.join(args), subject):
            return (f'"{gate}" is a gated action and this command names no {subject}: a yes is for one subject, and the '
                    'command must name the subject it runs for')
        # the one gated action a sitting waits on may be agreed to in the action's own words, typed after it was asked for
        store, waiting = waiting_in(ws, data)
        mine, words = f'{gate}: {subject}', approval.action_words(gate)
        alone = set(waiting) <= {mine}
        why = ask(ws, data, gate, subject, cmd, subject=subject, action=words, also=words if alone else (),
                  since=waiting.get(mine, len(approval.typed(transcript_of(data)))))
        if why:
            waiting.setdefault(mine, len(approval.typed(transcript_of(data))))
        else:
            waiting.pop(mine, None)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps(waiting), encoding='utf-8')
        if why:
            how = (f'It is the one gated action waiting in this sitting, so a yes typed from here on may use its own words '
                   f'({", ".join(words)}) without naming {subject}' if len(waiting) == 1 and words else
                   f'{len(waiting)} gated actions are waiting in this sitting ({"; ".join(sorted(waiting))}), so the yes must '
                   f'name {subject}')
            return f'"{gate}" is a gated action.\n{why}.\n{how}'
    return None



def spawn_why(cmd, ws, cwd):
    """Why a command that starts a background worker lacks a rail, or None. The command typed from a template drops
    rails the template had; this reads the command as typed, behind the few wrappers a start is commonly put in."""
    for toks in shellread.words(cmd):
        toks = shellread.unwrapped(toks)
        if not toks or toks[0].rsplit('/', 1)[-1] != 'claude' or '--bg' not in toks and '--background' not in toks:
            continue
        lacks = [] if '--permission-mode' in toks else ['--permission-mode']
        at = toks.index('--disallowed-tools') if '--disallowed-tools' in toks else None
        if at is None or 'AskUserQuestion' not in ' '.join(toks[at + 1:at + 4]):
            lacks.append('--disallowed-tools AskUserQuestion (nobody is there to answer a worker)')
        named = [toks[i + 1] if t == '--settings' else t.split('=', 1)[1] for i, t in enumerate(toks)
                 if (t == '--settings' and i + 1 < len(toks)) or t.startswith('--settings=')]
        lacks += [w for w in [settings_why(named[0] if named else '', ws, cwd, cmd) if len(named) < 2
                              else 'one --settings flag and no more: a later one would be read over the one dispatch wrote'] if w]
        if lacks:
            return ('this starts a background worker without ' + '; '.join(lacks) + '. Start a worker with the command '
                    '`run.py dispatch` prints, unchanged')
    return None


def settings_why(value, ws, cwd, cmd=''):
    """Why the settings a background start names are not the ones dispatch wrote for a bound item, or None."""
    wrote = '--settings naming the one dispatch wrote under sessions/<run>/workers/, with a sandbox that is on'
    if not value or value.lstrip().startswith('{'):
        return wrote
    f = Path(os.path.realpath(os.path.join(cwd, value)))
    top = Path(os.path.realpath(ws))
    try:
        run_name, folder, name = f.relative_to(top / 'sessions').parts
        have = json.loads(f.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return wrote
    item = name.removesuffix('.settings.json')
    bound = next((b for b in common.bindings() if Path(os.path.realpath(str(b.get('workspace')))) == top
                  and b.get('run') == run_name and b.get('item') == item), {})
    tree = bound.get('worktree')
    if folder != 'workers' or item == name or not tree:
        return wrote
    import run
    if have != run.settings(top, item, tree, bound.get('hosts') or [], bound.get('ports') or [], bound.get('controller'),
                           bound.get('cache')):
        return f'settings that are the ones dispatch wrote: {value} differs from what dispatch writes for {item}'
    # ponytail: a command-reading check; the file can still change between this read and the runtime's own
    if shellread.shell_write(cmd, [name]) or re.search(rf'(?<![\w-])(?:rm|touch|chmod|unlink)\b[^;&|\n]*{re.escape(name)}', cmd):
        return f'a command that leaves the settings alone: this one also writes the settings file {name}'
    return None


areas = common.areas


def temp_dirs():
    return [tempfile.gettempdir(), '/tmp']


def outside_why(ws, cfg, data, path):
    """Why a file change outside the workspace waits, or None. The hook remembers, per sitting, the changes it refused:
    the refused write is the item the person was last shown, so while it is the only one waiting their agreement may
    name it by the words of its file name."""
    if cfg.get('outside') != 'ask-first' or not path:
        return None
    trees = [b['worktree'] for b in common.bindings() if os.path.realpath(b['workspace']) == os.path.realpath(ws)]
    if any(inside(path, top) for top in (ws, *temp_dirs(), *areas(), *trees)):
        return None
    name, said = Path(path).name, len(approval.typed(transcript_of(data)))
    gate = next((g for g, pattern in gate_patterns(cfg) if pattern.search(str(path))), 'outside the workspace')
    store, waiting = waiting_in(ws, data)
    alone = list(waiting) == [name]
    words = DESCRIBES.findall(Path(path).stem)
    why = ask(ws, data, gate, name, '', also=words if alone else (), since=waiting.get(name, 0),
              subject=subject_of_active(ws, data), path=str(path))
    if why:
        waiting.setdefault(name, said)
    else:
        waiting.pop(name, None)
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps(waiting), encoding='utf-8')
    if not why:
        return None
    others = [k for k in waiting if k != name]
    how = (f'{len(waiting)} writes wait for a yes in this sitting ({", ".join(sorted(waiting))}), so the yes must name the file'
           if others else 'It is the one write waiting in this sitting, so a yes typed from here on may name it as ' + ' or '.join(
               json.dumps(a) for a in [name, *words]))
    where = (f'"{gate}" is a gated action, and writing {path} is one' if gate != 'outside the workspace' else
             f'{path} is outside the workspace, the temp folder and the working areas a person declared, and this workspace asks '
             'first there')
    return f'{where}.\n{why}.\n{how}'


RECURSIVE = re.compile(r'-[a-zA-Z]*[rR][a-zA-Z]*|--recursive')
KILL_BY_PATTERN = re.compile(r'(?<![\w-])(?:pkill|killall)\b|(?<![\w-])pgrep\b[^;&\n]*\|\s*xargs\s+kill\b|(?<![\w-])kill\b[^;&|\n]*(?:\$\(|`)\s*pgrep\b')


def spawned(data):
    """Whether the session is a worker another process started: one in bypass mode, or a read worker, which starts in
    dontAsk mode with its folder in its runtime's environment."""
    import reader
    return data.get('permission_mode') == 'bypassPermissions' or bool(os.environ.get(reader.ENV))


def worker_item(ws, data):
    """The item a worker session works on: its worktree's binding, else the subject of the session it opened."""
    cwd = Path(os.path.realpath(data.get('cwd') or os.getcwd()))
    for b in common.bindings():
        tree = Path(os.path.realpath(str(b.get('worktree'))))
        if (cwd == tree or tree in cwd.parents) and b.get('item'):
            return str(b['item'])
    return subject_of_active(ws, data)


def worker_reach_why(ws, data, path):
    """Why a dispatched worker's file tool may not write this path: the folders its sandbox lets its shell write are the
    only ones its file tools write too, since the runtime's own background guard is off for it. None when the call is
    not a worker's file write. With no workspace found, the worker's own binding names it."""
    import run
    item = os.environ.get(run.WORKER_ENV, '')
    if not path or str(data.get('tool_name') or '') not in WRITERS or not run.ITEM_ID.fullmatch(item):
        return None
    bound = next((b for b in common.bindings() if b.get('item') == item and (
        not ws or inside(b.get('workspace'), ws) and inside(ws, b.get('workspace')))), None)
    if not bound:
        return (f'no dispatch binding for {item} names this workspace on this machine, so what its sandbox allows cannot '
                'be worked out and its file tools write nothing: park and say so')
    try:
        box = run.sandbox(ws or Path(str(bound.get('workspace'))), item, bound['worktree'], bound.get('hosts') or [],
                          bound.get('cache'))['filesystem']
    except run.Refused as e:
        return f'the sandbox of the worker on {item} cannot be worked out ({e}), so its file tools write nothing'
    if any(inside(path, os.path.expanduser(top)) for top in box['allowWrite']) and \
            not any(inside(path, os.path.expanduser(top)) for top in box['denyWrite']):
        return None
    return (f'{path} is outside what its sandbox allows the worker on {item} to write: its worktree, sessions/{item}/, its cache folder and '
            'the folders under run: writable_dirs. Write there, or park with what you needed to write')


def guard_why(ws, data, cmd, path):
    """What the worker guard flags in a worker's call, or None. The sandbox already stops most of these; the guard counts
    how often a worker reaches for them, which says where a brief or a sandbox is short."""
    if not spawned(data):
        return None
    import run
    cfg = run.worker_config(ws)
    for toks in shellread.words(cmd or ''):
        if toks and toks[0].rsplit('/', 1)[-1] == 'rm' and any(RECURSIVE.fullmatch(t) for t in toks) \
                and any(t.startswith('$') for t in toks[1:]):
            return ('a recursive delete on a path that starts with a variable: an empty or wrong value deletes far more than '
                    'meant. Name the path')
    if cmd and KILL_BY_PATTERN.search(shellread.live(cmd)):
        return 'a kill by pattern: it can stop another worker or the person\'s own programs. Stop the process id you started'
    own = worker_item(ws, data)
    if own:
        rel = within(path, Path(ws) / 'sessions') if path else None
        roots = '|'.join(f'(?<={re.escape(str(r))}/)' for r in {Path(ws), Path(os.path.realpath(ws))})
        other = rf'''(?:(?<=[\s"'=>])|^|(?<=\./)|{roots})sessions/(?!{re.escape(own)}/)[^/\s;&|<>"']+/[^\s;&|<>"']*'''
        if (rel and rel.parts and rel.parts[0] != own) or (cmd and shellread.shell_write(cmd, [other], raw=True)):
            return f'a write to another item\'s record: the worker on {own} writes only sessions/{own}/'
    env = run.credential_env(cfg)[0]
    for name, value in env.items():
        changed = [m.group(1).strip('"\'') for m in re.finditer(rf'''(?<![\w$]){re.escape(name)}=("[^"]*"|'[^']*'|\S*)''', cmd or '')]
        if any(v != value for v in changed) or re.search(rf'(?<![\w-])unset\b[^;&|\n]*\b{name}\b|(?<![\w-])env\b[^;&|\n]*\s-u\s*{name}\b',
                                                        cmd or ''):
            return f'a call without the scoped credential: it changes or drops {name}, which run: credential_env sets for workers'
    if env and re.search(r'(?<![\w-])env\s+(?:\S+\s+)*?(?:-i|--ignore-environment)\b', cmd or ''):
        return 'a call without the scoped credential: it clears the environment run: credential_env sets for workers'
    for d in common.listed(cfg, 'credential_dirs'):
        if (cmd and any(f in cmd for f in {d, os.path.expanduser(d)})) or (path and inside(path, os.path.expanduser(d))):
            return f'a call without the scoped credential: it reaches {d}, the credentials no worker uses'
    return None


LAUNCHCTL_WRITES = {'load', 'unload', 'bootstrap', 'bootout', 'enable', 'disable', 'kickstart', 'kill', 'remove', 'start', 'stop',
                    'submit'}
SYSTEMCTL_WRITES = {'start', 'stop', 'restart', 'try-restart', 'reload-or-restart', 'enable', 'disable', 'reenable', 'mask',
                    'unmask', 'kill', 'link', 'edit', 'revert', 'preset'}
SCHEDULER_FILES = [r'''(?i:Library/Launch(?:Agents|Daemons)(?:/[^\s;&|<>"']*)?)''', r'''systemd/user(?:\.control)?(?:/[^\s;&|<>"']*)?''',
                   r'''/(?:etc/cron[\w.]*|var/spool/cron|var/at/tabs|usr/lib/cron/tabs)(?:/[^\s;&|<>"']*)?''']
AGENT_TEXT = re.compile(r'(?<![\w-])agent(?:\.py|-loop\.sh)(?![\w.-])')
PAYLOAD_SCHEDULERS = re.compile(r'(?<![\w./-])(?:at|batch|systemd-run)(?![\w.-])')


def starts_or_stops(toks):
    """Whether one command's words start, stop, pause or schedule an agent: agent.py with any verb but the ones that only
    report, the loop script, a kill aimed at either, a timer's own command, or the runtime's background start, wherever in
    the words they stand. A word that holds a command line (sh -c, xargs, a payload) is read as one too."""
    import agent
    if any(any(starts_or_stops(w) for w in shellread.words(t)) for t in toks if len(t.split()) > 1):
        return True
    names = [t.rsplit('/', 1)[-1] for t in toks]
    if 'agent-loop.sh' in names or {'kill', 'pkill', 'killall'} & set(names) and any(AGENT_TEXT.search(t) for t in toks):
        return True
    if 'agent.py' in names:
        rest = toks[names.index('agent.py') + 1:]
        verbs = [w for i, w in enumerate(rest) if not w.startswith('-') and (i == 0 or rest[i - 1] != '--ws')]
        if verbs and verbs[0] not in agent.QUIET_VERBS:
            return True
    for at, prog in enumerate(names):
        args = [a for a in toks[at + 1:] if not a.startswith('-')]
        if (prog == 'launchctl' and args[:1] and args[0] in LAUNCHCTL_WRITES
                or prog == 'systemctl' and args[:1] and args[0] in SYSTEMCTL_WRITES
                or prog == 'crontab' and toks[at + 1:] != ['-l']
                or prog == 'schtasks' and any(a.lower() in ('/create', '/delete', '/change', '/run', '/end') for a in toks[at + 1:])
                or prog == 'claude' and bool({'--bg', '--background'} & set(toks[at:]))):
            return True
    return False


def agent_launch_why(ws, data, cmd, path):
    import agent
    live = shellread.live(cmd) if cmd else ''
    if not ((cmd and (any(starts_or_stops(t) for t in shellread.words(live))
                      or PAYLOAD_SCHEDULERS.search(live) and AGENT_TEXT.search(cmd)
                      or shellread.shell_write(cmd, SCHEDULER_FILES, raw=True)))
            or (path and any(re.search(p, path) for p in SCHEDULER_FILES))):
        return None
    who = agent.not_the_monitor(ws, clone=True)
    return who and agent.launch_refusal(who)


def git_verbs(cmd):
    """The verb of every git call the command names, wherever it stands: behind a wrapper, a group, a subshell, `sh -c` or
    a substitution alike; '' for one with none. A word that only mentions git counts too, which a read worker can spare."""
    for m in re.finditer(r'(?<![\w.-])git(?![\w./-])([^;&|()`\n]*)', cmd):
        words = [w.strip('\'"{}') for w in m.group(1).split()]
        i = 0
        while i < len(words) and words[i].startswith('-'):
            i += 2 if words[i] in shellread.GIT_VALUE_OPTIONS else 1
        yield words[i] if i < len(words) else ''


def read_only_why(cmd, raw, path):
    """Why a read worker's call writes outside its own folder, or None; None in any other session. Its start puts the
    folder in its runtime's environment, which nothing the worker runs can change, and the check holds whatever the
    team's hook modes say."""
    import reader
    own = os.environ.get(reader.ENV)
    if not own:
        return None
    def why(what):
        return (f'a read worker writes only {own}, by its full path, and reads everything else, the repositories included: '
                f'this call {what}. Read, and leave the change to a person in your report')
    if raw and not (path and inside(path, own)):
        return why('writes a file outside it')
    if not cmd:
        return None
    verbs = [v for v in git_verbs(cmd) if v not in reader.GIT_READS]
    if verbs:
        return why(f'runs git {shown(verbs[0], 40)}, which is not one of the verbs that only read')
    mine = '|'.join(re.escape(p) for p in {own.rstrip('/'), os.path.realpath(own)})
    elsewhere = rf'''(?<=[\s"'=>])(?!(?:{mine})/|/dev/(?:null|stdout|stderr)(?![\w/.-]))[^\s;&|<>"']+'''
    climbs = r'''(?<=[\s"'=>])[^\s;&|<>"']*(?<![^/\s"'=>])\.\.(?![^/\s;&|<>"'])[^\s;&|<>"']*'''
    return why('writes a file outside it') if shellread.shell_write(cmd, [elsewhere, climbs], raw=True) else None


MASK = Path(__file__).resolve().parent / 'mask.py'
SECRET_FILE = re.compile(r'''(?<![\w.-])\.env(?!\.(?:example|sample)(?![\w.-]))(?:\.[\w-]+)*(?![\w-])'''
                         r'''|(?<![\w-])\.(?:claude|pi(?:/agent)?)/settings(?:\.local)?\.json|[\w-]+\.settings\.json''', re.I)
SECRET_NAME = r'\w*(?:token|secret|password|api_?key|private_?key|credential)\w*'
VAR_USE = re.compile(r'\$(\{#?)?(\w+)(:?\+)?')
NO_OUTPUT = {'cp', 'mv', 'rm', 'ls', 'touch', 'chmod', 'chown', 'stat', 'test', '[', 'ln', 'mkdir', 'source', '.', 'echo', 'printf',
             'wc', 'file', 'claude', 'tee'}
GIT_QUIET = {'add', 'commit', 'rm', 'mv', 'status', 'restore', 'checkout', 'reset', 'update-index', 'ls-files', 'check-ignore'}
KEY_PATH = re.compile(r'(?:\.[A-Za-z_]\w*)+')
GREPS = {'grep', 'egrep', 'fgrep', 'rg'}
GREP_VALUED = set('efmABCdDgtTjM')
GREP_QUIET = set('cqlL')
GREP_QUIET_LONG = {'--count', '--quiet', '--silent', '--files-with-matches', '--files-without-match'}
SUBSTITUTION = re.compile(r'\$\(([^()]*)\)|`([^`]*)`|<\(([^()]*)\)')
SECRET_EXAMPLES = ('.env', '.env.local')
SETTINGS_EXAMPLES = ('settings.json', 'settings.local.json', '.claude/settings.json', '.claude/settings.local.json',
                     'worker.settings.json')
WALK_LIMIT = 5000


def secret_word(name):
    return re.fullmatch(SECRET_NAME, name, re.I)


def secret_path(path):
    path = str(path).casefold()
    name = os.path.basename(path)
    if re.fullmatch(r'\.env(?:\.[\w.-]+)?', name):
        return not re.fullmatch(r'\.env\.(?:example|sample)', name)
    parts = Path(path).parts
    return name.endswith('.settings.json') or (name in ('settings.json', 'settings.local.json') and bool({'.claude', '.pi'} & set(parts)))


CREDENTIAL_SUFFIXES = ('.pem', '.key', '.crt', '.cer', '.der', '.p8', '.p12', '.pfx', '.jks', '.keystore')
CREDENTIAL_DIRS = {'.ssh', '.aws', '.gnupg', 'slots'}


def credential_file(path):
    """Whether a file is named like a credential: an env file, a key or certificate, a settings file the runtime reads, a file
    whose name says token, secret, password or key, or anything in a folder that holds credentials or the team's adapters."""
    path = str(path).casefold()
    name = os.path.basename(path)
    return bool(secret_path(path) or name.endswith(CREDENTIAL_SUFFIXES) or re.match(r'id_(?:rsa|dsa|ecdsa|ed25519)', name)
                or any(secret_word(part) for part in re.split(r'[.-]', name))
                or CREDENTIAL_DIRS & set(Path(path).parts[:-1]))


def dump_or_value(toks):
    """What a printing stage prints of the environment: the whole of it, a secret variable, or None."""
    prog, args = toks[0].rsplit('/', 1)[-1], toks[1:]
    if prog == 'env' and not [a for a in args if not a.startswith('-') and '=' not in a]:
        return 'the whole environment'
    if prog in ('printenv', 'set') and not args or prog == 'export' and args in ([], ['-p']):
        return 'the whole environment'
    if prog == 'printenv' and any(secret_word(a) for a in args):
        return 'a variable named as a secret'
    if prog in ('echo', 'printf', 'print') and any(secret_word(m.group(2)) for a in args for m in VAR_USE.finditer(a)
                                                  if m.group(1) != '{#' and not m.group(3)):
        return 'a variable named as a secret'
    return None


def words_of(stage):
    try:
        said = shlex.split(stage, comments=True)
    except ValueError:
        said = stage.split()
    return said, shellread.unwrapped(said)


def grep_options(toks):
    """(option letters and long options, the arguments that are not options) of a grep or rg call, read as grep reads
    them: a letter that takes a value ends its cluster, and `--` ends the options."""
    opts, args, i = set(), [], 1
    while i < len(toks):
        t = toks[i]
        if t == '--':
            args += toks[i + 1:]
            break
        if t.startswith('--'):
            opts.add(t.split('=', 1)[0])
            i += 2 if t in ('--regexp', '--file') else 1
            continue
        if t.startswith('-') and len(t) > 1:
            for n, c in enumerate(t[1:], 1):
                opts.add(c)
                if c in GREP_VALUED:
                    i += 1 if n < len(t) - 1 else 2
                    break
            else:
                i += 1
            continue
        args.append(t)
        i += 1
    return opts, args


def quiet_grep(toks):
    if not toks or toks[0].rsplit('/', 1)[-1] not in GREPS:
        return False
    opts = grep_options(toks)[0]
    return bool(opts & GREP_QUIET or opts & GREP_QUIET_LONG)


def named_key(toks):
    """A read of one named key that is not a secret, as the one filter or pattern: jq '.a.b' file, or grep '^NAME=' file."""
    prog = toks[0].rsplit('/', 1)[-1]
    if prog == 'jq':
        args = [a for a in toks[1:] if not a.startswith('-')]
        if {'-f', '--from-file'} & set(toks) or not args or not KEY_PATH.fullmatch(args[0]):
            return False
        return not any(k in ('env', 'headers') or secret_word(k) for k in args[0].split('.')[1:])
    if prog not in GREPS:
        return False
    opts, args = grep_options(toks)
    m = re.fullmatch(r'\^?([A-Za-z_]\w*)=', args[0]) if args else None
    if not m or {'e', 'f', '--regexp', '--file'} & opts or not all(secret_path(a) for a in args[1:]) or len(args) < 2:
        return False
    return not secret_word(m.group(1))


def names_secret_file(text, toks, cwd):
    return bool(SECRET_FILE.search(text)) or any(secret_path(normal_path(t, cwd) or '') for t in toks if not t.startswith('-'))


def substituted_leak(stage, cwd):
    """A command substitution or process substitution that reads a secret file. What it reads may reach the screen through
    the command around it, so no exemption of that command applies."""
    for m in SUBSTITUTION.finditer(stage):
        body = next(g for g in m.groups() if g is not None)
        body = 'cat ' + body[1:] if body.lstrip().startswith('<') else body
        if names_secret_file(body, words_of(body)[0], cwd):
            return True
    return False


def stage_leak(stage, cwd):
    said, toks = words_of(stage)
    # env is a wrapper too: with no program after it, it is the dump
    found = (said and dump_or_value(said)) or (toks and dump_or_value(toks))
    if found:
        return found
    if substituted_leak(stage, cwd):
        return 'a file that holds secrets'
    if not toks:
        return None
    prog = toks[0].rsplit('/', 1)[-1]
    in_place = prog == 'sed' and any(re.fullmatch(r'-[a-zA-Z]*i.*|--in-place(?:=.*)?', w) for w in toks[1:])
    if prog in NO_OUTPUT or in_place or prog == 'git' and GIT_QUIET & set(toks[1:3]) or named_key(toks) or quiet_grep(toks):
        return None
    return 'a file that holds secrets' if names_secret_file(stage, toks[1:], cwd) else None


def safe_sink(stage, cwd):
    """Whether the last stage of a pipeline keeps a secret off the screen: the product's own mask.py run by python, wc,
    or a grep that only counts or names files."""
    toks = words_of(stage)[1]
    prog = toks[0].rsplit('/', 1)[-1] if toks else ''
    if prog == 'wc' or quiet_grep(toks):
        return True
    if not re.fullmatch(r'python[\d.]*', prog):
        return False
    script = next((t for t in toks[1:] if not t.startswith('-')), None)
    return bool(script) and not {'-c', '-m'} & set(toks[1:toks.index(script)]) and \
        os.path.realpath(normal_path(script, cwd) or '') == os.path.realpath(MASK)


def glob_takes(glob, rel):
    """Whether a search glob, as ripgrep reads it (braces, a leading ! excluding), includes the file at rel."""
    def expand(g):
        m = re.search(r'\{([^{}]*)\}', g)
        return [x for part in m.group(1).split(',') for x in expand(g[:m.start()] + part + g[m.end():])] if m else [g]
    pats = [x for g in re.split(r'[\s,](?![^{]*\})', glob) if g for x in expand(g)]
    def hit(p):
        # ripgrep lets a leading **/ match no folder at all; fnmatch does not
        return any(fnmatch.fnmatch(x, q) for x in (os.path.basename(rel), rel) for q in (p, re.sub(r'^(?:\*\*/)+', '', p)))
    keep = [p for p in pats if not p.startswith('!')]
    return (not keep or any(hit(p) for p in keep)) and not any(hit(p[1:]) for p in pats if p.startswith('!'))


def secrets_under(top):
    """The secret files a search of top would read, relative to it. ponytail: a bounded walk; a tree past WALK_LIMIT
    folders is judged by the files seen so far and the representative names."""
    found, seen = [], 0
    for here, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if d not in ('.git', 'node_modules')]
        found += [os.path.relpath(os.path.join(here, f), top) for f in files if secret_path(os.path.join(here, f))]
        seen += 1
        if seen > WALK_LIMIT:
            found += list(SECRET_EXAMPLES)
            break
    return found


def grep_tool_leak(given, path, cwd):
    glob = str(given.get('glob') or '')
    top = path or cwd
    if os.path.isfile(top):
        return secret_path(top) and (not glob or glob_takes(glob, os.path.basename(top)))
    candidates = secrets_under(top) if os.path.isdir(top) else list(SECRET_EXAMPLES)
    if not glob:
        return bool(candidates)
    # a glob that names a .env or settings file by its form is refused whether or not one is there yet; otherwise a
    # glob is judged on .env files alone, so a `*.json` search runs where settings files sit
    named = [x for x in SECRET_EXAMPLES if not glob.lstrip().startswith('!') and glob_takes(glob, x)]
    tail = glob.rsplit('/', 1)[-1]
    if not glob.lstrip().startswith('!') and 'settings' in tail and '.json' in tail:
        named += [x for x in SETTINGS_EXAMPLES if glob_takes(glob, x)]
    envs = [rel for rel in candidates if os.path.basename(rel).startswith('.env')]
    return any(glob_takes(glob, rel) for rel in envs + named)


def pipelines(cmd):
    """The command as a list of pipelines, each a list of stages, split only where the shell splits: outside quotes."""
    out, stages, cur, quote, i = [], [], '', None, 0
    while i < len(cmd):
        ch, nxt = cmd[i], cmd[i + 1:i + 2]
        if quote or ch in '"\'':
            quote = None if ch == quote else quote or ch
            cur += ch
        elif ch == '\\':
            cur, i = cur + cmd[i:i + 2], i + 1
        elif ch == '|' and nxt != '|' and not cur.endswith('>'):
            stages, cur = [*stages, cur], ''
            i += nxt == '&'
        elif ch in ';\n|' or ch == '&' and not (nxt == '>' or cur.endswith('>')):
            out, stages, cur = [*out, [*stages, cur]], [], ''
            i += ch == nxt and ch in '&|'
        else:
            cur += ch
        i += 1
    return [[s.strip() for s in p] for p in [*out, [*stages, cur]]]


SHELL_C = re.compile(r'''(?<![\w./-])(?:ba|z|da|k)?sh\s+(?:-\w+\s+)*-c\s+(["'])(.*?)\1''', re.S)


def shell_leak(cmd, cwd):
    """What a command line would print that holds a secret. The pipe split cuts through quotes and substitutions, so the
    text inside a substitution or a quoted shell program is read again as a line of its own."""
    for stages in pipelines(cmd):
        found = next(filter(None, (stage_leak(s, cwd) for s in stages)), None)
        if found and not (len(stages) > 1 and safe_sink(stages[-1], cwd)):
            return found
    inner = [next(g for g in m.groups() if g is not None) for m in SUBSTITUTION.finditer(cmd)] + [m.group(2) for m in SHELL_C.finditer(cmd)]
    return next(filter(None, (shell_leak(body, cwd) for body in inner if body != cmd)), None)


def secret_what(tool, given, cwd):
    """What a call would print that holds a secret, or None. Read from the call's text, never from its output."""
    cmd = shell_text(tool, given)
    if cmd:
        return shell_leak(cmd, cwd)
    low = tool.lower().rsplit('__', 1)[-1]
    path = normal_path(given.get('file_path') or given.get('path'), cwd) if isinstance(given, dict) else None
    if low in ('read', 'ctx_execute_file') and path and secret_path(path):
        return 'a file that holds secrets'
    if low == 'grep' and (tool == 'grep' or given.get('output_mode') == 'content') and grep_tool_leak(given, path, cwd):
        return 'a file that holds secrets'
    return None


def secret_why(data, cwd):
    tool, given = str(data.get('tool_name') or ''), data.get('tool_input') or {}
    what = secret_what(tool, given, cwd)
    if not what:
        return None
    ws = common.find_workspace(cwd)
    mode = hook_mode(ws, 'secret-read') if ws else 'block'
    if ws and mode != 'off':
        common.hook_log(ws, {'hook': 'secret-read', 'tool': tool, 'session': data.get('session_id'), 'what': what,
                             'blocked': mode == 'block'})
    return (f'this call would print {what} into the transcript: read one named non-secret key instead (jq \'.<key>\' <file>, '
            f'grep \'^<NAME>=\' <file>), or pipe it through python3 -B {MASK}') if mode == 'block' else None


PENDING = []


def gate(data):
    """gate_why, then the push check for a command it let through, so the check never delays a refusal or a later check."""
    PENDING.clear()
    why = gate_why(data)
    if not why and PENDING:
        why = push_check(*PENDING[0])
    PENDING.clear()
    return why


def push_check(ws, data, cmd, cwd):
    """Writes a card session's pushes to its log through pushcheck and returns why one is refused, only in `push-proof:
    block`. It never raises."""
    try:
        here = common.active(ws, data.get('session_id'))
        subject = here and here[1] in (None, 'card') and subject_of(ws, here[0])
        if subject and re.search(r'(?<![\w-])push(?![\w-])', cmd or ''):
            mode = common.hook_mode(ws, 'push-proof', 'log')
            refused = pushcheck.run(ws, subject, cmd, cwd, mode=mode)
            return refused[0] if refused else None
    except Exception as e:
        common.hook_log(ws, {'hook': 'push-check', 'error': type(e).__name__})


def gate_why(data):
    """Why this tool call must not run yet, or None."""
    tool, given = str(data.get('tool_name') or ''), data.get('tool_input') or {}
    cwd = data.get('cwd') or os.getcwd()
    why = secret_why(data, cwd)
    if why:
        return why
    cmd, raw = shell_text(tool, given), file_tool_path(tool, given)
    if not cmd and not raw:
        return None
    path = normal_path(raw, cwd) if raw else None
    unreadable = ('this file tool names a path that does not read as one file on this machine (another host, an encoded slash, '
                  'a list or a number): write to a path spelled out in full') if raw and not path else None
    why = read_only_why(cmd, raw, path) or declared_why(cmd, path)
    if why:
        return why
    ws = common.find_workspace(cwd) or (path and common.find_workspace(Path(path).parent)) or common.bound_workspace(cwd)
    away = None
    try:
        away = None if ws else common.sitting_workspace(data.get('session_id'))
        ws = common.sitting_workspace(data.get('session_id'), ws) if ws else away
    except OSError:
        pass
    runtime = lambda: runtime_why(cmd, path) or transcripts_why(cmd, path, cwd, data)
    if not ws:
        return worker_reach_why(None, data, path) or unreadable or runtime()
    filed(ws, data.get('session_id'))
    gated(ws, data.get('session_id'))
    reach = worker_reach_why(ws, data, path)
    if reach:
        return reach
    cfg = approval.approved_config(ws)
    PENDING[:] = [(ws, data, cmd, cwd)]
    try:
        flagged = guard_why(ws, data, cmd, path)
    except Exception as e:  # the guard only advises; a failure in it must never skip the gate checks below
        common.hook_log(ws, {'hook': 'worker-guard', 'error': type(e).__name__, 'tool': tool})
        flagged = None
    guard = hook_mode(ws, 'worker-guard', 'log', cfg=cfg) if flagged else 'off'
    if guard == 'block':
        return flagged
    if guard == 'log':
        common.hook_log(ws, {'hook': 'worker-guard', 'would_block': True, 'tool': tool, 'session': data.get('session_id'),
                             'why': flagged[:200]})
    launch = agent_launch_why(ws, data, cmd, path)
    launch_mode = hook_mode(ws, 'agent-launch', cfg=cfg) if launch else 'off'
    if launch_mode == 'block':
        return launch
    if launch_mode == 'log':
        common.hook_log(ws, {'hook': 'agent-launch', 'would_block': True, 'tool': tool, 'session': data.get('session_id'),
                             'why': launch[:200]})
    mode = hook_mode(ws, 'gate', cfg=cfg)
    if mode == 'off':
        return None
    if away:
        # in a folder that is not the workspace's, only the team copy and the team's gated actions are its business: the
        # folder's own files, hooks and pushes are not
        why = unreadable or runtime() or team_copy_why(ws, data, cmd, path, cwd) or (cmd and gated_why(ws, cfg, data, cmd))
        if why and mode == 'log':
            common.hook_log(ws, {'hook': 'gate', 'would_block': True, 'tool': tool, 'why': why[:200]})
            return None
        return why or None
    why = unreadable or records_why(ws, cmd, path) or ledger_why(ws, cmd, path) or runtime() or stub_why(ws, cmd, path, cwd) \
        or (cmd and spawn_why(cmd, ws, cwd))
    if not why and cmd and shellread.push_bypass(cmd):
        why = ('this push skips git\'s own hooks, where the team\'s boundary check runs, or sets a variable that moves the runtime\'s or git\'s own configuration. '
               'Push plainly; if the check refuses, fix what it names or hand it to an approver')
    if not why and cmd and shellread.piped_push(cmd):
        why = ('this push, or the pre-push check run by hand, is piped into another program, and the shell then reports that program\'s exit status, '
               'so a refusal does not stop the line. Redirect the output to a file and read it in a second call, or run `set -o pipefail` first')
    why = why or control_why(ws, data, cmd, path) or team_copy_why(ws, data, cmd, path, cwd) or (cmd and (journal_why(ws, data, cmd) or adopt_why(ws, data, cmd) or skip_close_why(ws, data, cmd) or review_yes_why(ws, data, cmd) or gated_why(ws, cfg, data, cmd))) \
        or outside_why(ws, cfg, data, path)
    if why and mode == 'log':
        common.hook_log(ws, {'hook': 'gate', 'would_block': True, 'tool': tool, 'why': why[:200]})
        return None
    return why or None


WRITERS = ('Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'edit', 'write')
# hooks append these between turns, so a session cannot settle them before it stops
HOOK_APPENDED = re.compile(r'^telemetry/events/[^/]+\.jsonl$')
SYNC_SCRIPT = Path(__file__).resolve().parent / 'sync.py'


def _tool_calls_in_line(line):
    """Yield (tool_name, args_dict) for both Claude tool_use blocks and Pi v3 toolCall blocks."""
    if '"tool_use"' not in line and '"toolCall"' not in line:
        return ()
    try:
        content = (json.loads(line).get('message') or {}).get('content')
    except (ValueError, AttributeError):
        return ()
    if not isinstance(content, list):
        return ()
    out = []
    for b in content:
        if not isinstance(b, dict):
            continue
        if b.get('type') == 'tool_use':
            out.append((str(b.get('name') or ''), b.get('input') or {}))
        elif b.get('type') == 'toolCall':
            out.append((str(b.get('name') or ''), b.get('arguments') or {}))
    return out


def _workspace_rel(path, ws, prefix):
    abs_path = normal_path(path, ws)
    for candidate in dict.fromkeys((abs_path, os.path.realpath(abs_path))) if abs_path else ():
        if candidate.startswith(prefix):
            return candidate[len(prefix):]
    return None


def own_paths(transcript, ws):
    """Workspace paths this session wrote with a file tool, read from its own transcript. Never another session's."""
    prefix, seen = str(ws).rstrip('/') + '/', []
    for line in transcript.split('\n'):
        for name, given in _tool_calls_in_line(line):
            if name not in WRITERS or not isinstance(given, dict):
                continue
            rel = _workspace_rel(file_tool_path(name, given), ws, prefix)
            if rel and not HOOK_APPENDED.match(rel) and rel not in seen:
                seen.append(rel)
    return seen


def changed(ws, *paths):
    """Paths that differ from HEAD or are untracked, among `paths` or in the whole workspace."""
    out = common.git(ws, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--', *paths)[1]
    # the first record of a file changed but not staged opens with a space, and the output arrives stripped
    recs = [rec if rec[2:3] == ' ' else ' ' + rec for rec in out.split('\0') if rec]
    return [rec[3:] for rec in recs if len(rec) > 3 and not rec.startswith('R')]


def filed(ws, session):
    """The ledgers this sitting has filed under. Kept while each is open: once a session is closed, nothing else says
    which sitting its ledger belonged to."""
    store = common.state_dir(ws) / ('filed.' + re.sub(r'[^\w-]', '', str(session)))
    try:
        sids = store.read_text(encoding='utf-8').split()
    except OSError:
        sids = []
    here = common.active(ws, session)
    if here and here[0] not in sids:
        sids.append(here[0])
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text('\n'.join(sids), encoding='utf-8')
    return sids


def gated(ws, session):
    """Marks that the gate ran in this session, so the controller can tell a worker loaded the gates even when the
    worker never opened a record of its own."""
    name = re.sub(r'[^\w-]', '', str(session or ''))
    store = common.state_dir(ws) / f'gated.{name}'
    if name and not store.exists():
        try:
            store.parent.mkdir(parents=True, exist_ok=True)
            store.touch()
        except OSError:
            pass


def ledger_news(ws, rel):
    """Whether the ledger holds a line origin's copy lacks that is more than a prompt count. The count is appended at
    every prompt, so a ledger holding nothing else new waits for the next line that is."""
    ok, theirs = common.git(ws, 'show', f'{common.team_ref(ws)}:{rel}')
    have = set(theirs.splitlines()) if ok else set()
    try:
        lines = (Path(ws) / rel).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return False
    return any(l.strip() and l.strip() not in have and '"ev": "touch"' not in l for l in lines)


def scripted(ws, transcript, session):
    """Workspace paths this sitting wrote without a file tool, each with how: the ledgers it filed under, and changed
    files one of its own shell commands wrote onto. A file a command only read is another session's."""
    out = {f'telemetry/events/{sid}.jsonl': "this session's ledger" for sid in filed(ws, session)
           if ledger_news(ws, f'telemetry/events/{sid}.jsonl')}
    cmds = [shell_text(name, given) for line in transcript.split('\n') for name, given in _tool_calls_in_line(line)
            if isinstance(given, dict)]
    cmds = [c for c in cmds if c]
    if cmds:
        ok, ahead = common.git(ws, 'diff', '--name-only', '-z', f'{common.team_ref(ws)}...HEAD')
        for rel in dict.fromkeys(changed(ws) + (ahead.split('\0') if ok else [])):
            if rel and rel not in out and not HOOK_APPENDED.match(rel) and any(shellread.shell_write(c, [rel], by_target=True) for c in cmds):
                out[rel] = 'written by a shell command'
    return out


def unsettled(ws, paths):
    """(dirty, unpushed): own paths that differ from HEAD or are untracked, and own paths committed here but not on
    origin's branch. A copy that already matches origin's is safe however it got there."""
    origin = common.team_ref(ws)
    dirty = []
    for i in range(0, len(paths), 200):
        dirty += changed(ws, *paths[i:i + 200])
    ok, out = common.git(ws, 'diff', '--name-only', '-z', f'{origin}...HEAD', '--', *paths)
    unpushed = [p for p in out.split('\0') if p] if ok else []

    def pending(path):
        want, have = common.git(ws, 'rev-parse', f'{origin}:{path}'), common.git(ws, 'hash-object', '--', path)
        return (Path(ws) / path).exists() and not (want[0] and have[0] and want[1] == have[1])
    return [p for p in dirty if pending(p)], [p for p in unpushed if pending(p)]


def worker_stopped(data):
    """Stop, in a dispatched worker: mark that its turn ended, for the controller's `run.py wait`. A background worker
    has no other way to tell its controller it finished or parked."""
    import run
    item = os.environ.get(run.WORKER_ENV, '')
    if not run.ITEM_ID.fullmatch(item):
        return
    cwd = data.get('cwd') or os.getcwd()
    ws = common.find_workspace(cwd) or common.bound_workspace(cwd) or common.sitting_workspace(data.get('session_id'))
    if ws:
        mark = common.state_dir(ws) / f'worker-stop.{item}'
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(json.dumps({'at': run.now_stamp(), 'session': str(data.get('session_id') or '')}), encoding='utf-8')


def sync_gate(data):
    """Stop: a session does not end a turn with files it wrote itself left uncommitted or, for a person's session,
    committed but not on origin. A spawned worker is logged only: whoever spawned it commits and pushes for it."""
    try:
        worker_stopped(data)
    except Exception:
        pass
    if data.get('stop_hook_active'):
        return None
    ws = common.find_workspace(data.get('cwd') or os.getcwd())
    if not ws or common.storage_of(ws) != 'git':
        return None
    mode = hook_mode(ws, 'sync-gate')
    transcript = transcript_of(data) if mode != 'off' else ''
    how = scripted(ws, transcript, data.get('session_id')) if mode != 'off' else {}
    paths = own_paths(transcript, os.path.realpath(ws))
    paths += [p for p in how if p not in paths]
    if not paths:
        return None
    worker = spawned(data)
    dirty, unpushed = unsettled(ws, paths)

    def listed(a):
        return '\n'.join(f'  {p} ({how[p]})' if p in how else f'  {p}' for p in a[:12]) + (f'\n  ... {len(a) - 12} more' if len(a) > 12 else '')
    parts = [f'Files this session wrote are not committed:\n{listed(dirty)}'] if dirty else []
    if unpushed and not worker:
        parts.append(f"Files this session committed are not on origin's {common.branch_of(ws)}:\n{listed(unpushed)}")
    blocked = bool(parts) and not worker and mode == 'block'
    common.hook_log(ws, {'hook': 'sync-gate', 'session': data.get('session_id'), 'mode': data.get('permission_mode'), 'own': len(paths),
                         'dirty': len(dirty), 'unpushed': len(unpushed), 'blocked': blocked, 'would_block': bool(parts)})
    if not blocked:
        return None
    return {'block': '\n\n'.join(parts) + f"""

Commit only your own paths (git add <paths>; git commit -m '<message>' -- <paths>), then run
python3 {SYNC_SCRIPT} {ws}
which sends them through a clean worktree and moves the branch to origin's. Never pull, stash or rebase in the shared
checkout. If a file is left out on purpose (a draft, a large file, something sensitive), say so in your reply and stop again."""}


def hook_mode(ws, name, default='block', cfg=None):
    """block, log or off for one check, from `hooks:` in the team's copy of workspace.yaml."""
    cfg = approval.approved_config(ws) if cfg is None else cfg
    value = (cfg.get('hooks') or {}).get(name) if isinstance(cfg.get('hooks'), dict) else None
    return value if value in ('block', 'log', 'off') else default


def detach(argv, log):
    with log.open('ab') as fh:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=fh, stderr=fh, start_new_session=True)


def _git_main_dir(ws):
    dot = Path(ws) / '.git'
    if dot.is_dir() and not dot.is_symlink():
        return os.path.realpath(dot)
    ok, common_dir = common.git(ws, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not ok or common.git(ws, 'rev-parse', '--path-format=absolute', '--git-dir')[1] != common_dir:
        return None
    return common_dir


def start(data):
    """SessionStart, storage: git: say what the last sync set aside, keep git's own hooks installed, and bring the
    checkout level with origin in the background so the session never waits on a fetch."""
    ws = common.find_workspace(data.get('cwd') or os.getcwd())
    if not ws or common.storage_of(ws) != 'git':
        return None
    common_dir = _git_main_dir(ws)
    if not common_dir:
        return None
    said = []
    try:
        import prepush
        # the runtime's own word for where its transcripts are, not a variable a later command could set
        given = data.get('transcript_path')
        named = isinstance(given, str) and os.path.isabs(given) and given.endswith('.jsonl')
        kept = []
        prepush.install(ws, Path(given).parent.parent if named else None, kept=kept)
        if kept:
            said.append(f'Trampo: {prepush.kept_note(prepush.hooks_dir(ws), kept)}. Tell the person.')
    except Exception as e:
        said.append(f'Trampo: the git hooks could not be installed ({e}); pushes from here are not checked. Tell the person.')
    stranded = Path(common_dir) / 'trampo-sync-stranded.txt'
    rows = stranded.read_text(encoding='utf-8', errors='replace').splitlines() if stranded.is_file() else []
    if rows:
        ref = common.git(ws, 'for-each-ref', '--sort=-refname', '--count=1', '--format=%(refname)', 'refs/sync/stranded/')[1]
        said.append(f"Trampo sync: {len(rows)} local commit(s) conflicted with origin's branch on the last sync and were set "
                    f'aside, not lost; tell the person. Inspect: git log --oneline {common.team_ref(ws)}..{ref} (list: {stranded})')
    # a spawned worker does not sync: whoever spawned it does
    if not spawned(data) and hook_mode(ws, 'session-sync') != 'off':
        detach([sys.executable, '-B', str(SYNC_SCRIPT), str(ws), '--session'], Path(common_dir) / 'trampo-session-sync.log')
    return {'say': '\n'.join(said)} if said else None


# How a transcript line says where its prompt came from. Anything else typed at the keyboard is a person's.
ORIGINS = {'human': 'human', 'peer': 'peer', 'task-notification': 'notification'}
PROMPT_CLASSES = ('human', 'loop', 'peer', 'notification')
TOUCH_WAIT = 10.0


def prompt_class(r):
    """human, loop, peer or notification for one transcript line of a prompt, or None when the line is no prompt
    (a tool result, a compaction summary, a slash command, an interrupt)."""
    content = (r.get('message') or {}).get('content')
    if isinstance(content, list):
        if any(isinstance(i, dict) and i.get('type') == 'tool_result' for i in content):
            return None
    elif not isinstance(content, str):
        return None
    text = approval.text_of(r['message'])
    if r.get('isCompactSummary'):
        return None
    kind = (r.get('origin') or {}).get('kind')
    if kind in ORIGINS:
        return ORIGINS[kind]
    if r.get('scheduledTaskId') or r.get('turnOrigin') == 'scheduled' or r.get('promptSource') == 'sdk':
        return 'loop'
    head = text.lstrip()
    if head.startswith('<task-notification>') or r.get('turnOrigin') in ('task_notification', 'system'):
        return 'notification'
    if r.get('isMeta') or not head or head[0] in '</' or head.startswith('[Request interrupted'):
        return None
    return 'human'


def prompt_origin(path, prompt_id, offset=0, wait=TOUCH_WAIT, poll=0.05):
    """The class of one prompt; 'none' when its lines carry no class; 'unseen' when no line of it appears in time. The
    prompt hook runs before the prompt's line is written, so this reads the bytes past `offset` until one classifies."""
    deadline, seen = time.monotonic() + wait, False
    while True:
        try:
            with open(path, 'rb') as fh:
                fh.seek(offset)
                tail = fh.read()
        except OSError:
            tail = b''
        for raw in tail.splitlines():
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get('type') == 'user' and r.get('promptId') == prompt_id:
                seen = True
                found = prompt_class(r)
                if found:
                    return found
        if time.monotonic() >= deadline:
            break
        time.sleep(poll)
    if not seen and offset:
        return prompt_origin(path, prompt_id, 0, 0, poll)
    return 'none' if seen else 'unseen'


def write_touch(ws, sid, kind, origin, ts):
    common.append(ws, sid, {'kind': kind, 'ev': 'touch', 'who': common.identity(ws) or None, 'cause': 'untagged',
                            'prompt_origin': origin}, ts=ts)


def resolve_touch(ws, sid, kind, transcript, prompt_id, offset, ts, wait=TOUCH_WAIT):
    origin = prompt_origin(transcript, prompt_id, int(offset), wait)
    if origin != 'none':
        write_touch(ws, sid, kind or None, origin if origin in PROMPT_CLASSES else None, ts)


NO_RECORD = ('Trampo: no record is open for this sitting. If the person gives you something to work from, or may come '
             'back to what is said here, open one before you answer (the session skill, kind adhoc), write in it what was '
             'asked, what was given and what you answered, and close or park it when you stop. A question only about how '
             'to use the assistant needs none.')


def touch(data):
    """UserPromptSubmit: every prompt that reaches a session with an open ledger is one touch, untagged until the close
    gives it a cause. Counted here because a count typed at the close is a count forgotten. It never blocks a prompt.
    What this event prints is added to what the assistant reads, so it prints one thing only: that a sitting has no
    record yet, until it has had one."""
    ws = common.find_workspace(data.get('cwd') or os.getcwd())
    here = ws and common.active(ws, data.get('session_id'))
    if not here:
        had = ws and (common.state_dir(ws) / ('filed.' + re.sub(r'[^\w-]', '', str(data.get('session_id'))))).exists()
        return {'say': NO_RECORD} if ws and not had else None
    sid, kind = here
    ts = datetime.now(timezone.utc).strftime(common.TS)
    transcript, prompt_id = data.get('transcript_path'), data.get('prompt_id')
    if not (isinstance(transcript, str) and transcript and isinstance(prompt_id, str) and prompt_id):
        write_touch(ws, sid, kind, None, ts)
        return None
    try:
        offset = os.stat(transcript).st_size
    except OSError:
        offset = 0
    # the prompt's own line is written only after this hook returns, so a child waits for it
    common.state_dir(ws).mkdir(parents=True, exist_ok=True)
    detach([sys.executable, '-B', str(Path(__file__).resolve()), 'touch-resolve', str(ws), sid, kind or '', transcript, prompt_id,
            str(offset), ts], common.state_dir(ws) / 'touch.log')
    return None


NEEDS_YOU = re.compile(r'^.{0,8}\*\*[^*\n]{0,4}Needs\s+you:?\*\*', re.I | re.M)
LONG_ANSWER = 1500
LIST_ITEM = r'\s*(?:[-*+]|\d+[.)])\s'
# A question put to the person. A false pass costs nothing and a false block costs a turn, so REASONED is generous.
ASK = re.compile(r'\b(should i|shall i|do you want|would you like|want me to|which (one|way|option)|do you prefer|is it ok to|can i)\b'
                 r'|\?\s*$', re.I)
REASONED = re.compile(r"\b(otherwise|if not|either|or else|yes\b.{0,60}\bno\b|no\b.{0,60}\byes\b|your call|owns? the risk|costs?|risk|"
                      r"because|so that|blocks?|waits?|ships?|means|i recommend|recommended|i'd|i would|nothing\b)", re.I)
NEEDS_YOU_FIX = """A "Needs you" item asks the person to decide. Before it stands, say what a yes and a no would each change.

If what you already know rules one answer out, it is not a decision: do the work, say in one line what you did and why,
and flag it for review. Decide what the evidence settles; hand over only what it cannot.

Keep the item for what is the person's alone: money, a message that leaves the team, timing of a release, scope, or a
preference the evidence cannot settle. Then write it so it carries its own consequence, for example: "Send the
letter today: yes reaches them before the deadline, no waits to Monday. Your call, I have no basis to pick."""


def needs_you_block(text):
    """The Needs-you block of a reply: its header line and the list under it, or None."""
    lines = (text or '').split('\n')
    at = next((i for i, l in enumerate(lines) if NEEDS_YOU.search(l)), None)
    if at is None:
        return None
    out = [lines[at]]
    for i in range(at + 1, len(lines)):
        l = lines[i]
        if re.match(r'#{1,4}\s', l) or re.match(r'\s*\*\*[^*\n]{2,60}\*\*\s*$', l):
            break
        if not l.strip() and len(out) > 1 and not re.match(LIST_ITEM, lines[i + 1] if i + 1 < len(lines) else ''):
            break
        out.append(l)
    return '\n'.join(out)


def needs_you_items(block):
    listed = re.findall(rf'^{LIST_ITEM}+.*(?:\n(?!{LIST_ITEM}).*)*', block, re.M)
    if listed:
        return [s.strip() for s in listed]
    inline = NEEDS_YOU.sub('', block).strip()
    return [inline] if inline else []


def bare_asks(text):
    """[(number, item)] of the Needs-you items that ask a question and state no consequence."""
    block = needs_you_block(text)
    return [(n, it) for n, it in enumerate(needs_you_items(block), 1) if ASK.search(it) and not REASONED.search(it)] if block else []


def last_text(data):
    """The reply the turn ended on: the event's own copy, which the transcript can trail by a turn, else the transcript's."""
    if str(data.get('last_assistant_message') or '').strip():
        return data['last_assistant_message']
    for line in reversed(transcript_of(data).split('\n')):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        msg = e.get('message') if isinstance(e.get('message'), dict) else {}
        is_assistant = e.get('type') == 'assistant' or (e.get('type') == 'message' and msg.get('role') == 'assistant')
        content = msg.get('content') if is_assistant else None
        if not isinstance(content, list) or any(isinstance(b, dict) and b.get('type') in ('tool_use', 'toolCall') for b in content):
            continue
        text = ''.join(b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text')
        if text.strip():
            return text
    return ''


LABEL = re.compile(r'\s*(?:#{1,4}\s|\*\*[^*\n]{2,80}\*\*)')
MISSING_FIX = 'A controller\'s turn ends with a "Needs you" block: the decisions it waits on, or "Needs you: nothing".'
LATE_FIX = ('This long answer asks the person something at its end, the part they reach last. Reshape it: the headline first, '
            'then the "Needs you" block second carrying each decision (or "Needs you: nothing"), then the detail below.')


def late_ask(text):
    """Whether a long answer asks something in its last paragraph with no "Needs you" block right after its headline."""
    body = (text or '').strip()
    if len(body) <= LONG_ANSWER or not ASK.search(re.split(r'\n\s*\n', body)[-1]):
        return False
    lines = body.split('\n')
    at = next((i for i, l in enumerate(lines) if NEEDS_YOU.search(l)), None)
    return at is None or any(LABEL.match(l) for l in lines[1:at])


def needs_you(data):
    """Stop: a "Needs you" item phrased as a bare question, a long answer that asks late with no "Needs you" block
    second, or any controller (kind run) turn with no block, is sent back once. A rule read at the
    start does not reach the turn, hundreds later, where the answer is written; this does. It reads shapes, not meaning."""
    ws = common.find_workspace(data.get('cwd') or os.getcwd())
    mode = hook_mode(ws, 'needs-you') if ws else 'off'
    text = last_text(data) if mode != 'off' else ''
    block, late = needs_you_block(text), late_ask(text)
    missing = not block and not late and bool(text.strip()) and (common.active(ws, data.get('session_id')) or (0, None))[1] == 'run'
    if not block and not late and not missing:
        return None
    bad, retry = bare_asks(text), bool(data.get('stop_hook_active'))
    blocked = bool(bad or late or missing) and not retry and mode == 'block'
    common.hook_log(ws, {'hook': 'needs-you', 'session': data.get('session_id'), 'retry': retry,
                         'items': len(needs_you_items(block)) if block else 0,
                         'verdict': 'trailing-ask' if late else 'missing' if missing else 'bare-ask' if bad else 'pass', 'blocked': blocked})
    if not blocked:
        return None
    which = '\n'.join(f"  {n}. {re.sub(r'^(?:[-*+]|[0-9]+[.)])[ ]+', '', ' '.join(it.split()))[:120]}" for n, it in bad)
    said = [LATE_FIX] if late else [MISSING_FIX] if missing else []
    said += [f'These "Needs you" items ask a question and state no consequence:\n{which}\n\n{NEEDS_YOU_FIX}'] if bad else []
    return {'block': '\n\n'.join(said)}


GATES_FILE = 'memory/shared/approval-gates.md'


def section(text, heading):
    """A heading's section, up to the next heading of the first or second level."""
    out = []
    for line in text.splitlines():
        if out and re.match(r'#{1,2} ', line):
            break
        if out or line.rstrip() == heading:
            out.append(line)
    return '\n'.join(out).rstrip()


def gate_rules(text):
    """Each entry's heading and its How to apply paragraph: the file has no digest, so these two are the rule."""
    out, keep = [], False
    for line in text.splitlines():
        if line.startswith('## '):
            out += ['', '#' + line]
            keep = False
        elif not line.strip():
            keep = False
        elif out and line.startswith('**How to apply'):
            keep = True
        if keep:
            out.append(line)
    return '\n'.join(out).strip()


def index(data):
    """SessionStart, also after a clear and a compaction: say where memory routes and what the gates are. Sessions
    skip the files that hold them, so they are said; both are cut from the live files, so no second copy can drift."""
    ws = common.find_workspace(data.get('cwd') or os.getcwd())
    if not ws:
        return None

    def read(rel):
        f = common.real(ws, rel)
        return f.read_text(encoding='utf-8', errors='replace') if f else None
    said = ['# Memory index (said by the session start hook)', '']
    routes = read('memory.md')
    found = section(routes, '## Categories') if routes is not None else ''
    said.append(found or ('memory.md not found' if routes is None else 'heading "## Categories" not found in memory.md'))
    gates = read(GATES_FILE)
    rules = gate_rules(gates) if gates is not None else ''
    said += ['', f"## Approval-gate rules (each entry's heading and How to apply paragraph from {GATES_FILE}; read the whole file "
                 'before a gated action)' if rules else (f'{GATES_FILE} not found' if gates is None else f'no "## " entries in {GATES_FILE}')]
    said += [rules] if rules else []
    here = common.active(ws, data.get('session_id'))
    if here and here[1] == 'run':
        import run
        said += ['', '## The rails of a run (said again because a compaction drops them)', run.RAILS]
    notes = sorted((Path(ws) / 'memory').rglob('*.md'))
    known = (routes or '') + ''.join(f.read_text(encoding='utf-8', errors='ignore') for f in notes if f.stem == f.parent.name)
    lost = [rel for rel in (f.relative_to(ws).as_posix() for f in notes if f.stem != f.parent.name)
            if '/archive/' not in rel and rel not in known]
    if lost:
        said += ['', '## Memory files in no index (no read trigger routes to them; add each a row in its category index): '
                 + ', '.join(lost)]
    return {'say': '\n'.join(said)}


HOOKS = {'gate': lambda data: (lambda why: {'refuse': why} if why else None)(gate(data)), 'start': start, 'sync-gate': sync_gate,
         'touch': touch, 'needs-you': needs_you, 'index': index}


def pin(data):
    """Keep the transcript the runtime names for this sitting. A pin stays while its file is there; one the runtime moved
    is replaced only by a file in a folder no session writes to."""
    session, path = data.get('session_id'), data.get('transcript_path')
    if isinstance(path, str) and os.path.isabs(path):
        tops = [*approval.transcripts_dirs(), *pi_session_dirs(data.get('cwd'))]
        common.pin_transcript(session, path, replace=any(inside(path, t) for t in tops))


def main(argv=None):
    """Exit status for the hook runner: 2 with the reason on stderr refuses a tool call; a Stop hook blocks by a
    decision on stdout; anything else lets the session carry on. `--with-index` and `--with-needs-you` run those steps
    first in one process, each on its own: a step that fails or blocks does not stop the next, and every reason is said."""
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv[0] == 'touch-resolve':
            return resolve_touch(*argv[1:8])
        payload = json.loads(sys.stdin.read())
        steps = [argv[0]]
        if '--with-index' in argv[1:]:
            steps = ['index', *steps]
        if '--with-needs-you' in argv[1:]:
            steps = ['needs-you', *steps]
    except Exception:  # a hook that cannot tell must not stop the work; the boundary check is the one that fails closed
        return None
    try:
        pin(payload)
    except Exception:
        pass
    found = {'say': [], 'block': [], 'refuse': []}
    for step in steps:
        try:
            res = HOOKS[step](payload) or {}
        except Exception:
            continue
        for kind, said in found.items():
            if res.get(kind):
                said.append(res[kind])
    if found['say']:
        print('\n\n'.join(found['say']))
    if found['block']:
        print(json.dumps({'decision': 'block', 'reason': '\n\n'.join(found['block'])}))
    if found['refuse']:
        print('\n\n'.join(found['refuse']), file=sys.stderr)
        return 2
    return None


if __name__ == '__main__':
    sys.exit(main())
