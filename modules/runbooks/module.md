---
name: runbooks
version: 0.28.1
depends:
  - core
kind: adhoc
seeds:
  - seeds/runbooks/README.md
---

# runbooks

What a team knows about its systems, as system runbooks and flow runbooks with an index. Loaded from code on day one
as drafts, kept true by every session that learns something, and verified by replay once the team has a test
environment. Needs only the core.

The part's text, `modes/runbooks.md` in this folder, is read from the product. What the team adds or decides otherwise stands in the workspace's `modes/runbooks.md`, which it edits directly: it wins. The team also owns `runbooks/README.md`, which it gets as a seed.
