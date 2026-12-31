---
name: mode-adhoc
version: 0.27.0
depends:
  - core
kind: adhoc
optional_slots:
  tracker: read
  ask: notify
---

# mode-adhoc

Work that is not a card or a triage: research, a write-up, a spike, a change to the workspace itself. One record per subject, resumed from its own Next, Open and Decisions.

The part's text, `modes/adhoc.md` in this folder, is read from the product. What the team adds or decides otherwise stands in the workspace's `modes/adhoc.md`, which it edits directly: it wins.
