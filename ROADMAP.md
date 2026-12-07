# Roadmap

What is planned and not built yet. An item here is not a promise of a date. Each one names what it adds and what it
waits on.

When two goals pull against each other, the order is **security, then quality, then velocity**. The releases below
follow it: the review and findings agents come before the colours, and the colours before unattended delivery, so
that delivery runs only once both checks it relies on are in place.

| Release | Adds | Why it is here |
| --- | --- | --- |
| 0.6.x | Hardening | The differences from the practice it was built from, listed under "Known differences" in the 0.6.0 entry of `CHANGELOG.md` |
| 0.8 | Approval colours | Grades work Green, Amber or Red from the gates and the two agents' findings |
| 0.9 | Unattended delivery for low-risk work | Uses the colours; starts with Green work only |

## 0.8: Approval colours

Every card gets a colour before work starts, and again before release.

- Green: low risk, the gates pass, and neither agent has an open finding.
- Amber: needs a person's sign-off at the named step.
- Red: out of bounds for an agent; a person drives it.

Builds on: the approval gates and the two agents' findings, released in 0.7.0. Next up.

## 0.9: Unattended delivery for low-risk work

Letting the card agent take low-risk work through to ready for release with nobody at the keyboard, as the next
experiment.

- It takes Green work only, and a person still signs the release.
- It is kept or dropped on the measured results, as any part was.

Builds on: `mode-agents`, its card agent and the colours. Waits on: 0.8.
