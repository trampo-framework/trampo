---
name: mode-adhoc
version: 0.18.0
depends:
  - core
kind: adhoc
seeds:
  - seeds/modes/adhoc.md
optional_slots:
  tracker: read
  ask: notify
---

# mode-adhoc

Work that is not a card or a triage: research, a write-up, a spike, a change to the workspace itself. One record per subject, resumed from its own Next, Open and Decisions.

The team owns `modes/adhoc.md` once setup has copied it, and edits it directly: it wins over the skill.
