"""Declared PVT points (issue #399): check-plan gate, per-point requests/decks, record round trip.

Closed-form fake logs; no simulator, PDK or network."""

from __future__ import annotations

import copy
import datetime as dt
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

import analysis as A
import fakes
import linearity as L
import run as R

BENCH = Path(__file__).resolve().parents[1]
PLAN = BENCH / "testbench" / "plan-v4.json"


@pytest.fixture(autouse=True)
def fleet_client(monkeypatch):
    monkeypatch.setattr(R.klt_driver, "klt_client_version", lambda cmd: "klt 0.10.2")


def plan_v4() -> dict:
    return L.load_plan(PLAN)


def args(**kw):
    base = dict(klt_cmd="echo klt-test", backend="batch", timeout_s=60, no_stage_models=False,
                runner_version_check="warn", wait_for_capacity=600, max_in_flight=1, capacity_retries=0, omit_point=[])
    return types.SimpleNamespace(**dict(base, **kw))


def test_committed_plan_is_accepted_and_keeps_version_3_method():
    plan = plan_v4()
    assert A.point_problems(plan) == []
    v3 = L.load_plan(BENCH / "testbench" / "plan-v3.json")
    for key in ("placements", "sweep", "time", "numerics", "extraction", "convergence", "controls", "targets", "dut", "nominal"):
        assert plan[key] == v3[key], key
    assert len(A.request_keys(plan)) == 2 + 9 * 6


@pytest.mark.parametrize("edit, message", [
    (lambda p: p["points"].append(dict(p["points"][2])), "duplicate name"),
    (lambda p: p["points"].append(dict(p["points"][2], name="again")), "duplicate PVT point"),
    (lambda p: p["points"][1].pop("vdd_v"), "exactly the keys"),
    (lambda p: p["points"][1].update(extra=1), "exactly the keys"),
    (lambda p: p["points"][1].update(process="hbt_fast"), "is not one of"),
    (lambda p: p["points"][1].update(temperature_c="27"), "not a finite number"),
    (lambda p: p["points"][1].update(vdd_v=float("nan")), "not a finite number"),
    (lambda p: p["points"][1].update(vdd_v=-2.5), "not positive"),
    (lambda p: p["points"][1].update(name="a.b"), "lower-case words"),
    (lambda p: p["points"].pop(0), "points[0] must be named 'nominal'"),
    (lambda p: p["points"][0].update(vdd_v=2.4), "points[0] must be named 'nominal'"),
    (lambda p: p.pop("points"), "points must be a non-empty list"),
    (lambda p: p.update(points=[]), "non-empty"),
])
def test_check_plan_rejects_malformed_or_duplicate_points(tmp_path, monkeypatch, capsys, edit, message):
    plan = copy.deepcopy(plan_v4())
    edit(plan)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    monkeypatch.setattr(R, "PLAN_PATH", R.PLAN_PATH)  # main() rebinds it
    assert R.main(["check-plan", "--plan", str(path)]) == 1
    assert message in capsys.readouterr().err


def test_each_points_request_and_body_carry_its_declared_corner(tmp_path):
    plan = plan_v4()
    reqs = R.write_requests(plan, tmp_path, "batch", args())
    assert sorted(reqs) == sorted(A.request_keys(plan))
    for point in plan["points"]:
        for base in A.placement_keys(plan):
            key = A.point_key(point["name"], base)
            req = json.loads(reqs[key].read_text())
            assert req["corners"] == {"process": [point["process"]], "temperature_c": [point["temperature_c"]]}
            body = (tmp_path / req["netlist"]).read_text()
            assert req["netlist"] == f"body_{key}.spice"
            assert [ln for ln in body.splitlines() if ln.startswith(".param vdd_val=")] == \
                [f".param vdd_val={point['vdd_v']!r}"]
            assert ".temp" not in body and ".lib" not in body  # both are klt's, from the request


def fake_report(plan, key, work):
    point = A.point_of_key(plan, key)
    corner = {"process": point["process"], "temperature_c": point["temperature_c"], "status": "pass",
              "diagnostics": [], "artifacts": {"log": "ngspice.log"}}
    return {"status": "pass", "corners": [corner],
            "environment": {"engine": "ngspice", "engine_version": "46", **fakes.model_environment(),
                            "netlist_sha256": R.sha256_file(work / f"body_{key}.spice"),
                            "remote": {"job_id": key, "runner_compatibility": "match", "client_klt_version": "0.10.2"}},
            "provenance": {"klt_version": "0.10.2"}}


def build(tmp_path, monkeypatch, omit=(), swap_supply=False):
    plan = plan_v4()
    monkeypatch.setattr(R, "PLAN_PATH", PLAN)
    monkeypatch.setattr(R, "RECORDS", tmp_path / "records")
    monkeypatch.setattr(R, "LOGS", tmp_path / "corners")
    monkeypatch.setattr(R, "SNAPS", tmp_path / "snaps")
    monkeypatch.setattr(R, "plan_provenance", lambda: {"file": "x", "sha256": R.sha256_file(PLAN), "commit": "b" * 40,
                                                       "dirty": False})
    monkeypatch.setattr(R, "dirty_code", lambda: [])
    monkeypatch.setattr(R, "host_ngspice_version", lambda: ["fake"])
    work = tmp_path / "work"
    work.mkdir()
    a = args(omit_point=list(omit))
    reqs = R.write_requests(plan, work, "batch", a)
    keys = A.request_keys(plan, R.omitted_points(a))
    reqs = {k: reqs[k] for k in keys}
    reports = {k: fake_report(plan, k, work) for k in keys}
    if swap_supply:
        reports["vdd-low.low_two"] = reports["low_two"]
    for k in keys:
        (work / f"report_{k}.json").write_text(json.dumps(reports[k]))
    amp40 = L.cubic_tone_amps(10.0, -2000.0, L.vs_peak_from_pav_dbm(-40.0), False)["f0"]
    kw = dict(excursion_per_v=0.14 / amp40, floor_v=1e-9)
    texts = {}
    for k in keys:
        if k.startswith("control_"):
            texts[k] = fakes.fake_log(plan, k, a1=10.0, a3=-2000.0, floor_v=1e-9)
        else:  # the hot point gets a stronger cubic term, so it is the worst IIP3
            texts[k] = fakes.fake_log(plan, k, a1=10.0, a3=-8000.0 if k.startswith("hot.") else -2000.0, **kw)
    pdk = types.SimpleNamespace(path=tmp_path, model_lib=tmp_path / "cornerHBT.lib")
    rc = R.finalize(plan, work, reqs, texts, reports, R.python_controls(plan), pdk, dt.datetime.now(dt.timezone.utc), a)
    return rc, texts, reports


