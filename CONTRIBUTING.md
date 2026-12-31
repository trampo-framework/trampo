# Contributing

Most improvements start inside a team's workspace: a close notices something about the method, the team edits its
`modes/<name>.md`, a later session judges the edit, and the `propose` skill turns what the team keeps into a draft for this
repository.

1. **Strip the workspace out.** A contribution carries the general problem and the proposed change, never a team's
   memory, records, names, ids or numbers that identify a customer or system. The `propose` skill does this; check it
   anyway.
2. **Scan before you open a pull request.** Run `scripts/deny-scan.sh` with your own terms file (company names,
   internal hostnames, tracker prefixes). Keep that file out of git. CI also runs a secret scan.
3. **Keep the core small, and say what is new.** The product carries one team's proven practice. A change that adds
   to it is listed as new in `docs/decisions.md`, with the reason the proven way could not be carried over.
   Update `CHANGELOG.md` in the same change: one plain line on what changes for a team.
   **At a release**, a maintainer writes `core/upgrades/<version>.json`: the steps a workspace takes, in order, or `[]`
   when there are none. A step is a `text` (words in a workspace file that change), a `copy` (words the workspace's own
   copy of a seed or template lacks) or a `person` (what no script sees, with `when`: `always`, `run` for an open run,
   `agents` for unattended agents). A file the workspace doesn't have is no step, unless a `copy` says `"missing": "add"`:
   only for a file every workspace has to have. When the release rewords what an older step names, change or remove that step. No step
   edits a workspace's `modes/`: a mode's text is read from the product. The
   release notes say the same as the file. `test_upgrade.py` fails on a version without its file and on words that are
   not in the seed or template.
   The maintainer also puts an entry for the version on top of `core/releases.json`: `before` is the release before it, so a lost entry reads as "cannot tell"; `security` is true when the version closes a hole somebody could
   use against a team, also when its notice comes later or not at all; it says nothing about what the hole is, and in doubt it is `null`,
   which reads as "cannot tell". `person` is true when the step file holds any step, or the changelog's **Upgrade:** notes ask anybody for more than the
   version line and a reload.
   `reload` is true when a file changed that a session keeps in memory: a `SKILL.md`, an agent, the list of hooks, or the manifest beyond its version.
   `test_releases.py` fails on a version without an entry, on a step without `person` and on a `reload` the changed files don't show, in the pull request that sets the version at the latest.
   In a checkout without the tags it skips `reload`, and the line of `scripts/test.py` for `test_releases.Entries` says "1 skipped".
   **A hook command is not renamed or removed within one release**: a running session keeps the old list of hooks until a
   person reloads it, while the scripts are the new version's already. `test_change_version.py` holds the commands of the
   last release; at a release, put the new ones there.
4. **Test first, and run every suite** from `core/scripts`: `python3 -B -m unittest discover -p 'test_*.py'`. `scripts/test.py` runs the same suites in parallel and is much faster.
   In a pull request CI runs them in nine parts (`scripts/test.py --part 1/9`), and the check `checks` is green only when every
   part, the seeded workspace and the leak scans succeeded. `scripts/test_times.json` holds the seconds of the slow classes and
   only balances the parts: a new test needs no entry. When one part takes much longer than the others, a maintainer saves the logs of
   a few runs with `gh run view <id> --log` and gives them to `scripts/test.py --learn`. A push to a branch runs the leak scans only.
   **On a Mac, `scripts/test.py --linux` runs them in a Linux container**, much faster, since starting a program costs
   far less there. It needs docker. It tests the working tree as it stands, uncommitted and new files too, without network and
   without rights over your files, and takes `--part` and file names as usual. It gets 2 cores and 2 GB; more with, for instance,
   `--cpus 4 --memory 3g`. Files git ignores aren't tested, but a test can read them, since the folder is mounted read-only.
   The first run builds an image from `scripts/linux.Dockerfile`. It prints the machine's load at the start, and again when it
   fails, since tests with a time limit can fail on a busy one: a run on a quiet machine then decides.
   A green run there doesn't show what only a Mac has: file names that ignore letter case, Apple's git, its `bash`, `zsh` and `ps`,
   and the delay when a security program checks each new file. Python 3.10 and 3.11 are missing there too. So run these on
   the Mac itself, with both Pythons installed:
   `scripts/test.py test_approval test_one_workspace test_prepush test_sync test_shellagrees test_slots test_python_version test_compiled test_answer_in_time test_gate_time test_gate_isolation`
   Two things no suite covers: `/usr/bin/git`, Apple's forwarder, which the tests go around to save time, and `sandbox-exec`. Try a change that
   touches them by hand.
   One suite, `test_prose_check.py`, fails on a comment block or docstring over one line in a script, each 120 characters
   counted as a line: delete it, rename the code, or move the fact to `docs/`. A module docstring the script prints with
   `__doc__` is usage text and is not counted. A test file holds no other docstring and no comment: let the name of the
   test say it. A shebang, a coding line and a bare marker a tool reads, such as `# noqa: E402`, stay.
   `python3 -B scripts/prose_check.py` runs the check alone.
5. **Security paths are changed by maintainers.** The hooks and the checks they run (`core/hooks/`,
   `core/scripts/hooks.py`, `compiled.py`, `intime.py`, `shellread.py`, `approval.py`, `prepush.py`, `pushcheck.py`), the gate protocol
   (`core/protocols/gates.md`) and the seeds every workspace copies (`core/seeds/`) are the product's safety boundary.
   A pull request from outside that changes them is closed; open an issue that describes the problem instead.
6. **Work from current main, and say how it was made.** Rebase on main before you open the pull request, and check the
   diff holds only your change. If an assistant or an automated agent wrote it, say so in the description.
7. Contributions are under the Apache License 2.0.
