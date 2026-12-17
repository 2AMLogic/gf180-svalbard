# Svalbard V14 Deterministic Pre-Drawn Top-Level Power & TX Trunks (`pt_rf-v14` & `pt_wired-v14`)

## 1. Architecture & Zero-Router-Retry Design

Per chip owner V14 specification, all top-level supply and `WTX-08` differential pre-drive trunk closures in `scratch/v14/trunks/` are **100% deterministic, coordinate-pinned 90° Manhattan KLayout ECO overlays** (`0` OpenROAD global/detailed router retries):

- **`apply_rf_v14_trunks.py` + `rf_v14_trunks_geometry.json` (`pt_rf-v14`):**
  Inserts `749,968` `5 nm`-grid-aligned integer-DBU Manhattan boxes (`659,380` `260 × 260 nm` multi-cut `Via2`/`Via3`/`Via4` landing cuts at `>= 360 nm` cut spacing + slotted `Metal2`..`Metal5` plates with `3 × 3 µm` physical `MSLOT` relief holes wherever metal exceeds `30 × 30 µm`) into `pt_island_bar` and `pt_direct_land`:
  1. **`RAIL_rf_rx` (`46.128 mA` nominal / `49.712 mA` at `5.5 mA/mixer`):** Wide `Metal5`/`Metal4`/`Metal3`/`Metal2` trunk and multi-cut via landing plates from `isw_rf_rx.VISL` to `lna.VDD`, `bbfilter_i.VDD`, `bbfilter_q.VDD`, `rxmix_i.VDD`, and `rxmix_q.VDD`.
  2. **4 Analog `VSS` Ground Straps (`VSS__HK235..238` in `pt_direct_land`):** Direct `Metal3`–`Metal5` + multi-cut `Via3`/`Via4` straps from `rxmix_i.VSS`, `rxmix_q.VSS`, `bbfilter_i.VSS`, and `bbfilter_q.VSS` onto adjacent `pt_pdn` `VSS` rails, bypassing the `0.23 µm` `Metal1` router bottlenecks (`78.5 Ω` / `32.2 Ω`).
  3. **`RAIL_rf_tx` (`107.566 mA`):** Dual-switch wide `Metal5`/`Metal4`/`Metal3`/`Metal2` distribution trunk and multi-cut landing arrays from `isw_rf_tx.VISL` + `isw_rf_tx_b.VISL` to `lo_txbuf.VDD` (`71.16 mA`), `rfdriver.VDD` (`29.098 mA`), `txmix_i.VDD` (`2.436 mA`), `txmix_q.VDD` (`2.436 mA`), and `txsum.VDD` (`2.436 mA`).

- **`apply_wired_v14_trunks.py` + `wired_v14_trunks_geometry.json` (`pt_wired-v14`):**
  Inserts `601,502` `5 nm`-grid-aligned integer-DBU Manhattan boxes (`535,785` `260 × 260 nm` multi-cut `Via2`/`Via3`/`Via4` cuts + slotted `Metal2`..`Metal5` plates) into `pt_direct_land` and `pt_island_bar`:
  1. **`WTX-08` P/N-Matched Differential Pre-Drive Trunks (`pt_direct_land`):** Wide `Metal4`/`Metal5` parallel reinforcement trunks + multi-cut via arrays from `wiredtx` to `pad_wire_tx` on **`TX_MAIN_P`**, **`TX_MAIN_N`**, **`TX_POST_P`**, and **`TX_POST_N`** (`< 60 Ω` at `hot_110C` and `<= 0.02 Ω` `tlef` P/N skew vs `<= 0.50 Ω` budget). High-speed pad bond nets `WIRE_TX_P` and `WIRE_TX_N` are 100% untouched.
  2. **`RAIL_wired_tx` (`165.4 mA` load sum, `pt_island_bar`):** Wide `Metal5`/`Metal4`/`Metal3`/`Metal2` trunk and multi-cut via arrays from `isw_wired_tx_a.VISL` + `isw_wired_tx_b.VISL` to `wiredtx.VDD` (`100.8 mA`), `pad_wire_tx.VDD` (`25.2 mA`), `usb_txdrv.VDD` (`24.0 mA`), `pad_usb.VDD` (`9.6 mA`), `cascode_pump.VDD` (`2.4 mA`), `steer_{4,5}.VDD`, and `iso_wtx_dx.VDD`.
  3. **`VREG_TX` (`12.24 mA`, `pt_direct_land`):** `Metal4`/`Metal5` + `Via4` EM reinforcement strap from `pll_vreg2.VOUT_TX` to `pll_tx.VDD`.

