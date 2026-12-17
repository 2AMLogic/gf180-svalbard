#!/usr/bin/env python3
"""Verify 0 M1..M5 overlaps and 0 min-spacing violations across all added polygons in pll_ring_v14_rf.gds vs pt_rf top metal."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import klayout.db as db

WORK = Path("/Users/rwalters/2am/gf180-svalbard/.loom/worktrees/v14-pll-ring/scratch/v14/ring")
V11_RING = Path("/Users/rwalters/2am/gf180-svalbard/.loom/worktrees/v14-pll-ring/scratch/v11/ring/eco/pll_ring_kx2_vf.gds")
V14_RF_RING = WORK / "eco/pll_ring_v14_rf.gds"
RF_CHIP = Path("/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-chip-stage-bxVrPq/pt_rf_v12_cnv09_unfilled/chip/pt_chip_top.gds")


def main() -> None:
    ly_v11 = db.Layout()
    ly_v11.read(str(V11_RING))
    ly_rf_ring = db.Layout()
    ly_rf_ring.read(str(V14_RF_RING))
    ly_chip = db.Layout()
    ly_chip.read(str(RF_CHIP))

    top = ly_chip.cell("pt_chip_top")
    ring_cell = ly_chip.cell("pt_pll_ring")
    ring_insts = [i for i in top.each_inst() if i.cell == ring_cell]
    assert len(ring_insts) == 1
    tr = ring_insts[0].trans

    for ci in list(ring_cell.called_cells()):
        ly_chip.cell(ci).clear()
    ring_cell.clear()

    layers = [
        ("Metal1", 34, 0, 230),
        ("Metal2", 36, 0, 280),
        ("Metal3", 42, 0, 280),
        ("Metal4", 46, 0, 280),
        ("Metal5", 81, 0, 440),
    ]

    layer_results = {}
    total_added = 0
    for name, L, D, min_sp_dbu in layers:
        li_11 = ly_v11.find_layer(L, D)
        li_14 = ly_rf_ring.find_layer(L, D)
        li_ch = ly_chip.find_layer(L, D)
        r11 = db.Region(ly_v11.top_cell().begin_shapes_rec(li_11)) if li_11 is not None else db.Region()
        r14 = db.Region(ly_rf_ring.top_cell().begin_shapes_rec(li_14)) if li_14 is not None else db.Region()
        added_local = r14 - r11
        added_local.merge()
        added_die = added_local.transformed(tr)
        rc = db.Region(top.begin_shapes_rec(li_ch)) if li_ch is not None else db.Region()
        halo = ring_insts[0].bbox().enlarged(5000, 5000)
        rc_near = rc & db.Region(halo)
        rc_near.merge()
        ov = added_die & rc_near
        sp = added_die.separation_check(rc_near, min_sp_dbu)
        n_add = added_die.count()
        total_added += n_add
        assert ov.count() == 0 and ov.area() == 0, f"{name}: overlap found! {ov}"
        assert sp.count() == 0, f"{name}: spacing violation found (< {min_sp_dbu} DBU)! {sp}"
        layer_results[name] = {
            "layer": f"{L}/{D}",
            "min_spacing_um": min_sp_dbu / 1000.0,
            "added_merged_polygons": n_add,
            "added_area_um2": round(added_die.area() * 1e-6, 6),
            "overlap_polygons": ov.count(),
            "overlap_area_dbu2": ov.area(),
            "min_spacing_violations": sp.count(),
        }

    wired_sha = hashlib.sha256((WORK / "eco/pll_ring_v14.gds").read_bytes()).hexdigest()
    assert wired_sha == "a9692f18117bc1f3fbb4a80e6ea493bef9ea57a33582df758271b4a583bc2ca2"
    rec = {
        "macro_gds": "scratch/v14/ring/eco/pll_ring_v14_rf.gds",
        "macro_sha256": hashlib.sha256(V14_RF_RING.read_bytes()).hexdigest(),
        "wired_macro_gds_preserved": "scratch/v14/ring/eco/pll_ring_v14.gds",
        "wired_macro_sha256_preserved": wired_sha,
        "rf_chip_reference_sha256": hashlib.sha256(RF_CHIP.read_bytes()).hexdigest(),
        "pll_cdr_transform_dbu": str(tr),
        "eco_summary": (
            "Shifted pt_pll_ring__pt_lock2w vertical M5 UP jumper + 2 V4 cuts from "
            "x_lw=[2.780, 3.220] to x_lw=[9.500, 9.940] (y_lw=[11.400, 24.540]), extending "
            "M4 bars to x_right=10.010 (>6.55 um clear of pt_rf over-macro VSS M5 strap x_local=[1.750, 2.950])."
        ),
        "total_added_merged_polygons_m1_m5": total_added,
        "layers": layer_results,
        "pass": True,
    }
    out_p = WORK / "records/rf_top_wiring_clearance_rf.json"
    out_p.write_text(json.dumps(rec, indent=2) + "\n")
    print(json.dumps(rec, indent=2))


if __name__ == "__main__":
    main()
