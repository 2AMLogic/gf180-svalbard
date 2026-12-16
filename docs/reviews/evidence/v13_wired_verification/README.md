# V13 `pt_wired` Independent Second-Person Final-Layout Verification

Clean-room independent second-person verification package for **`pt_wired-v13`** (`pt_slicer` swap only; V11 `pt_pll_ring` preserved untouched at `0 DBU`), directly extracting `pt_slicer`, `pt_pll_ring`, `pt_cdr`, and `pt_ptrim` from the final chip layout (`pt_chip_top.gds`, `A/B` against `pt_wired-v11`) and rerunning the `v6`/`v9` `2.40072 Gb/s` (`2.4 Gb/s + 300 ppm`) wired PRBS7 closed-loop bench at `2,092` and `10,000` bits plus swapped-polarity negative controls, `0.25x` reduced-swing eye-margin A/B, `v9` `word-max` diagnostic A/B, and 8-sampler `600.18 MHz` clocked dynamic offset characterization.

All files in this directory are covered by [`SHA256SUMS`](SHA256SUMS) (`shasum -a 256 -c SHA256SUMS`).

---

## 1. Release Gate Summary

1. **Direct Chip-Level `0 DBU` Layout & Post-Art Fill Equivalence (`wired_v13_chip_gds_audit.json`):**
   - Verified final frozen post-art filled `pt_wired-v13/pt_chip_top.gds` (`sha256: 083f6b1d5750c6a8b2ad59e4600f0d8f61e472e03ac793fd3faba081225db2a9`), unfilled `pt_wired-v13/pt_chip_top.gds` (`sha256: 91ce0954b0f760fbbddbb9c80f6721cf4102296082023ff70a0c2e6b05b9e331`), filled `pt_wired-v11/pt_chip_top.gds` (`sha256: bfc44723283e92f11f95fa3b7475d339b9f665048ac1a28e8f792cbdf25353c2`), and unfilled `pt_wired-v11/pt_chip_top.gds` (`sha256: 92e3b8742ae8bde3b82ae6401e4f1d3f7891355a0d5b9ecbf9ac995e149e619d`).
   - Full-chip hierarchical `pya.LayoutDiff(0, 0)` across all `2,173` cells on the die confirms **only** the `6` cells of `pt_slicer`'s internal hierarchy (`pt_slicer`, `pt_slicer__pt_slicer_dcf_taps`, `pt_slicer__ws_aux`, `pt_slicer__ws_ctl`, `pt_slicer__ws_sa`, `pt_slicer__ws_sae`) changed; all `2,167` other cells (`pt_chip_top` routing, `pt_pll_ring`, `pt_cdr`, `pt_ptrim`, `pt_ctle`, `pt_rxselect`, pads, digital core) have **`0` differences (`0 DBU`)**.
   - Direct `0 DBU` (`0` XOR polygons, `0 DBU^2` area) cell-level equivalence verified between unfilled (`91ce0954...`) and final post-art filled (`083f6b1d...`) `pt_wired-v13/pt_chip_top.gds` across all 6 wired RX/CDR macros (`pt_slicer`, `pt_pll_ring`, `pt_cdr`, `pt_ptrim`, `pt_ctle`, `pt_rxselect`), matching standalone `slicer_v12.gds` (`sha256: accaa4173fda6b9b671a2c1ff39538ecd70b9d0bd73a0d9513874ec5c5a3f10e`) and V11 `pll_ring_kx2_vf.gds` (`sha256: 3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f`) at `0` XOR polygons, with `0 DBU` bounding box (`[1500, 0, 300300, 367800]`), chip transform (`r0 *1 2129500,640000`), top-level non-recursive port pins (`*/10` shapes and all `114` pin labels), `Metal4` (`46/0`), and `Metal5` (`81/0`) parity against `pt_wired-v11` (`6119d790...`).