Both applicators disable GDS timestamps (`SaveLayoutOptions.gds2_write_timestamps = False`), verify the input GDS SHA-256 before applying any shape, and produce **bit-identical output GDS SHA-256 hashes** across repeated invocations.

---

## 2. Deterministic Artifact & Full-Chip GDS SHA-256 Ledger

| Chip | Artifact | SHA-256 | Boxes / Via Cuts |
|---|---|---|---|
| `pt_rf-v14` | Read-only baseline unfilled GDS (`pt_rf_v12_cnv09_unfilled`) | `841d0635dd8799a1898252620b9751a77b76e8351de4723143d44a43d9f2bab8` | — |
| `pt_rf-v14` | `rf_v14_trunks_geometry.json` | `9efe1e430ddb08b07ffb95f43ba6fa7da30b0b48ea50788096aeb78edc56cb3d` | `749,968` boxes (`659,380` via cuts) |
| `pt_rf-v14` | Applied unfilled V14 GDS (`pt_chip_top.gds`, 2-run bit-identical) | `edec091910f2d916766bf14a926667b7c5caf59129fb06c5d03253e8005d9b1d` | `router_retries = 0` |
| `pt_wired-v14` | Read-only baseline unfilled GDS (`pt_wired_v13_unfilled`) | `91ce0954b0f760fbbddbb9c80f6721cf4102296082023ff70a0c2e6b05b9e331` | — |
| `pt_wired-v14` | `wired_v14_trunks_geometry.json` | `82d8c81145f808a0c4417ae68df3ce33fc07c366f86dba856653f99bcc97daa1` | `601,502` boxes (`535,785` via cuts) |
| `pt_wired-v14` | Applied unfilled V14 GDS (`pt_chip_top.gds`, 2-run bit-identical) | `48d34dc1b13852f5627f9220dd89be21fc91c7e1c99f7d5ee9b48c946ab5d76e` | `router_retries = 0` |

---

## 3. Quantitative Before vs After Electrical & `110 °C` DC EM Results

All meshes are extracted directly from the full-chip GDS (`M1`..`M5`, `V1`..`V4`) and solved by the 2D finite-volume SuperLU solver (`mesh_em_solver.py` + `verify_v14_resistance_and_em.py`) against GF180MCU DRM Section 14.2 `110 °C` unidirectional continuous DC EM limits (**`0.28 mA/cut`** `V1`–`V4` Table 14.4; **`1.0 mA/µm`** `M1`–`M4`, **`2.2 mA/µm`** `M5` 9K/11K Table 14.3).

### 3.1 `pt_rf-v14` Before (`V12` Baseline) vs After (`V14`)

