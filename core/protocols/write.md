# Write protocol

Where things are written, in what shape, and what is checked.

## Memory

1. **One fact, one entry, one file.** A new durable fact is a `## heading` entry in the one category file where it
   will be looked for (not the one it is about): dated, naming the session or incident that established it, ending
   with a **How to apply:** line. No session narrative. A new file gets its row in its category's index. A fact about a
   code repository goes where the first paragraph under "Memory" in `AGENTS.md` says: here in `memory/`, or in that
   repository's memory file. Without such a paragraph the team goes on as it does now: a missing one is no choice for either
   place. An approver's yes naming AGENTS.md changes it: to `core/templates/memory-in-repository.md`, or back to the one in `core/seeds/AGENTS.md`.
2. **A correction edits the entry** and adds `(corrects earlier claim that X)`. The wrong version never stays above it.
3. **A claim about live state** (on or off, a version, a grant, a schedule) carries `As of <date> (<source>);
   re-check: <command>` on its own line. When the state changes, the old value stays as a dated past line. The health
   check fails a claim without the line, and on git the pre-push hook refuses a new one.
4. **System facts learned during QA go in the system's runbook** (`runbooks/systems/` or `runbooks/flows/`), where
   QA will look for them.
5. **A defect outside the scope goes in `memory/shared/known-issues.md`**: a new entry with an id from `ids.py reserve issue '<title>'`, never one picked by hand, and its
   fingerprint, or a dated sighting on the existing entry. A person decides from its For review list. Never a tracker
   item on the assistant's own call. A live exposure, data at risk, or what the approval rules call urgent is told to
   a person straight away and the entry marked `escalated (<to whom, when>)`; it is still not fixed inside the work.
6. **Size is a prompt, not a limit.** `caps:` in `workspace.yaml` sets word counts for an index and a file; over a
   cap the health check warns and nothing is refused. Split before compressing: when three or more entries share a
   subject the file is not named for, move them out unchanged (a split is verbatim when the sorted lines match).
   Compress prose only with a person's yes, and measure in words, never lines. Obsolete entries move to
   `memory/archive/<file>.md`. `scripts/memory_review.py` reviews a category for contradictions and buried rules.
7. **Promotion at close is per tagged prompt:** each one yields a new entry, a corrected entry, an instruction or
   runbook update, or "no durable lesson" with the reason.
8. **A person's own answer to a readiness question goes in `memory/shared/decisions.md`**, in the form that file's head
   shows, unless they limited it to that work. Not kept are a default they let pass, an answer an agent gave, and an answer
   about money, something irreversible, production data or an outside party's cost, which is asked each time. Here a new
   answer does not edit the old entry: that one stays, marked `Replaced <date>`. A kept decision opens no gate.

## Records

- An ad-hoc or card session: `sessions/<subject>/session.md`, with its evidence, briefs and reports beside it.
- A triage: a row in `incidents/index.md` and in `incidents/decisions.md` every time; a folder
  `incidents/<YYYY-MM-DD>-<slug>/` with `README.md`, `analysis.md` and `actions.md` once anything is investigated. The
  health check fails a folder missing a file or its index row.
- What an open row of a run's `blockers.md` holds: the start of each item it names. A `block` record with `"holds": "merge"` (new) holds only
  their merge: the item is dispatched and built as usual, `run.py state` says what its merge waits for, and `run.py merge` refuses it, under a grant and
  on a typed yes alike, and so each other item of the run behind the same review request. The mark is kept in the status cell as `holds=merge`,
  after the date and the ask. Any other value is refused when it is written, an edit never changes the mark, and a row with `hold` or `holds`
  in that cell before any note, in any other spelling, or one cut before its status, holds the start and the merge. An older version reads a marked row as one that holds the start. An approver's typed yes at the slot's own
  merge call stays their decision and reads no blocker.
