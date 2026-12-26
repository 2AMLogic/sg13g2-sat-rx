#!/usr/bin/env python3
"""Driver for the lna-linearity bench (issue #57).

    python3 sim/lna-linearity/run.py check-plan
    python3 sim/lna-linearity/run.py controls
    python3 sim/lna-linearity/run.py build [--workdir DIR]
    python3 sim/lna-linearity/run.py collect [--backend batch] [--dry-run]
                                             [--supersedes-new-dut RECORD_ID]
    python3 sim/lna-linearity/run.py verify [RECORD_ID ...]

``check-plan`` verifies, before anything is simulated, that every declared tone
placement is inside the draft band and coherent with the declared window for
every variant. ``controls`` runs the closed-form positive and negative controls
(no simulator). ``build`` writes the klt bodies and requests. ``collect``
submits them (one single-unit request per placement x variant plus the
analytic control) with an EXPLICIT ``--backend batch`` so even a single unit
goes to the Spot batch fleet, never a local loop; a failed submit stops the
collection, writes nothing and does not fall back to a local run. Only after
the controls and the log-integrity gate does it write ONE append-only record
(records/<id>.md, <id>.json, <id>-sweeps.json.gz, corners/<id>/*.log.gz,
netlist-snapshots/<id>/). ``verify`` re-parses the frozen logs of committed
records and fails unless the published verdicts reproduce.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import gzip
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from functools import partial
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
SIM_DIR = BENCH_DIR.parent
REPO_ROOT = SIM_DIR.parent
sys.path.insert(0, str(SIM_DIR))
sys.path.insert(0, str(BENCH_DIR))

import analysis as A  # noqa: E402
import linearity as L  # noqa: E402
from harness import frozen_dut, klt_driver, pdkartifact  # noqa: E402
from harness.provenance import git_out as _git_out, sha256_file  # noqa: E402
from harness.report import RecordExists, allocate_record_id, git_provenance  # noqa: E402

PLAN_PATH = BENCH_DIR / "testbench" / "plan.json"
DUT_PATH = REPO_ROOT / "design" / "netlist" / "lna_stage1.spice"
FIXTURE_PATH = SIM_DIR / "lna-sparam-nf" / "testbench" / "lna_stage1.spice"
SCRATCH = BENCH_DIR / "_build"
RECORDS = BENCH_DIR / "records"
LOGS = BENCH_DIR / "corners"
SNAPS = BENCH_DIR / "netlist-snapshots"
MODEL_FILES = ("cornerHBT.lib", "sg13g2_hbt_mod.lib")
CODE_FILES = ("linearity.py", "analysis.py", "run.py", "testbench/plan.json")

SCOPE = ("nominal-corner (hbt_typ, 27 C, 2.5 V) nonlinear characterization of design/lna_stage1 with IDEAL lossless "
         "L/C matching (placeholder circuit): two-tone IIP3 (spec row 7) and single-tone input P1dB (spec row 8) at "
         "three in-band placements; ratified targets unchanged; not compliance, not an all-corner statement, band "
         "(row 1) still a DRAFT")


def scope(plan: dict) -> str:
    if "points" not in plan:
        return SCOPE
    return (f"nonlinear characterization of design/lna_stage1 with IDEAL lossless L/C matching (placeholder circuit) "
            f"at {len(plan['points'])} declared process/supply/temperature points: two-tone IIP3 (spec row 7) and "
            "single-tone input P1dB (spec row 8) at three in-band placements; ratified targets unchanged; not "
            "compliance, not the full corner cross product, passives ideal, band (row 1) still a DRAFT")


CollectionError = klt_driver.CollectionError
git_out = partial(_git_out, cwd=REPO_ROOT)


# ---------------------------------------------------------------------------
# plan / controls (no simulator)
# ---------------------------------------------------------------------------


def resolve_dut(plan: dict) -> Path:
    """The DUT deck the selected plan declares, located by its pinned sha256.

    Shared plumbing: see :mod:`harness.frozen_dut`. This bench characterizes
    the design tree's own deck: the pin declares WHICH circuit the campaign
    measures. Unlike the headroom/core-variant studies it never re-measures a
    frozen snapshot deck, so in every state this input check accepts,
    :data:`DUT_PATH` is the deck the pin names; a pin that only a record
    snapshot satisfies is itself the mismatch :func:`dut_pin_problems`
    reports (a campaign of a different core is a new declaration, never a
    silent re-point of this bench onto an old circuit).
    """
    return frozen_dut.resolve(DUT_PATH, (plan.get("dut") or {}).get("sha256"), SNAPS)


def dut_pin_problems(plan: dict) -> list[str]:
    """The bench's own DUT-pin input check.

    ``harness.frozen_dut.resolve`` never raises -- on no match it returns the
    declared path unchanged so the study's own input check reports the
    mismatch. This is that check: a plan that pins ``dut.sha256`` refuses
    here, naming the declared path and both hashes, before anything is
    submitted or written. A plan with no pin (the frozen v1/v2 declarations)
    keeps today's behavior.
    """
    want = (plan.get("dut") or {}).get("sha256")
    if not want:
        return []
    rel = DUT_PATH.relative_to(REPO_ROOT).as_posix()
    actual = sha256_file(DUT_PATH)
    if actual == want:
        return []
    resolved = resolve_dut(plan)
    note = ""
    if resolved != DUT_PATH:
        note = (f" (the pin matches only the frozen copy {resolved.relative_to(REPO_ROOT).as_posix()}; "
                "this bench measures the design tree's own deck)")
    return [f"DUT pin mismatch: the plan declares sha256 {want} for {rel}, but the deck at that path hashes to "
            f"{actual}{note}; nothing was submitted or written -- a campaign of a different core is a new declaration "
            "(testbench/plan-v*.json), never a re-point of this one"]


def plan_problems(plan: dict) -> list[str]:
    out = dut_pin_problems(plan) + A.point_problems(plan)
    for pl in plan["placements"]:
        out += L.band_problems(plan, pl)
        for v in L.VARIANTS:
            out += [f"{pl['name']}/{v}: {p}" for p in L.placement_coherence(plan, pl, v)]
    return out


def python_controls(plan: dict) -> dict:
    c = plan["controls"]
    pos = {}
    for kind in ("two", "one"):
        for fl in (1e-8, 1e-6):
            r = L.evaluate_control(plan, kind, L.synthetic_rows(plan, c["a1"], c["a3"], fl, kind=kind), c["a1"], c["a3"])
            pos[f"{kind}_floor_{fl:g}V"] = {k: r[k] for k in ("expected_dbm", "expected_gain_db", "error_db", "gain_error_db", "tol_db", "pass")}
    neg = L.negative_controls(plan)
    return {"positive": pos, "negative": neg,
            "pass": all(v["pass"] for v in pos.values()) and all(n["rejected"] for n in neg)}


def cmd_check_plan(args) -> int:
    plan = L.load_plan(PLAN_PATH)
    probs = plan_problems(plan)
    for p in probs:
        print("FAIL:", p, file=sys.stderr)
    if probs:
        return 1
    print(f"plan ok: {len(plan['placements'])} placements x {len(L.VARIANTS)} variants coherent and in band; "
          f"{len(L.sweep_pins(plan, 'two'))} two-tone and {len(L.sweep_pins(plan, 'one'))} single-tone sweep powers; "
          f"{len(A.plan_points(plan))} PVT point(s), {len(A.request_keys(plan))} requests")
    return 0


def cmd_controls(args) -> int:
    plan = L.load_plan(PLAN_PATH)
    res = python_controls(plan)
    for n in res["negative"]:
        print(("rejected " if n["rejected"] else "ACCEPTED ") + n["name"] + ": " + n["observed"])
    for k, v in res["positive"].items():
        print(("pass " if v["pass"] else "FAIL ") + k + f": error {v['error_db']:.4f} dB, gain error {v['gain_error_db']:.4f} dB")
    return 0 if res["pass"] else 1


# ---------------------------------------------------------------------------
# bodies and requests
# ---------------------------------------------------------------------------


def body_for_key(plan: dict, key: str, dut_text: str, campaign_id: str | None = None) -> str:
    runs = A.runs_for_key(plan, key)
    who, kind = A.split_key(key)
    if who == A.CONTROL:
        c = plan["controls"]
        circuit = L.control_circuit(c["a1"], c["a3"])
    else:
        circuit = L.dut_circuit(dut_text, A.point_of_key(plan, key)["vdd_v"])
    circuit += "\n" + L.options_line(plan, kind)
    title = f"lna-linearity {key}"
    if campaign_id:
        title += f" campaign {campaign_id}"
    return L.body_for_runs(title, circuit, runs)


def klt_request(plan: dict, body_name: str, backend: str, args, key: str = "control_two") -> dict:
    n = A.point_of_key(plan, key)
    return klt_driver.klt_request(body_name, [n["process"]], [float(n["temperature_c"])], backend, args.timeout_s,
                                  sentinel_name="lin_sentinel_v", sentinel_node="v(p2)",
                                  stage_models=not args.no_stage_models, runner_version_check=args.runner_version_check)


@contextmanager
def lock_workdir(work: Path):
    """Keep one collector in the workdir, including any still-running KLT child."""
    work.mkdir(parents=True, exist_ok=True)
    with (work / ".collect.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise CollectionError(f"{work} is in use by another linearity build or collection") from exc
        # Closing releases the lock when the last holder (parent or child) exits.
        yield lock.fileno()


def prepare_campaign(plan: dict, work: Path, backend: str, args) -> str | None:
    """Keep one execution identity on resume. Each multi-point deck carries it in a SPICE comment."""
    marker = work / "campaign.json"
    if "points" not in plan:
        if marker.exists():
            raise CollectionError(f"{work} belongs to a multi-point campaign. Start in a new workdir.")
        return None  # retain the exact decks of the historical single-point plans
    # Cached members keep their original request settings when their inputs are frozen.
    request = klt_request(plan, "body_control_two.spice", backend, args)
    if not marker.exists():
        if has_submissions(work):
            raise CollectionError(f"{work} has submissions or reports with no campaign identity. "
                                  "Start in a new workdir.")
        staged = marker.with_suffix(".tmp")
        staged.write_text(json.dumps({"id": uuid.uuid4().hex, "plan": plan, "control_request": request},
                                     indent=2) + "\n")
        staged.replace(marker)
    try:
        saved = json.loads(marker.read_text())
    except ValueError as exc:
        raise CollectionError(f"Unreadable campaign identity in {marker}: {exc}") from exc
    if isinstance(saved, dict) and saved.get("plan") == plan and saved.get("control_request") == request:
        campaign_id = saved.get("id")
        if isinstance(campaign_id, str) and re.fullmatch(r"[0-9a-f]{32}", campaign_id):
            return campaign_id
    raise CollectionError(f"{marker} is invalid or belongs to different campaign inputs. Start in a new workdir.")


def has_submissions(work: Path) -> bool:
    """Has anything been launched (or collected) from this workdir?"""
    return ((work / "set").exists() or (work / klt_driver.SUBMITTED_INPUTS).exists()
            or any(work.glob("out_*")) or any(work.glob("report_*.json")))


def write_requests(plan: dict, work: Path, backend: str, args) -> dict[str, Path]:
    """Write every deck and request. Inputs of a workdir with submissions are never rewritten
    differently: a live job's report is attributed to whatever these files hold."""
    campaign_id = prepare_campaign(plan, work, backend, args)
    dut_text = DUT_PATH.read_text()
    reqs, files = {}, {}
    saved = klt_driver.submitted_inputs(work)
    for key in A.request_keys(plan):
        body = work / f"body_{key}.spice"
        files[body] = body_for_key(plan, key, dut_text, campaign_id)
        req = work / f"request_{key}.json"
        if (req.name in saved) != (body.name in saved):
            raise CollectionError(f"incomplete submitted digests for {key} in {work}")
        files[req] = json.dumps(klt_request(plan, body.name, backend, args, key), indent=2) + "\n"
        reqs[key] = req
    # Check the whole campaign before restoring anything. A missing file can
    # still be bound to a job, even if its point is omitted on this retry.
    frozen = has_submissions(work)
    writes = {}
    changed = []
    for path, content in files.items():
        data = content.encode()
        existing = path.read_bytes() if path.is_file() else None
        if ((frozen and existing is not None and existing != data)
                or (path.name in saved and saved[path.name] != hashlib.sha256(data).hexdigest())):
            changed.append(path.name)
        elif existing != data:
            writes[path] = data
    if changed:
        raise CollectionError(f"{work} has submissions, and {', '.join(sorted(changed))} would change. "
                              "Start in a new workdir.")
    if writes:
        with tempfile.TemporaryDirectory(dir=work) as staging:
            for path, data in writes.items():
                staged = Path(staging) / path.name
                staged.write_bytes(data)
                staged.replace(path)
    return reqs


