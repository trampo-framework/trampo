# Security model

Read this first: **every hook is a check against a confused assistant, not a wall.** A hook stops an assistant
that lost track of a rule. It does not stop one that is trying, and it does not stop a determined person. The real
control for each gated action is a backstop outside the hook, and the team must hold it.

The source for this page is `core/protocols/gates.md`.

## Trust boundaries

The diagram answers: what can the assistant reach, what can only a person change, and where is the real control?

```mermaid
flowchart TD
  subgraph session["Inside a session: the assistant acts here"]
    assistant["Assistant"]
    gate["Gate hook<br/>lets a call through when unsure,<br/>refuses when out of time, when it can't read<br/>its rules or when an important check fails"]
  end
  subgraph clone["The workspace repository on one machine"]
    control["Control files<br/>approvers, gates, grants, slots"]
    prepush["Pre-push hook<br/>refuses when unsure"]
  end
  subgraph shared["The team's shared copy"]
    branch["Team branch<br/>the copy that counts"]
  end
  subgraph people["Outside, held by people"]
    approver["Approver"]
    backstop["Backstop<br/>a credential not held, a branch rule"]
  end
  assistant --> gate
  gate -->|"waits for a yes"| control
  approver -->|"typed yes"| gate
  control --> prepush
  prepush -->|"needs an Approved-by line"| branch
  backstop -->|"stands behind"| branch
  branch -->|"approvers, gates and grants are read from here"| gate
```

## Who can approve

- The team lists its approvers under `approvers:` in `workspace.yaml`.
- The list is read from the team's shared copy (origin's branch on git). A local edit adding oneself counts for
  nothing until it has been approved and shared.
- Which branch that is, is kept on each machine for each clone, outside the checkout, and taken the first time from origin. So
  neither an edit of `branch:` or `storage:` nor a branch someone checks out decides whose list counts. When it can't be told, no
  approver counts, a push is refused, and a person chooses with `prepush.py branch <workspace> <name>` in their own terminal. The team changes its branch by an approver's yes to the new `branch:` line, pushed to
  the team branch of today before the new branch is pushed (`core/protocols/gates.md`, "Changing the team branch").
- On git the person at the keyboard is the git user name. On a shared folder it is a name the person declared by
  hand in the machine's config folder. Both are declared, never proven: there are no signatures.
- An agent is never an approver. The health check fails a name that is both.

## How a yes is given

Three things open a gate. The gate hook refuses a session's write to the transcript and to the ask slot's records,
and a grant is written only on an approver's yes. That refusal is a guard that reads commands, not a wall: see
Known limits.

1. **A typed yes.** A message a person typed in this session that names the subject and agrees. A message with a
   refusal or a condition is a no, and the subject's own name is not read as either. The agreeing sentence opens with its yes,
   and a question or a quoted text never agrees. With `window_yes: on` in `workspace.yaml` (new, off by default) the line a refusal prints may be typed in another window of the same workspace on that machine, and opens that one call once within 24 hours. It counts from the runtime's remote control too, so whoever holds the person's unlocked phone or can use their account can approve. Pasted text with no mark that it is one is still read as typed. When in doubt it is a no. It counts only when the person at the keyboard is an
   approver.
   A message typed while the assistant is working counts once it is delivered, placed by when it was typed.
   A yes typed that way must name the subject.
2. **A bare yes through the ask slot.** The reply must be the approver's latest on an ask for the same subject,
   not withdrawn, and a bare yes. A yes with a condition is a new question.
3. **A standing grant.** See below.

The hook reads a yes at the first try of the gated action, not when the yes arrives, and only then writes an `approve`
line to the ledger with a hash of the message it read. An unanswered ask is a no.

**One yes opens one gate for each subject.** The first gated act that uses a yes decides which gate. Another gate asks again, unless the yes names it by its
full name. The same gate opens again on the same yes, also with another option or text: that is a limit. So is a lost record: when a ledger file
can't be read, or its newest lines are gone before they were committed (`git stash`, `git reset --hard`), the same yes can open another gate. Whoever acts on
the record later asks the same of its message; a record from before this rule counts as it did, while one that an older version
still writes afterwards needs the words "validate" or "without QA" for those two gates. See "One yes opens one gate" in `core/protocols/gates.md`.

## What is gated

- **The team's gated commands.** `gated_commands:` in `workspace.yaml` maps a plain name to a pattern over the
  words of a shell command. A matching command waits for a yes.
- **A command that types into another window.** A line that a program types into another session's window looks like a person's in the
  record. Setup gives a new workspace a gate on the plain forms of the common commands that do it. Other forms and a script pass, and
  afterwards nothing tells the two apart; `core/protocols/gates.md`, "What is gated", names the limits.
- **Control files.** `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md` and `.claude/CLAUDE.md` at the top of the workspace, `workspace.yaml`, `constitution.md`, `memory/shared/grants.md`,
  `memory/shared/approval-gates.md`, `.claude/settings.json`, `.claude/settings.local.json`, `.mcp.json`, `.claude/launch.json`, and everything
  under `slots/`, `agents/`, `findings/`, `.claude/hooks/`, `.claude/agents/`, `.claude/commands/`,
  `.claude/workflows/`, `.claude/rules/`, `.claude/output-styles/` and `.claude/skills/`.
  They decide what the assistant may do, what every session is told, or what the runtime starts. A shell write that names
  one of the added files (`.mcp.json`, `.claude/rules/` and the like) also waits in a code repository, where the file tool writes it freely. These four instruction files anywhere else, such as in a code repository, are ordinary files, and a yes naming
  one by its path (`code/app/AGENTS.md`) does not open the workspace's own; that holds for every control file, and the refusal
  then names the short line to ask for. `modes/` is
  not on the list: a team edits directly what it adds to the working instructions. Trampo's own texts are in the plugin's folder, where a worker's
  sandbox and file tools write nothing. The gate asks for no yes there, as it asked for none on the copies in `modes/`. The assistant writes a control file only on an
  approver's yes that names it. A file at the workspace root is named by its name (`workspace.yaml`). The settings
  files are named as `.claude/settings.json` and `.claude/settings.local.json`. A file in a control folder (`slots/`,
  `agents/`, `findings/`, `.claude/hooks/`, `.claude/agents/`, `.claude/commands/`, `.claude/workflows/`,
  `.claude/rules/`, `.claude/output-styles/`) is named by its path (`slots/ask`), and the yes opens that one file. The folder's
  name does not count. A skill is named as `skills/<name>`.
  One command that copies a program out of `slots/` and edits only the copy can be refused as a change to that program, since
  the check can't tell which file a script writes. Copy it in a call of its own, then edit the copy: neither needs a yes.
  The refusal says so when the command holds such a `cp` and is no longer than 10,000 characters.
  For the same reason a script whose text only names a control file, such as a note written from Python, is refused. When the whole
  call is one Python script of at most 10,000 characters, the refusal says to write that text with the file tool. A script that changes one control file and compares a value with the path of
  another counts as changing both: change the one with the file tool.
