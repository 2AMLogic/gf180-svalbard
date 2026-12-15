# Recorded assurance runs (v11 inputs, base `66a4ca53`, 2026-12-15)

Every line below is the stdout summary of the command named beside it; the JSON report is the file of the same stem.
Tools run from `tools/assurance/` with python 3.12 + klayout 0.30.14 in a worktree venv, single process, about 1 s per
macro. These are the auditors' outputs on the recorded v11 artifacts, not new errata: items that touch a `killers/`
baseline are listed under "Findings that touch the baselines" for the risk register.

## `audit_dc_em.py` on both chips (`pin_currents.json` x `k2_<chip>_ir.json`)

| command | result | hook joints audited | over the continuous limit | without a k2 joint row | rail rows |
|---|---|---|---|---|---|
| `--chip rf --temp 110 --out recorded/dc_em_rf_110C.json` | FAIL | 230 | **38** | 130 | 7 design points, 0 over |
| `--chip wired --temp 110 --out recorded/dc_em_wired_110C.json` | FAIL | 220 | **31** | 138 | 5 design points, 0 over |
| `--chip rf --temp 85 --out recorded/dc_em_rf_85C.json` | FAIL | 230 | 21 | 130 | 7, 0 over |
| `--chip wired --temp 85 --out recorded/dc_em_wired_85C.json` | FAIL | 220 | 19 | 138 | 5, 0 over |

Worst hook joints at 110 C (current = `pin_currents.json` `avg_ma`; capacity = cuts x 0.28 mA + sqrt(um2) x 1.0 mA/um):

| chip | pin | net | mA | joint | dc cap mA | derate | k2 short-life cap mA |
|---|---|---|---|---|---|---|---|
| rf | `obs_pre4_ref.VSS` | VSS | 3.60 | 0 cuts, 0.04 um2 | 0.20 | x0.056 | 3.9 |
| rf | `core_bias.VSS` | VSS | 1.94 | 0 cuts, 0.07 um2 | 0.27 | x0.136 | 5.7 |
| rf | `rfdriver.VSS` | VSS | 74.04 | 9 cuts, 96.66 um2 | 12.35 | x0.167 | 255.9 |
| rf | `obs_pre4_{aux,cdr,pll,wsmp}.VSS` | VSS | 3.60 each | 1 cut, 0.11 um2 | 0.61 | x0.170 | 12.4 |
| wired | `obs_pre4_wire.VSS` | VSS | 3.60 | 0 cuts, 0.04 um2 | 0.20 | x0.056 | 4.1 |
| wired | `char_cmldiv.VSS` | VSS | 4.82 | 1 cut, 0.11 um2 | 0.61 | x0.127 | 12.4 |
| wired | `wrx_cap.VSS` | VSS | 55.97 | 1 cut, 56.2 um2 | 7.78 | x0.139 | 162.3 |

Every `RAIL_*` net (rf: `RAIL_conv` 22.8, `RAIL_debug` 50.8, `RAIL_lo` 33.3, `RAIL_lod` 94.3, `RAIL_pll` 38.3,
`RAIL_rf_rx` 46.1, `RAIL_rf_tx` 107.6 mA; wired: `RAIL_wired_tx`, `RAIL_wired_cap`, `RAIL_debug`, `RAIL_wired_rx`,
`RAIL_pll`) is at the `island_trunks.py` sizing rule, 1 mA/um drawn: **zero margin on Metal4 at 110 C** (limit 1.0), 2.2x on
Metal5. No `--rail-geometry` crossing was recorded: the v11 `place.json` island-trunk geometry is not in the repo, so the
"RAIL_rf_tx 1.0 um Metal2 crossing" of the issue is accepted through `--rail-geometry` when its owner supplies it (a 1.0 um
Metal2 crossing rates 1.0 mA continuous at 110 C, 2.09 mA at 85 C).

## `audit_whole_die_wells.py` on real macro GDS (`recorded/wells/`)

| GDS (`analog/.../generated/...`) | top | result | merged NWELL+DNWELL tubs | iso-LVPWELL pockets |
|---|---|---|---|---|
| `rf_tx/rfdriver.gds` | `pt_rfdriver` | PASS | 36 / 0 untapped | 2 / 0 untapped |
| `wired_rx/ctle.gds` | `pt_ctle` | PASS | 191 / 0 | 3 / 0 |
| `pads/stress-safe-families/wired-receive-usb/combined.gds` | `pad_wirepad` | PASS | 81 / 0 | 0 (no DNWELL) |
| `timing/lo_vreg.gds` | `pt_lo_vreg` | PASS | 112 / 0 | 0 |
| `rf_rx/bbfilter_i.gds` | `pt_bbfilter_i` | PASS | 162 / 0 | 0 |
| `wired_tx/fast/pt_wiredtx8.gds` | `pt_wiredtx8` | PASS | 47 / 0 | 0 |
| `island_support/isw/isw_wired.gds` | `isw_wired` | PASS | 3 / 0 | 0 |
| `island_support/iso-family/iso_clamp_x4.gds` | `iso_clamp_x4` | PASS | 1 / 0 | 0 |
| `pads/stress-safe-families/wired-receive-hs/pad_hspad.gds` | `pad_hspad` | PASS | 68 / 0 | 0 |
| `pads/stress-safe-families/rf-tx/pad.gds` | `pad_rftxpad` | PASS | 20 / 0 | 0 |
| `bringup_control/pt_wtx_fallback_control.gds` | `pt_wtx_fallback_control` | PASS | 11 / 0 | 0 |

732 tubs and 5 isolated pockets, 100 % / 100 %. The whole die was not run here: `pt_chip_top.gds` is not in this checkout
and a full-die flatten belongs on batch compute.

## Findings that touch the baselines (reported, nothing relaxed)

* **`k2_hookir.py` rates only the `heavy.json` pins.** Every other pin carries `mA = 0` in `k2_*_ir.json`, so a joint such
  as `obs_pre4_aux.VSS` (1 cut, 0.11 um2) is `ok` there while `pin_currents.json` rates it 3.6 mA: 5.9x over the 110 C
  lifetime limit and 2.8x over the 85 C one. The 110 C over-limit sets are rf 38 / wired 31 (85 C: 21 / 19); 12 / 7 of
  them carry >= 5 mA (rfdriver.VSS, wrx_cap.VSS, ...).
* **The hook rule is a short-life cap by design.** `5.6 mA/cut` and `20.9 mA/um` are the 85 C DRM values x 10
  (`hookup.py`: "32 C, short life, 85 C DRM x 10 capped"); against the lifetime column the plate-hooked heavy pins are
  over by about 3x at 85 C and 6-7x at 110 C (`rfdriver.VSS` 2.9x / 6.0x, `wrx_cap.VSS` 3.4x / 7.2x). That is the
  expected gap between bench life and T0.1 > 100k h, and the derating column is the number for the risk register.
* **`island_trunks.py` `J_TARGET = 1.0 mA/um` equals the 110 C Metal1-4 limit**, so a trunk sized exactly to the rule has
  no lifetime margin on Metal4 at 110 C (2.09x at 85 C).
* **`pad_wirepad` (PAD-18):** the K8 allowance of 2 floating NWELL is not needed on this revision - the whole-die view and a
  K8-style PMOS-bearing scan both find 0 uncontacted tubs; the auto-bulk wells are contacted and float by netlist, which
  is `run_k8.py`'s SPICE-scan domain, not a geometric gap.
* **No cross-baseline disagreement** on the eleven macros: every tub and pocket the K8 geometry would call tapped is
  tapped in the merged view, and the merge adds no finding.