def submit_all(plan: dict, reqs: dict[str, Path], work: Path, backend: str, args, *,
               lock_fd: int | None = None) -> dict[str, Path]:
    """Every request on an explicit backend; complete reports are reused (resume). One ``klt sim``
    per request by default; on ``batch``, ``--max-in-flight N`` (N > 1) submits them as one set with
    N members at once. Any failure raises: there is no local fallback."""
    if "points" in plan:
        client = klt_driver.klt_client_version(args.klt_cmd).removeprefix("klt ")
        problem = klt_driver.log_retention_client_problem(client)
        if problem:
            raise CollectionError(problem)
    _, reference_jobs = nominal_reference(plan)

    def validate(key: str, path: Path) -> None:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            raise CollectionError(f"{key}: cannot read {path}: {exc}") from exc
        problems = _execution_problems(plan, key, data, work / f"body_{key}.spice", backend, reference_jobs)
        if problems:
            raise CollectionError(f"{path}: {'; '.join(problems)}")
        try:
            klt_driver.require_retained_log(data, check_client="points" in plan)
        except CollectionError as exc:
            raise type(exc)(f"{path}: {exc}") from exc
        text = klt_driver.read_corner_log(data["corners"][0], path)
        _, problems = A.summaries_for_key(plan, key, text)
        if problems:
            raise klt_driver.CornerLogError(f"{path}: {problems[0]}")

    if backend == "batch" and args.max_in_flight > 1:
        return klt_driver.submit_set(list(reqs.items()), work, klt_cmd=args.klt_cmd, max_in_flight=args.max_in_flight,
                                     capacity_retries=args.capacity_retries,
                                     wait_for_capacity=args.wait_for_capacity, validate_report=validate,
                                     lock_fd=lock_fd)
    done = klt_driver.cached_reports(list(reqs.items()), work, recover_batch=backend == "batch",
                                     klt_cmd=args.klt_cmd, validate_report=validate, lock_fd=lock_fd,
                                     wait_for_capacity=args.wait_for_capacity)
    for key, req in reqs.items():
        if key in done:
            continue
        pending = work / f"report_{key}.pending.json"
        klt_driver.submit_request(req, pending, key, backend, args.klt_cmd, work,
                                  wait_for_capacity=args.wait_for_capacity, reuse_existing=False,
                                  lock_fd=lock_fd)
        klt_driver.validate_for_promotion(work, key, pending, validate)
        done[key] = pending.replace(work / f"report_{key}.json")
    return done


