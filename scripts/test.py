#!/usr/bin/env python3
"""Run every suite in core/scripts, one process per test class, several at a time.
    scripts/test.py [-j JOBS] [--part I/N] [test_file ...]
    scripts/test.py --linux [--cpus N] [--memory SIZE] [-j JOBS] [--part I/N] [test_file ...]
    scripts/test.py --learn LOG ...
Each class runs as `python3 -B -m unittest <file>.<Class>` in its own process, so tests of one class still share
their module and class state. A class that scripts/test_times.json calls slow runs as several processes, each with
some of its tests. --part runs one of N shares that together hold every test. --learn reads logs of whole runs and
writes the seconds of the slow classes to that file; a wrong or missing number costs balance, never a test.
--linux tests the working tree as it stands in a Linux container, with docker; CONTRIBUTING.md says what that leaves out.
Exits 1 when a class fails, crashes, runs no test or runs another number of tests than it holds, and when a share
is empty. The bytecode it makes for the run is checked against the source at each import and removed at the end."""
import argparse
import importlib.util
import json
import os
import py_compile
import re
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import NamedTuple

SUITES = Path(__file__).resolve().parent.parent / 'core' / 'scripts'
TIMES = Path(__file__).resolve().with_name('test_times.json')
RAN = re.compile(r'^Ran (\d+) tests? in', re.M)
SKIPPED = re.compile(r'^OK \(.*?skipped=(\d+)', re.M)
DONE = re.compile(r'(?:ok  |FAIL) (\w+\.\w+)(?: \[\d+/\d+\])?: \d+ tests, ([\d.]+)s')
SECONDS_PER_TEST = 0.4
LONGEST = 15
WORTH_KEEPING = 3


class Unit(NamedTuple):
    label: str
    names: tuple
    ids: tuple
    seconds: float


def outcome(code, output, expected=None):
    m = RAN.findall(output)
    ran = int(m[-1]) if m else 0
    return code == 0 and ran > 0 and expected in (None, ran) and re.search(r'^OK\b', output, re.M) is not None, ran


def suite_files(names=()):
    files = [SUITES / (n if n.endswith('.py') else n + '.py') for n in names] or list(SUITES.glob('test_*.py'))
    return sorted(files, key=lambda f: f.stat().st_size, reverse=True)


def collected(files):
    sys.path.insert(0, str(SUITES))
    classes = {}
    for f in files:
        try:
            stack = [unittest.defaultTestLoader.loadTestsFromName(f.stem)]
        except (Exception, SystemExit):
            # its own process fails and says why, and the other classes still run
            classes[f.stem] = {f.stem}
            continue
        while stack:
            for t in stack.pop():
                if isinstance(t, unittest.TestSuite):
                    stack.append(t)
                else:
                    name = t.id().rsplit('.', 1)[0] if '_FailedTest' not in type(t).__name__ else f.stem
                    classes.setdefault(name, set()).add(t.id())
    return classes


def seconds_of(name, ids, times):
    known = times.get(name) if isinstance(times, dict) else None
    usable = isinstance(known, (int, float)) and not isinstance(known, bool) and 0 < known < float('inf')
    return known if usable else len(ids) * SECONDS_PER_TEST


