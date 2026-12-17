# `pt_rf-v14` Independent Clean-Room Second-Person Verification Summary (`SUMMARY.md`)

- **Overall Disposition:** **`PASS` (All 5 Clean-Room Verification Deliverables Green)**
- **Target Release Candidate:** **`pt_rf-v14`** (`2AMLogic/gf180-svalbard`)
- **Frozen Post-ECO Final Filled GDS (`FILLED_SHA`):** `36467d2bfd755b690744032375860d232cf9583343177e1b714a2256995e69ef` (`pt_rf-v14/pt_chip_top.gds`)
- **Frozen Post-ECO Pre-Art Filled GDS (`PRE_ART_FILLED_SHA`):** `f7138225e7142e38314e99431033c18d09d839ba3730d6ead3bd19d3b7082e08`
- **Frozen Post-ECO Unfilled GDS (`UNFILLED_SHA`):** `5b72c9cb379936a4aa27fd344b6d62dbc8a9ef233a6b2405a08905fdaefee7e8` (`pt_rf_v14_unfilled/chip/pt_chip_top.gds`; full-chip `top_lvs.py` + `lvs_short_gate.py`: `LVS GATE PASS: 0 finding(s)`, `1,170` net matches, `0` stray layout nets)
- **Baseline Streams Compared:**
  - `pt_rf-v12` Filled (`G803SVRF` baseline): `ba307cffe39b40f5cf56d7d08beb63613fa2596aac1815b7d46bee99e5340a73`
  - `pt_rf-v12` Unfilled (`CNV-09`-only baseline): `841d0635dd8799a1898252620b9751a77b76e8351de4723143d44a43d9f2bab8`
  - `pt_rf-v11` Unfilled: `1ba20e2d37bfd8088f9a03a974ebfc84a730ddf175f35648cacd3d5185ff46a7`
  - Pre-ECO `pt_rf-v14` Unfilled / Filled Reference: `e44f0f1d384d0b75320f4601d51bd6516babe94833d96958554ad614caee4bd5` / `7a45d186894c88a7246bdd7a47808b66023f90ac1af6f3e8c726a8beece423bd`

---

## 1. Executive A/B Verification Table (`pt_rf-v14` vs `pt_rf-v12` & `pt_rf-v11`)

