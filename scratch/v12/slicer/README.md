# `pt_slicer` Drop-In Symmetry & Bulk-Tap Fix (`slicer_v12.gds` -> `pt_wired-v13`)

Complete layout, dual-tool LVS/DRC, Magic R+C extraction, 8-sampler dynamic offset characterization, and `2.40072 Gb/s` (`2.4 Gb/s + 300 ppm`) closed-loop `WRX-01` PRBS7 verification package for **`slicer_v12.gds`** (`pt_wired-v13` drop-in `pt_slicer` macro; V11 `pt_pll_ring` preserved untouched at `0 DBU`).

Every artifact in this package is covered by [`SHA256SUMS`](SHA256SUMS) (`shasum -a 256 -c scratch/v12/slicer/SHA256SUMS` from repository root).

---

## 1. Root-Cause Fix & `0.000 um` Drop-In Physical Parity

On `pt_wired-v11` (`pt_slicer` `d8600989...`), R+C extracted StrongARM data samplers `D0..3` (`ws_sa`) exhibited `-30..-42 mV` untrimmed offset while edge samplers `E0..3` (`ws_sae`) exhibited `-56..-76 mV` — a **`+27.37 mV` systematic D-vs-E offset split** caused by:
1. Missing tied-off `pxa`/`pxb` PMOS drain-capacitance matching devices on `ws_sa` (`D0..3`) relative to `ws_sae` (`E0..3`),
2. Unbalanced `cb2oa` / `3ob` dummy gate loading and `SL_P` / `SL_N` gate-route resistance (`697` vs `674 Ohm`), and
3. Single-sided bottom-rail P-substrate (`VSS`) / N-well (`VDD_WIRE_SW`) strapping causing an artificial `~80 kOhm` 1D substrate resistance gradient in Magic `extresist`.

`slicer_v12.gds` (`sha256: accaa4173fda6b9b671a2c1ff39538ecd70b9d0bd73a0d9513874ec5c5a3f10e`) adds matched `pxa`/`pxb` tied-off PMOS devices (`gates = VDD_WIRE_SW`) to `ws_sa`, balances `cb2oa` / `3ob` and `SL_P` / `SL_N` routing, and closes dual-side `VSS` / `VDD_WIRE_SW` metal strapping within an **exact `0.000 um` drop-in footprint**:

| Physical / Signoff Gate | Result | Evidence File |
|---|---|---|
| Standalone `slicer_v12.gds` SHA-256 | `accaa4173fda6b9b671a2c1ff39538ecd70b9d0bd73a0d9513874ec5c5a3f10e` | `projects/programmable_transceiver_platform/analog/wired_rx/generated/slicer_v12.gds` |
| Bbox, all `114` pins (`*/10`), `M4`, `Via4`, `M5` XOR vs V11 | **`0.000 um` bbox delta (`[1.500, 0.000, 300.300, 367.800] um`), `0.0 um^2` XOR** | `scratch/v12/slicer/slicer_v12_signoff.json` |
| Final `pt_wired-v13/pt_chip_top.gds` (`083f6b1d...`) cell XOR | **`0 DBU` (`0` XOR polygons; all `2,167` other chip cells `0 DBU` vs V11)** | `docs/reviews/evidence/v13_wired_verification/wired_v13_chip_gds_audit.json` |
| Magic `8.3` DRC (`magic-arm64:local`) | **`0` violations** | `scratch/v12/slicer/slicer_v12_signoff.json` |
| KLayout `gf180mcu.drc` (`main` / `antenna` / `density` / full-chip density) | **`0 / 0 / 0 / 0` violations** | `scratch/v12/slicer/signoff/{drc_main,drc_antenna,drc_density,full_chip_v12_density}.log` |
| Netgen LVS vs `analog/wired_rx/slicer.spice` (+ seeded neg ctrl) | **PASS (`0` mismatches)**; seeded negative control **FAILS** | `scratch/v12/slicer/signoff/{lvs_vs_repo_slicer_spice,netgen_neg}.txt` |
| KLayout `gf180mcu.lvs` vs `slicer.spice` (+ seeded neg ctrl) | **PASS (`Congratulations! Netlists match.`)**; negative control **FAILS** | `scratch/v12/slicer/signoff/{kl_lvs_pos,kl_lvs_neg}.log` |
| Full Magic R+C netlist (`slicer_v12.rc.spice.gz`) | `e4ab580e8eba7c457fbd39d858fa4c765233df6ad58fe1c9485afcc604c3a4f3` (uncompressed `683fb294...`) | `projects/programmable_transceiver_platform/analog/wired_rx/generated/slicer_v12.rc.spice.gz` |
| 8-sampler R+C systematic `D0..3` vs `E0..3` offset split (TT / SS / FF) | Collapsed from **`+27.37 mV` (V11)** to **`-1.16 mV` (TT), `-0.13 mV` (SS), `-2.13 mV` (FF)** (`< 2.2 mV` across corners!) | `scratch/v12/slicer/signoff/v12_assembled__offset_results.json` |

