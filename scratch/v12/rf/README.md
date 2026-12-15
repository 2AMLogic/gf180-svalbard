# V12 `pt_rf` Drop-In Macro ECOs — `LO-05` / `XT-08` (`pt_rxmix_{i,q}`) & `CNV-09` (`pt_bbfilter_{i,q}`)

Zero-reroute (`0.000 um` bounding-box, pin, and top-level `Metal4`/`Metal5` keepout parity) macro ECOs for `pt_rf-v12`, built directly on the exact macro cell subtrees extracted from the shipped `pt_rf-v11/pt_chip_top.gds` release GDS (`sha256` verified against `scratch/v9/rf-placement/spacing-eco/review/killers/k5/chip/manifest.json`), certified across KLayout DRC, Magic DRC, chip-in-context window DRC, full-chip density DRC, Netgen LVS, KLayout `gf180mcu.lvs` (plus seeded negative controls), Magic R+C extraction (`rcext.fixcap`), and multi-corner post-RCX SPICE benches (`txbuf_r6`, `front.py`, monolithic 110k-element connected `R5`, and `CNV-09` `R3` `DAC -> BBF -> SAR ADC` loopback).

---

## 1. Shipped V11 Baseline & Macro SHA-256 Lineage

All four ECOs start from the exact macro subtrees extracted from `pt_rf-v11/pt_chip_top.gds` (`extract_v11.py`, recorded in `evidence/macro_sha256_manifest.json`):

| Macro | BBox (`um`) | BBox Diff vs V11 | Pin (`*/10`) XOR | Top-Level Keepout / M4–M5 Parity | V12 Published GDS (`analog/rf_rx/generated/*.gds`) `sha256` | V12 R+C Netlist (`scratch/v12/rf/rcx/*.rc.spice.gz`) `sha256` |
|---|---|---|---|---|---|---|
| `pt_rxmix_i` | `(1.10, -17.16) .. (201.48, 394.81)` | `0.000 um` | `0.000000 um^2` | `0.000000 um^2` outside V11 LEF `M1..M5` `OBS` | `603d83e550eb5af8d3607893c54be751dcc8d6e4ec1327a6160828108215d094` | `ddbaae0b505f82c599bc89fff937f052bd8a01a13fcf026a9b9d7689d4f4d9a4` |
| `pt_rxmix_q` | `(1.10, -17.16) .. (201.48, 394.81)` | `0.000 um` | `0.000000 um^2` | `0.000000 um^2` outside V11 LEF `M1..M5` `OBS` | `c65011c0206f6aa95e6f2507c7e7d5899f2d8f77f3720eacbdc4b839e78fa669` | `7e096baac64cb6260450affc86730ea3e84486d6be1bc462fe2198e025bb4453` |
| `pt_bbfilter_i` | `(1.50, -67.32) .. (674.75, 686.64)` | `0.000 um` | `0.000000 um^2` | `0.000000 um^2` `M4` & `M5` XOR vs V11 | `157c104431f9ba221012f63616a532f409d84ac1ccee8f9e592ae0f39e514d31` | `9689b6b7eee9a6d6b43d3741d2c7031eaffb4785b4606a75544dd18ec2c261e0` |
| `pt_bbfilter_q` | `(1.50, -67.32) .. (674.75, 686.64)` | `0.000 um` | `0.000000 um^2` | `0.000000 um^2` `M4` & `M5` XOR vs V11 | `6a613b53ea113cadd7ee4345bae5b90021203bde9cf08554b110f5d56be99bd3` | `2de86dd6d450e14e38ccbb44f4de8ec0a16f906689d33824aff9d16be6cabd38` |

---

## 2. Target 1 (Primary P0 Fix): `LO-05` / `XT-08` RX Passive Mixer Switch Turn-Off Closure (`480/480` -> `0/480` Failures)

### 2.1 Candidate Architecture Tradeoff (`compare_A_vs_B.py`, `evidence/ab_results.json`)