| Verification Dimension | `pt_rf-v11` Baseline | `pt_rf-v12` Baseline (`841d0635...` / `ba307cff...`) | **`pt_rf-v14` Final Post-ECO (`5b72c9cb...` / `36467d2b...`)** | Verdict |
|---|---|---|---|---|
| **Changed Top Child Cells vs `pt_rf-v12`** (`78` total) | — | Baseline (`CNV-09` `pt_bbfilter_{i,q}` + NW/SE art) | **Only `3` cells:** `pt_pll_ring`, `pt_direct_land`, `pt_island_bar` (`75/78` cells `0 DBU` identical) | **PASS (`0 DBU`)** |
| **Untouched RF / TX-PLL / Converter / Digital / Pad / Corner Art XOR** | `bbfilter` pre-`CNV-09` | Baseline | **`0` XOR polygons (`0 DBU²`)** across `pt_top_wiring`, `pt_pdn`, `pt_pll_ring_core`, `pt_bbfilter_{i,q}` (`CNV-09`), `pt_rxmix_{i,q}` (V11), `pt_lna`, `pt_rfdriver`, ADCs/DACs, digital, pads, NW/SE art | **PASS (`0 DBU`)** |
| **Filled (`36467d2b...`) vs Unfilled (`5b72c9cb...`) Active-Layer Parity** | — | `0 DBU` active parity | **`0` XOR polygons (`0 DBU²`)** across all `21` RF/PLL/converter/trunk cells & full-die `dt != 4` outside corner art | **PASS (`0 DBU`)** |
| **`pt_pll_ring` `85 °C` & `110 °C` `1,000.0 s` (`>= 100 s`) Static `LOCK` Droop** | Collapses to `0 V` in **`1.0 us`** | Chip (`V11` ring): collapses in **`1.0 us`**; Staged `v12` unlatched: collapses in **`86.6 ms – 1.61 s`** | **`0.000001 V` (`1 uV`) max droop over `1,000.0 s`** across `SS/TT` `85 °C` & `SS/TT/FF` `110 °C` (`7/7` `1,000 s` neg controls `0.000 V`) | **PASS (`>= 100 s`)** |
| **Full `846`-Device Oscillating `pt_pll_ring.rc` `HOLD=1` Handover (`85/110 °C`)** | Drops `LOCK` on slip/leak | Drops `LOCK` | **`0.000000–0.000491 V` DC droop** across `6/6` `85/110 °C` `SS/TT/FF` `640/600 MHz` runs (`6/6` oscillating neg controls `0 V`) | **PASS** |
| **`640 MHz` RF `pll_cdr` `VFG` Enable Undershoot (`4` Corners, Cold & Restart)** | `-268` to **`-626 mV`** (PN forward bias) | `-268.1 mV` (`SS85`) to **`-625.7 mV`** (`FF85` diode slam) | **`0.000 mV` undershoot** on `TT/27C`, `SS/85C`, `FF/-10C` (`+134..+152 mV`); `-135.4 mV` capacitive dip on `FF/85C` (`> 460 mV` diode margin) | **PASS** |
| **`640 MHz` RF `pll_cdr` Board `CONV_CLK_C` & `LOCK` (`TT27`, `FF85`, `FF-10`)** | `0%` (`TT27`), `12–47%` chatter (`FF`) | `0.0%` (`TT27`), `37.5–47.1%` (`FF85`), `12.5–17.8%` (`FF-10`) | **`40.00 MHz` (`div=16` exact), `100.0%` single-rise sustained `LOCK`** (`0` falls, `0` VCO pauses; `SS85` `642.2 MHz` locks cleanly at `2.05 us`) | **PASS** |
| **`RAIL_rf_rx` `R_eff` (`VISL -> LNA / rxmix / bbfilter VDD`, `nom / max_tlef`)** | `77.5–114.9 / 99.8–143.4 Ohm` | `77.5–114.9 / 99.8–143.4 Ohm` (`~117 Ohm` nom) | **Load-weighted `0.459 / 0.591 Ohm` (`< 1.5 Ohm`)**; individual 3D macro pins **`0.434–2.180 / 0.588–2.828 Ohm`** (`50x–170x` reduction) | **PASS (`< 1.5 Ohm`)** |
| **`VSS__HK235..238` `R_eff` (`VSS -> rxmix / bbfilter VSS`, `nom / max_tlef`)** | `4.63–76.79 / 7.79–127.93 Ohm` | `4.63–76.79 / 7.79–127.93 Ohm` (`0.23 um` M1 hooks) | **Load-weighted `0.053 / 0.084 Ohm` (`< 0.64 Ohm`)**; `VSS_rxi` **`0.429 / 0.538 Ohm`**, `VSS_rxq` **`0.657 / 1.083 Ohm`**, `VSS_bbf` **`0.068–0.212 Ohm`** | **PASS (`< 0.64 Ohm`)** |
| **`RAIL_rf_tx` `R_eff` & Rated `max_tlef` IR Drop (`107.57 mA`)** | `4.71–127.4 / 5.91–177.2 Ohm` | `4.71–127.4 / 5.91–177.2 Ohm` (`387–769 mV` drop) | **`0.124–0.827 / 0.168–1.207 Ohm`** (**`12.3–18.8 mV` `max_tlef` drop**, `30x–145x` reduction) | **PASS** |
| **`110 °C` Continuous DC EM Utilization (`DRM 14.2` `0.28 mA/cut` & Sheet)** | `> 5.7x` M1 hook overload | `> 5.7x` M1 hook overload | **Worst via cut `0.5899x <= 1.0x`** (`0.4129x` @ `0.40 mA/cut`), **worst metal `p99` `0.5809x <= 1.0x`** | **PASS (`<= 1.0x`)** |
| **`CNV-09` `R3` `(1,1)` Loopback on Physical 3D Rails (`r5_score.compare`)** | **DEAD** (`1.92 / 1.61 mVpk`) | `nom_tlef` `TT`: `0` fail; **`max_tlef` `TT` & `SS@20MS/s`: FAILS (`6` I/Q phase failures each!)** | **`0` failures (`[]`) across ALL corners:** `TT` `nom_tlef` & `max_tlef` (`40 MS/s`), `FF85` `max_tlef` (`40 MS/s`), `SS85` `max_tlef` (`20 MS/s`) | **PASS (`0` failures)** |
| **Monolithic `R5` RX Chain Local Headroom (`TT/3.30V/27C`, `nom / max_tlef`)** | `1.77–1.90 / 1.63–1.75 V` | `1.775–2.023 V` (`nom`) / **`1.629–1.873 V` (`max`, starved)** | **`3.249–3.270 V` (`nom`) / `3.239–3.267 V` (`max`)** (`+1.47 to +1.61 V` local headroom restored!) | **PASS** |
| **Monolithic `R5` RX Chain `RF -> ADC_pin` Gain & `10-bit SAR` Code (`max_tlef`)** | Collapsed (`code = null`) | `0.030 / 0.039 V/V` (`0.84 / 1.10 mV`), **`code = null` (`14` failures)** | **`4.678 / 4.942 V/V` (`132.19 / 139.65 mV`, `158x` / `+44.0 dB` gain recovery!), `78.25 / 85.07 LSB`, `0` failures (`[]`)** | **PASS (`0` failures)** |