read_unit = klt_driver.read_unit


def cmd_build(args) -> int:
    plan = L.load_plan(PLAN_PATH)
    probs = plan_problems(plan)
    if probs:
        print("\n".join(probs), file=sys.stderr)
        return 1
    work = Path(args.workdir or SCRATCH / "build").resolve()
    with lock_workdir(work):
        reqs = write_requests(plan, work, args.backend, args)
    print(f"wrote {len(reqs)} bodies/requests under {work}")
    return 0


# ---------------------------------------------------------------------------
# provenance
# ---------------------------------------------------------------------------


def dirty_code() -> list[str]:
    st = git_out("status", "--porcelain", "--", "sim/lna-linearity", "design/netlist/lna_stage1.spice")
    return [ln for ln in st.splitlines() if "_build" not in ln]


def plan_provenance() -> dict:
    rel = PLAN_PATH.relative_to(REPO_ROOT).as_posix()
    return {"file": rel, "sha256": sha256_file(PLAN_PATH), "commit": git_out("log", "-1", "--format=%H", "--", rel),
            "dirty": bool(dirty_code())}


def dut_identity() -> dict:
    text = DUT_PATH.read_text()
    rel = DUT_PATH.relative_to(REPO_ROOT).as_posix()
    return {"file": rel, "sha256": sha256_file(DUT_PATH), "last_commit": git_out("log", "-1", "--format=%H", "--", rel),
            "export_header": [ln for ln in text.splitlines() if ln.startswith("* tools:")][:1],
            "fixture_embeds_verbatim": text.strip() in FIXTURE_PATH.read_text() if FIXTURE_PATH.is_file() else False,
            "matching": "IDEAL lossless L/C (Cshunt, Lin, Lfeed, Cm); no PDK inductor model exists"}


# ---------------------------------------------------------------------------
# record
# ---------------------------------------------------------------------------


def _f(x, fmt="{:.2f}") -> str:
    return "n/a" if x is None or isinstance(x, str) else fmt.format(x)


def supersedes_note(supersedes: str) -> str:
    """The record-note for the ``--supersedes-new-dut`` branch, mirroring sim/lna-sparam-nf/run.py's
    NEW-CORE-REVISION note: same bench and method, new core revision of the DUT -- the circuit
    changed, not the method, and the superseded record stays valid for the earlier core."""
    if supersedes:
        return (f"NEW-CORE-REVISION RECORD (issue #273): this record runs the SAME bench and method on a NEW core "
                f"revision of the DUT (design/netlist/lna_stage1.spice) and supersedes {supersedes} for that reason "
                "-- the circuit changed, not the method. The superseded record stays valid as evidence for the "
                "earlier (pre-#79) core; no existing record is edited or deleted.")
    return ("This record supersedes NOTHING: no new core revision was declared, so the earlier lna-linearity "
            "records stay the latest word on their own circuits and are untouched.")


