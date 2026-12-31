# Mode: card session

One session drives one work item (a card) from intake to done. The main thread reads, decides, records and gates; it
does not implement. Implementation, QA and review run in helpers picked per task, each briefed to do the work itself
and to seed its own task list (without a task tool, in `sessions/<card>/tasks-<helper>.md`, given by its
full path, a different name for each helper). The goal is not "did the card ship" but "why did a person have to speak
after intake": a card that ships and teaches nothing is a failed run. What the team adds or decides otherwise stands in the workspace's `modes/card.md`: read it after this one, and it wins.

**Record:** `sessions/<card>/session.md` from the mode's template; every other file for the card (goal, plan, QA
reports, evidence) sits beside it. A file derived from production (an export, a capture, a log with personal data)
never does: `slot.py . evidence put <file> <card>` keeps it, and the record's Evidence store table keeps only the row it
prints, its key, version and sha256. **Ledger kind:** `card`.

**As a worker** started by a run's controller or an agent's tick, the session writes no outward state: no claim,
comment, move, push, review request, deploy or question to a person. Each step below that acts outward becomes a file
in the record, and the controller or the tick does the act: a line `Commit: <id>` in `sessions/<item>/report.md` (the
push and the review), the proof comment in `sessions/<item>/proof.md` (its last line is `Status: final` once nothing in it will change and not before: a proof without that line is not posted, and one written before the newest commit does not count, so check that commit and write it anew, with a line naming it as checked again when nothing else changes), one question in `sessions/<item>/ask.md` (the question on one line, `Risk:`, `Flagged:`, two or three lettered answers and `Recommended:`, each line at most 200 characters and no path, hash or state key in it). An agent's worker ends with `agent.py --ws . handover <agent> <item>`. The deploy to the test
environment is theirs too, under that environment's lock; `sessions/<item>/outward.md` says what they did, so read it
when you start again. Before the first edit, the work area the item changes goes in `sessions/<item>/area.md` (its first
line the repository or folder, each later line a path in it, none for all of it), handed over the same way: edit there
once `sessions/<item>/outward.md` says it is yours, and hand it over again after a question, which releases it.

## Before you start

