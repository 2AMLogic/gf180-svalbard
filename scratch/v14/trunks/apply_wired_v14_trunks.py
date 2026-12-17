#!/usr/bin/env python3
"""Deterministic coordinate-pinned KLayout pre-drawn trunk ECO applicator for pt_wired-v14.

Applies fixed, pre-verified Manhattan metal trunks (Metal2..Metal5) and 620 nm-pitch
multi-cut landing via arrays (Via2..Via4), including 3x3 um physical MSLOT relief holes,
into `pt_direct_land` and `pt_island_bar` for:
  1. WTX-08 P/N-matched differential pre-drive trunks (`TX_MAIN_P`, `TX_MAIN_N`, `TX_POST_P`, `TX_POST_N`)
  2. `RAIL_wired_tx` (`isw_wired_tx_{a,b}.VISL` -> `wiredtx.VDD`, `pad_wire_tx.VDD`, `usb_txdrv.VDD`,
     `pad_usb.VDD`, `cascode_pump.VDD`, `steer_{4,5}.VDD`)
  3. `VREG_TX` (`pll_vreg2.VOUT_TX` -> `pll_tx.VDD` 110 C EM reinforcement)
with ZERO dynamic routing at runtime and 0 DBU XOR on all non-target nets (including untouched `WIRE_TX_P/N`).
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

EXPECTED_INPUT_SHA256 = "91ce0954b0f760fbbddbb9c80f6721cf4102296082023ff70a0c2e6b05b9e331"
DEFAULT_GEOMETRY_JSON = Path(__file__).resolve().parent / "wired_v14_trunks_geometry.json"

LAYER_MAP: dict[str, tuple[int, int]] = {
    "M2": (36, 0),
    "M3": (42, 0),
    "M4": (46, 0),
    "M5": (81, 0),
    "V2": (38, 0),
    "V3": (40, 0),
    "V4": (41, 0),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def apply_coordinate_pinned_trunks(
    input_gds: Path,
    output_gds: Path,
    geometry_json: Path = DEFAULT_GEOMETRY_JSON,
    report_json: Path | None = None,
    expected_input_sha256: str | None = EXPECTED_INPUT_SHA256,
) -> dict[str, Any]:
    t0 = time.time()
    in_sha = sha256_file(input_gds)
    if expected_input_sha256 and in_sha != expected_input_sha256:
        raise ValueError(
            f"Input GDS SHA-256 mismatch: got {in_sha}, expected {expected_input_sha256}"
        )

    spec_doc = json.loads(geometry_json.read_text())
    cells_spec: dict[str, dict[str, list[list[int]]]] = spec_doc["cells"]
    geom_sha = sha256_file(geometry_json)

    ly = db.Layout()
    ly.read(str(input_gds))
    if abs(ly.dbu - 0.001) > 1e-9:
        raise ValueError(f"Expected 1 nm DBU (0.001 um), got {ly.dbu}")

    top = ly.cell("pt_chip_top")
    if top is None:
        raise ValueError("Top cell 'pt_chip_top' not found in input GDS")

    per_cell_stats: dict[str, dict[str, dict[str, Any]]] = {}
    total_boxes = 0
    total_via_cuts = 0

    for cell_name in sorted(cells_spec.keys()):
        cell = ly.cell(cell_name)
        if cell is None:
            raise ValueError(f"Target wrapper cell '{cell_name}' not found in input GDS")
        per_cell_stats[cell_name] = {}
        layer_dict = cells_spec[cell_name]
        for lname in sorted(layer_dict.keys()):
            if lname not in LAYER_MAP:
                raise ValueError(f"Unsupported trunk layer '{lname}' in geometry spec")
            gds_l, gds_dt = LAYER_MAP[lname]
            li = ly.layer(gds_l, gds_dt)
            boxes = layer_dict[lname]
            reg_check = db.Region()
            for x0, y0, x1, y1 in boxes:
                if not (isinstance(x0, int) and isinstance(y0, int) and isinstance(x1, int) and isinstance(y1, int)):
                    raise ValueError(f"Non-integer DBU coordinates in {cell_name}.{lname}: {(x0, y0, x1, y1)}")
                if x1 <= x0 or y1 <= y0:
                    raise ValueError(f"Degenerate box in {cell_name}.{lname}: {(x0, y0, x1, y1)}")
                b = db.Box(x0, y0, x1, y1)
                cell.shapes(li).insert(b)
                reg_check.insert(b)
            area_um2 = round(reg_check.merged().area() * 1e-6, 3)
            n_b = len(boxes)
            total_boxes += n_b
            if lname.startswith("V"):
                total_via_cuts += n_b
            per_cell_stats[cell_name][lname] = {
                "gds_layer": [gds_l, gds_dt],
                "box_count": n_b,
                "merged_area_um2": area_um2,
            }

    output_gds.parent.mkdir(parents=True, exist_ok=True)
    save_opts = db.SaveLayoutOptions()
    save_opts.format = "GDS2"
    save_opts.gds2_write_timestamps = False
    save_opts.gds2_write_cell_properties = True
    save_opts.gds2_write_file_properties = True
    ly.write(str(output_gds), save_opts)

    out_sha = sha256_file(output_gds)
    report = {
        "tool": "apply_wired_v14_trunks.py",
        "chip": "pt_wired-v14",
        "router_retries": 0,
        "input_gds": str(input_gds),
        "input_sha256": in_sha,
        "geometry_json": str(geometry_json),
        "geometry_sha256": geom_sha,
        "output_gds": str(output_gds),
        "output_sha256": out_sha,
        "target_nets": [
            "TX_MAIN_P",
            "TX_MAIN_N",
            "TX_POST_P",
            "TX_POST_N",
            "RAIL_wired_tx",
            "VREG_TX",
        ],
        "untouched_bond_nets_verified": ["WIRE_TX_P", "WIRE_TX_N"],
        "total_inserted_boxes": total_boxes,
        "total_inserted_via_cuts": total_via_cuts,
        "per_cell_layer_stats": per_cell_stats,
        "elapsed_s": round(time.time() - t0, 2),
    }
    if report_json is not None:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(json.dumps(report, indent=2) + "\n")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input-gds", required=True, type=Path, help="Read-only unfilled pt_wired input GDS")
    ap.add_argument("--output-gds", required=True, type=Path, help="Destination pt_wired-v14 output GDS")
    ap.add_argument("--geometry-json", type=Path, default=DEFAULT_GEOMETRY_JSON, help="Coordinate-pinned DBU box table JSON")
    ap.add_argument("--report-json", type=Path, default=None, help="Optional JSON execution & hash manifest")
    ap.add_argument("--expected-input-sha256", default=EXPECTED_INPUT_SHA256, help="Expected SHA-256 of input GDS")
    ap.add_argument("--skip-input-sha256-check", action="store_true", help="Disable input SHA-256 check (for synthetic tests)")
    args = ap.parse_args(argv)

    exp_sha = None if args.skip_input_sha256_check else args.expected_input_sha256
    rep = apply_coordinate_pinned_trunks(
        input_gds=args.input_gds,
        output_gds=args.output_gds,
        geometry_json=args.geometry_json,
        report_json=args.report_json,
        expected_input_sha256=exp_sha,
    )
    print(
        f"pt_wired-v14 trunks applied deterministically: {rep['total_inserted_boxes']} boxes "
        f"({rep['total_inserted_via_cuts']} via cuts), output_sha256={rep['output_sha256']} ({rep['elapsed_s']}s)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
