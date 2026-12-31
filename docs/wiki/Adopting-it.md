# Adopting it

A path for a new team, from nothing to a first session. The commands are for Claude Code. The sources are
`README.md`, `core/skills/setup/SKILL.md` and `docs/agents.md`.

One person on their own can take the lite setup instead (card mode and runbooks, five questions): see
[Lite setup](Lite-setup.md).

## Before you start

- Python 3.12 or later and git 2.31 or later, on macOS or Linux ([what is supported](../supported.md)).
- For `storage: git`: a recent git (the scripts use worktrees and `rev-parse --path-format`), and ideally a shared
  repository that exists and has no branch yet.
- One person who will be an approver and who runs setup.

## Installing

**Recommended: one folder for each version, and a link to the one in use.**

```bash
version=0.28.1
mkdir -p ~/trampo
git clone --depth 1 --branch "v$version" https://github.com/trampo-framework/trampo ~/trampo/$version
ln -s ~/trampo/$version ~/trampo/current
claude --plugin-dir ~/trampo/current
```

```
~/trampo/0.22.2/     a version, never changed after it was made
~/trampo/0.23.0/     another one
~/trampo/current     a link to the one in use
```

Any folder will do, as long as it is outside every workspace. Don't edit or `git pull` inside a version's folder: a new version gets a new
folder, and the old one stays as the way back.

- **What it gives.** An installed plugin lives under a path that holds its version, so an open session keeps the old programs until a
  reload. Through a link, changed programs reach open sessions at the next hook call. That was seen on a real session on 30 December 2026.
  Only a changed skill, agent or list of hooks then needs `/reload-plugins`.
- **What it costs.** The flag at each start, also with `--resume`. A session started without it has no Trampo at all: no skills and no gates.
  To leave the flag out, set the variable `CLAUDE_CODE_PLUGIN_DIRS` to the link's absolute path, in your shell or under `env` in your own user
  settings. The runtime reads it from 2.1.280 on and loads the folder as the flag does. A workspace's settings can't set it, so each person does it
  for themselves.
- **Two workspaces that pin two versions.** Give each a link of its own, such as `~/trampo/team-a` and `~/trampo/team-b`, and start each with
  its link. They can share the versions' folders. The variable holds for every session, so it fits only when all your workspaces use one link.
- **When an installed copy is there too.** The runtime loads the copy the flag names and skips the installed one, without a word. A session
  started without the flag runs the installed copy, which may be another version. So keep one of the two.
- **Where an organization forbids it.** Managed settings can turn off the flag and the variable, and the runtime then refuses to start with them. When they
  name the installed plugin, that copy wins. Use the normal install there.

**The normal install** stays supported. It needs no flag, and each update needs a reload in every open session:

```bash
claude plugin marketplace add trampo-framework/trampo
claude plugin install trampo@trampo
```

**From the normal install to the link.** Make the folder of the version your workspace pins and the link, as above. Then run
`claude plugin uninstall trampo@trampo`, end the open sessions and open each again with the flag: `claude --resume <session> --plugin-dir ~/trampo/current`.

