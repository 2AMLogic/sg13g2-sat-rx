# LNA stage 1 — cascode bias / collector-load headroom screening (issue #123)

Status: **stage 1 (single-tone screening) collected; refinement not done.** Evidence:
`sim/lna-headroom/records/20261011-053527-d60e79a.md`. The production schematic and netlist
(`design/lna_stage1*`) are **unchanged**; every variant below is a study deck under
`sim/lna-headroom/variants/`. DUT passives remain IDEAL lossless L/C, the band (row 1) is a draft,
scope is the nominal corner (hbt_typ, 27 C, 2.5 V). No ratified bound (rows 7/8/17, V_CE <= 1.4 V) was
touched and no row is claimed met.

## Question

`design/lna_stage1.md` records a deliberately chosen cascode. The nonlinear campaign
(`sim/lna-linearity/records/20261010-174208-0f67eaf`) could not determine input P1dB inside the device
limits: Q2 V_CE broke 1.4 V from -36 dBm (-34 dBm high placement), 11 dB below the -25 dBm row-8 target.
Do the Q2 divider ratio and the collector damping resistor alone give useful headroom?

## What was done

Twelve predeclared variants (R1b + R2b = 8.5 kohm held; R2b 7.0/7.15/7.3/7.45 kohm; Rd 465/300/200
ohm), with the candidate table, gates, ranking and shortlist rules frozen in
`sim/lna-headroom/testbench/plan.json` before collection. Each ran the baseline's single-tone sweep at the
three placements on the Spot batch fleet (13 klt requests incl. the analytic cubic control, all `pass`).
The committed DUT (C00) reproduced the historical stress cutoff exactly (0.00 mV, 0.000 dB deltas).
Caveat: every request ran with `runner_compatibility: mismatch` (fleet runner klt 0.5.0 vs client 0.7.0,
preserved in the record); the exact C00 reproduction and the passing cubic control show no visible effect,
but the skew is not eliminated (tracked upstream, klayout-tools#2948).

## Findings (screening, base timing only)

* **DC allocation.** Q1 + Q2 DC V_CE sum to ~2.4 V, so the divider only moves headroom between the two
  devices. Baseline: V_CE(Q2) = 1.253 V (0.147 V below the limit), V_CE(Q1) = 1.243 V. R2b = 7.3 kohm:
  1.165 / 1.330 V. R2b = 7.45 kohm puts Q1 at 1.374 V DC, which fails the DC-margin gate, and at
  that point the first violation moves to Q1 (V_CE peak), so the bias lever is exhausted at about
  R2b = 7.3 kohm. Bias alone (Rd = 465) buys +4 dB input-referred (C06) at no gain cost.
* **Load.** Lowering Rd trades gain for headroom nearly one-for-one in dB at the output
  (net output headroom ~0 for pure Rd changes at the committed bias), as expected.
* **Best combination.** C08 (R2b = 7.3 kohm, Rd = 200 ohm): the first limit violation moves from
  -36/-36/-34 dBm to -26/-26/-24 dBm (+10 dB input-referred) with 4.4 dB less gain (16.4-18.0 dB
  vs 20.2-22.3 dB); net stress-free OUTPUT power improves by 5.6 dB. C05 (R2b = 7.15, Rd = 200) is
  second (+8 dB, net +3.6 dB).
* **Row 8 is still not determined for any candidate.** The best stress-free power is -28/-28/-26 dBm,
  with only 0.11/0.15/0.06 dB of gain compression there. The 1 dB crossing is not bracketed by stress-valid
  points, so P1dB is a one-sided bound `> -28 dBm`, 1-3 dB short of even a lower-bound pass of
  the unchanged -25 dBm target. No threshold was relaxed.
* **Outcome class** (frozen rule): `headroom_improved_p1db_undetermined`. Shortlist: C08, C05.
* Collector-current diagnostics were recorded per plan v2 (applicability unresolved, envelope not claimed
  complete); no candidate point was admitted or rejected on a current bound.

## What this does and does not support

* Supports: bias and load changes alone give a measurable but limited headroom gain at the nominal corner;
  the mechanism is Q2's V_CE peak, with Q1's V_CE the next ceiling once Q2 is given more room.
* Does not support: any claim that rows 8 or 17 are met, that C08 is a better LNA (it loses 4.4 dB gain and
  its noise figure and stability were **not** evaluated), or anything about other corners, real
  passives or the second stage. These numbers are single-run, base-timing screening values: no timestep or
  window convergence check, no two-tone IIP3 and no NF/stability comparison has been done on the shortlist.
* Follow-up the evidence supports (not done here): (1) refine C08/C05 with the half-step/double-window
  controls and a nominal two-tone IIP3; (2) compare small-signal gain, NF and stability against C00 with
  the `sim/lna-sparam-nf` conventions; (3) only then, and in a new frozen plan version, extend the table
  (Rd below 200 ohm) if the remaining 1-3 dB gap is worth the further gain loss. Any schematic adoption
  is a subsequent reviewed change; #79's core/noise selection should treat this as an input, not a result.


## Stage 2: refinement of the shortlist (issue #132, record `20261031-222819-864b44f`)

Frozen plan version 2 (declared before collection); evidence in `sim/lna-headroom/records/20261031-222819-864b44f.md`. The stage-1 text above is unchanged.
Nominal corner only, ideal passives, draft band; no ratified limit or target relaxed; production schematic unchanged.

* **Reference reproduced.** C00 reproduces its stage-1 first-violation outcome at all three placements (-36/-36/-34 dBm, q2 V_CE peak, 0.00 mV and 0.000 dB delta) under the refined controls. Both analytic cubic controls (single-tone, two-tone) pass.
* **Convergence.** Half-step and double-window controls reproduce the base outcome for every candidate and placement. Single-tone P1dB is still a one-sided bound for every candidate (C08 `> -28/-28/-26 dBm`, C05 `> -30/-30/-28`, C00 `> -38/-38/-36`); the 1 dB crossing is not bracketed by stress-valid points, so row 8 (-25 dBm) is still undetermined. Outcome class `refined_converged_p1db_still_bounded`.
* **Two-tone IIP3 (nominal, lower sideband, three placements).** C08 -13.0/-13.6/-11.8 dBm, C05 -13.0/-13.6/-11.7 dBm, C00 -13.3/-13.9/-11.8 dBm, fitted over -56..-36 dBm per tone for C08/C05. C00 has stress-excluded points (q2 V_CE peak above 1.4 V from -43/-43/-40 dBm per tone), which were not fitted, so its fit is a shorter interval with a larger extrapolation. The bias/load change leaves IIP3 essentially unchanged (within about 0.3 dB). The row-7 target (-15 dBm) is not claimed: the estimator is an extrapolation of 22-31 dB and applicability is unresolved.
* **Small-signal (sim/lna-sparam-nf conventions, variant decks substituted in the hash-pinned fixture; `ac lin` for S/k/mu, `noise` for NF).** Against C00 at 19.45 GHz: C08 S21 -4.35 dB, NF +0.057 dB (3.575 vs 3.519 dB); C05 S21 -4.40 dB, NF +0.058 dB. NF stays 3.3-4.0 dB across 17.7-21.2 GHz for all three. No instability in either variant (k >= 13 over the 1-100 GHz sweep, mu > 1, no unstable point), better margin than C00 (k_min 5.75). S11/S22 match is not improved (C08 S22 -6.2 dB at the low band edge).
* **Reading.** C08 remains the best combination: +10 dB input-referred stress-free headroom for 4.4 dB gain and about 0.06 dB NF, with no stability or IIP3 penalty. It does not close the row-8 question, and nothing here is a compliance claim. Extending the table below Rd = 200 ohm was not declared in plan v2 and was not run; it would need its own frozen plan version.


## Stage 3: the table below Rd = 200 ohm on the current core (issue #394)

The stage-1 and stage-2 text above is unchanged. Stage 3 is a NEW frozen plan version
(`sim/lna-headroom/testbench/plan.json`, plan_version 3) on the **current** (post-#79) core
(`design/netlist/lna_stage1.spice` sha256 `7a74e7ae…ee37`, with `Le1` and `Rbr`), committed before any
collection. It reverses the "no re-run for now" disposition recorded for this bench in
`design/lna_stage1.md` (#250): that disposition rested on the DC operating point being unchanged by
#79, but the RF stress boundary moved — the committed DUT's first single-tone violation moved from
-36/-36/-34 dBm to -34/-32/-30 dBm between the `sim/lna-linearity` records — so the pre-#79 table no
longer describes the committed circuit. Nominal corner only, ideal passives, draft band; no ratified
limit or target is relaxed; the production schematic is unchanged.

* **References.** Method `sim/lna-linearity/testbench/plan-v3.json` (`f3e6cd61…7cea`, the same sweep,
  extractor and limits as version 2, pinning the post-#79 deck); baseline reference record
  `sim/lna-linearity/records/20261116-020942-22340f5` (C00 must reproduce -34/-32/-30 dBm, q2 V_CE
  peak, within one 2 dB step, 5 mV and 0.05 dB); small-signal fixture `b1fe66e4…5ccd` and manifest
  `8b6b7b88…cc42` of `sim/lna-sparam-nf`.
* **Candidates (9).** C00 and C08 repeated on this core; then Rd 150 / 100 / 68 ohm at R2b = 7.3 kohm
  and Rd 150 / 100 ohm at R2b = 7.15 and 7.0 kohm (C12-C18; R1b + R2b = 8.5 kohm held). Lower Rd
  leaves the DC operating point unchanged because the ideal `Lfeed` is a DC short.
* **Gain gate and shortlist rule for lower Rd, fixed before the data: applied unchanged** (6.0 dB gain
  loss against C00 at every placement; shortlist needs >= 4 dB input-referred headroom and positive net
  output headroom). A lower-Rd candidate that misses them is excluded from ranking and shortlist but
  NOT from the row-8 statement: the outcome class, the "cost of reaching -25 dBm" statement and the
  refinement fallback read every candidate passing G_dc and G_base, gate-failing ones included,
  labelled "outside the gain gate".
* **Negative control.** Every sweep point outside the operating limits must be excluded by the P1dB
  fit and stay out of every fit bracket.
* **Refinement of ONE candidate by a frozen selection rule:** the first shortlisted candidate, or, if
  the shortlist is empty, the candidate with the highest worst-placement stress-free power among those
  passing G_dc and G_base. It gets the half-step / double-window single-tone controls at all three
  placements and the small-signal gain / NF / stability comparison against C00. No two-tone in this
  version.
* **Row-8 statement, exactly one of:** the gain cost of reaching -25 dBm (a stress-valid P1dB >= -25
  dBm at all placements); no tested setting reaches -25 dBm within the voltage limits (with the best
  candidate's stress-free power, gain cost and the gap to bracketing the 1 dB crossing); or still
  undetermined (the one-sided bound clears the target, no crossing bracketed), with the remaining gap
  in dB.

**Status: collected** (record `sim/lna-headroom/records/20261229-085352-6534141.md`, `COLLECTED`; all 13 klt
requests including the analytic cubic control `pass`). Twelve ran on the Spot batch fleet on
2026-12-25 and 2026-12-26 (runner klt 0.10.0, `runner_compatibility: match`). The thirteenth,
`sparam_C00`, ran locally on 2026-12-29 (`backend local` in the record): a single small-signal corner,
which the fleet did not launch within a 50-minute capacity wait. As a check on mixing hosts, the C08
small-signal deck was also run locally and agrees with the fleet's `sparam_ref` on all 56 measured
values with zero difference (both ngspice 47; a scratch comparison, not part of the record).
Earlier submissions on 2026-12-24 and 2026-12-25 launched no instance.

**Runner defect fixed before the record was written.** The stage-3 runner built `sparam_C00` from the
selected candidate's deck instead of the baseline's, so the refinement would have compared C08 with
itself. No record was ever written with that deck. The frozen plan is unchanged and already names
`sparam_C00` as the C00 reference; a regression test now pins it.

`python3 sim/lna-headroom/run.py verify` re-derives the record from its frozen logs. Nominal corner
only, ideal passives, draft band. Results:

* **References and controls.** The analytic cubic control passes (P1dB error +0.002 dB against a
  0.1 dB tolerance; gain error -0.014 dB against 0.05 dB). C00 reproduces its reference first
  violation at all three placements (-34 / -32 / -30 dBm, q2 V_CE peak; max Q2 V_CE peak delta
  0.00 mV, max delivered-power delta 0.000 dB). The negative control passes and is exercised: 106
  sweep points lie outside the operating limits in the table, each excluded by the P1dB fit with the
  extractor's own reason and none inside a fit bracket; the broken points are contiguous from the
  first violation everywhere, and no simulation failed.
* **DC allocation** depends on `R2b` only, as declared (`Rd` is shunted by the ideal `Lfeed` at DC):
  V_CE(Q1) / V_CE(Q2) = 1.242 / 1.253 V at 7.0 kohm, 1.286 / 1.209 V at 7.15 kohm and
  1.330 / 1.165 V at 7.3 kohm. Every candidate passes `G_dc` and `G_base`.
* **Table** (stress-free input power at the low / mid / high placement, then the gain cost against
  C00 at the same placement). C00 -36 / -34 / -32 dBm, 0 dB. Rd = 200 ohm: C08 (7.3 kohm)
  -26 / -24 / -22, 4.3 / 4.3 / 3.8 dB. Rd = 150 ohm: C12 (7.3) -24 / -22 / -20, 6.2 / 6.1 / 5.5 dB;
  C15 (7.15) -26 / -24 / -22, 6.2 / 6.2 / 5.6 dB; C17 (7.0) -28 / -26 / -24, 6.2 / 6.2 / 5.6 dB.
  Rd = 100 ohm: C13 (7.3) -22 / -22 / -20, 9.0 / 8.9 / 8.2 dB; C16 (7.15) -22 / -20 / -18,
  9.0 / 8.9 / 8.2 dB; C18 (7.0) -24 / -22 / -20, 9.0 / 9.0 / 8.3 dB. Rd = 68 ohm: C14 (7.3)
  -22 / -22 / -20, 11.8 / 11.7 / 10.9 dB. C08 keeps its stage-1 headroom gain on this core (+10 dB
  input-referred) for 3.8 to 4.3 dB of gain (stage 1, pre-#79 core: 4.4 dB).
* **Lower `Rd` moves the ceiling to Q1 at the top of the divider range.** The first violation is
  q2 V_CE peak for every candidate at 7.0 and 7.15 kohm and for C08, but at 7.3 kohm it is q1 V_CE
  peak from Rd = 150 ohm at the mid and high placements (C12) and at all three from Rd = 100 ohm
  and below (C13, C14): Q1 sits at 1.330 V DC there, so once Q2 is given room Q1 is the next
  ceiling, as in stage 1.
* **Gain gate, applied unchanged.** C12-C18 all fail `G_gain` (worst-placement gain loss 6.15 to
  11.84 dB against C00, limit 6.0 dB), so none is ranked or shortlisted; C08 is the only shortlisted
  candidate (worst-placement headroom +10.0 dB, net output headroom +5.7 dB) and the frozen
  selection rule refines **C08**. Net output headroom of the lower-`Rd` candidates ranges from
  +0.3 dB (C14) to +5.8 dB (C12): none adds more than 0.2 dB over C08's +5.7 dB, and along the
  7.3 kohm row it falls as `Rd` falls further (C12 +5.8, C13 +3.1, C14 +0.3 dB).
* **Outcome class** (frozen rule): `row8_lower_bound_pass_p1db_undetermined`. No candidate has a
  bracketed P1dB; every one is a one-sided bound. The bound clears -25 dBm as a lower bound for
  C12, C13, C14, C16 and C18 (P1dB > -24 / -22 / -20, > -22 / -22 / -20, > -22 / -22 / -20,
  > -22 / -20 / -18 and > -24 / -22 / -20 dBm), all of them outside the gain gate. The candidates
  inside the gate stay short of it as bounds: C08 > -26 / -24 / -22 dBm (1 dB short at the worst
  placement), C00 > -36 / -34 / -32 dBm.
* **Row-8 statement (`undetermined_remaining_gap`):** row 8 is still undetermined. A one-sided P1dB
  bound clears the unchanged -25 dBm target as a lower bound, but no 1 dB crossing is bracketed by
  stress-valid points. Best candidate of the table by worst-placement stress-free power: C13
  (`R2b` 7.3 kohm, `Rd` 100 ohm; outside the gain gate): stress-free -22 / -22 / -20 dBm (worst
  -22 dBm, 3 dB above -25 dBm), gain cost 8.96 / 8.89 / 8.19 dB against C00, input-referred
  headroom gain +14.0 dB, net output headroom +3.1 dB. The gap to bracketing the 1 dB crossing
  cannot be located inside the swept range: for every candidate and placement the limit-free fit
  (operating limits not enforced; NOT a result) still returns > -16 dBm, i.e. the sweep never
  reaches 1 dB of gain drop even without the limits, and the gain drop at the stress-free point is
  at most 0.22 dB anywhere in the table. The voltage limit, not compression, ends every
  stress-valid sweep.
* **Refinement of C08** (the candidate the frozen rule names; half-step and double-window
  single-tone controls at all three placements, small-signal against C00; no two-tone in this
  version): verdict `converged`. The refinement's base sweep reproduces the C08
  screening (max Q2 V_CE peak and delivered-power delta 0.00 mV / 0.000 dB), and the half-step and
  double-window controls give the same bounded outcome at all three placements (+0.000 dB), so P1dB
  stays > -26 / -24 / -22 dBm. Small-signal against C00 (17.7 / 19.45 / 21.2 GHz): S21 13.86 / 14.05 /
  12.68 dB against 18.11 / 18.35 / 16.44 dB (-4.31 dB at the centre); NF 2.83 / 2.93 / 3.21 dB against
  2.65 / 2.76 / 3.02 dB (+0.17 to +0.19 dB; stage 2 on the pre-#79 core: +0.06 dB); S11 -6.6 / -8.7 /
  -5.7 dB against -6.7 / -9.0 / -5.6 dB; S22 -6.2 / -8.3 / -8.7 dB against -9.1 / -30.9 / -10.3 dB, so
  C08 loses the baseline's centre-frequency output match. No instability in the 1-100 GHz sweep
  (smallest k 21.9, smallest mu 1.000, no unstable points). This is a descriptive comparison and no row
  is assessed.
* **Reading.** Supports: on the current core, `R2b` and `Rd` alone move the first voltage-limit
  violation by up to 14 dB input-referred (C13, C14, C16) at a worst-placement gain cost of 9 dB or more, and C08
  remains the best combination inside the gain gate. Does not support: any claim that rows 8 or 17 are met, that
  a lower-`Rd` candidate is a better LNA (each costs more than the 6 dB the gate allows, and only
  C08 has its noise figure and stability compared against C00 in this version), or anything about
  other corners, real passives, two-tone behaviour or the second stage. Follow-up the evidence
  supports (not done here): extending this table further is not the open question for row 8. Every
  tested setting reaches the voltage limit at 0.22 dB of compression or less, far from the 1 dB
  the extractor needs, so a stress-valid P1dB needs a lever that moves compression relative to the
  V_CE peaks rather than more of the two levers studied here; that would be a new frozen plan and
  a decision to spend on it. Adoption of C08 or any other variant remains a later reviewed change.
