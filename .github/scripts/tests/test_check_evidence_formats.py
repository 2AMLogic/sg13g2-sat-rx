"""Negative controls for .github/scripts/check_evidence_formats.py.

Each test builds a temporary copy of the committed evidence (or a temporary
git history of it), breaks exactly one thing, and asserts the checker fails
with a file-specific message -- and that the unbroken copy passes. Nothing in
the real tree is touched: format fixtures are symlink farms whose mutated
entries are replaced by private real files; history fixtures are clones.

Run: python3 -m pytest .github/scripts/tests -q
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))

import check_evidence_formats as chk  # noqa: E402
from _helpers import commit, mirror_git_objects, mirror_manifests, mirror_signoff, run  # noqa: E402

NATIVE = "lna-sparam-nf"
NATIVE2 = "mixer-conversion-iip3"
KABAND = "hbt-kaband-characterization"
NATIVE_ID = "20260912-034726-9204518"
KABAND_ID = "20261009-095220-7f35db5"


# ---------------------------------------------------------------- fixtures


def _link(src, dst):
    # Frozen solver packages must be real files (the checker refuses symlinks).
    if "solver-artifacts" in Path(src).parts:
        shutil.copyfile(src, dst)
    else:
        os.symlink(os.path.abspath(src), dst)


@pytest.fixture
def tree(tmp_path):
    """A symlink-farm copy of sim/ (read-only unless a test calls own())."""
    dst = tmp_path / "repo"
    shutil.copytree(REPO / "sim", dst / "sim", copy_function=_link, symlinks=True,
                    ignore=shutil.ignore_patterns("harness", "_build", "_selftest", "__pycache__"))
    # The spec-row coverage check (issue #50) reads the spec table + manifest.
    (dst / "spec").mkdir()
    for name in ("target-spec.md", "row-coverage.json"):
        shutil.copyfile(REPO / "spec" / name, dst / "spec" / name)
    # The reuse-masters check (issue #277) reads the root declared-masters lock
    # and the sim/harness/ files it declares; the sim/ copy above ignores harness/.
    shutil.copyfile(REPO / "reuse.lock.json", dst / "reuse.lock.json")
    lock_doc = json.loads((REPO / "reuse.lock.json").read_text(encoding="utf-8"))
    for entry in lock_doc["masters"]:
        m = dst / entry["master"]
        if m.exists():  # already in the symlink farm (masters outside sim/harness/)
            continue
        m.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / entry["master"], m)
    # Stored-evidence records (issue #226) need their committed manifests: the
    # checker refuses a record with a "## Stored evidence" section whose
    # manifests/artifacts/<bench>-<id>.manifest.json is missing.
    if (REPO / "manifests" / "artifacts").is_dir():
        shutil.copytree(REPO / "manifests", dst / "manifests")
    mirror_signoff(dst, REPO)
    mirror_git_objects(dst, REPO)
    return dst


def own(path: Path) -> Path:
    """Replace a symlinked file by a private writable copy."""
    if path.is_symlink():
        target = path.resolve()
        path.unlink()
        shutil.copyfile(target, path)
    return path


def problems_of(root: Path) -> list[str]:
    return chk.check_format(root).items


def assert_fails(root: Path, *needles: str):
    found = problems_of(root)
    assert found, "checker passed a deliberately broken tree"
    for needle in needles:
        assert any(needle in p for p in found), f"no problem mentioning {needle!r} in:\n" + "\n".join(found)


# ---------------------------------------------------------------- bench READMEs (issue #85)


@pytest.mark.parametrize("bench", sorted(p.parent.name for p in (REPO / "sim").glob("*/records")))
def test_bench_with_records_has_cold_start_readme(bench):
    assert chk.readme_invocation_problem(REPO / "sim" / bench / "README.md") is None


@pytest.mark.parametrize("bench", ["lna-sparam-nf", "mixer-conversion-iip3", "passive-p1"])
def test_removed_readme_fails(tree, bench):
    (tree / "sim" / bench / "README.md").unlink(missing_ok=True)
    assert_fails(tree, f"sim/{bench}/README.md", "no cold-start README")


def test_sim_readme_benches_table_lists_every_bench():
    names = chk.benches_table_names(REPO / "sim" / "README.md")
    assert names is not None
    for d in (REPO / "sim").iterdir():
        if (d / "records").is_dir():
            assert d.name in names


@pytest.mark.parametrize("bench", ["lna-headroom", "passive-p1"])
def test_bench_missing_from_benches_table_fails(tree, bench):
    rd = own(tree / "sim" / "README.md")
    lines = rd.read_text().splitlines(keepends=True)
    kept = [ln for ln in lines if not ln.startswith(f"| `{bench}` |")]
    assert len(kept) == len(lines) - 1
    rd.write_text("".join(kept))
    assert_fails(tree, f"sim/{bench}", "Benches table")


def test_absent_sim_readme_skips_benches_index_check(tree):
    """Synthetic trees with no sim/README.md (harness/adapter fixtures) are not
    failed by the index check; every other check still runs."""
    (tree / "sim" / "README.md").unlink()
    found = problems_of(tree)
    assert not any("Benches" in p for p in found), "\n".join(found)
    assert found == []


def test_sim_readme_without_benches_section_fails(tree):
    rd = own(tree / "sim" / "README.md")
    rd.write_text(rd.read_text().replace("## Benches", "## Bench list"))
    assert_fails(tree, "sim/README.md", "no '## Benches' section")


def test_readme_without_invocation_section_fails(tree):
    rd = own(tree / "sim" / "lna-sparam-nf" / "README.md")
    rd.write_text("# lna-sparam-nf\n\nJust prose, no way to run it.\n")
    assert_fails(tree, "sim/lna-sparam-nf/README.md", "no invocation section")


def test_readme_invocation_without_command_block_fails(tree):
    rd = own(tree / "sim" / "lna-sparam-nf" / "README.md")
    rd.write_text("# x\n\n## Cold start\n\nRun the thing somehow.\n")
    assert_fails(tree, "sim/lna-sparam-nf/README.md", "no fenced command block")


def _legacy_source(rec):
    """Deterministically pick a legacy record (no `- PDK artifact:` line)."""
    legacy = [p for p in sorted(rec.glob("*.md"))
              if not any(ln.startswith("- PDK artifact:") for ln in p.read_text().splitlines())]
    assert legacy, f"no legacy (artifact-less) record left in {rec}"
    return legacy[0]


def test_new_record_naming_pdk_unknown_fails(tree):
    rec = tree / "sim" / "mixer-conversion-iip3" / "records"
    src = _legacy_source(rec)
    new = rec / "20270101-000000-deadbee.md"
    new.write_text(src.read_text())
    assert any("20270101-000000-deadbee.md" in p and "'unknown'" in p for p in problems_of(tree))


def _marker_record(tmp_tree, name, artifact_line):
    """A copy of a legacy record rewritten to the post-#103 PDK line shape."""
    rec = tmp_tree / "sim" / "mixer-conversion-iip3" / "records"
    src = _legacy_source(rec).read_text()
    lines = []
    for ln in src.splitlines():
        if ln.startswith("- PDK artifact:"):
            continue  # result must depend only on `artifact_line`
        if ln.startswith("- PDK:"):
            ln = "- PDK: ihp-sg13g2 sg13g2 (install marker: unknown, via test)"
            lines.append(ln)
            if artifact_line:
                lines.append(artifact_line)
        else:
            lines.append(ln)
    (rec / name).write_text("\n".join(lines) + "\n")


