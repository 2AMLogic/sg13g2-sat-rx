from contextlib import contextmanager
from pathlib import Path
import sys
from types import SimpleNamespace

import json

import pytest

from harness import klt_driver as kd, klt_retry


def test_request_shape_and_options():
    r = kd.klt_request("b.spice", ["a", "b"], (27.0,), "batch", 60, sentinel_name="s_v",
                       sentinel_node="v(vdd)", runner_version_check="warn")
    assert r["measurements"][0]["spice"] == ".meas tran s_v FIND v(vdd) AT=2p"
    assert r["options"] == {"timeout_s": 60, "keep_artifacts": True, "stage_model_inputs": True}
    assert r["batch"] == {"runner_version_check": "warn"}
    assert r["corners"] == {"process": ["a", "b"], "temperature_c": [27.0]}


def test_request_local_has_no_batch_block_and_staging_off():
    r = kd.klt_request("b.spice", ["a"], [27.0], "local", 60, sentinel_name="s", sentinel_node="v(x)",
                       stage_models=False, runner_version_check="warn")
    assert "batch" not in r and "stage_model_inputs" not in r["options"]


def test_body_supply(tmp_path):
    p = tmp_path / "b.spice"
    p.write_text("* x\n.param vdd_val=2.25\n")
    assert kd.body_supply(p) == 2.25
    p.write_text("nothing\n")
    with pytest.raises(SystemExit):
        kd.body_supply(p)


def test_pdk_provenance(tmp_path):
    m = tmp_path / "models"
    m.mkdir()
    (m / "a.lib").write_text("a")
    pdk = SimpleNamespace(model_lib=m / "a.lib", path=tmp_path)
    prov = kd.pdk_provenance(pdk, ("a.lib", "missing.lib"))
    assert list(prov["model_sha256"]) == ["a.lib"] and prov["fetched_version_file"] is None
    (tmp_path / ".fetched-version").write_text("v1\n")
    assert kd.pdk_provenance(pdk, ("a.lib",))["fetched_version_file"] == "v1"


def _fake_run(monkeypatch, rc, stdout, stderr=""):
    calls = []

    def run(cmd, stdout=None, stderr=None, text=None, **kw):  # noqa: ARG001
        calls.append(cmd)
        stdout.write(_fake_run.out)
        return SimpleNamespace(returncode=rc, stderr=_fake_run.err)

    _fake_run.out, _fake_run.err = stdout, stderr
    monkeypatch.setattr(kd.subprocess, "run", run)
    return calls


def test_submit_request_reuses_report_with_corners(tmp_path, monkeypatch):
    report = tmp_path / "report_k.json"
    report.write_text('{"corners": []}')
    calls = _fake_run(monkeypatch, 0, "{}")
    assert kd.submit_request(tmp_path / "r.json", report, "k", "batch", "klt", tmp_path) == report
    assert calls == []


def test_submit_request_runs_and_logs_stderr(tmp_path, monkeypatch):
    report = tmp_path / "report_k.json"
    calls = _fake_run(monkeypatch, 0, '{"corners": []}', "warn")
    assert kd.submit_request(tmp_path / "r.json", report, "k", "batch", "klt --x", tmp_path) == report
    assert calls[0][:2] == ["klt", "--x"] and calls[0][calls[0].index("--backend") + 1] == "batch"
    assert (tmp_path / "stderr_k.log").read_text() == "warn"


def test_submit_request_failure_renames_report_and_raises(tmp_path, monkeypatch):
    report = tmp_path / "report_k.json"
    _fake_run(monkeypatch, 3, '{"corners": []}', "boom")
    with pytest.raises(kd.CollectionError, match="exit 3"):
        kd.submit_request(tmp_path / "r.json", report, "k", "batch", "klt", tmp_path)
    assert not report.exists() and (tmp_path / "report_k.failed.json").is_file()


def test_submit_request_dry_run_prints_command_without_running(tmp_path, monkeypatch, capsys):
    report = tmp_path / "report_k.json"
    calls = _fake_run(monkeypatch, 0, '{"corners": []}')
    got = kd.submit_request(tmp_path / "r.json", report, "k", "batch", "klt", tmp_path,
                            wait_for_capacity=600, dry_run=True, reuse_existing=False)
    assert got == report
    assert calls == []
    assert not report.exists()
    out = capsys.readouterr().out
    assert "$ klt sim " in out and "--wait-for-capacity 600" in out


