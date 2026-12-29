"""Method qualification of the stage-3 extension flow (issue #394); no simulator, PDK or network.

The closed-form fakes of test_headroom.py / test_refinement.py are pushed through the real stage-3
request keys, body generators, screening analysis, negative control, frozen selection rule,
convergence and screening-reproduction verdicts, small-signal comparison, outcome classes and the
row-8 statement, on the live plan (version 3) and the live DUT.
"""

from __future__ import annotations

import json

import pytest

import headroom as H
import linearity as L
import small_signal as SS
from test_headroom import DUT, HP_FULL, LP, fake_log
from test_refinement import fake_sparam_log, fake_sweep_log

HP = HP_FULL
REF = H.refinement(HP)
CIDS = [c["id"] for c in H.candidates(HP)]
BID = HP["candidates"]["baseline_id"]
A1, A3 = LP["controls"]["a1"], LP["controls"]["a3"]
_MEASURE_NAMES = SS.measure_names(SS.load_refs(HP)[1])


def hist_from(text):
    """A stand-in lna-linearity 'reference record' built from the same fake (known-answer reproduction)."""
    hp1 = {k: v for k, v in HP.items() if k != "refinement"}
    summ, _, _ = H.summaries(hp1, LP, "C00", text)
    pl_res, sweeps = {}, {}
    for pl in LP["placements"]:
        ss = [s for s in summ if s["placement"] == pl["name"]]
        rows = L.points_from_summaries(ss, "one")
        pl_res[pl["name"]] = {"first_limit_violation": {"single_tone": _fv(rows)}}
        sweeps[pl["name"]] = {"base": {"one": rows}}
    return {"placements": pl_res}, sweeps


def _fv(rows):
    for r in sorted(rows, key=lambda x: x["pin_dbm"]):
        v = L.limit_violations(r["excursion_v"], LP["extraction"]["operating_limits"], r.get("current_a"))
        if v:
            return {"pin_dbm": r["pin_dbm"], "violations": v}


def screen_texts(**per):
    """Screening logs only: the control and every candidate of the live table."""
    out = {H.CONTROL: fake_log(H.CONTROL, a1=A1, a3=A3)}
    for c in H.candidates(HP):
        out[c["id"]] = fake_log(c["id"], **per.get(c["id"], {}))
    return out


def stage3_texts(per=None, *, ref_kw=None, sparam=None, control_kw=None):
    """A full fake stage-3 log set. ``ref_kw`` goes to the refinement request of the SELECTED
    candidate (its base is that candidate's screening fake unless overridden there)."""
    per = dict(per or {})
    texts = screen_texts(**per)
    if control_kw:
        ckw = dict(a1=A1, a3=A3)
        ckw.update(control_kw)
        texts[H.CONTROL] = fake_log(H.CONTROL, **ckw)
    hist = hist_from(texts["C00"])
    res = H.analyze_screening(HP, LP, texts, hist[0], hist[1], extended=True)
    sel = H.select_refinement(HP, res["candidates"], res["ranking"], True)
    if sel is None:  # an invalid screening (e.g. a failing control) refines nothing
        return texts, hist
    cid = sel[0]
    kw = dict(per.get(cid, {}))
    kw.update(ref_kw or {})
    texts[H.REF_ONE] = fake_sweep_log(H.REF_ONE, hp=HP, lp=LP, **kw)
    texts[H.SPARAM_REF] = fake_sparam_log(cid, overrides=(sparam or {}).get("ref"), drop=(sparam or {}).get("drop_ref", ()))
    texts[H.SPARAM + BID] = fake_sparam_log(BID)
    return texts, hist


def analyze(texts, hist):
    return H.analyze(HP, LP, texts, hist[0], hist[1], refs=SS.load_refs(HP))


# ---------------------------------------------------------------------------
# plan, keys, decks
# ---------------------------------------------------------------------------


def test_live_plan_is_stage3_and_declares_the_extension():
    assert H.plan_stage(HP) == 3 and HP["plan_version"] == 3 and H.deck_issue(HP) == "394"
    assert H.plan_problems(HP, LP, DUT) == []
    assert H.linearity_snapshot_name(HP) == "linearity-plan-v3.json"
    low = [c for c in H.candidates(HP) if c["rd_ohm"] < 200]
    assert len({c["r2b_ohm"] for c in low}) >= 2 and all(c["rd_ohm"] < 200 for c in low)
    assert {c["id"]: (c["r1b_ohm"], c["r2b_ohm"], c["rd_ohm"]) for c in H.candidates(HP)}["C08"] == (1200, 7300, 200)
    assert HP["dut"]["sha256"] == LP["dut"]["sha256"]  # the headroom DUT is the linearity plan's pinned deck
    assert HP["baseline_reproduction"]["record"].endswith("20261116-020942-22340f5")


