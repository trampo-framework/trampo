## Proof: a test written first

Write the check that would fail while the finding holds, and run it against the head of what the finding is about.

1. Write the check in your own folder, never in the work it reads, and run it as a read of the head.
2. Keep the check, the command that ran it and its output.
3. The check passes where the finding says it fails: the finding does not hold here. Your verdict is `not-affected`, and
   the check and its run are the evidence; without them it is not read.
4. The check fails as the finding says and a change would make it pass: your verdict is `candidate`, with the change and
   its size.
5. You cannot write or run a check that settles it: your verdict is `escalate`.