def test_multi_point_record_round_trips_and_names_the_worst_point(tmp_path, monkeypatch, capsys):
    rc, _, _ = build(tmp_path, monkeypatch, omit=["cold=fleet refused the corner"])
    assert rc == 0
    rid = next((tmp_path / "records").glob("*.md")).stem
    assert R.verify_record(rid) == []
    rec = json.loads((tmp_path / "records" / f"{rid}.json").read_text())
    assert set(rec["points"]) == {p["name"] for p in plan_v4()["points"][1:]}
    assert rec["points"]["cold"] == {"corner": {"process": "hbt_typ", "temperature_c": -40.0, "vdd_v": 2.5},
                                     "not_collected": "fleet refused the corner"}
    assert rec["worst"]["iip3"]["lowest_value"]["point"] == "hot"
    assert rec["worst"]["p1db"]["not_collected"] == ["cold"]
    assert rec["rows"]["7"]["worst_verdict"] == "meets"
    assert rec["worst"]["iip3"]["worst_verdict"] == "fails"
    console = capsys.readouterr().out
    for row, nominal in rec["rows"].items():
        verdict = rec["worst"][nominal["kind"]]["worst_verdict"]
        assert f"row {row}: campaign worst verdict {verdict}; nominal placements:" in console
    md = (tmp_path / "records" / f"{rid}.md").read_text()
    assert "NOT COLLECTED: fleet refused the corner" in md and "### Worst declared point per quantity" in md

    snap = R.SNAPS / rid
    (snap / "report_vdd-low.low_two.json").write_bytes((snap / "report_low_two.json").read_bytes())
    assert any("vdd-low.low_two" in p and "netlist_sha256" in p for p in R.verify_record(rid))


def test_record_verifies_against_the_pin_it_was_collected_under(tmp_path, monkeypatch):
    rc, _, _ = build(tmp_path, monkeypatch)
    assert rc == 0
    rid = next(R.RECORDS.glob("*.md")).stem
    pin = json.loads((R.SIM_DIR / "pdk-artifact.json").read_text())
    pin["ngspice"].update(major=47, version="47")
    pin["files"] = {name: "1" * 64 for name in pin["files"]}  # a later model update, too
    (tmp_path / "pdk-artifact.json").write_text(json.dumps(pin))
    monkeypatch.setattr(R, "SIM_DIR", tmp_path)
    assert R.verify_record(rid) == []
    (R.SNAPS / rid / "pdk-artifact.json").write_text(json.dumps(pin))
    assert any("differs from the frozen model pin" in p for p in R.verify_record(rid))
    record = R.RECORDS / f"{rid}.json"
    data = json.loads(record.read_text())
    data["environment"]["pdk_artifact_sha256"] = R.sha256_file(tmp_path / "pdk-artifact.json")
    record.write_text(json.dumps(data))
    assert any("differs from sim/pdk-artifact.json at recorded commit" in p for p in R.verify_record(rid))


def test_uncommitted_model_pin_stops_collection_before_submission(tmp_path, monkeypatch, capsys):
    pin = (R.SIM_DIR / "pdk-artifact.json").read_bytes()
    (tmp_path / "pdk-artifact.json").write_bytes(pin + b"\n")
    monkeypatch.setattr(R, "SIM_DIR", tmp_path)
    monkeypatch.setattr(R, "PLAN_PATH", PLAN)
    monkeypatch.setattr(R, "dirty_code", lambda: [])
    monkeypatch.setattr(R.klt_driver, "find_pdk_or_exit", lambda *a, **kw: pytest.fail("reached submission"))
    assert R.main(["collect", "--plan", str(PLAN), "--workdir", str(tmp_path / "work")]) == 1
    assert "differs from sim/pdk-artifact.json at recorded commit" in capsys.readouterr().err


def replace_hbt(inputs):
    next(asset for asset in inputs if asset["name"] == "sg13g2_hbt_mod.lib")["sha256"] = "0" * 64


def test_matching_stage_and_edited_pin_cannot_finalize_a_campaign(tmp_path, monkeypatch, capsys):
    pin = json.loads((R.SIM_DIR / "pdk-artifact.json").read_text())
    hbt = next(path for path in pin["files"] if path.endswith("sg13g2_hbt_mod.lib"))
    pin["files"][hbt] = "0" * 64
    (tmp_path / "pdk-artifact.json").write_text(json.dumps(pin))
    models = fakes.model_environment()
    replace_hbt(models["staged_model_inputs"])
    monkeypatch.setattr(fakes, "model_environment", lambda: models)
    monkeypatch.setattr(R, "SIM_DIR", tmp_path)
    rc, _, _ = build(tmp_path, monkeypatch)
    assert rc == 1 and not R.RECORDS.exists()
    error = capsys.readouterr().err
    assert "differs from sim/pdk-artifact.json at recorded commit" in error
    assert "staged model" not in error


def test_frozen_off_nominal_job_requires_the_pinned_hbt(tmp_path, monkeypatch):
    rc, _, _ = build(tmp_path, monkeypatch)
    assert rc == 0
    rid = next(R.RECORDS.glob("*.md")).stem
    report = R.SNAPS / rid / "report_hot.low_two.json"
    data = json.loads(report.read_text())
    replace_hbt(data["environment"]["staged_model_inputs"])
    report.write_text(json.dumps(data))
    assert any("hot.low_two" in p and "sg13g2_hbt_mod.lib" in p for p in R.verify_record(rid))


@pytest.mark.parametrize("old_client", [False, True])
def test_frozen_report_must_confirm_log_retention(tmp_path, monkeypatch, old_client):
    rc, _, _ = build(tmp_path, monkeypatch)
    assert rc == 0
    rid = next(R.RECORDS.glob("*.md")).stem
    report = R.SNAPS / rid / "report_hot.low_two.json"
    data = json.loads(report.read_text())
    if old_client:
        data["environment"]["remote"]["client_klt_version"] = data["provenance"]["klt_version"] = "0.10.0"
        problem = "per-job engine log retention"
    else:
        data["corners"][0]["diagnostics"].append({"code": "engine_log_not_retained", "severity": "info"})
        problem = "engine_log_not_retained"
    report.write_text(json.dumps(data))
    assert any("hot.low_two" in p and problem in p for p in R.verify_record(rid))


def test_fresh_report_from_the_wrong_supply_writes_no_record(tmp_path, monkeypatch, capsys):
    rc, _, _ = build(tmp_path, monkeypatch, swap_supply=True)
    assert rc == 1
    assert "vdd-low.low_two: report netlist_sha256" in capsys.readouterr().err
    assert not R.RECORDS.exists()


@pytest.mark.parametrize("omit", ["nominal=no", "nowhere=no", "cold="])
def test_only_a_declared_off_nominal_point_with_a_reason_can_be_omitted(omit):
    plan = plan_v4()
    res = A.analyze(plan, fakes.fake_logs(plan), R.omitted_points(args(omit_point=[omit])))
    assert res["problems"]


def test_a_missing_log_is_not_silently_skipped():
    plan = plan_v4()
    texts = fakes.fake_logs(plan)
    del texts["hot.mid_two"]
    assert any("point hot" in p for p in A.analyze(plan, texts)["problems"])


