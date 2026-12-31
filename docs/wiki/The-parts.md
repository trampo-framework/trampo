# The parts

Every part ships in the one `trampo` plugin; a workspace uses the parts its setup chose. Each part lists what it
needs. The source for this page is
`docs/parts.md` and the `module.md` file in each folder under `modules/`.

## What depends on what

The diagram answers: if I install a part, what else must be there? A solid arrow means "needs". A dotted arrow
means "optional, or needed for one feature only".

```mermaid
flowchart TD
  core["core"]
  runbooks["runbooks"]
  planning["planning"]
  practices["practices"]
  adhoc["mode-adhoc"]
  card["mode-card"]
  triage["mode-triage"]
  review["mode-review"]
  run["mode-run"]
  coordinator["mode-coordinator"]
  agents["mode-agents"]
  runbooks --> core
  adhoc --> core
  card --> core
  card --> planning
  card --> practices
  triage --> core
  triage --> planning
  review --> core
  run --> core
  run --> planning
  run --> practices
  run --> card
  coordinator --> core
  agents --> core
  agents --> planning
  agents --> card
  agents --> review
  card --> tracker["tracker slot"]
  review --> codehost["code-host slot"]
  card --> codehost
  run --> ask["ask slot"]
  agents --> ask
  triage -.-> monitoring["monitoring slot"]
  agents -.-> monitoring
  triage -.-> evidence["evidence slot"]
  card -.-> evidence
```

The diagram leaves out some arrows to stay readable. The table is complete.

| Part | Folder | Needs | What it adds |
| --- | --- | --- | --- |
| core | `core/` | nothing | rules, hooks, protocols, setup, session, readiness, the health check, the slot runner, the mock adapters and a findings adapter that reads a sheet |
| runbooks | `modules/runbooks/` | core | system and flow runbooks, the first load from code, replay. No slot, no other mode |
| planning | `modules/planning/` | nothing | write-epic, write-task-description and write-acceptance-criteria, each sized by estimate-story-points: drafts of an epic and its items, a task or bug description, acceptance criteria and a size. Never calls a tracker |
| practices | `modules/practices/` | nothing | reproduce-first, code-principles, watch-change and grill-me |
| mode-adhoc | `modules/mode-adhoc/` | core | a session with a record, for work that is not a card or a triage |
| mode-card | `modules/mode-card/` | core, planning, practices, tracker slot, code-host slot to open and read the review, evidence slot optional | one work item from intake to done |
| mode-triage | `modules/mode-triage/` | core, planning, monitoring and evidence slots optional | alarms and notices, and the support week |
| mode-review | `modules/mode-review/` | core, code-host slot | one change request reviewed read-only, with evidence rules checked in code |
| mode-run | `modules/mode-run/` | core, planning, practices, tracker, ask and code-host slots, mode-card | the controller, which calls the core readiness step before the first dispatch |
| mode-coordinator | `modules/mode-coordinator/` | core | one read-only list of every session of the workspace on this machine: what each does, needs next and waits on, and how to open a closed one again. No slot |
| mode-agents | `modules/mode-agents/` | core, planning, tracker, ask and code-host slots, monitoring for the release monitor, findings and packages optional, mode-card for the card worker, mode-review for the review worker. The review agent's tick lists changes and comments through the code-host slot | card agent, review agent, agents monitor, release monitor, card triage |

Each part declares the slots and verbs it calls in its `module.md`, and setup writes a stub only into the slots the
chosen parts and the core use. The stub answers exit status `3` to every verb, and the assistant then asks
the person to do the step and tell it the result. A team that chose the mock at setup can run a part against the
mock instead. A part never reaches an outside system except through a slot. See [Slots and adapters](Slots-and-adapters.md).

Every part ships in the one `trampo` plugin, at the core's version. Installing it once gives every skill; a
workspace uses the parts its setup chose, listed under `parts:` in `workspace.yaml`: a mode's or the runbooks part's
skill stops, and says the line to add, in a workspace whose list leaves its part out. The health check warns when the list reads differently from what a person meant: written on one line (`parts: [mode-card]`), naming a part this install does not ship (`card` for `mode-card`), or still only the older `modes:`. Planning and practices need nothing: their skills work in any project,
with or without a workspace. They ship only skills a mode calls as a step, so the modes in the diagram that point to
them need them.

## Take only this

Install Trampo once in every case:

```bash
claude plugin marketplace add trampo-framework/trampo
claude plugin install trampo@trampo
```

### Recipe 1: the core alone

You get the rules, the gates, the session record, the ledger, the memory layout, setup and the health check. You
get no mode, so no packaged way of running a kind of work. Open an empty folder, run `/trampo:setup` and choose no
modes. Check with `/trampo:doctor`.

### Recipe 2: the core plus runbooks

You get a place for what the team knows about its systems, and a first load that reads code and documents and
drafts runbooks. It needs no slot and no mode. In an empty folder run `/trampo:setup` and choose only the runbooks part. Then run
`/trampo:first-load`.

What to know before you rely on it:

- The first load reads at a pinned commit and runs nothing against any system.
- A runbook written from reading is a draft. Reading code alone gets things wrong, so every traced step carries a
  stamp until a replay has run it.
- Replay is off by default. It needs a test environment, and turning it on changes `workspace.yaml`, which waits
  for an approver.

More in `modules/runbooks/README.md`.

### Recipe 3: the core plus person-run modes

You get sessions a person runs at the keyboard: ad-hoc work, one work item, and triage. Run `/trampo:setup` and
choose them, then `/trampo:adhoc`, `/trampo:card` or `/trampo:triage`. The card mode uses the tracker slot. Until
the team fills it, the assistant asks the person to do the step and tell it the result, unless the team chose the
mock at setup. The card mode also uses the code-host slot to open and read a review. The review mode needs the
code-host slot.

### Recipe 4: planning or practices alone

Neither part needs the core, a slot or a mode: with the plugin installed, their skills work in any project.
Planning drafts work items and shows them; creating one in a tracker is a person's step. Its house style (item types,
point scale, markup) is a file the project's CLAUDE.md or AGENTS.md names, with a default shipped in the part. More in
`modules/planning/README.md` and `modules/practices/README.md`.

## What a mode is

A mode is a folder with one layout: a manifest (`module.md`), a thin skill, and its working instructions,
`modes/<name>.md`, which every session reads from the product. What the team adds or decides otherwise goes in the
workspace's own `modes/<name>.md`. The team edits that file directly, and it wins. It may be missing. A team can write its own mode: see `docs/writing-a-module.md`.

Next: [Adopting it](Adopting-it.md).