| Net / Branch | Pin | Current (`mA`) | Baseline `R_eff` (`tlef` Ω) | V14 `R_eff` (`tlef` / `hot_110C` Ω) | Target (`tlef` Ω) | Baseline IR Drop (`mV`) | V14 Simultaneous IR Drop (`tlef` / `hot_110C` mV) | Baseline `110 °C` EM (Via / Met) | V14 `110 °C` EM (`tlef` Via / Met) | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `RAIL_rf_rx` | `lna.VDD` | `25.680` | `87.8144` | **`0.9214`** / `1.3744` | `<= 2.50` | `2963.98` | **`28.26`** / `42.21` | `40.95x` / `45.86x` | **`0.6813x` / `0.9046x`** (`5.5mA/mix`: `0.6915x` / `0.9149x`) | **PASS** |
| `RAIL_rf_rx` | `bbfilter_i.VDD` | `6.384` | `107.8296` | **`2.4228`** / `3.6388` | `<= 2.50` | `2672.41` | **`31.38`** / `47.08` | *(rail shared)* | *(rail shared; `hot`: `0.6771x` / `0.9281x`)* | **PASS** |
| `RAIL_rf_rx` | `bbfilter_q.VDD` | `6.384` | `77.8474` | **`0.5584`** / `0.8442` | `<= 2.50` | `2356.91` | **`9.35`** / `14.15` | *(rail shared)* | *(rail shared)* | **PASS** |
| `RAIL_rf_rx` | `rxmix_i.VDD` | `3.708` (`5.50`) | `115.4452` | **`2.1400`** / `3.1477` | `<= 2.50` | `2647.29` | **`22.88`** (`30.52` @ `5.5mA`) | *(rail shared)* | *(rail shared)* | **PASS** |
| `RAIL_rf_rx` | `rxmix_q.VDD` | `3.708` (`5.50`) | `112.7538` | **`2.1558`** / `3.1702` | `<= 2.50` | `2615.13` | **`22.93`** (`30.60` @ `5.5mA`) | *(rail shared)* | *(rail shared)* | **PASS** |
| `VSS__HK235` | `rxmix_i.VSS` | `5.500` | `78.5466` | **`0.4119`** / `0.6090` | `<= 0.80` | `432.01` | **`2.27`** / `3.35` | `3.39x` / `24.44x` | **`0.3366x` / `0.6382x`** | **PASS** |
| `VSS__HK236` | `rxmix_q.VSS` | `5.500` | `32.2117` | **`0.6360`** / `0.9585` | `<= 0.80` | `177.16` | **`3.50`** / `5.27` | `4.10x` / `23.91x` | **`0.6913x` / `0.4161x`** | **PASS** |
| `VSS__HK237` | `bbfilter_i.VSS` | `6.384` | `6.7750` | **`0.0988`** / `0.1517` | `<= 0.80` | `43.25` | **`0.63`** / `0.97` | `5.70x` / `3.99x` | **`0.2607x` / `0.3544x`** | **PASS** |
| `VSS__HK238` | `bbfilter_q.VSS` | `6.384` | `4.7061` | **`0.0751`** / `0.1147` | `<= 0.80` | `30.04` | **`0.48`** / `0.73` | `5.78x` / `3.99x` | **`0.2245x` / `0.3945x`** | **PASS** |
| `RAIL_rf_tx` | `lo_txbuf.VDD` | `71.160` | `6.5889` | **`0.1867`** / `0.2811` | `<= 1.50` | `601.28` | **`17.31`** / `26.06` | `6.41x` / `25.06x` | **`0.8279x` / `0.9863x`** (`hot`: `0.7872x` / `0.9778x`) | **PASS** |
| `RAIL_rf_tx` | `rfdriver.VDD` | `29.098` | `5.7372` | **`0.2842`** / `0.4246` | `<= 1.50` | `490.76` | **`17.39`** / `26.09` | *(rail shared)* | *(rail shared)* | **PASS** |
| `RAIL_rf_tx` | `txmix_i.VDD` | `2.436` | `109.0000` | **`1.1095`** / `1.6498` | `<= 1.50` | `526.12` | **`18.96`** / `28.46` | *(rail shared)* | *(rail shared)* | **PASS** |
| `RAIL_rf_tx` | `txmix_q.VDD` | `2.436` | `118.4191` | **`0.2585`** / `0.3872` | `<= 1.50` | `288.47` | **`9.86`** / `14.92` | *(rail shared)* | *(rail shared)* | **PASS** |
| `RAIL_rf_tx` | `txsum.VDD` | `2.436` | `128.4222` | **`0.7080`** / `1.0496` | `<= 1.50` | `573.43` | **`20.57`** / `30.79` | *(rail shared)* | *(rail shared)* | **PASS** |

### 3.2 `pt_wired-v14` Before (`V13` Baseline) vs After (`V14`)

