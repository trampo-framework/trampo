"""The part of scripts/test.py that runs the suites in a Linux container: scripts/test.py --linux."""
import ast
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGE_FILE = 'scripts/linux.Dockerfile'
CPUS, MEMORY = '2', '2g'
NOBODY = '1001:1001'
INSIDE = '''set -eo pipefail
export HOME=/work/home TMPDIR=/work/tmp GIT_CONFIG_GLOBAL=/dev/null
mkdir -p /work/home /work/tmp /work/repo
cd /work/repo
tar -C /src -cf - --null -T - | tar -xf -
git init -q -b main
git add -A -f
git -c user.name=tests -c user.email=tests@example.invalid commit -q -m "the tree as it stands"
exec python3 -B scripts/test.py "$@" < /dev/null'''
FAILED = re.compile(r'^(?:FAIL|ERROR): (.+)$', re.M)
TEST = re.compile(r'(test_\w+) \((test_\w+)\.(\w+)\.\1\)')
TIMED = re.compile(r'monotonic|perf_counter|process_time|time\.time\(|[Tt]imeout|SECONDS|signal\.alarm')


def problem(cpus, memory, jobs):
    if not re.fullmatch(r'\d+(\.\d+)?', cpus) or not float(cpus):
        return f'--cpus {cpus} is not a number of cores'
    if not re.fullmatch(r'[1-9]\d*[kmg]', memory):
        return f'--memory {memory} is not a size such as 1200m or 2g'
    return '-j needs at least one job' if jobs is not None and jobs < 1 else None


def tree():
    r = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z', '-co', '--exclude-standard'], stdout=subprocess.PIPE, check=True)
    names = dict.fromkeys(filter(None, r.stdout.split(b'\0')))
    paths = ((n, os.path.join(os.fsencode(ROOT), n)) for n in names)
    return b''.join(n + b'\0' for n, p in paths if os.path.islink(p) or os.path.isfile(p))


def image():
    text = (ROOT / IMAGE_FILE).read_bytes()
    name = f'trampo-suite:{hashlib.sha256(text).hexdigest()[:12]}'
    if subprocess.run(['docker', 'image', 'inspect', name], capture_output=True).returncode:
        print(f'Building the image from {IMAGE_FILE}, once until that file changes.', flush=True)
        if subprocess.run(['docker', 'build', '-t', name, '-'], input=text).returncode:
            return None
    return name


def command(name, made, cpus, memory, given):
    source = str(ROOT).replace('"', '""')
    user = f'{os.getuid()}:{os.getgid()}' if os.getuid() else NOBODY
    return ['docker', 'run', '--rm', '-i', '--init', '--name', name, '--network', 'none', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--user', user, '--cpus', cpus, '--memory', memory, '--memory-swap', memory, '--pids-limit', '2000',
            '--mount', f'type=bind,"source={source}",target=/src,readonly', '--tmpfs', f'/work:rw,exec,mode=1777,size={memory}',
            made, 'bash', '-c', INSIDE, 'tests', *given]


def timed(module, test):
    try:
        text = (ROOT / 'core/scripts' / f'{module}.py').read_text(encoding='utf-8')
        parts = {n.name: ast.get_source_segment(text, n) for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef)}
    except (OSError, SyntaxError):
        return False
    todo, seen = [test], set()
    while todo:
        name = todo.pop()
        if name in seen or name not in parts:
            continue
        seen.add(name)
        if TIMED.search(parts[name]):
            return True
        todo += re.findall(r'\b(\w+)\(', parts[name])
    return False


def only_timed(output):
    classes = re.split(r'^===== .+ =====$', output, flags=re.M)[1:]
    if not classes:
        return False
    for text in classes:
        found = [TEST.match(line) for line in FAILED.findall(text)]
        if not found or not all(m and timed(m[2], m[1]) for m in found):
            return False
    return True


def container(name, told, files):
    lines = []
    with tempfile.TemporaryFile() as listed:
        listed.write(files)
        listed.seek(0)
        ran = subprocess.Popen(told, stdin=listed, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        try:
            for line in ran.stdout:
                lines.append(line)
                print(line, end='', flush=True)
            return ran.wait(), ''.join(lines)
        finally:
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            subprocess.run(['docker', 'rm', '-f', name], capture_output=True)
            ran.stdout.close()
            ran.terminate()
            ran.wait()


def main(cpus, memory, given):
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    if not shutil.which('docker'):
        print('--linux needs docker, and there is none on the PATH. Without --linux the tests run on this machine itself.', file=sys.stderr)
        return 1
    if subprocess.run(['docker', 'version'], capture_output=True).returncode:
        print('docker is installed and does not answer: start it, then run this again.', file=sys.stderr)
        return 1
    load = os.getloadavg()[0]
    print(f'Load of this machine: {load:.1f}, {os.cpu_count()} cores. The container gets {cpus} cores and {memory}.', flush=True)
    made = image()
    if not made:
        print(f'The image in {IMAGE_FILE} could not be built, so no test ran.', file=sys.stderr)
        return 1
    name = f'trampo-suite-{uuid.uuid4().hex[:12]}'
    try:
        code, output = container(name, command(name, made, cpus, memory, given), tree())
    except KeyboardInterrupt:
        return 130
    if code and only_timed(output):
        print(f'Only tests that measure time or hold a time limit failed. The load was {load:.1f} at the start and is '
              f'{os.getloadavg()[0]:.1f} now: a run on a quiet machine decides.')
    return code