def _bad(mutate):
    hp = json.loads(json.dumps(HP))
    mutate(hp)
    return H.plan_problems(hp, LP, DUT)


def test_extension_plan_problems():
    assert any("Rd < 200 ohm at two or more" in p for p in _bad(lambda h: h["candidates"]["table"].__setitem__(slice(2, None), [c for c in h["candidates"]["table"][2:] if c["r2b_ohm"] == 7300])))
    assert any("names no candidates" in p for p in _bad(lambda h: h["refinement"].__setitem__("candidates", ["C08"])))
    assert any("selection block must declare rule" in p for p in _bad(lambda h: h["refinement"]["selection"].pop("rule")))
    assert any("gain gate applies to lower Rd" in p for p in _bad(lambda h: h["gates"].pop("gain_rule_lower_rd")))
    assert any("shortlist rule applies to lower Rd" in p for p in _bad(lambda h: h["shortlist"].pop("application_to_lower_rd")))
    assert any("negative control" in p for p in _bad(lambda h: h["screening"].pop("negative_control")))
    assert any("must declare V_screen" in p for p in _bad(lambda h: h["refinement"]["validity"].pop("V_screen")))
    assert any("base, half_step and double_window" in p for p in _bad(lambda h: h["refinement"]["single_tone"].__setitem__("variants", ["base"])))


def test_stage3_request_keys_are_fixed_and_runs_are_declared():
    assert H.request_keys(HP) == [H.CONTROL] + CIDS + [H.REF_ONE, H.SPARAM_REF, "sparam_" + BID]
    assert H.screening_keys(HP) == [H.CONTROL] + CIDS
    one = H.runs_for_key(HP, LP, H.REF_ONE)
    assert len(one) == 3 * len(L.sweep_pins(LP, "one")) * 3 == 189
    assert {r["variant"] for r in one} == set(L.VARIANTS) and all(r["monitors"] for r in one)
    assert len(H.runs_for_key(HP, LP, "C12")) == 3 * len(L.sweep_pins(LP, "one"))
    with pytest.raises(KeyError):
        H.runs_for_key(HP, LP, "sparam_ref")


def test_stage3_bodies_carry_the_selected_candidate():
    body = H.body_for_key(HP, LP, H.REF_ONE, DUT, selected="C12")
    assert "Rd vdd oc 150 m=1" in body and "R2b b2 gnd 7300 m=1" in body and "  op\n" in body and "m_dc_idd" in body
    assert L.options_line(LP, "one") in body and body.count("Le1 e1 e1d 67p m=1") == 1
    assert "issue #394" in body and "issue #123" not in body
    other = H.body_for_key(HP, LP, "C12", DUT)
    assert "Rd vdd oc 150 m=1" in other and other != body
    fixture_text, tb = SS.load_refs(HP)
    sp = SS.body_text(tb, H.sparam_deck(HP, fixture_text, DUT, "C13"), "C13", 2.5)
    assert "Rd vdd oc 100 m=1" in sp and "issue #394" in sp
    assert H.sparam_deck(HP, fixture_text, DUT, BID) is fixture_text
    assert "m_dc_" not in H.body_for_key(HP, LP, H.CONTROL, DUT)


# ---------------------------------------------------------------------------
# analysis
# ---------------------------------------------------------------------------


def test_stage3_default_fakes_rank_fallback_and_negative_control():
    texts, hist = stage3_texts()
    res = analyze(texts, hist)
    assert res["problems"] == []
    assert res["ngspice_control"]["pass"] and res["baseline_reproduction"]["reproduced"]
    neg = res["negative_control"]
    assert neg["pass"] and neg["exercised"]
    for cid in CIDS:
        for name, c in neg["per_placement"][cid].items():
            assert c["points_outside_limits_dbm"] and c["contiguous_from_first_violation"] and c["bracket_inside_limits"]
            assert set(c["points_outside_limits_dbm"]) <= set(c["excluded_by_fit_dbm"])
    rk = res["ranking"]
    assert rk["shortlist"] == [] and rk["outcome_class"] == "no_feasible_candidate"
    assert rk["admitted"] == rk["order_all"]  # identical fakes: everything passes the gates, id tiebreak
    ext = res["refinement"]
    assert ext["candidate"] == "C00" and ext["selection"] == "fallback_order_all" and ext["outside_gain_gate"] is False
    assert ext["verdict"] == "converged" and ext["validity"]["failed"] == []
    assert ext["screen_reproduction"]["reproduced"]
    assert ext["small_signal"]["vs_baseline"] is None  # the fallback named the baseline itself
    assert rk["row8_statement"]["kind"] == "no_tested_setting_reaches_row8"
    assert set(res["sweeps"]) == set(CIDS) | {H.REF_ONE}
    assert set(res["sweeps"][H.REF_ONE]["mid"]) == set(L.VARIANTS)


