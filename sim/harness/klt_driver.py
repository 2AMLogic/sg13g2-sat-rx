"""Shared plumbing for the per-study ``klt sim`` drivers.

The Ka-band, LNA S-parameter/NF and mixer-topology studies each express their
grid as ``klt sim`` requests and ingest the returned logs. The mechanical
helpers below were hand-copied into each driver; they live here once so a fix
(e.g. to ``stage_model_inputs`` / ``runner_version_check`` handling) cannot
drift between studies. Study-specific parts (the body text, the sentinel
name/node, ``MODEL_FILES``, how corners are named) stay in the drivers, which
keep their historical function names as thin call sites.

Generated request JSON and body text are evidence inputs (their hashes are
cited in ``records/``): changing anything here must keep them byte-identical.

The second half of this module (:func:`run_grid_klt` and its helpers, issue
#134) is the same pattern applied to ``harness.cli run`` itself: a
multi-point harness-native grid is expressed as ``klt sim`` requests (one per
supply value, every process x temperature corner in each), submitted to the
``batch`` fleet, and the returned per-corner logs are parsed back into the
ordinary :class:`runner.PointResult` list the local path produces. Nothing
here writes into the evidence tree; ``cli.cmd_run`` does that only after the
reports have passed the off-host model check.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from . import pdkartifact
from .corners import require_unique_corner_ids
from .pdk import PdkConfigError, PdkNotFound, find_pdk
from .provenance import sha256_file


def body_supply(body: Path) -> float:
    """The ``.param vdd_val=`` supply a generated klt body was written for."""
    for line in body.read_text().splitlines():
        if line.startswith(".param vdd_val="):
            return float(line.split("=", 1)[1])
    raise SystemExit(f"error: no .param vdd_val in {body}")


def find_pdk_or_exit(sim_dir: Path, *, require_artifact: bool = False):
    """``find_pdk`` with a clean ``SystemExit``; optionally run the pinned-model
    integrity gate (``pdkartifact.require``) before any simulator launches."""
    try:
        pdk = find_pdk(sim_dir)
    except (PdkNotFound, PdkConfigError) as exc:
        raise SystemExit(f"error: {exc}")
    if require_artifact:
        pdkartifact.require(pdk, sim_dir)
    return pdk


def klt_request(body_name: str, corner_names: Iterable[str], temps: Iterable[float], backend: str,
                timeout_s: int, *, sentinel_name: str, sentinel_node: str,
                stage_models: bool = True, runner_version_check: str = "") -> dict:
    """One klt sim request. klt's own trailing analysis is a 2 ps transient
    whose only purpose is a sentinel ``.meas tran`` of the supply rail, so klt
    grades every corner on a real value (and the request stays valid for older
    klt clients/runners). The body's own deck does the study."""
    req = {
        "netlist": body_name,
        "backend": backend,
        "models": {"pdk": "ihp-sg13g2", "lib": "libs.tech/ngspice/models/cornerHBT.lib"},
        "corners": {"process": list(corner_names), "temperature_c": list(temps)},
        "analysis": {"kind": "tran", "args": "1p 2p"},
        "measurements": [
            {"name": sentinel_name,
             "spice": f".meas tran {sentinel_name} FIND {sentinel_node} AT=2p", "unit": "V"},
        ],
        "options": {"timeout_s": timeout_s, "keep_artifacts": True},
    }
    if stage_models:
        req["options"]["stage_model_inputs"] = True
    if backend == "batch" and runner_version_check:
        req["batch"] = {"runner_version_check": runner_version_check}
    return req


def pdk_provenance(pdk, model_files: Iterable[str]) -> dict:
    """Where the models came from: variant path, install marker, model hashes."""
    models_dir = pdk.model_lib.parent
    prov = {
        "variant_path": str(pdk.path),
        "fetched_version_file": None,
        "model_sha256": {name: sha256_file(models_dir / name) for name in model_files
                         if (models_dir / name).is_file()},
    }
    fv = pdk.path / ".fetched-version"
    if fv.is_file():
        prov["fetched_version_file"] = fv.read_text().strip()
    return prov


# ---------------------------------------------------------------------------
# harness.cli run --backend batch (issue #134)
# ---------------------------------------------------------------------------

#: Sentinel klt grades every corner on (see :func:`klt_request`). Harness
#: fragments drive their supply from ``vdd_val`` on a ``vdd`` node (see
#: testbench.py); a fragment without one gets an explicit klt corner error,
#: never a silent pass.
HARNESS_SENTINEL_NAME = "harness_rail_v"
HARNESS_SENTINEL_NODE = "v(vdd)"
#: ``AVG`` rather than :func:`klt_request`'s ``FIND ... AT=2p``: ngspice
#: evaluates every ``.meas tran`` card after EVERY transient in the deck,
#: including a bench's own ``.control`` ``tran`` (whose saved window may start
#: well after 2 ps, e.g. ``tran 10p 100n 20n``). ``AT=2p`` is then "out of
#: interval" in that first evaluation and klt grades the corner ``error``
#: although the bench's own ``m_*`` values are all in the log. An average over
#: whatever window was saved is valid in both transients.
HARNESS_SENTINEL_SPICE = f".meas tran {HARNESS_SENTINEL_NAME} AVG {HARNESS_SENTINEL_NODE}"
DEFAULT_KLT_TIMEOUT_S = 1800
#: Concurrent ``klt sim`` CLIENT processes. Each only uploads, polls and
#: downloads; the simulation runs on the fleet, never on this host.
MAX_CONCURRENT_SUBMITS = 4

_TEMP_C_RE = re.compile(r"\btemp_c\b")


class KltGridError(RuntimeError):
    """The grid cannot be submitted, or a request returned no usable report.

    Raised before anything is written into the evidence tree. Never a cue to
    fall back to a local grid.
    """


@dataclass
class KltJob:
    """One ``klt sim`` request and what came back for it."""

    key: str
    supply_v: float
    temp_c: float | None
    request: Path
    body: Path
    report_path: Path
    report: dict = field(default_factory=dict)
    exit_code: int | None = None

    @property
    def environment(self) -> dict:
        env = self.report.get("environment") if isinstance(self.report, dict) else None
        return env if isinstance(env, dict) else {}

    def summary(self) -> dict:
        env = self.environment
        remote = env.get("remote") if isinstance(env.get("remote"), dict) else {}
        return {
            "request": self.request.name,
            "report": self.report_path.name,
            "supply_v": self.supply_v,
            "temp_c": self.temp_c,
            "exit_code": self.exit_code,
            "status": self.report.get("status"),
            "engine": env.get("engine"),
            "engine_version": env.get("engine_version"),
            "job_id": remote.get("job_id"),
            "provider": remote.get("provider"),
            "instance_type": remote.get("instance_type"),
            "runner_klt_version": remote.get("runner_klt_version"),
            "client_klt_version": remote.get("client_klt_version"),
            "runner_compatibility": remote.get("runner_compatibility"),
        }


@dataclass
class KltGridResult:
    results: list            # list[runner.PointResult], grid order
    logs: dict[str, str]     # corner_id -> log text (or an explicit stub)
    jobs: list[KltJob]
    workdir: Path

    def execution(self, backend: str, klt_client: str) -> dict:
        """The ``environment.execution`` block for a record."""
        return {
            "backend": backend,
            "via": "klt sim",
            "klt_client": klt_client,
            "workdir": str(self.workdir),
            "jobs": [job.summary() for job in self.jobs],
        }

    def engine_versions(self) -> list[str]:
        return sorted({str(j.environment.get("engine_version")) for j in self.jobs})


