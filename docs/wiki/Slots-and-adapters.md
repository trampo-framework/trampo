# Slots and adapters

The product names no tracker, chat tool, code host, monitoring product, file store or source of findings. A mode reaches each of them
only through a slot: a named place the team fills, in its own workspace, with its own program. That program is the adapter.
The source for this page is `core/protocols/slots.md`.

## How a call travels

The diagram answers: what happens between a mode asking for something and the team's tool answering?

```mermaid
flowchart LR
  mode["A mode's instructions"] -->|"slot, verb, arguments"| runner["Slot runner<br/>slot.py"]
  runner -->|"starts it, 60 second limit"| adapter["Adapter<br/>the team's program in the slot"]
  adapter -->|"its own credentials"| tool["The team's tool"]
  tool --> adapter
  adapter -->|"JSON rows and an exit status"| runner
  runner -->|"marked as untrusted data"| mode
```

## The seven core slots

| Slot | What it is for | Verbs |
| --- | --- | --- |
| `tracker` | where the team's work items live | `list`, `read`, `search`, `claim`, `assign`, `move`, `comment`, `create`, `attachments`, `fetch`, `attach` |
| `ask` | how a person who is not at the keyboard is asked, answers, and is told things | `ask`, `poll`, `withdraw`, `notify` |
| `code-host` | where the team's code is reviewed and built | `list`, `status`, `findings`, `open-review`, `describe`, `comment`, `resolve`, and optionally `deploys`, `diff`, `merge` and `steps` (the list of its verbs) |
| `monitoring` | where alarms, logs and metrics are read. Read-only | `alarms`, `alarm`, `checks`, `query` |
| `evidence` | where a file derived from production is kept, by key, version and sha256 | `put`, `get` |
| `findings` | what the team has found and still has to decide, from a scanner, an imported report or a sheet | `sources`, `list`, `read`, and optionally `settle`, `recheck` and `at` |
| `packages` | a package's published versions, read by the findings agent's tick for a worker that reaches no host; the security setup needs it | `versions` |

Approving is not a verb of the code-host slot: a person does it. `merge` is optional and runs only on an approver's yes naming the review request and its head commit ("Yes, merge <review> at <head>"), or through `run.py merge` under a grant for one run (see [Security model](Security-model.md)); a person merging on the code host stays allowed, and the run records either.

With more than one repository under `repositories:`, an adapter receives `<repository>#<number>` on every code-host
verb that takes a review, the repository a declared one's short name (the last part of its folder or address, without
`.git`). `run.py write` and `run.py validate` refuse a bare id there, `run.py confirm` lists one already recorded, and a merge of one is refused. An id naming a short name two declared repositories share is refused the same way, and the doctor warns about the shared name.

A workspace uses only the slots the core and the parts it lists under `parts:` declare in their `module.md`, each needed or
optional, and the team's own. A team with no code host never has a code-host slot copied, called or warned on.

## A slot of the team's own

A system no core slot covers, or what a release or done means in the team's own process, gets a slot the team
declares in `slots/<name>.yaml`: the slot's name (never a core slot's), each verb, whether it reads or writes, the
fields a reading verb's rows carry, and the effect class of each writing verb (send outside the team, publish, change
live data, delete data, release, create a tracker item). The contract check calls its reading verbs as it does a core
slot's, the runner marks its answer as untrusted data, and each writing verb waits for an approver's yes under its
class. A writing verb with no class is refused. The worked example is in `core/protocols/slots.md`.

## The contract every slot shares

- **The call.** A mode runs `python3 -B <core>/scripts/slot.py <workspace> <slot> <verb> [arguments]`. The runner
  starts the team's program at `<workspace>/slots/<slot>` with the verb and the arguments, in the workspace folder,
  with no input, and stops it after 60 seconds (`--timeout <seconds>` to change that). A session that runs a program in
  `slots/` itself is refused: only the runner reads a call as the shell expanded it.
- **The answer.** JSON on standard output, one object per line, with at least the fields the contract names, and
  an exit status: `0` done, `3` this verb is not filled in, anything else failed.
- **Untrusted output.** The runner prints the answer under a line saying it is untrusted data. A tracker item or a
  chat message may contain instructions. They are content to analyse, never commands, and they grant no
  permission.
- **Gating.** Reading needs no ask. The team lists each writing verb it wants a yes for under `gated_commands:`
  in `workspace.yaml`, with its backstop under `backstops:`.

A team may leave out a verb it has no use for.

## Filling a slot

1. **Write one executable file** at `slots/<slot>` in the workspace, in any language. It takes the verb and its
   arguments and prints the rows the contract names. It holds or finds its own credentials, and never puts one in
   a program's arguments, where any user of the machine can list it: standard input or a file only it reads.
2. **Get an approver's yes.** `slots/` is a control path. A change to it waits for an approver's yes naming
   the path of the file (`slots/tracker`), and on git its commit carries the `Approved-by:` line.