def test_negative_control_fails_when_a_broken_point_is_not_excluded():
    texts, hist = stage3_texts()
    per, rows = {}, {}
    for c in H.candidates(HP):
        summ, _, _ = H.summaries(HP, LP, c["id"], texts[c["id"]])
        per[c["id"]] = {pl["name"]: H.placement_result_v3(HP, LP, [x for x in summ if x["placement"] == pl["name"]]) for pl in LP["placements"]}
        rows[c["id"]] = {pl["name"]: L.points_from_summaries([x for x in summ if x["placement"] == pl["name"]], "one") for pl in LP["placements"]}
    assert H.negative_control(LP, per, rows)["pass"]
    first = next(k for k, v in per["C12"]["mid"]["p1db"]["excluded_points"].items() if v.startswith("outside"))
    per["C12"]["mid"]["p1db"]["excluded_points"].pop(first)
    nc = H.negative_control(LP, per, rows)
    assert not nc["pass"] and nc["exercised"] and not nc["per_placement"]["C12"]["mid"]["rejected"]


def _control_inputs():
    texts, _ = stage3_texts()
    per, rows = {}, {}
    for c in H.candidates(HP):
        summ, _, _ = H.summaries(HP, LP, c["id"], texts[c["id"]])
        per[c["id"]] = {pl["name"]: H.placement_result_v3(HP, LP, [x for x in summ if x["placement"] == pl["name"]]) for pl in LP["placements"]}
        rows[c["id"]] = {pl["name"]: L.points_from_summaries([x for x in summ if x["placement"] == pl["name"]], "one") for pl in LP["placements"]}
    return per, rows


def test_negative_control_requires_the_limit_rejection_reason():
    per, rows = _control_inputs()
    excluded = per["C12"]["mid"]["p1db"]["excluded_points"]
    first = next(k for k, v in excluded.items() if v.startswith("outside"))
    excluded[first] = "fundamental below numerical floor + margin"
    nc = H.negative_control(LP, per, rows)
    assert not nc["pass"] and not nc["per_placement"]["C12"]["mid"]["rejected"]


def test_negative_control_is_not_exercised_by_failed_simulations():
    per, rows = _control_inputs()
    lim = LP["extraction"]["operating_limits"]
    for cid in rows:
        for name in rows[cid]:
            for r in rows[cid][name]:
                if L.limit_violations(r.get("excursion_v"), lim, r.get("current_a")):
                    r["sim_failed"] = "crashed"
    nc = H.negative_control(LP, per, rows)
    assert not nc["exercised"] and not nc["pass"]
    c = nc["per_placement"]["C12"]["mid"]
    assert c["sim_failed_dbm"] and not c["points_outside_limits_dbm"]


def test_negative_control_failure_blocks_ranking_and_refinement(monkeypatch):
    texts, hist = stage3_texts()
    real = H.negative_control
    monkeypatch.setattr(H, "negative_control", lambda lp, per_c, rows_c: dict(real(lp, per_c, rows_c), **{"pass": False}))
    res = analyze(texts, hist)
    rk = res["ranking"]
    assert rk["outcome_class"] == "NEGATIVE_CONTROL_FAILED" and rk["admitted"] == [] and rk["order_all"] == []
    assert res["refinement"]["candidate"] is None and res["refinement"]["verdict"] == "invalid"
    assert res["refinement"]["selection"] == "none"


def test_failing_control_blocks_ranking_and_refinement():
    texts, hist = stage3_texts(control_kw=dict(a1=A1 * 1.5))
    res = analyze(texts, hist)
    assert not res["ngspice_control"]["pass"]
    assert res["ranking"]["outcome_class"] == "CONTROLS_FAILED" and res["refinement"]["candidate"] is None


