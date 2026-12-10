# The security method

How a finding's worker proves a dependency finding under the security setup. It adds to the core's reproduction brief,
and where the two differ this file holds. Every step reads; none changes anything.

## 1. Fixable is checked, not taken from the source

A finding's own word that a fix exists is a lead, never the answer: fixable is checked. Read the package's published
versions from the versions your brief carries, which the tick read through the packages slot, and never a package index:
your sandbox reaches no host. Find one outside the vulnerable range that a patch or minor bump reaches along the
dependency path the finding names, from the manifest through each package that pulls it in, and copy the versions you
used into your evidence. With no versions in your brief, or no such version among them, the finding is not proven
fixable now, and your verdict is `escalate`.

## 2. The affected-function search

Name the vulnerable function the advisory names. Search the production source for every call of it, at the default
branch head of each repository the finding covers, with commands that only read the head commit. Leave out tests,
examples and build tooling, and say which paths you left out. With no call, the finding does not affect the product:
your verdict is `not-affected`, and the commands and their output are the evidence. A `not-affected` without them is
not read.

## 3. Reached is not used

A call reached only through a framework default needs a usage read: find where the product sets that default or leaves
it as shipped, and whether any route, job or screen uses it. A default that is mounted but unused: your verdict is
`candidate`, and the change you propose is the narrowest switch-off of that default plus the bump.

## 4. A candidate

A candidate is a product with an open, fixable finding at an acted rank, called from production source or used through
a default. Propose the bump as the package and the version it moves to, and its size, patch or minor. A major is
proposed too, with what it breaks as its impact, read from the package's own change notes and from the calls you found.
Under the `no-major-upgrade` guard it goes to a person, one ask per repository and package.

## 5. A rebuild

When the fix needs no version of the product's own changed, only a rebuild on the current base (an image whose base
layer already carries the fixed package, say), your verdict is `candidate` with the size `rebuild`, and the change may
be empty. Use it only when the rebuild is the whole change: any bump, setting or switch-off makes it `patch`, `minor`
or `major`. A `rebuild` is never drafted: the agent records it in the known-issues register and tells a person.
