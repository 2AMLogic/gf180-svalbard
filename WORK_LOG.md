# Work Log

Chronological record of merged PRs and closed issues, maintained by the Guide role.

<!-- Maintained automatically by the Guide triage agent. Entries are grouped by date, newest first. -->

## Archives

_None yet._

## Entries

### 2026-12-17

- **PR #40**: feat(v14-rf): pt_rf-v14 5-gate release signoff, 2nd-person verification & final Svalbard engineering report
- **PR #39**: Bump Repo Skills 0.29.15 -> 0.29.20
- **PR #38**: feat(v14-wired): pt_wired-v14 5-gate release signoff & 2nd-person final-layout verification
- **PR #32**: docs(v14-rf-rxmix): archive deferred low-power pt_rxmix_{i,q}_v14 candidate & post-RCX evidence
- **PR #36**: fix(bringup): refuse analog ring lock on V11 and V12 silicon
- **PR #34**: feat(v14): deterministic pre-drawn top-level power and WTX-08 trunks (pt_rf-v14 & pt_wired-v14)
- **PR #31**: feat(v14-ring): static-latched pt_pll_ring ECO (pll_ring_v14.gds) + multi-corner R+C signoff
- **PR #14**: feat(v13/wired_rx): drop-in pt_slicer layout, dual LVS, R+C, and 2,092b/10,000b PRBS7 evidence
- **PR #35**: release(pt_rf-v12): CNV-09 calibration loopback 5-gate signoff & release closure
- **Issue #9** (closed): pt_lock2: hold LK statically through HOLD (or prove hot-corner retention) before publishing the V12 pll_ring ECO

### 2026-12-16

- **PR #33**: docs(evidence): independent second-person final-chip verification for pt_wired-v13
- **PR #29**: docs: clarify Guide and Judge rules for root documentation
- **Issue #12** (closed): Guide docs-maintenance root paths vs upstream-owned README.md (fork policy decision)
- **PR #27**: docs: refresh chip isolation audits and the RX-select port entry
- **PR #25**: fix: widen boundary bench ATB bus, expect CTLE rxselect interlock
- **PR #24**: fix(bringup): refuse island-off under a selected VREG_TX code
- **PR #15**: docs(v12/rf): Gap 1–3 pt_rxmix_lorst audit (RAIL_rf_rx IR-drop/EM catch) & CNV-09 final-layout verification
- **PR #21**: fix: declare bring-up bench signals before use, ATB bus at PT_ATB_W
- **Issue #26** (closed): bringup: committed iso_audit_top.json and the ctl_ports.txt c_rxselect_en row are stale against their generators (BRD-03, term_buffer waiver bound)
- **Issue #23** (closed): bringup: tb_top_boundary.sv declares atb0_sw/atb1_sw 2 bits short of PT_ATB_W, hiding pt_wired ATB1 leaves 59/60 from the one-hot and reset checks
- **Issue #20** (closed): bringup: refuse a standalone island-power-off that strands a selected ATB1 VREG_TX code
- **Issue #18** (closed): bringup: sim_rtl.py RTL back-end fails to build the tb_bringup bench (declaration after use, drifted port widths)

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