---

## 2. Deliverable-by-Deliverable Verification Breakdown

### 2.1 Full-Chip GDS Diff, Post-ECO Isolation & Corner-Art Preservation (`rf_v14_chip_gds_audit.json`)
- **Full-Chip `pya.LayoutDiff(0, 0)` (`5b72c9cb...` vs `841d0635...`):**
  - `pt_chip_top` direct shapes XOR: `0` polygons.
  - Changed direct child cells: `['pt_direct_land', 'pt_island_bar', 'pt_pll_ring']` (`3 / 78`).
  - Masked full-chip `LayoutDiff(0, 0)` outside those `3` cells: **`0` differences (`true`)**.
- **Post-ECO (`5b72c9cb...`) vs Pre-ECO (`e44f0f1d...` / `7a45d186...`) Delta Audit:**
  - `0` XOR polygons across all `20` non-PLL RF, converter, and trunk cells (`pt_direct_land`, `pt_island_bar`, `pt_bbfilter_{i,q}`, `pt_rxmix_{i,q}`, `pt_lna`, `pt_rfdriver`, `pt_txmix_{i,q}`, `pt_txsum`, `pt_lo_txbuf`, `pt_lc_qvco5`, `pt_adc_{i,q}`, `pt_dac_{i,q}`, `pt_top_wiring`, `pt_pdn`, `pt_pll_ring_core`).
  - Inside `pt_pll_ring`, the post-ECO delta is strictly `7` BEOL polygons (`4` `Via4` `41/0` cuts = `0.2704 um²` XOR, `1` `Metal4` `46/0` landing = `0.112 um²`, `2` `Metal5` `81/0` jumper rectangles = `11.5632 um²` XOR) shifting `pt_lock2w`'s `0.44 um` M5 jumper `6.72 um` into the open channel (`> 6.55 um` clearance to `pt_rf`'s over-macro `VSS` M5 strap).
- **Post-Art Filled (`36467d2b...`) vs Unfilled (`5b72c9cb...`) & Filled `pt_rf-v12` (`ba307cff...`):**
  - `0` XOR polygons across all `21` audited RF/PLL/converter/trunk cells (`pt_pll_ring` included).
  - `0` XOR polygons across both NW `wafer.space` v2 and SE `DeepAI` corner-art regions vs filled `pt_rf-v12` (`ba307cff...`).

