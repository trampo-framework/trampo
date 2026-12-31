---
name: card
description: Drive one work item (a card) end to end in a Trampo workspace, from an intake gate through slices, an independent check, review and release, then turn what a person had to say into memory. Use for "run this card", "start the card", "work on <card id>", "close the card".
---

First run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/parts.py --ws . check mode-card`. If it exits non-zero, tell the person what it printed and stop: the workspace has not turned this part on, and only a person turns it on.

Open through the core `session` skill (kind `card`, subject the card's id), then follow
`${CLAUDE_PLUGIN_ROOT}/modules/mode-card/modes/card.md`, then the team's `modes/card.md` if it exists: the team's words win,
over anything here too. The record starts from
`${CLAUDE_PLUGIN_ROOT}/modules/mode-card/templates/session.md`, copied to `sessions/<card>/session.md`; the comment that puts the evidence
on the card is filled from `${CLAUDE_PLUGIN_ROOT}/modules/mode-card/templates/proof.md`. At intake, run the core `readiness` skill on
the card before its open questions are asked: its questions join them, and its verdict goes in the record's
Readiness block.

The main thread reads, decides, records and gates. Helpers implement, check and review; each brief tells the helper to
do the work itself, to seed its own task list (without a task tool, in `sessions/<card>/tasks-<helper>.md`, given by its full path, a different name for each helper), and what its check must prove. Production reads follow the rule in `AGENTS.md`: the redacting monitoring slot only, from the main thread or its
read-only helper, never from a sandboxed worker. Close through the `session` skill.
