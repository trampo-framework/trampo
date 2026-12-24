# QA report: <card>

<Written by the QA helper, never by the implementer. One section per pass, appended; earlier passes stay. The head is the commit's full hash as `git rev-parse HEAD` prints it: a shorter prefix proves nothing to the review agent, and in a run a pass that names no commit holds the item. A later change of the item's own needs a new pass at the new head; merging the main branch in alone needs none for the run's close-out. A pass for an item that touches money, personal data or a security surface, or that fixes a bug, carries at least one
`Mutation:` line, one per guarded behaviour removed: the file, what was removed, `applied: yes` only when the change was
really made, the test and `failed` when it failed with the behaviour removed. Any other line, `applied: no` or a result
other than `failed` is no proof. Each pass ends
with its verdict line, exactly as below: at the start of a line, one of the three words, nothing after it. The last
verdict line in this file is the card's QA verdict, and the card closes as done only when it is PASS.>

## Pass <n>, <time UTC>, base <commit> head <full commit hash>

Given: <criteria: where they are; diff: base <commit> to head <commit>; runbooks: the ones named, or none>

Written by: <the helper's own statement of what it is and its session id; the hooks record separately who wrote the file>

| Criterion | What was done | What was seen | Result |
| --- | --- | --- | --- |

Mutation: <file> | <what was removed> | applied: <yes or no> | <test> | <failed or passed>

Limits: <what could not be checked, and why>

Verdict: <PASS | FAIL | CANNOT-VERIFY>

<When QA cannot run at all because there is no way to check it now, the pass is one line instead, with its reason:
"Verdict: SKIPPED: no way to check it now, <reason>". A card whose last line is a skip closes as done only on an approver's yes
naming the card, which the close command asks for.>
