---
name: retro
description: Question the process after a piece of work, and judge whether an earlier change to the working instructions helped. Use at the close of a card or a triage, for "run a retro", "did that change help", "judge last month's edits", "what should we change".
---

# Retro: learn at each close, judge each edit later

Learning happens in four places. The first two run at every close and are part of the mode. The third is a person-run
pass over several sessions. The fourth is the periodic review, on the cadence the team set. (An unattended weekly run is
not part of this release.)

`EV` means `python3 -B "${CLAUDE_PLUGIN_ROOT}/core/scripts/event.py"`.

## 1. At each close: promote, one lesson, then question the process

1. **Promotion, for every prompt that changed the work** (every touch whose cause is not `intake` or
   `approval-gate`): a new memory entry, a corrected entry, a runbook or instruction update, or `no durable lesson`
   with the reason. The close is blocked until the table in the record is complete.
2. **At most one lesson**, written in the record: `cue` (the shape of the situation, not this work's facts), `lesson`
   (an operation on a named file), `scope` (how the team works, or what it knows), `evidence` (causes and session
   ids) and `contrast` (one earlier session where the same cue went the other way). No contrast means
   `no durable lesson`.
3. **The retrospective** questions the process, not the facts: a gate that did not earn its cost, a template field
   nobody filled, a cause that never discriminates, a question asked twice. What it finds edits the workspace's
   `modes/<mode>.md` or the template now, in this session, not as a described intention. That file holds only what the
   team adds to Trampo's text or decides otherwise; it is made when it is missing, and edited directly. A change to a gate, a grant, a slot, a core rule, or the workspace's own `AGENTS.md` or `CLAUDE.md` is out of bounds here: it becomes a proposal for an
   approver.

## 2. Judging an earlier edit

An edit is not assumed to help. Every start line in the ledger carries `modes_sha`, a hash of the mode texts, Trampo's and the team's,
so sessions before and after an edit can be told apart.

1. Read the numbers: `EV report --ws . --since <day> --until <day>` for the window before the edit and the window
   after: sessions, touches per session by cause, blocks, outcomes, repeated failure classes.
2. Give the edit one verdict, with the cohort sizes beside it:
   - `too-early`: fewer than 20 sessions of that mode on either side. This is a valid answer, and the usual one.
   - For a change to unattended Green delivery, the measure is the "green delivery:" line of the report: signed
     unchanged against the bar of 14 of the first 20, with the cost per item beside it.
   - For a change to the review process, the measure is the "review:" line: rounds after the first push and the
     important findings that got past the self review, with each family that came back on two or more items.
   - `confounded`: another edit landed in the window, or the mix of work shifted. It wins over `hurt`.
   - `helped`, `no observed effect` or `hurt`: the measure the edit named moved the right way, did not move, or moved
     the wrong way.
3. `hurt`, or `no observed effect` in two windows, proposes reverting the edit.
4. Write the verdict beside the edit, in `memory/dev/improvements.md` where the team keeps its list of process edits, a
   table with the columns `edit | date | measure | by how much | verdict | cohorts` (the verdict one of `too-early`,
   `confounded`, `helped`, `no observed effect`, `hurt`; the cohorts the session counts before and after), in a later
   session than the one that made it. The health check names a row that lacks any of them.

## 3. One bounded edit

From the numbers, find the largest gap and the one mechanism behind most of it, on two or more named sessions. Make
one small edit to a mode file, a template or a runbook, naming the measure it should move and by how much, or write
`no edit this time`. Check it against past work it was not written from before it lands, and ask the person: keep or
reject. An edit the list shows as rejected is not proposed again without new evidence.

A repeat is found by its fingerprint, not by reading: `EV report` prints every `<system>:<failure-class>` seen in more
than one session, and `memory/shared/known-issues.md` holds the sightings.

Review findings repeat by family, hardly ever by their free label. The report's "review:" line shows each family of
`memory/review/findings.md` that came back on two or more items, the most common first, with the labels behind its number,
such as `bound 3 on 2 items [page-size 2, retry-cap 1]`. It covers only the important findings the self review missed on
items that a run's phase log moved to Ready for release in the report's window. Count the important rows it leaves out by
hand, such as those of card sessions outside a run, by the Family column and together with the rows it covers: a family on
two or more items is a repeat, and `other` or an empty cell never is. Propose a standard for the most common one only, and
name the labels behind the number. When the line says "not counted", the table lacks the columns it names: the count needs `Item`,
`Class`, `Severity` and `Caught by the self review`, in any letter case. Rename them in the file, then run the report again.

## 4. The periodic review

Every `retro.every_days` days (in `workspace.yaml`), or when a person asks, review the last `retro.window_days` days. It
is a session like any other: open one with `--kind review --subject review-<date>` and close it when the file is written.

1. On git, share first (`sync.py`), so the count covers what colleagues have shared. On a shared folder the count covers
   the folder as it has been delivered.
2. **The numbers come from a command.** Run `EV stats --ws . --since <first day of the window>`. Its first line is the
   totals line: how many sessions ended and how, how many of those stopped at least once, how many are still open, and
   how many named people wrote them. It counts sessions, never ledger lines. A team of five whose line says one person
   is a review of one copy: say so in the file. Its second line, `measures:`, gives the share of critical and high
   findings that got a verdict within 1 day and within 7 days, with the counts, and the fixes in the wrong place the
   review agent counted (a finding met again in a later run after the change was updated). Quote it beside the totals line.
3. Every number in the review is copied from that output. Write "6 of 13 sessions stopped", never a count of lines.
4. Write `retros/<date>.md` with the totals line quoted word for word, and two sections under exactly these headings:
   - `## Repeated causes`: each failure class `EV stats` lists under repeats, with its sessions and what would stop it
     (the edit made under part 3, the entry in `memory/shared/known-issues.md`, or why nothing changes). When there is
     none, write "None found" and how many sessions were compared.
   - `## Standing warnings`: run the health check and list every warning. One the previous review also lists has stood
     for more than a window: beside it write the fix made now, or the person asked to decide and the date.
5. The health check fails a review file without either section, and counts the newest file's totals line again over
   the same window: a line that no longer matches means work arrived since, so run `EV stats` again and correct every
   number taken from the old line.


## 5. Measuring a change with an eval

Use this when an edit is judged on what a model writes, not on how sessions went: a skill's description (does it trigger
when it should), a skill body, a rule in `AGENTS.md` (an approver's yes first, in the workspace's own), a memory read trigger, or a prompt the team ships in its own
product. Part 2 judges an edit over weeks of sessions; an eval judges it in one sitting, and it is only as good as these
rules make it.