def harness_body(tb, vdd: float, temp_c: float | None = None, design_include: Path | None = None) -> str:
    """Self-contained klt circuit body for one supply (and, when the deck
    reads ``temp_c``, one temperature): the PVT params, the fragment text and
    the bench's own ``.control`` block -- the same ``.param``/``.options``/
    analyses/``let m_*``/``print m_*`` lines :func:`runner.compose_deck` emits.
    klt appends the corner's ``.lib`` section and ``.temp``."""
    lines = [
        f"* {tb.name}: klt sim body, supply {vdd:.2f} V"
        + (f", {temp_c:g} C" if temp_c is not None else "")
        + " -- GENERATED by sim/harness, do not edit",
        f".param vdd_nom={tb.nominal_supply_v!r}",
        f".param vdd_val={vdd!r}",
    ]
    if temp_c is not None:
        lines.append(f".param temp_c={temp_c!r}")
    lines += [f".param {k}={v}" for k, v in tb.params.items()]
    if design_include is not None:
        lines.append(f'.include "{design_include}"')
    lines += [f".options {o}" for o in tb.options]
    lines += ["", tb.netlist.read_text(), "", ".control", "set numdgt=10", "set noaskquit"]
    lines += [f"  {a}" for a in tb.analyses]
    lines += [f"  let m_{n} = {e}" for n, e in tb.measure.items()]
    lines += [f"  print m_{n}" for n in tb.measure]
    lines += [".endc", ""]
    return "\n".join(lines)


def deck_reads_temp_c(tb) -> bool:
    """Does anything in the deck reference the ``temp_c`` parameter? If so a
    request cannot span temperatures (one body per supply x temperature)."""
    texts = [tb.netlist.read_text(), *tb.analyses, *tb.measure.values(),
             *(str(v) for v in tb.params.values()), *tb.options]
    return any(_TEMP_C_RE.search(t) for t in texts)


def klt_process_names(points) -> dict[str, object]:
    """klt process name (the corner's ``.lib`` section) -> harness Corner.

    klt selects one ``.lib`` section per process corner, so a corner with
    several sections, or two corners sharing a section (e.g. a
    ``corners.sabotage`` set), cannot be expressed: refused with
    :class:`KltGridError` rather than mislabelled."""
    by_section: dict[str, object] = {}
    for point in points:
        corner = point.corner
        if len(corner.sections) != 1:
            raise KltGridError(
                f"corner {corner.name!r} selects {len(corner.sections)} model sections "
                f"{list(corner.sections)}; a klt sim request selects exactly one per process "
                "corner. Run it with --backend local.")
        section = corner.sections[0]
        known = by_section.get(section)
        if known is not None and known.name != corner.name:
            raise KltGridError(
                f"corners {known.name!r} and {corner.name!r} both select section {section!r}; "
                "their klt results could not be told apart. Run it with --backend local.")
        by_section[section] = corner
    return by_section


class CollectionError(RuntimeError):
    """A study collection is corrupt or incomplete: exit non-zero, write nothing."""


class CornerLogError(CollectionError):
    """A local log is unavailable or incomplete. The fleet may still hold a good copy."""


class UnretainedLogError(CollectionError):
    """The client confirmed that this job did not return its log."""


def _json_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_bytes())
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def report_has_corners(report: Path) -> bool:
    """True when *report* is a klt report that already carries ``corners``."""
    return report.is_file() and isinstance(_json_object(report).get("corners"), list)


def _cache_set_report(member: Path, report: Path, *, upgrade_copy: bool = False) -> None:
    """Promote a member atomically. Older caches may contain a verbatim copy in the wrong directory."""
    raw = member.read_bytes()
    if upgrade_copy and raw != report.read_bytes():
        return  # a serial result or an already relocated report
    data = json.loads(raw)
    changed = False
    for corner in data["corners"]:
        artifacts = corner.get("artifacts") if isinstance(corner, dict) else None
        if not isinstance(artifacts, dict):
            continue
        for name in ("log", "deck", "raw", "waveform"):
            value = artifacts.get(name)
            if isinstance(value, str) and value and not Path(value).is_absolute():
                artifacts[name] = str((member.parent / value).resolve())
                changed = True
    if changed:
        raw = (json.dumps(data, indent=2) + "\n").encode()
    elif upgrade_copy:
        return
    with tempfile.TemporaryDirectory(dir=report.parent) as staging:
        staged = Path(staging) / report.name
        staged.write_bytes(raw)
        staged.replace(report)


#: Digests of the request and deck each batch submission in a workdir was launched with.
SUBMITTED_INPUTS = "submitted-inputs.json"


def submitted_inputs(work: Path) -> dict:
    """A damaged submission ledger must never be treated as an empty one."""
    path = work / SUBMITTED_INPUTS
    if not path.exists():
        return {}
    saved = _json_object(path)
    if not saved or not isinstance(saved.get("fleet_contexts", {}), dict):
        raise CollectionError(f"unreadable submission digests in {path}")
    return saved


def _input_digests(req: Path) -> dict[str, str]:
    if not req.is_file():
        return {}
    digests = {req.name: sha256_file(req)}
    netlist = _json_object(req).get("netlist")
    if isinstance(netlist, str) and (req.parent / netlist).is_file():
        digests[netlist] = sha256_file(req.parent / netlist)
    return digests


def _fleet_context(req: Path) -> tuple[str, str]:
    """Resolve the namespace and hash the read context used by KLT's batch client."""
    batch = _json_object(req).get("batch")
    if not isinstance(batch, dict):
        batch = {}
    script = batch.get("provision_script_path") or os.environ.get("KLT_BATCH_PROVISION_SCRIPT")
    fleet = {}
    if script:
        config = Path(os.path.abspath(Path(script).expanduser())).with_name("batch-fleet.env")
        # KLT reads literal values beside the provision script without sourcing it.
        names = {"BATCH_JOB_BUCKET", "BATCH_JOBS_PREFIX", "BATCH_REGION", "BATCH_SUBMIT_PROFILE"}
        try:
            lines = config.read_text().splitlines()
        except OSError:
            lines = []
        for line in lines:
            name, _, value = line.partition("=")
            name, value = name.strip(), value.strip().strip('"').strip("'")
            if name in names and "$" not in value and "`" not in value:
                fleet[name] = value
    bucket = batch.get("bucket") or os.environ.get("KLT_BATCH_JOB_BUCKET") or fleet.get("BATCH_JOB_BUCKET")
    prefix = batch.get("jobs_prefix") or fleet.get("BATCH_JOBS_PREFIX") or "jobs"
    region = batch.get("region") or os.environ.get("KLT_BATCH_REGION") or fleet.get("BATCH_REGION") or None
    profile = (batch.get("profile") or os.environ.get("KLT_BATCH_PROFILE")
               or fleet.get("BATCH_SUBMIT_PROFILE") or "batch-runner-submit")
    context = json.dumps([bucket, prefix, region, profile])
    return (f"{bucket}/{prefix}/" if bucket else ""), hashlib.sha256(context.encode()).hexdigest()


def record_submission(work: Path, requests: Iterable[Path]) -> None:
    """Persist what is about to be launched, so a later attach can tell whether the local inputs still match."""
    path = work / SUBMITTED_INPUTS
    saved = submitted_inputs(work)
    fleet = saved.setdefault("fleet_contexts", {})
    for req in requests:
        saved.update(_input_digests(req))
        _, context = _fleet_context(req)
        fleet[req.name] = context
    staged = path.with_suffix(".tmp")
    staged.write_text(json.dumps(saved, indent=2) + "\n")
    staged.replace(path)


