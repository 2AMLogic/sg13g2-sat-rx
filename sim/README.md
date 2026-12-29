# sim

Testbenches and PVT corner results (ngspice), built on the generic
`sim/harness/` scaffold (see `harness/README.md`). Per CLAUDE.md's
"Verification is the product": every claim in this repo traces to one of the
append-only records under `sim/<experiment>/records/`.

Which spec row each bench is meant to close, and the honest verdict of its
latest record today (`no_bench`, `placeholder_circuit`, `device_level_only`,
`method_absent`, ...), is the machine-checked manifest
[`spec/row-coverage.json`](../spec/row-coverage.json), validated in CI by
`.github/scripts/check_evidence_formats.py` against the table in
`spec/target-spec.md`. When a bench gains a record, add a verdict change there.

## PDK pin

`sim/pdk.json` names the PDK and the model-library file this harness's
corner sweeps read (`libs.tech/ngspice/models/cornerHBT.lib`). Confirmed
against an installed IHP-Open-PDK **v0.3.0** checkout (its own
`.fetched-version` file, 2026-09-12) — see `sim/pdk.json`'s
`_local_install_verified` note for exactly what was checked and why this
repo does not itself carry a `release_tag`/`tarball_sha256` pin the way
`sg13g2-lna`/`sg13g2-vco`/`sg13g2-comparator`'s `sim/pdk.json` fact-sheets do
(those fields are read by nothing in this generic harness core; each record's
own `environment.pdk` block is the self-describing provenance instead).

