# V12 Shared PLL Ring ECO (`pt_pll_ring`): `pt_vfloor` r2 + `pt_lock2`

## Status: STAGED, not published

This ECO is **staged** under `scratch/v12/ring/`. It is **not** published into `analog/timing/generated/pll_ring.{gds,ext,lvs,rc}.spice`, `generated/fast/ct_ring9_kx2.spice`, `integration/release/notes-wired.md` or `spec/risk-register.md`, so `integration/signoff/precheck/blocks.json` and `verification/mod05/wired/pt_pll_ring.json` still consume the v11 macro and neither `pt_wired` nor `pt_rf` is upgraded by this PR. Publication (following the `ec733dea` v11 precedent, with full-chip parity evidence) is a separate step and is gated on closing the `pt_lock2` `HOLD` retention risk in §1.2.

## Executive Summary

V12 upgrades the shared 8-phase CDR / line-PLL macro `pt_pll_ring` via an in-place surgical GDS layout ECO (`scratch/v12/ring/eco/pll_ring_v12.gds`) starting from V11's `scratch/v11/ring/eco/pll_ring_kx2_vf.gds` (`3b2023c9...`), with 100% schematic-accurate SPICE sources (`analog/timing/vfloor.spice` and `analog/timing/pll_ring.spice`), `0.000 um` outline/pin/M5-strap parity, `0` DRC violations (KLayout foundry FEOL+BEOL, KLayout antenna, Magic `drc(full)`), dual-engine true schematic-vs-layout LVS unique match (Magic+Netgen and KLayout `gf180mcu.lvs`, plus 2 rejected negative controls), full Magic `diag` R+C extraction (`pll_ring_v12.rc.spice.gz`), and 3-corner R+C `ngspice` signoff across both Wired and RF harnesses.

### Primary Artifacts & SHA-256 Digests

| Artifact | Path | SHA-256 |
|---|---|---|
| `pt_vfloor` r2 schematic | `projects/programmable_transceiver_platform/analog/timing/vfloor.spice` | `5a479d6d6bb18702d0c001d9fdadc532d040848c438ee99de8bcc97d95dedf8a` |
| `pt_pll_ring` v12 schematic | `projects/programmable_transceiver_platform/analog/timing/pll_ring.spice` | `2b8cd43de3a28696383886ca82362aca588461f6f0c42a14abda9b8823cd9672` |
| *(note)* | `records/lvs.json` `schematic_sha256` | `dd78cb7a...` is the pre-STAGED-header `pll_ring.spice` that was LVS'd; the later change is the `*` comment on line 2 only (no devices/nets), so the LVS result is unaffected. |
| V12 macro GDS (`pt_pll_ring`) | `scratch/v12/ring/eco/pll_ring_v12.gds` | `119001e55ac6bbe93ccd950c0bcf4999a05d9b2e743bcf3481ba1e66525e4f05` |
| V12 full R+C netlist (`.gz`) | `scratch/v12/ring/eco/pll_ring_v12.rc.spice.gz` | `efde47f79e12e09f4b7c9e19393541f7bf9282ecaaabd3928c34f02036c67978` |
| V12 full R+C netlist (raw) | *(uncompressed `pll_ring_v12.rc.spice`, 702,810 B)* | `d8e187d45c3a94b4ed82aaf148d156383652f0fdc4906cdf71be062158536870` |
| V12 hierarchical C-only `.ext.spice` | `scratch/v12/ring/eco/pll_ring_v12.ext.spice` | `691ebef97ee3c8ee8815190b808db642948e89055a1c45e0bb625036c2f5aa8a` |
| V12 hierarchical `.lvs.spice` | `scratch/v12/ring/eco/pll_ring_v12.lvs.spice` | `83a7ff1cfdbd331f65db19a53d4980f97ed7beb49ce0c3874cd8db7b6888466c` |

---

## 1. Circuit & Schematic Updates

