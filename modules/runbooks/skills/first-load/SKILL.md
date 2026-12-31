---
name: first-load
description: Load a team's systems into draft runbooks on day one, read-only, from the code repositories and document folders a person points at. Use for "load our systems", "first load", "write runbooks from this repository", "what skills would help us".
---

First run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/parts.py --ws . check runbooks`. If it exits non-zero, tell the person what it printed and stop: the workspace has not turned this part on, and only a person turns it on.

Run in the workspace. If `runbooks/README.md` is missing, copy `${CLAUDE_PLUGIN_ROOT}/modules/runbooks/seeds/` over the workspace
first. Open through the core `session` skill (kind `adhoc`, subject `first-load`), start the record from
`${CLAUDE_PLUGIN_ROOT}/modules/runbooks/templates/first-load/session.md`, then follow "Setting up" and "The first load" in
`${CLAUDE_PLUGIN_ROOT}/modules/runbooks/modes/runbooks.md`, then the team's `modes/runbooks.md` if it exists: the team's words win,
over anything here too.

- `RB` is `python3 -B "${CLAUDE_PLUGIN_ROOT}/modules/runbooks/scripts/runbooks.py"`: `pin`, `inventory-check`, `flows`.
- The session summariser is `python3 -B "${CLAUDE_PLUGIN_ROOT}/modules/runbooks/scripts/session_summary.py" <folder> --out
  sessions/first-load/skill-usage.md`. The person names the folder. Never read a transcript yourself.
- Templates: `${CLAUDE_PLUGIN_ROOT}/modules/runbooks/templates/system.md`, `flow.md`, `skill-proposal.md`, and under `first-load/`:
  `inventory.md`, `writer-brief.md`, `questions.md`, `unblock-list.md`, `skills.md`.

Three things never bend. Nothing is run against any system, a test environment included. Every draft says it is a
draft: a stamp on each traced step, `not-yet-replayed` on each flow. A drafted skill is a proposal until
a person approves it by name.

Finish with the health check and tell the person what is a draft, what is asked of them (`questions.md`,
with each row marked `assumed, not asked` to confirm or correct, `unblock-list.md`, the skill proposals), and that replay is the next step once they have a test environment.
