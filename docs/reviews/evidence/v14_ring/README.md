# V14 `pt_pll_ring` (`pll_ring_v14.gds`) Signoff Evidence Index

Staged V14 shared 8-phase PLL ring (`pt_pll_ring`) signoff package for both `pt_wired-v14` and `pt_rf-v14`, closing GitHub Issue #9 (`85 °C` dynamic `HOLD` leakage in `pt_lock2`) with a true cross-coupled static CMOS `HOLD` latch + static `LK` keeper (`pt_lock_v14`) and `pt_vfloor` r2 (`VFG` enable undershoot & low-`VCTRL` floor-fight fix), while preserving `0 DBU^2` XOR on `ct_ring9_kx2`, cell bounding box, all `34/34` pins, and `kl_abstract.py` `Metal1..Metal5` LEF `PIN` and `OBS` geometry vs V11 `3b2023c9...`.

Full documentation, scripts, GDS, extracted R+C netlists, and all 10 JSON signoff records live under [`scratch/v14/ring/`](../../../../scratch/v14/ring/README.md) with full manifest [`scratch/v14/ring/SHA256SUMS`](../../../../scratch/v14/ring/SHA256SUMS).

## Key Deliverables & SHA-256 Digests

- **`scratch/v14/ring/eco/pll_ring_v14.gds`** (`pt_wired-v14` `pll_cdr`): `a9692f18117bc1f3fbb4a80e6ea493bef9ea57a33582df758271b4a583bc2ca2`
- **`scratch/v14/ring/eco/pll_ring_v14.rc.spice.gz`**: `abf3cf85a852ad8728ae34055047cc1a38c629dc873121f55fe18d005f41b673`
- **`scratch/v14/ring/eco/pll_ring_v14_rf.gds`** (`pt_rf-v14` `pll_cdr`, 1-wire `6.72 µm` M5 shift in `pt_lock2w` for `>6.55 µm` over-macro `VSS` M5 strap clearance): `f244bb8373b59b2b9e02eacbd7049af010237c6cd5b9679aeb1da0b84e0f67e0`
- **`scratch/v14/ring/eco/pll_ring_v14_rf.rc.spice.gz`**: `9e602e1498769f709c4fd642a7faaa34c6c79060354b247829e3a4c3e401d0df`
- **`scratch/v14/ring/eco/pll_ring_v14.lvs.spice`**: `f6733be9b88d01c7a1ab52648ec3194048f136d7653e319b673698c4cbfd0f82`
- **`scratch/v14/ring/eco/pll_ring_v14_hier.spice`**: `56482c48112651898946dc18b27a7b2004195c4755988fd18c90ccbd6698df6c`

## Verified Signoff Gates (`10/10` PASS)

1. `scratch/v14/ring/records/layout_invariants.json` (`pass_gate: true`) — `0.000 um` bbox delta, `0 DBU^2` `ct_ring9_kx2` XOR, `34/34` pins `0 DBU^2` XOR, `Metal1..Metal5` LEF `PIN` & `OBS` `0 DBU^2` XOR.
2. `scratch/v14/ring/records/drc.json` (`pass: true`) — KLayout `0.30.12` main = `0`, antenna = `0`; Magic `8.3.678` `drc(full)` = `0`; wafer.space precheck container (`c1ad92b9d73d`, Magic `8.3.706`) `drc(full)` = `0`.
3. `scratch/v14/ring/records/lvs.json` (`pass: true`) — Magic + Netgen `1.5.323` (`Circuits match uniquely.`, `34/34` pins, `0` property errors) AND KLayout `0.30.12` `gf180mcu.lvs` (`Congratulations! Netlists match.`, `846` leaf devices), plus `3/3` seeded negative controls (`neg_width_mutation`, `neg_net_open`, `neg_wiring_swap`) rejected by BOTH tools.
4. `scratch/v14/ring/records/rcx.json` (`pass: true`) — Magic `8.3.678` full `diag` R+C (`7,803` resistors, `min_ohm = 0.0014`, `0` sub-milliohm resistors, `DN-ATB_VCTRL = 4.7101 fF <= 7.6 fF`).
5. `scratch/v14/ring/records/static_hold_85c_110c_and_controls.json` (`pass: true`) — `18/18` `100.0 s` DC static equilibrium states (`0.000000 V` droop at `85 °C` & `110 °C`), `12/12` `10.0 s` `HOLD=1` leakage A/B (`V14` `0.00000 V` droop vs `V12` collapsing in `6.0–2032 ms` to `0.00000 V`), `15/15` `HOLD=0` `1/5/50 us` divided-reference PFD tests, and `16/16` full-macro active-VCO `HOLD=1` + mandatory negative controls (`EN=0`, cycle-slipping, post-lock reference-stepped coarse-error clear, cold `HOLD=1`).
6. `scratch/v14/ring/records/wired_multi_corner_ab.json` (`pass: true`) — Multi-corner (`-40 °C`, `27 °C`, `85 °C`) Wired R+C startup & `85 °C` CDR handover `HOLD=1` (`A/B` vs V11).
7. `scratch/v14/ring/records/tim13_tt_spread.json` (`pass: true`) — `31.321 ps <= 36.8 ps` open-loop `600 MHz` (`-0.405 ps` vs V11) & `33.218 ps <= 36.8 ps` closed-loop `pt_ptrim`-loaded TT.
8. `scratch/v14/ring/records/low_vctrl_480_n10_ff.json` (`pass: true`) — `25.568 mV pp < 45 mV` (`1.684x` ripple reduction vs V11, clean `LOCK` vs `0%` on V11).
9. `scratch/v14/ring/records/rf_640_multi_corner_ab.json` (`pass: true`) — `15/15` full-board RF `640 MHz / 16` Cold Acquisition (`1500 ns` checkpoint + settled) & Warm-Restart (`1560 ns` checkpoint + settled) across `-40 °C`, `22/27/32 °C`, and `85 °C` (`FF`, `TT`, `SS` + V11 `85 °C` A/B).
10. `scratch/v14/ring/records/pll_ring_core_assessment.json` (`KEEP_UNTOUCHED`).
