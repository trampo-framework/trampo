# Mode: change-request review

One review is one change request at one head commit. It is read-only: no edits, no git writes, no network, no credentials. Ledger kind: `review`.

## Inputs

The brief (review id, head and base commits, worktree), the change's description and diff (the whole base-to-head diff every round), earlier comments and replies, the item's acceptance criteria, the team's standards and suppressions in memory, and the checked-out code at head.

## How

Read the brief and the item, then the whole diff, then what was already said before forming any finding. Read each changed file whole at head, and callers where a contract changed. Check the change against the item's acceptance criteria: a missing one is a finding only when the change claims to deliver it. Read the team's standards (`memory/review/standards.md`), suppressions and accepted lessons: a finding that breaks a standard cites its id at the start of its body and takes its severity, and an accepted lesson that says a class of finding was wrong in this code wins over your reading unless that code changed (say so in the body if it did). One finding per defect: other places with the same defect are named in its body. A defect already fixed at head is not a finding. A secret seen in the diff is a security finding that quotes the variable's name, never its value, and no field carries personal data. When the practices module is installed, read its skill `practices/skills/code-principles` before judging structure. Give each finding a `family` beside its free `category`: one of the words the findings template lists, `other` when none fits. Draft findings, then run the evidence rules on each.

## Evidence rules (enforced by `review_check.py`)

1. Anchored at head: the path is a file inside the worktree, reached without a link and at most 8 MB (the other end of a cross-file defect too), and the lines are in the file at head.
2. Quoted: the quote is the cited lines' text.
3. Near the change: within 10 lines of a hunk, or naming the other end of a cross-file defect.
4. Absence is proven by a search: any claim that something is not there carries the command and its result.
5. A defect, not a preference. A suggested fix is optional and traced before it is given.
6. A finding refuted on code that has not changed since is never raised again, unless it is a security finding.
7. A finding that repeats an open one (same path and category, within 3 lines) is not raised, unless it is a security finding.
8. The team's suppressions (`memory/review/suppressions.md`) drop or downgrade a class people rejected before, never a security finding.

## Severity and volume

BLOCKER: merging breaks production, loses data or opens a hole, and you can name the input. MAJOR: a real defect with limited reach or a missed claimed criterion. MINOR: correct today but fragile. NIT: style only, recorded, never posted. Downgrade when unsure, except a security finding: when goals pull apart the order is security, then quality, then velocity, so a security finding is never downgraded or left out to save time, is posted over the cap, and one the evidence rules drop goes into the summary as unchecked. Fewer, true findings: at most 12 are posted, worst first. Questions are not findings: say them in the summary as unchecked.

## Posting

Only what the checker keeps, through the code-host slot's `comment`. The agent reviewing never approves, merges or resolves a finding.
