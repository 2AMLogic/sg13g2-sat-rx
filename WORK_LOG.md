# Work Log

Chronological record of merged pull requests and closed issues, maintained by the Loom Guide role.

## Archives

- [2026-10](work_log/WORK_LOG_2026-10.md)
- [2026-09](work_log/WORK_LOG_2026-09.md)

## Entries

### 2026-12-21

- **PR #383**: docs: refresh the roadmap to 2026-12-21

### 2026-12-17

- **PR #381**: Bump Repo Skills 0.27.8 -> 0.29.20

### 2026-12-07

- **PR #379**: ci: deduplicate branch-push runs and parallelize sim-smoke ngspice controls

### 2026-12-05

- **PR #377**: feat: pin klt 0.10.0 and record the runset-engine LVS match
- **Issue #342** (closed): layout: re-run the runset-engine LVS probe at the klt release that carries klayout-tools#5796 (subckt-call reference device map) - the T1 item 4 route

### 2026-12-04

- **PR #376**: Install Repo Skills 0.27.8

### 2026-12-03

- **PR #364**: docs(spec): correct DR-0011 Status to ratified (operator, 2026-11-30)
- **PR #375**: docs: record live klt artifact verify of first stored manifest
- **Issue #362** (closed): Record status: decision record 0011 was ratified by operator on 2026-11-30 (PR #344); file still reads proposed
- **Issue #230** (closed): Live-verify first stored harness manifest with klt artifact verify (event-gated)

### 2026-12-02

- **PR #374**: feat: derive sim/toolchain.json from pdk-artifact.json and enforce toolchain pins
- **PR #373**: refactor: share headroom report sections and validate small-signal references once
- **PR #371**: refactor: consolidate klt submit loops and report-unit readers
- **PR #368**: refactor: share stored-manifest table check and move lna_passive onto common helpers
- **PR #369**: refactor(lna-passive-study): reuse lna_nf.parse_log
- **PR #365**: docs: clarify DR-0011 ratification and the pending layout choice
- **Issue #252** (closed): Remove the inert toolchain pin subsystem: sim/harness/toolchain.py checks a pins file that has never existed
- **Issue #372** (closed): Deduplicate stage-1/stage-2 Markdown rendering, file hashing, and linearity helpers in sim/lna-headroom
- **Issue #370** (closed): Consolidate remaining klt sim submit loops and duplicated report-unit readers onto harness.klt_driver
- **Issue #367** (closed): Consolidate duplicated evidence-checker helpers and dead snapshot filtering in lna_passive.py
- **Issue #366** (closed): Reuse the S-parameter measurement parser in the LNA passive study
- **Issue #363** (closed): Index and README descriptions still call DR-0011 proposed after its 2026-11-30 ratification

### 2026-11-30

- **PR #344**: passives(lna): PDK-modelled stage-1 passive-realization options, lna-passive-study record and proposed DR-0011
- **Issue #340** (closed): spec/design: propose (select nothing) the stage-1 passive-realization decision record for resistors and capacitors, with each option sized and re-simulated on PDK models

### 2026-11-29

- **PR #361**: refactor: route seven klt --version queries through klt_driver
- **Issue #360** (closed): Consolidate seven duplicate klt --version queries onto harness.klt_driver.klt_client_version

### 2026-11-28

- **PR #357**: chore: resync installed Loom surfaces

### 2026-11-24

- **PR #353**: refactor: collapse lna-headroom finalize/finalize_refined, drop dead _conv_line
- **Issue #351** (closed): Deduplicate finalize/finalize_refined and remove dead _conv_line in sim/lna-headroom/run.py

### 2026-11-23

- **PR #350**: docs(sim): cite convstudy dir in mixer IIP3 README and sync drifted deck header
- **Issue #254** (closed): Remove the duplicated SPICE deck in sim/mixer-conversion-iip3-convstudy (byte-identical netlist, drifted header) and cite the study from the records it derives
- **PR #347**: fix: fail npm checks honestly and drop dangling worktree:return alias
- **Issue #258** (closed): Keep the root package.json and make npm checks report skipped verification

### 2026-11-19

- **PR #338**: signoff: grade against the klt wheel's bundled checklist
- **Issue #336** (closed): Use the pinned klayout-tools checklist for T1 signoff

