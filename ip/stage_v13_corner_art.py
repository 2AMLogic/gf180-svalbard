#!/usr/bin/env python3
"""Insert bevel-safe NW wafer.space v2 + SE DeepAI corner chip-art macros into a filled pt_chip_top.gds.

Strips only non-COMP dummy fill array elements overlapping each macro's PMNDMY (152/5) staircase
enlarged by 6.2 um for METAL1..5_FILL (DMn.8 >= 6.0 um Euclidean) and 8.2 um for POLY2_FILL
(DPF.19 >= 8.0 um Euclidean), preserving COMP_FILL underneath for DCF.1a and leaving 100% of
the die outside the two corner pockets at 0 DBU XOR.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import klayout.db as db

PLACEMENTS = [
    ("gf180_chip_art__wafer_space_v2_171", 28000, 4952000),
    ("gf180_chip_art__deepai_166", 3737000, 29000),
]


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for blk in iter(lambda: f.read(1048576), b""):
            h.update(blk)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input-gds", type=Path, required=True)
    ap.add_argument("--output-gds", type=Path, required=True)
    ap.add_argument("--ip-root", type=Path, default=Path(__file__).resolve().parent)
    ap.add_argument("--report-json", type=Path, required=True)
    args = ap.parse_args()

    ly = db.Layout(True)
    ly.read(str(args.input_gds))
    top = ly.cell("pt_chip_top")
    assert top is not None, "missing pt_chip_top"

    non_comp_fills = [c for c in ly.each_cell() if c.name.endswith("_FILL") and not c.name.startswith("COMP")]
    summary = {"input_gds": str(args.input_gds), "input_sha256": sha256_file(args.input_gds), "placements": []}

    for cell_name, dx_dbu, dy_dbu in PLACEMENTS:
        mgds = args.ip_root / cell_name / "gds" / f"{cell_name}.gds"
        mly = db.Layout()
        mly.read(str(mgds))
        mtop = mly.top_cell()
        pm_li = mly.find_layer(152, 5)
        pm_reg = db.Region(mtop.begin_shapes_rec(pm_li))
        pm_reg.move(dx_dbu, dy_dbu)
        pm_reg.merge()
        guard_metal = pm_reg.sized(6200)  # 6.2 um >= DMn.8 (6.0 um Euclidean)
        guard_poly2 = pm_reg.sized(8200)  # 8.2 um >= DPF.19 (8.0 um Euclidean)

        removed = 0
        for fc in non_comp_fills:
            guard = guard_poly2 if fc.name.startswith("POLY2") else guard_metal
            fc_trans = [i.cplx_trans for i in top.each_inst() if i.cell_index == fc.cell_index()]
            for t in fc_trans:
                ti = t.inverted()
                gbx = ti * guard.bbox()
                for inst in list(fc.each_overlapping_inst(gbx)):
                    if inst.is_regular_array():
                        inst.explode()
                for inst in list(fc.each_overlapping_inst(gbx)):
                    ibb_top = t * inst.bbox()
                    if not (db.Region(ibb_top) & guard).is_empty():
                        fc.erase(inst)
                        removed += 1

        dst_cell = ly.create_cell(mtop.name)
        dst_cell.copy_tree(mtop)
        top.insert(db.CellInstArray(dst_cell.cell_index(), db.Trans(dx_dbu, dy_dbu)))
        summary["placements"].append({
            "macro": cell_name,
            "macro_sha256": sha256_file(mgds),
            "origin_um": [dx_dbu / 1000.0, dy_dbu / 1000.0],
            "removed_non_comp_fill_instances": removed,
        })

    args.output_gds.parent.mkdir(parents=True, exist_ok=True)
    opts = db.SaveLayoutOptions()
    opts.gds2_write_timestamps = False
    ly.write(str(args.output_gds), opts)
    summary["output_gds"] = str(args.output_gds)
    summary["output_sha256"] = sha256_file(args.output_gds)
    args.report_json.parent.mkdir(parents=True, exist_ok=True)
    args.report_json.write_text(json.dumps(summary, indent=2) + "
")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
