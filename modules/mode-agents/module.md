---
name: mode-agents
version: 0.17.0
depends:
  - core
  - planning
  - mode-card
  - mode-review
kind: agents
seeds:
  - seeds/modes/agents.md
gates:
  create a tracker item: (?:slot\.py \S+ |slots/)tracker create
  assign an item to an agent: (?:slot\.py \S+ |slots/)tracker assign\b.*<agents>
slots:
  tracker: list read claim assign create move
  ask: ask poll notify
  code-host: list findings comment
optional_slots:
  tracker: search comment
  code-host: deploys diff open-review
  monitoring: checks alarms
  findings: sources list at settle
  packages: versions
agent_kinds:
  findings: scripts/findings_agent.py
---

# mode-agents

Agents that run with no person at the keyboard: the card agent that works items assigned to it, the review agent that reviews each open change and learns from people's corrections as candidate lessons, the monitor that keeps those agents running, the release monitor that watches finished items, the findings agent that reads a team's findings as its agreed setup says and starts a read worker per finding it takes up, and card triage that drafts items for approval.

Depends on: core, the tracker, ask and code-host slots (monitoring for the release monitor, findings for an agent that reads them, packages for a findings agent whose method reads a package's published versions), mode-card for the worker a card tick starts, and mode-review for the worker a review tick starts. The deterministic tick is `core/scripts/agent.py`; this module adds the prompts, the loop wrapper, the working instructions and the findings agent's tick (`scripts/findings_agent.py`, declared under `agent_kinds:`), which settles findings through the rule book `core/scripts/findings_rules.py`. Takes nothing else.
