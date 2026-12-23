"""Imported first by every test module, before the scripts: no test reads or writes the real home folder or the
machine's git config. The machine's own config and state go to a temp folder for the whole test process, and for
every process it starts."""
import ast
import atexit
import collections
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DISK = collections.namedtuple('usage', 'total used free')
ROOT = tempfile.mkdtemp(prefix='trampo-test-')
atexit.register(shutil.rmtree, ROOT, True)
os.environ['XDG_CONFIG_HOME'] = os.path.join(ROOT, 'config')
os.environ['XDG_STATE_HOME'] = os.path.join(ROOT, 'state')
os.environ['CLAUDE_CONFIG_DIR'] = os.path.join(ROOT, 'runtime')
os.environ['GIT_CONFIG_GLOBAL'] = '/dev/null'
# the system's place: a test's own settings leave it standing, and it reaches the repository a push lands in
os.environ['GIT_CONFIG_SYSTEM'] = os.path.join(ROOT, 'gitconfig')
Path(ROOT, 'gitconfig').write_text('[maintenance]\n\tauto = false\n')
for name in ('GIT_CONFIG_NOSYSTEM', 'TRAMPO_USER', 'TRAMPO_SID', 'TRAMPO_SESSION_ID', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_PROJECT_DIR', 'CLAUDECODE'):
    os.environ.pop(name, None)
import common  # noqa: E402

# dispatch warns of these by name, so what a developer's own shell holds would change what a test reads
for name in filter(common.credential_like, list(os.environ)):
    os.environ.pop(name)
# dispatch warns when space is low, so a developer's full disk would change what a test reads
shutil.disk_usage = lambda folder: DISK(10**12, 0, 10**12)
STAND_IN = os.path.join(ROOT, 'bin')
os.makedirs(STAND_IN)
with open(os.path.join(STAND_IN, 'claude'), 'w') as f:
    f.write('#!/bin/sh\n[ "$1" = agents ] && echo "[]" && exit 0\nexit 1\n')
os.chmod(os.path.join(STAND_IN, 'claude'), 0o755)


def _direct_git():
    """On macOS /usr/bin/git is a shim that looks the real one up on every start, three times slower than the real one.
    A link to the real one, with the folders it finds its helpers and templates in beside it, is the same git."""
    if sys.platform != 'darwin' or shutil.which('git') != '/usr/bin/git':
        return
    exec_path = subprocess.run(['git', '--exec-path'], capture_output=True, text=True).stdout.strip()
    usr = Path(exec_path).parent.parent
    if (usr / 'bin' / 'git').is_file() and exec_path != '/usr/libexec/git-core':
        os.symlink(usr / 'bin' / 'git', os.path.join(STAND_IN, 'git'))
        # not all of share: the settings file git ships with is in there
        os.makedirs(os.path.join(ROOT, 'share', 'git-core'))
        for name in ('libexec', 'share/git-core/templates'):
            os.symlink(usr / name, os.path.join(ROOT, name))


_direct_git()
os.environ['PATH'] = STAND_IN + os.pathsep + os.environ['PATH']
VERSION = json.loads((Path(__file__).resolve().parent.parent.parent / '.claude-plugin' / 'plugin.json').read_text())['version']


@contextlib.contextmanager
def python3_says(folder, says):
    """A made-up python3 first on PATH that runs this line of shell when asked for its version, and is a real one otherwise."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    fake, was = Path(folder) / 'python3', os.environ['PATH']
    fake.write_text(f'#!/bin/sh\nif [ "$1" = --version ]; then {says}; exit; fi\nexec "{sys.executable}" "$@"\n')
    fake.chmod(0o755)
    os.environ['PATH'] = f'{folder}{os.pathsep}{was}'
    try:
        yield fake
    finally:
        os.environ['PATH'] = was


def sh(cwd, *args):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(f'{args} exited {r.returncode}: {r.stderr.strip()[-600:]}')
    return r.stdout.strip()


_REPOSITORIES = {}


def _repository(who):
    """The .git folder of a fresh repository on main whose user is `who`, made once per process and copied after that."""
    if who not in _REPOSITORIES:
        template = Path(ROOT) / 'repositories' / str(len(_REPOSITORIES))
        template.mkdir(parents=True)
        sh(template, 'git', 'init', '-q', '-b', 'main')
        sh(template, 'git', 'config', 'user.name', who)
        sh(template, 'git', 'config', 'user.email', 'test@example.invalid')
        _REPOSITORIES[who] = template / '.git'
    return _REPOSITORIES[who]


def workspace(path, storage='git', who='Robin Vale', extra=''):
    """A workspace folder with its workspace.yaml; on git, a repository on main whose user is `who`."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    (path / 'workspace.yaml').write_text(f'storage: {storage}\ncore_version: {VERSION}\napprovers:\n  - Robin Vale\n{extra}')
    if storage == 'git':
        if (path / '.git').exists():
            sh(path, 'git', 'init', '-q', '-b', 'main')
            sh(path, 'git', 'config', 'user.name', who)
            sh(path, 'git', 'config', 'user.email', 'test@example.invalid')
        else:
            shutil.copytree(_repository(who), path / '.git', symlinks=True)
        (path / '.gitignore').write_text('.trampo/state/\n')
    return path


def transcript(path, *lines):
    """A session transcript: each line is ('human', text), ('agent-said', text), ('wrote', file path) or a dict."""
    out, sitting = [], Path(path).stem
    for n, line in enumerate(lines):
        stamp = f'2026-01-05T09:{n:02d}:00.000Z'
        if isinstance(line, dict):
            out.append(line)
        elif line[0] == 'human':
            out.append({'type': 'user', 'sessionId': sitting, 'origin': {'kind': 'human'}, 'timestamp': stamp,
                        'message': {'content': line[1]}})
        elif line[0] == 'injected':
            out.append({'type': 'user', 'sessionId': sitting, 'origin': {'kind': 'peer'}, 'timestamp': stamp,
                        'message': {'content': line[1]}})
        elif line[0] == 'wrote':
            out.append({'type': 'assistant', 'message': {'content': [
                {'type': 'tool_use', 'name': 'Write', 'input': {'file_path': str(line[1])}}]}})
        else:
            out.append({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': line[1]}]}})
    Path(path).write_text(''.join(json.dumps(l) + '\n' for l in out))
    return str(path)


BAD_LEDGERS = ('folder', 'link inside', 'link outside', 'link to nothing', *(['no read permission'] if os.geteuid() else []))


def spoil(f, how):
    """Turn a ledger file into one the loader cannot read; returns what puts it back as it was, or takes it away."""
    f, aside = Path(f), Path(f).with_suffix('.aside')
    f.parent.mkdir(parents=True, exist_ok=True)
    held = f.read_bytes() if f.is_file() else None
    f.unlink(missing_ok=True)
    if how == 'folder':
        f.mkdir()
    elif how.startswith('link'):
        aside = f.parent.parent.parent.parent / f'{f.name}.outside' if how == 'link outside' else aside
        if how != 'link to nothing':
            aside.write_bytes(held or b'')
        f.symlink_to(aside)
    else:
        f.write_bytes(held or b'')
        f.chmod(0)

    def mend():
        f.rmdir() if how == 'folder' else f.unlink()
        aside.unlink(missing_ok=True)
        if held is not None:
            f.write_bytes(held)
    return mend


def project(ws):
    """The folder the runtime keeps a workspace's transcripts in: under its config folder, named after the path."""
    return Path(os.environ['CLAUDE_CONFIG_DIR']) / 'projects' / re.sub(r'[^A-Za-z0-9]', '-', os.path.realpath(ws))


def pin(sid, path):
    """What the runtime's hooks hand a session at its start: where this sitting's transcript is."""
    import common
    f = common.config_dir() / 'pinned' / sid
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(str(path), encoding='utf-8')


def sitting(ws, sid, *lines):
    """The transcript of sitting `sid` in that workspace, where the runtime keeps it: one file per sitting."""
    f = project(ws) / f'{sid}.jsonl'
    f.parent.mkdir(parents=True, exist_ok=True)
    pin(sid, f)
    return transcript(f, *lines)


def in_process_slots():
    """Run a slot that is the shipped mock inside this process, wherever a module starts it with `subprocess.run`. A slot
    a test rewrote, a missing one and every other program still start as their own process. The mock's own contract is
    tested through its program, in test_slots."""
    import importlib.machinery
    import importlib.util
    import traceback
    mock_file = Path(__file__).resolve().parent.parent / 'mocks' / 'slot'
    shipped = mock_file.read_bytes()
    spec = importlib.util.spec_from_loader('mock_slot', importlib.machinery.SourceFileLoader('mock_slot', str(mock_file)))
    mock = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mock)
    real_me, real_run = mock.me, subprocess.run

    def me():
        try:
            m = re.search(r'^\s*name = (.+)$', Path('.git/config').read_text(), re.M)
        except OSError:
            return real_me()
        return m.group(1).strip() if m else real_me()

    mock.me = me

    def run(args, *rest, **kw):
        prog = Path(args[0]) if isinstance(args, (list, tuple)) and args and isinstance(args[0], (str, os.PathLike)) else None
        if (prog is None or prog.parent.name != 'slots' or not kw.get('cwd') or kw.get('env') or kw.get('input') or rest
                or not kw.get('text') or not prog.is_file() or prog.read_bytes() != shipped):
            return real_run(args, *rest, **kw)
        here, out, err = os.getcwd(), io.StringIO(), io.StringIO()
        try:
            os.chdir(kw['cwd'])
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    code = mock.main([str(prog), *args[1:]])
                except SystemExit as e:
                    code = e.code
                except Exception:
                    err.write(traceback.format_exc())
                    code = 1
        finally:
            os.chdir(here)
        completed = subprocess.CompletedProcess(args, code or 0, out.getvalue(), err.getvalue())
        if kw.get('check') and completed.returncode:
            raise subprocess.CalledProcessError(completed.returncode, args, completed.stdout, completed.stderr)
        return completed

    subprocess.run = run


def pushed(ws, origin):
    """What `git push origin main` from `ws` to the bare `origin` answers when the pre-push check is run in this process,
    as git runs it: in the workspace, a ref line on its standard input. Its refusal is the result, as git's would be; a
    pass sends the commit by a fetch into `origin`, which no hook sees. A test of the hook as git starts it uses a real push."""
    import prepush
    git = lambda *a: subprocess.run(['git', '-C', str(ws), *a], capture_output=True, text=True).stdout.strip()
    old = git('--git-dir', str(origin), 'rev-parse', '--verify', '-q', 'refs/heads/main') or '0' * 40
    head = git('rev-parse', 'HEAD')
    err = io.StringIO()
    hook = prepush.hooks_dir(ws) / 'pre-push'
    named = re.search(r'^prepush\.TRANSCRIPTS = (.+)$', hook.read_text() if hook.is_file() else '', re.M)
    transcripts = ast.literal_eval(named.group(1)) if named else prepush.TRANSCRIPTS
    stdin, sys.stdin, folder, prepush.TRANSCRIPTS = sys.stdin, io.StringIO(
        f'refs/heads/main {head} refs/heads/main {old}\n'), prepush.TRANSCRIPTS, transcripts
    try:
        with contextlib.chdir(ws), contextlib.redirect_stderr(err):
            code = prepush.main(['run', str(ws), 'origin'])
    finally:
        sys.stdin, prepush.TRANSCRIPTS = stdin, folder
    if code:
        return subprocess.CompletedProcess([], code, '', err.getvalue())
    sent = subprocess.run(['git', '--git-dir', str(origin), 'fetch', '-q', str(ws), 'refs/heads/main:refs/heads/main'],
                          capture_output=True, text=True)
    if not sent.returncode:
        git('update-ref', 'refs/remotes/origin/main', head)
    return sent
