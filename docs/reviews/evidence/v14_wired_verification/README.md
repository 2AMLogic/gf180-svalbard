# V14 `pt_wired` Independent Clean-Room Second-Person Final-Layout Verification

Clean-room independent second-person verification package for **`pt_wired-v14`** (`pt_pll_ring` static-latched `LOCK` + `pt_vfloor` r2 upgrade and pre-drawn `RAIL_wired_tx` / `WTX-08` `M2..M5 + V2..V4` trunks; `pt_slicer`, `pt_cdr`, `pt_ctle`, `pt_rxselect`, `pt_ptrim`, pads, digital core, and NW/SE corner art preserved untouched at `0 DBU`), directly auditing and extracting from the final frozen `pt_wired-v14` chip GDS (`A/B` against `pt_wired-v13`) with zero script, netlist, or solver reuse from the primary builders.

All `34` artifacts and scripts in this directory are covered by [`SHA256SUMS`](SHA256SUMS) (`shasum -a 256 -c SHA256SUMS` -> `34/34 OK`).

---

## 1. Frozen Chip GDS Streams & `0 DBU` Layout Diff Audit (`wired_v14_chip_gds_audit.json`)

| Stream | Path / Role | SHA-256 |
|---|---|---|
| **`pt_wired-v14` Filled (Post-Art Final)** | `pt_wired-v14/pt_chip_top.gds` | `07da02e8caf6af659fde47a079064b4eda20b87c267c14b4368d01dbd1ca049d` |
| `pt_wired-v14` Filled (Pre-Art) | Pre-corner-art filled stream | `4da5bff196898d60a8d65474509d9650a7aa7fd64cb5a3caee58813b1c2d4176` |
| **`pt_wired-v14` Unfilled** | `pt_wired_v14_unfilled/chip/pt_chip_top.gds` | `5fc682a983236cefbd20947f1054949b8d00be5d15facd9d5763a108322946d1` |
| `pt_wired-v13` Filled (Baseline) | `pt_wired-v13/pt_chip_top.gds` | `083f6b1d5750c6a8b2ad59e4600f0d8f61e472e03ac793fd3faba081225db2a9` |
| `pt_wired-v13` Unfilled (Baseline) | `pt_wired_v13_unfilled/chip/pt_chip_top.gds` | `91ce0954b0f760fbbddbb9c80f6721cf4102296082023ff70a0c2e6b05b9e331` |
| `pll_ring_v14.gds` (Macro Reference) | Standalone V14 `pt_pll_ring` macro (`0` XOR) | `a9692f18117bc1f3fbb4a80e6ea493bef9ea57a33582df758271b4a583bc2ca2` |
| `slicer_v12.gds` (Macro Reference) | Standalone V13/V14 `pt_slicer` macro (`0` XOR) | `accaa4173fda6b9b671a2c1ff39538ecd70b9d0bd73a0d9513874ec5c5a3f10e` |

- **Unfilled (`5fc682a9...`) vs Final Post-Art Filled (`07da02e8...`) `pt_wired-v14`:** `0 DBU` (`0` XOR polygons across all layers) verified on all `10` exported macros (`pt_pll_ring`, `pt_slicer`, `pt_cdr`, `pt_ptrim`, `pt_ctle`, `pt_rxselect`, `pt_wiredtx8`, `pt_pll_ring_core`, `pt_pll_vreg2`, `isw_wired`) and all trunk cells (`pt_island_bar`, `pt_direct_land`, `pt_top_wiring`). Only dummy fill tiles and the identical NW/SE corner art macros (`gf180_chip_art__wafer_space_v2_171`, `gf180_chip_art__deepai_166`) differ outside macro keepouts.
- **`pt_wired-v14` vs `pt_wired-v13` Full-Chip `pya.LayoutDiff(0, 0)`:** Across all `2,188` cells on the die, **only** `pt_pll_ring`'s internal hierarchy (`0` XOR vs `a9692f18...`) and the pre-drawn trunk cells `pt_island_bar` + `pt_direct_land` (strictly BEOL `METAL2..METAL5 + VIA2..VIA4`; `0` FEOL diffs) changed. `pt_slicer` (`accaa417...`), `pt_cdr`, `pt_ptrim`, `pt_ctle`, `pt_rxselect`, `pt_wiredtx8`, `isw_wired`, pads, digital core, and NW/SE corner art have **`0` differences (`0 DBU`)**.

---

## 2. Clean-Room Magic `8.3.678` RCX & V14 Static-Latched `pt_pll_ring` + `pt_vfloor` r2 Audit (`pll_ring_v14_static_lock_and_vfg_audit.json`)

