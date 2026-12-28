# Roadmap

What is planned and not built yet. An item here is not a promise of a date. Each one names what it adds and what it
waits on.

When two goals pull against each other, the order is **security, then quality, then velocity**.

## Now: make what is here work

No new features beyond these until they are closed. What comes after is planned then.

| What | Why |
| --- | --- |
| A run finishes without stopping for its owner (#320, #329) | The owner answers everything before the start. One whole pilot run has to prove it, with its numbers written down |
| The card agent takes its first real item (#330) | It has never worked on a real item, so nothing is measured yet |
| One place to see every controller and its open questions (#398) | A person with several runs has to visit each window. The lists of sessions and questions are built; questions asked only in a chat are still missing |
| Faults found in real runs (#460, #461, #463, #464, #465) | Each one stops a run or a session for no good reason |
| A fix after a review brings no new fault (#456) | Review rounds that find what the last fix broke cost the most time |
| The security areas not simulated yet (#452) | Security comes first |

Not planned: setup suggesting the review and QA settings (T136, left out when #81 was closed).

## On trial: unattended delivery for low-risk work (released in 0.9.0)

The card agent takes Green work through to ready for release with nobody at the keyboard, and a person still signs
every release.

- It is kept or dropped on the measured results, as any part was. The bar: kept if at least 14 of the first 20 Green
  items are signed unchanged (owner, 2026-12-16). `event.py report` prints the "green delivery:" line and reads the
  bar from `GREEN_BAR` in `core/scripts/event.py`, the one place it is written in code.
- What comes next is decided on that line. A fix round after a failed Green check, and a spec sign-off that lets Amber
  work through, wait on it.

## Later

Useful on one machine, not yet general enough for every team. Each waits on a team asking for it.

- A guard on load generators, so a test cannot be pointed at a shared or live system by mistake.
- A shared queue for heavy test runs, so parallel sessions on one machine do not starve each other.
- A notice to a person when the model's API fails mid-run, rather than a silent stop.
