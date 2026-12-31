---
name: card-triage
description: Triage new work into small, low-risk, testable items as drafts; create an item only on a recorded approval. Use for "triage for the agent", "any easy items".
---

First run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/parts.py --ws . check mode-agents`. If it exits non-zero, tell the person what it printed and stop: the workspace has not turned this part on, and only a person turns it on.

Follow the section Card triage of `${CLAUDE_PLUGIN_ROOT}/modules/mode-agents/modes/agents.md`, then the team's `modes/agents.md` if it exists: the team's words win. Drop anything whose work would take a strong action (send outside the team, publish, change live data, delete data, release, create a tracker item), production writes among them, or that touches data, money, credentials, secrets, infrastructure, cloud or schema changes. Fill drafts from `${CLAUDE_PLUGIN_ROOT}/modules/mode-agents/templates/draft.md`, and run the core `readiness` skill on each draft before it is shown: its checks and questions go in the draft's Readiness block. Creating an item is always draft, show, wait: `tracker create` is gated and opens only on an approver's yes naming the draft.
