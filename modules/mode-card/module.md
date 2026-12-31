---
name: mode-card
version: 0.28.0
depends:
  - core
  - planning
  - practices
kind: card
slots:
  tracker: read claim comment
  code-host: open-review describe status findings
optional_slots:
  monitoring: query
  evidence: put
---

# mode-card

One work item from intake to done: a premise check before anything is built, slices with their own checks, an independent pass before sharing, and a close that turns every correction into memory.

The part's text, `modes/card.md` in this folder, is read from the product. What the team adds or decides otherwise stands in the workspace's `modes/card.md`, which it edits directly: it wins.
