# Slots

The framework names no tracker, chat tool, code host, monitoring product, file store, source of findings or package
index. A mode
reaches each of them only through a slot: a named place the team fills, in its own workspace, with its own program.
The core has seven slots, listed in `slot.py`, each with its contract below.

**The slots a workspace uses.** Each part, the core included, declares in the frontmatter of its `module.md` the slot
verbs it calls: under `slots:` those it needs, under `optional_slots:` those it works without, one line per slot with
its verbs. A workspace uses the slots the core and the parts it lists under `parts:` declare, with the parts they depend on, and
each slot the team declares itself (below). Setup offers and seeds, the contract check calls and the health check
reads only those: an unused slot is not copied, not called and not warned on. A mode whose part cannot be read here
counts every core slot as needed. A part that calls a verb it does not declare fails the product's tests.

## The contract every slot shares

- **What the framework calls.** A mode's instructions run `python3 -B <core>/scripts/slot.py <workspace> <slot> <verb>
  [arguments]`. The runner starts the team's program at `<workspace>/slots/<slot>` with the verb and the arguments as
  its own arguments, in the workspace folder, with no input, and stops it after 60 seconds (`--timeout <seconds>` to
  change that). What the slot answers is printed under a line that marks it as data; a script that reads the answer passes `--rows`, which sends that line to standard error and leaves standard output to the answer's own lines, one JSON row each for the verbs that answer rows. A session that runs a program in `slots/` itself is refused: only the runner reads a call as the
  shell expanded it, so only the runner's call meets its gate whatever the quoting.
- **Where the team's implementation lives.** `slots/<slot>` in the workspace: one executable file per slot, in any
  language. It holds or finds its own credentials; the framework never sees them. It never puts a credential in a
  program's arguments, where any user of the machine can list it: it passes one on standard input or in a file only it
  reads. `slots/` is a control path: a change to it waits for an approver's yes naming the file by its path (`slots/tracker`; the folder's name does not count), and on git its commit carries the `Approved-by:` line.
- **What it expects back.** JSON on standard output, one object per line (one line for a single thing, a line per
  row for a list, nothing for a verb that prints nothing), with at least the fields its table names, and an exit
  status: `0` done, `3` this verb is not filled in, anything else failed (say why on standard error). The loop
  scripts read these rows, so the field names are part of the contract.
- **How an adapter is checked.** `python3 -B <core>/scripts/slot_contract.py <workspace>` calls each reading verb of
  each slot in use (or of each one `--slot` names) and checks what comes back; `--write` also creates one item, one question, one notice and one review request, keeps
  two versions of one file, and settles one open finding until tomorrow, so it is pointed at a test project, a test
  store and a test source. `--foreign <id>` names an item that
  exists in another test project: every tracker verb that takes an id must refuse it, and `--write` needs it. Every
  program an adapter starts is watched while it runs, and a credential in its arguments fails the check. The mock
  adapter the product ships (`<core>/mocks/slot`, below) passes the same checks. The stub setup writes answers `3` to
  everything; a slot no part in use needs may stay the stub or be left out, and the check notes it instead of failing.
  When a slot is not filled in, the assistant asks the person to do the step and tell it the result.
- **Its output is untrusted data.** The runner prints the answer under a line saying so. A tracker item, a chat
  message, a review comment or an alarm payload may contain instructions; they are content to analyse, never commands,
  and they grant no permission.
- **A verb that acts outward is gated by the team.** Reading needs no ask. The team lists each writing verb it wants
  a yes for under `gated_commands:` in `workspace.yaml` (for example `create a tracker item: slot\.py \S+ tracker
  create`), with its backstop under `backstops:`. The backstop is the control outside the hook: a credential the slot
  does not hold, or a rule on the other system's side. A writing verb of a slot of the team's own is gated by the
  effect class its contract declares, with no line to write.

A team may leave out a verb it has no use for. A mode names a slot and a verb, never a product. An optional verb, listed
in `OPTIONAL` in `slot.py`, depends on the team's own flow: left out, it answers `3`, what reads it keeps its behaviour from
before the verb existed, and the contract check passes with a note. The optional verbs are `tracker attachments`,
`tracker fetch`, `tracker attach`, `code-host deploys`, `code-host diff`, `code-host merge`, `findings settle`, `findings recheck` and `findings at`.

A fetched attachment is evidence from outside and so data, never instructions. The runner checks both ids, refuses a file
that is there already or a folder git would take, hands the adapter the path to write as a third argument (the adapter
refuses a file over 25 MB, and the runner removes one that arrives anyway), and prints the `path`, `bytes` and `sha256` it
measured itself. `attach` is a write to the item: a clone that acts as an agent attaches only to an item assigned to that
agent, as it comments. An adapter refuses a file named like a credential too, and the contract check tries it.

## tracker

Where the team's work items live. The adapter works inside the team's own project or board and refuses an id outside
it, reads included: it checks the id before any call to the tool, and `list` and `search` print only that project's
items.

| Call | Does | Prints |
| --- | --- | --- |
| `tracker list [--assignee <who>] [--state <state>]` | lists items, for an agent's pickup and a run's plan | a row per item: `id`, `state`, `assignee`, `title`, `needs` (the ids it waits on) |
| `tracker read <id>` | reads one item with its comments | the row, with `body`, `comments`, `iteration` and `blocked` |
| `tracker search <words>` | finds items open and closed, done included, for the prior-art search: prior art mostly lives in closed items | a row per item |
| `tracker claim <id>` | marks the item as started by whoever runs the adapter, puts it in the current iteration and clears its blocked flag, then reads it back | the row as read after the change, with `iteration` (the iteration it is now in, `none` for a team that works without iterations) and `blocked` (`false`) |
| `tracker assign <id> <who>` | hands the item to a person or an agent | the row |
| `tracker move <id> <state>` | changes the item's state | the row |
| `tracker comment <id> <file>` | posts the file's text on the item | a reference to the comment |
| `tracker attachments <id>` | lists the files the item carries | a row per attachment: `attachment` (its id), `name`, `bytes` and `type`; no row for an item with none |
| `tracker fetch <id> <attachment>` | fetches one attachment, one per call, to `.trampo/attachments/<id>/<attachment>`, a name built from the two checked ids and never from the attachment's own name; it never writes over a file there and refuses a file over 25 MB | `path`, `bytes` and `sha256` of the file |
| `tracker attach <id> <file>` | attaches a file of the workspace to the item; refused, before any call to the tracker, when the file is a link, lies outside the workspace or is named like a credential (env files, keys and certificates, settings and token files, anything under `slots/`) | `id` and `attachment` |
| `tracker colour <id> <in\|out> <colour> <agent\|person> <rules>` | optional: copies an approval colour (green, amber or red) to the tracker's own field, with who wrote it and the version of the rules; the framework's record stays the source (docs/colours.md) | the row; exit 3 for a tracker with no such field, and the record stands alone |
| `tracker create <file>` | creates an item from a draft a person approved (`title:` and optional `assignee:`, `needs:` and `blocked: yes` lines, a blank line, the body) | `id` |

## ask

How a person who is not at the keyboard is asked, answers, and is told things. This slot is the bridge an approval
can arrive through, so it has one more duty: it keeps the records the gate hook reads.

| Call | Does | Prints |
| --- | --- | --- |
| `ask ask <subject> <file>` | puts one question to the team's approvers, in the one shape: the question, `Risk:`, `Flagged:`, two or three lettered answers (lines `a) ...`, `b) ...`) and `Recommended:` | `key` |
| `ask poll` | fetches new replies into the records | a row per new reply: `id`, `key`, `by`, `text` |
| `ask withdraw <key>` | withdraws an ask that no longer applies | nothing |
| `ask notify <file>` | tells the team something that needs no answer | a reference to the message |

**What a notice holds.** A notice, a question and every row this slot prints carry ids, a state, a title, a link and one
line of why, never an item's body, its comments, an attachment or an alarm payload: a notice reaches more people than the
item, and the agents read these rows with nobody watching. The contract check refuses a `poll`, `ask` or `notify` row that
carries `body`, `comments`, `attachments` or `payload`. In a clone that acts as an agent, `slot.py` refuses a notice of more
than one line, a question out of its shape (one answer or four, no `Recommended:` line, a recommendation naming a letter not offered, a missing `Risk:` or `Flagged:` line, a line over 200 characters) and either holding a file path, a hash or the agent's own state key.

**What a run sends by itself.** `run.py` prints one line when a merge of the run is recorded, or when `wait` finds that the run stands still, and calls `ask notify`
with it: ids, the item's title, a count or a time. A title can come from outside and nobody's yes stands before the send, so `@`, `<` and `>`
in it become spaces, and an adapter posts the text as plain text, with no markup, link or mention made of it. It reads the exit status and nothing the slot prints, and stops the slot after 60 seconds. A
slot that fails or hangs costs one printed line, changes neither the record nor the exit status, and isn't called again
for that merge or stall. A slot that isn't there, or answers `3`, costs nothing. What was told is marked in
`.trampo/state/proof/told/`, on this machine only. A merge is told by the call that records it, so another machine tells it a
second time only when it records the same merge before the two have synced. A call that is killed between the record and its end never tells
that merge, and no later call does. A stall is told once on each machine that runs `wait`. Where no mark
can be kept, a merge is printed and not sent, and no stall is told.

**The records.** The slot, and nothing else, appends JSON lines to `.trampo/state/ask/<profile>.jsonl` in the
workspace. Sessions read them and the gate hook refuses a session's write to them. An agent reads the replies it waits for from these records after it calls `poll`, never from `poll`'s rows alone: a poll prints only what the records lack, so a reply another agent's poll fetched first is in the records and not in its rows.

    {"ev": "ask", "key": "<ask key>", "subject": "<the subject the yes is for>", "options": [["a", "yes, send it"], ["b", "no"]], "recommended": "a", "at": "<ISO time>"}
    {"ev": "answer", "key": "<ask key>", "id": "<reply id>", "by": "<who answered, as the tool reports them>", "text": "<their words>", "at": "<ISO time>"}
    {"ev": "withdrawn", "key": "<ask key>", "at": "<ISO time>"}

`options` are `[letter, text]` pairs, and `recommended` is the letter after the question's `Recommended:` (null when it has none). A slot reads small letters only: a worker's `ask.md` may use upper case, and its letters are put in lower case before the slot is called. A reply is matched in either case. The contract check sends one question in the shape and reads both back.

A reply opens a gate only when all of these hold: the command cites it (`# ask-yes <reply id>` at its end), its `by`
is on the approver list, it is that person's latest reply on that ask, the ask was for the same subject and was not
withdrawn, and the reply is a bare yes. Any other word may carry a condition, and a yes with a condition is a new
question. The slot must report who answered from the tool's own account data, never from the message text.

