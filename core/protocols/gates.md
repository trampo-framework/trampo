# Gates

How an action that waits for a person gets its yes, what the assistant may never change, and what each check does and
does not stop. The code is `scripts/hooks.py` (the gate hook), `scripts/approval.py` (how a yes is read) and
`scripts/prepush.py` (the boundary on git).

## What is gated

- **The team's gated commands.** `gated_commands:` in `workspace.yaml` maps a plain name to a pattern over the words
  of a shell command (`send to a client: slot\.py \S+ ask notify`). A matching command waits for a yes. `run.py` sends its
  own message on a merge or a stall without such a command, so it looks at the patterns itself: while one matches the
  call to `ask notify`, it sends nothing and prints that. No yes and no grant opens this, since nobody sees the call. The
  question that `run.py publish` puts through `ask ask` is not compared with the patterns.
- **A command that types into another window** (new). The runtime records a line that a program types into another session's window
  like one a person typed, so it can pass for that person's yes. Setup therefore gives every new workspace the gated command
  `type into another window`. It is a check against a confused assistant and holds the plain forms: `tmux` with `send-keys`, `send`,
  `paste-buffer` or `pasteb`, `screen` with `-X stuff` or `-X paste`, and `osascript` with `keystroke` or `key code` on its own command,
  with a path, a plain `env` or `sudo` or a variable in front. Listing and reading windows, a commit message and a search that name
  these commands pass; an `osascript` notification whose text says "keystroke" before another word is refused. A team whose terminal manager can type
  into a window adds that command's own words to this entry, as one more alternative. After an approver's yes the command opens only when it names the session's
  subject, like every gated command, so a team whose sessions drive their own panes with `tmux` takes the entry out or narrows it, on an
  approver's yes. What can pass, by kind, and there is more than is named here:
  - the same command behind another program or with options before it, inside a function, a loop or a condition, or handed over through
    a pipe or a heredoc; other words of the same tools that type; a script, another language, `ssh`.
  - A command that the person starts with `!` hasn't been tried.
  - Afterwards nothing can tell the line from a typed one, so the gate has no backstop in the record, and its entry under `backstops:`
    says so. The health check takes that entry as an answer and gives no warning.
  - A workspace made before this has the gate only once a person adds both entries. Each is one line, as it stands here:

    gated_commands:
      type into another window: ^((env|sudo)\s+)?(\w+=\S*\s+)*([\w.~/-]*/)?(tmux(\s+-[LSf]\s*\S+)*\s+(send-keys|send|paste-buffer|pasteb)(?!\S)|screen\s(.*\s)?-X\s+(stuff|paste)(?!\S)|osascript\s[\s\S]*\b(keystroke\s+\S|key code\s+\d))
    backstops:
      type into another window: none in the record itself, where such a line looks like one a person typed
- **Control files.** `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md` and `.claude/CLAUDE.md` at the top of the workspace, `workspace.yaml`, `constitution.md`, `memory/shared/grants.md`,
  `memory/shared/approval-gates.md`, `.claude/settings.json`, `.claude/settings.local.json`, `.mcp.json`, `.claude/launch.json`, and everything under
  `slots/`, `agents/`, `findings/`, `.claude/hooks/`, `.claude/agents/`, `.claude/commands/`, `.claude/workflows/`, `.claude/rules/`,
  `.claude/output-styles/`, `.claude/skills/` and `.agents/skills/`. They decide what the assistant may do, what it is told, or
  what the runtime starts. `modes/` is not on the list: a team edits directly what it adds to the working instructions. The list is
  `CONTROL_FILES` and the folders beside it in `scripts/approval.py`; every check reads it there.
- **The four instruction files, `AGENTS.md` to `.claude/CLAUDE.md`, count at the workspace's top only.** One in a code repository, a worker's checkout or a
  subfolder is an ordinary file; one at the top of another checkout of the workspace's repository, a git worktree, counts.
  So the gate hook judges each command of a line in the folder it runs in, and lets it through when the text can't tell
  where its path leads. "Known ways past" below lists what that misses.
  For a link the hook asks for the file the commit will change: the one it leads to when the command writes through it
  (`>`, `tee`, `cp`), the link's own name when the command puts another file in its place (`ln -sf`, `mv`, `sed -i`,
  or `rm` first), and both when the text can't tell (a script's write call, `cp -a`). A link to a file no yes names is
  asked about by its own name. A link of any other name that leads to a control file, or into a control folder, counts when the command
  writes through it, so `notes/x.md` that leads to `AGENTS.md` waits for a yes naming `AGENTS.md`. The hook looks before the command runs: a link that the same
  command makes isn't followed, and neither is one written by a script or another language. The pre-push check still refuses the commit.
- **`.claude/settings.local.json`, `.mcp.json`, `.claude/launch.json` and the folders `.claude/commands/`, `.claude/workflows/`,
  `.claude/rules/` and `.claude/output-styles/` count at the workspace's top only, too, but the shell asks everywhere.** A code
  repository's own ones are free by the file tool and by `git add`, `commit`, `checkout` and `restore`. A shell write that names
  one waits, whichever folder it is in: the hook reads the command's text, and each reading that let some through was passed.
  A refusal for one such file says to use the file tool for a code repository's own; a command that names two is told to
  change one at a time. A yes names the workspace's file, but the shell check can't tell the two apart, so on git it lets the
  shell write a code repository's own one too.
- **Not on the list, though the runtime reads them:** `.claude/agent-memory/`, `.claude/loop.md`, `.claude/scheduled_tasks.json`,
  instruction files in a subfolder, a file that a listed one imports, and a script that a listed one starts. They change with
  no yes, so a reviewer reads them.
- **Removing a control file or moving it away waits for the same yes as writing it.** The gate hook reads the paths of
  `rm`, `rmdir`, `unlink`, `git rm` and `git mv`, and what `mv` moves, in the folder each command runs in. It asks when a
  path is a control file, a folder that holds one (`rm -r slots`, `rm -r memory`, `cd slots && git rm -r .`), or a pattern
  that matches one of these now (`rm *.md`). A control folder that is a link to a place outside the workspace counts too. A path that isn't there asks nothing. When several would go, each needs a command and a yes of its own, and a person takes a whole control folder such as `slots/` away,
  so renaming a skill takes a copy and then a removal. Files of the same names in a code repository or outside the
  workspace pass. "Known ways past" below lists what this misses.
- **A git command that takes a control file off the disk, where it may be in no branch afterwards, waits for the same yes.**
  The gate hook asks git what would go, and asks for a yes only when a control file is among it:
  - `git clean -f`: an untracked one, and with `-x` or `-X` an ignored one;
  - `git checkout` and `git switch` with `-f`, `--force` or `--discard-changes`: a new one that is staged and in no commit;
  - `git reset --hard` and `--merge`: such a new one, and one the commit you reset to lacks;
  - `git restore --source=<commit> <path>` and `git restore -SW <path>`: a tracked or staged one that commit lacks;
  - `git stash`, with or without `push`: a new one that is staged, with `-u` an untracked one, with `-a` an ignored one.

  Everything else passes, such as `git switch old`, `git checkout -- src/a.py`, `git reset --soft`, `git clean -n`, and any of
  these in a code repository. The question is a dry run of `git clean` or a comparison of the index with a commit. It changes no
  content, runs no program a repository names, and has 2 seconds for all the git commands of a line. In a partial clone, git
  before 2.45 may still run the repository's own fetch for a missing object. When git would take several control files
  together, the refusal names them and a person runs the command.
- **Outside the workspace, when the team turns it on.** With `outside: ask-first`, a file tool's write outside the
  workspace, the temp folder and the working areas a person declared (`areas` in the machine's config folder) waits
  for a yes. Off by default; setup turns it on when the team's changes pass no review before they take effect.

Settings, approvers, gates and grants are read from the team's shared copy (origin's branch on git). An edit in one
working copy, such as adding oneself as an approver, counts for nothing until it has been approved and shared. That holds
for the `branch:` and `storage:` lines too, committed or not, and for any branch that is checked out.

- **Which branch is the team branch** (new). The name is kept on this machine, one for each clone, in `branches/` in the
  machine's config folder. It is taken the first time from what the clone holds of origin: origin's main branch, or the
  branch that one's `workspace.yaml` names when that branch says the same. With no such word it is the one branch
  of origin that names itself, unless the clone's settings fetch only a part of origin. A sync asks origin itself while no answer
  of it is kept. So do an unattended agent's tick that doesn't know the branch and `prepush.py branch <workspace>`. The checkout's
  own line counts only where there is no other: git reads no repository here, the clone names no origin and holds no branch of one,
  origin itself said that it has no branch, or the clone holds origin's main branch, known as that, and no branch it holds has a workspace, or that main branch says `storage: files`. When
  the name cannot be told, or this clone has no copy of that branch, no approver counts, a push and a merge are refused and the text
  names the command. An unattended agent tells a person once.
- **A session that began on origin's rules stays on them** (new). The session start and each gate call keep, beside the session's own file in
  `sittings/` in the machine's config folder, that this workspace's rules came from origin and from which branch. When the checkout's own
  line would count later in that session, because git's records of origin or `.git` itself are gone, the name can't be told instead: no
  approver counts and a push is refused. The text says how a person gets the records back: `.git` as it was, or `prepush.py branch <workspace>`
  where it still names origin. Whoever takes origin away on purpose starts a new session, after
  removing the clone's kept name in `branches/` where the text names that file.
- **A person chooses the team branch** (new). Origin doesn't always settle it: its main branch is missing or holds no workspace while two branches
  name themselves, or it holds an old workspace while the team works on another branch. Nothing is guessed. In the first
  case no approver counts, in the second the main branch goes on counting. The texts then print, for each branch that names itself,
  the line a person types in their own terminal: `prepush.py branch <workspace> <name>`. It keeps that name for this clone, once
  origin has the branch and its `workspace.yaml` names it. The gate hook refuses it in a session, and so does the command itself.
- **Changing the team branch** (new). An approver agrees to the new `branch:` line in `workspace.yaml`, that commit is pushed to the
  team branch of today, and then the new branch is pushed with the same line. That first push is checked against today's
  team branch. Each clone follows at its next session start, sync or `prepush.py branch`, once it has fetched both, and the session start
  says so. Give the new branch its rule on the code host before the line is changed, and make it the main branch there after. When the old branch is gone from origin
  before the line was changed, a person removes the clone's file in `branches/`; the health check names it.
- When `workspace.yaml` in the checkout names another branch than the kept one, the session start and the health check say so.