---

## 2. Closed-Loop `2.40072 Gb/s` `WRX-01` PRBS7 Verification (`2,092` Bits, `10,000` Bits & Swapped-Polarity Negative Controls)

All runs preserve V11's `pt_pll_ring` untouched (`pll_ring.gds` `3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f`) and set all `80` `pt_slicer` offset-trim pins to `0` (`trim_* = 0`, out-of-box untrimmed) on `slicer_v12`:

### A. Standalone `slicer_v12.rc.spice` Closed-Loop Runs (`scratch/v12/slicer/wrx01/`)

| Case Directory | Bench / Front-End (`pt_chip_top` Layout) | Slicer & Ring (`3b2023c9`) | Bits Checked | Direct / Linear Mismatches | Recurrence Errors | `f_end` (ppm) | Phase Span (UI) | `HOLD` Min (V) | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| **`v12_kp5_v9max_fe_2k`** | `v6`/`v9` `FL_tt_slrc` (`max-FE_tt/sl_FE_tt.npz`) | `slicer_v12.rc` (`trim=0`), V11 `BAND=0, KP=5` | **`2,092`** | **`0 / 0` (`BER = 0`)** | **`0`** | **`-93.43`** | **`0.24834`** | **`3.24911`** | **PASS (`0 / 2,092`)** |
| **`v12_kp5_v9max_fe_swap_2k`** | `v6`/`v9` `FL_tt_slrc` (`max-FE_tt`, **swapped**) | `slicer_v12.rc` (`trim=0`), V11 `BAND=0, KP=5` | **`2,092`** | **`1,032 / 1,032` (`49.33%`)** | **`2,092` (`100%`)** | `-42.93` | `0.28624` | `3.24910` | **FAIL (neg control)** |
| **`v12_v9max_fe_swap_2k`** | `v6`/`v9` `FL_tt_slrc` (`max-FE_tt`, **swapped**) | `slicer_v12.rc` (`trim=0`), V11 `BAND=0, KP=4` | **`2,088`** | **`1,029 / 1,029` (`49.28%`)** | **`2,088` (`100%`)** | `-91.12` | `0.38207` | `3.24910` | **FAIL (neg control)** |
| **`v12_out_of_box_trim0`** | Unforced DC-start (`sl_width_max_FE_tt.npz`) | `slicer_v12.rc` (`trim=0`), V11 full-R+C `vf.rc` | **`2,092`** | **`0 / 0` (`BER = 0`)** | **`0`** | **`+72.30`** | **`0.26310`** | **`3.25240`** | **PASS (`0 / 2,092`)** |
| **`v12_swapped_neg_ctrl`** | Unforced DC-start (`sl_width_max_FE_tt`, **swapped**) | `slicer_v12.rc` (`trim=0`), V11 full-R+C `vf.rc` | **`2,092`** | **`1,014 / 1,014` (`48.47%`)** | **`1,921` (`91.8%`)** | `-8,866.35` | `0.99650` | `3.25190` | **FAIL (neg control)** |
| `v11_calibrated_n3_n5` | Unforced DC-start (`sl_width_max_FE_tt.npz`) | V11 `slicer.rc` (`D=n3, E=n5`), V11 full-R+C `vf.rc` | `2,092` | `0 / 0` (`BER = 0`) | `0` | `+32.23` | `0.33400` | `3.25250` | **PASS (V11 calibrated)** |
| `v12_v9ring_cal_max_fe_2k` | `v6`/`v9` `FL_tt_slrc` (`max-FE_tt/sl_FE_tt.npz`) | `slicer_v12.rc` (`trim=0`), `v9` ring `BAND=1, KP=4` | `2,088` | `0 / 0` (`BER = 0`) | `0` | `+62.81` | `0.44904` | `3.24913` | `0` bit errors (pull-in from `-1,403 ppm`) |
| `v12_out_of_box_trim0_10k_band1_otr0_diag` | Unforced DC-start (`sl_width_max_FE_tt.npz`) | `slicer_v12.rc` (`trim=0`), V11 full-R+C `BAND=1, otr=0` | `10,000` | `0 / 9,088` prefix (1 slip at bit `9,100`) | `36` | `+3,178.83` | `0.99140` | `3.24370` | Diagnostic: identifies `+3.65 nA` `pt_vfloor` tail at `BAND=1` (`1.2065 V`), resolved by `BAND=0` (`1.396 V`) |