| Net / Trunk | Pin / Endpoint | Current (`mA`) | Baseline `R_eff` (`tlef` / `hot` Ω) | V14 `R_eff` (`tlef` / `hot_110C` Ω) | Target | Baseline Drop (`tlef` mV) | V14 Drop (`tlef` / `hot_110C` mV) | Baseline `110 °C` EM (Via / Met) | V14 `110 °C` EM (`tlef` Via / Met) | Verdict |
|---|---|---:|---:|---:|---|---:|---:|---:|---:|---|
| `RAIL_wired_tx` | `wiredtx.VDD` | `100.800` | `0.4913` / `0.7174` | **`0.1117`** / **`0.1630`** | Low-IR + EM `<= 1.0x` | `59.31` | **`13.62`** / `19.86` | `224.84x` / `138.64x` | **`0.9429x` / `0.9411x`** (`hot`: `0.9429x` / `0.9420x`) | **PASS** |
| `RAIL_wired_tx` | `pad_wire_tx.VDD` | `25.200` | `88.5140` / `138.0037` | **`0.3649`** / **`0.5390`** | Low-IR + EM `<= 1.0x` | `3411.20` | **`13.56`** / `19.99` | *(rail shared)* | *(rail shared)* | **PASS** |
| `RAIL_wired_tx` | `usb_txdrv.VDD` | `24.000` | `163.9695` / `254.8560` | **`0.2490`** / **`0.3735`** | Low-IR + EM `<= 1.0x` | `6260.47` | **`12.06`** / `17.82` | *(rail shared)* | *(rail shared)* | **PASS** |
| `RAIL_wired_tx` | `pad_usb.VDD` | `9.600` | `183.7246` / `285.3491` | **`0.5309`** / **`0.7870`** | Low-IR + EM `<= 1.0x` | `5969.43` | **`11.98`** / `17.65` | *(rail shared)* | *(rail shared)* | **PASS** |
| `RAIL_wired_tx` | `cascode_pump.VDD` | `2.400` | `128.1498` / `200.4574` | **`0.1247`** / **`0.1855`** | Low-IR + EM `<= 1.0x` | `3432.08` | **`6.80`** / `9.99` | *(rail shared)* | *(rail shared)* | **PASS** |
| `VREG_TX` | `pll_vreg2.VOUT_TX -> pll_tx.VDD` | `12.240` | `7.8238` / `11.1680` | **`7.3437`** / **`10.4732`** | EM `<= 1.0x` | `95.76` | **`89.89`** / `128.19` | `3.1226x` / `1.3909x` | **`0.1717x` / `0.9273x`** | **PASS** |
| `WTX-08` `TX_MAIN_P` | `wiredtx -> pad_wire_tx.MAIN_P` | *(AC gate)* | `145.7924` / `224.0625` | **`29.5200`** / **`43.5346`** | `hot < 60 Ω` | — | — | — | — | **PASS** |
| `WTX-08` `TX_MAIN_N` | `wiredtx -> pad_wire_tx.MAIN_N` | *(AC gate)* | `142.5843` / `217.4870` | **`29.5087`** / **`44.6579`** | `hot < 60 Ω` | — | — | — | — | **PASS** |
| **`WTX-08` `MAIN` Skew** | `|R(MAIN_P) - R(MAIN_N)|` | — | `3.2081 Ω` (`tlef`) | **`0.0113 Ω` (`tlef`)** / `1.1233 Ω` (`hot`) | **`tlef <= 0.50 Ω`** | — | — | — | — | **PASS** |
| `WTX-08` `TX_POST_P` | `wiredtx -> pad_wire_tx.POST_P` | *(AC gate)* | `105.7010` / `160.6245` | **`33.9177`** / **`51.0269`** | `hot < 60 Ω` | — | — | — | — | **PASS** |
| `WTX-08` `TX_POST_N` | `wiredtx -> pad_wire_tx.POST_N` | *(AC gate)* | `110.8776` / `168.7378` | **`33.8997`** / **`51.4519`** | `hot < 60 Ω` | — | — | — | — | **PASS** |
| **`WTX-08` `POST` Skew** | `|R(POST_P) - R(POST_N)|` | — | `5.1766 Ω` (`tlef`) | **`0.0180 Ω` (`tlef`)** / `0.4250 Ω` (`hot`) | **`tlef <= 0.50 Ω`** | — | — | — | — | **PASS** |

---

## 4. Full-Die Physical, Isolation, DRC & Connectivity/LVS Signoff Gates

| Gate | Script | `pt_rf-v14` Evidence & Result | `pt_wired-v14` Evidence & Result |
|---|---|---|---|
| **Gate A: Determinism & 51-Layer Full-Die XOR** | `verify_v14_xor_and_isolation.py --run-negctl` | `evidence/rf_v14_xor_isolation.json`: **`PASS`** (`44` non-trunk layers `0 DBU²` XOR; `7` trunk layers `0 DBU²` XOR outside drawn spec; `10 × 10 nm` negative control caught = `100 DBU²`) | `evidence/wired_v14_xor_isolation.json`: **`PASS`** (`44` non-trunk layers `0 DBU²` XOR; `7` trunk layers `0 DBU²` XOR outside drawn spec; `10 × 10 nm` negative control caught = `100 DBU²`) |
| **Gate B: Full-Die Foundry DRC (`3932 × 5122 µm`)** | `verify_v14_drc.py` (`gf180mcu.drc`, `gf180mcuD`, `deep`) | `evidence/rf_v14_drc_summary.json`: **`PASS`** (`0` `all,-antenna,-density,-cup` items, `0` `antenna` items, `0` new `cup` items; **`total_new_violations = 0`**) | `evidence/wired_v14_drc_summary.json`: **`PASS`** (`0` `all,-antenna,-density,-cup` items, `0` `antenna` items, `0` new `cup` items; **`total_new_violations = 0`**) |
| **Gate C: Full-Chip Connectivity & LVS (`K1` + `K2`)** | `verify_v14_connectivity_lvs.py` | `evidence/rf_v14_connectivity_lvs.json` + `k2_rf_v14_ir.json`: **`PASS`** (`K1` `0` P0 + `3/3` negctls caught; `K2 supply` `0` fails + `2/2` negctls caught; `K2 hookir` `0` fails + `1/1` negctl caught) | `evidence/wired_v14_connectivity_lvs.json` + `k2_wired_v14_ir.json`: **`PASS`** (`K1` `0` P0 + `3/3` negctls caught; `K2 supply` `0` fails + `2/2` negctls caught; `K2 hookir` `0` fails + `1/1` negctl caught) |
| **Gate D: 2D Mesh Resistance, Skew & `110 °C` DC EM** | `verify_v14_resistance_and_em.py` + `audit_dc_em.py` | `evidence/rf_v14_resistance_and_em.json` + `rf_v14_audit_dc_em_110C.json`: **`PASS`** (`rails: 13 rows, 0 over`, all target joints `PASS`) | `evidence/wired_v14_resistance_and_em.json` + `wired_v14_audit_dc_em_110C.json`: **`PASS`** (`rails: 13 rows, 0 over`, all target joints `PASS`) |
| **Gate E: Unit, Negative-Control & Invariant Suite** | `test_v14_trunks.py` | `5/5` tests executed (`0` skipped), **`100% PASS`** | `5/5` tests executed (`0` skipped), **`100% PASS`** |