### 2.2 Clean-Room `Magic 8.3.678` Post-ECO Chip RCX (`chip_extracted_rcx/extraction_manifest.json`)
- Deterministic extraction inside `docker.io/hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3` (`Magic 8.3.678`, `gf180mcuD.magicrc`, `extresist` `threshold=0` + `rcext.fixcap`):
  - `v14_chip_pt_pll_ring.rc.spice.gz` (`b189d78b...`): `396` `nfet_03v3`, `428` `pfet_03v3`, `20` `diode`, `2` `ppolyf_u_1k` (`846` devices), `7,803` parasitic resistors, `max_cap_rel_err = 3.4e-6`, `TIM-39` `dn_atb_vctrl_ff = 4.7101 fF` (reduced from `7.6784 fF` in `v12_chip_pt_pll_ring.rc.spice.gz` `da3086c4...`).
  - `v14_chip_pt_bbfilter_{i,q}.rc.spice.gz` (`7488e93e...`, `9467d5d8...`): `1,685` devices (`100%` exact device, coupling `12.195 pF`, and `144,343.7 Ohm` `r_total` parity with `pt_rf-v12` `CNV-09`).
  - `v14_chip_pt_rxmix_{i,q}.rc.spice.gz` (`893b2cde...`, `b5465888...`): `995` devices (`100%` exact device and `3.064 pF` coupling parity with `pt_rf-v11`).

### 2.3 V14 Static-Latched `LOCK` (`85 °C` & `110 °C`) & `640 MHz` RF `pll_cdr` Multi-Corner A/B (`pll_ring_v14_rf_640mhz_and_static_lock_audit.json`)

#### Part 1A — Continuous `0 -> 1,000.0 s` (`>= 100 s`) Carved Chip-Extracted `pt_lock2` R+C Retention (`85 °C` & `110 °C`)

| Corner (`VDD` / `VREG`) | `v14_chip` (`50` FETs, Static Latch) `LOCK` (`1.05 us -> 100 s -> 1,000 s`) | `v14_chip` `1,000 s` Droop | `v12_staged` (`28` FETs, Unlatched `LK`) Collapse Time | `v12_chip` (`13` FETs, V11 Dynamic) Collapse Time |
|---|---|---:|---:|---:|
| `SS / 3.15 V / 85 °C` (`3.06 V`) | `3.060001 V -> 3.060000 V -> 3.060000 V` | **`0.000001 V`** | `1.609713 s` (`0.000 V` @ `100 s`) | `0.000001 s` (`1.0 us`) |
| `TT / 3.30 V / 85 °C` (`2.95 V`) | `2.950001 V -> 2.950000 V -> 2.950000 V` | **`0.000001 V`** | `0.247559 s` (`247.6 ms`) | `0.000001 s` (`1.0 us`) |
| `SS / 3.15 V / 110 °C` (`3.06 V`) | `3.060001 V -> 3.060000 V -> 3.060000 V` | **`0.000001 V`** | `0.469196 s` (`469.2 ms`) | `0.000001 s` (`1.0 us`) |
| `TT / 3.30 V / 110 °C` (`2.95 V`) | `2.950001 V -> 2.950000 V -> 2.950000 V` | **`0.000001 V`** | `0.086561 s` (`86.6 ms`) | `0.000001 s` (`1.0 us`) |
| `FF / 3.35 V / 110 °C` (`2.96 V`) | `2.959999 V -> 2.959998 V -> 2.959998 V` | **`0.000001 V`** | — | — |

- All `7` `1,000.0 s` `v14_chip` negative controls at `85 °C` and `110 °C` (`neg_en0`, `neg_cold_hold1`, `neg_cycleslip_hold1`, and `neg_en_fall_clears_lock_after_1000s_110C`) hold `0.000000 V` (`3.060000 V -> 0.000000 V` upon `EN` fall after `1,000.0 s` at `110 °C`).

#### Part 1B — Full `846`-Device Oscillating `v14_chip_pt_pll_ring.rc` Closed-Loop Acquisition + Live `HOLD=1` Handover (`85 °C` & `110 °C`)

