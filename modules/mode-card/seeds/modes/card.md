# Mode: card session

One session drives one work item (a card) from intake to done. The main thread reads, decides, records and gates; it
does not implement. Implementation, QA and review run in helpers picked per task, each briefed to do the work itself
and to seed its own task list. The goal is not "did the card ship" but "why did a person have to speak after intake":
a card that ships and teaches nothing is a failed run. The team edits this file directly.

**Record:** `sessions/<card>/session.md` from the mode's template; every other file for the card (goal, plan, QA
reports, evidence) sits beside it. A file derived from production (an export, a capture, a log with personal data)
never does: `slot.py . evidence put <file> <card>` keeps it, and the record's Evidence store table keeps only the row it
prints, its key, version and sha256. **Ledger kind:** `card`.

**As a worker** started by a run's controller or an agent's tick, the session writes no outward state: no claim,
comment, move, push, review request, deploy or question to a person. Each step below that acts outward becomes a file
in the record, and the controller or the tick does the act: a line `Commit: <id>` in `sessions/<item>/report.md` (the
push and the review), the proof comment in `sessions/<item>/proof.md`, one question in `sessions/<item>/ask.md` (one
line, then its options). An agent's worker ends with `agent.py --ws . handover <agent> <item>`. The deploy to the test
environment is theirs too, under that environment's lock; `sessions/<item>/outward.md` says what they did, so read it
when you start again. Before the first edit, the work area the item changes goes in `sessions/<item>/area.md` (its first
line the repository or folder, each later line a path in it, none for all of it), handed over the same way: edit there
once `sessions/<item>/outward.md` says it is yours, and hand it over again after a question, which releases it.

## Before you start

1. Open through the `session` skill (kind `card`, subject the card's id) before anything else.
2. Read the most recent `sessions/*/session.md` for the same repository: its interaction log holds the last card's
   conventions nobody has promoted yet. Read the last few sessions' touches by cause (`event.py report`): the dominant
   cause is what this run must improve.
3. Read the card: `slot.py . tracker read <card>`.
4. **Claim the card when this run will build it**: `slot.py . tracker claim <card>`, unless someone else already holds
   it; then say whose it is and change nothing. Read back the row the claim prints: you as the assignee, the current
   iteration, no blocked flag; anything else is told to the person before work starts. A run that only investigates
   (confirms behaviour, finishes criteria, reviews a proposal) writes no tracker state. A spike is a build run: its
   output is the card's deliverable, so it claims the card and passes the same gates. In a card session a claim and a
   state change need no ask; every other tracker write (a comment, a field) waits for its own yes, and creating an item
   is always draft, show, wait.

## Gate log

Every gate (slice QA, full QA, review, staging, release) gets a row in the record when it happens:
`time UTC | gate | repository | base | head | verdict | evidence`. Base and head are full commit ids: head is the
exact commit tested or reviewed, base the commit it is compared against. Before relying on a gate, resolve both again:
**a changed base or head invalidates it**. Keep the old row and run the gate again. Uncommitted changes inherit
nothing. A pending, failed or skipped gate is recorded as that; neither "not yet reviewed" nor a skip is a pass.

## 1. Intake gate: nothing is built on an unconfirmed premise

Verify every claim the card makes against the code and the data, then write into the record:

- **Premise check:** confirmed, or the list of discrepancies. Discrepancies go to the card as one comment (drafted,
  shown, posted on a yes with `slot.py . tracker comment <card> <file>`), and the run stops there. A fixture is part of
  the premise: any account, environment or sample the card names is a claim to verify before anything runs against it.
  Draft the corrected text for that comment with `/trampo-planning:write-acceptance-criteria` (a story) or
  `/trampo-planning:write-task-description` (a task or a bug), so the item is fixed at its source.
- **Goal list:** the card cut into vertical slices, each buildable and checkable on its own, each with an estimate.
  Map every requirement of the card to a slice, and label anything you added as *not in the card*.
- **Requirement-to-test map**, before the first failing test: every scenario and stated rule, the test that proves it,
  and the line where that test failed first. A requirement with no row does not reach QA.
- **Path table for the card's central rule:** state the rule in one sentence, then list every path that can break it
  (each caller, job, retry and error path; search for them), each with its test or the line that shows it cannot be
  reached.
- **Plan check:** a read-only helper, briefed to break the plan and not to confirm it, reads the goal list, the
  requirement-to-test map and the path table against the card and the code: a requirement with no slice, a slice that
  cannot be checked alone, a path the table misses. What it finds is fixed before the person sees the plan.
- **Readiness**, through the core `readiness` skill on this card alone: its capability checks, each of which reads
  and never writes, and a walk of the card's steps to done, past the review request to release. Its checks and its
  verdict go in the record's Readiness block, and its questions join the open questions. A production data step, a
  new repository, role or secret, or an approval from outside the team needs the full `sessions/<card>/readiness.md`.
  Under a run, or from an approved draft, cite its readiness rows and ask nothing they answer.
- **Open questions**, each with your recommended answer. Ask them once, together, as one numbered list.
- **Assumed, not asked.** When you settle a question on the person's behalf (from a README, by inference from another
  answer, or by choosing a design), write it to the record's Decisions table at that moment with `assumed, not asked`
  in the By column, so the person sees it and can overturn it. Never let such a choice live only in the code.