- **The team copy.** On git it is origin's branch as this checkout last fetched it, named in full
  (`refs/remotes/origin/<branch>`) and read with git's replace objects off, so a local branch or tag called
  `origin/<branch>` or a `git replace` changes nothing a hook reads. A command that moves that ref or changes where it
  comes from waits for an approver's yes naming `team copy`: creating, moving or deleting a ref named `origin/...` or
  under `refs/remotes/`, `refs/replace/` or `refs/tags/origin/`; `git replace`; `git remote add`, `set-url`, `rename`,
  `remove` or `set-head`; `git config` on `remote.*`, `branch.*.remote`, `branch.*.merge`, `url.*` or an include,
  also when set for one command with `-c`; a fetch that names the ref it fetches into, or a `--refmap`; and any write
  under the git folder's `refs/`, `packed-refs` or `config`, the folder a worktree shares included. A command that runs a script of Trampo's own, or may
  run one by a path the text doesn't tell, waits for the same yes when its text also sets or names a variable that leads git elsewhere. Reading one (`$HOME`, `${HOME}`), taking one away (`unset`, `env -u`) and a quoted text
  with spaces that is an argument to that script don't count. Such a text does count where the script's path stands right behind an option with no `python3` before it. The check reads the common ways to set one, not every way. The whole
  line counts, so set such a variable for another program in a call of its own. A commit message and a command that only reads or prints files don't count. The variables: `HOME`, `XDG_CONFIG_HOME`, `GIT_DIR`, `GIT_COMMON_DIR`, `GIT_WORK_TREE`, `GIT_EXEC_PATH`, `GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_PROXY_COMMAND`,
  `GIT_SSL_NO_VERIFY`, `GIT_SSL_CAINFO`, a `GIT_CONFIG` variable, one that names another store of objects, namespace or history, `GIT_EXTERNAL_DIFF` and the
  `..._PATHSPECS` ones. A proxy, `GIT_ASKPASS`, `PATH` and `PYTHONPATH` are not asked about. A variable that a sourced file sets, that stands in the value of another variable, or whose name is put together while the command runs isn't seen, since the text doesn't show it. The scripts also leave out what their own environment holds of these:
  the variables that name another repository, store, namespace or history, and each setting that comes through the `GIT_CONFIG_COUNT` family or `git -c`
  and is not on a short list (`safe.directory`, identity, signing with its program and format, credentials, `core.sshCommand`, and for http the proxy, an extra
  header and the certificates). The programs they start get the same, except a git hook that runs after Trampo's own. The health check names
  what was left out. `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `HOME`, `GIT_EXEC_PATH` and `GIT_SSH_COMMAND` that are set for the whole session are a person's own setup and stay in force. These are rails on
  one machine, and a script or another language passes them. Behind them, the backstop for the team copy is origin's
  own protection: a protected branch that takes changes only through review, which setup tells a team to turn on.

## The first control files: setup, once

A new workspace has no approver yet, so nobody could approve its first control files. `scripts/setup.py` builds them,
and only while there is no workspace: the team's copy holds none (on git, the shared repository has no branch or no
`workspace.yaml` on it, and no commit in the folder ever held one; on a shared folder, no ledger) and the folder names
no approver. It prints a summary of what the control files will say, and writes only after the person running setup,
who must be one of the approvers the summary names, typed their agreement to the setup in that sitting, after the
summary as it reads now was shown. The agreement is recorded in the ledger as the founding approval (`gate: founding`),
the first commit carries it as `Approved-by:`, and the same command makes the first share. On a machine with no git user name, the name the person gave
in the interview is shown in the summary and set for that workspace only. Once the team's copy holds
a workspace the command refuses, and everything below applies.

The founding yes covers the control files that were there before, in the folder or in the shared repository, so the summary names
each one and says whether setup keeps it or writes it anew (new). `build` refuses while there is one the summary didn't name, and
one whose content, right to run or link target changed since. A link to a folder of control files is named with its target, and what the
target holds can still change. Before `build` writes a control file, commits or shares, it compares what the first share would hold with what the shared
branch holds, and stops and names each file that the share would remove or replace (new). That covers a file the disk couldn't take, a
different one of the same name in the folder, and what a person staged or committed in their clone. A person keeps the shared one or moves their own aside.
After a stop the folder holds the shared files that could be written and git's own folder, tied to that address: for another address setup
refuses and starts in a new folder (new). The remote `origin` decides which address that is, also one a person added by hand; without one, any remote with another address counts. It refuses a sparse checkout too (new). A commit hook of the clone's own runs after the comparison and can
still change what is shared. A control file of the folder that the summary named
stays, and the first commit replaces the shared one with it. Where a path setup would write is or passes through a symbolic
link, `show` and `build` refuse before they write (new). A link that setup leaves alone is named with its target. A free-form write to a control file waits for an
approver in every state, this one included.

## How a yes is given

Three things open a gate, and the assistant can write none of them.

1. **A typed yes.** A message a person typed in this session (a transcript line the runtime marks as a person's; with `window_yes: on` also the printed line typed in another window, see "A yes typed in another window") that
   names the subject and agrees. The reader judges the sentence that names the subject and the sentences beside it:
   the message is a yes when a sentence that opens with a yes (yes, approved, approve, I approve, do it, run it, go ahead,
   let's go ahead, you can go ahead), and holds no refusal or condition word, names the subject or is followed on the same
   line by the sentence that names it. A list mark, a greeting, a courtesy such as "ok", "thanks" or "looks good", or the
   subject and a colon may stand in front. "<subject> approved", "<subject> yes" and "for <subject>: yes" are a yes too.
   A sentence with a question mark is never one, and a bare yes takes nothing from a question after it. A yes that names the
   subject itself stands, also when a question about the subject follows ("Approved X. Did you also update the log?"). What the message
   only shows is never one: a quoted line, a line indented by a tab or four spaces, a code block, a comment, struck words, an unticked box, or quotation
   marks or backticks around the yes, unless they hold the whole message. It is a no when the sentence naming the subject,
   or the next sentence on its line, holds a refusal word (no, not, never, cannot, nope, none, neither, nobody, wait, hold,
   stop, or a short form such as don't, can't, won't, isn't, with any apostrophe or none) or a condition (if, unless, until,
   once, after, when, before, only, first, but, yet, pending, assuming, as soon as, subject to), when the sentence naming it
   holds an exception ("everything except X", "without X", "Y instead of X") or takes it back (cancel, revoke, reject,
   refuse, decline, withdraw, skip), unless that is all a bare yes agrees to ("Yes, cancel X"), when the next sentence takes
   it back ("Cancel that"), or when the message holds a refusal of fewer than four other words. What it can still misread:
   pasted text with no mark that it is one, or indented by two or three spaces; a sentence that opens with a yes and then
   doubts it ("Yes, I saw that X is wrong", "Yes, undo X"); a yes that skips or cancels the subject and goes on with another
   ("Yes, skip X and send Y"); a taking back in one word ("Approved X. Cancel."); a delay in other words ("Yes, X tomorrow");
   a refusal spelled with look-alike letters of another alphabet; and a name that starts with another subject's name and a
   dot ("Approved v1.2" also names `v1`). A yes that names a file whose name holds the id of the open session's subject also counts as naming that
   subject: while the session is on `refund-letter`, "Approved agents/refund-letter.yaml" opens a gated command for it too. A merge is not opened that way, since its
   yes must say merge, the review and its commit. To refuse, type "No" or "Do not approve X". The time to read one message is bounded
   by its length, but the total over many very long messages in one session is not, and a gate that runs out of time refuses
   the call.
   A subject's own whole name that holds one of these words is not read for them, so a yes to
   `stop-loss` can stand, unless the name is only such a word or is all the message says. A refusal about another
   point, in a sentence that does not name the subject, is not read. A message that is neither is ignored, and the
   latest message that is one or the other decides, so a later no wins. When in doubt it is a no. It counts only when
   the person at the keyboard, as the machine names them, is an approver. Otherwise the assistant hands over the
   exact draft, says who can approve, and parks.

   A message typed while the assistant is working counts too, from the moment the runtime delivers it, and each message
   counts once. The order is by when it was typed: a yes that waited in the queue does not outrank a no typed after it.
   A yes typed during a turn must name the subject, even where a yes sent between turns may use other words, because it
   may have been typed before the ask. A short refusal typed during a turn ("no, stop") needs no name: it holds back
   every action whose yes is read after it, a merge too, whatever else is waiting, until a newer yes names the subject.
   It does not take back a standing grant, or a merge yes already on record for the same head. Text queued as a shell
   command, and a message from another agent or a notification, never counts.

   For a file change that waits outside the workspace the subject is the file's name. While that write is the only
   one waiting in the sitting, a yes typed after it was refused may also name it by the words of its file name
   (a code such as `acct-77` whole, a word of five letters or more by its start). With two or more
   waiting, the yes names the file. A yes that gives a path to the file (`/data/a/table.csv`, `a/table.csv`) opens that path and no file of the same name
   elsewhere. One that gives the name alone opens each file of that name. When the file's path matches one of the team's `gated_commands` patterns, the
   approval is recorded under that gate's name.
2. **A bare yes through the ask-a-person slot.** The command ends with `# ask-yes <reply id>`. The reply must be the
   approver's latest on an ask for the same subject, not withdrawn, and a bare yes, or exactly the line the refusal
   printed: any other word may carry a condition. A yes with a condition is not recorded; it is a new question once the condition is met.
3. **A standing grant** in `memory/shared/grants.md`: gate, scope and holder required; target, ceiling, expiry and
   review date optional. It must name an approver and where they said yes. One for merging needs more lines and proof
   for each merge: see "Merging under a grant".
   `Ceiling:` is the most uses of the grant over its whole life, not in a day. It is one plain line at the left edge with a whole number above zero and nothing else. Any other line that starts with the word, whatever stands before or after it (`5 a
   day`, `Ceiling per week: 5`, a list or code mark, spaces), opens nothing, and the health check fails it; so does a second entry with the same heading. Each gated command on a line is one use. The gate
   counts the uses in the ledgers here and in the ones on the team's branch as last fetched, by the entry's heading, and writes the new ones under a lock before the command runs, so a command that
   then fails has used one, and a refused line none. Uses that an older version recorded count too. At the ceiling, or when the line needs more than is left, the grant opens nothing and
   the refusal says so: an approver's typed yes opens that call, or an approver raises the number. A ledger file or line that cannot be read, here or on the team's branch, makes the count
   unknown, and then a grant with a ceiling opens nothing. What the count does not see: how often a loop, `xargs` or a script on the line runs the command (one use), and uses in another copy that
   has not shared its ledger. For a slot call the runner itself looks: each use on record lets it make one call, so a script or a loop that calls a slot once more is refused, and so is a second try after a failed call until the gate has recorded a new use. A new heading starts a new count. A grant without a ceiling is not counted.

A gated command needs an open session and must name the session's subject: a yes is for one subject. The hook reads the
line as the commands the shell would run: comments and data heredocs left out, each command inside a substitution, an
`eval`, a `trap` or a shell's `-c` on its own, redirects and their files taken off. Each gated command among them must
name the subject by itself, in the words the gate's pattern matches or in another plain argument. A file the output goes
to, an input file, a here-string and a variable set in front do not count. A command whose subject is a variable, or comes
from another program, is refused, and the refusal says to write it out.

The hook can't know whether an option takes a value, so it reads the word after one as that value. The value does not
count when a plain argument follows what the pattern matches: `./send.sh --to A B` is refused on a yes for A, and so is
the honest `./send.sh --force A body.txt`. The refusal says what to type: `./send.sh A --force body.txt`, or
`./send.sh --force -- A body.txt` where the program takes a `--`. Where no plain argument follows, any word may name the
subject (`./send.sh --to B`); for a tool with verbs, a pattern that covers the verb (`tool deploy`) keeps that working.

The approvals that read an item from a command (a validate, a merge, an adopted commit, a proposal, a close without QA)
read the same commands, and a validate or merge whose review request is not one plain id is refused without asking for a
yes.

**What still passes on a yes for A.** Each of these gated commands is asked about, and runs on a yes for A when A stands
in it as shown:

- two arguments, one of them the subject: `./send.sh A B`, `./send.sh A,B`, `./send.sh A/../B`. Every word after a `--`
  is an argument, so `./send.sh -- B --log A.log` is one of these;
- an option's value that is another item, beside the subject: `./send.sh A --to B`, `./send.sh --to B -- A`;
- an option's value where no plain argument is seen: `./send.sh --to B --log A.log`, and `./send.sh -q B -l A.log`, where B
  is an argument that reads as the value of `-q`;
- the subject in front of the gated command, as an argument of the program that starts it: `flock A.lock ./send.sh B`,
  `find sessions/A ... -exec ./send.sh B`;
- the subject in the path of the gated program itself: `sessions/A/send.sh B`;
- commands the hook sees only as one text, which names A anywhere, such as `./send.sh A; ./send.sh B`:
  - given to a program other than a shell, `eval` or `trap` (`ssh host "..."`, `watch "..."`, `python3 -c "..."`);
  - kept in a variable or an alias and run later (`X="..."; eval "$X"`), or printed into a shell (`echo "..." | sh`);
  - given to `trap` after an option (`trap -- "..." EXIT`), to a shell more than three shells deep, or to a shell behind
    a wrapper option whose value is a program's name (`exec -a cat bash -c "..."`, `xargs -a file bash -c "..."`);
- a gated command that is only printed, by `echo` or in a `( )` group, into a file: the words around it count too.