def test_submit_request_no_reuse_submits_when_report_has_corners(tmp_path, monkeypatch):
    report = tmp_path / "report_k.json"
    report.write_text('{"corners": []}')
    calls = _fake_run(monkeypatch, 0, '{"corners": [{"process": "hbt_typ"}]}')
    got = kd.submit_request(tmp_path / "r.json", report, "k", "batch", "klt", tmp_path,
                            reuse_existing=False)
    assert got == report
    assert len(calls) == 1
    assert "hbt_typ" in report.read_text()


def test_read_unit_returns_report_and_log_text(tmp_path):
    import json
    log = tmp_path / "out" / "corner.log"
    log.parent.mkdir()
    log.write_text("m_gain = 12.3\n")
    report = tmp_path / "report_a.json"
    payload = {"status": "pass", "corners": [{"process": "hbt_typ", "artifacts": {"log": "out/corner.log"}}]}
    report.write_text(json.dumps(payload))
    data, text = kd.read_unit(report)
    assert data == payload
    assert text == "m_gain = 12.3\n"


def test_read_unit_rejects_wrong_corner_count_or_missing_log(tmp_path):
    import json
    report = tmp_path / "report_a.json"
    report.write_text(json.dumps({"error": "no corners"}))
    with pytest.raises(kd.CollectionError, match="expected exactly one corner unit"):
        kd.read_unit(report)

    report.write_text(json.dumps({"corners": [{"artifacts": {}}, {"artifacts": {}}]}))
    with pytest.raises(kd.CollectionError, match="expected exactly one corner unit"):
        kd.read_unit(report)

    report.write_text(json.dumps({"corners": [{"artifacts": {}, "diagnostics": "failed"}]}))
    with pytest.raises(kd.CollectionError, match="no log returned"):
        kd.read_unit(report)


def test_read_units_returns_meta_and_corner_entries(tmp_path):
    import json
    log_a = tmp_path / "a.log"
    log_b = tmp_path / "sub" / "b.log"
    log_b.parent.mkdir()
    log_a.write_text("log A")
    log_b.write_text("log B")
    report = tmp_path / "report_m.json"
    payload = {
        "status": "pass",
        "environment": {"engine": "ngspice"},
        "provenance": {"git": "abc"},
        "corners": [
            {"process": "hbt_typ", "temperature_c": 27, "status": "pass",
             "artifacts": {"log": str(log_a)}},
            {"process": "hbt_bcs", "temperature_c": -40.0, "status": "ok",
             "artifacts": {"log": "sub/b.log"}},
        ],
    }
    report.write_text(json.dumps(payload))
    meta, units = kd.read_units(report)
    assert meta == {"status": "pass", "environment": {"engine": "ngspice"}, "provenance": {"git": "abc"}}
    assert units == [
        {"process": "hbt_typ", "temp_c": 27.0, "status": "pass", "log_path": log_a, "text": "log A"},
        {"process": "hbt_bcs", "temp_c": -40.0, "status": "ok", "log_path": log_b.resolve(), "text": "log B"},
    ]


def test_read_units_rejects_missing_corners_or_log(tmp_path):
    import json
    report = tmp_path / "report_m.json"
    report.write_text(json.dumps({"error": "bad"}))
    with pytest.raises(kd.CollectionError, match="no corners in klt report"):
        kd.read_units(report)

    report.write_text(json.dumps({"corners": [{"process": "hbt_wcs", "temperature_c": 85, "artifacts": {}}]}))
    with pytest.raises(kd.CollectionError, match="hbt_wcs/85: no log"):
        kd.read_units(report)


def test_corner_log_path_resolves_relative_against_report_dir(tmp_path):
    report = tmp_path / "sub" / "report.json"
    assert kd.corner_log_path({"artifacts": {"log": "c.log"}}, report) == (tmp_path / "sub" / "c.log").resolve()


def test_corner_log_path_keeps_absolute_and_reports_missing(tmp_path):
    report = tmp_path / "report.json"
    absolute = tmp_path / "abs.log"
    assert kd.corner_log_path({"artifacts": {"log": str(absolute)}}, report) == absolute
    assert kd.corner_log_path({"artifacts": {}}, report) is None
    assert kd.corner_log_path({"artifacts": None}, report) is None
    assert kd.corner_log_path({}, report) is None


