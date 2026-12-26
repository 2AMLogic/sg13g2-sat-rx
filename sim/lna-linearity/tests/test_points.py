"""Declared PVT points (issue #399): check-plan gate, per-point requests/decks, record round trip.

Closed-form fake logs; no simulator, PDK or network."""

from __future__ import annotations

import copy
import datetime as dt
import json
import types
from pathlib import Path

import pytest

import analysis as A
import fakes
import linearity as L
import run as R

BENCH = Path(__file__).resolve().parents[1]
PLAN = BENCH / "testbench" / "plan-v4.json"


def plan_v4() -> dict:
    return L.load_plan(PLAN)


def args(**kw):
    base = dict(klt_cmd="echo klt-test", backend="batch", timeout_s=60, no_stage_models=True,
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
    return {"status": "pass", "corners": [{"process": point["process"], "temperature_c": point["temperature_c"]}],
            "environment": {"engine": "ngspice", "engine_version": "46", "models_lib_sha256": "a" * 64,
                            "netlist_sha256": R.sha256_file(work / f"body_{key}.spice"), "remote": {"job_id": key}}, "provenance": {}}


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
            texts[k] = fakes.fake_log(plan, k, a1=10.0, a3=-4000.0 if k.startswith("hot.") else -2000.0, **kw)
    pdk = types.SimpleNamespace(path=tmp_path, model_lib=tmp_path / "cornerHBT.lib")
    rc = R.finalize(plan, work, reqs, texts, reports, R.python_controls(plan), pdk, dt.datetime.now(dt.timezone.utc), a)
    return rc, texts, reports


def test_multi_point_record_round_trips_and_names_the_worst_point(tmp_path, monkeypatch):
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
    md = (tmp_path / "records" / f"{rid}.md").read_text()
    assert "NOT COLLECTED: fleet refused the corner" in md and "### Worst declared point per quantity" in md

    snap = R.SNAPS / rid
    (snap / "report_vdd-low.low_two.json").write_bytes((snap / "report_low_two.json").read_bytes())
    assert any("vdd-low.low_two" in p and "netlist_sha256" in p for p in R.verify_record(rid))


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
    report.write_text(json.dumps(fake_report(plan, key, tmp_path)))
    assert R.submit_all(plan, request, tmp_path, "batch", a) == {key: report}

    wrong = fake_report(plan, "low_two", tmp_path)
    if key.startswith("hot."):
        # Isolate the corner check from the independent deck hash check.
        wrong["environment"]["netlist_sha256"] = R.sha256_file(tmp_path / f"body_{key}.spice")
    report.write_text(json.dumps(wrong))
    with pytest.raises(R.CollectionError, match=key):
        R.submit_all(plan, request, tmp_path, "batch", a)
