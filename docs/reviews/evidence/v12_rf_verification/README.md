# V12 `pt_rf` Gap Closure & Independent Second-Person Final-Layout Verification

Independent second-person verification package closing the four pre-release review items on `pt_rf-v12` (`Gap 1` approved-container DRC, `Gap 2` RF supply budget / physical rail IR drop / `110 C` DC EM, `Gap 3` `85 C` & LO-muted `pt_rxmix_lorst` verification, and `Item 4` direct chip-level extraction + Magic `8.3.678` R+C A/B rerun of monolithic `R5` and `CNV-09` `R3`), plus verification of the resulting **`CNV-09`-only `pt_rf-v12`** release configuration (`pt_bbfilter_{i,q}` swapped, V11 `pt_rxmix_{i,q}` and V11 `pt_pll_ring` preserved at `0 DBU`).

All files in this directory are covered by [`SHA256SUMS`](SHA256SUMS) (`shasum -a 256 -c SHA256SUMS`).

---

## 1. Release Disposition Summary

1. **`pt_bbfilter_i` & `pt_bbfilter_q` (`CNV-09` `R3` loopback fix) — PASS / APPROVED FOR `pt_rf-v12`:**
   - `0` DRC violations in all approved pinned containers (`iic-osic-tools@sha256:89641950...` KLayout main, KLayout antenna, Magic `8.3.678`; `wafer-space/gf180mcu-precheck:1.8.3` `@sha256:c1ad92b9...` KLayout main & antenna; `signoff/env.sh` `PDK_LIVE` `792ef67`).
   - `0 DBU` pin (`*/10`), `Metal4` (`46/0`), `Metal5` (`81/0`), and top-wiring parity against `pt_rf-v11` (`cnv09_only_chip_gds_audit.json`, verified directly on `pt_rf_v12_cnv09_unfilled/chip/pt_chip_top.gds` `sha256: 841d0635dd8799a1898252620b9751a77b76e8351de4723143d44a43d9f2bab8`).
   - `+0.00002 mA` (`20 nA`) maximum `|I_VDD(V12) - I_VDD(V11)|` delta across `{TT/3.30V/27C, SS/3.15V/85C, FF/3.35V/85C}` and `{en=0, (1,1), (1,0), (0,0)}`, `0` DC EM regressions vs `pt_rf-v11`, and full `0..400 ns` `R3` `(1,1)` `DAC -> chip-extracted pt_bbfilter_{i,q} -> 10-bit SAR ADCs` loopback passing `r5_score.compare` (`0` failures: `132.43 / 162.44 LSB` `+96.80 deg` `plus`, `131.77 / 161.40 LSB` `-83.92 deg` `minus`, `1.00 / 0.00 LSB` `mute` vs dead `2.24 / 1.95 mVpk` on `pt_rf-v11`) on the actual as-routed `RAIL_rf_rx` + `VSS__HK237/238` network (`cnv09_only_as_routed_rail_r3.json`).