GOOD_ARTIFACT = ("- PDK artifact: **verified** -- upstream https://x v0.3.0 commit `" + "a" * 40 + "`; "
                 "sim/pdk-artifact.json sha256 `" + "b" * 64 + "`; 4 model files hash-verified before the run")


def test_marker_record_with_verified_artifact_line_passes(tree):
    _marker_record(tree, "20270101-000000-deadbee.md", GOOD_ARTIFACT)
    assert not any("deadbee" in p and "PDK" in p for p in problems_of(tree))


@pytest.mark.parametrize("line", [
    None,
    GOOD_ARTIFACT.replace("**verified**", "**unverified**"),
    GOOD_ARTIFACT.replace("a" * 40, "a" * 12),
    GOOD_ARTIFACT.replace("b" * 64, "b" * 8),
])
def test_marker_record_without_verified_artifact_fails(tree, line):
    _marker_record(tree, "20270101-000000-deadbee.md", line)
    assert any("deadbee" in p and "PDK artifact" in p for p in problems_of(tree))


# ---------------------------------------------------------------- format


def test_current_tree_passes():
    assert problems_of(REPO) == []


def test_fixture_copy_passes(tree):
    assert problems_of(tree) == []


def test_layouts_are_both_recognised(tree):
    sim = tree / "sim"
    assert chk.is_kaband(sim / KABAND, chk.Problems(), tree)
    assert not chk.is_kaband(sim / NATIVE, chk.Problems(), tree)
    assert (sim / NATIVE / "netlist-snapshots" / f"{NATIVE_ID}.spice").is_file()
    assert (sim / KABAND / "netlist-snapshots" / KABAND_ID).is_dir()


