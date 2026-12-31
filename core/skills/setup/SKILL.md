---
name: setup
description: Create a new Trampo workspace for a team. Interviews the team, then builds the folder from the seeds, with its settings, memory layout, modes and slots. Use when someone says "set up a workspace", "set up trampo", or opens an empty folder they want to turn into a team workspace.
---

# Setup: interview, then build from the seeds

Run in the folder that will become the workspace. Refuse if `workspace.yaml` already exists; offer `doctor` instead.
`EV` means `python3 -B "${CLAUDE_PLUGIN_ROOT}/core/scripts/event.py"`.

## 0. Lite or full

Ask first: **lite** (one person working alone, the card mode with runbooks) or **full** (a team, or any other choice
of modes: the interview in section 1). Recommend lite for one person who wants to start today, full for a team.

Lite needs the card mode, the runbooks part and every part their manifests declare (planning and practices) installed;
the build refuses without them and names the install command for each one missing. A full setup that chooses a mode is
refused the same way while a part that mode declares is missing. Lite asks five questions, one at a time, each with a recommended answer and a worked example:

1. **Team or workspace name**, and one line on what the work is. You may suggest only what `SETUP . name`
   prints, the folder's own name, or no name at all: never from the account, email, connector, environment or anything
   else outside this folder. Suggest no line about the work; ask for it.
2. **The code repository** (or repositories) the person works in: the full path of each folder on this machine.
3. **The approver**: the person at the keyboard. Read their git user name yourself (`git config user.name`); when the
   machine has none, ask for their name and write it as `your_name:` too, as in the full interview.
4. **Telemetry**, as in step 16 of the full interview.
5. **Notice of a newer version**, as in step 20 of the full interview.

