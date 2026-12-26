"""Run with the KLT client's Python to retry a refused, already staged job.

The CLI's single-job --attach only polls. Use KLT's launch and inventory
primitives for the original ID, then let the regular --attach path collect it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def retry_launch(req: Path, job: str, marker: Path, wait: float | None) -> None:
    from klayout_tools import sim_batch, sim_batch_cancel, sim_batch_observer

    request = json.loads(req.read_text())
    config = sim_batch.resolve_batch_config(
        request, corner_count=1, timeout_s=request["options"]["timeout_s"],
        capacity_wait_flag=wait, for_launch=True)
    fleet = sim_batch._read_fleet_config(config.provision_script)
    if (fleet.get("BATCH_JOB_BUCKET"), fleet.get("BATCH_JOBS_PREFIX")) != (config.bucket, config.jobs_prefix):
        raise RuntimeError("provisioner and job store differ")
    config = sim_batch._submitted_job_config(config, job)

    class AlreadyStarted(Exception):
        pass

    class UnknownAdmission(Exception):
        pass

    def check_admission() -> None:
        # KLT checks status, live inventory (including booting instances),
        # then status again. Repeat at each launch, including after backoff.
        state = sim_batch_cancel.withdrawal_state(config, job, sim_batch._run_subprocess)
        if state in ("launched", "running", "interrupted", "done", "failed", "timeout", "cancelled"):
            raise AlreadyStarted
        if state != "pending":
            raise UnknownAdmission(f"cannot confirm queued-only state for {job}")

    def phase(state: str) -> None:
        # Consume this refusal before dispatch. A crash or lost acknowledgement
        # leaves the marker in place. Only an explicit refusal permits another try.
        if state == "launching":
            marker.touch(exist_ok=False)
        elif state == "launch_refused":
            marker.unlink()

    try:
        with sim_batch_observer.guard_attached_launch(check_admission):
            sim_batch.launch_job(config, job, on_phase=phase)
    except AlreadyStarted:
        pass  # Collect the existing job instead.
    except UnknownAdmission as exc:
        # The guard aborted before the provisioner was called.
        marker.unlink(missing_ok=True)
        raise RuntimeError(str(exc)) from exc


if __name__ == "__main__":
    request, job_id, path, budget = sys.argv[1:]
    retry_launch(Path(request), job_id, Path(path), float(budget) if budget else None)
