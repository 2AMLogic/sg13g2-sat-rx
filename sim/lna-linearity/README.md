# lna-linearity (issue #57)

Nonlinear characterization of `design/lna_stage1`: **two-tone IIP3** (spec
row 7, ratified target >= -15 dBm) and **single-tone input P1dB** (spec row 8,
ratified target >= -25 dBm). It is kept apart from `sim/lna-sparam-nf`, which
measures small-signal S parameters and noise.

**PLACEHOLDER CIRCUIT, TWO OF NINE DECLARED POINTS MEASURED.** The DUT has
IDEAL lossless L/C matching (no PDK inductor model exists). The plan-v4 campaign
(issue #399, `records/20261226-192410-d551ab4.md`) collected the nominal point
(`hbt_typ`, 27 C, 2.5 V) and `bcs` (`hbt_bcs`, 27 C, 2.5 V); the other seven
declared points are recorded as not collected because the batch fleet did not
admit their launches. Linearity's dependence on process is therefore measured
at one process corner pair only, and its dependence on temperature and supply
is still not established. Results are placeholder-circuit evidence. They are not
compliance for rows 7 or 8, the band (row 1) is still a draft, and nothing here
relaxes a ratified target: a failing, bounded, unavailable or unconverged
outcome is published as it is.

**DUT PIN FROM plan_version 3** (updated 2026-11-16, issue #273). `testbench/plan-v3.json`
declares `dut.sha256`, and `run.py` resolves the deck through
`harness.frozen_dut.resolve`: `collect` refuses — naming the declared path and both hashes —
when the deck at the declared path does not carry the declared hash, before anything is
submitted or written. A plan with no pin keeps the old behavior: `plan.json` (v1) and
`plan-v2.json` stay frozen and unpinned, and `run.py verify` still reproduces the records
taken under them. The pre-#79 record (`20261010-174208-0f67eaf`) froze the old deck
(`ad4fe1be…`) as its DUT identity and stays valid as evidence for that circuit; since #79
changed the core (`7a74e7ae…`) it is no longer reproducible from the live tree. The re-run on
the new core is delivered: `records/20261116-020942-22340f5.md` (plan-v3, post-#79 deck,
supersedes the pre-#79 record as a new core revision — the circuit changed, not the method).

## Cold start

```bash
python3 -m pytest sim/lna-linearity/tests -q              # method qualification, no simulator
python3 sim/lna-linearity/run.py check-plan               # band + coherence of every declared placement/variant
python3 sim/lna-linearity/run.py controls                 # closed-form positive and negative controls
python3 sim/lna-linearity/ci_assert.py                    # reduced cubic deck on the pinned ngspice (records nothing)
python3 sim/lna-linearity/run.py collect --dry-run        # write the klt bodies/requests only
python3 sim/lna-linearity/run.py collect \
    --runner-version-check warn --no-stage-models         # submit to the Spot batch fleet, write ONE record
python3 sim/lna-linearity/run.py verify                   # re-derive every committed verdict from the frozen logs
```

The nine-point declaration (issue #399) is selected with `--plan`; the default
stays the frozen `plan.json`:

```bash
python3 sim/lna-linearity/run.py check-plan --plan sim/lna-linearity/testbench/plan-v4.json
python3 sim/lna-linearity/run.py collect --plan sim/lna-linearity/testbench/plan-v4.json \
    --max-in-flight 4 --wait-for-capacity 600 --workdir sim/lna-linearity/_build/campaign
```

`--max-in-flight N` above 1 submits pending requests as one `klt sim --batch-set`.
Start a new campaign in a fresh workdir, including when migrating from a
workdir with reports that predate campaign IDs. To resume, keep the same
workdir and its `campaign.json`. It identifies the plan and request options and gives
every deck in that campaign a common ID in a SPICE comment. After an interrupted
set, the collector reuses passing members. Each set attempt keeps incomplete
KLT output in `set-report.stdout`. A retry uses the member manifest when the
summary is truncated. A complete summary retains its member rejections.
On a serial interruption the collector
revalidates a pending result before promoting it. Both retry modes check
submission receipts, all previous set manifests, saved reports and per-request
stderr logs for job IDs. Keep the workdir intact when omitting a point for
one retry. A serial `stderr_<key>.log` may be the only record of a job staged
before a capacity refusal. If KLT only announced an ID before an upload
failed, the collector checks for absence in the same fleet context before
submitting again. A capacity refusal or an exhausted set (`not_launched`)
can leave a staged job with no worker. The collector checks each recorded
job ID, including earlier capacity attempts. For a single outstanding
queued job it uses the KLT client's Python batch API
(tested at `b7b6c5dbee44`) to check the job status and live fleet inventory
before launching that same ID. A booting or running instance gets an attach.
An unreadable inventory stops the retry. Keep the launch marker if the
client loses the launch acknowledgement. Jobs that failed, timed out or returned rejected
results can be resubmitted. Attaching requires the request and deck digests
recorded in `submitted-inputs.json` at launch. Identical inputs are reused
in place. Missing submitted files are restored atomically after matching
their saved digests. The workdir allows one
collector or build at a time, through record publication.

Plan v4 requires a matching fleet runner and the staged model files pinned in
`sim/pdk-artifact.json`, including the HBT dependencies. Use the staging
defaults in the nine-point command above. The collector
checks the resulting deck hash and the requested corner, and requires the
report and its corner to pass. A batch member must also pass with exit code zero. Passing
siblings stay cached when a member fails, so a retry submits only the pending
requests. If the report copy itself is damaged, move it aside and retry.
The collector checks the original member against its manifest, envelope,
inputs and log. A missing or incomplete local log triggers retrieval from
the original job. The recovered log must contain the completion marker and
pass the same per-run measurement checks before the report is cached.
Plan v4 requires KLT client 0.10.2 or later to establish which execution
returned each log. Both the active client and each report's client version
are checked. A capable client can retrieve an older cached result by its
original job ID. If KLT reports `engine_log_not_retained`, the collector
rejects that execution even when an earlier job left a complete log at the
reported path. A retry replaces the finished job and reuses its passing
siblings. Frozen evidence must pass the same report checks.
The nominal repeat and its controls require executions distinct from the
reference record.
Collection requires the model pin to match the committed file at HEAD.
Verification checks the frozen copy (`netlist-snapshots/<id>/pdk-artifact.json`)
against the record's Git commit. Keep that commit available locally when
verifying older campaigns after a pin update.
`--omit-point NAME=REASON` records a declared off-nominal point as not
collected, with the reason; the nominal point cannot be omitted.

`collect` needs the plan, code and DUT committed (it refuses a dirty tree) and
uses an explicit `--backend batch` for every request, including the
single-unit ones, so the sweeps run on the fleet and never as a local loop. A
failed submit stops the collection, writes nothing and does not fall back to
a local run. The two flags in the single-point example address the version skew between
this host's `klt` client and the fleet runner (see `../mixer-topology-feasibility/README.md`).

## Method (declared in `testbench/plan.json` before any collection)

* **Ports.** Ideal Thevenin source behind 50 ohm (per-tone available power
  `Vs^2/(8*Z0)`), 50 ohm load. A component of peak `V` across the load delivers
  `V^2/(2*Z0)`. The swept axis is *available* source power, so the reported
  IIP3/P1dB are referred to the source, not to the (imperfectly matched) input
  port's absorbed power.
* **Placements.** Three in-band tone pairs, 100 MHz apart, with both tones and
  both IM3 products (2f1-f2, 2f2-f1) inside 17.7-21.2 GHz: 17.9/18.0,
  19.4/19.5 and 20.9/21.0 GHz. The single tone sits at each pair's midpoint.
* **Coherent bins.** The retained window is 20 ns (two periods of the
  spacing); every analysed frequency (tones, IM3 products, floor probes 50 MHz
  off the products) is a multiple of 1/window = 50 MHz, so the rectangular
  window is exactly coherent and no window correction exists or is applied.
  The deck computes `2*mean(x*cos)` and `2*mean(x*sin)` on a uniform
  `linearize` grid and `linearity.py` takes the magnitude. `check-plan` and the
  negative controls reject non-coherent placement.
* **Floor.** Per run, the larger of the delivered powers at two coherent bins
  that carry no product. The integrator's truncation error also makes spurious
  products *at* the IM3 bins that those probes do not see (method-development
  observation: IM3 at -50 dBm moved by ~0.3 dB between `reltol` 1e-6 and
  1e-7/`trtol`=1), so IM3 uses the tight solver setting and the
  timestep-halving check, not the floor probes alone, is the qualification.
* **IIP3.** Only from a contiguous run of at least 4 sweep points in which the
  fundamental slope is 1+/-0.1 and the IM3 slope 3+/-0.3, residuals <= 0.5 dB,
  both fundamental and IM3 >= 20 dB above the floor, gain within 0.25 dB of the
  small-signal baseline, and the device inside its operating limits. The value
  is the intercept at the ideal 1 and 3 slopes, cross-checked against the
  free-slope intersection; the lower of the two IM3 sidebands is reported and
  the extrapolation distance above the highest fitted power is recorded.
  Otherwise `unavailable` with a reason.
* **P1dB.** Gain = delivered / available power. A baseline needs 3 consecutive
  usable points flat within 0.15 dB. The crossing needs two consecutive usable
  points straddling a 1 dB drop; the value interpolates the amplitude
  compression `1-10^(-drop/20)` against linear power (exact for a cubic). A
  sweep that never crosses, or whose next step is rejected, is `bounded`
  (a one-sided bound, never a number); with no baseline it is `unavailable`.
* **Operating limits.** Spec row 17 (V_CE <= 1.4 V, V_CE within the card's
  0.4-2.0 V window) and the card V_BE box 0.65-0.96 V, applied to the
  instantaneous extremes of Q1 and Q2 over the retained window. A point that
  breaks one is classified and excluded, never fitted through; an "unrestricted
  reference" fit is also shown, labelled NOT A RESULT. Under `plan.json`
  (plan_version 1, frozen) the card Ic box is not monitored (collector current
  is not saved); that record keeps its voltage-only semantics unedited.
* **Collector-current diagnostics (plan_version 2, `testbench/plan-v2.json`,
  issue #121).** Per device (Q1, Q2) the signed maximum and minimum of the
  simulator's own collector terminal current `@q.xdut.<inst>.qnpn13g2[ic]`
  (positive = into the collector; amperes), no element added to the circuit,
  published with the fraction `I_C / (3 mA x Nx)` (Nx = 8, checked against the
  netlist). *Applicability is unresolved*: the model-card line
  `ic: <(0.003*Nx) A` belongs to the valid range of a DC-measured VBIC
  extraction, and nothing says it bounds the instantaneous terminal current
  (conduction plus displacement) of an 18-21 GHz transient. So the bound is not
  promoted to an instantaneous rating: the extrema and an `unresolved`
  current-validity flag (`complete_envelope: false`) are published and a
  voltage-eligible fit is not claimed to cover the whole card box. Missing,
  incomplete or non-finite current diagnostics always reject a point. Setting
  `enforce: true` in a later plan version (with a decision record establishing
  applicability) sends over-box points through the same rejection as the
  voltage limits, out of baselines and both estimators. Qualification
  (`tests/test_current_instrumentation.py`): a known-answer fixture checks sign
  and scale against collector-resistor currents (agree to < 2 %), a with/without
  comparison on the DUT checks that gain and voltage extraction are unchanged,
  and current-only violation and missing/non-finite controls are exercised.
  Select the plan with `run.py <cmd> --plan testbench/plan-v2.json`; no v2
  campaign has been collected, and collection stays on the Spot fleet.
* **PVT points (plan_version 4, `testbench/plan-v4.json`, issue #399).** The
  version-3 method, unchanged, declared at nine points: nominal (`hbt_typ`,
  27 C, 2.5 V), the six one-axis moves the spec's corner definitions use
  (`hbt_bcs`, `hbt_wcs`, -40 C, 125 C, 2.25 V, 2.75 V) and two paired
  extremes (`hbt_wcs`, 125 C, 2.25 V; `hbt_bcs`, -40 C, 2.75 V). The other 18
  of the 27 process x temperature x supply combinations are not covered, nor
  are resistor/capacitor corners (every passive is ideal), mismatch or any
  passive/EM axis. One klt request per placement, tone kind and point (54)
  plus the two analytic controls (56): the point's process and temperature go
  into the request's `corners` and its supply into the body's `vdd_val`.
  `check-plan` rejects a malformed or duplicate point; the record reports IIP3
  and P1dB per point with convergence status, the worst collected point per
  quantity, and the repeated nominal point against the record the plan names
  (`nominal_repeat_of`) at the convergence tolerances.
* **Aborted transients.** A transient that the simulator aborts (solver
  timestep too small at high drive) is a published `sim_failed` sweep point,
  excluded from every fit; it is not a corrupt log.
* **Convergence.** Each sweep is repeated with the solver/DFT step halved and
  with the retained window doubled. A refinement must reproduce the baseline
  estimator outcome (IIP3 within 0.25 dB, P1dB within 0.1 dB, same status) and
  the points the estimator used (fundamentals within 0.05 dB, IM3 within
  0.5 dB). Otherwise the result is `unconverged` and no verdict is drawn.
* **Target assessment.** `meets` only if value minus the *measured*
  convergence spread is still >= the unchanged target; `fails` if value plus
  the spread is below it; `marginal` otherwise; `not_determined` when there is
  no number. A lower bound on P1dB at or above the target is `meets`.

## Controls

A memoryless cubic `y = a1 x + a3 x^3` (a1 = 10, a3 = -2000) between the same
50 ohm terminations has closed-form IIP3, P1dB and small-signal gain
(`linearity.cubic_expectations`; the 9/4, 3/4 coefficients are verified against
a brute-force transform in the tests). It runs through the **identical
generated deck and extractor** as the DUT (as `control_two` / `control_one`
klt requests) and must recover IIP3 within 0.15 dB, P1dB within 0.1 dB and the
gain within 0.05 dB. Common output scaling is invisible to IIP3 and P1dB (only
differences enter), so the gain check is what catches a wrong amplitude
normalization; the swept-power axis catches the available-power convention
(rms/peak, `Vs^2/(2 Z0)`). Negative controls (all must be rejected): wrong
amplitude normalization, wrong power axis, non-coherent placement, non-integer
window, IM3 below the floor, missing 1:3 region, unbracketed P1dB, missing
baseline, out-of-limit points.

### CI control (`ci_assert.py`, issue #122)

The eight fleet collection requests are the only place the real ngspice
controls ran; `ci_assert.py` closes that gap between campaigns. It generates
ONE reduced cubic-only deck through the bench's own generator (the analytic
control circuit on a declared sweep subset: two-tone -50..-36 dBm at 1 dB,
single-tone -48..-16 dBm at 2 dB -- same step and time grid as the plan, so
coherence is inherited; the subset keeps a flat baseline, a 1:3 region far
above the measured floor and a bracketed 1 dB crossing), runs it in ONE
pinned ngspice process (deck-wide the plan's TIGHT two-tone numerics: the
looser single-tone setting guards against DUT high-drive aborts, a stress the
memoryless cubic does not have), and evaluates the measured log with the
bench's own extractor. It asserts the pinned executable identity, completion
(`LNLIN_DONE`) and finite marks, that the measured log recovers all three
known-answer quantities, and that the two extraction-side sabotages (every
measured bin amplitude scaled; the swept power axis shifted) each fail their
intended measured check (the gain; the input-referred dB answers). Green
means the method still works on the pinned simulator -- nothing else: no
record is written (temp dir only), no spec row is claimed, and the DUT
collection stays on the fleet. It runs in the sim-smoke CI job.

## Files

| file | role |
|---|---|
| `testbench/plan.json` | the frozen version-1 declaration: ports, placements, sweeps, time grid, solver options, tolerances, limits, controls, ratified targets |
| `testbench/plan-v4.json` | version 4: the same method with the nine declared PVT points (issue #399); versions 2 and 3 stay frozen for their records |
| `linearity.py` | pure logic: power conventions, coherence, deck text, log parsing, the IIP3 and P1dB estimators, convergence verdicts, analytic controls |
| `analysis.py` | frozen logs to published verdicts (deterministic, simulator-free): per point, the worst point per quantity, the nominal repeat |
| `run.py` | CLI: `check-plan`, `controls`, `build`, `collect`, `verify` |
| `ci_assert.py` | reduced cubic-only CI control on the pinned ngspice (one process, records nothing; sim-smoke job) |
| `tests/` | method qualification (`test_linearity.py`), CI-control assertions (`test_ci_assert.py`), record round trip (`test_records.py`), declared points (`test_points.py`), current diagnostics (`test_current_instrumentation.py`), closed-form fake logs (`fakes.py`) |
| `records/`, `corners/`, `netlist-snapshots/` | append-only evidence; the checker is the `lna-linearity` adapter in `.github/scripts/check_evidence_formats.py` |

## Status: nominal and `bcs` points measured on the current core; seven declared points not collected

Current-core records: `records/20261226-192410-d551ab4.md` (plan-v4, issue #399:
the nominal point repeated and `hbt_bcs` collected, seven points not collected)
and `records/20261116-020942-22340f5.md` (plan-v3, committed
at `c2be908` before the collection; all eight klt requests on the batch fleet,
both analytic ngspice controls and all 17 negative controls passing, every
convergence check passing). The nominal point of the plan-v4 record repeats
20261116 exactly (see below), so the nominal figures below are those of both
records. 20261116 supersedes `records/20261010-174208-0f67eaf.md`
(pre-#79 core) as a new core revision: the circuit changed, not the method, and
that record stays valid for its circuit.

| placement | IIP3 (two-tone, row 7, target >= -15 dBm) | input P1dB (row 8, target >= -25 dBm) |
|---|---|---|
| 17.9/18.0 GHz | -8.58 dBm, `ok`, converged, fitted -53..-41 dBm per tone | `bounded` > -36 dBm within limits; limit-ignoring reference `bounded` > -16 dBm (NOT A RESULT) |
| 19.4/19.5 GHz | -8.18 dBm, `ok`, converged, fitted -53..-40 dBm per tone | `bounded` > -34 dBm; reference `bounded` > -16 dBm |
| 20.9/21.0 GHz | -6.45 dBm, `ok`, converged, fitted -51..-38 dBm per tone | `bounded` > -32 dBm; reference `bounded` > -16 dBm |

* Each IIP3 figure is the minimum of the two IM3-sideband estimates at that
  placement, and the fit range shown is that sideband's: 18.1 GHz (upper) at
  low, 19.3 and 20.8 GHz (lower) at mid and high.
* IIP3 meets the unchanged target at this corner on this placeholder, with a
  32 dB extrapolation above the highest fitted power, which the record reports
  per sideband. It is not recorded as measured compliance.
* **P1dB is not determined.** Q2's instantaneous V_CE exceeds the 1.4 V row-17
  limit from -34 / -32 / -30 dBm single tone (low / mid / high; -40 / -39 /
  -37 dBm per tone for two tones), below the -25 dBm target level, so no 1 dB
  crossing lies inside the operating limits. The DUT therefore cannot be shown
  to meet row 8 without also breaking row 17 at that input level; that is a
  design finding for the first-stage biasing and output network (see
  `sim/lna-headroom`), not something the bench may relax.
* Rows 7 and 8 in `spec/row-coverage.json` stay `placeholder_circuit`, citing
  the plan-v4 record. Real (lossy) passives and the second stage are not
  covered.

**Nine-point campaign (issue #399, `testbench/plan-v4.json`): collected in
`records/20261226-192410-d551ab4.md` at two of its nine points.** The plan was
committed before any collection (#403). All 14 klt requests of the record ran
on the batch fleet; both analytic ngspice controls passed in the same campaign
(IIP3 error -0.011 dB, P1dB +0.002 dB, gain -0.014 dB) and all 17 negative
controls were rejected.

| point | placement | IIP3 (two-tone, row 7, target >= -15 dBm) | input P1dB (row 8, target >= -25 dBm) | first out-of-limit power, two-tone / single-tone |
|---|---|---|---|---|
| `bcs` (hbt_bcs, 27 C, 2.5 V) | 17.9/18.0 GHz | -7.17 dBm, `ok`, converged, meets | `bounded` > -36 dBm, not determined | -40 / -34 dBm (Q2 V_CE peak > 1.4 V) |
| `bcs` | 19.4/19.5 GHz | -7.58 dBm, `ok`, converged, meets | `bounded` > -34 dBm | -39 / -32 dBm |
| `bcs` | 20.9/21.0 GHz | -6.69 dBm, `ok`, converged, meets | `bounded` > -34 dBm | -38 / -32 dBm |

* **Nominal repeat.** The nominal point agrees with `20261116-020942-22340f5`
  within the plan's convergence tolerances at every placement for both
  quantities (delta +0.0000 dB; IIP3 tolerance 0.25 dB, P1dB 0.1 dB).
* **Worst collected point.** IIP3: -8.58 dBm at `nominal` / 17.9/18.0 GHz
  (meets); `bcs` is 1.4 dB and 0.6 dB higher at low and mid and 0.2 dB lower
  at high. Input P1dB: no
  converged value at either point; the lowest one-sided bound is > -36 dBm at
  `nominal` / 17.9/18.0 GHz (not determined). P1dB is bounded at `bcs` for the
  same reason as at nominal: Q2's instantaneous V_CE exceeds the 1.4 V row-17
  limit from -34 / -32 / -32 dBm single tone, below the -25 dBm target level.
* **Not collected: `wcs`, `cold`, `hot`, `vdd-low`, `vdd-high`,
  `wcs-hot-vdd-low`, `bcs-cold-vdd-high`.** Each is recorded as `NOT
  COLLECTED` with its reason; none has a result, so nothing here says how IIP3
  or P1dB move with temperature or supply, or toward the weak corner. The only
  corner statement these records support is nominal versus `hbt_bcs`.

Collection history: the campaign is 56 one-unit requests, about 5 to 6 h of
fleet instance time. The attempt of 2026-12-26 03:18-05:27 UTC completed 8 of
the 54 DUT requests and both controls (2AMLogic/2am#10334). The attempt of
17:03-19:24 UTC that produced the record ran `klt sim --batch-set` with
`--max-in-flight 4 --wait-for-capacity 600`, interrupted and resumed twice: the
fleet held 64 to 96 vCPU in use and 128 to 416 vCPU in launch reservations
against a 224 vCPU budget for most of the session, so only 14 of the 56
requests are substantiated as completed: two controls and six per collected
point (a request took 1 to 6 capacity attempts of about 10 min each to
launch, and ran for seconds to minutes once launched). Both controls, nominal
and 5 of 6 `bcs` requests passed in the sets; the sixth (`bcs.mid_one`) was
admitted by the fleet after the client's last wait budget ran out and was
retrieved by attaching to its job id into a fresh directory (attaching through
the set member's own directory is refused with `resume_fingerprint_mismatch`).
The remaining 7 points were omitted with `--omit-point`. Nothing was run
locally in place of the fleet. The 7 uncollected points need about 4 h more
of fleet instance time; collect them as a new campaign under the same plan
once the fleet admits launches (a nominal-only repeat of this record is
required with it, since the point cannot be omitted).

Method-development probes (a handful of local single-unit runs at the mid
placement) fixed the solver options, the sweep ranges and the IM3 floor margin
before the plan was committed; the limits, the targets and the tolerances were
not tuned on DUT results.
