# `pt_rf-v12` Full 5-Gate Manufacturing Signoff & Release Evidence

This directory records the hash-bound 5-gate signoff and release bundle verification artifacts for **`pt_rf-v12`** (`G803SVRF`, Order `#345195`, GF180MCU Run 3 `G803` `1x1` CoB `3932 × 5122 µm`, 74 pads, top cell `pt_chip_top`).

## Stream & Macro Digest Chain

- **Shipped Filled GDS (`pt_chip_top.gds`):** `389,321,902` B · `sha256: ba307cffe39b40f5cf56d7d08beb63613fa2596aac1815b7d46bee99e5340a73`
- **Gzipped Upload (`pt_chip_top.gds.gz`):** `79,563,767` B (`gunzip -c | sha256 == ba307cffe39b40f5cf56d7d08beb63613fa2596aac1815b7d46bee99e5340a73`)
- **Pre-Art Filled GDS:** `sha256: 5c691325cb69e1a432281c26718530e4908fd6b8d4503d6ef36171cc0ac81215` (`corner_art_xor_audit.json`: `0 DBU²` XOR across all 57 GDS layers outside NW `wafer.space` v2 & SE `DeepAI` corner-art pockets; `22/4` COMP fill untouched)
- **Unfilled Assembled GDS:** `sha256: 841d0635dd8799a1898252620b9751a77b76e8351de4723143d44a43d9f2bab8` (`xor_audit_rf_v12_cnv09.json`: `0 DBU` diff vs `pt_rf-v11` outside `pt_bbfilter_i` `157c104431f9ba221012f63616a532f409d84ac1ccee8f9e592ae0f39e514d31` and `pt_bbfilter_q` `6a613b53ea113cadd7ee4345bae5b90021203bde9cf08554b110f5d56be99bd3`; V11 `pt_rxmix_{i,q}`, V11 `pt_pll_ring`, and `pt_top_wiring` `0 DBU` untouched)
- **Independent Clean-Room 2nd-Person Final-Layout Verification:** [`docs/reviews/evidence/v12_rf_verification/`](../v12_rf_verification/SUMMARY.md) (PR #15)

## Five-Gate Summary (`verify_release.txt` = `READY`)

1. **`signoff.sh --all` (`signoff.json`):** `pass_ = true` across all 15 checks (`check_top`, `drt`, `macro_supply`, `check_conn`, `lvs_name` `1,170` net matches / `0` findings, `padsup`, `cup` `92` openings / `0` non-stack, `shortcheck`, `grid_conn` `0` unfed, `chip_smoke --layout` + selftest PASS, `density_filled` `0` + negctl `3`, `antenna` `0`, `drc_main` `0`, `lvs_bb` `0`).
2. **Official `wafer-space/gf180mcu-precheck 1.8.3` (`--cob`, `summary.json`):** **`17 / 17` stages PASS (`exit_code = 0`)**, `0` items across all 5 `*.lyrdb.gz`.
3. **`K1–K11` Chip-Killer Suite + 42 Live Negative Controls (`killers_evidence/`):** `K1..K11` all `PASS` with all seeded negative controls caught (`K5` hardened: `806,239` MOS, `0` floating findings + `3/3` negctls; `whole_die_wells` `5,543` tubs, `0` untapped; `110 °C` & `85 °C` DC EM `0` regressions vs `pt_rf-v11`).
4. **Release Bundle & `verify_release.py --baseline` (`verify_release.txt`, `route_regress.json`):** `ok = true`, `errors = []`, `0` route regressions vs `pt_rf-v11`, `READY: pt_rf v12`.
5. **2nd-Person Final-Layout RCX Rerun (`../v12_rf_verification/`):** Magic `8.3.678` R+C extraction directly from final filled `pt_chip_top.gds` (`ba307cffe39b40f5cf56d7d08beb63613fa2596aac1815b7d46bee99e5340a73`): `CNV-09` internal `R3` `DAC → BBF → SAR ADC` loopback delivers `132 / 162 LSB` clean quadrature tones (`+96.8° / -83.9°`, `≤1 LSB` muted, `+20 nA` supply delta).