- **Direct Chip RCX (`chip_extracted_rcx/extraction_manifest.json`):** `13` deterministic `.spice.gz` netlists (`fullrc` `threshold=0`, `sigrc`, `conly`) extracted directly from `pt_chip_top.gds` via `docker.io/hpretl/iic-osic-tools@sha256:89641950...` (`Magic 8.3.678`) + `rcext.fixcap` (`max_rel_cap_err < 1e-3`).
- **`1,000.0 s` (`>= 100 s`) Static `LOCK` Retention at `85 °C` & `110 °C`:**
  - `85 °C`: `LOCK(10 us) = 2.950000 V`, `LOCK(100 s) = 2.950000 V`, `LOCK(1,000 s) = 2.950000 V` (`LB = 2.950000 V`, `LQB = 0.000000 V`, `LK = 2.950000 V`) -> **`0.000000 V` droop** (vs V13 unregenerated dynamic node leaking to `0.000000 V` by `10 ms`).
  - `110 °C`: `LOCK(10 us) = 2.950000 V`, `LOCK(100 s) = 2.950000 V`, `LOCK(1,000 s) = 2.950000 V` (`LB = 2.950000 V`, `LQB = 0.000000 V`, `LK = 2.949999 V`) -> **`0.000000 V` droop** (vs V13 unregenerated dynamic node leaking to `0.000000 V` by `10 ms`).
  - Full `846`-device oscillating `pt_pll_ring.rc` post-lock `HOLD=1` handover (`1,500..2,100 ns`): **`100.0%` sustained at `TT/27 °C` (`2.9300 V`)**, **`100.0%` sustained at `TT/85 °C` (`2.9291 V`)**, and **`100.0%` sustained at `TT/110 °C` (`2.9281 V`)** (`0` falls; at `SS/85 °C`, `v14_600p18_band1_ss_85c` locks cleanly at `2,007.99 ns` to `2.9284 V` while `2,000.0 ns` pre-threshold handover holds `0.0213 V` cleanly without metastability).
- **Negative Controls (Zero False Lock + Async Reset):**
  - Off-frequency `664.5 MHz` cycle-slip (`LOCK` duty = `0.0%`), cold `HOLD=1` at `27 °C` & `110 °C` (`LOCK` duty = `0.0%`, vs V13 false-locking high at `2.93 V`), cycle-slip + `HOLD=1` at `110 °C` (`stays_unlocked_0V = true`, vs V13 false-locking high), and post-lock `EN=0` async reset at `110 °C` (`clean_reset_to_0V = true`) all pass.
- **`VFG` Enable-Transient Undershoot Elimination (`pt_vfloor` r2 vs V13):**
  - Operational precharged startup (`tb.cir`): **`VFG_min = +68.07 mV` (`0.000 mV` undershoot below `0 V`)**.
  - Unforced `VCTRL = 0 V` cold start across 5 corners (`TT/27C`, `SS/85C`, `FF/-10C`, `FF/85C`, `FF/-40C`): residual `C491 = 1.7707 fF` BEOL metal coupling (`XHF.ENB -> a_9350_79612#`) produces only a `< 3 ns` capacitive dip to `-168.07 mV` (`> 445 mV` margin above `-600 mV` substrate PN turn-on, `0.000 uA` diode conduction) vs V13's `-697.37 mV` forward-biased diode slam.
- **`TIM-13` 8-Phase Spread (`<= 36.8 ps`) & Dual-Band (`BAND=1` and `BAND=0`) `600.180 MHz` Lock:**
  - Open-loop `600 MHz` 8-phase worst octant deviation: **`31.978 ps` (`BAND=1`)** and **`31.567 ps` (`BAND=0`)**, closed-loop `TT/27C`: **`34.192 ps` (`<= 36.8 ps` PASS)**.
  - `pt_vfloor` r2 lowers the `1 uA` clamp knee from `0.9738 V` (V13) to **`0.754 V`** (V14, `TT/27C`), enabling clean `600.180 MHz` lock on **both** `BAND=1` (`c_pll_cdr_band = 1`, `600.7032 MHz`) and `BAND=0` (`c_pll_cdr_band = 0`, `601.599 MHz`).

---

## 3. Independent 3D Sheet+Via Trunk Audit: `RAIL_wired_tx` & `WTX-08` (`wired_v14_trunks_ir_em_skew_audit.json`)

- **`RAIL_wired_tx` Resistance, IR Drop (`131.234 mA`), & `110 °C` DC EM (`DRM 14.2`):**
  - VISL-to-`wiredtx` trunk R: **`0.07642 Ohm` (`CR_NOM`) / `0.09396 Ohm` (`CR_MAX`)** (`9.12 / 11.20 mV` trunk drop).
  - Total Pad-to-`wiredtx` R (provider VDD ring + dual parallel `isw_wired` `0.124 Ohm` + trunk): **`0.80363 / 0.93238 Ohm`** (`104.58 / 121.27 mV` vs `159.87 mV` in V13); `pad_wire_tx.VDD` IR drop cut **`32.4x`** from **`4008.34 mV` (V13) -> `123.81 mV` (V14)**.
  - `110 °C` continuous DC EM ratios: **`0.1053x`** worst trunk metal cutline, **`0.6156x`** worst individual via cut (`V1..V4`), **`0.3027x`** worst pin joint -> **`<= 1.0x` PASS (`True`)**.