- **Deploy topology**, read from the repository's pipeline definition: which branch deploys where, and whether a
  manual step gates it. If merging is the production deploy, every later decision depends on knowing it now.
- **Rollback plan:** the class (R0 redeploy the previous build, R1 plus a flag or config change, R2 a data fix or a
  down-migration, R3 an irreversible outside effect) and the procedure. A card with no code says so.
- **One re-run of an inherited claim:** pick the claim the whole fix rests on and re-run its cheapest check, however
  confidently it was handed over.
- **A report that a shipped fix came back** is a premise too: first read which build the reporter is on, and search
  the card's own history for the evidence being offered.

These are intake deliverables, produced without being asked, together with the agreed goal written to
`sessions/<card>/goal.txt` with concrete defaults (who implements, the order of gates, what each check must prove)
rather than blanks. The file is the goal: a goal stored anywhere else (a loop's, a runner's) keeps the words it was
given, so when it disagrees with the file, say once which of its clauses are stale and follow the file. Wait for the
person to confirm the goal list and the answers before slice one. The Readiness block's verdict is `Verdict: READY`
once nothing in it is open.

## 2. Slice loop

For each slice, in order: brief a helper to implement it test first (failing test, then code, then tidy); have a
different helper check it (section 5); record the verdict and actual against estimate on the goal row. A fail goes
back to the implementer with the evidence. A slice is done when its check passes. A test result a helper reports is
recorded only once the main thread has run that test again itself.

Every build brief carries a reuse step: before writing code, the helper searches for what already does the job and
reuses it, weighing any structural choice with `/trampo-practices:code-principles`. When more than one fix would work,
choose one with `/trampo-practices:code-principles` and write the choice and its reason in the record's Decisions table.

Every build brief also carries:

- **The repository's own handling and the team's standards:** how the repository already handles what the slice
  changes (money, dates, ids, writes), found by searching it, and `memory/review/standards.md`, both quoted. The brief
  never prescribes what either forbids.
- **Money on the stricter path:** tests built on the card's own figures, and a mutation of the rounding direction that
  one of them must catch.
- **An unseen outside field:** a field the slice branches on, from an outside system, that no logged payload has shown
  yet gets its absent case coded as an explicit fallback and is logged; the question to the outside party goes now,
  without waiting for the answer.
- **No notes in the product:** no note, plan or runbook is added to the product repository. Notes sit beside the
  record, and system facts go to the runbooks at close-out.

On a bug, the first slice reproduces it before anything is fixed, following `/trampo-practices:reproduce-first`.

## 3. Full check, then share for review

1. **A full pass over every acceptance criterion** by an independent helper, briefed with the criteria and the whole
   base-to-head diff, never the implementer's summary. A green suite and a clean lint are the condition for starting
   it, not the pass. Where nothing can run locally, use the path that can run, or record the skip in `qa-report.md` as `Verdict: SKIPPED: no way to check it now, <reason>` with
   the reason; a skip permits the push, not a claim that QA passed.
2. **A finding that names a reachable trigger is fixed, or refuted with evidence** (a trace, a test, a reproduction),
   before the push. "Theoretical" is not a refutation. Write each finding's verdict beside it: `fixed <commit>`,
   `refuted (<evidence>)` or `asked`. A fix that would change behaviour outside the card goes to the owner as an ask.
