"""The unified finalize() mints correct stage-1, stage-2 and stage-3 records from synthetic logs
(issue #351, issue #394).

The REAL finalize -- real analysis, renderer, record and snapshot layout -- runs against the
closed-form fake klt logs of test_headroom.py / test_refinement.py / test_extension.py into
temporary trees, and the real verify_record() then re-derives each synthetic record from its
frozen logs. This guards the stage-specific branches (analysis inputs, ``stage``, small-signal
snapshot files, the linearity-plan snapshot name, renderer and summary line). No simulator, PDK
or network; the committed records are not modified.
"""

from __future__ import annotations

import importlib.util
import json
import types
from pathlib import Path

import pytest

import headroom as H
from test_extension import A1, HP as HP3, stage3_texts
from test_headroom import HP as HP1, LP, all_texts, hist_from as hist1_from
from test_refinement import HP as HP2, LP as LP2, SNAP2, hist_from as hist2_from, stage2_texts

COMMITTED = sorted(p.stem for p in (H.BENCH_DIR / "records").glob("*.json") if not p.name.endswith("-sweeps.json"))


def load_run():
    spec = importlib.util.spec_from_file_location("lna_headroom_run", H.BENCH_DIR / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("rid", COMMITTED)
def test_committed_markdown_regenerates_byte_for_byte(rid):
    run = load_run()
    rec = json.loads((run.RECORDS / f"{rid}.json").read_text())
    render = {1: run.render_md, 2: run.render_md_v2, 3: run.render_md_v3}[rec["stage"]]
    assert render(rid, rec["status"], rec).encode("utf-8") == (run.RECORDS / f"{rid}.md").read_bytes()


def mint_record(R, tmp_path: Path, monkeypatch, hp: dict, lp: dict, texts: dict, *, dut_path=None, selected=None) -> str:
    """Run the real write_requests + finalize on fakes into tmp_path; return the record id."""
    if dut_path is not None:
        monkeypatch.setattr(H, "DUT_PATH", dut_path)
    work = tmp_path / "work"
    work.mkdir()
    args = types.SimpleNamespace(klt_cmd="echo", backend="batch", timeout_s=60, no_stage_models=True,
                                 runner_version_check="warn", wait_for_capacity=600, max_in_flight=1, capacity_retries=3)
    reqs = R.write_requests(hp, lp, work, "batch", args, keys=H.record_keys(hp, selected), selected=selected)
    reports = {}
    for key in H.request_keys(hp):
        rep = {"status": "pass", "corners": [{}], "environment": {
            "engine": "ngspice", "engine_version": "46", "models_lib_sha256": "a" * 64,
            "netlist_sha256": "a" * 64, "remote": {"provider": "aws-batch-fleet", "job_id": f"klt-sim-{key}"}},
               "provenance": {"klt_version": "test"}}
        (work / f"report_{key}.json").write_text(json.dumps(rep))
        reports[key] = rep
    monkeypatch.setattr(R, "RECORDS", tmp_path / "records")
    monkeypatch.setattr(R, "LOGS", tmp_path / "corners")
    monkeypatch.setattr(R, "SNAPS", tmp_path / "netlist-snapshots")
    pdk = types.SimpleNamespace(path=tmp_path, model_lib=tmp_path / "cornerHBT.lib")
    import datetime as dt
    rc = R.finalize(hp, lp, work, reqs, texts, reports, pdk, dt.datetime.now(dt.timezone.utc), args)
    assert rc == 0
    return next(p.stem for p in (tmp_path / "records").glob("*.md"))


def test_finalize_mints_a_stage1_record_that_verifies(tmp_path, monkeypatch, capsys):
    R = load_run()
    texts = all_texts()
    monkeypatch.setattr(H, "load_historical", lambda rid: hist1_from(texts["C00"]))
    rid = mint_record(R, tmp_path, monkeypatch, HP1, LP, texts)
    rec_dir, snap = tmp_path / "records", tmp_path / "netlist-snapshots" / rid
    # The repo's committed plan.json is at plan_version 2; freeze the stage-1 view the record was
    # collected against into the snapshot, exactly as the real stage-1 collection did when the
    # committed plan still had no refinement block.
    (snap / "plan.json").write_text(json.dumps(HP1, indent=2) + "\n")
    rec = json.loads((rec_dir / f"{rid}.json").read_text())
    assert rec["stage"] == 1 and rec["status"] == "COLLECTED" and rec["spec_rows_claimed_met"] == []
    assert [r["key"] for r in rec["klt_requests"]] == H.request_keys(HP1)
    assert (rec_dir / f"{rid}-sweeps.json.gz").is_file()
    assert not (snap / "sparam_fixture.spice").exists() and not (snap / "sparam_tb.json").exists()
    for key in H.request_keys(HP1):
        for stem in ("body_{}.spice", "request_{}.json", "report_{}.json"):
            assert (snap / stem.format(key)).is_file()
        assert (tmp_path / "corners" / rid / f"{key}.log.gz").is_file()
    for c in H.candidates(HP1):
        assert (snap / f"variant_{c['id']}.spice").is_file()
    md = (rec_dir / f"{rid}.md").read_text()
    assert "stage 1 screening" in md and "stage 2 refinement" not in md
    assert "shortlist" in capsys.readouterr().out
    assert R.verify_record(rid) == []


@pytest.mark.skipif(not H.refinement(HP2), reason="plan has no refinement block")
def test_finalize_mints_a_stage2_record_that_verifies(tmp_path, monkeypatch, capsys):
    R = load_run()
    texts = stage2_texts()
    monkeypatch.setattr(H, "load_stage1_historical", lambda hp: hist2_from(texts["C00_one"]))
    # the stage-2 flow is replayed on ITS frozen pre-#79 deck, as verify_record does for the committed record
    rid = mint_record(R, tmp_path, monkeypatch, HP2, LP2, texts, dut_path=SNAP2 / "lna_stage1.spice")
    rec_dir, snap = tmp_path / "records", tmp_path / "netlist-snapshots" / rid
    # freeze the stage-2 plan the record was minted against into the snapshot, exactly as the real
    # stage-2 collection did when the committed plan still was version 2
    (snap / "plan.json").write_text(json.dumps(HP2, indent=2) + "\n")
    rec = json.loads((rec_dir / f"{rid}.json").read_text())
    assert rec["stage"] == 2 and rec["status"] == "COLLECTED" and rec["spec_rows_claimed_met"] == []
    assert [r["key"] for r in rec["klt_requests"]] == H.request_keys(HP2)
    assert (snap / "sparam_fixture.spice").is_file() and (snap / "sparam_tb.json").is_file()
    for key in H.request_keys(HP2):
        for stem in ("body_{}.spice", "request_{}.json", "report_{}.json"):
            assert (snap / stem.format(key)).is_file()
        assert (tmp_path / "corners" / rid / f"{key}.log.gz").is_file()
    md = (rec_dir / f"{rid}.md").read_text()
    assert "stage 2 refinement" in md and "stage 1 screening" not in md
    assert "ranked" in capsys.readouterr().out
    assert R.verify_record(rid) == []


def test_finalize_mints_a_stage3_record_that_verifies(tmp_path, monkeypatch, capsys):
    R = load_run()
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)})
    monkeypatch.setattr(H, "load_historical", lambda rid: hist)
    rid = mint_record(R, tmp_path, monkeypatch, HP3, LP, texts, selected="C08")
    rec_dir, snap = tmp_path / "records", tmp_path / "netlist-snapshots" / rid
    rec = json.loads((rec_dir / f"{rid}.json").read_text())
    assert rec["stage"] == 3 and rec["status"] == "COLLECTED" and rec["spec_rows_claimed_met"] == []
    assert [r["key"] for r in rec["klt_requests"]] == H.request_keys(HP3)
    assert rec["negative_control"]["pass"] and rec["refinement"]["candidate"] == "C08" and rec["refinement"]["verdict"] == "converged"
    assert (snap / "linearity-plan-v3.json").is_file() and not (snap / "linearity-plan-v2.json").exists()
    assert (snap / "sparam_fixture.spice").is_file() and (snap / "sparam_tb.json").is_file()
    assert "Rd vdd oc 200 m=1" in (snap / "body_ref_one.spice").read_text() and "Rd vdd oc 200 m=1" in (snap / "body_sparam_ref.spice").read_text()
    for key in H.request_keys(HP3):
        for stem in ("body_{}.spice", "request_{}.json", "report_{}.json"):
            assert (snap / stem.format(key)).is_file()
        assert (tmp_path / "corners" / rid / f"{key}.log.gz").is_file()
    md = (rec_dir / f"{rid}.md").read_text()
    assert "stage 3" in md and "stage 2 refinement" not in md and "stage 1 screening" not in md
    for sec in ("## Declaration", "## Controls and baseline reproduction", "## DC voltage allocation", "## Gain versus stress tradeoff",
                "## Provenance and raw artifacts", "## Small-signal gain, NF and stability"):
        assert sec in md
    assert "`stress_valid_p1db_meets_row8`" in md and "**C08**" in md and "Negative control" in md
    assert "refined C08 (converged)" in capsys.readouterr().out
    assert R.verify_record(rid) == []


