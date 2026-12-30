---
name: coordinator
description: See every session of a Trampo workspace on this machine in one list (what each controller does, needs next and waits on, which one is closed) and get the line that opens a closed one again. Use for "what is every session doing", "which controllers are open", "what do my sessions need from me", "did a controller close", "start the coordinator".
---

First run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/parts.py --ws . check mode-coordinator`. If it exits non-zero, tell the person what it printed and stop: the workspace has not turned this part on, and only a person turns it on.

A coordinator keeps only small things itself, such as triage or a question to look into, or gives them to a helper. It coordinates, unblocks and delegates. Building, reviewing and releasing parts of a product go to a controller.

For one look, run the list and tell the person what it shows:

`python3 -B ${CLAUDE_PLUGIN_ROOT}/modules/mode-coordinator/scripts/sessions.py --ws .`

For every open ask of those sessions, oldest first with its id, run the same script with `asks`:

`python3 -B ${CLAUDE_PLUGIN_ROOT}/modules/mode-coordinator/scripts/sessions.py asks --ws . --told sessions/coordinator/session.md`

It leaves out the asks whose id stands under Log in that record. Its last line says whether a watch runs, or gives the line that starts one: only a session that stays as the coordinator starts it, as a background command, whose end wakes it when a controller has a new ask.

Both lists only read. To stay as the coordinator, open through the core `session` skill (kind `adhoc`, subject `coordinator`), then follow `modes/coordinator.md` in the workspace. The team owns that file and may have changed it; it wins over anything here. When the workspace has none, follow `${CLAUDE_PLUGIN_ROOT}/modules/mode-coordinator/seeds/modes/coordinator.md` as it is.

A line that opens a closed session is for the person to type. Never type it yourself, and never make one the list did not print.
