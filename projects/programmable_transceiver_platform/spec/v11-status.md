# v11 status and handoff (2026-12-15)

v11 is done. Both chips are released and published.

| Chip | Release | GDS sha256 (prefix) | Release check |
|---|---|---|---|
| pt_wired | https://github.com/deepai-org/svalbard/releases/tag/pt_wired-v11 | bfc44723 | `scratch/v11/release/verify-wired.txt` READY |
| pt_rf | https://github.com/deepai-org/svalbard/releases/tag/pt_rf-v11 | e13e3525 | `scratch/v11/release/verify-rf.txt` READY |

The GDS files are only in the GitHub release assets; they are not in git. Both tags point at 7bbada15.

## What changed from v9
There is one ECO, in `pt_pll_ring` (the shared CDR ring), on both chips:
- `ct_ring9_kx2`: keepers 2x, which removes the FF even-mode latch.
- `pt_vfloor` (`analog/timing/vfloor.spice`): a VCTRL floor, which removes acquisition stalls.

Plan and scope: [v11-plan.md](v11-plan.md).

## Evidence

| Topic | Location |
|---|---|
| Ring design, simulations, layout ECO and tools | `scratch/v11/ring/README.md` (`eco/`, `tools/swap.py`, `tools/chipswap.py`) |
| Floor sizing and rf 640 ns runs | `scratch/v11/floor/` |
| rf checks | `scratch/v11/rf/` |
| Peer replays | `scratch/v11/peer/` |
| Wired K1-K11 | `scratch/v11/k-wired/` (the split block GDS are not committed; rerun to regenerate them) |
| Reviewed ECO manifest | `integration/signoff/eco/wired-six-a-v11.sha256` |
| Release notes | `integration/release/notes-{wired,rf}.md` |
| Published errata | `scratch/v11/release/ERRATA-{wired,rf}.md` |

## Reproduce a release
1. Start from the v9 routed run (`v9-wired-six-a`).
2. Apply `scratch/v11/ring/tools/chipswap.py` with `eco/pll_ring_kx2_vf.gds`.
3. Run signoff.
4. Run `integration/release/release.sh` with `RELEASE_VERSION=v11`, then `verify_release.py` against v9.
5. Use the tool images listed in `scratch/v11/ring/README.md`.

## Open items (v12 starting points)
- **LOCK output:** not sustained at any corner. Firmware must not gate on it; measure frequency on CLK_OBS instead.
- **TIM-04 (rf):** Completed 1500 ns (`scratch/v11/floor/records/rf-vf-{ff,tt,ss}-1500`) and 1560 ns warm-restart (`rf-restart-{ff,tt,ss}-1560`, 500 ns active → 100 ns disabled → 960 ns active) SPICE runs confirm V11 `pt_rf` `pll_cdr` pulls through its 640 ns overshoot/climb and reaches `640 MHz / 16` (`div = [16, 16, 16]` on `FBCK` and `HF`, `0` abrupt pauses) by `860..960 ns` and `1400..1500 ns` across `FF` (`640.75 / 40.00 MHz`), `TT` (`640.39 / 40.00 MHz`), and `SS` (`646.01 / 40.40 MHz`), and re-acquires `640 MHz / 16` (`639.58`, `641.01`, `651.37 MHz`, `div = [16, 16, 16]`, `0` pauses) across all three corners after warm restart. (`LOCK` stays `< 43 mV` on TT/SS; bring-up still trains host link on the TX ring or verifies CDR frequency on `CLK_OBS`, and `TIM-04` stays open in the ledger pending silicon confirmation and `LOCK` detector redesign in v12.)
- **WRX-23 (wired):** ring start is fixed in simulation; it stays open until confirmed on silicon.
- **VCTRL:** still dips to about 0.69 V during acquisition, below the floor's DC level, but the ring keeps running.
- Unchanged from v9: B53/B46 (USB_DP/DN back-feed), the PAD-19 `pad_tlp` exception, and the v12 backlog in v11-plan.md.
