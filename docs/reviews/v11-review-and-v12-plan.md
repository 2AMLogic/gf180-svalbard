# Svalbard GF180MCU V11 Engineering Review, Manufacturing Certification & V12 Handoff Plan

**Date:** 2026-12-15  
**Scope:** `pt_wired` (`pt_wired-v11`) and `pt_rf` (`pt_rf-v11`) — GF180MCU (`gf180mcuD`, 5LM 11K, MIM Option B, `1x1` wafer.space COB carrier)  
**Release Tag Commit:** `7bbada15` (Verification & Tooling Closure Branch: `feature/v11-manufacturing-closure`)

| Chip | GitHub Release Tag | Filled Release GDS (`pt_chip_top.gds`) SHA-256 | Unfilled Assembled GDS SHA-256 | Precheck `1.8.3` (`--cob`) | Release Gate |
|---|---|---|---|---|---|
| `pt_wired` | `pt_wired-v11` | `bfc44723283e92f11f95fa3b7475d339b9f665048ac1a28e8f792cbdf25353c2` | `3587ceb72a5139423961b76db0dd3e14ea08da94dc69a0cb9012cbaaf875ce87` | `17/17` stages PASS (`0` violations) | `READY` (`0` fail, `123` erratum) |
| `pt_rf` | `pt_rf-v11` | `e13e35256ebcd9a8748b64235be08c89abea54f7c031a42d619004b8edfe687b` | `ba5b247c7e6613276f99cf8247be90df720c7e3837abb1c7bbc2ef2a05513cfc` | `17/17` stages PASS (`0` violations) | `READY` (`0` fail, `100` erratum) |

---

## 1. Chronological Post-Mortem (`v0` → `v11`)

### 1.1 Release Trajectory Across Twelve Tapeout Iterations

| Version | `pt_wired` Filled GDS / Errata Rows | `pt_rf` Filled GDS / Errata Rows | Cycle Time (Plan → Actual) | Key Architectural / Physical Changes & Outcome |
|---|---|---|---|---|
| **v0** | `ddc318d9` / 135 | `ad917cf1` / 165 | ~21 days | Risk-accepted dual-die baseline on fixed 74-bond 70-pin wafer.space COB carrier; SPI-first boot, per-die supply trim architecture, custom ESD/pad rings. |
| **v1** | `55de0de1` / 160 | `4f38ed73` / 188 | 20 h → ~24 h | Digital safety interlocks, initial full-chip `chip_smoke` layout gate and formal `performance-requirements.json` ledger decoupling functional smoke from spec compliance. |
| **v2** | `84d492a6` / 150 | `8f12a8b7` / 181 | 20 h → ~30 h | Re-hardened 5 V digital macros (`9651fbd0` / `7a6ff91a` on RF; `c94567fc` / `77f10d5f` on Wired) closing 12-corner + full-OCV + `ff_n40C_3v60` hold STA, `CDC-03`, `DIG-11..13`, `ISL-05`, `RFT-08`; established `route_rc_ratchet_v2.txt` after initial NDR route classes missed targets. |
| **v3** | `cad1e588` / 138 | `47289a7b` / 171 | 20 h → ~46 h | Built K1–K11 chip-killer verification suite + Precheck `1.8.2`; native Track 5 silicon fixes (`atb_pad` `2e3e49a9` closing `ESD-08`, `iso_clamp`/`iso_clamp_x4` closing `PDN-19` crowbar, `HMC_Via{1-4}_2X2` 0.06 µm enclosure LEF, `SPC2` SPI spacing); router widening & dense-fill trials went NO-GO (`13,867` pad-opening fill dummies caught by K10). |
| **v4** | `58c22ad9` / 138 | `96068394` / 168 | 20 h → ~28 h | Drawn `PDN-18` power trunk straps (`-94%` to `-98%` rail resistance vs v3), `KSET=analog` fill keep-outs (`INT-40` closed on both chips), `pt_lo_txbuf` `35572e00` (`RFT-06`). |
| **v5** | `20572b22` / 137 | `b60249c3` / 165 | 24 h → 31 h | Closed `LO-04` (`pt_lc_qvco5` `68b92149`, 3.09× TT / 2.54× SS startup margin), `LO-17` (`pt_lo_mmd` `3436200d`, 49/49 odd+even `N_reg`), `PDN-13` (`0` K2IR errors on both chips), and `SPC3/SPC4` `spi_mosi` keepaway (`-95.8%` coupling); `pt_core` `HL-06` re-harden failed timing gate and reverted to v2 macro. |
| **v6** | `b13ff463` / 134 | `a908d265` / 163 | 24 h → 37 h | Closed `TIM-40` (`pt_pll_vreg2 r3` split dual-OTA loops on both chips), `WTX-12` (`term_buffer` ECO2), `INT-37` (`atb_pad` `7343c60f` native `LVPWELL`), `LO-14` (`pt_lo_obs`), `LO-16` (`pt_lo_txbuf r6` `27049b2e` eliminating 245 MHz self-oscillation), `MOD-05` sha-bound block audit, and RF-only `SIGW_LNA`+`SIGW` widening; Wired `INT-39` widening aborted on `TXPH[3]` DRT shorts. |
| **v7** | `b13ff463` / 134 | `a908d265` / 165 | 24 h → 5 h | Both layout trials failed (`RFR-19` `pt_lna` internal-metal trial degraded FF common-mode stability; Wired wide-TX route left 2 DRT shorts and 386 µm M1); reshipped v6 GDS bytes unchanged with `VER-KL1` errata fixes. |
| **v8** | `b13ff463` / 134 | `a908d265` / 165 | 24 h → 5 h | All four router-level Metal1-elimination trials (3 Wired, 1 RF) failed post-antenna DRT/ratchet gates (`2–279` shorts); reshipped v6 GDS bytes unchanged and tightened ledger rule requiring shipped-geometry evidence. |
| **v9** | `67dd90ed` / 134 | `93f0647b` / 165 | 24 h → 35 h | Upgraded to `gf180mcu-precheck` `1.8.3` / PDK `18519922`; hand-repaired fixed-route spacing ECOs (`wired-six-a` cutting 6 wide TX/HSRX nets `-57..73%` R with `0` M1 & `0` 1-cut vias; RF `7de6a920` clearing 585 main-deck markers across 813 frozen nets); removed `pll_ring` stage-0 clamp (`TIM-13` TX spread `64.6 → 36.8 ps` TT, but CDR startup remained stalled). |
| **v10** | `67dd90ed` / 134 | `93f0647b` / 165 | 24 h → 19 h | Diagnostic-only supplement (`0` GDS changes): root-caused `pt_pll_ring` FF `o0 = o4` even-mode startup latch on 12 ns routed `EN` ramps and 10–54 ns TT/SS `VCTRL` acquisition stalls. |
| **v11** | `bfc44723` / 134 | `e13e3525` / 165 | 24 h | **In-place `pt_pll_ring` macro ECO (`3b2023c9`) on both chips:** 2× cross-coupled keepers (`ct_ring9_kx2`) + switched NMOS `VCTRL` floor (`pt_vfloor`, `analog/timing/vfloor.spice`) swapped into frozen v9 routed layouts via `chipswap.py`, eliminating FF even-mode latch and `VCTRL` under-shoot stalls while preserving 100% of v9 top-level routing. |

