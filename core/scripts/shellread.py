#!/usr/bin/env python3
import bisect
import functools
import os
import re
import shlex
from collections import deque

SEPARATORS = ';&|\n'
SEPARATOR = re.compile(r'[;&|\n]')
PRINTER = re.compile(r'\b(?:cat|tee)\b')
QUOTED_OPENER = re.compile(r'''<<-?\s*(['"])(\w+)\1''')
LINE_LEFT = re.compile(r'[^\n|`]*')
# a search tool's pre-processor and git grep's pager each run a program of their own
RUNS_INSIDE = re.compile(r'\$\(|`|--pre\b|--open-files-in-pager|\s-O')
SEARCH = re.compile(r'^\s*(?:\w+=\S*\s+)*(?:\S*/)?(?:grep|egrep|fgrep|rg|git\s+(?:grep|log))\b')


CONTINUED = re.compile(r'(?<!\\)((?:\\\\)*)\\\n')
# what can make bash keep two lines apart that joined() joins
CONFUSES = re.compile(r'[\'"#`$]|<<|[^\S \t\n]')


def joined(text):
    return CONTINUED.sub(r'\1', text)


def _piece(*ends):
    escaping = [rf"""{re.escape(e)}[^{re.escape(e[-1])}\\]*+(?:\\.[^{re.escape(e[-1])}\\]*+)*+(?:\\\Z)?({e[-1]})?""" for e in ends]
    return re.compile('|'.join([r'(\\(?:.|\Z))', *escaping, "'[^']*+(')?"]), re.S)


BASH_QUOTES = {True: _piece("$'", '"', '`'), False: _piece("$'", '"')}
SHELL_QUOTES = _piece('"')
PLAIN_QUOTES = re.compile(r"""'[^']*+(')?|"[^"]*+(")?""")


def _masked(text, pieces):
    # a piece captures nothing only when the text ends inside the quote it opens
    mask, last = bytearray(len(text)), None
    for last in pieces.finditer(text):
        start, end = last.span()
        mask[start:end] = b'\1' * (end - start)
    return mask, last is not None and last.lastindex is None


def quoted(text, backticks=True):
    return _masked(text, BASH_QUOTES[backticks])


def plain_quoted(text):
    # kept beside quoted(): where the two disagree, a caller takes the reading that sees more
    return _masked(text, PLAIN_QUOTES)


@functools.lru_cache(maxsize=16)
def _splits(text):
    # a backtick holds commands that run, so its text is split like any other
    found = [m.start() for m in SEPARATOR.finditer(text)]
    if not found:
        return ()
    bash, plain = quoted(text, backticks=False)[0], plain_quoted(text)[0]
    out, start = [], 0
    for i in found:
        if bash[i] and plain[i]:
            continue
        before = text[max(start, i - 2):i]
        if text[i] in '|&' and before.endswith(('>', '<')) and not before.startswith('\\'):
            continue
        out.append(i)
        start = i + 1
    return tuple(out)


def segments(text):
    out, start = [], 0
    for i in _splits(text):
        out.append(text[start:i])
        start = i + 1
    return [*out, text[start:]]


def feeds_a_pipe(text):
    out, start = [], 0
    for i in _splits(text):
        out.append(text[i] == '|' and text[i + 1:i + 2] != '|' and not text[start:i].endswith('|'))
        start = i + 1
    return [*out, False]


def _comments(text, mask):
    return {m.start() for m in re.finditer('#', text) if not mask[at := m.start()] and (at == 0 or text[at - 1].isspace() and not mask[at - 1])}


def comment_or_open_quote(text):
    (bash, open_bash), (plain, open_plain) = quoted(text), plain_quoted(text)
    return bool(_comments(text, bash) or _comments(text, plain)) or open_bash or open_plain


def uncommented(seg):
    # cut only where both readings find a comment, so no word that either of them keeps is lost
    if '#' not in seg:
        return seg
    both = _comments(seg, quoted(seg)[0]) & _comments(seg, escaped_mask(seg))
    return seg[:min(both)] if both else seg


def escaped_mask(text):
    return _masked(text, SHELL_QUOTES)[0]


BLANK = re.compile(r'[ \t\r\n]*+')
QUOTED_PART = r"""\\.|'[^']*+'|"[^"\\]*+(?:\\.[^"\\]*+)*+\""""
SHELL_WORD = {hashes: re.compile(rf"""(?:[^ \t\r\n'"\\{'#' if hashes else ''}]++|{QUOTED_PART})++""", re.S) for hashes in (True, False)}
QUOTED_PARTS = re.compile(QUOTED_PART, re.S)


def _bare(part):
    said = part[0]
    return said[1:] if said[0] == '\\' else said[1:-1] if said[0] == "'" else re.sub(r'\\(["\\])', r'\1', said[1:-1])


def split_words(text, comments=False):
    # in place of shlex.split, whose time grows with the square of a word
    out, at, word = [], 0, SHELL_WORD[comments]
    while (at := BLANK.match(text, at).end()) < len(text):
        if comments and text[at] == '#':
            at = text.find('\n', at) + 1 or len(text)
            continue
        found = word.match(text, at)
        if not found:
            raise ValueError('a quote or a backslash that nothing ends')
        out.append(QUOTED_PARTS.sub(_bare, found[0]))
        at = found.end()
    return out


def without_inert_heredocs(text):
    return _inert_heredocs(text)[0]


def _inert_heredocs(text):
    if '<<' not in text:
        return text, []
    lines, starts, closing = text.split('\n'), [0], {}
    for n, line in enumerate(lines):
        starts.append(starts[-1] + len(line) + 1)
        closing.setdefault(line, []).append(n)

    def closes_at(row):
        clear = LINE_LEFT.match(text, starts[row]).end()
        printer = PRINTER.search(text, starts[row], clear)
        at = text.find('<<', printer.end(), clear) if printer else -1
        while at >= 0:
            opener = QUOTED_OPENER.match(text, at)
            if opener:
                on = bisect.bisect_right(starts, opener.start(2)) - 1
                left = clear if on == row else LINE_LEFT.match(text, opener.end()).end()
                rows = closing.get(opener.group(2), ())
                n = bisect.bisect_left(rows, on + 2)
                if left == starts[on + 1] - 1 and n < len(rows):
                    return rows[n]
            at = text.find('<<', at + 1, clear)
        return None
    out, spans, row = [], [], 0
    while row < len(lines):
        out.append(lines[row])
        last = closes_at(row)
        spans += [] if last is None else [(starts[row + 1], starts[last + 1] - 1)]
        if last is not None and '$(' in '\n'.join(lines[row:last + 1]):
            out += lines[row + 1:last + 1]
        row = row + 1 if last is None else last + 1
    return '\n'.join(out), spans


@functools.lru_cache(maxsize=8)
def live(cmd):
    text = without_inert_heredocs(cmd)
    return '\n'.join(s for s in segments(text) if not (SEARCH.search(s) and not RUNS_INSIDE.search(s)))


# the first `open(` before a `)` stands for each one after it, so the text between is read once
def _call(name, args):
    return rf'(?:\A|\))(?>[^)]*?{name}\()[^)]*{args}'


INTERPRETER = re.compile(r'(?<![\w./-])(?:python[\d.]*|node|ruby|perl|osascript)\b')
WRITE_API = re.compile(_call('open', r''',\s*(?:mode\s*=\s*)?['"](?:[wax]|r\+)''') + r'''|\.open\(\s*['"][wax]|write_(?:text|bytes)|'''
                       r'''(?:append|write|copy)File(?:Sync)?\b|createWriteStream|shutil\.(?:copy|move)|os\.(?:open|rename|replace)|'''
                       r'''\b(?:File|IO)\.(?:bin)?write\b|''' + _call(r'\bFile\.new', r''',\s*['"][wa]''') + r'''|'''
                       r'''\bopen\s*(?:\(\s*)?(?:my\s+)?[$\w]+\s*,\s*['"](?:\+?>|\+<)''')
END = r'''["']?(?=$|[\s;&|)])'''
TOKEN = r'''["']?[^\s;&|<>"']*'''


def words(cmd):
    # the order says nothing about the folder a command runs in: placed() does
    return [*typed_words(cmd), *(toks for _, toks, grouped in placed(cmd) if grouped)]


def typed_words(cmd):
    return [*_typed_words(cmd)]


@functools.lru_cache(maxsize=16)
def _typed_words(cmd):
    out = []
    for seg in segments(cmd):
        try:
            toks = split_words(uncommented(seg))
        except ValueError:
            toks = []
            for t in seg.split():
                if t.startswith('#'):
                    break
                toks.append(t.strip('"\''))
        if toks:
            out.append(toks)
    return tuple(out)


READS = ('--get', '--get-all', '--get-regexp', '--list', '-l', '--get-urlmatch')
GIT_VALUE_OPTIONS = ('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env')
WRAPPERS = ('env', 'nohup', 'timeout', 'command', 'exec', 'nice', 'time', 'setsid', 'caffeinate')
SHELL = re.compile(r'(?:ba|da|z|k)?sh')


BEFORE_THE_PROGRAM = re.compile(r'\w+=.*|-\w+|\d+[smhd]?')


