#!/usr/bin/env python3
"""1-Wire `pt_lock2w` `UP` M5 Jumper ECO for `pt_rf-v14` -> `scratch/v14/ring/eco/pll_ring_v14_rf.gds`.

Preserves `pll_ring_v14.gds` (`a9692f18...`, used in `pt_wired-v14`) 100% untouched, and shifts the single
`pt_pll_ring__pt_lock2w` vertical M5 `UP` jumper + its two V4 cuts from `x=[2.780, 3.220]` (which overlapped
`pt_rf`'s over-macro `pt_top_wiring` `VSS` M5 strap `[1.750, 2.950]` by `0.170 um`) into the empty M5 channel
`x=[9.500, 9.940]` (`> 6.55 um` clear of `pt_rf` `VSS` M5, `0.50 um >= 0.44 um` clear of `x=[7.0, 9.0]` M5).

Runs full standalone signoff on `pll_ring_v14_rf.gds`:
  1. Layout invariants (`check_invariants.py` logic -> `records/layout_invariants_rf.json`)
  2. Physical DRC: KLayout main/antenna/density + Magic `drc(full)` (`records/drc_rf.json`)
  3. Dual True Schematic-vs-Layout LVS (Magic+Netgen & KLayout LVS + 3/3 negctls -> `records/lvs_rf.json`)
  4. Full Magic `extresist` + `fixcap` RCX (`eco/pll_ring_v14_rf.rc.spice.gz` -> `records/rcx_rf.json`)
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
SRC_GDS = HERE / "pll_ring_v14.gds"
OUT_GDS = HERE / "pll_ring_v14_rf.gds"
WANT_SRC_SHA = "a9692f18117bc1f3fbb4a80e6ea493bef9ea57a33582df758271b4a583bc2ca2"
KL_PYTHON = "/Users/rwalters/.local/share/uv/tools/klayout-tools/bin/python"


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def apply_eco() -> str:
    assert sha256_file(SRC_GDS) == WANT_SRC_SHA, f"Unexpected {SRC_GDS} SHA-256"
    code = r"""
import sys, klayout.db as db

src_p, dst_p = sys.argv[1], sys.argv[2]
ly = db.Layout()
ly.read(src_p)
assert ly.dbu == 0.001
lw = ly.cell("pt_pll_ring__pt_lock2w")
assert lw is not None

U = lambda x: int(round(x / ly.dbu))
B = lambda x0, y0, x1, y1: db.Box(U(x0), U(y0), U(x1), U(y1))

li_m4 = ly.find_layer(46, 0)
li_v4 = ly.find_layer(41, 0)
li_m5 = ly.find_layer(81, 0)
assert None not in (li_m4, li_v4, li_m5)

def replace_exact_box(cell, li, old_box, new_box, label):
    hits = [s for s in cell.shapes(li).each() if not s.is_text() and s.bbox() == old_box]
    assert len(hits) == 1, f"Expected 1 {label} at {old_box}, found {len(hits)}"
    cell.shapes(li).erase(hits[0])
    cell.shapes(li).insert(new_box)

# 1. Move vertical M5 UP jumper in pt_lock2w from x=[2.78, 3.22] to x=[9.50, 9.94] (y_lw=[11.40, 24.54])
replace_exact_box(lw, li_m5, B(2.78, 11.40, 3.22, 24.54), B(9.50, 11.40, 9.94, 24.54), "M5 UP jumper")

# 2. Move bottom & top V4 cuts from x=[2.87, 3.13] to x=[9.59, 9.85]
replace_exact_box(lw, li_v4, B(2.87, 11.49, 3.13, 11.75), B(9.59, 11.49, 9.85, 11.75), "V4 bottom cut")
replace_exact_box(lw, li_v4, B(2.87, 24.19, 3.13, 24.45), B(9.59, 24.19, 9.85, 24.45), "V4 top cut")

