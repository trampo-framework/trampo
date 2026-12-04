# Roadmap

What is planned and not built yet. An item here is not a promise of a date. Each one names what it adds and what it
waits on.

When two goals pull against each other, the order is **security, then quality, then velocity**. The releases below
follow it: the review and findings agents come before the colours, and the colours before unattended delivery, so
that delivery runs only once both checks it relies on are in place.

| Release | Adds | Why it is here |
| --- | --- | --- |
| 0.6.x | Hardening | The differences from the practice it was built from, listed under "Known differences" in the 0.6.0 entry of `CHANGELOG.md` |
| 0.7 | Findings agent | Every finding decided, unattended; security is the first setup |
| 0.8 | Approval colours | Grades work Green, Amber or Red from the gates and the two agents' findings |
| 0.9 | Unattended delivery for low-risk work | Uses the colours; starts with Green work only |

## 0.7: Findings agent (agents module)

An unattended agent that reads a team's findings and decides each one. Security is the first ready-made setup.

- Findings come through a new slot from any source: a scanner, an imported report, or a sheet the team keeps.
- Each finding gets a decision every tick: an approved rule settles it, a read-only proof clears it, a person is
  asked, or an item is drafted for a person to create. A finding with no decision is "not a pass".
- The team's setup file says which sources are in scope, which severities to act on, how a finding is proved, and
  where results go: an item, an ask or a report.
- For code teams, the review agent gains a security pass on each change, and a security finding blocks the change
  until a person resolves it. It is never downgraded by a quality or speed argument.
- Findings go into the same shared memory and telemetry ledger as the review agent's.

Builds on: the review agent and the agent foundation (`mode-agents`). Next up.

## 0.8: Approval colours

Every card gets a colour before work starts, and again before release.

- Green: low risk, the gates pass, and neither agent has an open finding.
- Amber: needs a person's sign-off at the named step.
- Red: out of bounds for an agent; a person drives it.

Builds on: the approval gates and the two agents' findings. Waits on: 0.7.

## 0.9: Unattended delivery for low-risk work

Letting the card agent take low-risk work through to ready for release with nobody at the keyboard, as the next
experiment.

- It takes Green work only, and a person still signs the release.
- It is kept or dropped on the measured results, as any part was.

Builds on: `mode-agents`, its card agent and the colours. Waits on: 0.8.
