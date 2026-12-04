# Mode: epic run

One controller session drives a set of work items to done. It never implements: it plans, briefs, dispatches, reads reports, keeps the records and shares. One worker per item, each in its own worktree and branch, running sandboxed in the background and unable to ask a person. The golden rule: no blocker in a run lands on a person unless it was settled in readiness first. Safety, then quality, then speed.

**Records:** `sessions/<run>/run-ledger.md`, `phase-log.md`, `blockers.md`, `readiness.md`, `workers/`. **Ledger kind:** `run`. Open through the `session` skill with kind `run`.

## Readiness

Before the first dispatch, once, through the core `readiness` skill. Look up what can be looked up; prove each capability with a read-only check; then ask the owner every remaining question in one numbered list, each with a default. Record the answers and write the verdict in the first line of `readiness.md`. A gap found later parks the item that found it, and the skill's mid-run pass sweeps the remaining steps of every item before one ask. Each point in that ask is a readiness defect: record it as one.

When the run starts from a plan and its items do not exist yet, first test whether the plan is a good one with `/trampo-practices:grill-me`, until the owner and you agree on every decision in it or mark it open with who answers it. Then draft the items: the epic and its items with `/trampo-planning:write-epic`, then each story's criteria with `/trampo-planning:write-acceptance-criteria` and each task's or bug's body with `/trampo-planning:write-task-description`. The drafts go to the owner with the questions, and creating them in the tracker is a separate step the owner approves. An existing item whose acceptance criteria cannot be checked gets a redraft from `/trampo-planning:write-acceptance-criteria`, asked as one numbered question with that draft as its default.

## Plan gate

`run.py plan <items>` reads each item from the tracker and groups them into steps by what each waits on. Check two things the graph cannot show: surfaces two items both change, and items that wait on a person. Show the plan and wait for the owner's word before the first dispatch.

## Dispatch

Per item: make a worktree on a new branch, write the brief from the template, then `run.py dispatch <item> --brief <file> --worktree <dir>`. It refuses without readiness, without the item's line under the readiness record's `## Hosts` (the worker gets exactly those hosts), with a wildcard or production host on the team's list, with a worker credential probe that does not hold, with an unready need, with an open blocker, or with a brief that has an open point. Type the printed command in the shell yourself. Then `run.py write` the move and the worker's name. Workers load only what the dispatch settings give them: the gates apply in their worktree through the binding `dispatch` writes, and `run.py state` says per worker whether the gate hook was seen. A worker refused by a hook parks with the exact command; the worker guard's hits are in `.trampo/state/hook-log.jsonl`, each a brief or a sandbox to fix.

## The phase ladder

Intake, Coding, Local checks, Review request, Waiting build, Reading build, Waiting review, Triaging findings, Deploy to test, Waiting test deploy, Test checks, Evidence on item, Ready, Peer review, Owner review, Ready for release, Merged, Released, Done. Off the ladder: parked, Open, Abandoned. A move back names its cause in the reason: `ci:`, `review:`, `qa:`, `po:`, `reopen:`, `ext:` or `scope:`. The tracker follows the phase log one hop at a time with `run.py follow`, never past ready for release: merge, release and done belong to people.

## Blockers

One register row per missing thing, not per item: what is missing, the items waiting, the owner, the observable resume condition and the ask class. Park an item only for something irreversible or only a person can give. A blocker owned by a person goes to them through the ask slot once, with the exact thing needed.

## Outward acts

A worker writes no outward state, so every outward act of a run is yours, done from the files the worker left: a line
`Commit: <id>` in `sessions/<item>/report.md`, its proof in `sessions/<item>/proof.md` and its question in
`sessions/<item>/ask.md`. `run.py publish <item>` does them all in one step: it shares the commit through the team's
`publish` program (a push and a review request, or a published document), deploys it to the test environment through
the `deploy` program while holding that environment's one lock, posts the proof on the item and puts the question to a
person. A deploy that finds the lock held by another item waits: run it again once that item is ready, parked or taken
over, each of which `run.py write` releases. A proof goes out only while its item holds the lock with its commit
deployed: after a release, `publish` deploys the commit again and sends the worker back to its checks. A work area the
worker left in `sessions/<item>/area.md` is claimed first: send the worker on once `publish` claims it, and one held by
another item waits like the lock. It writes what it did to `sessions/<item>/outward.md` for the worker.

## A tick

List the sessions. Read the phase log. Read each worker's report, and `run.py publish` each one that handed something
over. Read the items from the tracker. Sweep the open review requests in a helper that returns a digest. Update the register and dispatch what is now free. When nothing is free and nothing changed, the tick is over: do not poll by hand.

## Close-out of an item

`run.py confirm <item>` reads the item's own records: a session ended done with how its goal was checked, a last QA verdict of PASS in `sessions/<item>/qa-report.md` (or a recorded skip with an approver's yes to closing the item that way), a report with a commit id and no NOT PROVEN, checks passed and no open findings on its review request. It is not re-run by hand. Workers commit and report; you share with the sync script.

## Production reads and shared test environments

Production reads (rule in `AGENTS.md`) run only in this session or its read-only helper through the redacting monitoring slot, never inside a worker's sandbox. Only `run.py publish` deploys to a test environment, under its lock. A change to a test environment that more than
one worker reads is announced to every worker that reads it, with its window, before it is made, and restored afterwards.

## Rails said again

`run.py rails` prints the rails; the index hook repeats them at every start and after compaction while a run is open.
