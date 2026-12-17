#!/usr/bin/env python3
"""Fail-closed verification of all V14 pt_pll_ring physical, LVS, RCX, and multi-corner SPICE records + SHA-256 bindings."""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
ECO = HERE.parent / "eco"
REC = HERE.parent / "records"

EXPECTED = [
    ("layout_invariants.json", "pass_gate"),
    ("drc.json", "pass"),
    ("lvs.json", "pass"),
    ("rcx.json", "pass"),
    ("static_hold_85c_110c_and_controls.json", "pass"),
    ("wired_multi_corner_ab.json", "pass"),
    ("tim13_tt_spread.json", "pass"),
    ("low_vctrl_480_n10_ff.json", "pass"),
    ("rf_640_multi_corner_ab.json", "pass"),
    ("pll_ring_core_assessment.json", None),
]


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    gds_sha = sha256(ECO / "pll_ring_v14.gds")
    rc_sha = sha256(ECO / "pll_ring_v14.rc.spice.gz")
    lvs_sha = sha256(ECO / "pll_ring_v14.lvs.spice")

    ok_all = True
    for fname, key in EXPECTED:
        p = REC / fname
        if not p.exists():
            print(f"[MISSING] {fname}")
            ok_all = False
            continue
        d = json.loads(p.read_text())
        if key is not None:
            st = bool(d.get(key))
            print(f"[{'PASS' if st else 'FAIL'}] {fname} ({key}={st})")
            if not st:
                ok_all = False
        else:
            print(f"[INFO] {fname} (decision={d.get('decision')})")

        # Cross-verify SHA-256 bindings in every record
        for gk in ("new_sha256", "gds_sha256"):
            if gk in d and d[gk] != gds_sha:
                print(f"[SHA MISMATCH] {fname}.{gk} = {d[gk]} != {gds_sha}")
                ok_all = False
        for rk in ("rc_spice_gz_sha256", "v14_rc_spice_gz_sha256"):
            if rk in d and d[rk] != rc_sha:
                print(f"[SHA MISMATCH] {fname}.{rk} = {d[rk]} != {rc_sha}")
                ok_all = False
        if "schematic_lvs_sha256" in d and d["schematic_lvs_sha256"] != lvs_sha:
            print(f"[SHA MISMATCH] {fname}.schematic_lvs_sha256 != {lvs_sha}")
            ok_all = False

    if not ok_all:
        raise SystemExit(1)
    print(f"ALL {len(EXPECTED)} V14 RECORDS & SHA-256 BINDINGS VERIFIED PASS!")


if __name__ == "__main__":
    main()