---

## 5. Single-Threaded Reproduction Commands (`OMP_NUM_THREADS=1`)

```bash
# 1. Apply deterministic coordinate-pinned trunks (0 router retries)
OMP_NUM_THREADS=1 python3 scratch/v14/trunks/apply_rf_v14_trunks.py \
  --input-gds /path/to/pt_rf_v12_cnv09_unfilled/chip/pt_chip_top.gds \
  --output-gds "$TMPDIR/pt_rf_v14_unfilled.gds" \
  --report-json scratch/v14/trunks/evidence/rf_v14_apply_manifest.json

OMP_NUM_THREADS=1 python3 scratch/v14/trunks/apply_wired_v14_trunks.py \
  --input-gds /path/to/pt_wired_v13_unfilled/chip/pt_chip_top.gds \
  --output-gds "$TMPDIR/pt_wired_v14_unfilled.gds" \
  --report-json scratch/v14/trunks/evidence/wired_v14_apply_manifest.json

# 2. Run full-die 51-layer XOR + 10x10 nm negative control
OMP_NUM_THREADS=1 python3 scratch/v14/trunks/verify_v14_xor_and_isolation.py \
  --chip rf --baseline-gds /path/to/pt_rf_base.gds --v14-gds "$TMPDIR/pt_rf_v14_unfilled.gds" \
  --geometry-json scratch/v14/trunks/rf_v14_trunks_geometry.json \
  --out-json scratch/v14/trunks/evidence/rf_v14_xor_isolation.json --run-negctl

# 3. Run full-die foundry KLayout DRC (all,-antenna,-density,-cup + antenna + cup)
OMP_NUM_THREADS=1 python3 scratch/v14/trunks/verify_v14_drc.py \
  --chip rf --baseline-gds /path/to/pt_rf_base.gds --v14-gds "$TMPDIR/pt_rf_v14_unfilled.gds" \
  --work-dir "$TMPDIR/drc_work" --out-json scratch/v14/trunks/evidence/rf_v14_drc_summary.json --threads 1

# 4. Run full-chip K1/K2/LVS connectivity + negative controls & 2D mesh 110 C EM audit
OMP_NUM_THREADS=1 python3 scratch/v14/trunks/verify_v14_connectivity_lvs.py \
  --chip rf --run-dir "$TMPDIR/run_rf_v14_applied" \
  --out-json scratch/v14/trunks/evidence/rf_v14_connectivity_lvs.json \
  --k2-ir-out scratch/v14/trunks/evidence/k2_rf_v14_ir.json --threads 1

OMP_NUM_THREADS=1 python3 scratch/v14/trunks/verify_v14_resistance_and_em.py \
  --chip rf --baseline-run-dir "$TMPDIR/run_rf_base" --v14-run-dir "$TMPDIR/run_rf_v14_applied" \
  --out-json scratch/v14/trunks/evidence/rf_v14_resistance_and_em.json \
  --rail-geometry-json scratch/v14/trunks/evidence/rf_v14_rail_geometry.json

# 5. Run unit, static-DRC, negative-control, and signoff-assertion test suite
OMP_NUM_THREADS=1 python3 -m unittest -v scratch/v14/trunks/test_v14_trunks.py
```