The approvals that read an item from a command (a validate, a merge, an adopted commit, a proposal, a close without QA) are
not asked about at all when the hook sees the command only as one text in one of these ways: `ssh host '<validate B>'`
runs with no question.

A gated command printed in the middle of a group whose output goes to a file (`{ cat x; echo ./send.sh B; } > do.sh`) is
not asked about, and running a script file never is.

The hook reads a yes at the first try of the gated action, not when the yes arrives, and only then writes an `approve`
line to the ledger with a hash of the message it read. So after a yes that names the subject, try the action, don't look
for the line first, and ask again only when the gate refuses. `event.py approvals` lists the lines. Beside the gate hook only
`setup.py` writes an `approve` line, the founding approval when it builds the workspace, and `event.py emit` refuses to.

When an approve line is checked later, the typed message is looked up in the runtime's own transcript of that
sitting, found by the sitting's id in the runtime's folder for this workspace. A path written in the ledger is never
read, another workspace's folder is never read, a link is refused, and only a line carrying the same sitting id,
text and time counts. At a push the folder is the one written into git's hook when it was installed (by the session
start step, from the transcript path the runtime gave it), never one the pushing process's environment names. So the yes for a control file is typed in a session opened at the workspace root.

An unanswered ask is a no. The ask goes in "Needs you" with what a yes and a no would each change.

### One yes opens one gate

For each subject it names, a yes opens one gate: the first gated act that uses the yes decides which. It holds for a typed yes and for a reply through the
ask slot. Another gate on the same subject asks again, unless the yes names that gate too by its full name: "Yes, send to client and deploy to
production: refund-letter" opens both. The refusal prints a line to type that opens the refused gate. A call that is refused uses up no yes.

Two gates open only on a yes that says so, beside the subject's name: closing without QA needs "without QA", "skip QA" or "QA skipped", and owner validation "validate". The
word QA alone ("deploy it to QA", "QA passed") doesn't count, and neither does a word inside a subject such as `qa-dashboard`.

**What a yes still opens.** The same gate opens again on the same subject and the same yes, as often as the command is run, also with another option,
another file of the subject or another text. So one yes to send covers a second send, and one yes to deploy covers a newer build. A
merge yes and a control-file commit are used once, by their own rule. On a shared folder a yes to a proposal covers the proposal's text, not the
text that is written into the file. Two calls that run at the same moment may each take the same yes for another gate.
That holds across the workspaces the session ran in: a gate of another name in the second asks again. One call that two workspaces gate
needs one yes. Not covered: a workspace the session only named and never ran in, whose record the others don't look at.

**A later no closes it.** A yes on record opens nothing once a no on the same subject was typed after it in the same sitting, or in the session that would act on it now. For a line typed in another window that is the sitting of either window as well: while the conversation of the window that asked is on this machine and can't be read, or is a link, the line opens nothing. The same holds when that conversation is found nowhere and a folder that may hold it can't be read. Whoever opens something on a record asks this: the gate, the slot runner for a merge and a gated
call, `run.py` for a merge, a validation and the closing check, and a close without QA. The no is read as the gate reads one. One typed between turns that names nothing, or another subject, leaves the record as it is. One typed while the assistant works also closes it when it is short, with fewer than four words beside the refusal, whatever it names: "No", "no rush" and "No, not W-3" do. An id such as W-3 counts as two words. A no typed between turns that names only the item, and not its review request, doesn't close the merge yes. A yes typed after
the no opens again, for a merge also in the same words, unless a merge has used them. What already happened stays: a merge is still recorded on the yes it used, and an item that moved on a validation doesn't move back. Once the code host says that the review request is merged, only a no typed before the slot runner made the merge closes the validation, both for the record of the merge ("no owner's yes") and for a later move of the item, such as to Done. For a merge made elsewhere no time is known here, so no later no closes it. While the code host says that it is open, or doesn't answer, a later no closes the validation, whatever the phase log says.
The yes that keeps a commit already made (`prepush.py adopt`) is an exception: the first call records it, and that record is what the push check accepts, so a no typed after it closes neither. To undo it before the push, a person reverts the commit, and an approver's yes covers the revert too.
Not seen: a no typed in a sitting that is neither the one of the yes nor the one that acts, after `/clear` too, or on another machine, and one in a conversation whose file is gone. A `run.py merge` under a grant isn't held to a typed no either, since an entry carries a day and no time: to stop it, an approver removes the entry. A record of a grant or of a reply through the ask slot is not held to a typed no: a person ends
the grant, or answers the ask again. Where neither the reply nor the conversation its line names is on this machine, the line in the team's shared copy counts, or on shared files the line alone, so a later answer or a withdrawn ask is not seen there.

The use of a yes is on its `approve` line (`one_gate`). A line from before this rule holds no such mark and binds nothing. Whoever acts on a line later, the
push check too, asks the same again of the message it points to: the gate that used the message first counts, and so does each gate the message names; a line of any other gate doesn't.
Which gate was first is not read from the times on the lines: the gate hook writes it down once, when it first records the yes, in `.trampo/state/proof/first-gate/`.
Where that record is missing or can't be read, as in another copy of the workspace, and lines of several gates point to the message, only the gates it names count. A line without the mark
is held to this when its message was given after the first hook with this rule ran in the workspace (`.trampo/state/proof/one-gate-since`), and counts as it did when it is older. So when a session still runs an older version after that, a
close without QA or a validation that it records on general words ("Yes, go ahead with W-1") doesn't count: the approver types the words those two gates need. The gate can't see a use
that is lost: when a ledger file can't be read, or the line is gone before it was committed (`git stash`, `git reset --hard`, `git checkout -- telemetry`, a last line
written only half), the same yes can open another gate. A gate whose name is one everyday word (`deploy`) counts as named wherever the agreeing sentence
holds that word, "the deploy comes later" too, so give a gate a name of several words. It does not see which item those words are about either: "Yes, send W-1, W-2 went
out without QA" also closes W-1 without QA, so name one item in such a sentence.

### A yes typed in another window

Off by default (new). `window_yes: on` in `workspace.yaml`, changed like any control file on an approver's yes and read from the team's shared copy,
lets an approver answer a refusal from any of their windows of the same workspace on that machine. Without it nothing in this section holds, and no other
session's conversation is read. The code is `scripts/window.py`.

**What it covers.** The team's gated commands, a merge and the owner's validation. A control file, a proposal, an adopted commit, the team copy, a close without QA,
a write outside the workspace and setup's founding yes need a yes typed in the session itself, as before. So does the gate `type into another window`, since a line from
another window is what such a command could type. Only a gate of exactly this name is treated so: a gate of its own for a terminal manager's command would print a line for other windows.

**The line.** The refusal ends with one line of its own, such as "Yes, go ahead with refund-letter: send to client. Asked by session b2b2b2b2, code 1a2b3c4d". It names
the subject, the gate and the session in words, for a merge or a validation of a review request the commit too, and a random code stands last. The hook keeps the ask in `open-asks/` in the
machine's config folder: the line, the time and a hash of the call. The hash covers the tool, its input, the folder it runs in, that commit and the content of each
plain file the command names. A session's file tool and the plain commands that write or remove are refused there, as for `sittings/`. When the named files hold more than
16 MB together, or one can't be read, no line is printed. A file behind a pattern, a variable or a folder's name isn't looked at, so a change in it goes unseen.

**What opens the call.** A message that is made of such lines and nothing else. Case, spaces, a line break where the terminal wrapped it and a full stop at the end don't matter. With a quotation mark, a ! in front, a question or any other
word in it, it opens nothing. Two lines in one message answer two asks. A no is read first, as without the setting. In the session that asks, an ordinary yes counts as without the setting too,
also with a date, a commit or another number in it. Only one that holds the words "asked by session", or the code of another ask that is still open, whole or with one sign wrong, opens nothing there but the ask it fits. All of this has to hold:

- The runtime marks the message as a person's (`origin` human, `promptSource` typed or queued). Another source, or none, opens nothing across windows. The rules for a yes in
  the asking session hold for its words too.
- It was typed after the refusal and within 24 hours of it, in a session that ran in this workspace. Another checkout of the workspace's repository counts, a clone or another workspace doesn't.
- That window has the same person at the keyboard as the session that asks, by the git user name of its checkout. On a shared folder that is the name in the machine's `user` file, never one set in `TRAMPO_USER`.
- Its conversation is a plain file that the runtime named to the hooks, in the runtime's folder, and no other project folder holds one of the same name.
- Neither side is a worker or an unattended agent. A worker's refusal prints no line. A binding file that can't be read bars a window when it is for that window's folder or one above it, or names this workspace.
- The call is the same as the refused one. Another command, option or file content asks again with a new line, and the old one opens nothing.

The gate lets that call through once. The same call a second time asks again, and so does a merge that the code host refused. A gated slot call that the command writes out may run once, with the same arguments and file contents.
One that a script makes, or whose arguments come from a variable, needs a yes typed in the session itself. A line opens no other session's ask and not the action of the window it was typed in. Typed in the asking window, the
line opens its call once too. Any other yes there counts as it does without the setting.

**The latest word decides, wherever it was typed.** A no that names the subject, in any window of the workspace since the ask, closes it, also over a yes in the asking session. After the line, any no in the window it was typed in
or in the one that asks closes it too, with or without a subject ("No, not that", "stop", "undo that"), until the gate has let the call through. From then until a merge or a gated slot call has run, only a no that names the subject stops it, as for any yes on record. So does a no that names the code, in any window. A tie or a missing time closes it. While no ask is open, no other window is read.

**When another window can't be read to its end,** no line from another window opens anything, since a no may stand there, and the refusal names that session. That holds for no permission, a pipe, a link, a single row over 32 MB, a
record in `pinned/` that names no conversation, one that names a file of another pattern when that is no plain file or when it or the record changed since the ask or in the two seconds before it, and for the windows left when the reading has taken about 2 seconds. When the list of windows itself can't be read, the refusal says that. A yes typed in the session that asks still counts.
A window whose file is gone isn't read, and neither is one whose file, and the link to it if there is one, has a status change (ctime) more than two seconds older than the ask. When the clock was set back to before the
ask, the ask opens nothing, and the next message typed in any window, or the next refusal, ends it. When it went back by less than the ask's age, the ask goes on, and a no typed after that can be read as older than a yes typed
before it. The same holds within one session without the setting, since each message counts by the time the runtime gave it.

**The record.** The `approve` line stands in the ledger of the session that asked, with that session as `asker` and the other as `sitting`. Whoever reads it later holds it to the same line, and to a record that the hook
wrote in the workspace (`.trampo/state/proof/window-ties/`), so another config folder set on a command changes nothing. With the setting on, a line written by hand that cites a yes from another session counts for nothing, when
the message is younger than the first call with the setting on.

**Who can approve this way.** A line sent through the runtime's remote control counts like one typed on the computer, and the two can't be told apart. So whoever holds the person's unlocked phone, or can use their account, can approve.
A message from the phone while that window's assistant works was looked at and counts. One sent to an idle window was not measured: if the runtime marks it otherwise, it is refused, and the person types the line in the window that asks.
Two people who share one account on one machine can't be told apart either. A program that types into a terminal, or that starts or resumes a session with the line as its first words, may be marked as a person by the runtime, and the hook can't see that. With this setting on, any window of the workspace is a place for such a line. The gate on commands that type into another window ("What is gated") holds their plain forms only.
A pasted line with nothing beside it counts as typed.

## The never list

No grant opens these: approving or granting, and changing the gates, approvers, agents, grants, slots, hooks,
settings or core rules. A grant that names one stands for nothing, and the health check fails it. A person does them,
through a change an approver said yes to by name.
Strong actions are named by their effect (send outside the team, publish, change live data, delete data, release, create
a tracker item), in one list in `scripts/approval.py`. A gate is strong when its name says one of them, in the words of
the class's own name or another way of saying it the list holds (production, merge, ship, purge, post and the rest). A
strong action can be granted only with `Target:` naming the exact target and a holder that is not `any`. A gate whose
name does not say its effect is made strong by listing its name under `strong_gates:`.

