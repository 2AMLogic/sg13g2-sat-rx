#!/usr/bin/env python3
"""Driver for the lna-headroom study (stage 1 screening: issue #123; stage 2 refinement: issue #132;
stage 3 extension below Rd = 200 ohm on the current core: issue #394).

    python3 sim/lna-headroom/run.py check-plan
    python3 sim/lna-headroom/run.py variants [--check]      # (re)write / check the frozen variant decks
    python3 sim/lna-headroom/run.py build [--workdir DIR]
    python3 sim/lna-headroom/run.py collect [--dry-run]
    python3 sim/lna-headroom/run.py verify [RECORD_ID ...]

The declared plan version decides the flow: ``testbench/plan.json`` without a ``refinement`` block
collects the stage-1 screening table; with one (plan_version 2) it collects the stage-2 refinement of
the declared shortlist candidates (single-tone convergence controls, base-only two-tone IIP3 and the
small-signal comparison decks); plan_version 3 (``refinement.stage`` 3) collects the screening table
and then, in the same collection, the refinement of the one candidate its frozen selection rule picks
from the screening numbers (single-tone convergence controls and the small-signal comparison against
C00; no two-tone). Every record is replayed from its OWN frozen plan: no record reads the live plan
or a record id hard-coded here. ``collect`` submits klt requests with an EXPLICIT ``--backend batch``
(Spot fleet) and never falls back to a local run: a failed submit stops the collection, writes nothing
and prints the error. ``verify`` re-derives every published verdict of every committed record (all
three stages) from the frozen logs with no simulator.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import gzip
import json
import sys
from functools import partial
from pathlib import Path

import headroom as H
import linearity as LIN
from headroom import BENCH_DIR, REPO_ROOT, SIM_DIR
import small_signal as SS
from harness import klt_driver
from harness.provenance import git_out as _git_out, sha256_file
from harness.report import RecordExists, allocate_record_id, git_provenance

RECORDS = BENCH_DIR / "records"
LOGS = BENCH_DIR / "corners"
SNAPS = BENCH_DIR / "netlist-snapshots"
SCRATCH = BENCH_DIR / "_build"
MODEL_FILES = ("cornerHBT.lib", "sg13g2_hbt_mod.lib")


CollectionError = klt_driver.CollectionError
git_out = partial(_git_out, cwd=REPO_ROOT)


# ---------------------------------------------------------------------------
# plan / variants
# ---------------------------------------------------------------------------


def cmd_check_plan(args) -> int:
    hp, lp = H.load_plans()
    probs = H.plan_problems(hp, lp, H.DUT_PATH.read_text())
    for p in probs:
        print("FAIL:", p, file=sys.stderr)
    if probs:
        return 1
    stage = H.plan_stage(hp)
    where = (f"references lna-linearity {H.linearity_snapshot_name(hp)} (sha256 verified); baseline reference "
             f"{Path(hp['baseline_reproduction']['record']).name}")
    if stage == 3:
        ref = H.refinement(hp)
        print(f"plan ok: plan_version {hp['plan_version']} (stage 3), {len(H.candidates(hp))} candidates (baseline "
              f"{hp['candidates']['baseline_id']}) x {len(lp['placements'])} placements x {len(L_pins(lp))} single-tone powers; "
              f"then ONE candidate by the frozen selection rule: single-tone variants {', '.join(ref['single_tone']['variants'])}, "
              f"small-signal against C00; small-signal refs sha256-verified; {where}")
    elif stage == 2:
        ref = H.refinement(hp)
        print(f"plan ok: plan_version {hp['plan_version']}, refinement of {', '.join(ref['candidates'])}: "
              f"single-tone variants {', '.join(ref['single_tone']['variants'])} x {len(lp['placements'])} placements x "
              f"{len(L_pins(lp))} single-tone powers; two-tone base only ({len(LIN.sweep_pins(lp, 'two'))} powers); "
              f"small-signal refs sha256-verified; {where}")
    else:
        print(f"plan ok: {len(H.candidates(hp))} candidates (baseline {hp['candidates']['baseline_id']}) x {len(lp['placements'])} "
              f"placements x {len(L_pins(lp))} single-tone powers; {where}")
    return 0


def L_pins(lp):
    return H.L.sweep_pins(lp, "one")


def cmd_variants(args) -> int:
    hp, _ = H.load_plans()
    dut = H.DUT_PATH.read_text()
    bad = 0
    H.VARIANTS_DIR.mkdir(exist_ok=True)
    for c in H.candidates(hp):
        p = H.VARIANTS_DIR / f"{c['id']}.spice"
        text = H.variant_text(dut, c, issue=H.deck_issue(hp))
        if args.check:
            if not p.is_file() or p.read_text() != text:
                print(f"FAIL: {p.name} does not regenerate from the DUT and the plan", file=sys.stderr)
                bad += 1
        else:
            p.write_text(text)
    live = {f"{c['id']}.spice" for c in H.candidates(hp)}
    for p in sorted(H.VARIANTS_DIR.glob("*.spice")):
        if p.name not in live:
            if args.check:
                print(f"FAIL: {p.name} is not a candidate of the live plan (stale deck)", file=sys.stderr)
                bad += 1
            else:
                p.unlink()
                print(f"removed stale {p.name} (its frozen copies stay in the earlier records' snapshots)")
    if not args.check:
        print(f"wrote {len(H.candidates(hp))} variant decks under {H.VARIANTS_DIR}")
    return 1 if bad else 0


# ---------------------------------------------------------------------------
# bodies / klt
# ---------------------------------------------------------------------------


def write_requests(hp, lp, work: Path, backend: str, args, keys=None, selected: str | None = None) -> dict[str, Path]:
    """Write the body and request of every key (or of ``keys``) under ``work``."""
    dut = H.DUT_PATH.read_text()
    n = lp["nominal"]
    refs = SS.load_refs(hp) if H.refinement(hp) else None
    reqs = {}
    for key in (keys if keys is not None else H.request_keys(hp)):
        body = work / f"body_{key}.spice"
        body.write_text(H.body_for_key(hp, lp, key, dut, refs=refs, selected=selected))
        if refs is not None and key.startswith(H.SPARAM):
            sentinel_name, sentinel_node = "lna_rail_v", "v(vdd)"
        else:
            sentinel_name, sentinel_node = "lin_sentinel_v", "v(p2)"
        req = work / f"request_{key}.json"
        req.write_text(json.dumps(klt_driver.klt_request(
            body.name, [n["process"]], [float(n["temperature_c"])], backend, args.timeout_s,
            sentinel_name=sentinel_name, sentinel_node=sentinel_node,
            stage_models=not args.no_stage_models,
            runner_version_check=args.runner_version_check), indent=2) + "\n")
        reqs[key] = req
    return reqs


def submit(key: str, req: Path, work: Path, backend: str, args) -> Path:
    """One klt request on an explicit backend; reuses a complete report (resume).
    Any failure raises: there is no local fallback."""
    return klt_driver.submit_request(req, work / f"report_{key}.json", key, backend, args.klt_cmd, work,
                                     wait_for_capacity=args.wait_for_capacity)


def run_requests(reqs: dict[str, Path], work: Path, backend: str, args) -> tuple[dict, dict]:
    """Submit every request on the explicit backend and read each unit: serially (as every
    earlier record was collected) or, with ``--max-in-flight`` > 1, as one ``klt sim
    --batch-set`` whose members queue on the fleet. A failed submit raises: there is no local
    fallback, and the successful reports stay under ``work`` so an interrupted collection resumes."""
    if args.max_in_flight > 1:
        klt_driver.submit_set(list(reqs.items()), work, klt_cmd=args.klt_cmd, max_in_flight=args.max_in_flight,
                              capacity_retries=args.capacity_retries, wait_for_capacity=args.wait_for_capacity)
    else:
        for key, req in reqs.items():
            submit(key, req, work, backend, args)
    texts, reports = {}, {}
    for key in reqs:
        data, text = read_unit(work / f"report_{key}.json")
        texts[key], reports[key] = text, data
    return texts, reports


read_unit = klt_driver.read_unit


def cmd_build(args) -> int:
    hp, lp = H.load_plans()
    work = Path(args.workdir or SCRATCH / "build").resolve()
    work.mkdir(parents=True, exist_ok=True)
    keys = H.screening_keys(hp) if H.plan_stage(hp) == 3 else None
    reqs = write_requests(hp, lp, work, args.backend, args, keys=keys)
    note = "" if keys is None else (f"; the refinement requests ({', '.join(k for k in H.request_keys(hp) if k not in keys)}) "
                                    "are generated by collect after the screening names its candidate")
    print(f"wrote {len(reqs)} bodies/requests under {work}{note}")
    return 0


# ---------------------------------------------------------------------------
# provenance / record
# ---------------------------------------------------------------------------


def dirty_code() -> list[str]:
    st = git_out("status", "--porcelain", "--", "sim/lna-headroom", "sim/lna-linearity", "design/netlist/lna_stage1.spice")
    return [ln for ln in st.splitlines() if "_build" not in ln]


def _f(x, fmt="{:.2f}") -> str:
    return "n/a" if x is None or isinstance(x, str) else fmt.format(x)


def _baseline_placements(baseline: dict, reference: str) -> list[str]:
    return [
        f"  - {name}: first violation {c['first_violation_pin_dbm']} dBm ({c['identity']}) vs {reference} "
        f"{c['historical_first_violation_pin_dbm']} dBm ({c['historical_identity']}); max Q2 V_CE peak delta "
        f"{c['max_vce_q2_peak_delta_v'] * 1e3:.2f} mV, max delivered-power delta {c['max_delivered_power_delta_db']:.3f} dB: "
        f"{'ok' if c['reproduced'] else 'FAIL'}"
        for name, c in baseline["per_placement"].items()
    ]


def _dc_allocation(candidates: dict) -> list[str]:
    lines = ["", "## DC voltage allocation (nominal)", "",
             "| cand | R2b | Rd | Vc1 | Vb2 | V_CE Q1 | V_CE Q2 | V_BE Q2 | Ic(Q1) mA | gates failed |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for cid, c in candidates.items():
        d, k = c["dc"], c["candidate"]
        lines.append(f"| {cid} | {k['r2b_ohm']:g} | {k['rd_ohm']:g} | {d['vc1_v']:.3f} | {d['vb2_v']:.3f} | "
                     f"{d['vce_q1_v']:.3f} | {d['vce_q2_v']:.3f} | {d['vbe_q2_v']:.3f} | "
                     f"{d['ic_q1_ma_from_re1']:.2f} | {', '.join(c['gates']['failed']) or 'none'} |")
    return lines


def _gain_vs_stress(candidates: dict, gate: str) -> list[str]:
    lines = ["", "## Gain versus stress tradeoff (relative to C00)", "",
             "| cand | worst stress-free dBm | headroom gain dB (input-referred) | min gain loss dB | "
             f"net OUTPUT headroom dB | {gate} failed |", "|---|---|---|---|---|---|"]
    for cid, c in candidates.items():
        m = c["metrics"]
        loss = [v for v in (c["gates"]["gain_loss_db"] or {}).values() if v is not None]
        lines.append(f"| {cid} | {_f(m['worst_stress_free_pin_dbm'], '{:g}')} | {_f(m['headroom_gain_db'], '{:+.1f}')} | "
                     f"{_f(max(loss) if loss else None, '{:.2f}')} (worst) | {_f(m['net_output_headroom_db'], '{:+.1f}')} | "
                     f"{', '.join(c[gate]['failed']) or 'none'} |")
    return lines


def _provenance_lines(rid: str, rec: dict, *, refined: bool) -> list[str]:
    env = rec["environment"]
    lines = ["", "## Provenance and raw artifacts",
             f"- Git: commit `{env['git']['commit']}` (dirty: {str(env['git']['dirty']).lower()}), "
             "minted by `python3 sim/lna-headroom/run.py collect`.",
             f"- Client: `{env['klt_client']}`; PDK artifact pin sha256 `{env['pdk_artifact_sha256']}`."]
    for r in rec["klt_requests"]:
        lines.append(f"- request `{r['key']}`: backend {r['backend']}, status {r['status']}, engine {r['engine']} "
                     f"{r['engine_version']}, models_lib_sha256 `{r['models_lib_sha256']}`, remote {json.dumps(r['remote'], sort_keys=True)}")
    extra = ", small-signal fixture/manifest" if refined else ""
    point = "sweep point" if refined else "point"
    lines += [f"- Raw logs `corners/{rid}/<request>.log.gz`; frozen plan, DUT, variants{extra}, bodies, requests, "
              f"reports `netlist-snapshots/{rid}/`; every {point} `records/{rid}-sweeps.json.gz`. Re-derive with "
              "`python3 sim/lna-headroom/run.py verify`.", ""]
    return lines


def render_md(rid: str, status: str, rec: dict) -> str:
    hp, rk, bl = rec["plan_declaration"], rec["ranking"], rec["baseline_reproduction"]
    L = [f"# lna-headroom record {rid}", "", f"- **Status: {status}**",
         "- **Experiment**: lna-headroom (issue #123), stage 1 screening", f"- **Started (UTC)**: {rec['started_utc']}", "",
         f"**Claim**: {hp['scope']}", "",
         "**Spec rows**: row 8 (input P1dB, target >= -25 dBm), row 7 (IIP3, target >= -15 dBm; not re-measured in this stage) and "
         "row 17 (V_CE <= 1.4 V). None is relaxed. Ideal passives, the draft band and nominal-only scope are unchanged.", "",
         "## Declaration",
         f"- Plan `sim/lna-headroom/testbench/plan.json` sha256 `{rec['plan']['sha256']}`, committed at `{rec['plan']['commit']}` "
         f"(dirty: {str(rec['plan']['dirty']).lower()}). Candidate table, gates, ranking, shortlist and outcome rules were frozen before collection.",
         f"- Reused nonlinear method: `{hp['linearity_plan']['file']}` sha256 `{hp['linearity_plan']['sha256']}` (single-tone sweep -56..-16 dBm, 2 dB, "
         "three placements, available-power convention, P1dB extractor, V_CE/V_BE limits, collector-current diagnostics with applicability UNRESOLVED and "
         "complete_envelope false).",
         "- Screening is single-tone, base timing only: no timestep/window convergence, no two-tone IIP3, no NF or stability is claimed by this record.",
         f"- DUT `{rec['dut']['file']}` sha256 `{rec['dut']['sha256']}`; varied only R1b/R2b (sum held at 8.5 kohm) and Rd; frozen decks in `variants/` and the snapshot.",
         "", "## Controls and baseline reproduction",
         f"- ngspice analytic cubic control (identical generated block and extractor, klt batch): {'PASS' if rec['ngspice_control']['pass'] else 'FAIL'} "
         f"(P1dB error {rec['ngspice_control']['error_db']:+.3f} dB, tol {rec['ngspice_control']['tol_db']}; gain error {rec['ngspice_control']['gain_error_db']:+.3f} dB, tol {rec['ngspice_control']['gain_tol_db']})",
         f"- Baseline C00 vs `{bl['record']}`: **{'REPRODUCED' if bl['reproduced'] else 'NOT REPRODUCED'}** (tolerances {bl['tolerances']})"]
    L += _baseline_placements(bl, "historical")
    L += _dc_allocation(rec["candidates"])
    L += ["", "## Single-tone stress-qualified outcomes (all candidates, rejected ones included)", "",
          "Stress-free power = last swept available power before the first limit violation. P1dB is a number only where the 1 dB crossing is bracketed by "
          "stress-valid points; otherwise `> x` is a one-sided bound. 'gap' = how far (dB) the stress-free power is below the unchanged -25 dBm target.", "",
          "| cand | placement | baseline gain dB | stress-free dBm | first violation | limit | gain drop at stress-free dB | P1dB | gap to -25 dBm dB |",
          "|---|---|---|---|---|---|---|---|---|"]
    for cid, c in rec["candidates"].items():
        for n, p in c["placements"].items():
            s, q = p["stress"], p["p1db"]
            pd = f"{q['p1db_in_dbm']:.2f}" if q["status"] == "ok" else (f"> {q['p1db_in_dbm_gt']:g} (bounded)" if q["status"] == "bounded" else "unavailable")
            L.append(f"| {cid} | {n} | {_f(p['baseline_gain_db'])} | {_f(s['stress_free_pin_dbm'], '{:g}')} | "
                     f"{_f(s['first_violation_pin_dbm'], '{:g}')} | {s['limit_identity'] or 'none in sweep'} | "
                     f"{_f(p['gain_drop_at_stress_free_db'], '{:.3f}')} | {pd} | {_f(p['gap_to_row8_target_db'], '{:.0f}')} |")
    L += _gain_vs_stress(rec["candidates"], "gates")
    L += ["", "## Ranking, shortlist and outcome (rules from the frozen plan)",
          f"- Ranked (G_dc, G_gain, G_base all pass): {', '.join(rk['admitted']) or 'none'}",
          f"- Shortlist for refinement (headroom gain >= {hp['shortlist']['min_headroom_gain_db']:g} dB and net output headroom > 0): {', '.join(rk['shortlist']) or 'EMPTY'}",
          "- Not ranked: " + ("; ".join(f"{k}: {', '.join(v)}" for k, v in rk["not_ranked"].items()) or "none"),
          f"- **Outcome class: `{rk['outcome_class']}`**"]
    L += _provenance_lines(rid, rec, refined=False)
    return "\n".join(L)


def render_md_v2(rid: str, status: str, rec: dict) -> str:
    hp, rk, bl = rec["plan_declaration"], rec["ranking"], rec["baseline_reproduction"]
    ref = hp["refinement"]
    ctl = rec["ngspice_control"]
    itgt = hp["targets"]["iip3_dbm"]
    L = [f"# lna-headroom record {rid}", "",
         f"- **Status: {status}**",
         "- **Experiment**: lna-headroom (issue #132), stage 2 refinement of the stage-1 shortlist",
         f"- **Started (UTC)**: {rec['started_utc']}", "",
         f"**Claim**: {hp['scope']}", "",
         "**Spec rows**: row 8 (input P1dB, target >= -25 dBm), row 7 (IIP3, target >= -15 dBm) and row 17 "
         "(V_CE <= 1.4 V). None is relaxed and none is claimed met. Ideal passives, the draft band and the "
         "nominal-only scope (hbt_typ, 27 C, 2.5 V) are unchanged.", "",
         "## Declaration",
         f"- Plan `sim/lna-headroom/testbench/plan.json` (plan_version {hp['plan_version']}) sha256 `{rec['plan']['sha256']}`, "
         f"committed at `{rec['plan']['commit']}` (dirty: {str(rec['plan']['dirty']).lower()}). Refined candidates "
         f"({', '.join(ref['candidates'])}), timing controls, two-tone grid, validity, ranking and outcome rules were "
         "frozen before collection.",
         f"- Reused nonlinear method: `{hp['linearity_plan']['file']}` sha256 `{hp['linearity_plan']['sha256']}` "
         "(single-tone sweep -56..-16 dBm, 2 dB; two-tone sweep -56..-36 dBm per tone, 1 dB; three placements; "
         "available-power convention; P1dB / IIP3 extractors; V_CE/V_BE limits; collector-current diagnostics with "
         "applicability UNRESOLVED and complete_envelope false).",
         f"- Single-tone convergence controls: variants {', '.join(ref['single_tone']['variants'])} at all three "
         "placements per candidate; the base estimator outcome must be reproduced by both refinements.",
         "- Two-tone: base timing only, all three placements per candidate; points outside the operating limits are "
         "classified and excluded, never fitted through; no two-tone convergence is claimed.",
         f"- Small-signal: `sim/lna-sparam-nf` conventions byte-identical (fixture sha256 "
         f"`{ref['small_signal']['fixture']['sha256']}`; manifest sha256 `{ref['small_signal']['manifest']['sha256']}`); "
         "the fixture's embedded verbatim DUT is replaced by the candidate's frozen variant deck; one klt request per "
         "candidate at the nominal corner. The comparison is descriptive: no gain/NF/stability gate, no row assessed.",
         f"- Rd extension: {ref['rd_extension']}",
         f"- DUT `{rec['dut']['file']}` sha256 `{rec['dut']['sha256']}`; varied only R1b/R2b (sum held at 8.5 kohm) and Rd; "
         "frozen decks in `variants/` and the snapshot.", "",
         "## Controls and baseline reproduction",
         _ctl_line("single tone (P1dB)", ctl["evaluations"]["one"]),
         _ctl_line("two tone (IIP3)", ctl["evaluations"]["two"]),
         f"- Reference candidate C00 vs stage-1 record `{bl['record']}`: **{'REPRODUCED' if bl['reproduced'] else 'NOT REPRODUCED'}** "
         f"(tolerances {bl['tolerances']})"]
    L += _baseline_placements(bl, "stage-1")
    L += _dc_allocation(rec["candidates"])
    L += ["", "## Single-tone refinement and convergence", "",
          "Base outcome per placement (stress boundary and P1dB from the base timing), then the frozen convergence "
          "controls: both refinements must reproduce the base estimator outcome or the placement is unconverged. "
          "P1dB stays a one-sided bound unless the crossing is bracketed by stress-valid points.", "",
          "| cand | placement | base gain dB | stress-free dBm | first violation | P1dB (base) | half_step | double_window | converged |",
          "|---|---|---|---|---|---|---|---|---|"]
    for cid, c in rec["candidates"].items():
        for n, p in c["placements"].items():
            s, q = p["stress"], p["p1db"]
            pd = f"{q['p1db_in_dbm']:.2f}" if q["status"] == "ok" else \
                (f"> {q['p1db_in_dbm_gt']:g} (bounded)" if q["status"] == "bounded" else "unavailable")
            convs = c["convergence"][n]
            cells = [_conv_cell(cv) for cv in convs]
            L.append(f"| {cid} | {n} | {_f(p['baseline_gain_db'])} | {_f(s['stress_free_pin_dbm'], '{:g}')} | "
                     f"{_f(s['first_violation_pin_dbm'], '{:g}')} ({s['limit_identity'] or 'none in sweep'}) | {pd} | "
                     + " | ".join(cells) + f" | {'yes' if c['validity']['V_conv'] else 'NO'} |")
    L += ["", "## Two-tone IIP3 (nominal)", "",
          f"Fitted only from contiguous usable points inside the operating limits (stress-excluded points are listed "
          f"and excluded, never fitted through); reported value is the lower sideband; unchanged row-7 target "
          f">= {itgt:g} dBm, not claimed.", "",
          "| cand | placement | IIP3 dBm | sideband spread dB | fitted interval dBm | extrapolation dB | first two-tone violation |",
          "|---|---|---|---|---|---|---|"]
    for cid, c in rec["candidates"].items():
        for n, t in c["two_tone"].items():
            r = t["iip3"]
            if r["status"] == "ok":
                worst = min((s for s in r["sidebands"].values() if s["status"] == "ok"), key=lambda s: s["iip3_dbm"])
                L.append(f"| {cid} | {n} | **{r['iip3_dbm']:.2f}** | {r['sideband_spread_db']:.2f} | "
                         f"{worst['interval_dbm'][0]:g}..{worst['interval_dbm'][1]:g} | {worst['extrapolation_db']:.1f} | "
                         + (_fv_cell(t["first_violation"]) or "none in sweep") + " |")
            else:
                L.append(f"| {cid} | {n} | unavailable: {r['reason']} | | | | "
                         + (_fv_cell(t["first_violation"]) or "none in sweep") + " |")
    excl = _two_tone_excluded(rec)
    L += ["", "Excluded / stress-rejected two-tone sweep points (never fitted):"]
    L += (excl or ["  - none"])
    L += ["", "## Small-signal gain, NF and stability (sim/lna-sparam-nf conventions)", "",
          "Analyses, as declared by the bench manifest: S-parameters / k / |Delta| / mu / NF from `ac lin 3 17.7e9 21.2e9` "
          "(17.7 / 19.45 / 21.2 GHz, the DRAFT band's edges and centre) with the two-ac power-wave method; NF from the "
          "`noise` analysis with the noiseless reference source (source noise added analytically at T0 = 300.15 K); the "
          "stability sweep from `ac dec 100 1e9 1e11` in both directions; the operating point from `op`. Descriptive "
          "comparison against C00; no row is assessed.", ""]
    for cid, c in rec["candidates"].items():
        m = c["small_signal"]["measurements"]
        L.append(f"### {cid}")
        L.append("")
        L.append("| quantity (analysis) | lo (17.7 GHz) | mid (19.45 GHz) | hi (21.2 GHz) |")
        L.append("|---|---|---|---|")
        for label, pre in (("S11 dB (AC)", "s11_db"), ("S21 dB (AC)", "s21_db"), ("S22 dB (AC)", "s22_db"),
                           ("S12 dB (AC)", "s12_db"), ("k (AC)", "k"), ("|Delta| (AC)", "d"), ("mu (AC)", "mu"),
                           ("MSG dB (AC)", "msg_db"), ("NF dB (noise)", "nf_db")):
            L.append(f"| {label} | {m[pre + '_lo']:.3f} | {m[pre + '_mid']:.3f} | {m[pre + '_hi']:.3f} |")
        L.append(f"| op: V_CE Q1 / Q2 V (op) | {m['q1_vce']:.3f} / {m['q2_vce']:.3f} | | |")
        L.append(f"| op: Ic/(3 mA x Nx) Q1 / Q2 (op) | {m['q1_icfrac']:.3f} / {m['q2_icfrac']:.3f} | | |")
        L.append(f"| op: Idd mA / Pdc mW (op) | {m['idd_ma']:.3f} / {m['pdc_mw']:.3f} | | |")
        L.append("")
        if c["small_signal"]["vs_baseline"] is not None:
            v = c["small_signal"]["vs_baseline"]
            L.append(f"vs C00: dS21 {v['s21_db']['s21_db_mid']:+.2f} dB (mid, {v['s21_db']['s21_db_lo']:+.2f} / "
                     f"{v['s21_db']['s21_db_hi']:+.2f} lo/hi), dNF {v['nf_db']['nf_db_mid']:+.3f} dB (mid), "
                     f"dk(mid) {v['k']['k_mid']:+.3f}, sweep kmin {m['sw_kmin']:.3f} at {m['sw_fkmin_ghz']:.2f} GHz "
                     f"(C00 {rec['candidates'][hp['candidates']['baseline_id']]['small_signal']['measurements']['sw_kmin']:.3f}), "
                     f"sweep kmin in band {m['sw_kmin_lo']:.3f}..{m['sw_kmin_hi']:.3f}, mu_min {m['sw_mumin']:.3f}, "
                     f"n_unstable {m['sw_nunst']:g}")
            L.append("")
    L += _gain_vs_stress(rec["candidates"], "validity")
    L += ["", "## Ranking, validity and outcome (rules from the frozen plan)",
          f"- Ranked (V_conv pass, controls and stage-1 reproduction ok): {', '.join(rk['ranked']) or 'none'}",
          "- Not ranked: " + ("; ".join(f"{k}: {', '.join(v)}" for k, v in rk["not_ranked"].items()) or "none"),
          f"- **Outcome class: `{rk['outcome_class']}`**"]
    L += _provenance_lines(rid, rec, refined=True)
    return "\n".join(L)


def _p1db_cell(q: dict) -> str:
    if q["status"] == "ok":
        return f"{q['p1db_in_dbm']:.2f}"
    return f"> {q['p1db_in_dbm_gt']:g} (bounded)" if q["status"] == "bounded" else "unavailable"


def _gap_cell(x) -> str:
    return "n/a" if x is None else f"{x:.1f}"


def _small_signal_tables(ss: dict, cids: list[str]) -> list[str]:
    ms = {cids[0]: ss["measurements"], cids[1]: ss["reference"]}
    L = ["| quantity (analysis) | " + " | ".join(f"{c} lo / mid / hi (17.7 / 19.45 / 21.2 GHz)" for c in cids) + " |",
         "|---|" + "---|" * len(cids)]
    for label, pre in (("S11 dB (AC)", "s11_db"), ("S21 dB (AC)", "s21_db"), ("S22 dB (AC)", "s22_db"),
                       ("S12 dB (AC)", "s12_db"), ("k (AC)", "k"), ("|Delta| (AC)", "d"), ("mu (AC)", "mu"),
                       ("MSG dB (AC)", "msg_db"), ("NF dB (noise)", "nf_db")):
        cells = []
        for c in cids:
            m = ms[c]
            cells.append(f"{m[pre + '_lo']:.3f} / {m[pre + '_mid']:.3f} / {m[pre + '_hi']:.3f}")
        L.append(f"| {label} | " + " | ".join(cells) + " |")
    return L


def render_md_v3(rid: str, status: str, rec: dict) -> str:
    hp, rk, bl, ext = rec["plan_declaration"], rec["ranking"], rec["baseline_reproduction"], rec["refinement"]
    ref = hp["refinement"]
    ctl = rec["ngspice_control"]
    neg = rec["negative_control"]
    st = rk["row8_statement"]
    tgt = hp["targets"]["p1db_dbm"]
    top = st.get("sweep_top_dbm")
    sel = ext["candidate"]
    L = [f"# lna-headroom record {rid}", "",
         f"- **Status: {status}**",
         "- **Experiment**: lna-headroom (issue #394), stage 3: candidate table extended below Rd = 200 ohm on the current core, "
         "and refinement of the one candidate the frozen selection rule names",
         f"- **Started (UTC)**: {rec['started_utc']}", "",
         f"**Claim**: {hp['scope']}", "",
         "**Spec rows**: row 8 (input P1dB, target >= -25 dBm), row 7 (IIP3, target >= -15 dBm; not measured in this stage) and "
         "row 17 (V_CE <= 1.4 V). None is relaxed and none is claimed met. Nominal corner only (hbt_typ, 27 C, 2.5 V), ideal "
         "passives, the draft band unchanged; no claim extends beyond the tested table.", "",
         "## Declaration",
         f"- Plan `sim/lna-headroom/testbench/plan.json` (plan_version {hp['plan_version']}) sha256 `{rec['plan']['sha256']}`, "
         f"committed at `{rec['plan']['commit']}` (dirty: {str(rec['plan']['dirty']).lower()}). Candidate table, gates, the gain-gate "
         "and shortlist application to lower Rd, ranking, shortlist, refinement selection, outcome classes and the row-8 statement "
         "rule were frozen before collection; the refined candidate was chosen by the frozen rule from the screening numbers.",
         f"- Reused nonlinear method: `{hp['linearity_plan']['file']}` sha256 `{hp['linearity_plan']['sha256']}` "
         "(single-tone sweep -56..-16 dBm, 2 dB; three placements; available-power convention; P1dB extractor; V_CE/V_BE limits; "
         "collector-current diagnostics with applicability UNRESOLVED and complete_envelope false).",
         "- Screening is single-tone, base timing only. The limit-free P1dB column is NOT A RESULT: it is the same extractor with "
         "the operating limits not enforced, published only to locate where the limit-free 1 dB crossing lies.",
         f"- DUT `{rec['dut']['file']}` sha256 `{rec['dut']['sha256']}` (the current, post-#79 core); varied only R1b/R2b (sum held "
         "at 8.5 kohm) and Rd; frozen decks in `variants/` and the snapshot. Lower Rd leaves the DC operating point unchanged.",
         f"- Two-tone IIP3: {ref['two_tone']}.", "",
         "## Controls and baseline reproduction",
         _ctl_line("single tone (P1dB)", {**ctl, "result": {"status": "ok"}}),
         f"- Baseline C00 vs `{bl['record']}`: **{'REPRODUCED' if bl['reproduced'] else 'NOT REPRODUCED'}** (tolerances {bl['tolerances']})"]
    L += _baseline_placements(bl, "reference")
    per_all = [(cid, n, c) for cid, per in neg["per_placement"].items() for n, c in per.items()]
    rejected = sum(len(c["points_outside_limits_dbm"]) for _, _, c in per_all)
    crashed = sum(len(c["sim_failed_dbm"]) for _, _, c in per_all)
    bad = [f"{cid} {n}" for cid, n, c in per_all if not c["ok"]]
    gapped = [f"{cid} {n}" for cid, n, c in per_all if c["points_outside_limits_dbm"] and not c["contiguous_from_first_violation"]]
    L += [f"- Negative control (a point outside the voltage limits is rejected and not fitted): **{'PASS' if neg['pass'] else 'FAIL'}** "
          f"({rejected} sweep points outside the limits in the table; required: each excluded by the P1dB fit with the extractor's "
          f"'outside DUT operating limits' reason and none inside a fit bracket; failed simulations, not counted as limit "
          f"violations: {crashed}; exercised: {str(neg['exercised']).lower()}"
          f"{'; broken points not contiguous from the first violation at ' + ', '.join(gapped) if gapped else ''}"
          f"{'; failed at ' + ', '.join(bad) if bad else ''})"]
    L += _dc_allocation(rec["candidates"])
    L += ["", "## Single-tone stress-qualified outcomes (all candidates, gate-failing ones included)", "",
          "Stress-free power = last swept available power before the first limit violation. P1dB is a number only where the 1 dB "
          "crossing is bracketed by stress-valid points; otherwise `> x` is a one-sided bound. 'gain loss' is against C00 at the "
          "same placement (the quantity the gain gate bounds). 'limit-free P1dB' locates the 1 dB crossing of the same sweep with "
          "the operating limits NOT enforced (NOT A RESULT); 'gap to bracket' = limit-free P1dB minus stress-free power, i.e. how "
          "much further the stress boundary would have to move before the crossing is bracketed by stress-valid points (n/a when "
          f"the limit-free crossing lies above the sweep top, {top:g} dBm).", "",
          "| cand | R2b ohm | Rd ohm | placement | baseline gain dB | gain loss dB | stress-free dBm | first violation | limit | "
          "gain drop at stress-free dB | P1dB | limit-free P1dB dBm (not a result) | gap to bracket dB | gap to -25 dBm dB |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for cid, c in rec["candidates"].items():
        k = c["candidate"]
        for n, p in c["placements"].items():
            s_, q, free = p["stress"], p["p1db"], p["limit_free_p1db"]
            fc = _p1db_cell(free) + (" (above sweep top)" if free["status"] == "bounded" else "")
            L.append(f"| {cid} | {k['r2b_ohm']:g} | {k['rd_ohm']:g} | {n} | {_f(p['baseline_gain_db'])} | "
                      f"{_f(c['gates']['gain_loss_db'].get(n), '{:.2f}')} | {_f(s_['stress_free_pin_dbm'], '{:g}')} | "
                      f"{_f(s_['first_violation_pin_dbm'], '{:g}')} | {s_['limit_identity'] or 'none in sweep'} | "
                      f"{_f(p['gain_drop_at_stress_free_db'], '{:.3f}')} | {_p1db_cell(q)} | {fc} | "
                      f"{_gap_cell(p['gap_to_bracket_db'])} | {_f(p['gap_to_row8_target_db'], '{:.0f}')} |")
    L += _gain_vs_stress(rec["candidates"], "gates")
    L += ["", "## Ranking, shortlist, outcome and the row-8 statement (rules from the frozen plan)", "",
          f"- Ranked (G_dc, G_gain, G_base all pass): {', '.join(rk['admitted']) or 'none'}",
          f"- Order over every candidate passing G_dc and G_base, gain gate not applied (read by the outcome class, the row-8 "
          f"statement and the refinement fallback): {', '.join(rk['order_all']) or 'none'}",
          f"- Shortlist (headroom gain >= {hp['shortlist']['min_headroom_gain_db']:g} dB and net output headroom > 0): "
          f"{', '.join(rk['shortlist']) or 'EMPTY'}",
          "- Not ranked: " + ("; ".join(f"{k}: {', '.join(v)}" for k, v in rk["not_ranked"].items()) or "none"),
          f"- **Outcome class: `{rk['outcome_class']}`**", "",
          f"**Row-8 statement (`{st['kind']}`)**: " + _row8_sentence(st, rec, tgt), ""]
    L += _refinement_lines(rec, ext, ref)
    L += ["", "## Small-signal gain, NF and stability (sim/lna-sparam-nf conventions)", "",
          "Analyses, as declared by the bench manifest: S-parameters / k / |Delta| / mu / NF from `ac lin 3 17.7e9 21.2e9` "
          "(17.7 / 19.45 / 21.2 GHz, the DRAFT band's edges and centre) with the two-ac power-wave method; NF from the "
          "`noise` analysis with the noiseless reference source (source noise added analytically at T0 = 300.15 K); the "
          "stability sweep from `ac dec 100 1e9 1e11` in both directions; the operating point from `op`. Descriptive "
          "comparison against C00; no row is assessed.", ""]
    if sel is not None:
        bid = hp["candidates"]["baseline_id"]
        L += _small_signal_tables(ext["small_signal"], [sel, bid])
        for c in (sel, bid):
            m = ext["small_signal"]["measurements" if c == sel else "reference"]
            L += [f"| op: {c} V_CE Q1 / Q2 V (op) | {m['q1_vce']:.3f} / {m['q2_vce']:.3f} | |",
                  f"| op: {c} Ic/(3 mA x Nx) Q1 / Q2 (op) | {m['q1_icfrac']:.3f} / {m['q2_icfrac']:.3f} | |"]
        L.append("")
        ss = ext["small_signal"]
        if ss["vs_baseline"] is not None:
            v, m = ss["vs_baseline"], ss["measurements"]
            L += [f"- {sel} vs C00: dS21 {v['s21_db']['s21_db_mid']:+.2f} dB (mid, {v['s21_db']['s21_db_lo']:+.2f} / "
                  f"{v['s21_db']['s21_db_hi']:+.2f} lo/hi), dNF {v['nf_db']['nf_db_mid']:+.3f} dB (mid, {v['nf_db']['nf_db_lo']:+.3f} / "
                  f"{v['nf_db']['nf_db_hi']:+.3f} lo/hi), dS11(mid) {v['s11_db']['s11_db_mid']:+.2f} dB, dS22(mid) {v['s22_db']['s22_db_mid']:+.2f} dB, "
                  f"dk(mid) {v['k']['k_mid']:+.3f}, sweep kmin {m['sw_kmin']:.3f} at {m['sw_fkmin_ghz']:.2f} GHz, sweep kmin in band "
                  f"{m['sw_kmin_lo']:.3f}..{m['sw_kmin_hi']:.3f}, mu_min {m['sw_mumin']:.3f}, n_unstable {m['sw_nunst']:g}", ""]
    else:
        L += ["No candidate was refined (the screening is invalid), so no small-signal comparison exists.", ""]
    L += _provenance_lines(rid, rec, refined=True)
    return "\n".join(L)


def _row8_sentence(st: dict, rec: dict, tgt: float) -> str:
    cid = st.get("candidate")
    if cid is None:
        return "none (the screening is invalid)."
    c = rec["candidates"][cid]
    loss = c["gates"]["gain_loss_db"]
    gate = " (outside the gain gate)" if st["outside_gain_gate"] else ""
    if st["kind"] == "gain_cost_of_reaching_row8":
        p = {n: q["p1db"]["p1db_in_dbm"] for n, q in c["placements"].items()}
        return (f"{cid}{gate} has a stress-valid P1dB of {p['low']:.2f} / {p['mid']:.2f} / {p['high']:.2f} dBm at the low / mid / high "
                f"placement, each >= {tgt:g} dBm; the gain cost of reaching it is {loss['low']:.2f} / {loss['mid']:.2f} / "
                f"{loss['high']:.2f} dB against C00 (worst placement {st['worst_stress_free_pin_dbm']:g} dBm stress-free).")
    gaps = st["gap_to_bracket_db"]
    gs = " / ".join(_gap_cell(gaps[n]) for n in ("low", "mid", "high"))
    sf = st["stress_free_pin_dbm"]
    base = (f"{cid}{gate}: stress-free {sf['low']:g} / {sf['mid']:g} / {sf['high']:g} dBm (worst {st['worst_stress_free_pin_dbm']:g} dBm, "
            f"{abs(st['gap_to_target_db']):.0f} dB {'below' if st['gap_to_target_db'] > 0 else 'at or above'} {tgt:g} dBm), "
            f"gain cost {loss['low']:.2f} / {loss['mid']:.2f} / {loss['high']:.2f} dB "
            f"against C00, input-referred headroom gain {st['headroom_gain_db']:+.1f} dB, net output headroom {st['net_output_headroom_db']:+.1f} dB; "
            f"gap to bracketing the 1 dB crossing, low / mid / high: {gs} dB (limit-free P1dB "
            + " / ".join(_p1db_cell(st["limit_free_p1db"][n]) for n in ("low", "mid", "high")) + " dBm, not a result).")
    if st["kind"] == "no_tested_setting_reaches_row8":
        return "no tested bias/load setting reaches -25 dBm within the voltage limits; best candidate of the table " + base
    if st["kind"] == "undetermined_remaining_gap":
        return ("row 8 is still undetermined: a one-sided P1dB bound clears the target as a lower bound, but no 1 dB crossing "
                "is bracketed by stress-valid points; the remaining gap is the gap to bracketing above. " + base[0].upper() + base[1:])
    return base


def _refinement_lines(rec: dict, ext: dict, ref: dict) -> list[str]:
    sel = ext["candidate"]
    L = ["## Refinement of the selected candidate (rules from the frozen plan)", ""]
    if sel is None:
        return L + [f"- No candidate was refined: the screening is invalid (verdict `{ext['verdict']}`).", ""]
    v = ext["validity"]
    sr = ext["screen_reproduction"]
    L += [f"- Selection: `{ext['selection']}` -> **{sel}**{' (refined outside the gain gate)' if ext['outside_gain_gate'] else ''}; "
          f"single-tone variants {', '.join(ref['single_tone']['variants'])} at all three placements (`ref_one`), small-signal "
          "against C00 (`sparam_ref`, `sparam_C00`).",
          f"- Validity: V_ctl {v['V_ctl']}, V_repro {v['V_repro']}, V_neg {v['V_neg']}, V_screen {v['V_screen']}, V_conv {v['V_conv']}"
          f"{'; failed: ' + ', '.join(v['failed']) if v['failed'] else ''} -> **refinement verdict `{ext['verdict']}`**. The screening "
          "result stands on its own; only a converged refinement upgrades this candidate's single-tone numbers to 'refined'.",
          f"- V_screen, refinement base sweep vs the screening of {sel} (tolerances {sr['tolerances']}): "
          f"**{'REPRODUCED' if sr['reproduced'] else 'NOT REPRODUCED'}**"]
    for name, c in sr["per_placement"].items():
        L.append(f"  - {name}: first violation {c['first_violation_pin_dbm']} dBm ({c['identity']}) vs screening "
                 f"{c['screening_first_violation_pin_dbm']} dBm; max Q2 V_CE peak delta {c['max_vce_q2_peak_delta_v'] * 1e3:.2f} mV, "
                 f"max delivered-power delta {c['max_delivered_power_delta_db']:.3f} dB over {c['points_compared']} points: "
                 f"{'ok' if c['reproduced'] else 'FAIL'}")
    candsel = rec["candidates"].get(sel) if sel else None
    L += ["", "Half-step and double-window controls (each must reproduce the base estimator outcome, else the placement is unconverged):", "",
          "| cand | placement | base gain dB | stress-free dBm | first violation | P1dB (base) | half_step | double_window | converged |",
          "|---|---|---|---|---|---|---|---|---|"]
    for name, convs in ext["convergence"].items():
        s_, q = ext["placements"][name]["stress"], ext["placements"][name]["p1db"]
        L.append(f"| {sel} | {name} | {_f(ext['placements'][name]['baseline_gain_db'])} | {_f(s_['stress_free_pin_dbm'], '{:g}')} | "
                 f"{_f(s_['first_violation_pin_dbm'], '{:g}')} ({s_['limit_identity'] or 'none in sweep'}) | {_p1db_cell(q)} | "
                 + " | ".join(_conv_cell(cv) for cv in convs) + f" | {'yes' if all(cv['ok'] for cv in convs) else 'NO'} |")
    return L


def _ctl_line(kind: str, ev: dict) -> str:
    if ev["error_db"] is None:
        return f"- ngspice analytic cubic control, {kind}: FAIL ({ev['result']['status']})"
    return (f"- ngspice analytic cubic control, {kind}: {'PASS' if ev['pass'] else 'FAIL'} "
            f"(error {ev['error_db']:+.3f} dB, tol {ev['tol_db']}; gain error {ev['gain_error_db']:+.3f} dB, tol {ev['gain_tol_db']})")


def _conv_cell(c: dict) -> str:
    est = c["estimator"]
    d = est.get("delta_db")
    ds = "n/a" if d is None else f"{d:+.3f}"
    return f"{c['variant']} {'PASS' if c['ok'] else 'FAIL'} ({est['base_status']}->{est['other_status']}, {ds} dB)"


def _fv_cell(fv: dict | None) -> str | None:
    return f"{fv['pin_dbm']:g} dBm ({'; '.join(fv['violations'])})" if fv else None


def _two_tone_excluded(rec: dict) -> list[str]:
    """Every two-tone sweep point excluded from a fit, with the reason (from the extractor's own bookkeeping)."""
    out = []
    for cid, c in rec["candidates"].items():
        for n, t in c["two_tone"].items():
            for side, s in (t["iip3"].get("sidebands") or {}).items():
                for pin, why in (s.get("excluded_points") or {}).items():
                    out.append(f"  - {cid} {n} {side} sideband {pin} dBm: {why}")
    return out


def collect(args) -> int:
    hp, lp = H.load_plans()
    probs = H.plan_problems(hp, lp, H.DUT_PATH.read_text())
    if probs:
        print("\n".join(probs), file=sys.stderr)
        return 1
    dirty = dirty_code()
    if dirty and not args.dry_run and not args.allow_dirty:
        print("refusing to collect with uncommitted changes in sim/lna-headroom, sim/lna-linearity or the DUT:\n" + "\n".join(dirty), file=sys.stderr)
        return 1
    started = _dt.datetime.now(_dt.timezone.utc)
    work = Path(args.workdir or SCRATCH / f"klt-{started.strftime('%Y%m%d-%H%M%S')}").resolve()
    work.mkdir(parents=True, exist_ok=True)
    if H.plan_stage(hp) == 3:
        return collect_extension(hp, lp, work, args, started)
    reqs = write_requests(hp, lp, work, args.backend, args)
    if args.dry_run:
        print(f"--dry-run: {len(reqs)} requests written under {work}; nothing submitted")
        return 0
    pdk = klt_driver.find_pdk_or_exit(SIM_DIR, require_artifact=True)
    try:
        texts, reports = run_requests(reqs, work, args.backend, args)
    except CollectionError as exc:
        print(f"collect: {exc}\ncollect: NO record written, no local fallback. Requests/bodies kept under {work}", file=sys.stderr)
        return 1
    return finalize(hp, lp, work, reqs, texts, reports, pdk, started, args)


def collect_extension(hp, lp, work: Path, args, started) -> int:
    """Stage 3 (issue #394): collect the screening, apply the frozen selection rule to its
    numbers, then collect the refinement of the one candidate it names; one record."""
    screen = write_requests(hp, lp, work, args.backend, args, keys=H.screening_keys(hp))
    if args.dry_run:
        print(f"--dry-run: {len(screen)} screening requests written under {work}; the refinement requests "
              f"({', '.join(k for k in H.request_keys(hp) if k not in screen)}) are written after the screening names its candidate")
        return 0
    pdk = klt_driver.find_pdk_or_exit(SIM_DIR, require_artifact=True)
    try:
        texts, reports = run_requests(screen, work, args.backend, args)
        hist, hist_sw = load_baseline_historical(hp)
        res = H.analyze_screening(hp, lp, texts, hist, hist_sw, extended=True)
        if res["problems"]:
            for p in res["problems"][:40]:
                print("FAIL:", p, file=sys.stderr)
            print("collect: screening log integrity gate failed; NO record written", file=sys.stderr)
            return 1
        sel = H.select_refinement(hp, res["candidates"], res["ranking"], bool(
            res["ngspice_control"]["pass"] and res["baseline_reproduction"]["reproduced"] and res["negative_control"]["pass"]))
        if sel is None:
            print(f"collect: screening is invalid (outcome class {res['ranking']['outcome_class']}); no candidate is refined", flush=True)
            return finalize(hp, lp, work, screen, texts, reports, pdk, started, args)
        cid = sel[0]
        print(f"collect: screening outcome class {res['ranking']['outcome_class']}; the selection rule refines {cid}"
              f"{' (outside the gain gate)' if sel[1] else ''}", flush=True)
        keys = [k for k in H.request_keys(hp) if k not in screen]
        reqs = dict(screen, **write_requests(hp, lp, work, args.backend, args, keys=keys, selected=cid))
        t2, r2 = run_requests({k: reqs[k] for k in keys}, work, args.backend, args)
        texts.update(t2)
        reports.update(r2)
    except CollectionError as exc:
        print(f"collect: {exc}\ncollect: NO record written, no local fallback. Requests/bodies kept under {work}", file=sys.stderr)
        return 1
    return finalize(hp, lp, work, reqs, texts, reports, pdk, started, args)


def load_baseline_historical(hp: dict) -> tuple[dict, dict]:
    """The reference the frozen plan names: stage 1 and stage 3 reproduce an lna-linearity record,
    stage 2 the stage-1 headroom record. Read from the plan being replayed, never a constant."""
    if H.plan_stage(hp) == 2:
        return H.load_stage1_historical(hp)
    return H.load_historical(Path(hp["baseline_reproduction"]["record"]).name)


def finalize(hp, lp, work, reqs, texts, reports, pdk, started, args) -> int:
    stage = H.plan_stage(hp)
    refined = bool(H.refinement(hp))
    refs = SS.load_refs(hp) if refined else None
    hist, hist_sw = load_baseline_historical(hp)
    res = H.analyze(hp, lp, texts, hist, hist_sw, refs=refs)
    if res["problems"]:
        for p in res["problems"][:40]:
            print("FAIL:", p, file=sys.stderr)
        print("collect: log integrity gate failed; NO record written", file=sys.stderr)
        return 1
    git = git_provenance(REPO_ROOT)
    git["dirty"] = bool(dirty_code())
    rid = allocate_record_id(REPO_ROOT, RECORDS, git=git)
    ctl_ok = res["ngspice_control"]["pass"]
    repro_ok = res["baseline_reproduction"]["reproduced"]
    neg_ok = res["negative_control"]["pass"] if stage == 3 else True
    status = ("COLLECTED" if ctl_ok and repro_ok and neg_ok
              else "BASELINE_NOT_REPRODUCED" if not repro_ok else "NEGATIVE_CONTROL_FAILED" if not neg_ok else "CONTROLS_FAILED")
    requests = []
    for key in reqs:
        d = reports[key]
        env = d.get("environment") or {}
        # A reused report keeps the backend that actually ran it, which may not be this invocation's.
        backend = (env.get("backend") or {}).get("resolved") or args.backend
        requests.append({"key": key, "backend": backend, "status": d.get("status"), "engine": env.get("engine"),
                         "engine_version": env.get("engine_version"), "models_lib_sha256": env.get("models_lib_sha256"),
                         "netlist_sha256": env.get("netlist_sha256"), "remote": env.get("remote"),
                         "klt_version": (d.get("provenance") or {}).get("klt_version")})
    sweeps = res.pop("sweeps")
    plan_rel = H.PLAN_PATH.relative_to(REPO_ROOT).as_posix()
    rec = {"record_id": rid, "status": status, "stage": stage, "started_utc": started.isoformat(),
           "spec_rows_claimed_met": [],
           "plan": {"file": plan_rel, "sha256": sha256_file(H.PLAN_PATH),
                    "commit": git_out("log", "-1", "--format=%H", "--", plan_rel), "dirty": bool(dirty_code())},
           "plan_declaration": hp,
           "dut": {"file": H.DUT_PATH.relative_to(REPO_ROOT).as_posix(), "sha256": sha256_file(H.DUT_PATH)},
           "ngspice_control": res["ngspice_control"], "baseline_reproduction": res["baseline_reproduction"],
           "candidates": res["candidates"], "ranking": res["ranking"], "klt_requests": requests,
           "sweeps_file": f"{rid}-sweeps.json.gz",
           "environment": {"git": git, "klt_client": klt_driver.klt_client_version(args.klt_cmd),
                           "pdk_artifact_sha256": sha256_file(SIM_DIR / "pdk-artifact.json"),
                            "pdk": klt_driver.pdk_provenance(pdk, MODEL_FILES)}}
    if stage == 3:
        rec["negative_control"] = res["negative_control"]
        rec["refinement"] = res["refinement"]
    for d in (RECORDS, LOGS / rid, SNAPS / rid):
        d.mkdir(parents=True, exist_ok=True)
    published = H.roundtrip({k: v for k, v in rec.items() if k != "plan_declaration"})
    published["plan_declaration"] = hp
    (RECORDS / f"{rid}.json").write_text(json.dumps(published, indent=2) + "\n")
    with gzip.open(RECORDS / f"{rid}-sweeps.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(H.roundtrip(sweeps), fh)
    for key, text in texts.items():
        with gzip.open(LOGS / rid / f"{key}.log.gz", "wt", encoding="utf-8") as fh:
            fh.write(text)
    snap = SNAPS / rid
    (snap / "plan.json").write_bytes(H.PLAN_PATH.read_bytes())
    (snap / "lna_stage1.spice").write_bytes(H.DUT_PATH.read_bytes())
    (snap / H.linearity_snapshot_name(hp)).write_bytes((REPO_ROOT / hp["linearity_plan"]["file"]).read_bytes())
    if refs is not None:
        (snap / "sparam_fixture.spice").write_text(refs[0])
        (snap / "sparam_tb.json").write_text(json.dumps(refs[1], indent=2) + "\n")
    for key in reqs:
        for stem in ("body_{}.spice", "request_{}.json", "report_{}.json"):
            (snap / stem.format(key)).write_bytes((work / stem.format(key)).read_bytes())
    dut_text = H.DUT_PATH.read_text()
    for c in H.candidates(hp):
        (snap / f"variant_{c['id']}.spice").write_text(H.variant_text(dut_text, c, issue=H.deck_issue(hp)))
    md = {1: render_md, 2: render_md_v2, 3: render_md_v3}[stage]
    (RECORDS / f"{rid}.md").write_text(md(rid, status, json.loads((RECORDS / f"{rid}.json").read_text())))
    if stage == 3:
        sel = res["refinement"]["candidate"]
        print(f"record {rid}: {status}; outcome class {res['ranking']['outcome_class']}; refined {sel or 'none'} "
              f"({res['refinement']['verdict']}); shortlist {res['ranking']['shortlist']}")
    else:
        print(f"record {rid}: {status}; outcome class {res['ranking']['outcome_class']}; "
              f"{'ranked' if refined else 'shortlist'} {res['ranking']['ranked' if refined else 'shortlist']}")
    return 0


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------


def verify_record(rid: str) -> list[str]:
    """Re-derive one committed record from ITS frozen plan, DUT, references and logs (no live
    plan, no constant): every published block, the stored sweeps, and the regeneration of every
    frozen body and variant deck, including the stage-3 refinement decks of the candidate the
    re-derived selection names."""
    snap = SNAPS / rid
    hp = json.loads((snap / "plan.json").read_text())
    lpath = snap / H.linearity_snapshot_name(hp)
    if not lpath.is_file():
        return [f"frozen linearity plan {lpath.name} is missing from the snapshot"]
    lp = json.loads(lpath.read_text())
    if sha256_file(lpath) != hp["linearity_plan"]["sha256"]:
        return ["frozen linearity plan does not match the hash declared in the frozen plan"]
    rec = json.loads((RECORDS / f"{rid}.json").read_text())
    stage = H.plan_stage(hp)
    if rec.get("stage") != stage:
        return [f"record stage {rec.get('stage')!r} differs from its frozen plan's stage {stage}"]
    # A stage-3 record that refined nothing has screening evidence only. A record that wrongly
    # publishes no candidate fails below: the re-derived selection finds no refinement log.
    keys = H.record_keys(hp, (rec.get("refinement") or {}).get("candidate"))
    texts = {}
    for key in keys:
        with gzip.open(LOGS / rid / f"{key}.log.gz", "rt", encoding="utf-8") as fh:
            texts[key] = fh.read()
    refs = None
    if H.refinement(hp):
        refs = ((snap / "sparam_fixture.spice").read_text(), json.loads((snap / "sparam_tb.json").read_text()))
    hist, hist_sw = load_baseline_historical(hp)
    res = H.analyze(hp, lp, texts, hist, hist_sw, refs=refs)
    if res["problems"]:
        return res["problems"]
    sweeps = res.pop("sweeps")
    with gzip.open(RECORDS / rec["sweeps_file"], "rt", encoding="utf-8") as fh:
        stored = json.load(fh)
    out = []
    rt = lambda x: json.loads(json.dumps(H.roundtrip(x)))  # noqa: E731
    for k in ("ngspice_control", "baseline_reproduction", "candidates", "ranking") + (("negative_control", "refinement") if stage == 3 else ()):
        if rt(res[k]) != rec.get(k):
            out.append(f"{k} does not reproduce from the frozen logs")
    if rt(sweeps) != stored:
        out.append("stored sweeps do not reproduce from the frozen logs")
    if rec["plan_declaration"] != hp:
        out.append("record plan_declaration differs from the frozen plan")
    dut = (snap / "lna_stage1.spice").read_text()
    selected = res["refinement"]["candidate"] if stage == 3 else None
    for key in keys:
        body = H.body_for_key(hp, lp, key, dut, refs=refs, selected=selected)
        if (snap / f"body_{key}.spice").read_text() != body:
            out.append(f"frozen body_{key}.spice does not regenerate from the frozen plan and DUT")
    for c in H.candidates(hp):
        if (snap / f"variant_{c['id']}.spice").read_text() != H.variant_text(dut, c, issue=H.deck_issue(hp)):
            out.append(f"frozen variant_{c['id']}.spice does not regenerate")
    return out


def cmd_verify(args) -> int:
    ids = args.records or sorted(p.stem for p in RECORDS.glob("*.json") if not p.name.endswith("-sweeps.json"))
    bad = 0
    for rid in ids:
        probs = verify_record(rid)
        for p in probs:
            print(f"FAIL {rid}: {p}", file=sys.stderr)
        bad += bool(probs)
        if not probs:
            print(f"verify {rid}: ok")
    if not ids:
        print("verify: no records committed yet (collection pending)")
    return 1 if bad else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-plan").set_defaults(fn=cmd_check_plan)
    v = sub.add_parser("variants")
    v.add_argument("--check", action="store_true")
    v.set_defaults(fn=cmd_variants)
    for name, fn in (("build", cmd_build), ("collect", collect)):
        p = sub.add_parser(name)
        p.add_argument("--klt-cmd", default="klt")
        p.add_argument("--backend", default="batch")
        p.add_argument("--timeout-s", type=int, default=7200)
        p.add_argument("--no-stage-models", action="store_true")
        p.add_argument("--runner-version-check", default="", choices=("", "enforce", "warn"))
        p.add_argument("--workdir", default="")
        p.add_argument("--wait-for-capacity", type=int, default=600,
                       help="seconds each batch klt sim submit waits for fleet capacity with backoff instead of "
                            "failing with batch_no_capacity (host rule: 600)")
        p.add_argument("--max-in-flight", type=int, default=1,
                       help="submit the requests as one klt sim --batch-set with this many members in flight on the "
                            "fleet (1 submits them one at a time, as every record before plan version 3)")
        p.add_argument("--capacity-retries", type=int, default=3,
                       help="with --max-in-flight > 1, re-submit a member refused for fleet capacity this many more times")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--allow-dirty", action="store_true", help=argparse.SUPPRESS)
        p.set_defaults(fn=fn)
    vv = sub.add_parser("verify")
    vv.add_argument("records", nargs="*")
    vv.set_defaults(fn=cmd_verify)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (CollectionError, RecordExists) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