- A run: `run-ledger.md`, `phase-log.md` and `blockers.md` in `sessions/<run>/`, written only by `run.py`. `plan`, `write`,
  `publish`, `state` and `merge` (the last two when they record a merge) read, change, save and commit the three under one
  lock per run, `.trampo/state/proof/writing/<run>.lock`, so calls made at once on one machine each keep their change. A
  second call waits up to 10 seconds, then exits 1 and has written nothing to them: run it again. A `publish` or `merge` refused there
  has already acted outside, and prints the command that records it. The lock ends with its process, so a dead call blocks
  nothing; no slot is called and nothing is fetched or shared under it, and `wait`, `follow`, the hooks and `event.py report`
  don't take it. Its limits: two copies of the workspace, on two machines or one, are merged by git; a sync and an edit by hand don't wait for it;
  and where no lock can be made (a file system without locks, a state folder that can't be written) a call goes on without it and says so.
  With a state folder that can't be written, `plan` and a `write` with an item record still exit 1 and write nothing, since the run's name can't be noted there.
  Each of the three files is written in full beside the old one and then takes its place, so a call that is killed leaves it as it was or
  as it should be, and a reader sees a whole file. It keeps its rights, and a link stays a link. All three are ready before the first is
  replaced: a file or folder that can't be written is refused by name, and the refusal says which files, if any, are written. What
  holds an item is written first (a new blocker, a new need), then `phase-log.md`, and last what frees one (a cleared blocker, a need taken
  away, a worker said to be gone) and new rows of the run ledger. A batch that does both writes `blockers.md` or `run-ledger.md` twice. So a call
  that dies between two writes starts no item early: one that was held stays held at least until its move is in the log. After such a call,
  read `run.py state` and write again what is missing: a blocker can be there for an item that is not parked yet, or still be open though the
  batch cleared it, and the next saved change commits it. A hard link to one of the files is broken by the first save, and access lists and
  extended attributes aren't kept. What a dead call leaves is a folder
  `.<file>.<letters>.saving` that git ignores; a save more than an hour later removes it.
  Another git process in the workspace can still make git refuse the commit: the change is then in the files, `write` says
  so and exits 1, the others say nothing, and the run's next saved change commits it too.
- A record is written as things happen. Anything sent or run on a yes is kept word for word under Approved text.

## The ledger

One file per session, `telemetry/events/<sid>.jsonl`, appended and never rewritten, written only by `event.py` and the
hooks. The fields and their lists are in `schemas/event.schema.json`. A session name (`sid`) is 1 to 80 letters,
digits, `_`, `.` or `-`, and does not start with `.`. A line that is not a JSON object, that has no valid `sid`, or whose
`ts` or `event_id` is not text or `ns` not a number, is left out when the ledger is loaded, and the health check fails on
it by file and line until a person removes it.

- `event.py open` starts a ledger or picks up the one left open; `close --park` writes a block and no end;
  `close --outcome` ends it. A `done` end needs `--goal-met`, and a review's names what it read: `--refs <review>,<head>`.
  No other session closes with `--refs`: a helper's review is one `spawn` line, kind `review`, in the ledger of the session
  that started it, with `--worker`, `--outcome done` and the same `--refs`.
- `run.py state` and `run.py confirm` write one `spawn` line, kind `run`, per worker session and item of a run in the run's
  ledger, marked `dispatched`, which `event.py` has no flag for, with the item as its subject and the model and effort
  most of its replies used, read from the worker's transcript once it has ended or its item is confirmed. Others it used are in the note, and what the transcript does not say is `unknown`. A
  run's `start` and `end` carry the controller's own model and effort at that moment. When the line cannot be written,
  the command says why in one line, answers as it would have, and the next `state` tries again.
- The prompt hook writes one `touch` per prompt, `cause: untagged`, with `prompt_origin` (`human`, `loop`, `peer`,
  `notification`). At close the session emits one tagged touch per prompt from a person that changed the work.
  A message typed during a turn is read from the attachment line the runtime stores it in, found by its words, and
  counts as `human` only where that line says a person typed it. The hook looks for 10 seconds. When the line is not
  there by then, as during a long tool call, and the hook was given the running turn's id, the message takes the origin of the
  prompt that began the turn, or is no touch when a tool result came meanwhile. With an id that stands nowhere the origin is unknown.
  A message stored twice counts once: `.trampo/state/counted.<sid>` keeps a mark for each of about the last 500 to 1000
  messages, readable by its owner only, and goes when the session's record ends. The same words sent again in a turn are a message of their own, and
  count with the turn's origin while their line is not there. Where a hook runs again for a message and it can't be told from such a
  repeat, it counts again. Messages with the same words in one turn can still be confused while a line is late: one can be missed, as when
  two are sent within a second or an earlier one is stored a second time, and a person's can take the origin of another sender's.
  The origin is a count and never a yes: a gate reads the person's message itself.
- When the version of Trampo changed under a running session, the prompt hook writes one `version` line in the session's
  ledger, with the version before (`core_before`) and after (`core_version`). It does so at the first prompt after the
  change, so its time is when the session noticed. A session with no open record gets no line.
- `--fp <system>:<failure-class>` and `--prior found|missed|none` type a failure so a repeat is found by its class.
- A block that is an ask to the owner carries `--ask-kind` (`concept`, `access`, `merge`, `framework`, `process`), what the
  question is about, beside `--ask`, what it asks the person for.
  `event.py report` prints sessions, touches by cause, prompts by origin, blocks, each run's asks to the owner by kind (one
  with no kind as `unkinded`, which includes waits that are not asks), what each run needed of its owner, outcomes, review findings and
  repeated classes;
  `event.py waiting` lists every block nobody has cleared.
