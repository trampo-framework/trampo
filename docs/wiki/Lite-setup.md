# Lite setup: map your first project

This is where Trampo starts: one person, usually the tech lead, maps how the team works on one project (its
systems, steps and checks) and runs a first piece of work through it. The lite version is the core, the card mode,
the runbooks part, and the planning and practices parts the card mode calls. When it works for you, the rest of the team
[joins the workspace](Adopting-it.md#joining-a-workspace-that-is-already-set-up).

This path was run end to end on a demo booking app on 2026-11-25.

## What you get, and what you do not

You get setup, the session record, approval gates, memory, runbooks drafted from your code, and the card loop:
intake, slices, QA, and a close that writes what was learned.

You do not get:

- **Other modes.** See [The parts](The-parts.md).
- **Epic runs and unattended agents.** See [Controllers and agents](Controllers-and-agents.md).
- **Real tools.** Slots stay stubs, so you do the tracker and code-host steps by hand. See
  [Slots and adapters](Slots-and-adapters.md).

## Set it up

You need Python 3.12 or later, git 2.31 or later and Claude Code, on macOS or Linux ([what is supported](../supported.md)). In a terminal:

```bash
claude plugin marketplace add trampo-framework/trampo
claude plugin install trampo@trampo
```

Make an empty folder for the workspace, start Claude Code in it (a new session, so the plugin loads), and run
`/trampo:setup`. It asks first: lite or full. Answer lite, then five
questions, one at a time:

1. The team or workspace name.
2. The code repository you work in: the full path of its folder on this machine (or several).
3. The approver: you. Setup reads your git user name, and asks for your name only if git has none.
4. Telemetry: whether to send weekly counts to a collector your team runs. It shows a sample of what would be sent
   first. The default is no, and no leaves `telemetry: off` ([TELEMETRY.md](../../TELEMETRY.md)).
5. Notice of a newer version: whether a session start says, at most once a day, that a newer version of Trampo is out. The default is no.

Setup sets the rest: storage `git`, the card mode, a change outside the workspace waits for your yes, your
repository folders go into your own `areas` file so edits there go ahead, no gated commands, slots stay stubs, lasting
facts about your code repository go in the workspace's `memory/`, and the review and size defaults. These match the full interview's recommended answers for one person. To change any of
it, choose full instead.

Read the one summary and type your agreement, for example "Yes, go ahead with the setup." Setup builds the
workspace and makes its first commit. It also writes your repository folder into your own `areas` file
(`~/.config/trampo/areas`). Run `/trampo:doctor`: it reports `0 failures`.

The workspace now holds `workspace.yaml`, `constitution.md`, `AGENTS.md` and `CLAUDE.md`, `memory.md` and
`memory/`, `modes/card.md`, `modes/runbooks.md`, `runbooks/README.md`, a stub under `slots/` for each slot the card mode and the core use, and the
setup session's ledger under `telemetry/events/`. It is saved in git on this machine only. To share it with the
team, make an empty repository on your code host and give the assistant its address; it shares the workspace, and
nobody types a git command.

## Map the project

Run `/trampo:first-load`, naming your repository. It reads the code, runs nothing, and drafts one
playbook (a system runbook) per system in `runbooks/systems/` and one per main flow in `runbooks/flows/`. It leaves
two lists for you: `sessions/first-load/questions.md` (what reading the code did not settle) and
`sessions/first-load/unblock-list.md` (the access a replay would need). Every draft says it is a draft until a
replay has run it.

## Your first card

The diagram answers: where can one card stop?

```mermaid
flowchart TD
  a["Run the card skill<br/>with a card id"] --> b["Intake: premise, readiness, goal list, questions"]
  b --> c["You confirm the goal list"]
  c --> d["Slices, each checked"]
  d --> e["Independent QA pass<br/>qa-report.md"]
  e --> f{"Last line<br/>Verdict: PASS?"}
  f -->|"no"| g["Close as done refused,<br/>fix or park"]
  g --> d
  f -->|"yes"| h["Close: memory, runbook line,<br/>commit and share"]
```

1. Run `/trampo:card` and name the card, for example "run card demo-1". Paste the card's text when
   asked.
2. It opens `sessions/demo-1/session.md`, checks the card's claims, runs the readiness checks on the card, cuts
   slices and asks its questions once, as one numbered list with a default on each.
   Confirm the goal list.
3. A helper builds each slice test first; another checks it.
4. An independent QA helper appends a pass to `sessions/demo-1/qa-report.md` and ends it with one line:
   `Verdict: PASS`, `Verdict: FAIL` or `Verdict: CANNOT-VERIFY`.
5. Closing as done is refused unless the last verdict is PASS. With no way to check it now, QA is recorded as
   `Verdict: SKIPPED: no way to check it now, <reason>`, and the close then waits for your yes, for example "Yes, close
   demo-1 as done without QA". It catches a forgotten QA step, not a dishonest one.
6. At close each correction becomes a memory entry or "no durable lesson". System facts go into
   `runbooks/systems/<system>.md` or `runbooks/flows/<flow>.md`, and the record gets `runbook: <paths changed>` or
   `runbook: none learned`. A line naming a missing runbook stops the close.
7. The session commits and shares its own files.

## Growing from lite

Bring in your teammates: [Joining a workspace](Adopting-it.md#joining-a-workspace-that-is-already-set-up). Teach it
more: [Teaching it a new playbook or skill](Adopting-it.md#teaching-it-a-new-playbook-or-skill). Set up a whole team
with the full interview: [Adopting it](Adopting-it.md). Add parts: [The parts](The-parts.md). Parallel or unattended work:
[Controllers and agents](Controllers-and-agents.md).

## Troubleshooting

Run `doctor` first: it names what is wrong and what to fix. If something still fails and you want to report it, ask
the assistant to run `report-issue` with a line on what you were doing. It writes `reports/issue-<date>.md` with the
version, the platform, the failed step, the error text and the health check output, with the names of your team,
paths, repositories, addresses, item keys and secrets masked. Read it, then post it as a problem on the project's
tracker or in a pull request. Nothing is sent for you: [TELEMETRY.md](../../TELEMETRY.md) says what is collected and
masked. The doctor's first line says whether telemetry is on; `telemetry.py . off` turns it off at once.
