---
name: mode-triage
version: 0.17.0
depends:
  - core
  - planning
kind: triage
seeds:
  - seeds/modes/triage.md
  - seeds/incidents/index.md
  - seeds/incidents/decisions.md
  - seeds/incidents/HANDOVER.md
optional_slots:
  tracker: search move create attachments fetch
  monitoring: alarm query
  evidence: put
---

# mode-triage

An alarm, a notice or a report from arrival to a record the next person can use, whether it turns out to be something or nothing.

The team owns `modes/triage.md` once setup has copied it, and edits it directly: it wins over the skill.
