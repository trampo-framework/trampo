#!/usr/bin/env python3
"""The one place that reads shell command text for the hooks.

It is a reader of typed text, not a shell. A command can reach a file, a program or a push in ways no reading of
its text shows: a script file, a name built at run time, another language. The hooks that use it are tripwires for
the forms an assistant reaches for, and the boundary that holds is elsewhere (git's own pre-push hook, the health
check). The known ways around are tests in test_shellread.py, class Ceilings, and a list in docs/decisions.md.
"""
import re
import shlex

SEPARATORS = ';&|\n'
# Two shapes of text that cannot run, and only when nothing in them executes: a heredoc with a quoted delimiter read
# by cat or tee on a line with no pipe, and the whole segment of a search command
INERT_HEREDOC = re.compile(r'''^[^\n|`]*?\b(?:cat|tee)\b[^\n|`]*?<<-?\s*(['"])(\w+)\1[^\n|`]*\n[\s\S]*?\n\2(?=\n|$)''', re.M)
# a search tool's pre-processor and git grep's pager each run a program of their own
RUNS_INSIDE = re.compile(r'\$\(|`|--pre\b|--open-files-in-pager|\s-O')
SEARCH = re.compile(r'^\s*(?:\w+=\S*\s+)*(?:\S*/)?(?:grep|egrep|fgrep|rg|git\s+(?:grep|log))\b')


def segments(text):
    """The command split at ; & | and line breaks that sit outside quotes."""
    out, cur, quote = [], '', None
    for ch in text:
        if quote:
            quote = None if ch == quote else quote
            cur += ch
        elif ch in '"\'':
            quote, cur = ch, cur + ch
        elif ch in SEPARATORS:
            out.append(cur)
            cur = ''
        else:
            cur += ch
    return [*out, cur]


def live(cmd):
    """The command without the text in it that cannot run. Anything that could still reach a shell stays in."""
    text = INERT_HEREDOC.sub(lambda m: m.group(0) if '$(' in m.group(0) else m.group(0).split('\n')[0], cmd)
    return '\n'.join(s for s in segments(text) if not (SEARCH.search(s) and not RUNS_INSIDE.search(s)))


INTERPRETER = re.compile(r'(?<![\w./-])(?:python[\d.]*|node|ruby|perl|osascript)\b')
WRITE_API = re.compile(r'''open\([^)]*,\s*(?:mode\s*=\s*)?['"](?:[wax]|r\+)|\.open\(\s*['"][wax]|write_(?:text|bytes)|(?:append|write)FileSync|'''
                       r'createWriteStream|shutil\.(?:copy|move)|os\.(?:open|rename|replace)')
END = r'''["']?(?=$|[\s;&|)])'''
TOKEN = r'''["']?[^\s;&|<>"']*'''


def words(cmd):
    """The command as the arguments of each part, with the comments dropped: what a command line says it runs on, as
    opposed to every character in it."""
    out = []
    for seg in segments(cmd):
        try:
            toks = shlex.split(seg, comments=True)
        except ValueError:
            toks = []
            for t in seg.split():
                if t.startswith('#'):
                    break
                toks.append(t.strip('"\''))
        if toks:
            out.append(toks)
    return out


READS = ('--get', '--get-all', '--get-regexp', '--list', '-l', '--get-urlmatch')
GIT_VALUE_OPTIONS = ('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env')
WRAPPERS = ('env', 'nohup', 'timeout', 'command', 'exec', 'nice', 'time', 'setsid', 'caffeinate')
SHELL = re.compile(r'(?:ba|da|z|k)?sh')


def unwrapped(toks):
    """The words from the program on, past variable settings and the wrappers a program is commonly started behind."""
    at = 0
    while at < len(toks) and (re.fullmatch(r'\w+=.*|-\w+|\d+[smhd]?', toks[at]) or toks[at].rsplit('/', 1)[-1] in WRAPPERS):
        at += 2 if toks[at] == '-u' else 1  # env -u NAME
    return toks[at:]


