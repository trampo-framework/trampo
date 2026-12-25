# Security policy

## Supported versions

Trampo is before 1.0. Security fixes go into the
[latest release](https://github.com/trampo-framework/trampo/releases/latest) only, as a patch release. Older releases
get no fixes: update to the latest.

## Reporting a vulnerability

Please do not open a public issue, discussion or pull request for a vulnerability.

Report it privately on GitHub: the repository's **Security** tab, then **Report a vulnerability**
(https://github.com/trampo-framework/trampo/security/advisories/new). Only the maintainers can read it.

Include:

- the release or commit you found it on
- the part: core, a module, a hook or an agent
- the steps to reproduce it, in a workspace that holds no real data
- what a person or a confused assistant could do with it

You get a reply within 7 days. A confirmed issue is fixed in a patch release, and its advisory is published with the
fix, crediting you unless you ask not to be named.

## What counts

Read the [security model](docs/wiki/Security-model.md) first. Each hook is a check against a confused assistant, not
a wall against a determined one, and the real control is a backstop a person holds.

Report these:

- the pre-push hook, or another check that refuses when unsure, letting a change through
- a gate letting through, in ordinary use, what its rules say it refuses
- a worker reading or writing outside the paths its sandbox grants
- a secret or personal data written into records, telemetry or a report Trampo sends out
- a way for an assistant to change what only a person may change: approvers, gates, grants and slots

These are not vulnerabilities in Trampo:

- a hook got past by someone who sets out to get past it, which the security model lists as a known limit
- a flaw in Claude Code, git, GitHub or another tool Trampo uses: report it to that project
- an attack that needs control of the machine already