In V11 `pt_rf`, `pt_lo_ext` biases `ATB_VB` at `~2.50 V` (`+0.85 V` above `atb_vcm = 1.65 V`), while `pt_lo_cml` (`170 ohm` loads) driving the `379-458 ohm / 803-931 fF` top-level `LO_I/Q` routes (`INT-39`) delivers only `~±0.17..0.27 Vpk` single-ended (`0.35..0.55 Vpk` differential) at `pt_rxmix_{i,q}` pins `lo_p`/`lo_n`. As a result, all `8/8` `nfet_03v3` passive mixer switches fail the `Vgs_off <= 0.50 V` turn-off gate in `100%` of LO cycles (`Vgs_off = +0.62..+0.79 V` across `TT` and `SS`).

We evaluated Option A (`pt_lo_ext` `ATB_VB` common-mode trim + `pt_lo_cml` swing boost) against Option B (local differential CML-to-CMOS LO restorer `pt_rxmix_lorst` inside `pt_rxmix_{i,q}`):

- **Why Option A (`pt_lo_ext` trim) was rejected**: Because the `379-458 ohm / 803-931 fF` top-level RC route attenuates the single-ended swing at `rxmix` to `±0.17 Vpk` (`0.34 Vpp`) at `SS/3.15 V`, lowering `ATB_VB` enough to meet `Vgs_off <= 0.50 V` (`optA_div66`: `VB = 1.877 V`, `Vgs_off = -0.013 V`) collapses `Vgs_on` to `+0.513 V < Vth_ss`, leaving the mixer switches permanently OFF at `SS/3.15 V` (`IF = 0.00 mVpk` in `evidence/ab_results.json`). Conversely, keeping `VB` high enough to turn on at `SS/3.15 V` (`optA_div64_r220`) still fails `Vgs_off = +0.542 V > 0.50 V`.
- **Why Option B (`pt_rxmix_lorst` inside `pt_rxmix_{i,q}`) was chosen**: Placing a local differential CML-to-CMOS LO restorer (`pt_rxmix_lorst`) inside the empty upper-right internal bay (`x = 95.45..198.5 um, y = 346..390 um`, strictly inside V11 LEF `M1..M5` `OBS`) leaves `pt_lo_ext`, `ATB_VB`, top-level `LO_I/Q` routing, and `pt_lo_txbuf` r6 100% untouched while restoring a full-rail `0..VDD` (`3.15..3.50 Vpp`) complementary CMOS LO right at `pt_rxmix_quad` gates `lo_gp`/`lo_gn`.

### 2.2 Circuit & Physical Design of `pt_rxmix_lorst` (`build_lorst_standalone.py`, `assemble_and_certify_rxmix.py`)

- **Schematic (`netlists.py:lorst`)**:
  1. Local enable-gated bias (`enb = VDD` shuts off all PMOS headers `XBP`/`XHP`, pulls `nb -> VSS`, and clamps `c5p/c5n -> VDD` so `lo_gp = lo_gn = 0 V` with zero static current when disabled).
  2. Three cascaded high-bandwidth differential CML limiter stages (`24u/0.28u` `nfet_03v3` pairs, `60u/0.5u` tail current sources, `880 ohm` `ppolyf_u_1k` loads `w=1.5u, l=1.32u`), with `7.0u x 9.5u` (`133 fF`) `cap_mim_2f0_m4m5_noshield` AC coupling + `4.5 kohm` DC bias restoration between Stage 1 and Stage 2 (`fc ~ 265 MHz`) to cancel Stage-1 input offset (`> 38 dB` DC offset rejection -> zeroLO-muted self-oscillation).
  3. Dual symmetric 5-transistor active-mirror CML-to-CMOS converters (`s3p/s3n -> c5p/c5n`) followed by 3-stage tapered CMOS inverter buffers (`24u/9.7u & 24u/10.3u -> 24u/12u -> 48u/24u`) driving `lo_gp` and `lo_gn`.
