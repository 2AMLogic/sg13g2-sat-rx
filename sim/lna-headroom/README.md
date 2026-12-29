# lna-headroom (issues #123, #132, #394)

Bounded **headroom feasibility study** for the committed `design/lna_stage1` cascode: can the Q2 base
divider ratio and the collector damping resistor `Rd` alone buy output-swing headroom under the
**unchanged** ratified limits (row 17, V_CE <= 1.4 V) so that a *stress-valid* single-tone P1dB
(row 8, target >= -25 dBm) can be determined, and at what gain cost? Three frozen plan versions,
each replayed from its own snapshot:

* **Version 1** (stage 1, `records/20261011-053527-d60e79a`): the twelve-candidate screening table on
  the pre-#79 core.
* **Version 2** (stage 2, `records/20261031-222819-864b44f`): convergence controls, a two-tone IIP3
  check and the small-signal comparison for the stage-1 shortlist, same core.
* **Version 3** (stage 3, issue #394): the table extended below `Rd` = 200 ohm on the **current**
  (post-#79) core, with one candidate refined by a selection rule frozen before collection. This
  reverses the "no re-run for now" disposition of `design/lna_stage1.md` (#250): that disposition
  rested on the DC operating point being unchanged, but the RF stress boundary moved (the committed
  DUT's first single-tone violation moved from -36/-36/-34 to -34/-32/-30 dBm between the
  `lna-linearity` records).

**Study variants only.** The production schematic and netlist (`design/lna_stage1*`) are not
changed; adoption of any variant would be a later, reviewed change. DUT passives are IDEAL lossless
L/C, the band (row 1) is a draft, scope is nominal corner only (hbt_typ, 27 C, 2.5 V). Nothing here
relaxes a limit or target, and nothing is compliance. A no-feasible-candidate outcome is a valid result.

## Cold start

```bash
python3 -m pytest sim/lna-headroom/tests -q        # method qualification (all three stages), no simulator
python3 sim/lna-headroom/run.py check-plan         # plan coherence, band, DUT hash, baseline = committed DUT
python3 sim/lna-headroom/run.py variants --check   # frozen variant decks regenerate from DUT + plan
python3 sim/lna-headroom/run.py collect --dry-run  # write the klt bodies/requests only
python3 sim/lna-headroom/run.py collect            # submit to the Spot batch fleet, write ONE record
python3 sim/lna-headroom/run.py verify             # re-derive every verdict of every record from its frozen logs
```

`collect` needs the plan, bench and DUT committed (it refuses a dirty tree) and uses an explicit
`--backend batch` for every request; each batch submit waits for fleet capacity with
`--wait-for-capacity` (default 600 s) instead of failing on `batch_no_capacity`, and
`--max-in-flight N` (default 1) submits the requests as one `klt sim --batch-set` with N members in
flight. A failed submit stops the collection, writes nothing and does not fall back to a local run.
`verify` reads each record's OWN frozen plan, DUT, references and logs; nothing in a record depends
on the live plan. Caveat on the version-1 record: its requests all carry `runner_compatibility:
mismatch` (runner klt 0.5.0 vs client 0.7.0); see `design/lna_headroom_study.md`.

## Method

Everything about the measurement is the committed `sim/lna-linearity` method, reused unchanged and
pinned by hash (`testbench/plan.json` -> `linearity_plan`): per-tone available-power axis behind
50 ohm, three in-band placements, the single-tone sweep -56..-16 dBm (2 dB), the P1dB extractor,
the V_CE/V_BE operating limits, and the versioned collector-current diagnostics
(`plan-v2`: applicability **unresolved**, `complete_envelope: false`, missing or non-finite
diagnostics reject a point; no instantaneous current rating is invented). Points that break a limit
are classified and excluded, never fitted through; a sweep that is cut off before the crossing yields a
one-sided `bounded` result.

What version 1 added, all declared in its `testbench/plan.json` **before** collection:

* **Candidate table (12).** `R1b + R2b = 8.5 kohm` held, `R2b` in {7.0, 7.15, 7.3, 7.45} kohm (Q1/Q2
  DC split moves; beyond ~7.5 kohm Q1's DC V_CE alone exceeds 1.4 V) crossed with `Rd` in
  {465 (committed), 300, 200} ohm. C00 is the committed DUT. Q1, Q2, `Re1`, the input network, `Lfeed`,
  `Cm`, `Cb2` and the supply are fixed.
* **Baseline reproduction.** C00 must reproduce the historical stress cutoff (same limit identity, first
  violation within one 2 dB grid step, Q2 V_CE peak within 5 mV and delivered power within 0.05 dB at
  every swept power). If not, no candidate is ranked.
* **Gates** (a failing candidate stays visible, only excluded from ranking): DC V_CE of Q1/Q2 inside
  [0.4, 1.37] V; baseline gain at every placement within 6 dB of C00's (a heavily attenuated variant is not
  a receive-chain solution); a usable gain baseline.
* **Metrics and ranking.** Per placement: stress-free power (last point before the first violation),
  limit identity, gain drop there, P1dB number or bound, DC allocation. Ranked by worst-placement
  stress-free power, then minimum gain. *Net output headroom* subtracts the gain given away, so a
  candidate that merely attenuates scores <= 0.
* **Shortlist / outcome.** Top-2 ranked candidates with >= 4 dB input-referred headroom gain and positive
  net output headroom are shortlisted for refinement (timestep/window controls, two-tone IIP3, small-signal
  gain/NF/stability against C00); otherwise the screening outcome (`no_feasible_candidate` etc.) stands.

## Version 3: the table below Rd = 200 ohm on the current core (issue #394)

Declared in the live `testbench/plan.json` before collection:

* **Deck and references.** The DUT is the current `design/netlist/lna_stage1.spice` (pinned by sha256,
  `Le1` and `Rbr` included); the method is `lna-linearity` `plan-v3` (differs from `plan-v2` only in
  the DUT it pins); the small-signal fixture and manifest are the current `lna-sparam-nf` ones. The
  baseline reference is the post-#79 linearity record `20261116-020942-22340f5`: C00 must reproduce
  its first violation (-34 / -32 / -30 dBm, q2 V_CE peak) within one 2 dB step, Q2 V_CE peak within
  5 mV and delivered power within 0.05 dB at every swept power, else nothing is ranked or refined.
* **Candidate table (9).** C00 and C08 repeated on this core, then `Rd` = 150, 100 and 68 ohm at
  `R2b` = 7.3 kohm and `Rd` = 150 and 100 ohm at `R2b` = 7.15 and 7.0 kohm (`R1b + R2b` = 8.5 kohm
  held). Lower `Rd` leaves the DC operating point unchanged (the ideal `Lfeed` is a DC short), so the
  DC gate depends on `R2b` only.
* **Gain gate and shortlist rule for lower Rd: applied unchanged.** A candidate more than 6 dB below
  C00 at any placement fails `G_gain` and is excluded from ranking and shortlist. What the version
  fixes in advance is what the gate governs: ranking and shortlist admission, not the row-8
  statement. The outcome class, the "cost of reaching -25 dBm" statement and the refinement fallback
  read every candidate passing `G_dc` and `G_base`, gate-failing ones included, labelled "outside the
  gain gate". The shortlist rule (>= 4 dB input-referred headroom AND positive net output headroom)
  is not moved either: a pure `Rd` change is expected to pass the gates and miss the shortlist,
  because it gives back as gain what it gains in stress-free power.
* **Negative control.** Every sweep point outside the operating limits must be excluded by the P1dB
  fit with the extractor's own reason, and no fit bracket may contain one; the control is exercised on
  C00 by the baseline reproduction.
* **Refinement of ONE candidate, by a frozen selection rule.** After the screening: the first
  shortlisted candidate; if the shortlist is empty, the candidate with the highest worst-placement
  stress-free power among those passing `G_dc` and `G_base` (gain gate waived for this selection
  only, published as "refined outside the gain gate"). It gets the half-step / double-window
  single-tone controls at all three placements (`ref_one`) and the small-signal comparison against
  C00 (`sparam_ref`, `sparam_C00`); no two-tone in this version. Its base sweep must reproduce the
  screening (`V_screen`), and both refinements must reproduce the base (`V_conv`), for a `converged`
  verdict; the screening result stands on its own whatever the verdict.
* **Row-8 statement.** Exactly one of: the gain cost of reaching -25 dBm (a stress-valid P1dB >= -25
  dBm at all placements); no tested setting reaches -25 dBm within the voltage limits (with the best
  candidate's stress-free power, gain cost, gap to the target and the gap to bracketing the 1 dB
  crossing, located by a limit-free fit that is NOT a result); or still undetermined (the one-sided
  bound clears the target but no crossing is bracketed), with the remaining gap in dB.

## Files

| file | role |
|---|---|
| `testbench/plan.json` | the live declaration (version 3): candidate table, gates, their application to lower Rd, ranking, shortlist, selection rule, negative control, outcome classes, row-8 statement rule |
| `netlist-snapshots/<id>/plan.json` | the declaration each record was collected against (versions 1, 2 and 3), replayed by `verify` and by the evidence-format check |
| `variants/C*.spice` | frozen variant decks of the live plan (generated, checked by `variants --check` and the tests) |
| `headroom.py` | pure logic: variants, bodies, parsing, gates, ranking, baseline reproduction, negative control, selection, refinement verdicts |
| `run.py` | CLI: `check-plan`, `variants`, `build`, `collect`, `verify` |
| `tests/` | closed-form fake-log qualification of the three stages (no simulator) |
| `records/`, `corners/`, `netlist-snapshots/` | append-only evidence (adapter `lna-headroom` in `.github/scripts/evidence_checks/lna_headroom.py`) |

## Status

* **Stage 1** (`records/20261011-053527-d60e79a.md`, pre-#79 core): all 13 klt requests on the batch
  fleet, control passing, baseline C00 reproducing the historical cutoff exactly. Outcome class
  `headroom_improved_p1db_undetermined`: the best candidate (C08) moves the first Q2 V_CE violation
  up by 10 dB input-referred (5.6 dB net of 4.4 dB lost gain) but P1dB stays a one-sided bound 1-3 dB
  short of the unchanged -25 dBm target.
* **Stage 2** (`records/20261031-222819-864b44f.md`, pre-#79 core): C08, C05 and C00 refined;
  convergence controls pass everywhere, P1dB stays a one-sided bound (`refined_converged_p1db_still_bounded`),
  nominal IIP3 unchanged by bias/load within about 0.3 dB, NF +0.06 dB and no instability for C08.
* **Stage 3** (`records/20261229-085352-6534141.md`, issue #394, current core): C00 reproduces its reference, outcome
  class `row8_lower_bound_pass_p1db_undetermined`, C08 refined (`converged`). Lower `Rd` moves the
  stress boundary further but fails the 6 dB gain gate, and P1dB stays a one-sided bound everywhere.
  One of the 13 requests (`sparam_C00`, a single corner) ran locally; see
  `design/lna_headroom_study.md`.
