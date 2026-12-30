<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img alt="Trampo" src="docs/assets/logo.svg" width="320">
  </picture>
</p>

<h1 align="center">Trampo</h1>

<p align="center"><b>A way of working with AI coding agents that your team builds, and keeps, even when people leave.</b></p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-0.27.0-blue">
  <img alt="runs on" src="https://img.shields.io/badge/runs%20on-Claude%20Code-555">
  <img alt="licence" src="https://img.shields.io/badge/licence-Apache--2.0-green">
</p>

<p align="center">
  <a href="https://trampo.dev">Website</a> ·
  <a href="#get-started">Get started</a> ·
  <a href="docs/wiki/Home.md">Wiki</a> ·
  <a href="docs/wiki/How-it-works.md">How it works</a> ·
  <a href="docs/wiki/Measured-results.md">Measured results</a> ·
  <a href="ROADMAP.md">Roadmap</a>
</p>

Trampo is for a tech lead and a team who work with coding agents in Claude Code. It gives them one shared way of
working, kept as plain files in their own git repository: what the agents know about each system, the steps they
follow, the checks they must pass, and the record of every decision. It starts with one project and grows as the
team does. See it in two and a half minutes on [trampo.dev](https://trampo.dev).

## Get started

You need Claude Code, Python 3.12 or later and git 2.31 or later, on macOS or Linux ([what is supported](docs/supported.md)).

Recommended: keep each version in a folder of its own, with a link to the one in use, and start Claude Code with that link.

```bash
version=0.27.0
mkdir -p ~/trampo
git clone --depth 1 --branch "v$version" https://github.com/trampo-framework/trampo ~/trampo/$version
ln -s ~/trampo/$version ~/trampo/current
claude --plugin-dir ~/trampo/current
```

An update then moves the link, and open sessions run the new programs from their next hook call on. The price is the flag at each start: a session
started without it has no Trampo and no gates. [Installing](docs/wiki/Adopting-it.md#installing) says how to leave the flag out. The
normal install needs no flag, but each open session needs a reload after an update:

```bash
claude plugin marketplace add trampo-framework/trampo
claude plugin install trampo@trampo
```

Then, in Claude Code:

1. **Set up.** In an empty folder for the workspace, run `/trampo:setup` and answer **lite** (one person, one
   project). It asks five questions, one at a time: the workspace name, the code repository's folder, the approver
   (you, from your git user name), telemetry and the notice of a newer version (both off unless you say yes). Agree to the summary, and it builds the
   workspace. `/trampo:doctor` should then report 0 failures.
2. **Map your project.** Run `/trampo:first-load` and name the repository. It reads the code, runs nothing, and drafts
   a runbook (a playbook) for each system and each main flow.
3. **Run your first task.** Run `/trampo:card` with a piece of work, for example "run card demo-1". It checks the
   task, asks its questions once, and waits for your yes before it starts.

Next: [Lite setup](docs/wiki/Lite-setup.md) to start alone with one project,
[joining a workspace](docs/wiki/Adopting-it.md#joining-a-workspace-that-is-already-set-up) for a teammate, and
[Adopting it](docs/wiki/Adopting-it.md) for a whole team with the full interview.

https://github.com/user-attachments/assets/f2ca32be-da51-42ff-af6e-063dc7d57224

The intro video, 2 minutes 28 seconds. The full-size file is on the
[video-1 release](https://github.com/trampo-framework/trampo/releases/download/video-1/trampo-intro.mp4), and its
source is in [extras/video/](extras/video/README.md).

## How it works

1. **One person maps how the team works**, usually the tech lead: the systems, the steps, the checks.
2. **The whole team then works through it.** Each piece of work teaches the developer and the agent at the same time.
3. **People give the directions.** An outward or irreversible action waits for an approver's yes. The card agent
   takes only work the colour rules mark Green; the other agents (review, monitors) act only within their approved
   definitions. Work is not done until an independent check passes.
4. **One shared memory, in plain files.** Lessons go into one place, then into runbooks for each system.
5. **It keeps the why.** Each session records its decisions, its findings and every approval, so when someone leaves
   their knowledge stays.

| The problem | What Trampo does |
| --- | --- |
| Agents and people repeat mistakes. | Work runs on runbooks, and every finished piece of work writes what it learned back into them. [Runbooks](modules/runbooks/README.md) |
| The work keeps widening. | Anything found outside the task goes into the known-issues register, and people triage it later. Only something urgent goes to a person at once. [Found on the way](docs/wiki/How-it-works.md#found-on-the-way) |
| Tech debt is invisible. | Every recorded defect has an entry and a decision: for review, accepted, declined or fixed. [Known issues](core/seeds/memory/shared/known-issues.md) |
| Nobody remembers why. | Each session keeps a record of the decisions in the person's words, the findings with evidence and every approval, committed to the team's repository. |
| Nobody knows if the process helps. | Every session is counted in a ledger, each correction becomes a lesson, and a periodic review checks whether a change helped. |

More in [How it works](docs/wiki/How-it-works.md), including the questions a team asks: what happens when someone
leaves, how a project was done a year ago, and who approved a change.

## Measured on the reference system

Measured on the workflow this framework was built from (the reference system): one team, 2 October to 20 November
2026, with the weekly counts running from 5 October to 22 November (ISO weeks 41 to 47). Not measured on Trampo
itself, and with no baseline from before the team adopted the workflow. Absolute counts are left out on purpose.

| Measure | Change |
| --- | --- |
| Runbooks the agents replay, 2 Oct to 20 Nov | 3.9 times (index 100 to 391) |
| Agent coverage: card records whose systems all had a system runbook, 2 Oct against the end of week 47 | about 63% to about 89% |
| Share of card records that cite a runbook, weeks 41 to 43 against weeks 45 to 47 | about 29% to about 45% |
| Done card sessions per ISO week, week 41 to week 47 | 2.8 times (index 100 to 280) |
| Done card sessions with no human turn, weeks 41 to 43 against weeks 45 to 47 | about 42% to about 52% |
| Open dependency upgrade backlog, same scope at the first and last count | 86% smaller (index 100 to 14) |
| Review findings per review, 2 Oct to 20 Nov | flat |
| Median time for an unattended card to reach ready for release, 9 to 20 Nov against the first run | about 2.3 times slower |

A person still reviewed and approved every release. A stricter review raised rework and lead time, and bugs after
release were not measured. Every measure, its caveats and the charts are in
[Measured results](docs/wiki/Measured-results.md), and [How it was built](docs/wiki/How-it-was-built.md) tells how
each practice was kept or dropped on the numbers.

## What ships

Every part ships in the one `trampo` plugin. A workspace turns on the parts it uses in `parts:` in `workspace.yaml`:
setup writes the list. When the list leaves out a mode or the runbooks part, and no listed part depends on it,
that part's skills stop and say how a person turns it on. An empty list, or a workspace with only `modes:`, turns
nothing off. Planning and practices always run.

- [x] **Core**: rules, approval gates, hooks, session record and ledger, memory, setup, health check, retro. [Core rules](core/constitution.md)
- [x] **Runbooks**: system and flow runbooks, a first load from code, replay. [Runbooks](modules/runbooks/README.md)
- [x] **Planning**: an epic and its items, a task or bug description, acceptance criteria and a size. Needs nothing, not even the core. [Planning](modules/planning/README.md)
- [x] **Practices**: reproduce a bug before fixing it, design principles, watch a change after it lands, question a plan. Needs nothing, not even the core. [Practices](modules/practices/README.md)
- [x] **Card mode**: one work item from intake to done, slices built test first, and an independent QA verdict.
- [x] **Triage**: alarms and incidents, prior art first.
- [x] **Review**: one change reviewed read-only, with evidence rules checked in code.
- [x] **Epic runs**: a controller drives several cards with one worker each. [Controllers and agents](docs/wiki/Controllers-and-agents.md)
- [x] **Unattended agents**: card agent, review agent that learns from corrections, agents monitor, release monitor, card triage. A person still releases.
- [x] **Lens review** (optional): the review agent can run three finder passes, the security pass and a verifier
  (`reviewer: lens`), under a daily cost cap (`review_daily_cost_cap`), with a cost estimate per review type
  (`agent.py estimate`). [Agents](docs/agents.md)
- [x] **Unattended delivery for low-risk work, on trial**: the card agent takes Green work to ready for release, and a
  person still signs every release. It is kept or dropped on the measured results. [Roadmap](ROADMAP.md)

A tracker, a chat tool, a code host, monitoring, an evidence store, the team's findings and a package's published
versions are seven core slots the team fills with its own programs. Until then each slot is a stub, and the
assistant asks a person to do that step. A workspace uses only the slots its parts declare, and a team may declare a
slot of its own. [The parts](docs/wiki/The-parts.md) and [Slots and adapters](docs/wiki/Slots-and-adapters.md) say
what each part needs.

## What it does not do

- **The hooks are a check against a confused assistant, not a wall.** An ordinary rewording of a command gets past
  any hook that reads commands, so every gated action names a backstop outside the hook (a credential the assistant
  does not hold, a branch rule on the code host). Names are declared, never proven. [Security model](docs/wiki/Security-model.md)
- **Several rules are prose only.** Opening a session, keeping a task list and verifying before saying verified are
  not enforced by code. Each rule in [the constitution](core/constitution.md) says what checks it.
- **The registers hold what sessions meet.** The known-issues register lists defects found during work; it does not
  scan a codebase for debt.
- **Search is files and git.** There is no search service.
- **Other runtimes** can read the workspace, which is plain markdown with an `AGENTS.md` at its root, but they get
  none of the hooks.

## Status and upgrading

Status: 0.27.0. The core, the person-run modes, epic runs, unattended agents, review, the findings agent, approval
colours, the release gate and unattended delivery of Green work on trial, with a mock for each slot.
Changes per version: [CHANGELOG.md](CHANGELOG.md). Planned next: [ROADMAP.md](ROADMAP.md).

From 0.25.0 on, one command upgrades a folder with a link; from an older version do it by hand once ([how](docs/wiki/Adopting-it.md#upgrading-later)). Run `python3 -B <link>/core/scripts/upgrade.py <workspace> --to newest --switch <link>`. It fetches the new version into a folder
of its own beside the one in use, named like it (`trampo-framework-<version>` when that name is the version alone), compares it with its tag and shows what to do and the one line an approver types. After that yes the same command moves the link and says
which sessions need `/reload-plugins` ([Upgrading later](docs/wiki/Adopting-it.md#upgrading-later)). With the normal install, update the marketplace and the plugin, then start a new session, or type
`/reload-plugins` in a running one:

```bash
claude plugin marketplace update
claude plugin update trampo@trampo
```

`doctor` fails while the workspace pins a `core_version` other than the installed one. `core/scripts/upgrade.py <workspace>`
lists, in order, what the workspace changes to get there and which steps wait for an approver's typed yes. With
`--run <run>` it also lists the items that are not done, with the versions of their sessions. Words of
earlier releases that the workspace still lacks come in a part of their own. It changes no file of the workspace.

A running session keeps its conversation and its address. At its next prompt it says the version before and after, puts
in the new version's push check, and records the change in its ledger. `upgrade.py --run <run>` shows the versions a run ran on.

An install from before the single plugin moves once: update the marketplace, uninstall each old per-part plugin,
install `trampo@trampo`, start a new session and run `/trampo:doctor`. The [CHANGELOG](CHANGELOG.md) entry for the
single plugin gives the exact commands and the workspace edits that go with it.
Park running workers before this move, or resume them with `--plugin-dir` set to the install root: a worker started
with `--plugin-dir <install>/core` keeps that root, and its hooks then block every tool. After upgrading, the health
check reads every runbook, including ones an older install skipped, so expect new FAILs for runbooks without a stamp
or step label; they are not caused by the upgrade.

## Pages

| Page | What it answers |
| --- | --- |
| [Home](docs/wiki/Home.md) | where everything is |
| [Lite setup](docs/wiki/Lite-setup.md) | start alone with one project |
| [How it works](docs/wiki/How-it-works.md) | the life of a piece of work, end to end |
| [The parts](docs/wiki/The-parts.md) | what each part adds and needs |
| [Adopting it](docs/wiki/Adopting-it.md) | a whole team from nothing, joining a workspace, teaching it more |
| [Controllers and agents](docs/wiki/Controllers-and-agents.md) | an epic run and unattended agents |
| [Security model](docs/wiki/Security-model.md) | who approves, what is gated, and the known limits |
| [Several teams](docs/wiki/Several-teams.md) | more than one team on the same product |
| [Slots and adapters](docs/wiki/Slots-and-adapters.md) | the core slots, a team's own, and how a team fills one |
| [Review and QA](docs/review-and-qa.md) | the recommended PR and QA setup, with the evidence behind each stage |

The reference docs are `core/constitution.md`, `core/protocols/`, `docs/parts.md`, `docs/agents.md`,
`docs/decisions.md` and [TELEMETRY.md](TELEMETRY.md) (what the issue reporter collects and masks, and the opt-in
telemetry). To contribute, read [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

Apache-2.0. See `LICENSE` and `NOTICE`.