def _require_submitted_inputs(work: Path, key: str, req: Path, job: str) -> None:
    """KLT hashes an attached report's deck from the LOCAL file, so it must be the submitted one."""
    saved = submitted_inputs(work)
    current = _input_digests(req)
    netlist = _json_object(req).get("netlist")
    if (not current or (netlist and netlist not in current)
            or any(saved.get(name) != digest for name, digest in current.items())):
        raise CollectionError(
            f"{key}: cannot attach to job {job}: {req.name} and its deck are not bound to the submitted "
            f"digests in {work / SUBMITTED_INPUTS}. Restore the submitted inputs, or wait for the job to end "
            "and start in a new workdir.")


def _set_entries(path: Path, data: dict) -> dict[Path, dict]:
    """Index a manifest or complete envelope by the submitted request path."""
    if not isinstance(data.get("requests"), list):
        raise CollectionError(f"unreadable batch set: {path}")
    if path.name.startswith("set-manifest") and data.get("schema_version") != 1:
        raise CollectionError(f"unsupported batch manifest: {path}")
    by_request = {}
    for entry in data["requests"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("request"), str):
            raise CollectionError(f"invalid request in {path}")
        request = Path(entry["request"]).resolve()
        if request in by_request:
            raise CollectionError(f"duplicate request {request} in {path}")
        by_request[request] = entry
    return by_request


def _manifest_entries(path: Path) -> dict[Path, dict]:
    return _set_entries(path, _json_object(path)) if path.is_file() else {}


@dataclass(frozen=True)
class _BatchSet:
    directory: Path
    requests: dict[Path, dict]
    envelope: dict[Path, dict] | None


def _batch_sets(work: Path) -> list[_BatchSet]:
    root = work / "set"
    sets = []
    for directory in [*sorted(root.glob("attempt-*"), reverse=True), root]:
        envelope = directory / "set-report.json"
        if not envelope.exists():
            # The collector may have stopped after KLT wrote a complete result
            # but before the rename. Its member rejections still apply.
            envelope = directory / "set-report.stdout"
        if directory == root and not envelope.exists():
            envelope = work / "set-report.json"  # legacy workdir
        data = _json_object(envelope)
        # Older collectors could publish truncated stdout under the final name.
        # Only a parsed summary can supersede the durable member state.
        final = _set_entries(envelope, data) if isinstance(data.get("requests"), list) else None
        sets.append(_BatchSet(directory, _manifest_entries(directory / "set-manifest.json"), final))
    previous = root / "set-manifest.previous.json"  # legacy workdir saved one previous set
    if previous.is_file():
        sets.append(_BatchSet(root, _manifest_entries(previous), None))
    return sets


def _member_dir(directory: Path, entry: dict, req: Path) -> Path:
    name = entry.get("dir", req.stem)
    if not isinstance(name, str) or not name:
        raise CollectionError(f"{req.name}: invalid member directory in {directory}")
    out = (directory / name).resolve()
    if not out.is_relative_to(directory.resolve()):
        raise CollectionError(f"{req.name}: batch member directory is outside {directory}")
    return out