def test_baseline_not_reproduced_blocks_ranking_and_refinement():
    texts, hist = stage3_texts()
    for n in hist[0]["placements"]:
        hist[0]["placements"][n]["first_limit_violation"]["single_tone"]["pin_dbm"] -= 10
    res = analyze(texts, hist)
    assert not res["baseline_reproduction"]["reproduced"]
    assert res["ranking"]["outcome_class"] == "BASELINE_NOT_REPRODUCED" and res["refinement"]["candidate"] is None


def test_shortlist_nonempty_refines_its_first_candidate():
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)})  # +8 dB bias headroom at no gain cost
    res = analyze(texts, hist)
    rk, ext = res["ranking"], res["refinement"]
    c = res["candidates"]["C08"]
    assert c["metrics"]["headroom_gain_db"] == 8.0 and c["metrics"]["net_output_headroom_db"] == 8.0
    assert rk["shortlist"] == ["C08"] and ext["candidate"] == "C08" and ext["selection"] == "shortlist"
    assert ext["outside_gain_gate"] is False and ext["verdict"] == "converged"
    assert rk["outcome_class"] == "stress_valid_p1db_meets_row8"  # the fake crossing sits inside the limits
    st = rk["row8_statement"]
    assert st["kind"] == "gain_cost_of_reaching_row8" and st["candidate"] == "C08" and st["max_gain_loss_db"] == 0.0
    assert all(q["status"] == "ok" and q["p1db_in_dbm"] >= -25.0 for q in st["limit_free_p1db"].values())
    assert ext["small_signal"]["vs_baseline"]["s21_db"]["s21_db_mid"] == pytest.approx(0.0)


def test_empty_shortlist_falls_back_to_the_furthest_candidate_even_outside_the_gain_gate():
    # C14: 6.5 dB gain loss (fails G_gain) but the highest stress-free power -> not ranked, not
    # shortlisted, still the candidate the frozen fallback refines.
    texts, hist = stage3_texts({"C14": dict(a1=10 * 10 ** (-6.5 / 20), a3=-2000 * 10 ** (-6.5 / 20 * 3))})
    res = analyze(texts, hist)
    c, rk, ext = res["candidates"]["C14"], res["ranking"], res["refinement"]
    assert "G_gain" in c["gates"]["failed"] and c["metrics"]["headroom_gain_db"] == 8.0
    assert c["metrics"]["net_output_headroom_db"] == pytest.approx(1.5, abs=0.01)
    assert "C14" not in rk["admitted"] and "C14" not in rk["shortlist"] and rk["order_all"][0] == "C14"
    assert ext["candidate"] == "C14" and ext["selection"] == "fallback_order_all" and ext["outside_gain_gate"] is True
    assert rk["outcome_class"] == "row8_lower_bound_pass_p1db_undetermined"
    st = rk["row8_statement"]
    assert st["kind"] == "undetermined_remaining_gap" and st["candidate"] == "C14" and st["outside_gain_gate"] is True
    assert st["worst_stress_free_pin_dbm"] == -20.0 and st["gap_to_target_db"] == pytest.approx(-5.0)
    assert st["gap_to_bracket_db"]["mid"] is None  # the fake's limit-free crossing lies above the sweep top
    assert all(q["status"] == "bounded" for q in (p["p1db"] for p in c["placements"].values()))


def test_lower_rd_headroom_without_net_output_gain_is_ranked_but_not_shortlisted():
    # pure load change: +4 dB stress-free for 4 dB of gain -> net output headroom 0 -> not shortlisted
    texts, hist = stage3_texts({"C12": dict(a1=10 * 10 ** (-4.3 / 20), a3=-2000 * 10 ** (-4.3 / 20 * 3))})
    res = analyze(texts, hist)
    c, rk = res["candidates"]["C12"], res["ranking"]
    assert c["gates"]["failed"] == [] and c["metrics"]["headroom_gain_db"] == 4.0
    assert c["metrics"]["net_output_headroom_db"] == pytest.approx(-0.3, abs=0.01)
    assert "C12" in rk["admitted"] and rk["shortlist"] == [] and rk["order_all"][0] == "C12"
    assert res["refinement"]["candidate"] == "C12" and res["refinement"]["selection"] == "fallback_order_all"