Write the answers file with only `setup: lite`, `team`, `approvers` and `repositories` (and `your_name` when asked, and
`telemetry` and `version_notice` on a yes),
then go to section 2. Everything else is set by the build, and the summary shows it: storage git, branch main, the
card mode, people hours and agent hours the working week (Monday to Friday, 09:00 to 17:00 in the team's zone, agents following it), a change outside the workspace waits for the approver, the repositories' folders go into the person's own
`areas` file so edits there go ahead, no gated commands (as in the full interview's recommended answers), the slots
stay stubs, only the seeded team rules (writing, delegation, brevity), lasting facts about a code repository in the workspace's `memory/`, and the seed's review and size numbers. A control-file change still asks. Copying the card mode's and the runbooks part's seeds is done by the build. To change any default, run the
full interview instead. Once built, the runbooks part's first load (`/trampo:first-load`) is the next step.

## 1. Interview

One question at a time, with a recommended answer for each, and a worked example: one concrete case in the team's own
work showing what each answer changes ("with review on, a change outside the workspace goes ahead; with it off, it waits
for an approver"). Write down the person's words.

1. **Team:** its name and one line on what it does. Run `SETUP . name` for the only name you may suggest.
   Then one question: does the team have code repositories it wants the assistant to know, and which? It has two
   halves, and say both plainly. The team lists each repository once under `repositories:` in `workspace.yaml`, by the
   address it is cloned from (or by a folder, when every machine keeps it in the same place); that list changes only
   on an approver's yes. Each person says where their own copies are kept. They write the folders, by hand, one full path
   per line, in the `areas` file beside their `user` file in the machine's config folder. A run binds a worker only to
   a worktree of a listed repository that sits inside one of that person's folders; the assistant never writes
   either half. If yes and the runbooks
   part is installed, say that its first load (`/trampo:first-load`) is the first thing to run once this
   setup has built the workspace; if it is not installed, say that part exists. The skill lives in that part.
2. **Storage:** `git` (recommended: every person works in their own clone of one shared repository) or `files`, only
   for a team with no git, in a shared folder. Never both, and never git inside a synced folder.
3. **Who is at the keyboard.** On git it is each person's git user name. Read it yourself (`git config user.name`);
   do not ask the person to check it in a terminal. When the machine has none, ask the person for their name and
   write it in the answers as `your_name:`: the summary shows it as "You are <name>", and the build sets it for this
   workspace only. That happens at this first setup and nowhere else; you never set or change a name any other way.
   On files each person writes their name, by hand, on the first line of the `user` file in the machine's Trampo
   config folder. Never write it for them.
4. **Approvers:** the names of the people who may say yes to a gated action, spelled as in step 3. One owner lists one
   name.
5. **Parts:** which parts to start with, by folder name: the modes (`mode-adhoc`, `mode-card`, `mode-triage`,
   `mode-review`, `mode-run`, `mode-coordinator`, `mode-agents`), `runbooks`, `planning` and `practices`. The core is always on. Setup adds
   every part a chosen one depends on. A mode or the runbooks part left out has its skills stop and say how to turn it
   on; a person adds it to `parts:` in `workspace.yaml` later, on an approver's approval. Planning and practices always
   run: they work without the core and never check the list.
6. **Gated actions:** which actions must wait for an approver. Offer the strong actions as examples, by their effect
   (send outside the team, publish, change live data, delete data, release, create a tracker item), each in the team's
   own work: a report sent to a client, a figure published on a site, a change to a live table, deleting survey answers,
   a merge or a release, creating a tracker item. Name each gate by its effect in those words ("send the monthly report
   to a client", not "monthly report"): its class is read from its name, and a grant on a strong one must name its exact
   target and holder. For each, ask for the command that performs it today and write a pattern over that command's own
   words under `gated_commands:`, narrow enough that reading a file or writing a note does not match it: the name of the
   program, never an everyday word. When the action is saving a file outside the workspace, write the pattern over the
   folder's path and turn on `outside: ask-first`; the approval is then recorded under the gate's name. Never write a
   pattern that can never match: one over a slot that is not filled in, or over a command the team does not have yet.
   Record such a gate in `memory/shared/approval-gates.md` as waiting for its command, tell the person it is not
   enforced yet, and leave it out of `gated_commands:`. An entry with no pattern fails the health check.
   A chosen mode may ship gates of its own under `gates:` in its `module.md` (the agents mode ships
   `create a tracker item` and `assign an item to an agent`: an item is created, and handed to an agent, only on an
   approver's recorded approval). Write each one under
   `gated_commands:` without asking whether, as soon as the slot it names is filled, the mock included, and ask only
   for its backstop.
   Setup itself adds `type into another window`, with its backstop entry, and the summary shows it: say in one line that a line
   typed by a program looks like a person's in the record. Ask whether the team uses a terminal manager that can type into a
   window; if so, add that command's own words to this entry, as one more alternative. After a yes the command opens only when it names the session's
   subject, so a team whose sessions drive their own panes with `tmux` takes the entry out or narrows it, on an approver's yes.
7. **A backstop for each gated action.** Say plainly: the hook is a check against a confused assistant and an
   ordinary rewording gets past it. For each gate ask what stops the action outside the hook (a credential the
   assistant's account does not hold, a rule on the other system's side, a required review). Write the answer under
   `backstops:`. "Nothing yet" is recorded as that; the health check keeps warning until one is named.
8. **Do the team's changes pass a review before they take effect?** (A second person reads every change before it is
   merged or deployed.) If yes, leave `outside:` off. **If no, turn on `outside: ask-first`**: a file change outside
   the workspace then waits for an approver. Ask which folders outside the workspace the team works in every day, and
   tell each person to list them, by hand, one full path per line, in the `areas` file beside their `user` file.
9. **The team branch on the code host** (git): ask whether direct pushes to it are refused and a review is required.
   That rule is the backstop for every control-file change; record the answer under `backstops:` as
   `control files`. If it is not, tell them to turn it on: it is also the backstop for the team copy every hook reads
   its rules from, which the hooks on one machine only guard.
10. **Slots:** offer only the slots the chosen parts and the core declare (the summary of `SETUP . show` lists them,
    each needed or optional), and ask whether the team will fill each now. Setup copies a stub for each of those and for
    no other; the team writes its own program later, on an approver's yes naming each file by its path (`slots/tracker`); one yes may name several. If the `ask`
    slot will carry approvals, say what its contract requires: it reports who answered from the tool's own account
    data, and it alone writes its records. A system no core slot covers (a document store, a publishing channel, what
    a release or done means in the team's own process) can become a slot of the team's own later, declared in its own
    contract file (`protocols/slots.md`, "A slot of the team's own").
    For a trial or a simulated team, offer the mock (`slots: mock`): setup copies `${CLAUDE_PLUGIN_ROOT}/core/mocks/slot`
    to each of those slot files and writes the shared folder's path in `slots/mock-home`, so every clone reads one world
    (`protocols/slots.md`, "The mock adapter"). A team with no scanner can fill the findings slot from a sheet it keeps:
    copy `${CLAUDE_PLUGIN_ROOT}/core/adapters/findings-file` to `slots/findings` and name the folder of sheets in
    `slots/findings-folder` (`protocols/slots.md`, "findings"). After filling any slot, run
    `python3 -B ${CLAUDE_PLUGIN_ROOT}/core/scripts/slot_contract.py .` and read out what it says: it checks the slots in use.
    Offer a findings setup only when the team will fill the findings slot and the summary lists it. A findings setup
    is the team's own control file, `findings/<name>.yaml`: which of the slot's sources a findings agent acts on, the
    ranks, the guards it never breaks, the proof and the output. Name the ready-made ones (each file in
    `${CLAUDE_PLUGIN_ROOT}/core/findings/`, security first), ask which ready-made one to start from, or none, and write its
    name under `findings` in the answers. The build writes it on the same yes as the rest of the summary. It starts with
    no source classed: each source the slot lists is unmapped, counted and never touched, until the team classes it
    under `sources:`, on an approver's yes naming the file. The security setup also needs the packages
    slot filled: a finding's worker reaches no host, so the tick reads the package's published versions through it and
    hands them over in the brief. Until it is filled each worker gets none, and a reached finding is escalated.
11. **Standing grants:** none are written at setup. Say that an approver can add one later, with a scope and a
    holder, and that the health check asks for a review of any grant with no ceiling and no expiry after
    `grants.review_days` (90 unless they choose another number).
12. **The periodic review:** how often the team reviews its own work (`retro.every_days`, 7 unless they choose
    another number) and how many days of sessions a review reads (`retro.window_days`, 14). Say what it is: a person
    asks for it, it counts every session in the window and quotes the count, and the health check counts it again.
13. **Size prompts:** the word counts past which the health check suggests a split (600 for an index, 1,500 for a
    file unless they choose others). Warnings only.
14. **The team's own rules** (optional, one question): anything the team always or never does that the assistant
    should hold to, in their words. They go into `constitution.md` and into the summary the person agrees to. "None
    yet" is a fine answer.
15. **The shared repository** (git): its address, when the team has one. With none yet, the workspace is built on this
    machine and shared later.
16. **Telemetry:** run `SETUP . telemetry` and read out what it prints, word for word: what is sent, where it goes,
    how to turn it off, a sample export, and one yes or no question. The default is no. Ask it once and do not
    recommend yes. Only on a typed yes, ask for the address of the team's own collector and write it under
    `telemetry:` in the answers. A no, an empty answer, or nobody at the keyboard to answer: write nothing, and the
    build leaves `telemetry: off`.
17. **People hours and agent hours:** two questions, each with its default said first. People hours are when asks,
    sign-off requests and pings go to a person: outside them an ask is held and goes out with the rest when they start,
    except an urgent escalation. Agent hours are when unattended agents pick up new work: outside them a running step
    finishes and nothing new starts. Defaults: Monday to Friday, 09:00 to 17:00 in the team's zone, and agent hours the
    same as people hours. Recommend the defaults; a team that wants its agents on at night and at weekends says so,
    and the answers carry `agent_hours: always`. Write only what differs, under `people_hours:` (`days`, `start`,
    `end`, optionally `timezone`) and `agent_hours:`, in the form `core/seeds/workspace.yaml` documents.
18. **Release days:** one question. Release days are when a release may go out, for example Monday to Thursday. The
    default is every hour, so nothing is limited. A signature given outside them is warned of on the item and in the
    notice, and the release waits for a signature inside them. Recommend the default; a team that forbids Friday releases says so,
    and the answers carry `release_days:` with `days`, `start`, `end` and optionally `timezone`.
19. **Facts about a code repository:** one question, only when the team has code repositories. Where are lasting facts
    about one kept? In the workspace's `memory/` (the default): every later session of the workspace finds them, and
    only people who can read the workspace do. Or in that repository's own memory file: everyone who can read the repository can read
    them, and facts about the team, its process and its systems still go in the workspace. Recommend the default; a team that already
    keeps memory inside each repository can go on, and the answers carry `repository_facts: repository`. The choice
    stands in one place, the first paragraph under "Memory" in the workspace's `AGENTS.md`. To change it later, on an
    approver's yes naming AGENTS.md, replace that paragraph with the text of
    `${CLAUDE_PLUGIN_ROOT}/core/templates/memory-in-repository.md`, or with the one in `${CLAUDE_PLUGIN_ROOT}/core/seeds/AGENTS.md`
    for the way back. The answer decides only the
    text of an `AGENTS.md` that setup writes new. One that is already in the folder, or that setup takes over from the
    shared repository, keeps its own text on this, and that text decides instead: setup doesn't compare the two, and the summary says so.
    Facts already written stay where they are until a person says to move them.
20. **Notice of a newer version:** one question, with no as the default. Should one line, at most once a day, say when a newer version of Trampo is out,
    whether it fixes a security problem, whether a person has something to do and whether open sessions have to reload? For that git asks Trampo's public
    repository once a day at most. It says nothing about the team, but the host sees that a copy of Trampo asked. Only on a yes, write
    `version_notice: on` in the answers, and the build puts the line into the workspace's settings. On a no, an empty answer, or with nobody at the keyboard to
    answer, write nothing: no line means off, and the health check says how to switch it on.

The time zone is not an interview question: setup writes the machine's IANA zone. Only when `SETUP show` says the machine
does not name one, ask once for the team's zone (such as `Europe/Paris`) and write it in the answers as `timezone:`.

## 2. Build

You do not write `workspace.yaml`, `constitution.md`, the slots or `memory/shared/approval-gates.md` yourself, and you
never ask a person to type a command: not to add an approver, not to start a repository, not to share. One command
builds the control files, on the person's typed agreement to a summary. `SETUP` is
`python3 -B ${CLAUDE_PLUGIN_ROOT}/core/scripts/setup.py`.

1. Write the interview's answers to a file in the folder (`setup-answers.yaml`), in the form the head of `setup.py`
   lists: `team`, `storage`, `branch`, `remote`, `approvers`, `parts`, `repositories`, `gated_commands`, `backstops`,
   `outside`, `slots` (`mock` or `stub`), `mock_home`, `rules`, `findings`, `telemetry`, `version_notice`, and `repository_facts`, `people_hours`, `agent_hours` and `release_days` when they differ from the defaults.
2. For each chosen part that has a `seeds/` folder, copy what is in it into the folder (for triage the `incidents/` files,
   for the runbooks part `runbooks/README.md`). None is a control file. Copy no part's `modes/<mode>.md`: that text is read
   from the product, and the workspace's own `modes/<mode>.md` begins with the team's first change.
3. Run `SETUP . show setup-answers.yaml`. Read the whole summary to the person, word for word, and wait. Do not
   shorten it and do not answer for them. If they want a change, change the answers file and show it again.
   When it names control files that were there already, ask the person whether they know each one: their yes covers them. One they
   don't know they look into or take away, and the summary is shown again.
   With it, in lite too, compare the choice on facts about a code repository (where an `AGENTS.md` is there already, what that file
   says) with the person's own general instructions: the `CLAUDE.md` in the runtime's config folder (`~/.claude` unless it was moved) and the files it
   imports. Where they contradict it, quote the line and name the exception the person adds there: "In a session
   started in <the workspace's folder>, lasting facts about a code repository go in that workspace's `memory/`, not in
   the repository", or, when the team chose the repository, "... go in that repository's memory file, and every other
   lasting fact in the workspace's `memory/`". Never change that file yourself. If you cannot read them, say so and what
   to look for: a line on memory for all projects that names another place than the team's choice. Where nothing
   contradicts, say nothing.
4. When the person has typed that they agree to the setup, run `SETUP . build setup-answers.yaml`. It checks that
   they are one of the approvers the answers name, writes the control files, records their agreement in the ledger
   as the founding approval, and on git makes the first commit and the first share to the shared repository.
5. Read out what it says. If the first share did not go through it says, in plain words, what a person has to
   arrange (an address, an empty repository, access). When that is arranged, run `SETUP . share <address>`.
   On git, the next session start installs git's hooks inside the workspace repository's own `.git/hooks` folder and
   nowhere else: a hooks folder the machine shares between repositories is left as it is.
6. **storage: files:** write every seeded memory file that is not a control file through
   `EV journal --ws . --sid <sid> --path <file> --from <file>`, so the journal holds each seed.

This works once. When the team's copy holds a workspace the command refuses, and a control file changes only on an
approver's approval (`protocols/gates.md`). Each other person gets their own copy from the shared address.

## 3. Record it and check

The build opened the setup session (subject `setup`). It is a session like any other: a record at
`sessions/setup/session.md` holding the interview answers under Decisions, in the person's words, and
`EV close --ws . --outcome done --goal-met "<how the tree was checked against the answers>"`.

Then run `doctor`. It must report no failures. Read its warnings to the person: each gate with no backstop is one.