def unwrapped(toks):
    at = 0
    while at < len(toks) and (BEFORE_THE_PROGRAM.fullmatch(toks[at]) or toks[at].rsplit('/', 1)[-1] in WRAPPERS):
        at += 2 if toks[at] == '-u' else 1  # env -u NAME
    return toks[at:]


def sets_git_name(cmd):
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


# git looks a short origin/<branch> up as refs/origin/, a tag and a head before refs/remotes/; a disk may ignore case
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


def eval_text(rest):
    # a run of evals is passed in one step, since each would otherwise be read again; never where that changes a word
    at = 1
    for n, word in enumerate(rest[1:], 1):
        program = word.rsplit('/', 1)[-1]
        if program == 'eval':
            at = n + 1
        elif word == '-u' or not re.fullmatch(r'[\w=./-]*', word) or program not in WRAPPERS and not BEFORE_THE_PROGRAM.fullmatch(word):
            break
    return ' '.join(rest[at:] if at == len(rest) or typed_words(' '.join(rest[at:])) == [rest[at:]] else rest[1:])


def moves_team_copy(cmd):
    for toks in words(live(cmd)):
        rest = unwrapped(toks)
        env = dict(t.split('=', 1) for t in toks[:len(toks) - len(rest)] if re.fullmatch(r'\w+=.*', t))
        prog = rest[0].rsplit('/', 1)[-1] if rest else ''
        if (SHELL.fullmatch(prog) and '-c' in rest[1:-1]) or prog == 'eval':
            found = moves_team_copy(rest[rest.index('-c') + 1] if prog != 'eval' else eval_text(rest))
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


SCRIPTS = os.path.dirname(os.path.abspath(__file__))
LEADS_GIT = (r'GIT_(?:CONFIG(?:_(?:COUNT|PARAMETERS|GLOBAL|SYSTEM|NOSYSTEM|(?:KEY|VALUE)_\d+))?|DIR|COMMON_DIR|WORK_TREE|OBJECT_DIRECTORY|'
             r'ALTERNATE_OBJECT_DIRECTORIES|NAMESPACE|EXEC_PATH|SSH|SSH_COMMAND|PROXY_COMMAND|SSL_NO_VERIFY|SSL_CAINFO|REPLACE_REF_BASE|GRAFT_FILE|'
             r'SHALLOW_FILE|EXTERNAL_DIFF|(?:LITERAL|GLOB|NOGLOB|ICASE)_PATHSPECS)|HOME|XDG_CONFIG_HOME')
# only $NAME and ${NAME} read one: the ways to set one are many, so any other word that holds the name counts
NAMES_A_LEAD = re.compile(rf'(?:(?<![\w$])|^-\w*S)(?<!\$\{{)({LEADS_GIT})(?!\w)|\$\{{({LEADS_GIT}):?=')
SETS_A_LEAD = re.compile(rf'(?:(?<![\w$])|^-\w*S)({LEADS_GIT})\+?=')
RUNS_A_FILE = re.compile(r'(?:\S*/)?python[\d.]*')


def own_script(folder, word):
    # a path that holds a variable, or stands in a folder the text doesn't tell, is taken for ours by its name
    at, name = os.path.split(word)
    if not UNTOLD.search(name) and (not name.endswith('.py') or name.startswith('test_') or not os.path.isfile(os.path.join(SCRIPTS, name))):
        return False
    at = os.path.expanduser(at)
    if not UNTOLD.search(name) and (UNTOLD.search(at) or not os.path.isabs(at) and (not folder or UNTOLD.search(folder))):
        return True
    at = os.path.normpath(os.path.join(folder or os.sep, at))
    return at.endswith(os.path.join(os.sep, 'core', 'scripts')) or os.path.realpath(at) == os.path.realpath(SCRIPTS)


def file_run(toks):
    # the word an interpreter would take for its script
    at = next((n for n, tok in enumerate(toks) if RUNS_A_FILE.fullmatch(tok)), len(toks))
    return next((tok for tok in toks[at + 1:] if not tok.startswith('-')), '')


def leads_own_git(cmd, cwd):
    if not re.search(LEADS_GIT, re.sub(r"""['"\\]""", '', cmd)):
        return None
    fed = bool(PIPED_TO_A_RUNNER.search(cmd))
    names, runs = {}, False
    for folder, toks in [*placed_within(cmd, cwd), *placed_if_cd_fails(cmd, cwd)]:
        line = ' '.join(toks[program_at(toks):])
        printed = SAYS.search(line) and (fed or ' -v ' in line)
        if toks[:1] == ['unset'] or (ONLY_READS.search(line) or COMMIT.search(line)) and not printed:
            continue
        words = [word for tok in toks for word in (tok.split() if printed else [tok])]
        ours = [own_script(folder, f'{word}.py' if before == '-m' else word) for before, word in zip(['', *words], words)]
        # a quoted text is free only behind the script that is run, since our path can stand in an assignment or an option too
        run = at = program_at(words)
        if run < len(words) and RUNS_A_FILE.fullmatch(words[run]):
            run = next((n for n in range(run + 1, len(words)) if not words[n].startswith('-')), len(words))
        # a path right behind an option may be the option's value and not the program
        frees = run < len(words) and ours[run] and not (run == at and words[at - 1:at] and words[at - 1].startswith('-'))
        for n, word in enumerate(words):
            removed = 'env' in map(os.path.basename, words[:n]) and (words[n - 1] in ('-u', '--unset') or word.startswith('--unset='))
            text = re.search(r'\s', word)
            if not removed and not (text and n > run and frees):
                names.update((m[1] or m[m.lastindex], 1) for m in (SETS_A_LEAD if text else NAMES_A_LEAD).finditer(word))
        runs = runs or bool(UNTOLD.search(file_run(words))) or any(ours)
    if names and runs:
        return (f"it names {', '.join(names)} on a line that runs a script of Trampo's own, or may run one, which would then ask another repository, "
                'or ask it through another program or with other settings')
    return None


PLAIN_ARGUMENT = r"""(?:[\w./@%+,:=~-]++|'[^']*+'|"[^"$`\\!]*+")++"""
REST_OF_A_PART = rf'(?:[ \t]++{PLAIN_ARGUMENT})*+[ \t]*+(?:;|&&|\n)'
BEFORE_A_COMMIT = re.compile(rf'[ \t\n]*+(?:cd|git[ \t]++add){REST_OF_A_PART}')
AFTER_A_MESSAGE = re.compile(REST_OF_A_PART)
PLAIN_MESSAGE = re.compile(r"""[ \t\n]*+git[ \t]++commit(?:[ \t]++(?:-[qas]|--quiet|--signoff|--allow-empty)(?=[ \t]))*+"""
                           r"""(?:[ \t]++(?:-[qas]*+m[ \t]*+|--message(?:=|[ \t]++))(?:'[^']*+'|"[^"$`\\!]*+")(?=[ \t\n;&]|\Z))++""")


def messages_apart(cmd):
    # the message stays on a line of its own and not away, since what follows may still run it
    if 'commit' not in cmd or re.search(r'[^\t\n -~]|[$`\\]|<<', cmd) or HANDS_ON.search(cmd) or PIPED_TO_A_RUNNER.search(cmd):
        return cmd
    out, at = [], 0
    while True:
        before, message = BEFORE_A_COMMIT.match(cmd, at), PLAIN_MESSAGE.match(cmd, at)
        after = AFTER_A_MESSAGE.match(cmd, message.end()) if message else before
        if message:
            out += [cmd[at:message.end()], '\n']
            at = message.end()
        if not after:
            return ''.join([*out, cmd[at:]])
        out.append(cmd[at:after.end()])
        at = after.end()


def shell_write(cmd, names, raw=False, by_target=False):
    # `by_target` is for saying who wrote a file, never for a gate: a script has to hold the name as a string of its own
    return any(write_rules(cmd, names, raw, by_target))


def text_only(cmd, names, raw=False):
    form, interpreter = write_rules(cmd, names, raw)
    return interpreter and not form and not write_rules(cmd, names, raw, by_target=True)[1]


DOWNLOADER = re.compile(r'(?<![\w-])(curl|wget)\b')
JOINED_OUTPUT = {'curl': re.compile(r'(?<=\s)(-[a-zA-Z]*?o)(?=\S)'), 'wget': re.compile(r'(?<=\s)(-[a-zA-Z]*?[oO])(?=\S)')}
INERT_QUOTE = re.compile('\'[^\']*\'|"[^"`$]*"')


def joined_outputs_split(cmd):
    # a name is looked for where a word starts, so a value joined to its option is spaced apart
    if not DOWNLOADER.search(cmd):
        return cmd
    masked = INERT_QUOTE.sub(lambda q: ' ' * len(q.group(0)), cmd)
    out, start = [], 0
    for end in [*(m.start() for m in re.finditer(r'[;&|\n]', masked)), len(cmd)]:
        part = cmd[start:end]
        m = DOWNLOADER.search(masked, start, end)
        at = m.end() - start if m else 0
        out.append(part[:at] + JOINED_OUTPUT[m.group(1)].sub(r'\1 ', part[at:]) if m else part)
        out.append(cmd[end:end + 1])
        start = end + 1
    return ''.join(out)