### 1.2 What Worked
1. **Mandate-1 "No Dead Chip" Spine Frozen Early (`v0–v2`):** Keeping SPI register access, POR + pad-free SPI rescue (`0xC3A5` bit-bang key in `pt_por_path.sv`), `aosc`, `pt_ring_osc` / `pt_dig_ring` process monitors, island switches, and `ATB0/1` + `CLK_OBS` + `DBG_OBS` independent of payload blocks ensured that digital boot and diagnostics closed across 12 STA corners (`ss 3.15 V` untrimmed) from `v2` onward.
2. **Independent Physical "Chip-Killer" Verification (`K1–K11`, `v3+`):** Extracting connectivity, supply IR drop, pad stacks, boot-path SPICE, floating gates, shuttle invariants, well taps, polarity, dummy-fill touches, and back-powering directly from the streamed GDS—with mandatory seeded negative controls on every check—caught real tapeout killers (`13,867` pad-opening fill dummies in `v3`, `atb_pad` bare 3.3 V gate `ESD-08`, `iso_clamp` crowbar `PDN-19`, `atb_pad` missing `LVPWELL` `INT-37`, `spi_mosi` aggressor undershoot in `v4`).
3. **Pre-Routed Drawn Power Straps & Manual Fixed-Route Spacing ECOs (`v4`, `v9`):** Treating critical switched rails (`PDN-18`) and ultra-wide differential RF/HS trunks (`v9` `wired-six-a` and RF `spacing-eco`) as deterministic geometry verified by DEF/GDS hash manifests outperformed stochastic router parameter tuning every time.

### 1.3 Why Router-Level `INT-39` and Metal1 Retries Failed (`v2`, `v3`, `v6`, `v7`, `v8`)
Across five release cycles, attempting to fix top-level high-frequency trace resistance (`INT-39`) or eliminate `Metal1` usage on wide NDR nets through OpenROAD (`global_route` / `detailed_route` / `repair_antennas`) failed consistently:
- **Global-Guide vs. Detailed-Route Layer Divergence:** Passing `-clock Metal2-Metal5` to OpenROAD constrained global route guides only. Whenever `TritonRoute` encountered dense `pt_digital_macro` east/west/south edge pin-access congestion (~968 pins) or `pt_pdn` / `HOOKMC` via arrays, detailed route legally dropped wide `SIGW` (`0.84–2.64 µm`) trunks down onto `Metal1` (`8.5×` higher sheet resistance than `Metal5`) for up to `386 µm` (`v7` Wired) or across `25/29` declared wide nets (`v6` RF).
- **Hard Layer Bans Triggered Short Cascades (`v8`):** All four `v8` experiments to force wide nets off `Metal1` failed on the post-antenna DEF:
  1. `4 µm` `Metal1` NDR width penalty (`68d443b9`, Wired): still left `67–90 µm` of `Metal1` on `TX_MAIN_P/POST_N/POST_P` plus `2` DRT shorts.
  2. `Metal1` routing obstructions along `SIGW` channels (`02e0a52f`, Wired): left `360 µm` `Metal1` on `TX_POST_P` and `2` DRT shorts.
  3. Hard `Metal2` minimum routing layer (`f1bdf327` Wired / `162ad60c` RF): achieved `0.00 µm` `Metal1`, but starved macro pin access and `repair_antennas` diode jumpers, exploding to **`49` DRT shorts** on Wired (`8/15` protected nets degraded) and **`279` DRT shorts** on RF (`7/27` protected nets degraded).
- **Lesson:** On a congested 5LM mixed-signal die with ~260–295 macros/pads and dense PDN hooks, high-speed RF/SerDes trunks cannot be left to opportunistic detailed routing; they must be pre-routed as frozen `FIXED` DEF trunks with pre-verified pin-access corridors (as succeeded in `v9`).

