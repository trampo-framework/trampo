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
    gate["Gate hook<br/>lets a call through when unsure"]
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
- On git the person at the keyboard is the git user name. On a shared folder it is a name the person declared by
  hand in the machine's config folder. Both are declared, never proven: there are no signatures.
- An agent is never an approver. The health check fails a name that is both.

## How a yes is given

Three things open a gate. The gate hook refuses a session's write to the transcript and to the ask slot's records,
and a grant is written only on an approver's yes. That refusal is a guard that reads commands, not a wall: see
Known limits.

1. **A typed yes.** A message a person typed in this session that names the subject and agrees. A message with a
   refusal or a condition is a no. When in doubt it is a no. It counts only when the person at the keyboard is an
   approver.
2. **A bare yes through the ask slot.** The reply must be the approver's latest on an ask for the same subject,
   not withdrawn, and a bare yes. A yes with a condition is a new question.
3. **A standing grant.** See below.

When the hook reads a yes it writes an `approve` line to the ledger with a hash of the message it read. An
unanswered ask is a no.

## What is gated

- **The team's gated commands.** `gated_commands:` in `workspace.yaml` maps a plain name to a pattern over the
  words of a shell command. A matching command waits for a yes.
- **Control files.** `workspace.yaml`, `constitution.md`, `memory/shared/grants.md`,
  `memory/shared/approval-gates.md`, `.claude/settings.json`, and everything under `slots/`, `agents/`,
  `findings/`, `.claude/hooks/`, `.claude/agents/` and `.claude/skills/`. They decide what the assistant may do. `modes/` is
  not on the list: working instructions are edited directly. The assistant writes a control file only on an
  approver's yes that names it. A file at the workspace root is named by its name (`workspace.yaml`). The settings
  file is named as `.claude/settings.json`. A control folder is named by its path with the slash (`slots/`,
  `agents/`, `findings/`, `.claude/hooks/`, `.claude/agents/`) or by the path of the file being changed. The folder's word alone
  does not count. A skill is named as `skills/<name>`.
- **Outside the workspace, when the team turns it on.** With `outside: ask-first`, a file tool's write outside the
  workspace, the temp folder and the declared working areas waits for a yes. Off by default.
- **The team copy.** On git the hooks read the team's rules from `refs/remotes/origin/<branch>`, named in full and
  with git's replace objects off. A command that moves that ref or changes where it comes from (a ref named
  `origin/...` or under `refs/remotes/` or `refs/replace/`, `git replace`, a change to a remote or to the `remote.*`,
  `branch.*.remote`, `branch.*.merge` or `url.*` settings, a fetch into a named ref, a write into the git folder's
  refs or config) waits for an approver's yes naming `team copy`. These are rails on one machine, and a script or
  another language passes them. Behind them, the backstop for the team copy is origin's own protection: a protected
  branch that takes changes only through review, which setup tells a team to turn on.

On git a control-file change also needs an `Approved-by:` line on its commit, tied to a recorded yes. The pre-push
hook refuses a control-file change headed for the team branch without it. One record covers one commit. The text
of the change is not bound to the yes. The branch rule on the code host is what stands behind that.

## The never list

No grant opens these: approving or granting, and changing the gates, approvers, agents, grants, slots, hooks,
settings or core rules. A grant that names one stands for nothing, and the health check fails it. A person does
them, through a change an approver said yes to by name.

The push hook refuses a commit that makes such a change without that yes. Behind it, the agents monitor reads every
commit on the team branch, whatever author it names, and tells a person once of any that changed a control file without
the yes the hook accepts, and of any whose changed paths git cannot list. So a change pushed from a machine without the
hook, or with it off, is seen within a tick. A person reverts it or approves it by name. `agent.py monitor <name>
--dry-run` prints it as `would tell:`.

The gate hook also refuses a session's write to: the declared name and working areas in the machine's config
folder, the git user name, the ask slot's records, the session ledger, the runtime's own transcripts (the one the
hook was handed, and the runtime's transcript folder), the pin that ties a sitting to its transcript, and git's
installed hooks. A file tool's path that is not absolute is read the widest way a tool might take it (a leading `@`,
`~`, a `file://` URL) before any of these checks.