def units(classes, times):
    out = []
    for name, ids in classes.items():
        ids, seconds = sorted(ids), seconds_of(name, ids, times)
        n = int(max(1, min(len(ids), -(-seconds // LONGEST))))
        if n == 1:
            out.append(Unit(name, (name,), tuple(ids), seconds))
        for i in range(n if n > 1 else 0):
            some = tuple(ids[i::n])
            out.append(Unit(f'{name} [{i + 1}/{n}]', some, some, seconds * len(some) / len(ids)))
    return sorted(out, key=lambda u: (-u.seconds, u.label))


def share(units, i, n):
    held, load = [[] for _ in range(n)], [0] * n
    for u in units:
        lightest = load.index(min(load))
        held[lightest].append(u)
        load[lightest] += u.seconds
    return held[i - 1]


def part(text):
    m = re.fullmatch(r'(\d+)/(\d+)', text)
    if not m or not 1 <= int(m[1]) <= int(m[2]):
        raise argparse.ArgumentTypeError(f'{text} is not I/N with I from 1 to N')
    return int(m[1]), int(m[2])


def learned(logs):
    runs = []
    for text in logs:
        took = {}
        for name, seconds in DONE.findall(text):
            took[name] = took.get(name, 0) + float(seconds)
        runs.append(took)
    every = {name: statistics.median(r[name] for r in runs if name in r) for r in runs for name in r}
    return {name: round(s, 1) for name, s in sorted(every.items()) if s >= WORTH_KEEPING}


def known_times():
    try:
        return json.loads(TIMES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


@contextmanager
def bytecode(folder):
    made, was_there = [], (folder / '__pycache__').is_dir()
    try:
        for f in sorted(folder.glob('*.py')):
            target = Path(importlib.util.cache_from_source(str(f), optimization=''))
            if not target.exists():
                made.append(target)
                try:
                    py_compile.compile(str(f), str(target), invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH, quiet=2)
                except OSError:
                    break
        yield
    finally:
        for target in made:
            target.unlink(missing_ok=True)
        if made and not was_there:
            with suppress(OSError):
                made[0].parent.rmdir()


def run_one(unit, shared):
    start = time.monotonic()
    env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'TRAMPO_TEST_SHARED': shared}
    r = subprocess.run([sys.executable, '-B', '-m', 'unittest', *unit.names], cwd=SUITES, env=env,
                       capture_output=True, text=True)
    output = r.stdout + r.stderr
    return unit, *outcome(r.returncode, output, len(unit.ids)), time.monotonic() - start, output


def in_linux(ap, a):
    import linux
    cpus, memory = a.cpus or linux.CPUS, a.memory or linux.MEMORY
    wrong = '--learn runs no test' if a.learn else linux.problem(cpus, memory, a.jobs)
    if wrong:
        ap.error(wrong)
    jobs = a.jobs or max(1, round(float(cpus)))
    return linux.main(cpus, memory, ['-j', str(jobs), *(['--part', '{}/{}'.format(*a.part)] if a.part else []), *a.files])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('-j', '--jobs', type=int)
    ap.add_argument('--part', type=part, metavar='I/N')
    ap.add_argument('--learn', nargs='+', type=Path, metavar='LOG')
    ap.add_argument('--linux', action='store_true')
    ap.add_argument('--cpus')
    ap.add_argument('--memory')
    ap.add_argument('files', nargs='*')
    a = ap.parse_args(argv)
    if a.linux:
        return in_linux(ap, a)
    if a.cpus or a.memory:
        ap.error('--cpus and --memory go only with --linux')
    if a.jobs is None:
        a.jobs = os.cpu_count() or 2
    if a.learn:
        TIMES.write_text(json.dumps(learned(f.read_text(encoding='utf-8') for f in a.learn), indent=1) + '\n', encoding='utf-8')
        return 0
    # a stop must still remove the bytecode
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    with bytecode(SUITES), tempfile.TemporaryDirectory(prefix='trampo-run-') as shared:
        return run(a, shared)


def run(a, shared):
    start, total, failed, times = time.monotonic(), 0, [], []
    whole = units(collected(suite_files(a.files)), known_times())
    mine = share(whole, *a.part) if a.part else whole
    given = sum(len(u.ids) for u in mine)
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        try:
            for job in as_completed([pool.submit(run_one, u, shared) for u in mine]):
                unit, ok, ran, took, output = job.result()
                total += ran
                times.append((took, unit.label))
                print(f'{"ok  " if ok else "FAIL"} {unit.label}: {ran} tests, {took:.1f}s'
                      + ''.join(f', {n} skipped' for n in SKIPPED.findall(output)[-1:]), flush=True)
                if not ok:
                    failed.append((unit.label, f'{ran} of {len(unit.ids)} tests ran\n{output}'))
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    for name, output in failed:
        print(f'\n===== {name} =====\n{output}')
    slow = ', '.join(f'{n} {t:.0f}s' for t, n in sorted(times, reverse=True)[:3])
    where = f'Part {a.part[0]} of {a.part[1]}: ran' if a.part else 'Ran'
    print(f'\n{where} {total} of the {given} tests it was given, of {sum(len(u.ids) for u in whole)} in all, in {len(times)} '
          f'processes in {time.monotonic() - start:.0f}s with {a.jobs} jobs. Slowest: {slow}')
    if not given:
        print('FAILED: this run holds no test')
        return 1
    print(f'FAILED: {", ".join(n for n, _ in failed)}' if failed else 'OK')
    return 1 if failed or total != given else 0


if __name__ == '__main__':
    sys.exit(main())