1. **Inputs are real.** First choice: real requests from the ledger (`telemetry/events/`) and the session records,
   personal details removed. Then tickets and bug reports, then 5 to 10 cases written by hand. Made-up cases come last
   and never stand alone, since they hold the happy path a real request rarely takes.
2. **The grader checks claims.** Each check is a yes-or-no claim a reader can verify ("the first sentence answers the
   question"), never a 1-to-5 score or "helpful and thorough". The judge is a different model from the one under test.
   Before trusting it, read a sample of its grades and rewrite every check whose grade you disagree with, and grade one
   output twice to see how much the grader itself varies.
3. **Measure the noise first.** Run the unchanged version several times on the same cases. The gap between its lowest
   and highest score is the smallest change you may keep. When the gain you are after is smaller, add repeats or cases
   before editing anything.
4. **Hold out a test set.** Split the cases at random before the first edit, about a third for test. Edits are written
   from the training cases only, and an edit never pastes a failing case into the instructions. Keep an edit only when
   both sets rise by more than the noise; training up with test flat means revert.
5. **One goal, a floor under every other measure.** Each climb raises one measure; the floor under the rest is their
   current test score less the noise. When quality is already near the top (about 95%), climb cost or speed instead,
   such as a cheaper model or less effort, kept while it stays above the floor.
6. **One change per round,** a fix to a cause, not a reworded line. After two or three rounds with no gain, stop editing
   and sort the remaining failures by cause: an ambiguous case, a harness error, noise, or a real failure.
7. **Finish at the version best on test,** and say so when its gain is within the noise: "within noise, do not merge".
   Write the result in `memory/dev/improvements.md` like any edit: the measure is the eval score with its noise, and the
   cohorts are the training and test case counts.

A score that rises while the output gets worse means the eval rewards the wrong thing. In one published case a support
reply's score went from 62% to 91% while the answer it needed moved from the first sentence to the third paragraph,
because the checks rewarded length. Read the outputs, not just the score.

Source: Anthropic, "Automating eval design and hill climbing" (2026-12-15).
