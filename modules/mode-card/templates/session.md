# <card>: <one-line headline>

| Field | Value |
| --- | --- |
| Card | <card id> |
| Author | <the name the machine gives, never an email> |
| Repository | <target repository> |
| Started | <YYYY-MM-DD HH:MM> |
| Ledger | <sid>, one per session, newest last |
| Status | open \| parked on <who or what> \| closed <YYYY-MM-DD> (<outcome>) |
| Incident | <incidents/<id>/ or none> |
| Risk | <low\|medium\|high> |
| Touches | <none, or any of: gate, approval, sandbox, path-check, untrusted-input, sign-in, access, public-endpoint, signed-in-endpoint, money, personal-data, comma separated> |
| Kind | <bug, or task> |
| Deploys | <which branch deploys where, and whether a manual step gates it> |
| Rollback | <R0\|R1\|R2\|R3>, the procedure or the runbook that holds it. Or `no code, no rollback` |

## Goal

<The card's goal in the requester's words, and how it will be checked.>

## Premise check

<`confirmed`, or the list of discrepancies and the reference of the comment that reported them.>

## Readiness

<From the `readiness` skill, on this card alone: each capability check with its command and result, then the walk's
remaining questions, which go in the open questions below. Under a run or from an approved draft, cite its rows and ask
nothing they answer. A production data step, a new repository, role or secret, or an approval from outside the team
needs the full `sessions/<card>/readiness.md` instead, and this block points to it.>

Verdict: <READY, nothing needed from the owner | READY, the open questions answered | NOT READY, what is missing>

Card check: <PASS | the gaps `python3 core/scripts/card_check.py <card>` named, each with who answers; its questions are in the open questions>

## Open questions (intake)

| # | Question | Recommended answer | Decision |
| --- | --- | --- | --- |

## Goal list

<One row per vertical slice. Every requirement of the card maps to a slice, separated by `;`; anything added is marked not
in the card. Criteria: 3 to 5 per slice, separated by `;`, each one a thing a test can check. Expected size: changed lines
outside tests, a number; a slice over about 200 is split before slice one.>

| # | Slice | Requirement | Criteria | Expected size | Estimate | Actual | Done by | QA verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |

## Requirement-to-test map

| Requirement | Test | First failure |
| --- | --- | --- |

## Path table

<The card's central rule in one sentence, then every path that can break it.>

| Path | Test, or the line that shows it cannot be reached |
| --- | --- |

## Misuse table

<Required when Touches names anything but none. Who could misuse the rule, the input they control, and what the code must
refuse, each row with its test. Survey the inputs the code reads from real data first (logs, transcripts, payloads); an
input shape not listed here is refused. Area: the words of Touches the row is about. sign-in, access, public-endpoint and
money each need a row that names them.>

| Area | Who | Input they control | What the code must refuse | Test |
| --- | --- | --- | --- | --- |

## Gate log

<One row per gate per attempt, written when it happens. Full commit ids. A changed base or head invalidates a row:
keep it and add a new one. Verdicts: PASS, FAIL, CANNOT-VERIFY for QA (the QA helper also ends each pass in
`qa-report.md` with the line `Verdict: <word>`, which the close reads; done needs a last verdict of PASS, or a recorded `SKIPPED: <reason>` and an approver's yes); IN-PROGRESS, NOT-YET-REVIEWED (with the time of
the last check), REVIEWED (with each finding's verdict) and FINDING for the rest.>

| Time UTC | Gate | Repository | Base | Head | Verdict | Evidence |
| --- | --- | --- | --- | --- | --- | --- |

## Evidence store

<One row per file derived from production, kept with `slot.py . evidence put`, copied from the row it printed. Never
the file itself.>

| What | Key | Version | sha256 |
| --- | --- | --- | --- |

## Interaction log

<One row per message from the person, written when it arrives. One cause: criteria, direction, verification, tooling,
collision, approval-gate, intake, other.>

| Time | Phase | Cause | What was needed | Why | The answer that already existed |
| --- | --- | --- | --- | --- | --- |

## Tasks

<Only when the session has no task tool; delete this section otherwise. One line per task, seeded from the goal
before the first edit. Mark the one in progress; tick a task when its check passes.>

- [ ] <outcome, with its check> (in progress)
- [ ] session closed, shared with the team

## Next

<Where the next session starts, concrete enough to take cold.>

## Open

- <question or loose end, and who settles it>

## Decisions

<By is the person who decided, or `assumed, not asked` when the session settled it alone (from a README, by inference,
or by choosing a design). The person confirms or overturns each assumed row.>

| # | Decision | By | Date |
| --- | --- | --- | --- |

## Approved text

<The exact text of anything sent or run on an approver's yes, word for word, with who said yes and where. "none" when
nothing was gated.>

## Close-out

### Memory promotion

<One row per interaction whose cause is not intake or approval-gate, a scope or direction change by a person among
them. Close is blocked until every row is filled. Calling it "a product decision" is not by itself a reason for no durable
lesson: say what the session should have done differently.>

| Interaction | Action taken | Where |
| --- | --- | --- |
| <row> | <new entry \| corrected entry \| runbook update \| no durable lesson: reason> | <file> |

### Runbook

<System facts this card learned, each staged for its system or flow runbook in this session. One entry, read at close: a system with no
runbook gets one only when its staged file is named here.>

runbook: <the staged paths | none learned | left in <where>, when the workspace has no runbooks folder>

### Lesson

<At most one: cue, lesson, scope, evidence, contrast. Or `no durable lesson`.>

### What would have made this card need no improvable interaction

<One sentence.>
