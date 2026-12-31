---
name: triage
description: Triage an alarm, a notice or a report in a Trampo workspace, decide whether it is anything, investigate it if it is, and leave a record either way. Use for "triage this alarm", "what happened with this alert", "is this anything", "has this happened before", "open an incident", "close out the incident".
---

First run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/parts.py --ws . check mode-triage`. If it exits non-zero, tell the person what it printed and stop: the workspace has not turned this part on, and only a person turns it on.

Open through the core `session` skill (kind `triage`, subject the incident id, `--source` the channel), then follow
`${CLAUDE_PLUGIN_ROOT}/modules/mode-triage/modes/triage.md`, then the team's `modes/triage.md` if it exists: the team's words win,
over anything here too. An
incident folder starts from `${CLAUDE_PLUGIN_ROOT}/modules/mode-triage/templates/incident/`, copied to `incidents/<YYYY-MM-DD>-<slug>/`.

Triage records and explains; it never fixes. Production reads follow the rule in `AGENTS.md`: the redacting
monitoring slot only, counts and single values where no filter exists, never from a sandboxed or unattended worker. Read the reporter's own evidence before opening a terminal. Close
through the `session` skill, with the failure's fingerprint and whether prior art was found.