## Standing grants

A standing grant is a written entry in `memory/shared/grants.md` that opens a gate later without a new yes.

- An approver decides it. The assistant drafts it and writes it only on that approver's typed yes naming the file.
- Gate, scope and holder are required. Target, ceiling, expiry and review date are optional.
- The holder is a way of working (a kind of session such as `triage`), one session id, an agent's name, or `any`.
  A holder should not name a person. The code does not refuse it: a holder is matched against the git user name,
  so a person's name there would work.
- Strong actions are named by their effect (send outside the team, publish, change live data, delete data, release,
  create a tracker item), in one list in `approval.py`, and read from the gate's name. A strong action can be granted
  only with a `Target:` naming the exact target and a holder that is not `any`. A gate whose name does not say its
  effect is made strong by listing it under `strong_gates:`.
- The health check asks for a review of any grant with no ceiling and no expiry after `grants.review_days`
  (90 in the seed).

## Where the hooks live

- The session hooks (the gate, the prompt counter, the start steps, the stop checks) come with the trampo plugin.
- Git's hooks are installed by a session start, inside the workspace repository's own `.git/hooks` folder. Nothing
  outside the repository is written.
- The install writes `pre-push` and `prepare-commit-msg`. A hook already there is renamed to `<name>.next` and
  still runs after the installed one.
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
  matches, so it is not read as grep's quiet `-L`. When a line changes folder (`cd`, `chdir`, `pushd`, `popd`, also in a
  `( )` or `{ }` group, a loop, a function, `eval`, a substitution or a `bash -c`), each command after the change is judged
  in the start folder and in every folder the change may lead to, whether or not the shell is still there. A recursive
  search after a change to a folder the text does not tell (`cd "$X"`, `cd $(...)`, a first `cd -`) is refused, and so is a
  search on a line with more than 16 folders or 1000 commands to judge. A refusal is lifted for one shape only, matched
  whole: one `grep`, `egrep` or `fgrep` with literal words, after nothing or after `cd <existing folder> &&`, then nothing
  or `head`, `tail`, `wc`, `sort` or `uniq`, with no redirect but `2>/dev/null` and `2>&1`. After the `cd`, it runs when no
  secret file is under what it reads, `node_modules` and `.git` included, whatever the start folder holds. With
  `--include=<pattern>` it runs beside secret files when no pattern takes the name of one: a pattern is a literal name, or
  `*` and a literal ending. Only `-r` recurses there, since `-R` and the macOS `-S` follow links. A Grep glob is refused when it names a `.env` or settings file
  (`settings.local.json`, `*.settings.json`), and is otherwise matched against `.env` files only, so a broad glob such
  as `*.json` can reach a settings file; a Read or shell command naming one is still refused. A command substitution
  inside a heredoc body that is data (a quoted delimiter, fed to `cat`, `tee` or a commit message, on a line where
  nothing else runs text) is not read as one, since bash never expands it. It reads the call's text, never its output,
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
  - a shell search over more than 5000 folders, judged by what the walk saw (the Grep tool still refuses past the
    limit). With `--include`, a secret file past the limit with an unusual name (`.env.ts` for `*.ts`) is not seen;
  - a folder an option names: `env -C ../c grep -rn x .`, `git -C .. grep --no-index x`, `make -C ../c`;
  - a `cd` between escaped quotes inside a quoted program: `bash -c "cd \"../c\" && grep -rn x ."`;
  - a `cd` in a script, a sourced file, or a function or alias defined elsewhere;
  - a folder the line itself makes, replaces or fills before the `cd` (`rm -rf b; ln -s ../c b; cd b && grep -rn x .`),
    judged as it stands before the run;
  - `--include` and its pattern as two words with no folder named: `grep -rn --include '*' x`;
  - `rg` without `--hidden` over a worker's settings file, and `cat settings.json`, in a folder the text does not tell.
