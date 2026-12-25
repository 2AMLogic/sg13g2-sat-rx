# Work Plan

This roadmap is generated from the repository's current GitHub label state by the Loom Guide role.

<!-- guide:plan-body:start -->
_Generated: 2026-12-25T11:00:33Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

_None._

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

_None._

## Important

`loom:important`; taken before unlabelled work.

- **#110**: sim: execute the prepared p1 EM campaign and reproduce frozen results *(held)*
- **#394**: Extend the LNA headroom study below 200 Ω on the current core to bracket the 1 dB compression point
- **#399**: Measure LNA IIP3 and P1dB across process, supply and temperature on the current core

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

_None._

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#394**: Extend the LNA headroom study below 200 Ω on the current core to bracket the 1 dB compression point
- **#396**: Drop the duplicate multi-bench collection step in ci.yml (harness tests already run it; its step name is stale)
- **#399**: Measure LNA IIP3 and P1dB across process, supply and temperature on the current core

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#401**: ci: drop the duplicate multi-bench collection step

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

_None._

## Proposed

Issues carrying `loom:curated`.

- **#110**: sim: execute the prepared p1 EM campaign and reproduce frozen results *(curated)* *(held)*
- **#394**: Extend the LNA headroom study below 200 Ω on the current core to bracket the 1 dB compression point *(curated)*
- **#399**: Measure LNA IIP3 and P1dB across process, supply and temperature on the current core *(curated)*

## Proposed (Architect / Hermit)

_None._

## Epics

_None._

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 0 |
| Very important | 0 |
| Important | 3 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 3 |
| Held, no other bucket | 4 |
| PRs awaiting review | 1 |
| Approved PRs awaiting merge | 0 |
| Curated | 3 |
| Architect / Hermit proposals | 0 |
| Active epics | 0 |
<!-- guide:plan-body:end -->
