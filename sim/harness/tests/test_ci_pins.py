"""The CI job's pins must equal the committed manifest's (no drift between the two)."""

import json
import re

import pytest
import yaml

from harness import pdkartifact
from harness.pdk import REPO_ROOT, SIM_DIR


def test_workflow_pins_match_manifest():
    wf = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    m = json.loads((SIM_DIR / "pdk-artifact.json").read_text())
    assert re.search(r"IHP_PDK_COMMIT: (\w+)", wf).group(1) == m["upstream"]["commit"]
    assert re.search(r"NGSPICE_VERSION: '(\d+)'", wf).group(1) == str(m["ngspice"]["version"])
    assert re.search(r"NGSPICE_SHA256: (\w+)", wf).group(1) == m["ngspice"]["source_sha256"]


@pytest.mark.parametrize(("workflow_name", "job_name"), [
    ("ci.yml", "harness-tests"),
    ("ci.yml", "evidence-formats"),
    ("signoff.yml", "tier-report"),
])
def test_evidence_checkouts_include_recorded_collection_commits(workflow_name, job_name):
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / workflow_name).read_text())
    steps = workflow["jobs"][job_name]["steps"]
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout.get("with", {}).get("fetch-depth") == 0


def _job_blocks(wf):
    """Job name -> that job's list of lines (plain-text split, no YAML parser:
    under the top-level `jobs:` key a job is a key indented exactly two spaces,
    and its block runs from that line to the next such key or a new top-level
    key)."""
    jobs = {}
    name = None
    block = []
    in_jobs = False
    for ln in wf.splitlines():
        if not in_jobs:
            if re.match(r"^jobs:\s*$", ln):
                in_jobs = True
            continue
        m = re.match(r"^  ([A-Za-z0-9][A-Za-z0-9_-]*):", ln)
        if m:
            if name is not None:
                jobs[name] = block
            name = m.group(1)
            block = [ln]
        elif ln and not ln[0].isspace():
            break
        else:
            block.append(ln)
    if name is not None:
        jobs[name] = block
    return jobs


def _jobs_without_timeout(wf):
    return sorted(
        name for name, block in _job_blocks(wf).items()
        if not any(re.match(r"^    timeout-minutes:\s*\d+\s*$", ln) for ln in block)
    )


def test_every_workflow_job_declares_timeout_minutes():
    """Issue #143: a job without `timeout-minutes` inherits GitHub's
    360-minute default, so a hung pip install or a deadlocked pytest holds a
    runner for six hours and the commit gets no verdict. Every job in every
    committed workflow must declare its own bound -- the file list is derived
    from `.github/workflows/`, so a workflow added tomorrow is covered without
    editing this test. `known_jobs` stays as the non-vacuity anchor against a
    silently-failing text parse."""
    known_jobs = {
        "ci.yml": {"harness-tests", "evidence-formats", "sim-smoke"},
        "signoff.yml": {"tier-report"},
    }
    wf_dir = REPO_ROOT / ".github" / "workflows"
    wf_names = sorted(
        p.name for pattern in ("*.yml", "*.yaml") for p in wf_dir.glob(pattern) if p.is_file()
    )
    assert set(known_jobs) <= set(wf_names), wf_names  # the glob is not vacuous
    for wf_name in wf_names:
        wf = (wf_dir / wf_name).read_text()
        jobs = _job_blocks(wf)
        # a workflow with no parsed job block means the parse failed, not that
        # the file is exempt -- otherwise a new workflow could escape silently
        assert jobs, f"{wf_name}: no job blocks parsed"
        assert known_jobs.get(wf_name, set()) <= set(jobs), (wf_name, sorted(jobs))  # parse not vacuous
        missing = _jobs_without_timeout(wf)
        assert not missing, f"{wf_name}: jobs without timeout-minutes: {', '.join(missing)}"

    # Negative controls: removing sim-smoke's bound, or commenting it out,
    # is reported.
    wf = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    for broken in (
        wf.replace("    timeout-minutes: 45\n", ""),
        wf.replace("    timeout-minutes: 45", "    # timeout-minutes: 45"),
    ):
        assert broken != wf
        assert _jobs_without_timeout(broken) == ["sim-smoke"]


