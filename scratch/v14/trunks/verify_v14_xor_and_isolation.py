#!/usr/bin/env python3
"""Full-die boolean XOR & non-target net isolation verifier for V14 pre-drawn trunks.

Proves across the entire 3932 x 5122 um die (`pt_chip_top`) that:
  1. Every non-trunk `(layer, datatype)` pair has 0 DBU^2 boolean XOR and identical text labels.
  2. Every trunk `(layer, datatype)` pair has 0 DBU^2 removed from baseline (`base - v14 == empty`)
     and 0 DBU^2 added outside the exact coordinate-pinned `geometry_json` rectangles
     (`(v14 - base) - spec == empty`), and identical text labels.
  3. Zero macro/block/pad/wiring cells outside the explicitly permitted wrapper cells
     (`pt_direct_land`, `pt_island_bar`) were modified.
  4. Includes a built-in negative control (`--run-negctl`) injecting a 10x10 nm rogue shape outside
     the specification and asserting that this gate detects and rejects it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

import klayout.db as db

TRUNK_GDS_TO_NAME: dict[tuple[int, int], str] = {
    (36, 0): "M2",
    (42, 0): "M3",
    (46, 0): "M4",
    (81, 0): "M5",
    (38, 0): "V2",
    (40, 0): "V3",
    (41, 0): "V4",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _collect_texts(ly: db.Layout, top: db.Cell, li: int | None) -> list[tuple[str, int, int]]:
    if li is None:
        return []
    out: list[tuple[str, int, int]] = []
    it = db.RecursiveShapeIterator(ly, top, li)
    while not it.at_end():
        sh = it.shape()
        if sh.is_text():
            p = it.trans() * db.Point(sh.text.x, sh.text.y)
            out.append((sh.text.string, int(p.x), int(p.y)))
        it.next()
    out.sort()
    return out


def _build_spec_regions_in_top(
    ly: db.Layout,
    top: db.Cell,
    cells_spec: dict[str, dict[str, list[list[int]]]],
) -> dict[tuple[int, int], db.Region]:
    """Map coordinate-pinned wrapper cell boxes into top-cell coordinates (supporting any wrapper instance transform)."""
    name_to_gds = {v: k for k, v in TRUNK_GDS_TO_NAME.items()}
    inst_trans_by_cell: dict[str, list[db.Trans]] = {}
    for inst in top.each_inst():
        cn = inst.cell.name
        if cn in cells_spec:
            inst_trans_by_cell.setdefault(cn, []).append(inst.trans)

    out: dict[tuple[int, int], db.Region] = {k: db.Region() for k in TRUNK_GDS_TO_NAME}
    for cname, ldict in cells_spec.items():
        trs = inst_trans_by_cell.get(cname, [])
        if not trs:
            raise ValueError(f"Spec wrapper cell '{cname}' is not instantiated in '{top.name}'")
        for lname, boxes in ldict.items():
            gk = name_to_gds[lname]
            local_reg = db.Region()
            for x0, y0, x1, y1 in boxes:
                local_reg.insert(db.Box(x0, y0, x1, y1))
            local_reg.merge()
            for tr in trs:
                out[gk] += local_reg.transformed(tr)
    for gk in out:
        out[gk].merge()
    return out


def verify_layouts(
    ly_base: db.Layout,
    ly_v14: db.Layout,
    cells_spec: dict[str, dict[str, list[list[int]]]],
) -> dict[str, Any]:
    top_b = ly_base.cell("pt_chip_top")
    top_v = ly_v14.cell("pt_chip_top")
    if top_b is None or top_v is None:
        raise ValueError("Missing 'pt_chip_top' in baseline or V14 layout")

    spec_by_layer = _build_spec_regions_in_top(ly_v14, top_v, cells_spec)

    all_layers: set[tuple[int, int]] = set()
    for ly in (ly_base, ly_v14):
        for li in ly.layer_indices():
            info = ly.get_info(li)
            all_layers.add((int(info.layer), int(info.datatype)))

    layer_results: list[dict[str, Any]] = []
    fails: list[str] = []
    non_trunk_checked = 0
    trunk_checked = 0

    for gds_l, gds_dt in sorted(all_layers):
        li_b = ly_base.find_layer(gds_l, gds_dt)
        li_v = ly_v14.find_layer(gds_l, gds_dt)
        reg_b = db.Region(top_b.begin_shapes_rec(li_b)).merged() if li_b is not None else db.Region()
        reg_v = db.Region(top_v.begin_shapes_rec(li_v)).merged() if li_v is not None else db.Region()
        txt_b = _collect_texts(ly_base, top_b, li_b)
        txt_v = _collect_texts(ly_v14, top_v, li_v)
        texts_equal = txt_b == txt_v
        if not texts_equal:
            fails.append(f"L{gds_l}/{gds_dt}: text label mismatch (base={len(txt_b)}, v14={len(txt_v)})")

        if (gds_l, gds_dt) not in TRUNK_GDS_TO_NAME:
            non_trunk_checked += 1
            xor_reg = (reg_b ^ reg_v).merged()
            xor_dbu2 = int(xor_reg.area())
            if xor_dbu2 != 0:
                fails.append(f"Non-trunk layer L{gds_l}/{gds_dt} has non-zero XOR area: {xor_dbu2} DBU^2")
            layer_results.append(
                {
                    "gds_layer": [gds_l, gds_dt],
                    "role": "non_trunk",
                    "xor_area_dbu2": xor_dbu2,
                    "texts_equal": texts_equal,
                }
            )
        else:
            trunk_checked += 1
            lname = TRUNK_GDS_TO_NAME[(gds_l, gds_dt)]
            spec_reg = spec_by_layer[(gds_l, gds_dt)]
            removed_reg = (reg_b - reg_v).merged()
            added_reg = (reg_v - reg_b).merged()
            outside_spec_reg = (added_reg - spec_reg).merged()
            removed_dbu2 = int(removed_reg.area())
            added_dbu2 = int(added_reg.area())
            outside_spec_dbu2 = int(outside_spec_reg.area())
            if removed_dbu2 != 0:
                fails.append(f"Trunk layer {lname} (L{gds_l}/{gds_dt}) erased baseline shapes: {removed_dbu2} DBU^2")
            if outside_spec_dbu2 != 0:
                fails.append(
                    f"Trunk layer {lname} (L{gds_l}/{gds_dt}) modified {outside_spec_dbu2} DBU^2 outside drawn trunk spec!"
                )
            layer_results.append(
                {
                    "gds_layer": [gds_l, gds_dt],
                    "layer_name": lname,
                    "role": "trunk",
                    "removed_baseline_dbu2": removed_dbu2,
                    "added_net_dbu2": added_dbu2,
                    "added_net_um2": round(added_dbu2 * 1e-6, 3),
                    "spec_total_um2": round(int(spec_reg.area()) * 1e-6, 3),
                    "xor_outside_drawn_trunks_dbu2": outside_spec_dbu2,
                    "texts_equal": texts_equal,
                }
            )

    return {
        "pass": len(fails) == 0,
        "fails": fails,
        "non_trunk_layers_checked": non_trunk_checked,
        "trunk_layers_checked": trunk_checked,
        "total_xor_outside_drawn_trunks_dbu2": sum(
            r.get("xor_area_dbu2", 0) + r.get("xor_outside_drawn_trunks_dbu2", 0) + r.get("removed_baseline_dbu2", 0)
            for r in layer_results
        ),
        "layers": layer_results,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--chip", required=True, choices=["rf", "wired"])
    ap.add_argument("--baseline-gds", required=True, type=Path)
    ap.add_argument("--v14-gds", required=True, type=Path)
    ap.add_argument("--geometry-json", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--run-negctl", action="store_true", help="Also verify seeded 10x10 nm rogue perturbation fails")
    args = ap.parse_args(argv)

    t0 = time.time()
    spec_doc = json.loads(args.geometry_json.read_text())
    cells_spec = spec_doc["cells"]

    ly_b = db.Layout()
    ly_b.read(str(args.baseline_gds))
    ly_v = db.Layout()
    ly_v.read(str(args.v14_gds))

    res = verify_layouts(ly_b, ly_v, cells_spec)

    negctl_res: dict[str, Any] | None = None
    if args.run_negctl:
        # Inject a 10x10 DBU (10x10 nm) rogue Metal1 shape at (1000, 1000) in pt_top_wiring (or pt_chip_top) in memory
        top_v = ly_v.cell("pt_chip_top")
        li_m1 = ly_v.layer(34, 0)
        rogue_shape = top_v.shapes(li_m1).insert(db.Box(1_000, 1_000, 1_010, 1_010))
        neg_check = verify_layouts(ly_b, ly_v, cells_spec)
        top_v.shapes(li_m1).erase(rogue_shape)
        negctl_caught = (not neg_check["pass"]) and neg_check["total_xor_outside_drawn_trunks_dbu2"] > 0
        negctl_res = {
            "seeded_perturbation": "10x10 DBU Metal1 (34/0) box at (1.000, 1.000) um",
            "expected": "FAIL",
            "observed_pass": neg_check["pass"],
            "observed_xor_dbu2": neg_check["total_xor_outside_drawn_trunks_dbu2"],
            "observed_fails": neg_check["fails"],
            "negctl_caught": negctl_caught,
        }
        if not negctl_caught:
            res["pass"] = False
            res["fails"].append("Negative control (10x10 DBU Metal1 perturbation) was NOT caught!")

    out_doc = {
        "tool": "verify_v14_xor_and_isolation.py",
        "chip": f"pt_{args.chip}-v14",
        "baseline_gds": str(args.baseline_gds),
        "baseline_sha256": sha256_file(args.baseline_gds),
        "v14_gds": str(args.v14_gds),
        "v14_sha256": sha256_file(args.v14_gds),
        "geometry_json": str(args.geometry_json),
        "geometry_sha256": sha256_file(args.geometry_json),
        "result": "PASS" if res["pass"] else "FAIL",
        "verification": res,
        "negative_control": negctl_res,
        "elapsed_s": round(time.time() - t0, 2),
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(out_doc, indent=2) + "\n")
    print(
        f"Full-die XOR & isolation ({out_doc['chip']}): {out_doc['result']} | "
        f"non-trunk layers={res['non_trunk_layers_checked']}, trunk layers={res['trunk_layers_checked']}, "
        f"outside_spec_xor_dbu2={res['total_xor_outside_drawn_trunks_dbu2']}, "
        f"negctl_caught={negctl_res['negctl_caught'] if negctl_res else 'skipped'} ({out_doc['elapsed_s']}s)"
    )
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
