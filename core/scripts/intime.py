#!/usr/bin/env python3
# loads before the check of the version, so it holds no newer syntax
import io
import json
import os
import signal
import sys
import time

BEGAN = time.monotonic()
# seconds, with LOG_SECONDS inside the limits in hooks.json
ANSWER_BY = {'gate': 13.5, 'needs-you': 9.0, 'sync-gate': 18.0}
LOG_SECONDS = 0.7
# what happens to a call the gate did not finish checking: 'refuse' or 'let through'
AT_THE_LIMIT = 'refuse'
# no gated action, control file or push goes through one of these
ONLY_READ = ('Read', 'Grep')
# a larger call is not parsed here, since that could take longer than is left
MOST_PARSED = 4 * 2 ** 20
REFUSAL = ('the check of this call ran out of time or was stopped, so the call did not run. Run the same call again. If it keeps ending like this, '
           'tell the person, who looks in a terminal of their own: the machine is overloaded, or a file or folder the check reads grew very large '
           '(workspace.yaml, telemetry/events, or the transcript of this session, which a new session leaves behind).')
FAULT = ('the check for %s failed with an error, so the call did not run. That is a fault of Trampo and not of this call, and the same call ends the same '
         'way. Read and Grep go on. Tell the person, who can do three things: run the command in a terminal of their own; put the last version back, or '
         'switch the plugin off, as "When a check fails" in docs/wiki/Adopting-it.md says, and then type /reload-plugins; and write it up with '
         '/trampo:report-issue.\n')
EVERYTHING = 'this whole call'
FIND = ' What to look for: a pipe or a very large file, which this lists: find %s ! -type d ! -type l \\( ! -type f -o -size +10M \\)'


# the workspaces that gave no answer in their share of the time
LATE = []


def left(step):
    return ANSWER_BY[step] - (time.monotonic() - BEGAN)


def end(child):
    # its own group holds what it started: asked first, so that git takes its lock files away
    for sig, wait in ((signal.SIGTERM, 0.1), (signal.SIGKILL, 0)) if child else ():
        for kill in (os.killpg, os.kill):
            try:
                kill(child, sig)
            except OSError:
                pass
        time.sleep(wait)


def answer(step):
    # returns only in the process that does the check: this one waits, since a signal can't stop a long call into C
    if step not in ANSWER_BY:
        return
    given, child = b'', 0

    def over(*_):
        said, code = 'refused', 2 if step == 'gate' else 0
        try:
            end(child)
            data = payload(given)
            said, code = at_the_limit(step, data)
            log_aside(step, data, said, code)
        finally:
            os._exit(code)

    def stopped(*_):
        end(child)
        os._exit(128 + signal.SIGTERM)
    signal.signal(signal.SIGALRM, over)
    signal.setitimer(signal.ITIMER_REAL, max(left(step), 0.05))
    given = sys.stdin.buffer.read()
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stopped)
    try:
        child = os.fork()
        if not child:
            os.setpgid(0, 0)
    except OSError:
        # the timer stays on, so that this process still ends in time wherever a signal can stop it
        pass
    if not child:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.default_int_handler)
        if step == 'gate':
            sys.excepthook = lambda kind, e, trace: broken(payload(given), kind.__name__)
        sys.stdin = io.TextIOWrapper(io.BytesIO(given), encoding=sys.stdin.encoding, errors=sys.stdin.errors)
        return
    status = os.waitpid(child, 0)[1]
    signal.setitimer(signal.ITIMER_REAL, 0)
    if os.WIFSIGNALED(status):
        over()
    code = os.WEXITSTATUS(status)
    if step == 'gate' and code not in (0, 2):
        broken(payload(given), 'Exit%d' % code)
    os._exit(code)


def broken(data, error, why=FAULT % EVERYTHING):
    said, code = 'refused', 2
    try:
        said, code = at_the_limit('gate', data, why)
        log_aside('gate', data, said, code, error)
    finally:
        os._exit(code)


