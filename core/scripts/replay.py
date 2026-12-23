#!/usr/bin/env python3
"""What a replay claims before it starts and what it leaves behind: the test environments it reads, a block of ports of its
own, one named browser session, and the work area only when it writes a repository. All of them are claims in the
workspace's shared state (claims.py, outward.py), so another replay, a deploy or another machine is held off by them.

  replay.start(ws, item, holder, envs, browser, repo=None, paths=())   (plan, notes): plan is None while anything is held
  replay.may_close(ws, name, item)                                     whether the item opened the browser session `name`
  replay.py --ws WORKSPACE leftovers ITEM --cwd DIR [--stop]           what listens in the item's port block or in DIR, each
                                                                       named; --stop then stops those and no other
"""
import argparse
import os
import signal
import subprocess
import sys

import claims
import outward
from untrusted import shown


def start(ws, item, holder, envs, browser, repo=None, paths=()):
    """(plan, notes): plan is {'envs', 'ports', 'browser'} once every claim is held, else None and a note naming what holds
    the one that was not. A replay that waits holds nothing, so it never keeps another replay out while it waits."""
    import run
    taken = []

    def wait(what, other):
        outward.release(ws, item=item)
        why = 'its claim is not shared yet' if other.get('unshared') else f'held by {claims.who(other)}'
        return None, [f'{item}: waits for {what}, {why}']

    for env in envs:
        other = outward.take(ws, env, item, holder)
        if other:
            return wait(f'the test environment {shown(env, 80)}', other)
        taken.append(env)
    if not claims.port_range(run.worker_config(ws)):
        outward.release(ws, item=item)
        return None, [f'{item}: run: ports names no range, so a replay has no block of ports of its own and starts nothing']
    block = claims.ports(ws, item, holder)
    if block is None:
        return wait('a block of ports', claims.UNSHARED)
    other = claims.browser(ws, browser, item, holder)
    if other:
        return wait(f'the browser session {shown(browser, 80)}', other)
    if repo:
        other = claims.take(ws, 'area', repo, item, holder, paths)
        if other:
            return wait(f'the work area {shown(repo, 80)}', other)
    return {'envs': taken, 'ports': block, 'browser': browser}, []


def may_close(ws, name, item):
    return bool(claims.holding(ws, 'browser', name, item))


def lsof(*args):
    try:
        r = subprocess.run(['lsof', '-nP', *args], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ''
    return r.stdout


def snapshot():
    """[(pid, command, port, working directory)] of every TCP listener on this machine, from lsof. A listener whose
    working directory cannot be read has ''."""
    seen, pid, command = [], None, ''
    for line in lsof('-iTCP', '-sTCP:LISTEN', '-Fpcn').splitlines():
        if line[:1] == 'p':
            pid = int(line[1:])
        elif line[:1] == 'c':
            command = line[1:]
        elif line[:1] == 'n' and pid and line.rpartition(':')[2].isdigit():
            seen.append((pid, command, int(line.rpartition(':')[2])))
    cwds, pid = {}, None
    for line in lsof('-a', '-d', 'cwd', '-p', ','.join(sorted({str(s[0]) for s in seen})), '-Fpn').splitlines() if seen else []:
        if line[:1] == 'p':
            pid = int(line[1:])
        elif line[:1] == 'n' and pid:
            cwds[pid] = line[1:]
    return sorted({(p, c, port, cwds.get(p, '')) for p, c, port in seen})


def listeners(block, cwd, seen=snapshot):
    """What listens in the replay's port block `(first, last)` or in its working directory: [{'pid', 'command', 'port',
    'cwd', 'in_block'}], each once per pid and port."""
    first, last = block
    out = []
    for pid, command, port, where in seen():
        in_block, in_dir = first <= port <= last, bool(where) and (where == cwd or where.startswith(cwd.rstrip('/') + '/'))
        if in_block or in_dir:
            out.append({'pid': pid, 'command': command, 'port': port, 'cwd': where, 'in_block': in_block})
    return out


def named(p):
    return (f"process {p['pid']} ({shown(p['command'], 40)}) listening on port {p['port']}, working directory "
            f"{shown(p['cwd'] or 'unknown', 120)}: " + ('in the port block' if p['in_block'] else
                                                        'in the working directory but outside its port block'))


def stop(found, say, kill=None):
    """Stop each process in `found`, after `say(named(it))`; only these. The ones a kill is refused for are returned, for the
    controller, whose sandbox may allow it."""
    refused = []
    for p in found:
        say(named(p))
        try:
            (kill or os.kill)(p['pid'], signal.SIGTERM)
        except OSError:
            refused.append(p)
    return refused


def block_of(ws, item):
    me = claims.copy_of(ws)
    for _, r in claims.local(ws):
        if r.get('kind') == 'ports' and r.get('item') == item and r.get('copy') == me:
            return int(r['key']), int(r['key']) + claims.BLOCK - 1
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(prog='replay.py')
    ap.add_argument('--ws', required=True)
    sub = ap.add_subparsers(dest='cmd', required=True)
    left = sub.add_parser('leftovers')
    left.add_argument('item')
    left.add_argument('--cwd', required=True)
    left.add_argument('--stop', action='store_true')
    args = ap.parse_args(argv)
    block = block_of(args.ws, args.item)
    if block is None:
        print(f'{args.item} holds no port block, so only its working directory is listed')
    found = listeners(block or (0, -1), os.path.realpath(args.cwd), lambda: snapshot())
    if not found:
        print('nothing listens in its port block or working directory')
    if args.stop:
        refused = stop(found, print)
        print(f'stopped {len(found) - len(refused)} of {len(found)}')
        for p in refused:
            print(f"not stopped, the controller stops it: process {p['pid']}")
        return 1 if refused else 0
    for p in found:
        print(named(p))
    return 0


if __name__ == '__main__':
    sys.exit(main())
