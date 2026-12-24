"""evidence_checks.lna_headroom: split out of check_evidence_formats.py (issue #163); no rule changes."""

from __future__ import annotations

import re
from pathlib import Path

from .common import Problems, SOLVER_ARTIFACTS_DIR, has_section, load_json_object, read_gzip_text, reject_foreign_dirs, reject_orphan_sidecars, rel


# ---------------------------------------------------------------------------
# lna-headroom (sim/lna-headroom/run.py, issue #123)
# ---------------------------------------------------------------------------

HEADROOM_BENCH = "lna-headroom"
HEADROOM_RECORD_FILE_RE = re.compile(r"^(\d{8}-\d{6}-[0-9a-f]{7,40})(\.md|\.json|-sweeps\.json\.gz)$")
HEADROOM_STATUSES = ("COLLECTED", "CONTROLS_FAILED", "BASELINE_NOT_REPRODUCED", "NEGATIVE_CONTROL_FAILED")
HEADROOM_OUTCOMES = ("stress_valid_p1db_meets_row8", "stress_valid_p1db_below_row8", "headroom_improved_p1db_undetermined",
                     "no_feasible_candidate", "BASELINE_NOT_REPRODUCED",
                     # stage 2 (issue #132): refinement outcome classes
                     "refined_stress_valid_p1db_meets_row8", "refined_stress_valid_p1db_below_row8",
                     "refined_converged_p1db_still_bounded", "refined_unconverged", "refinement_invalid",
                     # stage 3 (issue #394): the table extended below Rd = 200 ohm on the current core
                     "row8_lower_bound_pass_p1db_undetermined", "CONTROLS_FAILED", "NEGATIVE_CONTROL_FAILED")


def headroom_stage(plan: dict) -> int:
    """The plan stage a (frozen) lna-headroom plan declares: 1 screening only; 2 refinement of named
    candidates; 3 screening plus a refinement of the candidate the selection rule picks."""
    ref = plan.get("refinement") or {}
    return 1 if not ref else int(ref.get("stage", 2))


def headroom_keys(plan: dict) -> tuple[list[str], list[str]]:
    """(request keys, candidate ids) of a lna-headroom record, from the plan the record was
    collected against (issue #394: never from the live plan.json, which moves on). For stage 3 the
    refinement keys are conditional on the record naming a candidate (REFINEMENT_KEY_COUNT)."""
    table = [c.get("id") for c in (plan.get("candidates") or {}).get("table", [])]
    stage = headroom_stage(plan)
    if stage == 1:
        return ["control"] + table, table
    ref = plan["refinement"]
    if stage == 3:
        baseline = (plan.get("candidates") or {}).get("baseline_id")
        return ["control"] + table + ["ref_one", "sparam_ref", f"sparam_{baseline}"], table
    ref_cand_ids = list(ref.get("candidates") or [])
    keys = ["control_one", "control_two"]
    for cid in ref_cand_ids:
        keys += [f"{cid}_one", f"{cid}_two", f"sparam_{cid}"]
    return keys, ref_cand_ids


# The stage-3 keys after control + table (ref_one, sparam_ref, sparam_<baseline>): they exist only
# when the record's refinement names a candidate.
REFINEMENT_KEY_COUNT = 3


