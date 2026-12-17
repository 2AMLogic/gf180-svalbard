# V14 `pt_rf` Independent Clean-Room Second-Person Final-Layout Verification

Clean-room independent second-person verification package for **`pt_rf-v14`** (`pll_ring_v14_rf` static-latched `LOCK` + `pt_vfloor` r2 zero-undershoot `VFG` upgrade in `pll_cdr`, and pre-drawn `M2..M5 + V2..V4` low-impedance RF power trunks on `RAIL_rf_rx`, `RAIL_rf_tx`, and `VSS__HK235..238` inside `pt_direct_land` & `pt_island_bar`; `CNV-09` `pt_bbfilter_{i,q}`, V11 `pt_rxmix_{i,q}`, `pt_lna`, `pt_rfdriver`, `pt_pll_ring_core` `pll_tx`, ADCs/DACs, pads, digital core, and NW `wafer.space` v2 / SE `DeepAI` corner art preserved untouched at `0 DBU` from `pt_rf-v12`).

Every audit, 3D finite-volume resistance/EM extraction, Magic `8.3.678` post-layout RCX netlist, and `ngspice-47` (`bsim4` + `cap_nmos_06v0 m=`) A/B SPICE simulation in this package was built cleanly from scratch against the frozen post-ECO `pt_rf-v14` chip GDS streams with zero script, netlist, or solver reuse from the primary `v14-pll-ring` or `v14-predrawn-trunks` worktrees.

See [`SUMMARY.md`](SUMMARY.md) for the complete executive sign-off report and full A/B verification tables across `pt_rf-v14`, `pt_rf-v12`, and `pt_rf-v11`. All files in this directory are covered by [`SHA256SUMS`](SHA256SUMS) (`shasum -a 256 -c SHA256SUMS`).

---

## 1. Frozen Chip GDS Streams & Reference Digests (`rf_v14_chip_gds_audit.json`)

| Stream | Path / Role | SHA-256 |
|---|---|---|
| **`pt_rf-v14` Filled (Post-ECO, Post-Art Final)** | `pt_rf-v14/pt_chip_top.gds` (`FILLED_SHA`) | `36467d2bfd755b690744032375860d232cf9583343177e1b714a2256995e69ef` |
| `pt_rf-v14` Filled (Post-ECO, Pre-Art) | Pre-corner-art filled stream (`PRE_ART_FILLED_SHA`) | `f7138225e7142e38314e99431033c18d09d839ba3730d6ead3bd19d3b7082e08` |
| **`pt_rf-v14` Unfilled (Post-ECO Final)** | `pt_rf_v14_unfilled/chip/pt_chip_top.gds` (`UNFILLED_SHA`) | `5b72c9cb379936a4aa27fd344b6d62dbc8a9ef233a6b2405a08905fdaefee7e8` |
| `pll_ring_v14_rf.gds` (Post-ECO Macro Reference) | Standalone RF-channel-cleared V14 `pt_pll_ring` (`0` XOR) | `f244bb8373b59b2b9e02eacbd7049af010237c6cd5b9679aeb1da0b84e0f67e0` |
| `pt_rf-v12` Filled (Baseline) | `pt_rf-v12/pt_chip_top.gds` (`G803SVRF` baseline) | `ba307cffe39b40f5cf56d7d08beb63613fa2596aac1815b7d46bee99e5340a73` |
| `pt_rf-v12` Unfilled (Baseline) | `pt_rf_v12_cnv09_unfilled/chip/pt_chip_top.gds` | `841d0635dd8799a1898252620b9751a77b76e8351de4723143d44a43d9f2bab8` |
| `pt_rf-v11` Unfilled (Baseline) | `pt_rf_v11_unfilled.gds` | `1ba20e2d37bfd8088f9a03a974ebfc84a730ddf175f35648cacd3d5185ff46a7` |
| `bbfilter_i.gds` / `bbfilter_q.gds` (`CNV-09`) | Published `CNV-09` macros (`0` XOR in `pt_rf-v14`) | `157c104431f9ba221012f63616a532f409d84ac1ccee8f9e592ae0f39e514d31` / `6a613b53ea113cadd7ee4345bae5b90021203bde9cf08554b110f5d56be99bd3` |

---

## 2. Release Verification Headline Summary