- **Removing a control file or moving it away** waits for the same yes as writing it: with `rm`, `rmdir`, `unlink`, `mv`,
  `git rm` or `git mv`, by its name, with the folder that holds it (also as `.` inside it) or by a pattern that matches
  it. Several need one command and one yes each, and a person takes a whole control folder away. The same goes for `git clean -f`, `git reset --hard`,
  `git restore`, `git stash` and a forced `git checkout` or `git switch` when git, asked with a dry run or a comparison, says that a
  control file would go. When several would go together, a person runs the command. A plain switch to another branch asks nothing.
- **Outside the workspace, when the team turns it on.** With `outside: ask-first`, a file tool's write outside the
  workspace, the temp folder and the declared working areas waits for a yes. Off by default.
- **The team copy.** On git the hooks read the team's rules from `refs/remotes/origin/<branch>`, named in full and
  with git's replace objects off. A command that moves that ref or changes where it comes from (a ref named
  `origin/...` or under `refs/remotes/` or `refs/replace/`, `git replace`, a change to a remote or to the `remote.*`,
  `branch.*.remote`, `branch.*.merge` or `url.*` settings, a fetch into a named ref, a write into the git folder's
  refs or config) waits for an approver's yes naming `team copy`. So does one of Trampo's own scripts with a variable
  set for it that leads git to another repository, settings, server or program, and the scripts leave out most such
  variables that they are started with. These are rails on one machine, and a script or
  another language passes them. Behind them, the backstop for the team copy is origin's own protection: a protected
  branch that takes changes only through review, which setup tells a team to turn on.

On git a control-file change also needs an `Approved-by:` line on its commit, tied to a recorded yes. The pre-push hook
refuses a control-file change headed for the team branch without it. A yes for a control file lasts 24 hours, at the gate
and for the time its commit was written. One yes covers one commit. A yes is the typed
message or the reply its record points to, with its gate and its subject, so a copy of a used record under a new id is
refused, from any clone. Which yes was used is read from the whole history, in git's own objects: no git setting, work
tree, current folder, graft or replace ref of the person who pushes brings one back, and a shallow clone has to fetch
the rest first. That holds for a push the check runs on. One that skips the check meets only the gate hook and the
branch rule on the code host. The same words typed again later are a new yes. A record that is new to the team's copy
must carry the text and the time of a message in the transcript, and a record a commit cites may not leave the ledger
or change in it.

Every commit in the push is read, the first commit of a merged branch included, and so is every kind of change: a
deletion, a rename, a file mode, a link or a submodule in place of a file or of a whole control folder. A name counts in
any letter case and with any characters in it. After a push the check allows, each control file reads as the team last
shared it, or as an approver said yes to in a commit that already had the team's last change to that file in its history.
Names that differ only in the case of the letters a to z count as one file here, since a clone on a disk that ignores case
holds only one of them. What is left: names that such a disk takes for one by any other letter (`É` and `é`, or the long
`ſ` and `s`) each count as a file of their own, so an approved change to one can come in beside a later change to the
other. And when the team's copy already holds two spellings, a change to one needs a yes and says nothing about the other,
so after an approved deletion of one, such a clone reads the other in its place.
So a merge needs its own yes when its version is in no parent, or when it replaces what the team reads now by a version
written without it: an approver the team removed doesn't come back through an edit approved on a branch that had not seen
the removal. A merge needs none for bringing in approved changes, or for settling a conflict with the team's version,
also when the team changes the file again before the push.

A branch whose name differs from the team branch only in letter case, any letter's, or in how an accent is stored may
be the same branch to the remote, and the check can't see the remote's disk. A push that creates or deletes such a
branch is refused. One that updates it is checked as a push to the team branch, against the team's copy as this clone
last fetched it. So once the team changes a control file, that branch has to take the team branch in before its next
push, and it can still undo a control-file change that the clone has not fetched.

A push to another branch is checked against what that branch is on the remote now, when its `workspace.yaml` there names it as the team
branch. When this clone does not hold that commit, the push is refused until it is fetched.

Known limits: a copy that reached the team branch before this rule, or past the hook, with another time or none cannot
be told from a second message.