## Merging under a grant

An entry with `Gate: merge a review request` opens a merge in one place only: `run.py merge <item>`, when no usable typed
yes is on record. A typed yes is looked at first and works as before. The gate hook records one at the slot's own merge call,
never at `run.py merge`, whose refusal names the words and that call, or the owner's validation where that is still missing. A merge called directly through `slot.py` and
the gate hook never use such an entry. The code is `scripts/merge_grant.py` (new).

**The entry** has every one of these lines, each once, or it opens nothing and the health check says what it lacks:
`Gate:`, `Scope:` (short names of repositories), `Holder: run`, `Target:` (the run), `Expires:` (one date, at most 14 days
after the one date in the heading), `Ceiling:` (a whole number, the most merges), `Data-paths:` (where migrations and steps
on production data are, or `none`), `Merge-releases: no` and `Approved-by:`. Only the entry on the team's branch counts, or on
storage: files the one written on an approver's yes. Which branch is the team's is what `workspace.yaml` on the main branch of origin
says, never this copy's own file; a main branch without that file opens nothing. One in a comment, a code fence (also one a quote opened and
nobody closed) or `<pre>` is no entry, and two with one heading open nothing. Other HTML that hides text is not known.

**`Data-paths:`** is `none` in two cases: the repositories hold no migrations and no steps on production data, or the product holds no
production data yet, so that a migration can harm none. Once there is production data, the approver writes the paths, and a migration
needs the typed yes again. An entry lasts at most 14 days, so the answer is given anew each time. No script checks whether it is true.
Each named path has to match a file on the main branch of a repository in `Scope:`, as its origin has it now. One that matches
none (a missing comma, a typing mistake, words) protects nothing, so the entry opens nothing and the refusal names that part. With several repositories
one match in any of them is enough, since one line names the paths of all: a folder that only one repository has is no mistake. So
the match does not show that each repository's paths are named.

**Before an item starts** (new) in a run with such an entry in force and merges left, `run.py dispatch` asks the slot once for `code-host steps`, the list of
its verbs, for at most 10 seconds. It refuses when the list lacks `merge` or `status`, and names the step. With no list (the verb is optional), a failed or slow
call or one that can't be read, nothing is held. `run.py state` says the same, except to a worker, an agent or a clone that acts as one: which step is missing, or that it
is "not known whether slots/code-host can merge" while the ledgers here hold no merge that went through under a grant. `merge` is never called to find out:
asking can merge. So a listed step is not proof that it works, and a try the slot answers with `3` has used one.

**For each merge** all of this is shown, and the refusal names each part that is missing or cannot be read. The status row is read once, and
every part is judged against the `head` and `base` in it. It is read again right before the merge, and a request that moved merges nothing:

- the call comes from the controller: a session that holds the run's ledger open under its own id, opened outside a
  worker's folder, that worked on no item of the run, in a copy that acts as no agent;
- `run.py confirm` finds nothing missing. The review by another session at the newest commit is required, also where
  `review_required` is off, and what `confirm` otherwise only says, that two commits could not be compared, counts as missing.
  A QA pass at an older commit counts as it does for `confirm`: while the item's own change is the same at the `head` in that row;
- the row of `code-host status` names the review request, open, with its full `head` and `base`, at least one check, each
  `passed`, and `open_findings` 0;
- each item behind the review request is looked at in each run whose ledger ties it to that request, also when it stands in this run too. A row of any run's ledger that
  cannot be read, such as one cut in the middle, may be such an item and counts as missing. Each item is at Ready for release in that run, passes `confirm` in the same way (so the worker of none of them
  is the reviewer), is graded on both sides and is not Red. `R1` and `r1`, or `7` and `code#7` with one repository, are one request;
- where the owner validates, an approver did at that commit, in words that name it: "Yes, validate <review> at <head>", with at least 12
  characters of the commit. The gate hook records the commit at `run.py validate <review>` when it is the head the code host gives then. Words with no
  commit, or another one, count for the move to Ready for release as before, and not under a grant. So a team with
  owner validation on types one yes for each item instead of two, and a team with it off types none;
- no changed file needs a typed yes.

**The changed files** are read by git from a clone of the team's on this machine: what differs between the `base` and the `head` the
code host names, and between the `head` and the commit where it left the main branch. So a change that main took back counts when the merge
would bring it again. The main branch is the one the repository's origin names, read from origin at each merge, and `base` has to be a commit of it.
The slot's `diff` is not used: it does not say which commit it belongs to, and a cut-off one looks whole. Both
sides of a move count, and so do a removal, a mode change and a binary file. When no clone holds the two commits and the newest one of main,
nothing merges until someone fetches, also after each merge of the run. When `base` is the tip of the main branch, what main took since the
item's branch left it counts as changed too: merge main into the branch.
What git needs for this, and for comparing the commit QA saw with the head, is first copied into a new repository under
`.trampo/state/proof/`, where git names each commit, folder and file by its own content, and only that copy is read; it goes when the
command ends, and one that a stopped command left goes at the next use after a day. File contents are copied only where two of them
are compared. A commit or folder the clone lacks, a shallow clone cut between the item and main, a copy that cannot be written or a
git call over 60 seconds means that the change cannot be read, so an approver's typed yes is needed. Under a grant the QA pass is
compared against the main branch as origin has it; `confirm` alone asks origin nothing and reads the main branch of the clone.
A folder or file that `confirm` reads and whose content is not what its name says counts as missing there too, and a person checks that clone. For a
commit like that, the head included, `confirm` only says that it could not compare; under a grant that still needs the typed yes.