2. **Clean-Room Magic `8.3.678` Chip Extraction & `pt_slicer` Device Audit (`chip_extracted_rcx/extraction_manifest.json`):**
   - Extracted 12 deterministic `.spice.gz` netlists directly from `pt_chip_top.gds` via pinned `docker.io/hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3` (`Magic 8.3.678`) + `rcext.fixcap` (`max_cap_rel_err <= 2.8e-6 < 1e-3`).
   - Netlist diff of `v13_chip_pt_pll_ring.conly.spice.gz` vs `v11_chip_pt_pll_ring.conly.spice.gz` confirms `100%` exact device (`808` devices) and capacitor-pair (`4,621` capacitors, `0.0 fF` difference) equivalence.
   - Netlist diff of `v13_chip_pt_slicer.conly.spice.gz` (`880` devices) vs `v11_chip_pt_slicer.conly.spice.gz` (`864` devices) confirms the exact StrongARM symmetry fix: `+8` `nfet_03v3 (w=0.5u l=0.28u)` dummy load devices on `XSD0..3.3ob` and `XSE0..3.3ob` (balancing `2oa`) and `+8` `pfet_03v3 (w=6u l=0.28u, gate=VDD_WIRE_SW)` auxiliary junction-balancing devices on data samplers `XSD0..3` (matching edge samplers `XSE0..3`).

3. **Independent `BAND = 0` (`c_pll_cdr_band = 0`) & `pt_vfloor` Knee Calibration (`pll_ring_band0_and_vfloor_audit.json`):**
   - On V11/V13's `pt_pll_ring` (`3b2023c9...`, with `pt_vfloor`), `pt_vfloor` sources `+94.41 uA` at `0.70 V`, `+16.30 uA` at `0.90 V`, `+2.56 uA` at `1.00 V`, and `+0.46 uA` at `1.05 V`, turning off above its `~1.10–1.16 V` knee.
   - Historical `BAND = vreg` precharge (`1.1388 V`) settles to `1.1215 V` (`551.57 MHz`, `-80,998.5 ppm` vs `600.18 MHz`). Setting **`BAND = 0` (`c_pll_cdr_band = 0`)** places `600.180 MHz` (`2.40072 Gb/s / 4`) at `vstart_cal = 1.3957 V` (`VCTRL_settled(350..450 ns) = 1.36927 V`, `600.1727 MHz`, **`-12.13 ppm`** open-loop pre-vote error, `Kvco = 1,495.14 ppm/mV`), `>200 mV` above `pt_vfloor`'s knee.

4. **8-Sampler `600.18 MHz` Clocked Dynamic Offset A/B (`pt_wired-v11` vs `pt_wired-v13`, Full `threshold=0` Chip R+C):**

| Chip Version | Operating Point (`trim = 0`) | Mean All (`mV`) | Mean Data `d0..d3` (`mV`) | Mean Edge `e0..e3` (`mV`) | Data - Edge Skew (`mV`) | Max `|Offset|` (`mV`) | Lane Spread pk-pk (`mV`) |
|---|---|---:|---:|---:|---:|---:|---:|
| `pt_wired-v11` | `CM = 0.4574 V, VT* = 0.40 V` (`max-FE_tt`) | `-30.189` | `-27.582` | `-32.796` | `+5.214` | `34.802` | `8.424` |
| **`pt_wired-v13`** | **`CM = 0.4574 V, VT* = 0.40 V` (`max-FE_tt`)** | **`+7.917`** | **`+7.716`** | **`+8.117`** | **`-0.401`** | **`9.321` (`< 10 mV`)** | **`2.808`** |
| `pt_wired-v11` | `CM = 1.0000 V, VT* = 0.80 V` | `-24.573` | `-21.966` | `-27.180` | `+5.214` | `29.186` | `8.423` |
| **`pt_wired-v13`** | **`CM = 1.0000 V, VT* = 0.80 V`** | **`+5.911`** | **`+5.309`** | **`+6.513`** | **`-1.204`** | **`7.716` (`< 10 mV`)** | **`3.610`** |

5. **Closed-Loop `v6`/`v9` `max-FE_tt` PRBS7 Results (`2,092` Bits, `10,000` Bits, Swapped-Polarity Negative Controls, and `V11` vs `V13` A/B):**
   - Stimulus: canonical `v6`/`v9` `10 cm` FR4 `2.40072 Gb/s` waveform replayed through final-chip OpenRCX `top_max.spef` `HSRX_P/N` + `pad_hspad` + `pt_ctle` R+C + `pt_rxselect` (`scratch/v9/cross-verification/wired-front-end/max-FE_tt/sl_FE_tt.npz`, `sha256: cabb1e5add2c092f2ebad174cfcc0afd14eb0a96c8312041ce32bc709ebbb77e`, `257.00 mVppd`, `39/64 = 0.609 UI` open phases), plus `0.25x` reduced-swing (`64.25 mVppd`) stress and `v9` `word-max` (`sha256: 543e3d8d5e19a342a6b11ba8a389f5b99044ab99103f78b4b5cf6d64283e7246`) diagnostic A/B.