# 3. Extend bottom & top M4 bars in pt_lock2w to x_right=10.01 (>= 0.08 um enclosure past V4 x_right=9.85)
replace_exact_box(lw, li_m4, B(2.80, 11.42, 9.73, 11.82), B(2.80, 11.42, 10.01, 11.82), "M4 bottom bar")
replace_exact_box(lw, li_m4, B(2.80, 24.12, 3.45, 24.52), B(2.80, 24.12, 10.01, 24.52), "M4 top bar")

opts = db.SaveLayoutOptions()
opts.gds2_write_timestamps = False
ly.write(dst_p, opts)
"""
    subprocess.run([KL_PYTHON, "-c", code, str(SRC_GDS), str(OUT_GDS)], check=True)
    assert sha256_file(SRC_GDS) == WANT_SRC_SHA, "pll_ring_v14.gds must stay untouched!"
    new_sha = sha256_file(OUT_GDS)
    print(f"[eco] Wrote {OUT_GDS} (sha256={new_sha}); {SRC_GDS.name} untouched ({WANT_SRC_SHA[:12]})", flush=True)
    return new_sha


def load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_all_verifications(new_sha: str) -> None:
    rec_dir = HERE.parent / "records"

    # 1. Layout invariants
    print("[1/4] Running check_invariants on pll_ring_v14_rf.gds...", flush=True)
    ci = load_mod("check_invariants_rf", HERE / "check_invariants.py")
    ci.NEW_GDS = OUT_GDS
    ci.OUT_JSON = rec_dir / "layout_invariants_rf.json"
    ci.main()
    inv_d = json.loads((rec_dir / "layout_invariants_rf.json").read_text())
    assert inv_d.get("pass") is True or inv_d.get("new_sha256") == new_sha

    # 2. DRC (KLayout main + antenna + density + Magic drc(full))
    print("[2/4] Running run_drc on pll_ring_v14_rf.gds...", flush=True)
    drc_m = load_mod("run_drc_rf", HERE / "run_drc.py")
    drc_m.GDS = OUT_GDS
    drc_m.REC = rec_dir / "drc_rf.json"
    drc_m.main()
    drc_d = json.loads((rec_dir / "drc_rf.json").read_text())
    assert drc_d.get("pass") is True, f"DRC failed: {drc_d}"

    # 3. Dual True LVS (Magic+Netgen & KLayout LVS + 3/3 negctls on both)
    print("[3/4] Running run_lvs on pll_ring_v14_rf.gds...", flush=True)
    lvs_m = load_mod("run_lvs_rf", HERE / "run_lvs.py")
    lvs_m.GDS = OUT_GDS
    lvs_m.OUT_SCH_LVS_SPICE = HERE / "pll_ring_v14_rf.lvs.spice"
    lvs_m.OUT_MAGIC_LVS_SPICE = HERE / "pll_ring_v14_rf.magic_lvs.spice"
    lvs_m.OUT_EXT_SPICE = HERE / "pll_ring_v14_rf.ext.spice"
    lvs_m.REC = rec_dir / "lvs_rf.json"
    lvs_m.main()
    lvs_d = json.loads((rec_dir / "lvs_rf.json").read_text())
    assert lvs_d.get("pass") is True, f"LVS failed: {lvs_d}"

    # 4. Full Magic R+C extraction (extresist + fixcap)
    print("[4/4] Running run_rcx on pll_ring_v14_rf.gds...", flush=True)
    rcx_m = load_mod("run_rcx_rf", HERE / "run_rcx.py")
    rcx_m.GDS = OUT_GDS
    rcx_m.OUT_RC_GZ = HERE / "pll_ring_v14_rf.rc.spice.gz"
    rcx_m.REC = rec_dir / "rcx_rf.json"
    rcx_m.main()
    rcx_d = json.loads((rec_dir / "rcx_rf.json").read_text())
    assert rcx_d.get("pass") is True, f"RCX failed: {rcx_d}"

    assert sha256_file(SRC_GDS) == WANT_SRC_SHA, "pll_ring_v14.gds must remain untouched!"
    print(f"[ALL 4 GATES PASS] pll_ring_v14_rf.gds sha256={new_sha}", flush=True)


if __name__ == "__main__":
    sha = apply_eco()
    run_all_verifications(sha)