def test_native_missing_header_field(tree):
    md = own(tree / "sim" / NATIVE / "records" / f"{NATIVE_ID}.md")
    md.write_text("\n".join(l for l in md.read_text().splitlines() if not l.startswith("**Wall time**")) + "\n")
    assert_fails(tree, f"{NATIVE_ID}.md", "missing required header field '**Wall time**:'")


def test_native_missing_snapshot(tree):
    (tree / "sim" / NATIVE / "netlist-snapshots" / f"{NATIVE_ID}.spice").unlink()
    assert_fails(tree, "missing netlist snapshot")


def test_native_missing_corner_log(tree):
    (tree / "sim" / NATIVE / "corners" / NATIVE_ID / "hbt_bcs_-40c_2.25v.log").unlink()
    assert_fails(tree, "missing declared corner identity 'hbt_bcs_-40c_2.25v'")


def test_native_extra_corner_log(tree):
    d = tree / "sim" / NATIVE / "corners" / NATIVE_ID
    (d / "hbt_typ_85c_2.50v.log").write_text("stray\n")
    assert_fails(tree, "unexpected corner identity 'hbt_typ_85c_2.50v'")


def test_native_declared_matrix_disagrees_with_artifacts(tree):
    md = own(tree / "sim" / NATIVE / "records" / f"{NATIVE_ID}.md")
    md.write_text(md.read_text().replace("2.25 V, 2.50 V, 2.75 V", "2.25 V, 2.50 V"))
    assert_fails(tree, "declares 27 grid points", "unexpected corner identity 'hbt_typ_27c_2.75v'")


def test_native_snapshot_names_other_record(tree):
    snap = own(tree / "sim" / NATIVE / "netlist-snapshots" / f"{NATIVE_ID}.spice")
    snap.write_text(snap.read_text().replace(NATIVE_ID, "20200101-000000-0000000"))
    assert_fails(tree, "snapshot header does not name record")


def _snap(tree):
    return own(tree / "sim" / NATIVE / "netlist-snapshots" / f"{NATIVE_ID}.spice")


def _write_snapshot(path, payload: bytes, rid=NATIVE_ID, digest=None):
    import hashlib
    digest = digest or hashlib.sha256(payload).hexdigest()
    head = (f"* Frozen netlist snapshot for record {rid}\n* sha256     : {digest}\n"
            "* This is a verbatim copy taken at record time. Do not edit.\n").encode()
    path.write_bytes(head + payload)


@pytest.mark.parametrize("payload", [
    b"", b"R1 a b 1k\n", b"R1 a b 1k", b"\n\n", b"R1 a b 1k\r\n",
    b"* sha256     : " + b"0" * 64 + b"\n.end\n",
    b"* Frozen netlist snapshot for record x\n",  # rejected as ambiguous below
])
def test_native_snapshot_round_trip(tree, payload):
    snap = _snap(tree)
    _write_snapshot(snap, payload)
    found = problems_of(tree)
    if payload.startswith(b"* Frozen") or payload.startswith(b"* sha256"):
        # a payload opening with a provenance-looking line is ambiguous
        assert any("duplicate provenance header" in p for p in found)
    else:
        assert not found, found


