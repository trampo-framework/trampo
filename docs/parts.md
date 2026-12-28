# Taking only some parts

Every part ships in the one `trampo` plugin; a workspace uses the parts its setup chose. Each part lists what it
needs.

| Part | Needs | Notes |
| --- | --- | --- |
| core | nothing | rules, hooks, protocols, setup, session, readiness, doctor, the slot runner, the mock adapters and a findings adapter that reads a sheet |
| mode-adhoc | core | a session with a record |
| mode-card | core, planning, practices, tracker slot; code-host slot to open and read the review; evidence slot optional | one item from intake to done |
| mode-triage | core, planning, monitoring and evidence slots optional | alarms and notices, and the support week |
| mode-review | core, code-host slot | evidence rules checked in code |
| mode-run | core, planning, practices, tracker, ask and code-host slots, mode-card | the controller; readiness, which it calls before the first dispatch, ships in the core |
| mode-coordinator | core | one read-only list of the sessions of the workspace on this machine and a watch for new asks, for a person with several controllers open; no slot, no template of its own |
| mode-agents | core, planning, tracker, ask and code-host slots; monitoring for the release monitor; findings and packages optional; mode-card for the card worker, mode-review for the review worker | card agent, review agent, agents monitor, release monitor, card triage |
| runbooks | core | system and flow runbooks, the first load from code, replay; no slot, no other mode |
| planning | nothing | write-epic, write-task-description, write-acceptance-criteria, and estimate-story-points which the other three call; drafts only, never calls a tracker |
| practices | nothing | reproduce-first, code-principles, watch-change, grill-me; no slot, no other part |

Each part's `module.md` declares the slot verbs it calls, needed or optional, and a workspace uses only the slots
the core and the parts it lists under `parts:` declare. A part that needs a slot works against the mock until the team fills the slot. A part never reaches an outside system except through a slot.

The planning and practices parts need not even the core: install either one alone. They ship only skills a mode calls as a step, so the modes that call them need them.

The runbooks part is the first example of taking one part with the core and nothing else: [modules/runbooks/README.md](../modules/runbooks/README.md) shows the install, what it adds to a workspace and what it leaves out.