def sets_git_name(cmd):
    """Whether the command sets, adds or removes the git user name: the one place a person's identity is read from on
    a git workspace. A courtesy check on the form an assistant reaches for, not a guard: a file written by another
    route, or a name given in an environment variable the hook never sees, passes."""
    for toks in words(live(cmd)):
        at = next((i for i, t in enumerate(toks) if t.rsplit('/', 1)[-1] == 'git'), None)
        if at is None:
            continue
        i = at + 1
        while i < len(toks) and toks[i].startswith('-'):
            i += 2 if toks[i] in GIT_VALUE_OPTIONS else 1
        rest = toks[i + 1:] if i < len(toks) and toks[i] == 'config' else []
        if 'user.name' in rest and not any(r in READS for r in rest):
            after = rest[rest.index('user.name') + 1:]
            if after or any(r.startswith(('--unset', '--add', '--replace')) for r in rest):
                return True
        if any(r in ('--unset', '--unset-all') for r in rest) and 'user.name' in rest:
            return True
    return False


# A name git reads as, or resolves before, a ref under refs/remotes/ or refs/replace/: a short origin/<branch> is looked
# up under refs/origin/, refs/tags/ and refs/heads/ first. Case is ignored: a disk that ignores it opens the same file.
TEAM_REF = re.compile(r'(?i)^\+?(?:refs/)?(?:(?:heads/|tags/)?origin/|remotes/|replace/)')
# where origin is, what a fetch from it updates, and a file that may say either
TEAM_CONFIG = re.compile(r'(?i)(?:^|\W)(?:remote\.|url\.|include\.|includeif\.|branch\.\S+\.(?:remote|merge)\b)')
REMOTE_CHANGES = ('add', 'set-url', 'rename', 'remove', 'rm', 'set-head', 'set-branches')
CONFIG_WRITES = ('--add', '--unset', '--unset-all', '--replace-all', '--rename-section', '--remove-section')
TAKES_VALUE = {
    'branch': ('-u', '--set-upstream-to', '--contains', '--no-contains', '--merged', '--no-merged', '--points-at', '--format', '--sort'),
    'tag': ('-m', '--message', '-F', '--file', '-u', '--local-user', '--contains', '--no-contains', '--merged', '--no-merged',
            '--points-at', '--format', '--sort', '--cleanup'),
    'config': ('-f', '--file', '--blob', '--type', '--default', '--comment', '--value', '--url'),
    'update-ref': ('-m',), 'symbolic-ref': ('-m',), 'notes': ('--ref',),
    'checkout': ('-b', '-B', '--orphan'), 'switch': ('-c', '-C', '--create', '--force-create', '--orphan'), 'worktree': ('-b', '-B'),
    'fetch': ('-o', '--server-option', '--depth', '--deepen', '--shallow-since', '--shallow-exclude', '-j', '--jobs',
              '--upload-pack', '--negotiation-tip', '--refmap'),
    'pull': ('-o', '--server-option', '--depth', '--deepen', '--shallow-since', '--shallow-exclude', '-j', '--jobs',
             '--upload-pack', '--negotiation-tip', '--refmap', '-s', '--strategy', '-X', '--strategy-option'),
    'push': ('-o', '--push-option'),
}
LISTS = {'branch': ('-l', '--list', '-a', '--all', '-r', '--remotes', '--contains', '--no-contains', '--merged', '--no-merged',
                    '--points-at', '--show-current', '-v', '--verbose'),
         'tag': ('-l', '--list', '-n', '--contains', '--no-contains', '--merged', '--no-merged', '--points-at', '-v', '--verify')}
DELETES = {'branch': ('-d', '-D', '--delete', '-m', '-M', '--move', '-c', '-C', '--copy'), 'tag': ('-d', '--delete')}


