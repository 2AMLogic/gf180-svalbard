#!/usr/bin/env python3
"""Synthetic regression test for stage_v13_corner_art.py (run: python3 -I ip/test_stage_v13_corner_art.py).

Reproduces the review findings on PR #13: fill in *array* elements inside the pocket,
fill in the *shared* cell far from either corner, COMP_FILL preservation, and a negative
control proving the verifier flags an un-stripped layout.
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import klayout.db as db

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("stager", HERE / "stage_v13_corner_art.py")
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

UM = 1000


def build(path: Path) -> None:
    ly = db.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("pt_chip_top")
    l34, l30, l22 = ly.layer(34, 0), ly.layer(30, 0), ly.layer(22, 0)
    tile = db.Box(0, 0, 20 * UM, 20 * UM)
    for name, li in (("METAL1_FILL", l34), ("POLY2_FILL", l30), ("COMP_FILL", l22)):
        ly.create_cell(name).shapes(li).insert(tile)
    m1, p2, comp = (ly.cell(n).cell_index() for n in ("METAL1_FILL", "POLY2_FILL", "COMP_FILL"))
    # array: element 0 mid-die, element 1 exactly in the NW pocket
    top.insert(db.CellInstArray(m1, db.Trans(2000 * UM, 2000 * UM), db.Vector(-1972 * UM, 2952 * UM), db.Vector(0, 0), 2, 1))
    top.insert(db.CellInstArray(p2, db.Trans(3737 * UM, 29 * UM)))      # SE pocket
    top.insert(db.CellInstArray(p2, db.Trans(1000 * UM, 1000 * UM)))    # mid-die, shared cell
    top.insert(db.CellInstArray(comp, db.Trans(28 * UM, 4952 * UM)))    # COMP under macro
    ly.write(str(path))


def area(path: Path, cell: str, box: db.Box | None = None) -> float:
    ly = db.Layout()
    ly.read(str(path))
    tot = 0.0
    for li in ly.layer_indexes():
        it = ly.cell("pt_chip_top").begin_shapes_rec(li)
        while not it.at_end():
            if it.cell().name.startswith(cell):
                p = db.Polygon(it.shape().bbox()).transformed(it.trans())
                r = db.Region(p)
                if box is not None:
                    r &= db.Region(box)
                tot += r.area() * ly.dbu * ly.dbu
            it.next()
    return tot


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        src, out, rep = d / "in.gds", d / "out.gds", d / "r.json"
        build(src)
        subprocess.run([sys.executable, str(HERE / "stage_v13_corner_art.py"), "--input-gds", str(src),
                        "--output-gds", str(out), "--report-json", str(rep)], check=True, stdout=subprocess.DEVNULL)
        r = json.loads(rep.read_text())
        assert r["verification"]["pass"], r
        nw = db.Box(0, 4900 * UM, 300 * UM, 5122 * UM)
        assert area(src, "METAL1_FILL", nw) == 400.0 and area(out, "METAL1_FILL", nw) == 0.0, "array element not stripped"
        se = db.Box(3700 * UM, 0, 3932 * UM, 200 * UM)
        assert area(out, "POLY2_FILL", se) == 0.0, "SE POLY2 not stripped"
        mid = db.Box(990 * UM, 990 * UM, 1030 * UM, 1030 * UM)
        assert area(out, "POLY2_FILL", mid) == 400.0, "collateral removal of shared fill cell"
        assert area(out, "METAL1_FILL") == 400.0, "mid-die array element lost"
        assert area(out, "COMP_FILL", nw) == 400.0, "COMP_FILL not preserved"
        assert sum(p["removed_non_comp_fill_tiles"] for p in r["placements"]) == 2, r["placements"]
        # negative control: the verifier must flag the *unstaged* input
        ly = db.Layout(); ly.read(str(out))
        g = []
        for name, dx, dy in st.PLACEMENTS:
            m = db.Layout(); m.read(str(HERE / name / "gds" / f"{name}.gds"))
            pm = db.Region(m.top_cell().begin_shapes_rec(m.find_layer(*st.PMNDMY))); pm.move(dx, dy); pm.merge()
            g.append((name, pm.sized(st.GUARD_METAL_DBU), pm.sized(st.GUARD_POLY2_DBU)))
        ly2 = db.Layout(); ly2.read(str(src))
        assert sum(st.fill_area_in_guards(ly2, ly2.cell("pt_chip_top"), g).values()) > 0, "verifier blind to unstripped fill"
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