def test_headroom_improved_but_undetermined_when_nothing_clears_the_target():
    # every candidate (C00 included, so the reference moves with it) swings twice as far
    per = {c["id"]: dict(swing_per_v=4.0, vce2_dc=1.253 - (0.12 if c["id"] == "C08" else 0.0)) for c in H.candidates(HP)}
    texts, hist = stage3_texts(per)
    res = analyze(texts, hist)
    c, rk = res["candidates"]["C08"], res["ranking"]
    assert c["metrics"]["worst_stress_free_pin_dbm"] < -25.0 and c["metrics"]["headroom_gain_db"] >= 4.0
    assert rk["shortlist"] == ["C08"] and rk["outcome_class"] == "headroom_improved_p1db_undetermined"
    assert rk["row8_statement"]["kind"] == "no_tested_setting_reaches_row8"


def test_bracketed_crossing_below_the_target_is_no_setting_reaches():
    texts, hist = stage3_texts({"C13": dict(a3=-2000 * 7.3, swing_per_v=3.0)})  # cubic crossing -30 dBm, boundary -28 dBm
    res = analyze(texts, hist)
    c = res["candidates"]["C13"]
    assert all(p["p1db"]["status"] == "ok" and p["p1db"]["p1db_in_dbm"] < -25.0 for p in c["placements"].values())
    assert res["ranking"]["outcome_class"] == "stress_valid_p1db_below_row8"
    assert res["ranking"]["row8_statement"]["kind"] == "no_tested_setting_reaches_row8"


def test_unconverged_refinement_is_published_and_the_screening_stands():
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)}, ref_kw=dict(refine_scale=1.02))
    res = analyze(texts, hist)
    ext = res["refinement"]
    assert ext["candidate"] == "C08" and ext["verdict"] == "unconverged" and ext["validity"]["failed"] == ["V_conv"]
    assert ext["validity"]["V_screen"] and res["ranking"]["outcome_class"] == "stress_valid_p1db_meets_row8"
    assert any(not cv["ok"] for convs in ext["convergence"].values() for cv in convs)


def test_refinement_base_not_reproducing_the_screening_is_unconverged():
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)}, ref_kw=dict(vce2_dc=1.203))
    res = analyze(texts, hist)
    ext = res["refinement"]
    assert ext["verdict"] == "unconverged" and ext["validity"]["failed"] == ["V_screen"]
    assert not ext["screen_reproduction"]["reproduced"] and ext["validity"]["V_conv"]


def test_no_violation_in_both_sweeps_reproduces():
    texts, hist = stage3_texts({"C13": dict(swing_per_v=0.0)})  # nothing breaks a limit anywhere in the sweep
    res = analyze(texts, hist)
    ext = res["refinement"]
    assert ext["candidate"] == "C13" and ext["screen_reproduction"]["reproduced"]
    for c in ext["screen_reproduction"]["per_placement"].values():
        assert c["first_violation_pin_dbm"] is None and c["screening_first_violation_pin_dbm"] is None


def test_missing_refinement_log_is_a_log_problem():
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)})
    texts.pop(H.REF_ONE)
    res = analyze(texts, hist)
    assert any(H.REF_ONE in p and "no log" in p for p in res["problems"])
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)}, sparam=dict(drop_ref=("s21_db_mid",)))
    res = analyze(texts, hist)
    assert any("s21_db_mid" in p for p in res["problems"])


def test_stage3_analysis_is_deterministic_and_roundtrips():
    texts, hist = stage3_texts({"C08": dict(vce2_dc=1.103)})
    refs = SS.load_refs(HP)
    a = H.analyze(HP, LP, texts, hist[0], hist[1], refs=refs)
    b = H.analyze(HP, LP, texts, hist[0], hist[1], refs=refs)
    assert json.dumps(H.roundtrip(a), sort_keys=True) == json.dumps(H.roundtrip(b), sort_keys=True)


def test_small_signal_requests_carry_their_own_candidate_deck():
    """``sparam_<C00>`` is the baseline reference, never the selected candidate's deck."""
    refs = SS.load_refs(HP)
    body = lambda key: H.body_for_key(HP, LP, key, DUT, refs=refs, selected="C13")  # noqa: E731
    assert H.candidate_of_key(HP, H.SPARAM + BID, "C13") == BID
    assert H.candidate_of_key(HP, H.SPARAM_REF, "C13") == "C13"
    assert body(H.SPARAM + BID) == SS.body_text(refs[1], refs[0], BID, float(LP["nominal"]["vdd_v"]))
    assert body(H.SPARAM + BID) != body(H.SPARAM_REF)