class Split(str):
    # already spelled out by write_texts, whose copies of the words no longer show where one ends
    pass


# stands between the parts of a line put together: no word or name crosses it, and each one before it has ended
APART = ';\n;'
LONG_RUN = re.compile(r"""[^\s;&|<>"']{256,}+""")
ENDS_A_NAME = re.compile(r"""["']?(?:[\s;&|)]|\Z)""")
SETS = re.compile(r'(?:^|[\s;&(])(\w+)=')
USES = re.compile(r"""(?<=\$)(\{?)(\w+)(?=\}?["']?(?:[\s;&|)]|\Z))""")
VALUE = re.compile(r"""["']?[^\s;&|<>"']*+""")
CLASS = r'\[(?:\\.|[^\]\\])*\]'
PIECES = re.compile(rf'\(\?<?[=!]((?:{CLASS}|\\.|[^()\[\]\\])*)\)|({CLASS}|\(\?>|\\.|.)', re.S)
# a - inside a class is a range, and one between other signs may span a quote
KEEPS_THE_RUN = re.compile(r"""\[(?!\^)-?(?:\\[wd-]|[a-zA-Z]-[a-zA-Z]|[0-9]-[0-9]|\\?[^\w\s;&|<>"'\\-]|\w)*-?\]|\\(?:[wd]|[^\w\s;&|<>"'])|\(\?>|[^\s;&<>"'\\.\[]""")
OPTION_WORD = re.compile(r'-[\w-]*=?')
WRITERS = {'tee': 'tee', 'truncate': 'truncate', 'in place': 'sed|perl', 'copy': 'cp|mv|install|rsync|ln|dd', 'curl': 'curl', 'wget': 'wget'}
IN_PLACE = re.compile(r'\s-\w*i')


@functools.lru_cache(maxsize=16)
def without_dead_runs(text):
    # for speed only: no written name can end in such a run, and each rule would read it again
    def dead(m):
        return not (')' in m[0] or ENDS_A_NAME.match(text, m.end()) or OPTION_WORD.fullmatch(m[0]))
    return LONG_RUN.sub(lambda m: '_' * len(m[0]) if dead(m) else m[0], text)


@functools.lru_cache(maxsize=16)
def write_forms(cmd):
    parts, forms = re.split(r'[;&|\n]', cmd), {}
    for form, programs in WRITERS.items():
        program, tails = re.compile(rf'(?<![\w-])(?:{programs})\b'), []
        for part in parts if program.search(cmd) else ():
            m = program.search(part)
            m = IN_PLACE.search(part, m.end()) if m and form == 'in place' else m
            if m:
                tails.append(part[m.end():])
        if tails:
            forms[form] = APART.join(tails)
    if '>' in cmd or '--outp' in cmd:
        forms['redirect'] = cmd
    return forms, bool(INTERPRETER.search(cmd) and WRITE_API.search(cmd))


@functools.lru_cache(maxsize=64)
def in_one_run(name):
    # no when that can't be told, and the text is then read whole
    def keeps(piece):
        return {r'\s', *';&|<>"\''} <= {c if c == r'\s' else c[-1] for c in re.findall(r'(?s)\\.|.', piece)} if piece.startswith('[^') else KEEPS_THE_RUN.fullmatch(piece)
    return all(keeps(piece) if piece else re.fullmatch(CLASS, looks) or in_one_run(looks) for looks, piece in PIECES.findall(name))


def names_set(cmd, name):
    out, at, passed, value = [], 0, 0, re.compile(f'({TOKEN}{name}){END}')
    for m in SETS.finditer(cmd):
        # a run that holds no such name after one of its = holds none after its later ones
        if m.start() < at or m.end() < passed:
            continue
        end = VALUE.match(cmd, m.end()).end()
        could = not in_one_run(name) or ENDS_A_NAME.match(cmd, end) or ')' in cmd[m.end():end]
        found = could and value.match(cmd, m.end())
        if found:
            out.append((m[1], found.span(1)))
            at = found.end()
        else:
            passed = end
    return out


def write_rules(cmd, names, raw=False, by_target=False):
    cmd = cmd if isinstance(cmd, Split) else spelled_out(cmd)
    forms, interpreter = write_forms(cmd)
    name = '(?:' + '|'.join(names if raw else map(re.escape, names)) + ')'
    if not (forms or interpreter) or not re.search(name, cmd):
        return False, False
    held = [v for v, _ in names_set(cmd, name)] if forms and '$' in cmd else []
    same = {v: held[0] for v in held}

    def writes(form, text):
        if re.search(write_rule(form, f'(?:{TOKEN}{name}{END})'), without_dead_runs(text) if in_one_run(name) else text):
            return True
        # apart from the names, which may hold a $ of their own
        return held and re.search(write_rule(form, rf"""(?:["']?\$\{{?{held[0]}\}}?{END})"""), USES.sub(lambda m: m[1] + same.get(m[2], m[2]), text))
    form = any(bool(writes(*f)) for f in forms.items())
    named = interpreter and by_target and re.search(rf"""["'][^\s"']*{name}["']""", cmd)
    return form, bool(interpreter and (named or not by_target))


def write_rule(form, target):
    return {'redirect': rf'>>?\|?\s*{target}|>&\s*{target}|\s--outp[a-z-]*(?:=|\s+){target}', 'copy': rf'\s(?:of=)?{target}\s*(?:$|[;)])',
            'curl': joined_or_apart('o', target), 'wget': joined_or_apart('[oO]', target)}.get(form, rf'\s{target}')


def written_among(cmd, paths, start):
    # reads the command once for all paths; the caller gives only paths that begin with a match of `start`
    cmd = cmd if isinstance(cmd, Split) else spelled_out(cmd)
    forms, interpreter = write_forms(cmd)
    if interpreter or not paths:
        return set(paths)
    sizes, out = {len(p) for p in paths}, set()

    def ending(text, first, end):
        for size in sizes:
            at = end - size
            if at >= first and text[at:end] in paths and not re.match(r'[\w.-]', text[at - 1:at]):
                out.add(text[at:end])
    name = rf"""(?>[^\s;&|<>"']*?{start}[^\s;&|<>"']*)"""
    held = {}
    for variable, word in names_set(cmd, name) if forms and '$' in cmd else ():
        held.setdefault(variable, []).append(word)
    for form, text in forms.items():
        for m in re.finditer(write_rule(form, rf"""((?>["']?{name})|["']?\$\{{?\w+\}}?){END}"""), text):
            variable = re.fullmatch(r"""["']?\$\{?(\w+)\}?""", m[m.lastindex])
            if not variable:
                ending(text, *m.span(m.lastindex))
            for word in held.pop(variable[1], ()) if variable else ():
                ending(cmd, *word)
    return out


def joined_or_apart(letter, target):
    return rf"""\s-(?>[a-zA-Z]*?{letter}){target}|\s-[a-zA-Z]*{letter}(?=[\s"'$])\s*{target}"""


@functools.lru_cache(maxsize=16)
def spelled_out(cmd):
    return joined_outputs_split(cmd) + downloads_spelled_out(cmd)


# ponytail: no parse ends the list of spellings, so a line with a push and one of these reads as skipping git's hooks
BYPASS_WORD = re.compile(r'--no-veri|hookspath|git_config|alias\.|claude_config_dir|pi_coding_agent_dir|(?<!\w)(?:home|xdg_config_home|git_dir|git_exec_path)=')
PUSH = re.compile(r'(?<![\w-])(?:git-)?push(?![\w-])')
RUNS_TEXT = re.compile(r'\$\(|`|<\(|>\(')
# an error log is not output going to a file
WRITES_STDOUT = re.compile(r'(?:(?<![<>&\d])|(?<![<>&])&|(?<![^\s;&|()])(?<![<>]&)1)>{1,2}\s*(?!/dev/null|&)[^\s>&]')
DROPS_STDOUT = re.compile(r'''([1&]>{1,2}\s*)(["'])/dev/null\2''')
WRITES_FILE = re.compile(r'(?<!>)>{1,2}\|?\s*(?!\s|/dev/null|&\s*(?:[\d-]|/dev/null))&?\s*[^\s>&|]')
# a quoted target is still a target, so a quote is replaced and not deleted
UNQUOTED = lambda seg: QUOTED.sub(lambda q: '/dev/null' if q.group(0)[1:-1] == '/dev/null' else 'q', seg)
SAYS = re.compile(r'^\s*(?:echo|printf)\b')
MESSAGE = re.compile(r'''\s(?:-[a-zA-Z]*m|--message)(?:\s+|=)(?:"[^"]*"|'[^']*'|\S+)''')
COMMIT = re.compile(r'^\s*git\s+(?:commit|tag)\b')

class Found:
    # the groups are the line before the opener, its quote, its delimiter and the rest of the line
    def __init__(self, text, start, end, *groups):
        self.text, self.groups, self.span = text, groups, (start, end)

    def group(self, n=0):
        return self.groups[n - 1] if n else self.text[self.span[0]:self.span[1]]

    def start(self):
        return self.span[0]

    def end(self):
        return self.span[1]


