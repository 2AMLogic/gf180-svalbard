# V14 Low-Power 85 °C RX Mixer LO Restorer (`LO-05` / `XT-08` — `pt_rxmix_{i,q}_v14`)

Isolated `scratch/v14/rf_rxmix/` deliverables for `pt_rxmix_lorst_v14` integrated into V11 drop-in `pt_rxmix_i` and `pt_rxmix_q` (`gds/pt_rxmix_{i,q}_v14.gds`).

## 1. Physical Signoff, Drop-In Parity & Magic `8.3.678` RCX (`100% PASS`)

All physical parity, DRC, dual-tool LVS, negative-control, and parasitic extraction checks pass (`evidence/physical_signoff_and_rcx.json`):

| Gate | `pt_rxmix_i_v14` | `pt_rxmix_q_v14` | Status |
|---|---|---|---|
| V11 Bounding-Box Delta | `0.000 um` (`[1.10, -17.16, 201.48, 394.81]`) | `0.000 um` (`[1.10, -17.16, 201.48, 394.81]`) | **PASS** |
| V11 Pin (`*/10`) XOR Area | `0.000000 um^2` | `0.000000 um^2` | **PASS** |
| New `M1..M5` Outside V11 LEF `OBS` | `0.000000 um^2` (`M1..M5`) | `0.000000 um^2` (`M1..M5`) | **PASS** |
| Magic `8.3.678` Full DRC (`drc(full)`) | `COUNT = 0` (`lorst = 0`) | `COUNT = 0` (`lorst = 0`) | **PASS** |
| KLayout `gf180mcu.drc` (`main` / `antenna`) | `0 / 0` | `0 / 0` | **PASS** |
| Chip-in-Context (`+14 um` halo + density) | `interior_main = 0, antenna = 0, density = 0` | `interior_main = 0, antenna = 0, density = 0` | **PASS** |
| Seeded DRC Negative Control | `KLayout main = 1, Magic COUNT = 1` | — | **PASS** |
| Netgen LVS (`gf180mcuD_setup.tcl`) | `Circuits match uniquely.` | `Circuits match uniquely.` | **PASS** |
| Native KLayout `gf180mcu.lvs` | `matched = true, pins = 20/20` | `matched = true, pins = 20/20` | **PASS** |
| Seeded LVS Negative Control | Fails in both Netgen & KLayout LVS | — | **PASS** |
| Magic `8.3.678` R+C + `rcext.fixcap` | `ground_c_max_rel_err = 2e-6`, `5,966` R, `20/20` ports | `ground_c_max_rel_err = 2e-6`, `5,966` R, `20/20` ports | **PASS** |

### Key Artifact SHA-256 Digests
- `gds/pt_rxmix_i_v14.gds`: `9d607c54968b91d24dc19f8e9c9258012fba22cf054aba1ed7242e793498a868`
- `gds/pt_rxmix_q_v14.gds`: `3ac82d3088d20bcbec2e1933a8df01189cf5579960dbc8ba693ed03b325edafe`
- `rcx/pt_rxmix_i_v14.rc.spice.gz`: `8e4a9e43518fd5fba4a0f502234dbdcb2227a5e2b16b111267075f35ccb598b0`
- `rcx/pt_rxmix_q_v14.rc.spice.gz`: `be035d47d5cdfff58dd59341a77c4b02ca294e763619253dda0247a82854fefe`

## 2. Post-RCX Electrical Status (`evidence/post_rcx_characterization.json`)

1. **Gap 1 — Supply Current & Rail/Chip Ceiling (`CLOSED / PASS`):**
   - Active `TT/3.30V/27C`: **`4.979 / 4.982 mA/mixer`** (`9.961 mA` pair `<= 11.00 mA` gate; down from `46.68 mA` pair in PR #10!).
   - Active `FF/3.35V/85C`: **`5.117 / 5.118 mA/mixer`** (`10.234 mA` pair `<= 11.00 mA` gate; down from `55.74 mA` pair in PR #10!).
   - `RAIL_rf_rx` total: **`42.221 mA` (`TT27`) / `44.680 mA` (`FF85`)** (`<= 44 / 50 mA` target and `< 55.0 mA` `isw_rf_rx` rating).
   - Whole-chip `DXa`: **`397.537 mA` (`TT27`) / `397.674 mA` (`FF85`)** (`<= 402 mA` target and `<< 430.0 mA` ceiling).
   - Disabled (`en_mix=0`, `FF/3.35V/85C`): **`0.4 uA/mixer`** (`<= 1.0 uA` gate).
2. **Gap 3 — Deterministic `MUTE85` Squelch & `0.00 V` Clamp (`CLOSED / PASS` on `cml3_mute` `FF85` & `lo_en=0` + `5 mV` kick `SS85`):**
   - `txbuf` `cml3_mute` at `FF/3.35V/85C`: `lo_gp` and `lo_gn` clamp cleanly to **`0.000 V`** (`worst_switch_vgs_V = -1.627 V < -1.20 V`) with **`3.297 mA/mixer <= 3.50 mA`** muted quiescent current (`53.1s`).
   - `MUTE85` `lo_en=0` + `5.0 mV` differential transient kick at `SS/3.15V/85C` (PR #10's `+3.146 V` latchup corner): **`PASS`** (`gate_max_V = 20 uV` during kick, `0.000 V` post-kick, `worst_switch_vgs_V = -1.535 V`, `0` self-oscillation, **`2.888 mA/mixer`** in `52.5s`; note `110 ns` `cml3_mute` + `50 ps`-edge `5 mV` kick exceeded the `120s` solver wall-clock timeout due to `extresist tolerance 0` `5,966` resistors/mixer).
3. **Gap 2 — Post-RCX `SS/3.15V/85C` Gate Swing (`OPEN — DO NOT SHIP IN `pt_rf-v14` WITHOUT STAGE-4 BUFFER BOOST`):**
   - While `FF/3.35V/85C` passes with `0/768` switch misses (`vgs_off_V = 0.4956 V <= 0.50 V`, `conv_gain = 1.052 / 0.734 V/V`, `bb_qi_deg = 97.21 deg`) and `TT/3.30V/27C` has `0/768` switch misses (`vgs_off_V = 0.4801 V <= 0.50 V`), the `336 um` M5 `lo_gp`/`lo_gn` trunks crossing over V11's M4 MIM capacitor array extract **`85.1 fF` / `74.4 fF`** of wire capacitance (`~150 fF` total per phase with the `4 x 5u` mixer quad).
   - Across `XCOUT` (`151.3 fF`) from the `XNT4` source-follower stage, post-RCX gate swing attenuates to `0.30 Vpp` (`TT27`) and `0.459 / 0.427 Vpp` (`SS/3.15V/85C`), leaving `SS/3.15V/85C` with `vgs_off_V = 0.5503 V` (`443/768` misses) and insufficient overdrive (`bb_qi_deg = 5.24 deg`, `conv_gain = 0.012 V/V`). Per the `12:15 PST` hard timebox rule, `LO-05` should remain deferred out of `pt_rf-v14` until Stage 4 is replaced by a direct high-`gm` driver sized for the `150 fF` extracted M5+quad load.

## 3. Reproduction Commands

```bash
OMP_NUM_THREADS=1 python3 scratch/v14/rf_rxmix/build_lorst_v14.py
OMP_NUM_THREADS=1 python3 scratch/v14/rf_rxmix/assemble_and_certify_rxmix_v14.py
shasum -a 256 -c scratch/v14/rf_rxmix/SHA256SUMS
```
