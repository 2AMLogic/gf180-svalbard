# `pt_wired-v14` Full 5-Gate Signoff & Certified GitHub Reference Release Evidence

> **Shuttle `G803` Tapeout vs. `v14` GitHub Reference Release:** Per shuttle risk-management direction (`2026-12-16`), the manufactured wafer.space GF180MCU Run 3 (`G803`, Crowd Supply Order `#345195`) tapeout pair is **[`pt_rf-v12`](https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_rf-v12)** (`G803SVRF`) + **[`pt_wired-v13`](https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_wired-v13)** (`G803SVWR`), which change only one drop-in block per chip with `0 DBU` top-level routing edits. **`pt_wired-v14`** passed the complete 5-gate manufacturing signoff chain + independent 2nd-person final-layout RCX verification and is published as a tagged GitHub reference / next-shuttle release (not uploaded to `platform.wafer.space`).

This directory records the hash-bound 5-gate signoff and release bundle verification artifacts for **`pt_wired-v14`** (`GF180MCU` `1x1` CoB `3932 × 5122 µm`, 74 pads, top cell `pt_chip_top`).

## Stream & Macro Digest Chain

- **Shipped Filled GDS (`pt_chip_top.gds`):** `430,715,550` B · `sha256: 07da02e8caf6af659fde47a079064b4eda20b87c267c14b4368d01dbd1ca049d`
- **Gzipped Upload (`pt_chip_top.gds.gz`):** `88,110,949` B (`gunzip -c | sha256 == 07da02e8caf6af659fde47a079064b4eda20b87c267c14b4368d01dbd1ca049d`)
- **Pre-Art Filled GDS:** `sha256: 4da5bff196898d60a8d65474509d9650a7aa7fd64cb5a3caee58813b1c2d4176` (`corner_art_xor_audit.json`: `0 DBU²` XOR across all 57 GDS layers outside NW `wafer.space` v2 & SE `DeepAI` corner-art pockets; `22/4` COMP fill untouched)
- **Unfilled Assembled GDS:** `sha256: 5fc682a983236cefbd20947f1054949b8d00be5d15facd9d5763a108322946d1` (`xor_audit_wired_v14.json`: static-latched `pt_pll_ring` `pll_ring_v14.gds` `a9692f18...` + deterministic pre-drawn `RAIL_wired_tx` & balanced `WTX-08` `TX_MAIN_P/N` / `TX_POST_P/N` trunks `router_retries = 0` + balanced `pt_slicer` `accaa417...`)
- **Primary Ring & Trunk Packages:** [`docs/reviews/evidence/v14_ring/`](../v14_ring/README.md) (PR #31) · [`scratch/v14/trunks/`](../../../../scratch/v14/trunks/README.md) (PR #34)
- **Independent Clean-Room 2nd-Person Final-Layout Verification:** [`docs/reviews/evidence/v14_wired_verification/`](../v14_wired_verification/)
