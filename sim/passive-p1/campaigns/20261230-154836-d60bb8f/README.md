# p1 EM campaign, Spot job envelope (issue #110)

Record: [`../../records/20261230-154836-d60bb8f-QUALIFIED.md`](../../records/20261230-154836-d60bb8f-QUALIFIED.md).
Frozen package: [`../../solver-artifacts/20261230-154836-d60bb8f/`](../../solver-artifacts/20261230-154836-d60bb8f/).
This directory holds the job evidence around that record. It adds no result of its own.

## Approved limits (operator, 2026-12-30, issue #110) and what was used

| Limit | Approved | Used |
|---|---|---|
| Spend, whole campaign including retries | $150 | about $0.12 compute (estimate below) |
| Lane | heavy Spot repo-script lane | `--image-profile heavy`, Spot |
| Concurrent jobs | 4 | 1 |
| Wall time per job | 6 h | job timeout 7200 s; script ran 1409 s |
| Retries per job | 2 | 0 (`--max-launch-attempts 3`, one launch) |

Spend is an **estimate**, not a bill: one `m6i.4xlarge` Spot instance in `us-east-1b`
at $0.2802/h, from launch (15:24:17Z) to about 15:49Z on 2026-12-30, about 25 minutes.
EBS and S3 charges are not included. **Actual (billed) spend is still outstanding on #110**: the
submitting role is denied `ce:GetCostAndUsage`. The job-scoped figures are in `cost.json`.

## Job

| Item | Value |
|---|---|
| Job id | `rs-20261230T152212Z-d60bb8f9-a7e6a4b842f5f0f3685f7445fb7a9e09-s00` |
| Source | commit `d60bb8f976c899148d4b468cbc62f7d8bef988c2`, tarball sha256 `bdbc1e5251d3b82dcc499828db4b284dee74ae60056278551c1d6c1bfb4ce179` |
| Image | `ami-0b9d55da80622d603`, pin digest `a73cbede0577…` (a later bake than the 2026-12-25 openEMS proof image; the probe and smoke were re-run here) |
| Driver | `sim/passive-p1/runner/spot_campaign.py` (as of that commit it cloned the public repo, so the record names a real commit; it now runs in the staged job tree, a change that has not run on the fleet) |
| Solver | openEMS `8f480d0`, CSXCAD `0458ee1`, 8 threads; ngspice 46; KLayout 0.30.12; Python packages in `job_record.json` |
| Toolchain pins | `provenance.json` (from `runner/bootstrap.sh`) |

Submission (from a `2AMLogic/2am` checkout):

```
infra/aws/repo-script-submit.py --source-dir <this repo at the commit> \
    --script sim/passive-p1/runner/spot_campaign.py --output campaign-out \
    --issue 110 --requirements '' --timeout 7200 --max-launch-attempts 3 \
    --wait-for-capacity 600
```

`job.json`, `launch_record.json`, `run.json`, `status.json`, `group.json` and
`harness.log` are the job envelope; `logs/` and `smoke/` are the stage logs. The solver
logs are in the frozen package's `run_log/`.

## Controls run on the instance before the solves (all passed)

Build probe, runtime probe, cavity smoke (worst error 0.128 % against 0.5 %),
`negative_controls.sh` (1 baseline and 9 rejections), `controls.py all`,
`hash_inputs.py --check` (25 files, 0 mismatches).

## Result: QUALIFIED, for p1 only, 17.7-21.2 GHz, nominal stackup

| f (GHz) | L_se (pH), 1.0 um | Q_se, 1.0 um | L_se (pH), 0.5 um | Q_se, 0.5 um | mesh dL / dQ (%) | margin dL / dQ (%) | fit error (%) |
|---|---|---|---|---|---|---|---|
| 17.70 | 89.96 | 11.59 | 92.20 | 12.63 | -2.43 / -8.18 | -0.058 / -0.038 | 0.109 |
| 19.45 | 89.78 | 12.15 | 92.08 | 13.14 | -2.49 / -7.52 | -0.059 / -0.033 | 0.113 |
| 21.20 | 89.67 | 12.69 | 92.00 | 13.62 | -2.53 / -6.79 | -0.059 / -0.026 | 0.108 |

- Self-resonance: none found below the 30 GHz sweep end (baseline run). This is a
  lower bound, not an SRF.
- Fit over 17.7-21.2 GHz: RMS 0.112 %, max 0.113 % of |Z_se|; two-port
  |S| residual at most 0.00026.

**Read the mesh delta with the result.** Q moves 8.2 % between the two meshes at
17.7 GHz against a 10 % limit, and only two mesh levels were run, so the trend to a
mesh-converged value is not established. The fitted `.subckt` reproduces the **1.0 um**
data: its 0.1 % fit error says nothing about the 2.5 % (L) and up to 8 % (Q)
difference to the 0.5 um solve.

## Independent re-analysis

`scripts/reanalyze_frozen.py` was run on a fleet worker (numpy 2.6.0, scipy 1.18.1,
ngspice 47; the job used numpy 2.5.3, ngspice 46) into a fresh directory. `post`, `fit`
and `compare` exited 0, and both `p1_metrics.json` and `p1_compare.json` equal the
frozen files (`reanalysis.json`). It repeats the analysis, not the EM solves.

## What is still missing (DR-0005)

- Condition 1 of DR-0005's revisit trigger (a real solver record) is now met. The
  record is not superseded here, and the passive-family and band decisions stay deferred.
- Process and temperature spread are unsupported: one nominal stackup point.
- No transmission-line or other alternative candidate has comparable evidence.
- The 17.7-21.2 GHz band (DR-0001) is still a draft.
- Nothing here is silicon validation or a spec-row result.