def test_native_snapshot_comment_lines_inside_payload_are_payload(tree):
    snap = _snap(tree)
    _write_snapshot(snap, b"* DUT\n* sha256     : " + b"f" * 64 + b"\nR1 a b 1k\n")
    assert not problems_of(tree)


def test_native_snapshot_payload_changed(tree):
    snap = _snap(tree)
    snap.write_bytes(snap.read_bytes() + b"* tampered\n")
    assert_fails(tree, f"{NATIVE_ID}.spice", "payload sha256", "does not match declared")


def test_native_snapshot_trailing_newline_changed(tree):
    snap = _snap(tree)
    snap.write_bytes(snap.read_bytes().rstrip(b"\n"))
    assert_fails(tree, "does not match declared")


def test_native_snapshot_digest_replaced(tree):
    snap = _snap(tree)
    lines = snap.read_bytes().split(b"\n", 2)
    lines[1] = b"* sha256     : " + b"0" * 64
    snap.write_bytes(b"\n".join(lines))
    assert_fails(tree, "does not match declared " + "0" * 64)


def test_native_snapshot_truncated(tree):
    snap = _snap(tree)
    snap.write_bytes(b"".join(snap.read_bytes().splitlines(True)[:2]))
    assert_fails(tree, "truncated")
    snap.write_bytes(b"".join(snap.read_bytes().splitlines(True)[:1]) )
    assert_fails(tree, "truncated")


def test_native_snapshot_payload_truncated(tree):
    snap = _snap(tree)
    snap.write_bytes(snap.read_bytes()[:-40])
    assert_fails(tree, "does not match declared")


def test_native_snapshot_duplicate_header_before_payload(tree):
    snap = _snap(tree)
    data = snap.read_bytes()
    head_end = len(b"\n".join(data.split(b"\n", 3)[:3])) + 1
    snap.write_bytes(data[:head_end] + data[:head_end] + data[head_end:])
    assert_fails(tree, "duplicate provenance header")


def test_native_snapshot_malformed_digest(tree):
    snap = _snap(tree)
    snap.write_bytes(snap.read_bytes().replace(b"* sha256     : ", b"* sha256     : X", 1))
    assert_fails(tree, "missing its '* sha256 :' provenance line")


# ---------------------------------------------------------------- frozen manifest (issue #141)


def _freeze_manifest(tree, rid=NATIVE_ID, artifact: bytes | None = None):
    """Turn the legacy native record into a frozen-manifest record: add the
    ``**Manifest**:`` header line (where render_markdown puts it) and write
    the frozen ``tb.json`` artifact it names. ``artifact`` substitutes other
    bytes for the artifact while keeping the declared digest honest."""
    import hashlib

    exp = tree / "sim" / NATIVE
    data = (exp / "testbench" / "tb.json").read_bytes() if artifact is None else artifact
    digest = hashlib.sha256(data).hexdigest()
    md = own(exp / "records" / f"{rid}.md")
    lines = md.read_text().splitlines()
    at = next(i for i, l in enumerate(lines) if l.startswith("**Wall time**"))
    lines[at:at] = [f"**Manifest**: `netlist-snapshots/{rid}.tb.json` sha256 `{digest}`"]
    md.write_text("\n".join(lines) + "\n")
    snap = exp / "netlist-snapshots" / f"{rid}.tb.json"
    snap.write_bytes(data)
    return snap, md


def test_native_legacy_record_carries_no_manifest_requirement(tree):
    """Committed records predate the frozen manifest: without the
    ``**Manifest**:`` line the checker requires (and looks for) no artifact --
    historical run ids gain nothing from the new format."""
    assert problems_of(tree) == []
    assert not any("Manifest" in p for p in problems_of(tree))


def test_native_frozen_manifest_record_passes(tree):
    _freeze_manifest(tree)
    assert problems_of(tree) == []