def render_md(rid: str, status: str, rec: dict) -> str:
    plan = rec["plan_declaration"]
    ctl = rec["controls"]
    lines = [
        f"# lna-linearity record {rid}",
        "",
        f"- **Status: {status}**",
        f"- **Experiment**: lna-linearity (issue #57)",
        f"- **Started (UTC)**: {rec['started_utc']}",
        "",
        f"**Claim**: {scope(plan)}. The DUT is design/lna_stage1 (one cascode stage) with IDEAL lossless L/C matching, a "
        "placeholder circuit: no loss, Q or layout parasitic is represented. Nothing here relaxes a ratified target; a failing, "
        "unavailable, bounded or unconverged outcome is published as such.",
        "",
        "**Spec rows**: row 7 (LNA IIP3, target >= -15 dBm) and row 8 (LNA input P1dB, target >= -25 dBm), both referred "
        "to per-tone / single-tone AVAILABLE source power at the 50 ohm port.",
        "",
        f"**Supersedes**: {rec['supersedes'] or 'nothing (no new core revision declared)'}",
        supersedes_note(rec["supersedes"]),
        "",
        "## Declaration",
        f"- Plan: `{rec['plan']['file']}` sha256 `{rec['plan']['sha256']}`, declared at commit `{rec['plan']['commit']}` "
        f"(dirty: {str(rec['plan']['dirty']).lower()}). The plan was committed before this collection.",
        corner_line(plan),
        f"- Sweep (per-tone available power): two-tone {plan['sweep']['two']['start_dbm']:g} to {plan['sweep']['two']['stop_dbm']:g} dBm "
        f"in {plan['sweep']['two']['step_db']:g} dB steps ({len(L.sweep_pins(plan, 'two'))} points); single-tone "
        f"{plan['sweep']['one']['start_dbm']:g} to {plan['sweep']['one']['stop_dbm']:g} dBm in {plan['sweep']['one']['step_db']:g} dB steps "
        f"({len(L.sweep_pins(plan, 'one'))} points). Solver options: two-tone {plan['numerics']['two']}, single-tone {plan['numerics']['one']}.",
        f"- Time: step {plan['time']['step_s']:.3g} s, settling discard {plan['time']['settle_discard_s']:.3g} s, window "
        f"{plan['time']['window_s']:.3g} s (FFT bin spacing {1 / plan['time']['window_s']:.3g} Hz, rectangular, exactly coherent), "
        f"raised-cosine source ramp {plan['time']['ramp_s']:.3g} s, "
        "retained samples taken from a uniform `linearize` grid.",
        "- Ports: Thevenin 50 ohm source (available power Vs^2/(8 Z0) per tone), 50 ohm load; delivered power V^2/(2 Z0).",
        "- Numerical floor: larger of the delivered powers at two coherent bins carrying no product "
        "(2f1-f2 minus 50 MHz, 2f2-f1 plus 50 MHz; single tone: f0 -/+ 50 MHz), per run.",
        f"- Operating limits (spec row 17 + card box), instantaneous over the window: V_CE <= {plan['extraction']['operating_limits']['vce_max_v']} V, "
        f"V_CE in {plan['extraction']['operating_limits']['vce_window_v']}, V_BE in {plan['extraction']['operating_limits']['vbe_window_v']}; "
        + (current_line(plan) if L.current_cfg(plan) else
           "the card Ic box is not monitored. ")
        + "Points breaking a limit are classified and excluded, never fitted through.",
        "",
        "## DUT identity",
        f"- `{rec['dut']['file']}` sha256 `{rec['dut']['sha256']}`, last changed at commit `{rec['dut']['last_commit']}`; "
        f"{rec['dut']['export_header'][0] if rec['dut']['export_header'] else ''}",
        f"- Embedded verbatim in the sim/lna-sparam-nf fixture: {str(rec['dut']['fixture_embeds_verbatim']).lower()}. "
        f"Matching: {rec['dut']['matching']}.",
        "",
        "## Controls",
        f"- Python analytic controls (positive + negative, no simulator): {'PASS' if rec['python_controls']['pass'] else 'FAIL'} "
        f"({len(rec['python_controls']['negative'])} negative controls, all rejected: "
        f"{str(all(n['rejected'] for n in rec['python_controls']['negative'])).lower()}).",
    ]
    for n in rec["python_controls"]["negative"]:
        lines.append(f"  - {'rejected' if n['rejected'] else 'ACCEPTED'} `{n['name']}`: {n['fault']} -> {n['observed']}")
    nc = ctl
    lines += [
        f"- ngspice analytic control (memoryless cubic a1={nc['a1']:g}, a3={nc['a3']:g} between the same 50 ohm terminations, "
        f"the identical generated block and extractor, klt batch): {'PASS' if nc['pass'] else 'FAIL'}",
    ]
    for kind, ev in nc["evaluations"].items():
        name = "two-tone IIP3" if kind == "two" else "single-tone P1dB"
        lines.append(f"  - {name}: expected {ev['expected_dbm']:.3f} dBm, "
                     f"{'got ' + format(ev['expected_dbm'] + ev['error_db'], '.3f') + ' dBm (error ' + format(ev['error_db'], '+.3f') + ' dB, tol ' + str(ev['tol_db']) + ')' if ev['error_db'] is not None else 'estimator ' + ev['result']['status']}; "
                     f"small-signal gain expected {ev['expected_gain_db']:.3f} dB, error "
                     f"{_f(ev['gain_error_db'], '{:+.3f}')} dB (tol {ev['gain_tol_db']})")
    lines += ["", "## Results (base sweep; converged = both refinements agree)"]
    for name, pe in rec["placements"].items():
        fr = pe["frequencies_hz"]
        lines += ["", f"### Placement `{name}`: tones {fr['f1'] / 1e9:.3f} / {fr['f2'] / 1e9:.3f} GHz "
                      f"(IM3 {fr['im3l'] / 1e9:.3f} / {fr['im3h'] / 1e9:.3f} GHz), single tone {fr['f0'] / 1e9:.3f} GHz"]
        for kind, label in (("iip3", "IIP3 (two-tone)"), ("p1db", "P1dB (single-tone input-referred)")):
            fin = pe["final"][kind]
            res = pe["results"][kind]
            a = fin["assessment"]
            lines.append(f"- **{label}: {fin['status']}** (converged: {str(fin['converged']).lower()}; target verdict: "
                         f"**{a['verdict']}** against {a['target_dbm']:g} dBm, unchanged)")
            if kind == "iip3":
                for side, s in (res.get("sidebands") or {}).items():
                    if s["status"] == "ok":
                        lines.append(f"  - {side} sideband: interval {s['interval_dbm'][0]:g}..{s['interval_dbm'][1]:g} dBm "
                                     f"({s['n_points']} points), slopes {s['slope_fund']:.3f}/{s['slope_im3']:.3f}, residuals "
                                     f"{s['residual_fund_db']:.3f}/{s['residual_im3_db']:.3f} dB, IIP3 {s['iip3_dbm']:.2f} dBm "
                                     f"(free-slope intersection {s['iip3_free_slope_dbm']:.2f} dBm), extrapolated "
                                     f"{s['extrapolation_db']:.1f} dB above the highest fitted power; small-signal gain "
                                     f"{s['baseline']['gain_db']:.2f} dB")
                    else:
                        lines.append(f"  - {side} sideband: unavailable: {s['reason']}")
                if res["status"] == "ok":
                    lines.append(f"  - reported IIP3 (lower sideband estimate): **{res['iip3_dbm']:.2f} dBm**, sideband spread "
                                 f"{res['sideband_spread_db']:.2f} dB")
                else:
                    lines.append(f"  - unavailable: {res['reason']}")
            else:
                if res["status"] == "ok":
                    b = res["bracket"]
                    lines.append(f"  - baseline gain {res['baseline']['gain_db']:.2f} dB (steps {res['baseline']['pin_dbm']}, spread "
                                 f"{res['baseline']['spread_db']:.3f} dB); bracket {b['pin_dbm'][0]:g}..{b['pin_dbm'][1]:g} dBm, "
                                 f"drops {b['drop_db'][0]:.3f}..{b['drop_db'][1]:.3f} dB; input P1dB **{res['p1db_in_dbm']:.2f} dBm**, "
                                 f"output {res['p1db_out_dbm']:.2f} dBm")
                elif res["status"] == "bounded":
                    lines.append(f"  - baseline gain {res['baseline']['gain_db']:.2f} dB; P1dB > {res['p1db_in_dbm_gt']:g} dBm "
                                 f"(lower bound only): {res['reason']}")
                else:
                    lines.append(f"  - {res['reason']}")
            for c in pe["convergence"][kind]:
                est = c["estimator"]
                lines.append(f"  - convergence `{c['variant']}`: {'PASS' if c['ok'] else 'FAIL'}; estimator "
                             f"{est['base_status']}->{est['other_status']}, delta {_f(est.get('delta_db'), '{:+.3f}')} dB "
                             f"(tol {est['tol_db']}); max fundamental delta "
                             f"{max([v['max_abs_delta_db'] for v in c['pointwise_fundamental'].values()] or [0]):.3f} dB, max IM3 delta "
                             f"{max([v['max_abs_delta_db'] for v in c['pointwise_im3'].values()] or [0]):.3f} dB over the points used"
                             + (f" -- {est['reason']}" if est.get("reason") and not c["ok"] else ""))
        ur = pe["unrestricted_reference"]
        lines.append(f"- {ur['label']}: IIP3 {ur['iip3']['status']}"
                     + (f" {ur['iip3']['iip3_dbm']:.2f} dBm" if ur["iip3"]["status"] == "ok" else "")
                     + f"; P1dB {ur['p1db']['status']}"
                     + (f" {ur['p1db']['p1db_in_dbm']:.2f} dBm" if ur["p1db"]["status"] == "ok" else
                        f" (> {ur['p1db'].get('p1db_in_dbm_gt', float('nan')):g} dBm)" if ur["p1db"]["status"] == "bounded" else ""))
        fl = pe["first_limit_violation"]
        for k, label in (("two_tone", "two-tone"), ("single_tone", "single-tone")):
            v = fl[k]
            lines.append(f"- first swept power outside the DUT operating limits, {label}: "
                         + (f"{v['pin_dbm']:g} dBm ({'; '.join(v['violations'])})" if v else "none in the sweep"))
        lines += ["", "Rejected / excluded sweep points (base sweep):"]
        any_ex = False
        for kind, label in (("iip3", "two-tone"), ("p1db", "single-tone")):
            res = pe["results"][kind]
            groups = [("", res.get("excluded_points") or {})] if kind == "p1db" else \
                [(f"{s} sideband ", (v.get("excluded_points") or {})) for s, v in (res.get("sidebands") or {}).items()]
            for tag, ex in groups:
                for pin, why in ex.items():
                    any_ex = True
                    lines.append(f"  - {label} {tag}{pin} dBm: {why}")
        if not any_ex:
            lines.append("  - none")
    lines += ["", "## Rows 7 and 8"]
    for row, r in rec["rows"].items():
        lines.append(f"- row {row} ({'IIP3' if r['kind'] == 'iip3' else 'input P1dB'}, target >= {r['target_dbm']:g} dBm, unchanged): "
                     f"worst placement verdict **{r['worst_verdict']}**; "
                     + ", ".join(f"{n}: {v['status']}/{v['verdict']}" for n, v in r["per_placement"].items()))
    if "points" in plan:
        lines.append("- The two row lines above are the NOMINAL point. Worst declared point per quantity follows. "
                     "All passives (matching L/C and resistors) are ideal and have no corner: these figures are "
                     "placeholder-circuit evidence and are not recorded as measured compliance for rows 7 or 8.")
        lines += worst_lines(rec["worst"])
        lines += repeat_lines(rec.get("nominal_repeat"))
        lines += point_lines(rec)
    else:
        lines.append("- The DUT has ideal matching and is evaluated at one corner: these figures are placeholder-circuit, "
                     "nominal-corner evidence and are not recorded as measured compliance for rows 7 or 8.")
    lines += [
        "",
        "## Provenance and raw artifacts",
        f"- Git: commit `{rec['environment']['git']['commit']}` (dirty: {str(rec['environment']['git']['dirty']).lower()}), "
        f"record minted by `python3 sim/lna-linearity/run.py collect`.",
        f"- Client: `{rec['environment']['klt_client']}`; PDK artifact pin sha256 `{rec['environment']['pdk_artifact_sha256']}`.",
    ]
    for r in rec["klt_requests"]:
        lines.append(f"- request `{r['key']}`: backend {r['backend']}, status {r['status']}, engine {r['engine']} {r['engine_version']}, "
                     f"models_lib_sha256 `{r['models_lib_sha256']}`, remote {json.dumps(r['remote'], sort_keys=True)}")
    lines += [
        f"- Raw logs: `corners/{rid}/<request>.log.gz`; frozen plan, DUT, bodies, requests and reports: "
        f"`netlist-snapshots/{rid}/`; complete sweeps (every point, both kinds, all variants): `records/{rid}-sweeps.json.gz`. "
        "Re-derive every verdict with `python3 sim/lna-linearity/run.py verify`.",
        "",
    ]
    return "\n".join(lines)