def _fake_version_run(monkeypatch, *, stdout="", stderr="", exc=None):
    """Stub subprocess.run for a --version query; returns the calls it saw."""
    calls = []

    def run(cmd, capture_output=None, text=None, check=None):
        calls.append((list(cmd), capture_output, text, check))
        if exc is not None:
            raise exc
        return SimpleNamespace(returncode=0, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(kd.subprocess, "run", run)
    return calls


def test_klt_client_version_reports_the_stdout_of_the_shlex_split_command(monkeypatch):
    calls = _fake_version_run(monkeypatch, stdout="klt 0.7.0\n")
    assert kd.klt_client_version("uvx --from klayout-tools==0.5.0 klt") == "klt 0.7.0"
    assert calls == [(["uvx", "--from", "klayout-tools==0.5.0", "klt", "--version"], True, True, False)]


def test_klt_client_version_falls_back_to_stderr(monkeypatch):
    _fake_version_run(monkeypatch, stdout="", stderr="klt 0.7.0\n")
    assert kd.klt_client_version("klt") == "klt 0.7.0"


def test_klt_client_version_is_unknown_on_empty_output(monkeypatch):
    _fake_version_run(monkeypatch)
    assert kd.klt_client_version() == "unknown"


def test_klt_client_version_is_unavailable_when_klt_cannot_be_executed(monkeypatch):
    exc = FileNotFoundError(2, "No such file or directory", "klt")
    _fake_version_run(monkeypatch, exc=exc)
    assert kd.klt_client_version("klt") == f"unavailable ({exc})"


def test_klt_client_version_survives_a_command_that_is_not_on_path():
    # No stub: the OSError is the real one subprocess.run raises
    assert kd.klt_client_version("no-such-klt-on-this-host").startswith("unavailable (")


@pytest.mark.parametrize("version, supported", [
    ("0.10.1", False), ("0.10.2.dev1+gdeadbeef", False), ("unknown", False), (None, False),
    ("0.10.2", True), ("0.10.12", True), ("0.10.13.dev24+gb7b6c5dbee44", True),
])
def test_per_job_log_retention_version(version, supported):
    assert (kd.log_retention_client_problem(version) is None) == supported


def _set_env(tmp_path, keys, *, statuses=None, missing=()):
    """An aggregate --batch-set envelope with one member report per key."""
    statuses = statuses or {}
    entries = []
    for i, key in enumerate(keys):
        member = tmp_path / "set" / f"request_{key}" / "report.json"
        entry = {"index": i, "request": str((tmp_path / f"request_{key}.json").resolve()),
                 "status": statuses.get(key, "pass"), "exit_code": 0,
                 "job_id": f"klt-sim-{i}", "job_ids": [f"klt-sim-{i}"],
                 "report": str(member), "error": None}
        if key in missing:
            entry.update(report=None, status="error", exit_code=1,
                         error={"code": "batch_no_capacity", "message": "no capacity"})
        else:
            member.parent.mkdir(parents=True, exist_ok=True)
            member.write_text('{"corners": [{"process": "%s"}]}' % key)
        entries.append(entry)
    return {"schema_version": 1, "status": "pass", "request_count": len(keys),
            "refused_codes": [], "requests": entries}


def _set_requests(tmp_path, keys):
    out = []
    for key in keys:
        req = tmp_path / f"request_{key}.json"
        req.write_text("{}")
        out.append((key, req))
    return out


@pytest.mark.parametrize("state,terminal,retry", [
    ("running", False, False), ("done", True, False), ("failed", True, True), ("timeout", True, True),
])
def test_attach_failure_needs_confirmed_terminal_failure_before_resubmission(
        tmp_path, monkeypatch, state, terminal, retry):
    import json
    requests = _set_requests(tmp_path, ["x"])
    req = requests[0][1]
    (tmp_path / "set").mkdir()
    # Interruption between KLT persisting job_ids and updating the scalar job_id.
    entry = {"request": str(req), "status": "running", "job_id": None, "job_ids": ["saved-1"]}
    manifest = tmp_path / "set/set-manifest.json"
    manifest.write_text(json.dumps({"schema_version": 1, "requests": [entry]}))
    req.write_text('{"netlist": "body.spice"}')
    (tmp_path / "body.spice").write_text("* submitted\n")
    kd.record_submission(tmp_path, [req])
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if "--attach" in cmd:
            return SimpleNamespace(returncode=1, stderr="poll failed")
        assert "--job-status" in cmd
        status = {"job_id": "saved-1", "terminal": terminal, "state": state}
        return SimpleNamespace(returncode=0, stdout=json.dumps(status))

    monkeypatch.setattr(kd.subprocess, "run", run)
    if retry:
        assert kd.cached_reports(requests, tmp_path) == {}
    else:
        with pytest.raises(kd.CollectionError, match="poll failed"):
            kd.submit_set(requests, tmp_path)
    assert calls[0][3:5] == ["--job-status", "saved-1"]
    if state in ("failed", "timeout"):
        assert len(calls) == 1  # a failed job is never attached to
    else:
        assert calls[1][-2:] == ["--attach", "saved-1"]
        assert calls[2][3:5] == ["--job-status", "saved-1"]
    assert manifest.is_file()


def _job_fleet(monkeypatch, state, job="saved-1"):
    """Stub klt: one known job in *state*; records every call."""
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if "--job-status" in cmd:
            status = {"job_id": job, "terminal": state != "running", "state": state}
            return SimpleNamespace(returncode=0, stdout=json.dumps(status))
        return SimpleNamespace(returncode=4, stderr="batch_poll_timeout")

    monkeypatch.setattr(kd.subprocess, "run", run)
    return calls


def _timed_out_member(tmp_path):
    """A completed envelope whose member only records that the client stopped polling."""
    requests = _set_requests(tmp_path, ["x"])
    req = requests[0][1]
    req.write_text('{"netlist": "body.spice"}')
    (tmp_path / "body.spice").write_text("* submitted\n")
    kd.record_submission(tmp_path, [req])
    member = tmp_path / "set" / req.stem
    member.mkdir(parents=True)
    (member / "batch-receipt.json").write_text('{"job_id": "saved-1"}')
    (member / "report.json").write_text(json.dumps({
        "status": "error", "environment": {"remote": {"job_id": "saved-1", "state": "running"}},
        "corners": [{"status": "error", "diagnostics": [{"code": "batch_poll_timeout"}]}]}))
    entry = {"request": str(req), "status": "error", "job_id": "saved-1", "job_ids": ["saved-1"]}
    (tmp_path / "set/set-manifest.json").write_text(json.dumps({"schema_version": 1, "requests": [entry]}))
    (tmp_path / "set-report.json").write_text(json.dumps({"status": "error", "requests": [entry]}))
    return requests


@pytest.mark.parametrize("state", ["running", "done"])
def test_completed_envelope_with_an_uncollected_job_attaches_instead_of_launching(tmp_path, monkeypatch, state):
    requests = _timed_out_member(tmp_path)
    calls = _job_fleet(monkeypatch, state)
    with pytest.raises(kd.CollectionError, match="batch_poll_timeout"):
        kd.submit_set(requests, tmp_path)
    assert [c for c in calls if "--attach" in c] and not [c for c in calls if "--batch-set" in c]


def test_omitted_request_keeps_its_staged_job_across_later_sets(tmp_path, monkeypatch):
    hot, warm, nominal = _set_requests(tmp_path, ["hot.low_two", "warm", "nominal"])
    launches = []
    recovered = []

    def run(cmd, *, stdout=None, **kw):
        if "--job-status" in cmd:
            recovered.append(cmd[-3:])
            return SimpleNamespace(returncode=0, stdout='{"job_id":"J1","state":"running","terminal":false}')
        out = Path(cmd[cmd.index("-o") + 1])
        if "--attach" in cmd:
            assert cmd[2] == str(hot[1]) and cmd[-1] == "J1"
            assert out == launches[0][1] / hot[1].stem
            json.dump({"status": "pass", "corners": [{}],
                       "environment": {"remote": {"job_id": "J1"}}}, stdout)
            return SimpleNamespace(returncode=0, stderr="")
        request, = cmd[3:cmd.index("--backend")]
        launches.append((Path(request), out))
        member_dir = out / Path(request).stem
        member_dir.mkdir()
        failed = request == str(hot[1])
        status = "error" if failed else "pass"
        entry = {"request": request, "dir": str(member_dir), "status": status,
                 "exit_code": int(failed), "job_id": "J1" if failed else None,
                 "job_ids": ["J1"] if failed else []}
        (out / "set-manifest.json").write_text(json.dumps({"schema_version": 1, "requests": [entry]}))
        if failed:
            entry["error"] = {"code": "batch_no_capacity"}
        else:
            report = member_dir / "report.json"
            report.write_text('{"status":"pass","corners":[{}]}')
            entry["report"] = str(report)
        json.dump({"status": status, "requests": [entry]}, stdout)
        return SimpleNamespace(returncode=int(failed), stderr="")

    monkeypatch.setattr(kd.subprocess, "run", run)
    with pytest.raises(kd.CollectionError, match="batch_no_capacity"):
        kd.submit_set([hot], tmp_path)
    for other in (warm, nominal):
        assert set(kd.submit_set([other], tmp_path)) == {other[0]}
    assert recovered == []
    reports = kd.submit_set([hot, warm, nominal], tmp_path)
    assert recovered == [["J1", "--format", "json"]]
    assert [req for req, _ in launches] == [hot[1], warm[1], nominal[1]]
    assert len({out for _, out in launches}) == 3
    assert json.loads(reports[hot[0]].read_text())["environment"]["remote"]["job_id"] == "J1"


def test_serial_retry_finds_the_job_in_its_submission_receipt(tmp_path, monkeypatch):
    requests = _set_requests(tmp_path, ["x"])
    kd.record_submission(tmp_path, [requests[0][1]])
    (tmp_path / "out_x").mkdir()
    (tmp_path / "out_x/batch-receipt.json").write_text('{"job_id": "saved-1"}')
    calls = _job_fleet(monkeypatch, "running")
    with pytest.raises(kd.CollectionError, match="batch_poll_timeout"):
        kd.cached_reports(requests, tmp_path)
    attach = [c for c in calls if "--attach" in c]
    assert len(attach) == 1 and attach[0][attach[0].index("-o") + 1] == str((tmp_path / "out_x").resolve())


@pytest.mark.parametrize("condition", ["lost acknowledgement", "receipt", "unknown prior status", "running prior job"])
def test_not_launched_history_never_dispatches_with_uncertain_or_existing_work(tmp_path, monkeypatch, condition):
    monkeypatch.setenv("KLT_BATCH_JOB_BUCKET", "fixture")
    requests = _set_requests(tmp_path, ["x"])
    req = requests[0][1]
    kd.record_submission(tmp_path, [req])
    directory = tmp_path / "set" / req.stem
    directory.mkdir(parents=True)
    entry = {"request": str(req), "status": "error", "error": {"code": "not_launched"},
             "job_ids": ["J2", "J1"], "job_id": None,
             "shards": [{"job_id": "J1", "last_state": "cancelled"}, {"job_id": "J2", "last_state": "pending"}]}
    (tmp_path / "set/set-report.json").write_text(json.dumps({"requests": [entry]}))
    if condition == "lost acknowledgement":
        (directory / "launch-J2.started").touch()
    if condition == "receipt":
        (directory / "batch-receipt.json").write_text('{"job_id":"J2"}')
    attached = []

    def run(cmd, *, stdout=None, **kwargs):
        if "--job-status" in cmd:
            job = cmd[cmd.index("--job-status") + 1]
            if job == "J1" and condition == "unknown prior status":
                return SimpleNamespace(returncode=1, stderr="status unavailable")
            prior_state = "running" if condition == "running prior job" else "cancelled"
            state = prior_state if job == "J1" else "pending"
            return SimpleNamespace(returncode=0, stdout=json.dumps({
                "job_id": job, "state": state, "terminal": state == "cancelled"}))
        assert cmd[-2] == "--attach", f"unexpected dispatch: {cmd}"
        attached.append(cmd[-1])
        json.dump({"status": "pass", "corners": [{}], "environment": {"remote": {"job_id": cmd[-1]}}}, stdout)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(kd.subprocess, "run", run)
    if condition == "unknown prior status":
        with pytest.raises(kd.CollectionError, match="cannot confirm batch status"):
            kd.cached_reports(requests, tmp_path)
        assert not attached
    else:
        assert kd.cached_reports(requests, tmp_path) == {"x": tmp_path / "report_x.json"}
        assert attached == ["J1" if condition == "running prior job" else "J2"]


@pytest.mark.parametrize("state", ["pending", "launched", "running", None])
def test_retry_launch_checks_klt_inventory_at_dispatch(tmp_path, monkeypatch, state):
    req = tmp_path / "request.json"
    req.write_text('{"options": {"timeout_s": 60}}')
    marker = tmp_path / "launch-J1.started"
    config = SimpleNamespace(bucket="bucket", jobs_prefix="jobs", provision_script="provision")
    launches = []

    @contextmanager
    def guard(check):
        batch.check = check
        yield

    def launch(config, job, *, on_phase):
        # KLT checks admission at the paid dispatch, after the phase is
        # recorded. A lost acknowledgement must leave the marker in place.
        on_phase("launching")
        batch.check()
        launches.append(job)
        raise OSError("lost acknowledgement")

    batch = SimpleNamespace(
        resolve_batch_config=lambda *a, **kw: config,
        _read_fleet_config=lambda path: {"BATCH_JOB_BUCKET": "bucket", "BATCH_JOBS_PREFIX": "jobs"},
        _submitted_job_config=lambda cfg, job: cfg, _run_subprocess=None, launch_job=launch)
    klt = SimpleNamespace(sim_batch=batch, sim_batch_observer=SimpleNamespace(guard_attached_launch=guard),
                          sim_batch_cancel=SimpleNamespace(withdrawal_state=lambda *a: state))
    monkeypatch.setitem(sys.modules, "klayout_tools", klt)
    if state == "pending":
        with pytest.raises(OSError, match="lost acknowledgement"):
            klt_retry.retry_launch(req, "J1", marker, 600)
        assert launches == ["J1"]
        assert marker.is_file()
        with pytest.raises(FileExistsError):
            klt_retry.retry_launch(req, "J1", marker, 600)
        assert launches == ["J1"]
    elif state is None:
        with pytest.raises(RuntimeError, match="cannot confirm queued-only"):
            klt_retry.retry_launch(req, "J1", marker, 600)
        assert launches == []
        assert not marker.exists()
    else:
        klt_retry.retry_launch(req, "J1", marker, 600)
        assert launches == []


@pytest.mark.parametrize("change", ["deck", "unrecorded"])
def test_live_job_is_not_attached_to_inputs_it_was_not_submitted_with(tmp_path, monkeypatch, change):
    requests = _timed_out_member(tmp_path)
    if change == "deck":
        (tmp_path / "body.spice").write_text("* rewritten\n")
    else:
        (tmp_path / kd.SUBMITTED_INPUTS).unlink()
    calls = _job_fleet(monkeypatch, "running")
    with pytest.raises(kd.CollectionError, match="not bound to the submitted"):
        kd.submit_set(requests, tmp_path)
    assert all("--job-status" in c for c in calls)


def test_submit_set_copies_every_member_report_into_the_workdir(tmp_path, monkeypatch):
    import json
    keys = ["a__2.250v", "b__2.500v"]
    calls = _fake_run(monkeypatch, 0, json.dumps(_set_env(tmp_path, keys)))
    done = kd.submit_set(_set_requests(tmp_path, keys), tmp_path, klt_cmd="klt",
                         max_in_flight=2, capacity_retries=3, wait_for_capacity=600)
    assert sorted(done) == keys
    for key in keys:
        assert done[key] == tmp_path / f"report_{key}.json"
        assert kd.report_has_corners(done[key])
    cmd = calls[0]
    assert cmd[:3] == ["klt", "sim", "--batch-set"]
    assert cmd[cmd.index("--backend") + 1] == "batch"
    assert cmd[cmd.index("--max-in-flight") + 1] == "2"
    assert cmd[cmd.index("--capacity-retries") + 1] == "3"
    assert cmd[cmd.index("--wait-for-capacity") + 1] == "600"


@pytest.mark.parametrize("legacy_copy", [False, True])
def test_batch_cache_keeps_each_members_relative_artifacts_on_resume(tmp_path, monkeypatch, legacy_copy):
    import json
    keys = ["low_two", "vdd-low.low_two"]
    measurements = ["iip3 = -8.58", "iip3 = -14.79"]
    requests = _set_requests(tmp_path, keys)
    env = _set_env(tmp_path, keys)
    for key, entry, measurement in zip(keys, env["requests"], measurements):
        member = Path(entry["report"])
        (member.parent / "ngspice.log").write_text(measurement)
        corner = {"process": "hbt_typ", "temperature_c": 27, "artifacts": {"log": "ngspice.log"}}
        member.write_text(json.dumps({"corners": [corner]}))
        if legacy_copy:
            (tmp_path / f"report_{key}.json").write_bytes(member.read_bytes())
        entry["report"] = str(member.relative_to(tmp_path))
    # The top-level name exists and even contains a valid measurement.
    (tmp_path / "ngspice.log").write_text(measurements[0])
    calls = _fake_run(monkeypatch, 0, json.dumps(env))
    for attempt in range(2):
        reports = kd.submit_set(requests, tmp_path)
        assert [kd.read_unit(reports[key])[1] for key in keys] == measurements
        if attempt == 0:
            (tmp_path / "ngspice.log").unlink()
    assert len(calls) == (0 if legacy_copy else 1)


def test_submit_set_skips_requests_whose_report_is_already_complete(tmp_path, monkeypatch):
    import json
    keys = ["a__2.250v", "b__2.500v"]
    (tmp_path / "report_a__2.250v.json").write_text('{"corners": []}')
    calls = _fake_run(monkeypatch, 0, json.dumps(_set_env(tmp_path, ["b__2.500v"])))
    done = kd.submit_set(_set_requests(tmp_path, keys), tmp_path, max_in_flight=4)
    assert sorted(done) == keys
    submitted = [c for c in calls[0] if c.endswith(".json")]
    assert submitted == [str((tmp_path / "request_b__2.500v.json").resolve())]


def test_submit_set_submits_nothing_when_every_report_is_complete(tmp_path, monkeypatch):
    for key in ("a", "b"):
        (tmp_path / f"report_{key}.json").write_text('{"corners": []}')
    calls = _fake_run(monkeypatch, 0, "{}")
    assert sorted(kd.submit_set(_set_requests(tmp_path, ["a", "b"]), tmp_path)) == ["a", "b"]
    assert calls == []


def test_submit_set_refused_member_raises_and_keeps_the_finished_ones(tmp_path, monkeypatch):
    import json
    keys = ["a__2.250v", "b__2.500v"]
    env = _set_env(tmp_path, keys, missing=("b__2.500v",))
    env["refused_codes"] = ["batch_no_capacity"]
    _fake_run(monkeypatch, 4, json.dumps(env), "refused")
    with pytest.raises(kd.CollectionError, match="batch_no_capacity"):
        kd.submit_set(_set_requests(tmp_path, keys), tmp_path, max_in_flight=2, capacity_retries=3)
    # the member that finished is kept on disk, so --workdir resumes it
    assert kd.report_has_corners(tmp_path / "report_a__2.250v.json")
    assert not (tmp_path / "report_b__2.500v.json").exists()
    assert (tmp_path / "stderr_set.log").read_text() == "refused"


def test_submit_set_missing_envelope_entry_is_a_failure(tmp_path, monkeypatch):
    import json
    keys = ["a", "b"]
    env = _set_env(tmp_path, ["a"])
    _fake_run(monkeypatch, 0, json.dumps(env))
    with pytest.raises(kd.CollectionError, match="no envelope entry for b"):
        kd.submit_set(_set_requests(tmp_path, keys), tmp_path, max_in_flight=2)


def test_unsuccessful_set_with_only_passing_members_cannot_be_reused(tmp_path, monkeypatch):
    import json
    keys = ["a", "b"]
    _fake_run(monkeypatch, 4, json.dumps(_set_env(tmp_path, keys)))
    with pytest.raises(kd.CollectionError, match="contradicts passing members"):
        kd.submit_set(_set_requests(tmp_path, keys), tmp_path, validate_report=lambda key, path: None)
    assert not list(tmp_path.glob("report_*.json"))


def test_submit_set_unusable_envelope_raises(tmp_path, monkeypatch):
    _fake_run(monkeypatch, 1, "not json", "usage error")
    with pytest.raises(kd.CollectionError, match="no usable envelope"):
        kd.submit_set(_set_requests(tmp_path, ["a"]), tmp_path)


def test_submit_set_rejects_a_non_positive_in_flight_bound(tmp_path):
    with pytest.raises(kd.CollectionError, match="max_in_flight"):
        kd.submit_set(_set_requests(tmp_path, ["a"]), tmp_path, max_in_flight=0)