1. Open through the `session` skill (kind `card`, subject the card's id) before anything else.
2. Read the most recent `sessions/*/session.md` for the same repository: its interaction log holds the last card's
   conventions nobody has promoted yet. Read the last few sessions' touches by cause (`event.py report`): the dominant
   cause is what this run must improve.
   When opening the session prints "the label check is due", tell the person: they run `learning.py . labels` and
   confirm or correct 10 inferred review labels. It is theirs to answer, so a worker or an agent never runs it.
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
  Draft the corrected text for that comment with `/trampo:write-acceptance-criteria` (a story) or
  `/trampo:write-task-description` (a task or a bug), so the item is fixed at its source.
- **Goal list:** the card cut into vertical slices, each buildable and checkable on its own, each with an estimate.
  Each slice states 3 to 5 criteria (each one a thing a test can check) and an expected size in changed lines outside
  tests. A slice expected over about 200 lines is split before slice one, not at pre-push. Map every requirement of the
  card to a slice, and label anything you added as *not in the card*.
- **Requirement-to-test map**, before the first failing test: every scenario and stated rule, the test that proves it,
  and the line where that test failed first. A requirement with no row does not reach QA. Each criterion names its
  test through its requirement's row. The card check counts the `;` separated pieces of a slice's criteria, and looks for a
  test row of each requirement of the slice; it does not match a criterion to a test one by one. A cell that is empty, one
  `<placeholder>`, or one of `-`, `n/a`, `na`, `tbd`, `todo`, `none`, `?` counts as empty, after width variants are folded
  (`ＴＢＤ` reads as `TBD`) and invisible format characters such as a zero-width space are removed.
- **Path table for the card's central rule:** state the rule in one sentence, then list every path that can break it
  (each caller, job, retry and error path; search for them), each with its test or the line that shows it cannot be
  reached.
- **Misuse table**, beside the path table, when the card touches a security area: set the record's `Touches` field to
  those it touches (`none` otherwise). The table lists who could misuse the rule, the input they control and what the
  code must refuse, each row with its test. Before it is written, survey the inputs the code reads from real data (logs,
  transcripts, payloads); an input shape not listed is refused.
- **Security level.** The card check works it out from `Touches`, so nobody chooses it: **full** for `gate`,
  `approval`, `sandbox`, `path-check`, `sign-in`, `access`, `public-endpoint`, `money`, and **light** for
  `untrusted-input`, `signed-in-endpoint`, `personal-data`. One full area makes the whole card full, and `none` asks
  for nothing. Light needs a misuse table with at least one row, and every row complete. Full also needs a row whose
  Area cell names each of `sign-in`, `access`, `public-endpoint` and `money` that the card touches. `public-endpoint`
  is an endpoint that answers a caller who is not signed in, a sign-in page or an incoming webhook included;
  `signed-in-endpoint` is one that refuses such a caller, and its row says which test proves that. `access` is who may
  see or do what, the separation of customers included.
- **Plan check:** a read-only helper, briefed to break the plan and not to confirm it, reads the goal list, the
  requirement-to-test map, the path table and the misuse table against the card and the code: a requirement with no
  slice, a slice that cannot be checked alone, a path the table misses. It lists every input the item reads, and flags
  any input that no criterion covers. What it finds is fixed before the person sees the plan.
- **Card check**, before slice one: `python3 core/scripts/card_check.py <card>` reads the record's tables and returns
  PASS, or at most three gaps ranked by how surely each would stop the build, each with the table and row, who must
  answer (the card's author, the approver or the implementer) and the one question to ask. It reads the slice
  criteria and size, the requirement-to-test map and, from the `Touches` field, the security level and what the misuse
  table has to hold.
  Write its verdict line under `Card check:` in the Readiness block, and add each gap's question to the open
  questions so readiness asks them in one ask. `hooks: card-check` in `workspace.yaml` sets what a gap stops: `log`
  (the default) writes a line to the card's push log when a push goes out with the check not PASS, `block` refuses
  every push of the card's code repositories while the check is not PASS, whatever the push carries (a push with no new
  commit, `--all`, `--tags`, `--mirror`, a target built at run time, a folder that is no repository), except the
  workspace's own repository; deleting a branch (`--delete`, `-d`, a `:name` refspec) is not a push to it. `block` also
  makes `run.py dispatch` refuse the item, naming the gaps. `off` skips the check. The push check and
  dispatch read the record again, so an edited verdict line passes nothing.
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
reuses it, weighing any structural choice with `/trampo:code-principles`. When more than one fix would work,
choose one with `/trampo:code-principles` and write the choice and its reason in the record's Decisions table.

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
- **A dependency bump:** a dependency bump adds no test that only checks a version number, and only a test for a
  changed behaviour the existing tests do not cover. A claim about what the dependency does is checked by reading the
  shipped code and diffing the two versions. Version age is not evidence.

On a bug, the first slice reproduces it before anything is fixed, following `/trampo:reproduce-first`.

## 3. Full check, then share for review

1. **A full pass over every acceptance criterion** by an independent helper, briefed with the criteria and the whole
   base-to-head diff, never the implementer's summary. Lint and the tests related to the change (its own, and those of
   the code that calls what it changed) pass before it starts; they are not the pass. **The full suite runs once, on the
   code host**, when it runs there on each change: a run here as well only keeps other work waiting for the machine. The
   record names the related tests and their result. Where the code host runs no checks, the full suite runs here. Where nothing can run locally, use the path that can run, or record the skip in `qa-report.md` as `Verdict: SKIPPED: no way to check it now, <reason>` with
   the reason; a skip permits the push, not a claim that QA passed.
2. **A finding that names a reachable trigger is fixed, or refuted with evidence** (a trace, a test, a reproduction),
   before the push. "Theoretical" is not a refutation. Write each finding's verdict beside it: `fixed <commit>`,
   `refuted (<evidence>)` or `asked`. A fix that would change behaviour outside the card goes to the owner as an ask.
3. **Before every push, the implementer reviews its own base-to-head diff** with the runtime's code review
   (`/code-review` on Claude Code) and **checks it against `memory/review/`** (the team's standards, lessons and classes
   of defect fixed before), recording one line per item that applies: pass, not applicable with why, or fixed. Every
   finding, from this self review or from the review after the push (step 6), gets a row in
   `memory/review/findings.md`: its class, its severity, its family (one of the words that file lists,
   `other` when none fits), and whether it was caught by the self review. **Write the self
   review down** in `sessions/<item>/self-review.md` (template: `self-review.md`): one section per run, its heading naming
   the base and the full head commit, `Read:` the files it read, `Findings:` where every finding ends in its verdict
   (`: fixed <commit>`, `: refuted (<evidence>)`, `: asked`; a standard `: pass` or `: not applicable, <why>`;
   `Findings: none` when nothing was found), and a last line `Self review: ran` or `Self review: not run, <reason>`. A
   section whose `Read:` names no file reads as not run. The push proof wants the last self review that ran to be at the
   head being pushed, to leave no finding without a verdict, and to name each `fixed` commit in the history of the pushed
   head. The record is the implementer's own statement: the files it lists are not checked against the diff, and a
   `refuted` or `asked` is not checked against anything. Check every added comment against `std-01`: a fact about the running system is recorded as close-out item 6 (section 7) records runbook facts, and the comment is deleted or cut to one line of why that may name the runbook section. As a worker, write the rows to
   `sessions/<item>/review-findings.md` instead; the controller or the tick copies them over. **A large or exposed
   change gets a second self review:** when the base-to-head diff is over 400 changed lines (added plus removed, as
   `git diff --shortstat` counts them), or the item's colour questions answered yes to `personal-data` or
   `agent-controls`, a second, independent self review runs before the push (asked for, not checked): a helper briefed with the whole diff and
   `memory/review/`, never the first pass's findings. Its findings get rows like the first pass's, and the helper of the second self review writes its own section in the same file.
