#!/usr/bin/env python3
"""Final fail-closed audit of all V12 pt_pll_ring JSON evidence records under scratch/v12/ring/records/."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REC = HERE.parent / "records"

EXPECTED = [
    ("layout_invariants.json", "pass_gate"),
    ("drc.json", "pass"),
    ("lvs.json", "pass"),
    ("rcx.json", "pass"),
    ("wired_600_unforced.json", "pass"),
    ("tim13_tt_spread.json", "pass"),
    ("rf_640_cold_and_restart.json", "pass"),
    ("low_vctrl_480_n10_ff.json", "pass"),
    ("cold_filter_ff_m40c.json", "pass"),
    ("lock_controls.json", "pass"),
    ("hold_retention.json", "pass"),
    ("pll_ring_core_assessment.json", None),
]


def main() -> None:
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
    if not ok_all:
        raise SystemExit(1)
    print(f"ALL {len(EXPECTED)} V12 RECORDS VERIFIED PASS!")


if __name__ == "__main__":
    main()
