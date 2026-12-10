---
name: report-issue
description: Write up a problem with Trampo as a masked, ready-to-file issue that names nothing of the team. Use for "report an issue", "write up this problem", "I want to file a bug", "something failed, what do I send".
---

# Report an issue

Run, in the workspace, with a one-line note of what the person was doing:

`python3 -B "${CLAUDE_PLUGIN_ROOT}/scripts/report_issue.py" . --note "<what they were doing>"`

Add `--step "<the step that failed>"` and `--error "<the error text>"` when there is one (`--error -` reads it from
standard input). It writes `reports/issue-<date>.md` and nothing else, and sends nothing.

It collects the Trampo version, the platform, the failed step (a health check fault, or a block nobody cleared in the
ledger), the error text, the health check's output and the note. It masks the workspace path, the home folder,
repositories and remotes, item keys, email addresses, the approvers and the person at the keyboard, and anything that
looks like a secret.

Tell the person the file's path, then have them read it in full before they post it on the project's tracker or in a
pull request: a mask is a pattern guess, and a name that is spelled in an unexpected way can get through. If a line
should not be posted, they take it out. `TELEMETRY.md` at the root says what is collected and masked.
