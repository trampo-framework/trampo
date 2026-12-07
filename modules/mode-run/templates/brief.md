# Brief: <item id>

## Goal
One sentence: the end state, in the item's own words.

## Done when
The observable end state, each point checkable. Nothing here says "to confirm".

## Reads
The files to read before anything else: the item's session record, `modes/card.md`, `sessions/<run>/readiness.md`, the run rules.

## Rails
- You cannot ask a person. Every answer you need is in the files above or it is a park.
- You work in your own worktree and your own branch. A worker writes no outward state: no push, review request,
  tracker or chat write, deploy, merge or release. Those are the controller's, done from three files in your record: a line
  `Commit: <id>` in `sessions/<item>/report.md`, your proof in `sessions/<item>/proof.md` (the card mode's proof
  template) and one question for a person in `sessions/<item>/ask.md` (one line, then its options). What the controller
  did for you is in `sessions/<item>/outward.md`: read it when you start again. Before your first edit, write the work
  area you change to `sessions/<item>/area.md` (its repository or folder, then one path per line) and report: edit there
  once `outward.md` says it is yours.
- A refusal stops the item. When a hook, the sandbox or a permission refuses a command, park with the exact command
  and the words of the refusal. Never reach the same effect another way: not another tool, a script, a peer or a
  plugin or MCP tool, which run outside the sandbox.
- You never read production. A step that needs a production read is an ask in your report, never attempted: a
  person reads production through the redacting monitoring slot, in their own session.
- Never delete recursively on a path that starts with a variable, and never stop processes by pattern: name the
  path, and the process id you started.
- Fetch before reading. Delegate wide reads to a helper and keep only its digest.
- Write state down in `sessions/<item>/` as you go: a compaction drops what is only in your head.
- Before you call anything done, send a helper to try to falsify it. Its pass is appended to `sessions/<item>/qa-report.md` and ends with one line: `Verdict: PASS`, `Verdict: FAIL` or `Verdict: CANNOT-VERIFY`. The close refuses done unless the last verdict is PASS; anything else is fixed and checked again, or parked. If there is no way to check it now, write `Verdict: SKIPPED: no way to check it now, <reason>` and park: you cannot ask a person, and only an approver's yes lets a skipped card close as done.

## Park
Park only for something irreversible or something only a person can give. To park, state what is missing, who owns it, and the observable condition that resumes the work.

## Report
Your final message is the report, and the same text goes to `sessions/<item>/report.md`: a line `Commit: <id>`, each acceptance point marked PROVEN or NOT PROVEN with its evidence, and what a person must do.