4. **One review round is one push.** Before fixing a finding, ask whether it is one symptom of a shared cause: search
   the other callers of what it flags, and fix it once where they all route through, not only on the flagged line.
   Fix or refute every finding, then commit once and push. Before the push of a fix, run the reviewer's failing cases, and
   the cases that passed, on the old head and the new one: every answer that changed belongs to a named finding. A change
   that no finding asks for waits, or is named first in the report, and an older gap gets its own item. When a second fix
   round fails for a fault that a fix brought in, don't patch again: take the added part out, or bring the owner a simpler
   design. A finding that breaks the central rule re-runs its path table first. Each new branch, record, parser or verb that a fix adds
   gets its own rows in the path table, and a misuse row when it reads input or gates an action, written and tested
   before the fix's code. A fix that brings in a new concept, such as a verb, a record kind or a state the item did not
   have, is a scope change: ask the owner whether it belongs in its own item before building it.
5. **Open the review**: `slot.py . code-host open-review <branch> <file>`. Its description is true of the commit it
   opens on and stays true: after a push that changes what it says, rewrite it (`slot.py . code-host describe <review>
   <file>`), never append a correction.
6. **Read the review** with `slot.py . code-host status <ref>` and `slot.py . code-host findings <review>`. Triage every
   finding: fix, or refute with evidence on the review. A blocking finding gates the merge here even if the code host
   does not enforce it. A finding that says something does not exist is checked against the history before any code
   is added. **Silence never approves:** no findings, a green build, a timeout or a verdict on an earlier commit is not
   a pass for this one; record "not yet reviewed" with the time of the last check.
7. **The full suite on the code host decides whether the change can merge**: it passed on the exact commit that merges,
   with the main branch merged in. A check that was skipped, is missing or ran on another commit is no pass, whatever
   colour the code host shows. Before a pipeline run whose result you will interpret, write one sentence predicting it.
   Run the related tests with the commands the pipeline itself runs. A red pipeline is not automatically a bad commit:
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
   an automation), watch it with `/trampo:watch-change`, its last checkpoint covering the rarest event it reads.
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
8. Before parking on a test-environment dependency, check it again and read its runbook. A park reason that cites a lock
   names a lock that is held; the tick checks it against the lock before it asks.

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
- A push needs a pass for its head: the pass heading names the commit it checked by its full hash (`git rev-parse HEAD`), and a push of any other commit has no proof (`hooks: push-proof` logs it, or refuses it when set to `block`).
- Each pass records what the helper was given on a `Given:` line (the criteria, the diff's base and head, the runbooks) and
  who wrote it on a `Written by:` line, which is the helper's own statement. The hooks record separately who changed the
  file, from its content: before each tool call they note the hash of the card's QA report, and after it, when the hash
  differs, they record the change as a helper's (the runtime's hook input carries an agent id there) or the session's own.
  The report counts as the helper's only while it still has the hash of a helper's change; a change by the session's own
  call flags independence as not shown, and one no hook saw flags it as not checkable. Any
  sub-agent counts as a helper, and a change made while a helper's call is running may be credited to that helper. A
  flag is written once to the card's push log and shown at close, and never blocks. The records sit in
  `.trampo/state/proof/`: a worker's sandbox makes that folder unwritable, and in a person's own session, which has no
  sandbox, the gate refuses a line whose text names the folder as written (`state/proof`, or a glob starting
  `state/p`), in any letter case the disk takes, together with a program from a closed list of write programs anywhere in
  it, even when the line only reads; a write program outside the list, the path spelled another way (quoted inside, a
  doubled slash, `./`, braces, a variable or `state/*`), a `$'...'`-escaped or run-time program name, a `cd` into
  `.trampo/state` or a link made earlier gets past it, and the sandbox is the hard stop for all of these.
