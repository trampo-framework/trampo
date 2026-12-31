import ast
import atexit
import collections
import contextlib
import io
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

DISK = collections.namedtuple('usage', 'total used free')
ROOT = tempfile.mkdtemp(prefix='trampo-test-')
SHARED = os.environ.pop('TRAMPO_TEST_SHARED', None) or ROOT
LAUNCHER = '#!/bin/sh\n. "$0.does"\n'
atexit.register(shutil.rmtree, ROOT, True)
os.environ['XDG_CONFIG_HOME'] = os.path.join(ROOT, 'config')
os.environ['XDG_STATE_HOME'] = os.path.join(ROOT, 'state')
os.environ['CLAUDE_CONFIG_DIR'] = os.path.join(ROOT, 'runtime')
os.environ['GIT_CONFIG_GLOBAL'] = '/dev/null'
os.environ['GIT_AUTHOR_DATE'] = '2026-01-05T12:00:00Z'
os.environ['GIT_CONFIG_SYSTEM'] = os.path.join(ROOT, 'gitconfig')
Path(ROOT, 'gitconfig').write_text('[maintenance]\n\tauto = false\n')
for name in ('GIT_CONFIG_NOSYSTEM', 'TRAMPO_USER', 'TRAMPO_SID', 'TRAMPO_SESSION_ID', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_PROJECT_DIR', 'CLAUDECODE'):
    os.environ.pop(name, None)
import common  # noqa: E402

common.clock = lambda: datetime(2026, 1, 5, 12, tzinfo=timezone.utc).timestamp()

for name in filter(common.credential_like, list(os.environ)):
    os.environ.pop(name)
shutil.disk_usage = lambda folder: DISK(10**12, 0, 10**12)
STAND_IN = os.path.join(ROOT, 'bin')
os.makedirs(STAND_IN)
with open(os.path.join(STAND_IN, 'claude'), 'w') as f:
    f.write('#!/bin/sh\n[ "$1" = agents ] && echo "[]" && exit 0\nexit 1\n')
os.chmod(os.path.join(STAND_IN, 'claude'), 0o755)


def _direct_git():
    if sys.platform != 'darwin' or shutil.which('git') != '/usr/bin/git':
        return
    exec_path = subprocess.run(['git', '--exec-path'], capture_output=True, text=True).stdout.strip()
    usr = Path(exec_path).parent.parent
    if (usr / 'bin' / 'git').is_file() and exec_path != '/usr/libexec/git-core':
        os.symlink(usr / 'bin' / 'git', os.path.join(STAND_IN, 'git'))
        os.makedirs(os.path.join(ROOT, 'share', 'git-core'))
        for name in ('libexec', 'share/git-core/templates'):
            os.symlink(usr / name, os.path.join(ROOT, name))


_direct_git()
os.environ['PATH'] = STAND_IN + os.pathsep + os.environ['PATH']
VERSION = json.loads((Path(__file__).resolve().parent.parent.parent / '.claude-plugin' / 'plugin.json').read_text())['version']


def _launcher():
    f = Path(SHARED) / 'launcher'
    if not f.exists():
        new = f.with_name(f'launcher.{os.getpid()}')
        new.write_text(LAUNCHER)
        new.chmod(0o555)
        with contextlib.suppress(FileExistsError):
            os.link(new, f)
        new.unlink()
    if f.stat().st_mode & 0o777 != 0o555 or f.read_text() != LAUNCHER:
        raise AssertionError(f'a test changed the shared launcher {f}')
    return f


def program(path, body):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    os.link(_launcher(), path)
    path.with_name(f'{path.name}.does').write_text(f'{body}\n')
    return path


@contextlib.contextmanager
def python3_says(folder, says):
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
    if who not in _REPOSITORIES:
        template = Path(ROOT) / 'repositories' / str(len(_REPOSITORIES))
        template.mkdir(parents=True)
        sh(template, 'git', 'init', '-q', '-b', 'main')
        sh(template, 'git', 'config', 'user.name', who)
        sh(template, 'git', 'config', 'user.email', 'test@example.invalid')
        _REPOSITORIES[who] = template / '.git'
    return _REPOSITORIES[who]


def forget_the_sessions_of_past_tests():
    records = common.config_dir() / 'sittings'
    gone = [f for f in records.glob('*') if f.is_file() and not os.path.lexists(f.read_text().split('\n')[0])] if records.is_dir() else []
    for f in gone:
        for each in (f, f.with_name(f.name + '.also')):
            each.unlink(missing_ok=True)


def workspace(path, storage='git', who='Robin Vale', extra=''):
    forget_the_sessions_of_past_tests()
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


def product(top):
    origin, clone = Path(ROOT) / 'code' / 'origin.git', Path(ROOT) / 'code' / 'clone'
    if not clone.exists():
        origin.mkdir(parents=True)
        sh(origin, 'git', 'init', '-q', '--bare', '-b', 'main')
        sh(origin.parent, 'git', 'clone', '-q', str(origin), str(clone))
        sh(clone, 'git', 'checkout', '-q', '-B', 'main')
        sh(clone, 'git', 'config', 'user.name', 'Robin Vale')
        sh(clone, 'git', 'config', 'user.email', 'test@example.invalid')
        sh(clone, 'git', 'commit', '-q', '--allow-empty', '-m', 'start')
        sh(clone, 'git', 'push', '-q', '-u', 'origin', 'main')
    shutil.copytree(clone, Path(top) / 'product', symlinks=True)
    return Path(top) / 'product'


STARTS = {}


def _started(build):
    top = Path(tempfile.mkdtemp(prefix='start-', dir=ROOT))
    said = build(top)
    names = [(str(top.resolve()), True), (str(top), False)]
    trees = [f.parent.relative_to(top) for f in top.rglob('.git')]
    for tree in trees:
        if any(name in sh(top / tree, 'git', 'log', '--all', '-p', '--format=%B') for name, _ in names):
            raise AssertionError(f'a commit names the folder {top} it was made in, so a copy of it would point there')
    holds = [f.relative_to(top) for f in top.rglob('*') if f.is_file() and not f.is_symlink() and any(n.encode() in f.read_bytes() for n, _ in names)]
    tracked = [tree for tree in trees if sh(top / tree, 'git', 'ls-files')]
    return top, names, tracked, holds, said


def copied(top, key, build):
    top = Path(top)

    def here(text):
        for name, resolved in names:
            text = text.replace(name, str(top.resolve() if resolved else top))
        return text

    if key not in STARTS:
        STARTS[key] = _started(build)
    start, names, tracked, holds, said = STARTS[key]
    shutil.copytree(start, top, symlinks=True, dirs_exist_ok=True)
    for f in holds:
        (top / f).write_text(here((top / f).read_text()))
    for tree in tracked:
        sh(top / tree, 'git', 'update-index', '-q', '--refresh')
    return said and here(said)


def transcript(path, *lines):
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
    return Path(os.environ['CLAUDE_CONFIG_DIR']) / 'projects' / re.sub(r'[^A-Za-z0-9]', '-', os.path.realpath(ws))


def pin(sid, path):
    import common
    f = common.config_dir() / 'pinned' / sid
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(str(path), encoding='utf-8')


def sitting(ws, sid, *lines):
    f = project(ws) / f'{sid}.jsonl'
    f.parent.mkdir(parents=True, exist_ok=True)
    pin(sid, f)
    if os.path.isfile(Path(ws) / 'workspace.yaml'):
        import approval
        approval.keep_folder(ws, str(f))
    return transcript(f, *lines)


def typed_yes(ws, text):
    digest = hashlib.sha256(text.encode()).hexdigest()
    sitting(ws, f'yes-{digest[:12]}', ('human', text))
    return {'via': 'typed', 'sitting': f'yes-{digest[:12]}', 'msg_sha': digest, 'msg_at': '2026-01-05T09:00:00.000Z'}


def in_process_slots():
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


PLANTS = ('a link', 'a dead link', 'a hard link', 'a pipe', 'a folder', 'a read-only file')


def plant(f, how, other):
    f, other = Path(f), Path(other)
    f.parent.mkdir(parents=True, exist_ok=True)
    was = f.read_bytes() if f.is_file() else b''
    f.rmdir() if f.is_dir() and not f.is_symlink() else f.unlink(missing_ok=True)
    other.unlink(missing_ok=True)
    if how in ('a link', 'a hard link'):
        other.write_bytes(was)
    if how in ('a link', 'a dead link'):
        f.symlink_to(other)
    elif how == 'a hard link':
        os.link(other, f)
    elif how == 'a pipe':
        os.mkfifo(f)
    elif how == 'a folder':
        f.mkdir()
    else:
        f.write_bytes(was)
        f.chmod(0o444)