def test_readme_build_recipe_matches_workflow():
    """sim/README.md states the same ngspice build deps and configure flags CI uses."""
    wf = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    readme = " ".join((SIM_DIR / "README.md").read_text().split())
    deps = re.search(r"NGSPICE_BUILD_DEPS: (.+)", wf).group(1).strip()
    flags = re.search(r"NGSPICE_CONFIGURE_FLAGS: (.+)", wf).group(1).strip()
    assert "libreadline-dev" in deps.split()
    assert f"`{deps}`" in readme
    assert f"`./configure {flags}`" in readme


def test_passive_controls_run_in_sim_smoke_without_recording():
    """Issue #83: sim-smoke runs the passive-p1 synthetic controls, never with
    --write-record, before the clean-tree gate, with SciPy declared in a
    requirements file that is separate from the simulator-free one."""
    wf = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    sim_job = wf.split("\n  sim-smoke:", 1)[1]
    cmd = "python3 sim/passive-p1/scripts/controls.py all"
    assert cmd in sim_job
    line = next(ln for ln in sim_job.splitlines() if cmd in ln)
    assert "--write-record" not in line
    assert sim_job.index(cmd) < sim_job.index("No evidence record or tracked file")
    assert "pip install -r requirements-sim.txt" in sim_job
    sim_req = (REPO_ROOT / "requirements-sim.txt").read_text()
    test_req = (REPO_ROOT / "requirements-test.txt").read_text()
    assert re.search(r"^scipy>=[\d.]+,<[\d.]+$", sim_req, re.M)
    assert re.search(r"^numpy>=[\d.]+,<[\d.]+$", sim_req, re.M)
    assert "scipy" not in test_req  # requirements-test.txt stays simulator-free


def _bench_test_files():
    """Every pytest-collectable file under a tests/ directory of sim/ or .github/scripts/,
    as repo-relative POSIX paths."""
    found = []
    for root in (SIM_DIR, REPO_ROOT / ".github" / "scripts"):
        for p in root.rglob("*.py"):
            rel = p.relative_to(REPO_ROOT)
            if "tests" in rel.parts[:-1] and (p.name.startswith("test_") or p.name.endswith("_test.py")):
                found.append(rel.as_posix())
    return sorted(found)


_PYTEST_CMD = re.compile(r"^(?:-\s+)?(?:run:\s*)?(?:python3?\s+-m\s+)?pytest(?:\s+(?P<args>.*))?$")


def _pytest_args(wf):
    """Argument tokens of executable pytest commands only (plain string tokens, no YAML
    parse): a line counts when, after an optional `- ` / `run:` prefix, the command itself
    is `pytest` or `python[3] -m pytest`. YAML comment lines, trailing ` #` comments,
    `name:` descriptions and `pip install pytest` never count as coverage."""
    args = set()
    for ln in wf.splitlines():
        cmd = re.split(r"\s#", ln.strip(), maxsplit=1)[0].strip()
        if cmd.startswith("#"):
            continue
        m = _PYTEST_CMD.match(cmd)
        if m and m.group("args"):
            args.update(tok.rstrip("/") for tok in m.group("args").split())
    return args


def _not_run_by(wf, files):
    """Files whose own path, or one of whose parent directories, is not an argument of
    any executable `pytest` command in the workflow text."""
    args = _pytest_args(wf)
    def covered(f):
        parts = f.split("/")
        return any("/".join(parts[:i]) in args for i in range(1, len(parts) + 1))
    return [f for f in files if not covered(f)]


