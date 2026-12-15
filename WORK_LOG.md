# Work Log

Chronological record of merged PRs and closed issues, maintained by the Guide role.

<!-- Maintained automatically by the Guide triage agent. Entries are grouped by date, newest first. -->

## Archives

_None yet._

## Entries

### 2026-12-15

- **PR #19**: fix(bringup): guard ATB1 VREG_TX on conv and pll island power
- **PR #16**: feat(v11/closure): V11 TIM-04 1500/1560ns SPICE archives, 808/808 schematic LVS, K5 diode-input hardening & v9+ release tooling
- **PR #13**: feat(v13/chip_art): vendor NW wafer_space_v2_171 + SE deepai_166 corner artwork and V13 stager
- **PR #10**: feat(v12/rf_rx): drop-in pt_rxmix_{i,q} LO restorer (LO-05) and pt_bbfilter_{i,q} R3 loopback (CNV-09)
- **Issue #17** (closed): bringup: enforce conv and pll island-power guardrails on ATB1 VREG_TX reads (code 37 on pt_rf, code 6 on pt_wired)
- **PR #7**: feat(v12/pll_ring): drop-in pt_vfloor r2 + pt_lock2 GDS ECO with 100% sustained LOCK across FF/TT/SS
- **PR #8**: docs(reviews): publish Svalbard V11 manufacturing review and V12 report
- **PR #6**: feat: add v11/v12 bring-up sequencer, guardrails and CDR calibration
- **PR #5**: feat: add DC electromigration and whole-die well-tap auditors
- **PR #1**: chore(loom): Install Loom 0.20.138 and Repo Skills v0.29.15
- **Issue #2** (closed): feat(bringup): add V11/V12 silicon bring-up sequencer, B54 256-SCLK interlock, safe CM-1 fallback, and 8-sampler D/E offset calibration
- **Issue #4** (closed): feat(assurance): add GF180MCU 110 C DC electromigration (0.40 mA/cut) and whole-die merged NWELL/DNWELL/Iso-LVPWELL tap auditor