1. **Full-Chip `pya.LayoutDiff(0, 0)` & `0 DBU` XOR Audit (`rf_v14_chip_gds_audit.json` — `PASS`):**
   - Across all `78` direct children of `pt_chip_top`, **only** `['pt_direct_land', 'pt_island_bar', 'pt_pll_ring']` changed vs `pt_rf-v12` (`841d0635...`); the remaining `75` top child cells and masked full-chip `LayoutDiff(0, 0)` have **`0` differences (`0 DBU`)**.
   - `pt_direct_land` (`6,637` added BEOL polygons on `V3/V4/M3/M4/M5`) and `pt_island_bar` (`695,450` added BEOL polygons on `M2/V2/V3/V4/M3/M4/M5`) are strictly additive BEOL (`0` FEOL XOR polygons, `0.0 um²` removed area).
   - `pt_pll_ring` matches `pll_ring_v14_rf.gds` (`f244bb83...`) at `0 DBU` (`0` XOR polygons) with `0 DBU` `dt=10` pin parity vs `pt_rf-v12`, and differs from pre-ECO `pt_rf-v14` (`e44f0f1d...` / `7a45d186...`) solely by the `7`-polygon `pt_lock2w` internal M5/V4/M4 jumper shift (`> 6.55 um` clearance to `pt_rf`'s over-macro `VSS` M5 strap; full-chip `LVS GATE PASS: 0 finding(s)`).
   - Final post-art filled `pt_rf-v14` (`36467d2b...`) vs post-ECO unfilled `pt_rf-v14` (`5b72c9cb...`) has **`0` XOR polygons (`0 DBU²`)** across all `21` RF/PLL/converter/trunk cells and `0 DBU` full-die active-layer (`dt != 4`) parity outside the NW `wafer.space` v2 and SE `DeepAI` corner-art pockets (which match filled `pt_rf-v12` `ba307cff...` at **`0` XOR polygons**).

2. **Direct Post-ECO Chip RCX & `pt_pll_ring` `1,000 s` Static-`LOCK` + `640 MHz` RF Multi-Corner A/B (`chip_extracted_rcx/`, `pll_ring_v14_rf_640mhz_and_static_lock_audit.json` — `PASS`):**
   - Extracted directly from post-ECO `pt_chip_top.gds` (`5b72c9cb...`) via `Magic 8.3.678` (`docker.io/hpretl/iic-osic-tools@sha256:89641950...`) + `rcext.fixcap` (`max_cap_rel_err <= 3.4e-6`; `v14_chip_pt_pll_ring.rc.spice.gz` `b189d78b...`, `846` devices, `7,803` parasitic resistors, `dn_atb_vctrl_ff = 4.7101 fF` vs `7.6784 fF` in `v12`).
   - **`0 -> 1,000.0 s` (`10x` beyond `100 s`) Carved Chip-Extracted `pt_lock2` R+C Static Retention at `85 °C` & `110 °C`:** **`0.000001 V` (`1 uV`) maximum droop over `1,000.0 s`** across `SS/3.15V/85C`, `TT/3.30V/85C`, `SS/3.15V/110C`, `TT/3.30V/110C`, and `FF/3.35V/110C` (vs staged V12 unlatched `pt_lock2` collapsing to `0.000 V` in **`86.56 ms`** at `TT/110C`, **`247.56 ms`** at `TT/85C`, **`469.20 ms`** at `SS/110C`, **`1.610 s`** at `SS/85C`, and V11/V12 chip `pt_pll_ring` collapsing in **`1.0 us`**). All `7` `1,000.0 s` negative controls (`EN=0`, cold `HOLD=1`, cycle-slip + `HOLD=1`, and post-`1,000 s` `EN -> 0` reset) pass cleanly (`0.000 V`).
   - **Full `846`-Device Oscillating `v14_chip_pt_pll_ring.rc` Closed-Loop Lock + Live `HOLD=1` Handover (`85 °C` & `110 °C`):** Acquires closed-loop `640 MHz` (`40 MHz x 16`) and `600 MHz` (`37.5 MHz x 16`) lock and sustains `LOCK = 2.93–3.10 V` through live `HOLD=1` handover across `TT/85C`, `SS/85C` (`642.22 MHz`), `TT/110C` (`640` & `600 MHz`), `SS/110C` (`602.66 MHz`), and `FF/110C` (`639.91 MHz`) with **`0.000000–0.000491 V` DC droop** (`VFG_min >= -0.143 V`), while all `6` oscillating negative controls hold `LOCK = 0` (`end <= 0.025 V`).
   - **`640 MHz` RF `pll_cdr` Multi-Block Board Cold-Start & Warm-Restart (`4` Corners x `2` Modes A/B):** `v14_chip` achieves `PH0 = 640.22–642.43 MHz`, `CONV_CLK_C = 39.990–40.176 MHz`, exact `div = [16, 16, 16]` throughout, `0` VCO pauses, **`0.000 mV` `VFG` undershoot** on `TT/3.30V/27C`, `SS/3.15V/85C`, and `FF/3.45V/-10C` (`+134` to `+152 mV` floor; `-135.4 mV` capacitive dip on `FF/3.35V/85C` vs **`-625.7 mV`** forward-biased substrate diode injection on `v12_chip`), and **`100.0%` single-rise sustained `LOCK`** (`0` falls) vs `0.0%` (`TT/27C`) or `12.5–47.1%` chattering `LOCK` (`FF/85C`, `FF/-10C`) on `v12_chip`.

3. **3D Physical Sheet+Via Power Trunks Resistance, IR-Drop & `110 °C` Continuous DC EM (`rf_v14_trunks_ir_drop_and_dc_em_audit.json` — `PASS`):**
   - `RAIL_rf_rx` (`46.128 mA` rated `1.2x 85 °C` load): load-weighted trunk **`R_eff = 0.459 Ohm` (`nom_tlef`) / `0.591 Ohm` (`max_tlef`)** (`< 1.5 Ohm`), collapsing individual 3D macro `VDD` pin resistances from **`77.52–114.89 / 99.84–143.44 Ohm` (`v12`) -> `0.434–2.180 / 0.588–2.828 Ohm` (`v14`)** and cutting `max_tlef` rated IR drop from unphysical `2,977–3,738 mV` (`v12`) -> **`11.5–35.9 mV` (`v14`)**.
   - `VSS__HK235..238` (`rxmix_{i,q}.VSS`, `bbfilter_{i,q}.VSS`): load-weighted **`R_eff = 0.053 Ohm` (`nom_tlef`) / `0.084 Ohm` (`max_tlef`)** (`< 0.64 Ohm`), collapsing `VSS_rxi` (`HK235`) from **`76.79 / 127.93 Ohm` -> `0.429 / 0.538 Ohm`** and `VSS_rxq` (`HK236`) from **`31.67 / 56.20 Ohm` -> `0.657 / 1.083 Ohm`**.
   - `RAIL_rf_tx` (`107.566 mA` rated `1.2x 85 °C` load): collapses `VDD_lo_txbuf`, `VDD_rfdriver`, `VDD_txmix_{i,q}`, and `VDD_txsum` from **`4.71–127.43 / 5.91–177.25 Ohm` (`387–769 mV` `max_tlef` drop in `v12`) -> `0.124–0.827 / 0.168–1.207 Ohm` (`12.3–18.8 mV` `max_tlef` drop in `v14`)**.
   - `110 °C` Continuous DC EM (`DRM 14.2` `0.28 mA/cut` & `0.40 mA/cut` via limits + sheet current density): worst via utilization **`0.5899x <= 1.0x`** (`0.4129x` vs `0.40 mA/cut`), worst metal `p99` utilization **`0.5809x <= 1.0x`** across all strapped rails and vias.

4. **End-to-End `CNV-09` `R3` & Monolithic `110k`-Element `R5` SPICE Reruns on Physical 3D Chip Rails (`final_chip_rf_v14_r3_r5_second_person_rerun.json` — `PASS`):**
   - **`CNV-09` `R3` `(1,1)` Internal `DAC -> pt_bbfilter_{i,q} -> 10-bit SAR ADCs` Loopback (`31` transient runs):** `pt_rf-v14` passes `r5_score.compare` with **`0` failures (`[]`)** across `TT/3.30V/27C` (`nom_tlef` & `max_tlef`, `40 MS/s`), `FF/3.35V/85C` (`max_tlef`, `40 MS/s`), and `SS/3.15V/85C` (`max_tlef`, spec `20 MS/s`), eliminating the **`6` `r5_score.compare` I/Q phase-skew failures** suffered by `pt_rf-v12` under `max_tlef` at both `TT/3.30V/27C` (`40 MS/s`) and `SS/3.15V/85C` (`20 MS/s`) due to `v12`'s asymmetric `134.6 vs 99.8 Ohm` unstrapped `RAIL_rf_rx` drop (while `pt_rf-v11` dead control remains `< 2.0 mVpk` at `[1.92, 1.61] mV`).
   - **Monolithic `R5` RX Chain (`LNA -> pt_rxmix_{i,q} -> pt_bbfilter_{i,q} -> 10-bit SAR ADCs` clocked by `v14_chip_pt_pll_ring` on 3D `RAIL_rf_rx` + `VSS__HK235..238`, `12` transient runs):**
     - `nom_tlef` (`TT/3.30V/27C`): `pt_rf-v14` restores local macro headroom from `1.775–2.023 V` (`v12`, `23.07 mA` starved rail) -> **`3.249–3.270 V` (`v14`, `37.19 mA`)**, recovering `RF -> ADC_pin` conversion gain from `0.048 / 0.065 V/V` (`1.36 / 1.85 mV`, `code = null`, `12` `r5_score` failures in `v12`) -> **`4.662 / 4.938 V/V` (`131.73 / 139.54 mV`, `82.28 / 85.72 LSB`, `2,911.8 / 3,033.8 LSB/V`, `0` `r5_score` failures in `v14`)**!
     - `max_tlef` (`TT/3.30V/27C`): `pt_rf-v14` restores local macro headroom from `1.629–1.873 V` (`v12`, `20.10 mA` starved rail) -> **`3.239–3.267 V` (`v14`, `37.17 mA`)**, recovering `RF -> ADC_pin` conversion gain **`158x` (`+44.0 dB`)** from `0.030 / 0.039 V/V` (`0.84 / 1.10 mV`, `code = null`, `14` `r5_score` failures in `v12`) -> **`4.678 / 4.942 V/V` (`132.19 / 139.65 mV`, `78.25 / 85.07 LSB`, `2,769.2 / 3,010.5 LSB/V`, `0` `r5_score` failures in `v14`)**!

---

## 3. File Inventory

| File | Description |
|---|---|
| `SUMMARY.md` | Full executive verification report and complete A/B comparison tables (`pt_rf-v14` vs `pt_rf-v12` & `pt_rf-v11`). |
| `rf_v14_chip_gds_audit.json` | Full-chip `pya.LayoutDiff(0, 0)` & `0 DBU` XOR audit across `pt_rf-v14` (post-ECO filled `36467d2b...` & unfilled `5b72c9cb...`, pre-ECO `e44f0f1d...`/`7a45d186...`), `pt_rf-v12` (`ba307cff...`/`841d0635...`), `pt_rf-v11` (`1ba20e2d...`), `pll_ring_v14_rf.gds` (`f244bb83...`), and `CNV-09` `bbfilter_{i,q}.gds`. |
| `chip_extracted_rcx/extraction_manifest.json` | Provenance manifest for deterministic `Magic 8.3.678` (`iic-osic-tools@sha256:89641950...`) + `rcext.fixcap` post-ECO chip extractions and `40 MHz` `CONV_CLK_C` waveforms. |
| `chip_extracted_rcx/*.gz` | `7` deterministic `.spice.gz` post-layout netlists (`v14_chip_pt_pll_ring.{conly,rc}`, `v12_chip_pt_pll_ring.rc`, `v14_chip_pt_bbfilter_{i,q}.rc`, `v14_chip_pt_rxmix_{i,q}.rc`) + `2` extracted `TT` `40 MHz` `CONV_CLK_C` PWL traces (`v14` & `v12`). |
| `pll_ring_v14_rf_640mhz_and_static_lock_audit.json` | `22`-run `0..1,000.0 s` carved `pt_lock2` R+C `85 °C`/`110 °C` static-latch retention & neg-control suite + `12`-run full-846-device oscillating `pt_pll_ring.rc` live `HOLD=1` handover & neg-control suite + `16`-run 4-corner `640 MHz` RF `pll_cdr` cold-start & warm-restart A/B suite. |
| `rf_v14_trunks_ir_drop_and_dc_em_audit.json` | Clean-room 3D finite-volume sheet+via resistance, branch current, macro pin IR-drop, and `110 °C` continuous DC EM (`DRM 14.2`) audit of `RAIL_rf_rx`, `RAIL_rf_tx`, and `VSS__HK235..238` (`pt_rf-v14` vs `pt_rf-v12`). |
| `final_chip_rf_v14_r3_r5_second_person_rerun.json` | `31`-run multi-corner `CNV-09` `R3` `(1,1)` loopback A/B (`pt_rf-v14` vs `pt_rf-v12` vs `pt_rf-v11`) + `12`-run monolithic `110k`-element `R5` RX chain A/B (`pt_rf-v14` vs `pt_rf-v12`) on physical 3D chip rails clocked by chip-extracted `pt_pll_ring`. |
| `scripts/run_*.py` | Clean-room reproducible Python audit, Magic RCX extraction, 3D finite-volume trunk solver, and SPICE verification scripts. |
| `SHA256SUMS` | SHA-256 checksums over every file in `docs/reviews/evidence/v14_rf_verification/`. |

---

## 4. Quick Verification

```sh
(cd docs/reviews/evidence/v14_rf_verification && shasum -a 256 -c SHA256SUMS)
```