- **`WTX-08` (`HSTX_P` / `HSTX_N`) 3D Sheet+Via Trunk Resistance & Differential Balance:**
  - `TX_MAIN_P / N` (`<= 1.0 um` 3D finite-volume sheet+via mesh): V13 `146.34 / 143.23 Ohm` (`CR_NOM`), `247.58 / 214.53 Ohm` (`CR_MAX`, `|dR| = 33.06 Ohm`) -> V14 **`29.29 / 22.71 Ohm` (`CR_NOM`, `|dR| = 6.58 Ohm`)**, **`42.83 / 36.87 Ohm` (`CR_MAX`, `|dR| = 5.96 Ohm` joint-to-joint / `2.58 Ohm` `dt=10` pin-to-pin)** (**`5.0x–5.8x` series-R reduction** and **`5.5x–12.7x` `CR_MAX` skew reduction**; note the residual `~2.6–6.0 Ohm` geometric difference comes from the fixed `48 um` macro-pin pitch offset of `TX_MAIN_P` vs `TX_MAIN_N` on `pt_wiredtx8` routed to horizontal `HSTX_P/N` pads, `< 6%` of a `50 Ohm` TX termination).
  - `TX_POST_P / N`: V13 `105.77 / 111.24 Ohm` (`CR_NOM`), `166.50 / 172.77 Ohm` (`CR_MAX`) -> V14 **`24.29 / 27.21 Ohm` (`CR_NOM`, `|dR| = 2.92 Ohm`)**, **`36.86 / 46.25 Ohm` (`CR_MAX`, `|dR| = 9.39 Ohm`)** (**`~4.2x` series-R reduction**).

---

## 4. Closed-Loop Final-Chip `v6`/`v9` `max-FE_tt` `PRBS7` Reruns (`final_chip_wired_v14_prbs7_second_person_rerun.json`)

| Case ID | Chip | RCX Mode | Band | Checked / Avail Bits | PRBS7 Mismatches (Direct / Linear) | Recurrence Violations | `f_prevote` (`ppm`) | `f_end` (`ppm`) | Phase Span (`UI`) | `VFG_min` (`V`) | Verdict |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `v14_fullrc_band1_2092` | `v14` | `ring:rc+slicer:rc+cdr:conly` | `vreg` | `2,092 / 2,116` | `0 / 0` (`0.00%`) | `0` | `-67.68` | `-24.02` | `0.05601` | `+0.08786` | **PASS (`0 / 2092`)** |
| `v14_fullrc_band0_2092` | `v14` | `ring:rc+slicer:rc+cdr:conly` | `0` | `2,092 / 2,116` | `0 / 0` (`0.00%`) | `0` | `-252.61` | `-2.94` | `0.04704` | `+0.08764` | **PASS (`0 / 2092`)** |
| `v14_sigrc_band1_2092` | `v14` | `ring:sigrc+slicer:sigrc+cdr:sigrc` | `vreg` | `2,092 / 2,116` | `0 / 0` (`0.00%`) | `0` | `+29.17` | `-146.45` | `0.17299` | `+0.06831` | **PASS (`0 / 2092`)** |
| `v14_sigrc_band0_2092` | `v14` | `ring:sigrc+slicer:sigrc+cdr:sigrc` | `0` | `2,092 / 2,120` | `0 / 0` (`0.00%`) | `0` | `+36.73` | `-39.24` | `0.11886` | `+0.06807` | **PASS (`0 / 2092`)** |
| `v14_sigrc_band1_10000` | `v14` | `ring:sigrc+slicer:sigrc+cdr:conly` | `vreg` | `10,000 / 10,096` | `0 / 0` (`0.00%`) | `0` | `-27.78` | `+72.34` | `0.30443` | `+0.06840` | **PASS (`0 / 10000`)** |
| `v14_sigrc_swap_2092` | `v14` | `ring:sigrc+slicer:sigrc+cdr:sigrc` | `vreg` | `2,092 / 2,116` | `1032 / 1032` (`49.33%`) | `2,092` | `+28.38` | `-38.81` | `0.14222` | `+0.06831` | **FAIL (neg control)** |
| `v14_sigrc_swap_10000` | `v14` | `ring:sigrc+slicer:sigrc+cdr:conly` | `vreg` | `10,000 / 10,096` | `4954 / 4954` (`49.54%`) | `10,000` | `-20.57` | `+86.58` | `0.32382` | `+0.06840` | **FAIL (neg control)** |
| `v13_sigrc_band1_v9cal_ab_2092` | `v13` | `ring:conly+slicer:sigrc+cdr:sigrc` | `vreg` | `1,988 / 1,988` | `944 / 944` (`47.48%`) | `487` | `-81594.86` | `-54157.42` | `0.99298` | `-0.28650` | **FAIL (V13 BAND=1 A/B)** |

---

## 5. Quick Verification

```sh
(cd docs/reviews/evidence/v14_wired_verification && shasum -a 256 -c SHA256SUMS)
python3 -B docs/reviews/evidence/v14_wired_verification/scripts/run_wired_v14_prbs7_second_person_rerun.py --rescore-only
```