@pytest.mark.parametrize("key", ["hot.low_two", "vdd-low.low_two"])
@pytest.mark.parametrize("max_in_flight", [1, 4])
def test_resume_requires_a_report_for_the_declared_point(tmp_path, key, max_in_flight):
    plan = plan_v4()
    a = args(max_in_flight=max_in_flight)
    reqs = R.write_requests(plan, tmp_path, "batch", a)
    request = {key: reqs[key]}
    report = tmp_path / f"report_{key}.json"
    data = fake_report(plan, key, tmp_path)
    (tmp_path / "corner.log").write_text(fakes.fake_log(plan, key))
    data["corners"][0]["artifacts"] = {"log": "corner.log"}
    report.write_text(json.dumps(data))
    assert R.submit_all(plan, request, tmp_path, "batch", a) == {key: report}

    data["corners"][0]["diagnostics"] = [{"code": "engine_log_not_retained", "severity": "info"}]
    report.write_text(json.dumps(data))
    with pytest.raises(R.CollectionError, match="engine_log_not_retained"):
        R.submit_all(plan, request, tmp_path, "batch", a)
    data["corners"][0]["diagnostics"] = []
    replace_hbt(data["environment"]["staged_model_inputs"])
    report.write_text(json.dumps(data))
    with pytest.raises(R.CollectionError, match="sg13g2_hbt_mod.lib"):
        R.submit_all(plan, request, tmp_path, "batch", a)

    wrong = fake_report(plan, "low_two", tmp_path)
    if key.startswith("hot."):
        # Isolate the corner check from the independent deck hash check.
        wrong["environment"]["netlist_sha256"] = R.sha256_file(tmp_path / f"body_{key}.spice")
    report.write_text(json.dumps(wrong))
    with pytest.raises(R.CollectionError, match=key):
        R.submit_all(plan, request, tmp_path, "batch", a)


@pytest.mark.parametrize("retry_in_flight", [1, 4])
def test_interrupted_batch_recovers_only_validated_finished_members(tmp_path, monkeypatch, retry_in_flight):
    plan = plan_v4()
    a = args(klt_cmd="klt", max_in_flight=4)
    all_reqs = R.write_requests(plan, tmp_path, "batch", a)
    keys = ["low_two", "vdd-low.low_two", "high_two", "mid_two"]
    reqs = {key: all_reqs[key] for key in keys}
    submitted = []
    attached = []

    def run(cmd, *, stdout=None, **kwargs):
        if "--job-status" in cmd:
            job = cmd[cmd.index("--job-status") + 1]
            return job_status(cmd, "running" if job == "vdd-low.low_two" else "done")
        if "--attach" in cmd:
            job = cmd[cmd.index("--attach") + 1]
            attached.append(job)
            assert Path(cmd[2]) == reqs[job]
            directory = tmp_path / "set" / reqs[job].stem
            assert Path(cmd[cmd.index("-o") + 1]) == directory
            (directory / "ngspice.log").write_text(fakes.fake_log(plan, job))
            stdout.write((directory / "remote.json").read_text())
            return types.SimpleNamespace(returncode=0, stderr="")
        batch = "--batch-set" in cmd
        paths = cmd[3:cmd.index("--backend")] if batch else [cmd[2]]
        attempt = [Path(path).stem.removeprefix("request_") for path in paths]
        submitted.append(attempt)
        entries, manifest = [], []
        for key in attempt:
            directory = tmp_path / "set" / reqs[key].stem
            directory.mkdir(parents=True, exist_ok=True)
            report = fake_report(plan, key, tmp_path)
            report["environment"]["remote"]["job_id"] = key
            # One terminal report has the wrong corner, another lacks its log.
            # The running job must be attached even when it has no local result.
            if len(submitted) == 1 and key == "high_two":
                report["corners"][0]["temperature_c"] = 125
            if len(submitted) > 1 or key != "mid_two":
                (directory / "ngspice.log").write_text(fakes.fake_log(plan, key))
            report["corners"][0]["artifacts"] = {"log": "ngspice.log" if batch else str(directory / "ngspice.log")}
            member = directory / "report.json"
            (directory / "remote.json").write_text(json.dumps(report))
            if key != "vdd-low.low_two" or len(submitted) > 1:
                member.write_text(json.dumps(report))
            entries.append({"request": str(reqs[key]), "report": str(member), "status": "pass", "exit_code": 0})
            manifest.append({"request": str(reqs[key]), "dir": str(directory), "job_id": key, "job_ids": [key],
                             "status": "running" if key == "vdd-low.low_two" else "pass"})
        if len(submitted) == 1:
            (tmp_path / "set/set-manifest.json").write_text(json.dumps({"schema_version": 1, "requests": manifest}))
            raise KeyboardInterrupt  # KLT has yet to print the aggregate envelope
        json.dump({"status": "pass", "requests": entries} if batch else report, stdout)
        return types.SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(R.klt_driver, "subprocess", types.SimpleNamespace(run=run, PIPE=R.subprocess.PIPE))
    with pytest.raises(KeyboardInterrupt):
        R.submit_all(plan, reqs, tmp_path, "batch", a)
    assert not list(tmp_path.glob("report_*.json"))
    a.max_in_flight = retry_in_flight
    done = R.submit_all(plan, reqs, tmp_path, "batch", a)
    assert attached == ["vdd-low.low_two", "mid_two"]
    assert [key for attempt in submitted[1:] for key in attempt] == ["high_two"]
    assert {key: R.read_unit(path)[1] for key, path in done.items()} == {key: fakes.fake_log(plan, key) for key in keys}


def job_status(cmd, state):
    job = cmd[cmd.index("--job-status") + 1]
    status = {"job_id": job, "terminal": state not in ("running", "pending"), "state": state}
    return types.SimpleNamespace(returncode=0, stdout=json.dumps(status))