### B. Cross-Referenced Final-Chip `pt_wired-v13` `2,092`-Bit & `10,000`-Bit Verification ([`docs/reviews/evidence/v13_wired_verification/`](../../../docs/reviews/evidence/v13_wired_verification/README.md))

Directly extracted from the final post-art `pt_wired-v13/pt_chip_top.gds` (`083f6b1d...`, verified `0 DBU` cell XOR against `slicer_v12.gds` `accaa417...` and V11 `pt_pll_ring` `3b2023c9...`) on the canonical `v6`/`v9` final-chip bench (`c_pll_cdr_band = 0, c_pll_cdr_kp = 4, vstart_cal = 1.3957 V`, all `80` slicer trims = `0`):

| Run ID (`docs/reviews/evidence/v13_wired_verification/`) | Extraction | Bits Checked | Direct / Linear Mismatches | Recurrence Errors | `f_end` (ppm) | Phase Span (UI) | `HOLD` Min (V) | Verdict |
|---|---|---|---|---|---|---|---|---|
| **`v13_fullrc_2092_exact`** | Chip `fullrc` (`7,116 R`) | **`2,092 / 2,116`** | **`0 / 0` (`BER = 0`)** | **`0`** | **`-136.00`** | **`0.24183`** | **`3.24911`** | **PASS (`0 / 2,092`)** |
| **`v13_sigrc_sl_10000_fast`** | Chip `sigrc` `pt_slicer` | **`10,000 / 10,100`** | **`0 / 0` (`0 / 10,100` all)** | **`0`** | **`-100.24`** | **`0.34132`** | **`3.24919`** | **PASS (`0 / 10,000`)** |
| **`v13_fullrc_swap_2092_exact`** | Chip `fullrc` (**swapped**) | **`2,092 / 2,116`** | **`1,032 / 1,032` (`49.33%`)** | **`2,092` (`100%`)** | `-86.85` | `0.21649` | `3.24919` | **FAIL (neg control)** |
| **`v13_sigrc_sl_swap_10000_fast`** | Chip `sigrc` (**swapped**) | **`10,000 / 10,100`** | **`4,954 / 4,954` (`49.54%`)** | **`10,000` (`100%`)** | `-98.37` | `0.33588` | `3.24919` | **FAIL (neg control)** |

> **Silicon Bring-Up Note (`pt_wired-v11` & `pt_wired-v13` at `2.4 Gb/s`):** Operate `pt_pll_ring` at **`c_pll_cdr_band = 0`** (`BAND = 0`, `c_pll_cdr_kp = 4`) so `600 MHz` (`2.4 Gb/s / 4`) locks around `VCTRL ≈ 1.396 V` where `pt_vfloor` subthreshold injection is negligible (`< 0.02 nA`), rather than `BAND = 1` (`VCTRL ≈ 1.2065 V`, `+3.65 nA`).

---

## 3. Verification Commands

```sh
# 1. Verify all SHA-256 digests in this slicer_v12 package
shasum -a 256 -c scratch/v12/slicer/SHA256SUMS

# 2. Verify all SHA-256 digests and re-score all 14 final-chip 2,092b & 10,000b PRBS7 captures
(cd docs/reviews/evidence/v13_wired_verification && shasum -a 256 -c SHA256SUMS)
python3 docs/reviews/evidence/v13_wired_verification/scripts/run_wired_prbs7_second_person_rerun.py --rescore-only

# 3. Verify LEDGER.md SHA-bound requirement passes & release verifier selftest
python3 projects/programmable_transceiver_platform/spec/check_performance_requirements.py
python3 projects/programmable_transceiver_platform/integration/release/verify_release.py --selftest
```