def log_aside(step, data, said, code, error='OutOfTime'):
    # in a process of its own: what it reads can hold it in a long call into C, where a signal has to wait
    writer = 0

    def late(*_):
        if writer:
            os.kill(writer, signal.SIGKILL)
        os._exit(code)
    signal.signal(signal.SIGALRM, late)
    signal.setitimer(signal.ITIMER_REAL, LOG_SECONDS)
    try:
        writer = os.fork()
    except OSError:
        pass
    if writer:
        os.waitpid(writer, 0)
    else:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        log(step, data, said, error)


def payload(given):
    try:
        data = json.loads(given) if len(given) <= MOST_PARSED else {}
        return data if isinstance(data, dict) else {}
    except (ValueError, RecursionError):
        return {}


def at_the_limit(step, data, why=REFUSAL):
    if step != 'gate':
        return 'left out', 0
    if AT_THE_LIMIT != 'refuse' or data.get('tool_name') in ONLY_READ:
        return 'let through', 0
    os.write(2, why.encode())
    return 'refused', 2


def place(data):
    import common
    cwd = data.get('cwd') or os.getcwd()
    ws = common.find_workspace(cwd) or common.bound_workspace(cwd) or common.sitting_workspace(data.get('session_id'))
    name = ''.join(c for c in str(data.get('session_id')) if c.isalnum() or c in '_-')
    return ws, ws and common.state_dir(ws) / ('unchecked.%s' % name)


def log(step, data, said, error='OutOfTime'):
    import common
    # without a second process a check may have been stopped while it kept its own lines for later
    common.LATER = common.LOGGED = None
    common.SITTING = data.get('session_id')
    ws, note = place(data)
    late = error == 'OutOfTime'
    if said == 'refused' and late:
        os.write(2, (FIND % ' '.join(dict.fromkeys(f for w in (ws, *LATE) for f in folders(w))) + '\n').encode())
    common.hook_log(ws, {'hook': step, 'session': data.get('session_id'), 'tool': data.get('tool_name'), 'error': error, 'answer': said})
    if ws and late:
        common.log_line(note, ('%s\n' % said).encode())


def folders(ws):
    import common
    import shlex
    # find doesn't follow a link it is given, and the repository can start above the workspace
    here = os.path.realpath(str(ws)) if ws else ''
    found, top = [here] if ws else [], here
    while top and not os.path.lexists(os.path.join(top, '.git')):
        top = os.path.dirname(top) if top != os.path.dirname(top) else ''
    if top and os.path.isdir(os.path.join(top, '.git')):
        found += [os.path.join(top, '.git')] if top != here else []
    elif top:
        # a worktree's .git is a file that names its folder in the shared one
        shared = (common.read_record(os.path.join(top, '.git')) or '').partition('gitdir:')[2].strip().partition('/worktrees/')[0]
        found += [os.path.realpath(shared)] if os.path.isabs(shared) and '\0' not in shared else []
    return [shlex.quote(f) for f in (*found, os.path.realpath(str(common.config_dir())))]


def told(data):
    # moved before it is read, so of two checks that end at once one says it
    _, note = place(data)
    import common
    try:
        lines = (common.read_record(note.replace(note.with_name(note.name + '.said'))) or '').split('\n') if note else []
    except OSError:
        return None
    parts = [(lines.count('refused'), 'call', 'refused'), (lines.count('let through'), 'call', 'let through unchecked'),
             (lines.count('left out'), 'end-of-turn check', 'left out')]
    counted = ', '.join('%d %s%s %s' % (n, what, '' if n == 1 else 's', how) for n, what, how in parts if n)
    return counted and ("Trampo's checks ran out of time or were stopped: %s. The machine may be overloaded, or a file they read may have grown "
                        'very large. The lines with OutOfTime in .trampo/state/hook-log.jsonl name each one.' % counted)