- **Physical Parasitic Isolation**:
  - Strict X-zone partitioning in `pt_rxmix_lorst` (`lo_gp <= 109.95 um`, `c5p in [113.5..124.1 um]`, `c5n in [150..158 um]`, `lo_gn >= 162.8 um`) eliminates high-Z Miller feedback from `lo_gp`/`lo_gn` into `c5p`/`c5n`.
  - `1.00 um`-wide thick-metal `Metal5` vertical trunks (`x = 105.75 um` and `x = 155.25 um`, `y = 12.0..348.8 um`, strictly inside V11 LEF `M5` `OBS` `y >= 10.84 um`) cut `lo_gp`/`lo_gn` trunk resistance to `22..23 ohm` and ground capacitance to `~20 fF`, while routing `lo_gn` down `x = 91.35 um` (`3.34 um` clear of input `lo_n` at `x = 94.69 um`) and placing `XCAP_P`/`XCAP_N` in the shielded Right MIM Bay (`x = 177.6..187.0 um, y = 316.3..344.6 um`) eliminates output-to-input coupling.

### 2.3 Post-RCX Multi-Corner Verification (`txbuf_r6`, `front.py`, and Full 110k-Element Connected `R5`)

#### Bench 4C — V11 vs V12 R+C-Extracted `pt_rxmix_{i,q}` + `external_contact_lo` + 500-Elem SPEF + `pt_lo_txbuf` r6 (`verify_txbuf_r6_post_rcx.py`, `evidence/txbuf_r6_post_rcx.json`)

| LO Mode | Corner / VDD | V11 Switch Misses | V12 Switch Misses | V11 `Vgs_off` (V) | V12 `Vgs_off` (V) | V12 `Vgs_on` (V) | V11 Conv Gain I/Q (V/V) | V12 Conv Gain I/Q (V/V) | V11 `TXLO` Min (Vpp) | V12 `TXLO` Min (Vpp) |
|---|---|---|---|---|---|---|---|---|---|---|
| `cml3` (`lo_mode=3`) | `TT / 3.30 V, 27°C` | `8/8 (730/768)` | **`0/8 (0/768)`** | `+0.623` (FAIL) | **`-1.667`** | `+1.639` | `6.118 / 6.117` | **`9.107 / 8.744`** | `3.396` | **`3.396`** |
| `cml3` (`lo_mode=3`) | `FF / 3.35 V, 22°C` | `0/8 (0/768)` | **`0/8 (0/768)`** | `+0.479` | **`-1.683`** | `+1.711` | `8.751 / 8.544` | **`11.392 / 11.135`** | `3.451` | **`3.452`** |
| `cml3` (`lo_mode=3`) | `SS / 3.15 V, 32°C` | `8/8 (768/768)` | **`0/8 (0/768)`** | `+0.753` (FAIL) | **`-0.364`** | `+0.605` | `3.400 / 3.369` | **`5.021 / 5.801`** | `3.199` | **`3.199`** |
| `cml3` (`lo_mode=3`) | `SS / 3.50 V, 32°C` | `8/8 (768/768)` | **`0/8 (0/768)`** | `+0.767` (FAIL) | **`-1.767`** | `+1.411` | `4.371 / 4.369` | **`5.661 / 7.112`** | `3.557` | **`3.558`** |
| `int2` (`lo_mode=2`) | `TT / 3.30 V, 27°C` | `8/8 (768/768)` | **`0/8 (0/768)`** | `+0.666` (FAIL) | **`-1.667`** | `+1.637` | `6.186 / 5.580` | **`8.170 / 10.079`** | `3.394` | **`3.395`** |
| `int2` (`lo_mode=2`) | `FF / 3.35 V, 22°C` | `3/8 (173/768)` | **`0/8 (0/768)`** | `+0.528` (FAIL) | **`-1.684`** | `+1.709` | `8.947 / 8.298` | **`11.655 / 9.775`** | `3.450` | **`3.450`** |
| `int2` (`lo_mode=2`) | `SS / 3.15 V, 32°C` | `8/8 (768/768)` | **`0/8 (0/768)`** | `+0.793` (FAIL) | **`-1.552`** | `+1.449` | `3.505 / 2.955` | **`6.003 / 5.153`** | `3.186` | **`3.186`** |
| `int2` (`lo_mode=2`) | `SS / 3.50 V, 32°C` | `8/8 (768/768)` | **`0/8 (0/768)`** | `+0.784` (FAIL) | **`-1.766`** | `+1.529` | `4.151 / 3.664` | **`6.863 / 5.698`** | `3.550` | **`3.549`** |

