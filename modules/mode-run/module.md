---
name: mode-run
version: 0.25.0
depends:
  - core
  - planning
  - practices
  - mode-card
kind: run
seeds:
  - seeds/modes/run.md
slots:
  tracker: read move
  ask: ask notify
  code-host: status
optional_slots:
  code-host: steps
---

# mode-run

A set of work items driven to done in parallel: one background worker per item, sequenced on what each item waits for, with one run ledger, one phase log and one blocker register. It calls the core readiness step, which settles every question before the first worker starts.

Depends on: core, the tracker, ask and code-host slots, and the card mode (a worker runs the card loop). Takes nothing else.