def test_native_frozen_manifest_missing(tree):
    _freeze_manifest(tree)
    (tree / "sim" / NATIVE / "netlist-snapshots" / f"{NATIVE_ID}.tb.json").unlink()
    assert_fails(tree, "missing frozen testbench manifest", f"{NATIVE_ID}.tb.json")


def test_native_frozen_manifest_altered(tree):
    snap, _ = _freeze_manifest(tree)
    snap.write_bytes(snap.read_bytes().replace(b'"mag1": 1', b'"mag1": 2'))
    assert_fails(tree, f"{NATIVE_ID}.tb.json", "does not match declared")


def test_native_frozen_manifest_names_other_record(tree):
    _, md = _freeze_manifest(tree)
    md.write_text(md.read_text().replace(f"{NATIVE_ID}.tb.json", "20200101-000000-0000000.tb.json"))
    assert_fails(tree, "'**Manifest**:' names", "not this record's own frozen manifest")


def test_native_frozen_manifest_malformed_line(tree):
    _, md = _freeze_manifest(tree)
    import re

    md.write_text(re.sub(r"^\*\*Manifest\*\*: .*$", "**Manifest**: tb.json",
                         md.read_text(), flags=re.MULTILINE))
    assert_fails(tree, "'**Manifest**:' must be")


def test_native_frozen_manifest_bad_digest_form(tree):
    import re

    _, md = _freeze_manifest(tree)
    md.write_text(re.sub(r"sha256 `[0-9a-f]{64}`", "sha256 `xyz`", md.read_text()))
    assert_fails(tree, "'**Manifest**:' must be")


def test_native_frozen_manifest_not_json(tree):
    _freeze_manifest(tree, artifact=b"not json at all {")
    assert_fails(tree, f"{NATIVE_ID}.tb.json", "not valid JSON")


def test_native_frozen_manifest_not_an_object(tree):
    import json as _json

    _freeze_manifest(tree, artifact=_json.dumps(["a", "b"]).encode())
    assert_fails(tree, f"{NATIVE_ID}.tb.json", "not a JSON object")


def test_native_frozen_manifest_missing_required_key(tree):
    import json as _json

    _freeze_manifest(tree, artifact=_json.dumps({"netlist": "d.spice"}).encode())
    assert_fails(tree, f"{NATIVE_ID}.tb.json", "missing required key 'measure'")



def test_orphan_corner_directory(tree):
    (tree / "sim" / NATIVE / "corners" / "20300101-000000-aaaaaaa").mkdir()
    assert_fails(tree, "orphan evidence")


def test_kaband_missing_header_field(tree):
    md = own(tree / "sim" / KABAND / "records" / f"{KABAND_ID}.md")
    md.write_text("\n".join(l for l in md.read_text().splitlines() if not l.startswith("**Experiment**")) + "\n")
    assert_fails(tree, "missing required header field '**Experiment**:'")


def test_kaband_broken_gzip(tree):
    log = tree / "sim" / KABAND / "corners" / KABAND_ID / "hbt_wcs_125c_2.75v.log.gz"
    log.unlink()
    log.write_bytes(b"this is not gzip data")
    assert_fails(tree, "hbt_wcs_125c_2.75v.log.gz", "unreadable gzip")


