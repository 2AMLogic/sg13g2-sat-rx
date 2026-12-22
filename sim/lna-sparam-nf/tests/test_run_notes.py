"""run.py's record-note branches and the batch capacity wait (issues #22, #28, #250).

A record can relate to an earlier one in exactly three ways, and run.py's
ingest must stamp the right note on each: ``--supersedes`` is a method
CORRECTION (same DUT; the logs are compared under lna_nf.py's linear-F
relation and disagreement refuses the record), ``--supersedes-new-dut`` is a
NEW core revision of the DUT (same bench and method; the note says the circuit
-- not the method -- changed, and the agreement comparison is deliberately NOT
run, because a real core change must be allowed to violate it), and neither
flag is a new design that supersedes nothing. Also pinned here: every
``--backend batch`` characterize submit carries ``--wait-for-capacity`` (the
host rule), the default is 600 s, a local backend submit does not, and the
two supersedes flags refuse each other.

No PDK, no simulator, no klt, no broker.
"""

from __future__ import annotations

import argparse

import pytest
from sparam_ingest_fakes import (
    FAKE_PDK,
    IDENTITY,
    REAL_KLT_CLIENT_VERSION,
    REAL_PREFLIGHT,
    _write_reports,
    run,
)
from sparam_ingest_fakes import local_install_matches as local_install_matches  # noqa: PLC0414 (pytest fixture)

OLD_RECORD = "20261010-012923-6cad7fc"