def corner_text(c: dict) -> str:
    return f"{c['process']}, {c['temperature_c']:g} C, {c['vdd_v']:g} V"


def corner_line(plan: dict) -> str:
    if "points" not in plan:
        return f"- Corner: {corner_text(plan['nominal'])} (nominal only; linearity corner dependence is not established here)."
    return ("- Points: " + "; ".join(f"`{p['name']}` = {corner_text(p)}" for p in plan["points"]) + ". "
            + plan.get("points_note", ""))


def worst_lines(worst: dict) -> list[str]:
    out = ["", "### Worst declared point per quantity"]
    for kind, label in (("iip3", "IIP3"), ("p1db", "input P1dB")):
        w = worst[kind]
        v, b = w["lowest_value"], w["lowest_bound"]
        parts = [f"lowest converged value {v['value_dbm']:.2f} dBm at `{v['point']}` / `{v['placement']}` ({v['verdict']})"
                 if v else "no converged value at any point"]
        if b:
            parts.append(f"lowest one-sided bound > {b['greater_than_dbm']:g} dBm at `{b['point']}` / `{b['placement']}` "
                         "(a bound, not a value)")
        parts.append(f"{w['n_values']} values, {w['n_bounds']} bounds, {len(w['without_number'])} without a number")
        if w["not_collected"]:
            parts.append("not collected: " + ", ".join(w["not_collected"]))
        out.append(f"- {label}: " + "; ".join(parts) + f"; worst verdict **{w['worst_verdict']}**")
    return out


def repeat_lines(rep: dict | None) -> list[str]:
    if not rep:
        return []
    out = ["", f"### Nominal repeat against {rep['record']}",
           f"- Agreement within the convergence tolerances: {str(rep['agrees']).lower()}"]
    for name, row in rep["placements"].items():
        out.append(f"- `{name}`: " + "; ".join(
            f"{kind} {r['reference_status']}->{r['status']}, delta {_f(r['delta_db'], '{:+.4f}')} dB (tol {r['tol_db']})"
            for kind, r in row.items()))
    return out


def point_cell(entry: dict, kind: str) -> str:
    fin, res = entry["final"][kind], entry["results"][kind]
    if fin["status"] == "ok":
        v = res["iip3_dbm" if kind == "iip3" else "p1db_in_dbm"]
        return f"{v:.2f} dBm, ok, {fin['assessment']['verdict']}"
    if fin["status"] == "bounded":
        return f"> {res['p1db_in_dbm_gt']:g} dBm, bounded, {fin['assessment']['verdict']}"
    if fin["status"] == "unconverged":
        return "unconverged (" + "; ".join(c["estimator"].get("reason") or "pointwise deltas over tolerance"
                                           for c in entry["convergence"][kind] if not c["ok"]) + ")"
    return f"unavailable ({res.get('reason')})"


