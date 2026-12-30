# How it works

This page follows one piece of work from the ask to the shared result. The rules behind each step are in
`core/constitution.md`, and the detail is in `core/protocols/`.

## The life of a piece of work

The diagram answers: who does what, in what order, when a piece of work includes one gated action?

```mermaid
sequenceDiagram
  participant P as Person
  participant A as Assistant
  participant G as Gate hook
  participant V as Approver
  participant W as Workspace
  participant T as Team branch
  P->>A: asks for a piece of work
  A->>W: opens a session with a record and a ledger
  A->>W: reads memory by its read triggers
  A->>W: works and writes the record as things happen
  A->>G: runs a gated command
  G-->>A: refused, an approver's yes is needed
  A->>V: shows the exact draft and waits
  V->>A: types a yes that names the subject
  A->>G: runs the gated command again
  G->>W: writes an approve line to the ledger
  A->>W: closes with how the goal was checked
  A->>W: promotes durable facts to memory
  A->>T: commits its own paths and syncs
```

The same steps in words:

1. **Ask.** A person asks for work. A mode (ad-hoc session, card session, triage, review) says how that kind of
   work runs.
2. **Open.** The mode opens a session before it works. The session has a record at `sessions/<subject>/session.md`
   and a ledger at `telemetry/events/<sid>.jsonl`.
3. **Read.** At every start a hook says the memory routes and the gate rules. The assistant opens a memory file
   when its read trigger fires. Prior work is looked up before new work starts.
4. **Work.** The record is written as things happen. Every prompt that reaches an open session is counted by a
   hook as one touch.
5. **Gate.** A command the team listed as gated, or a change to a control file, waits for a person. The rule is:
   draft, show, wait.
6. **Approval.** The gate opens on an approver's own typed yes naming the subject (in that session, or with `window_yes: on` as the printed line in another window), on their bare yes through the
   ask slot, or on a standing grant. The hook writes the yes to the ledger when the action is tried, and
   from then on that yes opens no other gate for that subject. A yes
   with a condition is a new question. An unanswered ask is a no.
7. **Close.** A session ends `done` only with how the goal was checked. A card session also needs a QA verdict:
   the close reads the last `Verdict:` line of `sessions/<card>/qa-report.md` and refuses a done close unless it
   is `Verdict: PASS`, or a recorded skip (`Verdict: SKIPPED: <reason>`, no way to check it now) that an approver
   said yes to closing, naming the card. That is a read of one line in a file the assistant can write. It reminds a session that
   skipped QA; it cannot tell whether QA really ran or whether the helper that ran it was independent. Each prompt from a person that changed
   the work gets a cause, and each cause yields a memory change or a stated "no durable lesson". A card session
   also writes the system facts it learned into the system or flow runbook, and puts a `runbook:` line in its
   record: the paths changed, `none learned`, or `left in <where>` in a workspace without the runbooks part.
   Closing a card as done with no `runbook:` line prints a warning and still closes. The close is refused only
   when the line names a runbook that does not exist. The check cannot tell whether the facts are really in the
   runbook.
8. **Share.** On git the session commits only the paths it wrote and shares them with `core/scripts/sync.py`.

## The states of a session

The diagram answers: what states can a session be in, and how does it move between them?

```mermaid
stateDiagram-v2
  [*] --> Open: a mode opens the session
  Open --> Parked: parked, waiting for a person or a later sitting
  Parked --> Open: resumed under its own id
  Open --> Closed: closed with an outcome
  Closed --> [*]
```

A parked session stays open and is resumed under its own id. On a resume the assistant reads the record from the
team branch and restates its Next, Open and Decisions. A recorded decision is not asked again.

## Where things are written

The diagram answers: where does each kind of output of a session end up?

```mermaid
flowchart LR
  session["Session"] --> record["Record<br/>sessions or incidents"]
  session --> ledger["Ledger<br/>telemetry/events"]
  session --> memory["Memory<br/>one file per subject"]
  session --> known["Known issues<br/>defects outside the scope"]
  record --> branch["Team branch"]
  ledger --> branch
  memory --> branch
  known --> branch
  branch --> next["The next session reads it"]
```

