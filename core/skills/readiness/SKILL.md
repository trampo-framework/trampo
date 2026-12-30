---
name: readiness
description: Before work starts, collect from the owner every decision, access, value and approval it needs, in one numbered list with a default on each. Runs before an epic run, at card intake, and when a run finds a gap. Use for "is this run ready", "is this card ready", "what do you need from me", "ask me everything now".
---

# Readiness: ask once, then work to done

**Argument:** a run, one item (a card at its intake) or a draft (before it is shown for approval). Add `mid-run` when a
run already going finds a gap.

Every open point ends as one of three: **answered** (a fact with the command that read it, or the owner's words),
**default accepted** (the owner saw it in the ask and did not object), or a **named gate** (a person's later action:
who, what starts it, what they receive, what the work does meanwhile). "To confirm", "assumed", "not verified" and
"TBC" are not states. A point no worker reaches goes under Left out, with the reason.

## 1. Look up, then prove

Facts are looked up, never asked: the items and their done conditions, earlier decisions on the same subject, the
answers kept in `memory/shared/decisions.md`, the standing grants in `memory/shared/grants.md` (a grant is an answer
already), the runbooks, and each repository's pipeline definition (which branch deploys where, and whether a manual step
gates it).

Then prove each capability the work needs with a check that reads and never writes. Keep the command and its result.

| Need | Check |
| --- | --- |
| A token or an identity can do a write | read its identity and scopes, never a trial write |
| The running code can get a secret | a secret's existence, under the runtime identity, never its value; its shape by prefix or length at most |
| A database user the work connects as | its grants, proven read-only, never the owner of the schema |
| Every principal can take every action the work takes | permissions simulated as the runtime principal, one action at a time, with any organisation-wide policy read |
| A resource, a repository or a host exists and answers | the read, list or describe call for it, or its status code |
| The tracker | whose identity it acts as, and which moves the item allows |
| A background worker can start (a run, an agent) | the runtime has trusted the workspace folder, each code repository and the folder new worktrees are made in, and accepted the permission-mode notice (`docs/agents.md`, the one-time steps); a missing one is a question now, with the command the person runs, not a blocker at the first dispatch. For a run, the person has also chosen who starts the workers, since the runtime may refuse a session that types the start line: they allow the start of workers in their own settings, or type each start line themselves. Not settled, it is a question in the one ask (step 4) |
| The run is to merge under a grant | once the entry is in `memory/shared/grants.md`, `run.py state`, also before the run is planned, prints a line when slots/code-host has no step for it, or "not known whether slots/code-host can merge". While the entry is only in the ask, call `steps` of the code-host slot through `slot.py`: a list without `merge` or `status` is a missing step, no list is not known. Never call `merge` to find out. Either line is a question in the one ask (step 4), with the default "try the step against a stand-in, or merge by hand". What only the merge waits for goes on the register with `"holds": "merge"`, so the build starts |
| A worker's cloud or service credentials | the probes under `run: probe_must_pass` exit 0 and those under `run: probe_must_fail` exit non-zero, run with `run: credential_env`; dispatch runs them again before every start |
| Each tool a run's worker uses (a build, a test runner, a deploy or browser command) | one line per tool under `## Probes` in the run's readiness record, `- <item>: <command>`; `run.py probe <item> --worktree <dir>` runs each under that item's worker sandbox and prints every failure as one numbered list with the setting that would fix it. Those lines go in the one ask, before any dispatch; a probe that could not run is a gate, never a pass |
| The hosts each item's work dials | each is listed under `run: allowed_domains` in `workspace.yaml`, and the health check names no wildcard and no host on `run: forbidden_domains` |

A value no command can read is a gate whose proof is its first use. A failed check is not a question: it is a gate
with an owner, and the items behind it do not start. Never ask permission for something not yet shown possible.

## 2. Walk to done

Walk each item from its first step to its last acceptance point, and past the review request: the test deploy, test
data and sign-ins, an outside party, the approval of a text or a design, the merge, the release, a production data
step, the check after release, the move to done. At every step ask what the work needs that it cannot create, read or
decide itself, one row per need. A step a person owns names who does it, from which runbook, and what starts it. A
step no item carries is a missing item, and it goes in the ask.

Then read each item's acceptance criteria for the domain values they leave open: a data source, the coverage (all of
it or part, and which part), the edge cases, the contents of a list, a default. Each is a question in the one ask with
a proposed default, so no worker or controller asks it on the way.

## 3. Sort what is left

First match wins.