- `event.py emit --ev block` prints the key of the ask, such as `ask-1a2b3c4d`, which stays while the ask is unchanged. A `clear`
  whose `--note` is that key, or the ask word for word, closes that one, and the line keeps the ask's words. One that matches no
  open ask of that ledger, an empty one too, is refused, writes nothing and prints the open ones. A `clear` with no `--note` closes them all and says how many.
- What a run needed of its owner is of the whole run. A window only picks the runs with a session in it. A stop is each
  row of `blockers.md` that a person owns, open or cleared, however many items it names, and each time an item waited at
  `Owner review`: it is still there, or left more than 1 minute later by the phase log.
  A party that nobody of the team can answer for is written as the owner `outside: <name>`, in lower case with one space,
  as in `outside: the parcel service`. Such a row is a stop only when it carries an `ask`, since a person was then asked,
  or when it names an approver or a person who owns another row of the run. Without an `ask` it needs a `no_ask`, as a
  person's row does. An outside party written in any other way counts as a person. An `edit` never changes what a row
  asks: a new ask is a new row.
  A wait that was recorded only after the yes is not seen.
  The first 20 are listed with the items, the kind (the ask class, `not asked` or `owner review`) and what was asked.
  Messages are counted in the run's own sessions and in those of its items: per session the prompts with
  `prompt_origin: human` or the touches a close tagged, whichever are more, divided by the items that reached `Merged` or
  later. The tagged touches of an item's session are left out when the records prove that it is a
  worker's: a `peer` prompt is on record and none is `human`, and `bound` names an item on every line that has it, with at
  least one such line. A worker without that proof, as in an older ledger with no `bound`, may count too many. A number the records cannot give reads `not recorded` with the reason, never 0: a file counts only when every
  line in it is one `run.py` writes. A run with no `run-ledger.md`, or whose folder is also named as an item, is not read
  at all. How many questions the decisions file had already answered is the number of different entries the run's
  `readiness.md` cites under `## Kept decisions`, and 0 for `- none`. It reads `not recorded` when the record can't be read,
  has no such heading, or holds there nothing or a line that is no such citation.
- A review agent writes one `finding` line per finding it posted and per person's accept, accept risk or reject, per later head that fixed one and per miss, and one per change
  it could not review (verdict posted, accepted, accepted-risk, fixed, rejected, ignored, missed or not-reviewed; only the review agent writes it).

## Sensitive data

