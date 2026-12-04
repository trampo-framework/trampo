---
name: core
optional_slots:
  tracker: search
  ask: ask notify
  monitoring: query
  evidence: put get
---

# core

The manifest of the core's own slot calls, declared the way each part declares its own: under `slots:` what it
needs, under `optional_slots:` what it works without, one line per slot with its verbs. The core needs no slot. It
searches the tracker for prior art, asks and tells people through the ask slot, reads production only through
monitoring, and keeps a file derived from production in the evidence store; each waits for a person while its slot
is not filled.
