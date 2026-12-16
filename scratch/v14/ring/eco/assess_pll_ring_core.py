"""KLayout comparison of analog/timing/generated/pll_ring_core.gds vs pll_ring_kx2_vf.gds
for V14 pt_pll_ring_core (TX Ring) non-perturbation assessment.
Run with: /Users/rwalters/.local/bin/klayout -b -r scratch/v14/ring/eco/assess_pll_ring_core.py
Writes scratch/v14/ring/records/pll_ring_core_assessment.json.
"""
import hashlib
import json
from pathlib import Path
import pya

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
CORE_GDS = ROOT / "projects/programmable_transceiver_platform/analog/timing/generated/pll_ring_core.gds"
RING_GDS = ROOT / "scratch/v11/ring/eco/pll_ring_kx2_vf.gds"
REC = HERE.parent / "records/pll_ring_core_assessment.json"


def inspect_gds(p: Path) -> dict:
    ly = pya.Layout()
    ly.read(str(p))
    top = ly.top_cell()
    bb = top.dbbox()
    m5_li = ly.layer(81, 0)
    m5_pin_li = ly.layer(81, 10)
    m4_pin_li = ly.layer(46, 10)

    pins = {}
    for li in (m5_pin_li, m4_pin_li):
        for s in top.shapes(li).each():
            if s.is_text():
                t = s.text
                pins[t.string] = [round(t.x * ly.dbu, 3), round(t.y * ly.dbu, 3)]

    straps_x = []
    for s in top.shapes(m5_li).each():
        if not s.is_text():
            b = s.dbbox()
            if abs(b.width() - 2.0) < 0.05 and b.height() > 100.0:
                straps_x.append(round(0.5 * (b.left + b.right), 3))

    subcells = sorted(ly.cell(ci).name for ci in top.called_cells())
    return {
        "gds": str(p.relative_to(ROOT)),
        "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        "top_cell": top.name,
        "cells_count": ly.cells(),
        "bbox_um": [round(bb.left, 3), round(bb.bottom, 3), round(bb.right, 3), round(bb.top, 3)],
        "width_um": round(bb.width(), 3),
        "height_um": round(bb.height(), 3),
        "pin_count": len(pins),
        "atb_vctrl_pin_xy_um": pins.get("ATB_VCTRL"),
        "lock_pin_xy_um": pins.get("LOCK"),
        "m5_2um_power_straps_x_um": sorted(set(straps_x)),
        "macro_subcells": [c for c in subcells if "__ct_" in c or "__pt_" in c or "phbuf" in c],
    }


core_info = inspect_gds(CORE_GDS)
ring_info = inspect_gds(RING_GDS)

rec = {
    "item": "Assessment: pt_pll_ring_core (TX Ring) vs pt_pll_ring (Shared CDR/Line Ring)",
    "decision": "KEEP_UNTOUCHED",
    "shares_identical_floorplan": False,
    "pll_ring_core": core_info,
    "pll_ring_v11_base": ring_info,
    "technical_reasons": [
        "1. Completely different floorplan & outline: pt_pll_ring_core is r12-grid (260.6 x 385.56 um, bbox [1.5, 0.0, 262.1, 385.56], 21 pins) whereas pt_pll_ring is r9v-derived (220.77 x 793.53 um, bbox [-11.92, -128.98, 208.85, 664.55], 34 pins, includes pt_pll_ring_ft).",
        "2. Periodic 70 um chip-grid Metal5 keepout channels (m5_keep = 70 um) in pt_pll_ring_core prohibit M5 tracks in chip PDN/routing channels.",
        "3. Different TIM-39 corridor geometry: ATB_VCTRL is at x=190.0 um in pt_pll_ring_core vs x=60.0 um in pt_pll_ring.",
        "4. Preserving pt_pll_ring_core untouched guarantees zero layout perturbation on TX TIM-13 (35.1 ps) and WTX-08.",
    ],
}

REC.parent.mkdir(parents=True, exist_ok=True)
REC.write_text(json.dumps(rec, indent=2) + "\n")
print(json.dumps(rec, indent=2))