2. **`pt_rxmix_i` & `pt_rxmix_q` (`LO-05` `pt_rxmix_lorst`) — HELD BACK FROM `pt_rf-v12` (DEFERRED TO `v14` WITH DRAWN `RAIL_rf_rx` + `VSS` TRUNKS):**
   - Passes Gap 1 DRC (`0` violations) and passes nominal `TT / 3.30 V / 27 C` ideal-supply monolithic `R5` (`3,840/3,840 -> 0/3,840` switch misses, `121.2–126.9 LSB` codes).
   - **Fails Gap 2 (Supply Budget, As-Routed `RAIL_rf_rx` IR Drop, and DC EM):**
     * Active `2.40 GHz` current of `2x pt_rxmix` increases from `6.12 mA` (V11) to `46.67 mA` (`+40.54 mA` at `TT/3.30V/27C`; `55.80 mA` / `+49.54 mA` at `FF/3.35V/85C`; muted quiescent increase is `+27.15 mA` at `hi_bias=0` / `+16.20 mA` net bench delta in `PR #10` where `lo_txbuf` stopped toggling).
     * Pushes `RAIL_rf_rx` active current from `38.16 mA` to `78.71 mA` TT (`90.16 mA` FF85), exceeding `isw_rf_rx`'s `55.0 mA` design rating and pushing `DXa` whole-chip `PWR-DIG` current from `393.7 mA` to `434.2 mA` TT (`443.2 mA` FF85) over the `430.0 mA` `PWR-MODE-CEIL`.
     * Physical trace of `routed.def.gz` (`1a3db829...` compressed / `7de6a920...` uncompressed) and `pt_chip_top.gds` shows `island_trunks.py` left `TRUNK_M4 = {}` (`0.0 um2` on `RAIL_rf_rx` in `pt_pdn`): `RAIL_rf_rx` is a `1.000 um` `NONDEFAULTRULE WIDE` route with `R_eff(VISL -> rxmix_i.VDD) = 117.06 ohm` nom / `145.97 ohm` max (`33.39 / 43.48 ohm` shared `346 um` `1.00 um` M4 neck), while `VSS__HK235` (`rxmix_i.VSS`) is `77.97 ohm` nom / `129.30 ohm` max (`108.64 um` of `0.23 um` `Metal1`) and `VSS__HK236` (`rxmix_q.VSS`) is `31.89 ohm` nom / `56.45 ohm` max (`42.00 um` of `0.23 um` `Metal1`).
     * Under the as-routed `RAIL_rf_rx` + `VSS__HK235/236` network in `front.py`, even at `TT / 3.30 V / 27 C` (`nom_tlef`), `rxmix_i` local headroom collapses to `1.460 V` (`1,840.4 mV` IR drop), causing `1,920 / 1,920` switch misses and `0.001 / 0.002 V/V` conversion gain; even on a `5.0 ohm` target strapped rail (`181 mV` drop -> `2.969 V` headroom), `SS / 3.15 V / 32 C` fails `1,196 / 1,920` switch checks. Both `110 C` continuous EM (`0.40 mA/cut` = `1.60 mA` via-only / `2.50 mA` joint; DRM 14.2 `0.28 mA/cut` = `2.02 mA` joint; `0.23 mA` on `0.23 um` M1) and `k2_hookir` x10 short-life bench EM (`4.81 mA` on `0.23 um` M1 vs `27.86 mA` FF85 = `5.79x` overload) are exceeded.
   - **Fails Gap 3 (`85 C` Corner & LO-Muted Latch):**
     * Even with ideal `0 ohm` supply (`3.150 V`), at `SS / 3.15 V / 85 C` `pt_rxmix_lorst` fails `3,734 / 3,840` switch checks in `front.py` (`Vgs_off = +1.441 V`, gain `0.75–1.52 V/V`) and `654 / 768` (`cml3`) to `768 / 768` (`int2`) in `txbuf_r6`; at `SS / 3.50 V / 85 C`, switch turn-on collapses (`Vgs_on = -0.881 V`, gain `0.12–0.73 V/V`).
     * In `lo_en = 0` (`lo_ext = 0, lo_int = 0`) steady DC mute at `SS / 3.15 V / 85 C` (`0.0 mV` kick), `pt_rxmix_lorst` latches passive mixer gates permanently high at `3.1455 V` (`Vgs = +1.5963 V > 0.50 V`, continuous switch conduction).

---

## 2. File Inventory

| File | Description |
|---|---|
| `approved_tool_drc.json` | Gap 1 DRC results across `docker.io/hpretl/iic-osic-tools@sha256:89641950...` (`KLayout 0.30.9`, `Magic 8.3.678`), `ghcr.io/wafer-space/gf180mcu-precheck@sha256:c1ad92b9...` (`1.8.3`, `KLayout 0.30.14`), and `signoff/env.sh` `PDK_LIVE` (`792ef67`), including seeded `0.10 x 0.10 um` `Metal1` negative controls. |
| `rf_supply_budget_and_ir_drop.json` | Gap 2 5-corner (+ `SS/32C`) `I_VDD` matrix, 5-corner `isw_rf.pexrc.spice` vs `isw_rf.spice` `R_on`, physical `RAIL_rf_rx` + `VSS__HK235/236` extraction, `110 C` DC EM (`0.40 mA/cut`, `0.28 mA/cut`, `5.6 mA/cut`), and 12-case post-RCX `front.py` IR-drop SPICE matrix. |
| `lorst_85c_and_mute.json` | Gap 3 `85 C` post-RCX `txbuf_r6` (20 cases), `front.py` `85 C` (12 cases), and LO-muted stability + `5 mV` differential transient kick suite (27 cases). |
| `final_chip_second_person_rerun.json` | Item 4 direct KLayout `0 DBU` cell extraction audit on 4-macro `pt_rf-v12` (`e06e3474...`) vs `pt_rf-v11` (`d18467c6...`), fresh Magic `8.3.678` R+C manifest, 12-case monolithic `R5` A/B (`long16` V11 `pt_pll_ring` clock + `ideal` `40.00 MS/s` clock), and 36-case AC + 13-case transient `CNV-09` `R3` A/B. |
| `cnv09_only_chip_gds_audit.json` | Independent KLayout `0 DBU` cell & top-wiring audit of realigned 2-macro `CNV-09`-only `pt_rf-v12` (`841d0635...`) vs `pt_rf-v11` (`d18467c6...`) and published `bbfilter_{i,q}.gds`. |
| `cnv09_only_as_routed_rail_r3.json` | `CNV-09`-only `pt_rf-v12` verification on the as-routed `RAIL_rf_rx` + `VSS__HK237/238` physical supply network (`+0.00002 mA` max `I_VDD` delta, `0` DC EM regressions, 16-case multi-corner `0..400 ns` `R3` loopback). |
| `chip_extracted_rcx/*.spice.gz` | 10 deterministic gzipped SPICE netlists extracted directly from `pt_rf-v11` and `pt_rf-v12` `pt_chip_top.gds` via `Magic 8.3.678` (`iic-osic-tools@sha256:89641950...`) + `rcext.fixcap`, plus `extraction_manifest.json`. |
| `scripts/run_*.py` | Reproducible Python verification scripts generating each evidence JSON above. |