| Case ID | Chip | RCX Mode | Checked / Avail Bits | PRBS7 Mismatches (Direct / Linear) | Recurrence Violations | `f_end` Error (`ppm`) | Phase Span (`UI`) | `HOLD_min` (`V`) | Verdict |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| **`v13_fullrc_2092_exact`** | **`v13`** | **`fullrc` (`7,116 R`)** | **`2,092 / 2,116`** | **`0 / 0`** | **`0`** | **`-97.30`** | **`0.19870`** | **`3.24919`** | **PASS (`0 / 2,092`)** |
| **`v13_sigrc_2092_exact_t4p`** | **`v13`** | **`sigrc` (`tmax=4p`)** | **`2,092 / 2,116`** | **`0 / 0`** | **`0`** | **`-136.00`** | **`0.24183`** | **`3.24911`** | **PASS (`0 / 2,092`)** |
| **`v13_sigrc_sl_10000_fast`** | **`v13`** | **`sigrc` `pt_slicer`** | **`10,000 / 10,100`** | **`0 / 0` (`0 / 10,100` all)** | **`0`** | **`-100.24`** | **`0.34132`** | **`3.24919`** | **PASS (`0 / 10,000`)** |
| **`v13_fullrc_swap_2092_exact`** | **`v13` (swap)** | **`fullrc` (`7,116 R`)** | **`2,092 / 2,116`** | **`1,032 / 1,032` (`49.33%`)** | **`2,092` (`100%`)** | `-86.85` | `0.21649` | `3.24919` | **FAIL (neg control)** |
| **`v13_sigrc_sl_swap_10000_fast`** | **`v13` (swap)** | **`sigrc` `pt_slicer`** | **`10,000 / 10,100`** | **`4,954 / 4,954` (`49.54%`)** | **`10,000` (`100%`)** | `-98.37` | `0.33588` | `3.24919` | **FAIL (neg control)** |
| `v13_sigrc_swap_10000_both_rc_os8_t25p` | `v13` (swap) | `sigrc` both (`tmax=25p`) | `10,000 / 10,060` | `4,953 / 4,953` (`49.53%`) | `9,997` (`99.97%`) | `-22.57` | `0.47601` | `3.24920` | **FAIL (neg control)** |
| `v11_fullrc_2092_exact` | `v11` (A/B) | `fullrc` (`5,341 R`) | `2,092 / 2,116` | `0 / 0` | `0` | `+104.23` | `0.26694` | `3.24921` | `PASS` (`+34%` wider phase span vs `v13`) |
| `v11_sigrc_sl_10000_fast` | `v11` (A/B) | `sigrc` `pt_slicer` | `10,000 / 10,100` | `0 / 0` | `0` | `-77.18` | `0.34300` | `3.24919` | `PASS` |
| `v13_sigrc_10000_both_rc_os8_t25p` | `v13` (`-675 ppm` stress) | `sigrc` both (`tmax=25p`) | `10,000 / 10,060` | `15 / 15` (`0 / 8,011` prefix) | `45` | `+96.54` | `0.47743` | `3.24921` | Stays locked (`+96.5 ppm`) under `-675 ppm` Gear-2 `tmax=25p` initial offset |
| `v11_sigrc_10000_both_rc_os8_t25p` | `v11` (`-671 ppm` stress) | `sigrc` both (`tmax=25p`) | `10,000 / 10,064` | `131 / 131` | `100` | **`+1,149.28`** | **`0.98808`** | `3.24921` | **UNLOCKS / cycle-slips** (`+1,149 ppm`, `0.988 UI`) under identical `-671 ppm` stress |
| `v13_sigrc_lowswing0p25_2092_exact` | `v13` (`0.25x` `64.25 mVppd`) | `sigrc` | `2,092 / 2,116` | `0 / 0` | `0` | `-15.04` | `0.26604` | `3.24920` | **PASS (`0 / 2,092`)** |
| `v11_sigrc_lowswing0p25_2092_exact` | `v11` (`0.25x` `64.25 mVppd`) | `sigrc` | `2,092 / 2,116` | `0 / 0` | `0` | `+62.30` | `0.23599` | `3.24921` | `PASS` (`4.1x` larger `|f_end|` vs `v13`) |
| `v13_sigrc_wordmax_1549ns_t4p` | `v13` (`v9 word-max`) | `sigrc` (`tmax=4p`) | `2,088 / 2,088` | **`13 / 13`** | `39` | `+116.78` | `0.29944` | `3.24912` | Locked (`13` vs `v9` ideal behavioural `FL_tt`'s `15` mismatches) |
| `v11_sigrc_wordmax_1549ns_t4p` | `v11` (`v9 word-max`) | `sigrc` (`tmax=4p`) | `2,088 / 2,088` | `16 / 16` | `48` | `-33.56` | `0.22067` | `3.24915` | `16` mismatches (vs `609` unlocked on `BAND=vreg`) |

---

## 2. File Inventory & Verification Commands

| File | Description |
|---|---|
| `wired_v13_chip_gds_audit.json` | KLayout `0 DBU` cell & full-chip `LayoutDiff` audit across `pt_wired-v11` (`bfc44723...`, `92e3b874...`) and `pt_wired-v13` (`91ce0954...` unfilled and `083f6b1d...` final post-art filled), plus `0 DBU` XOR against `slicer_v12.gds` (`accaa417...`) and `pll_ring_kx2_vf.gds` (`3b2023c9...`). |
| `pll_ring_band0_and_vfloor_audit.json` | Chip-extracted `pt_pll_ring` (`3b2023c9...`) `pt_vfloor` settled DC knee curve (`0.70..1.45 V`) and `BAND = 0` (`c_pll_cdr_band = 0`) vs `BAND = vreg` `600.18 MHz` open-loop calibration (`vstart_cal = 1.3957 V`, `-12.13 ppm`). |
| `final_chip_wired_prbs7_second_person_rerun.json` | Master scorecard for the 8-sampler `600.18 MHz` dynamic offset A/B and all 14 closed-loop PRBS7 runs (`2,092` bits, `10,000` bits, swapped-polarity negative controls, and `V11` vs `V13` A/B) with input/output SHA-256 digests and AWS Batch provenance. |
| `chip_extracted_rcx/*.spice.gz` | 12 deterministic gzipped SPICE netlists (`fullrc` `threshold=0`, `sigrc`, and `conly`) extracted directly from `pt_wired-v11` and `pt_wired-v13` `pt_chip_top.gds` via `Magic 8.3.678` + `rcext.fixcap`, plus `extraction_manifest.json`. |
| `events/*_events.npz` | 14 compressed crossing-time & sampled-voltage event captures (`q`, `ph`, `ck`, `direct`, `linear`, `hold_min`, `end`, `rows`) enabling instant deterministic bit/phase/frequency re-scoring. |
| `scripts/run_wired_v13_chip_gds_audit.py` | Reproduces `wired_v13_chip_gds_audit.json` via KLayout (`OMP_NUM_THREADS=1`). |
| `scripts/run_magic_678_chip_rcx.py` | Reproduces `chip_extracted_rcx/*.spice.gz` from `pt_wired-v11` and `pt_wired-v13` `pt_chip_top.gds` via `iic-osic-tools@sha256:89641950...` (`Magic 8.3.678`) + `rcext.fixcap`. |
| `scripts/run_wired_prbs7_second_person_rerun.py` | Independently re-scores all 14 `events/*_events.npz` captures (with positive/negative PRBS7 scorer self-tests) against `final_chip_wired_prbs7_second_person_rerun.json`. |

### Quick Verification

```sh
(cd docs/reviews/evidence/v13_wired_verification && shasum -a 256 -c SHA256SUMS)
python3 docs/reviews/evidence/v13_wired_verification/scripts/run_wired_prbs7_second_person_rerun.py --rescore-only
```