@pytest.mark.parametrize("width", [1, 4])
def test_old_client_is_refused_before_any_fleet_call(tmp_path, monkeypatch, width):
    plan = plan_v4()
    a = args(max_in_flight=width)
    reqs = R.write_requests(plan, tmp_path, "batch", a)
    monkeypatch.setattr(R.klt_driver, "klt_client_version", lambda cmd: "klt 0.10.0")
    monkeypatch.setattr(R.klt_driver.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected fleet call"))
    with pytest.raises(R.CollectionError, match="per-job engine log retention"):
        R.submit_all(plan, reqs, tmp_path, "batch", a)
    assert not R.klt_driver.submitted_inputs(tmp_path)


@pytest.mark.parametrize("retry_width", [1, 4])
@pytest.mark.parametrize("source", ["member", "attachment", "failed attachment", "old cache"])
def test_job_without_a_retained_log_is_replaced_once(tmp_path, monkeypatch, retry_width, source):
    plan = plan_v4()
    a = args(klt_cmd="klt", max_in_flight=4)
    reqs = R.write_requests(plan, tmp_path, "batch", a)
    key = "hot.low_two"
    requests = {k: reqs[k] for k in ("low_two", key)}
    launches = []
    attachments = []
    needs_attach = source in ("attachment", "failed attachment")

    def run(cmd, *, stdout=None, **kwargs):
        if "--job-status" in cmd:
            return job_status(cmd, "done")
        out = Path(cmd[cmd.index("-o") + 1])
        batch = "--batch-set" in cmd
        attach = "--attach" in cmd
        keys = [Path(p).stem.removeprefix("request_") for p in
                (cmd[3:cmd.index("--backend")] if batch else [cmd[2]])]
        if attach:
            attachments.append(cmd[-1])
        else:
            launches.append(keys)
        entries = []
        for k in keys:
            directory = out / reqs[k].stem if batch else out
            directory.mkdir(parents=True, exist_ok=True)
            report = fake_report(plan, k, tmp_path)
            absent = k == key and len(launches) == 1
            job = k if len(launches) == 1 else "replacement"
            report["environment"]["remote"]["job_id"] = job
            corner = report["corners"][0]
            log = directory / "corner.log"
            corner["artifacts"]["log"] = str(log)
            if absent:
                assert not log.exists()
                if not needs_attach or attach:
                    corner["diagnostics"].append({"code": "engine_log_not_retained", "job_id": job})
            else:
                log.write_text(fakes.fake_log(plan, k))
            member = directory / "report.json"
            if batch:
                member.write_text(json.dumps(report))
            entries.append({"request": str(reqs[k]), "report": str(member), "dir": str(directory),
                            "job_id": job, "job_ids": [job], "status": "pass", "exit_code": 0})
        if batch:
            (out / "set-manifest.json").write_text(json.dumps({"schema_version": 1, "requests": entries}))
        json.dump({"status": "pass", "requests": entries} if batch else report, stdout)
        return types.SimpleNamespace(returncode=4 if attach and source == "failed attachment" else 0, stderr="")

    monkeypatch.setattr(R.klt_driver.subprocess, "run", run)
    first_error = "cannot read corner log" if needs_attach else "engine_log_not_retained"
    with pytest.raises(R.CollectionError, match=first_error):
        R.submit_all(plan, requests, tmp_path, "batch", a)
    sibling = tmp_path / "report_low_two.json"
    saved = sibling.read_bytes()
    a.max_in_flight = retry_width
    original = tmp_path / "set" / reqs[key].stem
    cached = tmp_path / f"report_{key}.json"
    if source == "old cache":
        cached.write_bytes((original / "report.json").read_bytes())
    if needs_attach:
        with pytest.raises(R.CollectionError, match="exit 4" if source == "failed attachment" else "engine_log_not_retained"):
            R.submit_all(plan, requests, tmp_path, "batch", a)
        # Restoring a pre-rejection local copy must not resurrect that job.
        (original / "corner.log").write_text(fakes.fake_log(plan, key, a3=-8000.0))
        cached.write_bytes((original / "report.json").read_bytes())
        (tmp_path / f"report_{key}.pending.json").write_bytes(cached.read_bytes())
        a.max_in_flight = 1 if retry_width == 4 else 4
    done = R.submit_all(plan, requests, tmp_path, "batch", a)
    data, log = R.read_unit(done[key])
    assert data["environment"]["remote"]["job_id"] == "replacement"
    assert log == fakes.fake_log(plan, key)
    assert R.submit_all(plan, requests, tmp_path, "batch", a) == done
    assert launches == [list(requests), [key]]
    assert attachments == ([key] if needs_attach else [])
    assert sibling.read_bytes() == saved


@pytest.mark.parametrize("retry_in_flight", [1, 4])
@pytest.mark.parametrize("damage", ["report only", "missing log", "truncated log", "missing run", "old installer"])
def test_completed_set_recovers_local_damage_from_the_original_job(tmp_path, monkeypatch, retry_in_flight, damage):
    plan = plan_v4()
    a = args(max_in_flight=4)
    key = "hot.low_two"
    req = R.write_requests(plan, tmp_path, "batch", a)[key]
    requests = {key: req}

    original_log = fakes.fake_log(plan, key)
    submissions = []

    def batch(cmd, *, stdout, **kwargs):
        assert "--batch-set" in cmd
        submissions.append(cmd)
        out = Path(cmd[cmd.index("-o") + 1])
        directory = out / req.stem
        directory.mkdir()
        (directory / "run.log").write_text(original_log)
        report = fake_report(plan, key, tmp_path)
        report["corners"][0]["artifacts"] = {"log": "run.log"}
        member = directory / "report.json"
        member.write_text(json.dumps(report))
        entry = {"request": str(req), "status": "pass", "job_id": key, "job_ids": [key]}
        manifest = {"schema_version": 1, "requests": [dict(entry, dir=str(directory))]}
        (out / "set-manifest.json").write_text(json.dumps(manifest))
        json.dump({"status": "pass", "requests": [dict(entry, exit_code=0, report=str(member))]}, stdout)
        return types.SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(R.klt_driver.subprocess, "run", batch)
    cached = R.submit_all(plan, requests, tmp_path, "batch", a)[key]
    directory = tmp_path / "set" / req.stem
    log = directory / "run.log"
    if damage not in ("missing run", "old installer"):  # also exercise retry with the promoted report still present
        cached.rename(cached.with_suffix(".bad"))
    if damage == "missing log":
        log.unlink()
    elif damage == "truncated log":
        log.write_text(original_log.partition("LNLIN_DONE")[0])
    elif damage == "missing run":
        log.write_text("LNLIN_DONE\n")
    elif damage == "old installer":
        log.write_text(fakes.fake_log(plan, key, a3=-8000.0))  # plausible measurements from another job
        for path in (cached, directory / "report.json"):
            old = json.loads(path.read_text())
            old["environment"]["remote"]["client_klt_version"] = old["provenance"]["klt_version"] = "0.10.0"
            path.write_text(json.dumps(old))

    attachments = []

    def recover(cmd, *, stdout=None, **kwargs):
        if "--job-status" in cmd:
            assert cmd[cmd.index("--job-status") + 1] == key
            return job_status(cmd, "done")
        assert cmd[-2:] == ["--attach", key]
        assert Path(cmd[cmd.index("-o") + 1]) == directory
        attachments.append(key)
        # The store can also return an incomplete artifact. It must pass the
        # same gate before promotion, and a later download can still recover it.
        log.write_text("incomplete download" if damage == "truncated log" and len(attachments) == 1 else original_log)
        report = fake_report(plan, key, tmp_path)
        report["corners"][0]["artifacts"]["log"] = "run.log"
        json.dump(report, stdout)
        return types.SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(R.klt_driver.subprocess, "run", recover)
    a.max_in_flight = retry_in_flight
    if damage == "truncated log":
        with pytest.raises(R.CollectionError, match="no LNLIN_DONE"):
            R.submit_all(plan, requests, tmp_path, "batch", a)
        assert not cached.exists()
    recovered = R.submit_all(plan, requests, tmp_path, "batch", a)[key]
    assert recovered == cached
    data, text = R.read_unit(recovered)
    assert text == original_log and data["environment"]["remote"]["job_id"] == key
    assert R.submit_all(plan, requests, tmp_path, "batch", a) == {key: cached}
    assert len(submissions) == 1
    assert len(attachments) == {"report only": 0, "missing log": 1, "truncated log": 2,
                                "missing run": 1, "old installer": 1}[damage]


@pytest.mark.parametrize("change", ["generator", "campaign marker"])
def test_workdir_with_a_submission_is_never_rewritten(tmp_path, monkeypatch, change):
    plan = plan_v4()
    R.write_requests(plan, tmp_path, "batch", args())
    (tmp_path / "set").mkdir()  # something has been launched from here
    before = (tmp_path / "body_vdd-low.low_two.spice").read_bytes()
    if change == "generator":
        real = R.body_for_key
        monkeypatch.setattr(R, "body_for_key", lambda *a: real(*a) + "* new generator\n")
        message = "would change"
    else:
        (tmp_path / "campaign.json").unlink()
        message = "no campaign identity"
    with pytest.raises(R.CollectionError, match=message):
        R.write_requests(plan, tmp_path, "batch", args())
    assert (tmp_path / "body_vdd-low.low_two.spice").read_bytes() == before


def test_submitted_inputs_are_unchanged_on_retry_and_restored_only_by_digest(tmp_path, monkeypatch):
    plan = plan_v4()
    a = args()
    key = "control_two"
    req = R.write_requests(plan, tmp_path, "batch", a)[key]
    deck = tmp_path / f"body_{key}.spice"
    R.klt_driver.record_submission(tmp_path, [req])
    original = {path: path.read_bytes() for path in (req, deck)}
    inodes = {path: path.stat().st_ino for path in original}
    R.write_requests(plan, tmp_path, "batch", a)
    assert {path: path.stat().st_ino for path in original} == inodes

    for path in original:
        path.unlink()
    with monkeypatch.context() as patch:
        generate = R.body_for_key
        patch.setattr(R, "body_for_key", lambda *args: generate(*args) + "* changed\n")
        with pytest.raises(R.CollectionError, match=deck.name):
            R.write_requests(plan, tmp_path, "batch", a)
    assert not deck.exists() and not req.exists()
    R.write_requests(plan, tmp_path, "batch", a)
    assert {path: path.read_bytes() for path in original} == original


def test_short_write_cannot_damage_existing_input(tmp_path, monkeypatch):
    plan = plan_v4()
    a = args()
    R.write_requests(plan, tmp_path, "batch", a)
    deck = tmp_path / "body_control_two.spice"
    before = deck.read_bytes()
    generate = R.body_for_key
    monkeypatch.setattr(R, "body_for_key", lambda *args: generate(*args) + "* changed\n")
    write = Path.write_bytes

    def short_write(path, data):
        write(path, data[:8192])
        raise OSError("file size limit")

    monkeypatch.setattr(Path, "write_bytes", short_write)
    with pytest.raises(OSError, match="file size limit"):
        R.write_requests(plan, tmp_path, "batch", a)
    assert deck.read_bytes() == before


@pytest.mark.parametrize("cached_as", ["report_low_two.json", "set/request_low_two/report.json"])
def test_reference_workdir_is_refused_before_its_decks_are_rewritten(tmp_path, cached_as):
    plan = plan_v4()
    snap = BENCH / "netlist-snapshots" / plan["nominal_repeat_of"]
    report = tmp_path / cached_as
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_bytes((snap / "report_low_two.json").read_bytes())
    (tmp_path / "body_low_two.spice").write_bytes((snap / "body_low_two.spice").read_bytes())
    with pytest.raises(R.CollectionError, match="no campaign identity"):
        R.write_requests(plan, tmp_path, "batch", args())
    assert (tmp_path / "body_low_two.spice").read_bytes() == (snap / "body_low_two.spice").read_bytes()
    assert not (tmp_path / "campaign.json").exists()


@pytest.mark.parametrize("max_in_flight", [1, 4])
def test_cache_requires_a_pass_from_the_same_campaign(tmp_path, max_in_flight):
    plan = plan_v4()
    a = args(max_in_flight=max_in_flight)
    other = tmp_path / "other"
    other.mkdir()
    R.write_requests(plan, other, "batch", a)
    reqs = R.write_requests(plan, tmp_path, "batch", a)
    key = "low_two"
    report = tmp_path / "report_low_two.json"

    def rejects(data, message):
        report.write_text(json.dumps(data))
        with pytest.raises(R.CollectionError, match=message):
            R.submit_all(plan, {key: reqs[key]}, tmp_path, "batch", a)

    rejects(fake_report(plan, key, other), "netlist_sha256")
    data = fake_report(plan, key, tmp_path)
    rejects(dict(data, status="error"), "report status")
    rejects(dict(data, corners=[dict(data["corners"][0], status="error")]), "corner status")
    remote = data["environment"]["remote"]
    remote["runner_model_inputs"] = copy.deepcopy(data["environment"]["staged_model_inputs"])
    assert R.report_problems(plan, key, data, tmp_path / f"body_{key}.spice", "batch", set()) == []
    replace_hbt(remote["runner_model_inputs"])
    rejects(data, "runner model 'sg13g2_hbt_mod.lib'")
    remote.clear()
    rejects(data, "batch report lacks a job ID")
    ref = json.loads((BENCH / "records" / f"{plan['nominal_repeat_of']}.json").read_text())
    remote["job_id"] = ref["klt_requests"][0]["remote"]["job_id"]  # even a different reference request is ineligible
    rejects(data, "belongs to the nominal reference")


@pytest.mark.parametrize("retry_in_flight", [1, 4])
@pytest.mark.parametrize("first", ["serial", "set refusal", "set exhausted"])
def test_capacity_returns_for_the_original_staged_job(tmp_path, monkeypatch, first, retry_in_flight):
    monkeypatch.setenv("KLT_BATCH_JOB_BUCKET", "fixture")
    plan = plan_v4()
    a = args(klt_cmd="klt", max_in_flight=1 if first == "serial" else 4, capacity_retries=3)
    key = "vdd-low.low_two"
    req = R.write_requests(plan, tmp_path, "batch", a)[key]
    requests = {key: req}
    calls = []
    jobs = ["J1", "J2", "J3", "J4"] if first == "set exhausted" else ["J1"]
    outstanding = jobs[-1]
    code = "not_launched" if first == "set exhausted" else "batch_no_capacity"

    def run(cmd, *, stdout=None, stderr=None, **kwargs):
        if "--job-status" in cmd:
            job = cmd[cmd.index("--job-status") + 1]
            calls.append(job)
            return job_status(cmd, "pending" if job == outstanding else "cancelled")
        if "--attach" in cmd:
            calls.append("attach")
            assert cmd[-1] == outstanding
            report = fake_report(plan, key, tmp_path)
            report["environment"]["remote"]["job_id"] = outstanding
            log = tmp_path / "run.log"
            log.write_text(fakes.fake_log(plan, key))
            report["corners"][0]["artifacts"] = {"log": str(log)}
            json.dump(report, stdout)
            return types.SimpleNamespace(returncode=0, stderr="")
        if Path(cmd[1]).name == "klt_retry.py":
            calls.append("retry")
            assert cmd[2:4] == [str(req), outstanding]
            assert cmd[-1] == "600"
            Path(cmd[4]).touch(exist_ok=False)
            return types.SimpleNamespace(returncode=0, stderr="")
        calls.append("submit")
        error = {"command": "sim", "code": code, "message": "capacity wait exhausted"}
        if "--batch-set" in cmd:
            out = Path(cmd[cmd.index("-o") + 1])
            entry = {"request": str(req), "status": "error", "job_id": "J1" if len(jobs) == 1 else None,
                     "job_ids": jobs}
            shards = [{"job_id": j, "last_state": "pending" if j == outstanding else "cancelled"} for j in jobs]
            if first == "set exhausted":
                entry["error_code"] = code
            (out / "set-manifest.json").write_text(json.dumps({"schema_version": 1, "requests": [entry]}))
            # A direct refusal can leave job_ids empty. An exhausted set
            # includes the earlier attempts in both job_ids and shards.
            member = dict(entry, error=error, exit_code=4, job_id=None,
                          job_ids=jobs if first == "set exhausted" else [], shards=shards)
            json.dump({"status": "error", "requests": [member]}, stdout)
        else:
            stderr.write("klt: batch job J1 submitting to s3://<bucket>/jobs/J1\n"
                         "klt sim: batch job J1: submitted\n")
            json.dump({"schema_version": 1, "error": error}, stderr, indent=2)
        return types.SimpleNamespace(returncode=1, stderr="")

    monkeypatch.setattr(R.klt_driver.subprocess, "run", run)
    with pytest.raises(R.CollectionError, match=code):
        R.submit_all(plan, requests, tmp_path, "batch", a)
    a.max_in_flight = retry_in_flight
    report = R.submit_all(plan, requests, tmp_path, "batch", a)[key]
    data, text = R.read_unit(report)
    assert data["environment"]["remote"]["job_id"] == outstanding and text == fakes.fake_log(plan, key)
    assert R.submit_all(plan, requests, tmp_path, "batch", a)[key] == report
    assert calls == ["submit", *jobs, "retry", "attach"]


@pytest.mark.parametrize("retry_in_flight", [1, 4])
def test_serial_capacity_refusal_recovers_staged_job(tmp_path, monkeypatch, retry_in_flight):
    plan = plan_v4()
    a = args()
    key = "vdd-low.low_two"
    req = R.write_requests(plan, tmp_path, "batch", a)[key]
    launches = []
    calls = []

    def run(cmd, *, stdout=None, stderr=None, **kwargs):
        calls.append(cmd)
        if "--job-status" in cmd:
            assert cmd[cmd.index("--job-status") + 1] == "J1"
            return job_status(cmd, "running")
        if "--attach" in cmd:
            assert cmd[cmd.index("--attach") + 1] == "J1"
            assert Path(cmd[cmd.index("-o") + 1]) == tmp_path / f"out_{key}"
            stderr.write("poll interrupted\n")
            return types.SimpleNamespace(returncode=1, stderr=None)
        launches.append(cmd)
        assert "--wait-for-capacity" in cmd
        stderr.write("klt: batch job J1 submitting to s3://bucket/jobs/J1\n")
        error = {"command": "sim", "code": "batch_no_capacity", "message": "capacity wait exhausted"}
        json.dump({"schema_version": 1, "error": error}, stderr, indent=2)
        return types.SimpleNamespace(returncode=1, stderr=None)

    monkeypatch.setattr(R.klt_driver, "subprocess", types.SimpleNamespace(run=run, PIPE=R.subprocess.PIPE))
    with pytest.raises(R.CollectionError, match="batch_no_capacity"):
        R.submit_all(plan, {key: req}, tmp_path, "batch", a)
    assert not (tmp_path / f"report_{key}.failed.json").read_bytes()
    a.max_in_flight = retry_in_flight
    for _ in range(2):
        with pytest.raises(R.CollectionError, match="poll interrupted"):
            R.submit_all(plan, {key: req}, tmp_path, "batch", a)
    assert len(launches) == 1
    assert sum("--attach" in cmd for cmd in calls) == 2
    assert "batch_no_capacity" in (tmp_path / f"stderr_{key}.log").read_text()


@pytest.mark.parametrize("retry_in_flight", [1, 4])
@pytest.mark.parametrize("condition", [
    "absent", "unreadable", "other bucket", "published", "changed profile", "never announced",
])
def test_serial_upload_failure_retries_only_after_confirming_absence(
        tmp_path, monkeypatch, retry_in_flight, condition):
    plan = plan_v4()
    a = args()
    key = "vdd-low.low_two"
    req = R.write_requests(plan, tmp_path, "batch", a)[key]
    script = tmp_path / "batch-fleet-provision.sh"
    script.touch()
    (tmp_path / "batch-fleet.env").write_text('BATCH_JOB_BUCKET="original-fleet"\nBATCH_JOBS_PREFIX=sim-jobs\n')
    monkeypatch.setenv("KLT_BATCH_PROVISION_SCRIPT", str(script))
    monkeypatch.delenv("KLT_BATCH_JOB_BUCKET", raising=False)
    monkeypatch.setenv("KLT_BATCH_PROFILE", "original-profile")
    launches = []
    status_reads = []

    def run(cmd, *, stdout=None, stderr=None, **kwargs):
        assert "--attach" not in cmd
        if "--job-status" in cmd:
            assert cmd[cmd.index("--job-status") + 1] == "J1"
            status_reads.append("J1")
            if condition == "unreadable":
                error = {"command": "sim", "code": "batch_transport_failed", "message": "access denied"}
            else:
                bucket = "other-fleet" if condition == "other bucket" else "original-fleet"
                error = {"command": "sim", "code": "batch_job_not_found",
                         "message": f"no batch job 'J1' under {bucket}/sim-jobs/"}
            return types.SimpleNamespace(returncode=1, stdout="", stderr=json.dumps(
                {"schema_version": 1, "error": error}, indent=2))

        launches.append(cmd)
        if len(launches) == 1:
            if condition != "never announced":
                stderr.write("klt: batch job J1 submitting to s3://<bucket>/sim-jobs/J1\n")
            if condition == "published":
                stderr.write("klt sim: batch job J1: submitted\n")
            stderr.write('{"schema_version": 1, "error": {"code": "batch_input_upload_failed"}}\n')
            return types.SimpleNamespace(returncode=1, stderr=None)

        assert status_reads == ([] if condition == "never announced" else ["J1"])
        report = fake_report(plan, key, tmp_path)
        report["environment"]["remote"]["job_id"] = "J2"
        log = tmp_path / "result.log"
        log.write_text(fakes.fake_log(plan, key))
        report["corners"][0]["artifacts"] = {"log": str(log)}
        if "--batch-set" in cmd:
            member = Path(cmd[cmd.index("-o") + 1]) / req.stem / "report.json"
            member.parent.mkdir()
            member.write_text(json.dumps(report))
            report = {"status": "pass", "requests": [{"request": str(req), "status": "pass",
                                                      "exit_code": 0, "report": str(member)}]}
        json.dump(report, stdout)
        return types.SimpleNamespace(returncode=0, stderr=None)

    monkeypatch.setattr(R.klt_driver, "subprocess", types.SimpleNamespace(run=run, PIPE=R.subprocess.PIPE))
    with pytest.raises(R.CollectionError, match="batch_input_upload_failed"):
        R.submit_all(plan, {key: req}, tmp_path, "batch", a)
    a.max_in_flight = retry_in_flight
    if condition in ("changed profile", "never announced"):
        monkeypatch.setenv("KLT_BATCH_PROFILE", "different-profile")
    if condition in ("absent", "never announced"):
        done = R.submit_all(plan, {key: req}, tmp_path, "batch", a)
        assert R.read_unit(done[key])[1] == fakes.fake_log(plan, key)
        assert len(launches) == 2
    else:
        with pytest.raises(R.CollectionError, match="fleet context"):
            R.submit_all(plan, {key: req}, tmp_path, "batch", a)
        assert len(launches) == 1
    assert status_reads == ([] if condition in ("changed profile", "never announced") else ["J1"])


@pytest.mark.parametrize("retry_in_flight", [1, 4])
@pytest.mark.parametrize("lost_log", [False, True])
def test_interrupted_serial_promotion_reuses_validated_result(tmp_path, monkeypatch, retry_in_flight, lost_log):
    plan = plan_v4()
    a = args()
    key = "low_two"
    req = R.write_requests(plan, tmp_path, "batch", a)[key]
    launches = []

    def run(cmd, *, stdout=None, **kwargs):
        if "--job-status" in cmd:
            return job_status(cmd, "done")
        if "--attach" in cmd:
            assert lost_log and cmd[-1] == "J1"
            assert Path(cmd[cmd.index("-o") + 1]) == tmp_path / f"out_{key}"
        else:
            launches.append(cmd)
        data = fake_report(plan, key, tmp_path)
        data["environment"]["remote"]["job_id"] = "J1"
        data["corners"][0]["artifacts"] = {"log": str(tmp_path / "corner.log")}
        (tmp_path / "corner.log").write_text(fakes.fake_log(plan, key))
        json.dump(data, stdout)
        return types.SimpleNamespace(returncode=0, stderr=None)

    original = Path.replace

    def interrupt(path, target):
        if path.name == f"report_{key}.pending.json":
            raise KeyboardInterrupt
        return original(path, target)

    monkeypatch.setattr(R.klt_driver, "subprocess", types.SimpleNamespace(run=run, PIPE=R.subprocess.PIPE))
    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt):
            R.submit_all(plan, {key: req}, tmp_path, "batch", a)
    if lost_log:
        (tmp_path / "corner.log").unlink()
    a.max_in_flight = retry_in_flight
    done = R.submit_all(plan, {key: req}, tmp_path, "batch", a)
    assert len(launches) == 1
    assert R.read_unit(done[key])[1] == fakes.fake_log(plan, key)
    assert json.loads(done[key].read_text())["environment"]["remote"]["job_id"] == "J1"


