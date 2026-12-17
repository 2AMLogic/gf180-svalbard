#!/usr/bin/env python3
"""Exact 2D multi-layer finite-volume resistive mesh & 110 C DRM 14.2 DC EM solver on KLayout Regions."""
from __future__ import annotations

import bisect
import math
from typing import Any

import klayout.db as db
import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

# Corners:
# 1. tlef: project route_rc_gate / k2_hookir standard (gf180mcu tech LEF: M1-4 0.09, M5 0.06 ohm/sq, Via 4.5 ohm/cut)
# 2. hot_110C: worst-case 110 C hot corner (~1.34x TCR + max process thickness: M1-4 0.135, M5 0.085 ohm/sq, Via 7.5 ohm/cut)
CORNERS = {
    "tlef": {
        "rsh": {"M1": 0.090, "M2": 0.090, "M3": 0.090, "M4": 0.090, "M5": 0.060},
        "rcut": {"V1": 4.5, "V2": 4.5, "V3": 4.5, "V4": 4.5},
    },
    "hot_110C": {
        "rsh": {"M1": 0.135, "M2": 0.135, "M3": 0.135, "M4": 0.135, "M5": 0.085},
        "rcut": {"V1": 7.5, "V2": 7.5, "V3": 7.5, "V4": 7.5},
    },
}

# GF180MCU DRM Section 14.2 Table 14.3 & 14.4 unidirectional continuous DC EM limits @ 110 C (T0.1 > 100k h)
EM_110C = {
    "mA_per_um": {"M1": 1.0, "M2": 1.0, "M3": 1.0, "M4": 1.0, "M5": 2.2},
    "mA_per_cut": {"V1": 0.28, "V2": 0.28, "V3": 0.28, "V4": 0.28},
}

ADJ_VIA = {
    "V1": ("M1", "M2"),
    "V2": ("M2", "M3"),
    "V3": ("M3", "M4"),
    "V4": ("M4", "M5"),
}