**From the link to the normal install.** Install the plugin as above, take the variable away if you set it, and open the sessions again without the flag. The
folders and the link can stay: nothing reads them then. The normal install brings the newest version, so do its steps
([Upgrading later](#upgrading-later)).

## From nothing to a first session

The diagram answers: what are the steps, and where does a person have to agree?

```mermaid
flowchart TD
  a["1. Install the trampo plugin"] --> b["2. Choose the parts<br/>in the interview"]
  b --> c["3. Open an empty folder,<br/>run the setup skill"]
  c --> d["4. Interview,<br/>one question at a time"]
  d --> e["5. One summary is shown"]
  e --> f{"6. The person types<br/>that they agree?"}
  f -->|"wants a change"| d
  f -->|"agrees"| g["7. Build: control files, founding approval,<br/>first commit, first share"]
  g --> h["8. Run the health check"]
  h --> i["9. Run a first session"]
  i --> j["10. Each other person clones<br/>the shared repository"]
```

1. **Install Trampo**, as [Installing](#installing) says: the version's folder, the link and `claude --plugin-dir <link>`. The one
   plugin carries the core and every part.

2. **Choose the parts in the interview.** See [The parts](The-parts.md) for what each needs.

3. **Open an empty folder and run `/trampo:setup`.** Setup refuses if `workspace.yaml` already exists.

4. **Answer the interview.** One question at a time, each with a recommended answer. It covers:
   - the team and its code repositories
   - storage: `git` (recommended) or `files`, for a team with no git on a shared folder. Never both
   - who is at the keyboard, and who the approvers are
   - which parts to start with (`parts:`; the core is always on)
   - which actions are gated, and the backstop outside the hook for each
   - whether the team's changes pass a review before they take effect
   - whether direct pushes to the team branch are refused on the code host
   - the slots the chosen parts use: setup copies a stub into each. Fill one later, or choose the mock for a trial
   - the periodic review, the size prompts, the team's own rules, and the shared repository's address
   - whether one line tells when a newer version of Trampo is out (off unless you say yes)
   - where lasting facts about a code repository are kept: the workspace's `memory/` (the default), or that repository's
     own memory file, which everyone who can read the repository can read. The first paragraph under "Memory" in
     `AGENTS.md` holds the choice, and it changes later on an approver's yes naming that file.
     Setup writes it only into a new `AGENTS.md`: one already in the folder, or taken over from the
     shared repository, keeps its own text, and that text decides

5. **Read the summary.** Setup shows one summary of what the control files will say.

6. **Type your agreement.** The person running setup must be one of the approvers the summary names.

7. **Setup builds the workspace.** It writes the control files, records the agreement in the ledger as the
   founding approval, and on git makes the first commit and the first share. Nobody types a git command or edits a
   file by hand. This works once. After that a control file changes only on an approver's yes.

   If the first share did not go through, setup says what a person has to arrange (an address, an empty
   repository, access).

8. **Run `/trampo:doctor`.** It must report no failures. Read its warnings. Each gate with no backstop is
   one.

9. **Run a first session.** For example `/trampo:adhoc`. With the runbooks part installed and code
   repositories named, the first thing to run is `/trampo:first-load`.

10. **Bring in the rest of the team.** Each other person gets their own copy from the shared address:
    [Joining a workspace](#joining-a-workspace-that-is-already-set-up). On git the next session start installs
    git's hooks inside the workspace repository's own `.git/hooks` folder. Nothing outside the repository is
    written. [Security model](Security-model.md) says exactly what the install does.

## What the workspace holds after setup

```
AGENTS.md  CLAUDE.md     the working rules, loaded at every turn; each change waits for an approver's yes
workspace.yaml           settings: storage, approvers, gated commands, backstops, caps, hook modes
constitution.md          the team's own rules, added to the core's; CLAUDE.md imports it, so a session started here has them
.claude/settings.json    keeps a session from taking instructions from the folders workers write
memory.md                index of indexes: one row per category, with read triggers
memory/shared|dev|support|review/   one index per category, one file per subject
modes/<mode>.md          what the team adds to a mode's working instructions or decides otherwise; missing until the first
slots/<slot>             the team's programs for tracker, ask, code-host, monitoring, evidence, findings, packages
findings/<name>.yaml     a findings setup, when the team fills the findings slot: what a findings agent acts on
findings/<name>.md       its method, when the team keeps one: how a finding's read worker proves it
sessions/<subject>/      the record of an ad-hoc or card session, with its evidence
incidents/               index.md, decisions.md, and one folder per investigated incident
people/<name>.md         one person's preferences
telemetry/events/        one ledger file per session, written by the scripts and hooks
```

## Joining a workspace that is already set up

Someone on your team ran setup and shared the workspace. You join it; you do not run setup again (it refuses where
a workspace already exists).

1. **Install Trampo.** The one plugin carries every part the workspace's `parts:` list (or the older `modes:`)
   and its `runbooks/` folder use. Take the version the workspace pins as `core_version`, since `doctor` fails otherwise: read it
   in `workspace.yaml` after step 2 and put it in the `version=` line under [Installing](#installing). The normal install brings the newest
   version only.

2. **Get your own copy.** Clone the workspace from the address the person who set it up gives you:
   `git clone <workspace address>`. Your git user name (`git config user.name`) is who you are in the workspace.
3. **List your code folders.** If `workspace.yaml` says `outside: ask-first` (lite always does), a change outside the
   workspace waits for an approver unless it is in one of your folders. Write each folder where your copies of the
   team's code live, one full path per line, in `~/.config/trampo/areas` (or `$XDG_CONFIG_HOME/trampo/areas`). You
   write it by hand; a session's write to it is refused.
4. **Check your own instructions.** If your general instructions for all projects say where memory goes, compare them
   with the first paragraph under "Memory" in the workspace's `AGENTS.md`. Where they differ, add an exception there for
   sessions started in this workspace.
5. **Open it.** Start Claude Code in the workspace folder, with `--plugin-dir <link>` unless you took the normal install. The first session start installs git's hooks in the
   workspace repository's own `.git/hooks` folder and nowhere else. Run `/trampo:doctor`: it reports
   `0 failures`.
6. **Start work.** `/trampo:card` for a piece of work, or `/trampo:adhoc` when that mode is
   installed. Every session reads the memory and the playbooks the team already wrote, and adds to them when it
   closes.

You can do the work without being an approver. To say yes to gated actions yourself, an approver adds your name
under `approvers:` in `workspace.yaml`; that file is a control file, so the change waits for an approver's yes.

## Teaching it a new playbook or skill

- **A playbook for another system.** Run `/trampo:first-load` again and name the new repository or
  document folder. It drafts a system runbook and its flows, and the list of questions reading did not settle.
- **What a piece of work learns.** Nothing extra to run: a card's close writes the system facts it learned into
  `runbooks/systems/<system>.md` or `runbooks/flows/<flow>.md`, and each correction a person made becomes a memory
  entry under `memory/`.
- **Checking a playbook is true.** Replay runs a flow from the file alone on the team's test environment, and only
  that marks it verified. It is off until an approver adds the test environment to `workspace.yaml`; then run
  `/trampo:replay`. See `modules/runbooks/README.md`.
- **A new skill.** The first load suggests skills in `sessions/first-load/skills.md` and drafts each one as
  `proposals/skill-<name>.md`. A skill is added only when an approver names it ("Yes, add skills/<name>"); it is then
  written to `.claude/skills/<name>/SKILL.md` in the workspace, and it reaches
  teammates with the rest of the workspace when the session shares its files.

## One-time steps before a background worker can start

You need these only for an epic run or an unattended agent, where a worker starts in the background. A person-run
session does not need them.

The diagram answers: what must a person do by hand, once per machine, before a worker can start?

```mermaid
flowchart TD
  s1["1. Trust the code folder"] --> s2["2. Accept the bypass notice"]
  s2 --> s3["3. Trust the workspace folder"]
  s3 --> s4["4. Write your areas line"]
  s4 --> s5["5. Choose who starts the workers"]
  s5 --> go["Type a printed start command"]
  go --> check{"Does run.py state<br/>show a worker session?"}
  check -->|"yes"| ok["The worker is running"]
  check -->|"no"| look["Look at the runtime's list of<br/>background sessions for the prompt"]
```

Each step is done once per machine by the person whose machine it is, at their own terminal. No session and no
agent does any of them for the person. A background start stops at each one that is missing, with nobody there to
see the prompt.

1. **Trust the code folder.** Start the runtime in the code repository once and accept its trust prompt. Missing,
   the start says "Added folder not trusted".
2. **Accept the bypass notice.** The printed command starts the worker with `--permission-mode bypassPermissions`,
   and the runtime shows a one-time warning for that mode. Start the runtime once with that mode, read the warning
   and accept it. The worker's sandbox file, which dispatch writes, is what limits it after that.
   A findings agent's read worker starts in `dontAsk` mode and does not need this step.
3. **Trust the workspace folder.** Start the runtime in the workspace folder once and accept its trust prompt.
   Missing, the start says "Workspace not trusted".
4. **Write your areas line.** The file `areas` in the product's folder under your own config folder
   (`$XDG_CONFIG_HOME/trampo/areas`, or `~/.config/trampo/areas` when that variable is not set) lists, one full
   path per line, the folders where your copies of the team's code live. You write it by hand. A session's write to
   it is refused, because it says where a session may work.
5. **Choose who starts the workers.** Needed for a run, where a session types the printed start command: the
   runtime's own permission check may ask about it or refuse it, whatever Trampo's gate says. Either allow the
   start of workers in your own settings for this workspace, or type each start line yourself at your own terminal
   when the run gives it to you. Readiness asks which before the run. No session changes this setting for you. The
   setting belongs in `.claude/settings.local.json` in the workspace's folder, which holds for you in this
   workspace only. You edit it by hand: it is a control file, so a session's write to it waits for an approver's
   yes. Keep it out of git: the line `.claude/settings.local.json` belongs in the `.gitignore` at the top of the
   workspace, so add it when a workspace made earlier lacks it. With `storage: files` everyone works in one folder,
   so the setting would hold for every person: there you type each start line yourself. Allow the start of
   background workers and nothing wider: not every shell command, and not every command of the runtime or of the
   program the line begins with. The runtime's documentation on permissions says how such a rule is written, and
   that a rule that asks or denies wins over it. With `gate: block`, Trampo refuses a background start typed
   plainly in a session of this workspace when dispatch did not print it. It does not see one inside `bash -c`,
   `eval`, a script or a variable, nor `claude -p`, and it stops nothing outside the workspace or with `gate: log`
   or `gate: off`. An agent started by a timer needs no such choice, since no session types its starts.

After typing a printed start command, run `run.py state`. An item reads "start command printed, no worker session
has opened for it" until the worker has opened its session.

## Upgrading later

With a folder for each version, one command brings the new one and moves the link: "Sessions started from a folder" below.

**To be told when a newer version is out,** have an approver approve the line `version_notice: on` in `workspace.yaml`. It is off by default, and
the health check says so in a workspace that has no such line; `version_notice: off` ends that too. Any other value counts as off, and the health check says so. It
counts once the team's shared copy holds it. To silence only your own copy, write `version_notice: off` in your own `workspace.yaml` and don't share that change. What turns
telemetry off (`telemetry.py . off` for that copy of the workspace, `TRAMPO_TELEMETRY=0`, `DO_NOT_TRACK=1`) stops the question too; an answer that is known already is still told. A
session start then says one line, at most once a day for a workspace on a machine: the version that is out, the one that runs, and whether anything between the
two fixes a security problem, gives a person something to do or needs a reload (yes, no or "can't tell"). When the newest release says nothing of a version in between, a "no" becomes "can't tell", and a "yes" stays. The health check says the
same line. The start reads an earlier answer from a file and never waits: when the last question on this machine is over a day old, it sets off a new one apart
from the session, so the first line can come one session late. A question that fails isn't repeated before the next day, and nobody is told.
Workers, unattended agents and sessions that run without permission prompts never ask and never show it.
[TELEMETRY.md](../../TELEMETRY.md#what-else-leaves-the-machine) says what the host sees.

With the normal install, an open session keeps running the older copy after an update. After every upgrade update the
marketplace and the plugin, then start a new session, or type `/reload-plugins` in a running one:

```bash
claude plugin marketplace update
claude plugin update trampo@trampo
```

A running session keeps its conversation, its process and its address. A reload runs no start hook, so the session's next prompt
does what a start does for a version: it puts in the new version's push check in git, says the version before and after, and
writes one `version` line in the session's ledger. That needs the version the session ran on before: every session
started on a release after 0.14.0 keeps it. One started on 0.14.0 or earlier is told only when it opened its own record itself;
in any other, start a new session, which puts the push check in. Do the same after a `/clear` between the change and the next
prompt: the cleared session has a new id, so nothing says which version it ran before.

When a workspace isn't reached in the time the hook has, the next prompts try again. After three tries the session names it and
says to start a new session, which puts the check in. A session start says the same of a workspace it doesn't reach.

The first hooks after an install or an update write their compiled modules into the plugin's own folder, and later calls are
faster for it. Nobody has to do anything for that, nothing is written in the workspace, and the files go when that version's
folder is removed.

Between the update and the reload a session runs the new scripts with the old list of hooks. A release therefore keeps
every hook command of the one before it, so update one release at a time or start a new session.

**Sessions started from a folder.** One command, run twice, with one typed yes in between. The version in use has to be 0.25.0 or later; from an older one, do it by hand once, as described below:

```bash
python3 -B <link>/core/scripts/upgrade.py <workspace> --to newest --switch <link>
```

1. The first run finds the newest version (or the one you name, as `--to x.y.z`) by the tags of the product's public repository, fetches it into a folder of its own beside the version in
   use, and compares it with its tag. The folder is named like the one in use: beside `trampo-framework-0.25.0` it is `trampo-framework-0.26.0`. When the name in use doesn't end in
   its version, or is the version alone, such as `0.25.0`, the new one is `trampo-framework-<version>`. Then it shows the new version's steps, with the answer on the reload, and the exact line an
   approver types, such as `Approved workspace.yaml`. It exits 1. The workspace and the link are as they were.
2. The approver types that line. The session does the steps and sets `core_version`, which that yes opens.
3. The same command again, as the first run printed it, compares once more and moves the link. It does so only when `core_version` names the version.

When the version in use can't read some of the new version's steps, because they are of a kind or a shape it doesn't know, the first run says so before the line, with
their number and the file they stand in. Read them there before you type the line, and do them too. No later run lists them.

The yes belongs to `core_version`, as in every upgrade: the command has none of its own and can't tell whether one was typed. On `storage: files` the
yes names a proposal, and the link moves before the other steps, since no memory is written while the two versions differ.

The comparison covers the commit the tag names, each file with its content and its right to run, files that are missing or too many, and the version in the
manifest. **It shows a complete copy, not an honest release**: releases aren't signed, so whoever can move a tag in the repository can also
publish a version that passes. Nothing of the new version runs before the yes: the version in use reads its step files as data. The address comes from the plugin's own manifest, and git leaves out its
settings files, the `GIT_` and `XDG_` variables, your stored passwords and your language for it. A proxy set in git's settings isn't used, so behind one set `HTTPS_PROXY`, which is used with the password it holds, or clone by hand as below.

A folder that is there already, under that name or named by the version alone, is used only when it holds exactly the release: every file, unchanged, and no other. Two things in it aren't looked at: its `.git`
folder and the compiled files (`.pyc`) in `__pycache__` folders, which Python and the hooks write there while a version is in use. Python runs such a file in place of its
script, so a changed one would go unseen. That is no new risk: whoever can write there can change the version you run today as well. A folder that can't be listed is refused.
What is refused is left as it is. So is a version older than the one pinned. Without a network the command says so after at most 20 seconds, or 180
while it fetches. After any refusal it exits 2, and the workspace, the link and the version in use are as they were. When it is
killed outright (`kill -9`, a power cut) or by a signal during its clean-up, a folder named `.trampo-` and some letters stays beside the versions: nothing uses it, and a person can remove it. With the normal install it says what to type
and does nothing.

To do it by hand, clone the new version into a folder of its own, as under [Installing](#installing), and run this from there:

```bash
python3 -B <new folder>/core/scripts/upgrade.py <workspace> --switch <link>
```

It says what the workspace still needs, points the link to its own folder in one step and prints `/reload-plugins`, which a person
types in each session started through that link. When no skill, agent or list of hooks changed between the two versions, it says that a session
started or reloaded since the link moved to the version before needs none; any other still does. From the move on, the hooks of all of them run the new version, so
move it when you can reload them. A worker keeps the version it was dispatched with. It refuses, exits 2 and
leaves the link as it was when: the link is a file or a folder, points to something that is no Trampo folder or is
inside the workspace; a sync replay waits to be continued or dropped; the `python3` on `PATH` is older than 3.12; or
its own folder is not whole. For that it reads what the folder itself names: the list of hooks and each program in it, the push
check, `compiled.py`, every skill folder, and the version in each part. The refusal says what is missing. The move is one step, but a hook that
starts in that very instant may fail to find the folder, so move the link while the sessions are idle. The same command from the older folder is the way back. 0.14.0 and
earlier don't have it: there a person types the `ln -sfn` line it printed at the move.

Then ask the assistant to run `core/scripts/upgrade.py <workspace>`, with `--run <run>` when a run is open. From the
version the workspace pins to the one now installed, it lists what is to do, in order and with the file, and which steps
wait for an approver's typed yes. For each item of the run that is not done it says the phase, the versions
of its card sessions and what the change of version asks for it. `run.py state` and `run.py confirm <item>` tell what it
needs otherwise. It also shows the versions the run ran on, with the time and the session of each change, and the commit
that set `core_version` with its `Approved-by:` line, or that there is none. The command changes no file of the workspace. While the workspace pins an older version, its last line says which open sessions have to reload. `core/releases.json` holds that answer for
each version, and where it can't tell, the line says to reload. An open session's first prompt on the new version reads the same answer. An installed plugin needs the reload at each update, since its open sessions keep running the
hooks of the version before. It exits 0 when nothing is left, 1 when something is, and 2 when it can't
tell. Its steps start at 0.12.0; for older versions read the changelog.

Words that a release up to the pinned version brought, and your files still lack, come in a part of their own, for
example when `core_version` was changed first. Leave out what your team decided otherwise: that part doesn't count as
something to do, so the exit code stays 0 when nothing else is left.

### A workspace with full copies in `modes/`

Up to 0.27.0 setup copied each mode's text into the workspace. Such a copy still works, and it wins over every newer sentence
in the product. The health check and `upgrade.py` name it. `python3 -B <plugin>/core/scripts/mode_texts.py <workspace>` then
prints three lists for each copy and writes nothing:

1. what is Trampo's, word for word from any release, and goes;
2. what the team wrote, which stays under its headings: the whole file as it will be;
3. what Trampo's present text says and the copy doesn't, since it is newer, or the team took it out or worded it otherwise.

Read the third list with a person: each sentence in it applies afterwards. For one the team took out, write in the file what the
team decided. Look at the second list too: a kept sentence such as "It waits a day" may lean on one of Trampo's before it.
A sentence of Trampo's that the team only moved to another place counts as Trampo's.
Everybody who uses the workspace updates Trampo before the split: an older version reads only the workspace's file, and has almost
no instructions left afterwards.

With `--write` the command writes the second list, and removes a file with nothing of the team's in it. Where the team's words stood
beside Trampo's, they may have switched it off: a heading "Not used here", or "The next rules hold only on Fridays". Trampo's text then
applies everywhere again. So the command names each such place, with how many passages of Trampo's stood before and after it, and
leaves that file until a person has decided, written in it what shall not apply, and repeated the call with
`--read <name>=<hash>`, as the command prints it. The hash stands for the text that was shown: once the file has changed, by an edit or
a sync, look again. It says for each file what happened. The last line of each split is the command that brings back the old files of
that call, also when it failed halfway: before anybody goes back to an older version, run the one of each call. It refuses a file with
changes that aren't committed, and on `storage: files`, where no git brings the old text back: there a person edits by the lists.
A file with fewer than 10 passages of Trampo's is no full copy: the team repeats them on purpose, and they stay. Named in the call, it
shows the third list, which is what now applies beside a file wholly the team's own.

A team can also keep its copy. No release then lists what to change in it, and the third list shows what it lacks.

### The version line

The last step is to set `core_version` in `workspace.yaml` to the new version: the command starts from that line,
so afterwards it no longer shows the steps only a person can see, and lists missing words only in that part. On `storage: files` a session writes no memory file until the line is
changed: keep a copy of the list, and change the line before the steps a session does.
That file is a control file, so the change waits for an approver. An approver names a file in a control folder by its
path ("Yes, change slots/ask"). The folder's name, with or without the slash, opens nothing. `doctor` fails while the workspace pins a
`core_version` other than the installed core.

Moving from 0.10.x to 0.11.0, park running workers first, or resume them with `--plugin-dir` set to the install root:
a worker started with `--plugin-dir <install>/core` keeps that root, and its hooks then block every tool. The first
health check after that upgrade reads every runbook, including ones an older install skipped, so expect new FAILs for
runbooks without a stamp or step label; they are not caused by the upgrade. The
[CHANGELOG](../../CHANGELOG.md) entry for 0.11.0 gives the full steps.

## When a check fails

A shell command or a write that is refused with "the check for ... failed with an error" met a fault of Trampo. The same call is refused
each time, and an assistant can't repair it from inside the session. `Read` and `Grep` still work. A person does this in a terminal of their own:

1. Run the command that is needed now by hand.
2. Go back. Where sessions start through a link, run `upgrade.py <workspace> --switch <link>` from the last version's folder. For an installed
   plugin, `claude plugin disable trampo@trampo` switches it off until a repaired version is out: no gate asks and no secret file is guarded until then.
3. Type `/reload-plugins` in the session.
4. Write it up with `/trampo:report-issue`. The lines with `error` in `.trampo/state/hook-log.jsonl` name the check, and `/trampo:doctor` lists them.

## Troubleshooting

Run `doctor` first: it names what is wrong and what to fix. If something still fails and you want to report it, ask
the assistant to run `report-issue` with a line on what you were doing. It writes `reports/issue-<date>.md` with the
version, the platform, the failed step, the error text and the health check output, with the names of your team,
paths, repositories, addresses, item keys and secrets masked. Read it, then post it as a problem on the project's
tracker or in a pull request. Nothing is sent for you: [TELEMETRY.md](../../TELEMETRY.md) says what is collected and
masked. The doctor's first line says whether telemetry is on; `telemetry.py . off` turns it off at once.

Next: [Controllers and agents](Controllers-and-agents.md).