def test_serial_exit_zero_with_an_error_report_is_rejected(tmp_path, monkeypatch):
    plan = plan_v4()
    a = args()
    reqs = R.write_requests(plan, tmp_path, "batch", a)
    key = "low_two"

    def run(cmd, *, stdout, **kwargs):
        json.dump(dict(fake_report(plan, key, tmp_path), status="error"), stdout)
        return types.SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(R.klt_driver, "subprocess", types.SimpleNamespace(run=run, PIPE=R.subprocess.PIPE))
    with pytest.raises(R.CollectionError, match="report status 'error'"):
        R.submit_all(plan, {key: reqs[key]}, tmp_path, "batch", a)
    assert not (tmp_path / f"report_{key}.json").exists()
    assert (tmp_path / "rejected-jobs" / key / f"{key}.json").is_file()


@pytest.mark.parametrize("attach", [False, True], ids=["fresh", "attached"])
@pytest.mark.parametrize("old_client", [False, True])
def test_replacement_job_cannot_supply_measurements_from_the_failed_jobs_log(tmp_path, monkeypatch, attach, old_client):
    plan = plan_v4()
    key = "hot.low_two"
    a = args()
    requests = {key: R.write_requests(plan, tmp_path, "batch", a)[key]}
    failed_log = fakes.fake_log(plan, key, a3=-8000.0)
    jobs = []

    def run(cmd, *, stdout=None, **kwargs):
        if "--job-status" in cmd:
            job = cmd[cmd.index("--job-status") + 1]
            return job_status(cmd, {"first": "failed", "replacement": "done"}[job])
        assert ("--attach" in cmd) == (bool(jobs) and attach)
        out = Path(cmd[cmd.index("-o") + 1])
        out.mkdir(exist_ok=True)
        log = out / "ngspice.log"
        job = "replacement" if jobs else "first"
        jobs.append(job)
        report = fake_report(plan, key, tmp_path)
        report["environment"]["remote"]["job_id"] = job
        corner = report["corners"][0]
        corner["artifacts"] = {"deck": str(out / "corner.cir"), "log": str(log)}
        (out / "corner.cir").write_text(job)
        if job == "first":
            log.write_text(failed_log)
            report["status"] = corner["status"] = "error"
            rc = 4
        else:
            # KLT localizes both artifact paths, even when this job returned only its deck.
            assert log.read_text() == failed_log
            if old_client:
                # 0.10.0 returns the identical path with empty diagnostics.
                report["environment"]["remote"]["client_klt_version"] = report["provenance"]["klt_version"] = "0.10.0"
            else:
                corner["diagnostics"] = [{"code": "engine_log_not_retained", "severity": "info", "job_id": job}]
            rc = 0
        json.dump(report, stdout)
        return types.SimpleNamespace(returncode=rc, stderr="")

    monkeypatch.setattr(R.klt_driver.subprocess, "run", run)
    with pytest.raises(R.CollectionError, match="exit 4"):
        R.submit_all(plan, requests, tmp_path, "batch", a)
    if attach:
        # Resume a replacement whose job ID was already persisted before collection.
        (tmp_path / f"out_{key}/batch-receipt.json").write_text(json.dumps({"job_id": "replacement"}))
    with pytest.raises(R.CollectionError, match="per-job engine log retention" if old_client else "engine_log_not_retained"):
        R.submit_all(plan, requests, tmp_path, "batch", a)
    assert jobs == ["first", "replacement"]
    assert not (tmp_path / f"report_{key}.json").exists()


