# V14 Shared Static-Latched PLL Ring ECO (`pt_pll_ring`): `pt_lock_v14` + `pt_vfloor` r2

## Status: STAGED for `pt_wired-v14` & `pt_rf-v14`

This ECO is **staged** under `scratch/v14/ring/` (with mirror evidence summary in `docs/reviews/evidence/v14_ring/`). Published V11 paths under `projects/programmable_transceiver_platform/analog/timing/generated/pll_ring.*` and `analog/timing/pll_ring.spice` remain untouched on this branch so `pt_rf-v12` and `pt_wired-v13` tag cleanly against `main`, while `pt_wired-v14` and `pt_rf-v14` consume `scratch/v14/ring/eco/pll_ring_v14.gds` directly.

---

## Executive Summary

Starting from shipped V11 `scratch/v11/ring/eco/pll_ring_kx2_vf.gds` (`sha256: 3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f`), `pll_ring_v14.gds` (`sha256: a9692f18117bc1f3fbb4a80e6ea493bef9ea57a33582df758271b4a583bc2ca2`) delivers:

1. **100% Core, Outline, Pin, and `Metal1..Metal5` LEF `OBS` Drop-In Parity (`0 DBU^2` XOR vs V11):**
   - Preserves `ct_ring9_kx2` (`0 DBU^2` XOR at `r0 5350,496420`), PFD, charge pump, OTA dummy steering, and loop filter.
   - Exact cell bounding box `[-11.92, -128.98, 208.85, 664.55]` (`0.000 um` delta), `34/34` pin labels & shapes (`0 DBU^2` XOR), `M5` power straps (`0 DBU^2` XOR), `ATB_VCTRL` M5 (`0 DBU^2` XOR), and **`kl_abstract.py` LEF `PIN` exact match + `Metal1..Metal5` LEF `OBS` `0 DBU^2` XOR** (fixing V12's `21.288 um^2` `Metal5` LEF `OBS` perturbation inside `y >= 636.30 um`).
2. **True Static-Latched CMOS `LOCK` Detector (`pt_lock_v14`, 46 FETs — Closing Issue #9 `85 °C` Dynamic `HOLD` Leakage):**
   - Replaces V11's chattering `ORUD` detector and V12's leaky floating-capacitor `pt_lock2` with a **TIM-39-partitioned non-overlap phase-error window integrator + CMOS Schmitt trigger + static `HOLD` feedback keeper (`XLKP1/2`, `XLKN1/2`) + cross-coupled static CMOS `HOLD` latch (`XLPENN` + `XLF` + `XLNAND` + `XLB` + `XLOUT`)**.
   - `LPEN = NOR2(HOLD, PENB)` and `LHOLD = ~LPEN = HOLD | PENB` ensure `LOCK` latches onto cross-coupled static CMOS gates (`XLNAND + XLB`) and `LK` is statically kept (`XLKP/XLKN`) immediately on `HOLD = 1` — even when `REF` stops completely (`0 Hz` / unclocked dynamic `ct_tspcd` `XHF`) at `85 °C` and `110 °C`.
   - Deterministic `EN = 0` reset (`LEN = 0 -> LKQB = VDD -> LOCK = 0 V`, `XLK` clamps `LK = 0 V`), cleared only by `EN = 0` or genuine coarse PFD phase-error / cycle-slip pulses (`(UP & ~DN) | (DN & ~UP)`).
3. **Verified `pt_vfloor` r2 (`VFG`) Enable Undershoot & Low-`VCTRL` Floor-Fight Fix (`TIM-04`):**
   - Split `XPEN` (`ENB`) + constant-gate `XPB` (`VSS`) + `XCFG` (`4u x 4u` MOS decap) + `2x gm` follower eliminates V11's `-0.515..-0.703 V` `ENB -> VFG` Miller enable undershoot (`VFG_min` improved to **`-0.110..-0.177 V`** on Wired and **`0.000..-0.135 V`** on RF across `-40..110 °C`) and cuts `480 MHz / 10` FF `VCTRL` ripple **`1.684x`** (`43.05 mV -> 25.57 mV pp << 45 mV`).

---

## Primary Artifacts & SHA-256 Digests

| Artifact | Path | Bytes | SHA-256 |
|---|---|---:|---|
| **V14 Macro GDS (`pt_pll_ring`)** | `scratch/v14/ring/eco/pll_ring_v14.gds` | `2,062,910` | `a9692f18117bc1f3fbb4a80e6ea493bef9ea57a33582df758271b4a583bc2ca2` |
| **V14 Full R+C Netlist (`.gz`)** | `scratch/v14/ring/eco/pll_ring_v14.rc.spice.gz` | `176,564` | `abf3cf85a852ad8728ae34055047cc1a38c629dc873121f55fe18d005f41b673` |
| V14 Full R+C Netlist (raw) | *(uncompressed `pll_ring_v14.rc.spice`)* | `731,249` | `59c2dca82e89d6f239ee199e5bca17065da671f50fe5c5edfe69dc3b6628ead1` |
| V14 Flattened LVS Schematic (`846` leaf devices) | `scratch/v14/ring/eco/pll_ring_v14.lvs.spice` | `45,222` | `f6733be9b88d01c7a1ab52648ec3194048f136d7653e319b673698c4cbfd0f82` |
| V14 Hierarchical Schematic | `scratch/v14/ring/eco/pll_ring_v14_hier.spice` | `9,338` | `56482c48112651898946dc18b27a7b2004195c4755988fd18c90ccbd6698df6c` |
| V14 Magic LVS Extracted Netlist | `scratch/v14/ring/eco/pll_ring_v14.magic_lvs.spice` | `75,812` | `89a42fbac12cdb1cb6d5e44f05e1c7a17c9abf2369fa7317ec539d361a635b1c` |
| V14 Hierarchical C-Only `.ext.spice` | `scratch/v14/ring/eco/pll_ring_v14.ext.spice` | `515,549` | `5133ebfe03df454bd52e49c25643fa63844d4604aeb4a56fe178348e065355e7` |
| V11 Baseline GDS (`pt_pll_ring`) | `scratch/v11/ring/eco/pll_ring_kx2_vf.gds` | `1,978,948` | `3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f` |

---

## 1. `pt_lock_v14` Circuit Architecture & TIM-39 Physical Partitioning

| Subcell | Origin `(x, y)` (`um`) | X-Span (`um`) | Devices | Function |
|---|---|---|---:|---|
| `pt_pll_ring__pt_vfloor` | `(40.0, 382.2)` | `[41.50, 112.93]` | `13` FETs | `pt_vfloor` r2 (`XPEN`, `XPB`, `XCFG` `4u x 4u`, `XD1/XD2` `m=4`, `XFL` `m=2`) |
| `pt_pll_ring__pt_lock2w` | `(0.0, 438.0)` | `[1.50, 33.90] < 52.0` | `9` FETs | Local `UP`/`DN` inverters (`XLUI`, `XLDI`) + non-overlap discharge `(UP & ~DN) \| (DN & ~UP)` gated by `PEN` (`XLD1/1B`, `XLD2/2B` `1.5u/1u`, `XLDE` `2u/0.28u`) |
| `pt_pll_ring__pt_lock2c` | `(120.0, 396.6)` | `[121.50, 186.78] > 65.0` | `5` FETs | `XLU` (`0.75u/4u`, gate `LHOLD`), `1.12 pF` MOS integrator cap (`XLC 4u x 10u` + `XLCB 10u x 10u m=2`), `XLK` (`ENB` clamp) |
| `pt_pll_ring__pt_lock2ld` | `(80.0, 486.4)` | `[81.50, 108.76] > 65.0` | `4` FETs | `XLHOLDI` (`LPEN -> LHOLD`), `XLENI` (`ENB -> LEN`) |
| `pt_pll_ring__pt_lock2la` | `(120.0, 436.0)` | `[121.50, 173.92] > 65.0` | `8` FETs | `XLPENN` (`NOR2(HOLD, PENB) -> LPEN`) + forward C2MOS stage `XLF` (`LKB -> LKQ` when `LPEN=1 / LHOLD=0`) |
| `pt_pll_ring__pt_lock2lb` | `(120.0, 311.0)` | `[121.50, 186.48] > 65.0` | `10` FETs | Cross-coupled static CMOS `HOLD` latch (`XLNAND(LKQ, LEN) -> LKQB` + `XLB` C2MOS feedback `LKQB -> LKQ` when `HOLD=1`) + `2x` output driver `XLOUT` (`pt_t_inv2 -> LOCK`) |
| `pt_pll_ring__pt_lock2s` | `(120.0, 284.1)` | `[121.50, 185.30] > 65.0` | `10` FETs | 6-FET CMOS Schmitt trigger (`LK -> LKB`, `V_IL/V_IH ~ 0.90/1.83 V`) + 4-FET static `HOLD` keeper (`XLKP1/2`, `XLKN1/2`) clamping `LK` rail-to-rail during `HOLD=1` |

- **TIM-39 Isolation:** All switching PFD edges (`UP`, `DN`, `PEN`) stay strictly west of `ATB_VCTRL` (`max_x = 33.90 um < 52.0 um`, with `ATB_VCTRL` on M5 at `x = 60.00 um`), and all Schmitt/latch digital stages sit strictly east (`min_x = 81.50 um > 65.0 um`). Only the quiet DC integrator node `LK` crosses `x = 60.00 um` perpendicularly on M4 (`LK <-> ATB_VCTRL = 0.0723 fF`; `DN <-> ATB_VCTRL = 4.7101 fF <= 7.6 fF`, **`-38.7%` vs V11's `7.6784 fF`**).

---

## 2. Physical DRC, Layout Invariants, Dual-LVS & Full R+C Extraction (`records/`)

| Gate | Script & Record | Result |
|---|---|---|
| **Layout & LEF `OBS` Invariants** | `eco/check_invariants.py` -> `records/layout_invariants.json` | **`pass_gate: true`** — `bbox_delta = 0.0 um`, `ct_ring9_kx2_xor = 0 DBU^2`, `34/34` pins (`0 DBU^2` XOR), **`kl_abstract` `Metal1..Metal5` LEF `PIN` & `OBS` XOR = `0 DBU^2`** |
| **KLayout Foundry DRC (Main + Antenna)** | `eco/run_drc.py` -> `records/drc.json` | **`0` main violations**, **`0` antenna violations** (KLayout `0.30.12`); exact 8-category unfilled-block density parity with V11 |
| **Magic Full DRC (Native + Precheck Container)** | `eco/run_drc.py` -> `records/drc.json` | **`COUNT = 0`** in native Magic `8.3.678` AND **`COUNT = 0`** in `ghcr.io/wafer-space/gf180mcu-precheck` (`c1ad92b9d73d`, Magic `8.3.706`) |
| **Magic + Netgen Schematic-vs-Layout LVS** | `eco/run_lvs.py` -> `records/lvs.json` | **`Final result: Circuits match uniquely.`** (`34/34` pins, `0` property errors vs `pll_ring_v14.lvs.spice`) |
| **Native KLayout `gf180mcu.lvs`** | `eco/run_lvs.py` -> `records/lvs.json` | **`INFO : Congratulations! Netlists match.`** (`846` leaf devices: `428` PFET, `396` NFET, `2` `ppolyf_u_1k`, `20` `diode_nd2ps_03v3`, `net_only=false`, `top_lvl_pins=true`) |
| **Seeded LVS Negative Controls (`3/3`)** | `eco/run_lvs.py` -> `records/lvs.json` | `neg_width_mutation` (`XLF_P1 3u -> 1.5u`), `neg_net_open` (`XLNAND LKQ open`), and `neg_wiring_swap` (`XLDE PEN -> EN`) **all 3 REJECTED by BOTH Netgen and KLayout LVS** |
| **Full Magic `diag` R+C Extraction** | `eco/run_rcx.py` -> `records/rcx.json` | **`pass: true`** — `7,803` resistors (`min_ohm = 0.0014`, **`0` sub-milliohm stiff resistors**), `5.926 pF` ground C (`max_rel_err = 3e-6`), `4.019 pF` coupling C, `DN-ATB_VCTRL = 4.7101 fF <= 7.6 fF` |
| **TX `pt_pll_ring_core` Non-Perturbation** | `eco/assess_pll_ring_core.py` -> `records/pll_ring_core_assessment.json` | **`KEEP_UNTOUCHED`** (`r12-grid` `260.6 x 385.56 um`, 21 pins, `70 um` M5 keepouts, `ATB_VCTRL` at `x = 172.2 um`) |

---

## 3. Post-R+C Static Hold (`85 °C` & `110 °C`), Divided Reference & Negative Controls (`records/static_hold_85c_110c_and_controls.json`)

### 3.1 `10.0 s` (`10,000,000 us`) GDS-Extracted R+C `HOLD=1` Leakage A/B (`V14` vs `V12`) & `100.0 s` Asymptotic Static Equilibrium

Carving the exact Magic-extracted `ad/pd/as/ps` + parasitic R+C lock detector subcircuits from `pll_ring_v14.rc.spice.gz` (`46` FETs) vs `pll_ring_v12.rc.spice.gz` (`24` FETs):

| Corner / Temp | Ring Rail (`V`) | V12 `LOCK @ 1.5 us` | V12 Collapse Time (`ms`) | V12 `LOCK @ 10.0 s` | **V14 `LOCK @ 1.5 us`** | **V14 `LOCK @ 10.0 s`** | **V14 `100.0 s` DC Droop (`V`)** |
|---|---:|---:|---:|---:|---:|---:|---:|
| `FF / 3.35 V / 85 °C` | `2.9947` | `2.99470 V` | **`18.67 ms` (FAIL)** | `0.00000 V` | **`2.99470 V`** | **`2.99470 V`** | **`0.000000 V`** |
| `FF / 3.35 V / 110 °C` | `2.9947` | `2.99470 V` | **`6.02 ms` (FAIL)** | `0.00000 V` | **`2.99470 V`** | **`2.99470 V`** | **`0.000000 V`** |
| `TT / 3.30 V / 85 °C` | `2.9500` | `2.95000 V` | **`226.06 ms` (FAIL)** | `0.00000 V` | **`2.95000 V`** | **`2.95000 V`** | **`0.000000 V`** |
| `TT / 3.30 V / 110 °C` | `2.9500` | `2.95000 V` | **`55.37 ms` (FAIL)** | `0.00000 V` | **`2.95000 V`** | **`2.95000 V`** | **`0.000000 V`** |
| `SS / 3.15 V / 85 °C` | `2.8159` | `2.81590 V` | **`2032.26 ms` (FAIL)** | `0.00000 V` | **`2.81590 V`** | **`2.81590 V`** | **`0.000000 V`** |
| `SS / 3.15 V / 110 °C` | `2.8159` | `2.81590 V` | **`484.50 ms` (FAIL)** | `0.00000 V` | **`2.81590 V`** | **`2.81590 V`** | **`0.000000 V`** |

- **`18/18` `100.0 s` Asymptotic Equilibrium States PASS:** `locked_hold1_dc` holds `1.000000 * VDD_ring` (`0.000000 V` droop), while `unlocked_hold1_dc` and `disabled_en0_dc` hold `0.000000 V` across `FF`, `TT`, `SS` at `85 °C` and `110 °C`.
- **`15/15` Pure `HOLD = 0` (`PEN = 1`) Divided / Slow Reference Intervals (`T_ref = 1.0 us`, `5.0 us`, and `50.0 us`) PASS:** Across `FF`, `TT`, `SS` at `85 °C` and `110 °C` with `150 ps` static CP skew + `250 ps` reset overlap, `LOCK` rises once cleanly (`0.19–0.27 us`), has `0` falls, and holds `>= 0.99995 * VDD_ring` (`<= 0.00015 V` ripple, `0.00000 V` droop) across `50 us` (`20 kHz`) reference periods.

### 3.2 Full `846`-Device `pll_ring_v14.rc.spice.gz` Closed-Loop Active-VCO `HOLD=1` & Mandatory Negative Controls

| Run Tag | Mode / Stimulus | Corner / Temp | `PH0` (`MHz`) | `LOCK` Rises (`ns`) | `LOCK` Falls (`ns`) | `LOCK` End (`V`) | Droop (`V`) | Verdict |
|---|---|---|---:|---|---|---:|---:|---|
| `hold_active_v14_ff_3v35_85c` | `640 MHz / 16` -> `1.45 us` `HOLD=1` | `FF 3.35V 85°C` | `639.90` | `[835.12]` | `[]` | **`2.9758 V`** | **`0.00000`** | **PASS** |
| `hold_active_v14_tt_3v30_85c` | `640 MHz / 16` -> `1.45 us` `HOLD=1` | `TT 3.30V 85°C` | `640.36` | `[1229.65]` | `[]` | **`2.9317 V`** | **`0.00000`** | **PASS** |
| `hold_active_v14_ss_3v50_85c` | `640 MHz / 16` -> `1.15 us` `HOLD=1` | `SS 3.50V 85°C` | `639.71` | `[2278.77]` | `[]` | **`3.1091 V`** | **`0.00000`** | **PASS** |
| `hold_active_480_v14_ss_3v15_85c` | `480 MHz / 16` -> `1.15 us` `HOLD=1` | `SS 3.15V 85°C` | `479.82` | `[1197.95]` | `[]` | **`2.8027 V`** | **`0.00000`** | **PASS** |
| `hold_active_v14_ff_3v35_110c` | `640 MHz / 16` -> `1.45 us` `HOLD=1` | `FF 3.35V 110°C` | `639.95` | `[935.87]` | `[]` | **`2.9752 V`** | **`0.00003`** | **PASS** |
| `slowref_1p5us_v14_ff_3v35_85c` | `640 MHz / 16` + `1.5 us` PFD refresh | `FF 3.35V 85°C` | `639.90` | `[835.12]` | `[]` | **`2.9754 V`** | **`0.00000`** | **PASS** |
| `neg_en0_ff_3v35_85c` | Disabled (`EN = 0`) | `FF 3.35V 85°C` | off | `[]` | `[]` | **`0.0107 V`** | — | **PASS (`< 0.1 V`)** |
| `neg_en0_ss_3v15_85c` | Disabled (`EN = 0`) | `SS 3.15V 85°C` | off | `[]` | `[]` | **`0.0066 V`** | — | **PASS (`< 0.1 V`)** |
| `neg_cycleslip_ff_3v35_85c` | Forced `529 MHz` vs `640 MHz` target | `FF 3.35V 85°C` | `529.38` | `[]` | `[]` | **`0.0176 V`** | — | **PASS (`< 0.1 V`)** |
| `neg_cycleslip_tt_3v30_85c` | Forced `367 MHz` vs `640 MHz` target | `TT 3.30V 85°C` | `367.27` | `[]` | `[]` | **`0.0118 V`** | — | **PASS (`< 0.1 V`)** |
| `neg_refstep_clear_ff_3v35_85c` | Lock `640 MHz` -> `REF` step `62.5 MHz` @ `1.4 us` | `FF 3.35V 85°C` | `639.81` | `[834.78]` | **`[1431.56]`** | **`0.0237 V`** | — | **PASS (clears in `31.6 ns`)** |
| `neg_refstep_clear_tt_3v30_85c` | Lock `640 MHz` -> `REF` step `62.5 MHz` @ `1.5 us` | `TT 3.30V 85°C` | `640.03` | `[1227.26]` | **`[1548.15]`** | **`0.0102 V`** | — | **PASS (clears in `48.2 ns`)** |
| `neg_refstep_clear_ff_3v35_m40c` | Lock `640 MHz` -> `REF` step `62.5 MHz` @ `1.4 us` | `FF 3.35V -40°C` | `639.96` | `[632.66]` | **`[1425.22]`** | **`0.0258 V`** | — | **PASS (clears in `25.2 ns`)** |
| `neg_cold_hold1_ff_3v35_85c` | Cold `HOLD = 1` while unlocked (`0..1.4 us`) | `FF 3.35V 85°C` | `420.57` | `[]` | `[]` | **`0.0145 V`** | — | **PASS (`< 0.1 V`)** |
| `neg_cold_hold1_ff_3v35_110c` | Cold `HOLD = 1` while unlocked (`0..1.4 us`) | `FF 3.35V 110°C` | `404.07` | `[]` | `[]` | **`0.0124 V`** | — | **PASS (`< 0.1 V`)** |
| `hold_active_v14_ss_3v15_85c` | Untrimmed `3.15 V` (`KP=0`) `640 MHz` headroom guard | `SS 3.15V 85°C` | `619.27` | `[]` | `[]` | **`0.0169 V`** | — | **PASS (honest non-lock < `3.50 V` trim)** |

---

## 4. Multi-Corner Post-R+C Wired & RF Co-Simulation Signoff (`A/B` vs V11 `3b2023c9...`)

### 4.1 Wired Multi-Corner (`-40 °C`, `27 °C`, `85 °C`) Co-Simulation (`records/wired_multi_corner_ab.json`, `low_vctrl_480_n10_ff.json`, `tim13_tt_spread.json`)

Co-simulated inside the extracted Wired CDR harness (`pt_pll_ring.rc.spice` + `cdr.rcfix.spice` + `ptrim.ext.spice` + `slicer.ext.spice`):

| Run | Macro | Corner / Supply / Temp | `PH0` (`MHz`) | Div | Stalls | `VFG_min` (`V`) | `VCTRL` pp (`mV`) | `LOCK` Rises (`ns`) | Falls | `LOCK` End (`V`) |
|---|---|---|---:|---|---:|---:|---:|---|---:|---:|
| `v14_600_ff_3v30_27c` | **V14** | `FF / 3.30 V / 27 °C` | `599.75` | `[16,16,16]` | `0` | **`-0.1525`** | `27.72` | `[668.95]` | `0` | **`2.9284 V`** |
| `v14_600_tt_3v30_27c` | **V14** | `TT / 3.30 V / 27 °C` | `599.88` | `[16,16,16]` | `0` | **`-0.1298`** | `29.50` | `[813.60]` | `0` | **`2.9356 V`** |
| `v11_600_tt_3v30_27c` | *V11* | `TT / 3.30 V / 27 °C` | `599.90` | `[16,16,16]` | `0` | *`-0.6241`* | `22.02` | *22 chatter pulses* | *`22`* | *`0.0187 V` (FAIL)* |
| `v14_600_ss_3v30_27c` | **V14** | `SS / 3.30 V / 27 °C` | `600.32` | `[16,16,16]` | `0` | **`-0.1186`** | `41.50` | `[1238.46]` | `0` | **`2.9308 V`** |
| `v14_640_ff_3v35_85c` | **V14** | `FF / 3.35 V / 85 °C` | `639.96` | `[16,16,16]` | `0` | **`-0.1768`** | `27.23` | `[778.43]` | `0` | **`2.9757 V`** |
| `v14_640_tt_3v30_85c` | **V14** | `TT / 3.30 V / 85 °C` | `639.92` | `[16,16,16]` | `0` | **`-0.1517`** | `32.54` | `[1117.77]` | `0` | **`2.9313 V`** |
| `v11_640_tt_3v30_85c` | *V11* | `TT / 3.30 V / 85 °C` | `639.99` | `[16,16,16]` | `0` | *`-0.6091`* | `23.99` | *`[]` (never rises)* | *`0`* | *`0.0174 V` (FAIL)* |
| `v14_640_ss_3v50_85c` | **V14** | `SS / 3.50 V / 85 °C` *(trimmed)* | `639.92` | `[16,16,16]` | `0` | **`-0.1362`** | `36.28` | `[2060.26]` | `0` | **`3.1079 V`** |
| `v14_480_n10_ss_3v15_85c` | **V14** | `SS / 3.15 V / 85 °C` *(USB `/10`)* | `479.95` | `[10,10,10]` | `0` | **`-0.1101`** | `21.50` | `[1677.28]` | `0` | **`2.8007 V`** |
| `v14_640_ff_3v35_m40c` | **V14** | `FF / 3.35 V / -40 °C` | `640.00` | `[16,16,16]` | `0` | **`-0.1503`** | `27.33` | `[629.54]` | `0` | **`2.9768 V`** |
| `v14_handover_hold1_ff_3v35_85c` | **V14** | `FF / 3.35 V / 85 °C` (`1.5 us` `HOLD=1`) | `595.73` | `[16,16,16]` | `0` | **`-0.1687`** | `9.60` | `[725.08]` | `0` | **`2.9768 V` (`0.000V` droop)** |
| `v14_handover_hold1_tt_3v30_85c` | **V14** | `TT / 3.30 V / 85 °C` (`1.5 us` `HOLD=1`) | `597.82` | `[16,16,16]` | `0` | **`-0.1424`** | `8.66` | `[992.92]` | `0` | **`2.9325 V` (`0.000V` droop)** |
| `v14_480_n10_ff_27c` | **V14** | `FF / 3.30 V / 27 °C` (`480/10`) | `480.31` | `[10,10,10]` | `0` | **`-0.1469`** | **`25.57`** | `[751.25]` | `0` | **`2.9317 V`** |
| `v11_480_n10_ff_27c` | *V11* | `FF / 3.30 V / 27 °C` (`480/10`) | `480.57` | `[10,10,10]` | `0` | *`-0.6749`* | *`43.05`* | *`[]` (never rises)* | *`0`* | *`0.0166 V` (FAIL)* |

- **`TIM-13` 8-Phase Spread Non-Regression (`records/tim13_tt_spread.json`, `pass: true`):** At `600 MHz` operating rate, V14 open-loop worst octant deviation is **`31.321 ps <= 36.8 ps`** (`-0.405 ps` tighter than V11's `31.726 ps`), and closed-loop `pt_ptrim`-loaded TT spread is **`33.218 ps <= 36.8 ps`**.

### 4.2 RF `640 MHz / 16` Multi-Corner (`-40 °C`, `22/27/32 °C`, `85 °C`) Full-Board Co-Simulation (`records/rf_640_multi_corner_ab.json`)

Co-simulated with `pt_cdr`, `pt_prescale`, `pt_clockmux`, routed SPEF `routes.inc`, and `pt_pll_vreg2` `tx`/`rx` board-rail playback across Cold Acquisition (`1500 ns` checkpoint + settled window) and Warm-Restart (`500 ns` active + `100 ns` disabled + `960 ns`/`1560 ns` checkpoint + settled window):

| Run | Macro | Corner / Supply / Temp | `PH0` (`MHz`) | `HF` (`MHz`) | Div | Pauses | Off-Window `LOCK` (`V`) | `LOCK` Rise (`ns`) | `LOCK` End (`V` / `*rx`) | `VFG_min` (`V`) |
|---|---|---|---:|---:|---|---:|---|---:|---|---:|
| `v14_rf_cold_ff_3v30_22c` | **V14** | `FF / 3.30 V / 22 °C` | `640.64` | `40.000` | `[16,16,16]` | `0` | n/a | `703.16` | **`2.7855 V` (`0.9936`)** | **`0.0000`** |
| `v14_rf_cold_tt_3v30_27c` | **V14** | `TT / 3.30 V / 27 °C` | `640.42` | `40.001` | `[16,16,16]` | `0` | n/a | `1047.82` | **`2.7229 V` (`0.9935`)** | **`0.0000`** |
| `v14_rf_cold_ss_3v50_32c` | **V14** | `SS / 3.50 V / 32 °C` | `640.53` | `40.026` | `[16,16,16]` | `0` | n/a | `2385.38` | **`2.8500 V` (`0.9930`)** | **`0.0000`** |
| `v14_rf_restart_tt_3v30_27c` | **V14** | `TT / 3.30 V / 27 °C` | `640.39` | `39.998` | `[16,16,16]` | `0` | `[0.0078, 0.0087]` | `1074.18` | **`2.7204 V` (`0.9935`)** | **`0.0000`** |
| `v14_rf_restart_ss_3v50_32c` | **V14** | `SS / 3.50 V / 32 °C` | `640.63` | `40.040` | `[16,16,16]` | `0` | `[0.0071, 0.0080]` | `2381.52` | **`2.8507 V` (`0.9932`)** | **`0.0000`** |
| `v14_rf_cold_ff_3v35_85c` | **V14** | `FF / 3.35 V / 85 °C` | `640.45` | `40.001` | `[16,16,16]` | `0` | n/a | `851.22` | **`2.8276 V` (`0.9935`)** | **`-0.1353`** |
| `v14_rf_cold_tt_3v30_85c` | **V14** | `TT / 3.30 V / 85 °C` | `640.06` | `39.994` | `[16,16,16]` | `0` | n/a | `1656.57` | **`2.7452 V` (`0.9931`)** | **`-0.0310`** |
| `v11_rf_cold_tt_3v30_85c` | *V11* | `TT / 3.30 V / 85 °C` | `639.68` | `39.972` | `[16,16,16]` | `0` | n/a | *`[]` (never rises)* | *`0.0137 V` (`0.0050`)* | *`-0.5150`* |
| `v14_rf_cold_ss_3v50_85c` | **V14** | `SS / 3.50 V / 85 °C` *(trimmed)* | `642.20` | `40.134` | `[16,16,16]` | `0` | n/a | `5182.81` | **`2.8983 V` (`0.9924`)** | **`0.0000`** |
| `v14_rf_restart_ff_3v35_85c` | **V14** | `FF / 3.35 V / 85 °C` | `640.50` | `39.998` | `[16,16,16]` | `0` | `[0.0112, 0.0123]` | `862.49` | **`2.8246 V` (`0.9935`)** | **`-0.1353`** |
| `v14_rf_restart_tt_3v30_85c` | **V14** | `TT / 3.30 V / 85 °C` | `639.84` | `39.985` | `[16,16,16]` | `0` | `[0.0078, 0.0105]` | `1630.18` | **`2.7448 V` (`0.9930`)** | **`-0.0310`** |
| `v14_rf_restart_ss_3v50_85c` | **V14** | `SS / 3.50 V / 85 °C` *(trimmed)* | `642.20` | `40.132` | `[16,16,16]` | `0` | `[0.0065, 0.0074]` | `5193.45` | **`2.8981 V` (`0.9923`)** | **`0.0000`** |
| `v14_rf_cold_ff_3v35_m40c` | **V14** | `FF / 3.35 V / -40 °C` | `640.97` | `40.004` | `[16,16,16]` | `0` | n/a | `608.41` | **`2.8282 V` (`0.9937`)** | **`0.0000`** |
| `v14_rf_restart_ff_3v35_m40c` | **V14** | `FF / 3.35 V / -40 °C` | `640.95` | `40.002` | `[16,16,16]` | `0` | `[0.0114, 0.0150]` | `631.99` | **`2.8256 V` (`0.9939`)** | **`0.0000`** |
| `v14_rf_cold_ss_3v15_85c_untrimmed_guard` | **V14** | `SS / 3.15 V / 85 °C` *(untrimmed)* | `555.19` | `34.627` | `[16,16]` | `0` | n/a | **`[]` (honest `0 V`)** | **`0.0157 V` (`0.0062`)** | **`0.0000`** |

- **Slow-Die Trim & Safeguard Note (`ERRATA-rf.md` §54 / `ERRATA-wired.md` §16):** Per chip bring-up rules, slow (`SS`) dies require the `3.50 V` supply trim for `640 MHz` operation because at untrimmed `3.15 V` (`rx ~ 2.54–2.65 V`), the untouched V11 `ct_ring9_kx2` VCO saturates at `555.2 MHz` (`0` pauses, `VFG_min = 0.000 V`). `pt_lock_v14` truthfully holds `LOCK = 0.0157 V` (`< 0.1 V`, zero false lock) at untrimmed `3.15 V`, and asserts a clean `99.24% * rx` static lock once trimmed to `3.50 V` (`SS / 3.50 V / 32 °C` and `SS / 3.50 V / 85 °C`).

---

## 5. Reproduction Commands

```sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python3 scratch/v14/ring/eco/build_eco_v14.py
python3 scratch/v14/ring/eco/check_invariants.py
python3 scratch/v14/ring/eco/run_drc.py
python3 scratch/v14/ring/eco/run_lvs.py
python3 scratch/v14/ring/eco/run_rcx.py
klayout -b -r scratch/v14/ring/eco/assess_pll_ring_core.py
uv run --no-project --with numpy python3 scratch/v14/ring/sim/run_static_hold_and_controls.py
uv run --no-project --with numpy python3 scratch/v14/ring/sim/run_wired_suite.py
uv run --no-project --with numpy python3 scratch/v14/ring/sim/run_rf_suite.py
python3 scratch/v14/ring/sim/verify_all_records.py
shasum -a 256 -c scratch/v14/ring/SHA256SUMS
```
