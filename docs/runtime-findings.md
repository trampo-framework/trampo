# Runtime findings

Step 1 of the plan: one day in the Claude desktop app on a shared folder, before relying
on any of these. Fill each row with what was observed, not what the docs say.

| Check | Sync client A | Sync client B | Result | Date |
| --- | --- | --- | --- | --- |
| Workspace `CLAUDE.md` (`@AGENTS.md`) loads in the desktop app | | | | |
| Workspace `.claude/skills/` loads | | | | |
| Plugin hooks run (UserPromptSubmit touch event appears) | | | | |
| Session transcript is reachable | | | | |
| `python3` is available to the agent | | | | |
| Two machines edit the same memory file: what the sync client keeps | | | | |
| `journal --diff` shows that conflict and `--restore` or `--adopt` settles it | | | | |
| Grep finds text in files-on-demand placeholders | | | | |
| Who installs core when nobody can enable org plugins | | | | |

## Verified from docs

- Marketplace file shape (`name`, `owner`, `plugins[]` with `name` and relative `source`),
  relative paths from the marketplace root, entry name equal to manifest name, and local
  directory marketplaces loading plugins in place:
  https://code.claude.com/docs/en/plugin-marketplaces (read 2026-10-25).
- `plugin.json` needs only `name`; `version` pins users; default `skills/` and
  `hooks/hooks.json` locations; hooks files wrap the event map in `"hooks"`;
  `${CLAUDE_PLUGIN_ROOT}` resolves in hook commands and skill bodies; a plugin with a
  top-level `bin/` is not installed by claude.ai or Cowork:
  https://code.claude.com/docs/en/plugins/manifest-reference (read 2026-10-25).

## Checked here

- A `CLAUDE.md` holding `@AGENTS.md` and `@constitution.md` loads both files whole in a session started in the
  workspace folder. Started in `sessions/<name>/`, the session gets the two import lines and neither file, because the
  runtime counts an import from outside the start folder as external. Its docs say a person at a terminal is asked
  once whether to load them; a session with nobody there went without. The runtime loads no `CLAUDE.md` from a
  session's scratchpad folder (Claude Code 2.1.354 on macOS, print mode, 2026-12-22).
- `claude agents --json --all` lists a person's own open sessions beside the background ones. Those have a `status`
  (`busy` or `idle`) and neither `state` nor `id`. A background session has both `id` and `state`; the states seen were
  `working`, `blocked`, `done`, `stopped` and `failed`, and an ended one stays in the list. Only a row with a running
  process had a `pid` and, on a background row, a `status`. A background session a person had resumed at a terminal was
  listed twice under one `sessionId`. Most background rows had a work item's id, in lower case, in the name the runtime
  gave them, and as `cwd` the workspace a worker was started from, not its worktree. The list covers one config folder: with `CLAUDE_CONFIG_DIR` set to another it was
  empty while sessions ran. `claude stop` fails for a session that is not listed. Whether a session resumed in print mode
  is listed was not tested (Claude Code 2.1.354 on macOS, 2026-12-22).
- `claude attach` and `claude stop` find a background session by its short id or its name, not by its full id: that gives
  "No session matching ...", and after `stop` (exit 1) the session goes on. `claude logs` refuses a full id with the same
  words; the short one was not tried there. `claude agents --json` lists both, the short one as `id` and the full one as
  `sessionId`, and the short one was the first eight characters of the full one (Claude Code 2.1.357, 2026-12-23).

## From the plan review, not yet re-checked here

- A `CLAUDE.md` above the working directory stops `AGENTS.md` loading on its own, which is
  why setup writes `CLAUDE.md` containing `@AGENTS.md`.
- Cowork adds marketplaces only from git hosts or a zip, not a local folder, which is why
  team modules are plain markdown rather than plugins.