def point_lines(rec: dict) -> list[str]:
    out = []
    for name, pt in rec["points"].items():
        out += ["", f"### Point `{name}`: {corner_text(pt['corner'])}"]
        if "not_collected" in pt:
            out.append(f"- NOT COLLECTED: {pt['not_collected']}")
            continue
        out += ["| placement | IIP3 | input P1dB | first out-of-limit power (two-tone / single-tone) |", "|---|---|---|---|"]
        for pl, e in pt["placements"].items():
            fl = e["first_limit_violation"]
            lim = " / ".join(f"{v['pin_dbm']:g} dBm ({'; '.join(v['violations'])})" if v else "none"
                             for v in (fl["two_tone"], fl["single_tone"]))
            out.append(f"| {pl} | {point_cell(e, 'iip3')} | {point_cell(e, 'p1db')} | {lim} |")
    return out


def current_line(plan: dict) -> str:
    c = L.current_cfg(plan)
    return (f"collector current monitored per device (signed, A and fraction of I_C/({c['box_a_per_nx'] * 1e3:g} mA x Nx)); "
            f"card-box applicability to transient terminal current: {c['applicability'].upper()}"
            + ("; ENFORCED. " if c.get("enforce") else
               "; extrema are published and flagged, the envelope is NOT claimed complete, over-box points are not excluded on that basis. ")
            + "Missing or non-finite diagnostics reject the point. ")


def collect(args) -> int:
    plan = L.load_plan(PLAN_PATH)
    probs = plan_problems(plan)
    if probs:
        print("\n".join(probs), file=sys.stderr)
        return 1
    dirty = dirty_code()
    if dirty and not args.dry_run and not args.allow_dirty:
        print("refusing to collect with uncommitted changes in sim/lna-linearity or the DUT (the plan and code must be "
              "committed before the collection):\n" + "\n".join(dirty), file=sys.stderr)
        return 1
    pyc = python_controls(plan)
    if not pyc["pass"]:
        print("python controls failed; no collection", file=sys.stderr)
        return 1
    started = _dt.datetime.now(_dt.timezone.utc)
    work = Path(args.workdir or SCRATCH / f"klt-{started.strftime('%Y%m%d-%H%M%S')}").resolve()
    if "points" in plan and (args.backend != "batch" or args.no_stage_models):
        print("multi-point collection requires batch jobs with staged models", file=sys.stderr)
        return 1
    with lock_workdir(work) as lock_fd:
        return _collect_in_workdir(plan, work, pyc, started, args, lock_fd)


def _collect_in_workdir(plan, work, pyc, started, args, lock_fd) -> int:
    reqs = write_requests(plan, work, args.backend, args)
    omitted = omitted_points(args)
    bad = [n for n, why in omitted.items() if not why or n not in [p["name"] for p in A.plan_points(plan)[1:]]]
    if bad:
        print(f"--omit-point needs NAME=REASON for a declared off-nominal point: {bad}", file=sys.stderr)
        return 1
    reqs = {k: reqs[k] for k in A.request_keys(plan, omitted)}
    if args.dry_run:
        print(f"--dry-run: {len(reqs)} requests written under {work}; nothing submitted")
        return 0
    if "points" in plan:
        digest = sha256_file(SIM_DIR / "pdk-artifact.json")
        problem = pdkartifact.committed_pin_problem(REPO_ROOT, git_out("rev-parse", "HEAD"), digest)
        if problem:
            print(f"collect: {problem}", file=sys.stderr)
            return 1
    pdk = klt_driver.find_pdk_or_exit(SIM_DIR, require_artifact=True)
    texts, reports = {}, {}
    try:
        for key, rep in submit_all(plan, reqs, work, args.backend, args, lock_fd=lock_fd).items():
            data, text = read_unit(rep)
            texts[key] = text
            reports[key] = data
    except CollectionError as exc:
        print(f"collect: {exc}\ncollect: NO record written, no local fallback. Requests/bodies kept under {work}", file=sys.stderr)
        return 1
    return finalize(plan, work, reqs, texts, reports, pyc, pdk, started, args)


def omitted_points(args) -> dict[str, str]:
    """``--omit-point NAME=REASON`` -> {name: reason}."""
    pairs = (x.partition("=") for x in getattr(args, "omit_point", None) or [])
    return {name: reason.strip() for name, _, reason in pairs}


def _execution_problems(plan: dict, key: str, report: dict, body: Path, backend: str,
                        reference_jobs: set[str], pin_dir: Path | None = None) -> list[str]:
    """Require a passing execution of this deck at this point, independent of the reference run.

    *pin_dir* holds the model pin to judge the job against: the active one (default) at
    collection, the record's frozen copy at verification, so a later pin update is harmless."""
    if not isinstance(report, dict):
        return [f"{key}: report must be an object"]
    env = report.get("environment")
    digest = env.get("netlist_sha256") if isinstance(env, dict) else None
    problems = []
    if digest != sha256_file(body):
        problems.append(f"{key}: report netlist_sha256 does not match {body.name}")
    if report.get("status") != "pass":
        problems.append(f"{key}: report status {report.get('status')!r}, expected 'pass'")
    corners = report.get("corners")
    if not (isinstance(corners, list) and len(corners) == 1 and isinstance(corners[0], dict)):
        return problems + [f"{key}: report must have exactly one corner"]
    corner = corners[0]
    if corner.get("status") != "pass":
        problems.append(f"{key}: corner status {corner.get('status')!r}, expected 'pass'")
    remote = env.get("remote") if isinstance(env, dict) else None
    job = remote.get("job_id") if isinstance(remote, dict) else None
    if isinstance(job, str) and job in reference_jobs:
        problems.append(f"{key}: job {job} belongs to the nominal reference {plan['nominal_repeat_of']}")
    if backend == "batch" and not (isinstance(job, str) and job.strip()):
        problems.append(f"{key}: batch report lacks a job ID")
    if "points" in plan:
        if backend != "batch":
            problems.append(f"{key}: multi-point evidence requires the batch backend")
        models = pdkartifact.verify_job_models(env, pin_dir or SIM_DIR)
        problems.extend(f"{key}: {problem}" for problem in models.problems)
        want = A.point_of_key(plan, key)
        if corner.get("process") != want["process"] or corner.get("temperature_c") != want["temperature_c"]:
            problems.append(f"{key}: report corner differs from declared {want['process']}, {want['temperature_c']:g} C")
    return problems


def report_problems(plan: dict, key: str, report: dict, body: Path, backend: str,
                    reference_jobs: set[str], pin_dir: Path | None = None) -> list[str]:
    problems = _execution_problems(plan, key, report, body, backend, reference_jobs, pin_dir)
    if not problems:
        try:
            klt_driver.require_retained_log(report, check_client="points" in plan)
        except CollectionError as exc:
            problems.append(f"{key}: {exc}")
    return problems


