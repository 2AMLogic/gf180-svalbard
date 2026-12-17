#!/usr/bin/env python3
"""Quantitative before (V12/V13 baseline) vs after (V14) 2D resistive mesh, IR-drop, WTX-08 skew,
and GF180MCU DRM 14.2 110 C continuous DC EM evaluator (`0.28 mA/cut`, `1.0 mA/um` M1-M4, `2.2 mA/um` M5).

Also emits `--rail-geometry-json` for `projects/programmable_transceiver_platform/tools/assurance/audit_dc_em.py`.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

import klayout.db as db

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
PROJ = REPO_ROOT / "projects/programmable_transceiver_platform"

sys.path.insert(0, str(HERE))
import mesh_em_solver as MES  # noqa: E402

MET_LAYERS = {"M1": 34, "M2": 36, "M3": 42, "M4": 46, "M5": 81}
VIA_LAYERS = {"V1": 35, "V2": 38, "V3": 40, "V4": 41}
FULL_METAL_NAME = {"M1": "Metal1", "M2": "Metal2", "M3": "Metal3", "M4": "Metal4", "M5": "Metal5"}
TOP_CELLS = ("pt_pdn", "pt_island_bar", "pt_direct_land", "pt_top_wiring")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def um_box(x0: float, y0: float, x1: float, y1: float) -> db.Box:
    return db.Box(int(round(x0 * 1000)), int(round(y0 * 1000)), int(round(x1 * 1000)), int(round(y1 * 1000)))


def get_inst_map(ly: db.Layout, run_dir: Path) -> dict[str, tuple[db.Cell, db.Trans]]:
    top = ly.cell("pt_chip_top")
    man = json.loads((run_dir / "chip/manifest.json").read_text())
    by_ct = {}
    for m in man["instances"]:
        if m["kind"] != "provider":
            by_ct[(m["cell"], m["trans"])] = m["name"]
    out = {}
    for inst in top.each_inst():
        k = (inst.cell.name, str(inst.trans))
        if k in by_ct:
            out[by_ct[k]] = (inst.cell, inst.trans)
    return out


def find_pin_ports(
    ly: db.Layout,
    inst_map: dict[str, tuple[db.Cell, db.Trans]],
    inst_name: str,
    pin_name: str,
    clip_radius_um: float = 45.0,
    point_terminal_at_label: bool = False,
) -> tuple[dict[str, db.Region], dict[str, db.Region], list[tuple[str, db.Box]]]:
    """Extract multi-layer port polygons connected to `inst_name.pin_name`."""
    cell, tr = inst_map[inst_name]
    pin_up = pin_name.upper()
    port_metals: dict[str, db.Region] = {}
    port_vias: dict[str, db.Region] = {}
    term_boxes: list[tuple[str, db.Box]] = []
    rad = int(round(clip_radius_um * 1000))

    label_seeds: list[tuple[str, db.Point]] = []
    for mname, gds_l in MET_LAYERS.items():
        for dt in (10, 0):
            li_lbl = ly.find_layer(gds_l, dt)
            if li_lbl is None:
                continue
            it = db.RecursiveShapeIterator(ly, cell, li_lbl)
            it.max_depth = 0
            while not it.at_end():
                sh = it.shape()
                if sh.is_text() and sh.text.string.upper() == pin_up:
                    label_seeds.append((mname, db.Point(sh.text.x, sh.text.y)))
                it.next()
    if not label_seeds:
        return port_metals, port_vias, term_boxes

    if inst_name.startswith("isw_"):
        clip_reg = db.Region(cell.bbox())
        p_layers = ("M4", "M5")
        pv_layers = ("V4",)
        v_adj = [("V4", "M4", "M5")]
    else:
        clip_reg = db.Region([db.Box(p.x - rad, p.y - rad, p.x + rad, p.y + rad) for _m, p in label_seeds]).merged()
        p_layers = ("M2", "M3", "M4", "M5")
        pv_layers = ("V2", "V3", "V4")
        v_adj = [("V2", "M2", "M3"), ("V3", "M3", "M4"), ("V4", "M4", "M5")]

    sub_ly = db.Layout()
    sub_ly.dbu = ly.dbu
    sc = sub_ly.create_cell("pin_clip")
    s_li = {}
    ft_src = ly.find_layer(75, 0)
    ft_cell = (db.Region(cell.begin_shapes_rec(ft_src)) & clip_reg).merged() if ft_src is not None else db.Region()
    for m in p_layers:
        s_li[m] = sub_ly.layer(MET_LAYERS[m], 0)
        li = ly.find_layer(MET_LAYERS[m], 0)
        if li is not None:
            r = (db.Region(cell.begin_shapes_rec(li)) & clip_reg).merged()
            if not r.is_empty():
                sc.shapes(s_li[m]).insert(r)
    for v in pv_layers:
        s_li[v] = sub_ly.layer(VIA_LAYERS[v], 0)
        li = ly.find_layer(VIA_LAYERS[v], 0)
        if li is not None:
            r = db.Region(cell.begin_shapes_rec(li)) & clip_reg
            if v == "V4" and not ft_cell.is_empty():
                r = r - ft_cell
            if not r.is_empty():
                sc.shapes(s_li[v]).insert(r)

    has_m1_seed = (not inst_name.startswith("isw_")) and any(m == "M1" for m, _p in label_seeds)
    if has_m1_seed:
        s_li["M1"] = sub_ly.layer(34, 0)
        s_li["V1"] = sub_ly.layer(35, 0)
        li1 = ly.find_layer(34, 0)
        liv1 = ly.find_layer(35, 0)
        if li1 is not None:
            sc.shapes(s_li["M1"]).insert((db.Region(cell.begin_shapes_rec(li1)) & clip_reg).merged())
        if liv1 is not None:
            sc.shapes(s_li["V1"]).insert(db.Region(cell.begin_shapes_rec(liv1)) & clip_reg)
        v_adj.insert(0, ("V1", "M1", "M2"))

    l2n = db.LayoutToNetlist(db.RecursiveShapeIterator(sub_ly, sc, []))
    lay = {k: l2n.make_layer(s_li[k], k) for k in s_li}
    for v, ma, mb in v_adj:
        for x in (ma, v, mb):
            l2n.connect(lay[x])
        l2n.connect(lay[ma], lay[v])
        l2n.connect(lay[v], lay[mb])
    l2n.extract_netlist()

    hit_nets = {}
    seed_pts: list[tuple[str, db.Point]] = []
    for m, p in label_seeds:
        if m in lay:
            nn = l2n.probe_net(lay[m], p)
            if nn is not None:
                hit_nets[nn.cluster_id] = nn
                seed_pts.append((m, tr * p))

    for nn in hit_nets.values():
        for m in ([*p_layers, "M1"] if has_m1_seed else p_layers):
            reg = l2n.shapes_of_net(nn, lay[m], True).transformed(tr)
            if not reg.is_empty():
                port_metals[m] = (port_metals.get(m, db.Region()) + reg).merged()
        for v in ([*pv_layers, "V1"] if has_m1_seed else pv_layers):
            reg = l2n.shapes_of_net(nn, lay[v], True).transformed(tr)
            if not reg.is_empty():
                port_vias[v] = port_vias.get(v, db.Region()) + reg

    if point_terminal_at_label:
        for m, dp in seed_pts:
            term_boxes.append((m, db.Box(dp.x - 200, dp.y - 200, dp.x + 200, dp.y + 200)))
    elif inst_name.startswith("isw_"):
        pm_isw = port_metals.get("M5", db.Region())
        isw_lay = "M5"
        if pm_isw.is_empty():
            pm_isw = port_metals.get("M4", db.Region())
            isw_lay = "M4"
        if not pm_isw.is_empty():
            for poly in pm_isw.merged().each():
                for t in poly.decompose_trapezoids(1):
                    tb_b = t.bbox()
                    if not tb_b.empty():
                        term_boxes.append((isw_lay, tb_b))
        else:
            for m, dp in seed_pts:
                term_boxes.append((m, db.Box(dp.x - 200, dp.y - 200, dp.x + 200, dp.y + 200)))
    elif inst_name == "pad_usb" and pin_up == "VDD" and not port_metals.get("M5", db.Region()).is_empty():
        for poly in port_metals["M5"].merged().each():
            for t in poly.decompose_trapezoids(1):
                tb_b = t.bbox()
                if not tb_b.empty():
                    term_boxes.append(("M5", tb_b))
    else:
        seen_tb: set[tuple[str, int, int, int, int]] = set()
        for m, dp in seed_pts:
            probe_b = db.Box(dp.x - 200, dp.y - 200, dp.x + 200, dp.y + 200)
            pm = port_metals.get(m, db.Region())
            hit_poly = pm.interacting(db.Region(probe_b))
            if not hit_poly.is_empty():
                for poly in hit_poly.merged().each():
                    for t in poly.decompose_trapezoids(1):
                        tb_b = t.bbox()
                        key = (m, tb_b.left, tb_b.bottom, tb_b.right, tb_b.top)
                        if key not in seen_tb and not tb_b.empty():
                            seen_tb.add(key)
                            term_boxes.append((m, tb_b))
            else:
                term_boxes.append((m, probe_b))

    return port_metals, port_vias, term_boxes


def extract_top_net_in_window(
    ly: db.Layout,
    win_box: db.Box,
    pin_ports: dict[str, tuple[dict[str, db.Region], dict[str, db.Region], list[tuple[str, db.Box]]]],
    include_pdn: bool = True,
) -> tuple[dict[str, db.Region], dict[str, db.Region]]:
    top = ly.cell("pt_chip_top")
    tmp_ly = db.Layout()
    tmp_ly.dbu = ly.dbu
    tc = tmp_ly.create_cell("net_win")

    t_li_m = {m: tmp_ly.layer(g, 0) for m, g in MET_LAYERS.items()}
    t_li_v = {v: tmp_ly.layer(g, 0) for v, g in VIA_LAYERS.items()}
    ft_src = ly.find_layer(75, 0)
    ft_reg = db.Region(top.begin_shapes_rec_touching(ft_src, win_box)).merged() if ft_src is not None else db.Region()

    cell_names = list(TOP_CELLS) if include_pdn else [c for c in TOP_CELLS if c != "pt_pdn"]
    for cname in cell_names:
        c = ly.cell(cname)
        if c is None:
            continue
        for m, g in MET_LAYERS.items():
            li = ly.find_layer(g, 0)
            if li is not None:
                reg = db.Region(c.begin_shapes_rec_touching(li, win_box)) & db.Region(win_box)
                if not reg.is_empty():
                    tc.shapes(t_li_m[m]).insert(reg)
        for v, g in VIA_LAYERS.items():
            li = ly.find_layer(g, 0)
            if li is not None:
                reg = db.Region(c.begin_shapes_rec_touching(li, win_box)) & db.Region(win_box)
                if v == "V4" and not ft_reg.is_empty():
                    reg = reg - ft_reg
                if not reg.is_empty():
                    tc.shapes(t_li_v[v]).insert(reg)

    for inst in top.each_inst():
        cn_up = inst.cell.name.upper()
        if (cn_up.startswith("VIA_") or inst.cell.name in ("pt_antdiode", "pt_antdiode_s")) and inst.bbox().overlaps(win_box):
            mlist = (("M2", 36),) if inst.cell.name.startswith("pt_antdiode") else tuple(MET_LAYERS.items())
            for m, g in mlist:
                li = ly.find_layer(g, 0)
                if li is not None:
                    reg = db.Region(inst.cell.begin_shapes_rec(li)).transformed(inst.trans) & db.Region(win_box)
                    tc.shapes(t_li_m[m]).insert(reg)
            if not inst.cell.name.startswith("pt_antdiode"):
                for v, g in VIA_LAYERS.items():
                    li = ly.find_layer(g, 0)
                    if li is not None:
                        reg = db.Region(inst.cell.begin_shapes_rec(li)).transformed(inst.trans) & db.Region(win_box)
                        tc.shapes(t_li_v[v]).insert(reg)

    for _pname, (pregs, pvias, _tboxes) in pin_ports.items():
        for m, reg in pregs.items():
            tc.shapes(t_li_m[m]).insert(reg & db.Region(win_box))
        for v, reg in pvias.items():
            tc.shapes(t_li_v[v]).insert(reg & db.Region(win_box))

    l2n = db.LayoutToNetlist(db.RecursiveShapeIterator(tmp_ly, tc, []))
    l2n.threads = 2
    lay = {m: l2n.make_layer(t_li_m[m], m) for m in MET_LAYERS}
    for v in VIA_LAYERS:
        lay[v] = l2n.make_layer(t_li_v[v], v)
    for v, (ma, mb) in MES.ADJ_VIA.items():
        for x in (ma, v, mb):
            l2n.connect(lay[x])
        l2n.connect(lay[ma], lay[v])
        l2n.connect(lay[v], lay[mb])
    l2n.extract_netlist()

    hit_nets = {}
    for _pname, (_pregs, _pvias, tboxes) in pin_ports.items():
        for m, b in tboxes:
            n = l2n.probe_net(lay[m], b.center())
            if n is not None:
                hit_nets[n.cluster_id] = n

    metals_out = {m: db.Region() for m in MET_LAYERS}
    vias_out = {v: db.Region() for v in VIA_LAYERS}
    for n in hit_nets.values():
        for m in MET_LAYERS:
            metals_out[m] += l2n.shapes_of_net(n, lay[m], True)
        for v in VIA_LAYERS:
            vias_out[v] += l2n.shapes_of_net(n, lay[v], True)
    for m in MET_LAYERS:
        metals_out[m].merge()
    return metals_out, vias_out


def evaluate_rf_run(run_dir: Path) -> dict[str, Any]:
    gds = run_dir / "chip/pt_chip_top.gds"
    ly = db.Layout()
    ly.read(str(gds))
    inst_map = get_inst_map(ly, run_dir)
    pc = json.loads((PROJ / "integration/chips/rf/pin_currents.json").read_text())["rows"]
    by_net = collections.defaultdict(list)
    for r in pc:
        if r["kind"] == "supply":
            by_net[r["net"]].append(r)

    out: dict[str, Any] = {"gds_sha256": sha256_file(gds)}

    # 1. RAIL_rf_rx
    rx_win = um_box(600, 900, 2250, 3100)
    rx_ports, rx_terms = {}, {}
    for r in by_net["RAIL_rf_rx"]:
        kp = f"{r['inst']}.{r['pin']}"
        if r["inst"] in inst_map:
            rad_kp = 450.0 if kp == "lna.VDD" else (60.0 if r["inst"].startswith("isw_") else 45.0)
            pr, pv, tb = find_pin_ports(ly, inst_map, r["inst"], r["pin"], rad_kp)
            if tb:
                rx_ports[kp] = (pr, pv, tb)
                rx_terms[kp] = tb
    m_rx, v_rx = extract_top_net_in_window(ly, rx_win, rx_ports, include_pdn=True)
    rx_loads = {
        f"{r['inst']}.{r['pin']}": r["avg_ma"]
        for r in by_net["RAIL_rf_rx"]
        if r["pin"] != "VISL" and f"{r['inst']}.{r['pin']}" in rx_terms
    }
    rx_loads_55 = dict(rx_loads)
    for km in ("rxmix_i.VDD", "rxmix_q.VDD"):
        if km in rx_loads_55:
            rx_loads_55[km] = max(rx_loads_55[km], 5.5)
    mesh_rx = MES.build_net_mesh(m_rx, v_rx, rx_terms, max_step_dbu=4000)
    out["RAIL_rf_rx"] = {
        "loads_nominal_mA": rx_loads,
        "loads_rated_5p5mA_mix_mA": rx_loads_55,
        "tlef": MES.solve_resistance_and_em(mesh_rx, ["isw_rf_rx.VISL"], rx_loads, "tlef"),
        "hot_110C": MES.solve_resistance_and_em(mesh_rx, ["isw_rf_rx.VISL"], rx_loads, "hot_110C"),
        "tlef_5p5mA_mix": MES.solve_resistance_and_em(mesh_rx, ["isw_rf_rx.VISL"], rx_loads_55, "tlef"),
    }

    # 2. 4 VSS ground straps
    pdn = ly.cell("pt_pdn")
    pc_map = {f"{r['inst']}.{r['pin']}": r["avg_ma"] for r in pc if r["kind"] == "supply"}
    vss_specs = [
        ("rxmix_i.VSS", "VSS__HK235", 5.5),
        ("rxmix_q.VSS", "VSS__HK236", 5.5),
        ("bbfilter_i.VSS", "VSS__HK237", 6.384),
        ("bbfilter_q.VSS", "VSS__HK238", 6.384),
    ]
    out["VSS_straps"] = {}
    for kp, hk_name, fb_ma in vss_specs:
        cur_ma = max(fb_ma, pc_map.get(kp, 0.0))
        i, p = kp.split(".")
        pr, pv, tb = find_pin_ports(ly, inst_map, i, p, 25.0)
        vwin = tb[0][1].enlarged(550_000, 550_000)
        pdict = {kp: (pr, pv, tb)}
        m_hook, _ = extract_top_net_in_window(ly, vwin, pdict, include_pdn=False)
        m_full, v_full = extract_top_net_in_window(ly, vwin, pdict, include_pdn=True)
        hzone = (m_hook["M1"] + m_hook["M2"] + m_hook["M3"] + m_hook["M4"] + m_hook["M5"]).sized(8_000).merged()
        mv = {m: (reg & hzone).merged() for m, reg in m_full.items()}
        vv = {v: (reg & hzone) for v, reg in v_full.items()}
        sboxes = []
        for m in ("M4", "M5", "M3", "M2"):
            li = ly.find_layer(MET_LAYERS[m], 0)
            pvss = (db.Region(pdn.begin_shapes_rec_touching(li, vwin)) & mv[m]).merged()
            for poly in pvss.each():
                for t in poly.decompose_trapezoids(1):
                    sboxes.append((m, t.bbox()))
        mesh_v = MES.build_net_mesh(mv, vv, {kp: tb, "PDN_VSS": sboxes}, max_step_dbu=2000)
        out["VSS_straps"][kp] = {
            "hook_net": hk_name,
            "rated_mA": cur_ma,
            "tlef": MES.solve_resistance_and_em(mesh_v, ["PDN_VSS"], {kp: cur_ma}, "tlef"),
            "hot_110C": MES.solve_resistance_and_em(mesh_v, ["PDN_VSS"], {kp: cur_ma}, "hot_110C"),
        }

    # 3. RAIL_rf_tx
    tx_win = um_box(350, 2550, 1350, 4450)
    tx_ports, tx_terms = {}, {}
    for r in by_net["RAIL_rf_tx"]:
        kp = f"{r['inst']}.{r['pin']}"
        if r["inst"] in inst_map:
            rad_tx = (
                600.0
                if kp == "rfdriver.VDD"
                else (300.0 if kp == "lo_txbuf.VDD" else (110.0 if r["inst"].startswith("isw_") else 45.0))
            )
            pr, pv, tb = find_pin_ports(ly, inst_map, r["inst"], r["pin"], rad_tx)
            if tb:
                tx_ports[kp] = (pr, pv, tb)
                tx_terms[kp] = tb
    m_tx, v_tx = extract_top_net_in_window(ly, tx_win, tx_ports, include_pdn=True)
    tx_loads = {
        f"{r['inst']}.{r['pin']}": r["avg_ma"]
        for r in by_net["RAIL_rf_tx"]
        if r["pin"] != "VISL" and f"{r['inst']}.{r['pin']}" in tx_terms
    }
    mesh_tx = MES.build_net_mesh(m_tx, v_tx, tx_terms, max_step_dbu=4000)
    out["RAIL_rf_tx"] = {
        "loads_mA": tx_loads,
        "tlef": MES.solve_resistance_and_em(mesh_tx, ["isw_rf_tx.VISL", "isw_rf_tx_b.VISL"], tx_loads, "tlef"),
        "hot_110C": MES.solve_resistance_and_em(mesh_tx, ["isw_rf_tx.VISL", "isw_rf_tx_b.VISL"], tx_loads, "hot_110C"),
    }
    return out


def evaluate_wired_run(run_dir: Path) -> dict[str, Any]:
    gds = run_dir / "chip/pt_chip_top.gds"
    ly = db.Layout()
    ly.read(str(gds))
    inst_map = get_inst_map(ly, run_dir)
    pc = json.loads((PROJ / "integration/chips/wired/pin_currents.json").read_text())["rows"]
    by_net = collections.defaultdict(list)
    for r in pc:
        if r["kind"] == "supply":
            by_net[r["net"]].append(r)

    out: dict[str, Any] = {"gds_sha256": sha256_file(gds)}

    # 1. RAIL_wired_tx
    w_win = um_box(800, 1650, 3600, 4300)
    w_ports, w_terms = {}, {}
    for r in by_net["RAIL_wired_tx"]:
        kp = f"{r['inst']}.{r['pin']}"
        if r["inst"] in inst_map:
            rad_kp = 150.0 if (r["inst"].startswith("isw_") or r["inst"] == "pad_usb") else 50.0
            pr, pv, tb = find_pin_ports(ly, inst_map, r["inst"], r["pin"], rad_kp)
            if tb:
                w_ports[kp] = (pr, pv, tb)
                w_terms[kp] = tb
    mw, vw = extract_top_net_in_window(ly, w_win, w_ports, include_pdn=True)
    w_loads = {
        f"{r['inst']}.{r['pin']}": r["avg_ma"]
        for r in by_net["RAIL_wired_tx"]
        if r["pin"] != "VISL" and f"{r['inst']}.{r['pin']}" in w_terms
    }
    mesh_w = MES.build_net_mesh(mw, vw, w_terms, max_step_dbu=5000)
    out["RAIL_wired_tx"] = {
        "loads_mA": w_loads,
        "tlef": MES.solve_resistance_and_em(mesh_w, ["isw_wired_tx_a.VISL", "isw_wired_tx_b.VISL"], w_loads, "tlef"),
        "hot_110C": MES.solve_resistance_and_em(mesh_w, ["isw_wired_tx_a.VISL", "isw_wired_tx_b.VISL"], w_loads, "hot_110C"),
    }

    # 2. VREG_TX
    pr_vs, pv_vs, tb_vs = find_pin_ports(ly, inst_map, "pll_vreg2", "VOUT_TX", 40.0)
    pr_vd, pv_vd, tb_vd = find_pin_ports(ly, inst_map, "pll_tx", "VDD", 40.0)
    vr_ports = {"pll_vreg2.VOUT_TX": (pr_vs, pv_vs, tb_vs), "pll_tx.VDD": (pr_vd, pv_vd, tb_vd)}
    m_vr, v_vr = extract_top_net_in_window(ly, um_box(1000, 1750, 2300, 2300), vr_ports, include_pdn=True)
    mesh_vr = MES.build_net_mesh(m_vr, v_vr, {"pll_vreg2.VOUT_TX": tb_vs, "pll_tx.VDD": tb_vd}, max_step_dbu=4000)
    out["VREG_TX"] = {
        "loads_mA": {"pll_tx.VDD": 12.24},
        "tlef": MES.solve_resistance_and_em(mesh_vr, ["pll_vreg2.VOUT_TX"], {"pll_tx.VDD": 12.24}, "tlef"),
        "hot_110C": MES.solve_resistance_and_em(mesh_vr, ["pll_vreg2.VOUT_TX"], {"pll_tx.VDD": 12.24}, "hot_110C"),
    }

    # 3. WTX-08 differential pre-drive trunks (both port-polygon and macro-label-boundary probes)
    sig_win = um_box(2100, 2450, 3350, 3050)
    out["WTX08_diff_trunks"] = {}
    for sig, wpin, ppin in (
        ("TX_MAIN_P", "MAIN_P", "MAIN_P"),
        ("TX_MAIN_N", "MAIN_N", "MAIN_N"),
        ("TX_POST_P", "POST_P", "POST_P"),
        ("TX_POST_N", "POST_N", "POST_N"),
    ):
        pr_w, pv_w, tb_w = find_pin_ports(ly, inst_map, "wiredtx", wpin, 25.0, point_terminal_at_label=False)
        pr_p, pv_p, tb_p = find_pin_ports(ly, inst_map, "pad_wire_tx", ppin, 15.0, point_terminal_at_label=False)
        _, _, tb_w_lbl = find_pin_ports(ly, inst_map, "wiredtx", wpin, 25.0, point_terminal_at_label=True)
        _, _, tb_p_lbl = find_pin_ports(ly, inst_map, "pad_wire_tx", ppin, 15.0, point_terminal_at_label=True)
        ports_s = {f"wiredtx.{wpin}": (pr_w, pv_w, tb_w), f"pad_wire_tx.{ppin}": (pr_p, pv_p, tb_p)}
        ms, vs = extract_top_net_in_window(ly, sig_win, ports_s, include_pdn=False)
        mesh_port = MES.build_net_mesh(ms, vs, {f"wiredtx.{wpin}": tb_w, f"pad_wire_tx.{ppin}": tb_p}, max_step_dbu=2000)
        mesh_lbl = MES.build_net_mesh(ms, vs, {f"wiredtx.{wpin}": tb_w_lbl, f"pad_wire_tx.{ppin}": tb_p_lbl}, max_step_dbu=2000)
        out["WTX08_diff_trunks"][sig] = {
            "port_tlef": MES.solve_resistance_and_em(mesh_port, [f"wiredtx.{wpin}"], {f"pad_wire_tx.{ppin}": 2.0}, "tlef"),
            "port_hot_110C": MES.solve_resistance_and_em(mesh_port, [f"wiredtx.{wpin}"], {f"pad_wire_tx.{ppin}": 2.0}, "hot_110C"),
            "pin_label_tlef_r_ohm": MES.solve_resistance_and_em(mesh_lbl, [f"wiredtx.{wpin}"], {f"pad_wire_tx.{ppin}": 2.0}, "tlef")["pairwise_r_ohm"][f"pad_wire_tx.{ppin}"],
            "pin_label_hot_110C_r_ohm": MES.solve_resistance_and_em(mesh_lbl, [f"wiredtx.{wpin}"], {f"pad_wire_tx.{ppin}": 2.0}, "hot_110C")["pairwise_r_ohm"][f"pad_wire_tx.{ppin}"],
        }
    d = out["WTX08_diff_trunks"]
    out["WTX08_skew_summary_ohm"] = {
        "MAIN_port_tlef_skew_ohm": round(abs(d["TX_MAIN_P"]["port_tlef"]["pairwise_r_ohm"]["pad_wire_tx.MAIN_P"] - d["TX_MAIN_N"]["port_tlef"]["pairwise_r_ohm"]["pad_wire_tx.MAIN_N"]), 4),
        "MAIN_port_hot_110C_skew_ohm": round(abs(d["TX_MAIN_P"]["port_hot_110C"]["pairwise_r_ohm"]["pad_wire_tx.MAIN_P"] - d["TX_MAIN_N"]["port_hot_110C"]["pairwise_r_ohm"]["pad_wire_tx.MAIN_N"]), 4),
        "POST_port_tlef_skew_ohm": round(abs(d["TX_POST_P"]["port_tlef"]["pairwise_r_ohm"]["pad_wire_tx.POST_P"] - d["TX_POST_N"]["port_tlef"]["pairwise_r_ohm"]["pad_wire_tx.POST_N"]), 4),
        "POST_port_hot_110C_skew_ohm": round(abs(d["TX_POST_P"]["port_hot_110C"]["pairwise_r_ohm"]["pad_wire_tx.POST_P"] - d["TX_POST_N"]["port_hot_110C"]["pairwise_r_ohm"]["pad_wire_tx.POST_N"]), 4),
        "MAIN_pin_label_tlef_skew_ohm": round(abs(d["TX_MAIN_P"]["pin_label_tlef_r_ohm"] - d["TX_MAIN_N"]["pin_label_tlef_r_ohm"]), 4),
        "POST_pin_label_tlef_skew_ohm": round(abs(d["TX_POST_P"]["pin_label_tlef_r_ohm"] - d["TX_POST_N"]["pin_label_tlef_r_ohm"]), 4),
    }
    return out


def build_rail_geometry_rows(chip: str, v14_eval: dict[str, Any]) -> list[dict[str, Any]]:
    """Build worst-cross-section rail geometry segments for `audit_dc_em.py --rail-geometry`."""
    rows: list[dict[str, Any]] = []
    nets = ("RAIL_rf_rx", "RAIL_rf_tx") if chip == "rf" else ("RAIL_wired_tx", "VREG_TX")
    for net in nets:
        wm = v14_eval[net]["tlef"]["worst_metal_by_layer"]
        for mshort, rec in sorted(wm.items()):
            rows.append(
                {
                    "net": net,
                    "layer": FULL_METAL_NAME[mshort],
                    "width_um": rec["width_um"],
                    "current_ma": rec["current_mA"],
                    "where": f"{rec['cut_dir']}={rec['coord_um']} um, span={rec['span_um']} um (2D mesh worst {mshort} cross-section)",
                }
            )
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--chip", required=True, choices=["rf", "wired"])
    ap.add_argument("--baseline-run-dir", required=True, type=Path)
    ap.add_argument("--v14-run-dir", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--rail-geometry-json", type=Path, default=None)
    args = ap.parse_args(argv)

    t0 = time.time()
    fn = evaluate_rf_run if args.chip == "rf" else evaluate_wired_run
    base_res = fn(args.baseline_run_dir)
    v14_res = fn(args.v14_run_dir)
    rail_geom = build_rail_geometry_rows(args.chip, v14_res)

    if args.rail_geometry_json is not None:
        args.rail_geometry_json.parent.mkdir(parents=True, exist_ok=True)
        args.rail_geometry_json.write_text(json.dumps(rail_geom, indent=2) + "\n")

    doc = {
        "tool": "verify_v14_resistance_and_em.py",
        "chip": f"pt_{args.chip}-v14",
        "drm_14_2_110C_unidirectional_limits": MES.EM_110C,
        "corners": MES.CORNERS,
        "baseline": base_res,
        "v14": v14_res,
        "v14_rail_geometry_for_audit_dc_em": rail_geom,
        "elapsed_s": round(time.time() - t0, 2),
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(doc, indent=2) + "\n")
    print(f"Wrote {args.out_json} in {doc['elapsed_s']}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
