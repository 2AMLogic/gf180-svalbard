# V12 Shared PLL Ring ECO (`pt_pll_ring`): `pt_vfloor` r2 + `pt_lock2`

## Status: STAGED, not published

This ECO is **staged** under `scratch/v12/ring/`. It is **not** published into `analog/timing/generated/pll_ring.{gds,ext,lvs,rc}.spice`, `generated/fast/ct_ring9_kx2.spice`, `integration/release/notes-wired.md` or `spec/risk-register.md`, so `integration/signoff/precheck/blocks.json` and `verification/mod05/wired/pt_pll_ring.json` still consume the v11 macro and neither `pt_wired` nor `pt_rf` is upgraded by this PR. Publication (following the `ec733dea` v11 precedent, with full-chip parity evidence) is a separate step and is gated on the `pt_lock2` `HOLD` retention risk in §1.2. The static `LK` keeper `XLKP` is now in the schematic and the staged layout and passes DRC/LVS/RCX (§3); its discriminating evidence is **not** complete (§4.5, §4.6): the wired-harness lock controls on the keeper netlist and the 85 C harness hand-over are still open, so the risk is not yet closed.

## Executive Summary

V12 upgrades the shared 8-phase CDR / line-PLL macro `pt_pll_ring` via an in-place surgical GDS layout ECO (`scratch/v12/ring/eco/pll_ring_v12.gds`) starting from V11's `scratch/v11/ring/eco/pll_ring_kx2_vf.gds` (`3b2023c9...`), with 100% schematic-accurate SPICE sources (`analog/timing/vfloor.spice` and `analog/timing/pll_ring.spice`), `0.000 um` outline/pin/M5-strap parity, `0` DRC violations (KLayout foundry FEOL+BEOL, KLayout antenna, Magic `drc(full)`), dual-engine true schematic-vs-layout LVS unique match (Magic+Netgen and KLayout `gf180mcu.lvs`, plus 3 rejected negative controls), full Magic `diag` R+C extraction (`pll_ring_v12.rc.spice.gz`), and 3-corner R+C `ngspice` signoff across both Wired and RF harnesses (run on the pre-keeper netlist, see §4).

### Primary Artifacts & SHA-256 Digests

| Artifact | Path | SHA-256 |
|---|---|---|
| `pt_vfloor` r2 schematic | `projects/programmable_transceiver_platform/analog/timing/vfloor.spice` | `5a479d6d6bb18702d0c001d9fdadc532d040848c438ee99de8bcc97d95dedf8a` |
| `pt_pll_ring` v12 schematic | `projects/programmable_transceiver_platform/analog/timing/pll_ring.spice` | `a60b0e77ec62352be50dfa5db1c1ea38bc48634485ce09dcf8a1fe3a548f5ea6` |
| *(note)* | `records/lvs.json` `schematic_sha256` | is the LVS'd `pll_ring.spice` including the `XLKP` HOLD keeper and its `pt_lock2` comment block. |
| V12 macro GDS (`pt_pll_ring`) | `scratch/v12/ring/eco/pll_ring_v12.gds` | `a1da49af2050be87bdb6ffb6c5d3e2cef819ef1c41c545429e2e23824e4f7431` |
| V12 full R+C netlist (`.gz`) | `scratch/v12/ring/eco/pll_ring_v12.rc.spice.gz` | `149c3f188067d7fc3d16afd8ca7add2da104724d12c2399e7438b19cc799d306` |
| V12 full R+C netlist (raw) | *(uncompressed `pll_ring_v12.rc.spice`, 703,602 B)* | `5e7b51a0d17602de098411aa986e437ae7907c17d50dfd30fe19cccdf9e6629b` |
| V12 hierarchical C-only `.ext.spice` | `scratch/v12/ring/eco/pll_ring_v12.ext.spice` | `71694be1bdccdb7516a5d66de596cf62039a623a6d1951186c181c471e92071c` |
| V12 hierarchical `.lvs.spice` | `scratch/v12/ring/eco/pll_ring_v12.lvs.spice` | `ea196803522353860f754b39832d497ae5ba880b42083663f90d41865f00c626` |
| *(negative control)* | pre-keeper R+C netlist | `scratch/v12/ring/eco/pll_ring_v12_nokeep.rc.spice.gz`, `efde47f79e12e09f4b7c9e19393541f7bf9282ecaaabd3928c34f02036c67978` (the first V12 ECO before `XLKP`; the §4.1-4.5 records were produced on it) |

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

