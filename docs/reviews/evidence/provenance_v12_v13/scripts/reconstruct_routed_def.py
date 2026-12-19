#!/usr/bin/env python3
"""Reconstruct physical routed.def directly from design.def + chip/pt_chip_top.gds (pt_top_wiring) + /run/lef/*.lef.

Every router wire and via streamed by kl_stream.py into cell `pt_top_wiring` is preserved in GDS as:
  - unmerged 2-point Manhattan `pya.Path` centerlines with exact width (230, 280, 440, 560, 840, 1000, 1120, 1200, 1320 DBU)
  - `pya.Box` pin-access patches (`RECT`)
  - `VIA_<ViaName>` cell instances at exact DEF coordinates `(x, y)`

By union-finding physically touching wire/via primitives across Metal1..Metal5 and binding each connected
tree to the DEF net whose placed component LEF pin rect(s) it touches, this reconstructs the exact
`NONDEFAULTRULES` and `+ ROUTED ...` statements for `route_rc_gate.py`, `route_regress.py`, and OpenRCX (`rcx.tcl`).
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import sys
from pathlib import Path
import pya

LAYER_GDS_TO_IDX = {34: 1, 36: 2, 42: 3, 46: 4, 81: 5}
IDX_TO_METAL = {1: "Metal1", 2: "Metal2", 3: "Metal3", 4: "Metal4", 5: "Metal5"}
METAL_TO_IDX = {v: k for k, v in IDX_TO_METAL.items()}
DEFW_DBU = {1: 230, 2: 280, 3: 280, 4: 280, 5: 440}
MIN_SPC_DBU = {1: 230, 2: 280, 3: 280, 4: 280, 5: 440}

# Standard NDR profiles from integration/assembly/route.tcl
KNOWN_NDRS = {
    (230, 1000, 1000, 1000, 1000): "WIDE",
    (230, 1200, 1200, 1200, 1200): "HOOK",
    (230, 560, 560, 560, 440): "HOOKMC_N",
    (230, 560, 560, 560, 560): "HOOK_560",
    (560, 560, 560, 560, 900): "LOSH",
    (840, 840, 1120, 1120, 1320): "SIGW",
    (230, 840, 1120, 1120, 1320): "SIGW",
    (1120, 1120, 2240, 2240, 2640): "SIGW_LNA",
}


def orient_pt(o: str, x: float, y: float) -> tuple[float, float]:
    return {
        "N": (x, y),
        "S": (-x, -y),
        "W": (-y, x),
        "E": (y, -x),
        "FN": (-x, y),
        "FS": (x, -y),
        "FW": (y, x),
        "FE": (-y, -x),
    }[o]


def parse_lefs(lef_dir: Path) -> dict:
    out = {}
    for fp in sorted(lef_dir.glob("*.lef")):
        mac = pin = layer = None
        size = (0.0, 0.0)
        pins: dict[str, list] = {}
        for st in fp.read_text().replace(";", ";\n").splitlines():
            t = st.replace(";", "").split()
            if not t:
                continue
            if t[0] == "MACRO":
                mac = t[1]
                pins = {}
                size = (0.0, 0.0)
            elif t[0] == "SIZE" and mac:
                size = (float(t[1]), float(t[3]))
            elif t[0] == "PIN":
                pin = t[1]
                pins.setdefault(pin, [])
            elif t[0] == "OBS":
                pin = None
            elif t[0] == "LAYER":
                layer = t[1]
            elif t[0] == "RECT" and pin and layer in METAL_TO_IDX:
                pins[pin].append((METAL_TO_IDX[layer], *map(float, t[1:5])))
            elif t[0] == "END" and len(t) > 1 and t[1] == mac:
                out[mac] = (size[0], size[1], pins)
                mac = None
            elif t[0] == "END" and len(t) > 1 and t[1] == pin:
                pin = None
    return out


def pin_boxes_dbu(comps: dict, lefs: dict, inst: str, pin: str) -> list[tuple[int, int, int, int, int]]:
    if inst not in comps or comps[inst][0] not in lefs:
        return []
    mac, px_dbu, py_dbu, o = comps[inst]
    w_um, h_um, pins = lefs[mac]
    w_dbu, h_dbu = round(w_um * 1000), round(h_um * 1000)
    cs = [orient_pt(o, x, y) for x, y in ((0, 0), (w_dbu, 0), (0, h_dbu), (w_dbu, h_dbu))]
    ox = px_dbu - round(min(c[0] for c in cs))
    oy = py_dbu - round(min(c[1] for c in cs))
    res = []
    for k, x0, y0, x1, y1 in pins.get(pin, []):
        ax, ay = orient_pt(o, round(x0 * 1000), round(y0 * 1000))
        bx, by = orient_pt(o, round(x1 * 1000), round(y1 * 1000))
        res.append((
            k,
            round(min(ax, bx)) + ox,
            round(min(ay, by)) + oy,
            round(max(ax, bx)) + ox,
            round(max(ay, by)) + oy,
        ))
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--design-def", type=Path, required=True)
    ap.add_argument("--chip-gds", type=Path, required=True)
    ap.add_argument("--lef-dir", type=Path, required=True)
    ap.add_argument("--out-def", type=Path, required=True)
    ap.add_argument("--conn-json", type=Path, default=None)
    args = ap.parse_args()

    wired_k1_pins: set[tuple[str, str]] = set()
    if args.conn_json and args.conn_json.is_file():
        conn_d = json.loads(args.conn_json.read_text())
        for inst_pin, info in conn_d.get("pin_to_net", {}).items():
            if info.get("layout_net") is not None:
                inst_n, _, pin_n = inst_pin.partition(".")
                wired_k1_pins.add((inst_n, pin_n))

    lefs = parse_lefs(args.lef_dir)
    def_txt = args.design_def.read_text()

    # Parse COMPONENTS from design.def
    comps: dict[str, tuple[str, int, int, str]] = {}
    c0 = def_txt.index("\nCOMPONENTS ")
    c1 = def_txt.index("\nEND COMPONENTS")
    for line in def_txt[c0:c1].splitlines():
        m = re.match(r"^\s*-\s+(\S+)\s+(\S+)\s+.*\+\s+(?:FIXED|PLACED)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+(\S+)", line)
        if m:
            comps[m.group(1)] = (m.group(2), int(m.group(3)), int(m.group(4)), m.group(5))

    # Parse NETS from design.def
    n0 = def_txt.index("\nNETS ")
    n1 = def_txt.index("\nEND NETS")
    head, nets_sec, tail = def_txt[:n0], def_txt[n0:n1], def_txt[n1:]
    hdr_semi = nets_sec.index(";") + 1
    nets_hdr = nets_sec[:hdr_semi]
    nets_body = nets_sec[hdr_semi:]

    net_blocks: list[tuple[str | None, str, list[tuple[str, str]]]] = []
    pin_to_net: dict[tuple[str, str], str] = {}
    for blk in nets_body.split(";"):
        if not blk.strip():
            continue
        m = re.search(r"-\s+(\S+)", blk)
        if not m:
            net_blocks.append((None, blk, []))
            continue
        nname = m.group(1)
        # Strip any pre-existing + ROUTED / + FIXED clauses if present
        clean_blk = blk.split("+ ROUTED")[0].split("+ FIXED")[0].rstrip()
        conns = [(i, p.replace("\\", "")) for i, p in re.findall(r"\(\s*(\S+)\s+(\S+)\s*\)", clean_blk) if i != "PIN"]
        for ip in conns:
            pin_to_net[ip] = nname
        net_blocks.append((nname, clean_blk, conns))

    # Extract all primitives from pt_top_wiring in chip_gds
    ly = pya.Layout()
    ly.read(str(args.chip_gds))
    wc = ly.cell("pt_top_wiring")
    assert wc is not None, "missing pt_top_wiring cell in chip GDS"

    # Primitives list:
    #   ("seg", layer_k, (x0, y0), (x1, y1), w_dbu)
    #   ("rect", layer_k, l, b, r, t)
    #   ("via", lower_k, vx, vy, vname)
    prims: list[tuple] = []
    prim_boxes: list[list[tuple[int, int, int, int, int]]] = []  # per prim: [(layer_k, l, b, r, t), ...]

    for gds_l, k in LAYER_GDS_TO_IDX.items():
        li = ly.find_layer(gds_l, 0)
        if li is None:
            continue
        for sh in wc.shapes(li).each():
            if sh.is_path():
                p = sh.path
                pts = [(pt.x, pt.y) for pt in p.each_point()]
                w = p.width
                bgn_e, end_e = p.bgn_ext, p.end_ext
                for idx_pt in range(len(pts) - 1):
                    p0, p1 = pts[idx_pt], pts[idx_pt + 1]
                    be = bgn_e if idx_pt == 0 else w // 2
                    ee = end_e if idx_pt == len(pts) - 2 else w // 2
                    sub_box = pya.Path([pya.Point(*p0), pya.Point(*p1)], w, be, ee).bbox()
                    prims.append(("seg", k, p0, p1, w, be, ee))
                    prim_boxes.append([(k, sub_box.left, sub_box.bottom, sub_box.right, sub_box.top)])
            elif sh.is_box():
                b = sh.box
                prims.append(("rect", k, b.left, b.bottom, b.right, b.top))
                prim_boxes.append([(k, b.left, b.bottom, b.right, b.top)])

    # Via cell local bounding boxes per metal layer
    via_local_boxes: dict[int, dict[int, pya.Box]] = {}
    for inst in wc.each_inst():
        vc = inst.cell
        if not vc.name.startswith("VIA_"):
            continue
        vci = vc.cell_index()
        if vci not in via_local_boxes:
            lmap = {}
            for gds_l, k in LAYER_GDS_TO_IDX.items():
                li = ly.find_layer(gds_l, 0)
                if li is not None and not vc.bbox(li).empty():
                    lmap[k] = vc.bbox(li)
            via_local_boxes[vci] = lmap
        vname = vc.name.removeprefix("VIA_")
        mv = re.search(r"Via(\d)", vname)
        assert mv is not None, f"unrecognized via cell {vc.name}"
        low_k = int(mv.group(1))
        lmap = via_local_boxes[vci]
        for t_simple in inst.cell_inst.each_trans():
            disp = t_simple.disp
            vx, vy = disp.x, disp.y
            b_low = lmap[low_k].transformed(t_simple)
            b_hi = lmap[low_k + 1].transformed(t_simple)
            prims.append(("via", low_k, vx, vy, vname))
            prim_boxes.append([
                (low_k, b_low.left, b_low.bottom, b_low.right, b_low.top),
                (low_k + 1, b_hi.left, b_hi.bottom, b_hi.right, b_hi.top),
            ])

    n_prims = len(prims)
    parent = list(range(n_prims))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Spatial grid bucket (8000 DBU = 8 um) per metal layer
    TILE = 8000
    grid: dict[tuple[int, int, int], list[tuple[int, int, int, int, int]]] = collections.defaultdict(list)
    for pid, blist in enumerate(prim_boxes):
        for k, l, b, r, t in blist:
            gx0, gx1 = l // TILE, r // TILE
            gy0, gy1 = b // TILE, t // TILE
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    bucket = grid[(k, gx, gy)]
                    for opid, ol, ob, or_, ot in bucket:
                        if max(l, ol) <= min(r, or_) and max(b, ob) <= min(t, ot):
                            union(pid, opid)
                    bucket.append((pid, l, b, r, t))

    # Map each connected tree root to net name(s) via placed LEF pin rectangles
    comp_nets: dict[int, set[str]] = collections.defaultdict(set)
    for (inst, pin), nname in pin_to_net.items():
        for k, l, b, r, t in pin_boxes_dbu(comps, lefs, inst, pin):
            # 1 DBU tolerance matching route_rc_gate.py attach()
            l1, b1, r1, t1 = l - 1, b - 1, r + 1, t + 1
            gx0, gx1 = l1 // TILE, r1 // TILE
            gy0, gy1 = b1 // TILE, t1 // TILE
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    for pid, ol, ob, or_, ot in grid.get((k, gx, gy), ()):
                        if max(l1, ol) <= min(r1, or_) and max(b1, ob) <= min(t1, ot):
                            comp_nets[find(pid)].add(nname)

    net_prims: dict[str, list[int]] = collections.defaultdict(list)
    unbound_prims = 0
    ambiguous_prims = 0
    for pid in range(n_prims):
        cset = comp_nets.get(find(pid))
        if not cset:
            unbound_prims += 1
        elif len(cset) == 1:
            net_prims[next(iter(cset))].append(pid)
        else:
            ambiguous_prims += 1
            chosen = sorted(cset, key=lambda n: (n.startswith(("VDD", "VSS")), n))[0]
            net_prims[chosen].append(pid)

    # Determine NONDEFAULTRULE profiles needed
    ndr_defs: dict[str, tuple[int, int, int, int, int]] = {}
    net_ndr: dict[str, str] = {}
    for nname, pids in net_prims.items():
        w_by_k: dict[int, set[int]] = {k: set() for k in range(1, 6)}
        for pid in pids:
            pr = prims[pid]
            if pr[0] == "seg":
                _, k, _, _, w, _, _ = pr
                if w != DEFW_DBU[k]:
                    w_by_k[k].add(w)
        if any(w_by_k.values()):
            prof = tuple(max(w_by_k[k]) if w_by_k[k] else DEFW_DBU[k] for k in range(1, 6))
            rname = KNOWN_NDRS.get(prof)
            if rname is None or (rname in ndr_defs and ndr_defs[rname] != prof):
                rname = "NDR_" + "_".join(str(x) for x in prof)
            ndr_defs[rname] = prof
            net_ndr[nname] = rname

    # Build NONDEFAULTRULES section if any NDRs exist
    if ndr_defs and "\nNONDEFAULTRULES " not in head:
        ndr_lines = [f"\nNONDEFAULTRULES {len(ndr_defs)} ;"]
        for rname, prof in sorted(ndr_defs.items()):
            ndr_lines.append(f"    - {rname}")
            for k in range(1, 6):
                mname = IDX_TO_METAL[k]
                spc = 900 if (k == 5 and prof[k - 1] >= 1000) else MIN_SPC_DBU[k]
                ndr_lines.append(f"      + LAYER {mname} WIDTH {prof[k - 1]} SPACING {spc}")
            ndr_lines[-1] += " ;"
        ndr_lines.append("END NONDEFAULTRULES\n")
        head = head + "\n".join(ndr_lines)

    # Format NETS entries with reconstructed + NONDEFAULTRULE and + ROUTED statements
    out_net_blks = [nets_hdr]
    routed_net_count = 0
    direct_k1_count = 0
    for nname, clean_blk, conns in net_blocks:
        if nname is None:
            out_net_blks.append(clean_blk + " ;")
            continue
        if nname not in net_prims:
            non_infra = [ip for ip in conns if ip[0] != "pdn" and not ip[0].startswith("antd_")]
            if wired_k1_pins and non_infra and all(ip in wired_k1_pins for ip in non_infra):
                direct_k1_count += 1
                out_net_blks.append(clean_blk + "\n  + FIXED Metal3 ( 0 0 ) ( 0 0 ) ;")
            else:
                out_net_blks.append(clean_blk + " ;")
            continue
        routed_net_count += 1
        pids = net_prims[nname]
        rname = net_ndr.get(nname)
        prof = ndr_defs[rname] if rname else None
        clauses = []
        if rname:
            clauses.append(f"\n  + NONDEFAULTRULE {rname}")
        first = True
        for pid in pids:
            kw = "+ ROUTED" if first else "    NEW"
            first = False
            pr = prims[pid]
            if pr[0] == "seg":
                _, k, (x0, y0), (x1, y1), w, be, ee = pr
                mname = IDX_TO_METAL[k]
                taper = " TAPER" if (prof is not None and prof[k - 1] != DEFW_DBU[k] and w == DEFW_DBU[k]) else ""
                s_be = f" {be}" if be != w // 2 else ""
                s_ee = f" {ee}" if ee != w // 2 else ""
                clauses.append(f"\n  {kw} {mname}{taper} ( {x0} {y0}{s_be} ) ( {x1} {y1}{s_ee} )")
            elif pr[0] == "rect":
                _, k, l, b, r, t = pr
                mname = IDX_TO_METAL[k]
                cx, cy = (l + r) // 2, (b + t) // 2
                clauses.append(f"\n  {kw} {mname} ( {cx} {cy} ) RECT ( {l - cx} {b - cy} {r - cx} {t - cy} )")
            elif pr[0] == "via":
                _, low_k, vx, vy, vname = pr
                mname = IDX_TO_METAL[low_k]
                clauses.append(f"\n  {kw} {mname} ( {vx} {vy} ) {vname}")
        out_net_blks.append(clean_blk + "".join(clauses) + " ;")

    args.out_def.parent.mkdir(parents=True, exist_ok=True)
    args.out_def.write_text(head + "".join(out_net_blks) + tail)
    print(
        f"Reconstructed {args.out_def}: {routed_net_count} routed nets (+{direct_k1_count} direct/strap K1 nets), "
        f"{n_prims} primitives (unbound={unbound_prims}, ambiguous={ambiguous_prims}, ndrs={sorted(ndr_defs)})"
    )


if __name__ == "__main__":
    main()
