"""Shared test setup for lna-sparam-nf ingest and its artifact store."""

import importlib.util
import json
from pathlib import Path

import pytest
from harness.corners import resolve_corners, supply_points
from harness.testbench import load as load_tb
from harness.tests.test_evidence_store import fake_klt

BENCH = Path(__file__).resolve().parents[1]
SIM = BENCH.parent

_spec = importlib.util.spec_from_file_location("lna_sparam_nf_run", BENCH / "run.py")
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)

FAKE_PDK = object()
IDENTITY = {
    "status": "verified",
    "upstream_commit": "a" * 40,
    "manifest_sha256": "b" * 64,
}

# Save the originals before the fixture patches the shared modules.
REAL_PUT = run.store_mod.put_files
REAL_PREFLIGHT = run.store_mod.preflight
REAL_KLT_CLIENT_VERSION = run.klt_driver.klt_client_version

MANIFEST = json.loads((SIM / "pdk-artifact.json").read_text())
PINNED = MANIFEST["files"]
MODEL_LIB = MANIFEST["model_lib"]


def _staged_assets():
    """What a staging-aware klt would report for the pinned closure: the
    top-level library is rewritten (its .include targets get staged names) and
    carries its source digest; the rest ship byte-for-byte."""
    out = []
    for rel, digest in sorted(PINNED.items()):
        name = rel.rsplit("/", 1)[-1]
        if rel == MODEL_LIB:
            out.append({"name": name, "field": "models.lib", "kind": "library",
                        "sha256": "c" * 64, "rewritten": True, "source_sha256": digest})
        else:
            out.append({"name": name, "field": "models.lib", "kind": "dependency",
                        "sha256": digest, "rewritten": False})
    return out


def _good_env(job="klt-sim-000000000001"):
    return {
        "engine": "ngspice", "engine_version": "46",
        "models_lib_sha256": PINNED[MODEL_LIB],
        "staged_model_inputs": _staged_assets(),
        "remote": {"provider": "aws-batch-fleet", "job_id": job, "runner_klt_version": "0.7.0",
                   "client_klt_version": "0.7.0", "runner_compatibility": "match"},
    }


class _TbIn:
    """The real lna-sparam-nf testbench with its evidence tree moved to tmp."""

    def __init__(self, tb, exp):
        self._tb, self.experiment_dir = tb, exp

    def __getattr__(self, name):
        return getattr(self._tb, name)


def _write_reports(tmp_path, tb, env_for=None, log_text=None):
    """One klt report per supply, 9 corners each, logs with every measurement."""
    if log_text is None:
        log_text = "\n".join(f"m_{n} = 1.0" for n in tb.measure) + "\n"
    reports = []
    for vdd in supply_points(tb.nominal_supply_v, tb.supply_tolerance):
        tag = f"{vdd:.2f}v"
        out = tmp_path / f"out_{tag}"
        out.mkdir()
        corners = []
        for c in resolve_corners(list(tb.corners)):
            for t in tb.temperatures_c:
                log = out / f"{c.name}_{t}.log"
                log.write_text(log_text)
                corners.append(
                    {
                        "process": c.name,
                        "temperature_c": t,
                        "artifacts": {"log": str(log)},
                        "runtime_s": 1.0,
                    }
                )
        path = tmp_path / f"report_{tag}.json"
        env = env_for(tag) if env_for is not None else _good_env(f"klt-sim-{tag}")
        path.write_text(json.dumps({"status": "ok", "corners": corners, "environment": env}))
        # The body deck characterize writes beside every report; ingest's
        # issue-#141 gate compares it against the reloaded testbench.
        (tmp_path / f"body_{tag}.spice").write_text(run.klt_body(tb, vdd))
        reports.append((vdd, path))
    return reports


@pytest.fixture
def local_install_matches(monkeypatch, tmp_path):
    """Local install on the pin; nothing may touch the real evidence tree."""
    monkeypatch.setattr(run, "_pdk", lambda: FAKE_PDK)
    monkeypatch.setattr(run.pdkartifact, "verified_identity", lambda pdk, sim: IDENTITY)
    monkeypatch.setattr(run.klt_driver, "klt_client_version", lambda cmd: "klt 0.7.0")
    monkeypatch.setattr(run, "ngspice_version", lambda: "ngspice-46")
    monkeypatch.setattr(run, "git_provenance", lambda root: {"commit": "0" * 40, "short": "0000000"})
    tb = _TbIn(load_tb(BENCH), tmp_path / "exp")
    (tb.experiment_dir / "records").mkdir(parents=True)
    # Stored evidence (issue #226): a private repo root / scratch tree and a
    # fake `klt artifact put`; nothing reaches a broker.
    monkeypatch.delenv("KLT_ARTIFACT_BROKER", raising=False)  # never the real store
    monkeypatch.setattr(run.harness_cli, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(run.harness_cli, "STAGE_DIR", tmp_path / "stage")
    monkeypatch.setattr(run.store_mod, "preflight", lambda *a, **k: None)
    objects = {}
    monkeypatch.setattr(
        run.store_mod, "put_files",
        lambda files, root, klt="klt": REAL_PUT(files, root, klt=klt, run=fake_klt(objects)))
    return tb
