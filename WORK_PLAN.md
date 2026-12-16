# Work Plan

Backlog snapshot from current GitHub label state, maintained by the Guide role.

The body below is a snapshot of GitHub label state as of the last merged docs-maintenance PR — it may lag live labels until the next one merges. The `_Generated:` stamp at the top of the generated region dates the snapshot; `git log -1 -- WORK_PLAN.md` finds the merge that wrote it.

<!-- Maintained automatically by the Guide triage agent. Manual edits are fine but may be overwritten. -->

<!-- guide:plan-body:start -->
_Generated: 2026-12-15T23:50:11Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

_None._

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#3**: feat(fpga): add synthesizable FPGA host-link partner gateware (DDR +90 deg capture, 64-word Hamming SECDED framing, SDR fallback) verified against pt_host_link.sv

## Important

`loom:important`; taken before unlabelled work.

- **#9**: pt_lock2: hold LK statically through HOLD (or prove hot-corner retention) before publishing the V12 pll_ring ECO *(held)*

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

- **#3**: feat(fpga): add synthesizable FPGA host-link partner gateware (DDR +90 deg capture, 64-word Hamming SECDED framing, SDR fallback) verified against pt_host_link.sv

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#18**: bringup: sim_rtl.py RTL back-end fails to build the tb_bringup bench (declaration after use, drifted port widths)

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#21**: fix: declare bring-up bench signals before use, ATB bus at PT_ATB_W

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

_None._

## Proposed

Issues carrying `loom:curated`.

- **#3**: feat(fpga): add synthesizable FPGA host-link partner gateware (DDR +90 deg capture, 64-word Hamming SECDED framing, SDR fallback) verified against pt_host_link.sv *(curated)*
- **#9**: pt_lock2: hold LK statically through HOLD (or prove hot-corner retention) before publishing the V12 pll_ring ECO *(curated)* *(held)*
- **#18**: bringup: sim_rtl.py RTL back-end fails to build the tb_bringup bench (declaration after use, drifted port widths) *(curated)*

## Proposed (Architect / Hermit)

_None._

## Epics

_None._

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 0 |
| Very important | 1 |
| Important | 1 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 1 |
| In Progress (`loom:building`) | 1 |
| Held, no other bucket | 1 |
| PRs awaiting review | 1 |
| Approved PRs awaiting merge | 0 |
| Curated | 3 |
| Architect / Hermit proposals | 0 |
| Active epics | 0 |
<!-- guide:plan-body:end -->
