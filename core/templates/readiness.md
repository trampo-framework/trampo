# Readiness: <run or item>   <date>   Verdict: READY | READY FOR <items> | NOT READY

## Capability checks
Each access or tool a worker needs, the read-only check that proved it, and the result. The worker credentials: the
probes under `run: probe_must_pass` and `run: probe_must_fail`, and what each gave.

## Hosts
One line per item: the hosts its work dials and no more, each one listed under `run: allowed_domains`.
`- <item>: <host>, <host>`, or `- <item>: none`. Dispatch gives the worker exactly its line and refuses an item with no line.

## Domain values
One line per item: each value its acceptance criteria leave open (a data source, the coverage, an edge case, a list's
contents, a default), with its answer or the default the owner accepted. `- <item>: <value>: <answer>; <value>: <answer>`,
or `- <item>: none`. Each open one is a line in the one ask below; dispatch refuses an item with no line or an unsettled one.

## Probes
One line per tool command an item's worker needs, run by `run.py probe <item> --worktree <dir>` under that worker's
sandbox before any dispatch: `- <item>: <command>`. Every failure goes in the one ask below.

## Questions
Each with a default. A question is `<number>. <item>, <item>: <question>`, or `<number>. <question>` when it holds every item,
and a line `<number>. <answer>` under `## Answers` or `## Accepted defaults` settles it. Indent the lines that carry one on.
Write `1. none` when there is none: any other line here, this text too, or a number used twice, stops every dispatch. So
does a heading that is almost one of these: keep the exact ones, or use a name of its own.

## Answers
`<number>. <answer>`, with who answered and where (a typed message, or an ask-slot reply by an approver).

## Accepted defaults
Questions the owner left to the default: `<number>. <default>`.

## Kept decisions
One line per decision of memory/shared/decisions.md this run used instead of asking: `- <the entry's heading>`, or `- none`.
Replace this text: `event.py report` counts the lines and gives no count with any other line here. Dispatch reads none of
them: a value still goes on its item's line above, and a kept decision settles no gate.

## Gates
One line per item: each gated action it will reach, and how it is settled. `- <item>: <action>: <how>; <action>: <how>`, or
`- <item>: none`. A gate is settled by `yes <approver>, <where they said it>`, `grant <heading>` of a standing grant in
memory/shared/grants.md, or `after done` for a step that comes after the item is done. Anything else is open, a bare
name too, and dispatch refuses the item. The line opens nothing: every gate still checks for itself.

## Left out
Items not ready and why.