| Run Tag | Corner | Pre-`HOLD` `PH0` (`MHz`) | `VFG_min` (`V`) | `LOCK` Entry (`V`) | `LOCK` End (`V`) | `LOCK` DC Droop (`V`) | Verdict |
|---|---|---:|---:|---:|---:|---:|---|
| `osc_handover_640_v14_chip_tt_3.3V_85C` | `TT / 3.30 V / 85 °C` | `639.903` | `-0.10304` | `2.93074` | `2.93173` | **`0.000000`** | **PASS** |
| `osc_handover_640_v14_chip_ss_3.15V_85C` | `SS / 3.15 V / 85 °C` | `642.223` | `-0.01388` | `3.04047` | `3.04202` | **`0.000000`** | **PASS** |
| `osc_handover_640_v14_chip_tt_3.3V_110C` | `TT / 3.30 V / 110 °C` | `639.903` | `-0.14312` | `3.10013` | `3.10164` | **`0.000000`** | **PASS** |
| `osc_handover_cdr600_v14_chip_tt_3.3V_110C` | `TT / 3.30 V / 110 °C` | `599.923` | `-0.13489` | `2.92796` | `2.93227` | **`0.000000`** | **PASS** |
| `osc_handover_cdr600_v14_chip_ss_3.15V_110C` | `SS / 3.15 V / 110 °C` | `602.658` | `-0.06752` | `3.03838` | `3.04158` | **`0.000491`** | **PASS** |
| `osc_handover_640_v14_chip_ff_3.35V_110C` | `FF / 3.35 V / 110 °C` | `639.912` | `-0.13424` | `2.94087` | `2.94185` | **`0.000000`** | **PASS** |

- All `6` full-846-device oscillating negative controls (`osc_neg_en0_110C`, `osc_neg_cold_hold1_{85C,110C}`, `osc_neg_cycleslip_hold1_{85C,110C}`, and `osc_neg_postlock_en0_reset_110C`) pass cleanly (`LOCK_end = 0.008–0.025 V`).

#### Part 2 — `640 MHz` RF `pll_cdr` Multi-Block Board Cold-Start & Warm-Restart (`4` Corners A/B)

| Corner | Mode | `v14` `PH0` (`MHz`) | `v14` `CONV_CLK_C` (`MHz`, `div`) | `v14` `VFG_min` (`V`) | `v12` `VFG_min` (`V`) | `v14` `LOCK` Rise (`ns`) / Sustained | `v12` `LOCK` Sustained |
|---|---|---:|---|---:|---:|---|---:|
| `TT / 3.30 V / 27 °C` | `cold` | `640.456` | `40.003` (`[16,16,16]`) | **`+0.15175`** (`0.0 mV`) | `-0.28195` | `1077.6 ns` / **`100.0%` (`1` rise)** | `0.0%` (never locks) |
| `TT / 3.30 V / 27 °C` | `restart` | `640.223` | `39.990` (`[16,16,16]`) | **`+0.15175`** (`0.0 mV`) | `-0.28195` | `1083.8 ns` / **`100.0%` (`1` rise)** | `0.0%` (never locks) |
| `SS / 3.15 V / 85 °C` (`BYP=1`) | `cold` | `642.426` | `40.176` (`[16,16,16]`) | **`+0.14731`** (`0.0 mV`) | `-0.26806` | Settles cleanly (`locks @ ~2.05 us` in Part 1B) | `0.0%` |
| `SS / 3.15 V / 85 °C` (`BYP=1`) | `restart` | `641.791` | `40.130` (`[16,16,16]`) | **`+0.14731`** (`0.0 mV`) | `-0.26806` | Settles cleanly (`locks @ ~2.05 us` in Part 1B) | `0.0%` |
| `FF / 3.35 V / 85 °C` | `cold` | `640.455` | `39.995` (`[16,16,16,16]`) | **`-0.13540`** (no PN turn-on) | **`-0.62574`** (PN slam) | `899.5 ns` / **`100.0%` (`1` rise)** | `47.1%` (chatters) |
| `FF / 3.35 V / 85 °C` | `restart` | `640.407` | `39.999` (`[16,16,16]`) | **`-0.13540`** (no PN turn-on) | **`-0.62574`** (PN slam) | `885.7 ns` / **`100.0%` (`1` rise)** | `37.5%` (chatters) |
| `FF / 3.45 V / -10 °C` | `cold` | `640.824` | `40.004` (`[16,16,16]`) | **`+0.13410`** (`0.0 mV`) | `-0.35785` | `588.9 ns` / **`100.0%` (`1` rise)** | `12.5%` (chatters) |
| `FF / 3.45 V / -10 °C` | `restart` | `640.879` | `40.003` (`[16,16,16]`) | **`+0.13410`** (`0.0 mV`) | `-0.35785` | `627.8 ns` / **`100.0%` (`1` rise)** | `17.8%` (chatters) |