### 2026-11-18

- **PR #333**: fix: keep closing keywords out of Guide docs-PR bodies
- **Issue #332** (closed): Guide docs-maintenance PR bodies emit "closed #N", which auto-closes N on merge
- **Issue #286** (closed): Decide whether the ten z0=50.0 function defaults in matchstudy/kaband are the same constant as harness.rf.Z0_OHM

### 2026-11-17

- **PR #331**: docs: state the sha256 alias guard's file-wide collection scope
- **Issue #330** (closed): sha256 guard: rebound-name aliases are collected file-wide, so a shadowed name in another def can false-positive
- **PR #329**: test: catch sha256 rebound to a bare name and record the guard's enforced scope
- **Issue #328** (closed): sha256 single-definition guard: digest must be reached by a direct call, and same-named defs in one file collapse
- **PR #327**: test: widen sha256 single-definition guard to class methods and aliased hashlib imports
- **Issue #306** (closed): sha256 harness guard: class methods and aliased hashlib imports are still outside the needle
- **PR #326**: fix: accept the "-inf" floor_dbm encoding at the lna-linearity evidence gate
- **Issue #300** (closed): Evidence checker rejects the `"-inf"` floor_dbm encoding the #268 watts-to-dBm convention can now produce
- **PR #325**: test: cover the probe selector's fallback-scan return branch
- **Issue #307** (closed): test_rf.py: the probe selector's 'fallback scan found a probe' branch has no test
- **PR #313**: spec: propose IIP3 intercept reference definition (DR-0010, proposed)
- **Issue #299** (closed): Decision record: which IIP3 intercept definition is the single reference for the Python fitters
- **PR #292**: spec: propose coherent-bin criterion 0009 with committed cross-criterion measurement
- **Issue #266** (closed): Ratify a coherent-bin criterion in spec/: the two coherence_problems disagree 1000x in tolerance and 4x in Nyquist margin, and neither is ratified (decision record only, no code)
- **Issue #257** (closed): Consolidate the RF/DSP arithmetic duplicated across sim campaigns: two reference DFTs, two definitions of a coherent bin, three dB conventions

### 2026-11-16

- **Issue #322** (closed): sim/README.md one-bench-per-invocation note (PR #294) contradicts the multi-bench support landed by PR #320
- **PR #294**: fix: remove pytest flat-namespace collection collisions across sim benches
- **Issue #287** (closed): Running several sim/*/tests dirs in one pytest invocation fails at collection: bare 'from conftest import' collides across benches
- **PR #311**: refactor(sim): bind Class A z0 defaults to rf.Z0_OHM; close pumped synth_marks divergence
- **PR #319**: ci: run the block-coverage honesty check in check_format
- **Issue #310** (closed): Wire in or remove unused block_coverage evidence check (never called by CI checker)
- **PR #320**: test(sim): isolate bench pytest namespaces so multi-bench runs pass
- **Issue #302** (closed): Multi-bench pytest run (not just collection) fails in 3 benches that bare-import run_probe.py / ci_assert.py
- **PR #318**: fix: use ast to decide declared-master symbols in reuse guard
- **Issue #312** (closed): reuse_masters: column-0 docstring text counts as a top-level definition (measured), plus two adjacent precision gaps
- **PR #316**: docs: point README roadmap line at docs/ROADMAP.md, keep WORK_PLAN.md as queue view
- **Issue #309** (closed): README calls WORK_PLAN.md "the current roadmap" and does not link docs/ROADMAP.md
- **PR #317**: docs: list DR-0006 and DR-0007 in the spec/README decision-record index
- **Issue #315** (closed): spec/README.md decision-record index omits DR-0006, DR-0007 (and any new record)
- **PR #289**: feat: declare reuse masters (reuse.lock.json) with a CI pointer check
- **Issue #277** (closed): No stamped-copy convention or reuse.lock.json declaring the masters of the mechanics sibling repos consume from this repo
- **PR #304**: test: pin the dft_bin_amplitude accessor's rounding-order bits
- **Issue #284** (closed): Pin harness.rf.dft_bin_amplitude's exact bits: an abs(dft_bin(...)) simplification would move recorded amplitudes with green tests
- **PR #297**: test: make the pow-vs-multiply probe platform-conditional via a seeded F-divergence selector
- **Issue #279** (closed): test_rf.py's concrete pow-vs-multiply probe hard-asserts a libm property, so a correctly-rounded pow would fail CI
- **PR #305**: test: catch aliased sha256 file hashers in the harness via an AST check
- **PR #303**: lna-linearity: pin the DUT by declaration, run the post-#79 core campaign, supersede the pre-#79 record
- **PR #245**: docs: roadmap as of 2026-11-13
- **Issue #291** (closed): The harness single-hash guard matches one spelling (def sha256_file) — a differently-named file hash still passes it
- **Issue #273** (closed): Re-run sim/lna-linearity on the post-#79 core (new declaration, one campaign)
- **PR #293**: refactor: single-source the two-tone IIP3 estimator into sim/harness/iip3.py
- **Issue #276** (closed): Two independent fit_iip3 implementations use different IIP3 estimators (free-slope intersection vs ideal-slope intercept) and can return different values for the same sweep rows
- **PR #295**: docs: drop stale tool-provenance prose from lna_stage1 note and nf fixture
- **Issue #256** (closed): design/lna_stage1.md: two stale tool-provenance lines in the Files table
- **PR #301**: refactor: share the sidecar-group bench layout and tighten hbt-mismatch-pair's evidence gate
- **Issue #265** (closed): Extend the evidence checker's layout consolidation to the sidecar-group benches and the hbt-mismatch-pair adapter
- **PR #271**: fix: propagate NaN in watts-to-dBm instead of returning a finite -400 dBm
- **Issue #268** (closed): Pick one zero/NaN convention for watts-to-dBm: linearity.dbm_from_w turns NaN into a finite -400 dBm while mixfeas.dbm propagates it (latent, guarded upstream today)
- **PR #298**: fix: assert guard-ring containment on drawn bus boxes by identity, naming escapes
- **Issue #278** (closed): layout/lna_stage1/generate.py: guard-ring containment check asserts 'at least one bus inside', not 'every bus inside'