- **Mutation proof.** When the record's `Touches` field names any security area, `money` and
  `personal-data` included, or its `Kind` field is `bug` (a bug item), a PASS counts only when its pass
  carries a line `Mutation: <file> | <what was removed> | applied: yes | <test> | failed`: a test failing with the guarded
  behaviour removed. A `Mutation:` line inside a code fence or an HTML comment, or with a `<...>` placeholder for its file, what was removed or test, is no proof. The card check takes a snapshot of the record where work on the item starts (`card_check.snapshot`, kept in `.trampo/state/proof/card-check/<item>.json`, which a worker's sandbox makes unwritable), so lowering `Touches` or `Kind` later does not lift the proof; an unknown `Touches` word or an unset `Kind` also asks for it. Every word in the `Touches` and `Kind` rows counts, a parenthetical included, and once read the reason stays, so keep both rows to plain words. `applied: no`, a result other than `failed` or no line is no proof: the close refuses done and the push
  proof treats the pass as no passing check.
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
   failed: fix the defaults in the workspace's `modes/card.md` as well. Calling it "a product decision" is not by itself a reason for `no durable
   lesson`: when a person changed the scope, the lesson is about how the session scoped the work (for example: keep a
   card to what was asked and offer extras as separate cards).
2. **One lesson at most:** `cue` (the shape of the situation, not the card's facts), `lesson` (an edit to a named
   file), `scope`, `evidence` (causes and card ids) and `contrast` (an earlier card where the same cue went the other
   way). No contrast means `no durable lesson`. A lesson is not assumed to help: an edit made from it is judged later
   (core `retro` skill).
3. **Retrospective**, scoped to the card: a gate that did not earn its cost, a template field nobody filled, a cause
   that never discriminates. What it finds edits the workspace's `modes/card.md` or the template now.
4. **A discrepancy class goes back to its source.** Each class of discrepancy the premise check found (the shape that
   let the card be written wrong, not the card's facts) becomes one rule in the team's house style for work items,
   which `/trampo:write-acceptance-criteria` reads before every draft, so authors stop producing it.
5. Write the one line: what would have made this card need no improvable interaction.
6. **System facts go to the runbooks.** List what this card learned about a system, as opposed to about the card: a
   moved screen, a renamed table, a sign-in step. Write each system's facts into `sessions/<item>/runbooks/<system>.md`
   now, in this session, one fact a line, the file named as the system's runbook under `runbooks/systems/`. A fact seen
   on the test environment is written as `(observed)`; one read from code or told by someone and not seen is marked
   `_(verify)_`. Once the card's session has ended, they are promoted from outside any worker's sandbox (the card close,
   the controller's confirm, or the card agent's tick at ready for release): appended under a dated heading to `runbooks/systems/<system>.md`, once,
   in the ledger. A person is told of a promoted text that never reached its runbook. A flow of a system with no flow runbook yet goes in `sessions/<item>/runbooks/flows/<flow>.md`, its steps only,
   under `## Steps`: each step is a `### <n>. <name>` heading that ends with `(observed)` or `(traced from code)`, and a traced step
   ends with its stamp, `_Written <date> from code at <source>@<commit>; not yet replayed._`. A flow that fails the runbooks
   health check stays staged and a person is told. The
   promotion creates `runbooks/flows/<flow>.md` as `not-yet-replayed`, and a system with no runbook is created the same way.
   A promotion never appends to or overwrites a flow that exists, and never writes front matter from what a worker
   staged: a staged file's own front matter is dropped, and the promotion writes the one a new runbook gets. Put a changed step of an existing flow under the close-out
   for a person: they update the flow and set its `status:` back to `not-yet-replayed`. A new flow becomes verified only
   when a second agent replays it. What was checked for this card alone stays in the record. Then write one
   line in the record's close-out: `runbook: <the staged paths>`, on one line or as
   a list right under it, or `runbook: none learned`. A system with no runbook gets one only when this entry lists its
   staged file, by its path or its name and not in a remark: any other file stays staged as a note, and the close says what to write or move. Stage
   nothing under `sessions/<item>/runbooks/systems/`. In a workspace with no
   `runbooks/` folder (the runbooks part is not installed), keep the facts under the close-out and write
   `runbook: left in <where>`; nothing fails. A done close warns when the line is missing, and is refused only when the
   line names a runbook that is not a file.
7. Tag the touches and close through the `session` skill, at true close and not at parked-for-review. Waiting on
   someone else's move is a park, with what it waits on.
8. Commit and share before starting the next card.