def _report_jobs(data: dict) -> list[str]:
    env = data.get("environment")
    remote = env.get("remote") if isinstance(env, dict) else None
    if not isinstance(remote, dict):
        return []
    fleet = remote.get("fleet")
    jobs = fleet if isinstance(fleet, list) else [remote]
    ids = [job["job_id"] for job in jobs if isinstance(job, dict) and job.get("job_id")]
    if any(not isinstance(job, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", job) for job in ids):
        raise CollectionError("invalid job ID in batch report")
    return ids


def _collected_jobs(data: dict) -> list[str]:
    """Jobs whose results were returned. A poll timeout is only a client outcome."""
    corners = data.get("corners")
    if not isinstance(corners, list) or not corners or not all(isinstance(c, dict) for c in corners):
        return []
    unfinished = {"batch_poll_timeout", "batch_job_interrupted"}
    diagnostics = [c.get("diagnostics", []) for c in corners]
    if any(not isinstance(items, list) for items in diagnostics):
        return []
    if any(isinstance(d, dict) and d.get("code") in unfinished for items in diagnostics for d in items):
        return []
    return _report_jobs(data)


def validate_for_promotion(work: Path, key: str, report: Path, validate: Callable[[str, Path], None]) -> None:
    """Keep retrievable results in place. Archive a definitive rejection under its execution ID."""
    try:
        validate(key, report)
    except CornerLogError:
        raise
    except CollectionError:
        _archive_rejection(work, key, report)
        raise


def _archive_rejection(work: Path, key: str, report: Path) -> None:
    jobs = _collected_jobs(_json_object(report))
    if len(jobs) == 1:
        directory = work / "rejected-jobs" / key
        directory.mkdir(parents=True, exist_ok=True)
        report.replace(directory / f"{jobs[0]}.json")
    else:
        # An incomplete response is useful for diagnosis but cannot retire a job.
        report.replace(work / f"report_{key}.rejected.json")


def _rejected_jobs(work: Path, key: str, validate: Callable[[str, Path], None] | None) -> set[str]:
    """Read each job's rejection before considering any older cached copy of its result."""
    jobs = set()
    for path in (work / "rejected-jobs" / key).glob("*.json"):
        if _collected_jobs(_json_object(path)) != [path.stem]:
            raise CollectionError(f"{key}: invalid job identity in archived rejection {path}")
        jobs.add(path.stem)
    if validate:
        for suffix in ("rejected", "failed"):
            # Older serial rejections and nonzero client exits may carry a
            # complete execution result. A poll/transport failure cannot retire it.
            report = work / f"report_{key}.{suffix}.json"
            completed = _collected_jobs(_json_object(report))
            if len(completed) != 1:
                continue
            try:
                validate(key, report)
            except CornerLogError:
                continue
            except CollectionError as exc:
                # A client error can precede an otherwise successful job.
                # Only its explicit artifact verdict retires a nonzero exit.
                if suffix == "failed" and not isinstance(exc, UnretainedLogError):
                    continue
                _archive_rejection(work, key, report)
                jobs.update(completed)
    return jobs


@dataclass(frozen=True)
class _SavedJob:
    directory: Path
    announced_only: bool = False
    refused: bool = False


_CAPACITY_REFUSALS = {"batch_no_capacity", "batch_concurrency_cap"}
_SET_LAUNCH_ERRORS = _CAPACITY_REFUSALS | {"not_launched"}


def _set_jobs(entry: dict) -> list[str]:
    """Every recorded ID, including retired capacity attempts and shard-only announcements."""
    ids = entry.get("job_ids") or []
    shards = entry.get("shards") or []
    if not isinstance(ids, list) or not isinstance(shards, list) or not all(isinstance(s, dict) for s in shards):
        raise CollectionError("invalid batch set job list")
    jobs = [j for j in [*ids, entry.get("job_id"), *(s.get("job_id") for s in shards)] if j is not None]
    if not all(isinstance(j, str) and re.fullmatch(r"[A-Za-z0-9._-]+", j) for j in jobs):
        raise CollectionError("invalid batch set job ID")
    return list(dict.fromkeys(jobs))


def _serial_refusals(progress: str) -> set[str]:
    """Bind the final JSON error of a serial invocation to its own announcement."""
    refused = set()
    for attempt in re.split(r"(?m)(?=^klt: batch job \S+ submitting to )", progress):
        match = re.match(r"klt: batch job (\S+) submitting to ", attempt)
        if not match:
            continue
        # A progress message about a refused attempt can precede a successful
        # launch. Only the client's final structured error proves exhaustion.
        start = attempt.rfind("\n{")
        if start < 0:
            continue
        try:
            data, _ = json.JSONDecoder().raw_decode(attempt, start + 1)
        except ValueError:
            continue
        error = data.get("error")
        if (data.get("schema_version") == 1 and isinstance(error, dict)
                and error.get("command") == "sim" and error.get("code") in _CAPACITY_REFUSALS):
            refused.add(match[1])
    return refused


def _known_jobs(work: Path, key: str, members: list[tuple[Path, dict]]) -> dict[str, _SavedJob]:
    """Find each published job, then any serial attempt known only by its announcement."""
    serial = work / f"out_{key}"
    jobs: dict[str, _SavedJob] = {}
    reports = [work / f"report_{key}.json", serial / "attached.json", work / f"report_{key}.pending.json",
               work / f"report_{key}.failed.json", work / f"report_{key}.rejected.json"]
    for root in dict.fromkeys([*(out for out, _ in members), serial]):
        for receipt in sorted(root.rglob("batch-receipt.json")):
            job = _json_object(receipt).get("job_id")
            if job:
                jobs.setdefault(job, _SavedJob(receipt.parent))
    refused = set()
    observed_after_staging = set()
    for out, entry in members:
        ids = _set_jobs(entry)
        error = entry.get("error")
        code = error.get("code") if isinstance(error, dict) else entry.get("error_code")
        if entry.get("status") == "error" and isinstance(code, str) and code in _SET_LAUNCH_ERRORS:
            # The scheduler can return earlier cancelled IDs alongside the
            # last queued ID. Reconciliation checks all of them before dispatch.
            refused.update(ids)
        observed_after_staging.update(s.get("job_id") for s in entry.get("shards") or []
                                      if s.get("last_state") != "pending" or s.get("interrupted_observations"))
        for job in ids:
            jobs.setdefault(job, _SavedJob(out))
        reports.extend([out / "report.json", out / "attached.json"])
    for report in reports:
        for job in _report_jobs(_json_object(report)):
            jobs.setdefault(job, _SavedJob(serial if report.parent == work else report.parent))
    # KLT announces the descriptor before admission. A capacity refusal can
    # leave no launch receipt. The separate 'submitted' line confirms publication.
    log = work / f"stderr_{key}.log"
    if log.is_file():
        progress = log.read_text(errors="replace")
        refused.update(_serial_refusals(progress))
        published = re.findall(r"^klt sim: batch job (\S+): submitted$", progress, re.MULTILINE)
        for job in published:
            jobs.setdefault(job, _SavedJob(serial))
        announced = re.findall(r"^klt: batch job (\S+) submitting to ", progress, re.MULTILINE)
        for job in announced:
            jobs.setdefault(job, _SavedJob(serial, announced_only=True))
    if any(not isinstance(job, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", job) for job in jobs):
        raise CollectionError(f"{key}: invalid saved job ID")
    for job in (refused - observed_after_staging) & jobs.keys():
        saved = jobs[job]
        if _json_object(saved.directory / "batch-receipt.json").get("job_id") != job:
            jobs[job] = _SavedJob(saved.directory, refused=True)
    return jobs


def _job_status(req: Path, job: str, klt_cmd: str, unpublished_namespace: str = "") -> dict:
    cmd = shlex.split(klt_cmd) + ["sim", str(req), "--job-status", job, "--format", "json"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        data = json.loads((result.stdout if result.returncode == 0 else result.stderr) or "")
    except ValueError:
        data = None
    if isinstance(data, dict):
        state = data.get("state")
        if (result.returncode == 0 and data.get("job_id") == job and data.get("known_state") is not False
                and isinstance(data.get("terminal"), bool) and isinstance(state, str) and state):
            return data
        error = data.get("error")
        if (result.returncode == 1 and unpublished_namespace and data.get("schema_version") == 1
                and isinstance(error, dict) and error.get("command") == "sim"
                and error.get("code") == "batch_job_not_found"
                and error.get("message") == f"no batch job {job!r} under {unpublished_namespace}"):
            return {"state": "unpublished", "terminal": True}
    raise CollectionError(f"{req.name}: cannot confirm batch status for {job} in the original fleet context")


def _finished_member(entry: dict, final: dict | None, directory: Path, req: Path, rejected: set[str]) -> Path | None:
    """Return a reusable pass. Only an explicit failed result can retire a completed job."""
    member = directory / "report.json"
    data = _json_object(member)
    job_ids = _collected_jobs(data)
    if not job_ids:
        return None
    corners = data["corners"]
    statuses = [r.get("status") for r in (entry, final or {}, data, *corners)]
    if any(s in ("error", "fail") for s in statuses) or (final and final.get("exit_code") not in (0, None)):
        rejected.update(job_ids)
        return None
    if entry.get("status") != "pass":
        return None
    if final is not None:
        path = final.get("report")
        if (final.get("status") != "pass" or final.get("exit_code") != 0
                or not isinstance(path, str) or (req.parent / path).resolve() != member):
            return None
    if data.get("status") != "pass":
        return None
    env = data.get("environment")
    if not isinstance(env, dict):
        return None
    for source in (entry, final):
        if source is None:
            continue
        if job_ids != source.get("job_ids", [source.get("job_id")]):
            return None
        if source.get("job_id") and job_ids != [source["job_id"]]:
            return None
    netlist = _json_object(req).get("netlist")
    if not isinstance(netlist, str):
        return None
    body = req.parent / netlist
    if not body.is_file() or env.get("netlist_sha256") != sha256_file(body):
        return None
    return member if all(c.get("status") == "pass" for c in corners) else None


def _retry_launch(req: Path, job: str, klt_cmd: str, directory: Path, lock_fd: int | None,
                  wait_for_capacity: int | None) -> None:
    """Use the configured KLT installation, including a separate CLI virtualenv."""
    marker = directory / f"launch-{job}.started"
    if marker.exists():
        return
    directory.mkdir(parents=True, exist_ok=True)
    cmd = shlex.split(klt_cmd)
    executable = shutil.which(cmd[0])
    python = Path(executable).resolve().with_name("python") if executable else None
    if cmd[-1] == "klt" and len(cmd) > 1:
        interpreter = [*cmd[:-1], "python"]
    else:
        interpreter = [str(python) if python and python.is_file() else sys.executable]
    helper = Path(__file__).with_name("klt_retry.py")
    budget = "" if wait_for_capacity is None else str(wait_for_capacity)
    result = subprocess.run([*interpreter, str(helper), str(req), job, str(marker), budget],
                            capture_output=True, text=True, pass_fds=() if lock_fd is None else (lock_fd,))
    if result.returncode:
        raise CollectionError(f"{req.name}: cannot retry launch of {job}: {result.stderr[-2000:]}")


def _reconcile_jobs(work: Path, key: str, req: Path, jobs: dict[str, _SavedJob], klt_cmd: str,
                    rejected: set[str], lock_fd: int | None, wait_for_capacity: int | None,
                    validate: Callable[[str, Path], None] | None) -> Path | None:
    """Recover a retained result or a live job before considering any paid launch."""
    def spent(job: str, status: dict) -> bool:
        if not status["terminal"]:
            return False
        if status["state"] in ("failed", "timeout", "cancelled", "unpublished"):
            return True
        # Only explicit rejections permit replacing a completed simulation.
        # A pending report or attachment can be mid-promotion after a crash.
        return status["state"] == "done" and job in rejected

    if not jobs:
        return None
    contexts = submitted_inputs(work).get("fleet_contexts", {})
    submitted_context = contexts.get(req.name)
    namespace, context = _fleet_context(req)
    if submitted_context and submitted_context != context:
        raise CollectionError(f"{key}: batch fleet context differs from the saved submission")
    attach = []
    queued = []
    for job, saved in jobs.items():
        unpublished_namespace = namespace if saved.announced_only and submitted_context == context else ""
        status = _job_status(req, job, klt_cmd, unpublished_namespace)
        if spent(job, status):
            continue
        if saved.refused and status["state"] == "pending" and not status["terminal"]:
            queued.append(job)
        else:
            attach.append(job)

    # A completed or already launched attempt takes precedence over any
    # launch candidate. Never guess between multiple outstanding descriptors.
    for job in [*attach, *queued]:
        saved = jobs[job]
        _require_submitted_inputs(work, key, req, job)
        if job in queued:
            if len(queued) != 1:
                raise CollectionError(f"{key}: multiple outstanding queued jobs: {', '.join(queued)}")
            if not namespace or submitted_context != context:
                raise CollectionError(f"{key}: cannot confirm the original fleet for refused job {job}")
            _retry_launch(req, job, klt_cmd, saved.directory, lock_fd, wait_for_capacity)
        # Reuse the launch output directory so KLT can check its submission receipt.
        pending = saved.directory / "attached.json"
        pending.parent.mkdir(parents=True, exist_ok=True)
        try:
            submit_request(req, pending, key, "batch", klt_cmd, work,
                           reuse_existing=False, attach=job, lock_fd=lock_fd)
        except CollectionError:
            # A poll timeout or transport error says nothing about the job's lifetime.
            if spent(job, _job_status(req, job, klt_cmd)):
                continue
            raise
        data = _json_object(pending)
        env = data.get("environment")
        remote = env.get("remote") if isinstance(env, dict) else None
        if not isinstance(remote, dict) or remote.get("job_id") != job:
            raise CollectionError(f"{key}: expected a report for attached job {job}")
        if validate:
            validate_for_promotion(work, key, pending, validate)
        if data.get("status") != "pass":
            raise CollectionError(f"{key}: expected a passing report for attached job {job}")
        return pending
    return None


def _recover_pending(work: Path, key: str, req: Path, pending: Path,
                     validate: Callable[[str, Path], None], rejected: set[str]) -> bool:
    """Re-run the serial acceptance gate after an interruption before the atomic rename."""
    data = _json_object(pending)
    jobs = _report_jobs(data)
    if data.get("status") != "pass" or len(jobs) != 1 or jobs[0] in rejected:
        return False
    _require_submitted_inputs(work, key, req, jobs[0])
    try:
        validate(key, pending)
    except CornerLogError:
        # The client may have stopped before copying every artifact. Attach
        # to the saved job for a complete result instead of launching again.
        return False
    except CollectionError:
        rejected.update(_collected_jobs(data))
        _archive_rejection(work, key, pending)
        return False
    return True


def _recover_result(work: Path, key: str, req: Path, sets: list[_BatchSet],
                    validate: Callable[[str, Path], None] | None, klt_cmd: str,
                    lock_fd: int | None, wait_for_capacity: int | None, archived: set[str]) -> Path | None:
    """Use a validated local result first. Reconcile all attempts if the result needs retrieval."""
    members = []
    rejected = set(archived)
    request = req.resolve()
    for batch_set in sets:
        final = None if batch_set.envelope is None else batch_set.envelope.get(request, {})
        entry = batch_set.requests.get(request, final or {})
        out = _member_dir(batch_set.directory, entry, req)
        if not entry and not out.is_dir():
            continue
        members.append((out, entry))
        if final and final != entry:
            members.append((out, final))
        candidate = _finished_member(entry, final, out, req, rejected)
        if candidate is None:
            continue
        data = _json_object(candidate)
        member_jobs = _report_jobs(data)
        if rejected.intersection(member_jobs):
            continue
        _require_submitted_inputs(work, key, req, member_jobs[0])
        if validate:
            try:
                validate(key, candidate)
            except CornerLogError as exc:
                print(f"  retrieve {key}: {exc}", flush=True)
                continue
            except CollectionError as exc:
                print(f"  retry {key}: {exc}", flush=True)
                rejected.update(member_jobs)
                continue
        # Check local availability after the execution verdict. A missing file
        # alone can mean local damage even though the job retained its log.
        if all((log := corner_log_path(c, candidate)) and log.is_file() for c in data["corners"]):
            return candidate

    pending = work / f"report_{key}.pending.json"
    if validate and _recover_pending(work, key, req, pending, validate, rejected):
        return pending
    jobs = _known_jobs(work, key, members)
    for job in rejected:
        jobs.setdefault(job, _SavedJob(work / f"out_{key}"))
    return _reconcile_jobs(work, key, req, jobs, klt_cmd, rejected, lock_fd, wait_for_capacity, validate)


def cached_reports(keys_and_requests: list[tuple[str, Path]], work: Path, *,
                   recover_batch: bool = True, klt_cmd: str = "klt",
                   validate_report: Callable[[str, Path], None] | None = None,
                   lock_fd: int | None = None, wait_for_capacity: int | None = None) -> dict[str, Path]:
    """Reuse finished members and attach to previously submitted jobs before any new launch."""
    done = {}
    missing = []
    for key, req in keys_and_requests:
        report = work / f"report_{key}.json"
        archived = _rejected_jobs(work, key, validate_report)
        data = _json_object(report)
        if not isinstance(data.get("corners"), list) or archived.intersection(_report_jobs(data)):
            missing.append((key, req, archived))
            continue
        original = work / "set" / req.stem / "report.json"
        if original.is_file():
            _cache_set_report(original, report, upgrade_copy=True)
        if validate_report:
            try:
                validate_report(key, report)
            except UnretainedLogError:
                # Pre-gate caches may already contain an explicitly rejected
                # result. Bind it to this submission before authorizing a retry.
                jobs = _collected_jobs(data)
                if not recover_batch or len(jobs) != 1 or not submitted_inputs(work):
                    raise
                _require_submitted_inputs(work, key, req, jobs[0])
                _archive_rejection(work, key, report)
                missing.append((key, req, archived | set(jobs)))
                continue
            except CornerLogError:
                if not recover_batch:
                    raise
                missing.append((key, req, archived))
                continue
        print(f"  reuse {report.name}", flush=True)
        done[key] = report

    if missing and recover_batch:
        sets = _batch_sets(work)
        for key, req, archived in missing:
            member = _recover_result(work, key, req, sets, validate_report, klt_cmd, lock_fd, wait_for_capacity, archived)
            if member is None:
                continue
            report = work / f"report_{key}.json"
            if member.parent == work:
                member.replace(report)  # interrupted serial promotion, same artifact directory
            else:
                _cache_set_report(member, report)
            done[key] = report
            print(f"  recovered {member} for {key}", flush=True)
    return done


def submit_set(keys_and_requests: list[tuple[str, Path]], work: Path, *, klt_cmd: str = "klt",
               max_in_flight: int = 4, capacity_retries: int = 0,
               wait_for_capacity: int | None = None,
               validate_report: Callable[[str, Path], None] | None = None,
               lock_fd: int | None = None) -> dict[str, Path]:
    """One ``klt sim --batch-set`` for several ``backend: batch`` requests at once.

    The per-study collect drivers submit one request per ``klt sim``, serially;
    a campaign of N requests then costs N sequential fleet jobs and backs off
    for capacity alone each time. This runs the whole pending set in one
    invocation: at most *max_in_flight* members are in flight, the rest queue,
    and a member refused for fleet capacity (``batch_no_capacity`` /
    ``batch_concurrency_cap``) is re-submitted up to *capacity_retries* more
    times with doubling backoff. Nothing is ever re-run on local ngspice.

    Each member's own single-request report (``<outdir>/<stem>/report.json``)
    is cached at ``work/report_<key>.json``, with relative artifact paths resolved
    against the original report directory. This is where
    :func:`submit_request` looks for a finished request -- so the caller's
    ordinary per-request loop then reuses these reports instead of submitting
    again, and an interrupted set resumes member-by-member. Returns the
    ``{key: report path}`` map of members that now have a usable report.

    Raises :class:`CollectionError` when any member has no usable report (the
    successful members' reports are copied first, so a resume keeps them).
    A study requiring successful executions can supply a validator that raises
    CollectionError. It checks cached reports before submission and fresh
    reports before caching. Fresh members must also have passed in the envelope.
    """
    if max_in_flight < 1:
        raise CollectionError(f"submit_set: max_in_flight must be >= 1, got {max_in_flight}")
    done = cached_reports(keys_and_requests, work, klt_cmd=klt_cmd,
                          validate_report=validate_report, lock_fd=lock_fd, wait_for_capacity=wait_for_capacity)
    pending = [(key, req) for key, req in keys_and_requests if key not in done]
    if not pending:
        return done
    record_submission(work, [req for _, req in pending])
    root = (work / "set").resolve()
    # Each attempt has its own manifest, member reports and envelope. A retry
    # can leave requests out without discarding their outstanding job IDs.
    if root.exists():
        out = Path(tempfile.mkdtemp(prefix="attempt-", dir=root))
    else:
        root.mkdir()
        out = root
    cmd = shlex.split(klt_cmd) + ["sim", "--batch-set"] + [str(r.resolve()) for _, r in pending] + [
        "--backend", "batch", "-o", str(out), "--format", "json",
        "--max-in-flight", str(max_in_flight)]
    if capacity_retries:
        cmd += ["--capacity-retries", str(capacity_retries)]
    if wait_for_capacity is not None:
        cmd += ["--wait-for-capacity", str(wait_for_capacity)]
    print("$ " + " ".join(cmd), flush=True)
    output = out / "set-report.stdout"
    with output.open("w") as fh:
        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.PIPE, text=True,
                              pass_fds=() if lock_fd is None else (lock_fd,))
    if proc.stderr:
        (work / "stderr_set.log").write_text(proc.stderr)
    data = _json_object(output)
    if not isinstance(data.get("requests"), list):
        raise CollectionError(f"klt sim --batch-set returned no usable envelope (exit {proc.returncode}, "
                              f"stdout kept in {output}): {proc.stderr[-3000:] or 'no stderr'}")
    output.replace(out / "set-report.json")
    done.update(_cache_set_envelope(data, work, pending, proc, validate_report))
    return done


def _cache_set_envelope(data: dict, work: Path, pending: list[tuple[str, Path]],
                        proc: subprocess.CompletedProcess,
                        validate_report: Callable[[str, Path], None] | None) -> dict[str, Path]:
    by_request = {req.resolve(): key for key, req in pending}
    problems: list[str] = []
    seen = set()
    accepted = {}
    for entry in data["requests"]:
        if not isinstance(entry, dict):
            problems.append("batch member is not an object")
            continue
        raw = entry.get("request") or ""
        key = by_request.get((work / raw).resolve()) if isinstance(raw, str) and raw else None
        if key is None:
            problems.append(f"envelope names request {raw!r}, which is not in the submitted set")
            continue
        if key in seen:
            accepted.pop(key, None)
            problems.append(f"{key}: duplicate batch member")
            continue
        seen.add(key)
        path = entry.get("report")
        member = (work / path).resolve() if isinstance(path, str) and path else None
        failed = validate_report is not None and (entry.get("status") != "pass" or entry.get("exit_code") != 0)
        if failed or member is None or not report_has_corners(member):
            err = entry.get("error") or {}
            problems.append(f"{key}: status {entry.get('status')} exit {entry.get('exit_code')} "
                            f"code {err.get('code')}: {err.get('message')}")
            continue
        if validate_report:
            try:
                validate_report(key, member)
            except CollectionError as exc:
                problems.append(str(exc))
                continue
        accepted[key] = (member, entry)
    missing = sorted({key for key, _ in pending} - seen)
    if missing:
        problems.append("no envelope entry for " + ", ".join(missing))
    if validate_report and not problems and (proc.returncode != 0 or data.get("status") != "pass"):
        raise CollectionError(f"batch set status {data.get('status')} exit {proc.returncode} contradicts passing members")
    # Promote only unambiguous members. A failed sibling stays pending on resume.
    done = {}
    for key, (member, entry) in accepted.items():
        done[key] = work / f"report_{key}.json"
        _cache_set_report(member, done[key])
        print(f"  {key}: {entry.get('status')} (job {entry.get('job_id')}) -> {done[key].name}", flush=True)
    if problems:
        raise CollectionError(
            f"klt sim --batch-set failed for {len(problems)} of {len(pending)} requests (exit "
            f"{proc.returncode}, backend batch; refused_codes {data.get('refused_codes')}): "
            + "; ".join(problems[:10]))
    return done


def submit_request(req: Path, report: Path, key: str, backend: str, klt_cmd: str,
                   work: Path, wait_for_capacity: int | None = None, *,
                   dry_run: bool = False, reuse_existing: bool = True, attach: str | None = None,
                   lock_fd: int | None = None) -> Path:
    """Strict one-request ``klt sim`` for the per-study collect drivers.

    When *reuse_existing* is true (default), reuses *report* when it already
    holds ``corners`` (an interrupted collection resumes). When *dry_run* is
    true, prints the command that would run and returns *report* without
    launching a subprocess or writing the report. Otherwise runs the request on
    the explicit *backend*, writes ``stderr_<key>.log`` into *work*, and on any
    non-zero exit renames the report to ``report_<key>.failed.json`` and raises
    :class:`CollectionError` -- there is no local fallback. Unlike
    :func:`submit` (the grid runner) exit 3/4 is a failure here.
    """
    if not dry_run and reuse_existing and report.is_file():
        try:
            if "corners" in json.loads(report.read_text()):
                print(f"  reuse {report.name}", flush=True)
                return report
        except ValueError:
            pass
    out = report.parent.resolve() if attach else (work / f"out_{key}").resolve()
    cmd = shlex.split(klt_cmd) + ["sim", str(req), "--backend", backend, "-o", str(out),
                                  "--format", "json"]
    if attach is not None:
        cmd += ["--attach", attach]
    elif backend == "batch" and wait_for_capacity is not None:
        cmd += ["--wait-for-capacity", str(wait_for_capacity)]
    print("$ " + " ".join(cmd), flush=True)
    if dry_run:
        return report
    if backend == "batch" and attach is None:
        record_submission(work, [req])
    # Stream submission IDs to disk even if the client is interrupted while
    # waiting for capacity. An attachment must not erase the launch history.
    log = work / f"stderr_{key}.log"
    with report.open("w") as fh, log.open("a+") as errors:
        start = errors.tell()
        if start:
            errors.write("\n")
            errors.flush()
        proc = subprocess.run(cmd, stdout=fh, stderr=errors, text=True,
                              pass_fds=() if lock_fd is None else (lock_fd,))
        if proc.stderr:  # runners that return captured diagnostics
            errors.write(proc.stderr)
        if proc.returncode != 0:
            errors.seek(start)
            detail = errors.read()[-3000:]
            report.rename(work / f"report_{key}.failed.json")
            raise CollectionError(f"klt sim failed for {key} (exit {proc.returncode}, backend "
                                  f"{backend}): {detail}")
    return report


def submit(job: KltJob, backend: str, klt_cmd: str = "klt") -> KltJob:
    """Run one ``klt sim`` request; fill ``job.report``/``job.exit_code``.

    Raises :class:`KltGridError` when klt did not run the request at all
    (exit 1/2, or no ``corners`` in the JSON). Exit 3/4 still carries a
    per-corner report; those corners are graded by :func:`collect`."""
    out = job.request.parent / f"out_{job.key}"
    cmd = shlex.split(klt_cmd) + ["sim", str(job.request), "--backend", backend,
                                  "-o", str(out), "--format", "json"]
    print("$ " + " ".join(cmd), flush=True)
    with job.report_path.open("w") as fh:
        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.PIPE, text=True, check=False)
    job.exit_code = proc.returncode
    if proc.stderr:
        (job.request.parent / f"stderr_{job.key}.log").write_text(proc.stderr)
    try:
        job.report = json.loads(job.report_path.read_text() or "null")
    except ValueError:
        job.report = None
    if not isinstance(job.report, dict) or not isinstance(job.report.get("corners"), list):
        err = job.report.get("error") if isinstance(job.report, dict) else None
        raise KltGridError(
            f"klt sim returned no usable report for {job.key} (exit {proc.returncode}, backend "
            f"{backend}): {err or proc.stderr.strip()[-3000:] or 'empty output'}")
    print(f"  {job.key}: klt exit {proc.returncode}, status {job.report.get('status')}, "
          f"job {((job.report.get('environment') or {}).get('remote') or {}).get('job_id')}",
          flush=True)
    return job


def build_jobs(tb, pdk, points, workdir: Path, backend: str, timeout_s: int,
               runner_version_check: str = "", stage_models: bool = True) -> list[KltJob]:
    """Write one body + request per supply (per supply x temperature when the
    deck reads ``temp_c``). Returns the jobs; submits nothing."""
    # Artifact-identity gate (issue #150): before any body/request/report
    # file is written, let alone submitted -- see corners.require_unique_corner_ids.
    require_unique_corner_ids(points)
    by_section = klt_process_names(points)
    sections = list(by_section)
    per_temp = deck_reads_temp_c(tb)
    groups: dict[tuple, list] = {}
    for point in points:
        key = (point.vdd, point.temp_c if per_temp else None)
        groups.setdefault(key, []).append(point)
    try:
        model_lib = str(pdk.model_lib.relative_to(pdk.path))
    except ValueError:
        model_lib = str(pdk.model_lib)
    workdir.mkdir(parents=True, exist_ok=True)
    jobs = []
    for (vdd, temp), group in groups.items():
        key = f"{vdd:.2f}v" + (f"_{temp:g}c" if temp is not None else "")
        body = workdir / f"body_{key}.spice"
        body.write_text(harness_body(tb, vdd, temp, pdk.design_include))
        group_sections = [s for s in sections if any(p.corner.sections[0] == s for p in group)]
        temps = sorted({p.temp_c for p in group})
        req = klt_request(body.name, group_sections, temps, backend, timeout_s,
                          sentinel_name=HARNESS_SENTINEL_NAME, sentinel_node=HARNESS_SENTINEL_NODE,
                          stage_models=stage_models, runner_version_check=runner_version_check)
        req["models"]["lib"] = model_lib
        req["measurements"][0]["spice"] = HARNESS_SENTINEL_SPICE
        request = workdir / f"request_{key}.json"
        request.write_text(json.dumps(req, indent=2) + "\n")
        jobs.append(KltJob(key=key, supply_v=vdd, temp_c=temp, request=request, body=body,
                           report_path=workdir / f"report_{key}.json"))
    return jobs


def require_retained_log(report: dict, *, check_client: bool) -> None:
    """Check a single corner's execution evidence before considering the local log file."""
    if check_client:
        problem = _report_log_client_problem(report)
        if problem:
            raise CornerLogError(problem)  # Retrieve the job with a capable client.
    corner = report["corners"][0]
    diagnostics = corner.get("diagnostics")
    if not isinstance(diagnostics, list) or not all(isinstance(d, dict) for d in diagnostics):
        raise CollectionError("corner lacks readable engine log diagnostics")
    if any(d.get("code") == "engine_log_not_retained" for d in diagnostics):
        # KLT can still report a localized path occupied by a previous job's log.
        raise UnretainedLogError("engine_log_not_retained: this execution did not return its engine log")
    artifacts = corner.get("artifacts")
    log = artifacts.get("log") if isinstance(artifacts, dict) else None
    if not isinstance(log, str) or not log.strip():
        raise CollectionError("corner lacks a reported engine log artifact")


def log_retention_client_problem(version: object) -> str | None:
    """KLT 0.10.2 first checked retention against the current job's downloaded files."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(\.dev\d+\+g[0-9a-f]+)?", version) if isinstance(version, str) else None
    if match:
        release = tuple(int(part) for part in match.group(1, 2, 3))
        if release > (0, 10, 2) or (release == (0, 10, 2) and not match[4]):
            return None
    return f"per-job engine log retention requires KLT client 0.10.2 or later (got {version!r})"


def _report_log_client_problem(report: dict) -> str | None:
    env = report.get("environment")
    remote = env.get("remote") if isinstance(env, dict) else None
    client = remote.get("client_klt_version") if isinstance(remote, dict) else None
    problem = log_retention_client_problem(client)
    provenance = report.get("provenance")
    if not problem and isinstance(provenance, dict) and provenance.get("klt_version", client) != client:
        return "report provenance disagrees with the KLT client that installed the engine log"
    return problem


def corner_log_path(corner: dict, report_path: Path) -> Path | None:
    """The corner's ``artifacts.log`` path, a relative one resolved against the
    report's directory; ``None`` when klt returned no log path."""
    artifacts = corner.get("artifacts")
    log = artifacts.get("log") if isinstance(artifacts, dict) else None
    if not isinstance(log, str) or not log:
        return None
    path = Path(log)
    return path if path.is_absolute() else (report_path.parent / path).resolve()


def read_corner_log(corner: dict, report: Path) -> str:
    path = corner_log_path(corner, report)
    if path is None:
        raise CornerLogError(f"{report.name}: no log returned ({corner.get('diagnostics')})")
    try:
        return path.read_text()
    except (OSError, UnicodeError) as exc:
        raise CornerLogError(f"{report.name}: cannot read corner log {path}: {exc}") from exc


def read_unit(report: Path) -> tuple[dict, str]:
    """Read a single-corner klt report JSON and its corner log text."""
    data = json.loads(report.read_text())
    if "corners" not in data or len(data["corners"]) != 1:
        raise CollectionError(f"{report.name}: expected exactly one corner unit ({data.get('error')})")
    return data, read_corner_log(data["corners"][0], report)


def read_units(report: Path) -> tuple[dict, list[dict]]:
    """Read a multi-corner klt report's metadata and per-corner log texts."""
    data = json.loads(report.read_text())
    if "corners" not in data:
        raise CollectionError(f"{report.name}: no corners in klt report ({data.get('error')})")
    units = []
    for corner in data["corners"]:
        path = corner_log_path(corner, report)
        if path is None:
            raise CollectionError(f"{report.name}: {corner.get('process')}/{corner.get('temperature_c')}: "
                                  f"no log ({corner.get('diagnostics')})")
        units.append({
            "process": corner["process"],
            "temp_c": float(corner["temperature_c"]),
            "status": corner.get("status"),
            "log_path": path,
            "text": path.read_text(),
        })
    meta = {k: data.get(k) for k in ("status", "environment", "provenance")}
    return meta, units


def _corner_log(corner: dict, report_path: Path) -> str | None:
    path = corner_log_path(corner, report_path)
    return path.read_text() if path is not None and path.is_file() else None


def collect(tb, points, jobs: list[KltJob], parse: Callable[[str], dict]) -> tuple[list, dict]:
    """Grade every requested PVT point from the klt reports.

    Every point gets a :class:`runner.PointResult` and a log text. A point
    the reports do not cover, a corner klt graded ``error``, a missing log,
    or a missing / non-finite measurement is an explicit ``error``/``failed``
    result with a message -- never dropped. A PVT identity the reports
    return more than once -- inside one report, or across two jobs claiming
    the same point -- is refused as ambiguous rather than graded, so entry
    order can never change the verdict (issue #139). A returned corner whose
    ``temperature_c`` does not parse as a finite number has no gradeable
    identity at all: :class:`KltGridError` names the request and the
    malformed identity before anything is published.
    """
    from .runner import PointResult  # local import: runner has no klt dependency

    by_section = klt_process_names(points)
    found: dict[str, list[tuple[KltJob, dict]]] = {}
    stray: list[tuple[float, str]] = []  # (supply, identity) the requests never asked for
    for job in jobs:
        for corner in job.report.get("corners") or []:
            if not isinstance(corner, dict):
                raise KltGridError(
                    f"{job.report_path.name} (request {job.key}) returned a corner entry that "
                    f"is not an object ({corner!r}); its PVT identity cannot be graded")
            c = by_section.get(str(corner.get("process")))
            if c is None:
                stray.append((job.supply_v,
                              f"process {corner.get('process')!r} in {job.report_path.name}"))
                continue
            try:
                temp = float(corner.get("temperature_c"))
            except (TypeError, ValueError):
                temp = math.nan
            if not math.isfinite(temp):
                raise KltGridError(
                    f"{job.report_path.name} (request {job.key}) returned a corner with process "
                    f"{c.name!r} whose temperature_c {corner.get('temperature_c')!r} is not a "
                    f"finite number (supply {job.supply_v:.2f} V); its PVT identity cannot "
                    "be graded")
            cid = f"{c.name}_{temp:g}c_{job.supply_v:.2f}v"
            found.setdefault(cid, []).append((job, corner))

    results, logs = [], {}
    for point in points:
        cid = point.corner_id
        hits = found.get(cid)
        if not hits:
            msg = "klt sim returned no result for this point"
            stray_here = [what for supply, what in stray if supply == point.vdd]
            if stray_here:
                msg += ("; the reports also carried corners matching no requested process ("
                        + ", ".join(stray_here[:3]) + ")")
            logs[cid] = f"KLT SIM: {msg}\n"
            results.append(PointResult(point=point, status="error", log=f"{cid}.log", message=msg))
            continue
        if len(hits) > 1:
            detail = "; ".join(f"{j.report_path.name} status {str(c.get('status'))!r}"
                               for j, c in hits)
            msg = (f"klt sim returned {len(hits)} corners for PVT identity {cid} ({detail}); "
                   "the identity is repeated, so which entry is this point's result would "
                   "be ambiguous -- refusing to grade it")
            logs[cid] = f"KLT SIM: {msg}\n"
            results.append(PointResult(point=point, status="error", log=f"{cid}.log", message=msg))
            continue
        job, corner = hits[0]
        seconds = float(corner.get("runtime_s") or 0.0)
        text = _corner_log(corner, job.report_path)
        diag = corner.get("diagnostics")
        if text is None:
            msg = f"klt sim returned no log (corner status {corner.get('status')!r}; diagnostics {diag})"
            logs[cid] = f"KLT SIM: {msg}\n"
            results.append(PointResult(point=point, status="error", seconds=seconds,
                                       deck=job.body.name, log=f"{cid}.log", message=msg))
            continue
        logs[cid] = text
        meas = parse(text)
        missing = [n for n in tb.measure if n not in meas or not math.isfinite(meas[n])]
        measurements = {n: meas[n] for n in tb.measure if n in meas and math.isfinite(meas[n])}
        if corner.get("status") == "error":
            results.append(PointResult(
                point=point, status="error", measurements=measurements, missing=missing,
                seconds=seconds, deck=job.body.name, log=f"{cid}.log",
                message=f"klt sim graded this corner 'error' (diagnostics {diag})"))
        elif missing:
            results.append(PointResult(
                point=point, status="failed", measurements=measurements, missing=missing,
                seconds=seconds, deck=job.body.name, log=f"{cid}.log",
                message=f"missing or non-finite measurements {missing} in the klt log"))
        else:
            results.append(PointResult(point=point, status="ok", measurements=measurements,
                                       seconds=seconds, deck=job.body.name, log=f"{cid}.log"))
    return results, logs


def run_grid_klt(tb, pdk, points, workdir: Path, backend: str = "batch",
                 timeout_s: int = DEFAULT_KLT_TIMEOUT_S, klt_cmd: str = "klt",
                 runner_version_check: str = "", stage_models: bool = True,
                 submit_fn: Callable[..., KltJob] | None = None) -> KltGridResult:
    """Run a harness PVT grid through ``klt sim`` and parse it back.

    Writes bodies/requests/reports only under ``workdir`` (scratch). Raises
    :class:`KltGridError` if any request returns no usable report; the caller
    must then record nothing (no local fallback).

    ``runner_version_check`` is passed through to the request's ``batch``
    block (klt's runner/client skew policy). ``warn`` lets a skewed runner
    run the grid, but its results then fail ``pdkartifact.verify_job_models``
    (runner_compatibility != match), so only a ``--no-write`` method check
    can use them. ``stage_models=False`` likewise leaves the runner's models
    unhashed (method checks only; ``cli.cmd_run`` refuses it for a record)."""
    from .runner import parse_measurements

    submit_fn = submit_fn or submit  # looked up at call time (tests patch it)
    jobs = build_jobs(tb, pdk, points, workdir, backend, timeout_s, runner_version_check, stage_models)
    with ThreadPoolExecutor(max_workers=max(1, min(MAX_CONCURRENT_SUBMITS, len(jobs)))) as pool:
        futures = [pool.submit(submit_fn, job, backend, klt_cmd) for job in jobs]
        errors = []
        for future in futures:
            try:
                future.result()
            except KltGridError as exc:
                errors.append(str(exc))
    if errors:
        raise KltGridError("\n".join(errors) + f"\n(requests, bodies and any reports kept under {workdir})")
    results, logs = collect(tb, points, jobs, parse_measurements)
    return KltGridResult(results=results, logs=logs, jobs=jobs, workdir=workdir)


def klt_client_version(klt_cmd: str = "klt") -> str:
    try:
        proc = subprocess.run(shlex.split(klt_cmd) + ["--version"], capture_output=True,
                              text=True, check=False)
    except OSError as exc:
        return f"unavailable ({exc})"
    return (proc.stdout or proc.stderr).strip() or "unknown"
