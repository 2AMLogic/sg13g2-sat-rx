"""From raw ``klt sim`` logs to the published verdicts (issue #57).

Pure and deterministic: the same frozen logs and the same ``plan.json`` always
give the same result, which is what ``run.py verify`` re-checks for a committed
record. No simulator is needed here.
"""

from __future__ import annotations

import math
import re

import linearity as L

NOMINAL = "nominal"
POINT_KEYS = ("name", "process", "temperature_c", "vdd_v")
POINT_NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
PROCESS_CORNERS = ("hbt_typ", "hbt_bcs", "hbt_wcs")
CONTROL = "control"
KINDS = ("two", "one")
_round = L.roundtrip


def plan_points(plan: dict) -> list[dict]:
    """The declared PVT points. A plan without ``points`` (versions 1-3) has one: its nominal."""
    return plan["points"] if "points" in plan else [{"name": NOMINAL, **plan["nominal"]}]


def point_problems(plan: dict) -> list[str]:
    """Malformed or duplicate declared points (the ``check-plan`` gate for ``points``)."""
    if "points" not in plan and plan.get("plan_version", 1) in (1, 2, 3):
        return []
    pts = plan.get("points")
    if not (isinstance(pts, list) and pts):
        return ["points must be a non-empty list"]
    out: list[str] = []
    names: set[str] = set()
    corners: set[tuple] = set()
    for i, pt in enumerate(pts):
        where = f"points[{i}]"
        if not isinstance(pt, dict) or set(pt) != set(POINT_KEYS):
            out.append(f"{where}: must be an object with exactly the keys {', '.join(POINT_KEYS)}")
            continue
        name = pt["name"]
        if not (isinstance(name, str) and POINT_NAME_RE.fullmatch(name)):
            out.append(f"{where}: name {name!r} must be lower-case words joined by '-'")
            continue
        bad = []
        if pt["process"] not in PROCESS_CORNERS:
            bad.append(f"process {pt['process']!r} is not one of {', '.join(PROCESS_CORNERS)}")
        for key in ("temperature_c", "vdd_v"):
            v = pt[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                bad.append(f"{key} {v!r} is not a finite number")
            elif key == "vdd_v" and v <= 0:
                bad.append(f"vdd_v {v!r} is not positive")
        if name in names:
            bad.append(f"duplicate name {name!r}")
        names.add(name)
        if not bad:
            corner = (pt["process"], float(pt["temperature_c"]), float(pt["vdd_v"]))
            if corner in corners:
                bad.append(f"duplicate PVT point {corner}")
            corners.add(corner)
        out += [f"{where} ({name}): {b}" for b in bad]
    first = pts[0] if isinstance(pts[0], dict) else {}
    if first.get("name") != NOMINAL or any(first.get(k) != plan["nominal"][k] for k in POINT_KEYS[1:]):
        out.append("points[0] must be named 'nominal' and repeat the plan's nominal block")
    return out


def point_key(name: str, base: str) -> str:
    """Request key of one point. Nominal keys are the single-point keys, unchanged."""
    return base if name == NOMINAL else f"{name}.{base}"


def placement_keys(plan: dict) -> list[str]:
    return [f"{p['name']}_{k}" for p in plan["placements"] for k in KINDS]


def request_keys(plan: dict, omitted: dict | None = None) -> list[str]:
    """One klt request per (subject, kind): the analytic control (corner independent, once per
    campaign) and each placement at each declared point, two-tone and single-tone, every
    convergence variant inside the request. ``omitted`` points have no requests."""
    keys = [f"{CONTROL}_{k}" for k in KINDS]
    for pt in plan_points(plan):
        if pt["name"] not in (omitted or {}):
            keys += [point_key(pt["name"], b) for b in placement_keys(plan)]
    return keys


def point_of_key(plan: dict, key: str) -> dict:
    name = key.split(".", 1)[0] if "." in key else NOMINAL
    return next(p for p in plan_points(plan) if p["name"] == name)


def control_placement(plan: dict) -> dict:
    return next(p for p in plan["placements"] if p["name"] == plan["controls"]["placement"])


def split_key(key: str) -> tuple[str, str]:
    """(subject, kind) of a request key; the point prefix, if any, is dropped."""
    who, kind = key.split(".", 1)[-1].rsplit("_", 1)
    return who, kind


def runs_for_key(plan: dict, key: str) -> list[dict]:
    """The declared runs of one klt request (identical on generation and analysis)."""
    who, kind = split_key(key)
    if who == CONTROL:
        return L.sweep_runs(plan, control_placement(plan), kind, monitors=False, variants=("base",))
    for pl in plan["placements"]:
        if pl["name"] == who:
            return L.sweep_runs(plan, pl, kind, monitors=True)
    raise KeyError(key)


def summaries_for_key(plan: dict, key: str, text: str) -> tuple[list[dict], list[str]]:
    """Per-run summaries of one log and the problems found (corruption, never science)."""
    vals, done = L.parse_log(text)
    aborted = any(m in text for m in L.ABORT_MARKERS)
    problems = []
    if not done:
        problems.append(f"{key}: log has no LNLIN_DONE (deck did not finish)")
    out = []
    for run in runs_for_key(plan, key):
        s = L.run_summary(vals, run, log_has_abort=aborted)
        if s is None:
            problems.append(f"{key}: run {run['id']} ({run['kind']}, {run['pin_dbm']:g} dBm) is missing or non-finite")
        else:
            out.append(s)
    return out, problems


def first_limit_violation(plan: dict, rows: list[dict]) -> dict | None:
    return L.first_violation(rows, plan["extraction"]["operating_limits"])


def assess_target(kind: str, result: dict, target: float, conv_delta_db: float) -> dict:
    """Pass/fail against the UNCHANGED ratified target, with the demonstrated
    convergence spread as the uncertainty. Never relaxes the target."""
    if result["status"] == "ok":
        v = result["iip3_dbm"] if kind == "iip3" else result["p1db_in_dbm"]
        if v - conv_delta_db >= target:
            verdict = "meets"
        elif v + conv_delta_db < target:
            verdict = "fails"
        else:
            verdict = "marginal"
        return {"verdict": verdict, "value_dbm": v, "target_dbm": target, "margin_db": v - target,
                "uncertainty_db": conv_delta_db}
    if result["status"] == "bounded" and result.get("p1db_in_dbm_gt") is not None:
        b = result["p1db_in_dbm_gt"]
        return {"verdict": "meets" if b >= target else "not_determined", "lower_bound_dbm": b,
                "target_dbm": target, "uncertainty_db": conv_delta_db}
    return {"verdict": "not_determined", "target_dbm": target}


def analyze(plan: dict, texts: dict[str, str], omitted: dict[str, str] | None = None) -> dict:
    """Everything the record publishes, from the raw logs.

    ``placements`` / ``rows`` are the nominal point. A plan with ``points`` adds ``points``
    (every other declared point: its results, or the stated reason it has none) and ``worst``.
    """
    out = analyze_point(plan, texts)
    if "points" not in plan:
        return out
    omitted = omitted or {}
    declared = [p["name"] for p in plan_points(plan)]
    for name, reason in omitted.items():
        if name == NOMINAL or name not in declared:
            out["problems"].append(f"cannot omit point {name!r}: not a declared off-nominal point")
        elif not str(reason).strip():
            out["problems"].append(f"point {name}: omitted without a stated reason")
    if out["problems"]:
        return out
    points = {}
    for pt in plan_points(plan)[1:]:
        name = pt["name"]
        corner = {k: pt[k] for k in POINT_KEYS[1:]}
        if name in omitted:
            points[name] = {"corner": corner, "not_collected": omitted[name]}
            continue
        sub = {k: texts[k] for k in (f"{CONTROL}_{k}" for k in KINDS)}
        sub.update({b: texts[point_key(name, b)] for b in placement_keys(plan) if point_key(name, b) in texts})
        res = analyze_point(plan, sub)
        if res["problems"]:
            out["problems"] += [f"point {name}: {p}" for p in res["problems"]]
            continue
        points[name] = {"corner": corner, "placements": res["placements"], "rows": res["rows"]}
    if not out["problems"]:
        out["points"] = points
        out["worst"] = worst_summary(out["placements"], points)
    return out


def worst_summary(nominal: dict, points: dict) -> dict:
    """Worst declared point per quantity, over every point and placement. A value is compared
    only with values and a lower bound only with lower bounds; neither is turned into the other."""
    rank = {"fails": 0, "marginal": 1, "not_determined": 2, "meets": 3}
    every = {NOMINAL: {"placements": nominal}, **points}
    out = {}
    for kind, vkey in (("iip3", "iip3_dbm"), ("p1db", "p1db_in_dbm")):
        values, bounds, none, verdicts = [], [], [], []
        for name, pt in every.items():
            for pl, entry in (pt.get("placements") or {}).items():
                fin, res = entry["final"][kind], entry["results"][kind]
                at = {"point": name, "placement": pl}
                verdicts.append(fin["assessment"]["verdict"])
                if fin["status"] == "ok":
                    values.append(dict(at, value_dbm=res[vkey], verdict=fin["assessment"]["verdict"]))
                elif fin["status"] == "bounded":
                    bounds.append(dict(at, greater_than_dbm=res["p1db_in_dbm_gt"]))
                else:
                    none.append(dict(at, status=fin["status"]))
        out[kind] = {"lowest_value": min(values, key=lambda v: v["value_dbm"]) if values else None,
                     "lowest_bound": min(bounds, key=lambda v: v["greater_than_dbm"]) if bounds else None,
                     "n_values": len(values), "n_bounds": len(bounds), "without_number": none,
                     "worst_verdict": min(verdicts, key=lambda v: rank[v]),
                     "not_collected": sorted(n for n, p in points.items() if "not_collected" in p)}
    return out


def nominal_repeat(plan: dict, ref_id: str, ref_placements: dict, placements: dict) -> dict:
    """The repeated nominal point against an earlier record, at the plan's convergence tolerances."""
    out = {"record": ref_id, "placements": {}}
    for name, entry in placements.items():
        row = {}
        for kind, vkey, tol in (("iip3", "iip3_dbm", "iip3_tol_db"), ("p1db", "p1db_in_dbm", "p1db_tol_db")):
            old, new = ref_placements[name]["results"][kind], entry["results"][kind]
            olds, news = ref_placements[name]["final"][kind]["status"], entry["final"][kind]["status"]
            key = "p1db_in_dbm_gt" if news == "bounded" else vkey
            delta = new[key] - old[key] if olds == news and news in ("ok", "bounded") else None
            row[kind] = {"reference_status": olds, "status": news, "delta_db": delta,
                         "tol_db": plan["convergence"][tol],
                         "agrees": olds == news and (delta is None or abs(delta) <= plan["convergence"][tol])}
        out["placements"][name] = row
    out["agrees"] = all(r["agrees"] for p in out["placements"].values() for r in p.values())
    return out


def analyze_point(plan: dict, texts: dict[str, str]) -> dict:
    """One point's verdicts from its logs under the single-point keys."""
    problems: list[str] = []
    summ: dict[str, list[dict]] = {}
    for key in [f"{CONTROL}_{k}" for k in KINDS] + placement_keys(plan):
        if key not in texts:
            problems.append(f"{key}: no log")
            continue
        s, pr = summaries_for_key(plan, key, texts[key])
        summ[key] = s
        problems += pr
    out: dict = {"problems": problems}
    if problems:
        return out
    ex = plan["extraction"]
    lim = ex["operating_limits"]
    ctl = plan["controls"]
    # ---- ngspice analytic control (same generated block and extractor as the DUT)
    controls = {}
    for kind in KINDS:
        rows = L.points_from_summaries(summ[f"{CONTROL}_{kind}"], kind)
        ev = L.evaluate_control(plan, kind, rows, ctl["a1"], ctl["a3"])
        ev["rows"] = rows
        controls[kind] = ev
    out["ngspice_control"] = {"a1": ctl["a1"], "a3": ctl["a3"], "placement": ctl["placement"],
                               "pass": all(c["pass"] for c in controls.values()), "evaluations": controls}
    # ---- DUT
    placements = {}
    for pl in plan["placements"]:
        n = pl["name"]
        sweeps, results = {}, {}
        for v in L.VARIANTS:
            sweeps[v] = {}
            for kind in KINDS:
                sweeps[v][kind] = L.points_from_summaries([s for s in summ[f"{n}_{kind}"] if s["variant"] == v], kind)
            results[v] = {"iip3": L.fit_iip3(sweeps[v]["two"], ex["iip3"], lim),
                          "p1db": L.fit_p1db(sweeps[v]["one"], ex["p1db"], lim)}
        base = results["base"]
        conv = {"iip3": [], "p1db": []}
        for v in ("half_step", "double_window"):
            conv["iip3"].append(L.convergence_verdict(plan, "iip3", sweeps["base"]["two"], base["iip3"],
                                                      sweeps[v]["two"], results[v]["iip3"], v))
            conv["p1db"].append(L.convergence_verdict(plan, "p1db", sweeps["base"]["one"], base["p1db"],
                                                      sweeps[v]["one"], results[v]["p1db"], v))
        entry = {"placement": pl, "frequencies_hz": L.placement_freqs(pl), "results": results["base"],
                 "convergence": conv,
                 "unrestricted_reference": {
                     "label": "NOT A RESULT: fits that ignore the operating limits (points outside them included); "
                              "shown only to locate where the limit-free curve would cross",
                     "iip3": L.fit_iip3(sweeps["base"]["two"], ex["iip3"], lim, enforce_limits=False),
                     "p1db": L.fit_p1db(sweeps["base"]["one"], ex["p1db"], lim, enforce_limits=False)},
                 "first_limit_violation": {"two_tone": first_limit_violation(plan, sweeps["base"]["two"]),
                                           "single_tone": first_limit_violation(plan, sweeps["base"]["one"])},
                 "sweeps": sweeps}
        if L.current_cfg(lim):
            entry["current_validity"] = {"two_tone": L.current_validity(sweeps["base"]["two"], lim),
                                         "single_tone": L.current_validity(sweeps["base"]["one"], lim)}
        final = {}
        for kind, tkey in (("iip3", "iip3_dbm"), ("p1db", "p1db_dbm")):
            cv = conv[kind]
            converged = all(c["ok"] for c in cv)
            deltas = [abs(c["estimator"].get("delta_db") or 0.0) for c in cv]
            status = base[kind]["status"] if converged else "unconverged"
            final[kind] = {"status": status, "converged": converged,
                           "max_estimator_delta_db": max(deltas) if deltas else 0.0,
                           "assessment": assess_target(kind, base[kind], plan["targets"][tkey],
                                                       max(deltas) if deltas else 0.0)
                           if converged else {"verdict": "not_determined", "target_dbm": plan["targets"][tkey],
                                              "reason": "convergence checks failed"}}
        if L.current_cfg(lim):
            cv = entry["current_validity"]
            for kind, vk in (("iip3", "two_tone"), ("p1db", "single_tone")):
                final[kind]["current_validity"] = {"status": cv[vk]["status"], "complete_envelope": cv[vk]["complete_envelope"]}
        entry["final"] = final
        placements[n] = entry
    out["placements"] = placements
    out["rows"] = row_summary(plan, placements)
    return out


def row_summary(plan: dict, placements: dict) -> dict:
    """Row 7 (IIP3) and row 8 (P1dB): the worst placement decides; unavailable/unconverged stay explicit."""
    rank = {"fails": 0, "marginal": 1, "not_determined": 2, "meets": 3}
    rows = {}
    for row, kind in (("7", "iip3"), ("8", "p1db")):
        per = {n: p["final"][kind] for n, p in placements.items()}
        verdicts = {n: f["assessment"]["verdict"] for n, f in per.items()}
        worst = min(verdicts.values(), key=lambda v: rank[v])
        rows[row] = {"kind": kind, "target_dbm": plan["targets"]["iip3_dbm" if kind == "iip3" else "p1db_dbm"],
                     "per_placement": {n: {"status": f["status"], "verdict": verdicts[n]} for n, f in per.items()},
                     "worst_verdict": worst}
    return rows
