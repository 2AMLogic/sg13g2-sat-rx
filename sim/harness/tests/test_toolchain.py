"""The toolchain-pin subsystem is live (issue #252): ``sim/toolchain.json`` is
generated from ``sim/pdk-artifact.json`` and ``cli run`` refuses on drift.
No PDK, no simulator."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import cli, pdkartifact, report
from harness import toolchain as tc
from harness.pdk import SIM_DIR

PINS = {"pdk_version": "0.3.0", "ngspice_min_major": 46, "python_min": "3.11"}


def test_load_pins_missing_file_is_empty(tmp_path):
    assert tc.load_pins(tmp_path) == {}


def test_load_pins_strips_underscore_keys(tmp_path):
    (tmp_path / "toolchain.json").write_text(json.dumps({"_comment": "x", **PINS}))
    assert tc.load_pins(tmp_path) == PINS


@pytest.mark.parametrize("text", ["{", "[1]"])
def test_load_pins_rejects_malformed(tmp_path, text):
    (tmp_path / "toolchain.json").write_text(text)
    with pytest.raises(tc.PinsError):
        tc.load_pins(tmp_path)


def test_committed_pins_load_and_are_nonempty():
    manifest = pdkartifact.load_manifest(SIM_DIR)
    assert tc.load_pins(SIM_DIR) == {
        "pdk_version": manifest["install_marker"]["value"],
        "ngspice_min_major": manifest["ngspice"]["major"],
        "python_min": manifest["python"]["min"],
    }


def test_parse_ngspice_major():
    assert tc.parse_ngspice_major("ngspice-46") == 46
    assert tc.parse_ngspice_major("garbage") is None
    assert tc.parse_ngspice_major("") is None


def test_version_tuple_multi_digit_minor():
    assert tc._version_tuple("3.9.18") < tc._version_tuple("3.11") < tc._version_tuple("3.11.0")
    assert tc._version_tuple("3.11.0") <= tc._version_tuple("3.12.3")


def _check(pdk="0.3.0", ng="ngspice-46", py="3.12.3"):
    return tc.check(pdk, ng, py, PINS)


def test_check_passes_on_pinned_environment():
    assert _check() == []


def test_check_drifts():
    assert [d.tool for d in _check(pdk="0.2.0")] == ["pdk"]
    assert [d.tool for d in _check(pdk="unknown")] == ["pdk"]
    assert [d.tool for d in _check(ng="ngspice-45")] == ["ngspice"]
    assert [d.tool for d in _check(ng="weird")] == ["ngspice"]
    assert [d.tool for d in _check(py="3.9.18")] == ["python"]


def test_check_with_no_pins_is_empty():
    assert tc.check("x", "y", "0", {}) == []


def test_summary_and_format():
    drifts = _check(py="3.9.18")
    s = tc.summary(drifts, PINS, allowed=True)
    assert s["pinned"] and not s["conforms"] and s["drift_allowed"]
    assert s["drift"][0]["tool"] == "python"
    assert "python" in tc.format_drifts(drifts)
    assert tc.summary([], PINS)["conforms"]


@pytest.mark.parametrize("conforms,word", [(True, "satisfied"), (False, "DRIFTED")])
def test_markdown_renders_toolchain_line(conforms, word, monkeypatch):
    env = {"toolchain": {"pinned": True, "conforms": conforms}}
    text = _render_env_only(env, monkeypatch)
    assert f"- Toolchain pins: **{word}**" in text


def test_markdown_omits_line_when_unpinned(monkeypatch):
    assert "Toolchain pins" not in _render_env_only({"toolchain": {"pinned": False}}, monkeypatch)


def _render_env_only(toolchain_env, monkeypatch=None):
    record = {
        "record_id": "r", "status": "ok", "experiment": "e", "started_utc": "t",
        "wall_seconds": 1, "claim": "c", "statistical_convention": "",
        "grid": {"corners": [{"name": "c"}], "temperatures_c": [27], "supplies_v": [1.0],
                 "points": 1, "points_ok": 1},
        "matrix": {"full": True}, "checks": {"passed": True, "failures": []}, "summary": {},
        "environment": {
            "harness_version": "0", "harness_upstream": "u", "ngspice": "ngspice-46",
            "pdk": {}, "python": "3", "platform": "p", "git": {},
            **toolchain_env,
        },
    }
    monkeypatch.setattr(report, "validate_identity", lambda ident: {
        "status": "verified", "upstream_commit": "c", "manifest": "m", "manifest_sha256": "s",
        "files_verified": 1})
    return report.render_markdown(record)


# --- derivation from pdk-artifact.json ------------------------------------

def _manifest(**over):
    return {
        "upstream": {"commit": "a" * 40},
        "files": {"model.lib": "b" * 64},
        "install_marker": {"value": "0.3.0"},
        "ngspice": {"major": 46},
        "python": {"min": "3.11"},
        **over,
    }


def test_derive_matches_manifest():
    d = pdkartifact.derive_toolchain_pins(_manifest())
    assert {k: v for k, v in d.items() if not k.startswith("_")} == PINS


@pytest.mark.parametrize("over", [
    {"install_marker": {}}, {"install_marker": {"value": ""}},
    {"ngspice": {}}, {"ngspice": {"major": True}}, {"ngspice": {"major": 0}},
    {"python": {}}, {"python": {"min": "three"}}, {"python": {"min": ""}},
])
def test_derive_rejects_malformed(over):
    with pytest.raises(pdkartifact.ArtifactManifestError):
        pdkartifact.derive_toolchain_pins(_manifest(**over))


def test_write_is_idempotent_and_loadable(tmp_path):
    (tmp_path / "pdk-artifact.json").write_text(json.dumps(_manifest()))
    path = pdkartifact.write_toolchain_pins(tmp_path)
    first = path.read_bytes()
    pdkartifact.write_toolchain_pins(tmp_path)
    assert path.read_bytes() == first == pdkartifact.render_toolchain_pins(tmp_path).encode("utf-8")
    assert tc.load_pins(tmp_path) == PINS


# --- cli run reaches the refusal path (toolchain NOT stubbed) -------------

class _Reached(Exception):
    pass


def _boom(*a, **k):
    raise AssertionError("nothing may be simulated or written on drift")


@pytest.fixture
def staged(monkeypatch, tmp_path):
    (tmp_path / "toolchain.json").write_text(json.dumps(PINS))
    monkeypatch.setattr(cli, "SIM_DIR", tmp_path)
    tb = SimpleNamespace(corners=["hbt"], temperatures_c=[27], nominal_supply_v=2.5,
                         supply_tolerance=0.1, experiment_dir=tmp_path, name="t", params={})
    state = SimpleNamespace(version="0.3.0", ngspice="ngspice-46")
    monkeypatch.setattr(cli, "load", lambda exp: tb)
    monkeypatch.setattr(cli, "_resolve_pdk", lambda: SimpleNamespace(version=state.version))
    monkeypatch.setattr(cli, "ngspice_version", lambda: state.ngspice)
    monkeypatch.setattr(cli, "resolve_corners", lambda names: [SimpleNamespace(name=n) for n in names])
    monkeypatch.setattr(cli, "run_grid", _boom)
    monkeypatch.setattr(cli, "allocate_record_id", _boom)
    monkeypatch.setattr(cli, "build_record", _boom)
    monkeypatch.setattr(cli.pdkartifact, "verified_identity", lambda pdk, sim: {})
    state.tmp = tmp_path
    return state


@pytest.mark.parametrize("field,value,needle", [
    ("version", "unknown", "pdk"),
    ("version", "0.2.0", "pdk"),
    ("ngspice", "ngspice-45", "ngspice"),
])
def test_run_refuses_on_local_drift(staged, capsys, field, value, needle):
    setattr(staged, field, value)
    assert cli.main(["run", str(staged.tmp)]) == 3
    err = capsys.readouterr().err
    assert "toolchain drift" in err and needle in err
    assert not (staged.tmp / "corners").exists() and not (staged.tmp / "records").exists()


def test_run_refuses_on_old_python(staged, monkeypatch, capsys):
    monkeypatch.setattr(sys, "version", "3.9.18 (fake)")
    assert cli.main(["run", str(staged.tmp)]) == 3
    assert "python" in capsys.readouterr().err


def test_allow_toolchain_drift_proceeds_past_the_gate(staged, capsys):
    staged.version = "0.2.0"
    # Past the gate the (stubbed) simulator is reached instead of exit 3.
    with pytest.raises(AssertionError, match="nothing may be simulated"):
        cli.main(["run", str(staged.tmp), "--no-write", "--backend", "local",
                      "--allow-toolchain-drift"])


def test_run_refuses_on_remote_engine_drift(staged, monkeypatch, capsys):
    job = SimpleNamespace(environment={"engine_version": "45"}, report_path=Path("r.json"))
    grid = SimpleNamespace(results=[], jobs=[job], engine_versions=lambda: ["45"],
                           execution=lambda *a: {})
    monkeypatch.setattr(cli, "allocate_record_id", lambda *a, **k: "rid")
    monkeypatch.setattr(cli.klt_driver, "run_grid_klt", lambda *a, **k: grid)
    monkeypatch.setattr(cli.klt_driver, "klt_process_names", lambda pts: None)
    monkeypatch.setattr(cli.klt_driver, "klt_client_version", lambda cmd: "x")
    rc = cli.main(["run", str(staged.tmp), "--no-write", "--backend", "batch"])
    assert rc == 3
    assert "off-host engine drifts" in capsys.readouterr().err
