---
name: mode-coordinator
version: 0.28.1
depends:
  - core
kind: adhoc
---

# mode-coordinator

One list of every session of the workspace on this machine, for a person with several controllers open: what each one does, needs next and waits on, which one is closed, and the line a person types to open it again. A coordinator keeps only small things itself. Building, reviewing and releasing parts of a product go to a controller.

A second view, `asks`, lists every open ask of those sessions with an id, so that the person hears each one once.

`watch` waits in the background and ends when a controller has a new ask, which wakes the coordinator.

The lists only read. The watch writes one empty mark of its own. Nothing calls a slot, and nothing runs until somebody starts it. The coordinator's own session files under the kind `adhoc`.

The part's text, `modes/coordinator.md` in this folder, is read from the product. What the team adds or decides otherwise stands in the workspace's `modes/coordinator.md`, which it edits directly: it wins.