### 1.4 Why `chipswap.py` Full-OBS Macro ECOs Succeed
In contrast to top-level re-routing, `v11` closed both dies cleanly inside 24 hours by modifying `pt_pll_ring` (`3b2023c9`) inside its frozen `220.8 × 793.5 µm` outline and swapping the cell directly into the signed `v9` layouts via `scratch/v11/ring/tools/chipswap.py`:
- **Full-Macro LEF Obstruction (`OBS`) Invariance:** Because `kl_abstract.py` abstracts analog macros with full-area metal obstructions except at exact boundary pin landing rectangles, no `pt_top_wiring` route ever transits across `pt_pll_ring`'s interior, and every pin coordinate on `pt_pll_ring` remained byte-identical.
- **Scoped Hierarchy Isolation:** `chipswap.py` replaces `pt_pll_ring` / `pt_pll_ring__ct_ring9` while asserting `0` polygon XOR on `pt_pll_ring_core__ct_ring9` (preserving the separate TX ring's `TIM-13` phase spacing) and `0` changes to `routed.def` (`20,756` fixed via cuts and `813` fixed routes on RF; `15/15` protected nets on Wired).
- **Deterministic Physical Closure:** Re-running fill (`KSET=analog`), signoff, K1–K11, and Precheck `1.8.3` converged on the first pass with zero new DRC, antenna, density, or route-ratchet findings.

### 1.5 Why `0 / 223` Ledger Rows Passed Through `v11`
Despite both V11 chips passing `100%` of manufacturing/DRC/precheck/smoke gates (`0` `FAIL` rows), `LEDGER-rf.md` (`0 pass, 100 erratum`) and `LEDGER-wired.md` (`0 pass, 123 erratum`) record `0 / 223` fully graduated requirements for three compounding reasons:
1. **Strict `v8+` Shipped-Geometry Evidence Rule:** After `v5/v6` harness bugs (mis-paired `dn1/dn3` PFD legs in `v4`, recurrence-only PRBS7 scoring accepting all-zero streams in `v6`, clamped `1.65 V` ADC filter inputs in `v9`, and `.ic`/`uic` oscillator precharging in `v10`), the project outlawed graduating any requirement row without full-corner extracted SPICE/STA tied by SHA-256 to the *exact* shipped block and top-level routing SPEF.
2. **Genuine Open Full-Chain Performance Gaps:** Cross-cutting risks (`MOD-00` lack of foundry RF/EM GHz silicon correlation, `INT-39` top-level routing R/C, `PDN-18` switched-rail transients, `HL-06` slow-die host-link div2 cap) plus path-specific gaps (`CNV-09` lack of internal DAC→ADC `rx_direct` loopback, `LO-05`/`XT-08` passive mixer turn-off under buffered LO drive, `RFT-03` HE20 MCS7 `-10 dBm` power vs `-27 dB` EVM trade-off, `WTX-08` nominal-SPEF `48.5 mV` far-end eye, and `WRX-01` `304/2,092` bit mismatches on the `v9` PRBS7 harness) keep system-level rows in `ERRATUM` until silicon characterization or V12 redesign.
3. **Release-Script `shipped_masters={}` Catch-22 (Fixed in Closure):** Even if an individual requirement had been promoted to `"status": "meets", "coverage": "full"` in `performance-requirements.json`, `integration/release/errata.py:78-83` previously hardcoded `shipped_masters={}` when calling `check_ledger()`, which immediately raised a missing-master-SHA failure (`verify_release.py` negative control). Adding `--masters` and `<run_dir>/masters.json` auto-discovery to `errata.py` removes this Catch-22 for V12.

---

## 2. V11 `platform.wafer.space` Run 3 Manufacturing Certification

Both V11 release bundles (`pt_rf-v11` and `pt_wired-v11`) are certified manufacturable for **wafer.space GF180MCU Run 3 (`1x1` COB)** with zero physical violations and all post-release verification gaps closed.

### 2.1 Official Precheck `1.8.3` (`open_pdks` `18519922`, `--cob --slot 1x1`)
Both filled release streams (`e13e3525...` RF, `bfc44723...` Wired) completed all **17 / 17** `gf180mcu-precheck` `1.8.3` stages (`exit_code = 0`, `completed = True`):

| Precheck Stage | `pt_rf-v11` (`e13e3525`) | `pt_wired-v11` (`bfc44723`) | Gate Type |
|---|---|---|---|
| `01-klayout-readlayout` | `done` (3.9 s) | `done` (5.7 s) | Gating, immediate |
| `02-klayout-checktoplevel` (`pt_chip_top`) | `done` (2.1 s) | `done` (2.2 s) | Gating, immediate |
| `03-klayout-checksize` (`3932 × 5122 µm`) | `done` (2.3 s) | `done` (2.5 s) | Gating, immediate |
| `04-klayout-checkpadmask` (`--cob` `mask_1x1.gds`) | `done` (3.5 s, **`0.0 µm²` XOR**) | `done` (4.6 s, **`0.0 µm²` XOR**) | Gating, immediate (`--cob`) |
| `05-klayout-generateid` (QR/project/shuttle ID) | `done` (4.4 s) | `done` (4.3 s) | Gating, immediate (`--cob`) |
| `07/08-klayout-density` | **`0` violations** (2m 57s) | **`0` violations** (4m 22s) | Gating |
| `09/10-klayout-zeroareapolygons` | **`0` violations** (15.5 s) | **`0` violations** (16.2 s) | Gating, immediate |
| `11/12-klayout-antenna` | **`0` violations** (1h 01m) | **`0` violations** (1h 21m) | Gating |
| `13/14-magic-drc` | **`0` violations** (11m 53s) | **`0` violations** (5m 34s) | Informational (`0` actual) |
| `15/16-klayout-drc` (737 foundry categories) | **`0` violations** (3h 05m) | **`0` violations** (2h 02m) | Gating |
| `17-klayout-writelayout` (`precheck_out.oas`) | `done` (8.32 MB) | `done` (9.27 MB) | Output stream |

*Note on PDK `18519922` `diode_2` P&R exclusion:* `gf180mcu_as_sc_mcu7t3v3__diode_2` (present inside the frozen `gf180mcu_ocd_ip__bandgap` and `biasgen` analog hard macros: `49` instances on Wired, `33` on RF) was added to `open_pdks` `18519922`'s standard-cell P&R exclusion list; GDS precheck does not reject hard-macro internal `diode_2` cells, and both streams pass `17/17` stages cleanly.

### 2.2 Pad-Mask XOR, CUP Under-Pad Audit, Dummy-Fill & Whole-Die Well Taps
- **Golden COB Pad Mask (`mask_1x1.gds`) Parity:** **`0.0 µm²` polygon XOR** across all `74 / 74` golden COB bond openings on both chips (`not_open = []`, `extra = []`, `0` pad overlaps).
- **Circuit-Under-Pad (`cup`) & `K3`/`K10` Shuttle Checks:** `0` non-pad-stack shapes under all `92` (`pt_rf`) and `74` (`pt_wired`) pad openings (seeded CUP negative controls caught); `0` dummy-fill shorts, touches, or keep-out intrusions across `738,220` (`pt_rf`) and `1,420,168` (`pt_wired`) dummy shapes (`3/3` seeded `K10` faults caught).
- **Whole-Die Well-Tap & Bulk/Latch-Up Certification (`K8`):** **`5,541 / 5,541`** (`pt_rf`) and **`4,267 / 4,267`** (`pt_wired`) whole-die merged active wells properly tapped (`K8` per-cell audit: `53` SPICE blocks, `4,461` active NWELL / `567` LVPWELL / `2` DNWELL on RF; `3,273` active NWELL / `715` LVPWELL / `3` DNWELL on Wired; `0` cross-instance well merges, `0` P0 findings, `0` errata findings, and both `gds_drop_ntap` and `spice_wrong_bulk` negative controls caught).

### 2.3 True Schematic-vs-Layout LVS Closure on V11 `pt_pll_ring` (`3b2023c9`)
During the V11 24-hour sprint, `pt_pll_ring` (`scratch/v11/ring/eco/pll_ring_kx2_vf.gds`, SHA-256 `3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f`) had been checked only via Mode-B read-back comparison against `.ext.spice` (which retained V9's stale stage-0 clamp `C0b` discrepancy). In this manufacturing closure (`scratch/v11/ring/pll_ring_v11_schematic_lvs.json`):
1. **Exact 808-Device Transistor-Level Schematic Constructed (`scratch/v11/ring/pll_ring_v11_schematic.spice`):** Reconciles `analog/timing/pll_ring.spice` with V9's removed stage-0 clamp `C0b` (`-2` MOS), `ct_ring9_kx2` doubled keepers (`KN = 2 µm`, `KP = 4 µm` across 8 pairs = 16 devices), `pt_vfloor` r1 (`analog/timing/vfloor.spice`: `1` `pfet_03v3` `1 µm / 14 µm` switched bias + `3` `nfet_03v3` diodes/follower), and the `20` physical `diode_nd2ps_03v3` substrate/antenna tap diodes (`786` MOS + `2` `ppolyf_u_1k` + `20` `diode_nd2ps_03v3` = **`808` devices**).
2. **Dual-Extractor Independent LVS Proof:**
   - **Magic `8.3.678` + Netgen `1.5.323` (`gf180mcuD_setup.tcl`):** `"Circuits match uniquely"` — `0` property errors, `359 / 359` nets, `34 / 34` top-level pins matched.
   - **Direct-from-GDS KLayout `0.30.12` `gf180mcu.lvs` (`net_only=false`, `top_lvl_pins=true`):** `"Congratulations! Netlists match."` — **`808 / 808` matched devices**, `0` mismatches.
   - **Seeded Negative Controls (`2 / 2` Caught by Both Tools):** (a) Keeper `XRING_K0a` width mutation (`2 µm → 1 µm`) caught as property error; (b) `pt_vfloor` follower source open (`ATB_VCTRL → VCTRL_OPEN_NEG`) caught as net/topology mismatch (`359` vs `360` nets).

### 2.4 Hardened `K5` Floating-Gate Audit & `FuseTop` Extractor Root Cause
Two latent bugs in `integration/killers/{k5_floating.py,k5_blocks.py}` were fixed and re-run against both V11 release GDS files (`scratch/v11/release/k5-diode-hardened-audit.json`):
1. **Exit-Code Gate Fix (`k5_floating.py`):** Previously exited `0` whenever `neg_top` and `neg_block` were caught, even if real `FLOAT`, `UNDRIVEN`, `FLOAT_INPUT`, `PIN_OPEN`, `SPLIT`, or unwaived `UNBOUND` findings were non-empty. Now exits `0` **if and only if** all non-waived findings (`UNBOUND` outside `PAD-19` `pad_tlp`, `UNKNOWN`, `PIN_OPEN`, `SPLIT`, `UNDRIVEN`, `FLOAT_INPUT`, `FLOAT`, `BLOCK_ERRORS`) are empty **and** all three negative controls pass.
2. **Reverse-Biased ESD/Antenna Diode Exclusion (`k5_blocks.py`):** Previously added both terminals of every diode (`km == 'D'`) to `drv`, causing MOS-gate-only macro input pins protected by reverse-biased antenna or ESD diodes (`diode_nd2ps_*` to `VSS`, `diode_pd2nw_*` to `VDD`) to be misclassified as internally driven outputs (`'DRV'`) instead of `'IN'`. Reverse-biased protection diodes are now excluded from `drv` and tracked in `diode_protected_gate_ports`, with a third seeded negative control (`neg_diode_input`) proving that an undriven diode-protected MOS-gate input at chip top is caught as both `UNDRIVEN` and `FLOAT_INPUT`.
3. **V11 Re-Audit Summary (`pt_rf-v11` & `pt_wired-v11`, `scratch/v11/release/k5-diode-hardened-audit.json`):**

   | Metric | `pt_rf-v11` (`e13e3525`) | `pt_wired-v11` (`bfc44723`) |
   |---|---|---|
   | Top-level `chip.conn` instances bound | **`263 / 263`** (`0` `UNBOUND`) | **`294 / 295`** (`1` waived `PAD-19` `pad_tlp`, `0` unwaived) |
   | Distinct GDS cells / total MOS scanned | **`77` cells / `806,203` MOS** | **`71` cells / `900,930` MOS** |
   | Newly recovered diode-protected `'IN'` ports | **`397` ports across `31` cells** | **`347` ports across `19` cells** |
   | `PIN_OPEN` / `SPLIT` / `UNKNOWN` | **`0` / `0` / `0`** | **`0` / `0` / `0`** |
   | `UNDRIVEN` / `FLOAT_INPUT` / confirmed `FLOAT` | **`0` / `0` / `0`** | **`0` / `0` / `0`** |
   | Negative controls (`neg_top`, `neg_block`, `neg_diode_input`) | **`3 / 3` DETECTED** (`aosc.EN`, `iso_pd`, `adc_i.ACQ0`) | **`3 / 3` DETECTED** (`aosc.EN`, `iso_pd`, `atb0_leaf1.SEL`) |
   | Final Verdict & Exit Code | **`PASS` (`exit 0`)** | **`PASS` (`exit 0`)** |

4. **Root Cause of `por` (`$163`), `pt_lna` (`$11`, `$13`, `$7510`, `$10435`, `$11182`), and `pt_core_bias_rf` (`$99`, `$98`, `$89`, `$95`, `$88`) `KLAYOUT_ONLY` vs. Magic/Physical Discrepancy:**
   - **Mechanism A — `Metal5`/`Via4` Boolean Subtraction Over `FuseTop (75/0)` (`por`, `pt_lna`):** In GF180MCU's KLayout LVS rule deck (`general_derivations.lvs:87–88, 114–117`), `5LM` mode computes `top_metal_con = metal5_con.not(fusetop)` and `top_via_n_cap = via4.not(fusetop)`. Reconnection across `FuseTop` occurs only in `mimcap_connections.lvs` via `fuse_cap = fusetop.interacting(cap_mk).interacting(mim_l_mk)` (`mimcap_derivations.lvs:25`). Magic GDS exports of `por` (`gf180mcu_ocd_ip__por`) and `pt_lna` (`lna_layout.py` MIM-over-active caps) emit `FuseTop (75/0)` and `CAP_MK (117/5)` without the LVS-only auxiliary marker `MIM_L_MK (117/10)` (and `mimcap_connections.lvs` never rejoins `top_metal_con` laterally across `FuseTop`), so `FuseTop (75/0)` acts as artificial scissors in KLayout LVS:
     - **`por` `$163` (`12` `nfet_03v3` fingers of `XM4` on `vref`):** `Metal5`/`Via4` strap at `(78.98..81.52, 26.36..26.62) µm` crosses `XC3`'s `FuseTop (72.21, 17.31; 82.21, 27.31) µm`, severing `XM4`'s gate from `XR2`/`XM14`.
     - **`pt_lna` (`226` gate fingers across 5 split fragments):** `vtg` (`$13` `XMN11/12` + `$7510` `101` tail gates `XMN17..117`) severed across `XC1` `FuseTop (12.90, 15.45; 59.90, 62.45) µm`; `vtc` (`$10435` `103` cascode/bias gates `XMN9/10, XMN118..218`) severed across `XC2` `FuseTop`; `pb` (`$11` `8` PMOS mirror gates `XMP1..9`) severed at `Via4` (`x = 60.95..61.39 µm`); and `vtk` (`$11182` `12` `nfet_06v0` varactor gates) severed where its `M3 → Via3/Via4 → M5` jumper at `(158.94..159.96, 120.32..121.34) µm` lands inside `FuseTop (147.65, 105.99; 163.65, 121.99) µm`.
   - **Mechanism B — `Via3` Under `FuseTop (75/0)` Dropped in `5LM` (`pt_core_bias_rf`):** `general_derivations.lvs:81` computes `via3_n_cap = via3.not(fusetop)` and `via3_cap = via3.and(fusetop)` for `4LM`, `5LM`, and `6LM` alike, yet in `5LM` `mim_option=B` `mimcap_connections.lvs:35–38` reconnects only `top_via_cap` (`Via4`) and drops `via3_cap` (`Via3`) completely. In `pt_core_bias_rf`, five `Metal4` input routes (`C_core_biasgen_ref_sel_vbg`, `idac2_source_1`, `idac2_source_2`, `voltgen_sink1_2`, `voltgen_sink2_0`) transition from `Metal4` to `Metal3` via `Via3` beneath a `FuseTop` MIM plate at `y = 76.86..78.31 µm` (previously hidden by `diode_2` ESD clamps until diode-driver hardening).
   - **Independent Physical & Magic Cross-Check:** Both Magic extraction and `k5_blocks.py`'s `FuseTop`-free physical `Poly+Cont+M1..M5+V1..V4` continuity check (with `DIODE_MK 115/5` excluded from drivers) confirm **`0` physically floating gates** on the exact shipped GDS bytes and recover all 5 `pt_core_bias_rf` ports into `gate_only_ports` / `diode_protected_gate_ports` for top-level drive verification.

### 2.5 Completed RF `TIM-04` (`960 ns` / `1500 ns`) & Warm-Restart SPICE Verification
At V11 release tag time (`spec/v11-status.md:41`), `pt_rf` `pll_cdr` had only been simulated to `640 ns` (`FF` `640.23 MHz`, `TT` `693.03 MHz` overshooting during loop pull-in, `SS` `605.57 MHz` still climbing), and `scratch/v11/floor/restart.py:34` contained a hardcoded `3.3 V` assertion on `VRX ens` that crashed on `ss` (`3.5 V`). Fixing `restart.py` (`vin = 3.5 if corner == 'ss' else 3.3`) and extending extracted V11 `vf` (`fb6d1fbc...` from `3b2023c9...`) simulations to `1500 ns` (scoring both `860..960 ns` and `1400..1500 ns`) plus accelerated warm-restart (`500 ns` active → `100 ns` disabled → re-enable) across `ff`, `tt`, `ss` (`scratch/v11/floor/records/`) confirms:

| V11 `pt_rf` R+C Case | `540..640 ns` `PH0` / `HF` | `860..960 ns` `PH0` / `HF` (`div`) | `1400..1500 ns` `PH0` / `HF` (`div`) | Abrupt Pauses | Verdict |
|---|---|---|---|---|---|
| **`rf-vf-ff-640`** (`FF`, `3.30 V`) | **`640.23 MHz` / `40.003 MHz`** | *(already settled at 640 ns)* | **`640.63 MHz` / `40.001 MHz` (`[16, 16, 16]`)** | **`0`** | **PASS** |
| **`rf-vf-tt-1500`** (`TT`, `3.30 V`) | `693.03 MHz` / `43.490 MHz` *(pull-in overshoot)* | **`641.21 MHz` / `40.094 MHz` (`[16, 16, 16]`)** | **`640.39 MHz` / `39.996 MHz` (`[16, 16, 16]`)** | **`0`** | **PASS** |
| **`rf-vf-ss-1500`** (`SS`, `3.50 V`) | `605.56 MHz` / `38.206 MHz` (`[16, 16, 17]`) | **`648.10 MHz` / `40.543 MHz` (`[16, 16, 16]`)** | **`646.01 MHz` / `40.395 MHz` (`[16, 16, 16]`)** | **`0`** | **PASS** |
| **`rf-restart-tt-1560`** (`TT` warm restart) | `692.97 MHz` / `43.273 MHz` *(post-restart pull-in)* | **`641.01 MHz` / `40.066 MHz` (`[16, 16, 16]`)** | **`640.47 MHz` / `40.001 MHz` (`[16, 16, 16]`)** | **`0`** | **PASS** |

All three corners on V11 `pt_rf` `pll_cdr` achieve clean `/16` division (`[16, 16, 16]`) and `0` abrupt post-startup pauses by `860..960 ns` (`~1.0–1.5 µs` settling window, well inside the `100.5 µs` SPI commit cadence and `1 ms` bring-up gate).

---

## 3. CRITICAL `platform.wafer.space` Upload Procedure

> [!CAUTION]
> **DO NOT RENAME `pt_chip_top.gds` OR `pt_chip_top.gds.gz` WHEN UPLOADING TO `platform.wafer.space`!**
> Stage `02-klayout-checktoplevel` of `gf180mcu-precheck` (`1.8.3`) enforces top-cell name matching. When uploading via the `platform.wafer.space` web portal (or CLI without an explicit override), the runner derives the expected `--top` cell name from the uploaded filename stem if renamed (e.g. uploading `pt_rf-v11.gds.gz` causes `02-klayout-checktoplevel` to look for top cell `pt_rf-v11` instead of `pt_chip_top` and **immediately abort**!).

Follow this exact submission checklist for each Run 3 slot:

1. **Stage Each Chip in Its Own Directory Preserving the Literal Filename `pt_chip_top.gds` (or `pt_chip_top.gds.gz`):**
   - **Slot A (`pt_wired`):**
     - Uncompressed `pt_chip_top.gds` SHA-256: `bfc44723283e92f11f95fa3b7475d339b9f665048ac1a28e8f792cbdf25353c2` (`393,811,120` bytes)
   - **Slot B (`pt_rf`):**
     - Uncompressed `pt_chip_top.gds` SHA-256: `e13e35256ebcd9a8748b64235be08c89abea54f7c031a42d619004b8edfe687b` (`389,854,578` bytes)
   - If compressing for upload (`gzip -9 -k pt_chip_top.gds`), keep the exact filename **`pt_chip_top.gds.gz`** and verify `gzip -dc pt_chip_top.gds.gz | shasum -a 256` matches the exact SHA-256 above before uploading.
2. **Portal / Precheck Configuration Parameters:**
   - **PDK / Variant:** `gf180mcuD` (5LM, 11K top metal, MIM Option B)
   - **Slot Size & Packaging:** `1x1` (`3932.0 × 5122.0 µm`) with **Chip-on-Board (`--cob`)** enabled (activates Stage `04-klayout-checkpadmask` against `mask_1x1.gds` and Stage `05-klayout-generateid`)
   - **Top-Level Cell Name:** **`pt_chip_top`** (`--top pt_chip_top`)
   - **Uploaded Filename:** **`pt_chip_top.gds.gz`** (or **`pt_chip_top.gds`**) — never prefix or suffix the chip name or version onto the filename.
3. **Post-Upload Portal Verification:**
   - Confirm Stage `02-klayout-checktoplevel`, Stage `04-klayout-checkpadmask` (`--cob`), Stage `08-checker-klayoutdensity`, Stage `10-checker-klayoutzeroareapolygons`, Stage `12-checker-klayoutantenna`, and Stage `16-checker-klayoutdrc` all report `done` with `0` violations, matching `summary.txt` in each release archive.

---

## 4. Mandatory V11 Bench, Carrier-Board & Firmware Rules

Every hardware designer building the `pt_rf` / `pt_wired` mating test boards and every firmware engineer extending `tools/bringup/` **must** enforce the rules below. Violating any of §4.1–§4.8 can damage bond wires, back-power islands, stall clocks, or corrupt data recovery.

### 4.1 Carrier-Board Switches, Slew Limits & Keyed Per-Chip Motherboards (`B52`, `B53`, `B46`, `B9`, `B6a`, `B17`, `BP-4a/5a`)
- **Separate Keyed Test Boards (`BP-4a`, `BP-5a`):** Never cross-mate a `pt_rf` COB onto a `pt_wired` motherboard or vice versa. Extra `VDD`/`VSS` bonds exit on repurposed signal pins (`pt_rf` extra `VDD`: contacts `22, 47, 50, 55`, extra `VSS`: `20, 21, 23, 56, 57, 59, 60`; `pt_wired` extra `VDD`: contacts `27, 47, 50`, extra `VSS`: `12, 13, 15, 17, 26, 57`). Cross-mating drives hard `VDD` into `REF_IN` (contact `22`), `RF_TX_N` (`27`), and `USB_DN` (`55`).
- **Soft-Start Supply Slew & `50 ms` POR Hold (`B52`, `B49`, `BRD-03`):** Enforce `VDD` ramp slew **`≤ 0.3 V/µs`** (a `1 µs` hot-plug edge triggers `1.43–2.27 A` through provider supply clamps vs `< 26 µA` at `11–12 µs`). Hold `RESET_N` low via the `B1` open-drain supervisor + Schmitt buffer until `VDD` has been in window for **`≥ 50 ms`** (extracted POR releases at `35.11 ms` FF / `41.17 ms` TT / `46.18–46.58 ms` SS).
- **Powered-Off Partner & Host-Link Isolation (`B53`, `B6a`):** No partner or FPGA IO may drive any connector pin `> 1 V` before die `VDD` is valid (forward-biases pad ESD up-diodes, lifting unpowered `VDD` to `2.0–3.2 V` and defeating POR). Per **`B6a`**, power the FPGA's 22 host-link pins (`D2H[9:0]`, `D2H_CLK`, `H2D[9:0]`, `H2D_CLK`) from a dedicated load-switched `VCCO_HOST` rail sequenced *after* die power-good (`0 pF` series switch penalty, preserving the **`≤ 10 pF`** `HL-B3` budget), and place `I_off`-isolated switches (`SN74CB3Q3125` / `74LVC1G125`) on the 8 low-speed pins (`SPI_*`, `RESET_N`, `CLK_OBS`, `DBG_OBS0/1`).
- **`B46` USB 2.0 HS OVP / Isolation Switch (`pt_wired` contacts `56/55`):** Mandatory low-capacitance TVS (`≤ 0.5 pF`) + OVP/powered-off isolation switch (`TS3USB221` / `MAX20334`, `V_OVP ≈ 3.8–4.0 V`, `C_on ≤ 1.5 pF`) in series on `USB_DP/DN`; a direct `5.25 V` `VBUS` short otherwise drives `1.0–1.9 A` through `pad_wirepad` up-diodes, exceeding the `~0.34 A` Al bond-wire fusing current.
- **`B9` TMDS Powered-Off & Island-Off Isolation Switch (`pt_wired` contacts `52/51`):** Mandatory high-speed `I_off` isolation switch (`PI3HDX412BD` / `TMDS261B`) between `WIRE_TX_P/N` and any HDMI/DVI sink. Keep `B9` **OPEN** not only when the die is unpowered, but also **whenever the `wired` power island is OFF** (`WRX-25`, `B53(6)`), preventing external `3.3 V` `50 Ω` TMDS pull-ups from back-feeding `RAIL_wired_tx` through `pt_detect`.
- **`B17` `RF_TX` Choke Load Switch (`pt_rf` contacts `26/27`):** Fit the `50 Ω` 1:1 balun + `20 nH` DC-feed chokes behind an FPGA-gated P-FET load switch (`PP-01`). Enable the `B17` DC feed **only after `status.health.switch_pg` confirms `s_pg_rf_tx == 1`**, and disable `B17` *before* powering down the `rf` island (unswitched chokes push `~4.1 mA` through `pt_rfdriver` into off `RAIL_rf_tx`, floating it to `1.5–2.2 V`).

### 4.2 `RAIL_rf_tx` `1.0 µm` Metal2 Crossing (`~107.6 mA`) — Mandatory TDD Duty-Cycle & Bias Rule
In `pt_rf` (`v9` spacing repair retained in `v11`, `scratch/v9/rf-placement/spacing-eco/review/check_rail.py`), `RAIL_rf_tx` traverses **`64.84 µm` of `1.0 µm`-wide `Metal2`** (two segments of `33.36 µm` and `31.48 µm` at `x = 919 µm` passing beneath `LO_IN`/`LO_IP` on `M3`, `TXLO_IP` on `M4`, and `BBI_TX_N` on `M5`). Meanwhile, full-scale active TX load on `RAIL_rf_tx` sums to **`107.566 mA` (`~107.6 mA`)** (`integration/chips/rf/pin_currents.json`: `lo_txbuf` `71.16 mA` + `rfdriver` `29.098 mA` + `txmix_i` `2.436 mA` + `txmix_q` `2.436 mA` + `txsum` `2.436 mA`):
- **Ban Continuous Full-Bias CW TX Operation:** Sustaining `~107.6 mA` DC through a `1.0 µm` `Metal2` strap exceeds foundry continuous DC electromigration limits by `> 20×` and introduces localized joule heating and IR drop (`R_strap ≈ 4.5–5.5 Ω` on the M2 bottleneck alone).
- **Mandatory Bench & Firmware Operating Guideline:**
  1. Operate RF TX strictly in **burst / TDD packet mode** (keep average TX active duty cycle **`≤ 10–15%`**, gating `rfdriver`, `txmix_i/q`, `txsum`, and `lo_txbuf` off between bursts while observing the `≥ 2 µs` `RFT-07` `rfdriver` warm-up guard).
  2. During initial CW spectrum-analyzer bring-up (`R6`) or external-PA bypass mode (`debug.rf_tx_bypass.rfdriver = 1`, where `rfdriver` draws `1.41 mA`), use reduced `rfdriver.gain.code` (`0` or `1`) or bypass mode and limit continuous dwell times to short (`< 10 ms`) measurement bursts with the top-side `BP-6` cold finger active (`22–32 °C`).

### 4.3 `B54` Mandatory `256-SCLK` Bandgap Interlock Release Burst
After committing `core.biasgen.ena = 1` and `core.refchain.bgap_ena = 1`:
- Firmware **must** wait **`≥ 100 µs`** **AND** transmit **`≥ 256` active `SPI_SCLK` cycles** (e.g. nine dummy 32-bit `ID` `0x00` reads with `CS_N` framing) before enabling `ref_sel_vbg` or trusting any `dist_en_*` bias trunk.
- **Why:** `pt_bgap_interlock` (`rtl/pt_ctl_decode.sv`) gates `ref_sel_vbg` and every `c_bias_dist_en_*` output to `0` until its counter observes `256` `SPI_SCLK` edges while `bgap_ena == 1`—even though the shadow/active registers read back `1` over SPI! Because `B50` forbids free-running `SCLK` while `CS_N` is high, wall-clock `sleep()` alone **never** advances the counter. Confirm `DBG_OBS` select `12` (`bandgap_ok == 1`) and never toggle `bgap_ena` `0 → 1` while `conv`/`refbuf` are active (`MOD-17`). Also clamp `idac2_source ≤ 16` (`PP-07`).

### 4.4 `[BUG-1]` Ban Dead `CM-1` `host_clk ∈ {2, 6}` — Use `wire_line` + `host_prescale` Rescue
- **Hardware Defect (`analog/timing/clockmux.spice:31` vs `rtl/pt_ctl_decode.sv:245–247`):** Although `register-map.json` (`debug.clk_select.host_clk`) documents `CM-1` PLL-free bypass codes `2` (`ref_in`) and `6` (`h2d_direct`) and the v2 digital macro drives `hs_ext` on repurposed pins (`c_cdr_fdn/fup` on `pt_rf`, `c_clockmux_cs[1:0]` on `pt_wired`), the shipped `pt_clockmux` (rev 5) hard-ties inputs 2 and 3 of `XMH` (`ct_mux4`) permanently to `VSS`:
  ```spice
  XMH HOST_INT HF VSS VSS HS_INT HS_HF VSS VSS HOST_CLK VDD VSS ct_mux4
  ```
  Selecting `debug.clk_select.host_clk = 2` (`ref_in`) or `6` (`h2d_direct`) deasserts both `HS_INT` and `HS_HF`, **killing `HOST_CLK` (`0 Hz`)**.
- **Mandatory Firmware Rule & PLL-Free Rescue Sequence:**
  - **BANNED:** Never write `debug.clk_select.host_clk = 2` or `6`.
  - **Verified PLL-Free `HOST_CLK` Rescue (via `XMW` `WIRE_CK`):** `XMW` (`clockmux.spice:28`) *does* wire `REF` (`WS_REF`), `AUX` (`WS_AUX`), and `WCK` (`WS_WCK`) onto `WIRE` (`WIRE_CK`), which drives `prescale_host` → `HOST_INT` → `XMH`! To clock the host transport without any ring PLL:
    1. Stop `host_clk` (`debug.clk_select.host_clk = 0`, commit).
    2. Select the external clock on `wire_line`: `debug.clk_select.wire_line = 2` (`REF_IN`), `3` (`AUX_CLK`), or `4` (`WCLK_IN` on `pt_wired`), commit.
    3. Set `clockmux.config.host_prescale` to `/2` (`1`), `/4` (`2`), `/8` (`3`), or `/16` (`4`) (note: `presc(0) = 4'b0000` disables `c_prescale_en`, so minimum prescale through `HOST_INT` is `/2`), commit.
    4. Select `debug.clk_select.host_clk = 1` (`internal_pll` → `HS_INT = 1`), commit, and verify on `CLK_OBS` source `13`.

### 4.5 `[BUG-2]` `wtx.run_force` and `rfpll.config.lo_vreg_trim` / `lo_vreg_bypass` Are Hardware No-Ops
- **Hardware Defect (`rtl/pt_regfile.sv` vs `rtl/pt_ctl_decode.sv` & `pt_analog_top`):**
  1. `wtx.run_force` (`f_wtx__run_force = debug_cfg[257]`) is stored and committed in `pt_regfile.sv:1893, 2225`, but has **zero consumers** in `pt_ctl_decode.sv` or `pt_wired_tx`. It cannot force the wired TX state machine past a missing TX ring lock or pad interlock.
  2. `rfpll.config.lo_vreg_trim[2:0]` (`analog_cfg[154:152]`, reset `7`) and `rfpll.config.lo_vreg_bypass` (`analog_cfg[155]`, reset `0`) are stored in `pt_regfile.sv:1948–1949`, but `pt_analog_top` (`PP-09`) hard-ties `p_lo_vreg__BYP = VSS` and `p_lo_vreg__TRIM[2:0] = VDD` (`~2.78 V` fixed regulated output).
- **Mandatory Firmware Rule:**
  - Do not rely on `wtx.run_force` for TX bring-up; use the legal `txpad.config.branch` sequence with `ring_l` running, or use the hardware `WTX_EXT → WIRE_TX` fallback (`debug.wtx_ext.enable = 1`).
  - Do not attempt to bypass or trim `pt_lo_vreg` in software; because `BYP = 0` is hard-wired and extracted startup settling takes `3.73–5.33 ms` into the `~0.91 nF` `VDD_LO` decap, firmware **must** hold `rfpll.config.lo_preset = 1` for **`≥ 10 ms`** after committing `rfpll.state = 2` before releasing band search (`LO-11`).

### 4.6 `[BUG-3]` `ATB1` Code `6` vs. `37`, Ban on Live Probing of Unbuffered `ATB1` `41` / `24`, and `CLK_OBS` Rules
1. **`ATB1` Code `6` vs. Code `37` Per-Chip Mapping & Island Gating (`DBG-04`, `INT-04`):**
   - On **`pt_wired`**: read **`VREG_TX`** on **`ATB1` code `6`** (`pll`-island gated, `20 kΩ` tap). **Never use code `37`** on `pt_wired` (physically wired to `VCM_MASTER` `~1.65 V` and disabled/rejected in RTL via `atb1_sw[36] = 0`).
   - On **`pt_rf`**: **`ATB1` code `6`** reads **`VDD_LO`** (`rf`-island gated, `1 kΩ` tap), whereas **`ATB1` code `37`** reads **`VREG_TX`** (`20 kΩ` tap) — **WARNING:** code `37` sits in ATB group `pll_conv` and its sense switch is gated by **`on_conv` (`conv` island)**! You **must** enable `debug.island_power` bit `4` (`conv` island) in addition to `pll` when reading `VREG_TX` on `pt_rf`, otherwise `ATB1` floats! (Also note today's closure regenerated `rf/generated/pt_chip.sv` so `atb1_sw[9]` / code `10` matches the hardened macro's `1'b0` tie-off.)
2. **BAN Live Probing of Unbuffered `ATB1` Codes `41` and `24` on `pt_wired` (`DBG-04`):**
   - On `pt_wired`, `ATB1` code `41` (`CDR_VCTRL`) and `ATB1` code `24` (`pt_ctle.atb_ctle_pbias`) connect bare `atb_leaf_s` transmission gates **directly to sensitive analog loop/bias nodes with NO `20 kΩ` series isolation resistor**. Closing code `41` or `24` onto the pre-shunted `0 V` ATB trunk + board meter capacitance (`≥ 10–100 pF`) dumps loop charge, immediately breaking CDR lock or perturbing CTLE PMOS bias. Select codes `41` and `24` **only** during static DC diagnostic checks, and set `debug.atb.atb1 = 0` before running CDR acquisition or RX data traffic. (Use high-impedance `≥ 10 MΩ` / `≥ 1 GΩ` DMM/SMU inputs on `ATB1`, accounting for `atb_pad`'s internal `175 Ω` ESD resistor.)
3. **`CLK_OBS` Break-Before-Make, `divider_log2 ≥ 2`, and Ban on `PLL_CDR_LOCK` Gating (`INT-04`, `WRX-23`):**
   - **Break-before-make:** Always commit `debug.clk_obs.source = 0` before selecting a new `CLK_OBS` source (a direct `8 → 14` write is rejected with `ERROR_INFO = 0x87` and leaves source `8` active).
   - **`divider_log2 ≥ 2` on 640 MHz ring sources (`8` and `14`):** At `divider_log2 = 0` (`160 MHz` at pad after `/4` `obs_pre4`), a `10 pF` board trace loses `14–18` of `20` pulses (`6/20` on source `8`, `2/20` on source `14` in TT max-SPEF SPICE). Set `debug.clk_obs.divider_log2 = 2` (`÷16` total → `40 MHz` at `CLK_OBS` for a `640 MHz` ring) so all pulses reach the FPGA counter cleanly.
   - **Never gate firmware on `PLL_CDR_LOCK` (`DBG_OBS` `48` / status lock bit):** On both V11 chips, the analog `LOCK` detector does not sustain a logic-high level across corners even when `pll_cdr` is frequency-locked at `/16` (`< 41 mV` on RF TT/SS; `< 28 mV` on Wired SS at `1.2 µs`). Always qualify lock by measuring `CLK_OBS` source `14` (and/or frequency counter source `2` `cdr_ring_fbck`) against the FPGA TCXO.

### 4.7 `[BUG-4]` `pt_diff_clk_rx` `SE` Port Is a Hardware No-Op — AC-Couple Unused `_N` Clock Legs
- **Hardware Defect (`analog/timing/diff_clk_rx.spice:67, 78–81`):** All four differential clock/data receivers (`REF_IN`, `AUX_CLK`, `WCLK_IN`, `WTX_EXT`) instantiate `pt_diff_clk_rx` rev 4. Inside `pt_diff_clk_rx`, `XSEI` inverts `SE → SEB`, and **`SEB` is completely unconnected** (`ct_rxout` permanently selects `A2P = !A3P` from the differential CML preamp `pt_rx_amp`). Both `GP` (behind `INP`) and `GN` (behind `INN`) are biased to internal `VCM ≈ VDD / 2` through `5 kΩ` resistors (`XBP`, `XBN`) and compared differentially with `±13 mV` hysteresis.
- **Mandatory Carrier/Test-Board Rule:**
  - Whenever driving `REF_IN`, `AUX_CLK`, `WCLK_IN`, or `WTX_EXT` single-ended on `_P` (LVCMOS or single-ended sine), the unused `_N` connector contact **MUST be AC-coupled to board GND** (`10 pF – 100 nF` C0G/X7R close to the connector) or left open behind an AC block so internal `GN` self-biases to `VCM ≈ VDD/2`.
  - **NEVER tie an unused `_N` clock pin DC to `GND` or `VDD`** (pulls `GN` to `0 V` or `VDD` through the bootstrapped `nfet_06v0` pass device `XPS`, exceeding the CML pair common-mode range or pinning `A3P` stuck when single-ended swing does not cross `0 V` / `VDD`).

### 4.8 Independent `D0..3` vs. `E0..3` Slicer Calibration (`pt_wired` `WRX-01` / `WRX-03`)
- Do **not** apply a single uniform trim code across all eight `pt_slicer` samplers (`c_slicer_trim_d0..d3` data samplers vs. `c_slicer_trim_e0..e3` edge samplers + `slicer.threshold.vsel_e0..e3` VTH DAC routing):
  - On the `v9/v11` extracted R+C front-end (`2.4 Gb/s +300 ppm` PRBS7), applying uniform `n5` trim across all eight samplers left `304 / 2,092` (`4,290 / 10,000`) bit errors and `E0` midscale metastability (`42 / 154` edges unresolved at the capture flop setup instant).
  - For 100BASE-TX (`500 MHz` 4× oversampling, odd `psel`), `E0..E3` carry threshold-sliced MLT-3 levels (`±250 mV` around `0.45–1.0 V` CM) and require opposite `vsel_e*` polarities on `E0/E2` vs `E1/E3` with per-phase coarse offset calibration (e.g. `n5` on `E0/E2` and `n7` on `E1/E3` in TT R+C).
  - Firmware bring-up must sweep and store **8 independent per-phase trim codes** (`trim_d0..d3` and `trim_e0..e3`) at the actual operating common mode and capture load, checking zero unresolved/toggling codes at midscale before enabling Alexander CDR voting (`Aim FLL hand-over slow`, `−5000..+3000 ppm`, `wrx.loop.fll_loss != 0`).

---

## 5. V12 Architecture, Verification & Tooling Closure Summary

### 5.1 Verification & Signoff Tooling Hardened on `feature/v11-manufacturing-closure`
1. **RF `TIM-04` Acquisition & Warm-Restart Closure (`scratch/v11/floor/`):** Fixed `restart.py` `ss` `3.5 V` rail assertion, added `860..960 ns` + `1400..1500 ns` dual-window scoring in `trial_score.py`, and archived 3-corner `1500 ns` + warm-restart SPICE records on V11 `vf`.
2. **True Schematic-vs-Layout LVS on `pt_pll_ring` (`scratch/v11/ring/`):** Built exact 808-device `pll_ring_v11_schematic.spice` and proved `808/808` device & `359/359` net LVS match in both Magic+Netgen and native KLayout `gf180mcu.lvs` (+2 seeded negative controls).
3. **Diode-Hardened `K5` Floating-Gate Gate (`integration/killers/k5_{floating,blocks,top}.py`):** Enforced non-zero exit on any unwaived finding, excluded reverse-biased ESD/antenna diodes from active drivers, added `neg_diode_input` seeded top-level control, and certified both V11 chips (`scratch/v11/release/k5-diode-hardened-audit.json`).
4. **Top-Level RTL Wrapper Parity & Missing V11 Ledgers:** Regenerated `integration/chips/rf/generated/pt_chip.sv` (`gen_pt_chip.py --check rf wired` exits `0`, `atb1_sw[9] = 1'b0`) and generated `scratch/v11/release/LEDGER-{wired,rf}.md`.
5. **V12-Unblocking Release/Signoff Script Fixes (`verify_release.py --selftest`: `4` pos + `17` neg PASS):**
   - `integration/signoff/eco_route.py`: Generalized manifest matching to `*-v11.sha256` and `*-v12.sha256`, and added parentless direct SHA-256 verification (`_check_direct_without_parent`) so clean checkouts verify `routed.def` / `drt.rpt` / `pt_chip_top.gds` without crashing on absent `/tmp/v9b-route-staging` parent directories (`test_eco_manifest.py` PASS).
   - `integration/release/verify_release.py`: Generalized `ver == 'v9'` to `v9+` (`int(ver.lstrip('v')) >= 9`) so V11, V12, and all future releases enforce Precheck `1.8.3` and PDK `18519922`.
   - `integration/release/errata.py` & `release.sh`: Added `--masters <masters.json>` and automatic `<run_dir>/masters.json` discovery so requirements graduating to `"status": "meets", "coverage": "full"` verify against shipped master GDS hashes instead of crashing on `shipped_masters={}`.

### 5.2 Prioritized V12 Silicon & Architecture Plan
1. **Tier 1 — High-ROI Drop-In Block ECOs (Full-OBS `chipswap.py` Pattern, Zero Router Risk):**
   - **`pt_pll_ring` & `pt_cdr` (`WRX-01`, `WRX-23`, `TIM-13`, `LOCK`):** Fix the analog `LOCK` window comparator threshold/hysteresis so `PLL_CDR_LOCK` asserts reliably across `FF/TT/SS`; add a small `ENB` Miller-feedthrough clamp on `pt_vfloor` `VFG` (eliminating the `-0.7 V` 7 ns enable undershoot); and re-center CDR Alexander bang-bang / charge-pump loop gain + `pt_slicer` untrimmed offset/metastability so `WRX-01` passes `0 / 10,000` PRBS7 bits across corners on the shipped SPEF.
   - **`pt_bbfilter` `rx_direct` Switch Topology (`CNV-09`):** Add an isolated internal DAC→ADC diagnostic loopback switch state (`k_intx` + attenuated `k_orx` with TX/RX RF ports isolated) inside `pt_bbfilter` so R3 `MEMORY` SNDR/ENOB self-test works on-die without external `BB_I/Q` jumpers.
   - **`pt_rxmix` / `pt_lo_ext` Buffered LO Switch Turn-Off (`LO-05`, `XT-08`):** Restore rail-to-rail LO switch gate swing / DC bias floor so passive mixer switches turn fully off (`< 0.50 V` vs V11 `0.641 V` min) under mode-3 buffered LO drive.
   - **`pt_lna` Internal Metal R & `MIM_L_MK` Cleanup (`RFR-19`, `K5`):** Widen internal `pt_lna` source/tank/cascode straps (`60–108 Ω → < 15 Ω`) while preserving `FF` common-mode stability, and emit `MIM_L_MK (117/10)` (or route `M5` clear of `FuseTop`) in `por` and `pt_lna` so raw KLayout LVS matches Magic with zero `KLAYOUT_ONLY` exceptions.
   - **`pt_clockmux` `CM-1` Inputs & `DBG-04` `20 kΩ` ATB Leaf Isolation:** Wire `HS_REF`/`HS_H2D` inside `pt_clockmux` `XMH` (fixing `[BUG-1]`) and insert `20 kΩ` `ppolyf_u` series isolation resistors inside the `CDR_VCTRL` (code `41`) and `atb_ctle_pbias` (code `24`) ATB leaves (fixing `[BUG-3]`).
2. **Tier 2 — Targeted Pre-Routed Top-Level Fixed-Trunk ECOs (Never Unconstrained Router Retries):**
   - **`RAIL_rf_tx` Crossing Widening:** Replace the `64.84 µm × 1.0 µm` `Metal2` bottleneck at `x = 919 µm` with a multi-finger parallel `Metal2`/`Metal3` slotted strap (`≥ 10–15 µm` aggregate width, multi-cut via arrays) clearing `107.6 mA` continuous CW DC electromigration with `< 5 mV` IR drop.
   - **`pt_wired` `TX_MAIN` / `TX_POST` Pre-Routed `Metal4/Metal5` Differential Trunks (`WTX-03`, `WTX-08`):** Pre-draw wide (`≥ 3–4 µm`) `M4/M5` trunks from `wiredtx` to `pad_wire_tx` in `kl_place.py` / fixed DEF (cutting max-SPEF `800 Ω` series resistance to `< 60 Ω` and lifting far-end nominal eye height above `200 mV` / `0.45 UI`).
3. **Tier 3 — Digital Macro Re-Harden (Only If Pre-Qualified Offline Ahead of Freeze):**
   - Close `HL-06` (`156.25 MHz` DDR host link at `ss 3.50 V` without `div2` derating), remove or wire `[BUG-2]` no-op fields (`wtx.run_force`, `lo_vreg_trim/bypass`), and graduate verified `performance-requirements.json` rows using `errata.py --masters <run>/masters.json`.

### 5.3 Certified V12 Drop-In Silicon ECOs Built & Verified (`pt_wired-v12` & `pt_rf-v12`)

Every V12 silicon upgrade below preserves **`0.000 µm` macro outline delta**, **`0.0 µm²` boundary-pin / M5-strap XOR**, **`0` KLayout DRC** (main + antenna), **`0` Magic full DRC**, and **100% schematic-vs-layout Netgen + KLayout `gf180mcu.lvs` equivalence** (with seeded negative controls rejected), requiring **zero OpenROAD top-level rerouting (`routed.def` untouched)**:

| Macro (`Chip`) | V12 GDS SHA-256 Prefix | Defect Closed | Quantitative V11 → V12 Improvement (GDS-Extracted Magic R+C `ngspice`) |
|---|---|---|---|
| **`pt_pll_ring` v12** (`pt_wired-v12` & `pt_rf-v12`, PR `#7`) | `119001e5...` (`824` leaf devices, `7,588` R) | Unsustained `LOCK`, `-0.703 V` `VFG` substrate undershoot, `480 MHz / 10` FF floor fight | `pt_vfloor` r2 + `pt_lock2` true `UP ^ DN` Schmitt lock detector: **`100.0%` sustained `LOCK` (`falls = []`)** across `FF/TT/SS` on Wired (`600 MHz / 16`, `TIM-13` TT spread `31.75 ps ≤ 36.8 ps`) & RF (`640 MHz / 16` cold + warm restart, `VFG_min = 0.000 V`), **`0.0%` `LOCK`** on unlocked & cold-`HOLD` controls, **`-38.7%` `TIM-39` `DN–ATB_VCTRL` coupling** (`7.68 → 4.71 fF`), and **`2.71×` lower `VCTRL` ripple** at `480 MHz / 10` FF (`68.1 → 25.16 mV pp`). |
| **`pt_rxmix_i` & `pt_rxmix_q` v12** (`pt_rf-v12`) | `rxmix_i` / `rxmix_q` (`2,107` R/macro) | **`LO-05` / `XT-08`** (`480/480` RX passive mixer switch turn-off failures, `Vgs_off ≥ +0.641 V`) | In-macro differential LO restorer delivers rail-to-rail square-wave LO right at the passive NMOS quad: **`0 / 3,840` switch turn-off misses across all 9 multi-corner `front.py` cases** (`TT/FF/SS × plus/minus/mute`, `worst Vgs_off = -1.49..-1.63 V ≤ +0.50 V`), quadrature phase within `±9.0°` of `±90°` at every corner, and `~136–144 LSB` clean `R5` full-chain ADC capture at locked `40.00 MS/s`. |
| **`pt_bbfilter_i` & `pt_bbfilter_q` v12** (`pt_rf-v12`) | `bbfilter_i` / `bbfilter_q` `6a613b53...` (`256` R/macro) | **`CNV-09`** (impossible on-chip `R3` `DAC → BBF → ADC` loopback when `dir_tx=1, rx_direct=1`) | Fixed `pt_bbf_ctl` `k_orx` / `k_rxd` decode so `(dir_tx=1, rx_direct=1)` connects `DAC → BBF → out_rx → ADC` while keeping `rx_in` isolated, restoring board-free on-die `R3` TX→RX converter/filter loopback. |
| **`pt_slicer` v12** (`pt_wired-v12`) | `accaa417...` (`792` MOS + `88` diodes, `7,120` R) | **`WRX-01` / `MT-01`** (`30 mV` `D0..3` vs `E0..3` offset split & `94.5 kΩ` 1D substrate resistance) | Matched tied-off `pxa/pxb` dummy PMOS on `ws_sa` (`D0..3`), `1.25 Ω` `SL_P/SL_N` finger balance, and dual-side `M3` substrate/well strapping + 66 inter-row `VSS` ties: substrate `R_eff` cut **`60×` (`94.5 kΩ → 1.57 kΩ`)**, systematic D-vs-E offset split cut **`26×` (`30 mV → -1.13 mV`)**, achieving **`0` bit errors out-of-the-box at `trim = 0`** (`-23.8 ppm`, `0.295 UI` phase span) in closed-loop `2.4 Gb/s` PRBS7 recovery. |
| **Companion Tools & Assurance** (`main` PRs `#5`, `#6`) | Merged on `main` (`5e872cd0`) | Bring-up traps (`B54`, `[BUG-1..4]`), `WRX-01` calibration, `110 °C` `0.40 mA/cut` DC EM & whole-die well audit | Unit-tested silicon bring-up & 8-sampler calibration sequencer (`tools/bringup/`) and GF180MCU `110 °C` continuous DC EM + whole-die merged `NWELL ∪ DNWELL` / `Iso-LVPWELL` tap auditor (`tools/assurance/`). |