def test_every_bench_tests_file_is_run_by_ci():
    """Issue #117: a bench test file that no ci.yml `pytest` step names never runs and
    CI stays green; fail, naming the file, instead. Negative controls on synthetic text."""
    wf = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    files = _bench_test_files()
    assert any(f.startswith("sim/") for f in files)  # the glob is not vacuous
    assert any(f.startswith(".github/scripts/tests/") for f in files)
    missing = _not_run_by(wf, files)
    assert not missing, "test files not run by any pytest step in ci.yml: " + ", ".join(missing)

    # Negative control 1: drop the step that names one directory -> its files are reported.
    gone = "sim/lna-sparam-nf/tests"
    assert gone in wf
    cut = "\n".join(ln for ln in wf.splitlines() if gone not in ln)
    assert _not_run_by(cut, files) == [f for f in files if f.startswith(gone + "/")] != []
    # Negative control 2: a step naming one file does not cover a new sibling file.
    named = "sim/mixer-nf-method/tests/test_nfmethod.py"
    assert named in wf and _not_run_by(wf, [named]) == []
    sibling = "sim/mixer-nf-method/tests/test_new_bench.py"
    assert _not_run_by(wf, [sibling]) == [sibling]
    # A prefix-sharing directory is not covered by a string-prefix accident.
    assert _not_run_by(wf, ["sim/harness/tests2/test_x.py"]) == ["sim/harness/tests2/test_x.py"]

    # Negative control 3: commenting out a real pytest step leaves its files uncovered.
    commented = "\n".join(
        re.sub(r"^(\s*)", r"\1# ", ln) if gone in ln else ln for ln in wf.splitlines()
    )
    assert commented != wf
    assert _not_run_by(commented, files) == [f for f in files if f.startswith(gone + "/")]
    # Negative control 4: comment-only, trailing-comment, description and install lines
    # are not executable pytest commands.
    new = ["sim/new-bench/tests/test_new.py"]
    for text in (
        "# run: python -m pytest sim/new-bench/tests -q",
        "        run: echo skip  # python -m pytest sim/new-bench/tests -q",
        "      - name: Run pytest on sim/new-bench/tests",
        "        run: pip install pytest sim/new-bench/tests",
    ):
        assert _not_run_by(text, new) == new, text
    # Positive control: the same command, uncommented, does cover it.
    assert _not_run_by("        run: python -m pytest sim/new-bench/tests -q", new) == []
    assert _not_run_by("          python3 -m pytest sim/new-bench/tests  # bench", new) == []


def _pins_match_manifest(sim_dir):
    expected = pdkartifact.render_toolchain_pins(sim_dir).encode("utf-8")
    return (sim_dir / "toolchain.json").read_bytes() == expected


def test_committed_toolchain_pins_are_generated_from_manifest():
    assert _pins_match_manifest(SIM_DIR)


def test_toolchain_pins_negative_controls(tmp_path):
    manifest = pdkartifact.load_manifest(SIM_DIR)
    pins = tmp_path / "toolchain.json"
    pins.write_bytes((SIM_DIR / pins.name).read_bytes())
    source = tmp_path / "pdk-artifact.json"
    for section, key, changed_value in (
        ("install_marker", "value", manifest["install_marker"]["value"] + ".1"),
        ("ngspice", "major", manifest["ngspice"]["major"] + 1),
        ("python", "min", manifest["python"]["min"] + ".1"),
    ):
        changed = {**manifest, section: {**manifest[section], key: changed_value}}
        source.write_text(json.dumps(changed))
        assert not _pins_match_manifest(tmp_path), section
    source.write_text(json.dumps(manifest))
    pins.write_bytes(pins.read_bytes().replace(b"\n", b"\r\n"))
    assert not _pins_match_manifest(tmp_path)
    with pytest.raises(pdkartifact.ArtifactManifestError):
        pdkartifact.derive_toolchain_pins({})


def _assert_workflow_python_floor(workflow, floor):
    # Preserve scalar spelling (including an unquoted 3.10) when reading inputs.
    jobs = yaml.load(workflow, Loader=yaml.BaseLoader)["jobs"]
    settings = [
        (name, entry["with"]["python-version"])
        for name, job in jobs.items()
        for entry in [job, *job.get("steps", [])]
        if "python-version" in entry.get("with", {})
    ]
    assert settings, "ci.yml has no python-version input"
    for name, version in settings:
        assert version == floor, f"{name} pins Python to {version}, expected {floor}"


def test_workflow_python_versions_match_manifest_floor():
    wf = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    m = json.loads((SIM_DIR / "pdk-artifact.json").read_text())
    _assert_workflow_python_floor(wf, m["python"]["min"])


@pytest.mark.parametrize("mismatch", ['"3.10"', "3.10"])
def test_workflow_python_versions_reject_mixed_pins(mismatch):
    workflow = f"""
jobs:
  first:
    steps:
      - with: {{python-version: '3.11'}}
  second:
    steps:
      - with:
          python-version :   {mismatch}  # older floor
      - run: |
          # python-version: '3.9'
  third:
    steps:
      - with: {{python-version: '3.11'}}
"""
    with pytest.raises(AssertionError, match=r"second pins Python to 3\.10, expected 3\.11"):
        _assert_workflow_python_floor(workflow, "3.11")