3. **Check the diff against `memory/review/`** (the team's standards, lessons and classes of defect fixed before) and
   record one line per item that applies: pass, not applicable with why, or fixed.
4. **One review round is one push.** Before fixing a finding, ask whether it is one symptom of a shared cause: search
   the other callers of what it flags, and fix it once where they all route through, not only on the flagged line.
   Fix or refute every finding, ask "what does this fix break?" of the fix alone, then commit once and push. A finding
   that breaks the central rule re-runs its path table first.
5. **Open the review**: `slot.py . code-host open-review <branch> <file>`. Its description is true of the commit it
   opens on and stays true: after a push that changes what it says, rewrite it (`slot.py . code-host describe <review>
   <file>`), never append a correction.
6. **Read the review** with `slot.py . code-host status <ref>` and `slot.py . code-host findings <review>`. Triage every
   finding: fix, or refute with evidence on the review. A blocking finding gates the merge here even if the code host
   does not enforce it. A finding that says something does not exist is checked against the history before any code
   is added. **Silence never approves:** no findings, a green build, a timeout or a verdict on an earlier commit is not
   a pass for this one; record "not yet reviewed" with the time of the last check.
7. Before a pipeline run whose result you will interpret, write one sentence predicting it. Verify with the commands
   the pipeline itself runs, not only the tests the diff touched. A red pipeline is not automatically a bad commit:
   reproduce the failure before changing code.

## 4. Staging and release

1. Deploy to staging the way the repository actually deploys, and run the staging pass. An accepted trigger is not a
   finished deploy: say which one you saw.
2. **Production release is a person's act.** The assistant never merges, approves or releases. Before raising a gate,
   read the instruction that opened the session (a named class of action is already authorised), and prove the route
   exists before asking for the permission.
3. **A merge that starts the production deploy is not the deploy.** Watch the deploying step itself, record it as its
   own gate row, and watch passively afterwards: read health and logs (`slot.py . monitoring query <file>`), send
   production nothing whose cost nobody measured. When the change's failures only show over time (a job, a schedule,
   an automation), watch it with `/trampo-practices:watch-change`, its last checkpoint covering the rarest event it reads.
   Production reads (rule in `AGENTS.md`) run only through the redacting monitoring slot, in the main thread or its
   read-only helper, never inside a sandboxed worker, and going around the redaction needs a person's yes.
4. When a change spans two things that release on different clocks, name the safe order before either ships.
5. A card whose rollback class is R2 or R3 rehearses the rollback on staging (deploy, revert, verify) and files the
   evidence before it is offered for release.
6. **Moving the card to review means putting the evidence on the card**: one comment from the mode's proof template,
   its four headings in order, posted on a yes. A QA verdict is not a handover: the person who checks needs the
   accounts, the numbered steps and the exact expected results. Optional packaging (an archive, an extra bundle of
   re-checks) never delays a handover that is verified and usable.
