# Standing grants

A grant is a yes an approver gives once, in writing, that opens one gate later without a yes to each change. A control
file: an entry stands only on the team's branch, with an approver's recorded yes. A grant can never open approving,
granting, or a change to the gates, approvers, agents, grants, slots or core rules.

Each grant is one second-level heading with a date, followed by its lines. Required: `Gate:` (the gate's name in
`workspace.yaml`), `Scope:` (folders or repositories, comma separated), `Holder:` (a kind of session, a session id, or
`any`) and `Approved-by:` (an approver's name and the session or reply where they said yes). Optional: `Target:`,
`Ceiling:`, `Expires:` and `Reviewed:`. A gate whose name says a strong action (send outside the team, publish, change
live data, delete data, release, create a tracker item) needs `Target:` naming the exact target and a holder that is not
`any`. The health check warns about a grant with no ceiling and no expiry that nobody has reviewed for the number of
days the team set.

**A grant for merging** (`Gate: merge a review request`) lets the controller of one run merge finished work with
`run.py merge` and no typed yes for each change. It needs every line of this example, which is shifted to the right so
that it is no entry: copy it to the left edge and fill it in.

    ## <date, such as 2026-01-05> merge what the run <run> finished

    Gate: merge a review request
    Scope: <repository>
    Holder: run
    Target: <run>
    Expires: <at most 14 days after that date>
    Ceiling: 10
    Data-paths: db/migrations/, *.sql
    Merge-releases: no
    Approved-by: <approver>, <session>

`Scope:` takes the short names of repositories under `repositories:`. `Ceiling:` is the most merges, and one that was
started and failed counts too. `Data-paths:` names the paths there that hold database migrations or steps on production
data, with a comma between two. A name counts at any depth, and `*` stands for any part of one name. Each has to match a file on the
main branch of one of these repositories, or the entry opens nothing. Add any other path whose change should always wait for
you. Write `none` only when these repositories hold no migrations and no such steps, or when the product holds no
production data yet: a migration then needs no typed yes. Once there is production data, write the paths. An entry lasts at most 14
days, so you answer this anew each time, and no script checks whether the answer is true. `Merge-releases:` says whether a merge there releases to production: only `no` opens
anything. What still needs a typed yes, and what is proved for each merge, is in `core/protocols/gates.md`, "Merging
under a grant". To end the grant, remove its entry on the team's branch.

No grants yet.