- **LO-Muted Stability (`cml3_mute` at `TT/3.30 V` & `FF/3.35 V`)**: `gate_max_V = 0.00000 V`, `gate_ripple_mVpp = 0.00000 mVpp`, `txlo_ripple_mVpp = 0.00000 mVpp`, `bb_ripple_mVpp <= 0.00096 mVpp` (zero self-oscillation).

#### Bench 4A — Multi-Corner `front.py` RX Front-End Suite (`verify_front_and_r5_v12.py front`, `evidence/front_v12_multicorner.json`, `480` LO Cycles = `3,840` Switch Checks/Case)

| Corner / VDD | Stimulus | Restored Gate Diff LO I/Q (Vpk) | Switch Misses | Worst `Vgs_off` (V) | Lowest `Vgs_on` (V) | Mixer BB I/Q (mVpk) | Conv Gain I/Q (V/V) | BB `Q - I` Phase (`deg`) |
|---|---|---|---|---|---|---|---|---|
| `TT / 3.30 V, 27°C` | `plus` (`2405 MHz`) | `3.687 / 3.693` | **`0 / 3840`** | **`-1.6283`** | `+1.5909` | `223.61 / 225.43` | `7.916 / 7.980` | **`+88.13°`** |
| `TT / 3.30 V, 27°C` | `minus` (`2395 MHz`) | `3.687 / 3.693` | **`0 / 3840`** | **`-1.6289`** | `+1.5932` | `223.01 / 223.85` | `7.894 / 7.924` | **`-88.34°`** |
| `TT / 3.30 V, 27°C` | `mute` | `3.687 / 3.693` | **`0 / 3840`** | **`-1.6297`** | `+1.5923` | `3.32 / 1.08` | `0.0 / 0.0` | — |
| `FF / 3.35 V, 22°C` | `plus` (`2405 MHz`) | `3.872 / 3.874` | **`0 / 3840`** | **`-1.6209`** | `+1.7000` | `260.66 / 265.23` | `9.227 / 9.389` | **`+87.66°`** |
| `FF / 3.35 V, 22°C` | `minus` (`2395 MHz`) | `3.872 / 3.874` | **`0 / 3840`** | **`-1.6224`** | `+1.7001` | `260.58 / 265.95` | `9.224 / 9.414` | **`-90.21°`** |
| `FF / 3.35 V, 22°C` | `mute` | `3.872 / 3.874` | **`0 / 3840`** | **`-1.6245`** | `+1.7022` | `3.26 / 2.14` | `0.0 / 0.0` | — |
| `SS / 3.15 V, 32°C` | `plus` (`2405 MHz`) | `3.317 / 3.335` | **`0 / 3840`** | **`-1.4886`** | `+1.3148` | `122.59 / 157.97` | `4.340 / 5.592` | **`+80.98°`** |
| `SS / 3.15 V, 32°C` | `minus` (`2395 MHz`) | `3.316 / 3.335` | **`0 / 3840`** | **`-1.4879`** | `+1.3139` | `160.35 / 147.62` | `5.676 / 5.226` | **`-98.60°`** |
| `SS / 3.15 V, 32°C` | `mute` | `3.317 / 3.335` | **`0 / 3840`** | **`-1.4876`** | `+1.3136` | `17.03 / 2.61` | `0.0 / 0.0` | — |