7. A staging pass is parked for review, not done. The card is done when the record shows four things, each written
   only when it happened: the developer review and the owner review (on a person's statement, never your judgement),
   the merge and the release (read back and checked).

## 5. How QA runs

- **A sign-in-gated flow:** before building fixtures for it, trace the normal sign-in path, the stores that path
  depends on, and any risk that credentials are logged. A fixture that skips the path tests nothing the user meets.
- Prove the input path before planning around it: one throwaway action and the observation that shows it worked.
  Before recording a tool or a permission as a blocker, check whether another tool supplies the same capability.
- QA is an independent helper, not the implementer, given only the criteria, the full diff with its base and head,
  the runbooks for the systems involved (`runbooks/`) and its tools. It derives its own evidence and tries to break
  the change, beyond the happy path. Each pass is appended to `sessions/<card>/qa-report.md` (template:
  `qa-report.md`), and each pass ends with exactly one verdict line, at the start of a line and with nothing after
  the word: `Verdict: PASS`, `Verdict: FAIL` or `Verdict: CANNOT-VERIFY`. Tell the helper to write that line as its
  last line. The last verdict line in the file is the card's QA verdict.
- Three verdicts: **PASS** with evidence; **FAIL**, which goes back to the implementer; **CANNOT-VERIFY**, which means
  the runbook was not enough: update the runbook, then run again. Never proceed past it.
- **A card closes as done only on a last verdict of PASS.** The close command reads that one line and refuses a done
  close on FAIL, on CANNOT-VERIFY, on a missing report and on a report with no verdict line. The one exception is a
  recorded skip, `Verdict: SKIPPED: <reason>` (no way to check it now): the card may close as done once an approver
  says yes to closing it that way, naming the card ("Yes, close <card> as done without QA"). The close command asks
  for that yes when it runs; show the approver the reason first. FAIL and CANNOT-VERIFY are never closed by a yes.
  Any other card whose QA cannot run now is parked with what it waits on, never closed as done. The command reads a line of a file this session can
  write: it does not know whether the helper was independent or ran at all. That part is this rule, kept by you.
- Review rounds do not replace one adversarial pass, and more of them do not help: after two clean rounds on one
  question, send QA at it instead of a third.
- What QA learns about a system goes into that system's runbook; what it learns about the card stays in the record.

## 6. Interaction log: written as it happens

Every message from the person gets one row at the moment it arrives: `time | phase | cause | what was needed | why |
the answer that already existed`. Phase is intake, slice, pre-push, staging-release or close-out. One cause per row,
from the ledger's list: `criteria`, `direction`, `verification`, `tooling`, `collision`, `approval-gate`, `intake`,
`other`; a correction outranks a clarification. Cite where the answer already was (the goal, a rule, an earlier
message), or `none`. When a direction was already answered, apply it and repair the brief now. After a compaction,
first write a row for every message since the last one. The count that matters is every cause except `intake` and
`approval-gate`. A person narrowing, widening or correcting the card's scope or direction is a counted interaction
(`criteria` or `direction`), in whatever phase it comes.

## 7. Close-out: blocked until the memory table is complete

1. **Memory promotion, for every counted interaction:** exactly one of a new memory entry, a correction to an entry, a
   runbook update, or `no durable lesson` with the reason. A cause that repeats on the next card means the prevention
   failed: fix the defaults in this file as well. Calling it "a product decision" is not by itself a reason for `no durable
   lesson`: when a person changed the scope, the lesson is about how the session scoped the work (for example: keep a
   card to what was asked and offer extras as separate cards).
2. **One lesson at most:** `cue` (the shape of the situation, not the card's facts), `lesson` (an edit to a named
   file), `scope`, `evidence` (causes and card ids) and `contrast` (an earlier card where the same cue went the other
   way). No contrast means `no durable lesson`. A lesson is not assumed to help: an edit made from it is judged later
   (core `retro` skill).
3. **Retrospective**, scoped to the card: a gate that did not earn its cost, a template field nobody filled, a cause
   that never discriminates. What it finds edits this file or the template now.
4. **A discrepancy class goes back to its source.** Each class of discrepancy the premise check found (the shape that
   let the card be written wrong, not the card's facts) becomes one rule in the team's house style for work items,
   which `/trampo-planning:write-acceptance-criteria` reads before every draft, so authors stop producing it.
5. Write the one line: what would have made this card need no improvable interaction.
6. **System facts go to the runbooks.** List what this card learned about a system, as opposed to about the card: a
   moved screen, a renamed table, a sign-in step. Write each system's facts into `sessions/<item>/runbooks/<system>.md`
   now, in this session, one fact a line, the file named as the system's runbook under `runbooks/systems/`. A fact seen
   on the test environment is written as `(observed)`; one read from code or told by someone and not seen is marked
   `_(verify)_`. Once the card's session has ended, they are promoted from outside any worker's sandbox (the card close,
   the controller's confirm, or the card agent's tick at ready for release): appended under a dated heading to `runbooks/systems/<system>.md`, once,
   in the ledger. A promotion never writes a flow, never changes front matter and never starts a new runbook, so put a
   changed step of a flow, or a system with no runbook yet, under the close-out for a person: they update the flow and
   set its `status:` back to `not-yet-replayed`. What was checked for this card alone stays in the record. Then write one
   line in the record's close-out: `runbook: <the staged paths>`, or `runbook: none learned`. In a workspace with no
   `runbooks/` folder (the runbooks part is not installed), keep the facts under the close-out and write
   `runbook: left in <where>`; nothing fails. A done close warns when the line is missing, and is refused only when the
   line names a runbook that is not a file.
7. Tag the touches and close through the `session` skill, at true close and not at parked-for-review. Waiting on
   someone else's move is a park, with what it waits on.
8. Commit and share before starting the next card.