1. **Already settled** (a decision on the same subject, one kept in `memory/shared/decisions.md` with no `Replaced` line,
   a standing grant, a house rule): cite it. Never ask it again, not even as a confirmation. A kept decision never opens
   a gate: only a grant or the typed yes does. Nor does it settle a question about money, anything irreversible,
   production data or an outside party's cost: that is asked each time (3 below). When the facts behind a kept answer have changed since, it is a new
   question: ask it, and quote the kept answer in it.
2. **An approval to create or publish** is not a readiness point: it rides with the draft the owner approves.
3. **Always a question, never a default the agent takes:** a boundary move (which component owns, serves or reads a
   piece of data or behaviour), anything irreversible, money, production data, and an outside party's cost (their
   time, or their copy of the data). Two decisions that disagree are a question too: quote both and recommend one.
4. **Wrong costs only rework, and one commit or one edit reverses it:** a default. State it, do not ask it. Tracker
   housekeeping is here.
5. **A person must act later whatever is decided:** a gate. Ask only for the parts of it that are missing.

## 4. One ask

One numbered list in the answer shape of `AGENTS.md`, each line answerable on its own and carrying its default. Each
line puts one decision and gives a worked example: one concrete case from this item showing what each answer changes
("a: the card ships Monday with the test data; b: it waits for the owner's own data"). Collecting every question in one
sitting stays the rule: the example changes how a line is written, never how many are asked at once. Then
the defaults that apply unless the owner objects, then the gates: for each gated action an item reaches before it is
done, ask an approver for the yes or a standing grant now, so no worker stops halfway for it.

**The line to type.** An ask that needs an approver's yes for control files ends with the exact line to type, from its first
showing: one line that names every file of the ask, `Approved slots/code-host and grants.md`. A file in a control folder is
named by its whole path, a skill as `skills/<name>`. In a run, list the files in the
blocker's record, `"files": ["slots/code-host", "grants.md"]`, ten at most, before you ask: `run.py write` then prints the line, or
refuses the batch and says which name to change or to ask for alone. A gate's refusal
shows one too. Where neither did, write it in that form and run `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/approval.py check <file> "<line>"` for each file: it must say yes. Show it alone on
its line, with no "!" in front, no quotes and nothing after it. "Yes for both" names no file, so it opens nothing. Through the ask
slot a reply covers one file: send one ask for each.