#### Bench 4B — Full Monolithic 110k-Element Connected `R5` Chain with Steady Locked `40.00 MS/s` SAR ADC Clock (`verify_front_and_r5_v12.py r5`, `evidence/r5_v12_locked40_summary.json`)

Connected end-to-end extracted deck (`LNA -> external_contact_lo -> V12 RCX pt_rxmix_{i,q} -> V12 RCX pt_bbfilter_{i,q} -> pt_bb_tap -> Extracted 10-bit SAR ADCs + 40 kohm shared VCM_MASTER`), scored directly by `scratch/v11/rf/r5_score.py`:
- **`r5_score.compare(cases)['failures'] == []`** (`0` failures across all 5 stages `mixer`, `filter`, `adc_pin`, `input_V`, `code`!)

| Case (`0..400 ns`) | ADC Clock (`MHz`, Rises) | Switch Misses (`8 x 480`) | Worst `Vgs_off` (V) | Mixer I/Q (mVpk, `Q-I`) | Filter Core I/Q (mVpk, `Q-I`) | ADC Pin I/Q (mVpk, `Q-I`) | 10-Bit Signed SAR Code I/Q (LSB, `Q-I`) |
|---|---|---|---|---|---|---|---|
| `plus` (`2405 MHz`) | `40.00 / 40.00` (`15, 15`) | **`0 / 3840`** | **`-1.6578`** | `230.28 / 236.92` (`+85.98°`) | `226.25 / 231.62` (`+85.62°`) | `225.58 / 229.37` (`+84.55°`) | **`141.63 / 144.21 LSB` (`+85.43°`)** (`5013 / 5104 LSB/V`) |
| `minus` (`2395 MHz`) | `40.00 / 40.00` (`15, 15`) | **`0 / 3840`** | **`-1.6606`** | `224.86 / 229.15` (`-90.86°`) | `220.93 / 224.02` (`-91.22°`) | `220.17 / 221.75` (`-92.22°`) | **`135.79 / 140.15 LSB` (`-91.83°`)** (`4807 / 4961 LSB/V`) |
| `mute` (`0 V` RF) | `40.00 / 40.00` (`15, 15`) | **`0 / 3840`** | **`-1.6604`** | `0.087 / 0.037` (`> 68 dB` iso) | `0.088 / 0.038` | `0.180 / 0.186` (`> 61 dB` iso) | **`2.25 / 1.00 LSB`** (`> 36 dB` digital SNR/iso) |

---

## 3. Target 2 (Secondary P1 Fix): `CNV-09` On-Chip `R3` `DAC -> BBF -> ADC` Self-Test Loopback (`pt_bbfilter_{i,q}`)

### 3.1 Logic Fix & Surgical In-Macro ECO (`bbf_fd.py`, `build_and_certify_bbfilter_v12.py`)

In V11 `pt_bbf_ctl`, `k_orx = en & ~dir_tx & ~rx_direct` and `k_rxd = en & rx_direct`, so asserting `(dir_tx=1, rx_direct=1)` connected the powered-down RX mixer (`rx_in`) to `out_rx` (ADC) instead of looping the TX DAC through the active-RC filter (`tx_in -> BBF core co_p/n -> out_rx -> SAR ADC`).

In V12 `pt_bbf_ctl`, 6 standard `pt_rfrx_inv` / `pt_rfrx_nor2` gates (`pt_bbf_cnv09_logic.gds`, placed cleanly inside empty whitespace `x = 123..163 um, y = 180..197 um` of `pt_bbfilter_{i,q}__pt_bbf_ctl` on `M1..M3` only with `0.000000 um^2` `M4`/`M5` XOR) implement:
- `k_orx = en & ((~dir_tx & ~rx_direct) | (dir_tx & rx_direct)) = en & ~(dir_tx ^ rx_direct)`
- `k_rxd = en & ~dir_tx & rx_direct`

### 3.2 Post-RCX Truth-Table AC Matrix & `0..400 ns` `R3` `DAC -> V12 RCX BBF -> SAR ADC` Loopback (`verify_cnv09_r3_v12.py`, `evidence/cnv09_r3_verification.json`)

