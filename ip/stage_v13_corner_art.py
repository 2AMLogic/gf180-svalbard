#!/usr/bin/env python3
"""Insert bevel-safe NW wafer.space v2 + SE DeepAI corner chip-art macros into a filled pt_chip_top.gds.

Real-chip + synthetic-test safe stager:
  1. Strips only non-COMP dummy fill tiles overlapping each macro's PMNDMY (152/5) staircase
     enlarged by 6.2 um for METAL1..5_FILL (DMn.8 >= 6.0 um Euclidean) and 8.2 um for POLY2_FILL
     (DPF.19 >= 8.0 um Euclidean), preserving COMP_FILL (22/4) underneath for DCF.1a.
  2. Supports BOTH:
     - Real filled Svalbard chips (`fill_wrap.rb` + `strip_fill.py`), where `POLY2_FILL` and
       `METAL1_FILL`..`METAL5_FILL` are single `(0, 0)` top-level container cells holding hierarchical
       `Poly2_fill_cell` / `Metal*_fill_cell` tile instances and regular arrays (explodes overlapping
       arrays and erases whole overlapping child tile instances in place, keeping 100% hierarchy and
       a single top cell `pt_chip_top`).
     - Multi-placement / direct-shape fill cells (as in `ip/test_stage_v13_corner_art.py`), cutting
       per placement via private `*__v13pocket_*` copies and pruning any unreferenced orphan fill cells
       so `pt_chip_top` always remains the sole top cell.
  3. Verifies on the re-read output GDS:
     - Single top cell `pt_chip_top` (`len(top_cells()) == 1`).
     - 0.0 um^2 non-COMP fill geometry inside each 6.2 um (metal) / 8.2 um (poly2) guard (walking
       under every non-COMP fill container cell so leaf `Metal*_fill_cell` / `Poly2_fill_cell` tiles
       are always seen!).
     - 0 XOR outside the exact corner-art pockets on every layer (0 DBU outside macro bboxes on all
       non-dummy layers, 0 DBU anywhere on COMP_FILL 22/4, and 0 changed dummy tiles not interacting
       with their respective 6.2 / 8.2 um guards).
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
GUARD_METAL_DBU = 6200   # 6.2 um >= DMn.8 (6.0 um Euclidean)
GUARD_POLY2_DBU = 8200   # 8.2 um >= DPF.19 (8.0 um Euclidean)
MAX_TILE_PAD_DBU = 6000  # whole-tile straddle allowance around guard (Poly2 tile = 5.6 um, Metal = 1..3 um)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for blk in iter(lambda: f.read(1048576), b""):
            h.update(blk)
    return h.hexdigest()


def base_fill_name(name: str) -> str:
    return name.split("__v13pocket_", 1)[0]


def is_non_comp_fill(name: str) -> bool:
    b = base_fill_name(name)
    return b.endswith("_FILL") and not b.startswith("COMP")


def guard_for(cell_name: str, guard_metal: db.Region, guard_poly2: db.Region) -> db.Region:
    return guard_poly2 if base_fill_name(cell_name).startswith("POLY2") else guard_metal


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
    new = ly.create_cell(f"{base_fill_name(fc.name)}__v13pocket_{tag}")
    for li, reg in per_layer:
        new.shapes(li).insert(reg)
    return new.cell_index(), removed


def _child_inst_hits_guard(ly: db.Layout, inst: db.Instance, guard_local: db.Region, active_lis: list[int]) -> bool:
    cc = ly.cell(inst.cell_index)
    tr = inst.cplx_trans
    for li in active_lis:
        reg = db.Region(cc.begin_shapes_rec(li)).transformed(tr)
        if not reg.interacting(guard_local).is_empty():
            return True
    return False


def strip_pocket(ly: db.Layout, top: db.Cell, guard_metal: db.Region, guard_poly2: db.Region, tag: str) -> int:
    """Cut the guard out of every non-COMP fill element instantiated in ``top``. Returns tiles removed."""
    fill_idx = {c.cell_index() for c in ly.each_cell() if is_non_comp_fill(c.name)}
    # Count total array-element placements of each fill cell on top
    inst_counts: dict[int, int] = {}
    for i in top.each_inst():
        if i.cell_index in fill_idx:
            inst_counts[i.cell_index] = inst_counts.get(i.cell_index, 0) + i.size()

    removed_total = 0

    # Fast, hierarchy-preserving path for real filled Svalbard chips:
    # Single top-level container instance (POLY2_FILL, METAL1_FILL..METAL5_FILL) holding child tile instances.
    hierarchical_cis = {
        ci for ci, cnt in inst_counts.items()
        if cnt == 1 and ly.cell(ci).child_instances() > 0
    }
    if hierarchical_cis:
        for i in list(top.each_inst()):
            if i.cell_index not in hierarchical_cis:
                continue
            fc = ly.cell(i.cell_index)
            guard = guard_for(fc.name, guard_metal, guard_poly2)
            guard_local = guard.transformed(i.cplx_trans.inverted())
            gb = guard_local.bbox()
            if fc.bbox().empty() or not fc.bbox().overlaps(gb):
                continue
            for ch in list(fc.each_overlapping_inst(gb)):
                if ch.is_regular_array():
                    ch.explode()
            active_by_ci: dict[int, list[int]] = {}
            for ch in list(fc.each_overlapping_inst(gb)):
                alis = active_by_ci.get(ch.cell_index)
                if alis is None:
                    cc = ly.cell(ch.cell_index)
                    alis = [li for li in ly.layer_indexes() if cc.shapes(li).size() > 0 or cc.child_instances() > 0]
                    active_by_ci[ch.cell_index] = alis
                if _child_inst_hits_guard(ly, ch, guard_local, alis):
                    fc.erase(ch)
                    removed_total += 1

    # Per-placement private-copy path for multi-instance / direct-shape fill cells (synthetic regression test)
    shared_cis = fill_idx - hierarchical_cis
    if shared_cis:
        snapshot = [(i.cell_inst.dup(), i.prop_id) for i in top.each_inst()]
        new_insts = []
        changed = False
        serial = 0
        for cia, prop_id in snapshot:
            if cia.cell_index not in shared_cis:
                new_insts.append((cia, prop_id))
                continue
            fc = ly.cell(cia.cell_index)
            guard = guard_for(fc.name, guard_metal, guard_poly2)
            elements = [t for t in cia.each_cplx_trans()]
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

    # Prune any fill cell that lost its last reference so pt_chip_top stays the sole top cell!
    for tc in list(ly.top_cells()):
        if tc.name != top.name:
            assert is_non_comp_fill(tc.name) or tc.name.endswith(("_fill_cell",)) or "_fill_cell$" in tc.name, (
                f"unexpected non-fill orphan top cell: {tc.name}"
            )
            ly.prune_cell(tc.cell_index(), -1)
    return removed_total


def fill_area_in_guards(ly: db.Layout, top: db.Cell, guards) -> dict:
    """Area (um^2) of non-COMP fill geometry inside each guard, walking every non-COMP fill container
    (including child `Poly2_fill_cell` / `Metal*_fill_cell` tiles on real filled chips!).
    """
    out = {}
    dbu2 = ly.dbu * ly.dbu
    fill_insts = []
    for inst in top.each_inst():
        cn = ly.cell(inst.cell_index).name
        if is_non_comp_fill(cn):
            key = "POLY2" if base_fill_name(cn).startswith("POLY2") else "OTHER"
            for t in inst.cell_inst.each_cplx_trans():
                fill_insts.append((ly.cell(inst.cell_index), t, key))

    for name, guard_metal, guard_poly2 in guards:
        g_union_box = guard_poly2.bbox() + guard_metal.bbox()
        polys = {"POLY2": db.Region(), "OTHER": db.Region()}
        for fc, t, key in fill_insts:
            if fc.bbox().empty() or not (t * fc.bbox()).overlaps(g_union_box):
                continue
            local_box = g_union_box.transformed(t.inverted())
            for li in ly.layer_indexes():
                if fc.shapes(li).size() == 0 and fc.child_instances() == 0:
                    continue
                reg = db.Region(fc.begin_shapes_rec_touching(li, local_box))
                if not reg.is_empty():
                    polys[key] += reg.transformed(t)
        total = (polys["POLY2"] & guard_poly2).area() * dbu2
        total += (polys["OTHER"] & guard_metal).area() * dbu2
        out[name] = total
    return out


def xor_outside_pockets(in_gds: Path, out_gds: Path, pockets: db.Region, guard_metal: db.Region | None = None, guard_poly2: db.Region | None = None) -> dict:
    """XOR output vs. input per layer outside the corner-art pockets. Returns {layer: area_um2} of nonzero only."""
    li_ = db.Layout()
    li_.read(str(in_gds))
    lo_ = db.Layout()
    lo_.read(str(out_gds))
    top_i = li_.cell("pt_chip_top") or li_.top_cell()
    top_o_list = list(lo_.top_cells())
    if len(top_o_list) != 1 or top_o_list[0].name != "pt_chip_top":
        return {"__multiple_top_cells__": float(len(top_o_list))}
    top_o = top_o_list[0]

    res = {}
    for lyr in li_.layer_infos():
        a_idx = li_.find_layer(lyr)
        b_idx = lo_.find_layer(lyr)
        ra = db.Region(top_i.begin_shapes_rec(a_idx))
        rb = db.Region(top_o.begin_shapes_rec(b_idx)) if b_idx is not None else db.Region()
        if lyr.datatype == 4:
            # Dummy fill tiles are mutually disjoint by DMF/DPF spacing rules, so each polygon in (ra ^ rb)
            # is an exact whole tile: COMP_FILL (22/4) must be 0 everywhere, and every changed non-COMP
            # dummy tile must interact with its respective 6.2 / 8.2 um guard!
            diff = ra ^ rb
            if diff.is_empty():
                continue
            if lyr.layer == 22:
                res[str(lyr)] = diff.area() * li_.dbu * li_.dbu
                continue
            if guard_poly2 is not None and guard_metal is not None:
                g = guard_poly2 if lyr.layer == 30 else guard_metal
                stray = diff.not_interacting(g) + (diff - pockets)
            else:
                stray = diff - pockets
            if not stray.is_empty():
                res[str(lyr)] = stray.area() * li_.dbu * li_.dbu
        else:
            diff = (ra ^ rb) - pockets
            if not diff.is_empty():
                res[str(lyr)] = diff.area() * li_.dbu * li_.dbu

    for lyr in lo_.layer_infos():
        if li_.find_layer(lyr) is None:
            rb = db.Region(top_o.begin_shapes_rec(lo_.find_layer(lyr))) - pockets
            if not rb.is_empty():
                res[str(lyr)] = rb.area() * lo_.dbu * lo_.dbu
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input-gds", type=Path, required=True)
    ap.add_argument("--output-gds", type=Path, required=True)
    ap.add_argument("--ip-root", type=Path, default=Path(__file__).resolve().parent)
    ap.add_argument("--report-json", type=Path, required=True)
    ap.add_argument("--skip-self-xor", action="store_true", help="Skip internal XOR when external audit_corner_art_xor.py runs next")
    args = ap.parse_args()

    ly = db.Layout(True)
    ly.read(str(args.input_gds))
    top = ly.cell("pt_chip_top")
    assert top is not None, "missing pt_chip_top"

    summary = {"input_gds": str(args.input_gds), "input_sha256": sha256_file(args.input_gds), "placements": []}
    guards = []
    pockets = db.Region()
    all_guard_metal = db.Region()
    all_guard_poly2 = db.Region()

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

        pockets += guard_poly2.sized(MAX_TILE_PAD_DBU) + db.Region(mtop.bbox().moved(dx_dbu, dy_dbu))
        all_guard_metal += guard_metal
        all_guard_poly2 += guard_poly2
        guards.append((cell_name, guard_metal, guard_poly2))
        summary["placements"].append({
            "macro": cell_name,
            "macro_sha256": sha256_file(mgds),
            "origin_um": [dx_dbu / 1000.0, dy_dbu / 1000.0],
            "removed_non_comp_fill_tiles": removed,
        })

    top_list = [c.name for c in ly.top_cells()]
    assert top_list == ["pt_chip_top"], f"expected sole top cell pt_chip_top, got {top_list}"

    args.output_gds.parent.mkdir(parents=True, exist_ok=True)
    opts = db.SaveLayoutOptions()
    opts.gds2_write_timestamps = False
    ly.write(str(args.output_gds), opts)
    summary["output_gds"] = str(args.output_gds)
    summary["output_sha256"] = sha256_file(args.output_gds)

    # Post-stage verification, measured on the written output (re-read from disk).
    chk = db.Layout()
    chk.read(str(args.output_gds))
    chk_tops = [c.name for c in chk.top_cells()]
    assert chk_tops == ["pt_chip_top"], f"written GDS has multiple top cells: {chk_tops}"
    chk_guards = [(n, gm, gp) for n, gm, gp in guards]
    residual = fill_area_in_guards(chk, chk.cell("pt_chip_top"), chk_guards)
    pockets.merge()
    all_guard_metal.merge()
    all_guard_poly2.merge()
    xor = {} if args.skip_self_xor else xor_outside_pockets(args.input_gds, args.output_gds, pockets, all_guard_metal, all_guard_poly2)
    summary["verification"] = {
        "top_cells": chk_tops,
        "non_comp_fill_area_in_guard_um2": residual,
        "xor_outside_pockets_um2_by_layer": xor,
        "pass": chk_tops == ["pt_chip_top"] and all(v == 0.0 for v in residual.values()) and not xor,
    }

    args.report_json.parent.mkdir(parents=True, exist_ok=True)
    args.report_json.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    if not summary["verification"]["pass"]:
        sys.exit("stage_v13_corner_art: post-stage verification FAILED")


if __name__ == "__main__":
    main()