class HeredocPattern:
    # in place of ^([^\n]*)<<-?\s*(['"]?)(\w+)\2([^\n]*)\n[\s\S]*?\n[ \t]*\3[ \t]*(?=\n|$) with re.M, in linear time
    TAIL = re.compile(r'''<<-?\s*(?:(['"])(\w+)\1|(\w+))''')

    @staticmethod
    @functools.lru_cache(maxsize=8)
    def found(text):
        if '<<' not in text:
            return ()
        starts, closing = [0], {}
        for n, line in enumerate(text.split('\n')):
            starts.append(starts[-1] + len(line) + 1)
            closing.setdefault(line.strip(' \t'), []).append(n)
        lengths = sorted({len(w) for w in closing if w}, reverse=True)

        def match(row):
            start, stop = starts[row], starts[row + 1] - 1
            at = text.rfind('<<', start, stop)
            while at >= 0:
                tail = HeredocPattern.TAIL.match(text, at)
                if tail:
                    word = tail.group(2) or tail.group(3)
                    begin = tail.start(3) if tail.group(3) else tail.start(2)
                    opened = bisect.bisect_right(starts, begin) - 1
                    for size in [len(word)] if tail.group(2) else [n for n in lengths if n <= len(word)]:
                        rows = closing.get(word[:size], ())
                        n = bisect.bisect_left(rows, opened + 2)
                        if n < len(rows):
                            after = tail.end() if tail.group(2) else begin + size
                            return rows[n], Found(text, start, starts[rows[n] + 1] - 1, text[start:at], tail.group(1) or '',
                                                  word[:size], text[after:starts[opened + 1] - 1])
                at = text.rfind('<<', start, at + 1)
            return None
        out, row = [], 0
        while row < len(starts) - 1:
            hit = match(row)
            row = row + 1
            if hit:
                out.append(hit[1])
                row = hit[0] + 1
        return tuple(out)

    def finditer(self, text):
        return iter(self.found(text))

    def sub(self, new, text):
        out, at = [], 0
        for m in self.found(text):
            out += [text[at:m.start()], new(m)]
            at = m.end()
        return ''.join([*out, text[at:]])


HEREDOC = HeredocPattern()
QUOTED = re.compile(r""""[^"]*"|'[^']*'""")
EVENT = r"""\s*(?:\w+=\S*\s+)*(?:(?:\S*/)?python[\d.]*\s+(?:-[BIEsSuOqv]+\s+)*)?(?:\S*/)?event\.py\s"""
RECORDS = re.compile('^' + EVENT)
KEEPS_ITS_INPUT = re.compile(r'^\s*(?:cat|tee)\b|^' + EVENT + r'|^\s*git\s+(?:commit|tag)\b')
HANDS_ON = re.compile(r'(?<![\w./-])(?:(?:ba|z|da|k)?sh|eval|xargs|ssh)(?![\w.-])|\s-c(?=\s|$)')
# No variable may be set in front: GIT_EXTERNAL_DIFF, LESSOPEN and their kind make these programs run another.
ONLY_READS = re.compile(r'^\s*(?:\S*/)?(?:cat|head|tail|less|more|ls|wc|file|stat|diff|cmp|echo|printf|'
                        r'grep|egrep|fgrep|rg|git\s+(?:show|diff|status|blame|ls-files|grep|log))(?=\s|$)')
PIPED_TO_A_RUNNER = re.compile(r'\|\s*(?:\w+\s+)?(?:[^\s|]*/)?(?:(?:ba|z|da|k)?sh|xargs|python[\d.]*|node|ruby|perl)\b')


def only_kept(before, rest):
    line = before + rest
    return bool(KEEPS_ITS_INPUT.search(segments(before)[-1] + rest)) and not re.search(r'\||\$\(|`', line) and not HANDS_ON.search(line)


def run(cmd):
    def said(m):
        return m.group(1) + m.group(4) if only_kept(m.group(1), m.group(4)) else m.group(0)

    fed, out = bool(PIPED_TO_A_RUNNER.search(cmd)), []
    for seg in segments(HEREDOC.sub(said, cmd)):
        writes = WRITES_STDOUT.search(UNQUOTED(seg))
        if not fed and not writes and ONLY_READS.search(seg) and not RUNS_INSIDE.search(seg):
            continue
        text = MESSAGE.sub(' ', seg) if COMMIT.search(seg) else seg
        if not fed and RECORDS.search(seg) and not HANDS_ON.search(QUOTED.sub('', seg)):
            text = QUOTED.sub(lambda q: q.group(0) if re.search(r'\$\(|`', q.group(0)) or not re.search(r'\s', q.group(0)) else ' ', text)
        toks = typed_words(text)
        if toks:
            out.append((' '.join(toks[0]), [w for command in commands(seg) for w in command]))
    return out


# what may stand on a line beside a heredoc that is kept as data: none of these runs text it is given
INERT_PART = re.compile(r'^\s*(?:cd|cat|tee|mkdir|echo|printf|ls|true)(?=\s|$)|^\s*$')
UNMODELLED = re.compile(r"\\|\$'")
OUTPUT_OPTION = re.compile(r'\s--outp[a-z]*(?:=|\s)')


def heredoc_data(cmd):
    bare = HEREDOC.sub(lambda m: m.group(1) + m.group(4), cmd)
    piped = bool(PIPED_TO_A_RUNNER.search(bare))
    inert = not UNMODELLED.search(bare) and not piped and not RUNS_TEXT.search(bare) and all(INERT_PART.search(s) for s in segments(bare))
    # a commit runs git's hooks, so its message is data only on a line that writes no file a hook could be
    message_only = (not piped and not RUNS_TEXT.search(bare) and len(HEREDOC.found(cmd)) == 1
                    and all(INERT_PART.search(s) or COMMIT.search(s) for s in segments(bare))
                    and not any(WRITES_FILE.search(UNQUOTED(s)) or re.match(r'\s*tee\b', s) for s in segments(bare)))
    # an opener inside a string an earlier line opened is no heredoc, so that string's substitutions run
    masks = (quoted(cmd)[0], plain_quoted(cmd)[0])

    def data(m):
        body = m.group(0).split('\n')[1:-1]
        fed = segments(m.group(1))[-1] + m.group(4)
        at = m.start() + len(m.group(1))
        return (m.group(2) and re.match(r'(?:$|[\s<>|;&])', m.group(4)) and not re.search(r'''["'#]|<<|<$''', m.group(1))
                and not any(mask[at] for mask in masks) and not comment_or_open_quote(m.group(1) + m.group(4))
                and not any(line.strip() == m.group(3) for line in body)
                and (inert and re.search(r'^\s*(?:cat|tee)\b', fed) or message_only and COMMIT.search(fed)))
    return data


ANSI_C = re.compile(r"\$'((?:[^'\\]|\\.)*)'?", re.S)
SHORT_CODE = re.compile(r'\\(?:([xu])([\da-fA-F]{1,4})|.)', re.S)
BARE_RUN = re.compile(r'''[^\s;&|<>()'"`$\\#]+''')
PLAIN_WORDS = re.compile(r'''(?:[^\s;&|<>()'"`$\\#]+[ \t]+)+''')
DOUBLE_RUN = re.compile(r'[^"`$\\]+')
PLAIN_PARAMETER = re.compile(r'''\$\{[^{}'"`$\\\n]*\}''')
REDIRECT = re.compile(r'&>>?|<<<|[<>]+[|&]?')
DESCRIPTOR = re.compile(r'\d+|\{\w+\}')
HEREDOC_OPENER = re.compile(r'''<<(?![<>])(-?)[ \t]*((?:\\.|\$'(?:[^'\\]|\\.)*'|'[^']*'|\$?"(?:[^"\\]|\\.)*"|[^\s;&|<>()'"\\`])+)''', re.S)
QUOTED_PIECE = re.compile(r'''\\\n|\\(.)|\$'((?:[^'\\]|\\.)*)'|'([^']*)'|\$?"((?:[^"\\]|\\.)*)"''', re.S)
STDOUT_TO = re.compile(r'&>>?|>[>|&]?')


def ansi_c(text):
    text = SHORT_CODE.sub(lambda m: f'\\{m[1]}{m[2].zfill(2 if m[1] == "x" else 4)}' if m[1] else m[0], text)
    try:
        return text.encode('latin-1', 'backslashreplace').decode('unicode_escape')
    except UnicodeDecodeError:
        return text


def unquoted_word(raw):
    def plain(m):
        if m.group(2) is not None:
            return ansi_c(m.group(2))
        return m.group(1) or m.group(3) or re.sub(r'\\([$`"\\\n])', r'\1', m.group(4) or '')
    return QUOTED_PIECE.sub(plain, raw)


GROUPING = {'{': 1, 'if': 1, 'while': 1, 'until': 1, '}': -1, 'fi': -1, 'done': -1, 'esac': -1, '!': 0, 'then': 0, 'elif': 0, 'else': 0,
            'do': 0, 'time': 0, 'coproc': 0, 'function': 0}