No real user data in the workspace. On git the seeded ignore file refuses documents, archives, screenshots and
recordings; one meant for the workspace is added by name. A file derived from production (an export, a capture, a log
with personal data) goes to the evidence slot, never into git: `slot.py . evidence put <file> <subject>`, the subject
being the card or incident id, and the record keeps only the row it prints, its key, version and sha256.
`slot.py . evidence get <key> <version> .trampo/evidence/<name>` fetches it back into a folder the seeded ignore file
keeps out of git. While the slot is not filled in, the file stays out of git and a person keeps it. The health check
warns on text that looks like a secret, an email address, a phone number or a street address (guesses from patterns),
and on a refused file type git would take. The session that sees a warning fixes it.

## Sharing

- **storage: git.** Commit only your own paths, by name; then `scripts/sync.py <workspace>` sends them through a
  throwaway worktree and moves the branch to origin's. It names each commit it skips, and when it cannot replay one it
  stops with an error and keeps the local commits: fix what it names and run it again, with `--continue` when it says so.
  `--continue` keeps what a person did in the folder a stopped sync named, and stops when some of it is in no commit.
  `--abort` discards it. A push that is refused while origin did not move is not tried again: the sync shows the check's
  own text once and removes the replay, so settle what it names, commit and sync again. When the check asks for a yes that
  names a commit, the sync prints numbered steps to follow instead: they end in a plain `git push` from your own copy,
  after a merge of the team branch, since each sync gives the commit a new id. A kept replay gets no such steps: its text
  says how the yes goes in with `--continue` (`gates.md`). A replay that holds a conflict
  someone settled is kept until `--continue` or `--abort`: the fix goes into a commit in its folder. A session start keeps
  it too, once every file of the conflict is added there; while one is still open it drops the replay, unless an earlier
  `--continue` took a settled conflict over. Commits that land during a sync are sent
  by the same call, in up to 4 rounds, unless it settled a conflict or set a commit aside: then run it again. A sync run by hand waits up to 60 seconds for another one to end and says so
  once; the ones a session start or an agent runs do not wait. Exit 3 means that the other one still runs: run it again later. Its text names the lock folder, which a person removes when no sync runs. Exit 1 means not finished: the text says why, and what was shared before that. Over http or https a fetch or push of the sync ends with an error when it is connected and then moves no data for 40 seconds. The connection itself, the TLS handshake included, isn't bounded by that, and git has no setting for it: git's http library gives up after 300 seconds by its own default. A fetch is tried up to five times, and once more after a failed push. So one try ends after at most about 340 seconds without data, and a server that falls silent for good holds the sync, and its lock, for at most about 34 minutes: one push and five fetches. Over ssh Trampo sets no limit: a person can set git's `core.sshCommand` to `ssh -o ServerAliveInterval=15`, and ssh then ends a dead connection. The sync resets or removes only a folder that is provably its own replay; any other it leaves
  alone, and says what to type. The sync at a session start sets
  such a commit aside, names it and shares the rest. When a waiting replay's folder is no longer provably its own, it leaves
  that folder alone and replays in a new one. The next session start names the folder, and says when the last sync failed. An append-only ledger keeps each line once. In any other file, text
  a colleague shared in another place or order is sent again, with no warning: look for a second copy. In a dispatched worker the script says one line and does nothing:
  the controller shares a worker's commits. Never pull, stash or rebase in a shared checkout. The stop
  hook holds a turn that leaves a file it wrote with a file tool, its session ledger or a file one of its shell
  commands wrote uncommitted or unshared; the start hook syncs in the
  background, installs its own version's pre-push hook, and says what the last sync set aside. It also says when that hook
  replaced another install's, with both versions and folders. A refused push names the version and folder of the check.
- **storage: files** (a team with no git, on a shared folder). Memory and control files are written through
  `event.py journal`, which keeps every write with its whole text; the health check compares each file with its
  journal, `--rebuild` puts back a missing one, and a hand edit is shown to a person, then adopted or restored. A removal the
  folder does not permit is refused and not recorded. The
  person at the keyboard is the name they declared by hand in the machine's config folder.