### 1.2 `pt_pll_ring` v12 (`analog/timing/pll_ring.spice`, 805 leaf FETs/resistors + 20 trunk `DANT` diodes = 825 devices)
- **Reconciled Schematic-to-Layout Parity**: Includes `generated/fast/ct_ring9_kx2.spice` (V9 stage-0 `C0b` clamp removed + V11 `2x` keepers `KN=2u / KP=4u`) and `XVF` (`pt_vfloor` r2).
- **`pt_lock2` True Non-Overlap Phase-Error Lock Detector** (replaces V11's 9-element `ORUD = UP | DN` detector):
  - `XLUI`, `XLDI` (`pt_t_inv1`) buffer `UP -> LUPB` and `DN -> LDNB` locally without loading sensitive CP gates `UPB`/`DNB`.
  - Non-overlap discharge `(UP & ~DN) | (DN & ~UP)` (`XLD1/XLD1B` + `XLD2/XLD2B` `nfet_03v3 w=1.5u l=1u` + `XLDE` `nfet_03v3 w=2u l=0.28u` gated by `PEN`) completely rejects the `3.1–4.3 ns` PFD anti-backlash reset overlap pulse.
  - `XLU` (`pfet_03v3 w=0.75u l=4u` gated by `PENB`), `~1.12 pF` MOS filter cap (`XLC 4u x 10u` + `XLCB 10u x 10u m=2`), `XLK` (`ENB` reset clamp), CMOS Schmitt trigger (`XLSP1/XLSP2/XLSPF` + `XLSN1/XLSN2/XLSNF` `w=2u l=0.28u`, `V_IL / V_IH ~ 0.90 V / 1.83 V` -> `LKB`), and `XLN` (`pt_t_nor2(LKB, ENB) -> LOCK`).
  - When `HOLD = 1` (`HOLDS = 1`), `PEN = 0` and `PENB = VDD` tri-state `LK`, retaining `0` when unlocked from `t = 0` and retaining `1` across post-lock CDR handover.
  - **HOLD keeper `XLKP` (`pfet_03v3 w=0.42u l=4u`, `VDD -> LK`, gate `LKB`; 2026-12-16, closes the V12 `LK`-float-through-`HOLD` risk):** with `HOLDS = 1` both `XLU` (`PENB`) and `XLDE` (`PEN`) are off, so before the keeper `LK` floated on the ~1.12 pF `XLC`/`XLCB` cap with no DC path and drooped `-28.3 mV/us` at TT 27 C (`records/lock_controls.json` `c_postlock_hold1_handover_tt`, pre-keeper netlist), i.e. `LOCK` lost after tens of us and, extrapolated, within about a microsecond at the 85 C junction corner. `XLKP` is on only while `LKB = 0` (`LK` above the Schmitt `V_IH ~ 1.83 V`), so it holds `LK` at `VDD` and `LOCK = 1` for as long as `HOLD` is held; with `LKB = 1` (never locked, or `LK` below `V_IL`) it is off, so an unlocked cold `HOLD` stays `LOCK = 0` and the discharge path still owns `LK` when the loop is unlocked. Block-level evidence so far (`records/hold_retention.json`, §4.6): with the keeper `LOCK` stays high and `LK` rises to `VDD` at TT 27 C and 85 C; the hot-corner and harness evidence that discriminates keeper from pre-keeper is still pending (§4.5). The VCO, charge pump and filter are untouched by the keeper; the §4.1-4.5 signoff decks were not re-run on the keeper netlist in this change (§4.5 lists what remains).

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
  - `pt_pll_ring__pt_lock2s` (CMOS Schmitt trigger + `XLN` + `XLKP`): `[121.50, 284.10, 195.30, 303.34]` (**strictly east of `x = 65 um`**, `min_x = 121.50 um`; the keeper slot extends the cell `10.00 um` further east, still `2.70 um` short of the `x = 198.00 um` right pin frame, which `check_invariants.py` keeps at `0.0 um^2` XOR).
  - **Single `pt_lock2` Crossing of `x = 60.00 um`**: Only the quiet DC integrator node `LK` crosses `ATB_VCTRL` perpendicularly on Metal4 at `y = 461.60 um` (`0.0723 fF` coupling); the geometric `x = 60` crossings of V11's `UP` (`654.83 um`) and `ORUD` (`656.99 um`) are removed from the `pt_lock2` partition. Note `UP-ATB_VCTRL` coupling is **unchanged** (`1.9478 fF` in both V11 and V12, `records/rcx.json`): `UP` still couples to `ATB_VCTRL` elsewhere (PFD/charge-pump routing), and `check_invariants.py` measures crossings geometrically without net identity, so this is not a claimed `UP` coupling reduction.

---

## 3. Physical DRC, True LVS & Full Magic R+C Extraction

| Check | Script & Record | Result |
|---|---|---|
| **KLayout DRC (Main FEOL+BEOL)** | `eco/run_drc.py` -> `records/drc.json` | **`0` violations** (`decks=all,-antenna,-density,-cup`, KLayout 0.30.12) |
| **KLayout DRC (Antenna)** | `eco/run_drc.py` -> `records/drc.json` | **`0` violations** (`decks=antenna`) |
| **KLayout DRC (Block Density)** | `eco/run_drc.py` -> `records/drc.json` | Non-regression parity with V11 unfilled block macro (8 whole-macro categories filled at chip top) |
| **Magic Full DRC (`drc(full)`)** | `eco/run_drc.py` -> `records/drc.json` | **`0` violations** (`[INFO] COUNT: 0`, Magic 8.3.678, `magic_drc.tcl`) |
| **Netgen True LVS vs `pll_ring.spice`** | `eco/run_lvs.py` -> `records/lvs.json` | **`Final result: Circuits match uniquely.`** (`740 == 740` merged devices, `363 == 363` nets, `0` property/pin errors) |
| **KLayout True LVS (`gf180mcu.lvs`)** | `eco/run_lvs.py` -> `records/lvs.json` | **`INFO : Congratulations! Netlists match.`** (`825` leaf devices: `418` PFET, `385` NFET, `2` `ppolyf_u_1k`, `20` `diode_nd2ps_03v3`) |
| **Seeded Negative Controls (x3)** | `eco/run_lvs.py` -> `records/lvs.json` | `neg_wiring` (`XLDE` gate `PEN -> EN`), `neg_sizing` (`XLU` `L=4u -> 5u`) and `neg_keeper` (`XLKP` gate `LKB -> LK`) all **REJECTED** by both Netgen and KLayout LVS |
| **Full Magic `diag` R+C Extraction** | `eco/run_rcx.py` -> `records/rcx.json` | `7,595` resistors (`239/245` routed nets resisted, supplies resisted), `5.818 pF` ground C (`max_rel_err = 3e-6`), `3.740 pF` coupling C, exact 34-port order match |
| **`TIM-39` `DN-ATB_VCTRL` Coupling** | `eco/run_rcx.py` -> `records/rcx.json` | **`4.7101 fF`** (`<= 7.6 fF` limit; **`-38.7%` reduction** vs V11's `7.6784 fF`; `ORUD-ATB_VCTRL` `0.1281 fF -> 0.00 fF` (V11 `ENB-ATB_VCTRL` is a separate net at `1.0296 fF`; an earlier revision mislabelled `ENB` as `ORUD`); `LK-ATB_VCTRL` `0.0723 fF`; both unchanged by the keeper) |

---

## 4. Extracted R+C `ngspice` Signoff Suite

**Netlist status of the §4.1-4.5 records.** Those records were produced on the first V12 ECO netlist (`pll_ring_v12_nokeep.rc.spice.gz`, `efde47f7...`), before the `XLKP` HOLD keeper was added. The keeper changes only `pt_lock2` (§1.2): the VCO, charge pump, filter, dividers and phase buffers are device- and net-identical and the TIM-39 couplings are unchanged (§3), so the records remain the signoff evidence of record for those blocks. They are **not** keeper-netlist runs: before publication every deck must be re-run on `pll_ring_v12.rc.spice.gz` (`149c3f18...`), together with the lock controls of §4.5. That re-run belongs on the batch fleet (`klt sim`, `KLT_SIM_BACKEND=batch`; one wired-harness deck is 30-50 min of single-core `ngspice`), and the 2026-12-16 submit failed at fleet launch (`batch-fleet-provision.sh launch failed ... no subnets resolved — set BATCH_SUBNET_IDS or check the default VPC`), so it is an open item of the keeper change (#9). §4.6 is the keeper-netlist evidence that did not need the fleet.

### 4.1-4.5 (pre-keeper netlist `pll_ring_v12_nokeep.rc.spice.gz`, `efde47f7...`)

All simulations run on the GDS-extracted first V12 ECO netlist (`efde47f7...`).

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

### 4.5 Lock-Detector Controls (`records/lock_controls.json`, TT R+C, pre-keeper netlist)
1. **(a) Cycle-Slipping Unlocked (`VCTRL` forced above lock band vs `37.5 MHz` / `600 MHz` target, TT `1.3 us`)**: `LK` peaks at `0.7775 V` (`> 1.05 V` margin below Schmitt `V_IH ~ 1.83 V`) -> **`0.0%` `LOCK` (`rises = []`)**.
2. **(b) Cold `HOLD = 1` Unlocked (`t = 0..1.3 us`, TT)**: `HOLDS = 2.938 V`, `LK <= 0.1685 V` -> **`0.0%` `LOCK` (`rises = []`)**.
3. **(c) Post-Lock `HOLD = 1` CDR Handover (`0..950 ns` PFD lock, `950..1600 ns` `HOLD = 1`, TT)**: `LOCK` rises once at `818.26 ns`; after `HOLD = 1` latches `HOLDS = 2.934 V`, `PEN`/`PENB` freeze `LK` at `2.419–2.420 V` and `VCTRL` holds `PH0 = 596.17 MHz` -> **`100.0%` `LOCK` retained (`falls = []`) over this `650 ns` `HOLD` at TT 27 C only**. Not evidenced for longer `HOLD` or the 85 C corner (see the open risk in §1.2).
4. **(d) Post-Lock Cycle-Slip Release (defined, not yet run)**: lock on the PFD until `950 ns`, then force `VCTRL` to the `664.5 MHz` voltage; `LOCK` must fall and stay `0` (`run_wired_suite.py` mode `postlock_cycleslip_vctrl_*`). It is the control that proves the `XLKP` keeper does not hold a stale `LOCK`: (a) never reaches `V_IH`, so the keeper is off there.

**Status of the controls on the keeper netlist (`149c3f18...`): pending.** `scratch/v12/ring/sim/run_lock_keeper.py` renders (a)-(d) plus the 85 C `handover_hold1` with and without the keeper as `klt sim` deck lists and rewrites `lock_controls.json`; the fleet launch failed on 2026-12-16 (see the note at the top of §4), so the record above is still the pre-keeper run. The three controls above were not repeated on the keeper netlist, and no claim about them on the keeper netlist is made here.

### 4.6 `HOLD` Retention with the `XLKP` Keeper (`records/hold_retention.json`, keeper netlist `149c3f18...`)

Deck (`run_lock_keeper.build_block_deck`, `pt_pll_ring` alone on its R+C netlist, 34 ports, `VDD = 2.95 V`, 37.5 MHz reference): PFD lock from `t = 0`, `HOLD = 1` at `950 ns` (latched on the next reference falling edge, control (c) of §4.5; the 85 C decks ask for it at `1300 ns` because the loop locks later there), `IBIAS = 0` 350 ns later so the ring and the charge pump stop while the lock detector stays frozen in `HOLD`, reference stopped 20 ns after that, transient to `31 us` (max step `5 ns`: LTE-bound while the ring runs). `LK` is probed at `xpll.a_1200_91220.n0`, `LKB` at `xpll.a_26312_57536.t1`, `HOLDS` at `xpll.xhf.q.t0`. The negative controls are the same decks on the pre-keeper netlist `pll_ring_v12_nokeep.rc.spice.gz` (`efde47f7...`).

As run on 2026-12-16: three single-corner `ngspice -b` probes, one pinned core each, transient to `3 us`, all with `HOLD` requested at `950 ns` (the multi-deck `klt sim` lists were **not** run locally; the fleet launch failed as above). Ring-running `HOLD` window 1020-1300 ns, static `HOLD` window 1.3-3.0 us.

| Deck | Netlist | Corner | `LOCK` first rise (ns) | `LK` 800-940 ns (V) | Ring-running `HOLD`: `LK` min / max (V), `LOCK` | Static `HOLD`: `LK` start / min / end (V) | `LK` droop (mV/us) | `LOCK` min (V) / sustained | `LOCK` falls (ns) |
|---|---|---|---:|---|---|---|---:|---|---|
| `blk_keep_tt27` | keeper | TT, 27 C | 793.95 | 1.838 / 2.659 | 2.815 / 2.916, 100.0 % | 2.9043 / 2.9037 / 2.9316 | -2.4 | 2.924 / 100.0 % | none |
| `blk_keep_tt85` | keeper | TT, 85 C | 982.76 | 0.902 / 1.529 | 1.909 / 2.633, 100.0 % | 2.6323 / 2.6323 / 2.9321 | -39.1 | 2.924 / 100.0 % | none |
| `blk_nokeep_tt85_neg` | pre-keeper | TT, 85 C (negative control) | 980.71 | 0.904 / 1.534 | 1.768 / 1.782, 100.0 % | 1.7685 / 1.7613 / 1.7642 | +3.3 | 2.924 / 100.0 % | none |

**Reading the result (inconclusive; `records/hold_retention.json` keeps `block_level_pass = False`, `pass = False`).**

- Keeper, TT 27 C (`retained = True`): locked at 793.95 ns; `LOCK` is sustained 100 % through both `HOLD` windows while `LK` rises to `VDD` (2.904 -> 2.932 V, -2.4 mV/us). The keeper gives `LK` the DC path it lacked.
- Keeper, TT 85 C (`retained = False`): at 85 C the loop is still acquiring when `HOLD` is requested at 950 ns (`LOCK` rises at 982.76 ns, inside the reference-edge latch delay), so the deck misses its own "locked before `HOLD`" precondition. After that rise `LK` only rises (1.909 -> 2.932 V) and `LOCK` is sustained 100 %, i.e. retention after the rise is observed but not graded as a pass. The 85 C decks in `run_lock_keeper.py` now request `HOLD` at 1300 ns; that run is pending.
- Negative control, pre-keeper netlist at TT 85 C: `LK` does **not** droop in this deck (1.7685 -> 1.7642 V over 1.7 us, +3.3 mV/us) and `LOCK` stays high (`discriminates = False`). The `-28.3 mV/us` of §4.5 (c) is measured in the wired harness with the ring, the `pt_cdr` pump and the reference running; it is not reproduced block-level at 85 C, so it is not intrinsic `pt_lock2` leakage and its temperature scaling is unknown. It has to be measured where it occurs: the 85 C `handover_hold1` decks (keeper and pre-keeper) of `run_lock_keeper.py`, pending on the fleet.
- Net effect: the circuit change and its physical verification are complete (§1.2, §3), the keeper demonstrably holds `LK` once `LKB = 0`, but the discriminating hot-corner evidence (AC1's controls (a)-(d), the 85 C harness hand-over) is still open. The ECO stays staged and unpublished.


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
# 2026-12-16 keeper records: an open_pdks gf180mcuD install (f6eeac7d build), Magic 8.3.678 and Netgen 1.5.323
# reproduce the author's pre-keeper records (lvs.spice byte-identical, R+C netlist equal up to node ordering).
# With the volare c6d73a35 install Magic 8.3.678/8.3.683 segfault in `extresist all` on this block, KLayout
# `gf180mcu.lvs` reports a mismatch and Netgen 1.5.133 reports property errors, all on the unchanged pre-keeper GDS.
export NETGEN_BIN=/path/to/netgen-1.5.323/bin/netgen NGSPICE_BIN=/path/to/ngspice
python3 scratch/v12/ring/eco/build_eco_v12.py
klayout -b -r scratch/v12/ring/eco/check_invariants.py
python3 scratch/v12/ring/eco/run_drc.py
python3 scratch/v12/ring/eco/run_lvs.py
python3 scratch/v12/ring/eco/run_rcx.py
klayout -b -r scratch/v12/ring/eco/assess_pll_ring_core.py
python3 scratch/v12/ring/sim/run_wired_suite.py
python3 scratch/v12/ring/sim/run_rf_suite.py
# pt_lock2 HOLD keeper: lock controls (a)-(d), 85 C hand-over and block-level HOLD retention (klt sim deck lists;
# multi-unit lists go to the batch fleet, KLT_SIM_BACKEND=batch, with --wait-for-capacity 600)
python3 scratch/v12/ring/sim/run_lock_keeper.py all
python3 scratch/v12/ring/sim/verify_all_records.py
```