HEADERS = ('for', 'select', 'case')
OPERATOR = re.compile(r';;&?|;&|&&|\|[|&]?|[;&\n]')


class Command(list):
    # body: how many words stand before the end of its last ( ); taken: how many take() took
    writes, body, taken = False, 0, 0


class Opened:
    def __init__(self, opener, runs, function, toks):
        self.opener, self.runs, self.function, self.toks, self.count, self.body = opener, runs, function, toks, len(toks), toks.body


class Closed:
    def __init__(self, opener):
        self.opener = opener


class Level:
    def __init__(self, here, function=False, body=False, case=False):
        self.function, self.body, self.case, self.start, self.ends = function, body, case, here, []
        self.moved = False
        self.begin(here)

    def begin(self, here):
        self.here = self.line = self.pipe = self.base = here
        self.piped, self.failed, self.empty, self.back = False, [], False, None

    def branch(self):
        self.ends.append(self.here)
        self.begin(self.base)
        self.empty = True

    def operator(self, op):
        if self.back and op not in ('&&', '|', '|&'):
            self.here = self.pipe = self.back
            self.back = None
        if op.startswith((';;', ';&')):
            return self.branch()
        if op in ('|', '|&'):
            self.here, self.piped = self.pipe, True
            return None
        here = self.line if op == '&' else self.pipe if self.piped else self.here
        # what stands after || may not have run
        self.pipe = self.here = None if self.failed and here != self.failed[0] else here
        self.piped, self.failed = False, [self.here] if op == '||' else []
        self.line = self.line if op in ('&&', '||') else self.here
        return None

    def end(self):
        ends = {*self.ends, *([] if self.empty else [self.here])}
        return ends.pop() if len(ends) == 1 and (not self.body or ends == {self.start}) else None


class Expanded(str):
    # a heredoc body the shell expands: its quotes are plain text and only its substitutions run
    pass


class Opener:
    def __init__(self, text, start, end, delimiter):
        self.text, self.start, self.end, self.delimiter = text, start, end, delimiter
        self.quote = next((c for c in text[start:end] if c in '\'"\\'), '')

    @property
    def before(self):
        return self.text[self.text.rfind('\n', 0, self.start) + 1:self.start]

    @property
    def rest(self):
        end = self.text.find('\n', self.end)
        return self.text[self.end:end if end >= 0 else len(self.text)]


class Endings:
    def __init__(self, text):
        self.text, self.held = text, {}

    def after(self, at, delimiter, tabs, expanded):
        if (tabs, expanded) not in self.held:
            self.held[tabs, expanded] = self.lines(tabs, expanded)
        found = self.held[tabs, expanded].get(delimiter, ())
        n = bisect.bisect_left(found, (at,))
        return found[n] if n < len(found) else None

    def lines(self, tabs, expanded):
        out, at, continued = {}, 0, False
        for line in self.text.split('\n'):
            if not continued:
                out.setdefault(line.lstrip('\t') if tabs else line, []).append((at, at + len(line)))
            # a line with only a backslash adds nothing to the next, which can still be the delimiter
            continued = expanded and (continued or line != '\\') and (len(line) - len(line.rstrip('\\'))) % 2 == 1
            at += len(line) + 1
        return out


@functools.lru_cache(maxsize=16, typed=True)
def read_shell(text):
    # heredocs holds (opener, body start, body end, end of the closing line); steps the commands and what stands between
    out, heredocs, steps, outer, waiting, endings = [], [], [], [], deque(), Endings(text)
    toks, word, start, to_file, sums = Command(), None, 0, None, False
    in_body = in_double = isinstance(text, Expanded)
    limit, i = len(text), 0

    def add(piece):
        nonlocal word, start
        if word is None:
            word, start = [], i
        word.append(piece)

    def end_word():
        nonlocal word, to_file
        if word is not None:
            said = ''.join(word)
            if to_file is None:
                toks.append(said)
            elif to_file and said != '/dev/null' and not (to_file == '>&' and re.fullmatch(r'\d+-?|-', said)):
                toks.writes = True
            word, to_file = None, None

    def end_command():
        nonlocal toks, to_file
        end_word()
        if toks:
            out.append(toks)
            steps.append(toks)
        toks, to_file = Command(), None

    def enter(opener, summing=False, body=False, runs=True, function=False):
        nonlocal toks, word, to_file, sums, in_body, in_double, waiting
        steps.append(Opened(opener, runs, function, toks))
        outer.append((opener, toks, word, start, to_file, sums, in_body, in_double, waiting, limit))
        toks, word, to_file, sums, in_body, in_double = Command(), None, None, summing, body, body
        waiting = deque() if body else waiting

    def leave():
        nonlocal toks, word, start, to_file, sums, in_body, in_double, waiting, limit
        if not in_body:
            end_command()
        opener, toks, word, start, to_file, sums, in_body, in_double, waiting, limit = outer.pop()
        steps.append(Closed(opener))
        return opener

    while True:
        if i >= limit:
            after_body = None
            while outer and after_body is None:
                opener = leave()
                after_body = opener if isinstance(opener, int) else None
            if after_body is None:
                break
            i = after_body
            continue
        ch, two = text[i], text[i:i + 2]
        if ch == '\\':
            if two != '\\\n':
                add(two if in_double and two[1:] not in ('"', '`', '$', '\\') else two[1:])
            i += 2
        elif ch == '"' and not in_body:
            add('')
            in_double, i = not in_double, i + 1
        elif ch == '`':
            if outer and outer[-1][0] == '`':
                leave()
            else:
                add('$()')
                enter('`')
            i += 1
        elif two == '$(':
            add('$()')
            enter('(', summing=text[i + 2:i + 3] == '(')
            i += 2
        elif in_double:
            run = DOUBLE_RUN.match(text, i, limit)
            add(run.group(0) if run else ch)
            i = run.end() if run else i + 1
        elif two == "$'":
            run = ANSI_C.match(text, i, limit)
            add(ansi_c(run.group(1)))
            i = run.end()
        elif ch == "'":
            end = text.find("'", i + 1, limit)
            end = limit if end < 0 else end
            add(text[i + 1:end])
            i = end + 1
        elif ch in '<>' or two == '&>':
            joined = text[start:i] if word is not None else ''
            if two in ('<(', '>('):
                add('$()')
                enter('(')
                i += 2
                continue
            opener = None if sums or '[' in joined else HEREDOC_OPENER.match(text, i, limit)
            run = opener or REDIRECT.match(text, i, limit)
            described = DESCRIPTOR.fullmatch(joined) if two != '&>' else None
            if described:
                word = None
            end_word()
            if opener:
                waiting.append((Opener(text, start if described else i, run.end(), unquoted_word(opener.group(2))), bool(opener.group(1))))
            else:
                stdout = STDOUT_TO.fullmatch(run.group(0)) and (not described or joined == '1')
                to_file = run.group(0) if stdout else ''
            i = run.end()
        elif ch == '(':
            starts = word is None and (len(toks) == toks.body or toks[-1] in GROUPING or toks[-2:-1] == ['coproc'] or toks[-2:] == ['time', '-p'])
            end_word()
            to_file = None
            enter('(', summing=sums or two == '((', runs=starts, function=toks.body > 0)
            i += 1
        elif ch == ')':
            if outer and outer[-1][0] == '(':
                leave()
                toks.body = len(toks) if word is None else toks.body
            else:
                end_command()
                steps.append(Closed('('))
            i += 1
        elif ch == '\n' and waiting and not sums:
            end_command()
            opener, tabs = waiting.popleft()
            closing = endings.after(i + 1, opener.delimiter, tabs, not opener.quote)
            if closing and closing[0] < limit:
                if limit == len(text):
                    heredocs.append((opener, i + 1, *closing))
                if opener.quote:
                    i = closing[1]
                else:
                    enter(closing[1], body=True)
                    i, limit = i + 1, closing[0]
        elif ch in SEPARATORS:
            end_command()
            steps.append(OPERATOR.match(text, i, limit).group(0))
            i += len(steps[-1])
        elif ch.isspace():
            end_word()
            i += 1
        elif word is None and to_file is None and (run := PLAIN_WORDS.match(text, i, limit)):
            toks += run.group(0).split()
            i = run.end()
        elif ch == '#' and word is None:
            end = text.find('\n', i, limit)
            i = limit if end < 0 else end
        else:
            run = PLAIN_PARAMETER.match(text, i, limit) or BARE_RUN.match(text, i, limit)
            if two != '$"':
                add(run.group(0) if run else ch)
            i = run.end() if run else i + 1
    if not in_body:
        end_command()
    return out, heredocs, steps


def commands(text):
    return read_shell(text)[0]


LONGEST_PATH = 4096
# ends a folder that was shortened: a group that comes back to its own folder that way has moved all the same
SHORTENED = '/.'


def too_long(folder):
    # '' is where a relative `cd` from a folder too long to open leads
    return folder is not None and (not folder or len(folder) >= LONGEST_PATH)


