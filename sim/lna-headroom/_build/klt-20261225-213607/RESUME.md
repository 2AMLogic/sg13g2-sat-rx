# Stage-3 screening reports banked for resume (issue #394)

Raw `klt sim` batch reports of the `sim/lna-headroom` stage-3 screening
(plan_version 3, issue #394) that the Spot batch fleet admitted and finished
before the collecting step ran out of time. They are NOT a record: nothing
here is a result, and the record is written only by `run.py collect` once
every screening member AND the refinement of the selected candidate are in.

`collect` resumes from a finished report: with `report_<key>.json` present in
its workdir it reuses that member instead of submitting it again
(`sim/harness/klt_driver.py`, `submit_set`). Each report points at its corner
log by ABSOLUTE path, so the files must sit at the same path they were
collected under, which is the standard issue worktree on every worker:

    /home/ubuntu/GitHub/sg13g2-sat-rx/.loom/worktrees/issue-394/sim/lna-headroom/_build/klt-20261225-213607

To resume, from the issue-394 worktree on any worker:

    git fetch origin refs/heads/wip/issue-394-stage3-screening-resume
    git archive --format=tar FETCH_HEAD sim/lna-headroom/_build/klt-20261225-213607 | tar -x -C /path/to/worktree
    python3 sim/lna-headroom/run.py collect --max-in-flight 3 --workdir <worktree>/sim/lna-headroom/_build/klt-20261225-213607

`collect` prints `reuse report_<key>.json` for every banked member and
submits only the missing ones. `--workdir` is required: without it `collect`
starts a fresh `_build/klt-<timestamp>` directory and reuses nothing.

Contents: `report_<key>.json` for each finished member, and under `set/` the
member directory (`report.json`, `hbt_typ_novdd_27C/ngspice.log`,
`batch-receipt.json`) that the report's log path points at. Members that were
refused for fleet capacity (`batch_no_capacity`) or never launched
(`not_launched`) have no report here. Delete this branch once the stage-3
record is committed.
