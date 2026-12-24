"""Negative controls for the lna-headroom layout of check_evidence_formats.py (issue #394).

The adapter is run directly on a temporary copy of the committed bench, so no whole-tree copy is
needed: the unbroken bench passes; the committed records stay valid when the LIVE
``testbench/plan.json`` is replaced by an unrelated declaration (each record is keyed by its own
frozen plan, not by the live one); and a synthetic stage-3 record minted by the REAL
``run.py finalize`` from closed-form fake logs is accepted, then broken one way at a time. No
simulator, PDK or network; the real tree is never modified.

Run: python3 -m pytest .github/scripts/tests/test_check_lnaheadroom_adapter.py -q
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parents[1]
BENCH = REPO / "sim" / "lna-headroom"
sys.path.insert(0, str(SCRIPTS))
for p in (str(BENCH), str(BENCH.parent), str(BENCH / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_evidence_formats as chk  # noqa: E402
from evidence_checks.common import Problems  # noqa: E402
from evidence_checks.lna_headroom import HEADROOM_OUTCOMES, headroom_keys, headroom_stage  # noqa: E402

EXP = "sim/lna-headroom"
STAGE1, STAGE2 = "20261011-053527-d60e79a", "20261031-222819-864b44f"


def problems_of(root: Path) -> list[str]:
    probs = Problems()
    chk.ADAPTERS["lna-headroom"](probs, root, root / EXP)
    return probs.items


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(BENCH, root / EXP, ignore=shutil.ignore_patterns("_build", "__pycache__"))
    return root


def load_run():
    spec = importlib.util.spec_from_file_location("lna_headroom_run_for_checker", BENCH / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mint_stage3(tmp_path: Path, monkeypatch, *, invalid: bool = False) -> str:
    """A stage-3 record minted by the real finalize from the closed-form fakes, into tmp_path."""
    import headroom as H
    from test_extension import A1, HP as HP3, stage3_texts
    from test_finalize import mint_record
    from test_headroom import LP

    control_kw = dict(a1=A1 * 1.5) if invalid else None  # a failing control refines nothing
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)}, control_kw=control_kw)
    monkeypatch.setattr(H, "load_historical", lambda rid: hist)
    return mint_record(load_run(), tmp_path, monkeypatch, HP3, LP, texts, selected=None if invalid else "C08")


def install(tree: Path, tmp_path: Path, rid: str) -> Path:
    for d in ("netlist-snapshots", "corners"):
        shutil.copytree(tmp_path / d / rid, tree / EXP / d / rid)
    for f in (tmp_path / "records").glob(f"{rid}*"):
        shutil.copyfile(f, tree / EXP / "records" / f.name)
    return tree / EXP / "records" / f"{rid}.json"


def test_stage3_record_with_nothing_refined_is_accepted(tree, tmp_path, monkeypatch):
    rid = mint_stage3(tmp_path, monkeypatch, invalid=True)
    rec_path = install(tree, tmp_path, rid)
    rec = json.loads(rec_path.read_text())
    assert rec["status"] == "CONTROLS_FAILED" and rec["refinement"]["candidate"] is None
    assert not (tree / EXP / "corners" / rid / "ref_one.log.gz").exists()
    assert problems_of(tree) == []
    # screening evidence stays unconditional
    (tree / EXP / "corners" / rid / "C12.log.gz").unlink()
    assert any("C12.log.gz" in p and "missing raw log" in p for p in problems_of(tree))
    # claiming a refinement brings the refinement evidence back into the requirement
    rec["refinement"]["candidate"] = "C08"
    rec_path.write_text(json.dumps(rec))
    found = problems_of(tree)
    assert any("ref_one.log.gz" in p for p in found), found
    assert any("is not a declared candidate of a COLLECTED record" in p for p in found), found


def test_committed_bench_passes(tree):
    assert problems_of(tree) == []


def test_keys_come_from_each_frozen_plan_not_the_live_one(tree):
    live = json.loads((tree / EXP / "testbench" / "plan.json").read_text())
    assert headroom_stage(live) == 3
    (tree / EXP / "testbench" / "plan.json").write_text(json.dumps(
        {"name": "lna-headroom", "plan_version": 99, "candidates": {"baseline_id": "C99", "table": [{"id": "C99"}]},
         "refinement": {"stage": 3, "single_tone": {"variants": ["base"]}}}) + "\n")
    found = problems_of(tree)
    assert not any("missing frozen evidence file" in p or "does not publish every declared candidate" in p for p in found), found


def test_keys_per_stage():
    live = json.loads((BENCH / "testbench" / "plan.json").read_text())
    keys, cids = headroom_keys(live)
    assert keys == ["control"] + cids + ["ref_one", "sparam_ref", "sparam_C00"] and "C12" in cids
    v2 = json.loads((BENCH / "netlist-snapshots" / STAGE2 / "plan.json").read_text())
    keys, cids = headroom_keys(v2)
    assert headroom_stage(v2) == 2 and cids == ["C08", "C05", "C00"] and "C08_one" in keys and "control_two" in keys
    v1 = json.loads((BENCH / "netlist-snapshots" / STAGE1 / "plan.json").read_text())
    keys, cids = headroom_keys(v1)
    assert headroom_stage(v1) == 1 and keys == ["control"] + cids and len(cids) == 12


def test_missing_frozen_request_file_fails(tree):
    (tree / EXP / "netlist-snapshots" / STAGE2 / "body_C08_one.spice").unlink()
    found = problems_of(tree)
    assert any("body_C08_one.spice" in p and "missing frozen evidence file" in p for p in found), found


def test_record_stage_must_match_its_frozen_plan(tree):
    sp = tree / EXP / "netlist-snapshots" / STAGE2 / "plan.json"
    plan = json.loads(sp.read_text())
    plan["refinement"]["stage"] = 3
    sp.write_text(json.dumps(plan))
    found = problems_of(tree)
    assert any("!= the stage 3 its frozen plan declares" in p for p in found), found


def test_missing_frozen_linearity_plan_fails(tree):
    (tree / EXP / "netlist-snapshots" / STAGE1 / "linearity-plan-v2.json").unlink()
    found = problems_of(tree)
    assert any("no frozen copy of the referenced lna-linearity plan" in p for p in found), found


def test_stage3_classes_are_accepted():
    for oc in ("row8_lower_bound_pass_p1db_undetermined", "no_feasible_candidate", "stress_valid_p1db_meets_row8"):
        assert oc in HEADROOM_OUTCOMES


def test_real_stage3_record_is_accepted_then_broken(tree, tmp_path, monkeypatch):
    rid = mint_stage3(tmp_path, monkeypatch)
    minted = tmp_path / "records"
    snap_from, logs_from = tmp_path / "netlist-snapshots" / rid, tmp_path / "corners" / rid
    shutil.copytree(snap_from, tree / EXP / "netlist-snapshots" / rid)
    shutil.copytree(logs_from, tree / EXP / "corners" / rid)
    for f in minted.glob(f"{rid}*"):
        shutil.copyfile(f, tree / EXP / "records" / f.name)
    rec_path = tree / EXP / "records" / f"{rid}.json"
    assert json.loads(rec_path.read_text())["stage"] == 3
    assert problems_of(tree) == []
    (tree / EXP / "netlist-snapshots" / rid / "body_ref_one.spice").unlink()
    found = problems_of(tree)
    assert any("body_ref_one.spice" in p and "missing frozen evidence file" in p for p in found), found
    shutil.copyfile(snap_from / "body_ref_one.spice", tree / EXP / "netlist-snapshots" / rid / "body_ref_one.spice")
    rec = json.loads(rec_path.read_text())
    unnamed = json.loads(rec_path.read_text())
    unnamed["refinement"]["candidate"] = None
    rec_path.write_text(json.dumps(unnamed))
    assert any("must name a refined candidate" in p for p in problems_of(tree))
    rec.pop("negative_control")
    rec_path.write_text(json.dumps(rec))
    assert any("must publish negative_control" in p for p in problems_of(tree))