### 2026-11-15

- **PR #296**: refactor: re-home the evidence checker's shared scalar helpers into common.py
- **Issue #272** (closed): Delete the duplicate corner-id formatter in the evidence checker, and re-home the five shared names its bench adapters import from each other
- **PR #285**: refactor(sim): consolidate dB and power conversions into harness/rf, preserving each site's zero/NaN edge
- **Issue #263** (closed): Consolidate the dB and power conversions (two naming schemes, three db* helpers, three Z0_OHM copies) into harness/rf.py, preserving each site's zero/NaN edge
- **PR #267**: refactor(evidence-checks): give the probe-log bench layout one home in common.py
- **Issue #255** (closed): Consolidate the evidence checker's three identical probe-log bench entry points and re-home its shared helper into common.py
- **PR #280**: refactor(harness): rename sha256_bytes to sha256_path and widen the single-hash guard past three modules
- **Issue #259** (closed): Rename frozen_dut.sha256_bytes (it hashes a file, not bytes) and widen the harness single-hash guard past the 3 modules it inspects
- **PR #283**: rf: unify the two single-bin reference DFTs into harness/rf (deck-verified +j kernel)
- **Issue #264** (closed): Unify the two reference single-bin DFTs into harness/rf.py: measured as exact conjugates (e^+jwt vs e^-jwt), not the same expression their docstrings claim
- **PR #282**: layout: bump klt pin to 0.9.0 and record the PDK-runset LVS route
- **Issue #260** (closed): layout: bump the klt pin to 0.9.0 and verify runset-backed LVS recognises npn13G2 (T1 item 4 route)
- **PR #281**: test: derive the bench-discovery and workflow-timeout guard universes from the tree
- **Issue #261** (closed): Two guard tests name a universe they do not inspect: bench discovery checks 3 of 5 benches, workflow timeouts a hardcoded 2-file list
- **PR #275**: consolidate K_BOLTZMANN and the noiseless-source noise factor into sim/harness/rf
- **Issue #262** (closed): Consolidate K_BOLTZMANN (4 copies) and the noiseless-source noise factor (4 sites) into a new sim/harness/rf.py, with T0 a required argument
- **PR #269**: layout(lna_stage1): record why T1 items 2/3 cannot be claimed, with the klt chain run
- **Issue #198** (closed): layout: LNA stage-1 layout with DRC, LVS and ERC supply evidence (T1 items 2, 3, 4, 11)
- **PR #274**: lna-sparam-nf: re-run the 27-point grid on the post-#79 core; add the new-DUT record-note branch
- **Issue #250** (closed): Re-characterize the post-#79 LNA first-stage core (S-parameters, NF, linearity, headroom)

