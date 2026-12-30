#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""One-shard Spot `repo-script` driver for the p1 openEMS campaign (issue #110).

Run by 2AMLogic/2am `infra/aws/repo-script-submit.py` from the source root, on
the heavy batch image. The campaign runs in the job tree itself (the source the
fleet staged and verified), so a commit that was never pushed works too. That
tree has only a synthetic git commit; `make_record.py` records RS_COMMIT and
RS_SRC_SHA256 instead.

Order: build probe, bootstrap, runtime probe, cavity smoke, negative
controls, synthetic controls, input hashes, then `run_extraction.sh`. A failing
step before the solve stops the job. Everything to bring back lands in
./campaign-out (the declared job output).

Environment: RS_COMMIT, RS_SRC_SHA256 and RS_SYNTHETIC_HEAD=1 (set by the job
runner; this driver refuses to run without them), P1_THREADS (solver threads,
default 8).
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

OUT = Path("campaign-out").resolve()
SCRATCH = Path("/var/tmp/p1-campaign")
PREFIX = SCRATCH / "prefix"
P1 = Path(__file__).resolve().parents[1]
STEPS = []


def write_job_record(env_extra):
    record = {"schema": "passive-p1/spot-job/1", "commit": os.environ.get("RS_COMMIT", ""),
              "source_sha256": os.environ.get("RS_SRC_SHA256", ""), "steps": STEPS, **env_extra}
    (OUT / "job_record.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")


def step(name, argv, env, ok=(0,), cwd=None):
    """Run one step with its output in logs/<name>.log; exit on an unexpected code."""
    print(f"p1-campaign: {name} ...", flush=True)
    started = time.monotonic()
    with open(OUT / "logs" / f"{name}.log", "wb") as log:
        rc = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, env=env, cwd=cwd).returncode
    STEPS.append({"name": name, "exit_code": rc, "wall_s": round(time.monotonic() - started, 1)})
    print(f"p1-campaign: {name} exit {rc} ({STEPS[-1]['wall_s']}s)", flush=True)
    write_job_record({})
    if rc not in ok:
        sys.stdout.write((OUT / "logs" / f"{name}.log").read_text(errors="replace")[-4000:])
        sys.exit(rc or 1)
    return rc


def capture(argv, env):
    r = subprocess.run(argv, capture_output=True, text=True, env=env)
    return (r.stdout + r.stderr).strip()


def names(directory):
    return {p.name for p in directory.iterdir()} if directory.is_dir() else set()


def main():
    if (os.environ.get("RS_SYNTHETIC_HEAD") != "1" or len(os.environ.get("RS_COMMIT", "")) != 40
            or not os.environ.get("RS_SRC_SHA256")):
        sys.exit("p1-campaign: run as a repo-script job (RS_COMMIT, RS_SRC_SHA256, RS_SYNTHETIC_HEAD)")
    (OUT / "logs").mkdir(parents=True, exist_ok=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    (SCRATCH / "tmp").mkdir(exist_ok=True)
    threads = os.environ.get("P1_THREADS", "8")
    env = dict(os.environ, TMPDIR=str(SCRATCH / "tmp"))

    runner = P1 / "runner"
    step("probe-build", ["bash", str(runner / "probe.sh"), "--build"], env)
    step("bootstrap", ["bash", str(runner / "bootstrap.sh"), "build", str(PREFIX)], env)
    shutil.copy2(PREFIX / "provenance.json", OUT / "provenance.json")

    # the environment after `source activate.sh`, with the campaign's thread count
    dump = subprocess.run(["bash", "-c", '. "$1" && env -0', "bash", str(PREFIX / "activate.sh")],
                          capture_output=True, check=True, env=env).stdout
    env = dict(item.split("=", 1) for item in dump.decode().split("\0") if "=" in item)

    step("probe-runtime", ["bash", str(runner / "probe.sh")], env)
    step("smoke", ["bash", str(runner / "smoke.sh"), "--log-dir", str(SCRATCH / "smoke"),
                   "--work-dir", str(SCRATCH / "smoke-work")], env)
    shutil.copytree(SCRATCH / "smoke", OUT / "smoke", dirs_exist_ok=True)
    step("negative-controls", ["bash", str(runner / "negative_controls.sh")], env)
    step("synthetic-controls", [env["FIT_PYTHON"], str(P1 / "scripts/controls.py"), "all"], env)
    step("input-hashes", ["python3", str(P1 / "scripts/hash_inputs.py"), "--check"], env)

    before = names(P1 / "records"), names(P1 / "solver-artifacts")
    env.update(EM_THREADS=threads, OMP_NUM_THREADS=threads, OPENBLAS_NUM_THREADS=threads)
    # 0 completed, 3 capability unavailable, 4 fit failed: each writes a record
    rc = step("campaign", ["bash", str(P1 / "run_extraction.sh")], env, ok=(0, 3, 4))

    for name in sorted(names(P1 / "records") - before[0]):
        (OUT / "records").mkdir(exist_ok=True)
        shutil.copy2(P1 / "records" / name, OUT / "records" / name)
    for name in sorted(names(P1 / "solver-artifacts") - before[1]):
        shutil.copytree(P1 / "solver-artifacts" / name, OUT / "solver-artifacts" / name)
    shutil.copytree(P1 / "run_log", OUT / "run_log", dirs_exist_ok=True)

    write_job_record({"campaign_exit_code": rc, "threads": int(threads), "versions": {
        "openEMS": capture(["openEMS", "--version"], env),
        "ngspice": capture(["ngspice", "-v"], env),
        "klayout": capture(["klayout", "-v"], env),
        "python_packages": capture([env["OPENEMS_PYTHON"], "-m", "pip", "freeze"], env)}})
    if not names(OUT / "records"):
        sys.exit("p1-campaign: run_extraction.sh produced no record")


if __name__ == "__main__":
    main()
