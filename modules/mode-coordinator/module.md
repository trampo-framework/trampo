---
name: mode-coordinator
version: 0.27.0
depends:
  - core
kind: adhoc
seeds:
  - seeds/modes/coordinator.md
---

# mode-coordinator

One list of every session of the workspace on this machine, for a person with several controllers open: what each one does, needs next and waits on, which one is closed, and the line a person types to open it again. A coordinator keeps only small things itself. Building, reviewing and releasing parts of a product go to a controller.

A second view, `asks`, lists every open ask of those sessions with an id, so that the person hears each one once.

`watch` waits in the background and ends when a controller has a new ask, which wakes the coordinator.

The lists only read. The watch writes one empty mark of its own. Nothing calls a slot, and nothing runs until somebody starts it. The coordinator's own session files under the kind `adhoc`.

The team owns `modes/coordinator.md` once setup has copied it, and edits it directly: it wins over the skill.