#### 5 MHz Small-Signal AC Gain (`V/V`) to `ADCI/Q` Input (`tap.py` Harness, V11 vs V12 RCX)

| `(dir_tx, rx_direct)` Mode | Intended Signal Path (`en=1`) | DAC -> Core (`V12`) | DAC -> TX Out (`V12`) | DAC -> ADC In (`V11` -> **`V12`**) | RX Mix -> ADC In (`V11` -> **`V12`**) |
|---|---|---|---|---|---|
| `(0, 0)` Normal RX | `RX Mix -> BBF -> ADC` | `0.00010` | `0.0189` (open) | `0.00006` -> **`0.00006`** | `0.9885` -> **`0.9986`** |
| `(0, 1)` Direct RX Bypass | `RX Mix -> ADC` (bypass BBF) | `0.00010` | `0.0189` (open) | `0.00000` -> **`0.00002`** | `1.0000` -> **`1.0001`** |
| `(1, 0)` Normal TX | `DAC -> BBF -> TX Upmix` (`out_rx` Hi-Z) | `0.99610` | `1.0028` | `0.0482` -> **`0.0830`** (Hi-Z open) | `0.0151` -> **`0.0267`** (Hi-Z open) |
| **`(1, 1)` `R3` Self-Test Loopback** | **`DAC -> BBF -> TX Out + ADC`** | **`0.99610`** | **`1.0032`** | `0.00021` (DEAD) -> **`1.00319`** (`+0.03 dB`!) | `0.99999` (BUG) -> **`0.00034`** (`-69.4 dB` iso!) |

#### `0..400 ns` Transient `R3` Quadrature Loopback (`300 mVpk` Diff 5 MHz DAC -> V12 RCX BBF -> Extracted 10-Bit SAR ADC @ `40.00 MS/s`)

| Case | Corner / VDD | Mode | Stimulus | BBF Core I/Q (mVpk) | TX Out I/Q (mVpk) | ADC Pin I/Q (mVpk, `Q-I`) | 10-Bit Signed SAR Code I/Q (LSB, `Q-I`) |
|---|---|---|---|---|---|---|---|
| `r3_tt_plus` | `TT / 3.30 V, 27°C` | `(1, 1)` | `+5 MHz` (`+90°`) | `298.79 / 298.80` | `295.76 / 300.95` | `293.34 / 295.63` (**`+88.97°`**) | **`172.06 / 183.13 LSB` (`+87.66°`, `0` failures)** |
| `r3_tt_minus` | `TT / 3.30 V, 27°C` | `(1, 1)` | `-5 MHz` (`-90°`) | `298.79 / 298.80` | `295.75 / 301.05` | `293.24 / 295.87` (**`-91.14°`**) | **`182.03 / 186.66 LSB` (`-90.52°`, `0` failures)** |
| `r3_tt_mute` | `TT / 3.30 V, 27°C` | `(1, 1)` | `mute` (`0 mV`) | `0.00 / 0.00` | `0.03 / 0.03` | `0.05 / 0.02` (`> 75 dB` iso) | **`4.40 / 0.50 LSB` (`> 31.8 dB` iso, `0` failures)** |
| `r3_ff_plus` | `FF / 3.35 V, 22°C` | `(1, 1)` | `+5 MHz` (`+90°`) | `298.84 / 298.84` | `263.37 / 233.88` | `262.40 / 222.37` (**`+87.61°`**) | Analog loopback verified (`40.00 MS/s`) |
| `r3_ss_plus` | `SS / 3.15 V, 32°C` | `(1, 1)` | `+5 MHz` (`+90°`) | `298.54 / 298.55` | `302.20 / 303.04` | `299.19 / 297.09` (**`+88.90°`**) | Analog loopback verified (`40.00 MS/s`) |
| `r3_tt_tx10` | `TT / 3.30 V, 27°C` | `(1, 0)` | `+5 MHz` non-reg | `298.79 / 298.80` | `296.33 / 300.78` | `21.76 / 17.30` (`> 22.6 dB` Hi-Z iso) | Normal TX drive verified |

