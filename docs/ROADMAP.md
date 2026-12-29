# Roadmap

sg13g2-sat-rx is a satellite-band receive front end (SiGe HBT LNA + downconversion
mixer) on the IHP SG13G2 open PDK: the per-element receive chain for an
open-source satellite antenna array, built by AI agents to exercise the open
flow and [klayout-tools](https://github.com/2AMLogic/klayout-tools) end to end.
It is driving toward a block whose every
[target-spec](../spec/target-spec.md) row is backed by a recorded result and
whose machine-graded verdict reaches T1 (sim-validated) on the klayout-tools
design-evidence tiers (#4); the draft band is the Ka-band downlink,
17.7-21.2 GHz, not yet ratified (DR-0001).

Status as of 2026-12-21, `main` @ `71ecd8e`. This file orders the work; it is
not evidence. The verdict of record is
[`signoff/tier-report.json`](../signoff/tier-report.json), the spec is
`spec/target-spec.md` with its decision records, and results are the
append-only records under `sim/*/records/` and `layout/*/runs/`. The
label-generated queue view is [`WORK_PLAN.md`](../WORK_PLAN.md); merged work is
in [`WORK_LOG.md`](../WORK_LOG.md).

## Where it stands

**Stage: schematic feasibility and testbench methodology.** Nothing is laid out,
no spec row is claimed met, nothing has been taped out.

Machine-graded verdict ([`signoff/tier-report.json`](../signoff/tier-report.json),
klt 0.8.0, re-graded by `signoff.yml`): **tier none, T1 3/11 items met.**

| T1 item | Verdict | What backs it / what is missing |
|---|---|---|
| 1 Design sources | met | `design/lna_stage1.sch` + derived netlist, LNA first stage only; the mixer has no design source (`signoff/block-coverage.json`) |
| 2 Layout | unmet | `layout/lna_stage1` (#198) records why it does not claim: 1 of 18 stage elements is drawable at its designed value; DR-0011 now sizes the resistor and capacitor options, and the gate is the operator's choice among them |
| 3 DRC clean | unmet | as item 2; the probe cell and the #198 device-group GDS both run DRC clean but cite nothing |
| 4 LVS clean | unmet | the curated-deck route is declined by ruling; the PDK-runset route is `match` at klt 0.10.0 (#342) on the non-claiming `layout/lna_stage1` device-group stream (3 of 18 elements), so what is missing is the block layout |
| 5 Corner verification vs ratified spec | unmet | every row in `spec/row-coverage.json` is `placeholder_circuit`, `method_absent` or `no_bench` |
| 6 Monte Carlo evidence | unmet | method qualified (`sim/hbt-mismatch-pair`, `MC_METHOD_WORKS`); row 15 is the one statistical row (DR-0007, proposed) and has no mixer to sample |
| 7 Post-layout verification | unmet | needs items 2-4 |
| 8 Characterization report | unmet | needs item 5 |
| 9 Testbenches shipped | met | `signoff/inventories/item9.json` |
| 10 Repo hygiene | met | `signoff/inventories/item10.json` |
| 11 Power delivery (structural) | unmet | needs the layout; the #198 study's `vdd` rail is deliberately unloaded |

Spec ([`spec/target-spec.md`](../spec/target-spec.md)): eleven rows ratified as
targets by DR-0003 (2, 3, 4, 6-11, 17, 18); nine open (1, 5, 12-16, 19, 20).
Decision records 0001, 0004 and 0006-0010 are *proposed*; 0002 and 0005 are
*deferred*; 0011 (stage-1 passive realization) is *ratified* and selects
nothing.

Evidence on `main` (all append-only records under `sim/*/records/`):

- **LNA first stage** (`design/lna_stage1`, one cascode, ideal lossless
  matching). #79 changed the core (`ac`: 67 pH of emitter degeneration and a
  10 k bias feed with base-current compensation) after the input-match study
  found NF <= 2.5 dB with S11 <= -10 dB unreachable at 8 of 18 in-rail PVT
  points; the same bound screen now reads 0/18, worst bound 2.459 dB
  (`hbt_wcs`, 125 °C, 2.25 V), margin +0.041 dB — an ideal-element screen
  claiming no spec row
  (`sim/lna-core-variants/records/20261114-031930-fbdf13c.md`). The
  small-signal bench was re-run on that core
  (`sim/lna-sparam-nf/records/20261114-211735-8a92c6e.md`, #250) and its 29
  stored objects live-verified against the artifact store (#230). Linearity
  was re-run at the nominal corner only (#273,
  `sim/lna-linearity/records/20261116-020942-22340f5.md`: IIP3 -8.58 / -8.18 /
  -6.45 dBm low/mid/high against the -15 dBm target; P1dB still only
  bounded). A nine-point process/supply/temperature declaration and the
  per-point bench are committed (#399, `plan-v4`), and its campaign is
  collected at six of the nine points
  (`sim/lna-linearity/records/20261228-222759-365f6cc.md`, #410: nominal,
  `hbt_bcs`, `hbt_wcs`, -40 C, 125 C and 2.25 V). Converged IIP3 runs from
  -10.35 to -4.48 dBm, with one `unavailable` placement (-40 C, high); input
  P1dB is only bounded everywhere (lowest bound > -40 dBm at -40 C, 17.95
  and 19.45 GHz). Plan v4 declares nine of 27 combinations with ideal passives
  in the draft band. Six of seven in-rail points have records, with
  `wcs-hot-vdd-low` outstanding. The two 2.75 V excursions above the row-17
  rail limit (`vdd-high` and `bcs-cold-vdd-high`) also lack complete fleet
  results. All six measured points are in-rail. The match-tradeoff
  records and the stage-1/2 headroom records describe the pre-#79 core by
  recorded disposition (`design/lna_stage1.md`); headroom stage 3 (#394) is on
  the current core.
- **LNA headroom** (`sim/lna-headroom`): on the pre-#79 core, variant C08 bought
  +10 dB input-referred stress-free headroom for 4.4 dB gain and about 0.06 dB
  NF. Stage 3 (#394) repeats that on the current core and extends the table
  below `Rd` = 200 ohm: a lower `Rd` moves the stress boundary up to +14 dB
  further, but every such candidate costs more than the 6 dB gain gate, and no
  tested setting reaches its 1 dB compression inside the V_CE <= 1.4 V limit
  (at most 0.22 dB of compression at the stress boundary). Single-tone P1dB
  stays a one-sided bound, so row 8 is undetermined
  (`row8_lower_bound_pass_p1db_undetermined`).
- **Mixer**: placeholder circuit only. Topology study: all candidates
  `no acceptable drive in declared sweep`. NF method: `MODEL_ABSENT`
  (no intrinsic device noise in `.tran`). Pumped-admittance and
  conversion-matrix interface probes are method feasibility only.
- **Passives** (`sim/passive-p1`): analysis chain and synthetic controls pass.
  The recorded EM outcome is `CAPABILITY_UNAVAILABLE` because the runner
  lacked openEMS.
  `sim/lna-passive-study` (#340) sized four candidate resistor and capacitor
  sets from the PDK models and re-simulated each against a same-deck
  ideal-passive control, with ideal inductors and no spec-row claim; it is the
  evidence behind DR-0011.
- **Layout chain** (`layout/probe-readiness`, `layout/lna_stage1`): the probe
  re-ran at klt 0.8.0 (#246), 0.9.0 (#260) and 0.10.0 (#342, which moved
  `layout/toolchain.json` to `klayout-tools==0.10.0`; `signoff/` still grades
  at 0.8.0). The curated deck extracts no bipolar, so that route stays
  **declined by ruling** and closed. The PDK-runset route is measured to
  **`match`** on the `lna_stage1` device-group stream: all three device groups
  and all nine nets (`layout/lna_stage1/runs/klt-0.10.0/lvs-devices-runset.json`).
- **LNA stage-1 layout study** (`layout/lna_stage1`, #198): non-claiming. Of
  the stage's 18 elements only `Xqr` is drawable at its designed value: 8
  resistors and 4 capacitors have no PDK primitive selected in the schematic,
  and the 3 inductors have no PDK model. The two HBTs (`Xq1`, `Xq2`) are
  `Nx=8`, which needs the PDK's `npn13G2` PCell, uninstantiable in this
  environment (`missing_dependency: "cni"`); the study drew each as eight
  parallel `Nx=1` units, a different structure
  (`multiplicity_not_drawable_as_designed`); drawing the designed device is
  #341. The device-group GDS runs DRC and the ERC supply checks clean.

## Now

Every open issue carries `loom:blocked` as of 2026-12-21. The two priorities
below govern the LNA passives. The PCell work (#341) and the Auditor runtime
check (#38) have independent prerequisites listed under **Blocked and waiting**.

1. **Run the p1 EM campaign on Spot once the image is ready.** The operator
   selected a Spot repo-script job on 2026-12-06. On December 7,
   [#110](https://github.com/2AMLogic/sg13g2-sat-rx/issues/110) was parked on
   [2AMLogic/2am#8027](https://github.com/2AMLogic/2am/issues/8027#issuecomment-7482556078).
   Submit the campaign after the operator publishes the heavy AMI and records
   a passing cold openEMS bootstrap and cavity smoke test on that image.
   Commit the outputs, job envelope and spend. To complete #110, append the
   real-solve outcome, whatever its status, to `sim/passive-p1/records/` with
   its schema-2 frozen solver package. Independently reproduce the published
   metrics and comparison from that package. The earlier
   `CAPABILITY_UNAVAILABLE` record stays in place.
2. **Choose the stage-1 passive set** (operator call, see Open direction
   questions). [DR-0011](../spec/decision-records/0011-lna-stage1-passive-realization.md)
   is ratified but selects nothing; it prefers `rppd` for the bias ladder and
   `Rd`, `rsil` for `Rer` and `Re1`, `cmim` for `Cm`, the shunt and a two-plate
   `Cb2`, and leaves the input DC block open between a 2 pF on-chip capacitor
   with a re-match and an off-chip block.

## Next

- **Adopt the chosen passive set in `design/lna_stage1.sch` and
  re-characterize.** DR-0011 states that adopting a set replaces the generic
  devices, needs body connections for three-terminal parts, and that the
  changed schematic requires fresh characterization; rows 2-6 keep their
  `placeholder_circuit` disposition until then. Gated on Now 2.
- **Stage-1 layout with DRC, LVS and ERC supply evidence (T1 items 2, 3, 4,
  11).** The realizability study (#198) and the runset-engine `match` (#342)
  are the starting point. Gated on the adopted set; the inductors additionally
  wait on #110.
- **Post-layout re-simulation (T1 item 7)** and the **AREA / AREA-EFF rows
  (19, 20)** via `klt economy`. Unblocked by the layout.

## Later

- **Second LNA stage.** Row 2 assumes two stages. *First:* does the chosen
  first-stage core leave gain and power budget (rows 2, 18) for it?
- **Real matching passives and band ratification (row 1, DR-0001).** *First:*
  does the p1 inductor qualify in EM at the draft band (#110, DR-0005)?
- **A mixer design source.** *First:* which LO-drive path survives (DR-0008),
  given no candidate has an acceptable drive at the declared sizings?
- **Mixer noise figure (rows 10, 12).** *First:* can a conversion-matrix
  solver be built on the interfaces `sim/mixer-cm-interface-probe` found
  reachable, since ngspice has no pnoise and `.tran` carries no device noise?
- **Cascade rows 12 and 13.** *First:* the LNA-to-mixer interface convention
  (DR-0004).

## Blocked and waiting

| What | Waiting on |
|---|---|
| #110 p1 EM campaign | [2AMLogic/2am#8027](https://github.com/2AMLogic/2am/issues/8027) is open. Submit the Spot job after the operator publishes the heavy AMI and records a passing openEMS bootstrap and cavity smoke test on it. |
| Stage-1 layout — the T1 item 2/3/4/11 gate | the operator's choice among the DR-0011 candidate sets (sized in `layout/lna_stage1/passive_sizing.json`, compared in `sim/lna-passive-study`); the inductor half is deferred to #110 / DR-0005 |
| #341 draw `Xq1`/`Xq2` as the designed `npn13G2 Nx=8` | a PDK tree with a populated PCell shim on the workers (`klt pdk find` reporting `pcell_shim: present`); the issue names the upstream tracker. Independent of the passive choice, and non-claiming |
| DR-0001, 0004, 0006, 0007, 0008, 0009, 0010 | two-key ratification; no key has been turned on any of them |
| DR-0008 validation plan | separate authorization of simulation spend, which the record does not grant |
| #38 auditor Python runtime | the next Auditor run's fresh-session check, per the operator ruling of 2026-12-06 on the issue |
| #4 T1 tracker | nothing — resting on `loom:blocked` as a tracking artifact by operator triage of 2026-10-15; the body still quotes an older grade, and `signoff/tier-report.json` is the verdict |
| T1 item 4 (LVS clean) | The block layout. The device-group stream reached `match` under the PDK runset (#342). On this repo's pinned klt 0.10.0, the probe-cell run omitted `reference.deck` to pair the capacitor. Upstream closed [klayout-tools#8981](https://github.com/2AMLogic/klayout-tools/issues/8981) as completed on 2026-12-05. |

## Not planned

- The antenna elements, the array, the ADC and the beamformer (`CLAUDE.md`
  scope rule; DR-0002 is deferred on purpose).
- Relaxing a ratified row to make a result pass; a row changes only through a
  superseding decision record.

## Open direction questions

1. Which DR-0011 candidate set is adopted for the stage-1 layout, and in
   particular is the input DC block the 2 pF on-chip capacitor with a re-match
   (option b) or an off-chip block (option c)?
2. Should the resistor and capacitor set be adopted in the schematic and
   re-characterized now with ideal inductors, or should that wait for the
   p1 EM result (#110) so the stage is re-characterized once?
3. Is the DR-0008 validation plan authorized to spend simulation time, so the
   mixer LO-drive question can move while the LNA layout is gated?
4. Seven decision records (0001, 0004, 0006-0010) are proposed with no key
   turned. Which should be put to ratification first, and are 0009 and 0010
   (measurement conventions) meant to take the full two-key path?
5. `signoff/tier-report.json` still grades at klt 0.8.0 while
   `layout/toolchain.json` pins 0.10.0. Should the grader pin move now, or
   only when a layout item can first be claimed?
6. Row 8 (input P1dB) is undetermined after headroom stage 3 (#394,
   `design/lna_headroom_study.md`): the Q2 divider and `Rd` alone cannot make
   the 1 dB compression point stress-valid, because every tested setting hits
   the V_CE limit at 0.22 dB of compression or less. Should a different lever
   be studied under a new frozen plan, or does row 8 stay undetermined at this
   stage?