def step(here, to):
    if too_long(here) and not os.path.isabs(to):
        return ''
    path = os.path.join(here, to)
    if not too_long(path):
        return path
    names = []
    for name in path.split('/'):
        if name == '..' and names[-1:] != ['..'] and not os.path.islink('/' + '/'.join(names)):
            del names[-1:]
        elif name not in ('', '.'):
            names.append(name)
        if len(names) > 200:
            return path
    short = '/' + '/'.join(names) + SHORTENED
    # half the limit, so the next time waits for as much text again
    return short if len(short) < LONGEST_PATH / 2 else path


def moved_to(here, args, step=step):
    to = os.path.expanduser(next((a for a in args if not re.fullmatch(r'-[LPe@]+|--', a)), '~'))
    return None if here is None and not os.path.isabs(to) else step(here or '', to)


UNTOLD = re.compile(r'[$`*?\[{]')
# \0 stands between words and \x02 after each step; an exit that a pipe or & ends leaves the shell running
GIVES_UP = re.compile(r'(?s)\|\|\x02(?:exit(?:\0\d+)?(?=\x02(?!\||&\x02).)|\{(?:\0|\x02\n\x02)(?:(?:echo|printf)\0[^\x02{]*\x02[;\n]\x02)*exit(?:\0\d+)?(?=\x02[;\n]\x02\}\x02(?!\||&\x02).))')


@functools.lru_cache(maxsize=None)
def enterable(folder):
    # the /. asks for the right to enter it, not only to see it
    return os.path.isdir(folder + '/.')


@functools.lru_cache(maxsize=None)
def enters(path):
    # `..` is read two ways: a shell takes it off the text once what stands before it is there, the system follows links
    left = [m.start() for m in re.finditer(r'/\.\.(?=/|$)', path)]
    return (not left or enterable(path)) and all(enterable(os.path.normpath(path[:end])) for end in [*left, None])


def take(toks, count, levels, header):
    while toks.taken < count and (toks.taken < header or toks[toks.taken] in GROUPING):
        at, level = toks.taken, levels[-1]
        word = toks[at]
        change = GROUPING.get(word, word in HEADERS)
        if change > 0:
            body = at > 0 and word == '{' and (at == header or toks[at - 2:at - 1] == ['function'])
            level.empty = False
            levels.append(Level(level.here, level.function or body, body, word == 'case'))
        elif change < 0 and len(levels) > 1:
            around, ended = levels[-2], levels.pop().end()
            around.here, around.moved = ended, around.moved or ended != around.here or (ended or '').endswith(SHORTENED)
        elif word == 'then':
            level.begin(level.here)
        elif word in ('elif', 'else'):
            level.branch()
            level.empty = False
        elif word == 'coproc':
            level.piped = True
        named = word == 'function' or word == 'coproc' and toks[at + 2:at + 3] == ['{'] or toks[at:at + 2] == ['time', '-p']
        toks.taken += 2 if named else 1


@functools.lru_cache(maxsize=8)
def placed(text, cwd='.', stays=False):
    # None: the text can't tell the folder, or with `stays` the command doesn't run; '': the folder is too long to open
    out, bodies, inside, last = [], [], [(None, True, [Level(cwd)])], None
    steps = [*read_shell(text)[2], ';']
    # a line break after && or || ends nothing
    steps = [s for was, s in zip(['', *steps], steps) if s != '\n' or not isinstance(was, str)] if stays else steps
    for step in steps:
        if isinstance(step, Command):
            step.taken = 0
    for at, step in enumerate(steps):
        opener, runs, levels = inside[-1]
        if isinstance(step, str):
            levels[-1].operator(step)
        elif isinstance(step, Opened):
            take(step.toks, step.count, levels, step.body)
            inside.append((step.opener, step.runs, [Level(levels[-1].here, levels[-1].function or step.function)]))
        elif isinstance(step, Closed):
            # the ) after a pattern of a case closes nothing
            if step.opener == opener and not (opener == '(' and levels[-1].case):
                inside.pop()
            elif step.opener != '(' and step.opener in (o for o, _, _ in inside):
                while inside.pop()[0] != step.opener:
                    pass
        else:
            take(step, len(step), levels, step.body)
            rest, level = step[step.taken:], levels[-1]
            level.empty = level.empty and not rest
            if rest and rest[0] in HEADERS:
                levels.append(Level(level.here, level.function, case=rest[0] == 'case'))
            elif rest and runs:
                out.append([level.here, rest, bool(opener or step.taken or len(levels) > 1 or level.moved)])
                bodies += [out[-1]] if level.function else []
                said = unwrapped(rest)
                to = moved_to(level.here, said[1:]) if said[:1] in (['cd'], ['pushd']) else None
                if at == last:
                    level.here = None
                elif stays and to and not UNTOLD.search(' '.join(said)) and not enters(moved_to(level.here and os.path.normpath(level.here), said[1:], os.path.join)):
                    after = [] if '!' in step[:step.taken] else steps[at + 1:at + 12]
                    if after[:1] == ['&&']:
                        level.here, level.back = None, level.here
                    quits = GIVES_UP.match(''.join((s if isinstance(s, str) else '\0'.join(s).replace('\x02', '{') if isinstance(s, Command) else '{') + '\x02' for s in after))
                    last = at + 1 + quits[0].count('\x02') if quits else last
                elif said[:1] in (['cd'], ['pushd'], ['popd']):
                    # a function runs where it is called, which a later cd may move
                    for entry in [] if level.function else bodies:
                        entry[0] = None
                    bodies = bodies if level.function else []
                    level.here = to
    return out


def placed_within(text, cwd, stays=False, depth=0):
    out = [(folder, toks) for folder, toks, _ in placed(text, cwd, stays)]
    if depth == RUN_TEXT_DEPTH:
        return out
    inner = [(folder, t) for folder, toks in out for t in texts_to_run(toks)]
    bodies = split_heredocs(text, carried)[1] if '<<' in text else []
    # the text doesn't say which command reads a heredoc: the last one's folder stands for it
    inner += [(out[-1][0] if out else cwd, b) for b in bodies if '<<' in b or not isinstance(b, Expanded)]
    return out + [found for folder, t in inner for found in placed_within(t, folder, stays, depth + 1)]


@functools.lru_cache(maxsize=8)
def placed_if_cd_fails(text, cwd):
    stayed = placed_within(text, cwd, True)
    return stayed if any(there and there != here for (there, _), (here, _) in zip(stayed, placed_within(text, cwd))) else []


TO_GIT = re.compile(r'^git\s+(?:commit|tag|add)\b')


def runs_no_text(line):
    found = commands(line)
    said = [' '.join(c) for c in found if not all(re.match(r'\w+=', w) for w in c)]
    commits = [s for s in said if TO_GIT.search(s)]
    writes = any(c.writes for c in found) or any(re.match(r'\s*tee\b', s) for s in said)
    return all(ONLY_READS.search(s) or INERT_PART.search(s) for s in said if s not in commits) and not (commits and writes)


def split_heredocs(cmd, data=None):
    found, spans = read_shell(cmd)[1], []
    for opener, start, end, closed in found:
        spans += [(opener.start, opener.end), (start, closed)]
    line, at = [], 0
    for start, end in sorted(spans):
        line.append(cmd[at:start])
        at = end
    line = ''.join([*line, cmd[at:]])
    inert = data is None and bool(found) and runs_no_text(line)
    bodies = []
    for opener, start, end, closed in found:
        body = cmd[start:end]
        bodies += [] if opener.quote else [Expanded(body)]
        bodies += [] if (data(opener) if data else inert) else [body]
    return line, bodies


DOWNLOAD_PROGRAM = re.compile(r'(?:\S*/)?(curl|wget)')
BEFORE_PROGRAM = re.compile(r'(?s)\w+=.*|-.*|\d+[smhd]?|\{\}|[{!]|if|then|elif|else|while|until|do|(?:\S*/)?(?:sudo|doas|xargs|builtin|coproc|stdbuf|'
                            r'ionice|' + '|'.join(WRAPPERS) + ')')
VALUED = {'curl': 'AbCdeEFHKmPQrtTuUwxXyYz', 'wget': 'ABDeiIlPQRtTUwX'}
OUTPUT_LETTERS = {'curl': 'oDc', 'wget': 'oOa'}
OUTPUT = {p: re.compile(rf'(?s)-[^-{VALUED[p]}{o}]*[{o}](.*)') for p, o in OUTPUT_LETTERS.items()}
TAKES_NEXT = {p: re.compile(rf'-[^-{VALUED[p]}{o}]*[{VALUED[p]}]') for p, o in OUTPUT_LETTERS.items()}
LONG_OUTPUT = re.compile(r'(?s)--(?:outp(?!ut-dir)[a-z-]*|dump-header|cookie-jar|append-output)(?:=(.*))?')
RUN_TEXT_DEPTH = 3
RUNS_WITH_C = re.compile(rf'(?:\S*/)?(?:{SHELL.pattern}|su)')


def program_at(toks):
    at = 0
    while at < len(toks) and BEFORE_PROGRAM.fullmatch(toks[at]):
        at += 2 if toks[at] in ('-u', '-g', '-I') else 1
    return at


def mentions(toks, end):
    lead = ' '.join(toks[program_at(toks):end])
    return bool(ONLY_READS.search(lead) or COMMIT.search(lead))