def nominal_reference(plan: dict) -> tuple[dict | None, set[str]]:
    """The earlier placements for comparison and the jobs ineligible for reuse."""
    ref = plan.get("nominal_repeat_of")
    if not ref:
        return None, set()
    record = json.loads((BENCH_DIR / "records" / f"{ref}.json").read_text())
    jobs = {req["remote"]["job_id"] for req in record["klt_requests"] if req["backend"] == "batch"}
    return record["placements"], jobs


def request_summary(key: str, report: dict, backend: str) -> dict:
    env = report.get("environment") or {}
    return {"key": key, "backend": backend, "status": report.get("status"), "engine": env.get("engine"),
            "engine_version": env.get("engine_version"), "models_lib_sha256": env.get("models_lib_sha256"),
            "netlist_sha256": env.get("netlist_sha256"), "remote": env.get("remote"),
            "klt_version": (report.get("provenance") or {}).get("klt_version")}


def pop_sweeps(res: dict) -> dict:
    """Move every sweep out of the analysis result into the sidecar mapping (nominal under the
    placement name, other points under ``<point>.<placement>``)."""
    sweeps = {n: p.pop("sweeps") for n, p in res["placements"].items()}
    for name, pt in (res.get("points") or {}).items():
        sweeps.update({f"{name}.{n}": p.pop("sweeps") for n, p in (pt.get("placements") or {}).items()})
    return sweeps


def host_ngspice_version() -> list[str]:
    """Collect-time provenance only: the ngspice on the collecting host's PATH, if any.

    The simulations themselves ran on the klt backend, whose engine version is recorded per
    request (``klt_requests[].engine_version``). Nothing downstream re-derives or checks this
    field, so a host without ngspice records that fact instead of failing; ``verify`` never
    needs a simulator binary.
    """
    exe = shutil.which("ngspice")
    if exe is None:
        return ["ngspice not found on the collecting host's PATH"]
    return subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.splitlines()[1:2]