**A typed yes stays needed** for a change to a control file (the list above, at the top of the repository) and for these at any depth:
`AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, `SKILL.md`, `workspace.yaml`, `constitution.md`, `grants.md`, `approval-gates.md`,
`hooks.json`, and any name that starts with a dot but `.gitignore`, `.gitkeep` and `.editorconfig`, since such a name holds tools'
instructions, hooks and build definitions. A top-level `hooks` folder, a repository inside the repository and a path under `Data-paths:`
need one too. A build definition or instruction file with another name is not known: the approver adds it to `Data-paths:`.

**A blocker on the merge** (new) closes `run.py merge` for each item it names, whatever opens it, a grant or a typed yes: an open row written with
`"holds": "merge"` (`write.md`). It is looked at first, for each item of this run behind the request, and under a grant again right before the merge, for the items of every run
behind it. On a typed yes, a blocker in another run's register is not read.

**The use** is a `spend` line in the run's ledger with the grant, the commit and what was relied on. It is written before the merge starts,
under a lock, after the team's branch was fetched and the entry, the item and the status row were read again. So a call that is
killed, or a merge the code host refuses, has used one. When the call fails, the code host may have merged all the same: the text says so, and `run.py state` records it. A second line marks a merge that went through. The count is by the entry's
heading, over the ledgers here and on the team's branch. A ledger file or line that cannot be read in either, such as one cut in the middle,
makes it unknown, and nothing merges. So does `telemetry/events` on the team's branch when it is a link, or anything but a folder of plain files.
A gate the team wrote for the call itself stays closed.

**What this does not show.** The ledger and the runtime's session id prove which session holds the run open, not that it dispatched
the workers: any session of a person that opens the run counts as its controller, and so does a helper inside the controller's own session,
which shares its id. A process that sets another session's id in its environment passes, and so does a hand-written line of the run itself.
Two copies of the workspace that have not shared their ledgers can each merge up to the ceiling. A colour does not prove that a person
gave it. Nothing asks a person whether the answers in the entry are right. The code host's row does not say into which branch the request
merges, and the address of origin is the one in the clone's own settings. When main renamed a file that the item changes, only the name the item uses is looked at.

## Changing a control file

- **storage: git.** The edit waits for an approver's yes naming the file (`workspace.yaml`, `.claude/settings.json`). A file in a control folder (`slots/`, `agents/`,
  `findings/`, `.claude/hooks/`, `.claude/agents/`, `.claude/commands/`, `.claude/workflows/`, `.claude/rules/`, `.claude/output-styles/`) is named by its path (`slots/ask`, `agents/card.yaml`), and the yes
  opens that one file, at the gate and at the push check: `slots/ask` is not `slots/ask.yaml`, and the folder's name opens none of its files. One yes may name several files. A command
  that names no single plain path there (`cp x slots/`, `slots/$name`, a pattern, a name with a space) is refused with a line that says to name the file. A skill stays one subject with all its files, `skills/<name>`.
  A record an older version wrote for the whole folder (`slots/`) covers at the push check what it covered then, one commit. A path in
  the yes that leads elsewhere (`code/app/AGENTS.md`, `~/.claude/settings.json`) names another file and opens nothing
  here; the file's path from the top of the workspace, or in full, does. After such a yes the refusal names the line to ask for.
  **The line to type (new).** An ask gives the exact line, `Approved slots/ask and grants.md` for two files. The refusal of one file shows the
  line for that file, and says that an ask for more gets one line naming each. The refusal of a command that changes several shows the line for
  all of them, though each still changes in a command of its own; it shows none when a script on the command may only read one of them. `run.py write`
  prints the line for the control files a `block` record lists under `files`, always one line for all of that batch. The line is
  read as the gate reads a typed yes, once for each file, before it is printed. It names 10 files and holds 2,000 characters at most. `run.py write` refuses the batch,
  before a record is written, when its files get no such line: more than 10, a name that is no control file, one that no yes can name or the disk can't look up, a link
  (it names the file the link leads to, which is the one the file tool asks for; a command that changes the link itself gets its line from its own refusal), and a file name that holds a refusal word, such as `agents/no-reply.yaml`, beside others,
  since it refuses them: that file is asked for alone. Where the files of a refused command get no one line, the refusal says to ask for them one at a time; for a
  command over 10,000 characters it says nothing about a line. "Yes for both" names no file and opens nothing. A reply through the ask-a-person slot is a yes to one subject, so there each file is an ask of its own.
  A shell write to a person's own `~/.claude/settings.json` waits for the short name too, `.claude/settings.json`. The workspace folder's name alone in front
  (`team/AGENTS.md`) does not, since a code repository may have the same name. Its
  commit carries `Approved-by: <approver> <reference>`, where the reference is the id `event.py approvals` shows. A
  line that holds anything else, or no space between the two, covers nothing. The pre-push hook refuses a push to the
  team branch whose control-file changes lack that line, name someone the team's copy did not list before the push,
  or cite a yes that was not recorded.
  A shell command counts as writing a control file, or into git's refs and config, by every part of it but two: a
  part that only reads or prints to the screen and runs nothing, and the body of a heredoc with a quoted delimiter,
  fed to `cat` or `tee` on a line with no substitution whose other parts are only `cd`, `cat`, `tee`, `mkdir`,
  `echo`, `printf`, `ls` or `true`, or fed to a commit as its message on a line that writes no file. A quoted target,
  `1>`, `2>`, `>|`, `<>`, `>&<name>`, `--output=<name>` (or a shorter `--outp...`, and `--output-document`) and
  `curl -o <name>` and `wget -O <name>` (spaced, or joined as `curl -o<name>`, when quotes or backslashes spell the
  program or the option too, and in a substitution, in the body of a closed heredoc the shell expands and in the text
  given to `eval`, to `trap` as its first word or to the `-c` of a shell or `su`; `curl -O` names no file; the cases not
  covered are listed below) count as writes,
  and so does a line that names the file and runs Python, Node, Ruby or Perl with a write call (Ruby's `File.write`
  and `File.new` with a `w` or `a` mode, Perl's `open` for writing and Node's `writeFile` among them). A name counts
  however its quotes and backslashes spell it. A line with a backslash, a `$'...'` string, a comment or an
  unclosed quote is read whole.
  One command that copies a program out of `slots/` and edits only the copy can be refused as a change to `slots/`, since
  the check can't tell which file a script writes. Copy it in a call of its own, then edit the copy: neither needs a yes.
  The refusal says so when the command holds such a `cp` and is no longer than 10,000 characters.
  For the same reason a script whose text only names a control file, such as a note written from Python, is refused. When the whole
  call is one Python script of at most 10,000 characters, the refusal says to write that text with the file tool. A script that changes one control file and compares a value with the path of
  another counts as changing both: change the one with the file tool.
  **Downloads this check does not cover.** Each of these can pass:
  - a program, option or file name built at run time or by a brace or glob (`$c`, `{curl,-o<name>}`, `cur?`), and a file
    name with a space in it;
  - a here-string (`bash <<< '...'`) and text printed into a shell (`echo '...' | sh`);
  - a program started behind a wrapper option whose value is itself a program's name, such as `file`, `cat` or `curl`:
    `xargs -a file "curl" -o<name>`, `exec -a cat "curl" -o<name>`, `env -C file "curl" -o<name>`,
    `sudo --user curl wget -O<name>`;
  - `trap -- '<download>' EXIT`, where an option comes before the text;
  - a download inside a heredoc that is never closed, and one after a heredoc whose opener is joined to a bracket
    (`cat [a]<<\E`);
  - the files curl writes through `--output-dir`, `--stderr` and `--trace`.

  **Text it refuses that is no download.** The body of a pull request or an issue given in a heredoc on the command line
  is refused when it quotes a download onto a protected file, such as `"curl" -o<name>`, as the plain spelling already
  was. Write the body to a file with the file tool and pass the file (`--body-file <file>`).

  A record new to the team's copy is read against its transcript on the pushing machine and refused without it, so
  it is pushed from the machine where the yes was typed; one the team's copy already holds stands on any machine.
  A change made with a yes from a session that isn't open in the workspace passes, and nothing is recorded. The gate says so on that
  call: open a session and make the change again there, or the commit has no record to cite.
  A yes for a control file lasts 24 hours (stricter than before). After that, or when its time is missing or more than 24 hours ahead of the clock, the gate asks for a new one, for a typed yes and for a bridge reply alike, and says why. The push
  check holds a commit to the same day: one written more than 24 hours after the yes it cites is refused, also when the team already holds the record. It
  goes by the author's time, which a replay or an amended message keeps, so a commit of that day may be pushed later. That time is set by whoever commits, so this
  stops a forgotten yes and not a forged date. For a bridge reply it counts from the time of the record. An approver who types "Yes, I approve commit <commit>" lets a later
  commit stand, and that yes has no such end. Of the other yeses only one typed in another window ends by age.
  One yes covers one commit. A yes is the message or the reply its record points to, with its gate and its subject,
  not the record's id: once a commit cites it, every record of the same yes is spent. The gate hook writes a record
  for each edit it lets through, so two records can hold one yes. A message that names two files is one yes for each,
  and the same words typed again later are a new yes. A record already on the team's copy that carries no time of its
  message counts by its id. A record a commit cites stays in the ledger as it was: a push that removes or changes it
  is refused. Which yes was used is read from every commit of the team branch, and an id in any older shape of the
  line counts as used. So a push from a shallow clone is refused until `git fetch --unshallow origin` has run. The
  text of the change is not bound to the yes; the branch rule on the code host is what stands behind that.

  Every commit of a push answers for the control files it changes. That is an edit, a deletion, a rename (both names), a
  file mode, and a link or a submodule in a file's place. A commit with no parent answers for every control file it
  holds. The name counts in any letter case and with any characters in it. A file, a link or a submodule in place of
  `slots/` or another control folder needs that folder's yes. One in place of a folder above control files (`.claude`,
  `memory`) has no name a yes can carry, so an approver approves that commit by name.

  What the team reads now in a control file gives way only to a version whose own commit had the team's last change to
  that file in its history. A yes given on a branch that had not taken that change in does not stand against it, whatever
  its date. Any other version gives way in a merge to a later one, to the team's, or to the one git takes by itself
  because the other side reads as it did where the two split. So a merge that brings in approved changes asks nothing, and
  neither does a conflict settled with the team's version, also when the team changes the file again before the push. Any
  other merge answers for the file. It gets an `Approved-by:` line, or an approver approves it by name. When the team
  changed the file after the yes, the refusal names the file and spells out that yes, which covers the one commit. A
  forced push that leaves out the team's own change to a control file is refused.

  Every refusal for a control file says what opens the push. When the team's last commit is not in the push, that is
  merging the team branch. When it is, and the version was still written without the team's change, the refusal names the
  merge that brought the version in, or each one when it takes several, with the yes for it. The gate hook records a yes
  for any commit the push check names, judged by the same code against the team branch as last fetched. When it says that
  such a commit needs no approval, fetch the team branch and type the yes again.

  Two merges are asked about although git makes them without a conflict: one that combines both sides' lines into a text
  neither had, and one that would drop a change of the team's that git does not see. Git compares the files at the split
  and now, so it misses a change the team made and took back, made on both sides, or chose in a merge with a yes.

  Two names of a control file that differ only in the case of the letters a to z are one file to these rules. So a
  merge that brings in `SLOTS/x` after the team changed or deleted `slots/x` answers for it. A branch whose name
  differs from the team branch only in letter case, any letter's, or in how an accent is stored counts as the team
  branch. A push that creates one is refused with the right name, one that deletes it is refused, and one that updates
  it is checked against the team's copy as last fetched.

  A push to another branch is checked the same way, against what that branch is on the remote now, when its `workspace.yaml` there names it as the
  team branch (new). When this clone does not hold that commit, the push is refused
  until it is fetched from the remote the push goes to.

  Every move of a run's item past Owner review asks for the owner's validation while that gate is on (new). One question says which yes counts: has the
  item a review request in this run's ledger? If so, only a yes for that request counts, "Yes, validate <review>". If not, only the item's own yes
  counts, "Yes, validate <item>". It counts when it was typed after the item came into this run, and an item's own yes also after its last request
  was taken away. A line under the ledger's table keeps that time, with the gate off too, as the setting can change before the item closes; a row of an older version has none, and there the item's first move stands in for it, or
  the run's `start` line in the event ledger when the item has no move. With neither, a yes of any time counts. A time still to come, from a clock
  that was ahead, stands as it is: setting it back would let an older yes count again. A
  request in a run that has ended plays no part. While another run that goes on holds a different request for the item, no yes counts, and the refusal names that
  run: move the item to Abandoned there if it is worked on here. A run has ended when every item in its ledger is at Merged, Released, Done or
  Abandoned, and one whose records can't be read counts as going on.
  A yes for an item is that whole sentence with the item's exact name, or the same for several, "Yes, validate W-1 and W-2", since an item's name stands
  in many other yeses: "Yes, start W-1" is none. Every other name in it must be an item or a request in some run's ledger, so "Yes, validate W-1, later" is none either. The same goes for a request whose name holds no digit or is also the name of an item in any run, in any case
  and with any marks at its ends; the one named like an item also needs its commit, or, when it is a number and the
  code host gives none, to be written with its repository, as `<repository>#<number>`. For every other request any yes that names it counts, as before.
  Items that share one review request share its yes, save an item that came into the run after it. `confirm` lets an item go without a review request only on the item's own yes, also with owner validation off: whoever says it
  vouches that nothing is open for the item, as no script looks for a request the ledger doesn't name.
  `run.py publish` gives an item past Owner review no request its owner has not validated: move it back to Owner review first.
  A yes to a merge, or an owner's validation, names a commit only as `<action> ... <review> at <commit>` (new), such as "Yes, merge R1 at <head>" or "Yes, validate R1
  at <head>". That stands on one line and in one sentence, with the yes: the word merge or validate, then the review's id, `at` and 12 to 64 characters of the commit, with only
  spaces, backticks or a comma between those three. "Yes, merge R1 at <a>, R2 at <b>" names one for each. A question, a quoted line, words in quotation marks, a code block
  and a comment name none, and two different commits for one review and action name neither. Not caught: a sentence that says yes to one thing and
  retells such words about another, as in "Yes to R2, someone asked: merge R1 at <head>".
  A merge yes is used once for each review it names, by the message's hash or the reply's id, whatever time its record
  carries. The same words typed again are no new yes for that review, whoever types them: the approver types it in other words,
  such as with the full head commit. A merge reads the yes in the transcript of its sitting (new): a record with an invented hash, with
  none, or with another commit than the message names merges nothing. Not caught: a copy of a used record under the id of the line
  that records the use, which hides that use; and, where the transcript isn't on this machine, a record in the team's shared copy
  or on `storage: files`, which is taken at its word, its commit too.
  **After an upgrade that adds a file to the list**, as with `AGENTS.md`: commits already on the team
  branch need nothing. A commit made before the upgrade and not pushed yet is refused at the push, and the refusal
  spells out the way: an approver types `Yes, I approve commit <commit>` in a session, `prepush.py adopt <workspace>
  <commit>` is run, and the session ledger that holds the yes is committed and pushed with it. Push with a plain `git push`,
  after merging the team branch if it moved. `<commit>` is the one in your own copy, as `git log` shows it. `sync.py`
  writes it again under a new hash, which the yes doesn't cover, so it is refused however often you run it. Its refusal
  names the commit in your own copy and lists these steps as commands, when the replay was made in that one call and
  nobody settled a conflict or made a commit in its folder. A replay that holds such work is kept, and the yes is for the
  commit in its folder, which the refusal names. Commit the ledger in your own copy, take every commit of that ledger
  made since the replay began into the folder, oldest first and none twice, with `git cherry-pick`, then run
  `sync.py <workspace> --continue`. If the team branch moved meanwhile, the commit gets a new id and needs a new yes.
- **storage: files.** The file changes only through `event.py journal --approval proposals/<file>.md`, after an
  approver said yes to that proposal by name; the proposal lists the file under `target:`. The health check fails a
  control file written any other way. What an earlier version's session journaled before the file was on the list stays
  valid: an `AGENTS.md` or `CLAUDE.md` of 0.12.0 or older, and of 0.18.1 or older `CLAUDE.local.md`, `.claude/CLAUDE.md`,
  `.claude/settings.local.json`, `.mcp.json`, `.claude/launch.json`, and files under `.claude/commands/`, `.claude/workflows/`,
  `.claude/rules/` and `.claude/output-styles/`. That holds for the whole session, also after an upgrade in the middle of it.

## Which workspace a call answers to

The gate asks the nearest folder with a `workspace.yaml` above the session's folder, or above the file when the session's
folder is in none; then the workspace a worker's folder is bound to. Beside that one it asks:

- every other folder with a `workspace.yaml` above the session's folder or above the file a file tool writes, by the path
  as given and by where its links lead;
- the workspace a worker's folder is bound to, when a nearer file was found first;
- every workspace that a path in the command or the tool's file lies in, wherever the call runs. Each word is tried as a path from the
  session's folder and from each folder the command changes to, and by where its links lead;
- every workspace this session ran in before, also where the call names none of them. Such a one is asked only about its gated
  commands, its team copy, the transcripts and the read of secrets, so the files of a code repository outside every workspace stay free.

The machine keeps the list of those per session. It only grows: the first workspace stays the first, and a `workspace.yaml` that is written or
removed later takes none away. A folder goes on the list when it holds `constitution.md` or `telemetry/events/` as the session first runs in
it, so another tool's folder never does, and one on the list stays there when these are removed. In a second workspace, a command
that the first one gates needs a session and a yes in the first too, however old the second is. A new session that starts in the second
is asked by the second alone.

Each is judged by its own settings, its own open session and its own records, and a refusal by any one stands. So a file
put in a session record, in a checkout or above the workspace can add a refusal and never remove one. A file with neither
`storage:` nor `approvers:` is another tool's and is not asked beside a workspace.

- **A workspace inside another.** Both are asked, so a gated command needs a session open in each. To work in the inner
  one on its own, move it out.
- **One that can't be read refuses.** While the `workspace.yaml` of a workspace with a say is broken, over 64 KB or no plain file, every
  command and write is refused, and the refusal names the file ("How the checks behave"). In a folder with neither `constitution.md` nor
  `telemetry/events/` such a file is another tool's and is passed over. The seeded file is about 12 KB, and the health check warns of a large one.