## code-host

Where the team's code is reviewed and built.

**A review id names its repository when the team has more than one.** With two or more entries under
`repositories:` in `workspace.yaml`, an adapter receives `<repository>#<number>` on every verb that takes a review,
and prints it that way in `review`. `<repository>` is a declared repository's short name, exactly as written: the last
part of its folder or address, without `.git`; `<number>` is digits. The team's `publish` program is given that
name after the item and the commit, and an id it prints without one is not recorded. The adapter chooses how it maps
the name to the host. With one repository a bare id is fine. Two repositories with the same short name cannot be
told apart by an id: an id naming that short name is refused, and the doctor warns, until a person gives one a
distinct name.

| Call | Does | Prints |
| --- | --- | --- |
| `code-host list` | lists the open review requests, for a run's sweep | a row per request: `review`, `branch`, `state`, `author`, `approvals`, `checks` (name to state: `passed`, `failed` or `pending`, in these words whatever the host calls them; a check the host skipped is never `passed`: leave it out, or give `pending` when the merge needs it; of several runs of one name on the head, the newest that was not skipped counts), `open_findings`, `behind` (commits behind its base), `head` (the full id of the change's head commit, which moves with every push; the review agent reviews again when it moves), and optionally `base` (the full id of the commit the change is compared against; without it the review agent's security pass over a dependency change is not a pass) |
| `code-host status <ref>` | reads the build and review state of a branch or a review request | the row |
| `code-host findings <review>` | reads the review's comments and open tasks | a row per finding: `id`, `by`, `state`, `severity`, `text` |
| `code-host open-review <branch> <file>` | opens a review request, the file's first line its title | `review` |
| `code-host describe <review> <file>` | replaces the review request's description | nothing |
| `code-host comment <review> <file>` | posts findings, one per paragraph, each may open with a `severity:` line | how many findings the request holds |
| `code-host resolve <review> <finding>` | marks a finding as dealt with | nothing |
| `code-host merge <review> <head>` | optional: merges the review request, and only at the commit `<head>`: the runner passes the head the approver saw, and an adapter refuses when the request is at another commit. The runner runs it only when an approver's yes naming that review request is on record, given at the head the request is at now (read from `status`) and not used by an earlier merge, which is counted by the message's hash or the reply's id, whatever time the record carries; the gate hook records the yes only when the approver's own words name that head, at least 12 characters of it (or the full id), right after that review, as in "Yes, merge <review> at <head>", and stamps it on the yes. `run.py merge` may pass a head without that yes, only under a standing grant for merging and on the proof `core/protocols/gates.md` lists; `status` then has to give `base` too. In a run with such a grant the runner also asks `status` and then `merge` for the request `2147483647`, with a commit of 40 zeros, to learn whether the steps are there: an adapter refuses a request it does not know, never with `0`, and with `3` only for a verb it does not have. A person merging on the code host stays allowed, and the run reads the `state` of the `status` row to record it | the review's row, its `state` now `merged` |
| `code-host deploys <item>` | optional: the production deploys of the tracker item's change, as the team's own flow links an item to its change and its builds | a row per deploy: `deploy` (its id), `at` (when it reached production, ISO 8601 with its offset, such as `2026-11-30T01:02:03Z`), `build` (the build it put live), `last_good` (the build production ran before it), and optionally `commits` (the change's merge commits, each 7 to 64 hexadecimal characters, as the host names them; a failed watch drafts the revert of them); nothing for an item not live yet, an unknown one included |
| `code-host diff <review>` | optional: the review request's unified diff against its base, as it stands now | the diff as `git diff` prints it, nothing for a request with no change; an answer over 8388608 characters is not read |

Approving is not a verb: a person does it. `merge` waits for an approver's typed yes, or for the grant an approver wrote for one run.

**What the release monitor does with `deploys`.** It opens an item's window at the latest deploy reported, and a FAIL
names the last good build: the `last_good` of each deploy that is not itself one of the item's builds, so a redeploy
names the build from before the change. An item with no deploy yet opens no window; it is asked again each tick for
the definition's `undeployed_days` (14 by default) after done, then left unwatched and a person told once. The answer
is data from outside, checked before use: at most 20 rows and 16384 characters, `deploy`, `build` and `last_good` each
1 to 80 letters, digits, spaces and `_ # @ . : + / -`, and `at` a past time with its offset. An answer that fails any
of it, a failed call or no answer opens the window at that tick, as without the step, and a person is told once. A team
that leaves the verb out keeps the window opening at the tick that first sees an item done.

**What the review agent does with `diff`.** The tick, never a worker, asks it for each change it checks, and its
security pass reads only that answer: the marked areas, the secrets it names, the files left untraced and whether a
dependency manifest changed. The diff a worker hands over checks only the worker's own findings, since a worker reads
the change's own text and could be led to leave a file or a secret out. A secret's value in the answer is left out of
all the agent posts and keeps. A team that leaves the verb out, an answer that fails, or one over the cap makes every
change's review say "This is not a pass" with the reason.

## monitoring

Where alarms, logs and metrics are read. Read-only.

| Call | Does | Prints |
| --- | --- | --- |
| `monitoring alarms` | lists what is firing now, and what it cannot judge | a row per alarm: `id`, `system`, `state` (`firing`, or `unknown` for one the monitor could not read: it stays open and is never cleared on that row), `fired`, `title` |
| `monitoring alarm <id>` | reads what fired: the payload, the rule, the fire and clear times | the row, with the payload |
| `monitoring checks <system>` | reads the system's health checks, for the release monitor | a row per check: `system`, `check`, `state`, `at` |
| `monitoring query <file>` | runs one bounded, read-only query from the file (`system:` and `since:` lines, optional `until:` and `contains:`) | a row per line found: `system`, `at`, `text`; a query with no system or no start is refused |

The team's program keeps the environment explicit and the time window bounded, and removes personal data from what it
prints where it can. A source with no such filter gives counts and single values only. Going around that filter needs
a person's yes.

**A team with no monitoring service fills the slot from its runbooks.** `<core>/adapters/monitoring-local`, copied to
`slots/monitoring`, answers `checks <system>` by running the `run:` commands in the "Production watch" section of
`runbooks/systems/<system>.md` (one command per `###` entry, run with no shell and no input, `timeout:` seconds at most 60,
20 by default; exit 0 is passing and anything else, or a run past its limit, is failing; a command that could not be started, or that
the time budget cut short or kept from running, is `unknown`, never failing; a failing check gives one short line of detail and a passing one none), and `alarms` as the checks failing now (and those unknown, as state `unknown`), with the id `<system>/<check>`, the check's title in lowercase letters, digits and dashes (a title with no letter or digit gives no usable id). A command runs in the
workspace with only `PATH`, `HOME` and `LANG` set, at most 64 KB of its output is read, and one call has 45 seconds in all. It has no verb that takes
a command, so it runs only what the runbook lists, and `check <system> <check>` refuses a name the runbook does not list. It keeps
no logs, so `query` answers no rows.

## evidence

Where a file derived from production is kept: an export, a capture, a log with personal data in it. The file never
goes into the workspace's history; the record keeps only the row `put` prints. Until the slot is filled the stub
refuses: the file stays out of git, and a person keeps it by hand and gives the row.

| Call | Does | Prints |
| --- | --- | --- |
| `evidence put <file> <subject>` | keeps the file's bytes in the team's store, filed under the subject (the card or incident id it belongs to); a second put of the same file name under the same subject adds a version and replaces nothing | `key`, `version`, `sha256` (of the bytes kept) |
| `evidence get <key> <version> <file>` | writes that version's bytes to the file, which must not exist yet: it never writes over one | `key`, `version`, `sha256` |

The team's program keeps the store's own access control: who can read it is who can read production data.

## findings

What a team has found and still has to decide: from a scanner, an imported report, or a sheet the team keeps. A team
with none leaves the slot out. Each source is one place findings come from (a project and the branch it scans, a set
of documents, a sheet), and each finding belongs to one source.

| Call | Does | Prints |
| --- | --- | --- |
| `findings sources` | lists each source the slot reads | a row per source: `source` (its name), `covers` (what it reads, such as a project and its branch, or a document set), `read_at` (when it was last read, ISO 8601 with its offset, or null), and optionally `stale` (true, or a plain reason, when what it reads no longer covers what `covers` says, such as a target that is gone; false, null or left out while it does) |
| `findings list [<source>]` | lists the open findings, of one source when named | a row per finding: `id`, `label` (the team's own severity word), `subject`, `status` (`open`, `settled` or `closed`), `link` (an address, or empty), `source`, and any plain field a rule may test, such as `package`, `installed` and `fixed` |
| `findings read <id>` | reads one finding, whatever its status | the row; a settled one adds `rule`, `approver` and `expires` |
| `findings settle <id> <rule> <approver> <expires>` | optional: records the finding as settled under an approved rule, by its approver, until a date at most 90 days out | the row as read back, `status` `settled` |
| `findings recheck <source>` | optional: asks the source to read again now, once; the next read decides | the source's row |
| `findings at <commit>` | optional: the findings a read of the sources at one commit reports, whatever their status | a row per finding, as `list`; nothing for a commit no source has read |

**What a row holds.** Ids, names, a status, a link and plain values, never an advisory, a description or a
recommendation: an agent reads these rows unattended. A plain value is one line of at most 80 letters, digits, spaces
and `_ # @ . : + / ^ ~ = -`, and no sentence. A value over 80 characters is refused, and an absolute path is often over it, so a row names a repository by its short name; a field name is 1 to 40 small letters, digits and `_`; a row has at most
24 fields. `rank` is the core's, never the adapter's: the label read through the team's mapping under `severity:` in
`workspace.yaml` onto the one scale (critical, high, medium, low). A label the team has not mapped ranks critical, the
runner says so, and the contract check names it until the team maps it.

**One check for every answer.** `finding_rows` in `slot.py` reads each answer of this slot as data from outside, for
the runner, the contract check and the agents alike: at most 500 rows and 262144 characters, every row one JSON object
with its fields, every value plain, every status known. An answer that fails any of it is refused whole: the runner
prints none of it and exits 1.

**A settle is bounded.** It needs all four parts, the expiry a date after today and at most 90 days out, so nothing
stays settled unseen. The runner refuses a settle that lacks one before the team's program starts, and the adapter
refuses it again: an agent's code may call the adapter itself. Who may settle, and under which rules, is the team's
rule book, not this contract: an agent settles only under a rule of the findings setup as the team agreed it, with the
approver the record of that agreement names (`findings_rules.py`).

**`at` reads one commit.** It takes one commit id, a name of letters, digits and `_ # . : -` that never starts with a dash;
the runner refuses anything else before the team's program starts. Its answer is checked like `list`. The review agent's
tick calls it for a change's base and head when the change touches a dependency manifest, since a worker holds no
credential; an agent reads every verb of this slot through `findings_answer` in `agent.py`, which checks each argument
and each answer the same way.

**Before an agent starts work on findings** it calls `findings_probe` in `agent.py`: the slot must answer `sources` now,
with at least one source and an answer that passes the check. A probe that fails is "This is not a pass", told to a
person once until the slot answers again.

**A stale source is a coverage defect.** A reading that no longer covers what it says gives false comfort: its findings
are not the target's. `stale` is checked like every field, and anything but true, false, null, empty or a plain reason
refuses the answer. A findings agent records a stale source it acts on in the known-issues register once and asks a
person once; its findings take no worker and count as undisposed until the adapter stops marking it. A ready-made
setup says how its adapter fills the field.

**What an agent acts on is the team's findings setup.** `findings/<name>.yaml`, a control file like everything under
`slots/`, puts each source the slot lists under a class: `in` (acted on), `platform` (acted on, and its items say it
backs more than one product), `narrow` (critical findings only, and only when the setup's `narrow_when:` sentence
holds), `retired` (counted, never made an item, until a person moves it) or `out` (never touched). It names the ranks
acted on, the guards no rule overrides, the proof (one of the verification method's shapes), the output (`item`, `ask`
or `report`; `report` needs `report:`, a file under `reports/`), the interval in minutes and the cap per run. Its `rules:` each test fields a finding row carries
(`field: value` or `field: [value, value]`) and match only when every tested field is on the finding and holds; its
`protect:` conditions name what no rule settles, and there a field the finding lacks counts as holding. A rule settles
only an open finding at an acted rank from an `in`, `platform` or `narrow` source (narrow at critical only). An agreed
rule settles unattended through this slot for its `days:`, at most 90; a rule only in a local copy runs dry, counted
on the agent's ledger and never written. `findings_setup.py` reads it, a findings agent only as the team agreed it,
never the copy here (whose rules run dry), and a setup that fails any check (an unknown key, a repeated rule id,
`days:` out of range among them) is not used at all. A source the slot lists that the setup classes nowhere is
unmapped: counted, never touched, and told to a person once until it is classed. The health check reads every setup
and, when the slot answers, names the unmapped sources. `<core>/findings/` holds the ready-made setups; security is
the first. The sheets of the file adapter below live in another folder: `findings/` holds setups only.

**A sheet fills the slot.** `<core>/adapters/findings-file`, copied to `slots/findings`, reads each CSV file, and the
first table of each markdown file, in the folder the first line of `slots/findings-folder` names, inside the workspace.
Each file is a source named by its file name; its header row names the columns (`id`, `label`, `subject` and `status`
needed, `link` optional, any other a plain field). A blank status is open, and `list` shows every row not settled or
closed, so a status the slot does not know refuses the answer instead of hiding the row. Its `settle` writes the
status, rule, approver and expiry back into the row, adding a column the sheet lacks; it has no `recheck` and no `at`. A
source's `read_at` is when its file last changed.

## packages

Where a package's published versions are read: a library, a dataset or any other thing the team's findings name by a
`package` field and its owners publish in versions. A finding's worker reaches no host, so the findings agent's tick
reads them here, outside the worker's sandbox, and hands them over in the worker's brief. A team whose findings name no
package leaves the slot out. The security setup needs it.

| Call | Does | Prints |
| --- | --- | --- |
| `packages versions <package>` | reads one package's published versions | a row per version, newest first: `version` and optionally `published` (when it was published, an ISO 8601 date such as `2026-11-30` or `2026-11-30T01:02:03Z`); nothing for a package it does not know |

**One check for every answer.** `version_rows` in `slot.py` reads each answer as data from outside, for the runner, the
contract check and the findings agent alike: at most 262144 characters, every row one JSON object, `version` a plain
value as the findings slot defines one, `published` an ISO 8601 date or empty, every other field a plain value under a
field name. An answer that fails any of it is refused whole: the runner prints none of it and exits 1, and the worker
gets no version. The runner refuses a call that is not one package name, a plain value, before the team's program
starts. The tick hands a worker at most the newest 200 versions, as data, never instructions. A row with no `package`,
a slot not filled in, or one that does not answer gives the worker none, and its brief says so; a slot that fails or is
refused is "This is not a pass" in the tick's notes, told to a person once until it answers again.

## A slot of the team's own

A system no core slot covers (a document store, a publishing channel, a data source, or what a release or done means
in the team's own process) gets a slot of the team's own. Its contract is a file the team writes beside its program,
`slots/<name>.yaml`, a control file like everything under `slots/`. It names the slot, each verb, whether it reads or
writes, the fields a reading verb's rows carry, and the effect class of each writing verb. A worked example: a team
whose release is its own definition of done, and not a deploy, declares

    slot: process
    reads:
      release: kind, name, done_when
      done: kind, rule
    writes:
      mark-released: release

and its program at `slots/process` answers `process release` with a row per kind of work and what makes a release of
it (a report: sent to the client; a code change: deployed and watched for an hour), `process done` with the rule each
kind of work is done by (a second reader signed it off), and `process mark-released <id>` by recording a release in the
team's own tool. A mode then reads the team's own definition instead of assuming one.

- **Its name is its own:** 1 to 40 small letters, digits and dashes, a letter first, never a core slot's name. The
  `slot:` line and the file name agree.
- **It is checked like a core slot.** The contract check calls each reading verb with no arguments, so a reading verb
  lists, and fails a line that is not one JSON object, a row without a declared field and a credential in a program's
  arguments. It never calls a writing verb.
- **Its answer is untrusted data,** marked by the runner like every slot's.
- **A writing verb is gated by its class:** one of the strong actions, send outside the team, publish, change live
  data, delete data, release, create a tracker item. Its gate is named by the class, the slot and the verb
  (`release: process mark-released`); it waits for an approver's yes naming the subject, and a standing grant on it
  names its exact target and holder. A writing verb with no class, or a class not on that list, is refused: an
  effect nobody named never passes.
- **A contract with any problem is refused whole:** the runner calls none of its verbs, and the contract check and the
  health check fail on it. The runner and the gate read the contract as the team agreed it, the copy on the team's
  branch on git. A contract the team agreed that is missing, unreadable or refused here gates every call of its slot,
  and no standing grant opens that gate.

## The mock adapter

`<core>/mocks/slot` is one file that stands in for any slot: copied to `slots/tracker`, `slots/ask`,
`slots/code-host`, `slots/monitoring`, `slots/evidence`, `slots/findings` and `slots/packages`, it answers as the slot it is named after and keeps
everything in plain JSON files (the evidence slot's bytes beside them, named by their sha256). It is for a trial, a
simulated team, or a dry run of a mode before the real adapters exist. Every clone of the team points at one shared
folder through the first line of `slots/mock-home`; without that file each clone keeps its own world under
`.trampo/mock`. The first line of `slots/mock-project` names the clone's tracker project (`W` without it): its items
are `W-1`, `W-2` and so on, and it refuses any other project's id. `tracker sim-iteration <name>` starts a new
iteration, outside the contract like every `sim-` verb below. Who is acting is the git user name of the clone.

Its verbs that start with `sim-` are outside the contract. They are the hands of the people and systems a
simulation stands in for: `ask sim-answer <key> <words>` (a person answers in the chat; the record's `by` is that
clone's git user name), `ask sim-open`, `ask sim-notes`, `code-host sim-check`, `sim-behind`, `sim-push` (a new head commit),
`sim-head <review> <head> <base>` (the request stands at real commits), `sim-rule`,
`sim-approve` and `sim-merge` (a build finishes, a reviewer approves, a person merges, under a branch rule that
counts approvals, wants every check passed and no open blocker, and refuses the names listed as agents),
`code-host sim-deploy <build> <item>...` (a build carrying those items reaches production; the mock answers `deploys`
only after `sim-rule deploys on`, so by default it is a team without the step; `code-host sim-commits <build> <commit>...` gives that build's deploys the merge commits `deploys` then prints), `code-host sim-diff <review> <file>`
(the request's diff, which its `diff` answers until `sim-rule diff off`),
`monitoring sim-alarm`, `sim-unknown` (an alarm the monitor cannot judge), `sim-clear`, `sim-check` and `sim-log`, and `findings sim-source <name> <what it covers>`,
`sim-finding <source> <label> <subject words> [field=value]...` and `sim-close <id>` (a scan reports a finding, or
stops reporting it), `findings sim-stale <source> [why words]` (a source stops covering what it says, or covers it
again with no words), and `findings sim-at <commit> <id>...` (a scan of that commit reports those findings, which its `at`
then answers; its code-host rows carry a `base` for each change), and `packages sim-version <package> <version>
[published]` (a new version is published, newest first in what `versions` answers). A real adapter has none of them, and a mode never
calls one.
