# What Trampo collects, masks and sends

Trampo sends nothing on its own. It makes no network call unless a team turns telemetry on, and then only to the
team's own collector, or has it ask for [the newest version](#what-else-leaves-the-machine), which names nothing of the team. The project runs no collector and no server that receives anything. The one way data reaches
the project is a report a person reads and then posts themselves: the issue reporter's file, the measures export of
`telemetry.py . share`, or an export from `reports/telemetry-sent/` a team chooses to share in a pull request.

## The issue reporter

`trampo report-issue` (the `report-issue` skill, which runs `core/scripts/report_issue.py`) writes one file,
`reports/issue-<date>.md`, in the workspace. It prints the path and "Read it before you post it. Nothing has been
sent." The file has the same headings as the project's issue template (`.github/ISSUE_TEMPLATE/problem.md`).

**It collects**

- the Trampo version and the platform (system, release, machine, Python version)
- the step that failed: a health check fault, or a block in the ledger that nobody cleared, or the step the person names
- the error text the person gives it
- the health check's output
- the person's one-line note

**It masks**, whatever the source, before the file is written

- the workspace path, the home folder and any other absolute path
- the team's repositories and git remotes, and any address that is a remote
- item keys (a short project code, a dash and a number)
- email addresses, and phone numbers and street addresses by their shape
- the approvers, the person at the keyboard and the team's name
- anything that looks like a secret: an access key, a token, a long mixed token, and a private key from its first line
  to its last (to the end of the text when the last line is missing, from the start when the first is)
- the value of a label that says it is a secret, such as `password` or `api_key`: the rest of its line, and the lines
  indented below it when the label opens its line or its value goes on there. A label with nothing beside or below it
  takes the next line when that is one word, unless it is a label itself (`user:`) or only closing brackets, or opens with
  a backtick, `<` or `#`
- the content of an XML element with such a name, up to its own closing tag, and its attributes when none of them holds `<`
- a value beside such a name, as in `name: DB_PASSWORD` with `value:` right after it, and the value after an option
  such as `--password`, unless it begins with a dash or is an ordinary word of a sentence (`--token is ignored`)

What stays is a version, a date, a count, a path inside the workspace and the plain words of a message. Masking works by
shape and by the workspace's own names, so it is a pattern guess: read the file before you post it, and take out
anything it let through.

It does not see a short secret that has no label, whose label is an ordinary word (`main:` in a list of secrets), or
that stands in a sentence or a table ("the password is ..."). Nor does it see a value that goes on in lines that are
not indented, a value two lines below its label, a name and a value that stand apart or in the other order, or an
option that is short (`-p`), in quotes or in brackets. It also takes ordinary text: the lines indented below
`if token:` go too.

## Telemetry, off unless a team turns it on

Telemetry sends weekly counts as OpenTelemetry metrics (OTLP over HTTP, JSON, to `<endpoint>/v1/metrics`) to the one
collector a team names in `workspace.yaml`:

```yaml
telemetry:
  endpoint: https://collector.example.test:4318
```

With no `telemetry.endpoint`, telemetry sends nothing and makes no network call: not at a session close, a tick or a doctor
run. No upgrade, seed, default or migration turns it on; setup asks once, with no as the default, and writes
`telemetry: off` unless the person says yes and names the collector. The data goes only to that collector, which the
team runs and keeps for as long as it chooses. The project runs no collector and never receives it.

**When it is sent.** At most once a week, for the last whole week (Monday to Monday, UTC), when a person's session
closes or an agent's timer tick ends. Never from a worker's sandbox. A failed export never holds up local work: it is
said once, kept on this machine and tried again at the next close or tick.

**Every field sent, and why**

| Field | What it is | Why |
| --- | --- | --- |
| `service.version` | the Trampo version | to tell which release a fault belongs to |
| `trampo.team` | a random 16 hex digit id, kept in `reports/telemetry-sent/team-id` | to tell one team's weeks apart without naming it; `telemetry off` deletes it and a new one is drawn |
| `trampo.week` | the ISO week counted, such as `2026-W49`; every timestamp is that week's start or end | so no time finer than the week leaves |
| `trampo.sessions` | sessions with any ledger line in the week, by `kind` | how much each way of working is used |
| `trampo.outcomes` | sessions ended in the week, by `kind` and `outcome` | how often work ends done, parked or abandoned |
| `trampo.blocks` | blocks in the week, by `cause` and the kind of `ask` | where work waits on a person, and on what |
| `trampo.doctor.faults` | health check failures and warnings at the export, by `class` and `level` | which setup faults teams hit |
| `trampo.failure_classes.repeated` | how many failure classes were seen in more than one session, one of them in the week | how often a fault comes back |

`kind`, `outcome`, `cause` and `ask` take only the ledger's own fixed lists; anything else is sent as `other`. A
fault's `class` is one of `telemetry`, `core-version`, `symbolic-link`, `ledger`, `journal`, `secret`,
`personal-data`, `unstamped-claim`, `memory-layout`, `file-type`, `incident`, `review`, `gate`,
`workspace-settings`, `grant`, `findings`, `slot`, `worker-settings`, `agent`, `part` or `other`, read from the
check's message on this machine; the message itself is never sent.

**Never sent:** a subject, note, name, path, repository, remote, item key, address, approver, the person at the
keyboard, the team's name, a failure class's own words, a message's text, the endpoint, or any time finer than the
week. A test fills a ledger with all of these and checks that none is in the export.