### 1.1 `pt_vfloor` r2 (`analog/timing/vfloor.spice`, 13 leaf FETs)
- **Split Enable Switch from Constant-Gate Bias**:
  - `XPEN` (`pfet_03v3 w=2u l=0.28u`, gate=`ENB`, `VDD -> VFP`, bulk=`VDD`) isolates the fast `ENB` edge from the large long-channel bias gate.
  - `XPB` (`pfet_03v3 w=1.2u l=8.5u`, gate=`VSS`, `VFP -> VFG`, bulk=`VDD`) keeps a quiet DC gate (`VSS`), eliminating V11's `14 um^2` `ENB -> VFG` Miller feedthrough (`VFG_min` improved from **`-0.703 V`** in V11 to **`-0.153 V`** on Wired and **`-0.000 V`** on RF).
- **Gate Decoupling (`XCFG`)**:
  - `XCFG` (`nfet_03v3 w=4u l=4u`, `VFG` MOS decap to `VSS`) cuts steady-state reference-cycle `VFG` bounce **~18–19x** (`341.6–355.5 mV pp` in V11 -> **`16.4–18.9 mV pp`** in V12).
- **Lowered DC Knee & 2x Follower `gm`**:
  - `XD1` (`nfet_03v3 w=2u l=2u m=4`), `XD2` (`nfet_03v3 w=2u l=2u m=4`), and `XFL` (`nfet_03v3 w=8u l=1u m=2`) lower the `1 uA` DC knee by `~110 mV` (`0.870 V` FF, `0.946 V` TT, `1.017 V` SS at `2.95 V`), eliminating steady-state floor fight at `600 MHz / 16` FF (inter-pulse floor drift `6.88 mV -> 0.79 mV`, **8.7x reduction**) and `480 MHz / 10` FF (`10 uA` CP: `VCTRL` ripple `42.59 mV -> 25.16 mV` at `2.95 V / 27 C`, `<< 45 mV` gate).