@pytest.mark.parametrize("retry_in_flight", [1, 4])
@pytest.mark.parametrize("legacy", [False, True], ids=["stdout", "legacy-final-name"])
def test_partial_set_output_recovers_finished_members_without_a_launch(tmp_path, monkeypatch, retry_in_flight, legacy):
    plan = plan_v4()
    a = args(max_in_flight=4)
    reqs = R.write_requests(plan, tmp_path, "batch", a)
    requests = {key: reqs[key] for key in ["low_two", "hot.low_two"]}
    logs = {key: fakes.fake_log(plan, key) for key in requests}
    fragment = '{"schema_version": 1, "requests": ['

    def interrupted(cmd, *, stdout, **kwargs):
        assert "--batch-set" in cmd
        out = Path(cmd[cmd.index("-o") + 1])
        entries = []
        for key, req in requests.items():
            member = out / req.stem
            member.mkdir()
            report = fake_report(plan, key, tmp_path)
            report["corners"][0]["artifacts"] = {"log": "ngspice.log"}
            (member / "ngspice.log").write_text(logs[key])
            (member / "report.json").write_text(json.dumps(report))
            entries.append({"dir": req.stem, "request": str(req), "status": "pass", "job_ids": [key]})
        (out / "set-manifest.json").write_text(json.dumps({"schema_version": 1, "requests": entries}))
        stdout.write(fragment)
        return types.SimpleNamespace(returncode=-15, stderr="")

    monkeypatch.setattr(R.klt_driver.subprocess, "run", interrupted)
    with pytest.raises(R.CollectionError, match="no usable envelope"):
        R.submit_all(plan, requests, tmp_path, "batch", a)
    partial = tmp_path / "set/set-report.stdout"
    envelope = tmp_path / "set/set-report.json"
    assert partial.read_text() == fragment
    assert not envelope.exists()
    if legacy:
        partial.rename(envelope)
    monkeypatch.setattr(R.klt_driver.subprocess, "run", lambda *args, **kw: pytest.fail("unexpected fleet call"))
    a.max_in_flight = retry_in_flight
    done = R.submit_all(plan, requests, tmp_path, "batch", a)
    assert {key: R.read_unit(path)[1] for key, path in done.items()} == logs
    assert (envelope if legacy else partial).read_text() == fragment


