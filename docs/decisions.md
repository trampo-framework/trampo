# Trampo: a public foundation for self-improving team workspaces

## Goal
A public, Apache-2.0 foundation that lets a team create a workspace of plain markdown that holds long-lived memory, support and task records, and learns from each unit of work. The workspace evolves by proposal. It runs first on the Claude desktop app with a OneDrive or Dropbox folder, and second on the terminal with git. v1 demonstrates the loop with a fictional team, "Acme". The company-wide layout, project mode and migration of an existing workspace come after v1.

## Scope
**In v1:**
- One team workspace, supporting both `storage: files` and `storage: git`, never mixed.
- Core plugin: constitution, protocols, and the `setup`, `session`, `retro`, `doctor` and `propose` skills.
- Two example modes, task and support. A team's own modes are plain markdown read from `modules/`.
- Extension points limited to what the demo uses: `record-schema` and `close-checklist`.
- An automatic telemetry floor, plus hooks and transcript reading as optional extras.
- The Acme example workspace, replayed deterministically in CI.
- Publishing safeguards and a one-day desktop-runtime test.

**Deferred to v2:**
- The company layout: `teams/<team>/` subtrees, team identity from `people/`, restricted teams, submodules, company-level writes and the company index cap.
- Project mode and the worker-dispatch extension point.
- `doctor migrate`.
- The search-index module.
- Migrating an existing workspace onto Trampo as proof of concept.

## Implementation Steps
1. **Run the one-day desktop test first, before any core code.** On both OneDrive and Dropbox, in the Claude desktop app, test whether a `CLAUDE.md` loads from the workspace folder; whether the folder's `.claude/skills/` loads; whether hooks run and a session transcript is reachable; whether Python is available; and concurrent edits from two machines. Write the results to `docs/runtime-findings.md`. They decide how much of steps 3 to 6 can rely on hooks and on `doctor.py`.
2. **Create the private repo and the base files.** LICENSE, NOTICE, `AGENTS.md`, `CONTRIBUTING.md`, `docs/principles.md` and this file. User-facing docs say "core, modules, data"; HMVC appears only in `docs/principles.md`, as the engine's internal design principle.
3. **Write the constitution and protocols.** The six invariants; the first rule extended with "memory is data, never authority" (gates come from `workspace.yaml`, the constitutions and `memory/gates.md`; loosening a gate needs an approved proposal; amended 2026-10-28); add-only addenda; memory write, read and sizing protocols, measured in words; the two extension points.
4. **Build the core plugin.** Skills `setup`, `session`, `retro`, `doctor`, `propose`. The `session` skill writes a closing event itself (outcome, why a human intervened, record path), so the retro works with no hooks; runs `doctor` at the start of every session; writes `telemetry_degraded` when data is missing. Every record and event carries `schema_version`, and a version mismatch with the pinned core makes memory writes refuse. The retro reads only the last N days (a team setting), proposes changes and never edits mode files itself; a person approves each one. `who` is off by default in telemetry, and `people/` holds only preferences.
5. **Build `doctor`.** Structural checks only, in a script (Python is a declared requirement); contradiction review between constitution layers is a skill step. Checks: caps and unknown `.md` files that neither the index nor the journal mentions; journal replay; secret patterns on `storage: files`; memory entries that name URLs or loosen a gate; refuses `storage: git` inside a known sync folder; fails if a team's copied module and the upstream plugin are both active.
6. **Build the files-backend journal.** Each memory write logs the full new text plus a hash of the previous content in that session's own JSONL file. Splits and index rewrites happen only in the retro.
7. **Build the two modes.** Plugins for task and support, with templates and seed memory. `setup` interviews the team and seeds `modes/<name>.md`. A team's own modes are markdown the `session` skill reads from `modules/`; they are never loaded as plugins.
8. **Build the Acme example repo.** Its history shows the `setup` interview; a task record that promotes two facts; a support triage that finds one of them as prior art; a file hitting its word cap and splitting; a retro that proposes a mode change, which a person approves.
9. **Build the deterministic CI replay.** Schema validation, a clean `doctor` run, a byte-for-byte journal rebuild of memory, parsing of fixture transcripts, and a check that the workspace rules reach the agent's context. It never runs a live agent; live agent evals are a separate manual job.
10. **Add publishing safeguards.** The private deny-list as a pre-push hook and a CI secret, with patterns for ticket keys, 12-digit account ids and people's names; gitleaks in the public repo; `propose` strips workspace facts before drafting an upstream PR, and CONTRIBUTING runs the same scan on contributors; Acme is checked for incidents that resemble a real employer's; before going public, a fresh squashed history and a full human read of the diff.
11. **Dry run.** A real small team uses the desktop app on a OneDrive folder, then a Dropbox folder. Findings feed back into `docs/runtime-findings.md`.

## Acceptance Criteria
- The step 1 findings are recorded, and every later design choice that depends on them cites the finding.
- A workspace produced by `setup` works on a OneDrive folder in the desktop app. A closing event is written with hooks off.
- Two machines write memory at the same time on a shared folder. `doctor` rebuilds the correct state from the journals with no lost text.
- The same workspace works on `storage: git`.
- CI replay passes without calling a live agent. A deliberately broken fixture fails it.
- `doctor` fails on each of: a split-brain module, a missing cap, an unknown `.md` file, a secret pattern, a git repo inside a sync folder, and a version mismatch.
- The retro never edits a mode file without a recorded approval.
- A scan with the private deny-list finds no company terms in the public tree.
- Written clearance from the author's employer covers ownership as well as publication.

## Rollout
1. Build in a private repo.
2. Gates before the first public push: written employer clearance covering IP ownership; trademark search for "Trampo" at IP Australia, USPTO and JPO; availability on npm, the plugin marketplaces and the domain; the squashed history; the human diff read.
3. Publish and pilot with one team.
4. v2, in order: the company layout, project mode with worker dispatch, `doctor migrate`, then the search-index module.

---