**See it before and after.** `python3 -B core/scripts/telemetry.py . preview` prints exactly the next export and sends
nothing; the doctor warns until it has been run once in the workspace. Every export is written, byte for byte as sent,
to `reports/telemetry-sent/<week>.json`. The doctor's first line, and `telemetry.py . status`, say `telemetry: off` or
`telemetry: on, sending to <endpoint>, last sent <week>`.

**Turning it off,** any of these, from the next call on, including an export already waiting:

- `telemetry off` (`python3 -B core/scripts/telemetry.py . off`, or ask the assistant), for this copy of the workspace; it prints
  "Telemetry is off. Nothing more will be sent."
- removing `telemetry.endpoint` from `workspace.yaml`, for every copy of the workspace
- `TRAMPO_TELEMETRY=0` in the environment
- `DO_NOT_TRACK=1` in the environment

Each deletes what waits to be sent and the team id. The last two and `telemetry off` also stop the question for [the newest version](#what-else-leaves-the-machine).

## The measures export, shared by a person

`python3 -B core/scripts/telemetry.py . share` works the same with telemetry on or off. It writes the export to
`reports/telemetry-sent/share-<date>.json`, prints it in full, and prints a prefilled issue link for the public
repository and the same text to paste. It makes no network call and nothing is sent unless the person opens the link or
pastes the text and submits it. A worker or an agent cannot run it. It reads the last 28 days.

With telemetry off, however it was turned off, that one file is all it writes: no setting changes, no team id is made,
the export is not queued to be sent, and it runs again only when a person runs it. The export is the one a team with
telemetry on gets. It never holds a team id, on or off, and nothing stands in its place. Opening the prefilled link
already hands the text to the site, before the issue is submitted, and a submitted issue shows the account that posted it.

| Field | What it is | Why |
| --- | --- | --- |
| `trampo_version` | the Trampo version | to tell which release the measures belong to |
| `window_days` | 28, the days read | so a band is read against its window |
| `precision_band` | the share of findings with a known outcome that were fixed or accepted, as a band of 10 points such as `70-79`, or `too-few` under 20 findings | whether reviews find what people act on, without a count that could name a small team |
| `ignored_share_band` | the share of labelled findings nobody answered, as a band, or `too-few` under 20 | whether findings are read at all |
| `label_agreement_band` | the share of inferred labels a person confirmed in the label check, as a band, `too-few` under 10 checked, or `none` | whether the inferred outcomes can be trusted |
| `qa_verdicts` | QA reports with a pass dated in the window, counted by `PASS`, `FAIL`, `CANNOT-VERIFY` and `SKIPPED` | how often QA proves a change |
| `gate_refusals` | checks that refused or would have refused, counted by the check's name from a fixed list (`gate`, `sync-gate`, `needs-you`, `session-sync`, `prepush`, `worker-guard`, `secret-read`, `agent-launch`, `push-check`, else `other`) | which checks do the work |
| `escapes` | for each of `review` and `qa`, the share of the window's released changes that escaped that stage (a failed release watch, or a fix within 14 days on lines the release changed, counted against a stage only when it passed the change), as a band of 10 points whose top band is `90-100`, or `too-few` under 5 released changes. The number of released changes is not in the export | whether review and QA let faults through |
| `review_rounds` | the median and the most rounds after the first push, of items that reached Ready for release | how much rework review causes |
| `review_unread` | how many phase logs the review measure left out because a worker may have written them, and how many of its records (the hand-over record, an agent's state) could not be read, as two counts with no names | whether `review_rounds` counts every run |
| `review_minutes_median` | the median minutes of a review worker's session, to the nearest 5 | what a review costs in time |
| `review_cost_median` | the median cost of a review worker's session, to the nearest 0.10 of the team's currency, when prices are set | what a review costs in money |

No subject, note, name, path, repository, item key or free text is read into it: the keys above are fixed and a hook or a
verdict word outside its list is counted as `other` or not at all. A test fills the ledger with all of these and checks that
none is in the file or in the text.

## What else leaves the machine

**The question for the newest version.** `upgrade.py --to`, when somebody runs it, and the notice of a newer version, where a team set
`version_notice: on`, ask Trampo's public repository through git over https. The notice asks at most once a day for each machine, for the list of
release tags, and fetches each newest release once, and again when its tag moved. Neither the team, the workspace nor the running version is in the question.

For it git leaves out its own settings files, every variable that starts with `GIT_` or `XDG_`, and the person's home folder, so no stored password, credential
helper or `.netrc` is used, and it never asks for a password. The language is set to `C`, so none is named. The other variables stay. A proxy in the environment, such as `HTTPS_PROXY`,
is used, with the password it holds, which goes to the proxy. The host sees the machine's address, or the proxy's, git's version (a newer git adds the name of the
operating system), and that a copy of Trampo may have asked.

The notice is off unless the team's agreed `workspace.yaml` says `on`, and workers and unattended agents never ask. What turns telemetry off on this
machine stops the notice's question too: `telemetry.py . off`, for that copy of the workspace, `TRAMPO_TELEMETRY=0` and `DO_NOT_TRACK=1`. A line from an answer that is
known already can still come. `version_notice: off` in a person's own `workspace.yaml` stops both for that copy, whatever the team agreed; an `on` there switches nothing on
until the team's copy has it. None of these stops `upgrade.py --to`, which a person runs.

Nothing else from Trampo. A team's own slot programs, the runtime and the tools a team installs make their own calls under
their own rules, and those are the team's to review.