def _capture_record(monkeypatch):
    seen = {}

    def fake_build_record(*a, **k):
        seen.update(k)
        return {"status": "pass"}

    def fake_write_record(record, exp):
        p = exp / "records" / "TESTID.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
        return p

    monkeypatch.setattr(run, "allocate_record_id", lambda *a, **k: "TESTID")
    monkeypatch.setattr(run, "build_record", fake_build_record)
    monkeypatch.setattr(run, "write_record", fake_write_record)
    monkeypatch.setattr(run, "write_netlist_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(run.stage1_tables, "render", lambda *a, **k: "")
    return seen


def _args(**kw):
    return argparse.Namespace(supersedes=kw.get("supersedes", ""),
                              supersedes_new_dut=kw.get("supersedes_new_dut", ""),
                              claim="", klt_cmd="klt")


# --- the new-core-revision branch (issue #250) -------------------------------


def test_new_dut_note_names_superseded_record_and_reason(local_install_matches, monkeypatch,
                                                         tmp_path):
    tb = local_install_matches
    seen = _capture_record(monkeypatch)

    def _boom(*a, **k):
        raise AssertionError("the agreement comparison must not run on a new core revision")

    monkeypatch.setattr(run.lna_nf, "compare_to_superseded", _boom)
    reports = _write_reports(tmp_path, tb)
    assert run.ingest(tb, reports, _args(supersedes_new_dut=OLD_RECORD)) == 0
    assert seen["supersedes"] == OLD_RECORD
    notes = "\n".join(seen["extensions"].notes)
    assert "NEW-CORE-REVISION RECORD (issue #250)" in notes
    assert OLD_RECORD in notes
    assert "stays valid as evidence for the earlier core" in notes
    assert "CORRECTION RECORD" not in notes
    assert "supersedes NOTHING" not in notes
    # The provenance note the bare/new-design path carries applies here too.
    assert "NF expression used (post-#22, corrected)" in notes


def test_new_dut_branch_does_not_weaken_the_correction_check(local_install_matches, monkeypatch,
                                                             tmp_path, capsys):
    """With --supersedes (correction) the comparison MUST still run and fold its
    problems into the refuse-to-write list: the new flag sits beside it, never
    in place of it."""
    tb = local_install_matches
    monkeypatch.setattr(run, "build_record",
                        lambda *a, **k: pytest.fail("correction must refuse before any record"))
    monkeypatch.setattr(run, "write_record",
                        lambda *a, **k: pytest.fail("correction must refuse before any record"))
    comparison = {
        "compared": 729,
        "worst": {"nf_f": 1e-9, "nf_db": 1e-9, "sparam_db": 1e-9, "k": 1e-9},
        "tolerances": {"nf_f": run.lna_nf.TOL_F, "sparam_db": run.lna_nf.TOL_DB,
                       "k": run.lna_nf.TOL_K},
        "problems": ["hbt_typ_27c_2.50v: deliberately injected disagreement"],
    }
    called = {}

    def fake_compare(new, old_dir):
        called["ran"] = True
        return comparison

    monkeypatch.setattr(run.lna_nf, "compare_to_superseded", fake_compare)
    reports = _write_reports(tmp_path, tb)
    assert run.ingest(tb, reports, _args(supersedes=OLD_RECORD)) == 1
    assert called.get("ran")
    err = capsys.readouterr().err
    assert "deliberately injected disagreement" in err
    assert "NO record written" in err


# --- the other two branches stay byte-identical ------------------------------


def test_correction_note_branch_unchanged(local_install_matches, monkeypatch, tmp_path, capsys):
    tb = local_install_matches
    seen = _capture_record(monkeypatch)
    comparison = {
        "compared": 729,
        "worst": {"nf_f": 1.2e-6, "nf_db": 1e-9, "sparam_db": 3e-7, "k": 2e-7},
        "tolerances": {"nf_f": run.lna_nf.TOL_F, "sparam_db": run.lna_nf.TOL_DB,
                       "k": run.lna_nf.TOL_K},
        "problems": [],
    }
    monkeypatch.setattr(run.lna_nf, "compare_to_superseded", lambda new, old_dir: comparison)
    reports = _write_reports(tmp_path, tb)
    assert run.ingest(tb, reports, _args(supersedes=OLD_RECORD)) == 0
    assert seen["supersedes"] == OLD_RECORD
    notes = "\n".join(seen["extensions"].notes)
    assert "CORRECTION RECORD (issue #22)" in notes and OLD_RECORD in notes
    assert "Comparison with the superseded logs" in notes
    assert "NEW-CORE-REVISION RECORD" not in notes
    assert "NEW-DESIGN RECORD" not in notes


def test_bare_ingest_still_says_supersedes_nothing(local_install_matches, monkeypatch, tmp_path):
    tb = local_install_matches
    seen = _capture_record(monkeypatch)
    reports = _write_reports(tmp_path, tb)
    assert run.ingest(tb, reports, _args()) == 0
    assert seen["supersedes"] == ""
    notes = "\n".join(seen["extensions"].notes)
    assert "NEW-DESIGN RECORD (issue #28)" in notes and "supersedes NOTHING" in notes
    assert "NEW-CORE-REVISION RECORD" not in notes
    assert "CORRECTION RECORD" not in notes


# --- klt --version failure handling during ingest (issue #360) ----------------


def test_ingest_without_klt_on_path_fails_closed_at_store_preflight(
        local_install_matches, monkeypatch, tmp_path, capsys):
    """On a host without `klt` on PATH, klt_client_version returns
    `unavailable (...)` instead of raising FileNotFoundError, and ingest then
    reaches _store_preflight(args.klt_cmd), reports EVIDENCE STORE UNAVAILABLE,
    returns EXIT_STORE (10), and writes no record."""
    tb = local_install_matches
    versions = []

    def real_version(cmd="klt"):
        v = REAL_KLT_CLIENT_VERSION(cmd)
        versions.append(v)
        return v

    monkeypatch.setattr(run.klt_driver, "klt_client_version", real_version)
    monkeypatch.setattr(run.store_mod, "preflight", REAL_PREFLIGHT)
    monkeypatch.setattr(run.stage1_tables, "render", lambda *a, **k: "")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("KLT_ARTIFACT_BROKER", "http://127.0.0.1:9")
    monkeypatch.chdir(tmp_path)
    reports = _write_reports(tmp_path, tb)

    rc = run.ingest(tb, reports, _args())

    assert rc == run.harness_cli.EXIT_STORE == 10
    assert versions == ["unavailable ([Errno 2] No such file or directory: 'klt')"]
    err = capsys.readouterr().err
    assert "EVIDENCE STORE UNAVAILABLE" in err
    assert "`klt` is not on PATH" in err
    assert list((tb.experiment_dir / "records").iterdir()) == []
    assert not (tmp_path / "stage").exists()
    assert not (tmp_path / "manifests").exists()


def test_ingest_records_unavailable_client_note_when_version_query_fails_and_store_succeeds(
        local_install_matches, monkeypatch, tmp_path):
    """When evidence storage is available, a failed `klt --version` query still
    stamps ``client `unavailable (...)` `` into the record note instead of
    aborting ingest after report validation."""
    tb = local_install_matches
    seen = _capture_record(monkeypatch)

    def fail_version(cmd, *a, **k):
        raise OSError(13, "Permission denied", cmd[0])

    monkeypatch.setattr(run.klt_driver, "klt_client_version", REAL_KLT_CLIENT_VERSION)
    monkeypatch.setattr(run.klt_driver.subprocess, "run", fail_version)
    reports = _write_reports(tmp_path, tb)
    assert run.ingest(tb, reports, _args()) == 0
    notes = "\n".join(seen["extensions"].notes)
    assert "client `unavailable ([Errno 13] Permission denied: 'klt')`" in notes


# --- flag surface -------------------------------------------------------------


def test_supersedes_flags_are_mutually_exclusive(tmp_path):
    report = tmp_path / "report_2.50v.json"
    report.write_text("{}")
    with pytest.raises(SystemExit):
        run.main(["ingest", str(report), "--supersedes", "A", "--supersedes-new-dut", "B"])
    with pytest.raises(SystemExit):
        run.main(["characterize", "--supersedes", "A", "--supersedes-new-dut", "B"])


def test_wait_for_capacity_defaults_to_600():
    args = run.build_parser().parse_args(["characterize"])
    assert args.wait_for_capacity == 600
    assert run.build_parser().parse_args(
        ["characterize", "--supersedes-new-dut", OLD_RECORD]).supersedes_new_dut == OLD_RECORD


def _stub_characterize(monkeypatch, tmp_path, cmds):
    class Done:
        returncode, stderr = 0, ""

    def fake_run(cmd, *a, **k):
        cmds.append(list(cmd))
        return Done()

    monkeypatch.setattr(run.klt_driver.subprocess, "run", fake_run)
    monkeypatch.setattr(run, "SCRATCH", tmp_path)
    monkeypatch.setattr(run.store_mod, "preflight", lambda *a, **k: None)
    monkeypatch.setattr(run, "ingest", lambda *a, **k: 0)
    return fake_run


def test_batch_submit_carries_wait_for_capacity(monkeypatch, tmp_path):
    monkeypatch.setattr(run, "_pdk", lambda: FAKE_PDK)
    monkeypatch.setattr(run.pdkartifact, "verified_identity", lambda pdk, sim: IDENTITY)
    cmds = []
    _stub_characterize(monkeypatch, tmp_path, cmds)
    assert run.main(["characterize", "--backend", "batch"]) == 0
    sim_cmds = [c for c in cmds if "sim" in c]
    assert len(sim_cmds) == 3  # one per supply point
    for cmd in sim_cmds:
        assert "--wait-for-capacity" in cmd
        assert cmd[cmd.index("--wait-for-capacity") + 1] == "600"


def test_local_backend_submit_omits_wait_for_capacity(monkeypatch, tmp_path):
    monkeypatch.setattr(run, "_pdk", lambda: FAKE_PDK)
    monkeypatch.setattr(run.pdkartifact, "verified_identity", lambda pdk, sim: IDENTITY)
    cmds = []
    _stub_characterize(monkeypatch, tmp_path, cmds)
    assert run.main(["characterize", "--backend", "local"]) == 0
    for cmd in (c for c in cmds if "sim" in c):
        assert "--wait-for-capacity" not in cmd


def test_dry_run_prints_commands_with_wait_for_capacity_without_submitting(monkeypatch, tmp_path, capsys):
    cmds = []
    _stub_characterize(monkeypatch, tmp_path, cmds)
    assert run.main(["characterize", "--backend", "batch", "--dry-run"]) == 0
    assert cmds == []
    previews = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("$ ")]
    assert len(previews) == 3
    for line in previews:
        assert "--wait-for-capacity 600" in line


