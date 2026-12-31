---
name: mode-triage
version: 0.28.0
depends:
  - core
  - planning
kind: triage
seeds:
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

The part's text, `modes/triage.md` in this folder, is read from the product. What the team adds or decides otherwise stands in the workspace's `modes/triage.md`, which it edits directly: it wins.