def options(args, takes):
    """({option: its value or ''}, operands) of a git subcommand's words, as git's own option parser splits them: a
    bundle of short options one by one, and the value an option in `takes` has attached, after `=` or in the next word."""
    opts, ops, i = {}, [], 0
    while i < len(args):
        a, i = args[i], i + 1
        if a == '--':
            return opts, ops + args[i:]
        if a.startswith('--'):
            name, eq, value = a.partition('=')
            if name in takes and not eq and i < len(args):
                value, i = args[i], i + 1
            opts[name] = value
        elif a.startswith('-') and len(a) > 1:
            for n, ch in enumerate(a[1:], 2):
                opts['-' + ch] = ''
                if '-' + ch in takes:
                    opts['-' + ch] = a[n:]
                    if not a[n:] and i < len(args):
                        opts['-' + ch], i = args[i], i + 1
                    break
        else:
            ops.append(a)
    return opts, ops


def git_move(verb, args):
    """What this git subcommand does to the team copy, or None."""
    opts, ops = options(args, TAKES_VALUE.get(verb, ()))
    has = set(opts).intersection
    if verb in ('fast-import', 'filter-branch') or verb == 'replace' and (ops and not has(('-l', '--list')) or set(opts) - {'-l', '--list', '--format'}):
        return f'git {verb} rewrites objects or refs'
    if verb == 'remote' and ops[:1] and ops[0] in REMOTE_CHANGES:
        return f'git remote {ops[0]} changes where origin is or what a fetch from it updates'
    if verb == 'config':
        sub, keys = (ops[0], ops[1:]) if ops[:1] and ops[0] in ('set', 'unset', 'get', 'list', 'edit', 'rename-section', 'remove-section') else (None, ops)
        if sub == 'edit' or has(('-e', '--edit')):
            return 'git config --edit can change where origin is'
        writes = sub in ('set', 'unset', 'rename-section', 'remove-section') or (not sub and (has(CONFIG_WRITES) or not has(READS) and len(keys) > 1))
        if writes and any(TEAM_CONFIG.match(k) for k in keys[:2 if sub == 'rename-section' or has(('--rename-section',)) else 1]):
            return 'git config changes where origin is or what a fetch from it updates'
    named = []
    if verb == 'update-ref':
        if has(('--stdin',)):
            return 'git update-ref --stdin moves refs the command line does not show'
        named = ops[:1]
    if verb == 'symbolic-ref' and (len(ops) > 1 or has(('-d', '--delete'))):
        named = ops
    if verb in DELETES:
        named = ops if has(DELETES[verb]) else [] if has(LISTS[verb]) else ops[:1]
    if verb in ('checkout', 'switch') or verb == 'worktree' and ops[:1] == ['add']:
        named = [opts[o] for o in TAKES_VALUE[verb] if o in opts]
    if verb == 'notes':
        named = [opts.get('--ref', '')]
    if verb == 'push':
        named = [o.partition(':')[2] for o in ops if ':' in o]
    if any(TEAM_REF.match(n) for n in named):
        return f'git {verb} writes a ref named {shlex.quote(next(n for n in named if TEAM_REF.match(n)))}'
    if verb in ('fetch', 'pull'):
        specs = [] if has(('--all', '--multiple')) else ops[1:]
        if has(('--refmap',)) or any(s.partition(':')[2] for s in specs):
            return f'git {verb} names the ref it fetches into'
    return None