- **Memory.** One fact, one entry, one file, dated, ending with a "How to apply" line. A claim about live state
  carries an "As of" line with the command that re-checks it.
- **A defect outside the scope** is recorded, not acted on. See "Found on the way" below.
- **No real user data** goes in the workspace. Documents, archives, screenshots and recordings stay out of git by
  default.

## Found on the way

A card stays on its acceptance criteria. When the work meets something else on the way, such as a security concern
while building an unrelated feature, it neither stops nor widens the card. It records the finding and carries on.
The diagram answers: what happens to a finding outside the card's scope?

```mermaid
flowchart TD
  meet["The work meets something<br/>outside its scope"] --> urgent{"Live exposure, data at risk,<br/>or urgent by the approval rules?"}
  urgent -- yes --> person["Tell a person now<br/>mark the entry escalated"]
  urgent -- no --> search["Search known issues<br/>by fingerprint"]
  person --> search
  search -- found --> sighting["Add a dated sighting"]
  search -- not found --> entry["Add a new entry<br/>for review"]
  sighting --> triage["People triage it later"]
  entry --> triage
  triage --> planned["Planned work"]
  triage --> declined["Declined"]
  triage --> fixed["Fixed"]
  meet --> card["The card carries on<br/>to its own criteria"]
```

- **The register** is `memory/shared/known-issues.md`. Other sessions and agents read it, so a repeat becomes a
  sighting on the same entry, found by its typed fingerprint, and never a second entry.
- **People decide** from its For review list, in their own triage, not inside the card. A later check that meets the
  same thing confirms whether the decision covered it.
- **The one exception** is urgency: a live exposure, data at risk, or what the team's approval rules call urgent is
  told to a person straight away and marked `escalated (<to whom, when>)`. It is still not fixed inside the card.
- **The result:** cards do not inflate, and nothing found is lost.

## Sharing a git workspace

Each person works in their own clone. A session commits only the paths it wrote and shares them through
`core/scripts/sync.py`, which replays local commits onto the team branch in a throwaway worktree. The checkout
itself is never pulled, stashed or rebased. Before the push, every local commit has been replayed, or was
skipped and is named because the team's copy already has it or replaying it changes nothing. A commit that git cannot
replay stops the sync, which names it, says why and leaves the branch as it was. The sync at a session start runs in the
background with no time limit. It sets such a commit aside, names it and shares the rest, and stops only when git fails
for every commit: it then names the first one, and all of them stay on the branch. When a sync stopped and
asked, `--continue` keeps what a person did in the folder it named: it takes over what they added or committed, and stops
and names the files when something there is in no commit. What a killed sync left half done, it does again. It resets or
removes a folder only when that is provably its own replay; otherwise it touches nothing and says what to type.
`--abort` drops the replay and every conflict settled in it.

An uncommitted edit to a file that origin also changed would stop the branch from moving. The sync takes such a file out
of the way in three cases. Origin's copy already holds it, or did at some time; for a `.jsonl` or `.tsv` file it is enough
that origin's copy holds every line. Or it only adds to origin's copy, or is an event ledger with lines origin lacks: what
was added is copied under the git folder and put back once the branch has moved. Where git converts line
ends, a ledger that git wrote with converted ends can then get its earlier lines twice. Or origin's newest version of the file
came after the file was last written: the file is then moved to a folder under the git folder, which the sync names, and
is not put back. When the sync stops before the branch has moved, or finds that a commit landed meanwhile, it puts back
at once what was added, each line once, and an untracked file that origin's copy holds. A file that another session
changed in between keeps that change. What the sync can't put back it names, with the folder of the copy. An edit to a
tracked file that origin's copy or its history already holds is not put back then. A line that another session writes
between the read of a file and its removal, or just before the sync replaces the file with its kept copy, can be lost,
with no copy. A second Ctrl-C, or a kill once the lines are set aside, leaves them only in the folder of the copy, under
`.git/trampo-sync-carry/` or `.git/trampo-sync-keep/`, without a message. Any other such edit stops the sync before the branch moves, with the files named; commits it
sent before that stay shared.