### 2026-11-14

- **PR #249**: docs: list all nine content directories in README repo layout
- **Issue #247** (closed): docs: README repo-layout block omits signoff/, manifests/, ratification/ and docs/
- **PR #253**: docs(layout): record the readiness probe re-run at the klt 0.8.0 pin
- **Issue #246** (closed): layout: re-run the klt layout-chain readiness probe at the pinned release klt 0.8.0 (npn13G2 extraction)
- **PR #251**: design(lna_stage1): add Le1 degeneration and a quieter base feed, selected by the #79 core-variant campaign
- **Issue #79** (closed): design: choose the first-stage core change that lets NF and input match close together

### 2026-10-31

- **PR #242**: sim: lna-headroom stage-2 refinement record for C08/C05 vs C00
- **Issue #132** (closed): sim: refine headroom shortlist (C08/C05) - convergence, two-tone IIP3, gain/NF/stability vs baseline
- **Issue #135** (closed): mixer-conversion-iip3: FFT-bin metrics depend on the ngspice FFT build (local zero-padded vs batch unpadded)

### 2026-10-28

- **PR #239**: feat: attest signoff items 1, 9, 10 via klt signoff --attest inventories
- **Issue #237** (closed): T1 grading: replace hand-rolled single-file envelopes for items 1/9/10 with klt signoff --attest inventories and re-vendor the v0.8.0 checklist

### 2026-10-27

- **PR #235**: chore: pin klayout-tools 0.8.0 for signoff grading and toolchain record
- **Issue #234** (closed): Bump klayout-tools pin 0.5.0, 0.7.0, b770c86e0e96 → 0.8.0
- **Issue #68** (closed): spec: decision-record proposal after #61 (no acceptable LO drive at any declared mixer-core sizing)

### 2026-10-23

- **PR #231**: docs(manifests): record klt artifact delete/prune gap with upstream link
- **Issue #229** (closed): Follow-on from PR #227: live-verify stored harness evidence with klt artifact verify
- **PR #227**: feat(sim): store new harness evidence in the artifact store, commit manifests
- **Issue #226** (closed): Adopt the common artifact store for sim evidence (manifests in git, bytes via klt artifact)

### 2026-10-22

- **PR #224**: refactor(sim): share MARK-log parsing and pdk_integrity in harness.provenance
- **Issue #223** (closed): Consolidate MARK-log parser and pdk_integrity duplicated across sim probe drivers

### 2026-10-20

- **PR #220**: refactor: drop unreachable hbt-mismatch-pair statuses and evaluate_failure
- **Issue #219** (closed): Remove unreachable hbt-mismatch-pair statuses and the unused evaluate_failure()
- **PR #216**: test: share run/commit/edit_json/assertFails helpers across evidence-checker tests
- **Issue #215** (closed): Share duplicated run/commit/edit_json/assertFails helpers across evidence-checker tests
- **PR #214**: test: surface git output when evidence-format fixture commands fail
- **Issue #213** (closed): test flake: test_history_deleting_corner_log_fails errors in fixture git clone on evidence-formats job
- **PR #210**: refactor: share record-commit check across evidence adapters, drop dead helpers
- **Issue #209** (closed): Dedupe evidence-adapter commit check and remove dead imports/helpers
- **PR #206**: refactor(sim): share klt corner-log resolution via klt_driver.corner_log_path
- **Issue #204** (closed): Consolidate six copies of klt corner-log resolution into klt_driver
- **PR #205**: docs(spec): record third source-retrieval attempt for DR-0008
- **PR #203**: docs(spec): record second citation retrieval attempt for DR-0008 sources

### 2026-10-19

- **PR #201**: docs(spec): propose DR-0008 comparing mixer LO-drive paths (Part of #68)