### 2.4 3D Physical Power Trunks Resistance, IR-Drop & `110 °C` DC EM (`rf_v14_trunks_ir_drop_and_dc_em_audit.json`)

| Rail / Macro Pin (`1.2x 85 °C` Rated `I`) | `pt_rf-v12` `R_eff` (`nom / max_tlef`, `Ohm`) | **`pt_rf-v14` `R_eff` (`nom / max_tlef`, `Ohm`)** | `pt_rf-v12` `max_tlef` Drop (`mV`) | **`pt_rf-v14` `max_tlef` Drop (`mV`)** |
|---|---:|---:|---:|---:|
| **`RAIL_rf_rx` Load-Weighted Trunk** (`46.13 mA`) | `~97.2 / ~122.8` | **`0.459 / 0.591` (`< 1.5 Ohm`)** | — | — |
| `RAIL_rf_rx -> pt_lna.VDD` (`25.68 mA`) | `86.194 / 109.963` | **`0.682 / 0.871`** | `3,738.3` | **`28.17`** |
| `RAIL_rf_rx -> pt_rxmix_i.VDD` (`3.71 mA`) | `114.886 / 143.436` | **`2.166 / 2.818`** | `3,300.0` | **`30.18`** |
| `RAIL_rf_rx -> pt_rxmix_q.VDD` (`3.71 mA`) | `112.268 / 140.382` | **`2.180 / 2.828`** | `3,263.4` | **`30.21`** |
| `RAIL_rf_rx -> pt_bbfilter_i.VDD` (`6.38 mA`) | `107.280 / 134.557` | **`2.018 / 2.517`** | `3,342.0` | **`35.94`** |
| `RAIL_rf_rx -> pt_bbfilter_q.VDD` (`6.38 mA`) | `77.518 / 99.838` | **`0.434 / 0.588`** | `2,976.6` | **`11.51`** |
| **`VSS__HK235..238` Load-Weighted** (`20.18 mA`) | `~25.4 / ~45.1` | **`0.053 / 0.084` (`< 0.64 Ohm`)** | — | — |
| `VSS__HK235 -> pt_rxmix_i.VSS` (`3.71 mA`) | `76.786 / 127.928` | **`0.429 / 0.538`** | `474.4` | **`1.99`** |
| `VSS__HK236 -> pt_rxmix_q.VSS` (`3.71 mA`) | `31.675 / 56.198` | **`0.657 / 1.083`** | `208.4` | **`4.01`** |
| `VSS__HK237 -> pt_bbfilter_i.VSS` (`6.38 mA`) | `6.674 / 17.509` | **`0.099 / 0.212`** | `111.8` | **`1.35`** |
| `VSS__HK238 -> pt_bbfilter_q.VSS` (`6.38 mA`) | `4.628 / 7.794` | **`0.068 / 0.080`** | `49.8` | **`0.51`** |
| `RAIL_rf_tx -> pt_lo_txbuf.VDD` (`71.16 mA`) | `5.836 / 7.144` | **`0.124 / 0.168`** | `667.5` | **`16.46`** |
| `RAIL_rf_tx -> pt_rfdriver.VDD` (`29.10 mA`) | `4.713 / 5.906` | **`0.203 / 0.268`** | `561.1` | **`17.88`** |
| `RAIL_rf_tx -> pt_txmix_{i,q} / txsum` (`7.31 mA`) | `107.6–127.4 / 139.6–177.2` | **`0.179–0.827 / 0.236–1.207`** | `386.5–768.6` | **`12.34–18.84`** |

