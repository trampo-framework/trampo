# What Trampo supports

This page says where Trampo runs and is tested. A problem outside it is a known limit: it goes in an issue, and a
change to Trampo is not held up for it, unless it is a security problem. A team that runs Trampo somewhere else can propose adding it, with a
way to test it.

| | Supported | How it is tested |
| --- | --- | --- |
| Operating system | macOS and Linux | macOS by the people who use it; Linux in CI on every push |
| Python | 3.12 and later | CI runs 3.12; people run newer. That an older one is told so is tested in CI on 3.10 and 3.11 |
| git | 2.31 and later | CI runs its runner's git; people run their own. 2.31 is the oldest that takes `rev-parse --path-format`, which the scripts use throughout |
| Runtime | Claude Code | the hook wiring tests |
| Storage | `git` and `files` | both in the suite |

**Not supported:** Windows, git before 2.31 and Python before 3.12. Code that already handles one of them stays;
nothing is added for them, and only its security is reviewed.

**Under an older Python** each script ends with code 1 and one line, `Trampo needs Python 3.12 or later; this is
<version> at <path>`, checked down to 3.9. Three hooks differ:

| Hook | What it does under an older Python |
| --- | --- |
| The session hooks, the gate among them | Under 3.11 they still load and the gates work as before, but no script runs, so the workspace isn't synced: where a sync would start, the session start says so instead. Under 3.10 and older they can't load: every call goes through unchecked, and the person is told so once a session, at their first prompt |
| git's pre-push hook | Refuses every push with the line. It keeps the Python it was installed with, so after an upgrade start a session with 3.12 or later first on `PATH`, or run `prepush.py install <workspace>` with it |
| git's prepare-commit-msg hook | Prints the line and lets the commit go on |

**No worker is started under an older Python**, because nobody at a prompt would read the notice. `run.py dispatch` and an
agent's tick ask the `python3` a worker's hooks would run for its version. Older than 3.12, not there or not able to start, they
start none. Dispatch refuses with one line that names the path and the version, and writes nothing before that. An agent claims
nothing, writes nothing on a change request, keeps the place of a worker it would have resumed, and tells a person once
(`agent.py questions <name>` shows the path); the first tick after the fix goes on. The findings agent still asks a person about
each finding it could not start a worker for. A `python3` that doesn't answer within 10 seconds is a warning and no refusal.

- **Where they look.** The `PATH` that `run: credential_env` sets, else (for a dispatched worker) the one under `env` in the
  workspace's `.claude/settings.json`, else the one of the shell or timer that runs the command. A read worker, which the
  findings agent starts, gets no variable of `run: credential_env`: a `PATH` set there is taken away from it and not used, so
  its `python3` is looked for on the system's default path. Dispatch looks from `sessions/<item>/`, where the worker starts
  (its nearest folder that is there), and from the worktree, since a version manager or a relative `PATH` entry can choose by
  folder; a tick looks from the workspace.
- **What they can't see.** The runtime's background service starts the worker. By the runtime's documentation it hands on the
  `PATH` of the shell the start line is typed in, which may be another one than dispatch ran in, and no script here can read
  what the service really gave. A `PATH` in the person's own runtime settings, and one that a team's launch program sets,
  aren't read either. For a run's worker `run.py state` covers this: when a running worker's gate hook hasn't run 10
  minutes after its start, it says so on a line of its own, with what to do. For an agent's worker nothing says it.

A review judges a change against this page: an edge case that cannot happen on a supported setup is a note for an
issue, not a finding to fix in that change. The page narrows portability and edge-case findings only. A security
finding is judged as before, since crafted input reaches every setup, and an existing guard, the PowerShell ones
included, is still reviewed and never removed for being outside this page.
