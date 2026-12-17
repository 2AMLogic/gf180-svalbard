# gf180-svalbard — agent instructions

`2AMLogic/gf180-svalbard` is a fork of
[`deepai-org/svalbard`](https://github.com/deepai-org/svalbard): two GF180MCU
mixed-signal programmable transceiver chips targeting full `1x1` wafer.space
Run 3 chip-on-board (COB) slots (`3,932 × 5,122 µm` die, 74-wire bond frame;
GDS due **2026-12-16**):

- **`pt_rf`** — `2.4–2.5 GHz` I/Q radio transceiver (LNA, passive I/Q mixers,
  shared I/Q baseband filter, dual SAR ADCs, dual DACs, upmixers, RF driver,
  quadrature LC VCO + integer-N PLL, external quadrature LO fallback).
- **`pt_wired`** — `0.48–3.24 Gb/s` multi-rate serial transceiver + USB 2.0
  (programmable termination, CTLE, slicer, CDR, serializer, wired/TMDS driver,
  USB 2.0 HS/FS/LS pads and line driver).

Start at [`projects/programmable_transceiver_platform/README.md`](projects/programmable_transceiver_platform/README.md)
and [`projects/programmable_transceiver_platform/spec/v11-status.md`](projects/programmable_transceiver_platform/spec/v11-status.md).

## Repo rules

- **Upstream owns the architecture and `README.md`.** The upstream remote is
  `https://github.com/deepai-org/svalbard.git` (`upstream`). Keep changes
  focused, verified, and cleanly patchable back to upstream: do not reformat,
  rename, or reorganize unrelated upstream files, and keep 2AM-only operating
  notes in `CLAUDE.md` or under `docs/2am/`, with one exception. Guide may
  maintain `WORK_LOG.md` and `WORK_PLAN.md` at the repo root as Loom-managed,
  2AM-only artifacts. Guide writes to those fixed paths, and the Judge and
  Champion docs-only allowlists name them explicitly. Guide must not edit the
  upstream-owned root `README.md`. Judge must reject any docs PR that edits it.
- **Tape-out discipline (`v11` review and `v12` closure).** Every candidate
  change must preserve or improve both chips' full signoff baseline
  (`gf180mcu-precheck`, LVS, antenna, Magic/KLayout DRC, fill, `chip_smoke`,
  and chip-killer suite `K1–K11`) with negative controls intact. Prefer
  surgical, footprint-compatible macro ECOs (`scratch/v11/ring/tools/chipswap.py`)
  and verified circuit/RTL fixes over unverified full-chip reroutes that risk
  slipping the shuttle deadline.
- **No claim without simulation or layout evidence.** Every circuit, timing, or
  signoff claim requires a reproducible deck/script, a negative control, and
  recorded artifacts. Never relax an erratum or risk-register row without
  measured simulation/extraction proof.
- **Spec governance (admission step 3b: not applicable).** Design specifications
  under `projects/programmable_transceiver_platform/spec/` and `MANDATE.md` are
  owned by upstream `deepai-org/svalbard`; 2AM's central two-key spec
  ratification (`2am/ratification`) does not apply to upstream-owned specs.
- **Merge commits only.** Never squash-merge or rebase-merge a PR (`2AMLogic/2am`
  `docs/git-workflow.md`).
- **Public repository (invention firewall).** This repo is `visibility: public`,
  so the invention firewall applies (`2AMLogic/2am` `CLAUDE.md`): never read,
  open, or bring material from `notebook` or `corporate` into a session working
  here.
- **Heavy full-die jobs.** Bound local thread/process concurrency and offload
  multi-hour full-die DRC/LVS/precheck runs to batch compute rather than
  saturating attended operator Macs.

<!-- BEGIN LOOM ORCHESTRATION -->
This repository uses [Loom](https://github.com/2AMLogic/loom) for AI-powered development orchestration — see the Loom repository for the full guide (roles, labels, worktrees, configuration). When installed, Loom also writes a locally-substituted copy of that guide to `.loom/CLAUDE.md`.

Work is coordinated through `loom:` labels on issues and pull requests, and the same roles run either under `loom-daemon` or by hand in an attended session — daemon mode is optional. Create the labels once with `.loom/scripts/sync-labels.sh` (an install ships `.github/labels.yml` but does not create the labels on the forge). A pull request ready for review carries `loom:review-requested`; Judge reviews it and applies `loom:pr` (approved) or `loom:changes-requested`; Doctor fixes a `loom:changes-requested` pull request and returns it to `loom:review-requested`. Only a `loom:pr` pull request gets merged, and always via this repo's merge script (`.loom/scripts/merge-pr.sh`) — never a raw forge merge command such as `gh pr merge`. Full state machine: `.loom/docs/label-state-machine.md`.
<!-- END LOOM ORCHESTRATION -->

<!-- BEGIN REPO-SKILLS -->
This repository has [Repo Skills](https://github.com/2AMLogic/repo) v0.29.20 installed —
general repository hygiene and environment commands invoked as `/repo:<command>`. Run
`/repo:help` for the command list, or see `.claude/skills/repo/SKILL.md` for the full
guide. Hygiene commands apply safe, reversible fixes by default and report each
change; run with `--ask` to review first, and `--prune` to allow irreversible
removals. Managed by `install.sh` — edit outside the markers only.
<!-- END REPO-SKILLS -->