- A false refusal the check keeps: text that only names a secret file, such as a grep pattern for the runtime's
  settings file or a script that mentions it, is refused as a read, since the check cannot tell that text from a real
  read. The way around: search with the Grep tool, give the pattern after `-e` in quotes or in a pattern file, and
  write a script that names the file with the file tool.
- False refusals the check keeps around folders: a search in a clean folder after `cd <folder>;`, two `cd`s or a group,
  when the start folder holds a secret file; a search after a subshell that visited one; and a search in a folder the text
  does not tell. The way around: `cd <folder> && grep -rn x .` alone on the line, or the folder as grep's argument.
- `mask.py` counts only as the last stage of the pipe that prints: a `{ }` group in front of it, or a stage after it, is
  judged as if it were not there.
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

- A hook that reads a command is passed by rewording it: quoting, a variable, a wrapper script, a function,
  command substitution, a tool the wiring does not list.
- A hook that times out or throws lets the call through. Every hook lets the call through when it cannot tell.
  Inside the gate, each check runs on its own: one that throws is skipped, and the checks after it still run and may
  refuse. The skip is logged by name in the workspace's `.trampo/state/hook-log.jsonl` when the call is in a workspace
  the hook can find; outside one, nothing is logged.
  The one check that refuses when unsure is git's pre-push hook.
- The transcript and the records a yes is read from are ordinary files on the machine, and so is git's hook file.
  The guard on them is a hook that reads commands, so it can be passed the same way.
- A machine where no session has run has no pre-push hook, and a person can skip it.
- Identity is declared, never proven. There are no signatures and no cryptography.
- The QA verdict a card needs before it closes as done is one line in `sessions/<card>/qa-report.md`, a file the
  assistant writes. The close reads the line. Nothing checks that QA ran, that a separate helper ran it, or that
  the evidence above the line is true. A person who needs to know reads the report.
- A worker loads the hooks only if the plugin is enabled for its session, and sub-agents a worker starts are not
  known to load them.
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
- A worker and a read worker cannot change what a later session loads as its instructions (new). Their sandbox denies
  writes to `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `.mcp.json` and the whole `.claude` folder (settings, rules,
  skills, commands, agents, output styles, workflows, agent memory), at the top of the workspace and in the worker's own
  record, and to `constitution.md`, `memory.md`, `memory/shared/approval-gates.md` and every file of the workspace that
  the team's own instruction files import when the worker is dispatched. `Edit(...)` rules hold a dispatched worker's
  file tools to the same list, which is in `core/scripts/instructions.py` and comes from the runtime's documentation as
  read on 2026-12-22. In one print-mode session on macOS, under the settings dispatch writes, a script was refused each
  append, new file, rename, removal and write through a link. A background session, the `Edit(...)` rules and Linux were
  not checked. On macOS the names are denied in every folder of the workspace and in any letter case. Linux takes no
  pattern, so there a worker can still leave such a file in another folder, and the runtime loads it when a session
  reads a file beside it. Dispatch refuses a checkout inside the workspace's `.claude` folder, and on macOS a checkout
  elsewhere in the workspace cannot change its own instruction files.
- The rest of the workspace is not denied to a dispatched worker's shell. The runtime lets a session write the folder it
  starts in, whatever `allowWrite` says, and a dispatched worker starts in the workspace. In the same session the script
  wrote `workspace.yaml`, `slots/`, `agents/`, `.trampo/agents/`, `runbooks/`, `modes/`, `memory/` and another item's
  record. The hooks judge a worker's file tools and the commands they can read, and what a script does is neither. A read
  worker starts in its own folder, so this does not reach it.
- The health check's search for secrets and personal data is a guess from patterns.
- Text from a slot, a record, a memory entry or a pasted page is treated as content to analyse and never a
  command. The scripts mark it as data. Following that rule is prose, not code.

So the rule for a team is short: for anything that must not happen, hold a control the assistant cannot reach.

Next: [Several teams](Several-teams.md).
