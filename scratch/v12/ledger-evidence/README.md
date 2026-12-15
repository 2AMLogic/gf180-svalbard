# V12 / V13 Geometry-SHA-Bound `LEDGER.md` Evidence & Full-Corner R+C Audits

Self-contained JSON evidence records and reproducible `ngspice` verification scripts bound directly to unmodified shipped V11/V12/V13 block GDS SHA-256 digests (`check_evidence_hashes` in `projects/programmable_transceiver_platform/integration/release/verify_release.py`).

## 1. Graduated `pt_wired` Requirements (`status: "meets", coverage: "full"`)

All three graduated requirements are bound **exclusively to unchanged `pt_wired` blocks** (`pad_hspad` `5aeefe39...`, `pad_txpad` `2fb2bc55...`, `pt_ctle` `8bddf16d...`, `pt_termination` `c19445d7...`, `pt_rxselect` `199aaedb...`) so their SHA bindings remain 100% valid across V11, V12 (`pt_slicer` + `pt_pll_ring` swaps), and V13 (`pt_slicer`-only swap):

| Requirement | Criterion (`spec/interface-requirements.md`) | Cases Evaluated | Worst-Case Measured Margin | Negative Control | Evidence Files |
|---|---|---:|---|---|---|
| `WR-DP-RL` | RX differential RL `>= 12 dB` (`1–270 MHz`) and `>= 10 dB` (`1–810 MHz`), die & P2 COB board | `138 / 138` (`23` PVT corners x `low/typ/high` pad metal x `die` & `P2 COB board`) | `23.340 dB` (`1–270 MHz`), `14.829 dB` (`1–810 MHz`) | `hs_term_en=0`: `1.581 dB` (FAIL) | `wr_dp_rl_pad_hspad.json`, `wr_rl_pt_{ctle,termination,rxselect}.json` |
| `WR-DPHBR-RL` | RX differential RL `>= 10 dB` (`1 MHz – 1.35 GHz`), die & P2 COB board | `138 / 138` (`23` PVT corners x `low/typ/high` pad metal x `die` & `P2 COB board`) | `11.094 dB` (`die`), `11.092 dB` (`P2 COB board`) | `hs_term_en=0`: `1.936 dB` (FAIL) | `wr_dp_rl_pad_hspad.json`, `wr_rl_pt_{ctle,termination,rxselect}.json` |
| `WR-GBE-RL` | RX & TX differential RL `>= 10 dB` (`1–625 MHz`), die, die+`206 fF` rail, & P2 COB+`206 fF` rail | `276 / 276` (`138` RX + `138` TX across `23` PVT corners) | RX `16.949 dB`; TX `11.304 dB` (`die`), `10.789 dB` (`die+rail`), `14.714 dB` (`P2 COB+rail`) | `TERM_ENABLE=0`: `3.195 dB` (FAIL) | `wr_dp_rl_pad_hspad.json`, `wr_gbe_rl_pad_txpad.json`, `wr_rl_pt_{ctle,termination,rxselect}.json` |

Reproduce with:
```sh
OMP_NUM_THREADS=1 python3 scratch/v12/ledger-evidence/verify_wired_rl.py --out /tmp/wired_rl_recheck.json
```

## 2. Honest Non-Graduated `pt_rf` Full-Corner R+C Audits (`requirements_verified: []`)

Per strict engineering signoff rules (*never relax a spec or mark a partial/degenerate row `"meets"`*), full-corner R+C co-simulations were executed on unchanged `pt_rf` blocks and preserved as SHA-bound audit evidence (`requirements_verified: []`, `requirements_audited_not_graduated: {...}`):

1. **RF TX Direct-DAC (`sel_dac=1`) & Transistor-Level Mute Audit (`rf_tx_pt_rfdriver.json`, `verify_rf_tx_ledger.py`, `37/37` full-R+C decks across `29` corner/sensitivity tables)**:
   - Co-simulates extracted `pt_lo_txbuf` r6 (`27049b2e`), `pt_txmix_i/q` (`7401b147` / `47a81a7a`), `pt_txsum` (`7f8747d8`), `pt_rfdriver` (`dbdd4205`), `pad_rftxpad` (`12e14aaf`), `top_max.spef.gz` LO/RF couplings, COB wirebonds, and B17 50-ohm balun.
   - **Findings**:
     - `RF-TX-MUTE`: Full transistor-level `XPAD` mute isolation is `9.48..35.26 dB < 40.0 dB` (`pre_on` stays asserted during `mute=1`, coupling LO-modulated drive across the `640 um` `O_P/O_N` `C_gd`).
     - `RF-BLE-IBE` / `RF-154-PSD` / `RF-154-EVM`: Out-of-band BLE IBE (`<= -42.87 dBm` @2 MHz, `<= -45.52 dBm` @>=3 MHz; 40 MHz DAC ZOH image `<= -46.61 dBm`) and 802.15.4 relative PSD (`<= -35.24 dBr`) are clean, **but** at slow corners (`ss 3.15–3.50 V`) extracted `pt_lo_txbuf` r6 develops a `~36%/64%` LO duty-cycle split that DC-clips `pt_rfdriver`, collapsing modulated output power to `-17.8 dBm` and O-QPSK EVM to `100.2%`. All four rows remain honestly ungraduated under `RFT-03` / `RFT-06` / `RFT-07`.

2. **RF RX Antenna-Port ESD & `+10 dBm` CW Overload Audit (`rf_rx_esd_pad_rf_pair.json`, `verify_rf_rx_esd.py`, `130+` decks across `23` PVT corners)**:
   - Co-simulates flattened extracted `pad_rf_pair` (`973a20c9`), `pt_lna` (`53ad8b9a`), `pt_lna_ind` (`283e916e`), `pt_lna_deg` (`63277164`), DC-correct `pkg-rf-bond-model.spice`, and board `B36` `0.22 pF` TVS using `ngspice-47` with `analog/pads/ngspice-diode-charge.patch`.
   - **Findings**:
     - `HBM 1 kV`, unpowered `+10/+13 dBm` CW cold-sparing, and `IEC 61000-4-2 +-8 kV` contact discharge with `B36` `0.22 pF` TVS (plus failing no-`B36` negative control) pass across all corners.
     - However, in **powered active mode (`en=1, byp=0`) under continuous `+10 dBm` CW**, `pt_lna`'s `0.80 pF` bypass MIM capacitors (`X216/X244`) swing `bpc_p/n` below `-0.64 V`, subjecting secondary `pfet_03v3` clamps `X440/X1103` (`G=VDD`) to `|V_gd| = 3.94..4.14 V > 3.63 V` DC 3.3 V oxide limit (and `CDM 1 A` high-R pad metal reaches `5.51 V > 5.0 V` on `lna_X898`). `RF-RX-ESD` remains honestly ungraduated under `RXR-07`.
