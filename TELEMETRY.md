# What Trampo collects, masks and sends

Trampo sends nothing on its own. It makes no network call unless a team turns telemetry on, and then only to the
team's own collector. The project runs no collector and no server that receives anything. The one way data reaches
the project is a report a person reads and then posts themselves: the issue reporter's file, or an export from
`reports/telemetry-sent/` a team chooses to share in a pull request.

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
- anything that looks like a secret: an access key, a private key, a token, a `password=` value, a long mixed token

What stays is a version, a date, a count, a path inside the workspace and the plain words of a message. Masking works by
shape and by the workspace's own names, so it is a pattern guess: read the file before you post it, and take out
anything it let through.

## Telemetry, off unless a team turns it on

Telemetry sends weekly counts as OpenTelemetry metrics (OTLP over HTTP, JSON, to `<endpoint>/v1/metrics`) to the one
collector a team names in `workspace.yaml`:

```yaml
telemetry:
  endpoint: https://collector.example.test:4318
```

With no `telemetry.endpoint`, nothing is sent and no network call is made: not at a session close, a tick or a doctor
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

- `telemetry off` (`python3 -B core/scripts/telemetry.py . off`, or ask the assistant), on this machine; it prints
  "Telemetry is off. Nothing more will be sent."
- removing `telemetry.endpoint` from `workspace.yaml`, for every copy of the workspace
- `TRAMPO_TELEMETRY=0` in the environment
- `DO_NOT_TRACK=1` in the environment

Each deletes what waits to be sent and the team id.

## What else leaves the machine

Nothing else from Trampo. A team's own slot programs, the runtime and the tools a team installs make their own calls under
their own rules, and those are the team's to review.