def test_workdir_is_locked_during_launch_and_record_publication(tmp_path, monkeypatch, capsys):
    plan = plan_v4()
    work = tmp_path / "work"
    monkeypatch.setattr(R, "PLAN_PATH", PLAN)
    monkeypatch.setattr(R, "dirty_code", lambda: [])
    monkeypatch.setattr(R.klt_driver, "find_pdk_or_exit", lambda *a, **kw: None)
    command = ["collect", "--workdir", str(work)]
    for point in plan["points"][1:]:
        command += ["--omit-point", point["name"] + "=fixture exercises the nominal point"]
    launched = []
    published = []

    def competing_collect():
        assert R.main(command + ["--max-in-flight", "4"]) == 1
        assert "is in use by another linearity build or collection" in capsys.readouterr().err

    def run(cmd, *, stdout=None, pass_fds=(), **kwargs):
        assert "--batch-set" not in cmd and len(pass_fds) == 1
        key = Path(cmd[2]).stem.removeprefix("request_")
        if not launched:
            competing_collect()
        launched.append(key)
        data = fake_report(plan, key, work)
        log = work / f"{key}.log"
        log.write_text(fakes.fake_log(plan, key))
        data["corners"][0]["artifacts"] = {"log": str(log)}
        json.dump(data, stdout)
        return types.SimpleNamespace(returncode=0, stderr=None)

    def finalize(plan, work, reqs, texts, reports, pyc, pdk, started, args):
        competing_collect()
        published.extend(reports)
        return 0

    monkeypatch.setattr(R, "finalize", finalize)
    monkeypatch.setattr(R.klt_driver, "subprocess", types.SimpleNamespace(run=run, PIPE=R.subprocess.PIPE))
    assert R.main(command) == 0
    assert launched == published == A.request_keys(plan, R.omitted_points(args(omit_point=command[4::2])))
    assert R.main(["build", "--workdir", str(work), "--timeout-s", "7200"]) == 0


