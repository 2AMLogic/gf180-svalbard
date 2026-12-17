# `pt_rf-v14` Full 5-Gate Signoff & Certified GitHub Reference Release Evidence

> **Shuttle `G803` Tapeout vs. `v14` GitHub Reference Release:** Per shuttle risk-management direction (`2026-12-16`), the manufactured wafer.space GF180MCU Run 3 (`G803`, Crowd Supply Order `#345195`) tapeout pair is **[`pt_rf-v12`](https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_rf-v12)** (`G803SVRF`) + **[`pt_wired-v13`](https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_wired-v13)** (`G803SVWR`), which change only one drop-in block per chip with `0 DBU` top-level routing edits. **`pt_rf-v14`** passed the complete 5-gate manufacturing signoff chain + independent 2nd-person final-layout RCX verification and is published as a tagged GitHub reference / next-shuttle release (not uploaded to `platform.wafer.space`).

This directory records the hash-bound 5-gate signoff and release bundle verification artifacts for **`pt_rf-v14`** (`GF180MCU` `1x1` CoB `3932 × 5122 µm`, 74 pads, top cell `pt_chip_top`).

## Stream & Macro Digest Chain

- **Shipped Filled GDS (`pt_chip_top.gds`):** `436,966,578` B · `sha256: 36467d2bfd755b690744032375860d232cf9583343177e1b714a2256995e69ef`
- **Gzipped Bundle (`pt_chip_top.gds.gz`):** `88,273,797` B (`gunzip -c | sha256 == 36467d2bfd755b690744032375860d232cf9583343177e1b714a2256995e69ef`)
- **Pre-Art Filled GDS:** `sha256: f7138225e7142e38314e99431033c18d09d839ba3730d6ead3bd19d3b7082e08` (`corner_art_xor_audit.json`: `0 DBU²` XOR across all 57 GDS layers outside NW `wafer.space` v2 & SE `DeepAI` corner-art pockets; `22/4` COMP fill untouched)
- **Unfilled Assembled GDS:** `sha256: 5b72c9cb379936a4aa27fd344b6d62dbc8a9ef233a6b2405a08905fdaefee7e8` (`xor_audit_rf_v14.json`: static-latched `pt_pll_ring` `pll_ring_v14_rf.gds` `f244bb83...` + deterministic pre-drawn `RAIL_rf_rx`, `RAIL_rf_tx`, and RF `VSS__HK235..238` trunks `router_retries = 0` + `CNV-09` `pt_bbfilter_{i,q}` `157c1044...` / `6a613b53...`; V11 `pt_rxmix_{i,q}` preserved untouched)
- **Primary Ring & Trunk Packages:** [`docs/reviews/evidence/v14_ring/`](../v14_ring/README.md) (PR #31) · [`scratch/v14/trunks/`](../../../../scratch/v14/trunks/README.md) (PR #34)
- **Independent Clean-Room 2nd-Person Final-Layout Verification:** [`docs/reviews/evidence/v14_rf_verification/`](../v14_rf_verification/)