- **One that gives no answer in time refuses.** Each gets an even share of the time, and one that overruns it gets what is left once the others
  have answered. When it has still not answered, a command or a write is refused with the text of the time limit. A push is refused then where
  `push-proof` or `card-check` is `block`. The checks at the end of a turn, the notes and a worker's marks go on without it.
- **More than 5 folders with such a file** above one call, or more than 6 with those it names: the call is refused. Split the command, or name fewer
  of these folders in it. Leaving some out could leave out the real one.
- **A git worktree of a workspace.** A session has its record open in one checkout of the workspace, the main one or a worktree. Each checkout still asks for its
  gated commands by its own settings and approvers, and takes the session and the typed yes of the other, wherever the call runs. A reply through the ask slot counts only in the
  folder it was asked from.
- **Stop checks, the QA note and the prompt count** go by the folders above the session's folder in the same way. The
  memory index said at the start comes from the nearest one.
- **A worker's marks** (its session, and that its turn ended) go to the workspace that dispatched it, which the binding
  dispatch wrote names. Without a binding they go to every workspace above it.
- **A script** works in the folder it is given.
- **An approver's yes** counts for the workspace that asks, by that workspace's approvers, and the refusal names the workspace.
- **Not covered: a path the text doesn't hold.** A path that a script or a program puts together itself, or that the shell builds
  from a variable set in the same command, a pattern or braces, isn't seen. A workspace the session ran in is then still asked about its gated commands.
- **Not covered: the later ones of a session that ran in many.** Of those a call doesn't touch, the first 5 it ran in are asked.

## What the assistant never writes

The gate hook refuses a session's write to: the declared name and working areas in the machine's config folder, and the
kept name of each clone's team branch there, which it doesn't let a session choose either; the git user name; the ask-a-person records under `.trampo/state/ask/`; the session ledger under `telemetry/events/`;
the runtime's own transcripts (`.jsonl` files under its `projects/` folder, in any case, by a full path or one
relative to the command's working folder), the transcript the hook was handed and the `.jsonl` files beside it
wherever the runtime keeps them; the pins of each sitting's
transcript in the machine's config folder; git's installed hooks, in any repository and wherever this one keeps them.
In one command of the Bash tool that commits the ledger, a word of the message such as `install` or `cp` is not read as a program that writes it. That
holds for `git commit` with a closed, quoted `-m` message, after nothing but `cd`, `git add` and other such commits, on a line with
nothing but plain ASCII, no `$`, backtick, backslash or heredoc and no shell, `eval`, `xargs`, `ssh` or `-c`. A message that itself writes the ledger is refused.
A file tool's path that is not absolute is read the widest way a tool might take it (a leading `@`, `~`, a `file://`
URL, unusual spaces, a path relative to the folder it runs in) before any of these checks, and a path that reads as no one file is refused. These checks run
with or without a workspace, because setup runs before there is one. It refuses a
push that skips git's own hooks, names another git folder or work tree, or sets a variable that moves the runtime's transcript folder or git's own
configuration and programs (`CLAUDE_CONFIG_DIR`, `HOME`, `XDG_CONFIG_HOME`, `GIT_DIR`, `GIT_EXEC_PATH`, any
`GIT_CONFIG` variable), and the hooks' installer run with a home or config folder set on the command. In the workspace's
own repository that covers `git send-pack` and `git http-push`, for which git runs no pre-push hook, an alias to them given
with `-c`, a push with `--git-dir`, `--work-tree`, `GIT_WORK_TREE`, `GIT_COMMON_DIR` or `TRAMPO_PASS_PRE_PUSH`, set
earlier on the line too, and `git config` pointing `core.hooksPath` elsewhere. Unsetting it is refused only where the machine
has its own hooks folder, since git would then run that one. With `--file` the file decides: only the workspace
repository's own is refused. Each command is judged in the folder it runs in, so the same ones on a code repository pass
as before, and so does one in a folder the text doesn't tell. A push that
sets any other variable on its own command line, a proxy or a connection setting for example, is not refused.

A `gated_commands` pattern is tested against every word of each part of the command, with a short list of
exceptions for text that is only recorded or printed: a commit or tag message; the quoted notes handed to the event
script, where that script is the program the part runs (after variable assignments, an optional python and a path) and the part runs no shell, `eval`, `-c`, `xargs` or `ssh`; a heredoc body kept by `cat`, `tee`, a commit or the event script on a line with no pipe; and a part that
only reads or prints (`cat`, `head`, `tail`, `less`, `ls`, `wc`, `diff`, `echo`, `printf`, a search, `git show`,
`git diff`, `git status`, `git log`) and sends its output to no file. A part that redirects its output (`>`, `>>`,
`>|`, onto a quoted name too) or runs `tee` is always tested, the file it writes included, and so is everything on a line that pipes into
a shell or an interpreter. An entry with no pattern gates nothing, and the health check fails on it. The installer, run by a session, does not take the transcript folder from its environment.

## How the checks behave

Each check has a mode under `hooks:` in `workspace.yaml`: `block`, `log` or `off`. A new check starts as `log`: it
writes what it would have refused to `.trampo/state/hook-log.jsonl`, and blocks once its hit rate is known. Inside the gate each check runs on its own:
when one fails with an error, the checks after it still run. What happens then depends on the check (new, stricter than the proven practice):

- **The check for secrets, the ledger, control files or a gated action fails:** a shell command or a write is refused. So is every shell command and write when the gate fails as a
  whole, for example on a module that can't be loaded or a call that can't be read. `Read` and `Grep` go on. The refusal names the check, says that it is a fault of Trampo,
  and what a person does: run the command in a terminal of their own, put the last version back or switch the plugin off ("When a check fails" in
  `docs/wiki/Adopting-it.md`), and report it. With `gate: log` or `gate: off` only a failed check for secrets and a failure of the whole gate refuse.
- **Any other check fails, or a `workspace.yaml` can't be read as settings:** the call goes through without that check, because a failing hook must not stop a session for less.

The end of the turn tells the person once in a session which check failed and how often, outside a workspace too, and the health check lists the failures of the last 7 days. Every
other hook lets the call through when it cannot tell. The one check that refuses when unsure is git's pre-push hook. A gate that ran out of time refuses too, since
nothing was checked: the call can be run again. So does a gate that finds a session's own record in the machine's config folder
over 64 KB or no plain file: the call stays refused until a person has looked (the list below says which records).

The gate also refuses every command and write while what it relies on is there and can't be read: `workspace.yaml`, `slots/`,
`.trampo/state/ask/`, `memory/shared/grants.md`, and in the machine's config folder `sittings/` with this session's own records
and `bound/`. No permission, a folder or a pipe in the file's place, a link into nothing and a read error count. For
`workspace.yaml` so do a file over 65536 bytes, one that isn't UTF-8 and one in which no line is a setting. A file that never was
there is no fault, and neither is a `workspace.yaml` of another tool, in a folder with no `constitution.md` and no
`telemetry/events/`. `workspace.yaml` is one when it is gone while the session's record or a worker's binding names the workspace,
and so is the workspace's folder: a new session works, in the new place if it was moved, and so does making the folder again with its
`workspace.yaml`. That holds also for a clone or a worktree in which the session began and which was removed.
Inside another workspace the session goes on, and that one judges it, when it stood before the session: its `workspace.yaml` and
`constitution.md` are plain files, not links, that nothing changed since. After a pull that changed one of them, a new session is needed.
Not covered: which of the older workspaces it is. The session is judged by the rules of the one it goes on in, and these can be
other rules than those of the folder that is gone. The refusal names the file, says what is wrong and what a
person does in their own terminal, and the session then goes on without a restart. `Read` and `Grep` go on, and the
read of a secret file stays refused, also where `secret-read` is `log` or `off`, since that can't be read either. The end of the turn tells the person once.
The mode of the gate doesn't change this, for the same reason. What a worker's own sandbox hides from it is no fault.

Where one of these is simply away, that looks like a new machine or a workspace without a bridge. So the gate refuses a session's file tool
there, and the plain commands that move, link, remove or overwrite (`mv`, `ln`, `rm`, `cp` onto one file, a redirect), for `sittings/`,
`bound/` and `open-asks/` in the machine's config folder, the files in them, that folder itself, and `.trampo/state/ask/`. No yes opens it: a person
does it in their own terminal. It isn't a wall: a command that copies or removes a whole folder, and a path in a variable or put
together by a program, aren't seen (the list in the next section).

## Every hook is a check against a confused assistant

A hook reads typed text and the session's own records. It stops an assistant that lost track of a rule; it does not
stop one that is trying. Known ways past, all confirmed on the system these hooks were ported from:

- A path in a command counts in its short spelling too: a run of slashes as one, no `/./`, no `x/../`, a path through a link
  into a workspace as where it leads (a relative one from the folder the call runs in), and, on a disk that ignores letter case, the ledger, `.trampo/state/` and the machine's config folder in
  small letters. The command is read as written and then once more with these spellings, and either reading can refuse. Nothing in the command that runs
  changes, and the `://` of an address stays. Not covered: a gated command of the team in other letter case, since a team's pattern reads the
  case as it says, `x/..` after a name with a variable or a pattern, a relative path through a
  link after a `cd` in the same command or with quotes inside it, and a link named alone, with no slash.
