#!/usr/bin/env python3
"""Run every suite in core/scripts, one process per test class, several at a time.
    scripts/test.py [-j JOBS] [test_file ...]
Each class runs as `python3 -B -m unittest <file>.<Class>` in its own process, so tests of one class still share
their module and class state. One file holds a fifth of the tests, so a process per file would leave the run waiting
on it alone. Exits 1 when any class fails, crashes or runs no test."""
import argparse
import os
import re
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

SUITES = Path(__file__).resolve().parent.parent / 'core' / 'scripts'
RAN = re.compile(r'^Ran (\d+) tests? in', re.M)


def outcome(code, output):
    m = RAN.findall(output)
    ran = int(m[-1]) if m else 0
    return code == 0 and ran > 0 and re.search(r'^OK\b', output, re.M) is not None, ran


def suite_files(names=()):
    files = [SUITES / (n if n.endswith('.py') else n + '.py') for n in names] or list(SUITES.glob('test_*.py'))
    return sorted(files, key=lambda f: f.stat().st_size, reverse=True)


def units(files):
    # the longest start early, so the last to finish is a short one
    sys.path.insert(0, str(SUITES))
    counts = {}
    for f in files:
        stack = [unittest.defaultTestLoader.loadTestsFromName(f.stem)]
        while stack:
            for t in stack.pop():
                if isinstance(t, unittest.TestSuite):
                    stack.append(t)
                else:
                    unit = t.id().rsplit('.', 1)[0] if '_FailedTest' not in type(t).__name__ else f.stem
                    counts[unit] = counts.get(unit, 0) + 1
    return sorted(counts.items(), key=lambda kv: kv[1], reverse=True)


def run_one(unit):
    start = time.monotonic()
    env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null'}
    r = subprocess.run([sys.executable, '-B', '-m', 'unittest', unit], cwd=SUITES, env=env,
                       capture_output=True, text=True)
    output = r.stdout + r.stderr
    return unit, *outcome(r.returncode, output), time.monotonic() - start, output


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('-j', '--jobs', type=int, default=os.cpu_count() or 2)
    ap.add_argument('files', nargs='*')
    a = ap.parse_args(argv)
    start, total, failed, times = time.monotonic(), 0, [], []
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        for job in as_completed([pool.submit(run_one, u) for u, _ in units(suite_files(a.files))]):
            name, ok, ran, took, output = job.result()
            total += ran
            times.append((took, name))
            print(f'{"ok  " if ok else "FAIL"} {name}: {ran} tests, {took:.0f}s', flush=True)
            if not ok:
                failed.append((name, output))
    for name, output in failed:
        print(f'\n===== {name} =====\n{output}')
    slow = ', '.join(f'{n} {t:.0f}s' for t, n in sorted(times, reverse=True)[:3])
    print(f'\nRan {total} tests in {len(times)} classes in {time.monotonic() - start:.0f}s with {a.jobs} jobs. Slowest: {slow}')
    print(f'FAILED: {", ".join(n for n, _ in failed)}' if failed else 'OK')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
