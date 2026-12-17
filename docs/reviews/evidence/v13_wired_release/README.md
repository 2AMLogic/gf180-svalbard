# `pt_wired-v13` Full 5-Gate Manufacturing Signoff & Release Evidence

This directory records the hash-bound 5-gate signoff and release bundle verification artifacts for **`pt_wired-v13`** (`G803SVWR`, Order `#345195`, GF180MCU Run 3 `G803` `1x1` CoB `3932 × 5122 µm`, 74 pads, top cell `pt_chip_top`).

## Stream & Macro Digest Chain

- **Shipped Filled GDS (`pt_chip_top.gds`):** `392,621,478` B · `sha256: 083f6b1d5750c6a8b2ad59e4600f0d8f61e472e03ac793fd3faba081225db2a9`
- **Gzipped Upload (`pt_chip_top.gds.gz`):** `81,247,161` B (`gunzip -c | sha256 == 083f6b1d5750c6a8b2ad59e4600f0d8f61e472e03ac793fd3faba081225db2a9`)
- **Unfilled Assembled GDS:** `sha256: 91ce0954b0f760fbbddbb9c80f6721cf4102296082023ff70a0c2e6b05b9e331` (`xor_audit_wired_v13.json`: `0 DBU` diff vs `pt_wired-v11` across all 2,167 non-`pt_slicer` cells; only `pt_slicer` swapped to `slicer_v12.gds` `accaa4173fda6b9b671a2c1ff39538ecd70b9d0bd73a0d9513874ec5c5a3f10e`; V11 `pt_pll_ring` `3b2023c9...` and `pt_top_wiring` untouched at `0 DBU`)
- **Corner-Art Isolation Proof (`corner_art_xor_audit.json`):** `0 DBU²` XOR across all 57 GDS layers outside NW `wafer.space` v2 & SE `DeepAI` corner-art pockets; `22/4` COMP fill untouched.
- **Independent Clean-Room 2nd-Person Final-Layout Verification:** [`docs/reviews/evidence/v13_wired_verification/`](../v13_wired_verification/README.md) (PR #33) — **`0 / 2,092`** (`fullrc` 7,116 R & `sigrc`) and **`0 / 10,000`** (`sigrc`) PRBS7 bit errors at zero trim on final filled chip layout (`083f6b1d5750c6a8b2ad59e4600f0d8f61e472e03ac793fd3faba081225db2a9`), with swapped-polarity controls failing at `49.33%` / `49.54%` BER.