### 1.2 `pt_pll_ring` v12 (`analog/timing/pll_ring.spice`, 804 leaf FETs/resistors + 20 trunk `DANT` diodes = 824 devices)
- **Reconciled Schematic-to-Layout Parity**: Includes `generated/fast/ct_ring9_kx2.spice` (V9 stage-0 `C0b` clamp removed + V11 `2x` keepers `KN=2u / KP=4u`) and `XVF` (`pt_vfloor` r2).
- **`pt_lock2` True Non-Overlap Phase-Error Lock Detector** (replaces V11's 9-element `ORUD = UP | DN` detector):
  - `XLUI`, `XLDI` (`pt_t_inv1`) buffer `UP -> LUPB` and `DN -> LDNB` locally without loading sensitive CP gates `UPB`/`DNB`.
  - Non-overlap discharge `(UP & ~DN) | (DN & ~UP)` (`XLD1/XLD1B` + `XLD2/XLD2B` `nfet_03v3 w=1.5u l=1u` + `XLDE` `nfet_03v3 w=2u l=0.28u` gated by `PEN`) completely rejects the `3.1–4.3 ns` PFD anti-backlash reset overlap pulse.
  - `XLU` (`pfet_03v3 w=0.75u l=4u` gated by `PENB`), `~1.12 pF` MOS filter cap (`XLC 4u x 10u` + `XLCB 10u x 10u m=2`), `XLK` (`ENB` reset clamp), CMOS Schmitt trigger (`XLSP1/XLSP2/XLSPF` + `XLSN1/XLSN2/XLSNF` `w=2u l=0.28u`, `V_IL / V_IH ~ 0.90 V / 1.83 V` -> `LKB`), and `XLN` (`pt_t_nor2(LKB, ENB) -> LOCK`).
  - When `HOLD = 1` (`HOLDS = 1`), `PEN = 0` and `PENB = VDD` tri-state `LK`, retaining `0` when unlocked from `t = 0` and retaining `1` across post-lock CDR handover. **Open risk (Judge finding 1, not closed by this PR):** during `HOLD` both `XLU` (`PENB`) and `XLDE` (`PEN`) are off, so `LK` floats on the ~1.12 pF cap with no DC path. Retention is demonstrated only for the `650 ns` `HOLD` at TT 27 C in `records/lock_controls.json` (`c_postlock_hold1_handover_tt`, `lk_integrator 2.4386 -> 2.4202 V`); it is **not** established for a realistic handover duration or at the 85 C hot corner, where extrapolated leakage could cross `V_IL` (`~0.90 V`) within microseconds. A static hold (keeper `LKB -> LK` or latching `LOCK` on the `HOLDS` edge) or a hot-corner long-`HOLD` simulation is required before this row of the risk register is relaxed.

---

## 2. Surgical GDS Layout ECO & `TIM-39` Compliance

Built deterministically by `scratch/v12/ring/eco/build_eco_v12.py` and verified by `scratch/v12/ring/eco/check_invariants.py` (`records/layout_invariants.json`):

- **Exact Outline & Pin Parity**:
  - `pt_pll_ring` bbox: `[-11.92, -128.98, 208.85, 664.55]` (`220.77 x 793.53 um`, **`0.000 um` delta** vs `pll_ring_kx2_vf.gds`).
  - Boundary pin frame XOR: **`0.0 um^2`**; all 34 pin pads/labels XOR: **`0.0 um^2`**; M5 power straps XOR: **`0.0 um^2`**; `ATB_VCTRL` M5 (`x = 60.00 um`, `y = 199.14..659.94 um`) XOR: **`0.0 um^2`**.
- **Subcell Placements & `TIM-39` Partitioning**:
  - `pt_pll_ring__pt_vfloor`: `[41.50, 382.20, 112.93, 415.64]` (in-place at origin `(40.0, 382.2)`, internal `*/10` labels stripped, clean `2 um` M5 strap joins at `x = 45, 48`).
  - `pt_pll_ring__pt_lock2w` (switching `XLUI`, `XLDI`, `XLD1/1B`, `XLD2/2B`, `XLDE`): `[1.50, 438.00, 33.90, 468.66]` (**strictly west of `x = 52 um`**, `max_x = 33.90 um`). `UP` crosses `x = 60` at `y = 169.64 um` (`29.5 um` below `ATB_VCTRL` bottom `199.14 um`) onto west M5 `x = 36.00 um`; `PEN` rises on west M5 `x = 37.00 um`; dead upper M5 stubs on `DN` (`x = 52.20`, `656.49 -> 465.45 um`) and `UP` (`x = 108.60`, `655.05 -> 203.92 um`) are trimmed.
  - `pt_pll_ring__pt_lock2c` (`XLU`, `1.12 pF` cap, `XLK`): `[121.50, 396.60, 186.78, 418.96]` (**strictly east of `x = 65 um`**, `min_x = 121.50 um`).
  - `pt_pll_ring__pt_lock2s` (CMOS Schmitt trigger + `XLN`): `[121.50, 284.10, 185.30, 303.34]` (**strictly east of `x = 65 um`**, `min_x = 121.50 um`).
  - **Single `pt_lock2` Crossing of `x = 60.00 um`**: Only the quiet DC integrator node `LK` crosses `ATB_VCTRL` perpendicularly on Metal4 at `y = 461.60 um` (`0.0723 fF` coupling); the geometric `x = 60` crossings of V11's `UP` (`654.83 um`) and `ORUD` (`656.99 um`) are removed from the `pt_lock2` partition. Note `UP-ATB_VCTRL` coupling is **unchanged** (`1.9478 fF` in both V11 and V12, `records/rcx.json`): `UP` still couples to `ATB_VCTRL` elsewhere (PFD/charge-pump routing), and `check_invariants.py` measures crossings geometrically without net identity, so this is not a claimed `UP` coupling reduction.

---

## 3. Physical DRC, True LVS & Full Magic R+C Extraction

| Check | Script & Record | Result |
|---|---|---|
| **KLayout DRC (Main FEOL+BEOL)** | `eco/run_drc.py` -> `records/drc.json` | **`0` violations** (`decks=all,-antenna,-density,-cup`, KLayout 0.30.12) |
| **KLayout DRC (Antenna)** | `eco/run_drc.py` -> `records/drc.json` | **`0` violations** (`decks=antenna`) |
| **KLayout DRC (Block Density)** | `eco/run_drc.py` -> `records/drc.json` | Non-regression parity with V11 unfilled block macro (8 whole-macro categories filled at chip top) |
| **Magic Full DRC (`drc(full)`)** | `eco/run_drc.py` -> `records/drc.json` | **`0` violations** (`[INFO] COUNT: 0`, Magic 8.3.678, `magic_drc.tcl`) |
| **Netgen True LVS vs `pll_ring.spice`** | `eco/run_lvs.py` -> `records/lvs.json` | **`Final result: Circuits match uniquely.`** (`739 == 739` merged devices, `363 == 363` nets, `0` property/pin errors) |
| **KLayout True LVS (`gf180mcu.lvs`)** | `eco/run_lvs.py` -> `records/lvs.json` | **`INFO : Congratulations! Netlists match.`** (`824` leaf devices: `417` PFET, `385` NFET, `2` `ppolyf_u_1k`, `20` `diode_nd2ps_03v3`) |
| **Seeded Negative Controls (x2)** | `eco/run_lvs.py` -> `records/lvs.json` | Both `neg_wiring` (`XLDE` gate `PEN -> EN`) and `neg_sizing` (`XLU` `L=4u -> 5u`) **REJECTED** by both Netgen and KLayout LVS |
| **Full Magic `diag` R+C Extraction** | `eco/run_rcx.py` -> `records/rcx.json` | `7,588` resistors (`239/245` routed nets resisted, supplies resisted), `5.810 pF` ground C (`max_rel_err = 3e-6`), `3.731 pF` coupling C, exact 34-port order match |
| **`TIM-39` `DN-ATB_VCTRL` Coupling** | `eco/run_rcx.py` -> `records/rcx.json` | **`4.7101 fF`** (`<= 7.6 fF` limit; **`-38.7%` reduction** vs V11's `7.6784 fF`; `ORUD-ATB_VCTRL` `0.1281 fF -> 0.00 fF` (V11 `ENB-ATB_VCTRL` is a separate net at `1.0296 fF`; an earlier revision mislabelled `ENB` as `ORUD`); `LK-ATB_VCTRL` `0.0723 fF`) |

---

## 4. Extracted R+C `ngspice` Signoff Suite (`pll_ring_v12.rc.spice.gz`)

All simulations run on the actual GDS-extracted `scratch/v12/ring/eco/pll_ring_v12.rc.spice.gz` (`efde47f7...`).

### 4.1 Wired `600 MHz / 16` Unforced `1.3 us` (`records/wired_600_unforced.json`) & `TIM-13` Spread (`records/tim13_tt_spread.json`)

| Corner | `PH0` Late MHz | Division (`/16`) | Abrupt Stalls | `LOCK` First Rise | `LOCK` Falls / Sustain | `VCTRL` Late pp (`mV`) | `VFG` Min (`V`) | `VFG` Bounce (`mV pp`) | Closed-Loop 8-Phase Spread (`ps`) |
|---|---:|---|---:|---:|---|---:|---:|---:|---:|
| **FF** (`27 C`) | `599.79` | `[16,16,16,16,16]` | `0` | `667.28 ns` | `[]` / **`100.0%`** | **`25.52`** *(V11: 36.73)* | **`-0.1525`** *(V11: -0.703)* | **`18.69`** *(V11: 341.6)* | `34.47` |
| **TT** (`27 C`) | `599.87` | `[16,16,16,16,16]` | `0` | `818.27 ns` | `[]` / **`100.0%`** | `27.18` | **`-0.1300`** *(V11: -0.623)* | **`16.38`** *(V11: 350.7)* | **`31.75`** (`<= 36.8`) |
| **SS** (`27 C`) | `600.49` | `[16,16,16,16,16]` | `0` | `1202.05 ns` | `[]` / **`100.0%`** *(V11: 0%)* | `34.76` | **`-0.1167`** *(V11: -0.546)* | **`17.48`** *(V11: 340.8)* | `42.21` |

- **FF Floor-Fight Elimination**: V12 eliminates 100% of V11's FF floor-fight excess ripple above TT (`25.52 mV <= 27.18 mV` TT; inter-pulse floor-fight drift between PFD resets reduced **8.71x** from `6.88 mV` to `0.79 mV`).
- **`TIM-13` TT 8-Phase Spread**: Closed-loop `600 MHz` TT `ptrim`-loaded spread is **`31.750 ps <= 36.8 ps`** (`30.616 ps` open-loop `60 fF` at `570 MHz`; `62.188 ps` vs V11 `60.915 ps` non-regression at `VCTRL = 1.0551 V` / `382.6 MHz`).

### 4.2 RF `640 MHz / 16` Full Multi-Block R+C Cold Start & Warm-Restart (`records/rf_640_cold_and_restart.json`)

Co-simulated with `pt_cdr`, `pt_prescale`, `pt_clockmux`, routed SPEF interconnect, and regulated `pt_pll_vreg2` `tx`/`rx` board-rail PWL waveforms (`3.3 V` VIN on `ff`/`tt`, `3.5 V` VIN on `ss` in both cold start and warm-restart). On `ss` (`32 C`, where `pt_pll_vreg2` `rx` droops to `2.77–2.83 V`), `pt_lock2` accurately withholds `LOCK` while the loop rings through `648.7 -> 626.2 MHz` at `1.6–2.0 us` and asserts a single clean `100.0%`-sustained `LOCK` rise at `2.38 us` as `PH0` settles to `640 MHz` (both `1.6 us` checkpoints and `2.8 us` settled windows are recorded):

| Run | Supply (`V`) | `PH0` Late MHz | `HF` Late MHz | `HF` & `FBCK` Div | Abrupt Pauses | Off-Window `LOCK` (`V`) | `LOCK` Rise (`ns`) | `LOCK` Falls / Sustain | `VFG_min` (`V`) |
|---|---:|---:|---:|---|---:|---|---:|---|---:|
| `rf_cold_ff` (`1.6 us`) | `3.3` | `640.63` | `40.001` | `[16, 16, 16]` | `0` | n/a | `697.75` | `[]` / **`100.0%`** | **`-0.0000`** |
| `rf_cold_tt` (`1.6 us`) | `3.3` | `640.41` | `40.005` | `[16, 16, 16]` | `0` | n/a | `1027.57` | `[]` / **`100.0%`** | **`-0.0000`** |
| `rf_cold_ss` (`2.8 us`) | `3.5` | `641.49` | `40.084` | `[16, 16, 16]` | `0` | n/a | `2382.64` | `[]` / **`100.0%`** | **`-0.0000`** |
| `rf_restart_ff` (`1.6 us` 2nd) | `3.3` | `640.56` | `39.998` | `[16, 16, 16]` | `0` | `[0.0116, 0.0132]` | `674.84` | `[]` / **`100.0%`** | **`-0.0000`** |
| `rf_restart_tt` (`1.6 us` 2nd) | `3.3` | `640.47` | `40.001` | `[16, 16, 16]` | `0` | `[0.0078, 0.0089]` | `1053.73` | `[]` / **`100.0%`** | **`-0.0000`** |
| `rf_restart_ss` (`2.8 us` 2nd) | `3.5` | `641.50` | `40.090` | `[16, 16, 16]` | `0` | `[0.0071, 0.0081]` | `2375.46` | `[]` / **`100.0%`** | **`-0.0000`** |

### 4.3 Low-`VCTRL` `480 MHz / 10` FF (`10 uA` CP) (`records/low_vctrl_480_n10_ff.json`)
- **V12 (`pll_ring_v12.rc.spice.gz`)**: `PH0 = 480.38 MHz`, `FBCK = 48.00 MHz`, `div = [10,10,10,10,10,10,10]`, `0` stalls, `VCTRL = 0.9145 V`, **`VCTRL` ripple = `25.161 mV pp` (`< 45 mV pp` gate; `2.71x` lower than V11's `68.1 mV pp` worst-case FF knee fight and `1.69x` lower than V11's `42.594 mV pp` on the identical `2.95 V / 27 C` deck)**, `LOCK` single clean rise at `778.28 ns` with **`100.0%` sustain** (vs **`0.0%` `LOCK`** on V11).

### 4.4 Cold-Filter Stress `FF -40 C` (`records/cold_filter_ff_m40c.json`)
- **`FF -40 C` Unforced `1.3 us`**: `PH0 = 599.78 MHz`, `div = [16,16,16,16,16]`, **`0` abrupt stalls** (`max_gap = 3.60 ns`, `0` periods `> 5 ns`), `VCTRL` ripple = `24.38 mV pp`, `VFG_min = -0.1409 V`, `LOCK` single clean rise at `643.45 ns` with **`100.0%` sustain (`falls = []`)**.

### 4.5 Three Lock-Detector Controls (`records/lock_controls.json`, TT R+C)
1. **(a) Cycle-Slipping Unlocked (`VCTRL` forced above lock band vs `37.5 MHz` / `600 MHz` target, TT `1.3 us`)**: `LK` peaks at `0.7775 V` (`> 1.05 V` margin below Schmitt `V_IH ~ 1.83 V`) -> **`0.0%` `LOCK` (`rises = []`)**.
2. **(b) Cold `HOLD = 1` Unlocked (`t = 0..1.3 us`, TT)**: `HOLDS = 2.938 V`, `LK <= 0.1685 V` -> **`0.0%` `LOCK` (`rises = []`)**.
3. **(c) Post-Lock `HOLD = 1` CDR Handover (`0..950 ns` PFD lock, `950..1600 ns` `HOLD = 1`, TT)**: `LOCK` rises once at `818.26 ns`; after `HOLD = 1` latches `HOLDS = 2.934 V`, `PEN`/`PENB` freeze `LK` at `2.419–2.420 V` and `VCTRL` holds `PH0 = 596.17 MHz` -> **`100.0%` `LOCK` retained (`falls = []`) over this `650 ns` `HOLD` at TT 27 C only**. Not evidenced for longer `HOLD` or the 85 C corner (see the open risk in §1.2).

---

## 5. `pt_pll_ring_core` (TX Ring) Assessment (`records/pll_ring_core_assessment.json`)

Inspecting `analog/timing/generated/pll_ring_core.gds` (`sha256: ff4eaad6...`) against `pll_ring_kx2_vf.gds` (`eco/assess_pll_ring_core.py`) confirms **`pt_pll_ring_core` does NOT share `pt_pll_ring`'s floorplan or routing corridors**:
1. Different outline & placement grid: `pt_pll_ring_core` is `r12-grid` (`260.6 x 385.56 um`, `bbox [1.5, 0.0, 262.1, 385.56]`, 28 cells, 21 pins, `ct_phbuf8x` phase buffer, no `pt_pll_ring_ft`), vs `pt_pll_ring` (`220.77 x 793.53 um`, `bbox [-11.92, -128.98, 208.85, 664.55]`, 61 cells, 34 pins).
2. `70 um` periodic chip-grid Metal5 keepout channels (`m5_keep = 70` with `0 um^2` M5 permitted in channels) and `ATB_VCTRL` at `x = 190.0 um` / `DN` at `x = 173.4 um` (vs `x = 60.0` / `52.2 um`).
3. Per `spec/v11-plan.md` and `scratch/v11/ring/README.md`, `pt_pll_ring_core` is intentionally **kept untouched** (`decision = KEEP_UNTOUCHED`) to guarantee zero layout perturbation on TX `TIM-13` (`35.1 ps`) and `WTX-08`.

---

## 6. Reproduction Commands

```sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
# The scripts default these to the author's workstation; set them for your host:
export KLAYOUT_BIN=/path/to/klayout NETGEN_BIN=/path/to/netgen MAGIC_BIN=/path/to/magic PDK_ROOT=/path/to/pdk
# Magic: records were produced with 8.3.678; other versions may differ slightly.
python3 scratch/v12/ring/eco/build_eco_v12.py
klayout -b -r scratch/v12/ring/eco/check_invariants.py
python3 scratch/v12/ring/eco/run_drc.py
python3 scratch/v12/ring/eco/run_lvs.py
python3 scratch/v12/ring/eco/run_rcx.py
klayout -b -r scratch/v12/ring/eco/assess_pll_ring_core.py
python3 scratch/v12/ring/sim/run_wired_suite.py
python3 scratch/v12/ring/sim/run_rf_suite.py
python3 scratch/v12/ring/sim/verify_all_records.py
```