def finalize(plan, work, reqs, texts, reports, pyc, pdk, started, args) -> int:
    omitted = omitted_points(args)
    pin = (SIM_DIR / "pdk-artifact.json").read_bytes()  # frozen with the record
    pin_digest = hashlib.sha256(pin).hexdigest()
    git = git_provenance(REPO_ROOT)
    git["dirty"] = bool(dirty_code())
    res = A.analyze(plan, texts, omitted)
    if "points" in plan:
        problem = pdkartifact.committed_pin_problem(REPO_ROOT, git["commit"], pin_digest)
        if problem:
            res["problems"].append(problem)
    reference, reference_jobs = nominal_reference(plan)
    campaign_id = prepare_campaign(plan, work, args.backend, args)
    dut_text = DUT_PATH.read_text()
    for key, report in reports.items():
        body = work / f"body_{key}.spice"
        res["problems"] += report_problems(plan, key, report, body, args.backend, reference_jobs)
        if campaign_id and body.read_text() != body_for_key(plan, key, dut_text, campaign_id):
            res["problems"].append(f"{key}: {body.name} differs from the declared campaign deck")
    if res["problems"]:
        for p in res["problems"][:40]:
            print("FAIL:", p, file=sys.stderr)
        print("collect: log integrity gate failed; NO record written", file=sys.stderr)
        return 1
    rid = allocate_record_id(REPO_ROOT, RECORDS, git=git)
    status = "COLLECTED" if res["ngspice_control"]["pass"] else "CONTROLS_FAILED"
    requests = [request_summary(key, reports[key], args.backend) for key in A.request_keys(plan, omitted)]
    sweeps = pop_sweeps(res)
    rec = {
        "record_id": rid, "status": status, "scope": scope(plan), "started_utc": started.isoformat(),
        "spec_rows_claimed_met": [], "supersedes": getattr(args, "supersedes_new_dut", ""),
        "plan": plan_provenance(), "plan_declaration": plan, "dut": dut_identity(),
        "python_controls": pyc, "controls": res["ngspice_control"], "placements": res["placements"], "rows": res["rows"],
        "klt_requests": requests, "sweeps_file": f"{rid}-sweeps.json.gz",
        "environment": {"git": git, "klt_client": klt_driver.klt_client_version(args.klt_cmd),
                        "pdk_artifact_sha256": pin_digest,
                        "pdk": klt_driver.pdk_provenance(pdk, MODEL_FILES),
                        "host_ngspice": host_ngspice_version()},
    }
    if "points" in plan:
        rec.update(campaign_id=campaign_id, points=res["points"], worst=res["worst"])
        if reference is not None:
            rec["nominal_repeat"] = A.nominal_repeat(plan, plan["nominal_repeat_of"], reference,
                                                     A_roundtrip(res["placements"]))
    # verify before writing: the published verdicts must reproduce from the raw logs
    check = A.analyze(plan, texts, omitted)
    pop_sweeps(check)
    if json.loads(json.dumps(A_roundtrip(check))) != json.loads(json.dumps(A_roundtrip(res))):
        raise CollectionError("analysis is not deterministic")
    for d in (RECORDS, LOGS / rid, SNAPS / rid):
        d.mkdir(parents=True, exist_ok=True)
    published = A_roundtrip({k: v for k, v in rec.items() if k != "plan_declaration"})
    published["plan_declaration"] = rec["plan_declaration"]  # verbatim: must equal the frozen plan.json
    (RECORDS / f"{rid}.json").write_text(json.dumps(published, indent=2) + "\n")
    with gzip.open(RECORDS / f"{rid}-sweeps.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(A_roundtrip(sweeps), fh)
    for key, text in texts.items():
        with gzip.open(LOGS / rid / f"{key}.log.gz", "wt", encoding="utf-8") as fh:
            fh.write(text)
    snap = SNAPS / rid
    (snap / "plan.json").write_bytes(PLAN_PATH.read_bytes())
    (snap / "lna_stage1.spice").write_bytes(DUT_PATH.read_bytes())
    if "points" in plan:
        (snap / "pdk-artifact.json").write_bytes(pin)
    for key in reqs:
        for stem in ("body_{}.spice", "request_{}.json", "report_{}.json"):
            (snap / stem.format(key)).write_bytes((work / stem.format(key)).read_bytes())
    (RECORDS / f"{rid}.md").write_text(render_md(rid, status, json.loads((RECORDS / f"{rid}.json").read_text())))
    print(f"record {rid}: {status}")
    for row, r in res["rows"].items():
        placements = ", ".join(f"{n}: {v['status']}/{v['verdict']}" for n, v in r["per_placement"].items())
        if "worst" in res:
            verdict = res["worst"][r["kind"]]["worst_verdict"]
            print(f"  row {row}: campaign worst verdict {verdict}; nominal placements: {placements}")
        else:
            print(f"  row {row}: worst verdict {r['worst_verdict']}; {placements}")
    return 0


def A_roundtrip(x):
    return A._round(x)


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------


def verify_record(rid: str) -> list[str]:
    plan = json.loads((SNAPS / rid / "plan.json").read_text())
    plan_errors = A.point_problems(plan)
    if plan_errors:
        return plan_errors
    rec = json.loads((RECORDS / f"{rid}.json").read_text())
    omitted = {n: p["not_collected"] for n, p in (rec.get("points") or {}).items() if isinstance(p, dict) and "not_collected" in p}
    keys = A.request_keys(plan, omitted)
    texts = {}
    for key in keys:
        with gzip.open(LOGS / rid / f"{key}.log.gz", "rt", encoding="utf-8") as fh:
            texts[key] = fh.read()
    res = A.analyze(plan, texts, omitted)
    if res["problems"]:
        return res["problems"]
    with gzip.open(RECORDS / rec["sweeps_file"], "rt", encoding="utf-8") as fh:
        stored_sweeps = json.load(fh)
    sweeps = pop_sweeps(res)
    out = []
    for field in ("points", "worst"):
        if "points" in plan and json.loads(json.dumps(A_roundtrip(res[field]))) != rec.get(field):
            out.append(f"{field} do not reproduce from the frozen logs")
    reference, reference_jobs = nominal_reference(plan)
    if reference is not None:
        again = A.nominal_repeat(plan, plan["nominal_repeat_of"], reference, A_roundtrip(res["placements"]))
        if json.loads(json.dumps(A_roundtrip(again))) != rec.get("nominal_repeat"):
            out.append("nominal_repeat does not reproduce")
    if json.loads(json.dumps(A_roundtrip(res["placements"]))) != rec["placements"]:
        out.append("placements (fits, convergence, verdicts) do not reproduce from the frozen logs")
    if json.loads(json.dumps(A_roundtrip(sweeps))) != stored_sweeps:
        out.append("stored sweeps do not reproduce from the frozen logs")
    if json.loads(json.dumps(A_roundtrip(res["rows"]))) != rec["rows"]:
        out.append("row verdicts do not reproduce")
    if json.loads(json.dumps(A_roundtrip(res["ngspice_control"]))) != rec["controls"]:
        out.append("ngspice control does not reproduce")
    status = "COLLECTED" if res["ngspice_control"]["pass"] else "CONTROLS_FAILED"
    if rec["status"] != status:
        out.append(f"status {rec['status']} != {status}")
    dut_text = (SNAPS / rid / "lna_stage1.spice").read_text()
    campaign_id = rec.get("campaign_id")
    if "points" in plan and not (isinstance(campaign_id, str) and re.fullmatch(r"[0-9a-f]{32}", campaign_id)):
        out.append("missing or invalid campaign_id")
    if "points" in plan:
        problem = pdkartifact.frozen_pin_problem(REPO_ROOT, SNAPS / rid, rec.get("environment", {}))
        if problem:
            out.append(problem)
    requests = {}
    for key in keys:
        report = SNAPS / rid / f"report_{key}.json"
        body = SNAPS / rid / f"body_{key}.spice"
        request = json.loads((SNAPS / rid / f"request_{key}.json").read_text())
        data = json.loads(report.read_text())
        errors = report_problems(plan, key, data, body, request.get("backend"), reference_jobs, SNAPS / rid)
        out.extend(errors)
        if not errors:
            requests[key] = request_summary(key, data, request.get("backend"))
        if request.get("netlist") != body.name:
            out.append(f"frozen request_{key}.json does not name {body.name}")
        if "points" in plan:
            pt = A.point_of_key(plan, key)
            if request.get("corners") != {"process": [pt["process"]], "temperature_c": [float(pt["temperature_c"])]}:
                out.append(f"frozen request_{key}.json does not target its declared point")
        if body.read_text() != body_for_key(plan, key, dut_text, campaign_id):
            out.append(f"frozen body_{key}.spice does not regenerate from the frozen plan and DUT")
    published = rec.get("klt_requests")
    if (not isinstance(published, list) or len(published) != len(keys)
            or {str(r.get("key")): r for r in published if isinstance(r, dict)} != A_roundtrip(requests)):
        out.append("klt_requests differ from the frozen requests and reports")
    return out


def cmd_verify(args) -> int:
    ids = args.records or sorted(p.stem for p in RECORDS.glob("*.json") if not p.name.endswith("-sweeps.json"))
    bad = 0
    for rid in ids:
        probs = verify_record(rid)
        for p in probs:
            print(f"FAIL {rid}: {p}", file=sys.stderr)
        bad += bool(probs)
        if not probs:
            print(f"verify {rid}: ok")
    return 1 if bad else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("check-plan", cmd_check_plan), ("controls", cmd_controls)):
        p = sub.add_parser(name)
        p.add_argument("--plan", default="", help="plan file (default testbench/plan.json, the frozen version 1)")
        p.set_defaults(fn=fn)
    for name, fn in (("build", cmd_build), ("collect", collect)):
        p = sub.add_parser(name)
        p.add_argument("--klt-cmd", default="klt")
        p.add_argument("--backend", default="batch", help="explicit backend for every request (default: batch)")
        p.add_argument("--timeout-s", type=int, default=7200)
        p.add_argument("--no-stage-models", action="store_true")
        p.add_argument("--runner-version-check", default="", choices=("", "enforce", "warn"))
        p.add_argument("--plan", default="", help="plan file (default testbench/plan.json, the frozen version 1)")
        p.add_argument("--workdir", default="")
        p.add_argument("--wait-for-capacity", type=int, default=600,
                       help="seconds each batch klt sim submit waits for fleet capacity with backoff instead "
                            "of failing with batch_no_capacity (host rule: 600)")
        p.add_argument("--max-in-flight", type=int, default=1,
                       help="batch requests in flight at once; above 1 they go as one klt sim --batch-set")
        p.add_argument("--capacity-retries", type=int, default=3)
        p.add_argument("--omit-point", action="append", default=[], metavar="NAME=REASON",
                       help="record a declared off-nominal point as not collected, with the reason")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--allow-dirty", action="store_true", help=argparse.SUPPRESS)
        p.set_defaults(fn=fn)
    # the loop above leaves `p` at the collect subparser: the supersedes flag is collect-only
    p.add_argument("--supersedes-new-dut", default="",
                   help="record id this record supersedes because the DUT changed (new core revision), not "
                        "the method: writes the NEW-CORE-REVISION note and sets Supersedes (issue #273)")
    v = sub.add_parser("verify")
    v.add_argument("records", nargs="*")
    v.set_defaults(fn=cmd_verify)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    global PLAN_PATH
    if getattr(args, "plan", ""):
        PLAN_PATH = Path(args.plan).resolve()
    try:
        return args.fn(args)
    except (CollectionError, RecordExists, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