- A shell command with a line that ends in a backslash is read both ways: as written, then, when that lets it through, with
  each such line joined to the next. The second reading knows no quotes, comments or heredocs, and it can only add a
  refusal. It may refuse text bash keeps on two lines, such as a quoted note that names a control file. One case passes
  that the text as written refuses: a gated command with its item on the next line (`./send.sh \` and then the item), when
  the item has its yes and the command holds no quote, `#`, backtick, `$`, `<<` or unusual space. PowerShell text and
  code in another language are read only as written.
  What the one-line form of a command gets past a check, its split form may too. A second reading that is not done 10 seconds into the hook is
  dropped, so a very long command that only this reading would refuse goes through.
- A shell command is read once more, as bash and zsh read it, where a check would otherwise take for text something they
  run (new). In that reading a comment ends at its line whatever quotes it holds, a quote in a string, a comment or a heredoc
  opens nothing outside it, and `<<` starts a heredoc only where a shell starts one: not in `${ }`, `$(( ))`, `$[ ]`, an array,
  a string or a comment, not as `<<<`, and not when the `$( )` or the backquotes around it end first. A delimiter ends only
  at a space, a tab, a line break or an operator, so a carriage return belongs to it. bash and zsh differ on `$( )` around a
  heredoc and on `((`: both ways are read. In `[[ ]]` an opener is read as one, though both shells call it a syntax error and
  run nothing. The reading only adds refusals and is dropped when it is not done 10 seconds into the hook. PowerShell text and code in
  another language get none.
  A text given to `bash -c` or `eval` is read this way too, and so is the body of every heredoc, since the shell that gets it
  may stand on another line or behind a variable. Two bodies are left out: one that its own line only stores, prints or
  records (`cat`, `tee`, `git commit`, `git tag`, with no pipe, substitution, shell or `\` at the end on that line), and one that becomes a quoted
  argument (`"$(cat <<'E' ...)"`). So a
  script that a note writes and a later command runs is judged as before this reading.
  Still missed: a read or a write in backquotes inside backquotes; a `cp` onto a control file
  with a comment after it, inside a heredoc or a `bash -c` text; a comment that ends in `\` before a read, in a note that
  `{ cat <<'E' ... }` prints into a shell on a later line; and in bash 3.2 only, what follows a `$( )` in double quotes whose comment holds a quote, or a `"${x:-...}"` that holds one. That bash takes the quote
  for a real one, so it ends the string later than zsh and this reading do: `echo "$(true # '`, then `)"' )"`, then
  `cat .env # '`; and `echo "${x:-'"'}"; cat .env # "`.
- The `secret-read` check refuses a `git commit` that takes text from a secret file (`-F`, `--file`, `-t`, `--template`,
  `--pathspec-from-file`, or `-F - < .env`) or that prints the diff of one it names (`-p .env`, `--dry-run -v .env`) (new). Known ways
  past: the other git commands that print a diff beside their work, such as `git status -v` and `git add -p .env`, since the check
  takes `status`, `add`, `checkout`, `restore` and `reset` for commands that print no content; and a commit that names no such file
  and prints or stores one through git's own configuration (`commit.template`, `commit.verbose`) or a variable.
- The `secret-read` check does not count a secret file's name, nor a line that would list the environment (`set` alone
  on a line), in a note: the body of a closed heredoc with a quoted delimiter of letters, digits and `_`. The whole call
  must be the Bash tool's and have one of these forms (new):
  - `cat` or `tee` with the note, and besides it only `cd`, `cat`, `tee`, `mkdir`, `echo`, `ls` and `true`, joined by `;`,
    `&&` or a new line;
  - the same without `tee` or a `>`, with one `git commit -F -` (or `--file=-`), which may carry `-q`, `--quiet`, `-a`, `-s`,
    `--allow-empty` and `-- <paths>`, or one `git tag -a <name> -F -`, and one note.

  Outside the note stand only plain or quoted words of letters, digits and `_ . / @ % + , : = -`, spaces in quotes, and
  `>` or `>>` with a blank before it. No word there ends in the name of a program the form runs (`bin/ls`).
  In a call of a listed form a read or a listing beside the note is refused, and so is a variable named as a secret that
  a line of the note prints. A name or a listing is left out only when the whole call has such a form, never for a script
  inside it that has one. So a note that names such a file is refused beside a comment that holds a quote
  (`echo hi # it's`), and so is a script with such a comment and note that is handed to a shell, also when nothing runs
  the note. Some texts with a listing that are only written stay refused too, for example one that leaves a quote open
  (`it isn't`) with a line after the note, or one that holds a heredoc itself. Any other call is judged as before, names
  and listings in its notes included, so a text written through `python3 - <<'E'` or given as `-m "$(cat <<'E' ...)"` is
  refused: write it with the runtime's file tool. Known way past: a script that one part of a call writes and that writes
  a second script, both run later in the same call, when a comment in the first holds a quote (`cat <<'X' > y.sh`, then
  `bash y.sh` and `bash x.sh`).
- A command in a `{ }` or `( )` group, a loop, an `if`, a `case`, a function (also one that is only defined), a
  substitution, or after `!`, `time` or `coproc` is read as if it stood alone in the folder it runs in: a `cd` in round
  brackets, a substitution, a pipeline or a `&` ends with it, one in curly brackets, an `if` or a loop stays. Where the
  text can't tell the folder, a check that needs it lets the command through: after branches that end in different
  folders, after a `cd` behind `||`, and for a function's commands when a later `cd` moves. An `if`, a `&&` or a loop
  with a `cd` is read as if it ran once. The agent check does not read a quoted argument this way, so a commit message
  in single quotes that names a command in backticks passes in a worker, and so does a group inside a text given to a
  shell: `bash -c '(launchctl load x)'`. Still missed: a command in a heredoc whose body
  is given to a shell, or in a `case` inside a substitution that is an argument (`cat "$(case a in a) ...;; esac)"`,
  `cat <(case a in a) ...;; esac)`); a control file written in backticks whose last word is the
  file (``x=`echo x > constitution.md` ``), or in a substitution through a variable (`x=$(F=constitution.md; echo x > $F)`); a push piped in backticks or a quoted substitution; and
  zsh's own forms `repeat 3 { }`, `=( )`, `{x}` with no spaces and `if [[ ]] { }`.
- **A `cd` or `pushd` that fails leaves the shell where it was.** When its folder can't be entered at the moment the gate
  looks, what follows is judged in both folders and the stricter answer counts. What only runs when the `cd` worked is not:
  the commands tied to it by `&&`, and those after `|| exit` or `|| { echo ...; exit 1; }` with nothing but `echo` and
  `printf` before the `exit`. Every folder that `..` leaves has to be there too, as in the shell: `cd nope/../sub` fails.
  So a line that makes a folder first (`mkdir x; cd x; ...`), one that relies on `set -e`, `if cd x; then ...; fi`,
  `if ! cd x; then exit 1; fi; ...` and `cd x && a || exit 1; ...` are judged in the first folder too, and so is a `cd`
  over a link where the text and the disk lead to different folders and one of them is missing.
  The refusal names what works: `cd <folder> && ...`, or full paths. Still read as if the `cd` had worked: a folder with
  `$`, a backtick, a pattern or `{` in its name, a `cd` that may not have run (`true || cd sub; ...`,
  `if cd nope; then cd sub; fi; ...`), one in a function that is called, a `cd` with a word too many, a folder removed
  between the look and the run, a line that mixes a folder it makes first with a `cd` that fails, and a line that gives
  `exit`, `echo` or `printf` another meaning first.
- A hook that reads a command is passed by rewording it: quoting, a variable, a wrapper script, a function, command
  substitution, a tool the wiring does not list.
- A shell write that names a control folder without its slash or a file in it passes the gate hook, such as
  `cp a.md .claude/rules` or `mv a.md slots`, and so does one that names the file from inside its folder, such as
  `cd .claude/rules && echo x > n.md`, or that moves a file to the workspace's top by the folder alone (`mv code/.mcp.json .`).
  The pre-push check still refuses the commit.
- A shell write to one of the workspace's own four instruction files passes the gate hook when the text can't tell which
  file it is: a folder in a variable the line does not set to plain text (`"$DIR/CLAUDE.md"`), after any `cd` to a
  variable, after `cd -` or a `cd` that may not have run (`cd x || ...`, `false && cd x; ...`), a name spelled by a
  pattern (`[C]LAUDE.md`, `~+/CLAUDE.md`), a redirect after a `{ }` group that changed folder, or in another language
  that changes folder first. After a `cd` whose path has 4,096 characters or more and stays long without its `./` and
  `sub/..`, such a write is refused by the file's name. A write to another file one of them imports or links to is not
  asked about either, except `constitution.md`. The pre-push check reads the commit, so it refuses every one of the first
  kind and none of the second.
- A control file can still be removed, or moved away, without a yes (issue #215). The pre-push check refuses the commit that
  shares it, except for the ones marked "no commit", which change nothing that git shares:
  - the workspace folder itself, or one above it, renamed or removed by its name (`mv ../ws ../old`, `rm -rf ../ws`), and
    another checkout of the workspace removed whole (no commit);
  - by a plain `git switch <commit>` or `git checkout <commit>`, also with `-b` or `-c`, to a commit that lacks it (no commit). The
    file stays committed in the branch that was left, and the hooks read the team's rules from the team copy. Asking would refuse
    the everyday way back to any branch older than the team's newest skills;
  - by git, in a form the check does not read: `git reset --keep`, and `git checkout -B <branch> <commit>` or
    `git switch -C <branch> <commit>` on the branch you are on, which can leave the file in no branch; `git checkout --no-overlay`, `git switch --orphan`,
    `git stash save`, `pop`, `apply` or `branch`, `git merge`, `pull`, `rebase`, `cherry-pick`, `revert` or `apply`, an alias, `--git-dir` or
    `--work-tree`, a commit or a path in a variable, `git clean -i`, `git clean` with no `-f` where `clean.requireForce` is off, a file an earlier
    command of the same line makes or stages (`git add slots/x && git stash`), and whatever git has not answered in its 2
    seconds. Rarer still: a shortened option (`git reset --har`), a commit named by its text (`:/text`), and a file name with a quote in it.
    A file that was never committed leaves no commit to refuse, and one a stash took is still in the stash;
  - `git rm --cached`, which leaves the file on the disk;
  - `find -delete`, `find -exec rm`, `shred -u`, `rsync --delete`, and a removal in a script or another language;
  - a name spelled with braces (`rm {constitution,x}.md`), a variable (`rm "$PWD/slots/x"`, `for f in slots/*; do rm "$f"`),
    a shell's extended pattern (`!(x)`) or named class (`[[:alpha:]]*`), or git's own pathspec (`:/constitution.md`, or a `*` that crosses folders),
    or with `**` in a shell where it crosses folders;
  - names another program prints for the removal (`ls slots/* | xargs rm`);
  - a control file by the real path of a folder that a link in the workspace leads to (`rm ../shared/slots/x`), which
    is no commit when that folder is outside the workspace;
  - a link of another name that leads to a control folder, by a pattern (`rm l*/x`) or with a slash (`rm -r ls/`);
  - a skills folder that can't be read, moved as a whole, and a pattern followed by more `..` than it has parts;
  - a removal after more than one `git -C`, or in a folder the text doesn't tell (`cd "$X" && rm constitution.md`);
  - the hooks' memory in the machine's config folder, or `.trampo/state/ask/`, by `cp -R`, `rsync`, `ditto`, `tar -C`, `find -delete`,
    `git clean` or a variable (`D=~/.config/trampo; rm -rf $D/sittings`, no commit);
  - the record that a session began on origin's rules, in those ways, by moving the whole checkout to another name, or when a session that
    began elsewhere takes git's records away in the first line it runs there (no commit; the push check refuses a push where git still works);
  - a file under `.trampo/state/` outside `ask/` damaged so that the gate can't read it, which lets the call through (no commit).

  A pattern in quotes, which the shell would take as a plain name, is read as a pattern. One with a part of more than 255
  characters counts as matching every name in its folder. The lines of a heredoc given to a
  program other than `cat`, `tee` or a commit are read as commands, as for a write: pass such a text as a file.
- The stop hook sees files written with a file tool, the session's own ledger, and changed files that one of the
  session's shell commands, as the hook reads it, wrote onto. A file written in a way the reader does not
  recognise is not seen.
- A yes that names a control file and gives the other folder apart from the name (`yes, change AGENTS.md in code/app`,
  `yes, change code/app/ AGENTS.md`) counts as a yes for the workspace's own file.
- A gate check other than the four above that throws lets the call through, and so does a hook the runtime itself stops. A gate whose own first file (`hooks.py` or `intime.py`) can't be
  read by Python, or whose Python is older than 3.11, checks nothing. The gate hook has 15 seconds and answers
  by itself after 13.5, counted from when Python has started: a second process does the check, and the first stops it and
  refuses the call with one line that says to run the same call again. `Read` and `Grep` go through instead, since no gated action,
  control file or push goes through them; what they would print is then not checked for secrets. The same holds for a check the
  system stopped, for example for want of memory. `AT_THE_LIMIT` in `core/scripts/intime.py` decides between refusing and letting through.
  Each such answer is a line with `OutOfTime` in `.trampo/state/hook-log.jsonl`, and the end of the turn tells the person once how
  many there were. The time a check takes grows with the length of a command and not with its square, so 200 KB in any shape measured
  is answered in a few seconds. A ledger is searched whole for the lines a check needs, and only those are read closely: 75 MB
  of ordinary lines adds about a third of a second to a call, 900 MB about four, and 75 MB of lines that all name a subject about twelve. What can still reach the limit: a command of a megabyte or more,
  a slow pattern of the team's own under `gated_commands`, a very large `workspace.yaml` or transcript, a ledger of several GB or
  with very many approvals, tens of thousands of files in `telemetry/events`, a pipe where `workspace.yaml` or one of git's refs should be, slow git.
  A very large file in `agents/`, `slots/`, `proposals/` or `memory/shared/grants.md`, or a pipe in `agents/`, can reach it too, and is refused in time like the rest.
- A session whose every call ends at the limit can't repair the cause itself. A person does, in a terminal of their own. The refusal ends with a
  `find` command that lists every pipe, device and file over 10 MB in the workspace, its git folder and the machine's config folder:
  what doesn't belong there is removed or put back. When the transcript grew, a new session leaves it behind. A call of more than 4 MB is
  refused at the limit whatever its tool, and its log line names no session.
- The small records in the machine's config folder (`sittings/`, `pinned/`, `areas`, `user`, `machine`) are read up to 64 KB. A larger one, or
  one that is no plain file or no text, counts as not there. `machine` is one exception: whatever needs it, such as a claim, ends with a line that names the file and what is wrong with it.
  The other is a session's own record in `sittings/` or `pinned/`, and the one in `bound/` for the checkout the call is made in,
  which is the nearest folder that holds a `.git`; one for a folder above that checkout refuses nobody. When such a record is larger, or a pipe, a device, a folder or a link, shell commands and writes are refused with
  the file's name, and `Read` and `Grep` go through (new). No hook writes over it: a person looks at it in a terminal of their own and
  takes it away, or starts a new session; for `bound/` they dispatch the item again. A record that is missing, that can't be looked at or that is
  broken at an ordinary size refuses nothing. The line in the hook log is written by a process of
  its own after the answer is decided, and is left out when it takes over 0.7 seconds.
- What stays open: whoever can stop the waiting process, with a signal from outside, makes the runtime run the call unchecked. And on a machine so slow that Python needs over a second to start, or to be stopped, the runtime can end the hook first and the call runs unchecked. A
  longer limit in `core/hooks/hooks.json` would leave more room, at the price of a longer wait for each call that reaches it.
- The session hooks keep their modules compiled, one file per module and Python version, in `core/scripts/__pycache__/` of the
  installed plugin (`<module>.<python>.hooks.pyc`). The first hook that needs a module writes its file. Each file starts with a
  check over the module's source, its path and the compiled code, so a changed source, a copied folder or a damaged file is
  compiled again. A file that can't be written or read costs time and changes no answer, and neither does a fault in loading
  `core/scripts/compiled.py`, which does this work. Who can write in that folder can change what the hooks do, as they
  can by editing the scripts beside it, and no gate asks about either.
- The `needs-you` check sends a controller's turn back once when its "Needs you" block says "nothing" while an item of
  the run could start and no worker is at work, by the run's records. The answer is the header's own line, or the first
  line with text after it, and it says nothing when it starts with that word or with "none", which counts the same here
  and below. It passes when that line, or a list right under it, asks something or has a word that says what holds the run, such as "until", "waits", "because" or "paused";
  such a word used for something else passes as well. What follows a blank line is not read. An item is named only when
  dispatch's own checks of the records let it start. One parked while its old worker may still run is named too, and
  dispatch first asks about that worker. The turn passes when a record is missing or holds a line `run.py` did not
  write, when those checks take over a second (many items that are each refused), and when a worker died with its item
  still in a working phase: `run.py state` tells that. An item is also named when `dispatch` would refuse every item because
  of a setting in `workspace.yaml` (`run: ports`, or `credential_env` without probes): these are not looked at. All this on which item
  is named holds for the stall line of `run.py wait` too, and for the line in `run.py state`, except that `state` looks at the
  runtime's session list: it names no item whose worker may still run, and none at all while the worker of an Open or
  parked item, or of one from Intake up to Ready, is seen to run. The worker of an item at Ready or later is not looked at.
- The `needs-you` check also looks at the open `block` lines of a controller's ledger. It sends the turn back once when "Needs you"
  doesn't begin with "nothing" and no ask is open, and when it says "nothing" and no more while one is open, with the command that
  records or clears the ask. The answer for a missing ask and the one for an item that could start both name the form that
  passes, "nothing: W-1 waits for the build".
  An ask written behind "nothing ..." and not recorded isn't noticed. One open ask is enough to pass: **a second ask beside a recorded one isn't noticed**, and an old line that nobody
  cleared hides a new ask. A remark, or a "nothing" in another language, counts as an ask. The turn passes when the session is no run, is a
  worker or an agent, or when reading the ledger takes over a second.
  When a `start`, `block`, `clear` or `end` line of that ledger can't be read, or the file itself, the hook can't tell what is open: no
  turn of that run is sent back for this and no sign is left, without a word, until a person repairs the line. The health check
  names it, and the coordinator's lists name a damaged ledger in their first line.
- When such a turn passes, the hook writes the run's open asks, up to the newest 64, in a sign for the coordinator, `.trampo/state/proof/asks/<session>`:
  the key of each and its words from the ledger, masked and cut at 160 characters. It writes only when they changed. With no ask on
  the ledger the sign holds the words of "Needs you" under a key `say-...`, once for the same words. One file per session, the
  newest 50, readable by its owner only. The close of the session removes it. It is never counted as an ask and never a yes.
  A worker's sandbox can't write there, and the hook writes none for a worker. The gate refuses the shell writes it can see from
  a session with no sandbox, and no more than that: such a session can plant a sign by a way the gate does not see. The reader
  also leaves out a session marked as a worker's and one whose transcript this machine has not on record.
- The check at the end of a turn for unshared work ends by itself after 15 seconds, or after 18 when a step can't be interrupted,
  before the runtime stops it at 20, and the `needs-you` check ends after 9 of its 10. The
  turn then ends unchecked, and a `sync-gate` or `needs-you` line with `OutOfTime` stands in `.trampo/state/hook-log.jsonl`. Where several workspaces have a
  say, each gets a share of that time, and one that overruns it is logged as `workspace`. It reads each
  shell command of the session once, however many files changed. Git's pre-push hook has no limit: git waits for it and sends nothing before it answers.
- Under Python 3.10 and older the gate can't load, so no gate asks and no secret file is guarded. The person is told once a session,
  at their first prompt. A background worker has nobody to tell, so dispatch and an agent's tick start none there.
  The pre-push hook refuses every push under any Python before 3.12
  ([what is supported](../../docs/supported.md)).
- Setup reads the founding yes only from the transcript the session start pinned for its sitting. Anything that can
  run the hook with a payload of its own before that sitting's first hook ran could pin a file of its own choosing; the
  pin stays once made, and a later path replaces it only from a folder no session writes to.
- A recorded yes counts for a merge, an owner's validation, a close without QA or a gated slot call by one rule (new), `line_problem` in
  `core/scripts/approval.py`. A typed one counts when a transcript of its sitting on this machine, in any project folder of the
  runtime, holds a message a person typed with its text and time that says yes to its subject. A record that carries a commit counts only when that message
  names the commit for that act, and a merge record always needs one. The runtime's folders are the ones it named to the hooks of this workspace, kept in
  `.trampo/state/proof/transcripts` (the last 20): a reader takes none from its environment, and a person with two config folders goes on in both. A
  folder that no hook here has seen yet is seen at the next session start. A grant's record counts while a grant with its title stands for that gate. With no transcript of that sitting here it counts when
  the line stands in the team's shared copy, or on `storage: files`. A reply through the ask slot counts by its bridge record, or in the same way when that
  record and the transcript are both elsewhere. A transcript that is there and can't be read is named, and the line doesn't count. The refusal says why, and an approver
  types the yes again. So a yes whose transcript was deleted before it was shared is typed again.
  What stays open: a line that somebody shared, or one on a shared folder, whose conversation isn't on this machine is taken at its word; what was
  shared stands in the team's history. A yes that no gate used yet and that names a subject and no act can stand behind
  hand-made lines without the mark for several gates, until the hook records its first gate. That opens gated slot calls inside a script, never
  a merge, a validation or a close without QA; only the outside system's own permissions stop it. A grant's line is read against the grant's title and gate, and not again against its scope and
  holder. The list of folders, the time of the first hook and the record of a yes's first gate are files on the machine like the transcripts below. The
  hook can't tell who started it: a session that runs `hooks.py` itself, with a payload it wrote, adds a folder of its own to the list, and a yes made up there counts.
  Removing a ledger file is not seen, and it takes away the marks that a yes was used.
- The transcript and the bridge records a yes is read from are ordinary files on the machine, and so is git's hook
  file with the transcript folder written in it. The guard on them is a hook that reads commands: a folder copied
  or moved into place, a path reached after a `cd`, and a write from another language all get past it.
- A no typed while a call is running is seen only once the runtime delivers it, when that call ends. A gated call
  that was already let through is not stopped by it: a person interrupts the turn for that.
- A machine where no session has run has no pre-push hook, and a person can skip it.
- The pre-push hook runs in git's own push from a repository where a session start installed it, and nowhere else. The
  gate hook refuses the plain forms of a push that skips it, written out in a folder the text tells. These get past both:
  - `git send-pack`, or `git config core.hooksPath <folder>` and a push after it, in a folder the text doesn't tell:
    `cd "$DIR" && git send-pack ...`, `git -C "$DIR"`, after `cd -` or `popd`, or after a `cd` that may not have run;
  - the hooks folder moved in another way: the `core` section removed, or a config file outside the repository written
    with `--file`;
  - an alias stored earlier that runs `git send-pack`, a program name built at run time, and a script or another
    language that pushes;
  - a push from another clone of the workspace, where no session has run, or one told of a copy of its git folder from
    anywhere but the workspace's top folder;
  - a hook file made not executable;
  - a change on the remote's side: a remote that is a folder on this machine or a host the account can log in to
    (a fetch or a ref written there, `git receive-pack` run by hand), a bundle fetched there, and the code host's own page
    or interface;
  - a remote helper (`git remote-https`) driven by hand, and a program with its own git that runs no hooks.

  `git svn dcommit` and `git p4 submit` run no pre-push hook either. They send to another system and don't move the
  team branch. The backstop for all of these is the branch rule on the code host.
- One repository has one push check. It asks the workspace the last session started in, and each other one a session
  started in, or below, while that folder still holds a `workspace.yaml`, one that cannot be read included. A refusal by
  any stands, so the order of the session starts does not matter. A refusal by another than the last one says whose it
  is. If that folder is no workspace, a person removes its file and the next push no longer asks it.
- A file removed on disk alone does not end that while the team branch still holds it, so the workspace's own check stays
  on. A person removes a file that does not belong from the team branch too. One gap stays open: a folder that is gone or
  renamed is not asked until a session starts in it again.
- The hook is installed only in the workspace repository's own hooks folder. A repository whose own `core.hooksPath`
  a person set to another folder gets no hook until they unset it, and the session start says so.
- After the install, at the session start too, and in the health check, git is asked which pre-push hook it would run (new). When that isn't
  the one in the repository's own hooks folder, for example because `core.hooksPath` is empty or names a folder of another tool, the text says
  which one runs or that none does, and what a person does. A session that starts in a linked worktree asks the same. Where the check isn't in place yet, it
  puts it in for the main folder, since a worktree can be removed; one that is there it leaves alone. When the main folder holds no `workspace.yaml`, on
  another branch for example, nothing is put in, and the session start and the health check say so.
  A hook of another folder that calls Trampo's is told too, since git's answer doesn't show that. Nothing is repaired and no push is refused. The health check says nothing where
  that folder just has no pre-push hook yet and the next session start puts it in. A setting given to one push alone isn't seen.
- Where git runs another hook first and that hook keeps the pushed refs to itself, the check has nothing to judge and the
  push goes on. It then says that it judged nothing, which hook runs first and what puts the check first: a command a
  person pastes, or to push without the `core.hooksPath` setting given to that push. This stays a gap: it is told, not
  refused. A closed input without the mark a chained hook gets is refused, as is the terminal as input.

So each gated action names a **backstop outside the hook**, under `backstops:` in `workspace.yaml`. Setup asks for
one per gate, and the health check warns while one is missing.

| Gated action | What the product ships as the check | The backstop a team must hold outside it |
| --- | --- | --- |
| A team's gated command | gate hook | a credential the assistant's account does not hold, or the other system's own approval step |
| A control-file change reaching the team branch | gate hook, then the pre-push hook | a branch rule on the code host: required review, no direct push |
| A yes through the ask-a-person slot | gate hook reads the slot's records | the slot reports who answered from the tool's account data, and its records are kept where sessions cannot write, when the tool allows |
| A file change outside the workspace | gate hook, when turned on | file permissions, or review before a change takes effect |
| Sharing every turn | stop hook | a periodic check outside any session that reports unshared files |
| A push that skips the hooks | gate hook | the same branch rule |
| A change to the team copy the hooks read | gate hook | origin's protected branch, which takes changes only through review |