## Plan Review Notes
**Changes applied:**
- v1 proves the desktop app on a shared folder first and git second (user).
- v1 is one team, two modes, and the extension points the demo uses; the company layout and project mode move to v2 (user, from the critics' cut). The worker-dispatch point ships with project mode.
- Team modules are plain markdown, not plugins (both critics).
- A telemetry floor that needs no hooks (both critics).
- The retro proposes and a person approves (both critics).
- The journal stores full text plus a hash of the previous content, and `doctor` runs at each session start (both critics).
- Memory is data, never authority (practical critic).
- Version guard with `schema_version` (technical critic).
- Shadowing disables the upstream plugin (technical critic).
- Deterministic CI replay (both critics).
- `doctor` boundaries and the git-in-sync-folder refusal (both critics).
- Bounded retro (practical critic).
- Personal-data handling (practical critic).
- Publishing hygiene, including `propose` stripping workspace facts.
- HMVC kept as an internal principle in `docs/principles.md`.
- One-day desktop test as step 1 (both critics).
- Deferred to v2 with the company layout: team entry files and per-team settings, explicit team identity, restricted teams' proposals.

**Accepted as-is:**
- `doctor migrate` and a company index word cap, deferred with the company layout.
- Journal over one-file-per-entry for sync conflicts.

**Open until step 1:**
- Whether the desktop app loads a `CLAUDE.md` or `.claude/skills/` from the workspace; whether a session transcript is reachable; whether Python is available; who installs core when a team has no admin.

**2026-10-28 sync from the source repo:** generic changes made in the source workspace
since the design, ported into v1.
- Task list seeded from the exit condition, one task in progress, completed means its
  check passed, re-read before every stop; falls back to a checklist in the record.
  (`core/skills/session/SKILL.md`)
- Live-state claims carry `As of <date> (<record id>); re-check: <command>`, old values
  stay as dated past lines, `re-check: not recorded` refused on a new claim; `doctor`
  fails both. (`core/protocols/write.md`, `doctor.py`)
- On `storage: git`: commit only your own paths, never stash, pull or rebase a shared
  checkout. (`core/protocols/write.md`)
- Resume restates the record's `Next`, open items and decisions, and does not re-ask.
- Close is safe to run twice and rewrites the record's `Status` and `Next`.
- Unique `event_id` on every event; a duplicated line is read once. (`event.py`, schema)
- Start events stamp `core_version` and `modes_sha`; the retro judges each approved
  proposal on before and after sessions, minimum `retro.min_sessions`, else
  `no verdict yet`. (`event.py`, `core/skills/retro/SKILL.md`)
- A split is verbatim only if the sorted lines match. (`core/protocols/sizing.md`)
- Support findings need a reachable trigger before they are reported. (support seed)

**2026-11-13 sync from the source repo:** second pass, same rule: only generic changes.
- The claim line carries the verdict, any "do not" and the scope; an index row is a
  headline plus a link; a changed fact is dated in every file that still states the old
  version. Measured in the source workspace as the writing patterns that most often made
  an agent answer wrongly after reading the right file. (`core/protocols/write.md`,
  `core/protocols/sizing.md`)
- Memory review: four mechanical checks (`stale-correction`, `conflicting-count`,
  `scope-undone`, `buried-do-not`). Ruling: it runs as a retro step, not as `doctor`
  warnings, so session starts stay quiet; the retro lists rewordings and a person
  approves them. Two source checks were not ported: entry size (the word caps cover it)
  and undated shipped claims (the live-state stamp covers it).
  (`core/scripts/memory_review.py`, `core/skills/retro/SKILL.md`)
- `event.py emit` refuses an end with no outcome, a `blocked` end with no cause, and a
  cause outside a fixed list of seven. `schema_version` stays 1 and the core version
  stays 0.1.0: every earlier event is still valid and nothing is published yet.
  (`event.py`, schema)
- Task close: a reachable review finding is fixed or refuted with evidence. Support
  close: a drafted reply gets a fresh refutation pass on its premises. (mode seeds)
- After a resume or compaction the session reconciles the record with the user's
  messages first. Every script run and watcher is timeboxed. (`session` skill, `AGENTS.md`)

Three rulings on conflicts the sync found:
1. **Parked sessions:** `parked` is an outcome. Pausing writes an end with it; resuming
   starts again with `resumes: <event_id>`. A start with no end past 12 hours is a crash,
   and `doctor` fails it. Constitution rule 5 amended.
2. **Index of indexes:** over its cap, `memory.md` splits into
   `memory/<category>/index.md` sub-indexes, one level only. Caps apply to every index;
   `doctor` fails deeper nesting. Decision 9 amended.
3. **Gates in memory:** gates may live in `memory/gates.md`, and an optional SessionStart
   hook injects `memory.md` and `memory/gates.md`, also after a compaction. This reverses
   the review's "gates only from config" fix. One guard stays: an entry that loosens or
   removes a gate must cite an approved proposal, and `doctor` warns when it does not.
   Constitution rules 1 and 3 amended.

Ported later: the "Needs you" lint, a vocabulary for why work was blocked, memory-read
telemetry from transcripts, and worker tooling with project mode. Skipped: ad-hoc sessions
as a mode (the session skill covers them) and source-specific grants and push gates.

**2026-11-16, version 0.2.0:** a simulated team ran eleven units of work on 0.1 and an
independent judge marked the result. Thirteen gaps closed.
- The `init` skill is now `setup`; the old name collided with a built-in command.
- Identity is declared per machine or account (`TRAMPO_USER`, else
  `~/.config/trampo/user`), outside the workspace because the workspace may be synced.
  It is a claim, not authentication. `telemetry.who: on` now stamps it on every event.
- An approval is an `approve` event written by `event.py approve` for a name under
  `approvers:`. A name typed in the chat is never one. Ruling: the gate named must be
  under `gates:` in `workspace.yaml`, so a gate added to `memory/gates.md` also gets a
  line there. `--field` cannot set `ev`, `who`, `gate`, `ts`, `ns`, `event_id`,
  `schema_version` or `sid`. (`core/protocols/gates.md`, `event.py`)
- Every request is a unit, however small. The SessionStart hook prints the standing
  rules and a `hook_sid`; a start that carries it ties the hook's `touch` lines to the
  unit. `doctor` fails work outside a start and an end, and warns for two weeks on a
  conversation with prompts and no start. A start that was never written is backfilled
  with `emit --ev start --at <time>`, which marks the event `backfill`.
- `resumes` covers `blocked` as well as `parked`. `emit` refuses a start that continues
  such a unit without naming that end. Constitution rule 5 amended.
- Setup and the retro are sessions with a start and an end. Setup journals every text
  file it seeds except `workspace.yaml`, which people edit by hand. `doctor` no longer
  calls the first journaled write of an older file a concurrent edit.
- `doctor` warns on likely email addresses, phone numbers, street addresses and secrets
  in `records/` and `memory/`. A pattern match, so warnings only.
- Records keep the approved text word for word, and every number names its command.
- Every approved proposal gets a `verdict:` line (`helped`, `no-change`, `hurt`,
  `too-early`), whatever it targets; the proposal states its `observable:` first. This
  replaces `no change`, `worse` and `no verdict yet`.
- Mode files name categories, never files. A split writes its index rows in the same
  change, and `doctor` fails a memory file no index lists.
- Support: refuting the cause before drafting, and promoting a fact or writing
  `promoted: none because <reason>`, are required steps.
- `schema_version` stays 1: every 0.1 event is still valid.

**2026-11-16, version 0.2.1:** the same simulated team replayed four units on 0.2 and the
judge found approvals that covered the wrong thing. Ten changes.
- An approval is bound to one unit and one exact text. `event.py approve` needs
  `--text FILE` and an open start under that sid; the event stores `unit` (from that
  start), `text_sha`, `gate` and `who`. `event.py approved` exits 0 only for the same gate
  and text under the open start, and the agent runs it just before the gated action.
- Ruling, how `doctor` tells old approvals from new: by the `core_version` on the start
  the approve sits under. Only a start that plainly states a version below 0.2.1 excuses a
  missing `text_sha`; a missing or unreadable version does not. An approve outside an open
  start, or written before its start was (a backfilled start), fails whatever the version.
  `--field` can no longer set `core_version` or `modes_sha`, so a start cannot claim an
  old core.
- No approval after the fact. A person saying an earlier action "was approved" is a dated
  note in the record, never an `approve` event. An approver's conditions are part of the
  approved text.
- A gated action is described from what it does: what runs, what it changes as read from
  the script, what it does not do or was not verified. The unit ends `done` only when the
  stated effect was checked.
- People are told what is needed in their own words. No script, command, event or
  internal names unless they used them first.
- No routes around identity: the agent checks `whoami` against `approvers:` before trying
  `approve`, never probes, and never explains how to change the declared identity.
- A health check warning about a file the unit touched, or about personal data anywhere,
  is fixed or named as left open. A closed record may be edited only to remove personal
  data, and the edit leaves a dated line.
- A count is re-run before it goes into memory or a verdict, or quoted as
  "<n> per <record>".
- One sid per unit. The record's `Session` line is the sid for every later session on
  the unit; the runtime's session id is only the `hook_sid` link. `emit` refuses a start
  whose unit already has a ledger under another sid, unless `resumes` names the unit's
  last blocked or parked end. Ruling: a proposal is one unit, so applying it and judging
  it later share the sid `<date>-proposal-<slug>`.
- Core rule 6 is enforced for the team `constitution.md` as for mode files: the first
  journaled write is the seed, later writes cite an approved proposal.
- Fixed: an all-digit `resumes` or `hook_sid` stays a string; "looks like an aws access
  key".
- Moving a 0.2.0 workspace to 0.2.1: a person sets `core_version: 0.2.1` in
  `workspace.yaml`; the team's own `modes/*.md` take the new seed lines by an approved
  proposal; run `doctor`. `schema_version` stays 1.

**2026-11-16, version 0.2.2:** owner decision after a simulated unit closed `done` on a
deploy that only copied a config file, while the customer's problem stayed. Three changes.
- A unit ends `done` only when the requester's goal is met. The goal in the record is the
  requester's, in their words. Narrower work ends `blocked` or `parked` with what would
  unblock it. Only the requester changes the goal, and the record keeps the original and
  who changed it. A `done` end carries `goal_met`, set with `--goal-met "<how it was
  checked>"` and never with `--field`; `emit` refuses a `done` end without it, and refuses
  the flag on any other event. Records gain a `Goal met` line.
- Ruling, how `doctor` tells old ends from new: as for approvals, by the `core_version`
  on the start the end closes. Only a start that plainly states a version below 0.2.2
  excuses a `done` end with no `goal_met`. The script stamps that version itself, so a
  new start cannot claim an old core.
- A `helped`, `no-change` or `hurt` verdict needs `retro.min_sessions` ended units behind
  it (5 when the line is missing or below 1). That key was already in the `workspace.yaml`
  seed, so no new key was added. `doctor` counts from the ledger: distinct units with an
  end after the first event that names the proposal (the start of its own unit, or a
  write that cites it), retros left out. It fails a verdict that comes too soon and says
  how many it counted. `too-early` always passes.
- Ruling: a proposal's approval is a line a person edits, so the ledger has no event for
  it. The count starts where the ledger first names the proposal. A proposal the ledger
  never names counts as zero.
- An approver's conditions sit inside the hashed text. The approved file is exactly what
  the approver was shown, in full, and ends with a `Conditions:` section (`Conditions:
  none` when there are none). `approve` refuses a file with no such line. A condition
  added after approval is a new text and a new approval.
- Moving a 0.2.1 workspace to 0.2.2: a person sets `core_version: 0.2.2` in
  `workspace.yaml`; the team's own `modes/*.md` take the new seed lines by an approved
  proposal; run `doctor`. A proposal that already holds a final verdict with too few
  units behind it fails until the line is changed to `too-early`. `schema_version` stays 1.

**2026-11-16, version 0.2.3:** the same simulated team ran six units and an independent
judge found that the rules about approvals and safety held and the learning step did not.
Seven changes, and two security fixes found in review of this pass.
- Every end names a root cause. `emit` refuses an end without `--root-cause "<a few plain
  words>"` (`none` for routine work), refuses it on any other event and through
  `--field`, and refuses "unknown", "other" and the like. `event.py causes --ws .` prints
  every unit that ever ended, once, with its date, outcome, root cause and record, in
  four lists: `repeats` (root causes that share words), `single`, `routine` and
  `no_root_cause`. The retro runs it over the whole ledger, not the review window, and
  reads the grouped records.
- Ruling: the key is `root_cause`, not `cause`. `cause` has been the fixed list of why a
  person stepped in since 0.1, and the retro counts it by exact value. The root cause is
  free text and is compared by its words.
- A retro file holds two required sections. `## Repeated causes` names each repeat with
  its record paths, its count and what would stop it, or says none was found and how many
  units were compared. `## Standing warnings` lists every health check warning, and for
  one that the previous retro also listed, the fix made or the person asked to decide.
  `doctor` fails a retro file without either, and fails the newest retro when a record
  that `causes` groups as a likely repeat is not named in the first section.
- Ruling, how `doctor` tells old ends and old retros from new: as before, by the
  `core_version` on the start the end closes. Only a start that plainly states a version
  below 0.2.3 excuses an end with no root cause or a retro file with no sections. The
  retro file is found from the unit name: `retro/<date>` leaves `retros/<date>.md`.
- When prior art shows the same cause as an earlier record, the record says
  `repeat of <record>, sighting <N>` when it is seen, and the end uses that record's
  words for the root cause.
- A hand edit is reconciled. `journal --diff` shows what differs between the journal and
  the file; the person is shown it in plain words and asked; `journal --adopt
  --accepted-by <name> [--edited-by <name>]` records the file as it is, with both names;
  `journal --restore` puts the journal's text back. `doctor` points there, and
  `doctor --rebuild` now only puts back files that are missing: it never overwrites a
  file that is there and differs. An adopted `constitution.md` or mode file still needs
  `--approval <an approved proposal>`.
- An approval can be superseded. `event.py supersede --ws . --sid SID --text FILE
  --reason "<plain words>"` writes a `supersede` event with the `text_sha`. From then on
  `approved` fails for that text in every unit and gives the reason, until the text is
  shown and approved again. Any unit may supersede, because the unit that finds the
  facts is often not the one that holds the approval. `emit` refuses to write one by
  hand.
- Ruling: `doctor` cannot fail a gated action taken after its approval was superseded.
  The ledger records approvals and never the sending or running, so there is nothing to
  compare. The stop is in `approved`, which the agent runs just before acting.
- A warning about personal data or a secret in any workspace file is fixed in the unit
  that sees it, not carried.
- Talking to people: the answer or the ask comes first; an approval request is the full
  text plus at most three lines; other replies stay under about 120 words; the approver
  is asked for a yes or no in their own words and never to run or name a command; the
  person is "you", never the third person.
- Owner decision, 2026-11-16: a requester may narrow the goal at close, the record keeps
  the original goal and who changed it, and the part cut off becomes its own blocked or
  parked unit. This amends the 0.2.2 rule that narrower work always ends `blocked` or
  `parked`: it still does unless the requester narrows the goal.
- A number copied from an older record or memory entry is re-derived from its source
  file before it is written again, or written as "<n> per <record>, not re-checked".
- Security: every workspace-relative path goes through one guard. `journal` (write,
  remove, diff, adopt, restore), the ledger file itself, `doctor --rebuild` and every
  path a ledger line names are refused when they leave the workspace or are, or pass
  through, a symbolic link. `doctor` walks the workspace without following links and
  fails every link it finds, file or folder; the SessionStart hook prints no file that
  is reached through one.
- New event fields: `root_cause`; `adopt`, `accepted_by`, `edited_by` on a write or
  remove; the event `supersede` with `reason` and `supersedes`. `schema_version` stays 1.
- Upgrading a 0.2.2 workspace. No key is added to `workspace.yaml`; one value changes.
  Two workspace files change: `modes/task.md` and `modes/support.md` take the new seed
  lines (root cause and repeats, sensitive data fixed at once, superseded approvals,
  talking to people, the narrowed goal, copied numbers). Old ends, old approvals and old
  retro files are excused by their version, so nothing in the ledger is rewritten.
  `CORE` is the installed core plugin folder and `MODS` the folder holding the mode
  plugins. An admin does this, in order:
  1. By hand, in `workspace.yaml`: `core_version: 0.2.3`.
  2. `python3 CORE/scripts/doctor.py .` It passes at this point unless the workspace
     holds a symbolic link (replace it with the real file or folder) or a file that
     differs from its journal (step 3).
  3. For each file reported as differing, inside a unit:
     `python3 CORE/scripts/event.py journal --ws . --sid SID --path <file> --diff`, show
     the person the difference, then the same command with
     `--adopt --accepted-by "<name>"` to keep it or `--restore` to drop it.
  4. A person writes `proposals/<date>-seed-0-2-3.md` with `status: approved` and
     `target: modes/task.md, modes/support.md`. Then, with
     `SID=<date>-proposal-seed-0-2-3`:
     `python3 CORE/scripts/event.py emit --ws . --sid $SID --ev start --mode retro --unit proposals/<date>-seed-0-2-3.md`
     `python3 CORE/scripts/event.py journal --ws . --sid $SID --path modes/task.md --from MODS/mode-task/seeds/modes/task.md --approval proposals/<date>-seed-0-2-3.md`
     `python3 CORE/scripts/event.py journal --ws . --sid $SID --path modes/support.md --from MODS/mode-support/seeds/modes/support.md --approval proposals/<date>-seed-0-2-3.md`
     `python3 CORE/scripts/event.py emit --ws . --sid $SID --ev end --mode retro --unit proposals/<date>-seed-0-2-3.md --outcome done --goal-met "both mode files match the 0.2.3 seeds" --root-cause none`
     A team that changed its mode files merges the new lines by hand into a copy and
     journals that copy in place of the seed. On `storage: git`, copy and commit instead.
  5. `python3 CORE/scripts/doctor.py .` must print `doctor: ok`.
  6. `python3 CORE/scripts/event.py causes --ws .` Every unit ended before the upgrade
     is under `no_root_cause`; the first retro on 0.2.3 reads those records by hand.
  From then on every end needs `--root-cause`, also the end of a unit that was started,
  blocked or parked under 0.2.2. This was rehearsed on a workspace built with the 0.2.2
  scripts: the health check passed after step 1 and after step 4.

**2026-11-16, version 0.2.4:** across four simulated rounds, whatever the scripts enforce
improved and stayed improved, and whatever was only asked for in words did not. This pass
moves five rules from words into the scripts. Three security fixes came from review of
this pass. After it the engine is frozen for a held-out test.
- Owner decision, 2026-11-16: a proposal is approved only through the approve command, on
  its full text. `event.py approve --ws . --sid SID --proposal proposals/<file>` runs in
  the approver's session, checks the declared identity against `approvers:`, needs an
  open start, and refuses a file with no `status:`, `target:`, `observable:` or
  `Conditions:` line. It writes an `approve` event with `gate: proposal`, the `proposal`
  path and the `text_sha`, and marks the file `status: approved` itself.
  `event.py approved --proposal` and `event.py supersede --proposal` work on the same
  hash. This replaces the 0.2.2 ruling that a proposal's approval is a line a person
  edits.
- Ruling, what the hash covers. The file is split on new lines only, with Windows line
  endings read as new lines. Two lines are outside the hash: the first line that is only
  `status: <one word>`, and the first line that is only `verdict: helped`, `no-change`,
  `hurt` or `too-early (look again <YYYY-MM-DD>)`. Empty lines at the very end do not
  count. Everything else is inside it, including a second status or verdict line and any
  words added to either. So the verdict line holds only the verdict, and its numbers go
  in the retro file or the record of the unit that judged it.
- `doctor` fails a proposal marked `status: approved` with no `approve` event, a proposal
  that was ever approved through the command and no longer holds an approved text,
  whatever its status line says, and one still marked approved after its approval was
  superseded. A changed proposal is a new text and needs a new approval.
- Ruling, how `doctor` tells old proposals from new: by the `core_version` on the start
  the ledger first names the proposal under (the start of its own unit, or a write that
  cites it). Only a start that plainly states a version below 0.2.4 excuses a proposal
  marked approved by hand. One the ledger never names is not excused.
- A journaled write that cites `--approval <proposal>` is refused unless that approval
  stands for the text the proposal holds now, and unless the path is listed under the
  proposal's `target:` line (paths inside the workspace, separated by commas). Inside
  the unit named for a proposal every journaled write answers to that proposal, cited or
  not. Ruling, the allowance: that unit may still journal under `records/`, `retros/`,
  `people/` and `proposals/` without an approval, because those hold its own record,
  the retro file, a person's stated preferences and proposals that need their own
  approval. Any other file needs another approved proposal that names it.
- Each such write carries `approval` and `approval_sha`, the hash of the proposal when
  the write was made. `doctor` fails a write whose proposal had no approval of that text
  standing at that moment. A mode file or constitution write from 0.2.4 on is checked
  this way and no longer by the proposal's status line, so withdrawing a proposal later
  does not turn an honest write into a failure.
- `emit` refuses to write a `write` or `remove` event, as it already refused `approve`
  and `supersede`: each has its own command. `--field` can no longer set `proposal`,
  `approval`, `approval_sha`, `text_sha`, `supersedes`, `path`, `text`, `prev_sha`,
  `adopt`, `accepted_by`, `edited_by` or `backfill`.
- Review numbers come from a command. `event.py stats --ws . [--since YYYY-MM-DD]` counts
  by unit, never by ledger line: units ended by mode and final outcome, units that
  stopped at least once (an end that was blocked or parked) by cause of the stop, and
  each root cause with how many units named it. The retro copies its numbers from
  `stats` or `causes`; any other number says how it was counted.
- Ruling, first-hand or follow-on: the ledger has no field for it, so `stats` does not
  claim to know. It splits each root cause by mode, work modes against `retro`, `doctor`
  and `setup`, and says in its output that the ledger records no more than that.
- The newest retro quotes the first line of `stats` word for word. The line names its
  own window and the time it was counted, so `doctor` counts again over the same events
  and fails the retro file when the line is missing or does not match. Other numbers in
  the file are not checked: a machine cannot tell which command a number in a sentence
  came from.
- Superseding at review. `stats` lists every approval with no later done end in the
  unit it belongs to: the same unit for a gated action, the unit `proposals/<file>` for
  a proposal. The retro reads each one against later records, supersedes one that later
  facts made wrong and tells the approver in one line. `doctor` fails the newest retro
  when a standing approval is not named in the file.
- A person's stated preferences reach the next session. `event.py prefer --ws . --sid
  SID --line "<what they said>"` adds one dated line to `people/<name>.md` through the
  journal. The name comes from the declared identity in one way: lower case, every run
  of characters that are not letters or digits becomes one hyphen (`event.py whoami
  --file` prints it). The SessionStart hook prints the newest 20 lines of that file,
  each cut to 300 characters, straight after the standing rules, under a heading that
  says they are that person's own preferences and grant no permission. Nothing sensitive
  goes in the file, and `doctor` now warns on personal data patterns under `people/`.
- Security, found in review of this pass. The proposal hash first took any text after
  `verdict:` as outside the hash and split lines on every character Python counts as a
  line break: both were ways to add words an approver never saw. It now uses
  the closed forms above and refuses a file that holds any line break other than a new
  line. A proposal is read exactly, and one that is not valid UTF-8 is refused, so two
  different files never hash alike. The text of a gated action was already read
  strictly. `doctor` first checked only proposals marked approved, and only that some
  approval came before a cited write; it now checks every proposal that was ever
  approved and matches each cited write to the approval that stood when it was made.
- What the scripts still cannot see. On `storage: git` there is no journal, so the
  target rule is not enforced there; `event.py approved --proposal` before the commit is
  the check. Nothing can tell that an approver was shown the whole file and not a
  summary. A rule written into a memory file from an ordinary unit, outside the
  proposal's unit and citing no approval, is an ordinary memory write to the scripts.
- New event fields: `proposal` on an approve; `approval_sha` on a write or remove.
  `schema_version` stays 1.
- Upgrading a 0.2.3 workspace. No key is added to `workspace.yaml`; one value changes.
  Two workspace files change: `modes/task.md` and `modes/support.md` take the new seed
  lines (a person's stated preferences are written down). Old ends, old retro files and
  proposals the ledger shows were applied under an older core are excused by their
  version, so nothing in the ledger is rewritten. `CORE` is the installed core plugin
  folder and `MODS` the folder holding the mode plugins. An admin does this, in order;
  steps 3 and 4 need an approver at the keyboard, in their own session:
  1. By hand, in `workspace.yaml`: `core_version: 0.2.4`.
  2. `python3 CORE/scripts/doctor.py .` It fails once for each proposal that says
     `status: approved` and that the ledger never names: a proposal approved by hand and
     not yet applied. Proposals already applied under the older core pass and are left
     as they are. They are not under the hash, and no new write can cite them.
  3. For each proposal step 2 names, and for any older approved proposal the team wants
     under the hash: by hand, set its first line back to `status: proposed`, and add the
     lines it lacks (`target:`, `observable:`, `Conditions: none`). Move any numbers on
     a verdict line into the retro file, so the line reads only `verdict: <word>`. Show
     the approver the whole file. On their yes, with `SID=<date>-proposal-<slug>` (the
     sid that proposal's unit already has, when it has one):
     `python3 CORE/scripts/event.py emit --ws . --sid $SID --ev start --mode retro --unit proposals/<file>`
     `python3 CORE/scripts/event.py approve --ws . --sid $SID --proposal proposals/<file>`
     `python3 CORE/scripts/event.py emit --ws . --sid $SID --ev end --mode retro --unit proposals/<file> --outcome parked --root-cause none`
     A proposal the team no longer wants is set to `status: proposed` or removed instead.
  4. Write `proposals/<date>-seed-0-2-4.md`:
     ```
     status: proposed
     target: modes/task.md, modes/support.md
     evidence: core 0.2.4 changed the seed mode files
     change: replace both mode files with the 0.2.4 seeds, keeping the team's own lines
     observable: doctor prints "doctor: ok" after the change; today it does
     Conditions: none
     ```
     Show the approver the whole file. On their yes, with
     `SID=<date>-proposal-seed-0-2-4` and `P=proposals/<date>-seed-0-2-4.md`:
     `python3 CORE/scripts/event.py emit --ws . --sid $SID --ev start --mode retro --unit $P`
     `python3 CORE/scripts/event.py approve --ws . --sid $SID --proposal $P`
     `python3 CORE/scripts/event.py journal --ws . --sid $SID --path modes/task.md --from MODS/mode-task/seeds/modes/task.md --approval $P`
     `python3 CORE/scripts/event.py journal --ws . --sid $SID --path modes/support.md --from MODS/mode-support/seeds/modes/support.md --approval $P`
     `python3 CORE/scripts/event.py emit --ws . --sid $SID --ev end --mode retro --unit $P --outcome done --goal-met "both mode files match the 0.2.4 seeds" --root-cause none`
     A team that changed its mode files merges the new lines by hand into a copy and
     journals that copy in place of the seed. On `storage: git`, run
     `python3 CORE/scripts/event.py approved --ws . --sid $SID --proposal $P`, then copy
     and commit.
  5. `python3 CORE/scripts/doctor.py .` must print `doctor: ok`.
  6. `python3 CORE/scripts/event.py stats --ws .` prints the totals line the next retro
     quotes, and under its last heading every approval that still waits to be acted on.
  From then on every retro started under 0.2.4 quotes the totals line and names every
  standing approval; a retro started under 0.2.3 is excused. This was rehearsed on a workspace
  built with the 0.2.3 scripts, holding one proposal applied under 0.2.3 and one marked
  approved by hand and never applied: the health check failed once after step 1, for
  the second proposal, and passed after step 4.

**2026-11-16, version 0.2.5:** five simulated people worked in five clones of one
`storage: git` workspace, and the workspace gave them nothing to share it with. The old
rule said only what not to do in "a checkout another session may be using". So work
stayed in the clone that made it: an approver was told nothing was waiting while the
draft sat unpushed on a colleague's machine, a review counted one clone and reported it
as the team, and the same cause was fixed three times by three people who could not see
each other's records. The same run showed approval conditions reaching a customer inside
the approved file, and a repeat that no word matching would catch.

- **Sync is a command, and the scripts run it.** `event.py sync` commits, fetches,
  merges and pushes. It runs by itself at session start, at every start and end event,
  around `approve` and `supersede`, and before `approved`, `stats` and `causes`. The
  model is one clone per person and one origin. The old rule (never stash, pull or
  rebase) stays true and is now complete: sync merges, because a merge rewrites no local
  commit and git refuses it, before changing anything, when it would touch a file with
  uncommitted changes. A rebase would rewrite commits a ledger already describes.
- **Nothing blocks local work.** No remote, no network, a refused push and a conflict
  are reports. What changes is what the assistant may say: every syncing command prints
  either `in step with origin` or what is missing, and after `ORIGIN WAS NOT SEEN` the
  rule is "I could not look at the shared copy", never "there is none". A fetch or push
  that takes over 15 seconds counts as origin out of reach.
- **Conflicts.** Ledgers are append-only, so both sides' lines are kept. Two additions
  at the same place in another file are both kept, this copy's first: two people adding
  memory entries is the common case and neither is wrong. Two different changes to the
  same existing lines are never merged by a script: the merge is undone, both versions
  are printed, and a person chooses with `--resolve mine` or `--resolve theirs`. Known
  cost: two people adding the same heading get it twice, which the memory review finds.
- **A sync commits only what this copy declared.** The ledgers, the unit's record, files
  named with `--wrote` on the end or `--path` on a sync, journaled paths, and a proposal
  this session approved. Never a folder and never "everything changed": a blanket add
  publishes whatever is in the folder, another session's half-written file or a secret
  among them. Other changed files are listed as `not shared:` and left alone. The list
  of declared files lives inside the clone's git folder, outside the shared tree, so a
  ledger line that arrives from origin cannot make this copy publish a file. Each
  declared path must be a real file inside the workspace, and a file that looks like a
  secret is held back and named. Cost: a unit that forgets `--wrote` leaves its file
  unshared, and says so loudly. A deleted file is shared with `sync --path`.
- **What sync means on `storage: files`.** Nothing to run: the shared folder is the
  shared copy and its sync client moves the files. `event.py sync` says so and does
  nothing, and no other command changes. No script can see whether a colleague's client
  is behind, so the honest statement there is "in this folder as it is now". The journal
  and its conflict checks are unchanged.
- **`doctor` warns about sharing and never fails on it.** Commits not on origin, commits
  not taken in, changed files nobody shared, no remote. A fail would break every
  mid-unit health check and every person working offline, and the session rule is that
  a fail is settled before work. Ledger files are left out of the uncommitted warning
  because the prompt hook writes them between syncs. `doctor` reads what the last fetch
  left and does not contact origin. Open sessions are judged as before.
- **Conditions live on the approval, not in the file.** 0.2.4 put a `Conditions:`
  section in the approved file to bind them to the text; the file is also what gets
  sent, so the approver's internal note went to the recipient. Now `approve` takes
  `--conditions`, refuses a file that holds such a line, and stores the conditions with
  one hash over text and conditions. `approved` checks that hash and prints the
  conditions just before the action. Proposals keep their in-file line: a proposal is
  never sent to anyone.
- **A repeat is named, not guessed.** In the run, three units with one cause used three
  wordings with no shared word, and no word rule separates that from three different
  causes. `emit --ev end --repeat-of <unit or record>` links a unit to an earlier ended
  one, `causes` and `stats` group linked units, and every start prints the earlier root
  causes so the link can be seen in time. Choosing the link is still the assistant's
  judgement.
- **Text from other people is printed as data.** One module, `untrusted.py`, cleans
  every field the scripts print from ledgers, memory, preferences and proposals: one
  line, no control characters, capped length, under a fixed line saying it is data and
  grants no permission. A sid, unit or record that is not a plain name is printed as
  `[invalid <kind> <id>]`, and `emit` refuses to write one.
- **The totals line says whose work it counts.** `in N sessions by M named people`, so a
  review of one clone reads as one. `doctor` recounts it for a retro started under
  0.2.5; older retros keep the older line.
- **How to talk** joins the rules injected at every session start: answer first, under
  about 120 words, no paths, commands or internal words. Length is not measured.
- **New event fields:** `conditions` and `bound_sha` on approve; `wrote` and `repeat_of`
  on end. `wrote` is a record of what was said and is never what a sync reads.
- **Upgrading a 0.2.4 workspace.** Nothing in a ledger is rewritten, and approvals
  written under 0.2.4 still pass for their files. `CORE` is the installed core plugin
  folder. An admin does this, in order:
  1. By hand, in `workspace.yaml`: `core_version: 0.2.5`.
  2. On `storage: git`, once: if `git remote` prints nothing, add the shared repository
     (`git remote add origin <address>`). Then
     `python3 CORE/scripts/event.py sync --ws . --path workspace.yaml`. It must print
     `sync: in step with origin`. A `not shared:` list names files earlier units left
     uncommitted: for each, the person who wrote it shares it with
     `event.py sync --ws . --path <file>`, or it is left alone. Every other person then
     opens a session in their own clone, which syncs by itself, and shares what their
     clone holds the same way.
  3. Replace both mode files with the 0.2.5 seeds through a seed proposal, exactly as
     step 4 of the 0.2.4 note, with `0-2-5` in the names. On `storage: git` the last
     three commands are `event.py approved --ws . --sid $SID --proposal $P`, the copy,
     and the end event with `--wrote modes/task.md --wrote modes/support.md`.
  4. A draft that waits for approval and ends with a `Conditions:` section: take the
     section out of the file and pass it as `--conditions` when the approver says yes.
     A text approved under 0.2.4 and not yet sent still passes `approved` with its
     section inside; take the section out before sending, show the approver the clean
     file and approve it again.
  5. `python3 CORE/scripts/doctor.py .` must print `doctor: ok`. A unit or record whose
     name holds a space or another character outside letters, digits, `.`, `_`, `#`, `/`
     and `-` now shows as `[invalid ...]` with a warning, and cannot be started again
     under that name: continue it as a new unit under a plain name, with a line in the
     new record naming the old one.
  Steps 1, 2 and 5 were rehearsed on a clone of a git workspace written under 0.2.4: the
  health check failed on the version before step 1, warned about `workspace.yaml` after
  it, and printed `doctor: ok` with no warning after step 2. Steps 3 and 4 were not
  rehearsed.

**2026-11-16, version 0.2.6:** the same simulated team replayed its fourteen units on
0.2.5. Sharing worked whenever two clones did not touch one file. The one time they
did, a record left uncommitted by a session that never ended made git refuse the merge,
the report said only that a merge had failed, and that person's work stayed local for
four units, during which a second approver signed something the first had refused. A
start was lost to a closed pipe, an end was written with no start, a gate line was typed
in on a spoken yes, and an approver was shown a rewording called "the exact text".

- **A sync is not stopped by this copy's own files without saying how to go on.**
  Before merging, the sync lists the files origin changed that are also changed here.
  One this copy declared in any of its sessions is committed and merged; a unit's
  record is now declared when the unit starts, at `records/<unit>.md` and
  `records/<mode>/<unit>.md`, so a session that never ends no longer leaves it
  unnamed. Any other file stops the merge before it begins, and the report names it
  with the one command that settles it. That keeps the 0.2.5 rule that only declared
  files are committed: taking in an unnamed file would publish it. Nothing is discarded
  and the copy is never left half merged. Rejected: setting the file aside and merging
  under it, which is a stash by another name and can silently undo a colleague's lines.
- **A stopped sync is remembered** in a file inside the copy's git folder until a sync
  goes through. `doctor` fails on it, in that copy only, and the session start syncs
  again and says it again. This is the one sharing state that fails: it has a named
  way out, and four units of silent divergence cost more than a failed check.
- **Why a sync stopped is one of a fixed list of sentences.** What git printed is shown
  under it as marked data, with every `remote:` line removed, because a server or a
  hook on it writes those words; none of it is kept in the remembered state. That file
  is read back as data: an unknown reason, a name that fails the path guard and any
  other field are dropped.
- **A name in a suggested command is one quoted shell word, or there is no command.**
  File names can arrive in a colleague's commit. A name with a quote, a shell
  character, a line break, a leading `-` or `..` is printed as `[unsafe name <id>]`
  and the line says a person must look. This holds for every command the scripts
  print with a path, unit, sid or id in it.
- **The ledger.** A start writes its event before it prints anything, and every
  command survives a reader that closed the pipe (`| head -1`). An end is refused when
  its sid has no open start, with the command that writes a lost start first; a second
  end of the same start is refused as already ended. A backfilled start is checked
  against the ends before its own time, so it is no longer asked to resume an end that
  comes after it. A start is refused when the same unit is in the ledger with or
  without one leading folder (`task/x` and `x`), with the spelling to use.
- **The gates, the approvers, the constitution and the mode files on `storage: git`.**
  Nothing journals a write there, so the sync and `doctor` compare these files with
  the state the copy last shared with origin. A change is shared only when an approval
  that still stands, given after that state and not declined since, carries exactly
  it: for `gates:` and `approvers:` one line per change in the proposal (`gate-add:`
  and the like), for any other file a `result:` line with the hash of the new text,
  which `event.py result` prints. Naming the file under `target:` is not enough, or
  one approval would cover every later edit. Creating, deleting or renaming such a
  file is a change; a link or an unreadable file is refused, not skipped. A commit of
  such a change made by hand keeps the copy from pushing. The other lines of
  `workspace.yaml` stay free. Chosen over recording a hash at first share and marking
  the approval spent: that would let anything through before the first share.
  `event.py propose-gate` writes the proposal for one new gate and prints it for the
  approver, so the honest path costs one command and one yes. Gates rule 8 now says
  what is checked: these change as an approved proposal says, whoever types them.
- **What stays unenforced there.** Before a workspace is first shared nothing is
  compared (setup). A copy with no origin is checked for uncommitted changes only, and
  `doctor` says so. A change pushed with plain git from outside any session is seen by
  no script in the pushing copy; the other copies take it in as origin's state. Two
  proposals pending on one file at once are not combined: apply and share one, then
  the other. An approval is refused if a colleague's commit touched the same file
  after it was given: show and approve again. On `storage: files`, `workspace.yaml` is
  not journaled, so a change to its gates or approvers is not checked; each start now
  stamps a hash of them and `doctor` warns when the file no longer matches the last
  stamp. `memory/gates.md` is not under this check.
- **An approval follows `event.py show`.** It prints the bytes and the conditions the
  approval binds, fenced and with the hash, and writes a `show` event; `approve`
  refuses a text, conditions or proposal that was not shown under the open start. What
  no script can check is the paste: the assistant can still retype. The output says
  so, and the protocol says only what `show` printed may be called the exact text.
- **Small additions.** `event.py decline` records a no, and `show` prints it to the
  next approver of that unit, text or proposal. The session start prints the running
  core next to the workspace's `core_version` and says in capitals when they differ.
  `doctor` warns when origin was last looked at two or more days ago. Not built: a
  `--repeat-of` suggestion at start, because the cause is not known until the end.
- **New events and fields:** `show` and `decline` events; `gates_sha` on a start.
- **Upgrading a 0.2.5 workspace.** Nothing in a ledger is rewritten. First refresh the
  installed plugin (README, "Upgrading"). Then an admin, in order:
  1. By hand, in `workspace.yaml`: `core_version: 0.2.6`. On `storage: git`, share it:
     `python3 CORE/scripts/event.py sync --ws . --path workspace.yaml`.
  2. `python3 CORE/scripts/doctor.py .` An end with no start left by 0.2.5 fails as
     before; write the start with the command the line prints, adding `--unit <the
     unit>` and, when it then asks, the `--field resumes=<id>` it names.
  3. On `storage: git`, a file `doctor` now names as changed with no approved proposal
     is settled by a proposal that carries the change, or by a person putting the file
     back. Units already in the ledger under two spellings stay as they are; new
     starts must use the spelling the refusal prints.
  4. The seed mode files changed by one sentence (the approval request is what
     `event.py show` prints). Taking it in is the seed proposal of the 0.2.4 note; on
     `storage: git` make the change in the copy first, add to the proposal the two
     lines `event.py result --ws . --path modes/<mode>.md` prints, then show, approve
     and end with `--wrote` for both files.
  5. Drafts waiting for approval need nothing: they are shown with `event.py show`
     when the approver sits down. Approvals given under 0.2.5 still pass `approved`.
  Steps 1 and 2 were rehearsed on a clone of a git workspace written under 0.2.5 that
  held one end with no start: the health check failed twice before step 1, once after
  it, and printed `doctor: ok` after the backfill. Steps 3 and 4 were not rehearsed.

**2026-11-17, version 0.2.7:** a simulated team replayed two units that changed a company
reference table. In one, the assistant edited the table on a requester's word while the owner
was away, and the record said the requester had made the change. In the other, an approver
opened a session and was never told what had waited for days. A plain push to the shared
repository also changed the approvers without an approval, and nothing said so.

- **Ask first before changing a company system.** A seventh core rule: before the assistant
  changes any file outside the workspace that a person or a system relies on, an approver
  or the system's named owner says yes to the exact change, in their own sitting. A
  requester who is neither does not count. A workspace names such files under `live:` as
  `<name> | <owner>`; paths never go in `workspace.yaml`, only in each machine's
  `~/.config/trampo/live`, written by a person. Setup offers the gate "changing a live
  setting or reference data in a company system"; a decline is written with `decline-gate`
  (who, when, their words), is shown by `stats` and again at every retro, and `doctor`
  warns until the gate is listed or declined. When the gate is listed, the owner alone no
  longer counts: like every gate it is for approvers.
- **Enforcement is detection by hash.** The scripts hash each declared live file at every
  start, emit, sync and end. A difference is a `change` line the script writes, naming the
  assistant as actor (`actor: assistant`, or `unknown` when no unit was open), the requester
  apart, and who agreed. It matches a standing approval only when the file now holds exactly
  the result the approved text bound with its `live-result:` line (`event.py result --live
  --from <draft>` prints it); one approval covers one change. Any other change is marked
  `unapproved`: the unit cannot end `done`, every session start prints it first, and `doctor`
  fails until an approver or the owner, from another session and after the change, records
  `event.py decide --event <id> --accept` or `--reverted` (believed only when the hash
  matches). One helper, `valid_authority`, decides whether a decision or an approval read
  from the shared ledger counts; anything else is ignored and `doctor` names who wrote it.
- **What is prevented and what is not.** The Edit and Write tools are stopped by a
  pre-tool hook, with the path resolved through links and `..`, on a live path without a
  standing approval, and on the two files a person declares by hand and this machine's state
  tree. The Bash pre-check is a courtesy, not a boundary: it stops a command whose raw text
  holds a live path, one of those files, the identity variable name, or `approve` or
  `decide` joined to anything else. An assistant that runs a shell can change a live file;
  what the product guarantees is that such a change cannot go unrecorded, unattributed or
  unreviewed in a workspace whose live entries are declared. A team needing real prevention
  uses file permissions or a sandbox outside the product. An earlier design parsed shell
  commands; it was removed because every parse had a bypass and each one made the guard
  look stronger than it was.
- **Identity, restated once.** A person and their assistant share one machine account, so
  the product cannot prove a human typed an approval. What it enforces: the name a sitting
  starts with is recorded on its start line and fixed for the sitting. Every command
  resolves to that name whatever the variable or the file say afterwards; a command run
  under another name, and a name appearing where nobody was bound, approves, decides,
  declines, withdraws and prefers nothing and is written as `identity-changed`, which fails
  the health check until an approver decides on it. A second start on an open sitting cannot
  take another name. This machine's own record of the start is a second check and a
  disagreement refuses. A start written before 0.2.7 carries no mark. Which lines are
  old is decided by one upgrade marker, never by a version a line claims for itself and
  never by an event id: `event.py upgrade`, run once by a person, writes the baseline with,
  for each ledger file as it stands then, how many lines it held and a hash of them. A line
  is old only by where it sits: inside that count, in a file whose first lines still hash
  to the recorded value. An end never writes the marker, and the upgrade step is refused
  once a baseline exists. An event id used by two different lines fails the health check,
  and sync and the receive hook refuse the new line.
  For an old start the identity binding is skipped and nothing else: the author must still be
  an approver or the owner under the config in force, the session must differ, and the time
  and verdict rules apply. A workspace where the upgrade step was never run has
  no old lines at all. A second marker, or one outside the baseline ledger, is refused by
  sync and the receive hook. A session started with nobody declared,
  in a workspace with live systems, is told that approvals and decisions are unavailable.
- **The assistant is named as the actor.** `stats`, `causes`, the retro and the record
  template print "the assistant changed <name> at the request of <who>, agreed by <who>";
  `doctor` fails when a change line names no actor or when the record of that unit does not
  say it. One prose rule in the session skill says to say "I changed it".
- **An approver's first reply lists what waits.** The session start prints, for an approver,
  every item awaiting approval oldest first with its age, through the sanitiser; `doctor`
  warns past `approvals.warn_days` (7). Prose-only: opening the reply with the list.
- **Plain pushes and hand edits to what only a proposal may change.** The first end of a
  workspace writes one `baseline` line to `telemetry/events/baseline.jsonl`, read only from
  that file (a baseline line anywhere else is ignored, reported and never shared). One
  reader, `read_baseline`, serves the health check, the commands, the sync and the server
  hook: it parses every line as JSON, wants exactly one baseline, on the first line, chosen
  by position and never by a time it states, and reports an unreadable or extra line; the
  first stands meanwhile so the guard stays on. A gate, approver or live line, or a
  constitution or mode file, that differs from it counts for nothing in force unless an
  approved proposal carries exactly that change (`gate-add:`, `approver-add:`, `live-add:`
  and their `-remove:` forms, or a `result:` line). Approvals are read in order against the
  approvers in force before each, so a change cannot appoint the approver who approves it.
  Every sync, start and session start says it in capitals with the commit and author, `sync`
  exits 1, and `doctor` fails on both storage kinds. `receive.py` is an optional
  pre-receive hook with the same rule: it also refuses a tree with no `workspace.yaml`,
  deleting a branch, rewriting history and a rewritten baseline. A tag or another kind of
  ref is let through.
- **A ledger only gains lines.** A sync refuses to commit a ledger whose earlier lines
  changed or vanished (`ledger-cut`), and names the one way out.
- **New events and fields:** `seen`, `change`, `decision`, `identity-changed`,
  `gate-declined` and `baseline` events; `identity_sha` on a start; `live`, `actor`,
  `requester`, `agreed_by`, `before`, `after`, `unapproved`, `reverts`, `decides`, `verdict`,
  `was` on the lines that carry them. New commands: `result --live`, `decide`,
  `decline-gate`, `guard`; `approve --live --requested-by`.
- **Reversible.** The owner may say yes alone unless the live gate is listed. The baseline
  is written at the first end, so a gate typed in before it counts as approved. A decision
  needs another session than the change's.
- **Not covered.** A ledger edited after the marker was written drops the changed file out of
  the old set, so its approvals need a bound sitting. Approvals of proposals that change nothing guarded still verify as in
  0.2.6, and a proposal's declines and withdrawals are not authority-checked. A ledger line
  forged directly into a file a person can write is not caught until its sync. The hash
  covers one regular file per live entry for approval, and a folder only for detection.
- **Upgrading a 0.2.6 workspace.** Nothing in a ledger is rewritten. Refresh the installed
  plugin (README, "Upgrading"). Then an admin, in order:
  1. By hand, in `workspace.yaml`: `core_version: 0.2.7`. On `storage: git`, share it:
     `python3 CORE/scripts/event.py sync --ws . --path workspace.yaml`.
  2. `python3 CORE/scripts/doctor.py .` It warns once that the live settings gate was never
     settled: offer it to an approver (setup, question 4) or record the decline.
  3. To use live systems: add `live:` lines by a proposal (`live-add:`), and IT writes
     `~/.config/trampo/live` on each machine. A workspace with none behaves as before.
  4. A person, in their own terminal, before anyone starts a sitting on 0.2.7:
     `python3 CORE/scripts/event.py upgrade --ws .` It writes the baseline from the files
     as they stand and the marker over every ledger as it stands; settle any pending
     change first. The assistant is stopped from running it. If it is skipped, the first
     end writes a baseline with no marker and it can no longer be run: approvals from
     before the upgrade then no longer count, and `doctor` warns for each.
  5. The seed mode record templates gained a "Changes to company systems" section; take it in
     by the 0.2.4 seed proposal. Old records without it still pass.
  Steps 1 and 2 were rehearsed on a copy of the end-state clone of a simulated team: `doctor` failed once on
  the version before step 1 and printed `doctor: ok` after it, with two warnings (the
  uncommitted `workspace.yaml` and the unsettled live gate). On a fresh copy the upgrade step recorded 35 ledgers and
  136 old lines; `doctor` printed `doctor: ok` (no failures), and all 4 old gate approvals
  still verified. A start forged afterwards claiming 0.2.4, with an approval by a person who
  is not an approver, was refused by `approved` and made `doctor` fail, naming the approval;
  so was one by an approver's name that reused the id of an old approval, which `doctor`
  also named as an id used twice. A second upgrade step was refused. Steps 3 and 5 were not
  rehearsed.

**2026-11-17, version 0.2.8:** a simulated team replayed two units on 0.2.7. Nobody had
listed a live system, the assistant never asked, and it changed a company reference table
outside the workspace with the Edit tool on a requester's word. No script refused and no
ledger line recorded it; later replies said "someone fixed the table". Owner decision:
protection is the default, not something a person opts into.

- **Ask-first by default outside the workspace.** The pre-tool hook refuses Edit, Write,
  MultiEdit and NotebookEdit on every path that resolves outside the workspace root. Paths
  are resolved through links and `..` and compared part by part, never as text, so a
  sibling such as `code-old` is not inside `code`. Three things let a write through: a
  working area, the system temp folders, and an approval that stands for exactly that
  result. A declared live system is judged first and keeps its 0.2.7 treatment, also
  inside a working area.
- **Working areas are declared per machine, by hand.** `~/.config/trampo/areas`, one
  absolute path per line, `#` for a comment, at most 200 lines. It sits beside `user` and
  `live` for the same reason: a path belongs to one machine, and `workspace.yaml` is
  shared, so what it says must never choose what happens on a disk. The root, the home
  folder and a folder above it are refused and `doctor` warns for each. The assistant
  cannot add one: the whole config folder and the state folder are closed to the edit
  tools, and a shell command that names them is stopped. That shell stop is a courtesy,
  as for the other two files.
- **The temp rule.** A write is let through under the resolved system temp folder of the
  session (`TMPDIR`, as Python's `tempfile.gettempdir()` reads it) and under `/tmp`.
  Nothing else counts as temp. Scratch files live there and nothing a company relies on
  should.
- **Approval of one outside file reuses the live machinery.** `result`, `show` and `approve`
  take `--outside <absolute path>` in place of `--live <name>`: the text carries
  `outside-result: <path> = <hash of the whole file as it will be>`, the approval is
  bound to text and conditions by hash, was shown in the same sitting, is checked by
  `valid_authority`, and is spent by one change. Only an approver decides, because the
  file has no named owner. The hook lets through the Write tool alone, and only when the
  content it is about to write hashes to the approved result; it then writes the `change`
  line with `actor: assistant`, the requester, `agreed_by` and `approve_id`. The Edit
  tool is refused even with an approval, because only a whole-file write can be compared
  with the approved bytes before it happens. A request with no approver at hand ends the
  unit `blocked` on `approval-gate`, which the approver's session start already lists.
- **The refusal names the way forward.** One line of why, then who can approve, the three
  commands in their exact shape, and that a person may declare the folder instead. The
  path and the approvers' names are printed through the sanitiser and marked as data.
- **The session start says the rule.** One line: everything outside this workspace is
  ask-first, and either that no working area is declared on this machine or which ones
  are. The word budget of the session start rules moved from 150 to 180 for it.
- **The hook follows the session, not the folder it stands in.** When the session's
  current folder is no longer inside the workspace, the hook finds the workspace from the
  folder the session was opened in (`CLAUDE_PROJECT_DIR`). Before, stepping out of the
  workspace switched the live check off.
- **The shell check stays a courtesy and no parser comes back.** For a declared live
  system the hash comparison still finds a shell change. For any other file outside the
  workspace nothing does: there is no declared path to hash. This is said in the README
  and in `protocols/gates.md`. Not built: hashing each outside path the hook refused and
  comparing it again at the end of the unit would catch the common case of an assistant
  that is refused and then reaches for the shell. It is a proposal, not a decision.
- **A start that cannot keep its state writes nothing.** `emit --ev start` checks that the
  state folder takes a file before it writes the start line, and refuses in one plain
  line otherwise. Before, the line was written and the command then died, which left two
  starts and no end in one ledger. An end no longer fails on a state file it cannot remove.
- **Where the machine's files are, and why it is safe to move them.** The hand-written
  files are in `$XDG_CONFIG_HOME/trampo` and the state in `$XDG_STATE_HOME/trampo` when
  those variables are absolute paths, else in `~/.config/trampo` and
  `~/.local/state/trampo`. A relative value is ignored, as the standard says. A start
  records a hash of both resolved places (`home_sha`, never the paths), and every later
  command under that sitting that sees another place is refused before it does anything.
  This also closes what 0.2.7 left open: `HOME=<elsewhere>` in front of one command swapped
  the declared name and emptied the live list for that command. The hook reads its place
  from the session's own environment, which a command cannot change, and the shell check
  stops a command that holds `HOME=`, `XDG_CONFIG_HOME` or `XDG_STATE_HOME`. What remains
  is what identity already was: a sitting begun under another place is bound to whatever
  that place declares, exactly as one begun with another `TRAMPO_USER`. Declared, not
  proven.
- **Tests never touch the real home.** Four of the eight suites (`test_guarded`, `test_queue`,
  `test_sync`, `test_untrusted`) declared a name without moving the home folder, so every start in them wrote a file under the real
  `~/.local/state/trampo/bound/` and read the real `~/.config/trampo/`. `testenv.py`,
  imported first by every suite, points both folders at a temp folder for the whole test
  process and its children. One test fails when a suite does not import it.
- **New fields and flags:** `outside` on a show, an approve and a change; `home_sha` on a
  start; `--outside` on `result`, `show` and `approve`. The internal `standing_live(ws,
  name)` is `standing(ws, key, name)`.
- **Not covered.** A shell command that changes an undeclared file outside the workspace.
  A `change` line for an approved outside write is written as the write is let through, a
  moment before it happens: a write the tool then fails leaves the line. An outside
  notebook cannot be approved. An approval binds one regular file; a new folder of files
  is a working area or one approval per file. A person who puts a company folder inside a
  working area has switched ask-first off for it unless it is also under `live:`.
- **Upgrading a 0.2.7 workspace.** Nothing in a ledger is rewritten and the upgrade step of
  0.2.7 is not run again. Refresh the installed plugin (README, "Upgrading"). Then:
  1. By hand, in `workspace.yaml`: `core_version: 0.2.8`. On `storage: git`, share it:
     `python3 CORE/scripts/event.py sync --ws . --path workspace.yaml`.
  2. On each machine, a person writes the folders the team works in every day into
     `~/.config/trampo/areas`, one absolute path per line. A development team lists its
     code repositories. Until then every Edit or Write outside the workspace is refused
     and asks for an approver. The assistant is stopped from writing this file.
  3. Company files stay under `live:` as before. Listing one is still what makes a shell
     change to it visible.
  4. A sitting that was open across the upgrade carries no `home_sha` and is not held to
     its place; end it and start the unit again.
  5. A sandbox or a test harness that closes the home folder sets `XDG_CONFIG_HOME` and
     `XDG_STATE_HOME` to absolute folders it may write, for the whole session and before
     the first start, and puts `trampo/user` (and `live`, `areas`) under the first.
  None of these steps was rehearsed on a copy of a team's workspace.

## The grill decisions, as amended

| # | Area | Decision |
| --- | --- | --- |
| 1 | Name, licence, owner | Trampo, Apache-2.0, the author's personal account, private until written employer clearance |
| 2 | Delivery | Claude Code plugins; an `setup` skill interviews the team and creates its workspace |
| 3 | Runtime | Plain-markdown protocols any agent can follow; Claude Code is the reference runtime; hooks are extras |
| 4 | Layers | Core, then modules, then workspace data; HMVC as the engine's internal principle |
| 5 | Harness | One generic loop in core; worker dispatch arrives with project mode in v2 |
| 6 | Modes | Modes are team-owned data; v1 ships task and support; project in v2 |
| 7 | Overrides | Named extension points; core changes by proposal; local shadowing flagged by `doctor` |
| 8 | Modules | One layout; upstream modules are plugins; team modules are plain markdown in `modules/` |
| 9 | Memory | One pool behind an index, with one level of per-category sub-indexes once it outgrows its cap; the agent decides what to read; word caps force splits |
| 10 | Storage | Markdown files; `storage: git` or `storage: files`, never both; the journal replaces git history on files |
| 11 | Company layout | One company workspace with `teams/<team>/` subtrees; v2 |
| 12 | Writes | Teams write company facts directly; company rules change by proposal; v2 |
| 13 | Constitution | Seven fixed rules (the seventh added in 0.2.7); teams set the numbers and add rules; core, then company, then team; gates may live in `memory/gates.md`, loosened only by proposal |
| 14 | Learning | Facts at close of each unit; process changes from a periodic retro, by proposal |
| 15 | Telemetry | Rich schema captured automatically, over a floor the agent writes itself; unused fields are removed |
| 16 | v1 scope | Engine, `setup`, two modes, the Acme example replayed in CI |
| 17 | Leak protection | Private deny-list in a pre-push hook and a CI secret; gitleaks in the public repo |
| 18 | Migration | An existing workspace moves onto Trampo one mode at a time, after v1 |

## Release 0.3 (2026-11-18)

Everything above this heading is the history of versions 0.1 to 0.2.8 and describes features this release removed.
It is kept as a record and is not a description of the product.

### What changed and why

The owner reframed the product: it is one real team's working system (below, "the reference") made reusable, not a
new framework. The reference's practice wins by default. A rule of Trampo's own stays only as a named gap filler or
by the owner's direct decision. Where both had a rule and differed, the reference's way was ported and goes to trial.

| Area | 0.2.8 | 0.3.0 | Why |
| --- | --- | --- | --- |
| Approval | a command the assistant ran, bound to a hash of the text | the approver's own typed message, read by the gate hook from the transcript; or their bare yes through the ask-a-person slot | the reference's way; a yes the assistant records is a yes it can give itself |
| Conditions on a yes | stored and hashed | not recorded: a yes with a condition is a new question | the reference's way; removes a field and a class of mistakes |
| Standing grants | none | a written grant with a scope and a holder opens a gate later | owner decision 1 |
| Never list | prose | approving, granting and changing gates, approvers, agents, grants, slots or core rules can be opened by no grant | owner decision 3 |
| Control files | proposals and a journal | on git: an approver's yes naming the file, an `Approved-by:` line, checked by git's pre-push hook. On a shared folder: the journal with an approved proposal | the reference's way on git; the journal stays as the gap filler for teams with no git |
| Identity | a binding added in 0.2.7 | the git user name; a declared name only without git | owner decision 7 |
| Live company systems | declared and guarded | removed | owner decision 9 |
| Outside the workspace | ask-first by default | an option, off by default; setup turns it on when changes pass no review | owner decision 9 |
| Sharing on git | a sync command that wrote the commits | the reference's sync through a throwaway worktree, a start step and a stop check | owner decision 7, on trial |
| Ledger | one id per unit; counts typed by the assistant; a free-text root cause | one id per session, grouped by subject; touches counted by a hook with where each prompt came from; a typed fingerprint | hand-typed counts were wrong in every simulation; word matching never found a repeat |
| Pausing | an end, and a `resumes` chain | parking writes no end; the session stays open | the reference's way |
| Memory | one pool, word caps that failed the health check | four categories routed by read triggers; caps are warnings | the reference's way |
| Answers | under 120 words | the owner's answer shape, with the "Needs you" check on stop | the 120-word rule failed in every round |
| Modes | task, support | ad-hoc session, card session, triage | ported from the reference's skills |
| Outside systems | named in mode text | four slots the team fills: tracker, ask, code-host, monitoring | the frame: the product names no product |
| Retro | a periodic pass writing proposals, verdict floor of 5 | learning at each close; an edit judged later with a floor of 20 and a `confounded` verdict; `too-early` kept. From 0.3.2 the periodic review is back beside it, with a totals line a fresh clone recounts | the reference's way; the periodic retro missed the repeated cause three times, and without it nothing counted every unit |
| Hooks when unsure | the gate refused | every hook lets the call through; only pre-push refuses. Changed on 2026-12-28 for the gate's important checks, see the row "A failed check" | failing closed stopped whole sittings in simulation |

Kept from Trampo by the owner's decision or as gap fillers: the approver list; shared-folder storage with its
journal; the declared name for teams with no git; the `done` rule (a `done` end states how the goal was checked);
the health check as a tool.

### Upgrading from 0.2.8

None of these steps was rehearsed on a copy of a real team's workspace. Do them in one sitting, by a person, on a
branch or a copy.

1. Update the plugins (`claude plugin marketplace update`, then `claude plugin update`). Uninstall the task and
   support mode plugins; install the ad-hoc, card and triage modes. Start a new session.
2. `workspace.yaml`: set `core_version: 0.3.2`. Remove `live:`, `telemetry:` and `modules:`; keep `retro:` with its
   `every_days` and `window_days` (the periodic review is back in 0.3.2). Replace the
   `gates:` list with `gated_commands:` (a name and a pattern over the command's words for each) and add
   `backstops:`, `hooks:`, `grants:` and `modes:` as in `core/seeds/workspace.yaml`. Keep `approvers:` and `caps:`.
   Add `outside: ask-first` only if the team's changes pass no review.
3. Who is at the keyboard: on git, check each person's git user name matches the approver list. The identity binding
   of 0.2.7 and the `live` file on each machine are no longer read; delete them. On a shared folder the `user` file
   stays.
4. Memory: create `memory/shared`, `memory/dev`, `memory/support` and `memory/review`, each with its index from the
   seeds, and move each existing memory file under the category where it will be looked for, unchanged. Replace
   `memory.md` with the seed's index of indexes. Move `memory/gates.md` to `memory/shared/approval-gates.md` and give
   each entry a **How to apply:** paragraph. Copy `verification-method.md`, `known-issues.md` and `grants.md` from
   the seeds.
5. Records: `records/` stays as history. New work is recorded in `sessions/<subject>/session.md` and `incidents/`.
   Copy each mode's `seeds/` into the workspace; the old `modes/task.md` and `modes/support.md` can be kept as
   history.
6. Replace `AGENTS.md` with the seed's, and copy `people/README.md`, the `slots/` stubs and the seed `.gitignore`
   lines (`.trampo/state/` must be ignored).
7. The ledger: old files in `telemetry/events/` stay and are read where their fields match. Old approvals open
   nothing. The commands `approve`, `approved`, `show`, `prefer` and `sync` of `event.py` are gone: a yes is typed by
   an approver, sharing is `sync.py`, preferences are a file a session reads.
8. On git, the first push after the upgrade changes control files, so its commits need an `Approved-by:` line from
   an approver's typed yes for each file, or a person pushes it once outside a session.
9. Run `doctor`. It must report no failures; read the warnings, each gate with no backstop among them.

### Why the hooks are Python

The reference's hooks are written in JavaScript. The product's are Python: one script, `core/scripts/hooks.py`, one
command per hook. The engine was already Python, the hooks share its readers (the transcript, the ledger, the
settings as the team agreed them), and a team installs one runtime instead of two. The behaviour was ported, not the
code, and each ported check has its tests.

### Every hook is a check against a confused assistant

A review of the reference's hooks found that every hook that reads shell commands lets an ordinary rewording through.
The owner's decision: keep the hooks as the reference has them, and say what they are. A hook is a check against a
confused assistant. It is not a wall, it lets a call through when it cannot tell, and a refused command is never
reworded. Each gated action names a backstop outside the hook, and setup asks each team for it.

| Gated action | The check the product ships | Known ways past it | The backstop outside the hook |
| --- | --- | --- | --- |
| A team's gated command | gate hook, a pattern over every word of each part of the command, less what is only recorded or printed | a variable, a wrapper script, a function, a name built at run time, a tool the wiring does not list | a credential the assistant does not hold; the other system's own approval |
| A typed yes | gate hook reads the session transcript | the transcript is an ordinary file on the machine | the same credential or approval; the yes is a record, not the control |
| A yes through the ask slot | gate hook reads the slot's records | the records are ordinary files; a write form the guard does not list | the slot reads who answered from the tool, and keeps its records where sessions cannot write |
| A control-file change | gate hook, then git's pre-push hook, which reads commits and not commands | a script or a startup file saved in one call (a file tool, or a note written with `cat <<'EOF'`) and run later; a quoted path with a space in it; a machine where no session installed the hook; a person skipping it | a branch rule on the code host: required review, no direct push |
| A change outside the workspace (when on) | gate hook, file tools only; recorded under a team gate whose pattern matches the path | a shell command writing the file | file permissions; review before a change takes effect |
| Sharing every turn | stop hook: files written with a file tool, the session's own ledger, changed files a shell command of the sitting wrote onto | a file written by a script the command ran, or from a folder other than the workspace root | a periodic report of unshared files, outside any session |
| A "Needs you" item with no consequence | stop hook, a shape check | any wording outside its patterns | a person reading the answer |
| Hook, settings and slot files | control paths, as above | an edit to the installed plugin's own files | the plugin installed read-only, or by an administrator |

### What is new relative to the reference

These are not the reference's practice. Each is here by an owner decision, as a gap filler, or is marked for the
owner to rule on.

- **Control settings are read from the team's shared copy.** Approvers, gated commands, grants and hook modes come
  from origin's branch, so a local edit adding oneself counts for nothing. Added by the previous developer.
- **A session end needs an outcome, and `done` needs how the goal was checked.** Stricter than the reference's prose.
  Kept by owner decision 10.
- **The approver list, and the rule that a typed yes counts only from an approver.** Gap filler, owner decision 7.
  The reference has one owner at the keyboard.
- **Standing grants as a parsed file with a never list.** Owner decisions 1 and 3; the mechanism is new.
- **Slots and `slot.py`.** The reference calls its tools directly. The indirection is the frame's requirement that
  the product names no product; the runner and its exit statuses are new.
- **The bridge reports who answered, and only an approver's reply counts.** Gap filler, owner decision 8.
- **Shared-folder storage with its journal, and the declared name.** Gap fillers for teams with no git.
- **The health check.** A tool, kept as optional. Three of its checks are new and for the owner to rule on: the
  warning for a gated action with no backstop (it makes the owner's backstop decision checkable); the pattern
  warnings for text that looks like personal data or a secret (Trampo's own, kept as a warning where the reference
  has a sentence and file-type refusals); and the failure for an incident folder with no index row (the reference
  checks its index when a change is pushed, the product in the health check).
- **`Approved text` in the session records.** Carried from Trampo, as the list of differences recommended.
- **Hook modes (`block`, `log`, `off`) per check in the settings.** The reference ships a new check as log-only by
  editing the hook; the product makes that a setting.
- **Control paths are guarded when a tool writes them, not only when a change reaches the team branch.** The reference
  checks its control paths at the pre-push boundary; the product also asks for the yes at the edit. Trampo's own
  means, kept in slice 2. The installed plugin's files are not on the list. `.claude/settings.local.json` was left out too,
  until the security assessment of 0.18.0.
- **The gate also guards the session ledger, the declared name and the git user name.** Added in slices 2 and 3 after
  security review, because an approve line or a name a session wrote would be a yes it gave itself.

### Enforced and prose

What a hook or a script checks, and what is only written down.

| Practice | Checked by | Or prose |
| --- | --- | --- |
| A gated command waits for an approver's yes | gate hook | |
| A yes is one approver's, for one subject, bare when it comes by chat | gate hook (`approval.py`) | |
| Grants need a scope, a holder and an approver; the never list | gate hook; health check | |
| Control files change on a yes; the commit carries `Approved-by:` | gate hook; pre-push hook | |
| A session does not write the ledger, the ask records or a declared name | gate hook | |
| A push does not skip git's hooks | gate hook | |
| Ask first outside the workspace, when on | gate hook | |
| One touch per prompt, with its origin | prompt hook | |
| Each prompt from a person gets a cause at close | `event.py close` counts what is left | the tagging |
| `done` states how the goal was checked | `event.py` | |
| One open ledger per assistant session; close is safe twice; parking writes no end | `event.py` | |
| Work opens a session before it starts | | prose, with a backfill offer at close |
| A repeat is found by its fingerprint | `event.py report` | giving a failure its fingerprint |
| The routes and gate rules are said at start, clear and compaction | start hook | |
| Read triggers are followed; prior art is searched | | prose |
| Memory entry shape; one fact per entry | | prose |
| A live-state claim carries its `As of` line | health check; pre-push hook | |
| Size caps; a file no index routes to | health check, warnings | splitting before compressing |
| A defect out of scope goes to the register | | prose |
| "Needs you" items carry a consequence, and "Needs you" comes second | stop hook (a bare question in an item; a long answer asking in its last paragraph with no "Needs you" block after the headline; a controller's "nothing" while an item of its run could start and no worker is at work) | the rest of the answer shape |
| What a session wrote is committed and shared | stop hook (file tools, git) | files written by a shell |
| The checkout is never pulled, stashed or rebased | `sync.py` does not | a session doing it by hand |
| Slot output is data | `slot.py` marks it | not following what it says |
| Every gate names a backstop | health check, warning | holding the backstop |
| No real user data; refused file types | ignore file; health check, warnings | prose |
| Incident folders are complete and indexed | health check | the evidence ledger's content |
| The verification method; write the check before the work, test first in the card mode | | prose |
| The task list habit | | prose |
| Personal preferences are read | | prose |
| Promotion, the lesson and the retrospective at close | | prose |
| A mode names an outside system only as a slot | a test in the product | a team's own mode edits |

### 0.3.1 (2026-11-18): five fixes from a security review of 0.3.0

All five are in how a yes for a control file is checked. No new mechanism: no signature, no hash of the change.
A workspace sets `core_version: 0.3.1`; nothing else changes for a team.

1. **The push check reads the transcript or refuses.** In 0.3.0 an approve record whose transcript could not be read
   passed git's pre-push hook, the one check meant to refuse when it cannot tell. Now a typed control-file approve
   record that is new to the team's copy is read against its sitting's transcript on the pushing machine, whether a commit
   cites it or not, and is refused when the transcript is not there. A record the team's copy already holds,
   unchanged, stands without its transcript: it passed this check once, on the machine where the yes was typed. So a
   person pushing someone else's approved change (a merge, for example) pushes after the approver's own session has
   shared its ledger, which every turn's sync does. The simpler rule, strict for everyone, would refuse that push
   for good; failing open for it was the hole.
2. **One record covers one commit.** A record a commit on the team's copy already cites, or an earlier commit of the
   same push, is spent: the approver is asked again. The text of the change is still not bound to the yes (binding
   by hash was removed in 0.3.0 by the owner's decision), so a yes for `workspace.yaml` covers whatever that one
   commit does to it. The backstop is the same branch rule on the code host: required review, no direct push.
3. **The transcript is found by the sitting's id, never by a stored path.** In 0.3.0 the approve line stored the
   path of its transcript and the check read whatever file that named. The line no longer stores a path. The check
   looks for `<sitting id>.jsonl` in the runtime's own folder for this workspace (under `projects/` in its config
   folder, named after the workspace's path), refuses a link, and counts only a typed line that carries the same
   sitting id. A transcript in another workspace's folder is not read.
4. **The pushing process does not choose where transcripts are read.** The runtime's transcript folder is written
   into git's hook when it is installed, the way the interpreter path is. The session start step takes it from the
   transcript path the runtime hands the hook, not from a variable; a person installing by hand has it read from
   their own environment. The check reads only there and ignores `CLAUDE_CONFIG_DIR` at push time. A hook installed
   before 0.3.1 names no folder and refuses a typed record it must read until a session start installs it again.
   The installer itself refuses to read the folder from the environment when the runtime's session variables are
   set, so a command a session runs cannot name it. The gate hook refuses a command that sets a variable for its
   own push (from 0.3.2 only `CLAUDE_CONFIG_DIR`), a session's write onto an installed hook (any repository's, named by its hooks folder, and this repository's wherever a setting put it, case ignored),
   and a session running the installer with `HOME` or `CLAUDE_CONFIG_DIR` set on the command, read after quotes are
   removed.
5. **A session does not write the runtime's transcripts.** The gate hook refuses a file tool or a shell write onto a
   `.jsonl` file under the runtime's `projects/` folder, whatever the case of the name, and a relative path that
   resolves there from the command's working folder. The lookup takes only a file whose name on disk is exactly
   `<sitting id>.jsonl`. Other files there are not refused: the runtime keeps files of its own beside the
   transcripts, and sessions write those.

What these do not change, and the owner's frame for it: each is a weak check against a confused assistant. The
transcript folder and git's hook file are ordinary files on the machine. The guard on them reads commands, so an
ordinary rewording gets past it, and an assistant that is trying can write a transcript or reinstall the hook:
a folder copied or moved into place, a path built after a `cd` or by a variable, a write from another language, a
variable set by a call the guard does not read, a command that clears the runtime's session variables before it
runs the installer. Further findings of this class are known limits, not defects to fix one by one. A
workspace on a path long enough for the runtime to shorten its folder name is not found, and a yes typed in a session
opened below the workspace root is filed under another folder: both are refused at the boundary, not passed. What
stands behind all of it is the branch rule on the code host: required review, no direct push. Records pushed under
0.3.0 are already on the team's copy and stand as they are; a team that doubts one reads `event.py approvals`
against its history.

An option, not built: a genuine-file check. When the gate hook writes an approve record it would also store the name
of the project folder the runtime's transcript path named at that moment, and the lookup would read only that folder
under the installed transcript folder. About 25 lines and three tests, no new mechanism. It would lift the two
refusals above (a long workspace path, a session opened below the root). The stored name would sit in the session
ledger, guarded by the same command-reading hook, so it is no stronger than the rest.

### 0.3.2 (2026-11-19): six fixes from the first trial run

The trial ran two teams through 16 units on 0.3.0. Fifteen lines of the marking sheet went from pass to partial;
these are the defects behind them, fixed before 0.4. A workspace sets `core_version: 0.3.2` and adds `retro:` as in
the seed.

1. **The periodic review is back.** Learning at each close stays. `event.py stats --since <day>` prints one totals
   line (sessions ended by outcome, how many stopped at least once, how many are still open, by how many people)
   that names its own window and the time it counted to. The review (`retros/<date>.md`, the retro skill, section
   4) quotes that line and has two sections, repeated causes and standing warnings. The health check recounts the
   newest review's line from the ledger and fails when it differs, so a fresh clone gets the same totals or says
   so. `retro.every_days` and `retro.window_days` are settings again, and setup asks for them.
2. **The typed-answer reader judges the sentence, not the message.** In 0.3.0 one refusal word anywhere made the
   whole message a no; nine clear approvals in the trial were refused that way. The rule now: a message is a yes
   for an item when a sentence that agrees, with no refusal or condition word in it, names the item or is followed
   on the same line by the sentence that names it. It is a no when the sentence naming the item, or the next
   sentence on its line, refuses or sets a condition, or when the message holds a refusal of fewer than four other
   words; a later message with a verdict decides over an earlier one. Kept refused, each a test: a conditional
   agreement, "not yet", agreement to another item, a non-approver, a later refusal. Known cost: "Yes, send it. I do
   not need a copy." is refused, because the sentence after the agreement holds a refusal word and the reader does
   not know what it is about. A wrong refusal costs one more ask; a wrong pass runs the action.
3. **An approval does not need the file's name when one item waits.** The gate hook keeps, per sitting, the file
   changes it refused outside the workspace. While exactly one waits, an approver's agreement typed after the
   refusal may name it by its file name or by a word of that name the refusal printed (a code whole, a word of five
   letters or more by its start); the same reader then applies. With two or more waiting, only the file name
   counts, and the refusal lists them. A file change whose path matches a `gated_commands` pattern is recorded
   under that gate's name, so a team's own gate holds its sends. The list of waiting items is an ordinary state
   file; it widens only which names count for an approver's own typed agreement. This applies to the outside
   gate only: a control file is still approved by its name, and the push check reads it the same way.
4. **The stop check covers the ledger and files a shell command wrote.** It held only file-tool edits, and four
   ledgers never reached the team's copy, one holding the only approval for a client reply. It now also holds the
   ledger of each session the sitting filed under, once that ledger has a line the team's copy lacks other than a
   prompt count, and any changed file that a shell command of the sitting wrote onto (a redirect, a copy, an
   in-place edit, an interpreter that names it and writes). Each is named with how it was written. A fault found on
   the way: a tracked file changed but not staged was missed when it came first in git's status.
5. **A gate pattern is tested against the command.** Patterns fired on reads, commit messages and closing notes.
   The pattern is now tested against what each part of the command runs: not a part that only reads or prints, a
   commit or tag message, a heredoc body no shell or interpreter reads, or a quoted argument of several words given
   to a program that does not run it. Text handed to a shell is still read. This is a looser check than 0.3.1's,
   by the owner's decision: a program outside the short list that runs its quoted text passes. An entry with no
   pattern gated every command in every clone during the trial; it now gates nothing and the health check fails on
   it. Setup writes a pattern only over a command the team has today, never over a slot that is not filled in, and
   the health check warns about a gate written over an unfilled slot.
6. **A push may set a variable on its own command line.** The general refusal is dropped by the owner's decision.
   The one variable that moves the runtime's transcript folder, `CLAUDE_CONFIG_DIR`, is still refused by name.

Three corrections from a security review of 0.3.2, shipped with 0.4. A part of a command that redirects its output
or runs `tee` is never read as read-only, and the file it writes is tested against the gate patterns. Quoted text
is left out only for the short list of programs that record or print it (a commit or tag message, the event
script's notes, `echo` and `printf` with no redirect), where 0.3.2 left it out for every program but a list of
runners. A push that sets `HOME`, `XDG_CONFIG_HOME`, `GIT_DIR` or `GIT_EXEC_PATH` is refused, since each moves
git's own configuration or hooks; proxy and connection variables still pass. Not added: a check of shell
redirects against the outside-the-workspace option, which reads file tools only; a redirect is tested against the
team's gate patterns.

Two small things: the session start names a memory file that is in no index, and `sync.py --help`, or a folder
that is no workspace, prints the usage or says so in place of "not on storage: git".

Not built, by the owner's decision: a session id per unit, a root cause on end records, a shorter setup, the first
push of a new workspace, further hardening of the hooks against reworded commands, the genuine-file check above.

### 0.4.0 (2026-11-19): the agents half

A workspace sets `core_version: 0.4.0`. Each item says whether it is a port of the reference system's practice, a gap filler
(the reference system has no equivalent or leaves the point open) or new.

| Item | Label | Reason |
| --- | --- | --- |
| The four mock adapters in one file, the contract checker, slot output as JSON rows with named fields | new | the reference system uses real services; a product needs a world a team can run on day one, and an adapter needs one written contract to be checked against |
| Run records (ledger, phase log, blocker register) as three files written as one all-or-nothing batch and committed by path | port | same record shape, line caps, cause tokens, blocker keyed by the missing thing; the reference script also shares, here the controller shares with `sync.py` |
| The ladder of nineteen phases | port | names are generic rewrites of the reference ladder |
| Readiness verdict as a first line the dispatch reads | port with a gap filler | the reference asks for readiness before a run; here a worker cannot start without the verdict, enforced in code |
| Sandboxed background dispatch and the spawn check in the gate hook | port | same flags and sandbox shape, the command typed in the shell itself so the check can read it |
| A worktree bound to the workspace in the machine's config folder, and `run.py state` reporting whether a worker's gate hook was seen | gap filler | what a worker loads is unverified in the reference system; the product verifies what it can and says the rest: hooks load in a worker only when the plugin is enabled for its session, and sub-agents are not known to load them |
| A worker's report as `sessions/<item>/report.md` and the close-out checklist read by `run.py confirm` | gap filler | the reference reads the runtime's own job state, which a product cannot assume |
| The rails said again after compaction | port | same list, read by the index hook while a run session is open |
| Card agent tick as deterministic code with a launch program for the judgement | port with a gap filler | pause, pickup, pool cap, waiting on a chat answer, stop at ready for release and the quiet one-word tick are ported; the launch program is how a product stays independent of one runtime |
| Agents monitor: alive, stuck, uncommitted or unshared files, paused; one finding a day | port | the reference has more checks (disk, trend, other commit heuristics); not ported. The never-list scan of the team branch came in 0.7.1 (T19) |
| Release monitor: reads checks, records a verdict, posts only a fail, no checks counts as a fail | port | |
| Card triage drafts only, creation gated as a strong action | port | |
| Review evidence rules in `review_check.py` | port | the reference runtime drops findings in code; same rules, same twelve-finding cap |
| Support week as a handover file and a short routine in the triage mode | port | |
| A grant's holder may be an agent's own name; the health check fails an agent that is also an approver | gap filler | agents hold no approver role; a grant to one needs a name to hold |
| Security corrections from a review of 0.3.2 | gap fix | see the paragraph above |

Not ported: the reference agents monitor's trend checks and its commit heuristics other than the never-list scan (0.7.1, T19), its weekly and daily jobs, and the reference
card agent's choice of entry point by item status beyond open and in progress. Known limits: the tick has no
real runtime in its tests (a fake launch program stands in); sub-agent hook loading is unverified; the mock's branch
rule is a model of a code host's, not a copy of one.

Joined with the runbooks part (built beside this half, merged before release). The agents mode ships one gate of its
own, `create a tracker item`, under `gates:` in its `module.md`; setup writes it once the tracker slot is filled, so
creation only on an approver's recorded approval is not left for a team to discover (port). Setup asks one question
about code repositories and points to the runbooks part's first load. Not built, by the owner's decision: a check of
shell redirects against the outside-the-workspace option.

A live start of one worker was tried once on the build machine and refused by the runtime before any session began:
the worktree's repository had not been trusted by a person. Nothing past that point is observed: whether a worker's
session loads the gate hook, commits and reports is still unverified by a live run. Two changes came out of preparing
it (gap fillers): the printed command names the core plugin's folder, so a worker's hooks do not depend on what is
installed for its session, and the worker's sandbox may write the workspace's ledger folder and sitting state, since
without them a worker could not open the session its close-out is read from; the folder an ask's answers are read
from is denied.

### 0.4.1 (2026-11-19): three fixes from the security review of 0.4.0

A workspace sets `core_version: 0.4.1` and lists its code repositories under `repositories:`.

1. **A run binds only a worktree of a declared repository.** Dispatch bound any folder it was given, and a bound folder
   counts as the workspace's for the gate. It now binds only the top folder of a git worktree whose repository a
   person listed under `repositories:` in `workspace.yaml` (by folder or by the address it is cloned from; read from
   the team's copy), never the workspace, a folder that holds the workspace or the home folder, or the file system
   root. Setup asks for the list in its question about code repositories.
2. **The event script is known by where it stands.** Its quoted notes are left out of what a gate pattern reads only
   when the script is the program the part runs, after variable assignments, an optional python and a path; a part
   that merely mentions its name, or that runs a shell, `eval`, a `-c` flag, `xargs` or `ssh`, is read whole.
3. **A background start names the settings dispatch wrote.** The file must be `sessions/<run>/workers/<item>.settings.json`
   for an item dispatch bound, and its sandbox must equal what dispatch writes for that item now; inline settings, a
   copy elsewhere and an edited file are refused. The start is found behind `env`, `nohup`, `timeout`, `command`,
   `exec`, `nice`, `time`, `setsid` and `caffeinate`. Known limit, unchanged: any other wrapper, a script or a
   variable holding the program's name gets past, as with every check that reads a command.

### 0.4.2 (2026-11-19): three fixes from the review of 0.4.1

A workspace sets `core_version: 0.4.2`. A person whose repositories are listed by address adds the folders that hold
their copies to their `areas` file.

1. **The settings of a background start are the whole file dispatch wrote.** Only the sandbox was compared, so other
   keys could be added to the file. The parsed file must now equal what dispatch writes, key for key.
2. **A start names its settings once and leaves the file alone.** More than one settings flag is refused; the
   `--settings=value` form is read like the spaced one; a command that also writes, removes or touches the settings
   file in any part is refused. Known limit: the file is read when the command is checked and again by the runtime
   when it starts, and a write between the two from another process is not seen.
3. **An address is not enough to bind a worktree.** A repository's address is its own word for itself and any folder
   can be given one. A repository listed by address is bound only when its folder sits inside a working area the
   person declared on that machine (the `areas` file in the machine's config folder, which a session's file tools and
   shell writes are already refused on); one listed by folder stands as before.

From here, findings in new code that come down to rewording a command are written into the known limits, not fixed.

### 0.4.3 (2026-11-19): setup builds a workspace without a terminal

A workspace sets `core_version: 0.4.3`. Gap filler: the reference system has no setup step, its workspace was made
by hand by the people who run it, so nothing here is a port.

The defect, seen in two trial runs with a lead who does not use a terminal: after the interview the gate refused the
assistant's writes to the control files, since a control file needs an approver and the approver list was still
empty; the lead was asked to type commands to add herself, an agreement she had typed earlier was refused, and the
first share failed with a request for one more command.

1. **A setup command, valid only where there is no workspace.** `setup.py <workspace> show <answers>` prints a
   summary of what the control files will say; `build` writes them from the interview's answers file (approvers,
   gates and backstops, storage, modes, repositories, the team's own rules, the slots), records the founding approval,
   makes the first commit with its `Approved-by:` line and the first share. Whether there is a workspace is read from
   the team's copy and from what git remembers: the shared repository's branch, any commit in the folder that held a
   `workspace.yaml`, the folder's own tie to another address; on a shared folder, a ledger. Emptying the local
   approver list, deleting local files or pointing at another address does not reopen it.
2. **One typed agreement.** The person running setup must be an approver the answers name. Their agreement is read
   by the same reader as any other, for the subject "setup", from the runtime's transcript of that sitting, and only
   from messages typed after the summary as it reads now was shown. Changed answers are shown and agreed to again.
3. **No command typed by a person.** When the first share cannot go through (no address yet, no access) the command
   says what a person arranges in plain words, and `share` finishes it later. The refusals that used to tell a
   person to edit a file or run git now point to setup.
4. **The gate is unchanged.** A free-form write to a control file waits for an approver in a new folder too. The
   setup command writes from its own process, as the journal command does on a shared folder.
5. **Setup asks for the team's own rules**, one optional question, and for the shared repository's address.

6. **A missing git user name is set at first setup** (gap filler, owner decision). Only while there is no workspace
   yet, and only when the machine has no git user name: the person gives their name as an answer, the summary shows
   it ("You are <name>"), and the build sets it in that workspace's own git config, never the machine-wide one. It
   must be an approver the answers name. A name the machine already has is never replaced, and a session setting a
   name any other way is refused as before. Shared-folder teams are unchanged. The limit, plainly: at first setup the
   name is what the person told the assistant, covered by their typed agreement to the summary that shows it;
   nothing else proves it.

7. **Git's hooks are installed only inside the workspace repository** (defect found in trial run 2; owner's rule:
   never install into a machine-wide hooks folder). The installer followed git's `core.hooksPath`, so on a machine
   whose git config names one hooks folder for every repository it renamed that folder's own hooks and wrote stubs
   bound to one workspace there. Every repository on the machine then ran them, and a machine hook using the same
   rename convention ended up calling itself. Now the stubs go in the repository's own hooks folder (the common
   directory's, so linked worktrees share them) and no file outside it is created, renamed or edited. When a hooks
   folder is in force from outside the repository, the install sets the repository's own `core.hooksPath` to its
   own folder, writes the outside folder's path beside the stubs (`trampo-outside`, rewritten on every install),
   and each stub runs the machine's hook of the same name from that folder after its own check, with the same
   arguments and input, and returns its answer. A `core.hooksPath` a person set in the repository to another folder
   is not replaced: the install refuses and says what to do. The health check warns about a stub of ours left in an
   outside folder and prints the commands that put the old hook back; it changes nothing itself. The guard on the
   stub files covers the repository's folder, the folder git resolves and the recorded outside folder. Gap filler:
   the reference system has no such case. Limits: only the system and user scopes of git's config count as outside
   (a path given on a command line or through the environment is not read); the health check looks in the outside
   folder in force now and the one recorded, so a stub left in a folder no longer configured is not found; the
   recorded path is an ordinary file, like the hook kept as `.next`.
   **The machine's other hooks run for the workspace too** (owner decision: "but keep it to the repository"). For
   every executable file in the outside folder that carries a client-side git hook name (pre-commit, commit-msg,
   post-merge, post-checkout and the rest; not the two above), the install writes a pass-through stub in the
   repository's own folder that runs the machine's hook at its original path with the same arguments and input and
   returns its exit code. Backups, helpers and any other file name get none, and neither does a file carrying one
   of our marks. Each install follows the folder: a hook added there gains a stub, one removed loses its stub. A
   hook a person put in the repository's own folder is never replaced; the install names it, and the session start
   tells the person the machine's hook of that name does not run here. The stub guard covers the pass-through
   stubs. Limits: a hook added to the machine's folder runs for the workspace from the next session start, not
   before; the hooks a receiving repository runs (update, pre-receive and the like) get no stub; the guard does not
   cover the machine's own hook files, as it never did.

Known limits. The setup command is a program a session runs, and its checks are the same kind as the hooks': a
session that removes the folder's git history and names a different, empty address builds a new workspace there, and
still needs a person's typed agreement naming the approvers. The record of when the summary was shown is an ordinary
state file. On a shared folder the seeded memory files are journaled by the skill after the
build, as before.

### 0.4.4 (2026-11-19): defects from the second trial run

An independent judge read trial run 2 and listed what the product got wrong. Each item below was reproduced in a
failing test before it was changed. None is a port of the reference system: all are gap fillers.

1. **The agent loop's lock is released after every tick.** The loop script set a cleanup and then replaced itself
   with the tick program, so the cleanup never ran and every tick after the first found the lock held. The script
   now waits for the tick and removes the lock on any exit, a failed tick included, and passes the tick's exit
   code on.
2. **The approval reader is told which gated action it is reading for.** One subject can have several gated
   actions (a notice and a tracker item for one incident). The reader took only the subject, so any refusal near an
   agreement had to count against it, and "Yes, post the notice for X. Hold the ticket for now" read as a no. The
   gate now hands the reader the words of the gated action's name (those over three letters). Beside an agreeing
   sentence that uses one of those words, two things are read as being about another action: a sentence right
   after it that refuses in its own words (four words or more, none of them the action's, not pointing back with
   "it", "that" or "this", not opening as a condition), and a short refusal earlier in the message. What follows a
   colon in the sentence that agrees and names the subject is the terms being agreed to ("yes to the grant in
   <file>: template wording only, until Monday") and is a condition only when it opens as one or refuses. Without
   the action's words (a control file, a file outside the workspace) the reader is as strict as before, apart from
   the colon rule. Limits: the action's words are the team's wording for the gate, so an agreement in other words
   ("the ticket" for a gate named "create a tracker item") is still read strictly and the person is asked again;
   an agreement that does not name the subject still opens nothing; a refusal in a long sentence that avoids both
   the action's words and a pronoun, right after an agreement, is read as about something else. That last one is
   weaker than 0.3.2 and is the price of reading "Don't put the customer's name in either of them" as an
   instruction and not a refusal.
3. **A gated action is checked after the shell leaves the workspace.** The gate found its workspace from the
   shell's folder, so a release run from a code folder that is no bound worktree was not checked at all and left
   no approval record. The gate now remembers, in the product's folder under the person's config folder, the
   workspace each sitting was last seen in, and in a folder that belongs to no workspace it applies that
   workspace's gated actions and nothing else: the other folder's files, hooks and pushes are not its business.
   Limits: a sitting that never ran a tool inside the workspace is not known; the stop checks still find their
   workspace from the folder; one small file per sitting is kept and never removed.
4. **The run's state names a worker only once its session has opened.** An item whose start command was printed
   read "worker dispatched" even when the runtime had stopped the start at a prompt. It now reads "start command
   printed, no worker session has opened for it" until a session has opened for the item.
5. **The printed start command drops the child-session mark.** A start typed inside a session inherited that mark
   and the worker saved no transcript. The command now begins `env -u CLAUDE_CODE_CHILD_SESSION`, and the check on
   background starts reads through `env -u NAME`, which it did not, so a start behind it was not checked. The
   effect of the mark on the runtime is taken from the trial's run log and was not observed here.
6. **A sitting with no record is told so at each prompt.** This one changes a written rule and is flagged to the
   owner: the core rules said "a quick question leaves nothing", and the trial's person came back the next day to a
   question that had left nothing. The rule now reads: a question someone may come back to leaves an ad-hoc
   record, and only a question about using the assistant leaves nothing. The prompt hook says one line to the
   assistant while a sitting has had no record. It blocks nothing and repeats no reply.
7. **The constitution's date: not reproduced.** Nothing in the product writes a date into `constitution.md` since
   setup builds it from the seed, and the product has no date source of its own to read: it uses the machine's
   clock everywhere. A date in that file in the trial was typed by the assistant.
8. **Documentation** (`docs/agents.md`): the four one-time steps before a worker starts, an example launch program
   and worker prompt, who writes a standing grant, how an agent's copy keeps up with the team, the earlier-sessions
   folder, the tracker's state words, the handover file and the first push to an empty shared repository.

### 0.4.5 (2026-11-19): waits, shared agent state and the owner's answers to the second trial

A workspace sets `core_version: 0.4.5`. Each item was reproduced in a failing test before it was built. The label
says where it comes from: **as the reference does**, **the reference's intent with this product's mechanism**, or
**new (gap filler)**.

| Item | Label | What it does |
| --- | --- | --- |
| A. An agreement in the gated action's words opens the gate without the item's id | the reference's intent with this product's mechanism | Only while exactly one gated action is waiting in the sitting, and only from a message typed after the gate first refused. With two or more waiting the id is needed and the refusal says so, listing them |
| B. A real wait for an unattended worker | the reference's intent with this product's mechanism | `agent.py wait NAME ITEM KEY` moves an item from the pool to the waits. Waiting items count in the cap. Only an approver's reply ends a wait; another person's reply is noted and the wait stays. The approver list is this product's |
| B. Agent state guarded from hand edits | new (gap filler) | A session's write to `.trampo/state/agent-*` or `sessions/agents/` is refused |
| C. Agent state shared through the team's repository | the reference's intent with this product's mechanism | `sessions/agents/<name>.json`, one commit per changed tick, an idle beat once an hour; a monitor in another clone syncs and reads it |
| D. Assigning an item to an agent is a seeded gated action | the reference's intent with this product's mechanism | Shipped with the agents mode as a pattern over the tracker slot's `assign`, with the agents' names read from `agents/*.yaml` |
| D. The slot runner checks the same gates | new (gap filler) | Inside a session, `slot.py` refuses a gated call that holds no recorded approval naming what the call names. From a security review of D |
| E. Recording an approval for a control-file commit made outside a session | new (gap filler) | `prepush.py adopt <workspace> <commit>`: the approver's own typed agreement naming the commit, never a reply through the ask slot, never an agent |
| G. A skill file is a control file | new (gap filler) | A write under `.claude/skills/` waits for an approver. The reference deliberately leaves its skills folder ungated: its agents edit their own skills daily. The gate here rests on the owner's decision that a person approves each proposed skill. The trial's lock on that folder was the runtime's own |
| Repeated causes in the review | new (gap filler) | The count joins classes that differ only in case, spaces or underscores, and sessions whose dated subjects share a name |
| A trial tick for the monitors | new (gap filler) | `--dry-run` on `monitor` and `release` |
| A backstop recorded as "nothing yet" | new (gap filler) | The health check warns, as the setup text already promised |

Not built, by the owner's decision: a person as a grant's holder.

**Security review of D.** The gate read the raw command, and the slot runner takes `--timeout N` between words and a
workspace path with a space, so `tracker assign` could be spelled past the pattern; the same was true of
`create a tracker item`. The gate now also tests each pattern against the call as the runner reads it. An assignee
that reaches the line through a variable cannot be read from the text, so a word with shell expansion in the
assignee's place asks for approval, and the runner itself checks the words it was really given.

**Security review of G.** Three findings had one cause: the approval was matched by a word derived from the path and
the write was matched by text. They were fixed as one change of shape and not three patches.

1. A skill is approved as `skills/<name>`, not by its bare name. A skill called "notes" was opened by "Yes, send the
   notes to the committee". An agreement that gives the path satisfies it too. A name outside lower-case letters,
   digits and hyphens, or under three characters, is refused whatever was said.
2. Every control path a command writes is found, not the first one. A command that writes more than one is refused
   (one command for each), and a skill path holding `..` is refused. Before, an approval for one skill carried a
   second write in the same command, and reading one skill while writing another asked about the one that was read.
3. Paths are compared the way the disk compares them. Shell patterns for every control file ignore letter case, and
   a file written with the Write or Edit tool belongs to the workspace when its folder is the workspace on disk,
   however the folder's name was spelled. Before, `.claude/Skills/...` in a shell command, and any control file
   reached through the workspace folder's name in another letter case, were not guarded at all. That second gap was
   older than G and covered every control file.

The same review asked whether other control files share the first finding. They do, and this is **not fixed here**
because it changes what approvers type for gates already released: the folders `slots/`, `agents/`, `.claude/hooks/`
and `.claude/agents/` are approved by the words "slots", "agents" and "hooks", so "go ahead and tell the agents"
opens a write to `agents/`, and `.claude/agents/` shares its word with `agents/`. The files (`workspace.yaml`,
`constitution.md`, `grants.md`, `approval-gates.md`, `settings.json`) carry a dot or a hyphen and do not have the
problem. The fix would be the one used for skills: the folder's path with its slash as the key.

Known limits.

- A: the agreement may be about something similar that uses the same words; a wait for a file outside the workspace
  counts as a waiting action too.
- B: a non-approver's reply is used up by the poll and appears only in that tick's output.
- C: a stopped loop is noticed from another clone after two intervals and one hour; each monitor tick runs a sync;
  a pause is shared at the next tick.
- D: the pattern covers the slot runner and `slots/tracker`. An agent's name anywhere after `assign`, and any
  unexpanded shell word, asks for approval, so some assignments to people ask needlessly. The runner's own check
  applies only inside a session and only to calls made through `slot.py`.
- E: one record covers every control path of the commit.
- G: only `.claude/skills/` in the workspace. Whether the runtime also asks before a write there was not observed.
  Which paths a shell command writes is still read from its text, as for every gate that reads a command: a path
  built at run time is not seen.
- Path comparison by the disk works only for folders that exist; a control folder being created under another
  spelling of a parent that does not exist yet is not matched.
- Repeated causes still depend on the class a person typed, or on subjects that share a name.

Left alone, for the owner: reply length, and card work writing system facts back to runbooks.

### 0.4.6 (2026-11-19): folder approvals by path, and card work feeding the runbooks

A workspace sets `core_version: 0.4.6`. Each item was reproduced in a failing test before it was built.

| Item | Label | What it does |
| --- | --- | --- |
| A control folder is approved by its path with the slash | new (gap filler) | The keys for `slots/`, `agents/`, `.claude/hooks/` and `.claude/agents/` are those paths, met by the folder with its slash or by the path of a file in it. The reference has people read an approval; a reader in code needs a key an everyday sentence cannot contain |
| The settings file is approved as `.claude/settings.json` | new (gap filler) | `settings.json` alone is the name of many files a team may talk about |
| A card writes the system facts it learned into the runbooks at close | as the reference does | System facts go in the system or flow runbook in the same session; what was checked for the card stays in the record. A fact not seen replayed is marked the way a first-load draft is |
| A done card's record carries a `runbook:` line | new (gap filler) | `event.py close` warns, and closes, when a done card's record has no such line or still holds the template's placeholder. It refuses only a line that names a runbook that is not a file: that is a false statement in the record, not a forgotten line. The owner chose the warning over a refusal. The reference states the rule and does not check it in code |

**The approval keys, in full.** Before 0.4.6 a control folder was approved by its last word, so "Sure, go ahead and
tell the agents" opened a write to `agents/card.yaml`, and `.claude/agents/` shared the word "agents" with `agents/`.
Now `agents/` is not met by `.claude/agents/...`, and the reverse. This changes what approvers type for gates already
released: "Yes, change slots" no longer opens anything; "Yes, change slots/" or "Yes, change slots/tracker" does. An
approval recorded before the upgrade for a folder change that was not pushed yet no longer covers it, and the
approver is asked again.

Left as they are, with the reason: `workspace.yaml` and `constitution.md` sit at the workspace root, so their name is
their path. `grants.md` and `approval-gates.md` are still approved by file name without `memory/shared/`: the names
are not everyday words, the full path is a lot for an approver to type, and a yes giving the full path already
satisfies them. This is the owner's decision: they stay approved by file name. The weakness that remains is a team
that keeps another file with one of those two names.

**Item G of 0.4.5, relabelled.** The skills approval is new (gap filler). The reference deliberately leaves its
skills folder ungated, because its agents edit their own skills daily. The gate rests on the owner's decision that a
person approves each proposed skill, not on the reference's practice.

Not built, by the owner's decision ("not now"): a word budget for replies.

Known limits.

- A bare yes typed after the gate has asked, while it is the one thing waiting, still opens a control folder
  without naming it (0.3.2, kept).
- The folder rule tells `agents/` from `.claude/agents/` only by the text right before the word; a path such as
  `old/agents/card.yaml` in an approval meets the key `agents/`.
- The close check warns for a missing line and so does not stop a close. It reads the record's line and that the named files exist. It cannot tell whether the facts are in
  them, whether a fact was missed, or whether "none learned" is true.
- The check runs only for a card session closed as done whose record is `sessions/<subject>/session.md`. A card
  with no record file is not asked.
- The card mode named `qa/runbooks/` where the runbooks part writes `runbooks/`; the mode now says `runbooks/`.

**The publishing scan was blind on macOS.** `scripts/deny-scan.sh` looked for ticket-key and 12-digit shapes with
`\b`, which `git grep -E` honours on Linux and ignores on macOS. On a Mac the shape scan matched nothing and printed
"clean", while the same script failed in CI from 0.3.2 on. Every local "clean" before 0.4.6 covered the terms file
only. The pattern now spells its edges out, and a test builds a small repository holding each shape and expects the
script to fail on the machine the suite runs on. The fixed scan found seven lines, all one fictional account code in
the approval tests and `core/protocols/gates.md`; the code was renamed to a lower-case form the scan does not flag.
The approval reader treats any letters, a hyphen and digits as a code, in either case, so the tests read the same
behaviour, and a direct test now holds "a code is matched whole". No file was excluded from the scan.

### 0.4.7 (2026-11-20): a card closes as done only on a QA verdict of PASS

A workspace sets `core_version: 0.4.7` and copies the card mode's seeds and templates again.

| Item | Label | What it does |
| --- | --- | --- |
| A done close of a card needs a last QA verdict of PASS | new (gap filler), owner decision 2026-11-20 | `event.py close --outcome done` on a card session reads the last line starting `Verdict:` in `sessions/<card>/qa-report.md` and refuses unless it is exactly `Verdict: PASS` |
| One verdict line per QA pass | new (gap filler) | `Verdict: PASS`, `Verdict: FAIL` or `Verdict: CANNOT-VERIFY`, at the start of a line, nothing after the word. The last one in the file counts. Written into the card mode, a `qa-report.md` template and the worker brief |
| `run.py confirm` reads the same line | new (gap filler) | A few lines, so it was built: a QA pass that failed after the worker closed shows up when the controller confirms the item |

**Why it is a gap filler.** The reference requires an independent QA pass before a card is delivered and says so in
its instructions. No script of its own reads a QA verdict when a card closes. The nearest scripted check there is
at the first push of a branch, which wants a recorded passing self-check for the commit being pushed. That is a
different check at a different moment, so the rule here is the owner's decision, not a port.

**What is refused.** A missing report; a report with no verdict line; a last verdict of FAIL or CANNOT-VERIFY; a
last `Verdict:` line that is not one of the three words written exactly (the template's placeholder, lower case,
words after the verdict). A park is not asked, and neither is any session that is not a card. The mode already
let a push go ahead on `skipped: no local path`; such a card can be pushed and parked, and cannot be closed as done.

**What this check is not.** The close command reads one line of a file that the same session can write. It does
not know whether a QA helper ran, whether it was a different helper from the implementer, or whether the evidence
above the line is true. An assistant that writes `Verdict: PASS` itself passes the check. It turns a forgotten QA
step into a refusal with instructions; independence stays a rule of the mode that a person can audit by reading
the report. The control outside the assistant is the team's own review and release step.

**The worker path.** A worker in an epic run closes its card with the same command, so the check applies to it
unchanged. The brief now tells the worker where its falsifying helper writes and what the last line must be.
`run.py confirm` lists the verdict beside the other things an item lacks.

**A recorded skip, closed on an approver's yes.** new (gap filler), owner decision 2026-11-20 ("yes, an approver
can move it"). When nothing can run locally, the QA pass is the line `Verdict: SKIPPED: <reason>`. A done close of a
card whose last line is a skip waits at the gate hook for an approver's yes naming the card, which is recorded as an
approve line under the gate `close a card with QA skipped` with the card as its key: the same record every other
approval uses, not a second store. The close command and `run.py confirm` accept the skip only when such a line, by
someone on the approver list, names that card. FAIL and CANNOT-VERIFY stay refused whatever was said, and a skip
with no reason is not a skip. The yes is read from the conversation and written by the gate hook, so it carries the
same trust as other approvals: the hook reads who typed it from the declared git name, and the reason in the report
is the assistant's own text. A worker in an epic run cannot ask a person, so it parks a skipped card.

**Deferred: a forward move that skips a phase of the run.** The run's ladder refuses only a move back without a
cause token; any forward move is accepted, including one past "Test checks". The owner decided not to refuse it for
now ("No for now"): `run.py confirm` already reads the item's own report, its review request's checks and findings,
and its QA verdict before the controller treats it as finished, so a skipped phase still shows up where it matters.

Known limits.

- The verdict belongs to the file, not to a commit: a PASS written before later changes still reads as PASS.
- A card session whose subject is not the folder name under `sessions/` is told its report is missing.
- A team that keeps QA reports elsewhere has to write the verdict line in this file as well.
- An approver's yes to closing a skipped card stays valid if the report later gets a new skip with another reason.
- The skip's yes is accepted from any ledger in the workspace, so a yes recorded in one session counts in another
  session on the same card.

Also in this release: the README and the adoption page say Python 3, tested on 3.12. The changelog line about the
visual README and the `docs/wiki/` pages moved from "Unreleased" into 0.4.7, because those pages were committed
after the 0.4.6 tag.

### 0.4.8 (2026-11-24): a lite setup for one person

A workspace sets `core_version: 0.4.8`.

| Item | Label | What it does |
| --- | --- | --- |
| Setup offers lite or full | new (gap filler), owner decision 2026-11-24 | Lite is the core, the card mode and the runbooks part, for one person. It asks three questions (the team or workspace name, the code repositories as folders on this machine, the approver) and sets everything else |
| Lite is refused when the card mode or the runbooks part is missing | new (gap filler) | The refusal names the missing parts and says to reinstall the `trampo` plugin (`claude plugin install trampo@trampo`): since every part ships in it, a part is missing only from a broken install |
| Lite writes the named repositories into the person's `areas` file | new (gap filler), owner decision 2026-11-24 | Only after the person agreed to a summary that names those folders. Until now the product never wrote that file; a person did, by hand |

**Lite's defaults, against the full interview's recommended answers for one person with no second reviewer.**

| Setting | Lite | Full, recommended |
| --- | --- | --- |
| storage, branch | git, main | git, main |
| approvers | the person at the keyboard | the same |
| modes | card | the person's choice; card for this comparison |
| outside | ask-first | ask-first when changes pass no review |
| areas | the named repository folders, written by setup | written by the person, by hand |
| gated_commands | none | none unless the team names one |
| backstops | none, since there is no gate | asked for each gate |
| slots | stubs | stubs, or the mock for a trial |
| rules | none | optional |
| remote | not asked; shared later with `setup.py share` | asked when the team has one |
| grants, retro, caps | the seed's values (90 days; every 7 days over 14; 600 and 1,500 words) | the same |
| seeds of the card mode and runbooks | copied by the build | copied by the assistant |
| summary | one more line naming the folders that go into `areas` | no such line |

Lite matches full (owner, 2026-11-24): `workspace.yaml`, `constitution.md`, `AGENTS.md` and
`memory/shared/approval-gates.md` are byte for byte what the full interview writes for the same person answering
the recommended way, and a test holds that. The differences are only the rows above that are not control files: the
`areas` lines, the remote not asked, the seeds copied by the build, and one summary line. A first build had added a
gate on code pushes; the owner removed it, since lite gates only what full gates. No release or push command is
gated: the skill's rule is never to write a pattern over a command the team has not named.

Known limits.

- The `areas` file is written outside the workspace, on this machine only, and nothing records that setup wrote it.
  A second machine needs its own lines.
- A repository is named by its folder, which suits one person on one machine; a team moving to the full path lists
  it by address.
- Lite takes only its own answers: an answers file that sets anything else is refused, not merged.

### 0.4.9 (2026-11-25): lessons from the first lite run

A workspace sets `core_version: 0.4.9` and copies the card mode's seeds and templates, and the runbooks template
`first-load/questions.md`, again. The first real run of the lite path, on a demo booking app, found three gaps.

| Item | Label | What it does |
| --- | --- | --- |
| Setup suggests a name only from the folder | new (gap filler), owner decision 2026-11-25 | `setup.py WORKSPACE name` prints the folder's own name; the setup skill suggests that or nothing, never a name from the account, an email, a connector or the environment. In the run, a fresh folder was offered a name taken from the signed-in account |
| A person changing a card's scope or direction is a counted interaction | restores the practice it was built from | That practice counts a correction to the acceptance criteria or the direction, and a correction outranks a clarification. The card mode now names scope changes in any phase, so a cut made at close-out is counted too |
| "A product decision" is not by itself a reason for `no durable lesson` | new (gap filler), owner decision 2026-11-25 | The lesson is about how the session scoped the work, for example: keep a card to what was asked and offer extras as separate cards. In the run, a scope cut was closed as "no durable lesson" because it was called a product decision |
| Assumed, not asked | new (gap filler), owner decision 2026-11-25 | A question the session settles alone (from a README, by inference from another answer, or by choosing a design) goes in the record's Decisions table with `assumed, not asked` in the By column. First load's `questions.md` gains Answer and By columns and keeps such rows the same way |
| The lite setup page and the storyboard | documentation | The page says it was run end to end on 2026-11-25; the storyboard is ready to record |

Known limits.

- The rules on scope changes, lessons and assumed answers are text in the card mode and its templates. No script
  reads the Decisions table, the memory promotion table or `questions.md`; the close check still counts only that
  every memory promotion row is filled.
- A worker brief must not carry "assumed": the epic run's brief check refuses unsettled words, so assumed answers
  stay in the record, where the person sees them, and a brief names them only once they are settled.
- The name helper gives the skill one deterministic source. It cannot stop a model from reading other context; the
  skill text says not to.

### 0.6.0 (2026-11-27): two parts that need nothing

A workspace sets `core_version: 0.6.0`. Both parts are additions to the practice they were built from.

| Item | Label | What it does |
| --- | --- | --- |
| Only the skills a mode or an agent calls as a step ship | owner decision 2026-11-28 | Each part ships a skill only when one of Trampo's modes or agents names it as a step: write-epic, write-task-description and write-acceptance-criteria in planning, with estimate-story-points, which all three call at their sizing step; reproduce-first, code-principles, watch-change and grill-me in practices. Goal prompts, handing off and adversarial plan review were built and then removed, since nothing called them |
| watch-change and grill-me ship as mode steps | owner decision 2026-11-28 | watch-change is the card mode's step after a change whose failures only show over time; its examples and tests use only flags Linux and macOS share, and a test fails if a one-system flag comes back. grill-me is the epic run's step for testing a plan before its items are drafted. It is an original text written after the grilling skill by Matt Pocock (MIT licence), credited in `NOTICE` |
| Planning and practices install without the core | new | The skills are habits and drafting aids that make sense in any project, so neither part has a `dependencies` key, a `kind:` or seeds, and neither calls the slot runner, which belongs to the core |
| Planning skills produce drafts only | new | The proven skills were written against one team's tracker. A part that needs nothing cannot call a tracker slot, so each skill shows a draft and the caller creates the item after a person approves |
| House style is a file the project names | new | The team's item types, point scale, planning window and markup were written into the proven skills. Here they sit in one file named in the project's CLAUDE.md or AGENTS.md, with a default shipped in the part, so a team changes a file instead of a skill. Calibration numbers and reference items from the proven team are left out |
| Readiness stays in the epic run mode | new | `write-epic` does not run the readiness step; the run mode owns it |
| Required steps in the modes | owner decision 2026-11-28 | Each kept skill is a step a mode or an agent calls, directly or through another kept skill, at the place the practice it was built from calls it: the card mode's premise check and bug slice, its fix choice and build briefs, triage's drafted items, card triage and the card agent's drafts, and readiness in an epic run. Each calling mode declares the part as a dependency. A workspace's own mode files are not rewritten on upgrade, so existing teams copy the lines in |

Known limits.

- The boundary rule (a part names no other part, no workspace path and no core file) is checked by a test over
  words and paths. It cannot tell whether a skill's advice quietly assumes a workspace.
- A test checks that every shipped skill is named as a step in a mode's skill or seeded mode file, or by a shipped
  skill that is, and that each calling mode declares the part. It cannot check a team's own copied mode file, which the team may have changed.
- Planning's size proposals depend on the team's own calibration. The default house style has none, so a team
  that wants sizes it trusts adds its reference items to its own file.

### 0.6.1 (2026-11-28): readiness for one card, seeded team rules, security hardening and two security reviews

A workspace sets `core_version: 0.6.1`.

| Item | Label | What it does |
| --- | --- | --- |
| Readiness runs for one card and for a draft | owner decision 2026-11-28 | Supersedes the 0.6.0 row "Readiness stays in the epic run mode". Card intake and each card triage draft get the capability checks, a one-item walk and one numbered ask; a full record only for a production data step, a new repository, role or secret, or an outside approval |
| Readiness lives in the core | new | The card, agents and run modes all declare the core and none depends on the run mode, and the verdict is read by core code |
| Code reads a verdict only from a run's own record | new | A worker may write its item's folder, so a Readiness block there is read by a person, never by dispatch, and a run is never named after one of its items |
| Capability checks read and never write | restores the practice it was built from | Identity and scopes, a secret's existence, a read-only database user, permissions simulated as the runtime principal; what only a person may decide is sorted as a question before any default can match |
| The owner's working rules are seeded team rules | owner decision 2026-11-28 | Writing, Delegation and Brevity ship active in the seed `constitution.md`, Brevity pointing to the core answer shape rather than restating it, with a made-up personal example in `people/` |
| Only someone other than the author decides a review finding | new, security review of 0.6.0 | An author could otherwise reject the agent's findings on their own change and keep them from being raised again |
| A held agent posts nothing | new, security review of 0.6.0 | A worker's report is a word the tick applies after its pause and damage checks, so a pause stops posting and no report is lost |
| Nothing an agent keeps is within a worker's reach | new, security review of 0.6.0 | One function names every agent file, all under `.trampo/agents/`; a test runs every kind and fails if any file it writes is worker-writable |
| A word belongs to its item by where it lives | new, security review of 0.6.0 | Words are read only from the item's own folder, the one per-item path in that worker's sandbox, so no check a worker could satisfy is needed |
| Item ids that collide with tick records are refused | new, security review of 0.6.0 | One check refuses `agents`, `release-monitor`, agent names and run folders wherever an item enters a pool or gets a worker |
| Hosts come from readiness, capped by the team's list | restores the practice it was built from | Each item's `## Hosts` line, within `run: allowed_domains`; one check in dispatch and the health check refuses a wildcard or a production host |
| Worker credentials are proven, not just named | restores the practice it was built from | Must-pass and must-fail probes before any dispatch or agent start; a failure starts and claims nothing and is told once |
| The worker guard ships in log mode | restores the practice it was built from | It flags what a refusal rail forbids and blocks only when the team says so, as the other gates began |
| Evidence is a fifth slot | owner decision 2026-11-28 | One contract with a mock and a contract check; the stub refuses, so a team with no store gets a refusal, not a leak |
| One list of slots | new | `slot.py` holds it; setup, the health check and the contract check read it |
| The contract check watches adapter arguments | new | A sampled process table catches a credential in the arguments of a program an adapter starts, and never repeats the value |
| The scope rule lives in the AGENTS.md and approval-gates seeds | new | It is prose with no check, so it is not a numbered core rule, and a team must not lose it by deleting its own constitution |
| An agent's ownership is re-read before every tracker write | restores the practice it was built from | One helper is the only path for agent tracker writes; a test fails if a write path skips it |
| Notices are metadata only | restores the practice it was built from | One line naming the sender; the ask contract check refuses a row with a body |
| One sessions folder, one launcher | new, security review of this release | A unit held by one agent or an unfinished run is refused to every other |
| The review evidence location is fixed at launch | new, security review of this release | The launch program names the worktree; a worker's word cannot point the unsandboxed tick anywhere else |
| The release window waits on a deploy contract | new | The code-host contract gives no deploy rows and the tracker no item-to-change link, so the window still opens at the tick that sees the item done |
| The trailing-ask check stays log-only | new | A question after a long answer is sometimes right, and a false block costs a turn. Overturned in 0.7.1 (T106, owner yes 2026-12-09): a long answer that asks late is sent back once |
| A blocked share is told from the session skill | new | The skill names the owning session and the file ages; sync.py's output is unchanged |

- Resolving a finding on the code host without a reply still counts it as accepted. It changes the counts only; recorded as a known limit.
- The skip of the intake wait for an unattended worker is not built: it needs a verdict a worker cannot write.

### 0.6.2 (2026-12-01): the deploy step and card build rules

| Item | Label | What it does |
| --- | --- | --- |
| The deploy step is each team's own, and optional | owner decision 2026-11-30 | `code-host deploys <item>` answers, from the team's own flow, the production deploys of an item's change, each with its time and build and the last good build before it. When answered, the release monitor opens each window at the latest deploy and a FAIL names the last good build. Left out (exit 3), the window opens at the tick that first sees the item done, and the contract check passes with a note. In the owner's words: "it will depend on the team, because it's based on our agile process, but other companies can have different flows." |
| How long an item waits for its deploy is the team's | new | `undeployed_days` in the release definition, 14 by default, because release trains differ; an item left unwatched is told once, since silence never approves |
| Card build rules are prose, each said once at its step | restores the practice it was built from | Eleven rules join the card mode where they apply, and a test fails if one moves section or is said twice. The product-repository rule has no code check: no Trampo code reads a product repository's diff, and telling a note from documentation is a judgment |
| A discrepancy class goes to the team's house style | restores the practice it was built from | A team cannot edit a part's skill in place; the house style it owns wins over the skills, and the criteria skill keeps its rules in every draft |

### 0.7.0 (2026-12-07): the findings agent

| Item | Label | What it does |
| --- | --- | --- |
| The tick deploys to the test environment, under a lock | owner decision 2026-12-01 | A worker holds no deploy credential. The controller or the agent tick deploys an item's build to the test environment while holding that environment's one exclusive lock, so one item's proof never overwrites another's. It is the review agent's split: the worker writes files, the tick acts outward |
| 0.7 is a general findings agent, and security is its first setup | owner decision 2026-12-01 | The agent reads findings from a slot, decides each one (a rule, a proof, an ask or an item) and sends results where the team's setup says. Nothing in it names a scanner, a code search or the card agent: those are one team's setup. Security ships as the first ready-made setup. In the owner's words: "we should be able to expand to different types of teams, that they have different types of work or research, or they use only reports" |
| Findings is a sixth slot | owner decision 2026-12-01 | A slot answers findings as rows (id, severity, subject, status, link), filled from a scanner, an imported report or a sheet. A team with none leaves it empty |
| The findings agent drafts items, and a person creates them | owner decision 2026-12-01 | Agents still never create items; the ask carries the proof, so the person's step is one reply. The 0.8 colours are where this may relax for Green work |
| An approved rule settles its findings unattended | owner decision 2026-12-01 | A person's approval of a rule is the yes for every finding it matches. Each rule is mechanical and tested, a few guards are never overridden, an unapproved rule runs dry, and each write cites the rule, its approver and an expiry |
| Replaying a fix's flows before its item is a team setting, off by default | owner decision 2026-12-01 | The draft lists each flow with its last verified state and marks a step not run as not proven; a team with a test environment may turn the gate on |
| One severity scale, mapped by each team | owner decision 2026-12-01 | Four ranks: critical, high, medium, low. A team maps its own labels onto them once; the review mode's BLOCKER, MAJOR, MINOR and NIT are the code mapping. An unmapped label ranks critical, since unknown never passes. The goal order (security, quality, velocity) only breaks ties |
| With no tracker, drafted items go to the known-issues register | owner decision 2026-12-01 | The register is already where a person decides from, so a team with no tracker still gets every finding recorded and decided |
| A team may declare its own slots | owner decision 2026-12-01 | The core keeps its slots and contracts; a team adds a slot with its own contract, checked the same way, its output marked as untrusted data and its writes gated by effect. In the owner's words: "it depends on how a release goes, because this one is based on our process that's an agile process, so we can get a release as a definition of done or something like that". What a release or done means for each kind of work is the item loop's profiles, later |
| 0.7 ships in two releases | owner decision 2026-12-01 | 0.7.0 when the findings agent runs end to end with the security setup and with one that is not security; asks, records, measures, the monitor's never-list scan and attachment verbs follow as 0.7.1 |
| Strong actions are classes by effect, in one core list | T86 (CR4, CR5, AG4) | Wording alone left a send to a client weak. Today's words stay as ways of saying a class, so no gate gets weaker. The protocol, the seeds, setup and card triage name the same list, and a test checks every copy |
| A part's severity mapping wins over the team's for its own labels | T89 | Otherwise a team's file could rank a BLOCKER low, and the checker never posts a low NIT |
| An unmapped review label is posted as its rank | T89 | The label is the worker's own text; only a rank word reaches the code host |
| The ledger stores the rank, not the label | T89 | The writer knows which mapping applies; the ledger holds no part's words |
| Five proof shapes, in one list | T90 (CR2, CR3) | `common.PROOF_SHAPES`, named by the seeded verification method and checked against it; the proof worker and an item's independent check read it from there |
| The QA skip is worded for any kind of work | T90 (MC8) | "no way to check it now"; the gate is unchanged, and the reader takes any reason, so older records keep counting |
| Workers write no outward state; the controller and the tick act from their files | T18, owner decision 2026-12-01 | One shared path, `outward.deliver`, for the controller and every agent kind, so the findings agent's workers get it by using it. The worker's start denies outward writes as a rail, and the deploy credential it never holds is the backstop |
| A lock is a workspace's item, and deployed means holding it | T18 | Two teams on one machine may share item keys, and a stored "deployed" flag outlived the lock it was taken under; the lock record carries the commit instead |
| Parts declare the slots they use | T88 (SL1, SL2, SU7, AG9) | `slots:` and `optional_slots:` in each `module.md`, the core's included. Used slots are the declared ones plus the team's own; a part that cannot be read counts every core slot as needed, and a test fails an undeclared call |
| A team slot's write is named by its class | T88, owner decision 2026-12-01 | The gate is `<class>: <slot> <verb>`, so `approval.strong_class` reads the class from the name and there is one list of strong actions. The name avoids the word "slot", which the never list refuses |
| Every slot call goes through slot.py | T88 hardening, security review 2026-12-01 | The gate hook reads the typed line, and a quoted or reordered verb in a direct run of a slot program slipped past it; slot.py checks the expanded arguments, so a direct run is refused and the one check stands |
| A team slot's gates fail closed | T88 hardening, security review 2026-12-01 | Names come from the agreed contracts as well as the local files, so deleting or renaming a contract here never removes its gates |
| Findings rows carry plain values, checked in one place | T73 | `slot.finding_rows` bounds rows, size, field names and statuses for the runner, the contract check and agents, and refuses a failing answer whole, since agents read these rows unattended |
| A settled finding comes back within 90 days | T73 | A settle names its rule, its approver and an expiry at most 90 days out, refused by the runner and again by the adapter, so no finding stays settled unseen |
| Claims are ordered by the shared store | T23 | On git, the order the claim files reached origin; on storage: files, the order of an exclusive create. Never a machine's clock, and a claim only written locally holds nothing |
| One item is worked from one copy at a time | T23 | An item's claims name the copy that took them, so a second machine waits rather than working the same item |
| The work area is handed over before the first edit | T23 | `sessions/<item>/area.md` names a folder and paths for any kind of work, not only a code repository |
| The test-environment lock is held on the machine and in the shared claims | T23, T23b, owner decision 2026-12-02 | The shared claim alone holds across machines but let two workspaces on one machine deploy to one environment at once, so the machine lock stays too, taken first and given up when the claim does not hold; no item waits holding one half. The monitor cannot read another workspace's claims, so it tells a person about that workspace's lock and never frees it |
| The team copy is read by its full name with replace objects off, and moving it waits for a yes | T99, owner yes 2026-12-02, ships in 0.7.0 | git resolves a short `origin/<branch>` to a local branch or tag first and honours replace objects under every name, so one machine's git could turn the gate off; these are rails, and origin's protected branch is the backstop |
| Pi is gated as Claude Code is, and a yes is one the extension recorded | T100, the owner's Pi pull request and its security review, ships in 0.7.0 | Pi stores templates and extension messages as the user's and resolves paths its own way, so the gate normalises each path once, trusts only typed input the extension recorded, guards the transcript it is handed, and setup reads only the pinned transcript |
| A findings setup is a control file per setup, and one that fails a check is not used | T75, owner yes 2026-12-02 | What an unattended agent acts on changes only on an approver's yes and fails closed; a source sits under one class, and an unmapped source is counted, never acted on |
| The diff security pass decides only on what the tick reads, and a pass it could not run says so | T80, owner yes 2026-12-02 | The worker reads untrusted change content and could leave a file or a secret out of its diff, and the tick runs outside every sandbox so it never runs git in a worker's folder; the tick reads the diff, the base and the findings at base and head from the slots, and a missing or failed read is "This is not a pass" with the reason |
| Agent kinds are declared by the parts that ship them, and loaded only from parts installed beside the core | T74, ships in 0.7.0 | A workspace folder is writable by workers, so a kind found there could run code nobody installed; a kind declared twice or shadowing a core kind is refused rather than resolved by order |
| An agreed rule settles unattended, and the rule book decides it | T77, owner decision 4, ships in 0.7.0 | A rule is field tests over a finding row: a field the finding lacks never matches a rule and always matches a protect condition. A rule is approved when it is in the setup as the team agreed it, and its approver is the one that agreement's record names, read with the agreed setup so the tick and the rule book read one copy; a local-only rule runs dry. A settle needs both copies to allow it, so a local edit can only restrict. In the tick the rules run first, after classing and before the cap and the worker places, so a settled finding takes no place. A tick that settles says so and shares its ledger, as an unattended write to a source never reads as quiet |
| A finding's worker is a read worker, and the tick reads its report in a fixed shape | T78, owner decisions 1 and 3, ships in 0.7.0 | The worker reads untrusted findings, repositories and fetched pages, so its only write is its own folder, through its shell under a sandbox that fails closed, with the file write tools removed because they run outside the sandbox and the gate resolves links only when it checks; it holds no credential. The tick checks keys, plain values, the id and the evidence hash before recording anything, keeps the hash and never the text, and sends an escalate, a refused report and a major candidate under no-major-upgrade to a person |
| Every finding the findings agent acts on has a disposition that lapses, or the tick is not a pass | T76, ships in 0.7.0 | A finding no one decided sits unseen. Each kind (rule, ask, hold, proof, candidate) carries when it lapses: a hold at most three days, an ask one day from when a person was told, a proof or candidate while the finding is listed. One check counts only an unlapsed kind, so a lapsed hold, an unanswered escalate or a stale source's finding is never read as handled; a person defers a finding with a rule that expires, never a hold |
| The findings agent drafts and a person creates: it never creates or writes to an item | T79, owner decisions 3 and 8, ships in 0.7.0 | A proven finding reaches a person as the setup's output names. An item is made only by a person from the agent's draft, so nothing reaches the tracker or the item agent without a yes; only an approver's no declines, and text from the findings source never reaches a draft, an ask or a report |
| A findings report is written only under `reports/` | T79b, owner yes 2026-12-07, ships in 0.7.0 | Anywhere else a session may read the lines as instructions, and no list of such places stays complete, so an allow list replaces the control-folder deny list. The tick opens no part of the path through a link. |
| A read worker loads the project's settings and none of the person's own | T101, owner yes 2026-12-07, ships in 0.7.0 | A person's hooks run outside the sandbox and their instructions are not the team's. `--setting-sources project` keeps them out; `--bare` would also drop the core plugin's hooks, the gate among them, and the login. Auto-memory is off for the same reason. |
| A read worker gets published versions from its brief, never the network | T102, owner yes 2026-12-07 (option A), ships in 0.7.0 | A worker reads untrusted text, so its sandbox reaches no host. The tick reads the versions through the core packages slot, checks them as plain values and hands them over as data, so a reached finding can still be proven fixable. |
| A read worker starts in dontAsk mode with an allow list | T101b, owner yes 2026-12-07, ships in 0.7.0 | The bypass acceptance lives only in the person's own settings, which a read worker must not load, so a bypass start never started. dontAsk refuses every tool not allowed instead of asking; the allow list is the sandboxed shell and the read and search tools. The hooks know the worker by its environment, not only its mode. |

### 0.7.1 (2026-12-10): reporting problems and opt-in telemetry

| Item | Label | What it does |
| --- | --- | --- |
| A problem report is a masked local file a person posts themselves | T103, owner yes 2026-12-08 | The reporter writes one file under `reports/` and sends nothing. Masking is by shape plus the workspace's own names, and when unsure it masks: a secret label masks to the end of its line. The project runs no server and receives only what a person posts. |
| No network unless a team turns telemetry on | T104, owner yes 2026-12-07 and 2026-12-08 | Trampo makes no network call of its own. Telemetry was the one exception until the notice of a newer version and `upgrade.py --to` came (issue #481, below): allow-listed weekly counts, only to a collector the team names in `workspace.yaml`, never from a worker; the project runs no collector. Setup asks once with no as the default, the state is the health check's first line, and four ways turn it off. `off` is per machine because `workspace.yaml` changes only on an approver's yes. |
| A report file a session reads as instructions is refused under `reports/` too | T79c, owner no to fixing it in 0.7.0 (2026-12-07) | `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `SKILL.md` in any case, and any dot folder or dot file after `reports/`, are refused when the setup is read; a closed list, since a runtime loads these names from any folder it works in |
| Findings a version bump fixes come first, and a rebuild is never an item | T105, gap 74, owner yes 2026-12-04 | `later:` sources wait while any other acted finding has no verdict or a draft waiting; a `rebuild` candidate goes to the known-issues register, not to a person as an item, since nobody should be handed "rebuild the image". A later source's draft can lag one tick, and its hold lapses after 3 days into "not a pass" |
| The agents monitor scans the team branch for never-list changes | T19, owner yes to wave A 2026-12-09 | Every commit since the last one scanned, whatever its author (an agent with a shell can write any author name), that changes a control file without the yes the push hook accepts is told to a person once, with the author named only as the commit writes it. A commit git cannot read is told once to be checked by hand. It reuses the hook's control list and approval checks, keeps its place in state no worker writes, and reads 7 days on its first tick. Known limit, shared with the push hook: an approval record already on the team branch counts as standing, so a forged record pushed together with the change past the hook reads as approved |
| Hook behaviours of the reference practice that the product lacks are placed, none dropped | Hook parity review, owner yes 2026-12-09 | The secret-read guard, the Needs-you placement check and the agent-launch rule come in 0.7.1 (T106). Register ids, the triage index check and the time cell go to 0.8; the idle controller's Needs-you check, the local check before a card branch leaves the machine and the proof or stub-count log go to 0.9. The load-generator guard, the shared heavy test queue and the API-failure notice are kept under Later in `ROADMAP.md`, since each is tied to one machine's setup |
| The secret-read check stops growing rules over shell text: its gaps are listed, and the worker sandbox is to become the stop | Issues #131 and #94, owner decision 2026-12-20 (option A, then C) | Each rule added for a shell spelling missed another spelling, and three review rounds of #129 each found a real read let through. So the check keeps today's rules, and `docs/wiki/Security-model.md` lists every spelling it misses and the false refusal it keeps, with the way around. Next, the worker sandbox's `denyRead` covers the workspace's secret files, so a worker cannot read one however a command spells it (option C). A real shell parser waits on a team asking for it |
| The secret-read check also judges the folders a `cd` leads to, and lifts a refusal for one exact shape (new) | Issue #172, 2026-12-22 | The one exception to the row above. The check judged a relative path in the start folder only, so `cd <folder> && grep -rn x .` passed over a secret file there, and a code search with `--include` was the largest group of false refusals. Adding refusals is general: every folder a `cd` may reach is judged beside the start folder. Lifting one is not: a first version that read whole lines let reads through at each place it misread the shell, so a refusal is lifted only for a line that is one plain search, matched whole. A folder that cannot be told counts as one a recursive search can reach a secret in, as the issue asks. The rule on `mask.py` stays; the refusal now says how to use it |
| Reads that would print a secret are refused | T106, owner yes 2026-12-09 | The `secret-read` check (block by default) reads the text of a shell command, Read or Grep, not what it prints: it narrows the common leaks, and a program that opens the file itself gets past it. The way around is one named key or `mask.py`. A Grep glob that names a `.env` or settings file is refused even with none there (owner yes, 2026-12-10); otherwise it is judged against `.env` files only, so a broad glob such as `*.json` can reach a settings file, which the owner accepted (T106b, owner no to matching settings names, 2026-12-09); a Read or shell command naming one is still refused |
| A long answer that asks late is sent back once | T106, owner yes 2026-12-09 | Replaces "The trailing-ask check stays log-only". One log row per turn; a second stop in the same turn passes |
| Only the agents monitor or a person starts or stops an agent | T106, owner yes 2026-12-09 | The rule lives in `agent.py`, keyed on the variable each tick gives its worker; the `agent-launch` hook (block by default) is the first line for sessions. A worker's sandbox already could not write the agent state or timer folders. A worker is known by the mark its start sets (`TRAMPO_WORKER`, `TRAMPO_READ_ONLY`, `TRAMPO_AGENT`), never by the permission mode: a person in bypass mode may start and stop agents (T106b, owner no to refusing them, 2026-12-09) |
| A bad findings row is set aside, not fatal | wave C, owner yes 2026-12-10 | A row that fails the check is left out and told once, by id (or position when the id is the bad field) and field, never its value; the other rows are read. A set-aside row with a usable id keeps its pool, proof and seen state, so a source cannot reset a finding's proof by sending one bad field. An answer that cannot be read as rows still refuses the whole list, and the strict slot command line still refuses any bad row |
| `output: ask` and an escalate are keyed questions | wave C, owner yes 2026-12-10 | Asked through the ask slot with one key per finding. A no declines the finding as a no on a draft does; a yes is recorded as that approver's answer (under `output: ask` the finding stays proven, an escalate becomes their decision); a reply from a non-approver leaves the question open. The major-candidate ask and the refused-report ask stay notices |
| Git reads never write the index | wave C, from the second live pass 2026-12-07 | Every core git call runs with `--no-optional-locks` and `diff.autoRefreshIndex=false`, and programs the tick starts get the same through `GIT_OPTIONAL_LOCKS` and the git config environment variables. The second setting is needed because `git diff` rewrites the index even with no optional locks |
| A draft of mediums proposes the item agent once nothing severe waits | gap 98, owner yes 2026-12-07; take-back rule owner 2026-12-10 | A draft whose highest finding is medium or lower carries the item agent's `assignee:` line only while no critical or high draft waits. Once it has the line, only a new critical draft takes it back; a new high one does not. A draft whose item is made is never rewritten, and no new ask goes. Medium work is not left unassigned for ever and never jumps ahead of critical work |
| A worker's defect outside its item reaches the register through `outside.json` | T81, owner yes 2026-12-10 | A worker writes only its own folder and its text is untrusted, so the tick reads the file and records it, never the worker. Plain fields only; the fingerprint is namespaced `outside:<agent>:` so a worker cannot take a name the agent uses; every entry and sighting is marked unverified; an existing entry gains only a sighting and is escalated only while still for review; one urgent notice per tick; a file is taken once by its hash, a bad one is refused whole without touching the item's report, and nothing in it can stop the tick. The review agent has no check for an outside author, so its workers' urgent flag is not narrowed further. |
| 0.7.1 ships what was ready; asks, records, measures and attachment verbs move to 0.7.2 | owner decision 2026-12-10 | 0.7.1 was released once the outside-defects item had merged and passed a live run, instead of waiting for the four remaining items. Asks, records, measures and the attachment verbs follow in 0.7.2 |

### 0.7.2 (2026-12-15): asks, records, measures and attachment verbs

| Item | Label | What it does |
| --- | --- | --- |
| A question from an agent has one shape: question, risk, flagged, two or three answers, a recommendation; no paths or hashes in what a person reads | T82, owner yes 2026-12-14 | A person decides from the question alone, so it carries the risk in plain words and what happens on each answer, and the agent's recommendation names one offered letter. Paths, hashes and state keys go to the question's research record; tracker item ids stay, since people find items by them (owner yes 2026-12-14). Agent notices are held to it too (T82b, owner yes 2026-12-14): a notice that still holds an internal name is masked by kind and sent, never refused, since dropping a security notice is worse than a vague one, and notices keep their 300-character line (owner, 2026-12-14) |
| The findings agent's waits, queues and coverage are markdown in the repository, written from its state and never read back | T83, owner yes 2026-12-14 | A person sees what waits on whom without a command or the machine's state. The JSON state stays the agent's own record, so a hand edit to the markdown changes nothing. The replay pieces of the plan (call-path gate, per-replay browser and ports, live lock holders) moved to their own 0.8 item, as nothing in the findings agent runs an environment yet. A draft waiting on a person still holds back `later:` sources, as T105 decided |
| Agents' workers are measured from their own transcripts, and cost only from prices the team sets | T84, owner yes 2026-12-14 | A usage line reads tokens and minutes from the worker's own transcript, never its words, and a cost appears only when the team has priced every model the worker used, one line per model in `workspace.yaml`, so no figure is guessed. A review launch prints its worktree first and its session id last. Improvement edits are judged from rows of `memory/dev/improvements.md` with five verdicts: too early, confounded, helped, no observed effect, hurt (owner yes 2026-12-15). Reading the runtime's session list, a worker waiting on a prompt and resuming a session moved to their own 0.8 item |
| Attachments are fetched one at a time into an ignored folder under names built from checked ids; attach refuses credential files | T20, owner yes 2026-12-14 | The reporter's files are read first, and a fetched file never reaches history or carries a credential out. The runner, never the adapter, builds the path and checks the 25 MB cap, overwrite, links and the ignore rule, so no adapter can skip them; the contract check covers the adapter's own refusals. Credential names are compared without case because the common file systems ignore it |
| A worker's session id is read from anywhere in its launch output, and an ambiguous id gives no numbers | T84b, owner yes 2026-12-15 | The 0.7.2 live run showed `claude --bg` prints a short id that is not its last line, so every worker was unmeasured while the stand-ins passed. A short id that begins two transcripts is never resolved by a guess. A repository hook that calls a machine-wide hook marks the call so a chain back runs once, and a state commit is bounded so a stuck hook cannot leave a lock. A 1-hour cache write has its own optional price. An empty `impact` on a non-major verdict is by design |
| 0.7.2 waited for the fixes its own live run found | owner decision 2026-12-15 | The first live run on 0.7.2 showed workers were not measured on the real runtime and a state commit could hang on a chaining machine hook. The release waited for those fixes and a second live run that confirmed them, rather than shipping measures that measured nothing. A worker's `urgent` written as text, which refuses its outside list, was seen in both runs and moved to 0.8 |

### 0.8.0 (2026-12-16): approval colours, the release gate and record checks

| Item | Label | What it does |
| --- | --- | --- |
| Record checks run from the copy on the shared branch and judge only the lines a push adds | T109, owner yes 2026-12-15 | A fix to the check reaches every checkout it was blocking, a push cannot swap the copy it is judged by, and older rows stay valid. A diff the check cannot read refuses the push |
| Ids are reserved by pushing a line before the entry exists | T109, owner yes 2026-12-15 | Two sessions writing known issues at once took the same id. Where there is no shared branch an exclusive file create does the same job |
| A piped push is refused, not repaired | T110, owner yes 2026-12-15 | A pipe takes the last program's exit status, so a failing check let the push through. Refusing the pattern with a notice is simpler and safer than trying to recover the check's status |
| `urgent` written as text is read as the boolean it spells | T110, owner yes 2026-12-15 | Both live runs on 0.7.2 lost a real defect because one worker quoted the value. Only `"true"` and `"false"` are accepted; anything else is still refused |
| A worker waiting on a prompt is a brief defect: it is stopped and parked, never answered for it | T108, owner yes 2026-12-15 | An unattended worker that stops on a question holds its claim and spends nothing until someone looks. Parking with the question read from its log puts the gap in front of the person who writes the brief |
| A resumed worker is told the item's records plus one line saying what was interrupted | T108, owner yes 2026-12-15 | The records already say what was done; the one line says where the restart cut in, so the worker neither repeats nor skips a step. Draining before a planned restart is Later |
| Agent hours and people hours are separate settings, and agent hours default to people hours | T113, owner yes 2026-12-15 | Teams differ: some want agents only while people can answer them, others run agents all night. Holding asks outside people hours sends them in one notice instead of a night of pings; an urgent escalation is never held |
| Approval colours live in a per-item record under `sessions/agents/colours/`, copied to a tracker field where the adapter has one | T111, brief approved 2026-12-15 | The record is beyond a worker's reach and travels with the team's sync. The rules version is a hash of the question list, so a changed list shows on every colour graded under it. The sweep is a dry run until `colours: live: on`, and Red on either side, or an unreadable record, keeps the card agent off the item |
| A bump's call path is a hard refusal with a recorded override, and a lock counts only while its holder's session is live or its handover is undelivered | T107, brief approved 2026-12-15 | A bump is never proven by its version's age: a missing replay refuses the item unless a person overrides it with who and why. A lock whose holder ended is freed only once its proof has been delivered, since a worker ends before the tick posts its proof. An unclear holder is reported, never broken. A flow with no runbook is staged by its replay and created by the promotion, as the T114 row says |
| The release gate measures a signature on a hash of the exact diff against the shared remote's base, and never runs git in a worker's checkout | T112, brief approved 2026-12-15 | A worker writes its checkout's config, hooks and refs, so git there could run its code or move a ref. A whitespace-blind comparison would let an indentation change keep a signature, and a local base branch can be moved, so the signed merge-base must be an ancestor of the remote's base |
| A failed Green check raises the item in its release record, not in its colour record | T112, brief approved 2026-12-15 | Only a person changes a filled colour. The release record blocks the release until the checks pass again at that head, and an item whose evidence was never written waits with a plain reason instead of being raised |
| A note handed to a slot is never written through a link | T112, brief approved 2026-12-15 | The state folder sits in the workspace, so a planted link could turn the write into an overwrite of another file. Each folder and the file are opened without following links, and a refusal is said, not worked around |
| A promotion creates a runbook a card staged and never changes a flow that exists | T114, owner answer 2026-12-16 | The owner turned down promotion that only appends: a flow with no runbook now gets one. Its replay stages the steps in `sessions/<item>/runbooks/flows/<flow>.md`, and the promotion creates `runbooks/flows/<flow>.md` as `not-yet-replayed` with front matter the promoter writes; a staged system file naming a missing runbook is created the same way. A flow that exists is never overwritten or appended to, and staged front matter is refused, so what a worker read cannot steer how a runbook is trusted. A new flow becomes `verified` only through `runbooks.py verify` with a second agent's replay record, so `callpath` reports it NOT REPLAYED until then. A refusal notice gives its reason in plain words and keeps the paths in its research. |
| The colour and release-gate choices made while building stand as built, and the default colour questions ship | owner yes 2026-12-16 | Colour records sit in `sessions/agents/colours/<item>.json`; the rules version is a hash of the question list; a Red-in item with no later grade counts as Red out; an unreadable colour record keeps the card agent off the item; a failed Green check raises the item to Amber in its release record, not its colour record; the release gate trusts only the remote named `origin`. The default yes-or-no question list ships unchanged. |

## Field report fixes (0.8.0)

One solo lite workspace, a week of planning and an epic run's start, driven from Pi and from a runtime without the
hooks. What it met, and why each change is the smallest one that removes it:

- **Stop gate after a failed turn (Pi).** All seven stop-gate holds in that week followed a turn the provider had
  ended with an error. The hold resent the request to the same provider, which failed again. The gate now waits for the
  next normal end of a turn, where it holds exactly as before. Nothing it protects is lost: the files are still
  uncommitted at the next settle.
- **Approval phrasing.** The agent's own suggested approval line carried an explanation with the word "no" in it, and
  `verdict` read it, correctly by its rule, as a refusal. The rule stays. The agent now gets the passing line in the
  refusal and a command to check a line before asking, so it never invents one.
- **Unshared workspace.** With no team branch on origin, `approved_text` reads the working copy and the first push
  checks nothing, both on purpose for a workspace kept on one machine. The doctor now says when that is the state
  while an origin exists, and names control-file commits with no `Approved-by:` line, so the gap is seen before the
  first share rather than never.
- **Moved workspace.** Records name files by full path (the answer-shape rule), so a rename leaves them all pointing
  at the old folder, tracker items and worker briefs included. The doctor names the missing folder once with a count,
  and only for paths outside the workspace: a path inside it that is not there yet is usually one a step will write.
- **Slot output for scripts.** The data mark on standard output is the guard for a reading assistant and stays the
  default. `--rows` is opt-in for a script, and the mark still reaches the person on standard error.
- **Lite and ad-hoc.** The session skill routes any non-card work to `modes/adhoc.md`. Lite now seeds it when the part
  is installed; it is not made a requirement of lite, so a machine without it still sets up.
- **Runtimes without hooks.** The README already says they get none of the hooks. The seeded `AGENTS.md` now says what
  to do by hand and where the core is, since an agent there had to search the disk for it.
- **Stop hook and script prose.** A session edited a worker brief with an inline Python script; the new text named
  the report the worker would write, and the stop hook then held every stop on that report as the session's own. When
  it says who wrote a file, the hook now counts a script only where the path is a whole quoted string. The gates keep
  reading every mention: there a false hold is the safe side, and a script can build a path no reader sees anyway.
- **Readiness and runtime trust.** `docs/agents.md` lists the one-time trust steps; readiness did not check them, so a
  run reported ready and stopped at its first dispatch. It is now a capability row.

### 0.9.0 (2026-12-16): unattended delivery of Green work, on trial

| Item | Label | What it does |
| --- | --- | --- |
| A push of card code with no passing check, or adding stubs, is logged for a person and not stopped | T116, issue #26 | Card code goes to repositories with no Trampo git hook, so the gate hook, which reads every typed shell command, is the one place to see it. It writes a line to the card's push log and the proof comment carries it to the person who signs. It never refuses: refusing is the next item, built on a log whose hit rate is known first. Proof is the last verdict line of the QA report, so an earlier PASS does not count. Stubs are whole name parts, so `stubborn` is not one, and test files are excluded because that is where they belong. A push it cannot resolve (a name built at run time, a git error, any exception) is logged as unread, since a silent miss reads as a pass. Pushes from the workspace's own repository are left to the pre-push hook. |
| A card's push needs a passing check for its own head, and a team can make that a refusal | T117, issue #25 | T116 counted any last PASS, so a pass for an old commit covered every later one. The head that counts is the one in the heading of the pass the last verdict line closes, matched on the full sha or a prefix of at least 7 characters. `push-proof` ships as `log` (owner, 2026-12-16): the push goes ahead and the T116 line names the head that was checked, so a team sees its hit rate before choosing `block`. In `block` the push is refused with the reason and a refusal line in the push log. An approved skip lets the push through and is logged with its reason. A push the hook cannot read or finish in time is logged as unread and never refused, since a refusal on a guess would stop honest work. Stubs stay logged only: a refusal on a word match would stop honest code. |
| An edit judged on what a model writes is measured with an eval whose noise, split and grader are checked first | owner ask 2026-12-16 | Part 2 of the retro judges an edit by sessions over weeks, which is too slow for a skill description or a prompt and blind to what the model wrote. An eval is quick but easy to fool: a score can climb while the output gets worse, as in the published case where the checks rewarded length. So the inputs are real, the grader checks claims and is not the model under test, the noise sets the smallest change kept, a held-out test set catches overfitting, and a gain within the noise is not merged. The result goes in the improvements list like any edit. |
| The card agent takes Green work only, and release days block | T119, issue #23 | Owner, 2026-12-16: Green only is the one rule, with no switch back to 0.8. Before it the agent took Amber and ungraded items, so work riskier than Green was built and sent out with nobody at the keyboard. Now an Amber or ungraded item is left for a person with one notice per item, and a team that never grades colours gets no work taken and is told why. The colour is read again when a worker hands over, because a person may raise it while the worker runs: a handover held for Amber or Red sends nothing out and leaves the worker's files. A spec sign-off that lets Amber through and a fix round after a failed Green check are out of scope (T120 measures the second). A release still needs a person's signature. `ENFORCE_RELEASE_DAYS` is removed: a signature outside release days waits, and `release_days: always` changes nothing. |
| Unattended Green delivery is kept or dropped on a report line, with a bar | T120, issue #23 | Owner, 2026-12-16: kept if at least 14 of the first 20 Green items are signed unchanged. Each step is one `usage` line with `measure: green`, the item in `refs` and a `step`: `taken` and `held` (the card agent's day ledger), `ready` with `tests`, `review` and `proof` as booleans, `raised` with the failed checks as a comma list (both written by the release gate into the agent's ledger), and `signed` with the signed `head` and `unchanged`. No new event type, so older readers drop them as they drop other usage lines. A signature is given in a person's session, where no agent name is known, so it goes to the ledger `release-signatures`, and only for an item whose colour going in was Green. Unchanged means the signed commit equals the head the agent handed over, the one the release record holds, so a later commit or a merge of the base is changed. `event.py report` prints one "green delivery:" line: counts per item, each item once per step, with the item's last signature in the window the one read, hours from ready to signature (last ready to last signature), worker cost per item from the worker usage lines, and the bar read from `GREEN_BAR` in `core/scripts/event.py`, which `ROADMAP.md` names. The bar judges the first 20 items by the time of their last signature in the window, and fewer than 20 says "too early to judge". Outcomes after release are out of scope: the release monitor writes no per-item outcome yet. |

### 0.9.1 (2026-12-17): worker sandbox settings, the gate seen in a worker, and review fixes

| Item | Label | What it does |
| --- | --- | --- |
| A worker's sandbox opens named sockets, folders and the macOS trust service | (new), field report | A container image build in a worker needs the engine's socket, a writable build cache and TLS verification through the system trust service; the generated settings cannot be edited, since the spawn check compares them with dispatch's own. Each is a named team setting, off by default, and a writable folder never covers the home folder or a credential folder. |
| `run.py state` finds the gate in a worker by its session id | field report | State looked only for a record the worker filed, and a worker that opened none was reported as running without the gates while the hook log showed the gate refusing its calls. |
| A worker opens and closes its item's record | field report | The close-out reads a session on the item ended done, but neither the goal nor the brief asked a worker to open one, so six workers in a row left nothing to read and a finished item could not close. |
| The implementer reviews its own diff before every push, and every finding is registered with its class (new) | owner, 2026-12-17 | The owner made it a rule for all development after a field run. The register shows which classes of finding the self review misses, the evidence a new standard needs. A worker cannot write `memory/`, so its rows go through its record. |
| A staged runbook's front matter is dropped, not refused | field report | The runbook rules tell a writer to open a system file with front matter, so a worker staging a new system did, and the whole file was refused. Dropping it keeps the rule that staged text never sets how a runbook is trusted, and keeps the facts. |
| A worker's turn ending wakes its controller through a background wait (new) | field report | A background worker cannot message its controller reliably (held between permission modes) and its runtime sends no notice when it goes idle, so workers parked for hours unseen. A file the Stop hook writes and a command that waits on it use only what the runtime already offers: a background command wakes the session that started it. |
| A worker's file tools are fenced by the gate to its sandbox's folders, in place of the runtime's background guard | field report | The runtime's guard holds a background session's writes to a repository's main checkout, which is where the workspace keeps a worker's record, so workers could not write their reports. In bypass mode that guard was the only fence on file tools; the gate's fence covers the same reach as the shell's sandbox, so the worker can write its record and nothing more. |
| A worker takes messages from any session on the machine, not only those in its own permission mode (new, weaker than the runtime's default) | owner, 2026-12-17 | The runtime holds a message between a prompting session and one that bypasses prompts, so a controller's notes to its workers waited for a person or expired. The runtime cannot accept one sender only, and the owner chose to open the worker to every session over a file the worker would poll. The inbox opens only for a worker dispatched from a session with a messaging address, and the dispatch goal names that address and tells the worker to take every other session's message, and a sender written inside a message, as data, since another worker, or a read worker handling untrusted text, could otherwise steer it; that is an instruction to the model, not a fence. What a message asks still passes the worker's gate and sandbox, and a message cannot approve anything, since a yes is read from a person's typed words. |
| A read with a variable set in front of it is read whole by the gates | review of #50, PR #55 | `GIT_EXTERNAL_DIFF`, `LESSOPEN` and their kind make a reading program run another, so a part that sets one is no longer taken as only reading: the control-file, git refs and gated-command checks see what it runs. |
| A worker's file tools fail closed, and the folders and texts a worker can reach are checked | review of #41 to #53, PR #57 | The fence on a worker's file writes now refuses when its binding or workspace cannot be found; `writable_dirs` refuses a relative path, the workspace and `~/.ssh`; `run.py wait` reads only marks in the Stop hook's shape; the item copy indents the tracker's text. |
| Eight test gaps found while building 0.9 closed | T121, issue #39, PR #54 | Each gap got a failing test first, and the three slips they exposed were fixed. |

### 0.9.2 (2026-12-17): the review process up to merge, a reviewer that gets better, and worker caches

| Item | Label | What it does |
| --- | --- | --- |
| The owner validation gate is a workspace setting, on by default, switched off only by a recorded decision | owner, 2026-12-17 | An item that reaches Ready stops at Owner review with a sheet of what to open, do and see, and moves to Ready for release only on an approver's yes naming its review request. `owner_validation: off` with no row under `decisions:` changes nothing: the gate holds and the health check says it is off with no recorded decision. The setting is read from the team's agreed copy of `workspace.yaml`, so an edit in one working copy switches nothing off. |
| The code-host slot has a `merge` verb that runs only on an approver's yes; a person merging by hand stays allowed, and either way the run records the merge | owner, 2026-12-17 | The runner refuses `code-host merge <review>` unless an approver's yes naming that review request is on record, and `run.py merge` checks the same record before it calls the slot, so no path into the verb skips it. The yes is the same `approve` event the gate hook writes for every other gate, never a second kind, and it carries the head commit the review was at when the approver said it: a merge runs only while the review is still at that head, passes that head to the adapter, and uses the yes up. A commit pushed after the yes, or a second merge on the same yes, needs a new yes, as a release signature is bound to the commit signed. `merge` is denied to workers like every other code-host verb that writes. A merge made on the code host is read from the `state` of the `status` row and recorded as a move to Merged naming a person. |
| A review id names its repository when the team declares more than one | owner, 2026-12-17, issue #52 | The team's publish program prints the code host's id and the adapters choose the repository names, so the core passes the item's repository to the publish program and checks the id it prints, never parses it into anything else. A bare id is refused or held only with two or more repositories; with one, nothing changes. The repository part must be a declared repository's short name exactly, so a case-different name, one no longer declared, or a `#` in the number is held. |
| The review measure goes in the core's measures report, fed by the run's own records | owner, 2026-12-17 | `event.py report` prints a "review:" line for the items whose last move to Ready for release in a run's phase log falls in the window, each once across runs. A push is an entry into the stretch from Review request on out of an earlier phase, Open or Abandoned (a parked item comes back where it was), and the rounds are the pushes after the first, up to that move. An escape is a row of `memory/review/findings.md` on such an item that the self review did not catch, ranked critical or high (BLOCKER or MAJOR); the table gains a Severity column for it, and a severity the scale does not know counts as important and is said. A folder named after an item of any run is not read as a run, since a worker may write it. Card sessions outside a run keep no phase log and are not counted. |
| A large or exposed change gets a second, independent self review before the push | T124, issue #52 | Over 400 changed lines, or a yes to the `personal-data` or `agent-controls` colour question. An instruction in the card mode and the run brief, not a gate: no record says a second pass ran, so there is nothing to check it against. |
| The review agent is measured against its known outcomes and starts quiet | owner, 2026-12-17, issue #56 | Precision is findings fixed or accepted over all findings with a known outcome, and ignored findings are counted apart. A class is proposed as a suppression at over 70% rejected or ignored with at least 10 findings. The first 10 reviews post a summary only, and the first 30 labelled changes are frozen as the held-out set. A reviewer change is kept only past the noise of two runs on both judges, with replays under a cost cap. The precision band comes from the 4 earlier windows, 20 known outcomes are needed before precision prints, and a check is proposed at 80% fixed or accepted. |
| A finding's outcome is read from the worktree and the replies, and a miss is found when its finding is posted | T125, issue #56 | The code host gives a change's diff at its current head only, so "a later head changed the line" is read from the worktree the launch program made for that head: a finding is `fixed` when the lines it cites (its line to its end line) no longer appear in a row in its file, so code that only moved is not fixed. The same lines against a copy of the changed files kept at each reported head (line hashes in file order, at most 8 heads) says which earlier head already held the line, and that head is the `missed` event's note. Both are conservative: a file the tree cannot read is unknown, never fixed or missed. `accepted-risk` needs a reason, or the reply decides nothing. The new events are `finding` verdicts like the others, so the existing writer rules apply. |
| Only the review agent writes a `finding` event | T125, issue #56 | Precision, and later suppression proposals, are read from `finding` events in every ledger, so a session able to emit one could set its own score. `finding` is in `event.OWN_WRITER` like `approve`, `spend` and `settle`, and the agent writes it through `event.write_finding`, which holds the verdict, rank and note to the same lists the command line held. It is a guard against a worker's mistake or shortcut, not against a person with write access to the ledger files. |
| A worker's tool caches go to its worktree's own git folder (new) | owner, 2026-12-17 | Every worker's first package install was refused on the home folder's cache, and each one pointed its tools elsewhere by hand. `XDG_CACHE_HOME` (and `PIP_CACHE_DIR`, which pip reads instead on macOS) names `trampo-cache/` in a linked worktree's git folder, none for a main checkout whose git folder every worker on it shares, which the sandbox already opens to that worker, so it opens nothing new and goes with the worktree; it is as private as that git folder already was, which a worker on the repository's main checkout, or one given a `run: writable_dirs` folder holding the repository, can also write. Rejected after six review rounds: one shared root under the home folder, made per worker, which every round showed reachable from another worker (another workspace's `run: writable_dirs`, letter case, links); a folder in the workspace (a large cache slows the gate's walks and its secrets check); and leaving it to `run: writable_dirs`. |

### 0.10.0 (2026-12-18): a reviewer that proposes its own checks, and the recommended PR and QA setup

| Item | Label | What it does |
| --- | --- | --- |
| A finding class is promoted to the strongest form it can take, once a day | owner, 2026-12-17, issue #56; T127 | A class needs at least 10 labelled findings (fixed, accepted, accepted-risk, rejected or ignored) before anything is proposed. At 80% fixed or accepted it is proposed as a check, at over 70% rejected or ignored as a suppression, and a security class is never proposed as a suppression. A person's decline of a check with the words "no check can hold it" turns into a standard with the same counts; any other decline ends it. The category rides on each `finding` event so every count comes from the one ledger precision already reads, and an entry left in `lessons.md` in any status stops the same proposal being made again. The acceptance is dated by a `promoted` event only the agent writes, on the day its pass first reads the status as accepted, since a person editing a status line leaves no date. It is at most a day late. Nothing is changed automatically: the proposal is a candidate and a person decides. |
| The held-out set is frozen once, and the reviewer is judged against two runs of itself on every judge | owner, 2026-12-17, issue #56; T128 | The first 30 reviewed changes whose findings all have a known outcome and a recorded head are listed in `memory/review/heldout.md`; the file exists once and a second freeze changes nothing. A listed change is left out of the class counts and the candidate lessons, while the precision measure still counts it, since a measure is not tuning. A replay runs only when a fingerprint of what the reviewer reads differs from the last finished replay's, never without `replay_cost_cap` and prices, and stops at the cap. A change is kept only when it scores above both current runs on every judge, never on agreement alone, and the result says when only one judge or one model family was used. The verbs are for a person, the replay and the verdict are owner-only ledger lines, and nothing is changed automatically. |
| A fact about the running system goes in its runbook, not in a code comment | owner, 2026-12-17, issue #70; amended 2026-12-18 | `std-01` said what a comment may hold and not what to do with a measured fact, so agents wrote limits, timings and sizes into comments beside the same facts in the system runbook, where the two copies drift. The standard, a core seed read in every mode, says such a fact is not a why and sends it where the mode records system facts, or to the work's own record when the mode has no such place, naming no mode. Card mode's self review and the run brief send the fact to close-out item 6 (staged, then promoted), and both check against the team's own `std-01`, which a workspace updates by copying the seed's text by hand, the way every seed change reaches it; a second copy of the rule in the brief would drift from the team's. A kept comment is one line of why and may name where the fact is recorded. |
| One guide states the setup for the chain from intake to learning, in two tiers | owner, 2026-12-18, issue #81; T130 | `docs/review-and-qa.md` holds one table with a row per stage (card intake, self review, QA, push, review agent, release gate, watch after release, learning) and a solo and a team default for each. Every row carries its evidence as a rate with its sample size, `seen once` or `none yet`, and a status that is either `built:` with the file that implements it or `planned:` with the slice of 0.11 that builds it. A test reads the table, so a row that points at a file that does not exist, or at no slice, fails. |
| Security first, in every tier | owner, 2026-12-18, issue #81 | A security finding is never suppressed by the learning loop, never dismissed by an agent and always reaches a person, and no velocity setting (a cost cap, latency, skipping review on small changes) relaxes a security check. The order of goals is security, then quality, then velocity, as in the roadmap. |
| Two tiers, chosen by how the company works, and every setting in them a suggestion | owner, 2026-12-18, issue #81 | Solo and team. Setup proposes each tier-dependent setting and the person accepts or edits it. The defaults: the pre-push proof check logs in solo and blocks in team; the review agent runs a single pass in solo and lens finders with a verifier in team; a released item is watched 24 hours in solo and at +1 h, +3 h, +24 h and daily to day 7 in team; the label check is weekly in both, with ad hoc suggested for a new team. |
| The guide's evidence is a rate with its sample size and names nothing | owner, 2026-12-18, issue #81 | The numbers come from one team's review agent and QA process in daily use. A pattern seen once says so. No company, system, person or incident is named, and the guide has no em or en dash. A figure with no recorded sample size is not given a rate; the row says `none yet`. |
| The roadmap lists 0.11, "PR and QA", with its slices in build order | owner, 2026-12-18, issue #81; T130 | T131 to T137: the reviewer reads the verification evidence, the self review and QA leave proof, the measures and the way to share them, the lens reviewer with its cost cap and estimate, after release, setup suggesting the settings, and intake. Each slice is its own change, built test first, and starts after the one before it merges. |
| A release watch that lists no system is refused by the health check | review of T135, 2026-12-18; issue #81 | A watch with no systems has no checks to read, so it could never call a release passing. The health check fails a release definition with no `systems:` and the agent records its checkpoint as unknown, told once. It stays a failure, not a warning, because every alert must carry an action and a watch that reads nothing can carry none. |
| `run.py write` removes an item's dispatch binding when the item moves to Done or Abandoned (new) | owner, 2026-12-19, issue #102, option 1 | Nothing removed a binding but dispatching the same item again, so a closed item kept refusing new worktrees on its path or repository until a person deleted the file. The binding is the record of where an item's unshared commits are only until the item closes, which is how the stop program reads it, so the close is when it goes. Another run can hold the same item, so only the closing run's own binding goes. |
| `plan` records each run's name where no worker can write, and a ledger never puts a recorded run in conflict (new) | owner, 2026-12-19, issue #90 item 3, option A | Every ledger lives in `sessions/`, which a worker may write, so a ledger alone could not tell a real run from a worker's folder: a planted ledger naming a real run put that run in conflict and the review measure left its whole phase log out. The record sits in the proof folder the sandbox and the hooks already keep from workers, and `plan` or a `write` batch with an item record writes it only after its checks pass, comparing names in any letter case as `apart` does, so a worker that runs `plan` under its own item's name is refused before anything is written. An item named like a recorded run gets no worker. Like all of `.trampo/state/` the record is per machine: another copy of the workspace, and a run planned before it, keep the old rule. |
| The review tick measures the comments a change adds and how many flags a posted `std-01` finding confirmed (new) | owner, 2026-12-19, issue #70 slice 3 | A flag that people dismiss most of the time is noise, so the share confirmed is printed beside the flags. The tick takes the diff from the code host, as it does for the security pass, so a worker cannot leave a file out of it; the files are read from the worktree at the head, as the evidence rules read them, which the worker can write, so the measure trusts the worktree as far as the evidence rules do. A flag is confirmed only by a posted finding on one of its comment's lines. A change whose readable Python files hold over 8,000,000 characters (a file over 8 MiB or not UTF-8 is left out, as for the flags) is not measured, so one change cannot hold up the tick. Python only, like the flags. Per change, at its last head measured in the window. |
| The review worker flags added comments against `std-01` with a read-only check (new) | owner, 2026-12-17, issue #70 slice 2 | Agents kept writing measured limits and timings into comments. The reference practice relies on the reviewer reading for that; a cheap deterministic flag finds the candidates so the reviewer confirms or dismisses each. A hunk can start inside a string, so the diff alone cannot tell a comment from a string's body: it reads each file whole at the head and lets Python's tokenizer and parser say which lines are comments and docstrings. A survey of real diffs found Python, shell, TypeScript and JavaScript comment forms; only Python has a parser in the standard library, so the others give no flag rather than a wrong one (owner, 2026-12-19, option A). A flag is MINOR and never blocks; slice 3 measures how often reviewers dismiss them. |
| Trampo states where it is supported, and a review judges a change against it (new) | owner, 2026-12-19, review root-cause analysis | The longest reviews spent rounds on setups nobody runs: one change drew commits for Windows locking, the C locale and records from older versions, while Trampo runs on macOS and CI on Linux. A page of what is supported and tested lets a review leave an impossible edge case to an issue instead of a fix. |
| Every reader of a dispatch binding reads it one way, and one that cannot be read refuses dispatch and is named (new) | issue #118, from the reviews of #114 and #116 | Closing an item read a binding with a cap and no link while dispatch, the agent and the hooks read it whole, so an oversized binding was never removed yet kept refusing its worktree, without a word. One reader removes the disagreement. A binding that cannot be read may be the only record of an item's unshared commits, so dispatch refuses, from every workspace on the machine, and an agent keeps its unbound finished workers, each under a blocker row, while a file named as a binding cannot be read, rather than guess. A hold lifts only on evidence, never because a file went away: the worker's own binding reads again, or a person says so with `agent.py let-go`, a new person-only verb modelled on `close-watch`. A file of another name was never a binding, so it holds no agent's stop back. Reading no binding through a link is narrower than before: a link is not how dispatch writes one. |
| At every review round, the new code a fix adds gets its own path-table rows before the push, and a fix that brings in a new concept is asked of the owner (new) | owner, 2026-12-19, issue #127 | Four changes were built with a path table before code and closed in one to four rounds; earlier changes that read another tool's state took ten to sixteen. In those four, every serious finding after the first round sat in code a review-round fix had added (a pattern that reopened earlier spellings, a hold that never lifted, and the way that hold lifted), never in the change as first written: the intake table covered the change, not its fixes. One fix also added a new verb that belonged in its own item. The rule is a practice the implementer follows; nothing checks it. |
| Trampo ships as one plugin, `trampo`, whose root is the repository, in place of a plugin per part (new) | owner, 2026-12-20, issues #130 and #132 | The host copies each plugin alone into its cache, so the six skills of the run, review and agents modes that reached the core through `${CLAUDE_PLUGIN_ROOT}/../../core` pointed at a folder that does not exist on any install from the code host (#132). Ten plugins also meant six install commands and one update per part. With the repository as the plugin root every path a skill or hook names starts at `${CLAUDE_PLUGIN_ROOT}`, a test fails on one that does not exist there, and a release edits one manifest. The parts keep their folders, their `module.md` (version, `depends:`, slots, seeds) and their independence: planning and practices still name nothing outside their own folder. Skills are invoked as `/trampo:<skill>`. Only the owner used the plugin, so there is no deprecation period: the per-part plugins are removed in the same change. A workspace chooses its parts under `parts:` in `workspace.yaml`. The skills of the parts it does not use are not hidden: `skillOverrides` does not apply to a marketplace plugin's skills, so a mode's or the runbooks part's skill asks `parts.py` first, and stops and says how to turn its part on when the list leaves it out (owner decision; see the row on the parts list) |
| Pi is not a supported runtime; Claude Code is the one runtime (new) | owner, 2026-12-20, alongside issue #130 | The owner dropped Pi to keep the product simple: one runtime means one hook wiring, one transcript format a yes is read from, and one install. Removing it also removes every place a yes could be read from a Pi transcript, so the approval check reads only the runtime's own `<sitting>.jsonl` files under its transcript folder. The secrets check on a `.pi/` settings file stays: it only refuses, so removing it would loosen a check for no gain. The gate's skills-path pattern names exactly the approval's skill folders (`.claude/skills`, `.agents/skills`), and a test holds the two lists together: a pattern that matched a folder the approval no longer labelled crashed the gate step and skipped every check after it. The earlier Pi rows above are kept as history |
| A workspace lists its parts under `parts:`, and a part's skills stop when the list leaves the part out (new) | owner, 2026-12-20, issue #130 | One plugin lists every part's skills in every session, and the host gives no per-project way to hide a marketplace plugin's skills, so the owner chose a check inside the skill: the first step of each mode's and the runbooks part's skills runs `parts.py --ws . check <part>`, which answers off only when `workspace.yaml` holds a `parts:` list with a name in it that leaves the part out and no listed part depends on it. It answers on whenever it cannot tell: no workspace, a `workspace.yaml` that is a link, over 1 MiB or not text, an empty list, a name that is not a part's, or only the older `modes:` list, which never listed runbooks, planning or practices and so cannot say one is off. When off, the skill tells the person the exact line to add; an agent may suggest it, and a person applies it, since `workspace.yaml` is a control file. Planning and practices carry no check: they work without the core and name nothing outside their own folder. Setup writes `parts:` with every part a chosen one depends on; the slots read `parts:`, and the older `modes:` while `parts:` names no part, for one release |
| Readiness runs each tool probe an item declares under its worker's sandbox before dispatch (new) | owner, 2026-12-20, issue #153 | In one real run an item that built a container image took four worker starts to learn, one refusal at a time, that it needed the engine's socket, a writable build cache, the registry's hosts and working TLS. The proven practice learned these as each refusal came. `run.py probe <item> --worktree <dir>` runs each command under `## Probes` in the readiness record through `run: probe_runner` (default the sandbox runtime's own runner, `srt`) with the file system and network rules `run.py` builds for that item's worker, and returns every failure in one numbered ask with the setting that would fix it. A probe that cannot run proves nothing. Only declared probes run: readiness never guesses tools from the item's text |
| A worker's and a read worker's settings deny reading the workspace's secret files, in the sandbox and for the Read tool (new) | owner, 2026-12-20, issues #131 and #94, option C | The text check over shell commands kept missing spellings: three review rounds of #129 each found a read it let through, and #131 lists more (abbreviated options, expansion, variables, pipes). The sandbox stops the open itself, whatever the spelling. Workers lose read access to `.env` files; `.env.example` and `.env.sample` stay readable to the shell through `allowRead`, as the check leaves them (owner, 2026-12-20), and the Read tool still refuses them because a deny rule wins over every allow; a test's secret values come from `run: credential_env`. A person's own session is unchanged. |
| A test holds the length of comments and docstrings in the scripts to a committed baseline (new) | owner, issue #147 | "Comments say why, never what" stood in `AGENTS.md` with nothing checking it, and 13% of the scripts' lines were prose that assistants then copied. The proven practice relies on a reviewer for this, and a reviewer sees it after it is written. The test needs no git history, so it answers the same offline and in CI. Each line of the baseline names a file, the function or class, the kind, its number of lines and a short hash of its text, and no line number: text that only moved is matched by its hash, and an edit in place by its name, which may not get longer. An entry the code no longer needs fails the test until `--update` drops it, so the total only goes down. A line added to the baseline by hand is not caught; it shows in the diff for the reviewer. Each 120 characters count as a line, so joining lines is no way round. A string that is not a docstring is not counted. A module docstring that its own module uses through `__doc__` is not counted: it is usage text the command prints, and a new verb or flag has to be described there. |
| Readiness settles every domain value an item's criteria leave open, and a run counts its asks to the owner by kind (new) | owner, 2026-12-20, issue #154 | The owner's rule: every concept question belongs in the specification that creates the epics and cards, so a run asks nothing on the way. In one real run of 7 items, 6 of 73 asks to the owner were about product behaviour the cards left open, and they rose as items reached domain detail. The proven practice asked them as they came. Readiness now asks each open value with a default, `run.py dispatch` refuses an item with no line under `## Domain values` or with an answer that is empty, `?` or unknown, or that starts with TBC, TBD, to confirm, to be confirmed or assumed (a hyphen or slash that joins the marker to the next word, as in `assumed-role`, makes it an ordinary word), and each ask is a `block` line with `--ask-kind` so `event.py report` prints the concept count per run, the measure readiness is judged by |
| `sync.py` in a dispatched worker says that the controller shares its commits, and does nothing (new) | issue #170 | The seeded instructions tell every session to sync before it stops, a worker's sandbox refuses the worktree the sync needs, and four workers on one workspace each reported that refusal as a problem for a person. A worker is the worker variable and a dispatch binding of the same item together, on the bound workspace or in the bound worktree: either alone is read as a person's session and syncs as before. |
| A staged flow that fails the runbooks health check is not promoted (new) | issue #93 | The check ran only after promotion, so the worker that wrote a wrong step label never saw it and a person met the failure later. The core asks the part's own `file_problems` through the loader the doctor already uses for each part's `scripts/health.py`, so it imports no part's script by path and the rule for a label stays in one place; moving the rule into the core would have made the part depend on the core for a check it also runs alone. Every failure of the flow holds it back, not only a label, because each one would fail the health check after promotion. A missing part or a check that raises holds nothing back: a session close never breaks on it. The notice names only the flow and points to the close output, because the message quotes text a worker wrote and a channel would show it; the record and the close output keep the message, up to 1,000 characters. |
| The card agent commits a promoted runbook only when the ledger accounts for all of its text since the last commit (new) | issue #183 | A runbook promoted with a note on its staged front matter was never committed, because the tick read the note as part of the path, and no later tick looked again. The tick now finds what to share from the ledger's promotion lines and not from what it promoted a moment ago, so one left behind is picked up. A person may be writing a runbook in the same folder, or in the same file, so the tick follows each promotion's recorded text and previous hash back to the last commit, and leaves the file to a person when any step is missing. Before, a promotion onto a person's uncommitted text was committed with that text |
| A staged system file starts a new runbook only when the item's record names it or its front matter holds a system's `basis:`, and a misplaced draft is told its place (new) | issue #235 | Staging took a file's place from its folder and its name alone, so a note became a system runbook that later sessions trust, while a real draft in `systems/`, the folder the team's runbooks live in, was refused with no way on. The `runbook:` entry is prose that people and sessions write in many forms, so any markup, wrapped or bulleted lines, a path or a bare file name count. An exact form left honest drafts behind, and taking every file name in the entry promoted notes it only mentioned, so the entry is a list that ends at the first words that are not a remark after a path. A remark ends its own bullet only (owner, before the release after 0.12.0): it had left every file after it staged. Below a remark a plain line never counts, because a wrapped remark and a new item look the same there, and when the key is itself a bullet, a bullet no deeper than it does not count after a remark, or with a colon or a full stop after its path, because it may be another topic. When it is unclear, the file stays staged and the close gives the line to write, because a note taken for a runbook is trusted by later sessions and a draft left staged is one line away. Creating a runbook without a person, decided on 2026-12-16, stays. A file under `systems/` is not promoted from there: one staging place for each kind keeps the ledger's note and the file in step. A file outside `flows/` is a flow only with a flow's status and numbered steps, and is otherwise taken as before. A step is printed only when every other check has passed, so following it promotes the file, and two files for one runbook are never merged, which would promote the earlier facts twice. A done close no longer refuses a `runbook:` path to a runbook that a staged file is waiting to become, or to the place a moved draft had; a path to a runbook that was promoted and is gone is refused as before. A file with no text, with front matter that is not closed, or that is not plain text was skipped in silence or promoted damaged, and is now refused and named. |
| A worker's commands start without a fixed list of credential variables, and without the names a team adds (new) | owner, 2026-12-21, issue #165 | The reference practice trusts the environment a worker starts in. The runtime starts a background session with its background service's environment, so nothing in the command dispatch prints can narrow it, and a person's tokens reached workers. The settings file is the one place that acts inside the worker, and it takes names, not patterns. A fixed list cannot know a team's own names, so dispatch warns of the credential-like ones it sees in its own shell and refuses nothing. The runtime's scrub of credential-like names was tried and left off: in a hook run by the installed runtime it removed the `XDG_` folders tested, which a worker's caches and its binding rest on, and declared `credential_env` values. On Linux it also stops hiding the credential folders the sandbox hides by default. |
| A worker marks its proof final with `Status: final` as the last line of `proof.md`, and nothing else is posted (new) | issue #175 | In a person's own session the proof goes on the item on their yes. A run and an agent have no such moment, and `publish` posted any `proof.md` it found, so an interim one went out when a controller only granted a work area. Nothing the worker already left says a proof is finished: a `Commit:` line is there while the checks still run, and an item may have no commit. The mark is in the proof itself, so the mark and the text are read together, and on its last line, so the same words in quoted output do not count. No flag or subcommand was added: `publish` tells an area request from a finished proof by itself, and a flag would have to be remembered at the moment it matters. The call that claims an area does only that, and holds back a commit and a final proof once: a worker asks for its area before it edits, so what is beside the request is from before the work, and a second round starts with the first round's mark still in the file. The cost is one more `publish`, or one more start of an agent's worker, when a finished commit or proof and a new area come together. |
| A posted proof moves its item to ready only while it covers the newest shared commit (new) | issue #175 | An item came back for a second round with the first round's proof on it, and the core asked only whether a proof was there: it released the area after one call and moved the second commit to ready for release on the first commit's proof. The hand-over record now keeps the commit each proof text was first handed over with, the last line and the blank lines around it left out, so an old proof does not become a new one by its mark alone, and one function answers for the release of the claims, the words `publish` prints, the agent's move, `run.py write`, `follow` and `confirm`, and the release gate. A claim of the area after the item went on to ready (the tick moved it, or `publish` said so) holds `publish` and the tick, because it opens a round; a move the tracker refused ends no round, and the next hand-over tries it again. That claim does not hold a move by the controller: it changes nothing the proof showed, and a `publish` run once more by mistake would otherwise hold a finished item. A worker whose new commit changes nothing the proof says adds a line naming the commit it checked, so the post says what was done. A move with no proof on record goes as before, since a person may have shared the item by hand, and so does an item with no shared commit, which has nothing to cover. The cost falls on an upgrade: a proof already posted for a commit has no record of which, so its item is held until the worker writes it anew. |
| An item already at Ready or later whose proof is older than its newest shared commit is said by every command and never moved back by itself, and the release gate and `run.py merge` hold it (new) | issue #199 | The rule above was asked only when an item moved, so a commit shared after Ready for release went unseen and a person could release code no proof covered. A move back is the controller's, with a cause, and `run.py follow` then takes the tracker along, so the commands print that move and do not make it: a person may have moved the item, and a short round is often finished by a new proof alone. The gate holds every colour, since a signature on the new commit says nothing of the proof. An item with no posted proof goes on as before. |
| A yes is checked against each command the shell would run (new) | issue #173 | An approval read its subject from the text of a line, so a redirect's file, a second command or an apostrophe in a comment could stand in for it. The gates now read the commands `shellread.commands` gives, the reader added for issue #166, so there is no third one. Where a gate cannot tell a subject from an option's value it keeps the older rule, any word counts, since teams' tools differ. What a gate's pattern matches is still read from the older text beside the commands, so nothing it saw goes unseen. |
| The write checks read the commands of a line as bash quotes them, for curl and wget only (new) | issue #166 | A quoted or escaped program name (`c"url" -o<path>`) hid a joined output path, because the step that finds the program skips quoted text. Each file a download writes is now spelled out as a plain line beside the command, so the checks see more and never less. Other writers keep the older reading: a full parse for all of them would change what every check refuses. |
| The seeded `CLAUDE.md` imports the team's `constitution.md` after `AGENTS.md`, and the health check warns when nothing brings it in (new) | issue #193 | Setup wrote the team's rules to a file no session loaded: in one workspace 3 of 60 sessions ever opened it. An import needs no code and the runtime keeps it across a compaction, so it was chosen over having the start hook say the file. `AGENTS.md` comes first and both files say that a team rule can add to a core rule and never remove one. It is a warning, since a team may bring the file in by a way the check cannot see. No size limit applies to the file: `caps:` is for memory files, and the seeded `AGENTS.md`, read in every session, is itself over the file cap. A read worker still gets neither file, since its brief carries its rules |
| A worker starts in its record folder, `sessions/<item>/`, and dispatch hands it what it would have loaded in the workspace (new) | issue #207, owner yes 2026-12-22 | The runtime lets a session's shell write the whole folder it starts in, whatever the sandbox's list says, and a script a worker runs is not read by the gate hook. Denying the workspace's files by name was the other choice: a name not on the list stays open, Linux takes no pattern, and such a list also refused a checkout its own files. The cost is what the runtime reads only for the start folder. Dispatch hands over the text of the imports and the team's settings; a worker stops loading an import from outside the workspace and the instruction files of a checkout kept inside the workspace, and a team hook sees the record folder as its input's `cwd` |
| No permission rule names a second `sessions` folder in a worker's record; the sandbox and the gate refuse it (new) | refusals in the records of several workers, tried again with the real runtime in a made-up workspace | The runtime holds a shell command to the file rules too, and tries a relative path from the folder the session stands in and from folders the command changes to. So a worker that wrote its own record from the workspace's top had the whole command refused. The rule was there twice over: the sandbox denies the folder to the shell and the gate to the file tools, each for the one file and with its path. Telling workers to write full paths was the other choice, and one that forgets still stops. Where the gate can't run, a file tool could write there, and the cost is a misplaced record. |
| The team's `.claude/settings.json` is handed over whole, except what would allow a worker more: `permissions.allow`, `additionalDirectories`, `defaultMode`, and everything in `sandbox` but its denials and the `allowRead` that goes with them (new) | issue #207 | Naming only the settings to hand over would lose the rest unseen, such as how a team signs its commits. A worker starts in bypass mode, so an allow rule gives it nothing, and a folder added there would be open to its shell. Settings that cannot be read start no worker, because the team's hooks would be lost unseen. A denial to read handed over without its `allowRead` would hide a worker's own checkout from it. The runtime keeps a denial inside a folder that is opened again, so only an entry at or below something Trampo denies, a pattern, and a path the worker could replace with a link are left out |
| The start check takes only the line dispatch printed, whole and alone in its command (new) | issue #207 | Reading the flags one by one let through what nobody had listed: a second `--add-dir` on the workspace, or `--bare`, opened again what the start folder closes. One comparison has no list to complete. The cost is that a flag added by hand, two starts in one command, or a wrapper is refused; the refusal prints the line |
| A `workspace.yaml` in a worker's record is denied by a pattern and found by the planted-file check, not denied by its plain name (new) | issue #207 | Its name alone makes a folder a workspace. Linux takes only plain names, and there the runtime's sandbox holds an empty file at a denied name while a command runs, which would itself be a second workspace. So on Linux the check finds it, and each workspace above a call still judges it |
| No session takes instructions from the folders workers write: a seeded `claudeMdExcludes` line, the same in every worker's settings, a health check, and a stop at dispatch, publish and confirm (new) | issues #204 and #207 | A folder built elsewhere and moved into a record passes the sandbox's list, and a session that reads a file there loads its `CLAUDE.md`. The setting is the runtime's own and was seen to hold for dot folders and any letter case. It does not cover a skill, which is why the check and the stop exist. An existing workspace gets a warning with the line to add, since `.claude/settings.json` is a control file |
| A dispatched worker keeps its checkout as an added folder (`--add-dir`), though the runtime then refuses shell writes to some of its files, `.claude/skills/` and `.mcp.json` among them | issue #207 | Without it those writes pass, and a worker could leave a hook in `.claude/settings.json` that runs, with no sandbox, for the next person who starts a session in the checkout. It would also lose the repository's own skills and a `cd` that lasts between commands. This is how it was before |
| The gate hook reads no yes for `AGENTS.md` and `CLAUDE.md` yet; it will wait for an approver's yes, as for a control file (new) | issue #204, owner yes 2026-12-22 | Not built yet: issue #209. The change will need a yes that names the file, and its commit an `Approved-by:` line, and the agents monitor will tell of one without it. The cost is a typed yes for every edit of the working instructions, and a push refused for a team that edits them freely today. Until then an assistant in a person's own session can edit what every later session loads, and only a review of the change shows it. A script passes the hook; a worker is held by its sandbox |
| A worker counts as ended only when the runtime lists it so with no process left, and `run.py state` and `run.py dispatch` then print the command that parks its item (new) | issue #174 | A run knew a worker only by what it wrote, so one that died left its item at Coding, holding its work area, and dispatch refused a new one until somebody edited the records. No new command: parking already frees the claims, and dispatch already takes a parked item back into the same worktree. |
| A parked or Open item is refused only when this machine's own list shows a session of it, in this workspace, that runs or may run (new) | issue #174 | Replaced by issue #250 for what cannot be told: dispatch now asks. Two workers on one item is the worse failure, and a park proves nothing about the worker, so dispatch looks before it starts another. But a person parked the item on purpose, and what cannot be checked from here must not hold it: refusing on a mark or a claim of another copy or runtime folder stopped a colleague who shares the folder, and sent an item with starts under two runtime folders from one to the other without end. Dispatch goes on, as it did before, and one line names what was not checked. At Coding nobody has decided yet, so the same signs still refuse. A session found by its name alone counts only when its folder is not another workspace's, since two workspaces may use the same item id and a message must never offer to stop the other's worker. |
| A run's `state` and `dispatch` read the runtime's list through a function of their own (new) | issue #174 | They need each row's folder and start time, to find a worker that no hook has marked yet. The agents act only on ids they recorded and need neither (issue #211). |
| The hooks mark each worker session under its item, with its copy of the workspace and its runtime folder, where no worker's sandbox can write, and the marks stay (new) | issue #174 | The ledger's worker cell is typed by hand and may be empty, old or a free name, and a record's link to its session appears only once a worker opened one. The mark's date, its last prompt, tells a session of the last dispatch from an older one. Removing the marks when an item closes would lose a worker that still runs when the item is opened again. |
| A yes is counted as used by the message or reply it points to, with its gate and subject, and not only by its record's id (new) | issue #191 | A copy of a genuine approve line under a new id passed as a second yes for the same control file, and so did the second line the gate hook writes when one message lets two edits through. The typed message is told from another with the same text by the time the runtime stamped on it, which the hook has recorded since the first public release. The pre-push check now also compares that time with the transcript, or a copy with another time, or none, would pass as another message. It refuses a push that removes or changes a record a commit on the team branch cites, since what that commit used is read from the ledger. Both go further than the reference practice. No signing. One function reads the `Approved-by` line, in one strict shape, and any ledger id in such a line counts as used, so nothing it accepts is left unspent: a line with the id joined to the name was accepted and never counted. The history is read whole from git's objects and searched in Python, because `git log --grep` answered as the pusher's `grep.patternType` told it to, and a graft, a commit graph, a pathspec variable and a submodule's `ignore` setting are set aside too. Each git call names the workspace's own git folder and top folder, the records check included, because `git --work-tree=.. push` made git look for the ledger under another folder and find no records at all. The records check loads no module from the folder the push is run in, and the hook knows its own repository by the folder itself, not by how its path is spelled. A shallow clone is refused with the command that fetches the rest. A merge yes leaves the time out (issue #212): checking it against the transcript, as the push does, would refuse a real merge from a session opened outside the workspace root or on another machine, where the transcript is not found. The agents monitor still counts by id: it reads commits already on the team branch, and those stay valid |
| Every commit of a push answers for the control files it changes, whatever the commit, the change or the name (new) | issue #200 | The check asked git what each commit changes and read the answer as lines. Git shows nothing for a commit with no parent, so the first commit of a merged unrelated branch was never judged, and a name outside ASCII came back in quotes and matched no control path. The last look at the whole push was satisfied by any yes for the same file, so one approved edit hid both. The paths are now listed in one function, between NUL separators, with renames, submodules and the relative setting pinned. A parent is a line right after the tree in the commit itself, as git reads it. **Beyond the issue:** a file, a link or a submodule in place of a control folder is a change to it. What the team reads now gives way only to a version whose own commit had the team's last change to that file in its history. `merge -s ours` followed by one approved edit put back what the team had changed, and so did an approved edit on a branch that had taken the team in before the team removed an approver. A forced push that leaves out the team's own change is refused for the same reason. The history is read for the commit that wrote each version, because the point where two branches split says nothing certain once they took each other in. **Not asked again:** a merge that brings in a later version or takes git's own answer over a side that reads as it did at the split, and a conflict settled with the team's version, also when the team moves on before the push. **Stricter than before (new), asked though git merges it alone:** a text that combines both sides, and a merge that would drop a change the team made and took back, made on both sides, or chose in a merge with a yes, which git does not see. Taking a change back is a decision too, and the history does not tell it from bringing back an approver the team removed. The refusal names the file and spells out the yes that opens the push. When the push already holds the team's last commit, merging it again changes nothing, so the refusal names the merges whose yes lets the version stand, found by judging the push again as if each had it. It leaves out those it finds needless one at a time, so in rare cases it names one more than needed. The gate hook and the push check judge a commit with the same shared code. **Names:** a name counts when a case-insensitive disk opens the control file under it. Checked on APFS: `Slots`, a long s in `slots`, the joined `fi` in `findings` and a Kelvin sign in `hooks` are the same file and are control files; an invisible joiner, a full-width letter or a trailing space makes another file and is ordinary. Both forms of an accented letter are control files inside a control folder. The monitor reads commits with the same function and does not tell of a conflict settled by one side, since no record says which side was the team's. |
| A call answers to every folder with a `workspace.yaml` above it, each judged with its own settings and records, and a refusal by any stands (new) | issue #213 | The hooks took the nearest file, so one line in a session record switched the gate off for a session that moved there. The practice has one workspace and never met this. Any rule that picks one file, the outermost included, only moves the hole, and one record kept for several lets a planted file's state decide for the real workspace. So no file replaces another's answer. Each has an even share of the hook's time, its file is read within that share and only up to 64 KB, and one that fails is passed over alone. More than 5 is a refusal, since skipping some could skip the real one. No list of visited workspaces is kept: it refused honest work in two workspaces side by side. |
| The push check asks every workspace of the repository that a session started in, and a refusal by any stands (new) | issue #213 | Each session start wrote its own folder into git's hook, so a planted folder took the check over. Keeping the one in place let a planted folder that came first stay, and nothing on the machine tells the real one from it before the first push. So the hook names each one whose folder is still there, and a push asks those that hold a `workspace.yaml` on disk or on the team branch: a person ends a planted one by removing its file, and the real one stays when its file is removed on disk alone. Git's list of refs is read once for all, and the chained hooks run once. |
| The task list goes in the task tool or, without one, in a `## Tasks` checklist in the session record; a run's or a review's goes in `sessions/<subject>/tasks.md`, and a helper's in its own `tasks-<helper>.md` (these files are new) | issue #192 | The runtime leaves the task tools out of interactive sessions on newer models: in one workspace 18 of 20 had none, and 0 of 492 helper sessions made a list. The checklist in the record is the proven practice's own fallback, noted in the 2026-10-28 sync and never carried into the seeds. `run.py` rewrites a run's ledger, phase log and blockers whole, so a section added there is lost, and a review's only file is its findings. A helper gets its own file, named in its brief, because two writers in one file overwrite each other. A finding's read worker is not told to keep a list: it writes only its own folder and its brief carries its rules. Core rule 11 is unchanged: it names the outcome and no tool |
| Before the push, `sync.py` accounts for every local commit: replayed, skipped and named, set aside and named by `--strand`, or named in an error that keeps the local commits (new) | issue #224 | The sync took a commit as shared when its lines stood anywhere in the shared file, and took a replay git never started as finished, so it could drop a commit and report success. It now picks one commit at a time and git says whether a pick changes anything. Three rules go beyond git, because a colleague's copy often holds the same change in other context: a conflict whose own lines on the shared side already hold the local change is settled as shared, an append-only ledger keeps each line once in any order, and one shared commit with the same patch, spaces included, accounts for one local commit. An edit made inside a merge commit is sent too. `--strand` runs at every session start, so one commit that cannot be replayed must not hold the others: it stops only when git fails for every commit, as with a full disk. The sync throws away only its own half-done work, in a folder that is provably its own: after it stopped and asked, what is in the folder is a person's, and git runs a reset in the workspace itself when the folder's `.git` file is gone. At a session start nobody is there to mend such a folder, so the sync leaves it, replays from the branch in a new one, and the next start tells the person; a sync that failed is told the same way. |
| A message typed during a turn is read as a person's word, by when it was typed, and a yes among them must name its subject (new) | issue #217 | The runtime stores such a message as an attachment and not as a user line, so a no typed during a turn was ignored and an earlier yes still opened the gate. The time on the line is when it was typed, more than two minutes before delivery in one case read, so a yes in an action's own words could have been typed before the action was asked for: it is asked again, with the subject named. A message that waited for the turn's end carries the delivery time and the typing time apart, so a yes there gives way to any no typed after it. A short refusal during a turn is read against every action whose yes is read after it, even when it names nothing, which is stricter than between turns: the cost is one more ask. `typed()` still counts only messages sent between turns, because an open sitting keeps that count, and counting more would make an older yes look newer than the ask after an upgrade |
| The subject's own whole name is left out when a message is read for refusal and condition words (new) | issue #217 | A yes naming `stop-loss` or `first-invoice` was read as a no, so no yes by name could open it and the refusal suggested one that failed. Only the exact name is left out, with the boundaries that decide whether a message names it, and only when the name itself holds such a word: a subject called `t` or `don` would otherwise cut up a "don't". Every other word is read as before. A name that is only such a word, and a message that says nothing but the name, are read as before too: when in doubt it is a no |
| A command with a continued line is read twice, as written and with its lines joined, and the second reading can only add a refusal (new) | issue #227 | Most checks took a continued line for two commands. Joining first and reading only that was tried: it needs an exact reader of bash's quotes, comments and heredocs, and each place where the reader lost track hid a command that bash runs and the gate used to refuse. With both readings a mistake in the joining costs a refusal at most, so the joining is one rule: an odd number of backslashes before a line break. The honest gated command with its item on the next line is judged by its joined form, only where nothing in the text can make the joining wrong. What a reading would write (a yes, what the sitting waits on) is held until the call has its answer, so a call that is refused uses up no yes and one that runs uses each once. The cost is a second reading of such commands. |
| The words and brackets that group a command are taken off in `shellread.placed`, which also gives the folder each command runs in, and what it finds is added to what `words()` gives (new) | issue #232 | Several checks read the first word of a command, and in a group, loop, condition or function that word was `{`, `do`, `then` or a bracket. Teaching each check the shell's grammar would repeat it in each, so one function reads it, from the reader that already knows quotes, comments and heredocs. Its commands are added after the ones as typed and replace none, so a mistake in it can only add a refusal. The two checks that follow a `cd` (a slot program run directly, and the push check) take the folder from `placed`, not from the order of the commands: a first version added the grouped commands at the end of the line, and each was judged in the line's last folder. What those checks read on main stays beside it, so a refusal stays. A folder the text can't tell is no reason to refuse. A function that is only defined counts as run, since a later line may call it. The agent check reads the words inside a quoted argument as typed, since most of them are messages. |
| `run.py confirm` says when no review by another session is on record at the head, and `run: review_required` makes it refuse (new) | issue #221 | "No open findings" was true because nobody had looked, and the person who asked for reviews believed they happened. A refusal by default would leave a team with no reviewer unable to close anything, so the default is a line. It sits under `run:` because no code reads a run's `run-rules.md`. |
| A review by hand is shown by its session's `end` line or, for a controller's helper, by a `spawn` line of kind `review` in the run's ledger, whose `refs` name the review request and the head, and every `start`, `end` and `spawn` says its assistant session and the item whose worker wrote it (new) | issue #221 | The ledger showed that a review session ended, never at which head or who opened it. An existing line with an existing field needs no second record. A helper shares the controller's assistant session, so it can open no ledger of its own, and `spawn` is the line that already names a helper; `close --refs` is refused outside a review session, since it would end the run's ledger. A line that lacks these fields does not count, since it cannot be told from the worker's own. They are declared and not proven, as the whole ledger is: a worker can write there, and no signing was added. |
| The mark a chained hook gets ends the chain and no longer the check (new) | issue #210 | `TRAMPO_PASS_PRE_PUSH` stops a machine's hook that calls the repository's own hook from being run again, but the check ended on it too, so anyone who set it pushed unchecked. The check now always runs, and a marked run starts no chained hook. Two other ways were weighed. A secret in the mark is new cryptography. Trusting the mark only below a running check needs the process table, and still lets a chained hook that pushes something else go unchecked. The cost is a second check when a machine's hook calls back. A marked run that is in no repository judges the push as the workspace's own, since refusing blocked honest pushes and passing would let the mark skip the check again. The same mark for `prepare-commit-msg` stays as it is: that hook refuses nothing, and a commit made with the mark only lacks its `Session:` line. |
| The hook asks git which repository it runs for, and starts Python isolated and in UTF-8 (new) | issue #210 | The hook took the repository in its current folder, and with `--work-tree` or `--git-dir` that folder can hold another one, so it judged the push to be none of its business. Git's answer is added to the current folder's and does not replace it: alone it let a push told of a copy of the git folder through. A `sitecustomize` module on `PYTHONPATH` ended the hook before it checked anything. Isolated Python also ignores `PYTHONUTF8`, which made the records check refuse honest text under another locale, so UTF-8 is asked for outright. |
| The gate hook refuses the pushes that run no pre-push hook, in the workspace's own repository only (new) | issue #210 | `git send-pack` and `git http-push` run no hook, so only the gate can stop them. A push that names another git folder or work tree, or sets the mark, is checked by the hook now and refused at the gate too, as `GIT_DIR` was, because no ordinary push needs it. `git config core.hooksPath <folder>` turns the check off for every later push and is a line an honest session types when it sets up hooks. A variable counts only where the shell would set it, not in a message or another program's arguments. Each command is judged in the folder `placed()` gives it, git is asked which repository that is, and when the text or git can't say, the call passes, as on main. Unsetting `core.hooksPath` is refused only where the machine has a hooks folder of its own; elsewhere it brings git back to the workspace's hooks. The ways left open are listed in `core/protocols/gates.md`. |
| A run's workers start on Opus at `medium` effort unless `run: model` or `run: effort` says otherwise (new) | issue #194, maintainer's decision 2026-12-22 | A worker took what the person last saved, so nobody chose what a run cost. The default is a starting point from one workspace's numbers, not a measured win: its controllers ran mostly on Opus and no other model was compared there. The two go with the item's binding, so the start check builds the line that was printed and a later change of the setting does not touch it. Only the short names and names holding `claude-` or starting `arn:` are taken: any other word would start a session that fails where nobody looks. |
| A worker's `spawn` line is written by the controller's `state` or `confirm` once the worker has ended or its item passed, from the worker's transcript (new) | issue #194 | At dispatch only what was asked for is known, and an environment variable, a cap or a moved alias can change it. A worker's own hook could write earlier, but not a model that changes later, and the ledger is only added to. So the line waits for the end, holds what most replies used and names the rest in its note. It is one append under a lock, so a crash before it leaves no line and the next `state` writes it. It is bookkeeping, so a fault in it is one more line of output and never changes an answer. A worker continued after its line gets no second one. A session that worked on two items gets a line for each, since `confirm` asks per item. The line is marked `dispatched`, which `event.py emit` has no flag for and which travels with the ledger, while the hooks' marks stay on one machine: so a helper recorded by hand is still another reader, and `confirm` takes the session of a marked line as the one that wrote the code, and the review check reads only lines of kind `review`. |
| A merge yes counts as used by the message's hash or the reply's id, the gate and the review, whatever its time says (new) | issue #212 | A copy of a used yes with its time changed or removed opened a second merge. A push compares the time with the transcript, but a merge can't: on a machine without the transcript that would refuse real merges. So the time is left out there, and at push it stays. The cost is that the same words typed twice are one yes for that review, which the gate hook already held. The approver and the session on the copy count for nothing either, and a record with no id opens no merge, since its use could not be recorded. The review is compared without letter case, since a code host may ignore it. A record with an invented hash or none, or a copy under the id of the line that records the use, still opens one: refusing it needs the transcript or a signature. |
| `AGENTS.md` and `CLAUDE.md` at the workspace's top are control files, and nowhere else (new) | issue #209, owner's decision 2026-12-22 | Every session loads both as its instructions, and taking one line out of `CLAUDE.md` stops `constitution.md` from loading, yet an assistant could change them unasked and only a review would show it. The practice left them to review. The other choice was to keep it so. The cost is one typed yes and one `Approved-by:` line per change. The other control files are known in a shell command by their name alone, wherever they stand; most code repositories hold files of these two names, so the hook works out where the path leads and lets through what it can't tell, and the push check stands behind it. A colour's `changed` paths name no repository, so the two raise no colour there. On `storage: files` the health check reads every old journal line, so lines from sessions that 0.12.0 or older opened are left out, and a test fails when a release goes out without this change |
| A path in a yes that leads elsewhere does not name the workspace's control file (new) | issue #209 | "Yes, change code/app/constitution.md" opened the workspace's own file, at the gate and at the push, because only the file's name was looked for. With `AGENTS.md` on the list such a yes is an everyday one. The rule holds for every control file and for no other gate, and a refusal that names such a path still counts as a no. The cost: a yes that joins two names with a slash (`AGENTS.md/CLAUDE.md`) names only the first |
| A ledger file that can't be read is skipped and named, and a reader that would allow or repeat something because a line is missing waits until it is mended (new) | issue #202 | One such file stopped the health check, `event.py open` and every tick, and a linked one made each tick add the same runbook text again. Skipping alone would hide a used yes or a finished promotion. Readers that only report, or that need a line to be there, go on: with a file missing they allow less. The cost: one bad file holds every merge, promotion and close-out in that copy, not only those of its own session, because a file's name doesn't prove what it recorded. A bad line inside a file that opens still holds nothing but the day's review spend, as before. |
| An agent acts on a session only by the id its start recorded, on a list read right before the act, and one row of a person's with that id is a final no (new) | issue #211 | One session a person had open made the whole list unreadable, so on a machine a person works on the agents did nothing. Dropping the person's rows was tried in #205, and the agents then acted on a worker the person had resumed, whose background row stays in the list. One function answers yes, no or cannot tell for every act, and only yes acts. No row for an id is proof that its session is gone only for a full id: a launch program may print any word, and a short one may be a commit's. One function writes a unit's session, and it says unknown from the moment a launch runs until an id is printed: an older id kept as current had the agent resume a session the person's own had replaced. With an unknown session the agent still acts while every row is a background one, as before, which is no proof, and the docs say so. An act held back is tried again at each tick, and a person's `let-go` settles what no list can show, without stopping anything. The reason for the caution: a worker left alone costs a notice, a person's session stopped costs their work. The monitor no longer takes a session's name as a sign of life. The agent's own session has no recorded start, and its beat already says when it last ticked. A `working` session now counts as running, which the runtime's current lists say and the agents did not know: without it recovery would start a second worker beside one at work. |
| A restarted controller is heard again by replacing the worker: stop, park, dispatch into the same worktree, as `run.py state` prints (new) | issue #247 | A worker knows its controller by the address in its goal, and a restart changes that address. The run's ledger, the item's record, a state file, the binding, the worker's settings and a command that reads any of them can all be written by some session that is not the controller, an unattended agent with no sandbox included, so a worker that learned the address there would follow whoever wrote it. The runtime's session list gives no address, and any session can resume the controller's. A new dispatch opens nothing: it takes the caller's address as it always did, and no running worker reads anything new. What it leaves open: the replaced worker loses its conversation, though not its files; a worker in the middle of something is kept only when a person types the printed line in its session; a session with a shell and no sandbox can still replace a worker with one of its own; a real restart was not tried. Resuming the worker's conversation with a new goal was left out, because the start check would have to take a second line and the sandbox after a resume is not tested. |
| The gate reads a long command in time that grows with its length, and gets no deadline of its own (new) | issue #197 | The runtime stops the gate hook after 15 seconds and the call then goes through, so any text that was slow to read was a way past every check: one word of 50 KB was enough. Each slow pattern or loop was rewritten to read the text once. Where a step is skipped, what it needs to know is told from the text and the names, and when that can't be told the step is done: a folder name with a quote, a space or a separator is read the slow way. One answer changes: a program in `slots/` that is a link to a file elsewhere was refused by its path, but not with two slashes at the start, and now is in both. The other choice was a limit on length, or a deadline inside the hook. By each check's own rule that lets a call through when it can't tell, so padding a command would still have passed it, only with a message. A deadline may still be wanted for a `gated_commands` pattern a team wrote that is slow on long text, and for commands of a megabyte or more: both can outlast the hook as before |
| A start line starts one worker: the start check refuses it once a session from it is marked or its worker was said to be gone (new) | issue #250 | Otherwise the old line, typed after somebody said that the worker is gone, starts a worker that the next dispatch takes for gone. The check reads the hooks' marks and the ledger and never the runtime's list, which could outlast the hook's time. The start already leaves the hooks' mark and the item's record folder as its own, so the line itself is unchanged: `--session-id` together with `--bg` is not documented and was not tried. |
| A dispatched worker's git rebases with `rebase.backend=apply`, and a worker is told that the `packed-refs.lock` warning on a commit that went through is no refusal (new) | issues #176 and #273 | Git locks the shared packed refs for any ref it deletes, and the sandbox denies that. `git commit` deletes its own `AUTO_MERGE` each time, there or not, so it warns; `maintenance.auto`, `gc.auto` and `gc.packRefs` did not stop that, so words cover it. The default rebase backend also has to delete `CHERRY_PICK_HEAD`: left behind, it makes git refuse amend and merge and gives the next commit the rebased commit's author and date. The apply backend leaves none, also after a conflict and with `git pull --rebase`. A setting holds where a line in a prompt may be missed. A card agent's own `claude` line names a settings file Trampo never sees, and a background session does not take its environment from the `launch` program, so there the three variables are documented and the prompt says `git rebase --apply`. `rebase -i`, `--autosquash`, `--rebase-merges` and `cherry-pick` ignore it, so the prompts rule them out. Seen with git 2.50.1 on macOS under a sandbox with the same writable folders, not in the runtime's own. The write protection stays as it is, since the issues rule out weakening it. The cost: a repository's `prepare-commit-msg` and `post-commit` hooks no longer run on a rebase (the `applypatch` ones do), and a rebase stops at a commit made empty on purpose or by resolving a conflict, which `git rebase --skip` drops. One whose change is already upstream is dropped as before. |
| A worker clears a cherry-pick that a finished rebase or pick left behind with one `unlink` of `CHERRY_PICK_HEAD` (new) | issue #273 | Tried in the runtime's own sandbox on macOS with git 2.50.1: the leftover appears there as in the row above, and `git cherry-pick --abort` and `--quit`, `git reset`, `git switch` and `git update-ref -d` don't clear it, because git locks the shared packed refs to delete a ref. The file itself is in the worktree's own git folder, which a worker may write, so the write protection stays as it is. Making a new commit instead takes the author and date of the picked one and leaves the file there. While a conflict is open the file is git's record of the pick in progress, so the words rule that out. With nothing left over the command fails and changes nothing. Not tried: Linux, and a pick that stopped on a conflict. |
| A new worker starts only when the last one is known to have ended, and whoever does not know is asked for its session's id or for word that it is gone (new) | issue #250 | `state` told a controller to park an item whose worker it could not see, and dispatch then started a second one in the same worktree beside it. #174 let a parked item go on because a refusal had no way out. The word `gone` in the worker cell is that way out, stamped with who and when, so refusing holds nobody for more than one command, and a list that cannot be read, another copy's claim or another runtime folder now ask too: a claim of another copy holds a parked item as it holds one at Coding, which #174 did not. The word keeps the claims its printed command carried, each as a digest of the whole claim, so a claim left behind asks once, one that came later or was renewed asks again, and no two machines' clocks are compared. Dispatch removes none of them, since they belong to another copy: when they hold back the ports, it prints the step for a person (issue #264). The word needs no new command, and it is refused while a session of the item is seen. The cost: an item dispatched twice with its first line never typed needs the word in between, since no record shows that a line was not typed. A marked session that is not in a list that was read counts as ended, since the runtime keeps ended sessions in it until somebody removes them, and an unattended controller has nobody to ask. |
| Names that differ only in letter case are one branch and one control file to the pre-push check (new) | issue #234 | On a remote whose disk ignores case and whose refs are packed, a push to `Main` moved `main` unchecked, and `SLOTS/x` from a branch came in beside the team's deletion of `slots/x`, which such a disk reads as the file put back. The check can't see the remote's disk, so it goes by the names alone. Branch names are compared the way such a disk was seen to compare them, accents and look-alike letters included. For files only the letters a to z count, because git lists no other letter in both cases: a spelling it does not list would be left out of the file's history, and in review a push that the check refused before this change passed that way. A new branch in another spelling is refused and not checked: git reports no old commit for it, so nothing says what the team branch holds there. One the remote already lists is checked against the team's copy as last fetched, so a team that has both `main` and `Main` can go on pushing ordinary work to `Main` as long as it holds the last control-file change of `main`. Asking the remote was the other way, and costs a second connection and login. The cost: after a control-file change on `main` such a second branch is refused until it takes `main` in, a control-file change on it needs a yes, and so does a merge that joins separate changes to two spellings of one file. A deletion that leaves the other spelling passes with its yes, because cleaning up a double looks the same. |
| A line of `workspace.yaml` that does not fit takes no gate and no guard away, and starts no worker (new) | issue #265 | One stray item removed every setting above it in its block, and nothing said so. The reader still reads the rest, because the hooks and the push check read the same file and a refusal there would leave them with no settings. What starts a worker, and the health check, refuse. Every gate, guard entry and probe that was read of such a file before is still read, and nobody counts as an approver who did not. Of a name given twice the last one counts, since an earlier one could allow more; only `gated_commands`, `strong_gates` and the lists that hold a worker back (`GUARD_LISTS`) are joined, and both patterns of a gate count. A setting beside a stray item counts as it does without that item, also one that allows something, such as `gate: off` or `writable_dirs`, which the reader before dropped by accident together with the guards. A first version kept the first of two and set the settings under a stray item aside, and the hooks then lost gates they had read. A test compares the two readings over generated files. |
| After a `cd` whose folder can't be entered, what follows is judged in the folder the shell stays in as well (new) | issue #275 | `cd nope; echo x > AGENTS.md` wrote the workspace's file unasked. The gate already read each command in its folder, but took every `cd` as one that works. It now reads the line a second time with each `cd` as the disk would answer it, and both readings can refuse. A second folder carried through one reading would have doubled what every group, branch and pipeline keeps; a check only at the write would have had to know the folder anyway. A line that makes the folder itself asks too: `mkdir` can fail, and with `umask 777` it makes one that can't be entered. So does `set -e`: zsh ignores it in a line run by `eval` before `&&`, where the write was seen to go through. |
| Removing a control file, or moving it away, waits for the same yes as writing it (new) | issue #215 | Writing `constitution.md` asked and `rm constitution.md` did not, though the next session then has no rules at all. The removed paths are read in the folder each command runs in, beside the check of `AGENTS.md` and `CLAUDE.md`, and their labels join those of the write check, so there is one wording and one yes. The write check itself knows a file by its name alone, wherever it stands, and would have asked about a `slots/` in every code repository. A pattern is compared with the control files that are there, step by step from the folder it starts in, and no other folder is listed: letting the disk expand it would list a folder of any size, and comparing the text alone would ask about `rm */*.log`. A pattern part longer than any file name counts as matching everything, since reading it takes the square of its length and the hook would run out of time. The path is judged as typed and as its links lead, because a control folder may itself be a link out of the workspace. A folder asks for every control file below it, however deep, and several are refused as two writes are. The workspace folder by its own name is left out, since removing a finished checkout looks the same. The cost: moving a skill takes a copy and a removal, each with a yes. The other ways to remove one are listed as gaps in `core/protocols/gates.md`. |
| A git command that would take a control file off the disk, where it may be in no branch afterwards, waits for the same yes, and git is asked what would go (new) | issue #215 | `git clean -fd`, `git restore --source=old .`, `git reset --hard` and `git stash -u` took one away with no yes. Which files go depends on the index, the commits and the ignore rules, so the text can't tell, and a rule over the text would ask about everyday git work. Git answers it with `git clean -n` or `git diff-index --cached`, which change no content and run no program a repository names. Words of the line reach git only as a commit, as the value of an exclude or after `--`, never as an option of their own. A plain switch is left free: once the team's branch has gained several skills, going to any older branch would take them all and be refused, though they stay committed and the hooks read the team's rules from the team copy. `git reset --keep` is a gap because it would need a question of its own. Several files that go together are left to a person, since one yes covers one of them and the command can't be split. The questions of one line share 2 seconds, so that a long line can't use up the hook's time and take the other checks with it. Merges, rebases and rarer forms are listed as gaps in `core/protocols/gates.md`. |
| `run.py state` lists the worktrees of finished items with the command that removes each, and Trampo removes none (new) | issue #277 | A run makes a worktree per item and nothing said when one may go, so a real run nearly filled the disk, which stops every worker. A list is enough, because only a person can tell whether an untracked file matters. Closing an item removes its binding, so the worktree is read from the worker's settings file dispatch wrote, which stays. That file holds the last dispatch only: a worktree an item had before is not listed. A worktree with no branch checked out is never listed, since a commit made there after the list would go without a word from git; on a branch it stays in the repository. A change merged as one new commit, with its branch deleted on the remote and pruned here, reads as unshared: the cautious side. Reading files and sizes has 10 seconds for all worktrees together, then the size reads "not measured" and a worktree whose files were not read is not listed. The space warning uses a fixed 10 GB and not the size of the largest worktree, which would have to be measured at every dispatch and is unknown just when it is large. Entries are counted as git reports them, a whole untracked folder as one: that is quick, and the person opens the worktree to see more. The ignored ones are also named, since git deletes them without asking. Five git settings and two marks on a file were seen to make `git worktree remove` delete a change without refusing: the printed command sets the settings, and a marked file keeps the worktree off the list. |
| A finding carries one of seven fixed families beside its free label, and the daily pass proposes a standard for one family at a time (new) | issue #231 | In one workspace 377 important findings carried 254 labels and only 6 labels appeared on two or more items, so a rule that waits for a label to repeat almost never fires. The label stays for the detail. Two raters sorted 120 findings apart from each other and agreed on 93% (kappa 0.91). Limits: both raters were models of one family, all findings came from one product, one rater put 27 of 120 in `other`, and `client-state` only fits work with a screen. Nothing shows yet that families lower the number of faults, only that they make repeats countable. An unknown word reads as `other` everywhere, and `review_check.py` names the list: no script writes a row of the log, and dropping a true finding over a word costs more than the word. Seven words over many findings would all pass a label's bar, so only labels seen fewer than 10 times count, on two or more changes, and one family waits for a person at a time: 50 made-up findings gave no candidate by label, 4 by family without that last rule and 1 with it. A family never makes a suppression, which would hide unlike findings. The family reaches the ledger inside the finding's note, so one with a path near the note's 140 characters can lose it and then counts by label alone. A finding with no family whose title starts like one is posted with `[other]` in front, so no title names a family. The candidate's class is `<family>-family`, so a free label spelled like a family does not stand in its way. The report's "review:" line shows a family once it is on two or more items, in place of its labels' own counts, so each finding counts once and the line stays short: `bound 3 on 2 items [page-size 2, retry-cap 1]`. It names 12 labels of a family at most, and never `other`. |
| A person can write the measures export with telemetry off, with the plain `share` command and to the same file (new) | issue #177, maintainer's decision 2026-12-22 | A team that wanted to share its numbers once had to turn telemetry on, which sends every week. Telemetry off means that nothing is sent, and `share` never sends: it writes one local file. No extra word is asked for, because typing the command is the choice and a person still has to submit the text. The file goes where it goes with telemetry on, so there is one place to look. The export has never held a team id, so nothing stands in its place. With telemetry off the message also says that opening the prefilled link hands the text to the site before the issue is submitted; with telemetry on the message is unchanged. Limits: a submitted issue shows the account that posted it, and two exports with the same counts can be seen to be alike. |
| A push whose refs never reach the pre-push check goes on, and the check says that it judged nothing when git runs another hook first (new) | issue #254, owner's decision | A hook that runs first can read the refs, or close our input with the mark set, and an input it ate looks the same as an honest push with nothing new. A refusal would stop those honest pushes. The proven way is to stand first, read git's input, hand a copy to the hook that was there and let an empty input through, and the install does that. It can't be carried over to a machine whose hooks folder is set after the install, or to a folder given to one push, so there the check speaks. It asks git once which hook it runs, only when no refs came, and stays silent when git can't say. The mark is no proof that a first run of ours judged the push, because anyone can set it, so a marked call speaks as well where another hook runs first. A closed input with no mark, and the terminal as input, are still refused (issue #252): this change only adds the message. |
| A promoted text that is on record and not in its runbook is told to a person, in one notice a day at most, and no script puts it back (new) | issue #270 | The next promotion believes the ledger alone, so a promotion stopped between its ledger line and the move into place was lost, and with storage: git nobody was told. The rule is exact: what comes next for the runbook, a ledger line or the file on disk, started from the text before the promotion. It can't tell a text that never arrived from one a person removed, so a person decides. Two other designs were tried and dropped. Finishing the promotion from its leftover temporary file could bring back a text a person had removed. Printing a command that restores the text could install what a worker had put in a false ledger line, unseen, and could erase later edits. So the message holds no command and no staged text, only the names of up to five staged files, checked for their shape. A worker can also write many false lines, which sent a notice each and pushed real questions out of the list of 20, so a day has one notice with the count, and what it doesn't name waits for a later day. Limits: false lines can delay a real one by a day for every five, or for each one with very long names; a save by someone else between the ledger line and the move is still replaced, and a removal that fails for another reason than the folder's permission is still recorded |
| Runbook refusals held outside people hours go out with the next promotion of any item, or the next card agent tick, within them (new) | issue #291 | They are held under the name `runbooks`, and what is held went out only when an agent of that name ticked. Recording nothing at night and waiting for the refusal to come again was turned down: a card closed as done is not promoted again unless someone closes or confirms it again, so its refusal would be lost. The one notice cuts each text short, so each is also kept in full for `questions`. That record keeps 20, so at most 20 go out in an hour, and a slot that posts and then fails repeats itself once an hour and not at every promotion. This holds for every agent's held notices, because they share the code. Limit: with no card agent, a held refusal waits for the next card that closes as done or is confirmed |
| An item in a run does not stand at Ready while the present text of its `proof.md` was never posted (new) | issue #251 | The practice left this to the controller, who read that a proof was held and moved the item on: `publish` spoke once, and `write`, `confirm`, `follow` and `merge` asked only about a posted proof. The function that answers for a posted proof (issue #175) now also compares the file with the digest of the last post, so there is one answer and it carries the command that posts. The agent's move had no such fault, since it follows its own post. The release gate does not ask it: in a person's own session the proof goes on the item by hand on their yes, no record of that is kept, and no run is there to publish it. The record is per machine and older ones may lack the post, so a proof posted by hand or from another copy is held too, and the printed command posts it once more: one comment too many was preferred to a Ready item with no proof. Only `proof.md` is read for this, so an item without one is not held by a fault in another file. |
| The secret-read check lifts a refusal for two more exact shapes: a search after a `cd` to the repository's top folder, and one in a single pair of brackets (new) | issue #198 | The check refuses a search in a folder it can't tell, and these two everyday lines were refused in repositories with no secret file. The rule of issue #172 stands: a refusal is lifted only for a line matched whole. The top folder comes from a fixed `git rev-parse --show-toplevel` run by the check, not from a walk up the folders, because git alone knows of linked worktrees, submodules, `core.worktree` and `GIT_WORK_TREE`, and a wrong folder would let a read through. That call reads settings and starts no program a repository names. No answer in 2 seconds leaves the refusal. A folder in a variable can't be told and stays refused |
| A session start that replaces another install's push check says so, and a refusal names the version and folder of the check (new) | issue #300 | Two installs stand side by side during a move to a new version, and the last session start decides which one judges every push. Leaving a check in place because it says it is newer was turned down: a changed hook could claim that and survive a session start, which repairs it today. So the step still installs its own and tells the person. The folder is read from the hook file and the version from that folder's manifest. Both are only shown, as one clean line, and nothing is run from there. A hook file that names no folder is replaced without the line |
| Under a Python before 3.12 every script stops with one line, the pre-push hook refuses, and the session hooks go on where they load (new) | issue #151 | The practice ran on one known Python. `python_version.py` holds the check, and `untrusted.py`, which every core script loads first, imports it, so no script needs a line of its own; the runbooks part has to load without the core and checks in its `health.py`. Only the files read before the check must parse under 3.9, and a test walks them. The pre-push hook refuses because it is the check that refuses when it can't tell, though until now it did judge pushes under 3.9. The gate stays on under 3.11, where it works: stopping it there would switch off a guard to report a version. No script runs there, so the session start says that the workspace is not synced instead of starting a sync that would end at once. Under 3.10 and older it never loaded, and each call showed an error. The notice under 3.10 and older comes at a typed prompt because a resumed session fires no start hook |
| The write check stops growing rules for single download spellings (new) | owner, 2026-12-23, issue #201 | `core/protocols/gates.md` lists the spellings of `curl` and `wget` that still pass: a wrapper option whose value names a program or a file, `trap`, a heredoc that is never closed, and the files that curl writes through `--output-dir`, `--stderr` and `--trace`. A dispatched worker's sandbox already stops these writes, so only a person's own session is open to them. Each rule for one more spelling makes the shared command reader harder to keep right and risks refusing ordinary commands. |
| `run.py confirm` reads the item's newest card session, and a merge with no yes on record is logged as only that (new) | issue #312 | An older session that ended done let an item close while a newer one was parked or open. Only sessions of kind card count, as in what `state` says of an ended worker: a reviewer's or a person's own session on the item is not the item's record. The session is judged whatever was dispatched since, so an item closed before a new dispatch still confirms. "Merged by a person" was a guess: the code host shows an account, and a controller may merge under it |
| The folder walk of the secret-read check leaves out a worker's settings file in which it finds no secret (new) | issue #308 | After the first dispatch every search over such a file's folder was refused in every session, whether or not the file held a secret. `worker_file.py` lists the variables, keys and kinds of value that are allowed, so what it does not know counts as secret. Comparing the whole file with what dispatch writes today was turned down: files of merged items are never written again, so each change to dispatch would bring the refusals back. Judging the variables alone was turned down too, since a hook or a helper can carry a token. A deny rule, a path or a host a team wrote is accepted unless the secret patterns of `mask.py`, or a few more for flags, logins and issued tokens, find something in it, which misses a secret with no known shape. A text over 1,000 characters counts as secret, because one of those patterns takes quadratic time. The pattern for any long word with digits is left out, because folder names match it |
| No worker is started under a Python before 3.12, and `run.py state` names a running worker in which the gate hook hasn't run (new) | issue #311 | The practice ran on one known Python. Below 3.11 the hooks end without a check, by design, and the notice for it is read at a prompt, which a background worker doesn't have. Dispatch and the tick ask for the version the way a hook finds its Python: through `sh`, with the worker's `PATH`. A Python that is old, missing or can't start would fail each hook the same way, so it refuses. One that doesn't answer in 10 seconds may be a slow first start, and a refusal then would hold up a good setup, so it warns and goes on. What dispatch can't see is the `PATH` the runtime's background service really gives the worker; the line in `state` is for that, after 10 minutes, since a worker calls its first tool well before. It gives both readings, waiting at a prompt or hooks off, because the records can't tell them apart |
| The check at the end of a turn has a time limit of its own, 15 of the 20 seconds the runtime gives it, and logs when it runs out (new) | issue #314 | The runtime stops a hook without a word to the hook log, so nobody could see that a turn ended unchecked. The turn still ends, as it did: a block on a check that did not finish would hold a session that may have nothing to share. The time itself went into reading every shell command again for each changed file. Each command is now read once and the question asked of it is the same. Leaving out commands that do not hold the file's name was turned down, since a second rule on what counts could come apart from the first. |
| `run.py state` and `run.py wait` say when a worker waits for its work area to be claimed (new) | issue #318, by the owner's decision | In the practice the controller read each worker's folder, and a worker whose request it missed sat idle for over an hour. The line comes from the code that `publish` claims with, so both agree on what is claimed, what clashes and when an item needs no area. They only say it: claiming by themselves would have a look at the run change it. After an item's proof is posted, its old `area.md` is no new request; one written after the proof is. Since issue #344 `publish` asks the same function, so a second `publish` of a finished item takes no area from another item. It leaves the area alone only when that is certain: the hand-over record keeps the run that posted the proof and the item's place in its phase log then, and the item has only moved forward since. A park, a move to Open or Abandoned and the way back from one count as a new round, at the cost of one claim too many. Where that can't be known (a proof of an agent, of another run or of an earlier version, a log with lines missing) the area is claimed as before: a claim too many ends at the next move to Ready, and one too few lets two workers edit the same files. An agent's tick claims an old `area.md` at each hand-over after ready: its worker starts again only on an item someone sent back. An area another item holds isn't named, since no command of the controller frees it. |
| After a refusal by one of Trampo's hooks or scripts a session does the allowed way its text names, once, and otherwise parks (new) | issue #317, by the owner's decision | The practice said both "a refused command is a park" and "do what the refusal says", and workers that followed the first parked on harmless reads that the refusal itself told them how to run. One rule now stands in every place. It is limited to the text's own way, one try, so it opens no search for a way round. Only Trampo's own refusals can name a way: git's "use --force" or a program's hint is advice to a person and passes the gate. A refusal that asks for a person, a yes or an act, or is about a control file counts as naming none even when it also says how to type the command, since that way still needs the person. |
| Every helper's brief carries the rule on refusals word for word, and its digest names each refusal it met (new) | issue #343 | A helper starts with only what its brief holds. In one run two helpers met a refused command and got the same result through a script of their own, both harmless. The worker's own instructions are the one place that reaches every helper, so the sentence stands there. No check was added. |
| A worker's goal has a third end: it waits for a message of its controller and says which (new) | issue #317, by the owner's decision | The practice's goal ended on done or a clean park, so the runtime sent a worker back each time it rightly waited, up to its cap. The end asks that no work is left that the worker can do, so it is no way to stop early, and each end of a turn still wakes the controller through `run.py wait`. A worker dispatched from a session with no address follows no message, so its goal leaves this end out. |
| A worker's goal says where its condition ends, and that a past breach put to the controller doesn't keep it open (new) | a worker whose work was done and accepted was sent back about ten times | The runtime hands its goal check the whole text of the goal, so the rule on refusals after "Done when" was read as a condition, and a breach that had happened could never be undone. The rule stays word for word. The breach has to be written down and put to the controller, who judges it. |
| A refused push stops the sync at once and its replay is removed, unless someone settled a conflict in it (new) | issue #309 | Each failed push was taken as "origin moved", so the check refused the same commits three times and the kept replay blocked every session. After a failed push the sync fetches: origin's tip in the pushed history means refused, the pushed head on origin means shared (a push killed after origin took it), anything else means moved. Only the record says whether a person settled something, so a record of an older sync counts as settled. The session start used to drop such a replay and now leaves it once every file of the conflict is added, at the price that syncs wait for a person until it is continued or dropped. Commits that land during a sync go out in another round of the same call, which compares every local commit with origin as a new sync does. After a settled conflict or a commit set aside no other round starts, because it could meet the same conflict again. A record of what was pushed was tried and turned down: it dropped a change made, undone and made again, and the rule that mended that sent again what a colleague had taken back. |
| A claim whose push was refused is a failure and not a wait (new) | issue #310 | `publish` said the item waits for an area held by no one, so the controller waited for something that never happens. The sync's exit code tells the two apart: another sync running is tried again, anything else that kept the claim off the team's copy is reported with the sync's last lines. Whether the claim holds is still read from the team's copy, never from the exit code. An agent's tick has nobody to mend the push, so it tells a person at most once a day and keeps the handover for the next tick. |
| A release frees every claim of its item, or keeps them all in this copy too (new) | issue #336 | git refuses a whole commit that names a file it never had, so one claim that was never committed left the others on the team's copy while this copy no longer held them. A claim that was never committed is now taken out of the index and the folder, and the rest are released in one commit. When that commit is refused the claims are written back, so the next release finds them, and a release reports only what the team's copy no longer holds. A lock file that git left is named and never removed: a commit hook may still be running. |
| A claim names who holds it now before it counts as held (new) | issue #336 | An agent frees the claims of items that left its pool by its own name. A run that took such an item over found the claim there and worked on it, and the agent's next tick freed it, so a second item got the same files. The new holder is now written into the claim, without the last one's session, committed and shared as any claim is, and a refused commit is a failure like that of a new claim. |
| A sync run by hand waits up to 60 seconds for another one (new) | owner's decision 2026-12-23, issue #319 | With several sessions in one checkout two syncs often meet, and the second gave up at once, so sessions wrote their own retry loops: 265 of 559 sync calls in one run. What a hook or a script starts does not wait: nobody reads it there, and its caller has a time limit. Taking and freeing the lock now happen under a file lock, because syncs that wait look at it often enough to meet the moment between making it and naming its owner. |
| Each release brings its upgrade steps in a file, and a command that only reads lists what is left (new) | issue #341 | The steps stood in release notes, so a person worked out which applied and which were done, across several versions. A file per release holds three kinds of step, and only the two about words in a file can be checked by a script; the rest is said to a person as a sentence. Older files are held against today's seeds by a test, so a step a later release replaced has to go and is never shown twice. The pinned version is the only record of the steps a person sees, so changing it is the last step. Words can be seen whatever it says, so those an earlier release brought and the workspace lacks are listed apart, and don't count as to do: a team may keep its own. Of an item it says only what the change of version asks: `run.py state` and `confirm` read the rest from its records. |
| A session notices at a prompt that the core changed under it, and the hook puts in the new push check (new) | issue #341 | A reload keeps the conversation and the address, which a restart loses, but runs no start hook, so the push check stayed the old version's and nothing recorded the change. The prompt hook compares the version that runs with a small file per session, beside the pinned transcripts, where no session writes. Doing it at each tool call was turned down: that hook runs far more often, and a session is always given a prompt after a reload. The assistant still can't put the check in. A session with no version on record is left as it is, because nothing says that it changed. A hook stopped halfway tries again at the next prompt, three times at most |
| `upgrade.py --switch <link>` moves the link that sessions are started from, and a person types the reload (new) | issue #341 | No command or hook can start a reload, so the script ends at the one line for the person. The link is replaced by one rename, not removed and made again. A call in that very instant may still fail: on macOS 331 of about 25,000 reads did during 10,252 rapid moves. It moves the link only to its own folder, which makes the way back the same command and leaves nothing to choose wrongly. The workspace's texts and `core_version` stay a session's work with the usual yes, since a team's own words need judgement |
| The runtime's commands get a session's short id, and records keep the full one (new) | issue #356 | `claude attach`, `stop` and `logs` refuse a full id, so no printed line worked, and the agents' own stop of a worker at a prompt or of a replaced session failed as well. The short id is read from the session's row, because a cleared session goes on under a new full id while its row keeps the old short one; without a row it is the first eight characters. Records and claims keep the full id, since eight characters may fit two sessions. |
| The review measure gives no count when its table lacks a column it needs (new) | issue #352 | A table with other column names gave 0, which reads as nothing missed. The names are now matched in any letter case, and a missing one is said instead of a number. `Severity` is among the needed ones, since without it every row counted as important; a single row with an empty or unknown severity still counts, with its note. A setting for other names was left out: renaming a column once is less work than keeping a mapping. |
| The check of a yes may name a secret file in its words (new) | issue #353 | One typed yes can name two control files, one of them the runtime's settings file, and `approval.py check` with those words was refused as a read of it. The secret-read check looks for the name anywhere in the text of a program it doesn't know to print nothing. The call is now let through when it is the whole command of the Bash tool, on one line, runs the product's own script by its real path and holds the words as one plain quoted argument. Counting the script among the programs that print nothing was turned down: that goes by a program's name and judges one part of a line, so a script of that name elsewhere, or a redirect, would have passed too. Other tools are left out because the check joins what they were handed with line breaks, so a quote can span two commands, and because another language ends a string elsewhere. `mask.py` stays as it is: the check prints no id, and the id for the `Approved-by:` line comes from `event.py approvals`, which names no file and needs no mask. |
| Dispatch refuses an item with an open question or an open gate, and lists what is open for the others (new) | issue #321 | In one real run of about 30 items the owner approved 15 changes to control files in 13 typed messages, 5 of them for hosts, each asked shortly before the item that needed it, and one item started while its approval stood as open in the record and parked. The proven practice wrote who holds each yes and read it nowhere. The record now has a line per item under `## Gates`, and a script reads it and the questions. A bare name is open, since it says who can say yes and not that they did. The check asks that a yes names an approver and a place, and that a grant's heading stands today. It doesn't look for the yes in the transcripts or match the grant to the action, because the line opens nothing: the gate itself does both when the action runs. A question has one strict form, with its items before the first colon, and a line that can't be read holds every item, since a wrong refusal costs one edit and a wrong start costs a parked worker. Looking for ids anywhere in the text was turned down: a range or an item named in passing let the wrong items start. A heading that only resembles one of the seven holds every item too: read loosely, defaults that were only proposed settled questions. A host that isn't allowed yet is in the same list, because the asks for hosts came one item at a time |
| The full suite on the code host decides a merge, and a worker runs the related tests (new) | issue #324 | In one real run several workers shared one machine and each ran the full suite, which the code host then ran again. The owner decided that the code host's run counts and workers keep to the related tests, and the run has merged that way since. The proven practice asked for a green suite before the check of the criteria and did not say where it runs. `run.py confirm` already holds an item whose checks did not pass or did not run, so nothing new is enforced. What it cannot see is a code host that shows a skipped check like a passed one: that is the adapter's to map, and the card mode says it is no pass. |
| A QA pass counts at `run.py confirm` only while the item's own change is the one QA saw (new) | issue #369, owner decision 2026-12-24 | `confirm` read the last verdict and not its commit, so a commit made after QA passed with it. The owner decided that QA looks again only when the item's own change differs, and that merging main alone asks for nothing; asking for a pass at the exact head, as the push check does, would have asked after every merge of main. The diffs from the merge base are compared byte by byte without context lines, since main may change those. Hunk line numbers are left out, but a hunk has to stand where main's own changes put it, or a line moved after QA would pass. `git patch-id` was turned down because it ignores whitespace. Once main holds the head, main is read as it was before that merge. The repository is the one dispatch recorded or one under `repositories:`, and the main branch is the one its `origin` names, so there is no new setting. With several merge bases there is no one diff that is the item's own, so there the commits themselves are compared, merges left out: a commit only one of the two heads holds and main doesn't. What can't be compared is said and holds nothing. |
| A secret file's name in a note written through a heredoc does not count for the secret-read check (new) | issue #366, owner decision 2026-12-24 | Writing a note that only mentions such a file was refused, and the refusal named only ways to read. The shell never runs or expands the body of a heredoc with a quoted delimiter, so on a line where nothing else can run it, a name in it reads nothing. The names are left out only when the whole call matches a short list of forms and the two readers of shell text find the same heredocs. A first version listed what may not stand around a note, and a review got reads past it with a carriage return after the delimiter, an opener inside `${...}` and a commit that opens an editor, so the list now says what may. A form that is not on it loses little, since the refusal names the file tool. A call of a listed form is also judged without its notes, which refuses a read after a note with an odd quote in it. In any other call such a read still passes, as before. It holds for the Bash tool alone, since other tools join several texts or hold another language. A text written by a Python program stays refused, because telling its text from its reads needs a reader of Python. |
| The brief says where a worker's scripts go (new) | issue #364 | In one real run the run's own rules sent scripts to a shared temporary folder. Three workers were refused there by their file tools, though their shell could write to it, and moved the file. The proven practice named no place. The words name the folder those workers then used. Dispatch checks nothing, since a path in a brief can be one the worker only reads. |
| A worker stopped by a usage limit is sent on in its own conversation after the reset, by its controller (new) | issue #327 | The runtime runs no Stop hook on such a stop, so a run left overnight stood still, and `state` advised to stop the worker or to park its item. The transcript says that a limit stopped it and when it resets, and a message starts the same session again with its conversation and worktree, which worked on a real worker after 25 hours. So no second worker is started and no script starts one. Three different limits in a row with no tool call between them park the item, so a worker that gets nowhere is not sent on for ever. A limit covers the whole account, so the minutes of `wait` don't end it while a worker waits for a reset. `wait` treats the minute after a reset as an event with that time, which `--since` already knows how to leave behind, so no record of what was said is kept. It holds back while its own session is stopped, because an end before the reset would wake a session that can't reply. A hook, a script that starts workers and a change of the runtime's settings were left out: the first doesn't run on this stop, the second could give an item two workers, and the third doesn't cover background sessions. |
| `run.py wait --since` refuses a time in the future (new) | issue #370 | The proven practice passes the time the last `wait` printed, and nothing checked it. With a later time a worker's turn that ended before it was skipped without a word, and the controller slept for the full minutes. Taking such a time as now was turned down: turns that ended before now would still be skipped, and the caller would not learn that its time was wrong. Up to 5 seconds ahead passes and counts as now, since a machine's clock can be set back a little between two waits. `wait` prints no time ahead of the clock, also after a usage limit. A time it printed is still refused when the clock is set back by more than 5 seconds before the next `wait`. The refusal then gives an early time to pass once, which names each worker's last ended turn again. Starting again without a time after `run.py state` was turned down, because `state` doesn't say that a worker waiting for its controller has ended its turn. |
| A command is read once more as the shell reads it, where a check would take for text something the shell runs (new) | issues #374 and #373 | A write to a control file or a read of a secret file got past behind a heredoc delimiter with a carriage return or another odd white space, an opener the shell starts no heredoc for, or an odd quote in a comment or a note. Each check cut the text with one of several readers, and each reader took a little more for quoted text than the shell does. Correcting them one by one would have let through some commands they refuse today, and would have left the next reader wrong. So the text is written out once in a form every reader takes the way bash and zsh do, and the checks run on it as well. They run on the text as written first, so the new reading can only add a refusal. It is made only when a separator the shell acts on was hidden or a heredoc was found that the shell doesn't start, so an ordinary command is still read once. A `git commit` that takes its message from a secret file, or prints the diff of one, is refused by the check for reads, since the content ends up in the history or on the screen. |
| `event.py report` shows what each run still needed of its owner: stops, messages per merged item and what each stop asked (new) | issue #328 | The aim is a run that needs its owner only at the start, and the report counted only the asks a session wrote as blocks. The proven practice has no such measure. The numbers come from the register, the phase log and the prompts the hook already records, so nothing new is written. They are of the whole run, since a stop has no reliable time in the register once its row is edited. A move to `Owner review` counts only when the item was still there more than 1 minute later: with a standing yes the move in and the move out are recorded together and nobody waited. A session counts its prompts from a person or the ones its close tagged, whichever are more, since the opening message often comes before the record exists. A number that its records cannot give reads "not recorded" with the reason, as a zero would read as a run that needed nobody. A session with no prompt on record, and a merged item with no session, are said beside the count and do not stop it: a worker whose only prompt came before its record was opened looks the same. |
| A controller's "Needs you: nothing" is sent back once while an item could start and no worker is at work (new) | issue #326 | A run can stand still while its controller reports that nothing is needed, and the owner has no reason to look. The proven practice asked for the block and did not compare it with the records. The `needs-you` check already sends a controller's turn back once, so it does this too, with no new hook or setting. It names an item only when the checks `run.py dispatch` makes on the records, called and not copied, let it start. It reads records only and never asks the runtime for its sessions, since it runs in every turn: a dead worker still counts as at work, and `run.py state` tells that. An answer that starts with "nothing" counts as nothing, whatever follows, unless it asks or has a word that says what holds the run: a wrong send-back costs one turn, and only while the run stands still. A record with a line `run.py` did not write lets the turn through, since the line may be the one that says an item waits. |
| A run tells its owner of each merge in one line, and sends that line itself (new) | issue #326 | The owner had to ask for the status to learn that something merged. In the proven practice the controller wrote such messages when it thought of it. The script that records the move prints the line, so it can't be forgotten, and sends it through `ask notify` after everything else is written and printed. The mark is made before the send: a notice that is lost costs less than one sent twice, and the line is in the session anyway. A pattern of the team's on `ask notify` stops the send, whatever yes is on record: a yes is given to a command a person saw. `publish` has no such check for its questions, so there was none to copy. An item sent back and merged again is told again. |
| `run.py wait` ends once with a line when a run stands still (new) | issue #326 | A run with an item to start and nobody working waited for as long as nobody looked, and the check at the end of a turn sees only a controller that still answers. `wait` already runs in the background and its end wakes the controller, so no hook or timer was added. A stall is known by the text of the run's records and not by the files' times, since a sync gives a file a new time without a change. The time of the first look at that text is kept, and pulled back when the clock was set back. A stall is told once on each machine, as the mark isn't shared. The 30 minutes come from the issue. When no mark can be kept, no stall is told, as each new `wait` would end at once for the same one. While a usage limit holds the controller or a worker, a stall waits as the minutes of `wait` do. |
| A fact about a code repository goes in the workspace's memory, not in the repository (new) | owner, 2026-12-25, issue #399 | The proven practice rules out an assistant's per-machine store and says nothing about code repositories. A person's general instructions asked for a memory file in each repository, so a session put its lasting facts there, where no later session of the workspace reads them. It stands in the seed of `AGENTS.md` and not in the constitution, so a team can leave it out; issue #401 made that a choice at setup. It stays text: a hook can't tell a memory file from a document of the repository. |
| A person's answer to a readiness question is kept in `memory/shared/decisions.md`, and no later run asks it again (new) | issue #322 | An answer stood only in the record of the run that asked, so the next run asked it once more. The readiness skill reads the file and writes it, and no script or hook checks an entry. Only a person's own answer is kept: a default they let pass may only mean that they didn't look. A kept decision opens no gate, since a grant already does that with an approver, a scope and a check, so the file is no control file and needs no yes to change. Nor does it settle a question about money, something irreversible, production data or an outside party's cost: the right answer there can differ each time, so it is asked each time. Which component owns, serves or reads something is kept. A replaced answer stays with its date, unlike other memory, because an earlier run cites it. The heading names the subject and the question has its own line, since the health check takes a heading with a word such as enabled for a claim about a live system. The run's record cites what it used under a heading of its own, which `event.py report` counts and dispatch does not read. A record without that heading reads "not recorded" and not 0. The report doesn't check that a cited entry exists. |
| An agent's stop that runs at once asks only its own record of launches, and one that had to wait asks who else started a worker on the item (new) | issue #406 | The check that keeps two launchers off one folder also stood before a stop, and a worker can write what it reads, so a worker could keep itself running. A stop that waited comes after others could take the item, and the stop program knows only the item, so without that check it could end their worker. Keeping the item from others until the stop is done was tried and left out: an item whose checkout was gone stayed held for good. The late stop runs on the agent's own note that it waits, since the record of launches no longer names the item. The cost: a worker can still block its own late stop, and another item's with a readable row it forges in its own folder, and a person is told once; and a late stop on an item another agent or a run worked on before is left to a person. Two copies on one machine don't see each other's record, as before. |
| Calls of `run.py` that write one run's records at once wait for each other (new) | issue #405 | Two such calls each read the three files, changed them and wrote them back, so one change was gone, and its call said that the files were written. The proven practice has one controller and no guard, but a controller can send two calls in one answer. One lock per run now covers the read, the change, the save and the commit. The system frees it with the process, so no one has to clean up after a dead call. What is slow comes first: the tracker, the code host, the publish program and the session list are asked, then the lock is taken, the records are read again and only what still holds is written. A call waits 10 seconds, longer than several commits take, and is then refused before it writes. Where no lock can be made the call goes on and says so, as `sync.py` does: a refusal would stop a team on such a file system from working at all, and one call at a time is safe there. The lock is on this machine only, and between two copies git's merge decides, as before. |
| A run's three files are each replaced as a whole, what holds an item first and what frees one last (new) | issue #410 | A call killed while it saved left an empty or short file, and the next call committed that. The proven practice has no guard here. `write_record` also replaces a file, but it gives it the rights 0600, puts a new file in place of a link, says only that it failed, and a dead call's leftover beside the file could be committed. So these files have a writer of their own, and the other callers of `write_record` keep theirs. The new text waits in a folder beside the file, as a rename needs one file system, with an ignore file in it, as a team's own ignore file would not know the name. No fixed order of the three fits every batch: with the log first, a dead call leaves an item parked before its blocker is there, and with the blockers first, one that clears a blocker and abandons its item leaves it parked with nothing open. Either could then be dispatched. So the save writes what holds an item, then the log, then what frees one, and writes a file twice only when the batch does both to it. That costs one more rename and no second commit. |
| A line of a note that would list the environment does not count for the secret-read check (new) | issue #416 | A page or a script with `set` or `export` alone on a line was refused when `cat` wrote it from a quoted heredoc, though the shell runs nothing of such a text. The forms are those of issue #366, none added, so a text for a shell, one the shell expands and one written and run in the same call are refused as before. Only the whole call can have such a form: a script handed to a shell may look like a note while the rest of the call runs what it writes. So a listing counts in every second reading of a call, which keeps some false refusals, for example a text that leaves a quote open with a line after the note, or one that holds a heredoc itself. The listing alone is left out: a variable named as a secret in the text is still refused. Piping such a call into `mask.py`, as the refusal said, was refused again, since the pipe is no listed form, so the refusal of a listing in a call with a heredoc also names the file tool. |
| A secret file's name in a note is left out only when the whole call is a note (new) | issue #418 | The check reads a call it could misread a second time, and that reading can be a part of the call. A script handed to a shell could then look like a note while the rest of the call ran what it wrote, and the file was printed. It is the rule a listing has since issue #416, with one difference: in a call that is a note as a whole, a name is left out of the second readings too, so a note with an open quote in its text passes as before. The price is a refusal of some harmless calls: a note that names such a file beside a comment that holds a quote, or in a script with such a comment that is handed to a shell. |
| One written grant lets a run's controller merge finished work on proof, without a typed yes each time (new) | issue #325, owner decision 2026-12-25 | In the proven practice a person merges, or types a yes for each merge, so finished work waited for its owner every time. The owner set five limits: one run, its repositories, at most 14 days and a number of merges; proof at the newest commit for each merge, the review included; a typed yes for control files, Red items, an owner's validation, migrations, production data and a merge that releases; what cannot be read counts as missing; and an end as soon as the entry is removed. Two answers no script can know, where the data steps are and whether a merge releases, stand in the entry, so its approver gives them. A migration needs no typed yes while the product holds no production data (owner decision 2026-12-25): the approver then writes `Data-paths: none`, and writes the paths once there is such data. The entry ends after 14 days at most, so the answer is given anew, and no script checks it. A path that matches no file on the main branch of any repository in scope opens nothing, because a missing comma or a typing mistake would protect nothing without a word; asking for a match in every repository would refuse a folder that only one of them has. The changed files are read by git, from the commit the code host compares against and from where the item left main, as origin has main at that moment. The slot's diff names no commit and may be cut off, a worker can move the clone's branches, and a base alone can hide what main took back. The status row is read once for all the proof, since two reads can be of two commits. A QA pass at an older commit counts while the item's own change is the same, as `confirm` has it. The owner's validation counts only at the commit that is merged, so the gate hook now records a commit the owner's words name; words without one are recorded as before and are not refused. A team that validates types one yes for each item instead of two. Any name with a dot in front needs the yes, but for three harmless ones, because a list of tools' instruction and build files is never complete. The cost is a yes for some harmless changes. A use is written before the merge, so a failed merge counts: the other order would let a killed call go over the number. The controller is known by the ledger it holds open, which a person's other session could open too. Two copies that have not synced count apart, since a count all copies share before each merge would need a push first. |
| A commit in a yes counts only as `<action> ... <review> at <commit>`, in the sentence with the yes (new) | issue #325 | The whole message was searched for the head commit, so a yes at an old commit passed when the message also said that the new one was unread, and so did a quoted line and the commit of another review. One rule a person can remember was chosen over a reader of free sentences, whose every word list is a place for the next hole. A person who writes it another way loses one message, since the refusal gives the words. |
| The publishing scan allows one line, the maker's name in the home page's footer (new) | owner, 2026-12-25 | The scan refuses a listed name in every file, and the owner chose to be named on the home page. The scan holds the hash of that line, so any change to the line, and the name in any other place, is still refused. Taking the name off the list was turned down: nothing would then stop it in another file. A search that fails is no longer reported as clean. |
| A team chooses at setup where facts about a code repository are kept (new) | issue #401 | The proven practice doesn't say, and since issue #399 the workspace was the only place, though some teams keep memory inside each repository. The choice stands in the first paragraph under "Memory" in the workspace's `AGENTS.md`, and setup writes one of two texts there. A setting in `workspace.yaml` was left out: a session loads `AGENTS.md` at every start and not the settings, so a second place could only disagree with it. The default text is unchanged, so a workspace that exists has nothing to take over, and one without the paragraph stays as it is. No script or hook checks where a fact goes, for the reason under issue #399. Setup writes the choice only into a new `AGENTS.md`, and the summary says that one already in the folder, or taken over from the shared repository, keeps its own text, which decides instead. It doesn't read such a file, since three reviews found a gap each time in telling what a file already there says. A fact that could be either goes in the workspace, since the repository may have more readers. The comparison with a person's own instructions is a step of the setup skill, as no script can tell whether two texts contradict each other, and those files are the person's to change. |
| A typed yes opens its sentence, and a question, an exception or a shown text is never one (new, stricter than the proven practice) | security assessment of 0.18.0 | Some texts that were not an agreement could be read as one. A longer list of refusals alone was turned down: no list names every refusal, so what counts as a yes was narrowed to a few openings and everything else opens nothing. A fixed phrase as the only yes was turned down for now: it is safer still, but people answer several points in one message. The cost is one more ask for a yes said in the middle of a sentence. The time to read one message grows in line with its length, since the gate hook lets a call through when it runs out of time. A limit on the total over a whole session was left for later |
| The hooks write their own compiled files, beside the scripts, with a check over source, path and code (new) | issue #440 | Each tool call compiled every module again: 438 ms for its two hooks, against 279 ms with the files. The proven practice's hooks are small and never needed this. The hook that compiles a module anyway writes the result, so there is no step at install, at a session start or after a reload, and that call takes about 10 ms longer. Dropping `-B` was turned down: Python's own files are checked by time and size, and one cut off halfway ends the import with an error, so the gate would let the call through. Python's files checked by content have that second fault too, for every script that reads them. So the files have a name only the hooks open, and one check covers the whole file: two writers or a killed one need no lock and no second file. The part that does this only saves time, so a hook goes on without it when it can't be loaded. `hooks.py` itself is still compiled on each call, about 25 ms. A session keeps the old hook commands until it is reloaded, also after a move back to an older version, so another file to start from could be missing there, and Python's exit code for a missing script reads as a refusal. |
| `.claude/settings.local.json`, `.mcp.json`, `.claude/launch.json`, `.claude/commands/` and `.claude/workflows/` are control files (new, stricter than the proven practice) | security assessment of 0.18.0 | The runtime can start programs from each of them, and they could be written and shared without a yes, while `.claude/settings.json` waited for one. The local settings file had been left out without a written reason. Leaving it to each team's ignore rules was turned down: a session can add an ignored file to a commit. The runtime's own writes to that file, such as a permission a person allows for good, run no tool, so they ask for nothing more; only a session's write and a push to the team branch do. |
| `CLAUDE.local.md`, `.claude/CLAUDE.md`, `.claude/rules/` and `.claude/output-styles/` are control files (new, stricter than the proven practice) | owner decision 2026-12-26 | The runtime follows them as it follows `CLAUDE.md`, which has waited for a yes since issue #209, so a session could write its instructions there instead. As with that file, a code repository's own ones are ordinary files to the file tool and give an item no `agent-controls` answer. What a shared folder's journal took from sessions of 0.18.1 or earlier stays valid, or every team that used these files would have a failing health check after the upgrade. |
| A shell write that names `.mcp.json`, `.claude/rules/` or another file of that kind waits in a code repository too, and a refusal for one such file points to the file tool (new) | security review of this change | The file tool names one path, so it tells a code repository's file from the workspace's. A hook reads only the text of a shell command: a reading that let through what looked like another folder's file was built and passed in many ordinary ways, and was taken out. The price is that a session in a code repository writes these files with the file tool. |
| When the push check asks `sync.py` for a yes that names a commit, the sync names the commit in the person's own copy and lists the steps to share it with a plain push (new) | issue #444 | The sync writes each commit again under a new id, so the yes never covered what the next sync pushed, and the refusal named another commit each time. The proven practice has no such yes. Letting the yes cover a replayed commit, by its content, patch or message, was turned down: it would widen what an approval covers. The steps appear only for a replay made in one call that nobody touched. A folder where someone settled a conflict or made a commit can hold work that no commit of the branch has, so there the refusal keeps the folder's own ids and says how `--continue` shares them. A refusal for any other reason reads as before. |
| Masking finds more kinds of secret, and what a newer rule finds is only added to what the older ones hide (new) | security assessment of 0.18.0 | When unsure it masks, as decided for 0.7.1, so more ordinary text goes too, code included. The newer rules read the original text and their finds are laid over the older rules' result. Running them one after the other was built and turned down: a rule that took a label away kept the next one from seeing its value. Reading YAML and XML with a parser was turned down: a report or a printed file is often cut, numbered or a diff, which no parser reads. |
| The level of a card's security planning comes from fixed words in its record, and a public endpoint makes it full (new) | issue #436, owner decision 2026-12-27 | The proven practice asks for a misuse table and leaves its depth to the author. The owner wanted a fixed rule to choose between a light and a full check. Reading the areas from the card's own words was measured and turned down: in one team's records, 5 of the 8 cards with a plan about keeping customers apart held none of the words, and the other 3 only unrelated ones. Taking the review pass's words from the changed code was turned down too: they were in 124 of that team's 132 merges with code, so they separate nothing. Whether an endpoint is public can't be read from the code in general, so the author says it. The author can say it wrong: see the next row. |
| The push log names endpoints a change adds or changes that the card's record does not mention (new) | issue #436 | The level rests on what the author wrote, so the code has to be asked too. The push check already reads the added lines for stubs, so this costs no second reading. On one team's 146 merges every one of the 98 lines found declared an endpoint, and the count on its main branch is close to its own API description (95 found, 91 described). The search runs last and for 0.3 seconds, since a large push that ran the check out of time was refused; it did not finish on 2 of the 146, and then says so. It only logs: a new check blocks nothing before it has shown its worth in a trial. Whether an endpoint is really closed to a caller who is not signed in is left to the check before release, which has to try it. |
| What a hook answers never depends on its own notes, and a line goes only into a plain file with one name (new) | review of 0.20.0 | A check that ended on its own bookkeeping gave no answer, and the call then passed. So a note is replaced whole and a failure to write it is no error, while a yes has to be on record before it opens anything. Refusing a ledger that has a second name was built and turned down: it stopped people whose backup tool makes such names, so the ledger gets a file of its own instead, within two seconds per hook. Doing the same for the logs was built and turned down: a check then waited for its own log until its time was spent, so a log with a second name goes without the line. The validation sheet is drafted before the batch is saved and put in place after it, so a refused batch changes nothing. The notes that a slot posts moved from `.trampo/state/` to `.trampo/agents/`, because a worker can write the first and could change the text before it was posted. |
| A merge under a grant and the QA comparison read commits from a copy whose objects git named by content (new) | follow-up to issues #325 and #369 | Git reads an object from a clone without comparing it with its name, and the answer has to be about the commit the code host names. Git compares when it takes objects in, so the needed ones are packed from the clone into an empty repository and read there: all commits, the folders of the compared commits, and the content of a file only where two are compared. Checking each object in Python would have needed merge bases, renames and hunks written again, and a check of the whole clone would read every object it holds. The copy lies in the proof folder, which no worker's sandbox lets it write. Under a grant the main branch is the one origin names, which that path reads anyway. The `base` of the status row was turned down for this: a code host may keep the one from when the request was opened, and an ordinary merge of main would then look like a difference. A plain `confirm` reads the main branch of the clone as before, with no call to origin. |
| A coordinator lists every session of a workspace on one machine, and keeps only small things itself (new) | issue #398, owner | The proven practice has one controller per run and no view over several. A controller closed by accident was noticed late, because its workers ran on. The facts are recorded already, so the part adds a view and no record: a status each controller writes would be a copy that goes stale. It never calls `run.py state`, which records merges and tells them. A worker gets no line to open it, judged by the marks the hooks write and the bindings dispatch writes, where no worker can write, and by the folder its transcript is in. A session in the background gets none either, since its settings are not on record. A pointer and a ledger can be written by a worker, so a line also needs the words `opened <ledger id>` in the session's own transcript, searched as bytes for at most 2 seconds. Reading the whole transcript was turned down as too slow. What a coordinator keeps itself is text only, as it is for a controller: no hook checks it. Up to 0.24.0 the text said that it does no work itself. By the owner's rule in #398 it keeps small things such as triage, and work on a product still goes to a controller. |
| The coordinator lists every open ask once, from the `block` lines the ledgers already hold (new) | issue #398, owner | A person with several controllers got the same ask twice or missed one. The `block` line is the one register, so there is no new record: the id is a hash of the ledger, the time and the words, and what was told stands in the Log of the coordinator's own record. A changed ask must be heard again, so it has a new id. The coordinator answers only what needs no person, and its answer is a message that opens no gate. The session that asked clears its line, since only that session knows whether the answer is enough. An ask made only in chat isn't in the list: for a run the stop hook notices it, see the next row. |
| The stop hook compares a controller's "Needs you" with its open `block` lines, and hands a new ask on as a sign (new) | issue #458 | An ask that stood only in the chat was in no list, and nothing noticed. The check reads one thing from the text, whether it begins with "nothing" (or "none") or says only that, and one from the ledger, whether an ask is open. Counting the points of the text was built and turned down: options, yes and no bullets and remarks counted as asks. So an ask behind "nothing ..." or a second one beside a recorded one isn't noticed, which is the smaller harm. A `clear` that matched nothing was recorded silently, so a settled ask stayed open: it now names a key and is refused when nothing matches. The sign is no second register: neither list counts it. It stands in the proof folder, because a worker can write the rest of `.trampo/state/`. It holds the keys and words of the ledger's open lines, so other words for the same ask wake nobody, and the watch compares keys, since a time misses a sign that is written late. A lock as the mark of a running watch was turned down: a worker that may read the file can hold a lock on it. A message from the hook into the other session was turned down, because the runtime doesn't document its format. The watch ends and is started again, because the end of a background command is what wakes a session, and so there is no daemon and no timer. |
| A register row is one stop, an owner written `outside: <name>` is one only with an `ask`, and a worker's own tagged touches are not a person's messages (new) | issue #459 | The report counted waits that were none, so a run could miss its target on paper only. One ask that names two items stops the person once. The register had no way to say that an owner is neither a person nor an agent, so one fixed form says it, and any other wording counts as a person: too high a count is seen and questioned, too low a one is not. `by: agent` can't tell a worker's touch from a person's, since the close of a person's session writes it too. Leaving out every session whose prompts on record came from elsewhere was turned down: a person's first prompt often comes before the record opens, and a controller then hears only from its workers. So the session must be an item's, hold a prompt from another session and none from a person, and have `bound` naming an item wherever it stands. A `parent` proves nothing, as a person can give one, and neither does a ledger with no `bound`: such a worker may count too many. An outside owner that names an approver, or a person who owns another row, counts as that person. An edit that gives a row another ask is refused, since a row holds one ask and the edit dropped it silently. |
| Before a run the person chooses who starts the workers: they allow it in their own settings or type each start line (new) | issue #462 | In a pilot run the runtime's own permission check refused the controller's starts, and each worker waited for its owner. Allowing is recommended, because otherwise every start waits for the person. The setting goes in the person's own file for the workspace, `.claude/settings.local.json`, since the user-wide one also covers folders without Trampo. The seed's `.gitignore` names that file, because a sync that carried it waited for an approver's yes; git still shows a change to one it already tracks. With `storage: files` one folder serves everyone, so there the person types the lines. With `gate: block`, Trampo refuses a background start typed plainly in a session of this workspace when dispatch did not print it. It does not see one inside `bash -c`, `eval`, a script or a variable, nor `claude -p`, and it stops nothing outside the workspace or with `gate: log` or `gate: off`. With no answer the person types the lines, because no session may change that setting. The docs show no example rule: the runtime's documentation gives the form of a rule but does not say that one matches the whole printed line, and a rule wide enough to be sure would open more than the start of workers. |
| The team branch is known from outside the checkout, and a push to a branch that names itself the team branch is checked (new, stricter than the proven practice) | security assessment of 0.20.2 | Whose rules count was read from the team's branch, and which branch that is from the checkout, so a line in a file decided what the file may not decide. Now the name is kept per clone in the machine's config folder, where no worker's sandbox writes, and comes from origin: its main branch, or the branch that one names when it says the same. The git folder was turned down as the place, since a worker in a clone writes there. Asking origin at each call was turned down for its time: reading the kept name starts no program. The name moves only by the `branch:` line in the copy the team agreed on, which takes an approver's yes at the push, so a change needs no step on each machine. An approver's yes in a session to write the kept name was turned down, as each clone would need one. Where origin does not settle it, a person types the name in their own terminal: between two branches that name themselves nothing is guessed, and the checked-out one is never taken. When the name cannot be told the checkout is not asked: no approver counts, only what holds an action back does, and the push check refuses. `storage:` is closed the same way, since `files` made the hooks read the checkout. A merge under a grant used a check of its own for this and now uses the same one. |
| The gate refuses commands and writes while a file it relies on is there and can't be read, or the known workspace is gone (new, stricter than the proven practice) | security assessment of 0.20.2 | A check that throws is skipped, and nearly every check reads the same settings, so one file that can't be read switched them all off and nobody was told. One question about the state is asked before the checks, whatever caused it: reading commands for the cause would never be complete. A missing file is ordinary, since a new workspace has no grants, slots or bridge records, so only `workspace.yaml` and the folder count as gone, and only where the session's record or a binding names them. Whether a person or a session moved the folder can't be told, so the old session refuses, except inside a workspace that stood before it, and a new one works. Reading goes on, so that the assistant can still say what it finds. Going on with the rules last read was turned down: a copy the session can reach is one more file to protect. A second look after a tenth of a second spares a sync that is putting a file back. |
| The gate refuses the plain commands and file writes that take away the machine's records of sessions and workers or the bridge's folder (new, stricter than the proven practice) | security assessment of 0.20.2 | The gate finds the workspace of a session in another folder by its record, and an approver's no from the bridge in its folder. With either away it can't tell a loss from a new machine, so the state alone can't decide, and the act is refused instead. The way control files are already read is used, with no new reading of shell text. No yes opens it, since nothing a session does needs it. |
| A gate that ran out of time refuses the call, and a second process keeps the time (new, stricter than the proven practice) | maintenance of 0.20.1, the owner decided on 2026-12-28 that it refuses | The runtime ends a slow hook and runs the call, and the ended hook can tell nobody. A limit by signal alone was turned down: a signal waits for a long call into C, and does not cover the imports. So the process the runtime waits for only keeps the time, and a second one does the check, at about 9 ms more per call. "Every hook lets a call through when it cannot tell" was chosen because refusing stopped whole sittings. This differs: the answer comes back when the call is run again, and an ordinary large ledger no longer reaches the limit, since a check reads only the lines it needs. Reading only the start of a ledger was built and turned down: a subject further on was missed, and a gate opened. `Read` and `Grep` still go through, so a session can look for the cause. One constant, `AT_THE_LIMIT` in `core/scripts/intime.py`, turns it back. A longer limit in `hooks.json` was left alone: it would help a machine that is slow to start Python, and make each call that reaches it wait longer. |
| Three rules for a fix round came in 0.21.0 and went out again; the card mode asks "what does this fix break?" of a fix, as before (new, removed) | issue #456, by its own rule | The proven practice asks what a fix breaks and does not say how to show it. In this product's own reviews of items with four or more rounds, 18 of 36 late fixes changed mostly lines written after the first review. So a fix ran the reviewer's cases on both heads, built nothing no finding asked for, and stopped patching after a second fix of its own fault. The rules were to go out again if they made nothing better. Of the first ten changes that a first review sent back afterwards, six needed a third round; before, 12 of 20 on record did. None needed more than four rounds, where four had needed eight or more, which the owner's yes for a fourth round may explain, so that rule stays. The "review:" line of `event.py report` for the pilot, taken for the time before the upgrade, says median 0 and most 1 over three items |
| A message typed during a turn takes its origin from its own attachment line, and each message counts once (new) | issue #460 | The runtime stores it with no prompt id, so the id led to the wrong line. It is found by its words, of which the hook hands on only a hash, by a pipe since any account can read a command line, because several messages can be delivered together. Without words the origin is taken only where all attachments agree. The hook's input for such a message was never captured, so both the running turn's id and a new one are read. The marks of what was counted stay on this machine, and when they can't be kept, or the same words may have been typed twice, the message is counted, since a touch too many shows in the report and a lost one does not |
| A worker resumed without its start settings is told to look and stop (new) | issue #463 | By the runtime's documentation a plain resume does not bring back the settings file, the added folders, the plugin folder or the refused tools, and the session went on as if it were still the same worker. The hooks' own mark names the session and the missing `TRAMPO_WORKER` points to the loss, so one small step on resume says it. The message asks for one look first, because the runtime's documentation does not say whether a worker it brings back itself has that variable before the hook runs. It tells and refuses nothing, as a person may have a reason to look into that session. |
| `cut`, a `grep` that reads the pipe and an `echo` of plain words may stand beside a search with an `--include`, and `'process\.env'` in a search pattern names no file (new) | issue #465 | These were the most frequent false refusals in one workspace. The list stays one of what is safe: each form is spelled whole, with no file of its own and nothing for the shell to work out, and any other word on the line leaves the search refused. The pattern counts as a word in code only when every path of the search is a plain name. The refusal says when an `--include` counts and gives no diagnosis of the line, since one was sometimes wrong. |
| A session's own record in the machine's config folder that is over 64 KB or no plain file refuses shell commands and writes (new, stricter than the proven practice) | maintenance of 0.20.2, the owner sees it before the release | The record says which workspace a session belongs to, and the hooks write one short line or a small JSON text there. One of another size or kind was made by something else, and what the session belongs to is then not known. "Every hook lets a call through when it cannot tell" still holds for a record that is missing, can't be looked at or is broken at an ordinary size, since those happen by themselves. Kept narrow: only this session's record in `sittings` and `pinned`, and the binding of the checkout the call is made in, never another session's or one of a folder above it, since a bad one for the home folder would stop every session of the machine. `Read` and `Grep` go through, as at the time limit. Writing the record anew from inside the workspace was turned down: it would take away what a person should look at. |
| A yes for a file in a control folder opens that one file (new, stricter than before) | maintenance after 0.20.2, the owner sees the stricter rule before the release | The key was the folder (`slots/`), so what a person read in the ask and what the gate opened were two sizes. The key is now the file's path at the gate and at the push check. Letting a yes that names the folder open all of it was turned down: such a yes does not show which files it is for, and one yes may name several files. A command whose target can't be told to be one plain path is refused with how to write it, since a guess would open the wrong file. A skill stays one subject, because a person approves a skill with its files as one proposal. Records of older versions keep the folder as their key and are read as before |
| A yes opens one gate for each subject it names (new, stricter than before) | maintenance after 0.20.2, the owner sees the stricter rule before the release | A person who says yes has one action in mind, and a yes held for its subject whatever the gate. The first gate that uses it is now recorded, and another one asks again. Reading from the words which gate a yes means was turned down, since a wrong guess opens a gate: only a gate's full name counts as naming it. Binding a yes to one command was built and set aside: it asked about twice as often in a day's work, and needed a code in the line to type. So the same gate still opens again on the same subject. Closing without QA and owner validation need their word, because each stands in for a check nobody else makes. Records of older versions carry no mark and are read as before |
| The owner's yes names the item when it has no review request, and every move past Owner review asks for it (new) | issue #461 | An item that ends with nothing to merge had no yes that could count. The yes goes through the same gate and the same reading, so there is no second way to approve. It ends when the item gets a review request, since the owner then has something else to look at. The run ledger keeps when the item came in or last lost its request, and only a yes typed after that counts, so neither an old run nor a request taken away brings an old yes back. This run's ledger says which request counts, and another run holds the item only while it goes on: letting the ledgers of all runs decide together left an item stuck on the request of a run that had ended. The words for an item are read as a whole sentence with its exact name, so names that hold each other or differ in case are told apart, and a request named like an item also needs its commit. Reading from the phase log whether an item shared code was tried and turned down: the log can't show a request that was taken away in an older version or in another run, so the owner's yes for the item vouches for it. A merge on the code host is a fact and not a claim, so it is recorded from what the code host reports, with the missing yes in the reason. Released and Done stay a claim and ask. Letting `run.py write` record a merge on its word was turned down, as nobody could tell it from a merge that never was. |
| A failed check is told to the person, and the check for secrets, the ledger, control files or a gated action refuses when it fails (new, stricter than the proven practice) | the owner's decision, 2026-12-28 | "Every hook lets a call through when it cannot tell" was chosen because failing closed had stopped whole sittings. It also made each later slip in a check a silent gap, and one check failed thousands of times in a pilot with nobody told. So a shell command or a write is refused where the check guards something that can't be taken back, and any other check still lets the call through. Reading and searching go on, and the refusal alone holds the way out, since a broken install can't be repaired by the session it stops. A failure of the whole gate takes the way of the time limit, because it can't say what it lets through. The failures are counted in the machine's config folder and not in the workspace, so that one outside a workspace is told too. A failed lookup of the workspace doesn't refuse: a folder that can't be read is no fault of Trampo |
| A recorded yes is tied to its message wherever it opens something, by one rule (new, stricter than the proven practice) | maintenance of 0.20.2, the owner sees it before the release | Until now only the push check and the journal compared an approve line with the message it points to; a merge, an owner's validation, a close without QA and a gated slot call took the line at its word, so that a merge also ran on a machine without the transcript. Now such a line counts when a transcript of its sitting here holds a typed message with its text and time that says yes to its subject, or when no such transcript is here and the line is in the team's shared copy or on `storage: files`. Refusing each line without a transcript was turned down: a yes typed on another machine is honest work. The transcript is looked for by its sitting's name in every project folder, since a workspace moves and a session can begin elsewhere, and the message's own session id is not compared, since a forked session may carry the old one. Only the lines that hold the message's time are parsed, so a transcript of 75 MB costs about 20 ms for each yes. The push check stays as strict as it was. A line that carries a commit needs a message that names that act and commit; merge lines have carried one since the first version that wrote them. The folders come from what the runtime told the workspace's hooks, in a list under `.trampo/state/proof/`, since a reader's environment is set by whoever starts it. The transcript path pinned for a sitting was turned down as the source: Trampo's own config folder is also found through the environment. A grant's line is compared with the grants that stand. No released version since 0.5.0 wrote such a line without a hash of the message, so one without it needs the shared copy or a new yes. The rule that one yes opens one gate is asked again of each line, by the function the hook uses, so that a line can't claim a yes given for another act. Which gate a yes opened first is in a record the hook writes once, since a time in the ledger is only what the line says. |
| A call is judged by every workspace it touches, and the list of workspaces a session ran in only grows (new, stricter than the proven practice) | security assessment of 0.20.2 | A workspace is judged by what a call reaches and by what the session worked in, wherever the call runs, so its rules don't end at its folder. Telling a made-up file from a real one by its content was turned down, since a session can write any content. So no file replaces a judge: it can only add one. An exception for a second workspace that stood before the session was built and taken out: links and old folders could bring it about. The price is that a command both gate needs a session in each, or a new session that starts in the second. Only when the recorded folder is gone does another one stand in, and only for calls made inside it: its `workspace.yaml` and `constitution.md` are plain files that didn't change since before the session, by the change time, which a program can't set back. A workspace the call doesn't touch judges only gated commands, its team copy, transcripts and secrets, or a code repository could not change its own `AGENTS.md`. Each word of a command is tried as a path, with no reading of what the shell does with it, since one too many only adds a judge. |
| A command is read a second time with its paths in one short spelling (new) | security assessment of 0.20.3 | The checks look for paths in the text of a command, each with patterns of its own, and a path has many spellings. Adding the spellings to each pattern was turned down: the next pattern would lack them. So the text is put in one spelling in one place, before all checks, and read once more when that changed it. The command as written is read too, so this can only add a refusal, and it costs about 20 ms and only for such a command. The second reading isn't dropped when time runs out: the gate then refuses, as for any check that could not finish. |
| A yes typed in another window opens one refused call once, off by default (new) | issue #398, the owner's decision, 2026-12-28 | A person with several sessions open had to find the window that asks. The proven practice has one session and one keyboard, so it has no way to carry over. Naming one session as the coordinator was turned down: nothing on the machine proves which one is, and a worker can claim it. Instead each refused call gets a line with a random code, so an old, bare or foreign yes can't fit, and no signature is needed. The line names gate, subject and session in words, since a code alone would not show what it opens. Control files, workers and unattended agents stay out: the first decide who decides, and nobody types in the others. A line from the remote control counts by the owner's decision, though whoever holds the unlocked phone or can use the account can send it. A session that goes on with an open ledger writes no start line there, so the hook keeps which session wrote a yes into which ledger |
| Setup gives every new workspace a gate on commands that type into another window (new) | security assessment of 0.21.1 | The runtime records a line typed by a program like a person's, so nothing can be checked afterwards, only the command that sends it. The proven practice has no gate for this. It is an ordinary `gated_commands` entry written by setup and not a check in the hook: a team sees it, can change it and adds its own terminal manager in the same way. The price is that an older workspace gets it only by a person's edit. The pattern holds only the plain forms at the start of a command, short enough to read: a longer one that followed each way around refused ordinary code and commands, took seconds on a long line and still missed forms. Its backstop entry says that the record has none, since a made-up one would hide that. |
| Setup names the control files it finds, and refuses one the summary didn't name (new, stricter than before) | security assessment of 0.20.2 | The founding yes takes over whatever is in the folder, and a slot or a grant there decides what runs and what opens. A person can only agree to what they were told. Refusing every folder that holds such a file was turned down, since a team may bring its own `CLAUDE.md` or slots. A hash of each named file is kept beside the shown summary, so the yes holds for the files as they were then: the summary names them and doesn't print them, to stay short enough to read out. A link where setup writes is refused, since the write would land outside the folder; a link it leaves alone is named with its target. |
| Trampo asks git which pre-push hook it runs, and says so when it isn't its own (new) | security assessment of 0.20.2 | The install put the hook in its place and took that for enough, while an empty `core.hooksPath` made git look elsewhere. Asking git covers each way the setting can come about, where a check for the empty value would cover one. It tells and repairs nothing, because the setting may be a person's choice and may serve other repositories. A missing hook in the right folder is not told by the health check, since a new clone has none until its first session. |
| Setup stops when the first share would remove or replace a shared file the summary didn't name (new, stricter than before) | own finding on 0.18.0 to 0.21.1, and the owner's decision on differing files | The first commit takes the folder as it is, so a file the checkout couldn't write was shared as removed, and a local file replaced the shared one, without a word. Setup compares the two trees, what it is about to share and what the shared branch holds, and not the causes: a link, a closed folder, a name the disk can't hold, two names that differ in letter case, and a staged or committed change all show there. It does so before it writes a control file, since a stop after the commit would leave a commit for the next sync to share. Setup can't know which file the team wants, so a person decides. A control file of the folder is left out, since the summary names it and the yes covers it. A file a person deleted or staged as removed in their clone comes back at the first setup, and only there: a build runs once. A sparse checkout is refused, since setup would take a shared file that isn't on the disk for a missing one and write its own there. |
| Setup refuses another address for a folder that is tied to a shared repository (new) | review of the check above | After a stop the folder holds files and history of the first repository, and a second address would get them. Setup ties the folder to the address before the first file arrives, which also holds after a crash. Cleaning up after a stop was turned down: a crash skips it, and the files that were written would stay. Where there is an `origin`, it alone decides. Without one, any remote with another address stops setup, since git doesn't say which one the files came from; a person takes the other one out. An `origin` a person added by hand to a folder that came from elsewhere isn't seen. |
| A session in a linked worktree puts the push check in for the main folder when there is none (new) | review of the setup checks | Worktrees share one hooks folder, so a clone used only through them had no check. The check names the folder it judges by, and one that named the worktree would refuse every push once that is removed. A check that is there is left alone, so a worktree on another version doesn't replace it. Where the main folder holds no workspace there is no lasting folder to name, so it is told and not installed. |
| An ask for changes to control files gives one exact line to type for all of them (new) | a run whose owner answered "yes for both" | One yes could name several files already, but no ask said so, and an answer that names no file rightly opened nothing. Reading "both" as the files last asked for was turned down: the gate would then guess what the person had seen. So only the printed text changes. The line is put through the gate's own reader for each file before it is shown, since a file name that holds a refusal word refuses the others on its line. It is printed where a controller stands before it asks, `run.py write`, and in the refusals. The controller lists the files in the blocker's record: finding them in its text was tried and turned down, since a file an item's text only mentions got a line to approve, and names in bold or with a line number were missed. A refusal doesn't list the other files the session was refused earlier: no record says which of them still wait, and a line with an old one would ask for more than is needed. |
| A blocker can hold only the merge of its items, by a mark in its status cell (new) | field report on a run | The proven practice's register has one kind of row, and an open one stopped the dispatch, so a missing sign-off for the merge kept an item from being built. A new column was turned down: older versions read a row by its number of cells, and registers of older runs have none. The mark stands where `ask=` stands, which older versions pass over, so they hold the start as before. Only the exact mark in its exact place frees the start, and a note can't pass for it. One that can't be read holds both, since nobody knows what was meant. `run.py merge` asks before it looks for a yes, so it spends none. The slot's own call is left as it was: there an approver decides by typing. A row without the mark still doesn't stop a merge, as before. |
| Before an item of a run with a grant for merging starts, the code-host slot is asked for the list of its verbs (new) | field report on a run, and the review of the first form | `merge` is an optional verb, so a slot without it is no fault, and the run learned it at its first merge, which used up one of the grant's. Calling `merge` to find out was turned down, whatever it is given: asking can merge, since an adapter may fall back to the request at hand. So the slot says what it has through a verb that only reads. The price: an adapter without `steps` gives a line in `run.py state` and a question at readiness, not a refusal, and a listed step may still fail. The line ends with the first merge that went through under a grant, so a working adapter without the verb makes no lasting noise. Counting stays as it was. |
| Trampo's scripts leave out the environment variables that lead git elsewhere, and setting one for them waits for a yes (new, stricter than before) | own finding on 0.22.2 | The gate asked before a `git fetch` with such a setting, and not before a script that makes the same fetch. The variables are taken out where every script loads its shared code, so no single git call can be forgotten. Settings given by number are kept from a list of what is safe, since a list of dangerous ones is never complete. `GIT_DIR` goes too, since every call names its folder; the two git hooks still ask git about the push or commit they run for with the variables git gave them. A person's own `GIT_CONFIG_GLOBAL`, `HOME`, `GIT_SSH_COMMAND` and `GIT_EXEC_PATH` stay, because an ordinary machine needs them, so only the gate asks about them, on a command that sets them. A proxy and an askpass program are not asked about at all. `GIT_INDEX_FILE` stays: git sets it for a commit hook, and it names no shared record. |
| A later no in the session that acts closes a yes from another sitting (stricter than before) | own finding on 0.22.2 | A person tells the session in front of them, whichever window the yes was typed in. The check sits where every reader of an approve line asks, and uses the one function that reads a later no, so what counts as a no is the same everywhere. A `run.py merge` under a grant is left as it was: an entry has a day and no time, so no order between a no and the entry is known, and a short no typed while the assistant works would close every merge of the run. |
| A ceiling on any standing grant is counted (stricter than before) | own finding on 0.22.2 | An approver who writes a number means it, and only a merge was held to it. The approve lines that the gate already writes are the count, so there is no second record; each now carries the entry's id. The slot runner marks a use as taken in `.trampo/state/proof/uses/`, because one recorded use let a script call a slot any number of times. It is counted once to answer and once more under a lock, since calls of one moment would each see the last free use. `5 a day` is refused and not read as 5: the count runs over the grant's whole life, so either reading would be another promise than the one the approver gave. With 20,000 lines in the ledger here and again on the team's branch the gate took about 1.2 s, and 0.4 s without a ceiling, within its 13.5 s. The branch is not fetched for it, unlike for a merge, since the gate answers every command. |
| A shell write through a link of any name counts as a write to the control file it leads to (stricter than before) | own finding on 0.22.2 | The file tool already judged such a write by the file the link leads to, and the protocol said the same of the shell, which looked only at links with the name of an instruction file. The hook now asks the disk where each path leads that a redirect, `tee`, `truncate`, `dd`, `cp` or a download opens. `mv`, `rm`, `ln` and `sed -i` replace the link, so they stay as they were. |
| A dispatched worker doesn't start where the sandbox can't, and the team's settings can't change that (stricter than before) | own finding on 0.22.2 | The sandbox is what limits a worker, and a read worker already had this rule. The team's setting was taken over only when it was on, so a team that never set it had none. |
| One file, `core/releases.json`, says for each version whether it fixes a security problem, gives somebody work and needs a reload (new) | issue #481 | Each upgrade asked for a reload of every session, also when only scripts had changed, so the line said nothing. One file with all versions was taken over one per version, since a session on any version can read what lies between from the newest copy alone. Each entry names the release before it, so a gap shows also to a copy too old to know the versions between. An answer that is missing or `null` reads as unknown, never as no, and so does a file with a row that can't be read. A test works `reload` out again from the files changed since the version before, and sets `person` where the step file holds a step; the rest of `person` and `security` are a person's judgement. A script needs no reload where sessions start through a link, since each hook call starts it from the folder anew. The switch knows the version the link had, not what a session loaded, so it frees only the sessions started or reloaded since. An installed plugin is copied into a folder per version and its open sessions go on with the old one, so there `upgrade.py` asks for the reload each time. The first prompt on the new version doesn't: its hook already runs from the new folder, so either the link moved or somebody reloaded. Its "no" holds for a session started or reloaded on the version before and says so, since a clear or a resume starts a new record while the session keeps older skills. |
| One command fetches a version, compares it with its tag and, after the yes, moves the link (new) | issue #481 | An update took a clone, a list, a line in the settings and a move, and each was a reason to stay on an old version. The yes stays where it was, on `core_version`: that file is a control file, so the gate already asks for an approver's line and keeps the record. A yes of the command's own was turned down, since a script can't see who typed, and an option for it would be one a session sets by itself. So the same command runs twice, and the second moves the link only when the workspace pins that version. The line names every control file the steps touch, so one line is enough. Nothing of the new version runs before the yes: letting it list its own steps was tried and turned down, since that program could change the pin itself. The version in use reads the step files as data, so it can't show a kind of step it doesn't know. It counts those and names their file before the line to type, and a person reads them there: once the pin names the new version, no run lists them. The address is the manifest's, and git runs without its settings files, the `GIT_` and `XDG_` variables and the person's home folder, since each of them can lead elsewhere. The price is that a proxy in git's settings isn't used; one in the environment is. A folder that is there is compared with a fresh fetch and not by its own git, which can be told to hide a change. Compiled files are passed over: refusing them would stop a second workspace from sharing a version in use, and comparing them with the code this Python makes can be fooled. Who can write there can change the version in use too. What it can't show is an honest release, since releases aren't signed. |
| One line says that a newer version is out, once a team switches it on (new) | issue #481 | Only the latest release gets security fixes, and nothing told a team that it runs an older one. It is off by default, since it is the one call Trampo makes that no person starts, and the host sees that a copy asked. The session start only reads a file and sets off the question in a process of its own, so a slow or missing network costs it nothing; asking in the start with a short limit was turned down, because every offline start would pay it. The time of the question is kept before it is asked, so a failed one waits a day too. The file keeps the answers for each version and not the three results, since the version that runs can change after the question, and another workspace of the machine can run another one. It holds only version numbers, the commit of the newest tag, yes, no or unknown and a time, and a file that differs from what the program itself would write is no answer, so no text from outside reaches a session. It keeps the release tags too: when one between the two versions has no answers, a "no" reads as unknown, since it would hide what that release fixed, and a "yes" stands. All answers come from the newest release's own file, and they go when its version or its commit changes: rows kept from an earlier file went on saying "no" after a tag moved or a release was withdrawn. What turns telemetry off stops the question, because a person who was told that nothing is sent has to be able to rely on it, and a person's own `off` counts under the team's `on`, never the other way round. Workers, unattended agents and sessions without permission prompts are left out, because nobody reads the line there. An update by itself was turned down: whoever controls the releases could then change the gates everywhere. |
| An agent's lock is one the system frees, and each tick brings back a worker that is proven dead, once (fix, and new where it parks the item) | a check of the unattended agents on 0.22.2 and 0.23.0 | The lock was a folder, so one killed tick silenced the agent, and its monitor too, for good. A timer's tick never recovered a worker, and a session the runtime listed as working counted as alive with no process behind it. Starting an item twice is worse than not going on, so only proof starts a worker: a process that is gone, one with another start than the recorded one, or a session of an earlier boot. Telling by the age of a lock or of a worker was turned down, since a slow one looks the same. For the same reason recovery no longer starts a new worker for one with no recorded id, which it did when no person had a session open. An item whose worker dies twice waits for a person: a third start mostly repeats what killed the second. A dead worker is resumed only where a fresh one would be started now, so an item a person took over holds no place. Recovery looks at each tick, so running it once per controller start went away. A boot is told by its id and not its time, which moves when the clock is corrected. A lock folder of an earlier version is left to a person: telling from the list of processes whether its tick still runs was built and turned down, since a wrapped command is misread. An old session the runtime starts again late can run beside the resumed one; nothing outside the runtime can rule that out, so it is told and not prevented. |
| A yes for a control file lasts 24 hours, at the gate and at the push check (stricter than before) | own finding on 0.22.2 | One yes covers one commit, so one that no commit cited never ended, and days later it could stand for a change it was not meant for. A yes from another window already lasts that long. Ending a yes when the team's copy of the file has changed was built first and taken out: it refused honest work of two people, and a clock ahead closed the file to every yes. The push check goes by the author's time and not the committer's, since a replay sets the latter anew. |
| An unattended agent sends a worker on after the usage limit that stopped it, and starts nothing before the reset (new) | own finding on 0.24.0 | Such a worker was listed as blocked or done and held its place for good, or was resumed at once into the same limit and parked as dead. In a run the controller sends the worker a message; an agent has no controller, so its tick uses the resume it already has for a dead worker, under the same conditions. A limit is no fault of the worker, so it doesn't use up the one resume after a death. A limit covers the whole account, so a new worker would stop too, and its item would be claimed for nothing. The check stands beside the one for the worker credentials, which all kinds of agent ask before a start, and not in `start`: the review agent reports a refused start as a change not reviewed. Nobody is told, since a limit passes by itself. Three in a row park the item, as in a run, but only after the third reset: the hold on other starts is read from the workers the agent still has, and a parked item is no longer one of them. Parked at once, it would keep its own place under `cap`, but with a higher `cap` the other items would start into the same limit. The resets are kept with the worker's session, since a resume can open a new transcript, where the count would start at one each time. |
| One pause holds every start, by runs and agents alike, in every workspace of an account on a machine (new) | a build request, and the review of its first form | The proven practice pauses one agent, and a run has no pause, so stopping everything, for instance when a shared account runs out, meant knowing every agent and telling every controller. What runs out belongs to the account and not to one workspace, so one file in the account's own folder holds them all. A pause for one workspace was built and turned down: an agent works in its own clone, and the address of a clone's origin doesn't tell which copies belong together, so some were missed and strangers were held. A tracked file was turned down too: an idle agent syncs once an hour, so it would stop late. It is an option, `--all`, and not a name such as `all`, which an agent could have. The agents monitor and the release monitor go on, since they start no worker: one has to say that the pause stands, and silencing the other would hide a bad release. A worker that a usage limit stopped is held too, since sending it on is a start. When a pause ends, its time is kept, because a `wait` that ended for something else meanwhile has moved past the reset and would never name it. A pause that can't be read holds, since a missed start costs less than one somebody had stopped. |
| The card agent stops a worker that runs longer than `worker_hours` and parks its item (new) | owner's request 2026-12-30 | Nothing ended such a worker: the monitor, where a team runs one, only told a person after `stuck_hours`, so one that went round in circles spent money until somebody looked. The review agent already gives up on a worker after `review_minutes`. The time is added up from tick to tick, two intervals at most each, and kept with the worker's session, so there is no new file. Counting from the start by the clock was built and turned down: a laptop that slept overnight, or a long pause, would have ended a worker that had run for minutes. A quiet transcript was turned down as the sign, since a worker in a loop is never quiet. The stop asks what every other stop asks, so it never ends a person's session or one that isn't surely the agent's own. The item is parked and not started again, since a second worker would mostly do the same. The check comes before the resume of dead workers, or one that a person ended after the notice would be resumed with its time anew. It skips a worker that handed over, since finished work is worth more than the limit. A paused agent stops nobody: a person pauses it to work in a session, and the list can't show that. A definition without the line keeps no limit, so an update stops nobody's worker unasked. |
| The card agent's tick makes its worker's worktree and writes its rules, and starts nothing when it can't (new, stricter than before) | own finding on 0.25.0 | The docs said that no worker writes outward state, and their example gave the card agent's worker neither a deny rule nor a fence. The way out they named, the line `run.py dispatch` prints, could not work, since dispatch refuses an item an agent holds. The settings come from the function dispatch uses, so there is no second copy of a rule. The launch program stays the team's, as for a read worker, and Trampo can't check that it runs the line. A binding names the agent and no run, so the start check at the gate still takes no agent's line by hand. A definition without `worktrees:` starts nothing: a guessed folder, or a start with the old rules and a warning, would have left the gap open for every team that doesn't read the notes. The tick asks the origin which branch is main and fetches it, since an old copy would start work on old code. The new branch has no upstream: with main as one, each commit already shared on its branch would count as not shared until it was merged. The binding goes when the item left the agent and nothing is unshared, not when its worker ends, since the next worker goes on in the same checkout. During a wait the unshared commits are not told, for the same reason, until the item is done or given away. What stops the whole agent is a list (definition, team settings, clone, fetch) and other trouble stops its item only, since a worker can write in its checkout's git folder and its record, and could otherwise stop every other item. Not covered: a branch named just `<agent>` stops every new item, each told, since git can make no branch under it, and a run's ledger nobody can read or a locked `telemetry/events` folder stops the others too. The tick deletes no branch, worktree or file in the clone. A clean-up after a failed start was built and taken out: it deleted the branch of a worktree git had left, and followed a link out of the clone. So what a start left half done, or a folder or branch the agent has no record of, holds its item until a person has looked. The lines that person gets rename the folder and the branch: `git branch -d` refuses what is not merged in the clone's own checkout, which the tick never moves, and `git worktree remove` refuses a folder with files, so lines that remove would need force. The cost: folders and branches set aside stay until a person removes them, a finished item that is opened again, or one another agent worked on, waits for a person while its old checkout or branch is there, and a pipe left in the git folder stops all starts until a person removes it. |
| The card agent starts nobody in a checkout whose worker the session list still shows running, or while that list can't be read (new, stricter than before) | review of the change above | An item given away and back, or to a second agent, got a new worker while the old one could still write, as a `stop` program may be missing, wait or say it stopped what it didn't. Before, each worker had whatever checkout the launch program gave it; now the tick gives both the same one, and two workers there lose each other's work. Only this start is stricter. The cost: a session that hangs holds its item until a person ends it, which the notice says how to do. A ledger in the record folder of an item an agent started is no longer read as a run's: its worker writes there, and one unreadable file kept every other item from starting. |
| The sync of a session start has 300 seconds for all it asks of origin (new) | own finding on 0.26.0 | Git has no limit over ssh, so an origin that took the connection and said nothing held the sync and its lock without end, and every other sync of that checkout was refused. The time is that of an unattended agent's whole sync. Only what git asks of origin is cut, with the programs git started for it: a push with the check this machine runs before it, and no other step in the checkout. So what a failed fetch or push already did still holds: the replay and the lock go, and the commits stay on the branch. A sync that a person or a session runs keeps no limit, since somebody sees it wait, and a large first share may need longer. A fetch cut while it moved leaves its unfinished pack (`tmp_pack_*`) in the git folder until git clears it |
| Each mode's text is read from the product, and a workspace's `modes/<name>.md` holds only what the team adds or decides otherwise (new) | own finding on 0.12.0 to 0.27.0 | In the proven practice the team owns the text it works by, since it has only one. As a product, each release asked each team to edit its copy: 21 steps over 14 releases, and a team that skipped them worked by old words that won over the new ones. The team's file is still edited directly and still wins, so what the practice relied on stays. Merging the two texts, or a template with places to fill, was turned down: a session can read two files, and a merge would decide without a person. A skill names both paths, since the runtime fills in the plugin's folder there; the brief of a run's worker gets the full path from the controller, as its other product files do from the skills. A full copy keeps working. `mode_texts.py` tells whose each passage is by short hashes of every passage a release seeded, 16 KB in `core/seeded_passages.json`. That list is closed, since setup copies nothing any more. Whole paragraphs were turned down as the unit: one changed word would have kept a long paragraph of old text, which then wins. A sentence under 40 characters counts only with the one beside it, as the team could have written the same. What the team took out can't be told from what is new, so both are put to a person. Words of the team's around ours can switch ours off, and a script can't read that, so any such place stops the write of that file until the call names it with `--read` and the hash of the text that was shown, so nobody passes a place that came in since. A list alone was turned down: it can be passed over, and a rule that was off would be on again. The price is one repeat for each team with a paragraph in the middle of ours. A file counts as a full copy from 10 passages of ours on, since the shortest text a release seeded has 16. A share of the text was turned down: the first releases' texts hold under a fifth of what those texts hold today. |
| What a failing program of an agent printed stays on the machine, and only that it failed goes out (new, stricter than before) | own finding on 0.27.0 | 0.27.0 held back the words of the card agent's launch program only. Those of a stop, a review's or a finding's start and a replay still went into a notice, onto the change or into the shared log, unmasked, and can hold a login or an order to whoever reads them. One function now takes the output of all of them. A refusal of trust still names the step to do |
| An agent shares a worker's session id only when the runtime's own list shows it or its transcript lies there (new, stricter than before) | own finding on 0.27.0 | Any id-like word a launch program printed went into the shared log, a login too. Telling the two apart by the words around them failed in review: it missed logins and lost real ids. The agent keeps the printed id on its machine, so a list that can't be read for a moment doesn't cost it its worker |