def texts_to_run(toks):
    at = program_at(toks)
    if toks[at:at + 1] == ['eval']:
        return [' '.join(toks[at + 1:])]
    if toks[at:at + 1] == ['trap']:
        return toks[at + 1:at + 2]
    out, shell, runs = [], False, False
    first = next((n for n, tok in enumerate(toks) if RUNS_WITH_C.fullmatch(tok)), None)
    if first is None or mentions(toks, first):
        return out
    for tok in toks[first:]:
        if runs and not tok.startswith('-'):
            out.append(tok)
            shell, runs = False, False
        elif RUNS_WITH_C.fullmatch(tok):
            shell = True
        elif shell and re.fullmatch(r'-[a-zA-Z]*c[a-zA-Z]*', tok):
            runs = True
    return out


# a heredoc whose text becomes part of a quoted argument: tool --body "$(cat <<'EOF'
IN_AN_ARGUMENT = re.compile(r'"\$\(\s*cat\s*$')


def carried(opener):
    if opener.text.rfind('<<', opener.text.rfind('\n', 0, opener.start) + 1, opener.start) >= 0:
        return False
    before, rest = opener.before, opener.rest
    argument = IN_AN_ARGUMENT.search(before) and '|' not in before + rest and not HANDS_ON.search(before + rest)
    return bool(argument) or only_kept(before, rest)


# only these end a word in bash and zsh: any other white space is part of it
BLANKS = ' \t\n'
SHELL_OPENER = re.compile(r"""<<(?![<>])(-?)(?:[ \t]|\\\n)*((?:\$\([^()\n'"]*\)|`[^`\n'"]*`|""" + HEREDOC_OPENER.pattern.partition('((?:')[2].replace(r'[^\s', r'[^ \t\n'), re.S)
CODE_RUN = re.compile(r"""[^\s;&|<>()'"`$\\#}\]]+""")
STRING_RUN = re.compile(r"""[^'"`$\\}<]+""")
PARENS = re.compile(r"""'[^']*+'?|"[^"]*+"?|[()]""")
BACKQUOTE = re.compile(r'(?<!\\)`')
NO_QUOTES = str.maketrans('\'"', '  ')
MAY_MISLEAD = re.compile(r"""['"#]|<<""")
STAGE_QUOTES = re.compile(r"""(\\(?:.|\Z))|'[^']*+(')?|"[^"]*+(")?""", re.S)


class Frame:
    # the kind is what opened it: 'a(' is an array, '((' and '$[' a sum, '' the whole text
    def __init__(self, kind, pending):
        self.kind, self.pending = kind, pending
        self.word = None


class ShellReading:
    # why the text is written out and the readers above are not corrected one by one: docs/decisions.md, issue #374
    def __init__(self, text, sums, closes):
        self.text, self.sums, self.closes = text, sums, closes
        self.out, self.marks, self.heredocs, self.misled = [], [], [], False
        self.stack, self.strings, self.ticks, self.inner = [Frame('', deque())], 0, 0, 0
        self.endings, self.i = Endings(text), 0
        while self.i < len(text):
            self.step()

    def result(self):
        ends, size = [], 0
        for piece in self.out:
            ends.append(size)
            size += len(piece)
        return ''.join(self.out), [(at, ends[n]) for at, n in self.marks]

    def push(self, kind, pending=None):
        self.stack.append(Frame(kind, deque() if pending is None else pending))
        self.count(kind, 1)

    def pop(self):
        self.count(self.stack.pop().kind, -1)

    def count(self, kind, by):
        self.strings += by * (kind == '"')
        self.ticks += by * (kind == '`')
        self.inner += by * (kind == '$(')

    def put(self, said, taken):
        self.out.append(said)
        self.i += taken

    def character(self, quote, taken):
        # the quote is only a character here, written so that every reader above takes it for one
        if not self.strings:
            said = f"'{quote}'" if quote == '"' else f'"{quote}"'
        elif self.strings == 1:
            said = quote if quote == "'" else '"\'"\'"'
        else:
            said = ' '
        self.put(said, taken)

    def step(self):
        text, i, top = self.text, self.i, self.stack[-1]
        ch, two, kind = text[i], text[i:i + 2], top.kind
        in_string = kind == '"' or kind == '${' and self.strings > 0
        code = kind in ('', '(', '$(', '`', 'a(')
        if two == '\\\n':
            return self.put('', 2)
        if code and top.word is None and ch not in ' \t\n;&|<>()#':
            top.word = i
        if ch == '\\':
            if two[1:] == '"' or two[1:] == "'" and not in_string:
                return self.character(two[1], 2)
            if two[1:] == "'":
                self.put('\\', 1)
                return self.character("'", 1)
            return self.put(two, 2)
        if ch == '`':
            if not self.ticks:
                self.push('`')
                return self.put(ch, 1)
            while self.stack[-1].kind != '`':
                self.pop()
            self.pop()
            return self.put(ch, 1)
        if ch == '"' and kind in ('((', '$[') or ch == "'" and (in_string or kind in ('((', '$[')):
            return self.character(ch, 1) if in_string else self.put(' ', 1)
        if ch == '"':
            self.pop() if kind == '"' else self.push('"')
            return self.put(ch, 1)
        if ch == "'":
            return self.single()
        if ch == '$':
            return self.dollar(two, kind, in_string)
        if two == '<<' and not code:
            return self.put('  ', 2)
        if kind == '"':
            run = STRING_RUN.match(text, i)
            return self.put(run[0], len(run[0])) if run else self.put(ch, 1)
        if ch == {'${': '}', '$[': ']', '((': ')'}.get(kind):
            self.pop()
            return self.put(ch, 1)
        if kind == '((' and ch == '(':
            self.push('((')
            return self.put(ch, 1)
        if ch == '#' and not code and text[i - 1] in ' \t\n;&|(':
            self.misled = True
            return self.put('_', 1)
        if ch in SEPARATORS and kind != '${':
            return self.separator(ch, top, code)
        return self.code(ch, two, top) if code else self.put(ch, 1)

    def single(self):
        text, i = self.text, self.i
        end = text.find("'", i + 1)
        end = len(text) if end < 0 else end
        # backquotes end at the next one, whatever stands around it
        tick = BACKQUOTE.search(text, i + 1, end) if self.ticks else None
        said = text[i + 1:tick.start() if tick else end].replace('<<', '  ')
        if tick:
            return self.put(' ' + said.translate(NO_QUOTES), tick.start() - i)
        return self.put("'" + (said.replace('"', ' ') if self.strings else said) + "'", end + 1 - i)

    def dollar(self, two, kind, in_string):
        text, i = self.text, self.i
        if two == '$(' and self.sums and text[i + 2:i + 3] == '(':
            self.push('((')
            self.push('((')
            return self.put('$((', 3)
        if two in ('$(', '${', '$['):
            self.push(two)
            return self.put(two, 2)
        if two == "$'" and not in_string:
            run = ANSI_C.match(text, i)
            said = ansi_c(run[1]).replace('<<', '  ')
            said = said.translate(NO_QUOTES) if self.strings else said.replace("'", "'\"'\"'")
            return self.put(f"'{said}'", len(run[0]))
        return self.put('$', 1)

    def separator(self, ch, top, code):
        top.word = None
        self.marks.append((self.i, len(self.out)))
        self.put(ch, 1)
        if ch == '\n' and code:
            self.bodies(top.pending)

    def code(self, ch, two, top):
        text, i = self.text, self.i
        if ch == '#' and top.word is None:
            end = text.find('\n', i)
            end = len(text) if end < 0 else end
            tick = BACKQUOTE.search(text, i, end) if self.ticks else None
            return self.put('', (tick.start() if tick else end) - i)
        if ch in ' \t':
            top.word = None
            return self.put(ch, 1)
        if ch.isspace():
            # the older readings end a word here, and take a # behind it for a comment
            self.misled = self.misled or text[i + 1:i + 2] == '#'
            return self.put('_', 1)
        if two in ('<(', '>('):
            self.push('$(')
            return self.put(two, 2)
        if two == '<<':
            return self.opener(top)
        if ch in '<>':
            top.word = None
            return self.put(ch, 1)
        if ch == '(':
            if top.word is not None and text[i - 1] == '=':
                self.push('a(')
                return self.put(ch, 1)
            top.word = None
            if self.sums and two == '((':
                self.push('((')
                self.push('((')
                return self.put(two, 2)
            self.push('(', top.pending)
            return self.put(ch, 1)
        if ch == ')':
            top.word = None
            if top.kind in ('(', '$(', 'a('):
                self.pop()
            return self.put(ch, 1)
        run = CODE_RUN.match(text, i)
        top.word = i if top.word is None else top.word
        return self.put(run[0], len(run[0])) if run else self.put(ch, 1)

    def opener(self, top):
        text, i = self.text, self.i
        top.word = None
        found = SHELL_OPENER.match(text, i)
        if not found:
            return self.put('  ', 2)
        opener = Opener(text, i, found.end(), unquoted_word(found[2]))
        top.pending.append((len(self.out), opener, bool(found[1])))
        return self.put('  ', found.end() - i)

    def bodies(self, pending):
        # the opener of a heredoc no shell reads stays blank
        while pending:
            slot, opener, tabs = pending.popleft()
            closing = self.endings.after(self.i, opener.delimiter, tabs, not opener.quote)
            if not closing or self.cut_short(self.i, closing[0]):
                continue
            body, start = self.text[self.i:closing[0]], self.i
            name = opener.delimiter
            if not re.fullmatch(r'\w+', name, re.A):
                lines = {line.strip(' \t') for line in body.split('\n')}
                name = next(f'E{n}' for n in range(len(lines) + 1) if f'E{n}' not in lines)
            self.out[slot] = '<<' + (f"'{name}'" if opener.quote else name)
            self.heredocs.append((opener, start, *closing))
            # the older readings see no heredoc without a line in it
            said = body.translate(NO_QUOTES)
            self.put((said or '\n') + name, closing[1] - start)

    def cut_short(self, start, end):
        if self.ticks and BACKQUOTE.search(self.text, start, end):
            return True
        depth = 0
        for m in PARENS.finditer(self.text, start, end) if self.closes and self.inner else ():
            depth += (m[0] == '(') - (m[0] == ')')
            if depth < 0:
                return True
        return False


