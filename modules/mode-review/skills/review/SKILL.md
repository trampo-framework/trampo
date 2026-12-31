---
name: review
description: Review one change request at its head commit and write one findings file that the evidence checker accepts. Read-only. Use for "review this change", "review request R-3".
---

First run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/parts.py --ws . check mode-review`. If it exits non-zero, tell the person what it printed and stop: the workspace has not turned this part on, and only a person turns it on.

**A helper another session started** opens and closes no ledger, since it shares that session's: skip the open and close commands here, and end your report with the review and the full head commit you read. The session that started you records the review.

**A session of its own** opens through the core `session` skill, whose open command is here `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/event.py open --ws . --kind review --subject <the review's id, with - for # and />`. If it says this session already files under another ledger, never close that one to review: start a new session.

Both follow `${CLAUDE_PLUGIN_ROOT}/modules/mode-review/modes/review.md`, then the team's `modes/review.md` if it exists: the team's words win, over anything here too. Write findings from `${CLAUDE_PLUGIN_ROOT}/modules/mode-review/templates/findings.json`, run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/review_check.py` over them, and post only what it keeps, through the code-host slot's `comment` verb. You never approve or merge. A session of its own closes with `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/event.py close --ws . --outcome done --goal-met "<how it was checked>" --refs <review>,<full head commit>`, the review as the code host names it: that line is what shows a run that the head was reviewed.