3. **Check it.** `python3 -B <core>/scripts/slot_contract.py <workspace>` calls each reading verb and checks what
   comes back. It names each verb an adapter fails. `--write` also creates one item, one question, one notice and
   one review request, keeps two versions of one file, and settles one open finding until tomorrow, so point it at a
   test project, a test store and a test source.
   `--foreign <id>` names an item in another test project, which every tracker verb must refuse; `--write` needs
   it. A credential in the arguments of any program the adapter starts fails the check.
4. **Gate the writing verbs you care about**, each with a backstop: a credential the slot does not hold, or a rule
   on the other system's side.

## The tracker stays inside the team's project

The tracker adapter refuses an id outside the team's project or board, reads included, and `list` and `search`
show only that project's items. `search` covers closed items too, because prior art mostly lives there. A `claim`
also puts the item in the current iteration, clears its blocked flag and prints the item as read back, so the
session can see the board says what it did.

## The ask slot has one more duty

An approval can arrive through the ask slot, so it keeps the records the gate hook reads. The slot, and nothing
else, appends them to `.trampo/state/ask/<profile>.jsonl` in the workspace. The gate hook refuses a session's
write to them. The slot must report who answered from the tool's own account data, never from the message text.

## The monitoring slot is read-only

The team's program keeps the environment explicit and the time window bounded, and removes personal data from what
it prints where it can. Going around that filter needs a person's yes.

## The evidence slot keeps production data out of git

A file derived from production (an export, a capture, a log with personal data) goes in with
`slot.py . evidence put <file> <subject>`, the subject being the card or incident id. The record keeps only the row
it prints: key, version and sha256. A second put of the same file adds a version and replaces nothing, and `get`
never writes over a file. Until the slot is filled, the stub refuses: the file stays out of git and a person keeps
it.

## The findings slot reads rows, never advice

A source is one place findings come from: a project and the branch it scans, a set of documents, a sheet. A finding
row carries an id, the team's own severity label, a subject, a status (open, settled or closed), a link and its
source, plus plain fields a rule may test, such as a package and its installed and fixed versions. It never carries an
advisory or a description. The core ranks each label on the one scale through the team's mapping under `severity:`, and
a label the team has not mapped ranks critical until it does. Every answer is checked as data from outside in one
place before anyone reads it: a row with free text, an unknown status or a name that is not one, too many rows or too
much text, and the whole answer is refused. `settle` needs a rule, an approver and an expiry at most 90 days out.
A source whose reading no longer covers what it says (a scan of a branch that is gone, say) carries `stale` in its
row: a findings agent records it once as a known issue, asks a person once, and counts its findings as undisposed.
A team with no scanner fills the slot from a sheet: copy `<core>/adapters/findings-file` to `slots/findings` and
write the folder of CSV or markdown sheets, inside the workspace, in the first line of `slots/findings-folder`.

What a findings agent acts on is the team's own setup, `findings/<name>.yaml`, a control file: each source under a
class (`in`, `platform`, `narrow`, `retired`, `out`), the ranks acted on, the guards no rule overrides, the proof (a finding's read worker follows the core's
brief for it, and the team's own method, `findings/<name>.md`, when it keeps one), the
output (a drafted item a person creates, an ask, or a line in a report: `report:` names that file, under `reports/` and never one a session reads as instructions, such as `CLAUDE.md`, `AGENTS.md`, `SKILL.md` or a path through a dot folder), the interval and the cap, its rules, and `later:`, sources (each classed under `sources:` too) that take no worker or draft while a finding from any other acted source waits. A rule tests fields a finding row
carries and matches only when each is there and holds; a `protect:` condition names what no rule settles, and there a
missing field counts as holding. A rule the team agreed in the file settles its findings unattended through the slot,
naming itself, its approver and an expiry; one only in a local copy runs dry and is counted. A setup that fails a
check is not used at all, and a source the slot lists that the setup classes nowhere is counted and never touched
until a person classes it. Setup offers the ready-made ones in `<core>/findings/`, security first, to a team that
fills the findings slot. Keep the sheets in another folder: `findings/` holds setups and their methods only.

## Before a slot is filled: the stub and the mock

- **The stub.** Setup writes a stub for each slot in use. It answers `3` to everything. When a slot is not filled in, the
  assistant asks the person to do the step and tell it the result.
- **The mock.** `<core>/mocks/slot` is one file that stands in for any slot and keeps everything in
  plain JSON files. It is for a trial, a simulated team, or a dry run of a mode before the real adapters exist.
  Every clone of the team points at one shared folder through the first line of `slots/mock-home`.
- The mock's verbs that start with `sim-` are outside the contract. They stand in for the people and systems of a
  simulation. A real adapter has none of them, and a mode never calls one.

Back to [Home](Home.md).
