#!/usr/bin/env python3
"""Insert bevel-safe NW wafer.space v2 + SE DeepAI corner chip-art macros into a filled pt_chip_top.gds.

Strips only non-COMP dummy fill tiles overlapping each macro's PMNDMY (152/5) staircase
enlarged by 6.2 um for METAL1..5_FILL (DMn.8 >= 6.0 um Euclidean) and 8.2 um for POLY2_FILL
(DPF.19 >= 8.0 um Euclidean), preserving COMP_FILL underneath for DCF.1a.

The pocket is cut *per placement*: the shared ``*_FILL`` cells are never modified. Every
top-level fill instance element (including every element of a regular array) that has a tile
inside a guard is replaced by a single instance of a private, clipped copy of the fill cell;
all other elements keep referencing the original cell.

After staging the script measures, and fails (exit 1) unless both hold:
  * non-COMP fill geometry inside each guard is 0 (checked on the output layout, walking
    the whole hierarchy and keying on the owning cell name, independent of the strip code);
  * the XOR of output vs. input outside the macro pockets is 0 on every layer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import klayout.db as db

PLACEMENTS = [
    ("gf180_chip_art__wafer_space_v2_171", 28000, 4952000),
    ("gf180_chip_art__deepai_166", 3737000, 29000),
]
PMNDMY = (152, 5)
GUARD_METAL_DBU = 6200  # 6.2 um >= DMn.8 (6.0 um Euclidean)
GUARD_POLY2_DBU = 8200  # 8.2 um >= DPF.19 (8.0 um Euclidean)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for blk in iter(lambda: f.read(1048576), b""):
            h.update(blk)
    return h.hexdigest()


def is_non_comp_fill(name: str) -> bool:
    return name.endswith("_FILL") and not name.startswith("COMP")


def guard_for(cell_name: str, guard_metal: db.Region, guard_poly2: db.Region) -> db.Region:
    return guard_poly2 if cell_name.startswith("POLY2") else guard_metal


def clipped_copy(ly: db.Layout, fc: db.Cell, guard_local: db.Region, tag: str):
    """Return (new_cell_index, removed_tile_count) or (None, 0) when no tile touches the guard."""
    per_layer = []
    removed = 0
    for li in ly.layer_indexes():
        reg = db.Region(fc.begin_shapes_rec(li))
        reg.merged_semantics = False  # tile-wise: drop whole tiles, never trim them
        if reg.is_empty():
            continue
        hit = reg.interacting(guard_local)
        if hit.is_empty():
            per_layer.append((li, reg))
            continue
        removed += hit.count()
        per_layer.append((li, reg.not_interacting(guard_local)))
    if removed == 0:
        return None, 0
    new = ly.create_cell(f"{fc.name}__v13pocket_{tag}")
    for li, reg in per_layer:
        new.shapes(li).insert(reg)
    return new.cell_index(), removed


def strip_pocket(ly: db.Layout, top: db.Cell, guard_metal: db.Region, guard_poly2: db.Region, tag: str) -> int:
    """Cut the guard out of every non-COMP fill element instantiated in ``top``. Returns tiles removed."""
    fill_idx = {c.cell_index() for c in ly.each_cell() if is_non_comp_fill(c.name)}
    # Snapshot all instances first; mutate only through clear_insts()+re-insert so that no
    # Instance handle is used after the collection changes.
    snapshot = [(i.cell_inst.dup(), i.prop_id) for i in top.each_inst()]
    new_insts = []
    removed_total = 0
    changed = False
    serial = 0
    for cia, prop_id in snapshot:
        if cia.cell_index not in fill_idx:
            new_insts.append((cia, prop_id))
            continue
        fc = ly.cell(cia.cell_index)
        guard = guard_for(fc.name, guard_metal, guard_poly2)
        elements = [t for t in cia.each_cplx_trans()]  # every array element, not just the first
        fbox = fc.bbox()
        results = []
        any_hit = False
        for t in elements:
            if fbox.empty() or not (t * fbox).overlaps(guard.bbox()):
                results.append((t, None, 0))
                continue
            guard_local = guard.transformed(t.inverted())
            serial += 1
            ci, n = clipped_copy(ly, fc, guard_local, f"{tag}_{serial}")
            results.append((t, ci, n))
            any_hit = any_hit or n > 0
        if not any_hit:
            new_insts.append((cia, prop_id))
            continue
        changed = True
        for t, ci, n in results:
            removed_total += n
            new_insts.append((db.CellInstArray(ci if ci is not None else cia.cell_index, t), prop_id))
    if changed:
        top.clear_insts()
        for cia, prop_id in new_insts:
            if prop_id:
                top.insert(cia, prop_id)
            else:
                top.insert(cia)
    return removed_total


def fill_area_in_guards(ly: db.Layout, top: db.Cell, guards) -> dict:
    """Area (um^2) of non-COMP fill geometry inside each guard, keyed on the owning cell name."""
    out = {}
    dbu2 = ly.dbu * ly.dbu
    for name, guard_metal, guard_poly2 in guards:
        total = 0.0
        for li in ly.layer_indexes():
            it = top.begin_shapes_rec_touching(li, (guard_poly2.bbox() + guard_metal.bbox()))
            polys = {"POLY2": db.Region(), "OTHER": db.Region()}
            while not it.at_end():
                cname = it.cell().name
                if is_non_comp_fill(cname):
                    shp = it.shape()
                    p = shp.polygon if not shp.is_box() else db.Polygon(shp.box)
                    if p is not None:
                        key = "POLY2" if cname.startswith("POLY2") else "OTHER"
                        polys[key].insert(p.transformed(it.trans()))
                it.next()
            total += (polys["POLY2"] & guard_poly2).area() * dbu2
            total += (polys["OTHER"] & guard_metal).area() * dbu2
        out[name] = total
    return out


def xor_outside_pockets(in_gds: Path, out_gds: Path, pockets: db.Region) -> dict:
    """XOR output vs. input per layer, ignoring the macro pockets. Returns {layer: area_um2} of nonzero only."""
    li_ = db.Layout()
    li_.read(str(in_gds))
    lo_ = db.Layout()
    lo_.read(str(out_gds))
    res = {}
    dss = db.DeepShapeStore()
    for lyr in li_.layer_infos():
        a_idx = li_.find_layer(lyr)
        b_idx = lo_.find_layer(lyr)
        ra = db.Region(li_.top_cell().begin_shapes_rec(a_idx), dss)
        if b_idx is None:
            diff = ra
        else:
            rb = db.Region(lo_.top_cell().begin_shapes_rec(b_idx), dss)
            diff = ra ^ rb
        diff = diff - pockets
        if not diff.is_empty():
            res[str(lyr)] = diff.area() * li_.dbu * li_.dbu
    for lyr in lo_.layer_infos():
        if li_.find_layer(lyr) is None:
            rb = db.Region(lo_.top_cell().begin_shapes_rec(lo_.find_layer(lyr)), dss) - pockets
            if not rb.is_empty():
                res[str(lyr)] = rb.area() * lo_.dbu * lo_.dbu
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input-gds", type=Path, required=True)
    ap.add_argument("--output-gds", type=Path, required=True)
    ap.add_argument("--ip-root", type=Path, default=Path(__file__).resolve().parent)
    ap.add_argument("--report-json", type=Path, required=True)
    args = ap.parse_args()

    ly = db.Layout(True)
    ly.read(str(args.input_gds))
    top = ly.cell("pt_chip_top")
    assert top is not None, "missing pt_chip_top"

    summary = {"input_gds": str(args.input_gds), "input_sha256": sha256_file(args.input_gds), "placements": []}
    guards = []
    pockets = db.Region()

    for cell_name, dx_dbu, dy_dbu in PLACEMENTS:
        mgds = args.ip_root / cell_name / "gds" / f"{cell_name}.gds"
        mly = db.Layout()
        mly.read(str(mgds))
        if abs(mly.dbu - ly.dbu) > 1e-12:
            sys.exit(f"{cell_name}: macro dbu {mly.dbu} != chip dbu {ly.dbu}")
        mtop = mly.top_cell()
        pm_li = mly.find_layer(*PMNDMY)
        if pm_li is None:
            sys.exit(f"{cell_name}: macro has no PMNDMY {PMNDMY[0]}/{PMNDMY[1]} staircase layer")
        pm_reg = db.Region(mtop.begin_shapes_rec(pm_li))
        pm_reg.move(dx_dbu, dy_dbu)
        pm_reg.merge()
        guard_metal = pm_reg.sized(GUARD_METAL_DBU)
        guard_poly2 = pm_reg.sized(GUARD_POLY2_DBU)

        removed = strip_pocket(ly, top, guard_metal, guard_poly2, cell_name[-8:])

        # Copy the macro into the chip layout with explicit layer/cell mapping (layer indexes differ).
        dst_cell = ly.create_cell(mtop.name)
        lm = db.LayerMapping()
        lm.create_full(ly, mly)
        cm = db.CellMapping()
        cm.for_single_cell_full(ly, dst_cell.cell_index(), mly, mtop.cell_index())
        ly.copy_tree_shapes(mly, cm, lm)
        top.insert(db.CellInstArray(dst_cell.cell_index(), db.Trans(dx_dbu, dy_dbu)))

        pockets += guard_poly2 + db.Region(mtop.bbox().moved(dx_dbu, dy_dbu))
        guards.append((cell_name, guard_metal, guard_poly2))
        summary["placements"].append({
            "macro": cell_name,
            "macro_sha256": sha256_file(mgds),
            "origin_um": [dx_dbu / 1000.0, dy_dbu / 1000.0],
            "removed_non_comp_fill_tiles": removed,
        })

    args.output_gds.parent.mkdir(parents=True, exist_ok=True)
    opts = db.SaveLayoutOptions()
    opts.gds2_write_timestamps = False
    ly.write(str(args.output_gds), opts)
    summary["output_gds"] = str(args.output_gds)
    summary["output_sha256"] = sha256_file(args.output_gds)

    # Post-stage verification, measured on the written output (re-read from disk).
    chk = db.Layout()
    chk.read(str(args.output_gds))
    chk_guards = [(n, gm, gp) for n, gm, gp in guards]
    residual = fill_area_in_guards(chk, chk.cell("pt_chip_top"), chk_guards)
    pockets.merge()
    xor = xor_outside_pockets(args.input_gds, args.output_gds, pockets)
    summary["verification"] = {
        "non_comp_fill_area_in_guard_um2": residual,
        "xor_outside_pockets_um2_by_layer": xor,
        "pass": all(v == 0.0 for v in residual.values()) and not xor,
    }

    args.report_json.parent.mkdir(parents=True, exist_ok=True)
    args.report_json.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    if not summary["verification"]["pass"]:
        sys.exit("stage_v13_corner_art: post-stage verification FAILED")


if __name__ == "__main__":
    main()