def test_running_client_retains_the_lock_after_collector_exits(tmp_path):
    with R.lock_workdir(tmp_path) as lock_fd:
        client = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                                  stdin=subprocess.PIPE, pass_fds=(lock_fd,))
    try:
        with pytest.raises(R.CollectionError, match="is in use"), R.lock_workdir(tmp_path):
            pytest.fail("a running client must exclude a replacement collector")
    finally:
        client.communicate(timeout=5)
    with R.lock_workdir(tmp_path):
        assert client.returncode == 0


@pytest.mark.parametrize("member_status,member_exit,report_status,corner_status,interrupt", [
    ("error", 4, "error", "error", False),  # the failed execution still returned every log measurement
    ("error", 0, "pass", "pass", False),
    ("error", 0, "pass", "pass", True),  # only the complete stdout says the member was rejected
    ("pass", 4, "pass", "pass", False),
    ("pass", 0, "error", "pass", False),
    ("pass", 0, "pass", "error", False),
])
def test_failed_batch_member_with_readable_log_is_retried_alone(
        tmp_path, monkeypatch, member_status, member_exit, report_status, corner_status, interrupt):
    plan = plan_v4()
    work = tmp_path / "work"
    for name in ("RECORDS", "LOGS", "SNAPS"):
        monkeypatch.setattr(R, name, tmp_path / name.lower())
    monkeypatch.setattr(R, "PLAN_PATH", PLAN)
    monkeypatch.setattr(R, "dirty_code", lambda: [])
    pdk = types.SimpleNamespace(path=tmp_path, model_lib=tmp_path / "cornerHBT.lib")
    monkeypatch.setattr(R.klt_driver, "find_pdk_or_exit", lambda *a, **kw: pdk)
    monkeypatch.setattr(R, "host_ngspice_version", lambda: ["test"])
    attempts = []

    def batch(cmd, *, stdout=None, **kwargs):
        if "--job-status" in cmd:
            return job_status(cmd, "done")
        assert cmd[:3] == ["klt", "sim", "--batch-set"]
        assert len(kwargs["pass_fds"]) == 1
        keys = [Path(path).stem.removeprefix("request_") for path in cmd[3:cmd.index("--backend")]]
        attempts.append(keys)
        entries = []
        first = len(attempts) == 1
        out = Path(cmd[cmd.index("-o") + 1])
        for key in keys:
            member = out / f"request_{key}" / "report.json"
            member.parent.mkdir(parents=True, exist_ok=True)
            log = member.with_suffix(".log")
            log.write_text(fakes.fake_log(plan, key, a1=10.0, a3=-2000.0, floor_v=1e-9))
            data = fake_report(plan, key, work)
            data["corners"][0]["artifacts"] = {"log": log.name}
            data["environment"]["remote"]["job_id"] = key
            failed = first and key == "low_two"
            if failed:
                data["status"] = report_status
                data["corners"][0]["status"] = corner_status
            member.write_text(json.dumps(data))
            entries.append({"request": str(work / f"request_{key}.json"), "report": str(member),
                            "job_id": key, "job_ids": [key],
                            "status": member_status if failed else "pass", "exit_code": member_exit if failed else 0})
        manifest = [{"request": e["request"], "dir": str(Path(e["report"]).parent),
                     "job_id": key, "job_ids": [key], "status": "pass"} for key, e in zip(keys, entries)]
        (out / "set-manifest.json").write_text(json.dumps({"schema_version": 1, "requests": manifest}))
        json.dump({"status": member_status if first else "pass", "requests": entries}, stdout)
        if first and interrupt:
            stdout.flush()
            raise KeyboardInterrupt
        return types.SimpleNamespace(returncode=member_exit if first else 0, stderr="")

    monkeypatch.setattr(R.klt_driver, "subprocess", types.SimpleNamespace(run=batch, PIPE=R.subprocess.PIPE))
    cmd = ["collect", "--workdir", str(work), "--max-in-flight", "4"]
    for point in plan["points"][1:]:
        cmd += ["--omit-point", point["name"] + "=fixture exercises nominal repeat"]
    if interrupt:
        with pytest.raises(KeyboardInterrupt):
            R.main(cmd)
        assert not list(work.glob("report_*.json"))
    else:
        assert R.main(cmd) == 1
        assert {p.stem for p in work.glob("report_*.json")} == {"report_" + k for k in attempts[0] if k != "low_two"}
    assert not R.RECORDS.exists()
    assert not (work / "report_low_two.json").exists()

    assert R.main(cmd) == 0
    assert attempts[1:] == [["low_two"]]
    rid = next(R.RECORDS.glob("*.md")).stem
    assert R.verify_record(rid) == []

    report = R.SNAPS / rid / "report_low_two.json"
    data = json.loads(report.read_text())
    ref = json.loads((BENCH / "records" / f"{plan['nominal_repeat_of']}.json").read_text())
    data["environment"]["remote"]["job_id"] = ref["klt_requests"][0]["remote"]["job_id"]
    data["corners"][0]["status"] = "error"
    report.write_text(json.dumps(data))
    problems = R.verify_record(rid)
    assert any("belongs to the nominal reference" in p for p in problems)
    assert any("corner status 'error'" in p for p in problems)
    assert any("klt_requests differ" in p for p in problems)
