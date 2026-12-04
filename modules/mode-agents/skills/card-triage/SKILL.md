---
name: card-triage
description: Triage new work into small, low-risk, testable items as drafts; create an item only on a recorded approval. Use for "triage for the agent", "any easy items".
---

Follow the Card triage section of `modes/agents.md`. Drop anything whose work would take a strong action (send outside the team, publish, change live data, delete data, release, create a tracker item), production writes among them, or that touches data, money, credentials, secrets, infrastructure, cloud or schema changes. Fill drafts from `${CLAUDE_PLUGIN_ROOT}/templates/draft.md`, and run the core `readiness` skill on each draft before it is shown: its checks and questions go in the draft's Readiness block. Creating an item is always draft, show, wait: `tracker create` is gated and opens only on an approver's yes naming the draft.