While owner validation is on, a run's item moves past Owner review only on an approver's "Yes, validate <review>", or "Yes, validate <item>" when it has no review request. A merge made on the code host is recorded without it, and the record says so.
A merge yes, and an owner's validation, name a commit only as "merge <review> at <head>" or "validate <review> at <head>", in the sentence with the yes.
A merge yes is used once for each review it names. It counts as used by the message's hash or the reply's id, the gate
and the review, in any letter case, so a copy of a used record opens no second merge because its time, session or
approver was changed. The same words typed again are no new yes, whoever types them: the refused merge asks for other
words, such as the full head commit. A yes is used up when the code host reports the merge done, not when it refuses or
fails. Whoever acts on a recorded yes (a merge, an owner's validation, a close without QA, a gated slot call) reads it against the
conversation it came from: a message a person typed with that text and time, which says yes to that subject and, for a merge or where the record
carries a commit, names that act and commit. The conversation is looked for only in folders the runtime named to the workspace's hooks, whatever the environment
of the command says. A session that runs the hook program itself with a payload it wrote can add a folder of its own, and this is not stopped. A record that points to a standing grant counts while that grant stands for the gate. On a machine without
that conversation a record counts when it stands in the team's shared copy, so a merge also runs there. A record that somebody shared, or one
on a shared folder (`storage: files`), whose conversation isn't on this machine is taken at its word; what was shared stands in the team's
history. A record that does not count opens nothing, and the refusal says why and asks for the yes again. Taking a ledger file away is not
seen, and with it goes the mark that a yes was used. These
still pass: a used record copied under the id of the line that records its use, which hides that use because the
first of two lines with one id counts; a copy of a record whose use this clone has not received; one message for a review
written in two ways that differ in more than letter case, such as `#R1` and `R1`, on a code host that takes both; and
two merges of one review started at the same moment, which both reach the code host. What stands before the first is the gate hook, which keeps a session from
writing the ledger.

The text of the change is not bound to the yes. The branch rule on the code host is what stands behind that.

## The never list

No grant opens these: approving or granting, and changing the gates, approvers, agents, grants, slots, hooks,
settings or core rules. A grant that names one stands for nothing, and the health check fails it. A person does
them, through a change an approver said yes to by name.

The push hook refuses a commit that makes such a change without that yes. Behind it, the agents monitor reads every
commit on the team branch, whatever author it names, and tells a person once of any that changed a control file without
the yes the hook accepts, and of any whose changed paths git cannot list. So a change pushed from a machine without the
hook, or with it off, is seen within a tick. A person reverts it or approves it by name. `agent.py monitor <name>
--dry-run` prints it as `would tell:`. The monitor counts a used yes by its record's id alone, so that commits already
on the branch stay valid: it does not tell of a commit that cites a copied record. In a shallow clone it knows only the
uses in the commits that clone holds. It does not look at the age of a yes, so it does not tell of a commit written more than
24 hours after the yes it cites, which the push hook refuses. It always tells of a merged commit with no parent that holds a control file, since
nothing there says who the approvers were. It does not tell of a merge that settled a conflict by keeping one side whole,
since the history does not say which side was the team's.

The gate hook also refuses a session's write to: the declared name and working areas in the machine's config
folder, the git user name, the ask slot's records, the session ledger, the runtime's own transcripts (the one the
hook was handed, and the runtime's transcript folder), the pin that ties a sitting to its transcript, and git's
installed hooks. A word such as `install` in the plain quoted message of a `git commit -m` that names the ledger is not read as a
program that writes it, in one command of the Bash tool. A file tool's path that is not absolute is read the widest way a tool might take it (a leading `@`,
`~`, a `file://` URL) before any of these checks.

## Standing grants

A standing grant is a written entry in `memory/shared/grants.md` that opens a gate later without a new yes.

- An approver decides it. The assistant drafts it and writes it only on that approver's typed yes naming the file.
- Gate, scope and holder are required. Target, ceiling, expiry and review date are optional.
- A ceiling is the most uses over the grant's whole life, a whole number above zero. Each gated command on a line counts as one, and is
  on record before it runs. At the ceiling, or when a ledger cannot be read, the grant opens nothing. A loop or a script on the line counts
  once, but the slot runner makes one slot call for each use on record, and a use in another copy counts only when that copy has shared its ledger.
- The holder is a way of working (a kind of session such as `triage`), one session id, an agent's name, or `any`.
  A holder should not name a person. The code does not refuse it: a holder is matched against the git user name,
  so a person's name there would work.
- Strong actions are named by their effect (send outside the team, publish, change live data, delete data, release,
  create a tracker item), in one list in `approval.py`, and read from the gate's name. A strong action can be granted
  only with a `Target:` naming the exact target and a holder that is not `any`. A gate whose name does not say its
  effect is made strong by listing it under `strong_gates:`.
- The health check asks for a review of any grant with no ceiling and no expiry after `grants.review_days`
  (90 in the seed).

**A grant for merging** (new). An approver can let the controller of one run merge its finished work without a typed yes each time.
The entry names the run, its repositories, an end at most 14 days after its own date and the most merges. Each merge still
needs proof: nothing missing at `run.py confirm`, every check passed and another session's review at the newest commit, no open finding,
a grade that is not Red. All of it is judged at one commit, and holds for every item behind the review request. A typed yes stays needed for a change to control files, hooks, gates, slots or grants, for a
migration or a step on production data, for an item its owner has not validated at that commit ("Yes, validate <review> at <head>"), and where a merge releases to production.
While the product holds no production data, the approver may write `Data-paths: none`, and a migration then needs no typed yes. Once it does, the
approver writes the paths. The entry lasts at most 14 days, so the answer is given anew each time, and no script checks whether it is true. What cannot be read counts
as missing. The team's branch is fetched and the entry read again right before the merge, so a removed entry ends at once.
Each use is written to the ledger first, so a killed call counts.

What it does not prove: that the calling session is the one that dispatched the workers (any session of a person that opens the run counts, and so
does a helper inside the controller's session), that a person gave the item its colour, or that the entry's answers are right. Two copies of the
workspace that have not shared their ledgers can together go over the ceiling. The branch rule on the code host stands behind all of it. The
whole list is in `core/protocols/gates.md`, "Merging under a grant".

## Where the hooks live

- The session hooks (the gate, the prompt counter, the start steps, the stop checks) come with the trampo plugin.
- The session hooks keep their modules compiled in the plugin's own folder, `core/scripts/__pycache__/*.hooks.pyc`, so that a
  tool call doesn't wait for that work. A file is used only when its check over the source, its path and the compiled code fits, and else the
  source is compiled as if there were no file. The check finds a change or damage, not a forger: who can write in
  that folder can edit the scripts too, and Python reads its own compiled files from there as well. The gate doesn't guard
  the installed scripts, nor these files. A plugin installed read-only, or by an administrator, closes both; the hooks then
  compile on each call, unless whoever installed it runs a hook there once.
- Git's hooks are installed by a session start, inside the workspace repository's own `.git/hooks` folder. Nothing
  outside the repository is written.
- The install writes `pre-push` and `prepare-commit-msg`. A hook already there is renamed to `<name>.next` and
  still runs after the installed one. What is no file there (a pipe, a socket, a device, a folder or a dead link) is never
  opened: it is renamed to the first free name of `<name>.aside`, `<name>.aside.2` and so on, never runs, and the person
  is told. When it can't be moved, the person is told that too, and the other hook is still put in.
- The installed hooks start Python isolated and in UTF-8: `PYTHONPATH`, `PYTHONHOME` and modules in the current folder have
  no say in them.
- Each session start installs its own version's hooks, also over those of a newer one. When the pre-push check in place was
  another install's, the step says so in one line for the person: the version and folder that were there, those that are
  there now, and how to put the other one back. It says when that folder is gone or its version can't be read. The same
  folder and a first install say nothing. Versions up to 0.13.0 replace it in silence, so while two installs stand side by
  side, start every session with the one you mean to keep.
- A refusal of the pre-push check names the version and the folder of the check that refused.
- Before it runs a chained hook, the pre-push hook sets `TRAMPO_PASS_PRE_PUSH`. A pre-push hook that finds it set does
  the whole check and runs no chained hook, so nothing calls itself without end. Setting it by hand skips the chained
  hooks, and the check only where another hook runs first and closes the input of ours. A chained hook may call back
  from a folder that is in no repository: the push is then judged as the workspace's own. One that closed its input
  hands over no refs, so that second run has nothing to judge: git handed them to the first run, which judged them. With
  the terminal as input the check refuses the push, marked or not, and so it does with a closed input and no mark.
- An empty input, or a closed one with the mark set, reads as a push of nothing, and the push goes on. That is a gap
  where git runs another hook first, such as a machine-wide one set after the install, and that hook keeps the refs to
  itself: the push goes unchecked. The check then says on the terminal that it judged nothing, which hook runs first,
  and what puts the check first: a command to paste (`prepush.py install <workspace>`; a session start does the same,
  and a repository that sets its own `core.hooksPath` unsets it first), or to push without the `core.hooksPath` setting
  given to that one push. It says so too when that hook passes its input on and nothing is new, since the two look the
  same. When the check runs first it says nothing, and when git can't tell which hook it runs, or takes over 5 seconds,
  it says nothing either (issue #254). It is silent too for a push from a linked worktree whose own or relative
  `core.hooksPath` runs another hook, since it asks git from the workspace's folder.
- A push is the workspace's own when git's answer says so or when the hook runs in the workspace's top folder. So a push
  told of a copy of the git folder is checked from there too. From a linked worktree or any other folder it is not.
- Where the machine's git config names one hooks folder for every repository, that folder is left as it is. The
  install sets the repository's own local hooks-path setting to its `.git/hooks` folder and writes pass-through
  stubs there, so the machine's hooks still run for the workspace.
- A repository whose own hooks-path setting a person pointed at another folder gets no hook until they unset it.
  The session start says so.
- Each check has a mode under `hooks:` in `workspace.yaml`: `block`, `log` or `off`.
- The `secret-read` check (block in the seed) refuses a shell command, file read or search whose text would print a
  `.env` file (all but `.env.example` and `.env.sample`), a runtime or user settings file, a worker's settings file, a
  bare environment dump (`env`, `printenv`, `set`, `export -p`) or a variable whose name says it holds a secret. The
  way around is one named non-secret key, or the output piped through `core/scripts/mask.py`. A jq key path may
  carry integer indexes (`.a.b[0]`, `.a[-1]`), and every named key in it is still checked; a jq option that takes a
  value before the filter (`-L`, `--arg`, `--indent`, an unknown long option) sends the call to the whole-text check.
  A shell grep or rg is also refused when it reaches a secret file its text does not name: through a link it names,
  or in a folder a recursive search walks. The walk starts for grep spelled `-r`, `-R`, `--recursive`,
  `--dereference-recursive`, `-d recurse`, `-drecurse` or `--directories=recurse` (and `--directories recurse`), and
  follows links for `-R` and `--dereference-recursive`; rg always walks, and counts a hidden file only with
  `--hidden`, `-.`, or `-u` given twice (`-uu`, `-u -u`, `--unrestricted` twice). rg's `-L` follows links and prints
  matches, so it is not read as grep's quiet `-L`. The walk, and nothing else, leaves out a worker's settings file in
  which it finds none, whichever version wrote it: `sessions/<run>/workers/<item>.settings.json` in a workspace, a regular
  file of at most 256 KiB, with no second hard link and no link between it and the folder the search starts at (a search
  that starts at a link to the folder is judged at the real folder, so it passes). Its variables may only be Trampo's own, each in its expected form (the
  port block, `TRAMPO_WORKER`, the two cache folders and git's rebase setting). Beside them it may only hold `permissions`
  with deny rules, `worktree`, `crossSessionInbound`, `claudeMdExcludes`, and in `sandbox` switches, paths, hosts, sockets
  and the names of denied variables. No text may be
  longer than 1,000 characters, and a pattern search must find no common secret shape in any: a name such as `token`,
  `password` or `access_key` or such a flag with a value after it, a login (`-u me:pw`, `me:pw@host`), an authorization
  header, or the known start of an issued token. So a search prints a deny rule, a path or a host the team wrote. What is
  still missed there is a secret with no known shape and no telling name before it, such as `Bash(send abc123*)`. A file with any other variable
  (`run: credential_env`), an ask rule, a hook, a helper, a server or any other key counts as secret. So does one that
  can't be read, and any `*.settings.json` in another place. Reading a worker's file by name stays refused, and no
  worker's sandbox opens one. The refusal of a folder search names a `git grep` for the files git
  tracks, with three patterns that leave out names starting with a dot, what lies in such folders, and every `.json`
  file, since the check does not look at which files `git grep` reads. When a line changes folder (`cd`, `chdir`, `pushd`, `popd`, also in a
  `( )` or `{ }` group, a loop, a function, `eval`, a substitution or a `bash -c`), each command after the change is judged
  in the start folder and in every folder the change may lead to, whether or not the shell is still there. A recursive
  search after a change to a folder the text does not tell (`cd "$X"`, `cd $(...)`, a first `cd -`) is refused, and so is a
  search on a line with more than 16 folders or 1000 commands to judge. A refusal of a search is lifted for one shape only,
  matched whole: one `grep`, `egrep` or `fgrep` with literal words, after nothing, after `cd <existing folder> &&` or after
  `cd "$(git rev-parse --show-toplevel)" &&` spelled exactly so, then nothing
  or `head`, `tail`, `wc`, `sort`, `uniq`, `cut` or `grep`, none with a file of its own, with no redirect but `2>/dev/null` and
  `2>&1`. An `echo` of plain or quoted words with nothing for the shell to work out may stand before or after it. The refusal of a
  search with an `--include` says when one counts. For the second `cd` the check
  asks git itself for the top folder, waits at most 2 seconds, and never runs text from the line; with no answer, as
  outside a repository, the search stays refused. One pair of brackets around the whole line, `(cd <folder> && <search>)`,
  changes nothing: it is judged as the line inside. After the `cd`, it runs when no
  secret file is under what it reads, `node_modules` and `.git` included, whatever the start folder holds. With
  `--include=<pattern>` it runs beside secret files when no pattern takes the name of one: a pattern is a literal name, or
  `*` and a literal ending. With `;` or a new line in place of the `&&` the `cd` may fail, so such a search is let through
  only with an `--include`, and only when it passes in the start folder too. Only `-r` recurses there, since `-R` and the macOS `-S` follow links. A Grep glob is refused when it names a `.env` or settings file
  (`settings.local.json`, `*.settings.json`), and is otherwise matched against `.env` files only, so a broad glob such
  as `*.json` can reach a settings file; a Read or shell command naming one is still refused. Trampo's own check of a yes may
  name one, since it prints nothing of any file: `python3 -B <core>/scripts/approval.py check <file> "<the person's words>"`,
  as the whole `command` of the Bash tool, with `python3` or `python3.<digits>` and the words as one quoted argument that
  holds nothing for the shell to work out (in double quotes no `$`, backtick, backslash or `!`). The line holds no line
  break, no control character and no space but the plain one, so words of several lines are refused as before. Every other
  tool and language, a script of that name in another folder and one whose name starts with `-` are judged like any other
  program. A command substitution
  inside a heredoc body that is data (a quoted delimiter, fed to `cat`, `tee` or a commit message, on a line where
  nothing else runs text) is not read as one, since bash never expands it. A secret file's name does not count in a note,
  a heredoc in one of the listed forms below. It reads the call's text, never its output,
  so it narrows the commonest leaks and is not a sandbox: a program that reads the file itself, or a variable whose
  name says nothing, gets past it.
- What stops a read the `secret-read` check lets through: in a person's own session, nothing from Trampo, since that
  session runs with no sandbox Trampo sets. A worker and a read worker cannot open the workspace's secret files at all,
  however a command spells them (new). The settings dispatch writes deny reading them in two layers:
  `sandbox.filesystem.denyRead` stops every program the worker's shell starts, and `Read(...)` rules under
  `permissions.deny` stop the runtime's own Read tool, which the sandbox does not cover (Grep and Glob honour those
  rules on a best-effort basis). The files are the ones the check names: `.env` and `.env.<anything>`, `*.settings.json`,
  and `settings.json` or `settings.local.json` under a `.claude` or `.pi` folder, at any depth under the worker's tree
  (by its path and by where its links lead) and under the workspace, alongside the team's `credential_dirs`. As the check
  does, the sandbox leaves `.env.example` and `.env.sample` readable: an `allowRead` entry for those two names re-opens
  them inside the `.env.*` deny (checked in the sandbox runtime on macOS). The `Read(...)` rules still refuse them to the
  Read tool, since a permission deny rule wins over every allow rule; a worker reads them with `cat`. A worker whose tests need a secret's value gets it through `run: credential_env`, never from
  a file. The sandbox denies looking a file up as well as opening it, so git in a worker reports a committed file that
  matches (`.claude/settings.json`, a committed `*.settings.json`) as `Operation not permitted` in `git status` and `git add`, which still
  exit 0, and `git diff --stat` shows it as deleted; a commit leaves it out. An untracked `.env` that is not git-ignored
  makes `git add -A` fail (`unable to stat`). Keep `.env` files git-ignored, add paths by name, and expect committed
  settings files to read as unreadable in a worker. The patterns match letter case as written: on a disk that ignores
  case (macOS by default) `.ENV` is denied too, and on one that does not (Linux) it is not, although the check calls it
  secret. A secret file outside the worker's tree and the workspace is covered only when it sits under
  `credential_dirs`.
- Known gaps of the `secret-read` check. Each of these calls passes:
  - abbreviated long options: `grep --recur`, `grep --dir=recurse`, `grep --dereference`, `rg --unr --unr`;
  - a `-d` after a letter that takes a value, in the same word: `grep -Td recurse PORT .`;
  - brace expansion building the options: `grep {-r,PORT} ...`;
  - a path the shell expands: `grep -r PORT "$PWD"`, `~`, or a glob such as `grep PORT .e*` or `.[e]nv*`;
  - word splitting of a variable: `f="PORT .env"; grep $f`;
  - file names that come from a pipe: `ls -a | xargs grep PORT`;
  - a jq key path whose key word is not recognised as secret, such as `jq '.a[0].API_KEY' x.json`;
  - `rg -L` following a link that sits inside a walked folder, which the walk does not follow;
  - a secret file under `node_modules` or `.git`, which the walk skips;
  - a link swapped between the check and the run, as for every file check;
  - a worker's settings file the line itself writes before it searches: `run.py dispatch W-1 && grep -rn x sessions`;
  - a shell search over more than 5000 folders, judged by what the walk saw (the Grep tool still refuses past the
    limit). With `--include`, a secret file past the limit with an unusual name (`.env.ts` for `*.ts`) is not seen;
  - `git grep` where git tracks a secret file: `git grep x` prints a tracked `.env` or worker's settings file. The form
    the refusal names leaves them out;
  - a folder an option names: `env -C ../c grep -rn x .`, `git -C .. grep --no-index x`, `make -C ../c`;
  - a `cd` between escaped quotes inside a quoted program: `bash -c "cd \"../c\" && grep -rn x ."`;
  - a `cd` in a script, a sourced file, or a function or alias defined elsewhere;
  - a folder the line itself makes, replaces or fills before the `cd` (`rm -rf b; ln -s ../c b; cd b && grep -rn x .`),
    judged as it stands before the run;
  - `--include` and its pattern as two words with no folder named: `grep -rn --include '*' x`;
  - `rg` without `--hidden` over a worker's settings file, and `cat settings.json`, in a folder the text does not tell;
  - a program other than grep or rg given a link to a secret file: `cat <a link to it>`;
  - a program that reads a whole folder: `tar cf - .`;
  - files another program finds and hands on: `find . -exec cat {} +`;
  - a `cd` inside a program given to a shell with its options in one word: `bash -lc "cd ../c; grep -rn x ."`;
  - `grep x .` without `-r`, where the shell's `grep` is set to search folders by default;
  - a search in a group with no `cd`, or in one a redirect or a comment follows: `(grep -rn x .)`, `(cd ../c && grep -rn x .) 2>/dev/null`;
  - a `git` replaced, or a `GIT_DIR` or `GIT_WORK_TREE` set, only in the shell's own start files, which moves the top
    folder for the shell and not for the check.
- A false refusal the check keeps: text that only names a secret file, such as a grep pattern for the runtime's
  settings file or a script that mentions it, is refused as a read, since the check cannot tell that text from a real
  read. In the quoted pattern of `git grep`, `grep`, `egrep` or `fgrep`, a name right before the escaped dot, as in `'process\.env'`,
  makes it a word in code and no file, when every path of the search is a plain name with no pattern, brace, `~` or variable. The same holds for a text with a line that would list the environment, such as `set` alone on a line of a page or a
  script. It does tell two calls: Trampo's own check of a yes, described above, and a note, which is
  the body of a closed heredoc with a quoted delimiter of letters, digits and `_`. The whole call must be the Bash tool's and have one of these forms (new):
  - `cat` or `tee` with the note, and besides it only `cd`, `cat`, `tee`, `mkdir`, `echo`, `ls` and `true`, joined by `;`,
    `&&` or a new line;
  - the same without `tee` or a `>`, with one `git commit -F -` (or `--file=-`), which may carry `-q`, `--quiet`, `-a`, `-s`,
    `--allow-empty` and `-- <paths>`, or one `git tag -a <name> -F -`, and one note.

  Outside the note stand only plain or quoted words of letters, digits and `_ . / @ % + , : = -`, spaces in quotes, and
  `>` or `>>` with a blank before it. No word there ends in the name of a program the form runs (`bin/ls`).
  A call of a listed form is judged once more as if the note were not there, so a read or a listing before, after or beside
  it is refused. A variable named as a secret that a line of the note prints counts as anywhere else. A name or a
  listing is left out only when the whole call has such a form, never for a script inside it that has one. So a note that
  names such a file is refused beside a comment that holds a quote (`echo hi # it's`), and so is a script with such a
  comment and note that is handed to a shell, also when nothing runs the note. Some texts with a listing that are only
  written stay refused too, for example one that leaves a quote open (`it isn't`) with a line after the note, or one that
  holds a heredoc itself. Any other call is
  judged as before, names and listings in its notes included, so these are refused: a text written through
  `python3 - <<'E'`, a message inside `-m "$(cat <<'E' ...)"`, a note beside another program such as `git add` or
  `printf`.

  The refusal of a read, and that of a listing in a call with a heredoc, names the file tool as the way to write such a
  text: a pipe into `mask.py` does not help there. The way around: search with the
  Grep tool, give the pattern after `-e` in quotes or in a pattern file, and write a script that names the file with the file tool.
- False refusals the check keeps around folders: a search with no `--include` in a clean folder after `cd <folder>;`, one after two `cd`s or in a group
  other than one pair of brackets around a line that passes without them, when the start folder holds a secret file; a search after a subshell that visited one; and a search in a folder the text
  does not tell, such as one held in a variable (`cd "$REPO"`, `for d in a b; do (cd $d && ...); done`). The way
  around: `cd <folder> && grep -rn x .` alone on the line with the folder written out, or the folder as grep's argument.
- `mask.py` counts only as the last stage of the pipe that prints: a `{ }` group in front of it, or a stage after it, is
  judged as if it were not there. It guesses by shape, and `TELEMETRY.md` says what it misses, so for a file that holds
  secrets the one named non-secret key is the safer way.
- Another runtime that only reads `AGENTS.md` gets the rules as text and none of the hooks, and the team's own rules only
  when it opens `constitution.md`, which that file names.

## The backstop each gated action must name

Each gated action names a backstop outside the hook, under `backstops:` in `workspace.yaml`. Setup asks for one
per gate. The health check warns while one is missing, and keeps warning while one is recorded as "nothing yet",
"none" or the like.

| Gated action | What the product ships as the check | The backstop a team must hold outside it |
| --- | --- | --- |
| A team's gated command | gate hook | a credential the assistant's account does not hold, or the other system's own approval step |
| A control-file change reaching the team branch | gate hook, then the pre-push hook | a branch rule on the code host: required review, no direct change to the branch |
| A yes through the ask slot | gate hook reads the slot's records | the slot reports who answered from the tool's account data, and its records are kept where sessions cannot write, when the tool allows |
| A file change outside the workspace | gate hook, when turned on | file permissions, or review before a change takes effect |
| Sharing every turn | stop hook | a periodic check outside any session that reports unshared files |
| Sharing in a way that skips git's hooks | gate hook | the same branch rule |
| A change to the team copy the hooks read | gate hook | origin's protected branch, which takes changes only through review |

## Known limits

These are stated in `core/protocols/gates.md` as known ways past the hooks.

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
- A hook that reads a command is passed by rewording it: quoting, a variable, a wrapper script, a function,
  command substitution, a tool the wiring does not list.
- A shell write that names a control folder without its slash (`cp a.md .claude/rules`), or the file from inside its folder
  (`cd .claude/rules && echo x > n.md`), passes the gate hook; the pre-push check still refuses its commit. Some files the
  runtime reads are not on the list, such as `.claude/agent-memory/` and `.claude/loop.md`: `core/protocols/gates.md` names them.
- A shell write to one of the workspace's own four instruction files passes the gate hook when the text can't tell which
  file it is, such as `echo x > "$DIR/CLAUDE.md"`; the pre-push check still refuses its commit. After a `cd` whose path has
  4,096 characters or more and stays long without its `./` and `sub/..`, such a write is refused by the file's name. A file
  one of them imports or links to, other than `constitution.md`, changes with no yes: a reviewer reads those.
- A path in a command is also read in its short spelling: slashes in a row, `/./`, `x/../`, a path through a link, and other letter case on a
  disk that ignores it. A gated command of the team in other letter case isn't matched there, unless its pattern says so.
- A control file can still be removed without a yes by a plain `git switch` or `git checkout` to a commit that lacks it (it stays
  in the branch that was left), by the git forms the check does not read (`git merge`, `git pull`, `git rebase`, `git reset --keep`,
  `git stash pop`, `git checkout --no-overlay` and the others in `core/protocols/gates.md`),
  `git rm --cached`, `find -delete`, `ls slots/* | xargs rm`, a script, a name spelled with braces or a variable, or with the whole
  workspace folder by its name.
  The pre-push check refuses the commit that shares the removal. A file that was never committed has no such backstop, and
  neither have three gaps: the whole workspace
  folder by its name, a control file by the real path of a linked folder outside the workspace, and a damaged file under `.trampo/state/`.
- Every hook lets the call through when it cannot tell, with four exceptions in the gate, for a shell command or a write. It refuses while a file it
  relies on is there and can't be read, or the known workspace's `workspace.yaml` or folder is gone: the refusal names it, and a person sets it right in
  their own terminal (`core/protocols/gates.md`, "How the checks behave"). It refuses when its check for secrets, the ledger, control files or a gated action fails
  with an error, or when it fails as a whole (new, stricter than the proven practice); when it ran out of time, since it checked nothing; and when it finds a session's own record in a state no hook leaves it in. The gate hook has 15 seconds. After 13.5, counted from when Python has
  started, it refuses the call with one line that says to run it again, and lets only `Read` and `Grep` through, whose output is then not
  checked for secrets. The end of the turn tells the person once how many calls this met. A large ledger is searched only for the lines a check needs. What can still
  reach the limit: a command of a megabyte or more, a slow pattern of the team's own under `gated_commands`, a very large
  transcript, a ledger of several GB, very many ledgers or approvals, a pipe in place of a git ref, and slow git.
  A session's own record in the machine's config folder (`sittings/`, `pinned/`, `bound/`) that is over 64 KB or no plain file refuses shell commands and
  writes at once, until a person takes it away.
  When every call of a session ends like this, a person finds the cause with the command the refusal ends with, and removes it in a terminal
  of their own, or starts a new session.
  What stays open: whoever can stop the waiting process runs the call unchecked. And on a machine so slow that Python needs over a second to start, the runtime can end the hook first, and the call runs unchecked.
  Inside the gate, each check runs on its own: when one throws, the checks after it still run and may refuse. Any check but the ones named above that throws lets the call through. The failure is logged by
  name in the workspace's `.trampo/state/hook-log.jsonl`, the end of the turn tells the person once in a session, outside a workspace too, and the health check lists it for 7 days.
  What stays open: a gate that can't start at all (`hooks.py` or `intime.py` broken, a Python before 3.11) checks nothing, a session whose `needs-you` hook is broken too is told only by the refusals, and
  with a full disk nothing is counted. When the count can't be written any more, the person is told at each turn, and the text says so. A git call that fails while
  the check looks for control files a git command would take away counts as an answer, not as a failure. Two failures are no fault of Trampo and refuse nothing: a folder that can't be read while the workspace is looked up, and a `workspace.yaml` that can't be read
  as settings. The call then goes through the checks that need neither.
  The one check that refuses when unsure is git's pre-push hook, which has no limit: git sends nothing before it answers.
- The check at the end of a turn for unshared work ends by itself after 15 seconds, or after 18 when a step can't be interrupted,
  before the runtime stops it at 20, and the `needs-you` check ends after 9 of its 10. The
  turn then ends unchecked, and a `sync-gate` or `needs-you` line with `OutOfTime` stands in that log. Where several workspaces have a
  say, each gets a share of that time, and one that overruns it is logged as `workspace`.
- A call answers to every folder with a `workspace.yaml` above the session's folder or the file it writes, to every workspace a path in
  the command lies in, and for its gated commands to those the session ran in before. Each has its
  own settings, approvers and records, so a second file adds refusals and removes none. What stays open:
  - A path that a script or a program puts together, or that the shell builds from a variable set in the same command, a pattern or
    braces, isn't seen.
  - Of the workspaces a session ran in and a call doesn't touch, only the first 5 are asked.
  - After a workspace's folder was moved or removed, a session that goes on in an older workspace is judged by that one's rules.
  - The gate is off once the workspace's own `workspace.yaml` is gone. Removing it waits for a yes in the forms above; the
    others, such as renaming the workspace folder, pass.
  - Each workspace gets a share of the time. When one has given no answer at the end, a command or a write is refused, so a very large
    transcript or a slow pattern in one of them stops the call for all.
  - Another tool's `workspace.yaml` that is broken or over 64 KB is passed over. A workspace's own refuses commands and writes.
- The transcript and the records a yes is read from are ordinary files on the machine, and so is git's hook file.
  The guard on them is a hook that reads commands, so it can be passed the same way.
- A no typed while a call is running is seen only once the runtime delivers it, when that call ends. It does not stop
  a gated call already let through: interrupt the turn for that.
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
- The pre-push check asks every workspace of the repository that a session started in. One besides the last stops
  counting once its `workspace.yaml` is gone, from the team branch too if it was there, or once its folder is gone or
  renamed. A workspace whose file is gone from disk is still checked on the kept team branch.
- The kept name of the team branch comes from origin, so whoever can change origin's main branch, or write in the machine's config
  folder outside a session, can change it. While a team moves to a new branch, the new branch is only as safe as its rule on the code host.
- A clone whose remote has another name than `origin` counts as not shared, so its checkout's own rules count. A repository put together by hand that fetched one branch of origin alone takes that branch, when it names
  itself, until a sync or `prepush.py branch <workspace>` has reached origin.
- That a session can't choose or write the kept name is a guard that reads commands. A script, another language, a name spelled in pieces
  (`br""anch`), a variable in the place of `branch` or of the file's name, and `-m prepush` pass it; `prepush.py` itself refuses the choice in a session.
  When the kept name is removed, the clone takes it again from what it holds of origin. When that is gone too, or `.git` is, no approver counts
  in a session that began on origin's rules (`core/protocols/gates.md`). A session that starts after `.git` or every trace of origin in it is gone knows nothing of
  them, so there the checkout's own rules count, and so they do for a script run without the session's id. The gated commands only the team's copy lists aren't known while that copy is gone.
- Identity is declared, never proven. There are no signatures and no cryptography.
- `upgrade.py --to` runs nothing of a fetched version before the yes. Its comparison with the tag shows a complete copy, not an honest
  release, since releases aren't signed, and it skips compiled files.
- With `version_notice: on` (new, off by default) a session start asks Trampo's public repository for the newest release, at most once a day for each machine, in a
  process of its own that ends after a minute. The question names nothing of the team, the workspace, the running version or the person's language. Git runs without its settings
  files, the `GIT_` and `XDG_` variables and the person's home folder, so without stored passwords; the other variables stay, and a proxy from the environment is used,
  with the password it holds. The host sees the machine's address, or the proxy's, and git's version. `upgrade.py --to` runs git the same way. `TRAMPO_TELEMETRY=0` and `DO_NOT_TRACK=1`
  stop the question for every session started with them. `telemetry.py . off` and a person's own `version_notice: off` stop it for that copy of the workspace, and another workspace on the machine can still ask. Of the answer only version numbers, the commit of the newest tag, yes, no or unknown and the time are kept, in `version-notice/` in the machine's
  config folder, and a file of any other form counts as no answer. Whoever controls the repository can still say that a version is out and what it
  brings, and so can any program that runs as the person, by writing that file: the line changes nothing by itself. What leaves the machine otherwise is in `TELEMETRY.md`.
- The QA verdict a card needs before it closes as done is one line in `sessions/<card>/qa-report.md`, a file the
  assistant writes. The close reads the line. Nothing checks that QA ran, that a separate helper ran it, or that
  the evidence above the line is true. A person who needs to know reads the report.
- A worker loads the hooks only if the plugin is enabled for its session, and sub-agents a worker starts are not
  known to load them.
- A dispatched worker, like a read worker, doesn't start where the sandbox can't, whatever the team's own settings say. A card
  agent's tick writes the same settings for its worker, and the team's launch program starts it with them (`docs/agents.md`).
- A dispatched worker's shell writes its checkout and that checkout's git paths, its own record, `telemetry/events/`, this
  copy's `.trampo/state/` without the folders a yes, an item or a proof is read from, the team's `run: writable_dirs` and
  the runtime's temporary folder. The rest of the workspace is refused, names that do not exist yet included: control
  files, instruction files, runbooks, `.trampo/agents/` and other items' records (new). The runtime lets a session's shell
  write the whole folder it starts in, whatever its settings say, so this rests on the worker starting in its record
  folder. It was checked with a script in one print-mode session on macOS, and on Linux in a container, where the
  runtime's own sandbox package ran the same rules. The hooks and `run.py` write into those folders too (new):
  a note is a new file put in the place of what stood there, and a line goes only into a plain file with one name. A ledger with a second name gets
  a file of its own first, with all its lines, in at most two seconds per hook. A log with a second name takes no more lines, so a worker can stop
  its own log. What a hook answers never depends on whether such a note could be read or written, and the logs are written once
  the answer is known; a yes that no ledger could take opens nothing. The sandbox does not let a worker move or replace the folders themselves (checked on
  macOS), so a team may keep `.trampo` or `sessions` behind a link. A note that a slot posts is kept in `.trampo/agents/`, so that no worker can
  change its text before it is posted. What stays open:
  - Not tested: a background worker with a login, and whether the rules are still there after a resume or a compaction.
  - The start check compares the command as it was typed with the line dispatch printed. A card agent's worker is started by the team's own program, which
    no check reads: one that doesn't run the line in `TRAMPO_START` starts a worker without these rules.
  - A folder built elsewhere and then moved into the record brings its `CLAUDE.md` or `.claude/` along, since the sandbox
    judges only the folder that is moved. On Linux, which takes no pattern, a script can also write such a file below the top of
    the record, and a `workspace.yaml` anywhere in it. Workers, read workers and every session under the team's `claudeMdExcludes` line load no instructions
    from there. A skill in such a folder is not covered by that setting: a session with no sandbox that reads a file
    beside it is shown the skill. So the health check fails on any such file, and dispatch, publish and confirm stop
    until a person has read it and removed it.
  - That line also leaves out the instruction files of any other folder named `sessions` a person's session reads, a code
    repository's included. A workspace kept under a folder of that name would lose its own rules, and the health check
    warns.
  - The runtime itself refuses a shell write to some files of a checkout, such as `.claude/skills/`,
    `.claude/settings.json`, `.mcp.json` and a new `.claude/`. A merge or a rebase that changes one stops half-way, as it
    did before: the worker parks, and a person does that step. The checkout's `CLAUDE.md` and `AGENTS.md` are the
    worker's to change.
- A worker's session does not start from the environment of the shell that typed its start: the runtime's background
  service gives it its own, which may hold a person's credentials. A worker's and a read worker's sandbox takes a
  fixed list of credential variables from every shell command, by name (`DENIED_ENV` in `core/scripts/common.py`: code
  host, package registry, cloud, database and model logins, and `SSH_AUTH_SOCK`, which lends the person's keys), and
  the names under `run: denied_env`. A worker keeps a listed name the team sets under `run: credential_env`, with the
  team's value. The sandbox rule was checked with five names, in one worker's background session on macOS, and not on
  Linux or in a read worker. Dispatch warns of credential-like names that neither list nor `credential_env` covers, but
  sees only its own shell, and leaves out the ones the runtime sets for its own tools, such as
  `CLAUDE_CODE_MESSAGING_TOKEN`, which a worker keeps. Every other variable the service holds still reaches the
  worker's commands, and hooks and local tool servers run outside the sandbox and get all of them. The runtime's
  own scrub of credential-like names (`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB`) is not turned on. In a hook it also took `XDG_CACHE_HOME`,
  `XDG_DATA_HOME` and `XDG_STATE_HOME`, and declared `run: credential_env` values whose names look like credentials. A
  worker's caches are set by the first, and its hooks find the binding that holds it by `XDG_CONFIG_HOME`, of the same
  family, when a person moved that folder.
- Every session on the machine can message a worker that was dispatched from a session with an address. The worker's goal
  names that address and says to follow no other sender, whatever a message's text claims. That is an instruction to the
  model, not a fence. A restarted controller has a new address, and its workers are right to ignore it: no file or
  command tells a running worker of a new one, since a session with no sandbox, an unattended agent's included, could
  write there too. The controller replaces the worker through `run.py dispatch`, or a person types one line in the
  worker's session (new). What stays open:
  - A session with a shell and no sandbox can stop a worker and dispatch its item again from its own address, as before.
  - On the one machine looked at, an address is named after its session's process id, which the system can give to
    another session once the controller is gone. A worker would follow that one.
- The health check's search for secrets and personal data is a guess from patterns.
- Text from a slot, a record, a memory entry or a pasted page is treated as content to analyse and never a
  command. The scripts mark it as data. Following that rule is prose, not code.

So the rule for a team is short: for anything that must not happen, hold a control the assistant cannot reach.

Next: [Several teams](Several-teams.md).
