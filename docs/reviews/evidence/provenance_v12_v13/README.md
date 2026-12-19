# `pt_rf-v12` & `pt_wired-v13` Provenance Regeneration & Normal-RX `RAIL_rf_rx` I/Q Skew Evidence

This directory tracks the provenance regeneration scripts and follow-up transistor-level SPICE audit supporting **`pt_rf-v12`** (`G803SVRF`, Shuttle `G803` Check `#1125`, `17/17 Passed`) and **`pt_wired-v13`** (`G803SVWR`, Shuttle `G803` Check `#1127`, `17/17 Passed`).

## 1. Committed Release Provenance Artifacts

The staged signoff provenance artifacts from the manufactured Shuttle `G803` release directories are committed directly in their respective release evidence folders and uploaded to the [`pt_rf-v12`](https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_rf-v12) and [`pt_wired-v13`](https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_wired-v13) GitHub Releases:

| Chip / Release | Artifact | Committed Path | SHA-256 |
|---|---|---|---|
| **`pt_rf-v12`** | `chip/manifest.json` | [`../v12_rf_release/chip/manifest.json`](../v12_rf_release/chip/manifest.json) | `08a7af5f8fc6f47b155a01cee02e3bfcc90b5ab14ff21777689a9dd737fd9f1e` |
| **`pt_rf-v12`** | `route/routed.def` | [`../v12_rf_release/route/routed.def`](../v12_rf_release/route/routed.def) | `7de6a92082175b10971d2442a080213d111af5d4bc71cf50f646d97c8b9d77ec` |
| **`pt_rf-v12`** | `run_meta.tar.gz` | [`../v12_rf_release/run_meta.tar.gz`](../v12_rf_release/run_meta.tar.gz) | `1d34965646ef7d32d067211cf65d8c488c06fbe43192f688dbdeffb7a716bd41` |
| **`pt_wired-v13`** | `chip/manifest.json` | [`../v13_wired_release/chip/manifest.json`](../v13_wired_release/chip/manifest.json) | `39e46ed7b81f0bf063ff2122bab75b99366f0f263972a754b8343515de8ba636` |
| **`pt_wired-v13`** | `route/routed.def` | [`../v13_wired_release/route/routed.def`](../v13_wired_release/route/routed.def) | `b0fad6a041bc3a6995842c000c44b24773fde2904c728c39f809aeb66317faa3` |
| **`pt_wired-v13`** | `run_meta.tar.gz` | [`../v13_wired_release/run_meta.tar.gz`](../v13_wired_release/run_meta.tar.gz) | `82b63ea622a45098fb30f99b650e89fc3ac002fb0ba0e9484b3a5f029269ccf0` |

## 2. Deterministic Stream & DEF Regeneration Scripts

| Script | SHA-256 | Purpose |
|---|---|---|
| [`scripts/rebuild_unfilled_from_v11.py`](scripts/rebuild_unfilled_from_v11.py) | `accdc663788e11341c4484b1c368e9934cfd0b24d46ef096fbd1010112391627` | Deterministically unfills published `pt_rf-v11` (`e13e3525…`) / `pt_wired-v11` (`bfc44723…`) `pt_chip_top.gds` (`0 DBU` verified against `v11` unfilled `d18467c6…` / `92e3b874…`) and swaps the tagged `v12`/`v13` macro GDS cell(s) in place with `gds2_write_timestamps = False`, reproducing the exact unfilled `pt_rf-v12` (`841d0635…`) and `pt_wired-v13` (`91ce0954…`) SHA-256 digests. |
| [`scripts/reconstruct_routed_def.py`](scripts/reconstruct_routed_def.py) | `c52004d3185cfd45325f9149e489e8ff32070fe38b273d3a63fd83884c265f4b` | Reconstructs `route/routed.def` (`NONDEFAULTRULES` + `+ ROUTED` wire/via trees) directly from `design.def` (`run_meta.tar.gz`), `pt_top_wiring` in `pt_chip_top.gds`, and `lef/*.lef` (`run_meta.tar.gz`). |
| [`scripts/regenerate_filled_gds.sh`](scripts/regenerate_filled_gds.sh) | `32e1770c643c6d5513db3e093277f307d7acc29dc1810584d9ee0de5efe68b57` | End-to-end regeneration pipeline chaining `rebuild_unfilled_from_v11.py`, `run_fill.sh analog 4` (`keepout.py` + `fill_wrap.rb` + `strip_fill.py` + `keepouts_check.py --fill-assert`), and `ip/stage_v13_corner_art.py` (`0 DBU` layout-identical to `ba307cff…` and `083f6b1d…`). |

## 3. Normal-RX `RAIL_rf_rx` Droop, I/Q Phase Skew & `bbfilter.trim.cut` Calibration Audit

- **Script:** [`scripts/verify_v12_normal_rx_iq_skew.py`](scripts/verify_v12_normal_rx_iq_skew.py)
- **Results:** [`v12_normal_rx_iq_skew_and_cal.json`](v12_normal_rx_iq_skew_and_cal.json) (53 transistor-level `ngspice` operating-point + `0.5..30 MHz` AC runs on the 3D physical `RAIL_rf_rx` + `VSS__HK235..238` Schur network with chip-extracted Magic `8.3.678` R+C `pt_rxmix_{i,q}`, `pt_bbfilter_{i,q}`, `pt_lna`, `isw_rf`, and `rx_baseband_routes`, cross-checked against the monolithic `110k`-element `2.4 GHz` R5 transient runs in [`../v14_rf_verification/final_chip_rf_v14_r3_r5_second_person_rerun.json`](../v14_rf_verification/final_chip_rf_v14_r3_r5_second_person_rerun.json)).

## 4. Follow-Up Engineering Q&A & Release Ledger PDF Report

- **Report PDF:** [`../../svalbard-v12-v13-followup-qa-and-release-ledger.pdf`](../../svalbard-v12-v13-followup-qa-and-release-ledger.pdf) (`sha256: 318504cee8e20a7f3086ba4aa9ec55523a917fa5e37c44d4a5c7b022c8504dcd`, 7 pages)
- **Generator:** [`scripts/build_followup_pdf.py`](scripts/build_followup_pdf.py) (builds the HTML + vector SVGs directly from [`v12_normal_rx_iq_skew_and_cal.json`](v12_normal_rx_iq_skew_and_cal.json) and renders the PDF via WeasyPrint).