The PDK's own version marker (`Pdk.version` in `sim/harness/pdk.py`) reads
the install's `.fetched-version` first line (what IHP-Open-PDK ships), then a
`SOURCES` file, then `"unknown"`. Records written before this change
(#155) show `"unknown"` in `environment.pdk.version` because the reader
only knew `SOURCES`; they are not edited. New records carry the marker value.
(confirmed working: `sim/pdk.json`'s model_lib resolves and every bench below
runs against real device data).

## IHP model artifact (immutable pin, verified before every simulation)

`sim/pdk-artifact.json` is the committed pin of the IHP model files the
benches load. It names the upstream revision (IHP-Open-PDK **v0.3.0**, git
commit `5cccb161f7492697cfa52eb14dc03beb00bdca9e` -- a commit id is
content-addressed, unlike a tag or a generated archive), the SHA-256 of every
file in the include closure of `cornerHBT.lib` (4 files: `cornerHBT.lib`,
`sg13g2_hbt_mod.lib`, `sg13g2_hbt_mod_mismatch.lib`, `sg13g2_hbt_stat.lib`),
and the tested ngspice major (46). The closure was measured, not assumed: the
local install's four files were byte-compared against the pinned commit's
tree, and `harness/pdkartifact.py` re-derives the `.include`/`.lib` closure
from the installed `cornerHBT.lib` on every check.

What is checked, and when (`harness/pdkartifact.py`):

- `python3 -m harness.cli verify-pdk [--require-ngspice]` (from `sim/`) is the
  explicit check. `harness.cli run`/`selftest`, the Ka-band bench
  (`run.py`), and `sim/characterize.sh` all run it BEFORE any simulator
  process starts; a failure prints the file and hashes and exits non-zero
  with nothing simulated (`characterize.sh` exits 2).
- Only the file hashes establish a match. The install's `.fetched-version`
  marker is provenance: a missing marker is reported as `unknown` and the
  hashes alone decide; a marker equal to the pin never rescues wrong hashes;
  a marker that disagrees with the pin fails. (`Pdk.version` now
  reports the `.fetched-version` marker -- see above -- but it is provenance
  only, never an integrity signal.)
- A model file that is missing, differs, is reachable but not listed, or is
  listed but no longer reachable fails. A missing PDK, a missing manifest or
  (with `--require-ngspice`, which hosted CI sets via
  `SG13G2_REQUIRE_NGSPICE=1`) a missing / different-major ngspice is a failed
  check, never a skip. Without `--require-ngspice` an ngspice major other
  than 46 is only reported, so a local newer ngspice is not blocked.
- There is no override flag for model drift: to use different models, change
  the pin (below) so the change is reviewed, or point
  `SG13G2_PDK_PATH`/`PDK_ROOT` at a verified install.

### Reproducing the hosted `sim-smoke` job locally

1. Fetch exactly the pinned models (about 2 MB, no credentials):
   ```
   git init ihp && cd ihp
   git remote add origin https://github.com/IHP-GmbH/IHP-Open-PDK.git
   git sparse-checkout init --cone
   git sparse-checkout set ihp-sg13g2/libs.tech/ngspice/models
   git fetch --depth 1 --filter=blob:none origin 5cccb161f7492697cfa52eb14dc03beb00bdca9e
   git checkout FETCH_HEAD
   export SG13G2_PDK_PATH=$PWD/ihp-sg13g2
   # the sparse checkout carries no .fetched-version; write the marker the
   # manifest records, or the toolchain gate sees the PDK version as "unknown"
   python3 -c "import json;print(json.load(open('$OLDPWD/sim/pdk-artifact.json'))['install_marker']['value'])" > ihp-sg13g2/.fetched-version
   ```
   (A full IHP-Open-PDK install at that commit, e.g. `~/share/pdk/ihp-sg13g2`,
   works equally; its `.fetched-version` should read `0.3.0`.)
2. Install ngspice **46**: CI builds the SourceForge release tarball
   `ngspice-46.tar.gz` (sha256 in `sim/pdk-artifact.json`) on `ubuntu-24.04`
   with build dependencies `build-essential bison flex libreadline-dev`
   (configure stops with "Couldn't find GNU readline headers" without
   `libreadline-dev`) and `./configure --disable-debug --without-x`. No
   distribution package is assumed to carry 46. The dependency set and the
   configure flags are part of the CI cache key, so changing either rebuilds.
3. From `sim/`: `python3 -m harness.cli verify-pdk --require-ngspice`, then
   `SG13G2_REQUIRE_NGSPICE=1 ./characterize.sh smoke` and
   `SG13G2_REQUIRE_NGSPICE=1 ./characterize.sh selftest`.
   The job also checks that a tampered copy of a model file makes
   `characterize.sh` exit 2 before simulating, and that the working tree is
   unchanged afterwards. Smoke and selftest write no evidence (`--no-write`,
   `run.py smoke`'s "nothing recorded"); the job uploads and commits nothing.
   The full PVT campaign (`characterize`) is deliberately not run in CI; it
   stays on the Spot batch fleet.

### Drift behaviour

Any hash mismatch, missing/extra closure file, or conflicting marker stops the
run (see above) and CI goes red. Do not edit the manifest to make a red run
green: the cause is either a wrong install (reinstall the pinned commit) or a
deliberate pin change (next section).

### Deliberately updating the pin

1. Pick the new upstream commit (full 40-hex id), fetch it as in step 1, and
   run the benches against it with `SG13G2_PDK_PATH` set; a failing verify is
   expected at this point.
2. Update in ONE change: `upstream.*`, `install_marker.value`, and each
   `files` hash in `sim/pdk-artifact.json` (`sha256sum` the closure; add or
   drop files if the closure changed), plus `IHP_PDK_COMMIT` in
   `.github/workflows/ci.yml` (`harness/tests/test_ci_pins.py` fails if the
   two disagree), then regenerate `sim/toolchain.json` with
   `cd sim && python3 -m harness.pdkartifact --write-toolchain` (it is derived
   from the manifest: `install_marker.value`, `ngspice.major`, `python.min`;
   the same test fails if it is stale). The same procedure applies to ngspice
   (`ngspice.*` in the manifest and `NGSPICE_*` in the workflow, and bump the
   cache key's `-v2` suffix).
3. Existing records under `sim/*/records/` are append-only evidence taken
   against the old pin and are not edited. New records state the new
   `environment.pdk` provenance; if a number changes, add a later record that
   says why rather than superseding by deletion.
4. A pin change that alters measured values is a spec-adjacent event: it must
   not be used to relax the ratified spec (`spec/` decision records govern).

## Watts-to-dBm edge convention

One convention, repo-wide, for converting a power in watts to dBm (issue #268):

| input | dBm | why |
|---|---|---|
| positive finite | `10 log10(P/1e-3)` | the only branch that is a measurement |
| `0.0` or negative | `-inf` | "no power here" — not a number a reader can mistake for a measurement |
| `NaN` | `NaN` (propagates) | a corrupt measurement must stay visibly corrupt |

The NaN row is the point of the convention. `lna-linearity`'s `dbm_from_w`
previously read `10*log10(p/1e-3) if p_w > 0 else NEG_INF_DBM`, with
`NEG_INF_DBM = -400.0`; because `p_w > 0` is false for NaN, a NaN power came
out as a **finite, plausible-looking** -400 dBm, which survives a finiteness
guard, a JSON round-trip and a plot axis without complaint. A NaN in a record
is a defect any reader catches; -400 dBm is a number. `NEG_INF_DBM` is gone,
and the implementations in `lna-linearity/linearity.py` (`dbm_from_w`) and
`mixer-topology-feasibility/mixfeas.py` (`dbm`) now have identical branches.

**`-inf` is not a serialization problem here, so it is not solved inside the
arithmetic.** It is solved at the boundary where it arises: the record writer's
rounding pass (`lna-linearity/analysis.py`'s `_round`) encodes `-inf` as the
string `"-inf"`, `+inf` as `"+inf"` and NaN as `null`, so neither a floor nor a
corruption reaches `records/` looking like a measurement. Both encodings then
render as `n/a` in the Markdown report (`lna-linearity/run.py`'s `_f` treats a
string or `None` as unavailable; `mixer-topology-feasibility` formats any
non-finite float as `n/a` directly), which a finite -400 dBm would not have.

Two consequences for call sites, both load-bearing:

- A floor power of `-inf` means "no measurable numerical floor" and must not
  disqualify a sweep point — `linearity._usable_floor` admits `-inf` where a
  plain `math.isfinite` would have rejected it, keeping that input's verdict
  what it was when the floor was a finite -400 dBm.
- The serialized side of the same rule lives in the evidence checker: the
  `floor_dbm` gate uses `evidence_checks/common.py`'s `is_usable_floor_dbm`,
  which accepts a finite number or the exact string `"-inf"` and still rejects
  `"+inf"`, `null` and any other string — the same verdicts `_usable_floor`
  gives the decoded values. When `_round`'s encoding or this predicate changes,
  change them together.
- `max` is not NaN-safe (`max(nan, x)` is NaN, `max(x, nan)` is `x`), so
  reducing the two floor bins to one `floor_dbm` goes through
  `linearity.floor_dbm_of`, which propagates NaN rather than letting argument
  order decide.

Not covered by this convention: the dimensionless-ratio-to-dB helpers
`hbt-kaband-characterization/kaband.py`'s `db10` and `mixer-nf-method/nfmethod.py`'s
`db` (both raise on zero) and `lna-match-tradeoff/matchstudy.py`'s `db20`
(returns `-inf`). Those convert a ratio, not a power in watts, and their zero
behaviour is a separate question at separate call sites — deliberately left as
it is rather than folded in here, because "raise" and "`-inf`" are not the same
answer and choosing between them needs those call sites read on their own.

## Reference-impedance (z0) defaults — classification

`sim/harness/rf.py`'s `Z0_OHM` is the single declaration of the 50 Ω system
port convention (issue #263). The `z0 = 50.0` *function defaults and locals*
in the bench modules are a separate population, classified here once so the
question is not re-asked per reader (issue #286). Three classes:

**Class A — the port convention; the default must be `rf.Z0_OHM` itself** (so a
later system-Z0 change cannot leave a bench default behind; the identity is
asserted in each bench's tests):

| site | why it is the port convention |
|---|---|
| `matchstudy.source_impedance` | z0 is a physical source resistance (`z = 1/(1/z0 + jwC1)`) |
| `matchstudy.synthesize` | z0 gates realizability and sizes the L-section elements against the 50 Ω system |
| `matchstudy.pad_dut` | z0 sizes real resistors (`rsh = z0*(k+1)/(k-1)` → `Rp1`/`Rp2`, `rse` → `Rser`) |
| `matchstudy.nf_db_from_inoise` | the noiseless reference source impedance in `F = 1 + inoise²/(4kT0z0)` |
| `kaband.Sweep.z0_ohm` (+ its loader default) | the sweep's declared port impedance, read live from `tb.json` |
| `hbt-kaband-characterization/run.py` `k4r` | the `4kTR` thermal-noise reference impedance |
| `corestudy.scan_metric` | de-embeds the driven-port reflection coefficient via `z_from_gamma(s11, z0)` |

**Class B — a generic normalization impedance, legitimately the caller's
choice; keeps its independent `50.0` default with an in-code comment**:
`matchstudy.gamma`, `matchstudy.z_from_gamma`, `kaband.y_to_s`. Pure two-port
algebra — nothing in them presumes this block's port convention, and every
live caller passes the port `z0` explicitly.

**Class C — not a reference impedance at all; unchanged**:
`kaband.py`'s `zr` in the noise-parameter fit is a least-squares conditioning
scale (`u = z/zr`, unwound as `b = bs/zr², c = cs/zr, d = ds/zr` — it cancels
out of the fit). Binding it to `rf.Z0_OHM` would be a category error; it
carries an in-code comment saying so.

**Deliberate survivals, not classes A–C**: `sim/mixer-pumped-rf-admittance`'s
`FIXTURES` z0 slot is the port convention but **deck-coupled** — the Python
mirror of a physical termination resistor spelled in the fixture netlists
(`Rks kp krs 50`), so it stays a literal that tracks the deck; that file's
`synth_marks` reads the slot rather than re-spelling it, which closes the one
place the port convention was declared twice inside a single file (the live
`port_vi` path vs. the test-only synthetic path could disagree with every test
green). The `.param z0=50` SPICE-deck literals
(`lna-linearity/linearity.py`, `lna-match-tradeoff/matchstudy.py`,
`lna-sparam-nf/make_stage1_fixture.py`) are netlist text a Python import
cannot reach and are out of scope (#286); `sim/passive-p1/scripts/` keeps its
stdlib-only boundary; `sim/lna-match-tradeoff/tests/matchfakes.py` is a test
fixture. The live source of the port impedance in every bench run remains each
bench's required config key (`z0_ohm` / `study.z0`) — none of this moves the
source of truth into Python.

## Benches

| Experiment | What it measures | Status |
|---|---|---|
| `lna-sparam-nf` | S11/S21/S22/S12, k, \|Δ\| and μ stability, noise figure, per-device operating point | **schematic-backed first-stage feasibility** (`design/lna_stage1`, one cascode stage, **ideal lossless L/C matching**); no spec row claimed met — see below |
| `mixer-conversion-iip3` | Conversion gain, LO-to-RF leakage, two-tone IIP3 | **placeholder circuit** (no schematic) — see below |
| `hbt-kaband-characterization` | Bare `npn13G2` at 17.7/19.45/21.2 GHz: two-port noise parameters (NFmin, Zopt, Rn), NF₅₀, fT, K/\|Δ\| and MAG-or-MSG, DC power, over Nx × VCE × J_C inside every PVT point | **device-level evidence, not a matched-amplifier result** — see below |
| `lna-linearity` | Two-tone IIP3 (row 7) and single-tone input P1dB (row 8) of `design/lna_stage1` at three in-band placements, nominal corner only (issue #57): coherent-bin extraction qualified on closed-form controls, timestep-halving and duration-doubling convergence, operating-limit classification | **placeholder circuit (ideal matching), one corner; ratified targets unchanged, no row claimed met** — see [its README](lna-linearity/README.md) |
| `mixer-nf-method` | Feasibility of a mixer SSB-NF method without pnoise (issue #27): ngspice noise-capability inventory, SSB/image estimator and status gates | **`MODEL_ABSENT`** — no intrinsic device noise in `.tran`; no mixer NF number — see below |
| `mixer-pumped-rf-admittance` | Method feasibility (issue #111) for the LO-on mixer RF-port admittance DR-0004 row 5 needs: two-phase transient extraction of the sideband-coupled 2×2 admittance, qualified on RC and ideal-modulated known answers | **`SCALAR_ADEQUATE` at one nominal point of the placeholder at its probe LO drive; method feasibility only, no row-5 claim** — see [its README](mixer-pumped-rf-admittance/README.md) |
| `mixer-topology-feasibility` | Mixer-core topology comparison under row 17 (issue #35): stacked Gilbert vs folded single-balanced vs the placeholder floor; per-device V_CE/V_BE/Ic stress, gain into a physical 50 Ω IF load, LO-drive selection rule, DC power, mismatch-card leakage, swept-region IIP3 | **record exists: all three topologies `no acceptable drive in declared sweep` at the declared sizing; no recommendation** — see below |
| `lna-headroom` | Bounded headroom feasibility study (issue #123) for `design/lna_stage1`: whether the Q2 base divider ratio and collector damping resistor `Rd` alone buy output-swing headroom under the unchanged row 17 limit (V_CE <= 1.4 V) so a stress-valid single-tone P1dB (row 8) can be determined; the table below Rd = 200 ohm on the current core is plan version 3 (#394); nominal corner only | **study variants only, ideal lossless L/C, placeholder circuit; production schematic unchanged, ratified limits and targets unchanged, no row claimed met; stage 3 collected with P1dB still a one-sided bound for every candidate, so row 8 stays undetermined** — see [its README](lna-headroom/README.md) |
| `lna-match-tradeoff` | NF vs input return loss vs gain for ideal lossless input networks on the frozen `design/lna_stage1` cascode, at the declared PVT grid (issue #74) | **ideal-element feasibility screen; no spec row is claimed met** (no PDK inductor model; row 1 band open) — see [its README](lna-match-tradeoff/README.md) |
| `lna-passive-study` | Substituted-primitive candidate sets of `design/lna_stage1` (PDK-modelled `rsil`/`rppd`/`rhigh` + `cap_cmim`/`cap_rfcmim`, sizings from `layout/lna_stage1/passive_sizing.json`), measured with the reused lna-sparam-nf method as comparative deltas vs a same-deck ideal-passive control at the row 2/3/4/6 bound corners (issue #340, comparative evidence for ratified [DR-0011](../spec/decision-records/0011-lna-stage1-passive-realization.md)) | **non-claiming study; inductors stay IDEAL, no spec row claimed met or missed; selects nothing** — see [its README](lna-passive-study/README.md) |
| `lna-core-variants` | Which single change to the frozen `design/lna_stage1` core (emitter degeneration, device size / current density, or base-feed bias noise) moves the #74 network-independent NF-vs-S11 bound, over the same declared PVT grid (issue #79) | **ideal-element core-variant feasibility screen; no spec row is claimed met** (the degeneration inductor is ideal and no PDK inductor model exists; row 1 band open; the bound is a necessary condition, not a realized network) — see [its README](lna-core-variants/README.md) |
| `mixer-cm-interface-probe` | Interface feasibility (issue #89) for a mixer conversion-matrix NF solver: which interfaces (LO-period trajectory, wanted/image sideband transfer, noise intensities, ib/ic covariance) are reachable on the pinned simulator/model, at one nominal point | **capability probe only: builds no solver and reports no active-mixer NF; not evidence for row 10 or row 12** — see [its README](mixer-cm-interface-probe/README.md) |
| `hbt-mismatch-pair` | Monte Carlo mismatch-card method probe (issue #186): whether a `klt sim` `monte_carlo` request runs the pinned HBT mismatch/stat cards at all, on a known-answer matched `npn13G2` pair (batch + fixed-seed rerun + local agreement) | **method probe only: qualifies the Monte Carlo method, reports no design figure and no row-15 evidence** — see [its README](hbt-mismatch-pair/README.md) |
| `passive-p1` | Bounded p1-only single-turn spiral campaign (issue #25, DR-0005): geometry check and L/Q/SRF extraction chain with known-answer controls | **feasibility evidence for one geometry; openEMS stages `CAPABILITY_UNAVAILABLE` on the authoring host, no qualified p1 model, DR-0005 deferred; no spec row claimed met** — see [its README](passive-p1/README.md) |

**`lna-sparam-nf` is a schematic-backed first-stage feasibility circuit; `mixer-conversion-iip3` is still a PLACEHOLDER.**
The LNA bench's DUT is `design/lna_stage1` (xschem `npn13G2` cascode first
stage, delivered by [#28](https://github.com/2AMLogic/sg13g2-sat-rx/issues/28),
now completed) wrapped in **ideal lossless L/C matching** sized at the DRAFT
band centre only. It is one stage (row 2 assumes two), has no PDK inductor
model (none exists, so no loss, Q or layout parasitic is represented), has never
been through layout, and the band (row 1) is still open. Its records are
feasibility figures: **no spec row is claimed met** and nothing here is
compliance evidence; the authoritative statement is the `claim` field of
`lna-sparam-nf/testbench/tb.json`, which new records carry verbatim.
Pre-#28 records of that bench (which measured the old single-transistor
placeholder, `lna_ce_placeholder.spice`) are historical and untouched; read
each record's own `claim` line to see which DUT it measured.

The mixer bench's `testbench/*.spice` fragment is still a single,
minimally-sized `npn13G2` HBT stage sized only well enough to bias sanely,
built solely to prove the ngspice methodology end to end against the real
device model; `design/` has no mixer schematic. Every record it writes says so
in its `claim` line and `## Evidence` notes, and **no number in its records
should be compared against any row of the target spec (`spec/target-spec.md`)**.
The spec itself is partially ratified per
[DR-0003](../spec/decision-records/0003-target-spec-first-ratification.md):
eleven rows are binding targets and nine stay explicitly open (the band,
row 1, among them — hence the "DRAFT band" wording below). Comparison of the
mixer against the binding rows becomes meaningful only once its `tb.json` is
re-pointed at a real mixer schematic.

### Running the tests: per bench, or all benches in one invocation

CI runs each `sim/<bench>/tests` as its own step, and that remains the
simplest way to run one bench. A multi-bench **run** in a single `pytest`
invocation is also supported, because `sim/conftest.py` isolates each bench's
module namespace (issue #302) and
`sim/harness/tests/test_multibench_isolation.py` guards it: with it,
`python3 -m pytest sim/*/tests -q` passes (942 passed, 0 failed at the tree
that landed it). The same file also collects every bench at once
(`test_full_multi_bench_collection_has_no_errors`), so CI catches
collection-time collisions in its harness unit tests step. To run only that
collection check locally:

```
python -m pytest sim/*/tests --collect-only -q
```

Why the isolation is needed: pytest's default `prepend` import mode drops every
bench into one flat top-level module namespace, and several names exist per
bench under the same filename (`run_probe.py`, `ci_assert.py`). Those names are
load-bearing: committed append-only evidence records cite them (e.g.
`python3 sim/mixer-pumped-rf-admittance/run_probe.py`), as do bench READMEs and
CI steps, so they are not renamed; `sim/conftest.py` resolves each colliding
name to the importing bench's own file instead. This PR removes the incidental
collision classes in the test tree itself (bare `from conftest import ...`,
duplicate test-module basenames, and `lna-headroom` stripping another bench's
`sys.path` entry), so the isolation does not have to paper over them.

Measured before the isolation conftest existed (2026-11-15, issue-287 tree off
main @ `c498b96`, pytest 9.1.1), with only those incidental defects removed:
collecting all 12 bench test directories in one invocation was clean (875
tests, 0 errors) but running them failed (**49 failed, 834 passed, 28 subtests
passed**), every failure in the three benches whose tests bare-import
`run_probe.py` / `ci_assert.py` (`mixer-pumped-rf-admittance`,
`mixer-cm-interface-probe`, `mixer-nf-method`). That residual is what
`sim/conftest.py` now closes; the figures are kept as the historical
motivation, not a current limitation.

### Where each command runs (local ngspice vs batch fleet)

| Command | Runs |
|---|---|
| `sim/characterize.sh smoke` / `selftest` | local `ngspice -b`, small (single corner or negative controls); smoke passes `--backend local` explicitly |
| `sim/characterize.sh characterize` — `lna-sparam-nf`, `mixer-conversion-iip3` | `harness.cli run --backend "${HARNESS_BACKEND:-batch}"`: the 27 points go out as `klt sim` requests (one per supply) and the returned logs land in `corners/<record-id>/`. A failed submit records nothing and never falls back to a local loop. `HARNESS_BACKEND=local` is the old sequential `ngspice -b` loop (workstation only) |
| `python3 -m harness.cli run <bench>` | more than one PVT point: `klt sim`, backend `batch` by default; exactly one point: local. `--backend local` forces a local run (`--jobs` at most 2 for a multi-point local grid) |
| `sim/characterize.sh characterize` — `hbt-kaband-characterization` | `klt sim` requests, backend `$KABAND_BACKEND` (default `batch`) |
| `python3 sim/lna-sparam-nf/run.py characterize` | `klt sim`, `--backend` default `batch` (use `--dry-run` to inspect the request) |
| `python3 sim/mixer-topology-feasibility/run.py smoke` / `selftest` | local, no evidence written |
| `python3 sim/lna-linearity/run.py collect` | `klt sim`, explicit `--backend batch` for every request (even single-unit ones); a failed submit writes nothing and never falls back to a local run |
| `python3 sim/hbt-mismatch-pair/run_probe.py` | `mc`+`rerun` legs: `klt sim`, explicit `--backend batch` (default); `local` leg: one n=1 request on `--backend local` (the cross-build agreement unit); a failed batch submit writes nothing and never falls back to a local grid |

The wrapper passes no `--claim` to `harness.cli run`, so each new record
carries its own bench's `tb.json` claim (LNA: the ideal-matching feasibility
claim; mixer: its PLACEHOLDER disclaimer).

### `lna-sparam-nf`

S-parameters via power-wave injection (ngspice has no native S-parameter
analysis): a Thevenin Z0=50 Ω source per port, toggled forward/reverse via
`alterparam`+`reset` between two `.ac` calls in one deck. Noise figure via
`.noise`'s per-frequency `inoise_spectrum` vector (**not** the aggregate
`inoise_total`, which is bandwidth-integrated across the whole sweep — a real
trap found while building this bench, documented in the testbench header and
every record's evidence notes). Swept at three points across the Ka-band
downlink DRAFT band (17.7 / 19.45 / 21.2 GHz). Full derivation:
`lna-sparam-nf/testbench/lna_ce_placeholder.spice`'s header comment.

**Noise-figure reference (corrected, issue #22).** The reference source Rs1
is **noiseless** (`noisy=0`, no instance `TEMP=`) and its thermal noise is
added analytically at an explicit T0 = 300.15 K:
`F = 1 + inoise_spectrum^2 / (4 k T0 Z0)`, `NF = 10 log10 F`. The output load
Rs2 and bias resistor stay noisy at each corner's temperature (unchanged).
The first record, `lna-sparam-nf/records/20260912-034726-9204518.md`, used
`Rs1 ... TEMP=27` and believed it pinned the source at 300.15 K; in
ngspice-46 it generates noise at 327.15 K (see `hbt-kaband-characterization`'s
probe), so **every `nf_db_*` in that record is high by 27/300.15 = 0.0900 in
linear F** (not a constant dB offset). It is left untouched; do not quote its
NF numbers. The current record is
`lna-sparam-nf/records/20261009-134024-57e1898.md` (supersedes it; a fresh
27-point simulation whose NF equals `10^(NF_old/10) - 27/300.15` to 4e-7 in F,
S-parameters and k bit-identical). The instance-`temp=` behaviour is an
observation on ngspice-46: on ngspice-42 a one-corner local check shows the old
and new fixtures agreeing, so the correction cannot be reproduced on that
version. Normalization and its negative controls:
`lna-sparam-nf/lna_nf.py`, tests `python3 -m pytest sim/lna-sparam-nf/tests -q`.

To reproduce the campaign on a shared dispatch host (the 27 points go to the
`klt sim` batch fleet, not a local `ngspice -b` loop):

```
python3 sim/lna-sparam-nf/run.py characterize --no-stage-models --runner-version-check warn \
    --supersedes <previous-record-id>
```

(`--no-stage-models --runner-version-check warn` are the same fleet/client
version-skew workarounds as `hbt-kaband-characterization/README.md` documents;
drop them once the runner image is updated.) The driver ingests the returned
logs into the usual native layout and refuses to write unless all 27 points
carry finite values and, with `--supersedes`, agree with that record's logs.

### `mixer-conversion-iip3`

Conversion gain, LO-to-RF leakage, and two-tone IIP3 via a SWEPT two-tone
transient + coherent-bin FFT (two RF tones at 19.4375/19.4625 GHz stepped over
a drive list by the deck's control block, LO at 18.45 GHz — low-side, 1 GHz IF
per the DRAFT LO-range row). IIP3 is extrapolated by intersecting two
least-squares lines (fundamental ~1, tracked IM3 ~3) fitted over a stated
sub-region of the sweep, per spec/porting-plan.md S4.1, and a one-tone floor
control bounds how far above the transient sampler's interpolation-error floor
the IM3 read sits (issue #165). **SSB noise figure is not
measured by this bench at all**: ngspice has no periodic-steady-state /
periodic-noise (pnoise) analysis, so there is no valid way to linearize noise
about a mixer's LO-pumped operating point with ngspice's plain `.noise`
(which only applies around a fixed DC bias point) — a real ngspice tooling
gap, not a klayout-tools one (klayout-tools does no simulation and is not
invoked by either bench in this repo). Full derivation:
`mixer-conversion-iip3/testbench/mixer_ce_placeholder.spice`'s header
comment.

### `mixer-topology-feasibility`: which mixer core to draw first (issue #35)

[`mixer-topology-feasibility/`](mixer-topology-feasibility/README.md) compares
a classic stacked Gilbert cell, a folded single-balanced alternative and the
placeholder (a labelled floor). All three use bit-identical port conventions:
a 50 Ω RF port, a 100 Ω differential LO port quoted as total available power,
and a physical 50 Ω IF load. Ideal baluns and passives keep it a
**device-level topology study, not a design**; it claims no spec row.

- **Status: collected, finding is negative.** `run.py collect` submits the
  study as `klt sim` requests and writes one append-only record only if the
  acceptance gate passes. The first record
  (`mixer-topology-feasibility/records/20261010-010744-a10c193.md`) found no
  acceptable LO drive for any of the three topologies at their declared
  sizing: the switching devices leave the card's V_BE window before the gain
  plateaus. Main-matrix, leakage and IIP3 cells are therefore explicit
  `not_applicable_no_drive` outcomes and the recommendation is none. The
  multi-unit batch stage has not yet run against the real fleet (see that
  README's Status).
- **Limitations.** The supply axis is an exploratory 2.25 V ± 10 %, wholly
  below the 2.5 V ceiling; it ratifies no rail. The LO-selection and IIP3
  sweeps are reduced to `hbt_typ`/27 °C/2.25 V. Leakage uses the
  `*_mismatch` cards at one fixed seed, which is deterministic card coverage,
  not yield evidence. There is no MOS/capacitor/resistor or passive/EM
  corner axis, and SSB NF is out of scope.

### `mixer-nf-method`: SSB NF without pnoise (issue #27)

[`mixer-nf-method/`](mixer-nf-method/README.md) tests whether a transient-noise method
could fill the gap above. **The outcome is `MODEL_ABSENT`.**

- The test is one local `ngspice -b` capability probe of the placeholder at
  `hbt_typ`/27 °C/2.50 V. Its findings are backed by the ngspice-46 manual and source.
- ngspice-46 generates no intrinsic HBT noise (shot, terminal-resistance thermal or
  flicker) and no resistor thermal noise during `.tran`. Only explicit `TRNOISE`
  sources are stochastic there.
- PSS/pnoise does not exist.
- The active-mixer path therefore stops at the issue's coverage gate. No NF number for
  the placeholder is reported, and nothing there bears on row 10 or row 12.
- The SSB/image, T0 = 300.15 K, PSD/ENBW and uncertainty conventions, and the status
  gates, are defined and tested on analytic fixtures. They are ready for a simulator
  that has the capability.
- The `klt sim` disclosure gap is filed as 2AMLogic/klayout-tools#2985.

### `hbt-kaband-characterization`

Issue #17, `spec/porting-plan.md` §5 step 3. **Device-level evidence, not a
matched-amplifier result**: one bare `npn13G2` behind ideal bias tees with
ideal noiseless terminations. NFmin is a lower bound for a circuit built
around the device *before* matching loss and second-stage noise; MAG/MSG is
device gain. Its records' row-3 comparison is a feasibility screen, never a
compliance claim.

The generic `harness.cli` interface (scalar `measure` per PVT point) cannot
express its Nx × VCE × VBE sweep inside each PVT point, so it has a
bench-local driver, `hbt-kaband-characterization/run.py`, built on the
harness's deck composition, corner, sabotage and record-id helpers. Its
noise figures use a **noiseless** source with the source noise added
analytically at an explicit T0 (290 K and 300.15 K); the bench's
resistor-noise probe shows that the per-instance resistor `temp=` convention
used by `lna-sparam-nf`'s fixture does not do what that fixture says in
ngspice-46 (a `temp=27` resistor generates noise at 327.15 K at every
analysis temperature) — existing `lna-sparam-nf` records are left as they
are; see the bench README. Full method, sweep, checks and reproduction:
`hbt-kaband-characterization/README.md`.

The full 27-point grid is submitted as `klt sim` requests (off-host batch by
default) and ingested into one append-only record with full per-point
sidecars; smoke and selftest run one local PVT point at a time on a reduced
bias sweep.

### Passive/EM model provenance

**No PDK inductor model exists for SG13G2** — confirmed absent from
IHP-Open-PDK (ships layout PCells, LVS rules, and xschem/Qucs-S symbols for
`inductor`/`inductor2`/`inductor3`, but no `.subckt`/`.model` an ngspice
`.include`/`.lib` can load; `sg13g2-vco`'s `known_model_gaps` note documents
the same absence and its own analytic/EM-fitted stand-ins for a real design's
matching inductors). Both benches in this repo sidestep the gap entirely
rather than substitute an unvalidated model: **no inductor of any kind — PDK,
analytic, or EM-derived — appears anywhere in either fixture.** Every
S-parameter, gain, NF, leakage, and IIP3 number recorded under `sim/` so far
is for a purely resistive/capacitive port and bias network; this is stated
explicitly in each bench's evidence notes on every record. A real design's
matching/LO-port inductors (once a topology is ratified) will need
`sg13g2-vco`'s analytic-or-EM-fitted model route — do not invent a new one
here without re-deriving it per CLAUDE.md's "never copy a number across
repos without its derivation."

### `passive-p1` — bounded EM campaign for one inductor (issue #25)

[`passive-p1/`](passive-p1/README.md) is a reproducible, **p1-only** (single-turn
`inductor2`, w=8.22 µm, s=3.29 µm, d=47.65 µm) openEMS → de-embed → Touchstone →
lumped fit → ngspice campaign, adapted from the pinned `sg13g2-vco` flow, with
declared mesh/margin/fit limits and an append-only record whose status is one of
`QUALIFIED` / `UNCONVERGED` / `FIT_FAILED` / `CAPABILITY_UNAVAILABLE`.
**State at merge: the openEMS stages are `CAPABILITY_UNAVAILABLE` on the build host,
so there is no p1 L/Q/SRF, convergence or fit result, and no qualified model.** The
analysis chain (strict Touchstone parsing, impedance, L/Q/SRF, ngspice comparison)
is validated only on generated data (synthetic lossless-L known answer plus
wrong-value and malformed-data rejections). The passive question
(`spec/target-spec.md` open item 3) is **not** resolved by this; feasibility is
deferred in [DR-0005](../spec/decision-records/0005-passive-p1-feasibility.md).
No process/temperature spread is supported; nothing here is a design stand-in yet,
and the benches above still contain no inductor.

## HBT process corners

`sim/harness/corners.py`'s built-in five-corner MOS sweep (`tt`/`ff`/`ss`/
`fs`/`sf`) does not apply here — neither bench instantiates a MOS device, and
`cornerHBT.lib` (this repo's `model_lib`) does not define those section
names at all. This repo registers its own corner set, `hbt` (`hbt_typ` /
`hbt_bcs` / `hbt_wcs` — typical / best-case-speed / worst-case-speed, per
`cornerHBT.lib`'s own three non-mismatch `.LIB` sections), via
`corners.register_corner()`/`register_corner_set()` — the documented
extension point, not an edit to the generic five-MOS-corner default (which
stays intact for a future MOS-instantiating bench). Every bench's `tb.json`
names `"corners": ["hbt"]` explicitly; pass `--corners hbt` on the command
line too (see below) since `harness.cli run`/`selftest` do not read a
testbench's own `corners` field automatically.

## Running it

One command runs every bench (from the repo root):

```
sim/characterize.sh smoke          # hbt_typ only, no evidence written; fails on any simulator/measurement failure
sim/characterize.sh characterize   # full HBT x T x V grid, writes a record per bench
sim/characterize.sh selftest       # negative-control self-test per bench
```

`sim/characterize.sh` covers `lna-sparam-nf`, `mixer-conversion-iip3` and
`hbt-kaband-characterization` only. `mixer-topology-feasibility` is not
enumerated by the wrapper; its local, non-recording controls are run
separately (and by the `sim-smoke` CI job, after model-integrity
verification), from the repo root:

```
python3 sim/mixer-topology-feasibility/run.py smoke      # real candidate decks + analytic extraction
python3 sim/mixer-topology-feasibility/run.py selftest   # negative controls
```

Its full `collect` campaign is not run on hosted CI. A green control run is
not a feasibility verdict or a sizing/spec-compliance claim.

For the Ka-band bench, `characterize` submits `klt sim` requests (backend
from `$KABAND_BACKEND`, default `batch`); see
`hbt-kaband-characterization/README.md` "Running the full grid".

Or drive `harness.cli` directly (from `sim/`), always naming the `hbt`
corner set explicitly:

```
python3 -m harness.cli list
python3 -m harness.cli run lna-sparam-nf --corners hbt   # 27 points -> klt sim batch (default for >1 point)
python3 -m harness.cli run mixer-conversion-iip3 --corners hbt
python3 -m harness.cli run mixer-conversion-iip3 --corners hbt --backend local   # workstation only: local ngspice loop
python3 -m harness.cli selftest lna-sparam-nf --corners hbt
python3 -m harness.cli selftest mixer-conversion-iip3 --corners hbt
```

### Stored evidence (new runs)

A new evidence-writing `harness.cli run` (and `lna-sparam-nf/run.py ingest`)
no longer commits its raw bytes. The per-point logs and the frozen netlist /
testbench-manifest snapshots are staged in the git-ignored `sim/.work/.stage/`,
stored with `klt artifact put`, and git keeps only
`manifests/artifacts/<bench>-<record-id>.manifest.json` plus
`sim/<bench>/records/<record-id>.md`, whose `## Stored evidence` table lists
name, size and sha256 per object (see `manifests/README.md`). Configuration is
environment-only: `$KLT_ARTIFACT_BROKER` (set for agent sessions on fleet
workers; never write its value into the repo) and optionally
`$KLT_ARTIFACT_REPO`. The run is **fail closed** and exits 10: broker unset,
`klt` without `artifact put` or older than the `artifact:<key>` contract, or an
unreachable broker refuses before anything is simulated; a failed put after the
run writes no manifest or record and keeps the staged bytes under
`sim/.work/.stage/` (nothing is lost, nothing is committed). `--no-write` and
`--sabotage` runs touch neither the broker nor the repo. Verify a manifest with
`klt artifact verify manifests/artifacts/<bench>-<record-id>.manifest.json`.
Bespoke collectors (`mixer-topology-feasibility`, `lna-match-tradeoff`,
`hbt-kaband-characterization`, `lna-headroom`, `lna-linearity`) still write as
before.

Records committed before this change keep their layout: `sim/*/corners/<record-id>/*.log`
(the raw ngspice output per PVT point) is committed evidence alongside each Markdown record — `.gitignore` carves an
exception for it out of the general `*.log` rule. `sim/*/_build/` and
`sim/*/_selftest/` are disposable scratch directories (generated decks,
`--no-write`/self-test scratch runs) and are `.gitignore`d.

## klayout-tools

The harness-native mixer bench does not invoke `klayout-tools` (`klt`); the LNA,
Ka-band and some study drivers submit `klt sim` requests (see the table above).
All benches are pre-layout ngspice testbenches; layout/DRC/LVS work has not
started (`design/` holds only the LNA first-stage schematic). No klayout-tools friction was hit building this
harness bootstrap. Later, `mixer-nf-method` (issue #27) filed
2AMLogic/klayout-tools#2985. The `klt sim` contract does not disclose that ngspice
transients carry no device or resistor noise. The missing noise itself is an ngspice
capability gap, not a klt one.