A sync that was killed while it set up its replay leaves a worktree with a setup lock. A later sync removes it once that
lock is an hour old, since by then no git of the killed sync still writes there.

Only one sync runs at a time in a checkout. A sync run by hand, `--continue` and `--abort` included, waits up to 60
seconds for the other one, says so once, and compares with origin only after that; then it stops with exit 3. The sync of
a session start and those an agent or `run.py publish` runs do not wait. A lock whose process is gone is taken at once.

When a push fails, the sync looks whether origin moved. If it moved, the commits are replayed again. If it did not, the
push was refused: the sync shows the refusal's own text once, removes the replay and stops, and the next sync starts over
with any new commits. A replay that holds a conflict someone settled is not removed without `--abort`: the
fix goes into a commit in its folder, then `--continue`. A session start counts a conflict as settled once every file of
it is added there. While one is still open it drops the replay with the files settled so far, unless an earlier
`--continue` took a settled conflict over. When origin can't be reached after a failed push, nobody knows
whether it took the commits, so the replay is kept for `--continue`. Commits that other sessions make during a sync are
sent by the same call, in up to 4 rounds, unless a conflict was settled or a commit set aside in it: then it stops and the
next sync sends them. If it stops after some commits were shared, it names the last of them.

The sync at a session start does not wait for a person there:
when such a folder is no longer provably its own (the workspace was moved, or a cleaner deleted files in it), it leaves
the folder as it is and replays the local commits in a new one. The next session start names the old folder once, because
a conflict settled there is not in the new replay. It also says when the last sync did not finish, and why. For everything it
asks of origin this sync has 300 seconds together. Then git and the program that holds its connection are ended, the replay and the lock go, and the commits stay on
the branch for the next sync. A sync that a person or a session runs has no such limit.

The stop hook holds a turn that leaves its own files, its session ledger or a file one of its shell commands wrote
uncommitted or unshared, and names each. A session start syncs in the background and installs git's hooks in the workspace
repository's own `.git/hooks` folder: `pre-push` and `prepare-commit-msg`. A hook already there is renamed to
`<name>.next` and still runs. A pipe, a device or a folder there is renamed to `<name>.aside`, and the person is told. Nothing outside the repository is written. When it replaces the push check of another install, it
says which version and folder were there and which are now. With `version_notice: on` it also says, at most once a day, that a newer version of Trampo is out. It reads that from a file, and sets off the question for the next
time without waiting for it. The `pre-push` hook
refuses when it cannot tell: a control-file change needs an `Approved-by:` line tied to a recorded yes. The gate refuses a shell command or a write when its check for
secrets, the ledger, control files or a gated action fails with an error, and the end of the turn tells the person which check failed.

## What is checked by code and what is not

Each rule in `core/constitution.md` says what checks it: a hook, a script, or nothing but the text. Several rules
are prose only. For example, opening a session at all, keeping a task list, and verifying before saying verified
are not enforced by code. Read [Security model](Security-model.md) for what the hooks stop and what they do not.

## Questions a team asks

**What happens when someone leaves?** What they learned while working is already in the shared repository: the
memory entries they promoted, the runbooks they wrote or corrected, and the record of every session they ran. A new
person, or a new agent, starts from the same files. Trampo has no onboarding course: a new person
[joins the workspace](Adopting-it.md#joining-a-workspace-that-is-already-set-up) and starts from its files.

**How did we do this project a year ago?** Open the session record for it, or search for it. Records, memory and
incidents are plain files, so the history is `grep` and `git log`:

```bash
grep -ril 'payment retries' sessions/ memory/ incidents/
git log --follow -p sessions/<subject>/session.md
```

The record says what was done (Log), when (dated lines and commits) and why (Decisions, with the person's words).
The assistant also looks up prior work before it starts new work, and triage scores each decision against the
prior one it found.

**Who approved that?** The gate hook writes each approval to the session's ledger, and a change to the files that
set the assistant's limits needs an `Approved-by:` line tied to a recorded yes before git will push it.

**What did we decide not to fix?** The known-issues register: each entry ends in a status, and a declined one says
who declined it and why.

Next: [The parts](The-parts.md).