def test_characterize_submits_even_when_report_already_exists(monkeypatch, tmp_path):
    real_dt = run._dt.datetime

    class FixedDatetime:
        @staticmethod
        def now(tz=None):
            return real_dt(2026, 1, 2, 3, 4, 5, tzinfo=tz)

    monkeypatch.setattr(run, "_pdk", lambda: FAKE_PDK)
    monkeypatch.setattr(run.pdkartifact, "verified_identity", lambda pdk, sim: IDENTITY)
    monkeypatch.setattr(run._dt, "datetime", FixedDatetime)
    work = tmp_path / "klt-20260102-030405"
    work.mkdir()
    for tag in ("2.25v", "2.50v", "2.75v"):
        (work / f"report_{tag}.json").write_text('{"corners": []}')
    cmds = []
    _stub_characterize(monkeypatch, tmp_path, cmds)
    assert run.main(["characterize", "--backend", "batch"]) == 0
    assert len(cmds) == 3


def test_characterize_failure_renames_report_and_returns_1(monkeypatch, tmp_path, capsys):
    class Failed:
        returncode, stderr = 3, "fleet error"

    monkeypatch.setattr(run, "_pdk", lambda: FAKE_PDK)
    monkeypatch.setattr(run.pdkartifact, "verified_identity", lambda pdk, sim: IDENTITY)
    monkeypatch.setattr(run.klt_driver.subprocess, "run", lambda *a, **k: Failed())
    monkeypatch.setattr(run, "SCRATCH", tmp_path)
    monkeypatch.setattr(run.store_mod, "preflight", lambda *a, **k: None)
    assert run.main(["characterize", "--backend", "batch"]) == 1
    assert "fleet error" in capsys.readouterr().err
    failed = list(tmp_path.glob("klt-*/report_*.failed.json"))
    assert len(failed) == 1