def check_lna_headroom(problems: Problems, root: Path, exp_dir: Path) -> None:
    """Structure and honesty of the screening records: files, ids, the frozen plan, one log per request, and
    that the record claims no spec row and states the unchanged-limit scope. Verdict re-derivation is
    ``python3 sim/lna-headroom/run.py verify`` (needs no simulator)."""
    plan_path = exp_dir / "testbench" / "plan.json"
    if not plan_path.is_file():
        problems.add(rel(root, exp_dir), "lna-headroom has no testbench/plan.json declaration")
        return
    load_json_object(problems, root, plan_path)
    # Every record is keyed by ITS OWN frozen plan (the snapshot's plan.json), never by the live
    # plan.json: the live declaration moves on (version 1 -> 2 -> 3) and must not re-key, or
    # orphan, the records collected against an earlier version (issue #394).
    records = exp_dir / "records"
    ids: set[str] = set()
    if records.is_dir():
        groups: dict[str, set[str]] = {}
        for p in sorted(records.iterdir()):
            m = HEADROOM_RECORD_FILE_RE.match(p.name)
            if not m:
                problems.add(rel(root, p), "unexpected file in lna-headroom records/ (only <id>.md, <id>.json, <id>-sweeps.json.gz)")
                continue
            groups.setdefault(m.group(1), set()).add(m.group(2))
        for rid, parts in sorted(groups.items()):
            if ".md" not in parts:
                problems.add(rel(root, records), f"evidence for {rid} belongs to no record (no {rid}.md)")
                continue
            ids.add(rid)
            for ext in (".json", "-sweeps.json.gz"):
                if ext not in parts:
                    problems.add(rel(root, records / f"{rid}.md"), f"record has no {rid}{ext}")
            md = (records / f"{rid}.md").read_text(encoding="utf-8", errors="replace")
            if md.splitlines()[:1] != [f"# {HEADROOM_BENCH} record {rid}"]:
                problems.add(rel(root, records / f"{rid}.md"), f"first line must be '# {HEADROOM_BENCH} record {rid}'")
            for sec in ("Declaration", "Controls and baseline reproduction", "DC voltage allocation",
                        "Gain versus stress tradeoff", "Provenance and raw artifacts"):
                if not has_section(md, sec) and f"## {sec}" not in md:
                    problems.add(rel(root, records / f"{rid}.md"), f"missing required section '## {sec}'")
            js = records / f"{rid}.json"
            rec = load_json_object(problems, root, js) if js.is_file() else None
            snap = exp_dir / "netlist-snapshots" / rid
            frozen = load_json_object(problems, root, snap / "plan.json") or {}
            stage = headroom_stage(frozen)
            keys, cand_ids = headroom_keys(frozen)
            stage2 = stage >= 2
            if frozen and rec is not None and rec.get("stage") != stage:
                problems.add(rel(root, js), f"record stage {rec.get('stage')!r} != the stage {stage} its frozen plan declares")
            if rec is not None and stage == 3:
                for sec in ("Refinement of the selected candidate",):
                    if not has_section(md, sec) and f"## {sec}" not in md:
                        problems.add(rel(root, records / f"{rid}.md"), f"missing required section '## {sec}'")
                for block in ("negative_control", "refinement"):
                    if not isinstance(rec.get(block), dict):
                        problems.add(rel(root, js), f"a stage-3 record must publish {block}")
                ext = rec.get("refinement")
                if isinstance(ext, dict) and cand_ids:
                    sel = ext.get("candidate")
                    if sel is None:
                        # nothing refined is legitimate only if the study is invalid or no candidate was usable
                        if rec.get("status") == "COLLECTED" and (rec.get("ranking") or {}).get("order_all"):
                            problems.add(rel(root, js), "a COLLECTED stage-3 record with usable candidates must name a refined candidate")
                        keys = keys[:-REFINEMENT_KEY_COUNT]
                    elif sel not in cand_ids or rec.get("status") != "COLLECTED":
                        problems.add(rel(root, js), f"refinement.candidate {sel!r} is not a declared candidate of a COLLECTED record")
            if rec is not None:
                if rec.get("record_id") != rid:
                    problems.add(rel(root, js), f"JSON record_id {rec.get('record_id')!r} != {rid!r}")
                if rec.get("status") not in HEADROOM_STATUSES or f"- **Status: {rec.get('status')}**" not in md:
                    problems.add(rel(root, js), f"status {rec.get('status')!r} invalid or not stated in the Markdown")
                if rec.get("spec_rows_claimed_met") != []:
                    problems.add(rel(root, js), "spec_rows_claimed_met must be []")
                oc = (rec.get("ranking") or {}).get("outcome_class")
                if oc not in HEADROOM_OUTCOMES or f"`{oc}`" not in md:
                    problems.add(rel(root, js), f"ranking.outcome_class {oc!r} invalid or not stated in the Markdown")
                if sorted((rec.get("candidates") or {}) ) != sorted(cand_ids):
                    problems.add(rel(root, js), "record does not publish every declared candidate of the frozen plan (rejected ones must stay visible)")
            logs = exp_dir / "corners" / rid
            sp = snap / "plan.json"
            if not sp.is_file():
                problems.add(rel(root, snap), "snapshot has no plan.json")
            elif rec is not None and rec.get("plan_declaration") != frozen:
                problems.add(rel(root, sp), "frozen plan differs from the record's plan_declaration")
            if frozen:
                lin = snap / f"linearity-{Path(frozen['linearity_plan']['file']).stem}.json"
                if not lin.is_file():
                    problems.add(rel(root, lin), "snapshot has no frozen copy of the referenced lna-linearity plan")
            for k in keys:
                for f in (snap / f"body_{k}.spice", snap / f"request_{k}.json", snap / f"report_{k}.json", snap / f"variant_{k}.spice"):
                    if f.name.startswith("variant_") and (k == "control" or k.startswith(("control_", "sparam_")) or k not in cand_ids):
                        continue
                    if not f.is_file():
                        problems.add(rel(root, f), "missing frozen evidence file")
                if not (logs / f"{k}.log.gz").is_file():
                    problems.add(rel(root, logs / f"{k}.log.gz"), "missing raw log")
                else:
                    read_gzip_text(problems, root, logs / f"{k}.log.gz")
            if stage2:
                for f in ("sparam_fixture.spice", "sparam_tb.json"):
                    if not (snap / f).is_file():
                        problems.add(rel(root, snap / f), "missing frozen small-signal reference")
                for cid in cand_ids:
                    if not (snap / f"variant_{cid}.spice").is_file():
                        problems.add(rel(root, snap / f"variant_{cid}.spice"), "missing frozen evidence file")
    reject_orphan_sidecars(problems, root, exp_dir, ids)
    reject_foreign_dirs(problems, root, exp_dir, HEADROOM_BENCH, ("probe-logs", SOLVER_ARTIFACTS_DIR))
