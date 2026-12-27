# Card proof comment

The one comment put on a card before it is offered for release, filled from the evidence in `sessions/<card>/`. A
person reviews and merges.

## How to fill it

- The four headings below are fixed and in this order. A section with nothing to say says `none` and why.
- Product words, not a change description: paths, function names and build numbers stay in the session record.
- One row in the Proof table per acceptance criterion or scenario. The table carries the length; the text stays short.
- Every claim has its evidence beside it (a log line, a count, a commit id, a picture). A claim with none is left out,
  or listed under Not proven with the reason.
- When the card changes anything a person sees, Proof shows each changed screen, before and after where a before
  exists. A card with no visible change says `No interface change.`
- Not proven is never shortened to save space.
- No email address, account number or secret. Say pass or fail with counts; the reviewer decides. Never call the card
  done or ready to merge: say it waits for a person.

- A worker ends the file with the line `Status: final` once nothing in it will change, and takes the line out before it
  changes the proof again. The controller or the agent's tick posts the proof only with that last line, and leaves the
  line out of the post.
- After a new commit, check that commit and write the proof anew. When nothing it says has changed, add a line that names
  the commit as checked again: a proof from an older commit does not count, whatever its last line.

## Template

    **<card>: <what now works, in product words, and where it was proven>**

    ### What changed
    <two or three lines>

    ### Proof
    | Check | Before | With the change | Evidence |
    | --- | --- | --- | --- |

    ### Not proven
    <what could not be shown and why, or "none">

    ### What a person must do
    - Review and merge: <reference>. Merging <is | is not> the production release (<what the pipeline does on merge>).
    - <any manual step after the merge, or "none">
    - Each line of `sessions/<card>/push-log.md`, if it has any: a push with no passing check, with stubs added, with
      endpoints the record does not name, or with a search for them that did not finish.