When the run is to merge under a grant, ask an approver for each item's colour before work and before
release (`docs/colours.md`), and write what they said, never your own view, with `python3 ${CLAUDE_PLUGIN_ROOT}/core/scripts/colours.py --ws . set <item> in <colour>`
and the same with `out`: an item with no colour on a side is not merged under the grant and waits for a typed yes. The owner may answer tersely ("1 yes, 3 b, rest
fine"). An unattended session never uses a blocking question tool: it posts the same text where its asks go. When the
answers come back, walk again over what they changed; what that opens is one more ask, still before the work starts.

**Who starts the workers.** Before a run, unless it is settled, this is one of the questions, in these words with the
run's own items:

> Each item of this run is done by a background worker, and somebody has to start each one. Who does that?
> a: I do. Before the run you allow it once, in your own settings for this workspace (the file `.claude/settings.local.json`;
> I show you where, and only you change it). W-1 and W-2 then start as soon as it is their turn.
> b: You do. I give you one line for each worker and you paste it into your terminal. W-2 waits until you have.
> I recommend a, because otherwise every start waits for you. With no answer it is b, because I can't allow it for you.

So they either allow the start of workers in their own settings or type each start line themselves. No session changes
that setting, offers to, or shows a rule that opens more than the start of workers: point to step 5 of the one-time
steps in `docs/agents.md`. Write "a" as the answer only once the person says that the setting is in place; until then the
question stays open and holds every item. It is settled by an answer in this run's record, or by a kept decision for the
person whose machine starts the workers, on that machine only. A settled one is not asked again. Keep it under a heading
that names both, `## Who starts the workers: <person>, <machine> (<date>)`: another person's answer, or one for another
machine, is an entry of its own and replaces nothing.
With `storage: files` everyone works in one folder, so the setting would hold for every person: only b applies there, so
leave out a and the recommendation, and ask whether they will type the lines.
With `gate: block`, Trampo refuses a background start typed plainly in a session of this workspace when dispatch did
not print it. It does not see one inside `bash -c`, `eval`, a script or a variable, nor `claude -p`, and it stops
nothing outside the workspace or with `gate: log` or `gate: off`.

Then keep the person's own answers in `memory/shared/decisions.md`, in the form its head shows, for the next run.

- **Kept:** each answer the person gave themselves, unless they limited it to this work.
- **Not kept:** a default they let pass, an answer an agent gave, a yes to an approval, a merge or a release, and any
  answer about money, something irreversible, production data or an outside party's cost. Nor anything secret or
  personal: everyone with the workspace reads the file.
- **A different answer to the same question** replaces the kept one: the old entry stays and gets the line
  `Replaced <date>`, and the new answer is a new entry.

## 5. A run's record and its verdict

Write `sessions/<run>/readiness.md` from `${CLAUDE_PLUGIN_ROOT}/core/templates/readiness.md`, with `Verdict: READY`,
`Verdict: READY FOR <items>` or `Verdict: NOT READY` on its first line. A partial start is a valid verdict.
Under `## Hosts`, one line per item names the hosts its work dials and no more (`- <item>: <host>, <host>`, or
`- <item>: none`): dispatch gives each worker exactly its line and refuses an item that has none.
Under `## Domain values`, one line per item settles each value its criteria left open (`- <item>: <value>: <answer>`,
several apart by `; `, or on lines indented under it, or `- <item>: none`): dispatch refuses an item with no line, or with an
answer that is empty, `?` or unknown, or that starts with TBC, TBD, to confirm, to be confirmed or assumed (a hyphen or
slash that joins the marker to the next word, as in `assumed-role`, makes it an ordinary word).
Under `## Gates`, one line per item settles each gated action it will reach (`- <item>: <action>: <how>; <action>: <how>`,
or `- <item>: none`). A gate is settled by `yes <approver>, <where they said it>`, `grant <heading>` of a standing grant in
memory/shared/grants.md, or `after done` for a step that comes after the item is done, such as signing a release, or its
merge, whose yes names a change request that does not exist yet. Anything else is open: a bare name says who can say yes,
not that they did. The line opens nothing: every gate still checks for itself, and an action that needs its typed yes
still waits for it.
Under `## Kept decisions`, one line names each kept decision the run used instead of asking (`- <the entry's heading>`, or
`- none`), and nothing else stands there: `event.py report` counts the lines. Dispatch does not read them, so a domain
value a kept decision settles still goes on its item's line.
A question is `<number>. <item>, <item>: <question>`, or `<number>. <question>` when it holds every item, and a line
`<number>. <answer>` under `## Answers` or `## Accepted defaults` settles it. Indent the lines that carry one on.
An answer that is itself open as above settles nothing. Only ids of the run before the first colon, with commas between,
count as items: a range holds every item. Any other text under `## Questions` but `1. none`, and a number on two questions, holds every item too. So does a `## ` heading that holds the name of one dispatch reads and is not
exactly it, such as `## Questions 2`: use the exact heading, as often as needed, or another name.
`run.py dispatch` refuses an item with an open gate, no gates line, an open question or a host that is not under
`run: allowed_domains`, and lists with it what is open for the items that have not started, their hosts, domain values and
missing lines included: put all of it in one ask. Settled items start meanwhile.
`run.py dispatch` refuses a worker without READY for its item. A run is named for its epic, never for one of its
items: each worker may write its own item's folder, so `run.py` refuses that name.

## One item or a draft

At a card's intake, or on a draft before it is shown for approval: steps 1 to 4 on that item alone, its capability
checks and a walk of its own steps to done, with its remaining questions in one numbered list, each with a default.

- **A card:** the checks and the verdict go in the Readiness block of its own record (`sessions/<item>/session.md`),
  the questions, its open domain values among them, in the intake's open questions. Write `Verdict: READY` there once nothing is open: at once when
  nothing is needed from the owner, otherwise when the person has answered. Under a run, or from an approved draft,
  cite those rows and ask nothing they answer. Cite there each kept decision the card used too. Run the card check first (`python3 core/scripts/card_check.py <card>`):
  each gap's question joins the questions here, with who must answer, so the owner is asked once. A gap the check names
  that would stop the build is a question, never a default.
- **A draft:** the checks and the questions go in the Readiness block of the draft, so approving the draft answers
  them.
- Write the full `sessions/<item>/readiness.md` from the same template only when the item has a production data step,
  a new repository, role or secret, or an approval from outside the team. The Readiness block then points to it, and
  its first line governs.

No script reads the Readiness block: the person-run card session and the approver of a draft do. Code reads only a
run's full record.

## Mid-run

A gap found while a run is going parks the item that found it; every other item keeps moving. Before anyone is asked,
walk the remaining steps of every item (steps 1 to 3 over what is still ahead), so the questions that would come
tomorrow go out today, in one ask. When it asks for changes to control files, it ends with the one line to type for all of
them (step 4): give the `block` record its `files`, and `run.py write` prints it. Each point in it is a readiness defect: record it as one, naming the step above that
should have caught it, or "found by the work" when nothing could have.
