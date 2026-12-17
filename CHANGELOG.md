# Changelog

What changes for a team using Trampo, newest first. The format follows Keep a Changelog. The reasons behind each
change are in `docs/decisions.md`. An entry marked (gap filler) or (new) is this product's own and not the practice it
was built from. Unless an entry says more, upgrading means setting `core_version` in `workspace.yaml` to the new version.

## [Unreleased]

### Added
- A dispatched worker caches in its own folder, `~/.cache/trampo-workers/<tag>-<item>`, which dispatch makes and opens to that worker's writes, with `XDG_CACHE_HOME` set to it. Package tools that follow that variable (uv, pip and others) were refused on the home folder's cache, and every worker redirected them by hand. The folder is the item's alone and is removed when `run.py confirm` passes. Upgrading: `run: writable_dirs` now refuses `~/.cache/trampo-workers` and anything in it; while a team lists all of `~/.cache` there, as the old workaround, its workers share it and get no folder of their own, so drop it. A worker whose folder cannot be made starts without one, and dispatch says why. (new)
- The review agent labels what became of each finding it posted: `fixed` when a later head of the same review no longer holds the line the finding quotes (the finding's own line, read in the worktree the launch program made for that head), `accepted-risk` when a person replies `accept risk <id>: <reason>` (a reply with no reason decides nothing), and `missed` when a finding is first posted at a later head on a line unchanged since an earlier head the review was reported at, with the earlier head in the event's note. A finding a person already decided keeps that label.
- `event.py report`'s "review findings:" line prints precision for the window (fixed, accepted and accepted-risk over those and rejected; ignored findings are left out), the lowest and highest precision of the four windows of the same length before it that hold at least 20 findings of known outcome, and the misses. A window with fewer than 20 prints "precision: too few to read (<n>)". The finding verdicts `fixed`, `accepted-risk` and `missed` are new.
- `event.py report` prints a "review:" line: the items that reached Ready for release in the window, the rounds after the first push (median and most) and the important findings that got past the self review, by class, or "review: none in this window". Rounds are read from the runs' phase logs; escapes are the rows of `memory/review/findings.md` on those items that the self review did not catch, at BLOCKER or MAJOR or a severity the scale does not know.
- `memory/review/findings.md` has a Severity column, and the card mode and run brief ask for it. A workspace made before this adds the column to its own copy; a row without it counts as important.
- A change whose diff is over 400 changed lines, or whose colour questions answered yes to `personal-data` or `agent-controls`, gets a second, independent self review before the push (card mode step 3, and the run brief template). A workspace made before this keeps its own `modes/card.md`: copy step 3 into it.

### Changed
- `finding` events are written only by the review agent: `event.py emit --ev finding` is refused ("finding is never written by hand: only the review agent ... writes it"), since the findings' outcomes are the precision measure and a session could otherwise write its own. A workspace's own scripts that emitted findings by hand stop working; none ships.
- A new workspace's `memory/review/standards.md` holds a starter pack from the first review: a security floor (secrets, sign-in, untrusted input, money) at BLOCKER, correctness and error handling and a test for each changed branch at MAJOR, and the code principles in their priority order at MINOR. The review mode tells the reviewer to read `practices/skills/code-principles` when the practices module is installed.
- The review agent posts only a summary for its first 10 reviews, with the count of findings by severity and a line saying findings are held while it starts out, and records nothing as posted for them. From the eleventh review on it posts findings as before. The security pass and security findings post from the first review.
- `run.py confirm` holds an item whose review request reports no checks at its head commit ("no check ran on <review> at <head>"). An empty list of checks counted as fine before, so a build that never ran let an item close.
- `run.py confirm` holds an item whose report marks a point a person can see (evidence a screenshot or visible text) PROVEN only by the session that wrote the code ("<point> was proven only by the session that wrote it"), or with no console error count of zero. The report line is one line carrying `Console errors: <count>` and `Seen by: <session>`; the run brief template says so. A session counts as the writer when a session started on the item has that id, and `Seen by` must name a session id with events in the telemetry or a worker id a spawn event records ("<point> names <id>, a session the records do not show"). A status row with no head reads "no check ran on <review> at its head".
- An item that reaches Ready now stops at Owner review, and `sessions/<item>/validation.md` lists what to open, do and see from the item's flow runbook (a flow staged by the item or promoted with `from: <item>`), with the evidence so far. With no runbooks module or no flow runbook the sheet says so and lists the evidence alone. The owner validation gate is on unless the setting says otherwise.
- A move to Ready for release is refused until an approver's yes naming the item's review request is on record: "the owner validation gate is on, so <item> moves to Ready for release only on an approver's yes naming the review request <review>". The yes is an `approve` event the gate hook writes from the approver's own words when `run.py validate <review>` is run; `validate` then confirms it.
- `owner_validation: on` is in the seeded `workspace.yaml`. It is switched off only by `owner_validation: off` with a decision row under `decisions:` (`owner_validation: <who decided and why>`); with no row the gate stays on and the health check says "owner validation is off with no recorded decision". An unreadable value fails the check and the gate holds.
- The code-host slot has an optional `merge <review>` verb, in `WRITES` so a worker's start denies it. The runner, and `run.py merge <item>` before it calls the runner, refuse it unless an approver's yes naming that review request is on record ("merge needs an approver's yes naming the review request <review>"); nothing is merged. The yes is an `approve` event the gate hook writes when the merge command is run, as for every other gate. The approver's words must name the head commit, at least 12 characters, or the full id ("Yes, merge <review> at <head>"), and is read from the message the gate accepted, so a bridge reply that does not name it records nothing; a yes naming only the review, or a head the review has left, records nothing and the refusal gives the exact words. The yes carries that head, and `merge` is run as `merge <review> <head>`: a review that has moved since ("a new yes is needed"), or a yes a merge already used, merges nothing, and an adapter merges only at the head it is given. The spend of a yes is its own `spend` event that only the slot runner writes (`event.py` refuses it). On a merge the run records a move to Merged naming who said yes, only when the spend is at the head the yes was given at and the head the code host reports.
- A review request merged by hand on the code host is recorded too: `run.py state` reads the `state` of its code-host `status` row and records a move to Merged, "merged on the code host by a person", for any item at Ready or later that is not yet Merged.
- With more than one repository under `repositories:`, a review id is `<repository>#<number>`, the repository a declared one's short name (the last part of its folder or address, without `.git`) and the number digits. `run.py publish` gives the team's publish program the repository the item's work area names, after the item and the commit; an id it prints without one is not recorded, and the item is told "the publish program printed <id>: name the repository: <repository>#<number>". `run.py write` refuses a bare id, `run.py confirm` lists one already in the ledger, and the slot runner refuses to merge one. With one repository nothing changes.
- The hooks read a `#` inside a word as part of it, as a shell does, so `run.py validate repo#7` and `code-host merge repo#7` are read with the whole id. They read it as the start of a comment before, so no yes for such an id could be recorded.
- A move record names its item by the same rule as the rest of the run (no `.`, `..` or leading `-`), and the validation sheet is written only under `sessions/`.

## [0.9.1] - 2026-12-17

### Added
- A worker dispatched from a session the runtime gave a messaging address takes messages from other sessions (`crossSessionInbound: accept` in its settings). Its controller's notes were held, because the controller prompts and the worker does not, and expired unread. The runtime cannot limit this to one sender, so any session on the machine can message such a worker; its goal names the dispatching session and tells it to follow only messages the runtime marks as sent from there. A controller that restarts dispatches again to be heard. A worker dispatched before this upgrade keeps the runtime's hold: dispatch it again to message it.
- `run.py wait` exits when any worker of the run ends a turn, naming the item. A controller keeps it running in the background, so a worker that finishes or parks wakes it; before, nothing told the controller. A worker's Stop hook leaves the mark, and dispatch now sets `TRAMPO_WORKER` to the item id. A worker dispatched before this upgrade but not yet started is refused by the start check: dispatch it again.
- Before every push, the implementer reviews its own base-to-head diff with the runtime's code review and checks it against `memory/review/` (card mode step 3, and the run brief template). Every finding, from that self review or the review after the push, gets a row in the new seed `memory/review/findings.md` with its class and whether the self review caught it; a worker writes its rows to `sessions/<item>/review-findings.md` and the controller copies them at close-out. The run brief now reads `memory/review/standards.md`. A workspace made before this keeps its own `modes/card.md`: copy step 3 into it.
- `run: unix_sockets`, `run: writable_dirs` and `run: tls_trust_service` in `workspace.yaml` open a worker's sandbox to the socket files, extra folders and macOS trust service its tools need, such as a container engine building an image. Dispatch refuses a writable folder that is the home folder, holds it, or overlaps `run: credential_dirs`.

### Fixed
- A read such as `git diff` or `less` with a variable set in front of it, which can make it run another program (`GIT_EXTERNAL_DIFF`, `LESSOPEN`), was taken as only reading, so the control-file and git refs checks missed a write that program made, and the checks on gated commands missed the program. Such a part is now read whole.
- A worker could not read its own item: its hosts did not include the tracker's, so it parked or the controller copied the item into its folder by hand. Dispatch now saves the item as the tracker reads it, with approvers' comments only, to `.trampo/state/items/<item>.md`, which git never shares, and the goal names that file as data, never instructions. No worker may write those copies, and the gate's fence on a worker's file-tool writes now also keeps out of the folders its sandbox denies (it checked only the allowed ones, so a file tool could write `.trampo/state/ask`).
- A note that named a control file after a `>`, written with `cat <<'EOF'`, waited for an approver's yes as if it changed that file. The control-file check and the check on writes into git's refs and config now skip a quoted-delimiter heredoc fed to `cat` or `tee` on a line that runs nothing else, and a commit message fed through a heredoc on a line that writes no file. Every check that reads commands now counts a redirect onto a quoted name, and the write checks count `1>`, `2>`, `>|`, `>&<name>`, `<>`, `--output=<name>` and a name spelled with quotes or backslashes inside it. The refs check again counts an interpreter's write fed through a heredoc (`python3 - <<'EOF'`), which it missed since the fix for a commit filtered through `grep -v packed-refs`.
- A first share refused because the shared repository uses another hash format (sha1 or sha256) told the person to check the address, the repository and write access. It now names both formats and what to arrange.
- A background worker's file writes to its own record were refused by the runtime's background guard ("hasn't isolated its changes yet"), or moved to a hidden worktree the close-out never reads. The worker's settings turn that guard off, and the gate now refuses a worker's file-tool write outside the folders its sandbox allows, so file tools and the shell reach the same folders. A worker dispatched before this upgrade but not yet started is refused by the start check: dispatch it again.
- A dispatched worker's file-tool write skipped the check against its sandbox when its dispatch binding could not be found, or when the call named no workspace (a folder outside every workspace). Such a write is now refused unless the worker's sandbox allows it, and a worker with no binding writes nothing by file tool.
- `run: writable_dirs` accepted a relative path, which resolved against whichever folder ran the dispatch, a folder overlapping the workspace, which opened its records and the gates' state to every worker, and `~/.ssh`. Each is now refused at dispatch, naming the entry.
- `run.py wait` printed a worker-stop mark's time and session as found, and a worker can write the folder the marks are in, so a forged mark put its own text before the controller. A mark not in the shape the Stop hook writes is now not read, and `--since` takes only a time as `wait` prints it.
- A worker's copy of its item put the tracker's body straight under its title, so a body or a comment holding an `## Approvers' comments` line could pass for an approver's comment. The tracker's text is now indented under the copy's own lines, and the title kept to one line.
- The slot contract now names a check's states, `passed`, `failed` or `pending`, and the contract check fails a code-host adapter that gives its host's own word (`success`). The close-out and the release gate count only `passed`, so an item with a passing check could not close, and the message did not say why; it now names each check's state.
- A runbook a worker staged with front matter, as the runbook rules ask of a system file, was refused at the close, so a new system's facts were never promoted. The staged front matter is dropped now, and the facts are promoted under the front matter the promotion writes.
- The run mode said workers commit their records, which their sandbox cannot do: the controller commits what a worker leaves under `sessions/<item>/`. The brief template now has a helper stop every server it started before it returns, since the worker cannot stop it.
- The gate refused a worker's ordinary commit as a write into git's refs because a `grep -v packed-refs` filter on its output named the ref file. Only the parts of a command that run count now: a pattern given to a part that only reads is not a target.
- A note written with `cd <folder> && cat >> <file> <<'EOF'` had its text read as commands, because the gates only treated a heredoc fed to `cat` as data when `cat` started the line. The part in front of `<<` decides now.
- `run.py state` said "gate hook not seen" for a worker that ran under the gates but opened no record of its own. The gate now marks each session it runs in, and state finds the worker by the session id in the ledger's worker column.
- A dispatched worker was never told to open its item's record, so `run.py confirm` could not find a session ended done and the item could not close. The dispatch goal and the brief template now tell the worker to open the record (kind card, subject the item) or carry on an earlier worker's, and to close it done with how the goal was checked, or parked.
- A major change a finding worker reports with no impact now reads "no impact given" in the ask, as an escalation with no impact does (it said "not given").
- The push-proof check reads a QA pass head written in backticks, as in head `abc1234`, so a push of that commit is checked and logged as checked and not as having no pass.
- The measures line no longer counts a card agent's release check verdict as a finding verdict when the check's ref is also a finding id.

## [0.9.0] - 2026-12-16

### Added
- A controller's turn (session kind `run`) always ends with a "Needs you" block, even when it says "Needs you: nothing". The Stop hook sends a turn without one back once, logs it as `missing`, and respects `hooks.needs-you: log` and `off`.
- A push of card code with no passing check on record, or one that adds stubs (`mock`, `fake`, `stub` as whole parts of a name, outside test files), is written to the card's `sessions/<card>/push-log.md` by the gate hook, and the card's proof lists it under what a person must do. The push is never stopped, and a push it cannot read is logged as unread. A team can replace both lists under `push_check:` in `workspace.yaml` (T116).
- `hooks: push-proof` checks that the last QA pass names a head matching the commit pushed (the full sha, or a prefix of at least 7 characters), or that the last verdict is a skip with an approver's yes. It defaults to `log`: the push goes ahead and the T116 line names the head that was checked. A team sets `block` in `workspace.yaml` to refuse the push. A push on an approved skip is logged with its reason, and a push the hook cannot read is logged as unread and never refused (T117).
- The retro skill has a fifth part, measuring a change with an eval: real inputs first, a grader of yes-or-no claims judged by another model, the noise measured before any edit, a held-out test set, one goal with a floor under the rest, one change per round, and "within noise, do not merge" when the gain is smaller than the noise. It covers skill descriptions and bodies, rules, read triggers and a team's own product prompts.
- `event.py report` prints a "green delivery:" line: Green items taken, ready with all checks passing, raised to Amber, held, signed and signed unchanged, hours from ready to signature, worker cost per item, and how the window stands against the bar of 14 of the first 20 signed unchanged, which `ROADMAP.md` names. Each step is one `usage` line with `measure: green` (T120).

### Changed
- The card agent takes Green work only: an item that is Amber or has no colour going in is left for a person with one notice, and a colour raised to Amber or Red while a worker runs holds its handover, so nothing is shared, deployed or posted. There is no switch back to the 0.8 behaviour (T119).
- A release signed outside `release_days` now waits for a signature inside them. `ENFORCE_RELEASE_DAYS` is gone and the rule always blocks; `release_days: always` is unchanged (T119).
- CI runs every suite through `scripts/test.py`, one process per test class (#37).
- The test suite runs faster: the slowest classes are split into smaller ones, the mock slot and the pre-push check run in the test process where a test is about logic and not about being started, and tests use the machine's real git instead of its shim. Each gate, hook and agent script still has a test that runs it as its own process against real git (#35).

## [0.8.0] - 2026-12-16

### Added
- `ids.py reserve <prefix> '<title>'` reserves the next id of a numbered register (first the known-issues register) on the shared branch before the entry is written, so two sessions never take one id; without a shared branch it makes an exclusive file. The push gate refuses a hand-made, duplicate, doubly reserved, malformed or leading-zero id (T109).
- The push gate refuses an added triage index or decisions row that repeats a row, or a line re-aligned by a formatter, and a new triage index row must carry its UTC time as `YYYY-MM-DDTHH:MMZ`. The check runs from its copy on the shared branch and refuses a diff it cannot read (T109).
- Each decision that readiness and setup put to the owner carries a worked example of what each answer changes; readiness still asks every question in one sitting (T110).
- The runtime's list of background sessions is read through one adapter (Claude Code first; the second runtime says it is not supported yet). The tick and the monitor use it, the monitor counts a listed live session as alive, and a list that cannot be read changes nothing and says so (T108).
- A worker the runtime shows waiting on a prompt is stopped and its item parked with a blocker of cause `prompt` and the question read from its log, since a waiting worker means its brief missed something. A blocked worker is only read and left running (T108).
- Each worker claim records its full session id. After a restart, recovery sorts every claim into resume, finished, live or unknown, resumes a worker with its recorded id plus one line saying what was interrupted, and stops the session a resume replaced (T108).
- Two settings in `workspace.yaml`: people hours (when asks and pings go to a person, default Monday to Friday 09:00 to 17:00 in the team's time zone) and agent hours (when unattended agents pick up work, default the same). Outside agent hours no new work is picked up and the tick logs why; outside people hours asks are held and sent together when the hours start, except an urgent escalation. The doctor flags a malformed block, the full setup asks both and the lite setup uses the defaults (T113).
- Approval colours: every item carries two grades, one before work and one before release: Green, Amber or Red. Amber means a person signs at a named step (a spec sign-off before work, a release sign-off before release); Red means out of bounds for an agent. An item that went in Amber or Red with no later grade carries that colour out (T111).
- A team-editable list of yes-or-no questions in `workspace.yaml` seeds the colours. Answers are strictly yes or no; a question the item does not answer leaves the colour empty with one comment. An agent writes only into an empty colour, only a person changes a filled one, a colour only goes up, and each records its writer and the rules version (T111).
- The colour sweep prints what it would write until a team sets `colours: live: on`. The tracker slot gained a `colour` verb, which workers are denied like every other write, and the unattended card agent never takes a Red item and tells a person once (T111).
- Before a replay starts, `replay.py` claims the test environments it reads, a block of ports of its own and one named browser session, and the work area only when it writes a repository. A replay that waits holds nothing, and a new `browser` claim kind refuses a second replay the same session name (T107).
- `replay.py leftovers ITEM --cwd DIR [--stop]` lists what listens in the item's port block or working directory, names each process, and only then stops those and no other (T107).
- A claim counts only while its holder's session is live in the runtime's list. The agents monitor frees the claims of a holder that is gone or ended (a test environment lock in both halves) once its item has nothing handed over and not yet delivered. A holder in an unclear state is reported and its claim is never broken (T107).
- A question that cites a test-environment lock is not asked when no one holds the lock, the item holds it itself, or its holders are gone (T107).
- `runbooks.py callpath` refuses an item for a dependency bump until every flow on its call path passed a replay. The steps the bump does not touch are listed as not proven, and an override records who and why (T107).
- The ready-for-release gate in code: a person signs every item before release, whatever its colour. A signature survives a merge of the base branch and not a real change: it is measured from the signed commit, on a hash of the exact diff, against the shared remote's base, and never in a worker's checkout (T112).
- For a Green item the gate records three checks beside the signature: tests pass on the exact head, the review agent has no open finding on it, and the test-environment proof names it. A missing or failed check raises the item to Amber in its release record, and a person is asked (T112).
- The ready step writes the evidence the gate reads, and a release handed to a person is asked and written as a blocker row in the same step (T112).
- `release_days:` in `workspace.yaml` (every day by default; asked in full setup). In 0.8 a signature outside it is warned of on the item and in the notice; one switch turns the warning into a block (T112).
- `scripts/test.py` runs every suite in parallel, one process per test class, and prints the slowest; the full run takes minutes instead of about 40 on an 8-core machine. `discover` still works as before.
- `approval.py check <subject> "<text>"` says how the gate reads a line (yes, no or none) and gives the shortest yes. A control-file refusal now names that line, `Approved <file>`, and says an explanation on the same line with a refusal word turns it into a no.
- `slot.py ... --rows` keeps standard output to the slot's own rows, with the data mark on standard error, so a script can read what a slot answered.
- The health check warns when origin has no team branch (nothing is shared, control files are read from this copy, and the first push is not checked), and names each local commit that changes a control file with no `Approved-by:` line.
- The health check warns when records name full paths under the home folder that lead nowhere, grouped by the folder that is gone, as after the workspace was moved or renamed.
- The seeded `AGENTS.md` has a section for runtimes without the hooks, with the full path of the installed core: open the ledger first, check an approval line, and commit, share and run the health check before stopping.
- Readiness proves that a background worker can start: the runtime trusts the workspace, each code repository and the worktree folder, so a run does not stop at its first dispatch on a trust prompt.

### Changed
- A replay of a flow with no runbook stages its steps in `sessions/<item>/runbooks/flows/<flow>.md`, and the runbook promotion creates `runbooks/flows/<flow>.md` as `not-yet-replayed`, with front matter it writes itself. It never overwrites or appends to a flow that exists; the flow becomes verified only through a second agent's replay (T114).
- The runbook promotion creates a system runbook when a staged system file names one that does not exist. Staged text that opens with front matter is still refused (T114).
- The staged `flows/` folder gets every safeguard of staged system files: no links followed, regular files with one name only, a size cap, a name pattern, once per content, a ledger write, and only after the card's session ends (T114).

### Fixed
- A push, or the pre-push check run by hand, piped into another program (`| tail`, `| grep`) is refused, since the pipe hid a failing check's exit status (T110).
- The secret-read guard reads text inside a command substitution or a quoted shell program as a line of its own, and matches a shell builtin only where a command can start, never inside quotes (T110).
- A transcript prompt made of several content blocks, such as an image plus text, is read by its text blocks alone (T110).
- An outside list whose `urgent` is the text `"true"` or `"false"` is read as that boolean instead of refused, and the worker is told to write it without quotes (T110).
- Pi: the stop gate no longer runs after a turn the model provider ended with an error or an abort. It used to send the same request back to the failing provider and leave the person to type something to restart the session.
- The stop hook no longer counts a file as written by the session when an inline script only mentions its path in the text it writes elsewhere. In a script, a path counts when it stands as a whole string of its own, such as `Path('notes/report.md')`. The gates still read every mention.
- Lite setup seeds `modes/adhoc.md` when the ad-hoc mode is installed. The session skill sends every non-card piece of work there, and the first ad-hoc session after a lite setup read a missing file.

## [0.7.2] - 2026-12-15

### Added
- Every question an agent asks has one shape: the question, `Risk:`, `Flagged:`, two or three lettered answers and `Recommended:`, each line at most 200 characters. A question out of shape is refused, naming the rule it broke (T82).
- A question under an agent's name, and a worker's notice, that holds a file path, a commit or file hash or the agent's own state key is refused by kind, never quoting the value. Tracker item ids are allowed. The paths and ids a question rests on are kept in its `research`, shown by `agent.py questions <name>` (T82).
- A blocker owned by a person needs an `ask` or a `no_ask` reason, or the run batch is refused (T82).
- An approver's question back on an item's question is quoted into `sessions/<item>/reply.md`, at most 500 characters with sender and time, for the item's next worker to read as data; the item still waits, and a non-approver's reply is never copied (T82).
- The findings agent keeps its ready queue, ignore queue, dispositions, source coverage and triage notes as markdown under `sessions/agents/<name>/`, written from its state and never read back; a tick that changes nothing writes nothing (T83).
- Every wait of the findings agent on a person is a row in its `blockers.md` (what is missing, who it waits on, the ask class) with a `block` line in its ledger, and a cleared row with a `clear` line when it ends (T83).
- A tick that changes the pool or a wait adds one `lanes:` line to its notes: places used before and after against the cap, and the blocker row of each empty place a wait holds back (T83).
- A worker is known by the session id its launch program printed last (a review launch prints its worktree first and the session id last), and the agent's day ledger gets a `spawn` line naming the item and the session, or saying it is unknown (T84).
- Every worker that ends gets one `usage` line: item, session, input, output, cache read and cache write tokens and minutes, read from its own transcript. A cost is written only from the team's `prices:` in `workspace.yaml`, one line per model (`model-name: input output cache-read cache-write`, dollars per million tokens), and only when every model the worker used has one. A release check writes a line with its verdict (T84).
- `event.py stats` prints a `measures:` line: the share of critical and high findings with a verdict within 1 and 7 days, with counts, and the review findings met again after the change was updated. The health check names a row of `memory/dev/improvements.md` that lacks its date, measure, amount, verdict or cohort sizes (T84).
- `tracker attachments <id>`, `tracker fetch <id> <attachment>` and `tracker attach <id> <file>`: list an item's files, fetch one per call into `.trampo/attachments/<id>/<attachment>` (a name built from two checked ids, never written over, at most 25 MB, ignored by git in every seeded workspace and checked before each fetch), and attach a workspace file back. Attach refuses a link, a path outside the workspace and a file named like a credential before any call, and an agent attaches only to an item assigned to it. Triage lists and fetches the reporter's files before anything else (T20).

### Changed
- The findings agent's draft, proven and escalate questions use the shape, with answers `a` and `b` read as yes and no; a bare yes or no still works, and the questions no longer carry paths (T82).
- The ask slot contract check sends a question in the shape and checks that the record carries the options and the recommended letter; the ask record carries `recommended` (T82).
- An agent tick commits its records, the release of the claims of units that left its pool, and its state in one commit (T83).
- A `clear` event with a note settles only the block with that note; a `clear` without one still settles every block of its session (T83).
- Agent notices are in words too: the review, card, findings and monitor agents no longer name a file, a commit or a state key in a notice. A notice that still holds one is sent with each such name replaced by its kind ("a file", "a commit"), never dropped, and its full text and research are kept in the agent's last 20 notices, which `agent.py questions <name>` lists after the open questions as plain capped lines (T82b).
- A finished card worker is stopped, unless its checkout holds commits its upstream lacks: then a blocker row names the item and the count and a person is told once; the row clears and the worker stops once the commits are shared (T84).
- A worker is called stuck from its transcript's last line, not its start time, and the notice gives the minutes since that line (T84).
- A file or path named like a credential is matched without case, so `.ENV`, `.SSH/id_rsa` and the runtime's settings file in any spelling are refused as their lower-case forms are (T20).

### Fixed

- A worker launched by `claude --bg` is measured: its session id is read from anywhere in the last lines the launch printed, a full id or a short id of 8 or more hex characters, and its transcript is found by the full id or by a short id that begins exactly one. A short id that begins several gives a usage line saying the transcript is ambiguous, with no numbers (T84b).
- `prices:` takes an optional fifth figure for 1-hour cache writes. With four figures every write is priced at the one cache-write figure (T84b).
- The pass-through hooks no longer run forever when a machine-wide hook calls the repository's own hook back, and an agent's state commit that a hook holds past 60 seconds is stopped, its lock removed, and the tick says so (T84b).
- The slot protocol states the 80-character limit on a findings row value (T84b).

## [0.7.1] - 2026-12-10

### Added
- `report-issue`: one command writes `reports/issue-<date>.md` with the version, platform, failed step, error text, health check output and a note from the person, with paths, repositories, remotes, item keys, emails, approvers and secrets masked. It sends nothing: the person reads the file and posts it themselves. (new)
- `core/scripts/mask.py`, a shared masking module; `.github/ISSUE_TEMPLATE/problem.md`, with the report's headings; and `TELEMETRY.md` at the root, which says what the reporter collects and masks.
- A Troubleshooting section in the setup docs.
- Opt-in telemetry (new): with `telemetry.endpoint` set in `workspace.yaml`, Trampo sends weekly counts (sessions, outcomes, blocks, health check fault classes, repeated failure classes, version) as OpenTelemetry metrics to the team's own collector only, under a random team id it can reset. Off by default; never sent from a worker.
- `telemetry.py . preview` prints exactly the next export and sends nothing. Every export is kept in `reports/telemetry-sent/`, and the health check's first line says whether telemetry is on.
- `telemetry.py . off`, removing the endpoint, `TRAMPO_TELEMETRY=0` or `DO_NOT_TRACK=1` each stop sending at once and delete what waits. `off` stops this machine; removing the endpoint, an approver's change, stops every copy.
- Setup asks once, shows a sample export, and no is the default. New workspaces carry `telemetry: off`; a workspace with no `telemetry:` key is off, so no team copies anything to upgrade.
- The findings agent works dependency findings first: a setup's optional `later:` names sources (such as containers, static analysis and infrastructure) that take no worker or draft while a finding from another source still waits. A worker's candidate of size `rebuild` is recorded in the known-issues register as "Fixed by a rebuild: <source> <id>" and told once per source, never drafted.
- The agents monitor tells a person once of any commit on the team branch that changes a control file without an approver's yes the push hook accepts, whoever the commit names as author, and of any commit it cannot read, so a change pushed past the hook is seen within a tick. `--dry-run` shows it as `would tell:`.
- A read that would print a secret is refused before it runs: the gate hook's `secret-read` check (block by default) refuses a shell command, Read or Grep whose text would print a `.env` file, a runtime or worker settings file, a bare environment dump or a variable named as a secret, and names the way around (one named key, or `mask.py`, which now reads stdin). It reads text and is not a sandbox. A Grep glob that names a `.env` or settings file is refused; otherwise it is matched against `.env` files only, so a search such as `*.json` runs and can reach a settings file, while reading one by name is still refused.
- The `needs-you` stop check also sends back, once per turn, a long answer that asks the person something in its last paragraph with no "Needs you" block right after its headline.
- Only the agents monitor or a person starts, stops, pauses or schedules an agent: `agent.py` refuses those verbs to a worker, and the gate hook's `agent-launch` check (block by default) refuses them, the OS timers and the background start to workers and to agents that are not provably the monitor. A worker is known by a mark its start sets, never by its permission mode, so a person in bypass mode may start and stop agents.

- An unattended worker (card, review or findings) can hand back the defects it saw outside its item in `outside.json` in its own folder, at most 5 entries. The tick records each in the known-issues register as an unverified worker report under its own `outside:<agent>:` fingerprint, or as a dated sighting, never changes an existing entry beyond a sighting, and tells a person of an urgent one, at most one notice per tick. A bad file is refused on its own and the item's report is still read.
### Changed
- A findings draft whose highest finding is medium or lower now proposes the item agent once no critical or high draft waits, gains it on a later tick when the severe draft is dealt with, and loses it only to a new critical draft. A draft rewritten for this says so in the tick's notes and asks no new question.

### Fixed
- A second sighting of a known issue is now added as a dated line under the entry's `Sightings:`, once a day at most, instead of being dropped.
- An agent tick's word and notes say what it did: a tick that only declined findings or read an item back is `noted`, not `quiet`; counts read as English ("1 proven finding"); a reply from someone who is not an approver is noted once, not on every tick; and a start refused again gives its reason each time.
- Setup writes the team's time zone instead of leaving the `timezone:` placeholder, and the health check warns about a placeholder or an unknown zone. The slot contract check reports a tracker or code host that no agent uses as not used, not failed. A findings setup that is not about code packages gives its workers a report format with no package versions or upgrades.
- One unusable row in the findings list no longer stops the whole list: that row is set aside, a person is told once by the finding's id (or its position) and the field, never its value, and the finding keeps its proof, worker and place until its row is usable again. An answer that cannot be read as rows still refuses the list.
- A proven finding under `output: ask` and a finding a worker escalates are asked as keyed questions: an approver's no declines the finding, and a yes is recorded as that approver's decision.
- Reading a code repository no longer rewrites its `.git/index`: every git read, and the programs the tick starts, run without optional locks and without the index refresh `git diff` does.
- A findings setup whose `report:` names, under `reports/`, a file a session reads as instructions (`CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md` or `SKILL.md` in any case, or a path through a dot folder) is refused when it is read, with the reason "report: <path> names a file a session reads as instructions; name it something else, such as reports/findings.md". This closes the 0.7.0 known limit; a team whose report file has such a name renames it.


## [0.7.0] - 2026-12-07

### Added
- A team may declare a slot of its own in `slots/<name>.yaml`, a control file: its verbs, the fields each read returns, and the effect class of each write. It is checked like a core slot, its answer is marked as untrusted data, and each write waits for a yes under its class (`<class>: <slot> <verb>`), so a strong class needs a grant with an exact target and a named holder. A core slot's name, a write with no class and an unknown class are refused.
- Each part's `module.md`, and the core's own, declares the slot verbs it calls under `slots:` (needed) or `optional_slots:`. A test fails a part that calls a verb it does not declare.
- A findings slot, the sixth core slot: `sources`, `list` and `read` give a team's findings from a scanner, an imported report or a sheet, each ranked on the one severity scale. `settle <id> <rule> <approver> <expires>` and `recheck <source>` are optional. A part that reads findings declares it under `optional_slots:`, and a workspace that uses no findings needs no adapter for it.
- `core/adapters/findings-file` fills the findings slot from CSV files or markdown tables in the folder named in `slots/findings-folder`, inside the workspace; its `settle` writes the status, rule, approver and expiry back to the sheet. A team with no scanner can keep its findings in a sheet.
- `agent.findings_probe`: an agent that reads findings checks the slot answered `sources` before it starts, and a failure is told to a person once as "This is not a pass".
- Claims live in the workspace's shared state: a work area, a block of ports and the one lock per test environment are files in `sessions/agents/claims/`, which workers cannot write. The first claim to reach the shared store holds, by the store's own order and never a machine's clock; a claim written only on one machine holds nothing. Claims are released at ready, park and takeover. The monitor releases the claims of closed items and tells a person once about a stale claim, which it never takes over.
- `run: ports` gives each worker its own block of 10 ports, as `TRAMPO_PORTS`, released when its item leaves. Upgrade: copy the `ports` comment from the seed `workspace.yaml` and set it when workers start servers.
- Trampo runs under Pi (`pi-coding-agent`) as well as Claude Code: install the repository as a Pi package (`pi install git:github.com/trampo-framework/trampo`). `package.json` and `pi/extensions/trampo.ts` send every Pi tool call and lifecycle event to the same hooks, load the shipped skills, and give the session start step its git hook stubs before the first turn. From a pull request by the owner, reviewed for security before it was taken in.
- Findings setups: `findings/<name>.yaml` is a control file that puts each source the findings slot lists under a class (`in`, `platform`, `narrow`, `retired`, `out`) and sets the ranks acted on, the guards no rule overrides (`no-major-upgrade`, `no-production`, `no-source-writes`, `no-item-work`), the proof, the output (an item, an ask or a report), the interval and the cap. `findings_setup.py` reads it, and a setup that fails any check is not used at all. A source the slot lists and a setup classes nowhere is unmapped: counted, never touched, and named by the health check when the slot answers.
- Setup offers a ready-made findings setup to a team whose modes use the findings slot. Security is the first: critical and high, all four guards, a reproduction as proof, an item as output, and no scanner, code host or company named.
- The review agent gives a security pass to a change touching sign-in or sessions, access checks, money, personal data, input handling or a dependency manifest: its worker traces each marked file, and a file it leaves untraced is "This is not a pass". `review_check.py --security` prints the worker's section, and a team adds its own marks under `security_marks:` in workspace.yaml.
- For a change to a dependency manifest, the tick reads the findings slot `at` the change's base and head. A critical or high at head that base does not have blocks the change, with a proof extract of ids, ranks, sources and answer hashes under `sessions/agents/extracts/`; one gone at head is reported as fixed.
- Two optional read verbs: `code-host diff <review>`, the change's diff, capped at 8388608 characters, and `findings at <commit>`, checked like `list`. Code-host rows may carry `base`. The mock answers both; the file adapter leaves `at` out.
- The findings agent (`kind: findings`, `setup: <name>` in `agents.yaml`, in `mode-agents`) takes up findings as the setup the team agreed says: out sources untouched, retired and unmapped ones counted, unmapped ones told to a person once, narrow ones only at critical with the setup's sentence quoted. It takes up at most the setup's `cap` a tick, worst then oldest first, one worker each, and asks a person for what it cannot start: each critical alone, the highs together. Idle with a free place and a waiting finding is "waiting", never quiet. It drafts and asks; it never works an item.
- Parts declare agent kinds under `agent_kinds:` in their `module.md`, so a team's own part adds a kind with no core release. Kinds are read only from the parts installed beside the core.
- `run: pool` and `run: items` in `workspace.yaml` give the card agents and the findings agents one worker pool across every machine, counted from the shared claims, with items first. Left out, each agent keeps to its own cap.
- A findings setup's `rules:` settle findings unattended once the team agreed them in the file. Each rule tests fields a finding row carries and matches only when every tested field is present and holds. It settles through the findings slot with its id, the approver the agreement's record names and an expiry of its `days:` (1 to 90), and writes a `settle` line on the agent's ledger. A rule only in the local copy runs dry and is counted. The findings agent runs the rules before its cap and its worker places: a finding an agreed rule settles takes no place and is not asked about, and a dry match or a settle the slot refuses goes on to a worker, or to the ask with its reason. A tick that settled findings and started no worker says `settled`, and shares its ledger. `findings_rules.py <workspace> <setup> <rows>` prints the same decisions offline with no slot call. Upgrade: copy the commented example at the end of `core/findings/security.yaml` and the reworded paragraph of "The findings agent" in `modes/agents.md`.
- Findings agent: each finding's worker is a read worker (`reader.py`). It writes only its own folder, through its shell, held there by the gate and by a sandbox that fails closed (`failIfUnavailable`). It starts with no file write tool, outward tool, slot write verb or connector, and holds no credential. The launch program gets its start line in `TRAMPO_START`.
- Findings agent: the worker proves the finding the setup's `proof:` way, from a core brief per shape (`core/findings/proofs/`) and the team's own `findings/<name>.md`. The security setup ships `findings/security.md`, which setup copies beside it.
- Findings agent: the tick reads each worker's `verdict.json` in a fixed shape (id, verdict, change, size, impact, evidence) and records the verdict, size and evidence hash (`findings_agent.proofs`), never the evidence text. A report out of shape, or evidence that does not hash to its name, is told as "This is not a pass". An escalate, and under `no-major-upgrade` each major candidate, one ask per source and package, go to a person. A `not-affected` writes nothing to where the finding came from. A worker's end and usage go on the agent's day ledger.
- The findings agent keeps a snapshot of each read: ids, ranks, sources, statuses and the raw answer's hash, never a subject or any other field. The day's first is shared in `sessions/agents/snapshots/`, for a later fix's proof to cite.
- Every open finding the findings agent acts on gets one disposition each tick: a rule, an ask (for one day from when a person was told), a hold of at most three days, or its worker's proof or candidate while the finding is listed. While any lacks one, the tick says "This is not a pass" with the ids, and a person is told once per finding. A person puts a finding off with an agreed rule that expires.
- The findings slot's `sources` rows may carry `stale`. A stale source the setup acts on is one known-issues entry and one ask, and its findings take no worker and count as undisposed.
- What a proven finding becomes is the findings setup's `output:`. `item`: one draft per source in `sessions/agents/drafts/`, in the form `tracker create` reads, with a row in the ready queue (worst rank first, then more findings, then the oldest) and one ask; a person creates the item and the agent reads its id back. A critical or high draft proposes the item agent as its assignee. With no tracker filled, a draft is one known-issues entry. `ask`: one notice per finding with its proof. `report`: one line per finding in the file the setup's new `report:` key names, under `reports/`.
- The findings agent never creates an item or writes to one. An item it did not draft that names a finding is left alone, and that finding gets no draft. An approver's no to a draft's ask declines its findings for good; a reply from anyone else, or a question back, changes nothing. When the tracker does not answer, no draft is made or changed, the tick is `not-a-pass`, and a person is told once until it answers again.
- A draft, an ask and a report carry a finding's id, rank, source and link and its worker's checked change, impact and evidence name. Text from the findings source never reaches them.
- A packages slot, the seventh core slot: `versions <package>` lists a package's published versions, newest first, each a `version` and an optional `published` date, as plain values. One row that is not refuses the whole answer. It has a mock adapter, a contract check and a health check that names it when a setup's method reads versions and the slot is not filled in.

### Changed
- A workspace uses only the slots its core and its modes' parts declare, plus its own. Setup seeds stubs for those, and the contract check and the health check call only those, so a team with no code host passes both. A team with every mode sees no change. Upgrade: make sure `modes:` in `workspace.yaml` lists every mode in use, since an unlisted mode's slots are no longer checked; stubs for slots no mode uses stay and are ignored.
- Strong actions are named by their effect, in one core list: send outside the team, publish, change live data, delete data, release, create a tracker item. A grant on any of them needs an exact target and a named holder. Today's words (production, prod, merge, release, publish, create) still make a gate strong. Upgrade: a gate named with words such as send, email, share, post, live, delete, remove or ship is strong now, so a grant on it with no `Target:` or with `Holder: any` fails the health check until an approver adds them. Copy the strong-action lines from the `approval-gates.md` and `grants.md` seeds (control files: an approver's yes names each) and the card triage line from the agents mode seed.
- "A production release is a person's act" reads for any team: releasing or publishing outside the team is a person's act, and the person is told what would reach whom.
- One severity scale of four ranks: critical, high, medium, low. A team maps its own labels once under `severity:` in `workspace.yaml`. The review mode's BLOCKER, MAJOR, MINOR and NIT ship as its mapping and win over the team's for those labels. At equal rank, security, then quality, then velocity decides, so under the review post cap a security finding takes its place first.
- The verification method names a proof for every kind of work: a test written first, a reproduction, a measured query, a cited source, or a second reader's sign-off against a checklist. A record names its shape as `Proof: <shape>`, and core rule 9 reads "write the check before the work". The card mode keeps test first. Copy the new entry into `memory/shared/verification-method.md` in place of "Code is written test first".
- The QA skip is worded `Verdict: SKIPPED: no way to check it now, <reason>`, for any kind of work. Records that say "no local path" still read as a skip. Copy the two changed lines into `modes/card.md`.
- Ledger: a posted review `finding` carries `--rank`, and `event.py stats` counts posted findings by rank.
- Workers write no outward state. A worker leaves `Commit:`, `proof.md` and `ask.md` in its record, and the controller (`run.py publish <item>`) or the agent tick (`agent.py handover <agent> <item>`) shares the commit, deploys it to the test environment under that environment's one lock, posts the proof, sends the asks and moves the item to ready for release. Nothing in it assumes code: a team whose work is a document gives a `publish` program and no `deploy`. Upgrade: set `run: publish`, `deploy`, `test_env` and `outward_tools` in `workspace.yaml`; keep the deploy credential in a folder under `run: credential_dirs`; have the controller run `run.py publish <item>` each tick; restart running workers, whose start lacks the deny list; and copy the new lines from the run brief template, the run, agents and card mode seeds.
- The contract check notes, rather than fails, a missing slot that no part in use needs. Upgrade: nothing to copy; add `slots/findings` when the team has findings.
- A worker names its work area (a repository or any folder, with the paths it changes) in `sessions/<item>/area.md` before its first edit, and a second worker is kept out of an area whose paths overlap. Upgrade: copy the area.md sentence into your `modes/card.md`, `modes/run.md`, `modes/agents.md` and the run brief template.
- The test-environment lock is held in two halves: a file per environment on the machine, taken first, and a claim in the workspace's shared state. Agents on two machines are kept apart by the claim, and two workspaces on one machine that deploy to one environment take turns by the file. An item holds the lock only while it holds both halves, and a waiting item holds neither. `take`, `holding` and `release` keep their meaning.
- The monitor frees its own workspace's machine lock when the item is done, or when no claim backs it after 15 minutes. It tells a person once about another workspace's lock on its test environment held longer than `claim_hours`, and never takes it over.
- Faster hooks and ledger reads: a session's events are read from its own ledger file instead of every session's, the close-out check reads the events once, Pi runs the start and stop steps in one process each, and the main checkout is found without a git call.
- Setup removes `setup-answers.yaml` before the founding commit, so a local folder path from the interview never lands in git, and its refusal says whether the person has not answered yet or answered without an explicit yes.
- The health check no longer reads a package version such as `name@1.2.3` as an email address.
- An agent keeps one ledger a day, and a quiet tick opens none.
- The findings agent's launch program starts its worker from `TRAMPO_START`. Upgrade: make the definition's launch program start its worker with `eval "$TRAMPO_START"`, as the program in "The findings agent" of `docs/agents.md` does, and the read worker sentences of "The findings agent" in `modes/agents.md`.
- Upgrade for the findings agent's dispositions: copy the new paragraphs of "The findings agent" in `modes/agents.md`, and the `stale` comment in `findings/security.yaml`.
- Agents read ask replies from the ask records after a poll, so a reply another agent's poll fetched first still ends the wait.
- Upgrade for the findings agent's outputs: copy the paragraph of "The findings agent" in `modes/agents.md` that starts "What a proven finding becomes", and add `report: reports/<file>` to a findings setup with `output: report`.
- A line cut to fit (a note, a notice, a line held from a file) is cut at a word, never inside one. A refused worker start keeps up to 300 characters of its reason, the notice limit, up from 200.
- A findings worker's brief carries the published versions of its finding's package, at most the newest 200, read by the tick through the packages slot outside the worker's sandbox, which still reaches no host. With no package, no slot or no versions the worker still starts and its brief says no versions were read; a slot that does not answer makes the tick say "This is not a pass", told once until it answers again. Step 1 of the security method reads the versions from the brief and gives `escalate` without them. Upgrade: fill `slots/packages` with an adapter for your package index, and copy step 1 of `core/findings/security.md` into `findings/security.md` if you keep your own.

### Security
- A grant on a gate such as "send to a client" with no target, or with any holder, is refused. Before, only some words made a gate strong.
- A review label mapped to no rank ranks critical and is told to a person once, never dropped or ranked low. The review checker keeps such a finding where it used to drop it, and the agent posts it as critical, never the worker's own text.
- A session's direct run of a program under `slots/` is refused, however it is typed (behind a wrapper, after a `cd`, inside a `-c` string): every slot call goes through `slot.py`, which checks the gates against the arguments after the shell expanded them, so a quoted or reordered verb cannot pass a gate. Upgrade: call slots as `slot.py <workspace> <slot> <verb>`.
- A team slot's gates come from the contract the team agreed as well as the local file. A slot whose contract is missing here, unreadable or refused gates every call of it, and no standing grant opens that gate.
- A worker's start denies every slot verb that writes outward, `git push`, the team's publish and deploy programs and the tools under `run: outward_tools`, and a worker holds no deploy credential.
- A test-environment lock belongs to one workspace's item, and an item counts as deployed only while it holds the lock with its own commit. A lock given up at an ask, a park or a takeover means a fresh deploy before the proof is posted, so a proof never describes another item's build.
- What the findings slot answers is outside data, checked in one place for the runner, the contract check and agents: at most 500 rows and 256 KiB, plain one-line values, known statuses. An answer that fails any check is refused whole. A label the team has not mapped ranks critical and the contract check names it.
- A settle needs a rule, an approver and an expiry after today and at most 90 days out. The slot runner refuses it before the team's program starts, and the contract check confirms the adapter refuses it too, since agent code may call the adapter directly.
- What the team agreed is read from `refs/remotes/origin/<branch>` with git's replace objects off. Before, a local branch or tag named `origin/<branch>`, or a `git replace`, made with ordinary git commands the gate allowed and without changing a tracked file, could change the approvers, gates and grants the hooks read, and turn the gate off. The push check no longer honours a replace object either. Found by a review of 0.6.2; it was in every release since 0.3.1.
- A command that moves the team copy or changes where it comes from waits for an approver's yes naming `team copy`: a ref named `origin/...` or under `refs/remotes/`, `refs/replace/` or `refs/tags/origin/`; `git replace`; remote changes; config on `remote.*`, `branch.*.remote`, `branch.*.merge`, `url.*` or an include, also when set for one command; a fetch into a named ref; and writes into git's refs, packed refs or config. Not asked on storage: files.
- A file tool's path is read as the runtime reads it (a leading at sign, `~`, `file://`, unusual spaces, a relative path) before any check, and a path that reads as no one file is refused. Before, under Pi, those spellings reached a control file or the live transcript past every guard.
- The transcript the hook was given, the folders Pi keeps sessions in and `$PI_SESSION_FILE` are never written by a session, with or without a workspace.
- Under Pi, only an input the extension recorded as typed counts as a yes; prompt templates and messages sent by extensions do not. Pi's prompt, MCP, system prompt and settings files, project and user level, are control paths.
- Setup reads its yes only from the transcript the session start pinned. Before, also under Claude Code in 0.6.2, a session could write a transcript for a sitting id it chose before any workspace existed, and setup accepted the yes in it.
- Every Pi tool call reaches the gate, PowerShell included; a stop with two blocking checks says both; a skill named like a Trampo skill but loaded from outside the package is refused.
- The security pass decides only from what the tick reads: the code host's diff, its base and the findings at base and head. The worker reads the change's own text, which can lead it to leave a file or a secret out of the diff it hands over, so its diff only checks its own findings. A code host that gives no diff makes every change's security pass "This is not a pass", with the reason.
- A secret written into a change is posted under its variable's name, and its value is left out of everything the review posts and keeps.
- An agent kind is never read from the workspace, which workers can write: a kind declared twice, one that shadows a core kind, or one whose module is not a file in its part is refused, and the health check names it.
- A setup's `protect:` names what no rule settles, and a field the finding lacks counts as holding. A settle needs both the agreed setup and the local copy to allow it, so a local edit can only restrict, and a settled finding is never settled again by a rule. An unknown setup or rule key, a repeated rule id or `days:` out of range refuses the whole setup. Only the rule book writes a `settle` ledger line. The `no-source-writes` guard now reads: its only write to where the findings come from is an agreed rule's settle through the slot.
- A read worker's shell check refuses a write target that climbs with `..`, and finds every git call in a command, in a group, a subshell or a substitution, so only git's read verbs run. A command that only mentions git is refused too.
- A findings report is written only to a file under `reports/`, and the tick opens no part of its path through a link. A `report:` anywhere else, such as `CLAUDE.md` or `.claude/commands/`, is refused when the setup is read, since a session may read those as instructions.
- A read worker loads none of the person's own settings (`--setting-sources project`), so none of their hooks, which would run outside the sandbox, none of the plugins those settings turn on and not their own instruction file. Its settings turn auto-memory off. The core plugin and the worker's own settings still load. It starts in `dontAsk` mode, not `bypassPermissions`, whose one-time acceptance only the person's own settings hold: its settings allow only its sandboxed shell and the read and search tools (`Bash`, `Read`, `Grep`, `Glob`), and every other tool is refused, never asked about. The hooks know it as a worker by its environment as well as by bypass mode, so the worker guard applies to it and it neither syncs at its start nor is held by the stop gate. A refused start tells the person the one-time step that fixes it, never the runtime's advice to load their own settings. docs/agents.md says how a team counts, in a worker's transcript, that none of its own instructions reached it.
- A read worker's rails name `git rev-parse origin/HEAD` as the way to read a repository's default branch head, and name only git verbs the gate allows. A test checks every git command the rails and the core briefs name against the gate.

### Known limits
- Two workspaces on two different machines that share one test environment do not lock each other out: the machine half covers one machine, and the shared half one workspace.
- On `storage: files` in a folder a sync client copies, two machines can both hold a claim until the client settles. Teams on more than one machine use `storage: git` with an origin.
- The deny list is a rail the runtime keeps; the credential the worker never holds is the backstop.
- A session's own `slot.py <ws> findings settle` is not checked against the rule book. A team that wants it gated adds a `gated_commands` line for `findings settle`.
- A setup whose last change has no `Approved-by:` line (a commit adopted after the fact, or a merge) has no approver on record, so its rules run dry.
- The team-copy rails read commands as typed. A script file, a git alias, `xargs git ...`, or `cd .git` followed by a write to `config` still get past them. They are rails on one machine; the backstop for the team copy is origin's own protection, a protected branch that takes changes only through review, which setup now tells a team to turn on.
- Under Pi, a session folder set flat (with no per-project subfolder) is guarded, but the push check cannot find a transcript there and refuses: keep Pi's default session layout. Input sent over Pi's rpc mode is not recorded and never counts as a yes.
- Pi's package install folders are not guarded. A hook run by hand with a forged payload before a sitting's first real hook could pin a transcript; after that the first pin stands.
- Three Pi details are read from Pi's code, not yet seen in a live Pi session: the `powershell` tool name, that a typed message is stored with the text of its input event, and where a skill command reports its file.
- The secret check in the review's security pass catches a literal of letters and digits assigned to a name that says it is a secret. A team that needs more adds its own scanner as a findings source.
- The review agent's workers are not counted in the shared worker pool.
- A read worker runs only under Claude Code, where the sandbox exists. Where the sandbox cannot start, no worker starts, and its finding keeps its place in the pool while it is listed. The same holds for a worker that ends with no report, and a refused report is not retried while its finding is listed.
- The gate cannot tell from a command whether a worker read the default branch head or another branch. The brief asks for the head commit in the evidence, and no code checks it yet.
- A worker's proof is not made again when the default branch head moves: it holds until the finding leaves the list.
- A finding proven while the item made from its source's draft is open gets a new draft. It is not added to that item, since the agent writes to no item.
- A draft of only medium findings names no assignee, also once no critical or high draft waits: a person assigns it.
- Under `output: ask` the finding goes out as a notice, and a reply to it is not read back, so it cannot decline the finding.
- A report file inside `reports/` whose name a runtime reads as instructions, such as `reports/CLAUDE.md`, is still accepted. Name the report file something else, such as `reports/findings.md`.

## [0.6.2] - 2026-12-01

### Added

- An optional code-host step, `code-host deploys <item>` (owner decision 2026-11-30). A team's program answers it from its own flow with a row per production deploy of the item's change (`deploy`, `at`, `build`, `last_good`). When it does, the release monitor opens each window at the latest deploy and a FAIL names the last good build first. An item not live yet opens no window: it is asked about for `undeployed_days` after done (14 by default, set in the release definition like `window_hours`), then left unwatched and a person is told once, with "This is not a pass". A team that leaves the step out (exit 3) keeps the window at the tick that first sees the item done, and the contract check passes with a note. The mock answers it after `code-host sim-rule deploys on`, and `code-host sim-deploy <build> <item>...` records a deploy.

### Changed

- `agent.py new <name> release` writes `undeployed_days: 14`. Existing release definitions get the default; a team whose release train runs fortnightly or monthly adds a longer value. Copy the new "The release monitor" lines from the agents mode seed into your `modes/agents.md`, and the `deploys` lines from the `slots/code-host` seed into your own program when you fill the step.
- Card build rules (restore the practice they were built from), each said once in the card mode seed at the step it applies to: a build brief quotes how the repository already handles what it changes and the team's standards, and never prescribes what they forbid; money tests use the card's own figures, and a rounding mutation must fail one of them; a plan check runs before the person sees the plan; a helper's test result is recorded only after the main thread has run it again; an outside field no logged payload has shown gets an explicit fallback; a review finding is checked for a shared cause and fixed where the callers route through; a spike is a build run; the goal file wins over a stale stored goal; optional packaging never delays a handover; no note, plan or runbook goes into a product repository. At close-out, each class of discrepancy the premise check found becomes one rule in the team's house style, which the criteria skill keeps in every draft. Copy the new lines from the card mode seed into your `modes/card.md`, and the new Acceptance criteria line into your own house style if you have one.

### Security

- The deploy answer is checked as outside data: at most 20 rows and 16384 characters, names of 1 to 80 plain characters, and a past time with its offset. An answer that fails these checks, a failed call or a timeout opens the window at that tick and tells a person once.

### Known limits

- One window per item, at the latest deploy reported when it goes live: a later redeploy does not reopen it. The contract check cannot create a deploy, so it checks the rows only for an item the program reports.
- No note, plan or runbook in a product repository is a written rule only: no Trampo code reads a product repository's diff, and telling a note from documentation the change needs is a judgment.

## [0.6.1] - 2026-11-30

### Added

- Seeds (restore the practice they were built from): a review standard for comments (none by default, why never what, no change narration, no condition restated in prose, a comment an edit falsifies is fixed or deleted in that edit); answer legibility in `AGENTS.md` (a Needs-you item answerable alone and never contradicting the body, a reference carrying its claim, facts stated positively, look-alike names in a table, the debugging journey cut, confidence matching the evidence, full absolute paths, times in the team's time zone); a clear request is done now and a named workflow stage is not a stop; a tracker item is scheduled or deleted once its content is captured, and one describing a live exposure is never deleted; a `timezone:` key in `workspace.yaml`. Copy them into your `AGENTS.md`, `workspace.yaml` and `memory/review/standards.md`, the standard under your next free id.
- The needs-you hook logs, and never blocks, a long answer with no Needs-you block that ends on a question.
- Each worker gets only the network hosts its readiness record lists, in a new `## Hosts` section (`- <item>: host, host` or `none`), capped by `run: allowed_domains`. Dispatch and the health check refuse a wildcard host and any host on or under `run: forbidden_domains`, and workers can neither read nor write the folders in `run: credential_dirs`. (restores the practice it was built from)
- Test-only worker credentials, proven: `run: credential_env` holds the variables a worker and an agent's launch program get, and every probe in `run: probe_must_pass` must exit 0 and every one in `run: probe_must_fail` must not, before any dispatch or agent start. A probe that does not hold starts nothing, the card agent claims nothing, and a person is told once until the probes hold again. The health check fails a malformed line and a credential environment with no probes. (restores the practice it was built from)
- Refusal rails: the worker brief and the agent worker prompt say a refusal stops the item, reported with the exact command and never routed around by another tool, script, peer or plugin tool, and that a worker never reads production. A worker guard in the gate hook flags a recursive delete on a variable path, a kill by pattern, a write to another item's record and a call that changes the credential environment or names a credential folder. It logs by default (`hooks: worker-guard: log`) and blocks when the team sets `block`. (restores the practice it was built from)
- An evidence slot, the fifth slot (owner decision 2026-11-28): `slot.py . evidence put <file> <subject>` keeps a production-derived file and prints its key, version and sha256, and the record keeps only that row, in a new Evidence store table in the card record and the incident analysis. A second put adds a version and never replaces one, `get` never writes over a file, and until a team fills the slot its stub refuses. `slot.py` holds the one list of slots that setup, the health check and the contract check read.
- Seeded rules (restore the practice it was built from): one Production reads rule in `AGENTS.md` (only through the redacting monitoring slot, in a person's session or its read-only helper, never in a sandboxed or unattended worker; counts and single values from a source with no filter; going around redaction needs a person's yes), pointed to from every mode and skill that reads; the person's latest scope instruction binds, and a credential the work was not given or a change wider than asked waits for a person (a new approval-gates seed entry); test-environment writes name their item, record their undo and announce and restore what others see; card triage also drops credentials, secrets, infrastructure, cloud and schema changes and production writes; card mode traces the normal sign-in path before it builds fixtures for a sign-in-gated flow.
- Readiness for one card and for a draft, not only an epic run (owner decision 2026-11-28). Card intake runs the `readiness` skill on that card alone: capability checks, a walk of its steps to done, and its questions in one numbered list with a default on each. The verdict goes in a new `## Readiness` block in the card's record. Card triage puts the same into each draft's Readiness block, so approving the draft answers it. A full `sessions/<card>/readiness.md` is needed only for a production data step, a new repository, role or secret, or an outside approval. A gap found mid-run sweeps every item's remaining steps before one ask. Copy the new lines into `modes/card.md` ("1. Intake gate"), `modes/agents.md` ("Card triage") and `modes/run.md` ("Readiness").
- Capability checks read and never write: identity and scopes, never a trial write; a secret's existence, never its value; a database user proven read-only; permissions simulated as the runtime principal. A boundary move, anything irreversible, money, production data and an outside party's cost are always a question, never a default.
- New workspaces start with three team rules in `constitution.md` (owner decision 2026-11-28): Writing (no dashes or machine-written tells), Delegation (hand work to a helper before the context grows: three or more file reads, a search sweep or a long run) and Brevity (short answers, pointing to the core answer shape). An example personal file, `people/example.md`, is pointed to from the people README. Existing workspaces keep their `constitution.md` and can add the rules on an approver's yes naming it.

### Changed

- The session skill sends several items driven together to the run mode and review work to the review mode, reports on open whether it opened or resumed, its session id, its record's full path and the restated state, and when another session's files block a share tells the person the owning session and each file's age (an unattended agent notifies instead).
- The tracker contract: an adapter refuses ids outside the team's project, reads included; search covers closed items; a claim also sets the current iteration, clears the blocked flag and prints the item read back; no credential goes in a program's arguments. `slot_contract.py` checks all of it, with `--foreign <id>` (required with `--write`) and a watch on the arguments of the programs an adapter starts. Upgrading: update the tracker adapter, then run `slot_contract.py . --write --foreign <id>` against a test project.
- Every tracker write an agent makes goes through one helper that first re-reads that the agent still holds the item in an agent state, and a worker's slot calls under an agent's identity do the same. An agent clone's git user name must equal the agent's assignee or its definition's file name, or its writes are refused.
- A notice is one line of at most 300 characters naming its sender, with no body, reply or payload, and the ask contract check refuses a reply or notice row that carries a body.
- One `sessions/<unit>/` folder belongs to one launcher at a time: a unit another agent holds (working, waiting or launched) or a run has dispatched and not finished is refused, in the one shared check.
- The review agent's `launch` program prints the worktree's absolute path as its last line, and the tick reads findings and diff only from that worktree or `sessions/<review>/`. The worker command is `reviewed <agent> <review> --findings <file> --diff <file>`. Upgrading: change the launch program, or every change is "not reviewed".
- Dispatch needs each item's line under `## Hosts` in the run's readiness record, so a run under way stops at its next dispatch until it has one. Nested lists in `workspace.yaml` (`run: allowed_domains` and the new keys) are now read; until now they read as empty.
- The readiness skill and its template move from `mode-run` to the core, so the card, agents and run modes all reach it. `run.py dispatch` reads only the run's full readiness record; the Readiness block is read by the card session and the draft's approver, not by code. The refusal without `Verdict: READY` is unchanged.
- A run can no longer be named after one of its items. Each worker may write its own item's folder, so `run.py plan`, `write` and `dispatch` refuse that name, and also an item whose folder holds another run's records. Upgrading: rename such a run and move its records, for example to `sessions/<item>-run/`.
- Item ids that collide with records the tick keeps are refused wherever an item enters a pool or gets a worker: `agents`, `release-monitor`, any agent's name or a run's folder, in any case. The card agent leaves such an item open and tells a person once.
- Setup appends a team's own rules after the seeded ones.
- `reviewed`, `not-reviewed` and `wait` only leave a word for the next tick, which applies it after its pause and damage checks. A word lives in `sessions/<item>/agent-words/<agent>/`, inside that item's own folder, so it can only come from that item's worker. Keep the findings file, worktree and diff until the tick posts. A review worker is sandboxed under the ref passed to `launch`.
- Everything an agent keeps, the runbook refusal notices and the timer lock live in `.trampo/agents/`, out of every worker's sandbox. The first tick, `pause` or `resume` after upgrading moves the files 0.6.0 kept in `.trampo/state` there, once; a link or a hard link is left behind unread, and a review carried over loses the worktree it was launched in, so it ends not reviewed. Until that move nothing is read from `.trampo/state`. Upgrading: add `.trampo/agents/` and `sessions/*/agent-words/` to `.gitignore` (the seed has both), and copy evidence rules 6 and 7 from the review mode seed and the `.last` path line from the agents mode seed into your mode files.

### Fixed

Found by security reviews of 0.6.0 and of this release's own changes before it shipped.

- Under an agent's name, a notice or question whose text could not be read for the one-line check went through unchecked. It is refused now.
- A run named after its item in another case, or after a unit another launcher's worker writes, an agent or a tick folder, kept its readiness verdict and phase log where that worker could write them. Such run names are refused.
- A question under an agent's name could carry any number of option lines. It carries at most five.
- The new worker guard broke on a person's own session in bypass mode, and a broken hook lets the call through, so every gate check was skipped there. The guard now checks only a worker's own item, and a failure in it is logged and never skips a gate check.
- The tick read the findings and diff files wherever a worker's word pointed, outside the sandbox, so a worker could have a file's text checked or posted. It reads only from the change's own worktree or folder now, link-safe and capped at 8 MB.
- The evidence rules told a worker whether a path outside the worktree existed, and read worktree files with no size cap. Every path they touch goes through one capped, link-safe reader, and anything outside reads as missing.
- Two agents, or an agent and a run, holding the same unit could each leave words for the other. A unit has one launcher now.
- A change's author could decide the review agent's findings on their own change. Only someone other than the author decides now, and a change whose author is unknown counts no decision.
- A security finding could be dropped as a repeat or as refuted. It never is now; it still has to pass the evidence rules.
- A paused or damaged review agent still posted its worker's report. It posts nothing now, and the report waits for the next tick that is neither.
- A worker could change the agent's own records (reviews, pool, intake, notices told) and silence runbook refusal notices. They are out of its reach.
- A worker could leave a word for another item. Words are read only from that item's own folder.
- An item named after an agent, a run or a tick folder got write access to that folder. Such ids are refused.
- The tick reads worker words without following links, removes a word only once it is applied and saved, so it loses none if it stops halfway, and a findings file that cannot be read or makes no sense is "not reviewed" for that change alone.

### Known limits

- The ownership re-read in a worker's own tracker calls, and the one-line check on the notices and questions it sends under an agent's name, guard against mistakes, not a hostile worker, which declares the identity it is read by. The check reads the file a worker names, and the ask program reads it again. The boundary is the tick's own writes and the credentials a worker holds; workers lose tracker writes altogether in 0.7.
- Upgrading from 0.6.0 carries over, once, the agent state 0.6.0 kept where a worker can write. A forged record can delay or quiet the agent's own work and nothing more: a held item counts only while the tracker shows it assigned to the agent and in progress.
- The release monitor still opens its window at the tick that first sees an item done, not at the production deploy: the code-host contract has no deploy rows yet, nor a link from an item to its change.
- An agent's launch program builds its own worker's sandbox, so the per-item hosts reach run workers only. Credential probes run outside the sandbox.
- A worker can write a false run ledger in its own folder. That can block other units from starting there, never take one.
- The contract check samples the process table to catch a credential in an adapter's program arguments, so a very short-lived program can be missed.
- A finding resolved on the code host without an `accept` or `reject` reply counts as accepted, whoever resolved it. It changes the counts only, never what is raised.
- The review worker labels its own findings, and a finding labelled security skips the suppressions, the cap and the refuted and repeat checks, so a mislabelled one can be posted again on code a person already refuted. It still passes every evidence check. The other direction would let a refutation hide a real security finding.
- The two limits listed for 0.6.0 still stand.
- Readiness does not yet let an unattended worker skip the intake wait. That skip needs a verdict a worker cannot write, such as one backed by the recorded approval.

## [0.6.0] - 2026-11-28

### Added

- An unattended review agent in `mode-agents` (new). `agent.py review <name>` lists the open change requests through the code-host slot and starts one review worker per change, never on its own, under a cap; the worker follows the new `review-agent` skill and the `mode-review` rules. It comments and never approves, merges, pushes or resolves. A change it could not review (the worker did not start, did not report within `review_minutes`, or said why) gets "Not reviewed ... This is not a pass" on the change and is tried again a day later; a code host that does not answer is told to a person once a day. Silence never approves. A push that moves a change's head commit gets a fresh review. Set it up from `docs/agents.md` section 6.
- People decide the agent's findings by replying `accept <id>` or `reject <id>: <why>` on the change. Each finding posted and each decision is a `finding` event with a `--verdict` (`posted`, `accepted`, `rejected`, `not-reviewed`) in the ledger, and `event.py stats` and `report` print the counts and how many of the decided findings people accepted.
- A rejection or correction becomes a candidate in `memory/review/lessons.md` (new seed, with its row in `memory/review/review.md`). The agent never accepts one: a person does, by rewriting it as a standard. Copy the two review seeds into the workspace when you upgrade.
- A planning part, `trampo-planning` (new). `write-epic`, `write-task-description` and `write-acceptance-criteria` draft an epic and its items, a task or bug description, and acceptance criteria, and each sizes its draft with `estimate-story-points`, which only proposes. They show drafts and never create or change anything in a tracker. The team's house style (item types, point scale, planning window, markup) is read from the file its CLAUDE.md or AGENTS.md names, else from the default `house-style.md` in the part. It needs nothing: no core, no slot, no mode.
- A practices part, `trampo-practices` (new). `reproduce-first` reproduces a bug before it is fixed, `code-principles` weighs design principles in a set order, `watch-change` watches a change after it lands (its state under `~/.claude/state/watch-change/`, `WATCH_CHANGE_HOME` moves it; only flags Linux and macOS share), and `grill-me` questions a plan until every decision in it is agreed (written after the grilling skill by Matt Pocock, MIT licence, credited in `NOTICE`). It needs nothing: no core, no slot, no mode.
- The modes call these skills as required steps, and a part ships only skills a mode calls, directly or through another skill it ships (owner decision 2026-11-28). Card mode: `write-acceptance-criteria` or `write-task-description` drafts the corrected text when the premise check finds a discrepancy, `reproduce-first` is a bug's first slice, and `code-principles` chooses between fixes and backs every build brief's reuse step, and `watch-change` watches a change whose failures only show over time. Triage drafts its items with `write-task-description`. Agents: card triage drafts with `write-task-description` or `write-acceptance-criteria`, and an item the card agent needs is a `write-task-description` draft. Epic run: readiness tests a plan with `grill-me`, then drafts a run's missing items with `write-epic`, `write-acceptance-criteria` and `write-task-description`. The card mode now depends on `trampo-planning` and `trampo-practices`, the run mode on both, and the triage and agents modes on `trampo-planning`: install them with `claude plugin install trampo-planning@trampo` and `claude plugin install trampo-practices@trampo`. Setup reads each chosen mode's declared dependencies: lite, or a full setup that chooses a mode, is refused while a part it declares is missing, and the refusal names the install command. A workspace's mode files are not rewritten on upgrade: existing teams copy the new lines from the seeds into their own `modes/card.md`, `modes/triage.md`, `modes/agents.md` and `modes/run.md`.

### Changed

- Code-host adapters need to return `head`, the change's head commit, on `list` and `status` rows (the contract check now requires it; the mock adapter has it, with `sim-push` to move it). The review agent keys "already reviewed" on the review and its head. An adapter with no `head` is said once on the change and told to a person, and pushes after the first review go unreviewed until it is fixed.
- The review agent's worker writes one findings file and posts nothing: `agent.py reviewed <name> <review> --findings --worktree --diff` runs the evidence rules in code and posts a summary (never an approval) and what passed, so a worker cannot post past the checker. Matching the reference review: a repeat of an open finding (same path and category, within 3 lines) is dropped; a finding a person rejected is not raised again on unchanged code; a finding still undecided when the change closes is counted `ignored` (a new `--verdict`); a rejected BLOCKER, a change waiting past `intake_hours` for a review, and more than `max_comments` of the agent's comments on one change (it pauses itself) are told to a person; a candidate lesson names no account. New review seeds `memory/review/standards.md` and `memory/review/suppressions.md`; `review_check.py --suppressions` applies the table, never to a security finding. Copy the review seeds when you upgrade.
- The agent foundation: every agent goes through shared code in `agent.py` (`begin`, `start`, `tell`, `ledger`, `candidate`), `agent.py run <name>` runs any agent by its definition's kind (point timers at it), and `agent.py new <name> <kind>` writes a definition with its kind's fields. The contract is in `docs/agents.md`, "The agent contract"; the review agent's code moved to `review_agent.py` as its first kind built on it. The release monitor now honours a pause.
- Security, then quality, then velocity: `review_check.py` posts a security finding over the post cap, and the review mode never downgrades or leaves out a security finding to save time; one the evidence rules drop goes into the summary as unchecked.
- Launch and stop programs get `--` before the item's id (start them with `[ "$1" = -- ] && shift`), and an id that could read as an option or a path (a leading `-`, a `/`, a space) is never passed to either: the card agent leaves that item alone and tells a person once.

### Fixed

- The release monitor takes up each done item once: an item that ended as a PASS is no longer watched again on the next tick, so a later failure elsewhere does not FAIL it.
- The release monitor's first tick no longer watches every item in the tracker's history, which made one failing system FAIL all of them: it watches only items done after it started. The tracker's rows carry no done time, so a lookback window is not offered.
- The card close-out's runbook step works for a sandboxed worker without opening `runbooks/` to it: the worker stages system facts in `sessions/<item>/runbooks/<system>.md`, and the card close, the controller's `run.py confirm` once QA passed, or the card agent's tick at ready for release appends them to `runbooks/systems/<system>.md` under a dated heading, once, as a journal write in the ledger. Promotion waits until the card's session has ended, and opens each staged file without following a link, on the descriptor: a link, a hard link, anything but a regular file, a file over 64 KB, a flow, front matter or a new runbook is refused and told to a person once. The worker sandbox never holds the runbooks.
- An approver's question back on a waiting item no longer ends the wait and restarts the worker on a guess: a reply holding a question mark keeps the wait, shows in the tick's output and is told to a person once.
- A card item reassigned away from the agent while its worker runs no longer leaves that worker running unseen: the tick runs the definition's new `stop` program with the item, and with none (or one that fails) tells a person once. It stops only items it launched, read from its record in `.trampo/agents/`, outside every worker's sandbox, never from the pool a worker could write.
- A damaged agent state file no longer reads as empty, which restarted a wait without its answer and repeated notices: the agent stops on it (`damaged`), changes no state, takes no answer off the ask slot, `wait` or `reviewed` refuses when it would read the damaged file, and it tells a person once until the file is repaired or removed.

### Known differences

What the practice this was built from does and 0.6.0 does not do yet, with the release that brings it. Until then a team
that wants the rule keeps it by hand, in its own `CLAUDE.md` or `AGENTS.md`.

- Next, in 0.6.x, security first:
  - Production reads run only through the redacting monitoring slot, in a person's session or its read-only helper, never
    in a sandboxed or unattended worker. A source with no filter gives counts and single values, and no personal data
    goes into a record.
  - One command puts a production-derived file in the team's evidence store and returns its key, version and checksum;
    the record keeps only that row.
  - Workers get no wildcard host, no production host and no cloud credential folder, and each item only the hosts its
    readiness lists. Their credentials are test-only, proven by must-pass and must-fail probes before a run or an agent
    starts.
  - An agent re-reads that it still owns an item before every tracker write.
  - Notifications and asks carry only id, source, state, title, link and a one-line reason.
  - The tracker contract refuses ids outside the team's project on reads too, keeps credentials out of program
    arguments, searches closed items, and a claim also sets the current iteration.
  - A worker brief says a refusal stops the item, with no route around it by another tool; a guard hook, in log mode,
    flags risky commands.
  - Seeded rules: the person's latest scope instruction binds (review only, no edits, pause, stop), and a credential the
    work was not given or a change wider than asked waits for a yes. The working rules the product was built under (no
    dashes or machine tells, a helper past three file reads, short answers in a set shape) become seeded team rules,
    with personal examples under `people/`.
  - A test-environment write names its item and records its undo.
  - Readiness for a single card or a draft, not only an epic run, with capability checks that read and never write, and
    a secret's existence, never its value.
  - Card triage also drops credentials, secrets, infrastructure, cloud and schema changes and production writes.
  - Card mode traces the normal sign-in path before it builds fixtures for a sign-in-gated flow, and its build briefs
    quote the repository's own standards.
  - The release monitor opens each window at the production deploy, and a FAIL names the last good build.
  - The session skill sends run and review work to their own modes.
- Later: the security agent and a before-and-after security proof (0.7); approval colours, a ready-for-release gate in
  code, worker claims and test-environment locks (0.8); unattended delivery of Green work (0.9). `ROADMAP.md` has each.
- Known limits of 0.6.0: a worker can write a false session-end event, so runbook promotion can run before its session
  really ended; the link-safe read keeps that to the worker's own staged text. A reassigned item that is waiting keeps its
  place under the agent's cap until its wait ends.

## [0.5.0] - 2026-11-27

### Changed

- The product is renamed Trampo, and its repository is now `trampo-framework/trampo`. The marketplace, the plugin names and the commands (`/trampo-core:setup` and so on), the environment variables (`TRAMPO_USER`, `TRAMPO_SID`), the per-machine folder (`~/.config/trampo/`) and the workspace folder (`.trampo/`) all carry the new name. Names from before the rename are not read.
- Known issues: a finding outside the work's scope that is urgent (a live exposure, data at risk, or what the team's approval rules call urgent) is told to a person straight away and its entry marked `escalated (<to whom, when>)`; it is still not fixed inside the work. Constitution rule 10, write protocol rule 5, the session skill and the seeds say so. Copy the known-issues seed header and `AGENTS.md` into the workspace when you upgrade. (restores the practice it was built from)
- Documentation: How it works gains "Found on the way"; Measured results and How it was built gain two relative figures for what card work recorded outside its scope.

## [0.4.9] - 2026-11-25

### Changed

- Setup suggests a workspace name only from the folder's own name, printed by the new `setup.py WORKSPACE name`, or suggests none. It never takes a name from the signed-in account, an email, a connector or the environment. (new, gap filler, owner decision 2026-11-25)
- Card mode: a person narrowing, widening or correcting a card's scope or direction is a counted interaction, so its close-out needs a lesson. Calling it "a product decision" is not by itself a reason for `no durable lesson`: the lesson is about how the session scoped the work. Copy the card mode's seeds and templates into the workspace when you upgrade. (counting restores the practice it was built from; the product-decision rule is new, gap filler, owner decision 2026-11-25)
- Card mode and the runbooks first load: a question the session settles on the person's behalf (from a README, by inference from another answer, or by choosing a design) is written down with `assumed, not asked` in the By column: in the record's Decisions table, and in `sessions/first-load/questions.md`, which gains Answer and By columns. (new, gap filler, owner decision 2026-11-25)
- Documentation: the lite setup page says it was run end to end on 2026-11-25; the video storyboard is ready to record.

## [0.4.8] - 2026-11-24

### Added

- Setup offers a lite path for one person: the core, the card mode and the runbooks part. It asks three questions (the name, the code repository folders, the approver) and sets the rest; the summary and the typed agreement are as before. (new, gap filler, owner decision 2026-11-24)
- Lite writes the named repository folders into the person's own `areas` file, so edits in their code go ahead while a change outside them still waits. Every other setting equals the full interview's recommended answers for one person: no gated commands are added. (gap filler)
- Lite is refused when the card mode or the runbooks part is not installed, and the message names the install command.

## [0.4.7] - 2026-11-20

### Changed

- A card session closes as done only when the last verdict line in `sessions/<card>/qa-report.md` is `Verdict: PASS`. A missing report, a report with no verdict line, `Verdict: FAIL` and `Verdict: CANNOT-VERIFY` are refused, and the message says what to do. A card whose QA cannot run now is parked. Parks and other kinds of session are not asked. (gap filler)
- Each QA pass ends with one line at the start of a line: `Verdict: PASS`, `Verdict: FAIL` or `Verdict: CANNOT-VERIFY`, with nothing after the word. Tell your QA helper to write it; the card mode, the new `qa-report.md` template and the worker brief say so. Copy the card mode's seeds and templates into the workspace when you upgrade.
- In an epic run, `run.py confirm` also lists an item whose last QA verdict is not PASS.
- When there is no local path to test, QA is recorded as `Verdict: SKIPPED: <reason>`. Such a card may close as done once an approver says yes to closing it that way, naming the card; the close command asks for that yes. FAIL and CANNOT-VERIFY are never closed by a yes. The yes is read from the conversation and recorded by the gate hook, the same trust as every other approval. (new, gap filler, owner decision 2026-11-20)
- What this check is: the close command reads one line of a file the assistant itself can write. It cannot tell whether QA ran, or whether the helper was independent. It catches a forgotten QA step, not a dishonest one.

### Added

- Documentation: a visual README, and pages with diagrams under `docs/wiki/` (how it works, the parts, adopting it, controllers and agents, the security model, several teams, slots and adapters). No change to the product.

## [0.4.6] - 2026-11-19

### Changed

- Approvers name a control folder by its path with the slash, or by the path of the file being changed: "Yes, change slots/" or "Yes, change agents/card.yaml". The words "slots", "agents" and "hooks" alone no longer open anything. This applies to `slots/`, `agents/`, `.claude/hooks/` and `.claude/agents/`. (gap filler)
- The settings file is approved as `.claude/settings.json`; "settings.json" alone no longer counts. (gap filler)
- An approval given before the upgrade for a control-folder change that was not pushed yet is asked for again.
- A card session writes the system facts it learned into the system or flow runbook before it closes, marks what nobody has seen replayed as unverified, and writes a `runbook:` line in its record: the paths changed, or `none learned`.
- Closing a card as done prints a warning when its record has no `runbook:` line, and still closes. The close is refused only when the line names a runbook that does not exist. A workspace without the runbooks part writes `runbook: left in <where>`. (gap filler)

### Fixed

- The card mode pointed at `qa/runbooks/`; the runbooks live in `runbooks/`.
- `scripts/deny-scan.sh` finds ticket-key and 12-digit shapes on macOS as it does on Linux. On macOS it found none, whatever the tree held, so a contributor's local "clean" said nothing about shapes. Run it again before your next pull request.

## [0.4.5] - 2026-11-19

### Added

- A plain yes in the gated action's own words opens the gate without the item's id, while only one gated action is waiting in the sitting. With two or more waiting, the yes names the item.
- An unattended worker can wait for a person: `agent.py wait NAME ITEM KEY`. A waiting item still counts in the agent's cap, and only an approver's reply ends the wait.
- An agent's pool, waits and last beat are shared in `sessions/agents/<name>.json`, so a monitor in another copy of the workspace sees the agents it watches. At most one commit per tick, and one an hour while idle.
- Assigning an item to an agent waits for an approver. The agents mode ships the gate; run setup again, or add it under `gated_commands:`, to turn it on in an existing workspace.
- An approver can record a yes for a control-file commit made outside a session: `prepush.py adopt <workspace> <commit>`, so later pushes from that copy are not refused. (gap filler)
- `--dry-run` on `agent.py monitor` and `agent.py release`: a trial tick that prints what it would tell and posts nothing. (gap filler)
- The health check warns while a backstop is recorded as "nothing yet" or "none". (gap filler)

### Changed

- A file under `.claude/skills/` in the workspace is a control file: writing one waits for an approver's yes naming it as `skills/<name>`. A skill's name is lower-case letters, digits and hyphens, three characters or more. (gap filler)
- One command changes one control file. A command that writes two is refused: run one command for each.
- A session can no longer edit an agent's state files by hand; they change through `agent.py`. (gap filler)

### Fixed

- The review's count of repeated causes joins causes that differ only in letter case or spacing, and sessions about the same dated subject.

### Security

- A gated call through the slot runner is checked as the runner reads it, so an option placed between its words no longer gets it past the gate. Inside a session the runner refuses a gated call that has no recorded yes. (gap filler)
- Control files are guarded whatever letter case their path is typed in.

## [0.4.4] - 2026-11-19

### Changed

- A question someone may come back to now leaves an ad-hoc record; only a question about using the assistant leaves nothing. A sitting with no record is reminded at each prompt. (gap filler)
- The state of a run names a worker only once its session has opened. Before that it says the start command was printed.

### Fixed

- The agent loop releases its lock after every tick. Before, every tick after the first found the lock held.
- A yes for one gated action is no longer refused because the same message holds back another ("Yes, post the notice. Hold the ticket for now").
- A gated command is still checked after the shell moves to a folder outside the workspace.
- A worker started from inside a session keeps its transcript: the printed start command drops the mark it inherited.

### Added

- `docs/agents.md` covers the one-time steps before a worker starts, an example launch program, standing grants, how an agent's copy keeps up, and the first push to an empty shared repository.

## [0.4.3] - 2026-11-19

### Added

- Setup builds a new workspace from its interview with one command, on the person's typed agreement to one summary. Nobody types a git command or edits a file by hand. (gap filler)
- Setup asks for the team's own rules and for the shared repository's address, and sets a missing git user name for the new workspace only.

### Changed

- Git's hooks are installed only inside the workspace repository, never in a machine-wide hooks folder. A machine where an earlier version installed them machine-wide runs the health check, which prints the commands that restore it.
- The machine's other hooks still run for the workspace, through stubs kept inside the repository.

## [0.4.2] - 2026-11-19

### Security

- A background worker start must name, once, the whole settings file that dispatch wrote; an edited file or a second settings flag is refused.
- A repository listed by its address binds a worktree only inside a working area the person declared. A person whose repositories are listed by address adds the folders that hold their copies to their `areas` file.

## [0.4.1] - 2026-11-19

### Security

- A run binds only a worktree of a repository the team listed. List your code repositories under `repositories:` in `workspace.yaml`.
- A command that only mentions the event script is read whole by the gates.
- A background worker start must use the settings file dispatch wrote for that item.

## [0.4.0] - 2026-11-19

### Added

- Epic runs: a controller starts one worker per item on the dependency graph, with run records and a readiness check before a worker starts.
- Unattended agents: a card agent that works the items assigned to it, a monitor that watches the agents, a release monitor that watches finished items, and card triage that drafts items for approval. Creating a tracker item waits for an approver.
- Review mode, with its evidence rules checked in code, and a support-week handover in the triage mode.
- The runbooks part: a first load, replay, and suggestions for new skills. It installs with only the core.
- A file-backed mock for the four slots and a checker any adapter can be run against. (new)
- A standing grant's holder may be an agent's name. The health check fails an agent that is also an approver. (gap filler)

## [0.3.2] - 2026-11-19

Add `retro:` to `workspace.yaml` as in the seed.

### Added

- The periodic review is back beside learning at each close, with a totals line the health check recounts from the ledger.

### Fixed

- A yes is judged by the sentence that carries it. One refusal word elsewhere in the message no longer makes the whole message a no.
- A yes does not need the file's name when one item is waiting.
- The stop check covers the ledger and files a shell command wrote, not only file-tool edits.
- A gate pattern no longer fires on reads, commit messages and closing notes.
- A push may set a variable on its own command line.

## [0.3.1] - 2026-11-18

### Security

- The push check reads the transcript behind a control-file approval, and refuses when it cannot. A person pushing someone else's approved change pushes after the approver's own session has shared its ledger.
- One approval record covers one commit.
- A session cannot write the runtime's transcripts, and the pushing process does not choose where they are read from.

## [0.3.0] - 2026-11-18

A rebuild around one real team's working practice. Upgrading from 0.2.8 is a set of steps done by a person in one sitting: see "Upgrading from 0.2.8" in `docs/decisions.md`.

### Changed

- Approval is the approver's own typed message, read by the gate hook. The approve command the assistant ran is gone.
- On git, a control file changes on an approver's yes naming the file, with an `Approved-by:` line checked at push. On a shared folder the journal with an approved proposal stays. (gap filler)
- Identity is the git user name; a declared name is used only without git.
- Sharing on git goes through `sync.py`, a start step and a stop check.
- The ledger has one id per session, grouped by subject, and a hook counts the prompts.
- Memory is four categories routed by read triggers. Size caps are warnings.
- Modes are ad-hoc session, card session and triage. Outside systems are reached through four slots the team fills: tracker, ask, code-host and monitoring.
- When a hook is unsure it lets the call through; only the push check refuses.

### Added

- Standing grants: a written grant with a scope and a holder opens a gate later. No grant can open approving, granting, or changing gates, approvers, agents, grants, slots or core rules.

### Removed

- Declared live company systems and their guard, the identity binding of 0.2.7, hash-bound approvals, and the task and support modes.
- Asking first outside the workspace is now an option, off by default.

## [0.2.8] - 2026-11-18

The first tagged version. Most of what it held was replaced in 0.3.0; its history is the first part of `docs/decisions.md`.