def moves_team_copy(cmd):
    """What the command does to origin's branch as this checkout knows it, or to where that comes from, or None: a ref
    under refs/remotes/ or refs/replace/ or one named origin/..., a replace object, a remote, the config that says where
    origin is (also set for one command with -c, --config-env or GIT_CONFIG_KEY_<n>), a fetch into a named ref. Read
    behind quotes, git's own options, variable settings, wrappers and `sh -c`; a script or another language is not."""
    for toks in words(live(cmd)):
        rest = unwrapped(toks)
        env = dict(t.split('=', 1) for t in toks[:len(toks) - len(rest)] if re.fullmatch(r'\w+=.*', t))
        prog = rest[0].rsplit('/', 1)[-1] if rest else ''
        if (SHELL.fullmatch(prog) and '-c' in rest[1:-1]) or prog == 'eval':
            found = moves_team_copy(rest[rest.index('-c') + 1] if prog != 'eval' else ' '.join(rest[1:]))
            if found:
                return found
        if prog != 'git':
            continue
        keys, i = [v for k, v in env.items() if re.fullmatch(r'GIT_CONFIG_KEY_\d+', k)], 1
        while i < len(rest) and rest[i].startswith('-'):
            a = rest[i]
            if a in ('-c', '--config-env') and i + 1 < len(rest):
                keys.append(rest[i + 1].partition('=')[0])
            elif a.startswith('--config-env='):
                keys.append(a.partition('=')[2].partition('=')[0])
            i += 2 if a in GIT_VALUE_OPTIONS else 1
        if any(TEAM_CONFIG.match(k) for k in keys) or TEAM_CONFIG.search(env.get('GIT_CONFIG_PARAMETERS', '')):
            return 'it sets where origin is, or what a fetch from it updates, for this command'
        if TEAM_REF.match(env.get('GIT_NOTES_REF', '')):
            return 'it writes notes into a ref named ' + shlex.quote(env['GIT_NOTES_REF'])
        verb = rest[i] if i < len(rest) else ''
        if verb in ('fetch', 'pull', 'remote') and set(env) & {'GIT_CONFIG', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM'}:
            return f'git {verb} reads where origin is from a config file it names'
        found = git_move(verb, rest[i + 1:])
        if found:
            return found
    return None


def shell_write(cmd, names, raw=False):
    """Whether the command writes onto a file with one of these names, in a form an assistant reaches for: a
    redirect, tee, an in-place edit, a copy or move onto it, truncate, or an interpreter that names it and a write
    call. A variable assigned the name counts as the name. Reads pass. `raw` takes the names as patterns."""
    name = '(?:' + '|'.join(names if raw else map(re.escape, names)) + ')'
    if not re.search(name, cmd):
        return False
    held = re.findall(rf'(?:^|[\s;&(])(\w+)={TOKEN}{name}{END}', cmd)
    target = f'(?:{TOKEN}{name}{END}' + ''.join(rf'''|["']?\$\{{?{v}\}}?{END}''' for v in held) + ')'
    seg = r'[^;&|\n]*'
    forms = (rf'>>?\|?\s*{target}',
             rf'(?<![\w-])tee\b{seg}\s{target}',
             rf'(?<![\w-])(?:sed|perl)\b{seg}\s-\w*i{seg}\s{target}',
             rf'(?<![\w-])(?:cp|mv|install|rsync|ln|dd)\b{seg}\s(?:of=)?{target}\s*(?:$|[;&|\n)])',
             rf'(?<![\w-])truncate\b{seg}\s{target}')
    return any(re.search(f, cmd, re.M) for f in forms) or bool(INTERPRETER.search(cmd) and WRITE_API.search(cmd))


# ponytail: no parse ends the list of spellings (an alias, a pipe into a shell, another language's exec), so a line
# that names push and one of these words reads as a push that skips git's hooks, whatever it pushes
BYPASS_WORD = re.compile(r'--no-veri|hookspath|git_config|alias\.|claude_config_dir|pi_coding_agent_dir|(?<!\w)(?:home|xdg_config_home|git_dir|git_exec_path)=')
PUSH = re.compile(r'(?<![\w-])(?:git-)?push(?![\w-])')
RUNS_TEXT = re.compile(r'\$\(|`|<\(|>\(')
WRITES_FILE = re.compile(r'(?<![<>&\d])>{1,2}\s*(?!/dev/null|&)[^\s>&]')
SAYS = re.compile(r'^\s*(?:echo|printf)\b')
MESSAGE = re.compile(r'''\s(?:-[a-zA-Z]*m|--message)(?:\s+|=)(?:"[^"]*"|'[^']*'|\S+)''')
COMMIT = re.compile(r'^\s*git\s+(?:commit|tag)\b')

HEREDOC = re.compile(r"""^([^\n]*)<<-?\s*(['"]?)(\w+)\2([^\n]*)\n[\s\S]*?\n[ \t]*\3[ \t]*(?=\n|$)""", re.M)
QUOTED = re.compile(r""""[^"]*"|'[^']*'""")
# The few programs whose text is only recorded or printed: the event script's notes, a commit or tag message, and a
# part that reads or prints with its output going nowhere but the screen. Every other program is tested on all its words.
# The event script counts only where a program stands: after any variable assignments, an optional python and an
# optional path. A mention of its name further along is an argument of some other program.
EVENT = r"""\s*(?:\w+=\S*\s+)*(?:(?:\S*/)?python[\d.]*\s+(?:-[BIEsSuOqv]+\s+)*)?(?:\S*/)?event\.py\s"""
RECORDS = re.compile('^' + EVENT)
KEEPS_ITS_INPUT = re.compile(r'^\s*(?:cat|tee)\b|^' + EVENT + r'|^\s*git\s+(?:commit|tag)\b')
HANDS_ON = re.compile(r'(?<![\w./-])(?:(?:ba|z|da|k)?sh|eval|xargs|ssh)(?![\w.-])|\s-c(?=\s|$)')
ONLY_READS = re.compile(r'^\s*(?:\w+=\S*\s+)*(?:\S*/)?(?:cat|head|tail|less|more|ls|wc|file|stat|diff|cmp|echo|printf|'
                        r'grep|egrep|fgrep|rg|git\s+(?:show|diff|status|blame|ls-files|grep|log))(?=\s|$)')
# what one part prints, another part of the same line may run
PIPED_TO_A_RUNNER = re.compile(r'\|\s*(?:\w+\s+)?(?:\S*/)?(?:(?:ba|z|da|k)?sh|xargs|python[\d.]*|node|ruby|perl)\b')


def run(cmd):
    """What the command runs, as (text, words) for each part: the text is what a gate pattern is tested against, the
    words are every argument of that part. Left out of the text: a part that only reads or prints and sends its output
    to no file, a commit or tag message, the quoted notes handed to the event script, and a heredoc body one of those
    keeps. A part that redirects its output is tested whole, the file it writes included."""
    def said(m):
        opener = m.group(1) + m.group(4)
        return opener if KEEPS_ITS_INPUT.search(opener) and not re.search(r'\||\$\(|`', opener) and not HANDS_ON.search(opener) else m.group(0)

    fed, out = bool(PIPED_TO_A_RUNNER.search(cmd)), []
    for seg in segments(HEREDOC.sub(said, cmd)):
        writes = WRITES_FILE.search(QUOTED.sub('', seg))
        if not fed and not writes and ONLY_READS.search(seg) and not RUNS_INSIDE.search(seg):
            continue
        text = MESSAGE.sub(' ', seg) if COMMIT.search(seg) else seg
        if not fed and RECORDS.search(seg) and not HANDS_ON.search(QUOTED.sub('', seg)):
            text = QUOTED.sub(lambda q: q.group(0) if re.search(r'\$\(|`', q.group(0)) or not re.search(r'\s', q.group(0)) else ' ', text)
        toks, full = words(text), words(seg)
        if toks and full:
            out.append((' '.join(toks[0]), full[0]))
    return out


def spoken(cmd):
    """The line as the push tripwire reads it. On a line that pipes nothing, substitutes nothing and writes no file,
    echo and printf text, a search pattern, a commit message and an inert heredoc only name words, so they are
    dropped. Any other line is read whole: whether something on it runs the text is the parse this does not do."""
    bare = re.sub(r'''"[^"]*"|'[^']*\'''', '', cmd)
    if RUNS_TEXT.search(cmd) or WRITES_FILE.search(bare) or re.search(r'(?<!\|)\|(?!\|)', bare):
        return cmd
    kept = []
    for s in segments(live(cmd)):
        if SAYS.search(s):
            continue
        kept.append(MESSAGE.sub(' ', s) if COMMIT.search(s) else s)
    return ' ; '.join(kept)


def push_bypass(cmd):
    """Whether the line pushes and names a way to skip git's hooks, where the boundary check runs, or the variable
    that moves the runtime's transcript folder or git's own configuration and programs."""
    flat = re.sub(r'''['"\\]''', '', spoken(cmd)).lower()
    return bool(PUSH.search(flat) and BYPASS_WORD.search(flat))