def test_finalize_mints_a_stage3_record_with_nothing_refined_that_verifies(tmp_path, monkeypatch):
    R = load_run()
    texts, hist = stage3_texts(control_kw=dict(a1=A1 * 1.5))  # the failing control refines nothing
    monkeypatch.setattr(H, "load_historical", lambda rid: hist)
    rid = mint_record(R, tmp_path, monkeypatch, HP3, LP, texts)
    rec = json.loads((tmp_path / "records" / f"{rid}.json").read_text())
    assert rec["status"] == "CONTROLS_FAILED" and rec["refinement"]["candidate"] is None
    assert [r["key"] for r in rec["klt_requests"]] == H.screening_keys(HP3)
    assert not (tmp_path / "corners" / rid / "ref_one.log.gz").exists()
    assert "No candidate was refined" in (tmp_path / "records" / f"{rid}.md").read_text()
    assert R.verify_record(rid) == []


def test_verify_record_names_a_stage_mismatch_and_a_wrong_refinement_deck(tmp_path, monkeypatch):
    R = load_run()
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)})
    monkeypatch.setattr(H, "load_historical", lambda rid: hist)
    rid = mint_record(R, tmp_path, monkeypatch, HP3, LP, texts, selected="C08")
    snap = tmp_path / "netlist-snapshots" / rid
    assert R.verify_record(rid) == []
    body = (snap / "body_ref_one.spice").read_text()
    (snap / "body_ref_one.spice").write_text(body.replace("Rd vdd oc 200 m=1", "Rd vdd oc 150 m=1"))
    assert any("body_ref_one.spice" in p for p in R.verify_record(rid))
    (snap / "body_ref_one.spice").write_text(body)
    hp = json.loads((snap / "plan.json").read_text())
    hp["refinement"]["stage"] = 2
    (snap / "plan.json").write_text(json.dumps(hp))
    assert any("differs from its frozen plan" in p for p in R.verify_record(rid))
