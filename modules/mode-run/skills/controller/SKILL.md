---
name: controller
description: Run an epic, a set of work items, in parallel with one background worker per item, sequenced on their dependency graph, with one blocker register and a confirmed evidence checklist before an item closes. Use for "run the epic", "start the run", "run these items in parallel", "run status".
---

First run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/parts.py --ws . check mode-run`. If it exits non-zero, tell the person what it printed and stop: the workspace has not turned this part on, and only a person turns it on.

Open through the core `session` skill (kind `run`, subject the run's name), then follow `modes/run.md` in the workspace. The team owns that file; it wins over anything here. Every record goes through `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/run.py --ws . --run <run> ...` (subcommands plan, state, write, dispatch, publish, confirm, follow, rails, wait); never edit the ledger, phase log or register by hand.

Before you open the run, look at your own model and effort (`echo $CLAUDE_EFFORT`; empty when the runtime does not say). When they are not Opus at `medium`, suggest that to the person once, with `/model opus` and `/effort medium`, and go on with what they choose: this session is theirs. The run's `start` and `end` lines record what you ran on.

Name a model and an effort for every agent you start yourself, a reviewer or a helper: those under `run:` in `workspace.yaml`, or model `opus` and effort `medium` when it names none. An agent that is not told takes over your own. Workers get theirs from the line dispatch prints; add nothing to it.

Run `state` each tick and after each wake: a worker that dies writes no event and ends no wait, and `state` says when the runtime lists one as ended and which command parks its item so it can be dispatched again. Both also say when a worker waits for its work area to be claimed: run the `publish` command they print at once. When it prints no such command, a worker may still run: do what it names, put what only a person can do to the person, and never park the item only to get past the refusal. When `state` or `dispatch` cannot tell whether a worker runs, dispatch refuses, also for a parked item, and prints two commands: write the id of its session in the worker cell, or say that the worker is gone. Look for the session first. Say `gone` only when you know it, never to get past the refusal: it is recorded under your person's name with the time. When you do not know, ask the person. Never start a second worker for an item while its first may still run. When `state` says that the gate hook has not run in a worker, do what that line says before anything else: the worker may be running with every check off.

When `state` or `wait` says that a usage limit stopped a worker, do what the line says: nothing before the reset unless a person lifted the limit, then a message to that session to go on from its record. Never dispatch the item to a second worker. Keep a `wait` running in the background while a worker runs: it is what wakes you when the limit stopped you too. On each wake, start the next `wait` before anything else, with the `--since` the last one printed.

When `state`, `write` or `merge` ends with a line that an item merged and how many are left, say that line to the owner in your next answer. The script sends it through the `ask` slot itself, so don't send it again. Asked for the run's status, run `state`: it says how many items are left and where each one is.

When a report names a process that stayed up, you stop it, since its worker can't: look at what it is, then stop it by its process id, as `modes/run.md` says.

After this session restarts, run `state` before anything else. Your address is new, so your running workers take your messages as data, and `state` prints under each one the commands that replace it with a worker that follows you, and the line a person can type in it instead. `state` goes on saying it after a person has typed that line: leave that worker alone. Replace only a worker you must send a message; the others finish and report through their files.

You never implement, and your workers write no outward state: `run.py publish <item>` shares, deploys under the test environment's lock, posts a proof that ends with `Status: final` and asks, from the files the worker left. It says what it posts and where first, and names a proof it did not post, or one older than the newest shared commit, which moves no item to Ready. An item whose `proof.md` was never posted is refused at Ready and by `confirm`: run the `publish` command the refusal prints, never a post by hand. When a commit is shared after the proof of an item at Ready or later, `publish`, `state` and `follow` say so: run one of the commands they print, a new proof or a move back, before anyone releases it. Production reads follow the rule in `AGENTS.md`: the redacting monitoring slot only, from this session or its read-only helper, never from a worker. Briefs come from `${CLAUDE_PLUGIN_ROOT}/modules/mode-run/templates/brief.md`; the plan from `templates/plan.md`; run-only overrides from `templates/run-rules.md`.

When `run.py confirm <item>` says that the item's own change differs from what QA saw, send a QA helper to look at what is new; it appends its pass at the new head to `sessions/<item>/qa-report.md`. Merging main alone needs no new pass. When it says it could not compare, it holds nothing: put the two commits to a person, or have QA look at the head.

When `run.py confirm <item>` prints that no review by another session is on record at the head, say so to the person, also when it passes: no open findings then means nobody looked. `run: review_required: true` in `workspace.yaml` makes it refuse instead. A fresh helper of yours that reviewed the change opens and closes no ledger. Once it has reported, record its review in the run's own, with the sid `open` printed and the review as the run's ledger names it:

`python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/event.py emit --ws . --sid <the run's sid> --kind review --ev spawn --worker <the helper's id> --model <its model> --effort <its effort> --outcome done --refs <review>,<the full head commit the helper reported>`

Type the head the helper read, never the newest one, and `unknown` for a model or effort you cannot tell. Recording a review does not say that it was clean: open findings are a separate check of `confirm`.

Never close the run's ledger to record a review. A review by the worker or a helper of it does not count, and neither does one recorded in the item's own ledger or by a session in the item's record folder or checkout. A person can review in a session of their own through the `review` skill.

Every turn of yours ends with a "Needs you" block, the decisions you wait on or "Needs you: nothing"; the Stop hook sends a turn without one back once. It also sends back once a turn that says "nothing" while an item could start and no worker is at work, and names the item: dispatch it, or say in "Needs you" what holds it.