### 2.5 End-to-End `CNV-09` `R3` & Monolithic `R5` Physical-Rail SPICE Reruns (`final_chip_rf_v14_r3_r5_second_person_rerun.json`)

#### Part A — `CNV-09` `R3` `(1,1)` Internal `DAC -> pt_bbfilter_{i,q} -> 10-bit SAR ADCs` Loopback

| Corner & Physical Rail TLEF | ADC Rate | `pt_rf-v12` `plus code` Gain (`[I, Q]` `LSB/V`) & `r5_score` Failures | **`pt_rf-v14` `plus code` Gain (`[I, Q]` `LSB/V`) & `r5_score` Failures** |
|---|---:|---|---|
| `TT / 3.30 V / 27 °C` (`nom_tlef`) | `40 MS/s` | `[461.8, 547.0]` — `0` failures (`[]`) | **`[525.9, 575.9]` — `0` failures (`[]`, PASS)** |
| `TT / 3.30 V / 27 °C` (`max_tlef`) | `40 MS/s` | `[205.9, 400.7]` — **FAIL (`6` I/Q phase failures!)** | **`[522.0, 591.4]` — `0` failures (`[]`, PASS)** |
| `FF / 3.35 V / 85 °C` (`max_tlef`) | `40 MS/s` | `[376.0, 588.7]` — `0` failures (`[]`) | **`[517.3, 615.2]` — `0` failures (`[]`, PASS)** |
| `SS / 3.15 V / 85 °C` (`max_tlef`, spec `20 MS/s`) | `20 MS/s` | `[127.8, 250.5]` — **FAIL (`6` I/Q phase failures!)** | **`[558.9, 571.8]` — `0` failures (`[]`, PASS)** |

*(Note: At `SS / 3.15 V / 85 °C`, the asynchronous 10-bit SAR ADC requires its documented `20 MS/s` slow-corner sampling period `spec/bring-up.md` §3.2 because `done_a` conversion time exceeds `25 ns` at `40 MS/s`; `pt_rf-v11` dead-output negative control remains `[1.92, 1.61] mVpk < 2.0 mVpk`.)*

#### Part B — Monolithic `110k`-Element `R5` RX Chain (`LNA -> pt_rxmix_{i,q} -> pt_bbfilter_{i,q} -> 10-bit SAR ADCs` + Chip `pt_pll_ring` Clock)

| Physical Rail Corner (`TT/3.30V/27C`) | Chip | Local Headroom `LNA / rxmix_i / bbfilter_i` (`V`) | `plus` `ADC_pin` (`[I, Q]` `mV`) | `plus` `RF -> ADC_pin` Gain (`V/V`) | `plus` SAR Code Peak (`[I, Q]` `LSB`) | `plus code` Gain (`[I, Q]` `LSB/V`) | `r5_score.compare` Failures |
|---|---|---|---|---|---|---|---:|
| `nom_tlef` | `pt_rf-v12` | `1.900 / 1.775 / 1.847` (`23.07 mA`) | `[1.355, 1.849]` | `[0.048, 0.065]` | `null` (`0/16` conv) | `null` | **FAIL (`12` failures)** |
| **`nom_tlef`** | **`pt_rf-v14`** | **`3.263 / 3.250 / 3.256` (`37.19 mA`)** | **`[131.732, 139.536]`** | **`[4.662, 4.938]`** | **`[82.28, 85.72]`** | **`[2911.8, 3033.8]`** | **PASS (`0` failures)** |
| `max_tlef` | `pt_rf-v12` | `1.749 / 1.629 / 1.673` (`20.10 mA`) | `[0.837, 1.096]` | `[0.030, 0.039]` | `null` (`0/16` conv) | `null` | **FAIL (`14` failures)** |
| **`max_tlef`** | **`pt_rf-v14`** | **`3.259 / 3.242 / 3.249` (`37.17 mA`)** | **`[132.193, 139.651]`** | **`[4.678, 4.942]` (`158x` / `+44 dB`)** | **`[78.25, 85.07]`** | **`[2769.2, 3010.5]`** | **PASS (`0` failures)** |
