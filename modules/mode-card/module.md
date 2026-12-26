---
name: mode-card
version: 0.18.1
depends:
  - core
  - planning
  - practices
kind: card
seeds:
  - seeds/modes/card.md
slots:
  tracker: read claim comment
  code-host: open-review describe status findings
optional_slots:
  monitoring: query
  evidence: put
---

# mode-card

One work item from intake to done: a premise check before anything is built, slices with their own checks, an independent pass before sharing, and a close that turns every correction into memory.

The team owns `modes/card.md` once setup has copied it, and edits it directly: it wins over the skill.