def _subdivide_axis(coords_dbu: set[int], max_step_dbu: int = 3000, min_gap_dbu: int = 40) -> np.ndarray:
    """Sort axis coordinates in DBU (1 nm), coalesce < min_gap_dbu numerical slivers, and subdivide spans > max_step_dbu."""
    raw = sorted(coords_dbu)
    if len(raw) < 2:
        return np.array(raw, dtype=np.int64)
    cleaned = [raw[0]]
    for x in raw[1:]:
        if x - cleaned[-1] >= min_gap_dbu:
            cleaned.append(x)
    out = [cleaned[0]]
    for a, b in zip(cleaned[:-1], cleaned[1:]):
        span = b - a
        if span > max_step_dbu:
            n = int(math.ceil(span / max_step_dbu))
            for k in range(1, n):
                out.append(a + (span * k) // n)
        out.append(b)
    return np.array(out, dtype=np.int64)


def build_net_mesh(
    metals: dict[str, db.Region],
    vias: dict[str, db.Region],
    terminals: dict[str, list[tuple[str, db.Box]]],
    max_step_dbu: int = 3000,
) -> dict[str, Any]:
    """Discretize multi-layer KLayout Regions + via cuts + terminal boxes into a 2D finite-volume graph."""
    xs_set: set[int] = set()
    ys_set: set[int] = set()

    trap_by_layer: dict[str, list[db.Box]] = {}
    for m, reg in metals.items():
        rm = reg.merged()
        boxes: list[db.Box] = []
        for poly in rm.each():
            for tr in poly.decompose_trapezoids(1):
                b = tr.bbox()
                if not b.empty() and b.width() > 0 and b.height() > 0:
                    boxes.append(b)
                    xs_set.add(b.left)
                    xs_set.add(b.right)
                    ys_set.add(b.bottom)
                    ys_set.add(b.top)
        trap_by_layer[m] = boxes

    term_xs: set[int] = set()
    term_ys: set[int] = set()
    for tboxes in terminals.values():
        for _m, b in tboxes:
            xs_set.update((b.left, b.right))
            ys_set.update((b.bottom, b.top))
            term_xs.update((b.left, b.right))
            term_ys.update((b.bottom, b.top))

    for reg in metals.values():
        for poly in reg.merged().each():
            pb = poly.bbox()
            if pb.width() <= 1800:
                term_xs.update((pb.left, pb.right))
            if pb.height() <= 1800:
                term_ys.update((pb.bottom, pb.top))

    def _thin_dense_coords(cset: set[int], must_keep: set[int], target_max: int = 1100) -> set[int]:
        if len(cset) <= target_max:
            return cset
        s = sorted(cset)
        span = max(1, s[-1] - s[0])
        min_gap = min(700, max(300, span // target_max))
        mk = set()
        last_m = -10**12
        for x in sorted(must_keep):
            if x - last_m >= 180:
                mk.add(x)
                last_m = x
        out = set(mk)
        out.add(s[0])
        out.add(s[-1])
        last = s[0]
        for x in s:
            if x in out:
                last = x
            elif x - last >= min_gap:
                out.add(x)
                last = x
        return out

    xs_set = _thin_dense_coords(xs_set, term_xs, 1100)
    ys_set = _thin_dense_coords(ys_set, term_ys, 1100)

    if len(xs_set) * len(ys_set) > 120_000:
        max_step_dbu = max(max_step_dbu, 8000)
    xs = _subdivide_axis(xs_set, max_step_dbu=max_step_dbu)
    ys = _subdivide_axis(ys_set, max_step_dbu=max_step_dbu)
    nx = len(xs) - 1
    ny = len(ys) - 1
    assert nx > 0 and ny > 0, "Empty net geometry in build_net_mesh"

    dx_um = (xs[1:] - xs[:-1]).astype(np.float64) * 1e-3
    dy_um = (ys[1:] - ys[:-1]).astype(np.float64) * 1e-3

    node_id_grid: dict[str, np.ndarray] = {}
    node_meta: list[tuple[str, int, int]] = []

    for m, boxes in trap_by_layer.items():
        if not boxes:
            node_id_grid[m] = np.full((nx, ny), -1, dtype=np.int32)
            continue
        occ = np.zeros((nx, ny), dtype=bool)
        for b in boxes:
            ix0 = max(0, bisect.bisect_right(xs, b.left + 1) - 1)
            ix1 = min(nx, max(ix0 + 1, bisect.bisect_left(xs, b.right - 1)))
            iy0 = max(0, bisect.bisect_right(ys, b.bottom + 1) - 1)
            iy1 = min(ny, max(iy0 + 1, bisect.bisect_left(ys, b.top - 1)))
            cx = (xs[ix0:ix1] + xs[ix0 + 1:ix1 + 1]) // 2
            cy = (ys[iy0:iy1] + ys[iy0 + 1:iy1 + 1]) // 2
            mx = (cx >= b.left) & (cx <= b.right)
            my = (cy >= b.bottom) & (cy <= b.top)
            if np.any(mx) and np.any(my):
                occ[ix0:ix1, iy0:iy1] |= np.outer(mx, my)
        grid = np.full((nx, ny), -1, dtype=np.int32)
        idxs = np.argwhere(occ)
        base = len(node_meta)
        for k, (ix, iy) in enumerate(idxs):
            grid[ix, iy] = base + k
            node_meta.append((m, int(ix), int(iy)))
        node_id_grid[m] = grid

    metal_edges: list[tuple[int, int, str, str, float, float]] = []
    for m, grid in node_id_grid.items():
        if grid.size == 0:
            continue
        u_x = grid[:-1, :]
        v_x = grid[1:, :]
        mask_x = (u_x >= 0) & (v_x >= 0)
        for ix, iy in np.argwhere(mask_x):
            L_um = 0.5 * (dx_um[ix] + dx_um[ix + 1])
            W_um = dy_um[iy]
            metal_edges.append((int(u_x[ix, iy]), int(v_x[ix, iy]), m, "X", float(L_um), float(W_um)))
        u_y = grid[:, :-1]
        v_y = grid[:, 1:]
        mask_y = (u_y >= 0) & (v_y >= 0)
        for ix, iy in np.argwhere(mask_y):
            L_um = 0.5 * (dy_um[iy] + dy_um[iy + 1])
            W_um = dx_um[ix]
            metal_edges.append((int(u_y[ix, iy]), int(v_y[ix, iy]), m, "Y", float(L_um), float(W_um)))

    via_edges: list[tuple[int, int, str, int, float, float]] = []
    for vname, (ma, mb) in ADJ_VIA.items():
        vreg = vias.get(vname)
        if vreg is None or vreg.is_empty():
            continue
        ga = node_id_grid.get(ma)
        gb = node_id_grid.get(mb)
        if ga is None or gb is None:
            continue
        vm = vreg.merged()
        for poly in vm.each():
            b = poly.bbox()
            cx_dbu = b.center().x
            cy_dbu = b.center().y
            ix = bisect.bisect_right(xs, cx_dbu) - 1
            iy = bisect.bisect_right(ys, cy_dbu) - 1
            if 0 <= ix < nx and 0 <= iy < ny:
                ua = int(ga[ix, iy])
                ub = int(gb[ix, iy])
                if ua >= 0 and ub >= 0:
                    ncuts = max(1, int(round(poly.area() / (260.0 * 260.0))))
                    via_edges.append((ua, ub, vname, ncuts, cx_dbu * 1e-3, cy_dbu * 1e-3))

    term_nodes: dict[str, list[int]] = {}
    for tname, tboxes in terminals.items():
        tn: set[int] = set()
        for m, b in tboxes:
            grid = node_id_grid.get(m)
            if grid is None:
                continue
            bx = b.enlarged(20, 20) if (b.width() < 40 or b.height() < 40) else b
            ix0 = max(0, bisect.bisect_right(xs, bx.left) - 1)
            ix1 = min(nx, max(ix0 + 1, bisect.bisect_left(xs, bx.right) + 1))
            iy0 = max(0, bisect.bisect_right(ys, bx.bottom) - 1)
            iy1 = min(ny, max(iy0 + 1, bisect.bisect_left(ys, bx.top) + 1))
            for ix in range(ix0, ix1):
                for iy in range(iy0, iy1):
                    nid = int(grid[ix, iy])
                    if nid >= 0:
                        cell_box = db.Box(int(xs[ix]), int(ys[iy]), int(xs[ix + 1]), int(ys[iy + 1]))
                        if cell_box.overlaps(bx) or cell_box.touches(bx):
                            tn.add(nid)
        term_nodes[tname] = sorted(tn)

    return {
        "xs": xs,
        "ys": ys,
        "dx_um": dx_um,
        "dy_um": dy_um,
        "node_id_grid": node_id_grid,
        "node_meta": node_meta,
        "n_nodes": len(node_meta),
        "metal_edges": metal_edges,
        "via_edges": via_edges,
        "term_nodes": term_nodes,
    }


def solve_resistance_and_em(
    mesh: dict[str, Any],
    source_terms: list[str],
    load_currents_mA: dict[str, float],
    corner: str = "tlef",
) -> dict[str, Any]:
    """Solve pairwise R_eff(sources -> each load) and simultaneous full-load IR drop + 110 C EM utilization."""
    c = CORNERS[corner]
    rsh = c["rsh"]
    rcut = c["rcut"]
    N = mesh["n_nodes"]

    rows_i: list[int] = []
    cols_j: list[int] = []
    vals_g: list[float] = []

    for u, v, m, _d, L_um, W_um in mesh["metal_edges"]:
        r = max(rsh[m] * L_um / max(W_um, 1e-3), 1e-6)
        g = 1.0 / r
        rows_i.extend((u, v, u, v))
        cols_j.extend((u, v, v, u))
        vals_g.extend((g, g, -g, -g))

    for u, v, vname, ncuts, _cx, _cy in mesh["via_edges"]:
        r = rcut[vname] / ncuts
        g = 1.0 / r
        rows_i.extend((u, v, u, v))
        cols_j.extend((u, v, v, u))
        vals_g.extend((g, g, -g, -g))

    G_base = sp.csc_matrix((vals_g, (rows_i, cols_j)), shape=(N, N))

    src_nodes: set[int] = set()
    for st in source_terms:
        src_nodes.update(mesh["term_nodes"].get(st, []))
    assert src_nodes, f"No source nodes found for {source_terms}; available: { {k: len(v) for k, v in mesh['term_nodes'].items()} }"

    adj = G_base.tocsr()
    visited = set(src_nodes)
    queue = list(src_nodes)
    while queue:
        curr = queue.pop()
        start, end = adj.indptr[curr], adj.indptr[curr + 1]
        for nb in adj.indices[start:end]:
            nb_i = int(nb)
            if nb_i not in visited:
                visited.add(nb_i)
                queue.append(nb_i)

    fixed = (set(range(N)) - visited) | src_nodes
    free_list = sorted(visited - src_nodes)
    if not free_list:
        def solve_vec(_rhs: np.ndarray) -> np.ndarray:
            return np.zeros(N, dtype=np.float64)
    else:
        g2f = np.full(N, -1, dtype=np.int32)
        for idx_f, nid in enumerate(free_list):
            g2f[nid] = idx_f
        NF = len(free_list)
        arr_r = np.asarray(rows_i, dtype=np.int32)
        arr_c = np.asarray(cols_j, dtype=np.int32)
        arr_v = np.asarray(vals_g, dtype=np.float64)
        fr = g2f[arr_r]
        fc = g2f[arr_c]
        keep = (fr >= 0) & (fc >= 0)
        G_free = sp.csc_matrix((arr_v[keep], (fr[keep], fc[keep])), shape=(NF, NF))
        lu_free = spla.factorized(G_free)

        def solve_vec(rhs: np.ndarray) -> np.ndarray:
            out = np.zeros(N, dtype=np.float64)
            b_f = rhs[free_list]
            if not np.any(b_f):
                return out
            out[free_list] = lu_free(b_f)
            return out

    pairwise_r_ohm: dict[str, float | None] = {}
    for lterm in load_currents_mA:
        lnodes = [n for n in mesh["term_nodes"].get(lterm, []) if n in visited]
        if not lnodes:
            pairwise_r_ohm[lterm] = None
            continue
        if any(n in src_nodes for n in lnodes):
            pairwise_r_ohm[lterm] = 0.0
            continue
        rhs = np.zeros(N, dtype=np.float64)
        w_each = 1.0 / len(lnodes)
        for ln in lnodes:
            rhs[ln] += w_each
        sol = solve_vec(rhs)
        pairwise_r_ohm[lterm] = float(np.mean(sol[lnodes]))

    k_loads = [lt for lt, cur in load_currents_mA.items() if cur > 0 and any(n in visited for n in mesh["term_nodes"].get(lt, []))]
    rhs_sim = np.zeros(N, dtype=np.float64)
    for lt in k_loads:
        lnodes = [n for n in mesh["term_nodes"][lt] if n in visited and n not in fixed]
        if lnodes:
            w_each = float(load_currents_mA[lt]) / len(lnodes)
            for ln in lnodes:
                rhs_sim[ln] += w_each

    V_mV = solve_vec(rhs_sim)
    pin_drop_mV: dict[str, float | None] = {}
    for lt in load_currents_mA:
        lnodes = [n for n in mesh["term_nodes"].get(lt, []) if n in visited]
        if any(n in src_nodes for n in lnodes):
            pin_drop_mV[lt] = 0.0
        elif lnodes:
            pin_drop_mV[lt] = float(np.mean(V_mV[lnodes]))
        else:
            pin_drop_mV[lt] = None

    worst_via_by_layer: dict[str, dict[str, Any]] = {}
    max_via_util = 0.0
    for u, v, vname, ncuts, cx_um, cy_um in mesh["via_edges"]:
        if u not in visited or v not in visited:
            continue
        r = rcut[vname] / ncuts
        i_total_mA = abs(float(V_mV[u] - V_mV[v])) / r
        i_per_cut_mA = i_total_mA / ncuts
        lim_cut = EM_110C["mA_per_cut"][vname]
        util = i_per_cut_mA / lim_cut
        if util > max_via_util:
            max_via_util = util
        prev = worst_via_by_layer.get(vname)
        if prev is None or util > prev["utilization_110C"]:
            worst_via_by_layer[vname] = {
                "via": vname,
                "at_um": [round(cx_um, 3), round(cy_um, 3)],
                "ncuts": ncuts,
                "i_per_cut_mA": round(i_per_cut_mA, 4),
                "limit_mA_per_cut": lim_cut,
                "utilization_110C": round(util, 4),
            }

    worst_metal_by_layer: dict[str, dict[str, Any]] = {}
    max_metal_util = 0.0
    xs = mesh["xs"]
    ys = mesh["ys"]
    dx_um = mesh["dx_um"]
    dy_um = mesh["dy_um"]

    for m, grid in mesh["node_id_grid"].items():
        if grid.size == 0:
            continue
        lim_j = EM_110C["mA_per_um"][m]
        nx, ny = grid.shape
        for ix in range(nx - 1):
            L_um = 0.5 * (dx_um[ix] + dx_um[ix + 1])
            r_unit = rsh[m] * L_um
            iy = 0
            while iy < ny:
                u = int(grid[ix, iy])
                v = int(grid[ix + 1, iy])
                if u < 0 or v < 0 or u not in visited or v not in visited:
                    iy += 1
                    continue
                iy_start = iy
                i_sum = 0.0
                w_sum = 0.0
                while iy < ny:
                    u = int(grid[ix, iy])
                    v = int(grid[ix + 1, iy])
                    if u < 0 or v < 0 or u not in visited or v not in visited:
                        break
                    w = float(dy_um[iy])
                    r = max(r_unit / max(w, 1e-3), 1e-6)
                    i_sum += float(V_mV[u] - V_mV[v]) / r
                    w_sum += w
                    iy += 1
                j_mA_per_um = abs(i_sum) / max(w_sum, 1e-3)
                util = j_mA_per_um / lim_j
                if util > max_metal_util:
                    max_metal_util = util
                prev = worst_metal_by_layer.get(m)
                if prev is None or util > prev["utilization_110C"]:
                    worst_metal_by_layer[m] = {
                        "layer": m,
                        "cut_dir": "X",
                        "coord_um": round(float(xs[ix + 1]) * 1e-3, 3),
                        "span_um": [round(float(ys[iy_start]) * 1e-3, 3), round(float(ys[iy]) * 1e-3, 3)],
                        "width_um": round(float(w_sum), 3),
                        "current_mA": round(float(abs(i_sum)), 3),
                        "j_mA_per_um": round(float(j_mA_per_um), 4),
                        "limit_mA_per_um": float(lim_j),
                        "utilization_110C": round(float(util), 4),
                    }
        for iy in range(ny - 1):
            L_um = 0.5 * (dy_um[iy] + dy_um[iy + 1])
            r_unit = rsh[m] * L_um
            ix = 0
            while ix < nx:
                u = int(grid[ix, iy])
                v = int(grid[ix, iy + 1])
                if u < 0 or v < 0 or u not in visited or v not in visited:
                    ix += 1
                    continue
                ix_start = ix
                i_sum = 0.0
                w_sum = 0.0
                while ix < nx:
                    u = int(grid[ix, iy])
                    v = int(grid[ix, iy + 1])
                    if u < 0 or v < 0 or u not in visited or v not in visited:
                        break
                    w = float(dx_um[ix])
                    r = max(r_unit / max(w, 1e-3), 1e-6)
                    i_sum += float(V_mV[u] - V_mV[v]) / r
                    w_sum += w
                    ix += 1
                j_mA_per_um = abs(i_sum) / max(w_sum, 1e-3)
                util = j_mA_per_um / lim_j
                if util > max_metal_util:
                    max_metal_util = util
                prev = worst_metal_by_layer.get(m)
                if prev is None or util > prev["utilization_110C"]:
                    worst_metal_by_layer[m] = {
                        "layer": m,
                        "cut_dir": "Y",
                        "coord_um": round(float(ys[iy + 1]) * 1e-3, 3),
                        "span_um": [round(float(xs[ix_start]) * 1e-3, 3), round(float(xs[ix]) * 1e-3, 3)],
                        "width_um": round(float(w_sum), 3),
                        "current_mA": round(float(abs(i_sum)), 3),
                        "j_mA_per_um": round(float(j_mA_per_um), 4),
                        "limit_mA_per_um": float(lim_j),
                        "utilization_110C": round(float(util), 4),
                    }

    return {
        "corner": corner,
        "n_nodes": int(N),
        "n_connected_nodes": int(len(visited)),
        "n_via_clusters": int(len(mesh["via_edges"])),
        "n_total_via_cuts": int(sum(x[3] for x in mesh["via_edges"])),
        "pairwise_r_ohm": {k: (round(float(v), 4) if v is not None else None) for k, v in pairwise_r_ohm.items()},
        "simultaneous_drop_mV": {k: (round(float(v), 3) if v is not None else None) for k, v in pin_drop_mV.items()},
        "max_via_utilization_110C": round(float(max_via_util), 4),
        "max_metal_utilization_110C": round(float(max_metal_util), 4),
        "em_110C_pass": bool(max_via_util <= 1.0 + 1e-6 and max_metal_util <= 1.0 + 1e-6),
        "worst_via_by_layer": worst_via_by_layer,
        "worst_metal_by_layer": worst_metal_by_layer,
    }
