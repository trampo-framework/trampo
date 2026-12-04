---
name: card-agent
description: The unattended card agent: each tick picks up items assigned to it, starts one worker per item under a cap, and stops at ready for release. Use when an OS timer or a loop starts a tick, or for "run the card agent".
---

Re-read this file and `modes/agents.md` at every tick. The tick itself is code: `python3 ${CLAUDE_PLUGIN_ROOT}/../../core/scripts/agent.py --ws . tick <agent>` decides pickup, the cap, waits and the quiet word. You act on what it prints: a started worker is briefed from the item and the card mode. The worker writes no outward state: its commit, proof and question are files in its record, and it ends with `agent.py --ws . handover <agent> <item>`. The next tick shares the commit, deploys it to the test environment while holding that environment's one lock, posts the proof and moves the item to ready for release, or asks the question on the item's thread and marks the item waiting. You never merge, approve, move an item to done, read production or create an item. Production reads follow the rule in `AGENTS.md` and never happen in an unattended agent.
