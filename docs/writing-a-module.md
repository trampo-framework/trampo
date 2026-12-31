# Writing a mode

A mode is a folder with one layout, whether it ships upstream under `modules/` in the `trampo` plugin or lives in a
team's own repository.

```
mode-<name>/
  module.md                    manifest: name, version, the parts it depends on, the ledger kind, the seeds, the slot verbs it calls
  skills/<name>/SKILL.md       thin: open through the core session skill, then follow the two texts below
  modes/<name>.md              the working instructions, read from the product; setup copies none of it
  seeds/...                    any file the mode needs in the workspace
  templates/                   the records the mode fills
  scripts/...                  only for a part with a program of its own: a view, or an agent kind's tick and FIELDS
```

- **The substance goes in the mode's text, `modes/<name>.md` in the part, not in the skill.** The skill names it by
  `${CLAUDE_PLUGIN_ROOT}` and then the team's `modes/<name>.md` in the workspace, which may be missing. That one holds only
  what the team adds or decides otherwise. The team edits it directly at each close, and it wins.
- **A mode opens and closes through the core `session` skill** and files under one ledger kind
  (`core/schemas/event.schema.json`).
- **A mode reaches a tracker, a person, a code host or monitoring only through a slot** (`core/protocols/slots.md`),
  written as `slot.py . <slot> <verb>`, with a verb the contract describes. It names no product. A test fails
  otherwise.
- **Its manifest declares every slot verb it calls**, under `slots:` those it needs and under `optional_slots:` those
  it works without (`tracker: read claim comment`). A workspace uses the slots its listed parts declare, so a team without a
  code host never meets one. A test fails on a call the manifest does not declare.
- **An agent kind it ships is declared in its manifest**, under `agent_kinds:` one line per kind, the kind's name and
  the file in the part that holds its `tick` and `FIELDS` (`findings: scripts/findings_agent.py`). The core runs it once
  the part is installed beside it at its version, and its ledger lines carry that kind. A kind another part or the core
  already has, or a file that is not in the part, is refused with its reason.
- **Its version is the core's**, in its `module.md`. Upstream modes ship in the one plugin, whose manifest
  (`.claude-plugin/plugin.json`) lists each mode's `skills/` folder. The parts it needs go under `depends:`
  (`core`, `planning`, `practices`); setup reads them to tell which slots and seeds a chosen mode brings.
