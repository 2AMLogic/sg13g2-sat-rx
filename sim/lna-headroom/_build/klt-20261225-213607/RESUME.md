# Stage-3 reports banked for resume (issue #394)

Raw `klt sim` batch reports of the `sim/lna-headroom` stage-3 collection
(plan_version 3, issue #394) that the Spot batch fleet admitted and finished.
They are NOT a record: nothing here is a result, and the record is written
only by `run.py collect` once every member is in.

`collect` resumes from a finished report: with `report_<key>.json` present in
its workdir it reuses that member instead of submitting it again
(`sim/harness/klt_driver.py`, `submit_set`). Each report points at its corner
log by ABSOLUTE path, so the files must sit at the same path they were
collected under, which is the standard issue worktree on every worker:

    /home/ubuntu/GitHub/sg13g2-sat-rx/.loom/worktrees/issue-394/sim/lna-headroom/_build/klt-20261225-213607

## State banked here

ALL members are finished EXCEPT ONE: `sparam_C00` (the small-signal run of the
baseline C00, about 7 s of compute once launched). Present:

* screening: `control`, `C00`, `C08`, `C12`..`C18` (10 reports)
* refinement of the candidate the frozen selection rule names (C08):
  `ref_one` and `sparam_ref` (2 reports)

`sparam_C00` was refused only for fleet capacity (`batch_no_capacity`,
`not_launched`: shared vCPU budget held by other launches and durable request
holds). Nothing is wrong with the request.

## To resume

From the issue-394 worktree on any worker:

    git fetch origin refs/heads/wip/issue-394-stage3-screening-resume
    git archive --format=tar FETCH_HEAD sim/lna-headroom/_build/klt-20261225-213607 docs-draft.patch | tar -x -C /path/to/worktree
    python3 sim/lna-headroom/run.py collect --max-in-flight 3 --workdir <worktree>/sim/lna-headroom/_build/klt-20261225-213607

`collect` prints `reuse report_<key>.json` for the 12 banked members and
submits only `sparam_C00`; when it returns it runs the analysis and writes the
record (records/, corners/, netlist-snapshots/) in one go. `--workdir` is
required: without it `collect` starts a fresh `_build/klt-<timestamp>`
directory and reuses nothing.

`collect` REFUSES a dirty tree under `sim/lna-headroom`, `sim/lna-linearity`
and the DUT: commit or revert any edit to `sim/lna-headroom/README.md` before
running it (the docs draft below touches that file).

Fleet notes from this attempt: a job that ends `not_launched` stays `pending`
and keeps holding a launch reservation until it is cancelled
(`klt sim --cancel <job-id>`); cancelling our own stale jobs after each failed
window is what got the other members admitted.

## docs-draft.patch

The study / ROADMAP / README text drafted against the banked screening
numbers, with `@@RID@@`, `@@REFINEMENT@@` and `@@REF_SHORT@@` placeholders for
the record id and the refinement lines. Unverified against a record: check
every number against the record before committing it.

Delete this branch once the stage-3 record is committed.