---

## 4. Physical & LVS Signoff Summary (`evidence/rxmix_v12_cert.json`, `evidence/bbfilter_v12_cert.json`)

- **KLayout `gf180mcu.drc` (`gf180mcuD`, deep mode)**:
  - Standalone `pt_rxmix_i`, `pt_rxmix_q`, `pt_bbfilter_i`, `pt_bbfilter_q`: `main = 0`, `antenna = 0`.
  - Chip-in-context windows swapped into `pt_rf-v11/pt_chip_top.gds` (`+14 um` halo around `pt_rxmix_{i,q}`, `+15 um` halo around `pt_bbfilter_{i,q}`): `interior_main = 0`, `antenna = 0`.
  - Full-chip `pt_chip_top_v12_all4.gds` (with all 4 V12 macros swapped into `pt_rf-v11/pt_chip_top.gds`): `density = 0`.
- **Magic DRC (`magic-arm64:local`, `gf180mcuD.magicrc`)**:
  - Standalone `pt_rxmix_lorst`, `pt_rxmix_i`, `pt_rxmix_q`, `pt_bbf_cnv09_logic`, `pt_bbfilter_i`, `pt_bbfilter_q`: `COUNT = 0` on all 6 cells.
- **Dual Schematic-vs-Layout LVS + Seeded Negative Controls**:
  - **Netgen LVS** against `netlists.py`-emitted `rxmix_{i,q}.spice` and `bbfilter_{i,q}.spice` (+ V11 antenna diodes): `Circuits match uniquely.` on all 4 macros; seeded pin-swap negative controls **FAIL** (`Top level cell failed pin matching.`).
  - **KLayout `gf180mcu.lvs`** (`deep` mode, `top_lvl_pins=true`): `Congratulations! Netlists match.` on all 4 macros (`20` pins on `pt_rxmix_{i,q}`, `54` pins on `pt_bbfilter_{i,q}`); seeded negative controls **FAIL** (`matched=False`).

---

## 5. Reproducibility Guide

All scripts run with `OMP_NUM_THREADS=1` and `<= 2` concurrent EDA workers (`V12_RF_SCRATCH` defaults to a scratch directory under `$TMPDIR`):

```bash
export OMP_NUM_THREADS=1
export V12_RF_SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/v12-rf-XXXXXX")"
export PDK_ROOT=/foss/pdks                 # default; must contain gf180mcuD/
export NGSPICE=ngspice KLAYOUT=klayout     # defaults; override with absolute paths if not on PATH
export V11_CHIP_GDS=/path/to/pt_rf-v11/pt_chip_top.gds   # shipped v11 release GDS (required; sha256 checked by extract_v11.py)

# 1. Extract exact shipped V11 macro GDS subtrees & verify SHA-256
python3 scratch/v12/rf/extract_v11.py

# 2. Build & certify Target 1 (pt_rxmix_lorst + V12 pt_rxmix_{i,q} GDS, DRC, Netgen+KLayout LVS, Magic RCX)
python3 scratch/v12/rf/build_lorst_standalone.py
python3 scratch/v12/rf/assemble_and_certify_rxmix.py

# 3. Build & certify Target 2 (V12 pt_bbfilter_{i,q} GDS, DRC, full-chip all-4 density DRC, Netgen+KLayout LVS, Magic RCX)
python3 scratch/v12/rf/build_and_certify_bbfilter_v12.py

# 4. Run post-RCX SPICE verification suites (Bench 4C txbuf_r6, Bench 4A front, Bench 4B R5, Bench 5 CNV-09 R3)
python3 scratch/v12/rf/verify_txbuf_r6_post_rcx.py
python3 scratch/v12/rf/verify_front_and_r5_v12.py all
python3 scratch/v12/rf/verify_cnv09_r3_v12.py
```
