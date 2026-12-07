## Proof: a measured query

Measure what the finding claims with one bounded, read-only query, and let the number decide.

1. Write the query before you run it: what it counts, over which window, and the number that would show the finding holds.
2. Run it read-only, bounded in time and rows, and keep the query and its output. Counts and single values only: no
   person's data goes into your evidence.
3. The number shows the finding does not hold: your verdict is `not-affected`, and the query and its output are the
   evidence; without them it is not read.
4. The number shows it holds and a change ends it: your verdict is `candidate`, with the change and its size.
5. No query you may run settles it: your verdict is `escalate`.