def _old_heredocs(text):
    found = {(m.start() + m.group(0).index('\n') + 1, m.end()) for m in HEREDOC.found(text)}
    return found.union(_inert_heredocs(text)[1], ((start, closed) for _, start, _, closed in read_shell(text)[1]))


def _splits_stages(text):
    mask = _masked(text, STAGE_QUOTES)[0]
    return {m.start() for m in SEPARATOR.finditer(text) if not mask[m.start()]}


@functools.lru_cache(maxsize=16)
def as_shells_read(cmd, stages=False, depth=0):
    if not MAY_MISLEAD.search(cmd):
        return []
    out, inner, seen = [], [], _splits_stages if stages else lambda text: set(_splits(text))
    old, older = seen(cmd), _old_heredocs(cmd)
    # `((` opens a sum or two groups, and bash and zsh differ on what ends a heredoc in $( )
    for sums in (True, False) if '((' in cmd else (True,):
        for closes in (False, True) if '<<' in cmd and re.search(r'[$<>]\(', cmd) else (False,):
            reading = ShellReading(cmd, sums, closes)
            said, marks = reading.result()
            now, heredocs = seen(said), {(start, closed) for _, start, _, closed in reading.heredocs}
            if said != cmd and (reading.misled or older - heredocs or any(at not in old and to in now for at, to in marks)):
                out.append(said)
            inner += [t for toks in commands(said) for t in texts_to_run(toks)]
            inner += [cmd[start:end] for opener, start, end, _ in reading.heredocs if opener.rest.endswith('\\') or not carried(opener)]
    if depth < RUN_TEXT_DEPTH:
        out += [said for t in dict.fromkeys(inner) if t != cmd for said in as_shells_read(t, stages, depth + 1)]
    return [*dict.fromkeys(out)]


def commands_within(text, depth=0):
    if depth > RUN_TEXT_DEPTH:
        return []
    out, bodies = commands(text), split_heredocs(text, carried)[1] if '<<' in text else []
    # the substitutions of an expanded body are among the commands already, but not a heredoc inside one
    inner = [t for toks in out for t in texts_to_run(toks)] + [b for b in bodies if '<<' in b or not isinstance(b, Expanded)]
    return out + [toks for t in inner for toks in commands_within(t, depth + 1)]


@functools.lru_cache(maxsize=8)
def calls(cmd):
    fed, out = bool(PIPED_TO_A_RUNNER.search(cmd)), []
    for toks in commands_within(cmd):
        text = ' '.join(toks)
        if not fed and not toks.writes and ONLY_READS.search(text) and not RUNS_INSIDE.search(text.replace('$()', '')):
            continue
        if COMMIT.search(text):
            text = ' '.join(t for before, t in zip(['', *toks], toks) if not re.fullmatch(r'-[a-zA-Z]*m|--message', before) and not t.startswith('--message='))
        elif not fed and RECORDS.search(text):
            text = ' '.join(t for t in toks if not re.search(r'\s', t))
        out.append((text, toks))
    return out


def files_downloaded(text, depth=0):
    out, (line, bodies) = [], split_heredocs(text)
    inner = [b for b in bodies if not isinstance(b, Expanded)]
    for toks in [c for part in (line, *(b for b in bodies if isinstance(b, Expanded))) for c in commands(part)]:
        inner += texts_to_run(toks)
        at = next((n for n in range(program_at(toks), len(toks)) if DOWNLOAD_PROGRAM.fullmatch(toks[n])), None)
        if at is None or mentions(toks, at):
            continue
        program, args = DOWNLOAD_PROGRAM.fullmatch(toks[at]).group(1), iter(toks[at + 1:])
        for arg in args:
            if not arg.startswith('-'):
                continue
            found = LONG_OUTPUT.fullmatch(arg) or OUTPUT[program].fullmatch(arg)
            if found:
                out.append((program, found.group(1) or next(args, '')))
            elif TAKES_NEXT[program].fullmatch(arg):
                next(args, '')
    if depth < RUN_TEXT_DEPTH:
        out += [f for t in inner for f in files_downloaded(t, depth + 1)]
    return out


@functools.lru_cache(maxsize=8)
def downloads_spelled_out(cmd):
    bare = re.sub(r"""\\\n|["'\\]|\$(?=["'])""", '', cmd)
    if not re.search('curl|wget', bare) and "$'" not in cmd:
        return ''
    return ''.join(f'\n{program} -o {name}' for program, name in dict.fromkeys(files_downloaded(cmd)) if name and not re.search(r'[\s;&|<>]', name))


@functools.lru_cache(maxsize=8)
def write_texts(cmd):
    data, downloads = heredoc_data(cmd), downloads_spelled_out(cmd)
    piped = bool(PIPED_TO_A_RUNNER.search(HEREDOC.sub(lambda m: m.group(1) + m.group(4), cmd)))
    shell, bodies, at = [], [], 0
    for m in HEREDOC.finditer(cmd):
        shell += [cmd[at:m.start()], m.group(1) + m.group(4)]
        if not data(m):
            bodies.append(m.group(0).split('\n', 1)[1])
        at = m.end()
    shell.append(cmd[at:])
    line = ''.join(shell)
    if UNMODELLED.search(line) or comment_or_open_quote(line):
        cmd = joined_outputs_split(cmd)
        return Split(cmd + '\n' + '\n'.join(' '.join(w) for w in typed_words(cmd)) + downloads)
    out = []
    for seg, into_pipe in zip(segments(line), feeds_a_pipe(line)):
        if piped or into_pipe or WRITES_FILE.search(UNQUOTED(seg)) or OUTPUT_OPTION.search(seg) or not ONLY_READS.search(seg) \
                or RUNS_INSIDE.search(seg) or RUNS_TEXT.search(seg):
            seg = joined_outputs_split(seg)
            out.extend([seg, *(' '.join(w) for w in typed_words(seg))])
    return Split('\n'.join(out + [joined_outputs_split(b) for b in bodies]) + downloads)


@functools.lru_cache(maxsize=8)
def spoken(cmd):
    # a line that pipes, substitutes or writes a file may run the text on it, so it is read whole
    bare = re.sub(r'''"[^"]*"|'[^']*\'''', '', DROPS_STDOUT.sub(r'\1/dev/null', cmd))
    if RUNS_TEXT.search(cmd) or WRITES_STDOUT.search(bare) or re.search(r'(?<!\|)\|(?!\|)', bare):
        return cmd
    kept = []
    for s in segments(live(cmd)):
        if SAYS.search(s):
            continue
        kept.append(MESSAGE.sub(' ', s) if COMMIT.search(s) else s)
    return ' ; '.join(kept)


def push_bypass(cmd):
    flat = re.sub(r'''['"\\]''', '', spoken(cmd)).lower()
    return bool(PUSH.search(flat) and BYPASS_WORD.search(flat))


PIPED = re.compile(r'(?<![^;&|\n])([^;&|\n]*)\|(?!\|)')
CHECK_BY_HAND = re.compile(r'(?<![\w-])prepush\.py\s+(?=run(?![\w-]))')
GIT_WORD, PUSH_WORD = re.compile(r'(?<![\w-])git\s'), re.compile(r'(?<![\w-])push(?![\w-])')


def piped_push(cmd):
    # the shell reports the last program's status, so a refusal behind a pipe does not show
    bare = re.sub(r'\|&', '|', re.sub(r'(?:(?<!\d)\d+)?>&\d*', ' ', QUOTED.sub('', spoken(cmd))))
    # a line break after either program's name does not part it from its words here
    bare = re.sub(r'(?<![\w-])git\n', '\ngit ', CHECK_BY_HAND.sub('\nprepush.py ', bare))
    for part in PIPED.findall(bare) if 'pipefail' not in cmd else ():
        git = GIT_WORD.search(part)
        if CHECK_BY_HAND.search(part) or git and PUSH_WORD.search(part, git.end()):
            return True
    return False