def test_kaband_truncated_gzip(tree):
    log = tree / "sim" / KABAND / "corners" / KABAND_ID / "hbt_typ_27c_2.50v.log.gz"
    data = gzip.compress(b"x" * 100000)
    log.unlink()
    log.write_bytes(data[: len(data) // 2])
    assert_fails(tree, "hbt_typ_27c_2.50v.log.gz", "unreadable gzip")


def test_kaband_missing_and_extra_corner(tree):
    d = tree / "sim" / KABAND / "corners" / KABAND_ID
    (d / "hbt_bcs_27c_2.50v.log.gz").unlink()
    (d / "hbt_typ_300c_2.50v.log.gz").write_bytes(gzip.compress(b"x"))
    assert_fails(tree, "missing declared corner identity 'hbt_bcs_27c_2.50v'",
                 "unexpected corner identity 'hbt_typ_300c_2.50v'")


def test_kaband_missing_snapshot_dir(tree):
    shutil.rmtree(tree / "sim" / KABAND / "netlist-snapshots" / KABAND_ID)
    assert_fails(tree, "missing netlist snapshot directory")


def test_kaband_missing_snapshot_file(tree):
    (tree / "sim" / KABAND / "netlist-snapshots" / KABAND_ID / "request_2.50v.json").unlink()
    assert_fails(tree, "missing snapshot file request_2.50v.json")


def test_kaband_snapshot_not_json(tree):
    p = tree / "sim" / KABAND / "netlist-snapshots" / KABAND_ID / "klt-report_2.25v.json"
    p.unlink()
    p.write_text("{not json")
    assert_fails(tree, "klt-report_2.25v.json", "not valid JSON")


def test_kaband_missing_companion(tree):
    (tree / "sim" / KABAND / "records" / f"{KABAND_ID}-cells.csv").unlink()
    assert_fails(tree, "missing companion file", f"{KABAND_ID}-cells.csv")


def test_kaband_companion_missing_identity(tree):
    p = tree / "sim" / KABAND / "records" / f"{KABAND_ID}-best.csv"
    lines = p.read_text().splitlines()
    p.unlink()
    p.write_text("\n".join(l for l in lines if not l.startswith("hbt_wcs_125c_2.75v,")) + "\n")
    assert_fails(tree, f"{KABAND_ID}-best.csv", "missing declared corner identity 'hbt_wcs_125c_2.75v'")


def test_kaband_unlisted_companion(tree):
    (tree / "sim" / KABAND / "records" / f"{KABAND_ID}-extra.csv").write_text("a\n1\n")
    assert_fails(tree, "not listed in its record's '## Sidecars'")


def test_kaband_supersedes_must_exist(tree):
    md = own(tree / "sim" / KABAND / "records" / "20261009-095725-dbf8179.md")
    md.write_text(md.read_text().replace("**Supersedes**: 20261009-095220-7f35db5", "**Supersedes**: 20200101-000000-0000000"))
    assert_fails(tree, "Supersedes names record '20200101-000000-0000000'")


def test_cli_exit_codes(tree, capsys):
    assert chk.main(["--root", str(tree), "--skip-history"]) == 0
    (tree / "sim" / NATIVE / "netlist-snapshots" / f"{NATIVE_ID}.spice").unlink()
    assert chk.main(["--root", str(tree), "--skip-history"]) == 1
    assert "ERROR" in capsys.readouterr().err


# ---------------------------------------------------------------- history


@pytest.fixture(scope="module")
def upstream(tmp_path_factory):
    """A real-content repo with branch 'trunk' holding all committed evidence."""
    root = tmp_path_factory.mktemp("upstream")
    shutil.copytree(REPO / "sim", root / "sim", symlinks=False,
                    ignore=shutil.ignore_patterns("harness", "_build", "_selftest", "__pycache__"))
    mirror_manifests(root, REPO)
    mirror_signoff(root, REPO)
    # the lna-linearity adapter reads the ratified row 7/8 targets from the spec table
    (root / "spec").mkdir()
    shutil.copyfile(REPO / "spec" / "target-spec.md", root / "spec" / "target-spec.md")
    mirror_git_objects(root, REPO)
    run(root, "git", "symbolic-ref", "HEAD", "refs/heads/trunk")
    commit(root, "base")
    return root


@pytest.fixture
def pr(upstream, tmp_path):
    """A clone on a feature branch; 'origin/trunk' is the PR base."""
    dst = tmp_path / "pr"
    run(tmp_path, "git", "clone", "-q", "--local", str(upstream), str(dst))
    run(dst, "git", "checkout", "-q", "-b", "feature")
    return dst


def history(root, base="origin/trunk", require=True):
    return chk.check_append_only(root, base, require)[0].items


def clone_record(exp: Path, old: str, new: str):
    """Append a complete, self-consistent copy of a record under a new id."""
    for p in sorted(exp.rglob("*")):
        if p.is_file() and old in str(p.relative_to(exp)) and not p.name.endswith(".pyc"):
            dest = exp / str(p.relative_to(exp)).replace(old, new)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if p.suffix == ".md" or (p.suffix == ".spice" and p.parent.name == "netlist-snapshots"):
                # a fresh record must cite a pinned PDK, not the legacy 'unknown' (issue #85)
                dest.write_text(p.read_text().replace(old, new).replace("(unknown, via", "(0.3.0, via"))
            else:
                shutil.copyfile(p, dest)


def test_history_clean_branch_passes(pr):
    assert history(pr) == []


def test_history_multicommit_pr_modifying_old_record_fails(pr):
    rec = pr / "sim" / NATIVE / "records" / f"{NATIVE_ID}.md"
    rec.write_text(rec.read_text() + "\nedited after the fact\n")
    commit(pr, "tamper")
    (pr / "sim" / NATIVE / "NOTES.txt").write_text("unrelated")
    commit(pr, "later innocent commit")  # the last commit alone looks clean
    assert any(f"{NATIVE_ID}.md" in p and "modified" in p for p in history(pr))
    # Comparing only the last commit (the wrong base) would have missed it:
    assert history(pr, base="HEAD~1") == []


def test_history_deleting_corner_log_fails(pr):
    (pr / "sim" / NATIVE / "corners" / NATIVE_ID / "hbt_typ_27c_2.50v.log").unlink()
    commit(pr)
    assert any("hbt_typ_27c_2.50v.log" in p and "deleted" in p for p in history(pr))


def test_history_renaming_record_fails(pr):
    run(pr, "git", "mv", f"sim/{NATIVE}/records/{NATIVE_ID}.md", f"sim/{NATIVE}/records/{NATIVE_ID}-renamed.md")
    commit(pr)
    assert any(f"{NATIVE_ID}.md" in p and "deleted or renamed" in p for p in history(pr))


def test_history_modifying_kaband_sidecar_fails(pr):
    side = pr / "sim" / KABAND / "records" / f"{KABAND_ID}-points.csv.gz"
    side.write_bytes(gzip.compress(b"corner_id\nx\n"))
    commit(pr)
    assert any(f"{KABAND_ID}-points.csv.gz" in p and "modified" in p for p in history(pr))


def test_history_modifying_snapshot_fails(pr):
    snap = pr / "sim" / KABAND / "netlist-snapshots" / KABAND_ID / "body_2.50v.spice"
    snap.write_text(snap.read_text() + "* edit\n")
    commit(pr)
    assert any("body_2.50v.spice" in p for p in history(pr))


def test_history_adding_file_to_committed_record_fails(pr):
    (pr / "sim" / NATIVE / "corners" / NATIVE_ID / "hbt_typ_85c_2.50v.log").write_text("late addition\n")
    commit(pr)
    assert any("adds a file to record" in p for p in history(pr))


def test_history_appending_complete_new_records_passes(pr):
    clone_record(pr / "sim" / NATIVE, NATIVE_ID, "20261010-000000-abcdef0")
    clone_record(pr / "sim" / KABAND, KABAND_ID, "20261010-000001-abcdef1")
    # independent testbench / harness-side change in a second commit
    commit(pr, "new records")
    (pr / "sim" / NATIVE / "testbench" / "extra-note.txt").write_text("independent change")
    commit(pr, "testbench change")
    assert history(pr) == []
    assert chk.check_format(pr).items == []


def test_history_new_record_then_tamper_fails(pr):
    clone_record(pr / "sim" / NATIVE, NATIVE_ID, "20261010-000000-abcdef0")
    commit(pr, "good new record")
    (pr / "sim" / NATIVE / "corners" / NATIVE_ID / "hbt_typ_27c_2.50v.log").write_text("rewritten\n")
    commit(pr, "tamper")
    assert any("hbt_typ_27c_2.50v.log" in p for p in history(pr))


def test_new_record_missing_a_piece_fails_format(pr):
    clone_record(pr / "sim" / KABAND, KABAND_ID, "20261010-000001-abcdef1")
    (pr / "sim" / KABAND / "corners" / "20261010-000001-abcdef1" / "hbt_typ_27c_2.50v.log.gz").unlink()
    assert any("missing declared corner identity" in p for p in chk.check_format(pr).items)


def test_no_base_is_skipped_loudly_or_fails_when_required(tmp_path):
    root = tmp_path / "lone"
    shutil.copytree(REPO / "sim" / NATIVE, root / "sim" / NATIVE)
    mirror_manifests(root, REPO)
    mirror_signoff(root, REPO)
    run(root, "git", "init", "-q", "-b", "scratch")
    commit(root, "only commit")
    problems, note = chk.check_append_only(root, "0" * 40, False)
    assert problems.items == [] and "SKIPPED" in note
    problems, _ = chk.check_append_only(root, "0" * 40, True)
    assert any("--require-base" in p for p in problems.items)
    assert chk.check_format(root).items == []  # the format half does not depend on history


# ---------------------------------------------------------------- row-coverage staleness


def coverage_problems(root: Path) -> list[str]:
    return chk.check_row_coverage(root).items


def test_rows_mentioned_patterns():
    assert chk.rows_mentioned("see Rows 2-5 and row 17; rows 8, 9 and 10") == {2, 3, 4, 5, 17, 8, 9, 10}
    assert chk.rows_mentioned("no mention, 17 alone") == set()


def test_coverage_current_tree_passes():
    assert coverage_problems(REPO) == []


def test_coverage_stale_latest_record_fails_and_fixed_passes(tree):
    man = tree / "spec" / "row-coverage.json"
    doc = json.loads(man.read_text())
    entry = next(e for e in doc["rows"] if e["row"] == 6)
    recs = sorted((REPO / "sim" / "lna-sparam-nf" / "records").glob("*.md"))
    entry["latest_record"] = f"sim/lna-sparam-nf/records/{recs[0].name}"
    man.write_text(json.dumps(doc))
    found = coverage_problems(tree)
    assert any("row 6" in p and "stale" in p and recs[-1].name in p for p in found), found
    entry["latest_record"] = f"sim/lna-sparam-nf/records/{recs[-1].name}"
    man.write_text(json.dumps(doc))
    assert coverage_problems(tree) == []


# ------------------------------------------------ item-1 block coverage (issue #170)


def test_block_coverage_current_tree_passes():
    from evidence_checks.block_coverage import block_coverage_problems
    assert block_coverage_problems(REPO) == []


def test_mixer_source_with_no_design_source_claim_fails(tmp_path):
    from evidence_checks.block_coverage import block_coverage_problems
    (tmp_path / "signoff").mkdir()
    shutil.copy(REPO / "signoff/block-coverage.json", tmp_path / "signoff")
    (tmp_path / "design").mkdir()
    assert block_coverage_problems(tmp_path) == []
    (tmp_path / "design" / "mixer_core.sch").write_text("v {xschem version=3.4.5}\n")
    found = block_coverage_problems(tmp_path)
    assert any("no_design_source" in p and "mixer_core.sch" in p for p in found), found
    # a content-only mention in a differently named source also trips it
    (tmp_path / "design" / "mixer_core.sch").unlink()
    (tmp_path / "design" / "stage2.spice").write_text("* Gilbert MIXER core\n")
    assert block_coverage_problems(tmp_path)


def test_block_coverage_rot_claim_fails_format(tree):
    """The wired-in check (issue #310) refuses an attestation that overstates coverage."""
    man = tree / "signoff" / "block-coverage.json"
    doc = json.loads(man.read_text())
    doc["block_coverage"]["mixer"] = "sources_committed"
    man.write_text(json.dumps(doc))
    assert any("block-coverage.json" in p for p in problems_of(tree))


def test_block_coverage_missing_attestation_fails_format(tree):
    """The attestation may not be dropped to escape the honesty check (it is the only guard on signoff/)."""
    (tree / "signoff" / "block-coverage.json").unlink()
    assert any("missing block_coverage" in p for p in problems_of(tree))


def test_block_coverage_clean_attestation_keeps_format_green(tree):
    assert problems_of(tree) == []
