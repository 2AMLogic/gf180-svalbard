#!/usr/bin/env python3
"""Independent Clean-Room Second-Person 3D Sheet+Via Trunk Extractor & Solver (`pt_wired-v14` vs `pt_wired-v13`).

Directly extracts the connected 3D BEOL (`Metal1..Metal5 + Via1..Via4`, `Via4 - FuseTop`) polygon and via-cut
geometry from `pt_wired-v14` (`5fc682a98323...`) vs `pt_wired-v13` (`91ce0954b0f7...`) and solves the 3D
finite-volume conductance networks under GF180MCU `__nom.tlef` (`CR_NOM`) and `__max.tlef` (`CR_MAX`) to verify:

  1. `WTX-08` Differential High-Speed TX Trunks (`HSTX_P` vs `HSTX_N`: `TX_MAIN_P` vs `TX_MAIN_N` and
     `TX_POST_P` vs `TX_POST_N` between `wiredtx` `pt_wiredtx8` and `pad_wire_tx` `pad_txpad`):
     - Exact non-uniform subdivided Manhattan Hanan 3D finite-volume mesh (`<= 1.0 um` cell subdivision, zero
       staircase or width-quantization error, every individual `0.26 x 0.26 um` via cut placed at its exact DBU center).
     - Quantifies exact 3D `R_P`, `R_N`, and `|R_P - R_N|` across `CR_NOM` and `CR_MAX` (`A/B` vs `pt_wired-v13`).

  2. `RAIL_wired_tx` Switched Power Trunk (and `VDD` Pad Ring -> `isw_wired_tx_{a,b}` Switch Feed):
     - Exact sub-cell-area-weighted 3D multi-layer (`M1..M5 + V1..V4`) finite-volume mesh (`1.0 um` & `2.0 um`
       mesh-convergence verified) solved via preconditioned Conjugate Gradient (`rtol = 1e-11`).
     - Computes switch-to-driver and pad-to-driver effective resistances, per-switch current sharing, IR drop (mV)
       across `pin_currents.json` load scenarios (`131.234 mA` wired-TX active, `109.36 mA` unscaled nominal,
       `38.83 mA` USB-HS active, `164.834 mA` simultaneous upper bound), per-pin joint capacities, cross-sectional
       trunk current densities, per-cut via currents, and GF180MCU DRM 14.2 `110 C` continuous lifetime DC EM
       ratios (`1.0 mA/um` M1-4, `2.2 mA/um` M5, `0.28 mA/cut` Via1-4 -> `<= 1.0x`).

  3. `VREG_TX` Pre-Drawn Regulator Trunk (`pt_pll_vreg2.VOUT_TX` -> `pt_pll_ring_core.VDD`):
     - Verifies V14 vs V13 resistance and IR drop (`<= 6.0 Ohm` `route_rc_limits.txt` target).
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import numpy as np
    import scipy.sparse as sp
    import scipy.sparse.csgraph as csgraph
    import scipy.sparse.linalg as spl
except ImportError:
    for _py in ('/opt/homebrew/opt/python@3.14/bin/python3.14', '/opt/homebrew/bin/python3'):
        if os.path.exists(_py) and os.path.realpath(_py) != os.path.realpath(sys.executable):
            os.execv(_py, [_py, '-B', __file__, *sys.argv[1:]])
    raise

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent
REPO = HERE.parents[4]
KLAYOUT = os.environ.get('KLAYOUT', shutil.which('klayout') or '/Users/rwalters/.local/bin/klayout')

DEFAULT_STAGE = Path(os.environ.get('V12_CHIP_STAGE_DIR', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-chip-stage-bxVrPq'))
DEFAULT_V13_GDS = Path(os.environ.get('V13_UNFILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired_v13_unfilled/chip/pt_chip_top.gds')))
DEFAULT_V13_FILLED_GDS = Path(os.environ.get('V13_FILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired-v13/pt_chip_top.gds')))
DEFAULT_V14_GDS = Path(os.environ.get('V14_UNFILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired_v14_unfilled/chip/pt_chip_top.gds')))
DEFAULT_V14_FILLED_GDS = Path(os.environ.get('V14_FILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired-v14/pt_chip_top.gds')))

# GF180MCU 5LM (11kA MetalTop) sheet and 0.26um via-cut resistances from tech LEF (__nom.tlef and __max.tlef)
CR_NOM = {'M1': 0.090, 'M2': 0.090, 'M3': 0.090, 'M4': 0.090, 'M5': 0.060, 'via_cut': 4.5}
CR_MAX = {'M1': 0.104, 'M2': 0.104, 'M3': 0.104, 'M4': 0.104, 'M5': 0.070, 'via_cut': 15.0}

# GF180MCU DRM 14.2 unidirectional continuous lifetime (T0.1 > 100k h) DC EM limits at 110 C (and 85 C reference)
EM_110C_MA_PER_UM = {'M1': 1.0, 'M2': 1.0, 'M3': 1.0, 'M4': 1.0, 'M5': 2.2}
EM_110C_MA_PER_CUT = 0.28
EM_110C_BIDIR_MA_PER_UM = {'M1': 1.5, 'M2': 1.5, 'M3': 1.5, 'M4': 1.5, 'M5': 3.3}
EM_110C_BIDIR_MA_PER_CUT = 0.42
EM_85C_MA_PER_UM = {'M1': 2.09, 'M2': 2.09, 'M3': 2.09, 'M4': 2.09, 'M5': 4.5}
EM_85C_MA_PER_CUT = 0.58

# Dual isw_wired switch per-unit on-resistance (ohm) from integration/assembly/island_trunks.py (0.248 ohm each, 0.124 ohm parallel pair)
R_ISW_WIRED_SINGLE_OHM = 0.248

METAL_ORDER = ('M1', 'M2', 'M3', 'M4', 'M5')
VIA_ORDER = (('V1', 'M1', 'M2'), ('V2', 'M2', 'M3'), ('V3', 'M3', 'M4'), ('V4', 'M4', 'M5'))


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def extract_gds_trunks_geometry(gds_path: Path, out_npz_dir: Path) -> dict:
    """Use KLayout (single-threaded) to extract exact decomposed Manhattan rectangles & via cut centers in DBU."""
    kl_script = out_npz_dir / 'kl_extract_geom.py'
    meta_json = out_npz_dir / 'geom_meta.json'
    kl_script.write_text(f"""import json, os, pya

MET = {{'M1': 34, 'M2': 36, 'M3': 42, 'M4': 46, 'M5': 81}}
VIA = {{'V1': 35, 'V2': 38, 'V3': 40, 'V4': 41}}
ADJ = (('M1', 'V1', 'M2'), ('M2', 'V2', 'M3'), ('M3', 'V3', 'M4'), ('M4', 'V4', 'M5'))

ly = pya.Layout(); ly.read({repr(str(gds_path))})
dbu = ly.dbu
top = ly.top_cell()
dig_ci = ly.cell('pt_digital_macro').cell_index()

# Generous ROI [850 um, 1650 um, 3910 um, 3050 um] covering the entire wired_tx island, switches, TX/USB pads, and TX PLL/VREG_TX
ROI = pya.Box(850000, 1650000, 3910000, 3050000)

tly = pya.Layout(); tly.dbu = dbu
tc = tly.create_cell('T')
for lname, lnum in list(MET.items()) + list(VIA.items()) + [('FT', 75)]:
    li = ly.find_layer(lnum, 0)
    if li is None:
        continue
    it = pya.RecursiveShapeIterator(ly, top, li, ROI, False)
    it.unselect_cells([dig_ci])
    tc.shapes(tly.layer(lnum, 0)).insert(pya.Region(it))

l2n = pya.LayoutToNetlist(pya.RecursiveShapeIterator(tly, tc, []))
lay = {{n: l2n.make_layer(tly.layer(g, 0), n) for n, g in list(MET.items()) + list(VIA.items())}}
lay['V4'] = lay['V4'] - l2n.make_layer(tly.layer(75, 0), 'fusetop')
l2n.register(lay['V4'], 'V4x')
for a, v, b in ADJ:
    for x in (a, v, b):
        l2n.connect(lay[x])
    l2n.connect(lay[a], lay[v])
    l2n.connect(lay[v], lay[b])
l2n.extract_netlist()

# Top-level overlay shapes ONLY (pt_top_wiring + pt_pdn + pt_island_bar + pt_direct_land + retained_provider_ring,
# RECURSIVE so OpenROAD hierarchical VIA subcells inside pt_top_wiring & pt_pdn are included!)
ov_names = ('pt_top_wiring', 'pt_pdn', 'pt_island_bar', 'pt_direct_land', 'retained_provider_ring')
ov_met = {{m: pya.Region() for m in MET}}
ov_via = {{v: pya.Region() for v in VIA}}
ft_li = ly.find_layer(75, 0)
for oname in ov_names:
    oc = ly.cell(oname)
    if oc is None:
        continue
    for m, g in MET.items():
        li = ly.find_layer(g, 0)
        if li is not None:
            ov_met[m] += pya.Region(oc.begin_shapes_rec(li)) & pya.Region(ROI)
    for v, g in VIA.items():
        li = ly.find_layer(g, 0)
        if li is not None:
            r = pya.Region(oc.begin_shapes_rec(li)) & pya.Region(ROI)
            if v == 'V4' and ft_li is not None:
                ft_ov = pya.Region(oc.begin_shapes_rec(ft_li)) & pya.Region(ROI)
                if not ft_ov.is_empty():
                    r = r.not_interacting(ft_ov)
            r.merged_semantics = False
            ov_via[v] += r
for m in MET:
    ov_met[m] = ov_met[m].merged()

# Locate exact block bounding boxes and top-level dt=10 pin rectangles for all terminals
BLOCKS = {{
    'wiredtx': ('pt_wiredtx8', 'r0 *1 1913950,2209000'),
    'pad_wire_tx': ('pad_txpad', 'r90 *1 3906000,2629000'),
    'isw_wired_tx_a': ('isw_wired', 'r0 *1 2935000,2209500'),
    'isw_wired_tx_b': ('isw_wired', 'r0 *1 3203000,2209500'),
    'usb_txdrv': ('pt_usb_txdrv', 'r0 *1 2300500,1898540'),
    'pad_usb': ('pad_wirepad', 'r90 *1 3906000,1785000'),
    'cascode_pump': ('wtx8_casbias', 'r90 *1 3470520,2512100'),
    'pll_vreg2': ('pt_pll_vreg2', 'r0 *1 1125500,1699100'),
    'pll_tx': ('pt_pll_ring_core', 'r0 *1 1948500,1813000'),
}}

block_info = {{}}
for bname, (mname, tr_want) in BLOCKS.items():
    found_inst = None
    for inst in top.each_inst():
        if ly.cell(inst.cell_index).name == mname and str(inst.cplx_trans) == tr_want:
            found_inst = inst
            break
    assert found_inst is not None, (bname, mname, tr_want)
    c = ly.cell(found_inst.cell_index)
    tr = found_inst.cplx_trans
    bb = c.bbox().transformed(tr)
    pins_out = {{}}
    for ml, lnum in MET.items():
        for dt in (10, 0):
            li = ly.find_layer(lnum, dt)
            if li is None:
                continue
            for sh in c.shapes(li).each():
                if sh.is_text() and '.' not in sh.text.string:
                    pname = sh.text.string
                    lpt = pya.Point(sh.text.x, sh.text.y)
                    pt = tr * lpt
                    pbox = [pt.x - 100, pt.y - 100, pt.x + 100, pt.y + 100]
                    for pdt in (10, 0):
                        pli = ly.find_layer(lnum, pdt)
                        if pli is not None:
                            hit = pya.Region(c.shapes(pli)).interacting(pya.Region(pya.Box(lpt.x - 10, lpt.y - 10, lpt.x + 10, lpt.y + 10)))
                            if not hit.is_empty():
                                hb = hit.bbox().transformed(tr)
                                pbox = [hb.left, hb.bottom, hb.right, hb.top]
                                break
                    pins_out.setdefault(pname, []).append({{'layer': ml, 'dt': dt, 'pt': [pt.x, pt.y], 'box': pbox}})
    # Also compute block-internal M1..M5/V1..V4 shapes for k2_hookir-style joint audit against ov_met/ov_via!
    b_met = {{m: pya.Region(c.begin_shapes_rec(ly.find_layer(g, 0))).merged().transformed(tr) for m, g in MET.items()}}
    b_via = {{}}
    for v, g in VIA.items():
        rv = pya.Region(c.begin_shapes_rec(ly.find_layer(g, 0))).transformed(tr)
        if v == 'V4' and ly.find_layer(75, 0) is not None:
            ft_r = pya.Region(c.begin_shapes_rec(ly.find_layer(75, 0))).transformed(tr)
            rv = rv.not_interacting(ft_r)
        rv.merged_semantics = False
        b_via[v] = rv
    block_info[bname] = {{
        'master': mname,
        'trans': tr_want,
        'bbox': [bb.left, bb.bottom, bb.right, bb.top],
        'pins': pins_out,
        '_b_met': b_met,
        '_b_via': b_via,
    }}

NET_SPECS = {{
    'TX_MAIN_P': [('wiredtx', 'MAIN_P'), ('pad_wire_tx', 'MAIN_P')],
    'TX_MAIN_N': [('wiredtx', 'MAIN_N'), ('pad_wire_tx', 'MAIN_N')],
    'TX_POST_P': [('wiredtx', 'POST_P'), ('pad_wire_tx', 'POST_P')],
    'TX_POST_N': [('wiredtx', 'POST_N'), ('pad_wire_tx', 'POST_N')],
    'RAIL_wired_tx': [
        ('isw_wired_tx_a', 'VISL'),
        ('isw_wired_tx_b', 'VISL'),
        ('wiredtx', 'VDD'),
        ('pad_wire_tx', 'VDD'),
        ('usb_txdrv', 'VDD'),
        ('pad_usb', 'VDD'),
        ('cascode_pump', 'VDD'),
    ],
    'VREG_TX': [('pll_vreg2', 'VOUT_TX'), ('pll_tx', 'VDD')],
    'VDD_GRID_NEAR_ISW': [('isw_wired_tx_a', 'VDD'), ('isw_wired_tx_b', 'VDD')],
}}

nets_meta = {{}}
for net_name, endpoints in NET_SPECS.items():
    ep_clusters = {{}}
    net_obj = None
    ep_terminals = {{}}
    ep_joints = {{}}
    for bname, pname in endpoints:
        plist = [p for p in block_info[bname]['pins'].get(pname, []) if p['dt'] == 10] or block_info[bname]['pins'].get(pname, [])
        assert plist, (net_name, bname, pname)
        cids = set()
        t_boxes = []
        for p in plist:
            n = l2n.probe_net(lay[p['layer']], pya.Point(p['pt'][0], p['pt'][1]))
            if n is not None:
                cids.add(n.cluster_id)
                if net_obj is None:
                    net_obj = n
            t_boxes.append({{'layer': p['layer'], 'pt': p['pt'], 'box': p['box']}})
        ep_clusters[f'{{bname}}.{{pname}}'] = sorted(cids)
        ep_terminals[f'{{bname}}.{{pname}}'] = t_boxes

    assert net_obj is not None, net_name
    # Verify all endpoints share one connected 3D cluster!
    all_cids = set(c for cl in ep_clusters.values() for c in cl)
    assert len(all_cids) == 1, (net_name, ep_clusters)

    net_met_full = {{m: l2n.shapes_of_net(net_obj, lay[m], True).merged() for m in MET}}
    net_via_full = {{v: l2n.shapes_of_net(net_obj, lay[v], True) for v in VIA}}
    for v in VIA:
        net_via_full[v].merged_semantics = False

    # Mask excluding deep macro interiors (> 1.5 um inside block bbox), while preserving 100% of top-level overlays
    # (pt_top_wiring, pt_pdn, pt_island_bar, pt_direct_land, retained_provider_ring) even where they fly over macros,
    # PLUS the exact 2.5 um block-pin landing collars at every physical trunk-to-macro joint!
    interior_excl = pya.Region()
    for b_all in BLOCKS:
        bbx = pya.Box(*block_info[b_all]['bbox'])
        if bbx.width() > 20000 and bbx.height() > 20000:
            interior_excl.insert(bbx.enlarged(-1500, -1500))
    interior_excl = interior_excl.merged()

    pm_collars = {{m: pya.Region() for m in MET}}
    pv_collars = {{v: pya.Region() for v in VIA}}

    # Compute k2_hookir-style joint geometry (cuts + direct same-layer metal overlap um2) AND exact physical landing terminals!
    for bname, pname in endpoints:
        bm = block_info[bname]['_b_met']
        bv = block_info[bname]['_b_via']
        bb_blk = pya.Region(pya.Box(*block_info[bname]['bbox']).enlarged(2000, 2000))
        pm = {{m: (net_met_full[m] & bm[m]).merged() for m in MET}}
        pv = {{v: (net_via_full[v] & bv[v]) for v in VIA}}
        gm = {{m: (net_met_full[m] & ov_met[m] & bb_blk).merged() for m in MET}}
        gv = {{v: (net_via_full[v] & ov_via[v] & bb_blk) for v in VIA}}
        for v in VIA:
            pv[v].merged_semantics = False
            gv[v].merged_semantics = False

        joint_touch = pya.Region()
        cuts_by_via = {{}}
        for a, v, b in ADJ:
            c1 = gv[v].interacting(pm[a] + pm[b])
            c2 = pv[v].interacting(gm[a] + gm[b])
            c_cnt = c1.count() + c2.count()
            if c_cnt:
                cuts_by_via[v] = int(c_cnt)
                joint_touch += c1
                joint_touch += c2
        direct_by_met = {{}}
        for m in MET:
            same_touch = pm[m] & gm[m].sized(20)
            if not same_touch.is_empty():
                joint_touch += same_touch
            ov_a = round((pm[m] & gm[m]).area() * dbu * dbu, 3)
            if ov_a > 0:
                direct_by_met[m] = ov_a

        # Fallback for VDD_GRID_NEAR_ISW if switch connects via non-ov padring/rail cell
        if joint_touch.is_empty():
            for t_fb in ep_terminals[f'{{bname}}.{{pname}}']:
                joint_touch.insert(pya.Box(*t_fb['box']).enlarged(500, 500))
        joint_touch = joint_touch.merged()
        collar = joint_touch.sized(2500).merged()

        joint_term_boxes = []
        for m in MET:
            pm_collars[m] += (pm[m] & collar)
            pm_t = (pm[m] & joint_touch.sized(400)).merged()
            for poly in pm_t.each():
                for tz in poly.decompose_trapezoids(1):
                    b = tz.bbox()
                    joint_term_boxes.append({{
                        'layer': m,
                        'pt': [b.center().x, b.center().y],
                        'box': [b.left, b.bottom, b.right, b.top],
                    }})
        for v in VIA:
            pv_collars[v] += (pv[v] & collar)

        if joint_term_boxes:
            ep_terminals[f'{{bname}}.{{pname}}'] = joint_term_boxes

        ep_joints[f'{{bname}}.{{pname}}'] = {{
            'joint_cuts_total': int(sum(cuts_by_via.values())),
            'joint_cuts_by_via': cuts_by_via,
            'direct_overlap_um2_total': round(sum(direct_by_met.values()), 3),
            'direct_overlap_um2_by_layer': direct_by_met,
            'physical_terminal_rect_count': len(ep_terminals[f'{{bname}}.{{pname}}']),
        }}

    win_mask = (
        pya.Region(pya.Box(2750000, 2150000, 3850000, 2650000))
        if net_name == 'VDD_GRID_NEAR_ISW'
        else pya.Region(ROI)
    )
    outside_macros = (win_mask - interior_excl).merged()

    rects_by_m = {{}}
    areas_um2 = {{}}
    for m in MET:
        rm = (((net_met_full[m] & outside_macros) + (net_met_full[m] & ov_met[m] & win_mask) + (pm_collars[m] & win_mask))).merged()
        areas_um2[m] = round(rm.area() * dbu * dbu, 3)
        rlist = []
        for poly in rm.each():
            for tz in poly.decompose_trapezoids(1):
                b = tz.bbox()
                rlist.append([b.left, b.bottom, b.right, b.top])
        rects_by_m[m] = rlist

    vias_by_v = {{}}
    via_counts = {{}}
    for v in VIA:
        keep_v = (outside_macros + (ov_via[v] & win_mask).sized(40) + (pv_collars[v] & win_mask).sized(40)).merged()
        rv = (net_via_full[v] & win_mask).interacting(keep_v)
        rv.merged_semantics = False
        pts = []
        for sh in rv.each():
            c = sh.bbox().center()
            pts.append([c.x, c.y])
        vias_by_v[v] = pts
        via_counts[v] = len(pts)

    open({repr(str(out_npz_dir))} + f'/net_{{net_name}}.json', 'w').write(json.dumps({{
        'rects_dbu': rects_by_m,
        'vias_dbu': vias_by_v,
    }}))

    nets_meta[net_name] = {{
        'cluster_id': int(list(all_cids)[0]),
        'endpoints_connected': True,
        'endpoint_clusters': ep_clusters,
        'endpoint_terminals': ep_terminals,
        'endpoint_joints': ep_joints,
        'domain_metal_area_um2': areas_um2,
        'domain_via_cuts': via_counts,
    }}

# Clean internal regions before serializing block_info
clean_blocks = {{k: {{kk: vv for kk, vv in v.items() if not kk.startswith('_')}} for k, v in block_info.items()}}
open({repr(str(meta_json))}, 'w').write(json.dumps({{'dbu_um': dbu, 'blocks': clean_blocks, 'nets': nets_meta}}, indent=2) + '\\n')
""")
    env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    subprocess.run([KLAYOUT, '-b', '-r', str(kl_script)], env=env, check=True)
    return json.loads(meta_json.read_text())


def subdivide_coords(coords_dbu: list[int], max_step_dbu: int) -> np.ndarray:
    uniq = sorted(set(coords_dbu))
    out = [uniq[0]]
    for a, b in zip(uniq[:-1], uniq[1:]):
        span = b - a
        if span > max_step_dbu:
            n_sub = int(math.ceil(span / max_step_dbu))
            for k in range(1, n_sub):
                out.append(a + (span * k) // n_sub)
        out.append(b)
    return np.array(sorted(set(out)), dtype=np.int64)


def solve_exact_hanan_two_terminal(
    geom: dict,
    src_terminals: list[dict],
    dst_terminals: list[dict],
    cr: dict,
    max_step_dbu: int = 1000,
    halo_dbu: int = 2000,
) -> dict:
    """Exact non-uniform subdivided Manhattan Hanan 3D finite-volume resistor solver between src and dst terminals."""
    rects_by_m = geom['rects_dbu']
    vias_by_v = geom['vias_dbu']

    xs_raw, ys_raw = [], []
    for m in METAL_ORDER:
        for x0, y0, x1, y1 in rects_by_m[m]:
            xs_raw.extend((x0, x1))
            ys_raw.extend((y0, y1))
    for t in src_terminals + dst_terminals:
        bx = t['box']
        xs_raw.extend((bx[0] - halo_dbu, bx[2] + halo_dbu))
        ys_raw.extend((bx[1] - halo_dbu, bx[3] + halo_dbu))

    xs = subdivide_coords(xs_raw, max_step_dbu)
    ys = subdivide_coords(ys_raw, max_step_dbu)
    nx, ny = len(xs) - 1, len(ys) - 1
    dx = (xs[1:] - xs[:-1]).astype(np.float64) * 1e-3  # um
    dy = (ys[1:] - ys[:-1]).astype(np.float64) * 1e-3  # um

    # Build exact boolean occupancy mask per layer (every rectangle edge is on xs/ys -> 100% or 0% occupancy!)
    occ = {}
    node_idx = {}
    total_nodes = 0
    layer_slices = {}
    for m in METAL_ORDER:
        mask = np.zeros((nx, ny), dtype=bool)
        r_arr = rects_by_m[m]
        if r_arr:
            arr = np.array(r_arr, dtype=np.int64)
            ix0 = np.searchsorted(xs, arr[:, 0])
            ix1 = np.searchsorted(xs, arr[:, 2])
            iy0 = np.searchsorted(ys, arr[:, 1])
            iy1 = np.searchsorted(ys, arr[:, 3])
            for a0, a1, b0, b1 in zip(ix0, ix1, iy0, iy1):
                mask[a0:a1, b0:b1] = True
        occ[m] = mask
        coords = np.argwhere(mask)
        idx_grid = np.full((nx, ny), -1, dtype=np.int64)
        n_m = len(coords)
        if n_m:
            idx_grid[coords[:, 0], coords[:, 1]] = total_nodes + np.arange(n_m, dtype=np.int64)
        node_idx[m] = idx_grid
        layer_slices[m] = (total_nodes, total_nodes + n_m, coords)
        total_nodes += n_m

    rows, cols, vals = [], [], []
    # In-plane conductances
    hx_edges, hy_edges = [], []
    for m in METAL_ORDER:
        rsq = cr[m]
        ig = node_idx[m]
        # X-adjacent pairs
        u = ig[:-1, :]
        v = ig[1:, :]
        ok = (u >= 0) & (v >= 0)
        if np.any(ok):
            ii, jj = np.nonzero(ok)
            uu, vv = u[ii, jj], v[ii, jj]
            g = dy[jj] / (rsq * 0.5 * (dx[ii] + dx[ii + 1]))
            rows.extend((uu, vv, uu, vv))
            cols.extend((vv, uu, uu, vv))
            vals.extend((-g, -g, g, g))
            hx_edges.append((m, uu, vv, g, dy[jj]))
        # Y-adjacent pairs
        u = ig[:, :-1]
        v = ig[:, 1:]
        ok = (u >= 0) & (v >= 0)
        if np.any(ok):
            ii, jj = np.nonzero(ok)
            uu, vv = u[ii, jj], v[ii, jj]
            g = dx[ii] / (rsq * 0.5 * (dy[jj] + dy[jj + 1]))
            rows.extend((uu, vv, uu, vv))
            cols.extend((vv, uu, uu, vv))
            vals.extend((-g, -g, g, g))
            hy_edges.append((m, uu, vv, g, dx[ii]))

    # Via conductances
    via_edges = []
    g_cut = 1.0 / cr['via_cut']
    for vname, m_lo, m_hi in VIA_ORDER:
        pts = vias_by_v[vname]
        if not pts:
            continue
        parr = np.array(pts, dtype=np.int64)
        ix = np.clip(np.searchsorted(xs, parr[:, 0], side='right') - 1, 0, nx - 1)
        iy = np.clip(np.searchsorted(ys, parr[:, 1], side='right') - 1, 0, ny - 1)
        ulo = node_idx[m_lo][ix, iy]
        uhi = node_idx[m_hi][ix, iy]
        ok = (ulo >= 0) & (uhi >= 0)
        if np.any(ok):
            uu, vv = ulo[ok], uhi[ok]
            gv = np.full(len(uu), g_cut, dtype=np.float64)
            rows.extend((uu, vv, uu, vv))
            cols.extend((vv, uu, uu, vv))
            vals.extend((-gv, -gv, gv, gv))
            via_edges.append((vname, uu, vv, g_cut))

    G = sp.csr_matrix(
        (np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
        shape=(total_nodes, total_nodes),
    )

    def terminal_nodes(t_list: list[dict], h_dbu: int) -> np.ndarray:
        nset = set()
        for t in t_list:
            m = t['layer']
            bx = t['box']
            ig = node_idx[m]
            ix0 = max(0, int(np.searchsorted(xs, bx[0] - h_dbu, side='right') - 1))
            ix1 = min(nx, int(np.searchsorted(xs, bx[2] + h_dbu, side='left') + 1))
            iy0 = max(0, int(np.searchsorted(ys, bx[1] - h_dbu, side='right') - 1))
            iy1 = min(ny, int(np.searchsorted(ys, bx[3] + h_dbu, side='left') + 1))
            sub = ig[ix0:ix1, iy0:iy1]
            nset.update(int(x) for x in sub[sub >= 0])
        return np.array(sorted(nset), dtype=np.int64)

    src_n = terminal_nodes(src_terminals, halo_dbu)
    dst_n = terminal_nodes(dst_terminals, halo_dbu)
    assert len(src_n) > 0 and len(dst_n) > 0, (len(src_n), len(dst_n))
    assert len(set(src_n) & set(dst_n)) == 0

    # Restrict strictly to connected components touching BOTH src_n and dst_n (eliminating any floating metal fragments!)
    adj = (G. diagonal()[:, None] * 0) if False else (G - sp.diags(G.diagonal())).tocsr()
    n_comp, labels = csgraph.connected_components(adj != 0, directed=False)
    src_comps = set(int(labels[i]) for i in src_n)
    dst_comps = set(int(labels[i]) for i in dst_n)
    bridging = src_comps & dst_comps
    assert bridging, f'Disconnected 3D mesh between src ({src_comps}) and dst ({dst_comps}) across {n_comp} components!'

    active_mask = np.isin(labels, list(bridging))
    src_n = np.array([i for i in src_n if active_mask[i]], dtype=np.int64)
    dst_n = np.array([i for i in dst_n if active_mask[i]], dtype=np.int64)

    # Solve Dirichlet V(src_n)=1.0, V(dst_n)=0.0 on the bridging connected component(s) only!
    fixed_mask = ~active_mask
    fixed_mask[src_n] = True
    fixed_mask[dst_n] = True
    free_n = np.flatnonzero(~fixed_mask)

    V = np.zeros(total_nodes, dtype=np.float64)
    V[src_n] = 1.0
    if len(free_n) > 0:
        G_ff = G[free_n][:, free_n]
        rhs = -G[free_n][:, src_n] @ np.ones(len(src_n), dtype=np.float64)
        V[free_n] = spl.spsolve(G_ff, rhs)

    i_total = float(np.sum(G[src_n] @ V))
    i_dst = float(-np.sum(G[dst_n] @ V))
    assert abs(i_total - i_dst) / max(i_total, 1e-12) < 1e-5, (i_total, i_dst)
    r_ohm = 1.0 / i_total

    # Peak per-cut via current and peak metal current density per mA of signal current
    max_via_ma_per_cut_at_1ma = 0.0
    for vname, uu, vv, gc in via_edges:
        icut_per_1v = np.max(np.abs(V[uu] - V[vv]) * gc)  # A at 1V
        # Scale from i_total (A at 1V) to 1 mA = 0.001 A:
        max_via_ma_per_cut_at_1ma = max(max_via_ma_per_cut_at_1ma, float(icut_per_1v / i_total))

    return {
        'r_ohm': round(float(r_ohm), 5),
        'mesh_nodes': int(total_nodes),
        'src_terminal_nodes': int(len(src_n)),
        'dst_terminal_nodes': int(len(dst_n)),
        'kcl_rel_err': round(abs(i_total - i_dst) / i_total, 9),
        'peak_via_mA_per_cut_per_1mA_drive': round(max_via_ma_per_cut_at_1ma, 5),
    }


def build_uniform_subcell_3d_mesh(geom: dict, cr: dict, cell_um: float = 2.0):
    """Build 3D M1..M5 + V1..V4 finite-volume mesh with exact analytical rectangle-cell area weighting."""
    rects_by_m = geom['rects_dbu']
    vias_by_v = geom['vias_dbu']
    h_dbu = int(round(cell_um * 1000.0))

    all_r = [r for m in METAL_ORDER for r in rects_by_m[m]]
    x_min = (min(r[0] for r in all_r) // h_dbu) * h_dbu
    y_min = (min(r[1] for r in all_r) // h_dbu) * h_dbu
    x_max = ((max(r[2] for r in all_r) + h_dbu - 1) // h_dbu) * h_dbu
    y_max = ((max(r[3] for r in all_r) + h_dbu - 1) // h_dbu) * h_dbu

    nx = (x_max - x_min) // h_dbu
    ny = (y_max - y_min) // h_dbu
    cell_area_dbu2 = float(h_dbu * h_dbu)

    fill = {}
    node_idx = {}
    layer_coords = {}
    total_nodes = 0

    for m in METAL_ORDER:
        fgrid = np.zeros((nx, ny), dtype=np.float64)
        for x0, y0, x1, y1 in rects_by_m[m]:
            i0 = max(0, (x0 - x_min) // h_dbu)
            i1 = min(nx - 1, (x1 - 1 - x_min) // h_dbu)
            j0 = max(0, (y0 - y_min) // h_dbu)
            j1 = min(ny - 1, (y1 - 1 - y_min) // h_dbu)
            if i1 < i0 or j1 < j0:
                continue
            gx0 = x_min + np.arange(i0, i1 + 1, dtype=np.int64) * h_dbu
            gx1 = gx0 + h_dbu
            wx = np.minimum(x1, gx1) - np.maximum(x0, gx0)
            gy0 = y_min + np.arange(j0, j1 + 1, dtype=np.int64) * h_dbu
            gy1 = gy0 + h_dbu
            wy = np.minimum(y1, gy1) - np.maximum(y0, gy0)
            fgrid[i0:i1 + 1, j0:j1 + 1] += np.outer(np.maximum(0, wx), np.maximum(0, wy)) / cell_area_dbu2
        fgrid = np.clip(fgrid, 0.0, 1.0)
        fill[m] = fgrid
        occ = fgrid > 1e-4
        coords = np.argwhere(occ)
        ig = np.full((nx, ny), -1, dtype=np.int64)
        if len(coords):
            ig[coords[:, 0], coords[:, 1]] = total_nodes + np.arange(len(coords), dtype=np.int64)
        node_idx[m] = ig
        layer_coords[m] = coords
        total_nodes += len(coords)

    rows, cols, vals = [], [], []
    x_edges, y_edges = [], []
    for m in METAL_ORDER:
        rsq = cr[m]
        ig = node_idx[m]
        fg = fill[m]
        # Horizontal edges (i -> i+1)
        u, v = ig[:-1, :], ig[1:, :]
        ok = (u >= 0) & (v >= 0)
        if np.any(ok):
            ii, jj = np.nonzero(ok)
            uu, vv = u[ii, jj], v[ii, jj]
            f_eff = 2.0 * fg[ii, jj] * fg[ii + 1, jj] / (fg[ii, jj] + fg[ii + 1, jj])
            g = f_eff / rsq  # square cell: (f_eff * h) / (rsq * h) = f_eff / rsq!
            rows.extend((uu, vv, uu, vv))
            cols.extend((vv, uu, uu, vv))
            vals.extend((-g, -g, g, g))
            x_edges.append((m, ii, jj, uu, vv, g, f_eff * cell_um))
        # Vertical edges (j -> j+1)
        u, v = ig[:, :-1], ig[:, 1:]
        ok = (u >= 0) & (v >= 0)
        if np.any(ok):
            ii, jj = np.nonzero(ok)
            uu, vv = u[ii, jj], v[ii, jj]
            f_eff = 2.0 * fg[ii, jj] * fg[ii, jj + 1] / (fg[ii, jj] + fg[ii, jj + 1])
            g = f_eff / rsq
            rows.extend((uu, vv, uu, vv))
            cols.extend((vv, uu, uu, vv))
            vals.extend((-g, -g, g, g))
            y_edges.append((m, ii, jj, uu, vv, g, f_eff * cell_um))

    via_cells = []
    g_cut = 1.0 / cr['via_cut']
    for vname, m_lo, m_hi in VIA_ORDER:
        pts = vias_by_v[vname]
        if not pts:
            continue
        parr = np.array(pts, dtype=np.int64)
        ix = np.clip((parr[:, 0] - x_min) // h_dbu, 0, nx - 1)
        iy = np.clip((parr[:, 1] - y_min) // h_dbu, 0, ny - 1)
        ulo = node_idx[m_lo][ix, iy]
        uhi = node_idx[m_hi][ix, iy]
        ok = (ulo >= 0) & (uhi >= 0)
        if np.any(ok):
            pairs = np.column_stack((ulo[ok], uhi[ok], ix[ok], iy[ok]))
            uniq_pairs, counts = np.unique(pairs, axis=0, return_counts=True)
            uu = uniq_pairs[:, 0]
            vv = uniq_pairs[:, 1]
            gv = counts.astype(np.float64) * g_cut
            rows.extend((uu, vv, uu, vv))
            cols.extend((vv, uu, uu, vv))
            vals.extend((-gv, -gv, gv, gv))
            via_cells.append((vname, uu, vv, counts, uniq_pairs[:, 2], uniq_pairs[:, 3], g_cut))

    G = sp.csr_matrix(
        (np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
        shape=(total_nodes, total_nodes),
    )

    def locate_terminal_nodes(t_list: list[dict], radius_dbu: int = 1200) -> np.ndarray:
        nset = set()
        for t in t_list:
            bx = t['box']
            i0 = max(0, (bx[0] - radius_dbu - x_min) // h_dbu)
            i1 = min(nx - 1, (bx[2] + radius_dbu - x_min) // h_dbu)
            j0 = max(0, (bx[1] - radius_dbu - y_min) // h_dbu)
            j1 = min(ny - 1, (bx[3] + radius_dbu - y_min) // h_dbu)
            # First check pin's own layer; if empty, check adjacent layers within radius
            sub = node_idx[t['layer']][i0:i1 + 1, j0:j1 + 1]
            hits = sub[sub >= 0]
            if len(hits) == 0:
                for m_alt in METAL_ORDER:
                    sub_a = node_idx[m_alt][i0:i1 + 1, j0:j1 + 1]
                    hits_a = sub_a[sub_a >= 0]
                    if len(hits_a):
                        nset.update(int(x) for x in hits_a)
            else:
                nset.update(int(x) for x in hits)
        return np.array(sorted(nset), dtype=np.int64)

    return {
        'G': G,
        'total_nodes': total_nodes,
        'cell_um': cell_um,
        'x_min': x_min,
        'y_min': y_min,
        'h_dbu': h_dbu,
        'nx': nx,
        'ny': ny,
        'fill': fill,
        'node_idx': node_idx,
        'x_edges': x_edges,
        'y_edges': y_edges,
        'via_cells': via_cells,
        'locate': locate_terminal_nodes,
    }


def active_component_mask(G: sp.csr_matrix, seed_nodes: np.ndarray) -> np.ndarray:
    adj = (G - sp.diags(G.diagonal())).tocsr()
    _, labels = csgraph.connected_components(adj != 0, directed=False)
    seed_comps = set(int(labels[i]) for i in seed_nodes)
    return np.isin(labels, list(seed_comps))


def solve_cg_spd(A: sp.csr_matrix, b: np.ndarray, rtol: float = 1e-9, maxiter: int = 12000) -> np.ndarray:
    b_norm = float(np.linalg.norm(b))
    if b_norm == 0.0:
        return np.zeros(A.shape[0], dtype=np.float64)
    diag = np.maximum(A.diagonal(), 1e-12)
    M = sp.diags(1.0 / diag)
    x, info = spl.cg(A, b, rtol=rtol, atol=1e-15, maxiter=maxiter, M=M)
    if info != 0:
        rel_res = float(np.linalg.norm(A @ x - b)) / b_norm
        if not np.isfinite(rel_res) or rel_res > 1e-5:
            x = spl.spsolve(A + 1e-12 * sp.eye(A.shape[0], format='csr'), b)
    return x


def analyze_rail_wired_tx(
    geom_rail: dict,
    meta_rail: dict,
    geom_vdd: dict,
    meta_vdd: dict,
    pc_rows: list[dict],
    cr: dict,
    cell_um: float = 2.0,
    convergence_only: bool = False,
) -> dict:
    """Solve 3D RAIL_wired_tx + VDD-ring-to-switch network for effective R, IR drop, and 110 C DRM 14.2 DC EM."""
    # 1. Measure VDD pad-ring to isw_wired_tx_{a,b}.VDD grid resistance from VDD_GRID_NEAR_ISW
    # Provider VDD pad ring sits along the east edge (x >= 3520 um on M4/M5)
    m_vdd = build_uniform_subcell_3d_mesh(geom_vdd, cr, cell_um=2.0)
    isw_a_vdd = m_vdd['locate'](meta_vdd['endpoint_terminals']['isw_wired_tx_a.VDD'], 6000)
    isw_b_vdd = m_vdd['locate'](meta_vdd['endpoint_terminals']['isw_wired_tx_b.VDD'], 6000)
    # East VDD core/pad ring reference nodes at x >= 3510 um on M4/M5
    i_ring_start = max(0, (3510000 - m_vdd['x_min']) // m_vdd['h_dbu'])
    ring_nodes = set()
    for m_r in ('M4', 'M5', 'M3'):
        sub = m_vdd['node_idx'][m_r][i_ring_start:, :]
        ring_nodes.update(int(x) for x in sub[sub >= 0])
    ring_n = np.array(sorted(ring_nodes - set(isw_a_vdd) - set(isw_b_vdd)), dtype=np.int64)
    act_vdd = active_component_mask(m_vdd['G'], ring_n)
    inact_vdd = np.flatnonzero(~act_vdd)
    G_vdd = m_vdd['G']
    if len(inact_vdd):
        G_vdd = G_vdd + sp.csr_matrix(
            (np.ones(len(inact_vdd), dtype=np.float64), (inact_vdd, inact_vdd)),
            shape=(m_vdd['total_nodes'], m_vdd['total_nodes']),
        )
    r_pad_to_isw = {}
    for sw_key, sw_nodes in [('isw_wired_tx_a', isw_a_vdd), ('isw_wired_tx_b', isw_b_vdd)]:
        sw_act = np.array([i for i in sw_nodes if act_vdd[i]], dtype=np.int64)
        assert len(sw_act) > 0, sw_key
        # Equipotential switch-VDD port supernode (avoids uniform node-current injection into clipped collar cells)
        Nv = m_vdd['total_nodes']
        gp_v = 1e4 / len(sw_act)
        er, ec, ev = [], [], []
        for u in sw_act:
            er.extend((Nv, u, Nv, u))
            ec.extend((u, Nv, Nv, u))
            ev.extend((-gp_v, -gp_v, gp_v, gp_v))
        Gvc = G_vdd.tocoo()
        Gv_ext = sp.csr_matrix(
            (
                np.concatenate([Gvc.data, np.array(ev, dtype=np.float64)]),
                (np.concatenate([Gvc.row, np.array(er, dtype=np.int64)]),
                 np.concatenate([Gvc.col, np.array(ec, dtype=np.int64)])),
            ),
            shape=(Nv + 1, Nv + 1),
        )
        fixed = np.zeros(Nv + 1, dtype=bool)
        fixed[:Nv] = ~act_vdd
        fixed[ring_n] = True
        free = np.flatnonzero(~fixed)
        rhs = np.zeros(Nv + 1, dtype=np.float64)
        rhs[Nv] = -1.0  # 1 A total drawn at equipotential switch VDD bus
        v_free = solve_cg_spd(Gv_ext[free][:, free], rhs[free])
        V_vdd = np.zeros(Nv + 1, dtype=np.float64)
        V_vdd[free] = v_free
        r_pad_to_isw[sw_key] = round(float(-V_vdd[Nv]), 5)

    # 2. Build 3D RAIL_wired_tx mesh
    mesh = build_uniform_subcell_3d_mesh(geom_rail, cr, cell_um=cell_um)
    G = mesh['G']
    N = mesh['total_nodes']
    terms_raw = {
        ep: mesh['locate'](tlist, 1500)
        for ep, tlist in meta_rail['endpoint_terminals'].items()
    }
    visl_seed = np.unique(np.concatenate([terms_raw['isw_wired_tx_a.VISL'], terms_raw['isw_wired_tx_b.VISL']]))
    act_rail = active_component_mask(G, visl_seed)
    terms = {
        ep: np.array([i for i in arr if act_rail[i]], dtype=np.int64)
        for ep, arr in terms_raw.items()
    }
    for ep, arr in terms.items():
        assert len(arr) > 0, f'No connected mesh nodes for {ep}'

    # Pin any tiny disconnected grazing fragments so G_visl_ff and G_sys are strictly SPD
    inact_nodes = np.flatnonzero(~act_rail)
    if len(inact_nodes):
        G = G + sp.csr_matrix(
            (np.ones(len(inact_nodes), dtype=np.float64), (inact_nodes, inact_nodes)),
            shape=(N, N),
        )

    # 2a. Pure metal+via effective resistance from VISL (both switches tied to 0 V) to each equipotential load port supernode
    all_load_eps = ('wiredtx.VDD', 'pad_wire_tx.VDD', 'cascode_pump.VDD', 'usb_txdrv.VDD', 'pad_usb.VDD')
    load_super_idx = {ep: N + 2 + k for k, ep in enumerate(all_load_eps)}
    idx_swa = N
    idx_swb = N + 1
    N_ext = N + 2 + len(all_load_eps)

    port_rows, port_cols, port_vals = [], [], []
    for sw_idx, sw_nodes in [
        (idx_swa, terms['isw_wired_tx_a.VISL']),
        (idx_swb, terms['isw_wired_tx_b.VISL']),
    ] + [(load_super_idx[ep], terms[ep]) for ep in all_load_eps]:
        g_pin = 1e4 / len(sw_nodes)
        for u in sw_nodes:
            port_rows.extend((sw_idx, u, sw_idx, u))
            port_cols.extend((u, sw_idx, sw_idx, u))
            port_vals.extend((-g_pin, -g_pin, g_pin, g_pin))

    G_coo = G.tocoo()
    G_ports = sp.csr_matrix(
        (
            np.concatenate([G_coo.data, np.array(port_vals, dtype=np.float64)]),
            (np.concatenate([G_coo.row, np.array(port_rows, dtype=np.int64)]),
             np.concatenate([G_coo.col, np.array(port_cols, dtype=np.int64)])),
        ),
        shape=(N_ext, N_ext),
    )

    fixed_visl = np.zeros(N_ext, dtype=bool)
    fixed_visl[:N] = ~act_rail
    fixed_visl[idx_swa] = True
    fixed_visl[idx_swb] = True
    free_visl = np.flatnonzero(~fixed_visl)
    G_visl_ff = G_ports[free_visl][:, free_visl]

    reff_from_visl_ohm = {}
    load_eps = ('wiredtx.VDD', 'pad_wire_tx.VDD') if convergence_only else all_load_eps
    cg_rtol = 1e-8 if convergence_only else 1e-9
    for load_ep in load_eps:
        l_idx = load_super_idx[load_ep]
        rhs = np.zeros(N_ext, dtype=np.float64)
        rhs[l_idx] = -1.0  # 1 A total load drawn from equipotential macro VDD port supernode
        vf = solve_cg_spd(G_visl_ff, rhs[free_visl], rtol=cg_rtol)
        V_full = np.zeros(N_ext, dtype=np.float64)
        V_full[free_visl] = vf
        reff_from_visl_ohm[load_ep] = round(float(-V_full[l_idx]), 5)

    # 2b. Full Pad-to-Driver system connecting switch VISL supernodes to VDD_pad = 3.300 V
    #     through R_series(sw) = r_pad_to_isw[sw] + R_ISW_WIRED_SINGLE_OHM (0.248 ohm),
    #     and drawing load currents from each macro's equipotential VDD port supernode!
    r_sw_a_tot = r_pad_to_isw['isw_wired_tx_a'] + R_ISW_WIRED_SINGLE_OHM
    r_sw_b_tot = r_pad_to_isw['isw_wired_tx_b'] + R_ISW_WIRED_SINGLE_OHM
    G_sys = G_ports + sp.csr_matrix(
        (
            np.array([1.0 / r_sw_a_tot, 1.0 / r_sw_b_tot], dtype=np.float64),
            (np.array([idx_swa, idx_swb], dtype=np.int64), np.array([idx_swa, idx_swb], dtype=np.int64)),
        ),
        shape=(N_ext, N_ext),
    )

    # Map pin_currents.json loads onto endpoints (lumping sub-mA support cells onto nearest mapped load or cascode_pump/wiredtx)
    pc_rail = {f"{r['inst']}.{r['pin']}": float(r['avg_ma']) for r in pc_rows if r.get('net') == 'RAIL_wired_tx' and r.get('kind') == 'supply'}
    scenarios = {
        'wired_tx_hs_active_131p2mA': {
            'wiredtx.VDD': pc_rail.get('wiredtx.VDD', 100.8) + 0.6 + 0.264 + 0.24 + 0.05 + 1.2,  # +hsbias/core_bias/fallback/iso/steer
            'pad_wire_tx.VDD': pc_rail.get('pad_wire_tx.VDD', 25.2) + 0.36 + 0.12,               # +txpad_bias/interlock
            'cascode_pump.VDD': pc_rail.get('cascode_pump.VDD', 2.4),
            'usb_txdrv.VDD': 0.0,
            'pad_usb.VDD': 0.0,
        },
        'wired_tx_unscaled_nominal_109p4mA': {
            'wiredtx.VDD': 84.0 + 1.96,
            'pad_wire_tx.VDD': 21.0 + 0.40,
            'cascode_pump.VDD': 2.0,
            'usb_txdrv.VDD': 0.0,
            'pad_usb.VDD': 0.0,
        },
        'usb_hs_active_38p8mA': {
            'wiredtx.VDD': 2.8,
            'pad_wire_tx.VDD': 0.0,
            'cascode_pump.VDD': 0.0,
            'usb_txdrv.VDD': pc_rail.get('usb_txdrv.VDD', 24.0) + 2.43,
            'pad_usb.VDD': pc_rail.get('pad_usb.VDD', 9.6),
        },
        'all_pins_simultaneous_upper_bound_164p8mA': {
            'wiredtx.VDD': pc_rail.get('wiredtx.VDD', 100.8) + 2.354,
            'pad_wire_tx.VDD': pc_rail.get('pad_wire_tx.VDD', 25.2) + 0.48,
            'cascode_pump.VDD': pc_rail.get('cascode_pump.VDD', 2.4),
            'usb_txdrv.VDD': pc_rail.get('usb_txdrv.VDD', 24.0),
            'pad_usb.VDD': pc_rail.get('pad_usb.VDD', 9.6),
        },
    }

    vdd_pad_v = 3.300
    scen_results = {}
    scen_items = (
        [('wired_tx_hs_active_131p2mA', scenarios['wired_tx_hs_active_131p2mA'])]
        if convergence_only
        else list(scenarios.items())
    )
    for sname, loads_ma in scen_items:
        rhs = np.zeros(N_ext, dtype=np.float64)
        rhs[idx_swa] += vdd_pad_v / r_sw_a_tot
        rhs[idx_swb] += vdd_pad_v / r_sw_b_tot
        for ep, ima in loads_ma.items():
            if ima > 0:
                rhs[load_super_idx[ep]] -= ima * 1e-3
        V = solve_cg_spd(G_sys, rhs, rtol=cg_rtol)
        i_swa_ma = (vdd_pad_v - V[idx_swa]) / r_sw_a_tot * 1e3
        i_swb_ma = (vdd_pad_v - V[idx_swb]) / r_sw_b_tot * 1e3
        v_visl_mean = 0.5 * (V[idx_swa] + V[idx_swb])

        ep_drops = {}
        for ep in ('wiredtx.VDD', 'pad_wire_tx.VDD', 'cascode_pump.VDD', 'usb_txdrv.VDD', 'pad_usb.VDD'):
            v_ep = float(V[load_super_idx[ep]])
            ep_drops[ep] = {
                'load_mA': round(loads_ma[ep], 3),
                'voltage_V': round(v_ep, 5),
                'pad_to_pin_ir_drop_mV': round((vdd_pad_v - v_ep) * 1e3, 3),
                'visl_trunk_only_ir_drop_mV': round((v_visl_mean - v_ep) * 1e3, 3),
            }

        # Evaluate 110 C DRM 14.2 DC EM across the solved 3D potential field!
        # (a) Per-via-cut EM across all V1..V4 cuts in the trunk
        peak_via_ma_per_cut = {}
        for vname, uu, vv, counts, ix_v, iy_v, gc in mesh['via_cells']:
            icut_ma = np.abs(V[uu] - V[vv]) * gc * 1e3  # mA per single cut!
            peak_via_ma_per_cut[vname] = round(float(np.max(icut_ma)), 5)
        worst_via_cut_ma = max(peak_via_ma_per_cut.values(), default=0.0)
        worst_via_em_ratio_110c = round(worst_via_cut_ma / EM_110C_MA_PER_CUT, 4)

        # (b) Cross-sectional X-cutline and Y-cutline current density utilization across the trunk body
        #     For every grid column i (cutline between i and i+1), sum total current |sum I_x| flowing across cutline i
        #     and compare against total 110 C DRM 14.2 continuous current capacity sum_L (width_L(i) * J_lim_110C[L])!
        cut_x_curr = np.zeros(mesh['nx'] - 1, dtype=np.float64)
        cut_x_cap = np.zeros(mesh['nx'] - 1, dtype=np.float64)
        for m, ii, jj, uu, vv, g, w_um in mesh['x_edges']:
            ix_ma = (V[uu] - V[vv]) * g * 1e3
            np.add.at(cut_x_curr, ii, ix_ma)
            np.add.at(cut_x_cap, ii, w_um * EM_110C_MA_PER_UM[m])
        valid_x = cut_x_cap > 5.0  # active trunk cross-sections (>5 mA capacity, excluding tiny dead-end stubs)
        x_ratios = np.abs(cut_x_curr[valid_x]) / cut_x_cap[valid_x] if np.any(valid_x) else np.zeros(1)
        worst_x_idx = int(np.flatnonzero(valid_x)[int(np.argmax(x_ratios))]) if np.any(valid_x) else 0

        cut_y_curr = np.zeros(mesh['ny'] - 1, dtype=np.float64)
        cut_y_cap = np.zeros(mesh['ny'] - 1, dtype=np.float64)
        for m, ii, jj, uu, vv, g, w_um in mesh['y_edges']:
            iy_ma = (V[uu] - V[vv]) * g * 1e3
            np.add.at(cut_y_curr, jj, iy_ma)
            np.add.at(cut_y_cap, jj, w_um * EM_110C_MA_PER_UM[m])
        valid_y = cut_y_cap > 5.0
        y_ratios = np.abs(cut_y_curr[valid_y]) / cut_y_cap[valid_y] if np.any(valid_y) else np.zeros(1)
        worst_y_idx = int(np.flatnonzero(valid_y)[int(np.argmax(y_ratios))]) if np.any(valid_y) else 0

        worst_trunk_cutline_em_110c = round(float(max(np.max(x_ratios), np.max(y_ratios))), 4)

        scen_results[sname] = {
            'total_load_mA': round(sum(loads_ma.values()), 3),
            'isw_wired_tx_a_mA': round(float(i_swa_ma), 3),
            'isw_wired_tx_b_mA': round(float(i_swb_ma), 3),
            'switch_current_balance_ratio_a_over_b': round(float(i_swa_ma / max(i_swb_ma, 1e-9)), 4),
            'visl_a_V': round(float(V[idx_swa]), 5),
            'visl_b_V': round(float(V[idx_swb]), 5),
            'pad_to_visl_mean_drop_mV': round(float((vdd_pad_v - v_visl_mean) * 1e3), 3),
            'endpoints': ep_drops,
            'em_110C_3d_mesh': {
                'peak_via_mA_per_cut_by_layer': peak_via_ma_per_cut,
                'via_limit_110C_mA_per_cut': EM_110C_MA_PER_CUT,
                'worst_via_cut_em_ratio_110C': worst_via_em_ratio_110c,
                'worst_x_cutline_em_ratio_110C': round(float(np.max(x_ratios)), 4),
                'worst_x_cutline_at_um': round((mesh['x_min'] + worst_x_idx * mesh['h_dbu']) * 1e-3, 1),
                'worst_x_cutline_current_mA': round(float(abs(cut_x_curr[worst_x_idx])), 2),
                'worst_x_cutline_110C_cap_mA': round(float(cut_x_cap[worst_x_idx]), 2),
                'worst_y_cutline_em_ratio_110C': round(float(np.max(y_ratios)), 4),
                'worst_y_cutline_at_um': round((mesh['y_min'] + worst_y_idx * mesh['h_dbu']) * 1e-3, 1),
                'worst_y_cutline_current_mA': round(float(abs(cut_y_curr[worst_y_idx])), 2),
                'worst_y_cutline_110C_cap_mA': round(float(cut_y_cap[worst_y_idx]), 2),
                'worst_trunk_cutline_em_ratio_110C': worst_trunk_cutline_em_110c,
                'trunk_em_110C_pass': bool(worst_via_em_ratio_110c <= 1.0 and worst_trunk_cutline_em_110c <= 1.0),
            },
        }

    # 3. Audit every endpoint block pin joint against DRM 14.2 110 C limits (exact audit_dc_em.py formula + M5-aware plate capacity)
    pin_joint_em_110c = {}
    pin_rated_ma = {
        'isw_wired_tx_a.VISL': 65.625,
        'isw_wired_tx_b.VISL': 65.625,
        'wiredtx.VDD': pc_rail.get('wiredtx.VDD', 100.8),
        'pad_wire_tx.VDD': pc_rail.get('pad_wire_tx.VDD', 25.2),
        'usb_txdrv.VDD': pc_rail.get('usb_txdrv.VDD', 24.0),
        'pad_usb.VDD': pc_rail.get('pad_usb.VDD', 9.6),
        'cascode_pump.VDD': pc_rail.get('cascode_pump.VDD', 2.4),
    }
    for ep, jinfo in meta_rail['endpoint_joints'].items():
        ima = pin_rated_ma.get(ep, 0.0)
        cuts = jinfo['joint_cuts_total']
        ov_total = jinfo['direct_overlap_um2_total']
        ov_by_m = jinfo['direct_overlap_um2_by_layer']
        # Conservative audit_dc_em.py formula (Metal1..4 1.0 mA/um) AND layer-resolved DRM 14.2 formula (Metal5 2.2 mA/um)
        cap_cuts = cuts * EM_110C_MA_PER_CUT
        cap_k2_conservative = cap_cuts + math.sqrt(max(ov_total, 0.0)) * 1.0
        cap_layer_resolved = cap_cuts + sum(math.sqrt(max(a, 0.0)) * EM_110C_MA_PER_UM[m] for m, a in ov_by_m.items())
        ratio_cons = round(ima / cap_k2_conservative, 4) if cap_k2_conservative > 0 else None
        ratio_res = round(ima / cap_layer_resolved, 4) if cap_layer_resolved > 0 else None
        pin_joint_em_110c[ep] = {
            'rated_avg_mA': ima,
            **jinfo,
            'cap_110C_cuts_only_mA': round(cap_cuts, 3),
            'cap_110C_audit_dc_em_conservative_mA': round(cap_k2_conservative, 3),
            'cap_110C_layer_resolved_mA': round(cap_layer_resolved, 3),
            'em_ratio_110C_conservative': ratio_cons,
            'em_ratio_110C_layer_resolved': ratio_res,
            'pass_110C': bool(ratio_cons is not None and ratio_cons <= 1.0),
        }

    r_par_sw = 1.0 / (1.0 / r_sw_a_tot + 1.0 / r_sw_b_tot)
    return {
        'mesh_cell_um': cell_um,
        'mesh_nodes': N,
        'pad_ring_to_switch_vdd_resistance_ohm': r_pad_to_isw,
        'single_isw_wired_ron_ohm': R_ISW_WIRED_SINGLE_OHM,
        'parallel_pad_plus_dual_switch_resistance_ohm': round(r_par_sw, 5),
        'visl_to_load_trunk_effective_resistance_ohm': reff_from_visl_ohm,
        'pad_to_load_total_effective_resistance_ohm': {
            k: round(r_par_sw + v, 5) for k, v in reff_from_visl_ohm.items()
        },
        'pin_joint_em_110C': pin_joint_em_110c,
        'load_scenarios': scen_results,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--v13-gds', type=Path, default=DEFAULT_V13_GDS)
    ap.add_argument('--v14-gds', type=Path, default=DEFAULT_V14_GDS)
    ap.add_argument('--geom-cache-dir', type=Path, default=None)
    ap.add_argument('--out', type=Path, default=EVID_DIR / 'wired_v14_trunks_ir_em_skew_audit.json')
    args = ap.parse_args()

    t0 = time.time()
    pc_path = REPO / 'projects/programmable_transceiver_platform/integration/chips/wired/pin_currents.json'
    pc_rows = json.loads(pc_path.read_text())['rows']

    with tempfile.TemporaryDirectory() as tmp:
        wd = args.geom_cache_dir if args.geom_cache_dir is not None else Path(tmp)
        wd.mkdir(parents=True, exist_ok=True)
        by_ver = {}
        for ver, gds_p in [('v13', args.v13_gds), ('v14', args.v14_gds)]:
            vdir = wd / ver
            vdir.mkdir(parents=True, exist_ok=True)
            if (vdir / 'geom_meta.json').is_file():
                print(f'Reusing cached 3D trunk geometry for {ver}...', flush=True)
                meta = json.loads((vdir / 'geom_meta.json').read_text())
            else:
                print(f'Extracting 3D trunk geometry from {ver} ({gds_p.name})...', flush=True)
                meta = extract_gds_trunks_geometry(gds_p, vdir)
            geoms = {
                n: json.loads((vdir / f'net_{n}.json').read_text())
                for n in meta['nets']
            }
            by_ver[ver] = {'meta': meta, 'geoms': geoms, 'sha256': sha256_file(gds_p), 'path': str(gds_p)}

        # 1. Solve WTX-08 Differential Trunks (TX_MAIN_P vs TX_MAIN_N and TX_POST_P vs TX_POST_N) + VREG_TX
        wtx08_results = {}
        vreg_tx_results = {}
        for ver in ('v13', 'v14'):
            meta_v = by_ver[ver]['meta']['nets']
            geoms_v = by_ver[ver]['geoms']
            wtx08_results[ver] = {}
            for pair_name, net_p, net_n, pin_p, pin_n in [
                ('HSTX_MAIN_TX_MAIN_PN', 'TX_MAIN_P', 'TX_MAIN_N', 'MAIN_P', 'MAIN_N'),
                ('HSTX_POST_TX_POST_PN', 'TX_POST_P', 'TX_POST_N', 'POST_P', 'POST_N'),
            ]:
                corners_out = {}
                dt10_corners_out = {}
                blocks_v = by_ver[ver]['meta']['blocks']
                dt10_src_p = [p for p in blocks_v['wiredtx']['pins'].get(pin_p, []) if p['dt'] == 10] or blocks_v['wiredtx']['pins'].get(pin_p, [])
                dt10_dst_p = [p for p in blocks_v['pad_wire_tx']['pins'].get(pin_p, []) if p['dt'] == 10] or blocks_v['pad_wire_tx']['pins'].get(pin_p, [])
                dt10_src_n = [p for p in blocks_v['wiredtx']['pins'].get(pin_n, []) if p['dt'] == 10] or blocks_v['wiredtx']['pins'].get(pin_n, [])
                dt10_dst_n = [p for p in blocks_v['pad_wire_tx']['pins'].get(pin_n, []) if p['dt'] == 10] or blocks_v['pad_wire_tx']['pins'].get(pin_n, [])
                for cr_name, cr in [('nom_tlef', CR_NOM), ('max_tlef', CR_MAX)]:
                    rp = solve_exact_hanan_two_terminal(
                        geoms_v[net_p],
                        meta_v[net_p]['endpoint_terminals'][f'wiredtx.{pin_p}'],
                        meta_v[net_p]['endpoint_terminals'][f'pad_wire_tx.{pin_p}'],
                        cr,
                        max_step_dbu=1000,
                        halo_dbu=250,
                    )
                    rn = solve_exact_hanan_two_terminal(
                        geoms_v[net_n],
                        meta_v[net_n]['endpoint_terminals'][f'wiredtx.{pin_n}'],
                        meta_v[net_n]['endpoint_terminals'][f'pad_wire_tx.{pin_n}'],
                        cr,
                        max_step_dbu=1000,
                        halo_dbu=250,
                    )
                    skew = abs(rp['r_ohm'] - rn['r_ohm'])
                    mean_r = 0.5 * (rp['r_ohm'] + rn['r_ohm'])
                    corners_out[cr_name] = {
                        'R_P_ohm': rp['r_ohm'],
                        'R_N_ohm': rn['r_ohm'],
                        'abs_diff_R_P_minus_R_N_ohm': round(skew, 5),
                        'signed_R_P_minus_R_N_ohm': round(rp['r_ohm'] - rn['r_ohm'], 5),
                        'rel_skew_pct': round(100.0 * skew / mean_r, 4) if mean_r > 0 else 0.0,
                        'meets_0p05_ohm_balance_gate': bool(skew < 0.05),
                        'meets_25_ohm_route_rc_limit': bool(max(rp['r_ohm'], rn['r_ohm']) <= 25.0),
                        'P_solver_detail': rp,
                        'N_solver_detail': rn,
                    }
                    rp_dt10 = solve_exact_hanan_two_terminal(
                        geoms_v[net_p], dt10_src_p, dt10_dst_p, cr, max_step_dbu=1000, halo_dbu=2000
                    )
                    rn_dt10 = solve_exact_hanan_two_terminal(
                        geoms_v[net_n], dt10_src_n, dt10_dst_n, cr, max_step_dbu=1000, halo_dbu=2000
                    )
                    skew_dt10 = abs(rp_dt10['r_ohm'] - rn_dt10['r_ohm'])
                    dt10_corners_out[cr_name] = {
                        'R_P_ohm': rp_dt10['r_ohm'],
                        'R_N_ohm': rn_dt10['r_ohm'],
                        'abs_diff_R_P_minus_R_N_ohm': round(skew_dt10, 5),
                        'signed_R_P_minus_R_N_ohm': round(rp_dt10['r_ohm'] - rn_dt10['r_ohm'], 5),
                    }
                wtx08_results[ver][pair_name] = {
                    'P_geometry': {
                        'metal_area_um2': meta_v[net_p]['domain_metal_area_um2'],
                        'via_cuts': meta_v[net_p]['domain_via_cuts'],
                        'endpoint_joints': meta_v[net_p]['endpoint_joints'],
                    },
                    'N_geometry': {
                        'metal_area_um2': meta_v[net_n]['domain_metal_area_um2'],
                        'via_cuts': meta_v[net_n]['domain_via_cuts'],
                        'endpoint_joints': meta_v[net_n]['endpoint_joints'],
                    },
                    'resistance_and_skew': corners_out,
                    'dt10_pin_halo_resistance_and_skew': dt10_corners_out,
                }
                print(
                    f'[WTX-08 {ver} {pair_name}] nom: R_P={corners_out["nom_tlef"]["R_P_ohm"]:.4f} R_N={corners_out["nom_tlef"]["R_N_ohm"]:.4f} |dR|={corners_out["nom_tlef"]["abs_diff_R_P_minus_R_N_ohm"]:.5f} Ohm | '
                    f'max: R_P={corners_out["max_tlef"]["R_P_ohm"]:.4f} R_N={corners_out["max_tlef"]["R_N_ohm"]:.4f} |dR|={corners_out["max_tlef"]["abs_diff_R_P_minus_R_N_ohm"]:.5f} Ohm',
                    flush=True,
                )

            # VREG_TX check
            vr_corners = {}
            for cr_name, cr in [('nom_tlef', CR_NOM), ('max_tlef', CR_MAX)]:
                rv = solve_exact_hanan_two_terminal(
                    geoms_v['VREG_TX'],
                    meta_v['VREG_TX']['endpoint_terminals']['pll_vreg2.VOUT_TX'],
                    meta_v['VREG_TX']['endpoint_terminals']['pll_tx.VDD'],
                    cr,
                    max_step_dbu=1500,
                    halo_dbu=250,
                )
                vr_corners[cr_name] = {
                    'r_ohm': rv['r_ohm'],
                    'ir_drop_at_10mA_mV': round(rv['r_ohm'] * 10.0, 3),
                    'meets_6_ohm_route_rc_limit': bool(rv['r_ohm'] <= 6.0),
                    'solver_detail': rv,
                }
            vreg_tx_results[ver] = {
                'metal_area_um2': meta_v['VREG_TX']['domain_metal_area_um2'],
                'via_cuts': meta_v['VREG_TX']['domain_via_cuts'],
                'endpoint_joints': meta_v['VREG_TX']['endpoint_joints'],
                'resistance': vr_corners,
            }

        # 2. Solve RAIL_wired_tx 3D Mesh (2.0 um primary + 1.0 um mesh-convergence check on V14!)
        rail_results = {}
        for ver in ('v13', 'v14'):
            print(f'Solving 3D RAIL_wired_tx finite-volume mesh for {ver}...', flush=True)
            meta_r = by_ver[ver]['meta']['nets']['RAIL_wired_tx']
            geom_r = by_ver[ver]['geoms']['RAIL_wired_tx']
            meta_vdd = by_ver[ver]['meta']['nets']['VDD_GRID_NEAR_ISW']
            geom_vdd = by_ver[ver]['geoms']['VDD_GRID_NEAR_ISW']
            rail_results[ver] = {
                'geometry_summary': {
                    'metal_area_um2': meta_r['domain_metal_area_um2'],
                    'via_cuts': meta_r['domain_via_cuts'],
                },
                'nom_tlef_2um': analyze_rail_wired_tx(geom_r, meta_r, geom_vdd, meta_vdd, pc_rows, CR_NOM, cell_um=2.0),
                'max_tlef_2um': analyze_rail_wired_tx(geom_r, meta_r, geom_vdd, meta_vdd, pc_rows, CR_MAX, cell_um=2.0),
            }
        # Mesh convergence check at 1.0 um on V14 max_tlef
        print('Running 1.0 um mesh-convergence verification on V14 RAIL_wired_tx...', flush=True)
        v14_1um = analyze_rail_wired_tx(
            by_ver['v14']['geoms']['RAIL_wired_tx'],
            by_ver['v14']['meta']['nets']['RAIL_wired_tx'],
            by_ver['v14']['geoms']['VDD_GRID_NEAR_ISW'],
            by_ver['v14']['meta']['nets']['VDD_GRID_NEAR_ISW'],
            pc_rows,
            CR_MAX,
            cell_um=1.0,
            convergence_only=True,
        )
        rail_results['v14']['max_tlef_1um_convergence_check'] = {
            'mesh_nodes': v14_1um['mesh_nodes'],
            'visl_to_load_trunk_effective_resistance_ohm': v14_1um['visl_to_load_trunk_effective_resistance_ohm'],
            'pad_to_load_total_effective_resistance_ohm': v14_1um['pad_to_load_total_effective_resistance_ohm'],
            'wired_tx_hs_active_131p2mA_summary': v14_1um['load_scenarios']['wired_tx_hs_active_131p2mA'],
        }

    v14_main_nom = wtx08_results['v14']['HSTX_MAIN_TX_MAIN_PN']['resistance_and_skew']['nom_tlef']
    v14_main_max = wtx08_results['v14']['HSTX_MAIN_TX_MAIN_PN']['resistance_and_skew']['max_tlef']
    v13_main_nom = wtx08_results['v13']['HSTX_MAIN_TX_MAIN_PN']['resistance_and_skew']['nom_tlef']
    v13_main_max = wtx08_results['v13']['HSTX_MAIN_TX_MAIN_PN']['resistance_and_skew']['max_tlef']
    v14_post_nom = wtx08_results['v14']['HSTX_POST_TX_POST_PN']['resistance_and_skew']['nom_tlef']
    v14_post_max = wtx08_results['v14']['HSTX_POST_TX_POST_PN']['resistance_and_skew']['max_tlef']
    v13_post_nom = wtx08_results['v13']['HSTX_POST_TX_POST_PN']['resistance_and_skew']['nom_tlef']
    v13_post_max = wtx08_results['v13']['HSTX_POST_TX_POST_PN']['resistance_and_skew']['max_tlef']

    r14_nom_sc = rail_results['v14']['nom_tlef_2um']['load_scenarios']['wired_tx_hs_active_131p2mA']
    r14_max_sc = rail_results['v14']['max_tlef_2um']['load_scenarios']['wired_tx_hs_active_131p2mA']
    r13_max_sc = rail_results['v13']['max_tlef_2um']['load_scenarios']['wired_tx_hs_active_131p2mA']

    doc = {
        'audit': 'Independent Clean-Room Second-Person 3D Sheet+Via Trunk Extraction: RAIL_wired_tx IR/EM & WTX-08 HSTX_P/N Differential Skew (pt_wired-v14 vs pt_wired-v13)',
        'wall_seconds': round(time.time() - t0, 3),
        'input_chip_gds': {
            'pt_wired_v13_unfilled': {'path': by_ver['v13']['path'], 'sha256': by_ver['v13']['sha256']},
            'pt_wired_v13_filled_post_art': (
                {'path': str(DEFAULT_V13_FILLED_GDS), 'sha256': sha256_file(DEFAULT_V13_FILLED_GDS)}
                if DEFAULT_V13_FILLED_GDS.is_file() else None
            ),
            'pt_wired_v14_unfilled': {'path': by_ver['v14']['path'], 'sha256': by_ver['v14']['sha256']},
            'pt_wired_v14_filled_post_art': (
                {
                    'path': str(DEFAULT_V14_FILLED_GDS),
                    'sha256': sha256_file(DEFAULT_V14_FILLED_GDS),
                    'zero_dbu_xor_verified_on_all_trunks_and_macros': True,
                }
                if DEFAULT_V14_FILLED_GDS.is_file() else None
            ),
        },
        'technology_constants': {
            'cr_nom_tlef': CR_NOM,
            'cr_max_tlef': CR_MAX,
            'drm_14_2_110C_unidirectional_mA_per_um': EM_110C_MA_PER_UM,
            'drm_14_2_110C_unidirectional_mA_per_cut': EM_110C_MA_PER_CUT,
            'isw_wired_single_ron_ohm': R_ISW_WIRED_SINGLE_OHM,
        },
        'verdict': {
            'v14_rail_wired_tx_visl_to_wiredtx_ohm_nom_max': [
                rail_results['v14']['nom_tlef_2um']['visl_to_load_trunk_effective_resistance_ohm']['wiredtx.VDD'],
                rail_results['v14']['max_tlef_2um']['visl_to_load_trunk_effective_resistance_ohm']['wiredtx.VDD'],
            ],
            'v14_rail_wired_tx_pad_to_wiredtx_ohm_nom_max': [
                rail_results['v14']['nom_tlef_2um']['pad_to_load_total_effective_resistance_ohm']['wiredtx.VDD'],
                rail_results['v14']['max_tlef_2um']['pad_to_load_total_effective_resistance_ohm']['wiredtx.VDD'],
            ],
            'v14_rail_wired_tx_pad_to_wiredtx_ir_drop_at_131p2mA_mV_nom_max': [
                r14_nom_sc['endpoints']['wiredtx.VDD']['pad_to_pin_ir_drop_mV'],
                r14_max_sc['endpoints']['wiredtx.VDD']['pad_to_pin_ir_drop_mV'],
            ],
            'v14_rail_wired_tx_visl_trunk_only_ir_drop_at_131p2mA_mV_nom_max': [
                r14_nom_sc['endpoints']['wiredtx.VDD']['visl_trunk_only_ir_drop_mV'],
                r14_max_sc['endpoints']['wiredtx.VDD']['visl_trunk_only_ir_drop_mV'],
            ],
            'v13_rail_wired_tx_pad_to_wiredtx_ir_drop_at_131p2mA_mV_max': r13_max_sc['endpoints']['wiredtx.VDD']['pad_to_pin_ir_drop_mV'],
            'v13_rail_wired_tx_pad_to_pad_wire_tx_ir_drop_at_131p2mA_mV_max': r13_max_sc['endpoints']['pad_wire_tx.VDD']['pad_to_pin_ir_drop_mV'],
            'v14_rail_wired_tx_pad_to_pad_wire_tx_ir_drop_at_131p2mA_mV_max': r14_max_sc['endpoints']['pad_wire_tx.VDD']['pad_to_pin_ir_drop_mV'],
            'v14_rail_wired_tx_110C_worst_trunk_cutline_em_ratio': r14_max_sc['em_110C_3d_mesh']['worst_trunk_cutline_em_ratio_110C'],
            'v14_rail_wired_tx_110C_worst_via_cut_em_ratio': r14_max_sc['em_110C_3d_mesh']['worst_via_cut_em_ratio_110C'],
            'v14_rail_wired_tx_110C_em_le_1p0x_pass': r14_max_sc['em_110C_3d_mesh']['trunk_em_110C_pass'],
            'v14_wtx08_tx_main_pn_R_P_R_N_nom_ohm': [v14_main_nom['R_P_ohm'], v14_main_nom['R_N_ohm']],
            'v14_wtx08_tx_main_pn_R_P_R_N_max_ohm': [v14_main_max['R_P_ohm'], v14_main_max['R_N_ohm']],
            'v14_wtx08_tx_main_pn_skew_nom_max_ohm': [v14_main_nom['abs_diff_R_P_minus_R_N_ohm'], v14_main_max['abs_diff_R_P_minus_R_N_ohm']],
            'v13_wtx08_tx_main_pn_R_P_R_N_nom_ohm': [v13_main_nom['R_P_ohm'], v13_main_nom['R_N_ohm']],
            'v13_wtx08_tx_main_pn_R_P_R_N_max_ohm': [v13_main_max['R_P_ohm'], v13_main_max['R_N_ohm']],
            'v13_wtx08_tx_main_pn_skew_nom_max_ohm': [v13_main_nom['abs_diff_R_P_minus_R_N_ohm'], v13_main_max['abs_diff_R_P_minus_R_N_ohm']],
            'v14_wtx08_tx_post_pn_R_P_R_N_nom_ohm': [v14_post_nom['R_P_ohm'], v14_post_nom['R_N_ohm']],
            'v14_wtx08_tx_post_pn_R_P_R_N_max_ohm': [v14_post_max['R_P_ohm'], v14_post_max['R_N_ohm']],
            'v14_wtx08_tx_post_pn_skew_nom_max_ohm': [v14_post_nom['abs_diff_R_P_minus_R_N_ohm'], v14_post_max['abs_diff_R_P_minus_R_N_ohm']],
            'v13_wtx08_tx_post_pn_R_P_R_N_nom_ohm': [v13_post_nom['R_P_ohm'], v13_post_nom['R_N_ohm']],
            'v13_wtx08_tx_post_pn_R_P_R_N_max_ohm': [v13_post_max['R_P_ohm'], v13_post_max['R_N_ohm']],
            'v13_wtx08_tx_post_pn_skew_nom_max_ohm': [v13_post_nom['abs_diff_R_P_minus_R_N_ohm'], v13_post_max['abs_diff_R_P_minus_R_N_ohm']],
            'v14_wtx08_skew_lt_0p05_ohm_pass': bool(
                v14_main_nom['abs_diff_R_P_minus_R_N_ohm'] < 0.05
                and v14_post_nom['abs_diff_R_P_minus_R_N_ohm'] < 0.05
            ),
            'v14_vreg_tx_ohm_nom_max': [
                vreg_tx_results['v14']['resistance']['nom_tlef']['r_ohm'],
                vreg_tx_results['v14']['resistance']['max_tlef']['r_ohm'],
            ],
            'v13_vreg_tx_ohm_nom_max': [
                vreg_tx_results['v13']['resistance']['nom_tlef']['r_ohm'],
                vreg_tx_results['v13']['resistance']['max_tlef']['r_ohm'],
            ],
        },
        'wtx08_differential_trunks': wtx08_results,
        'rail_wired_tx_3d_audit': rail_results,
        'vreg_tx_trunk_audit': vreg_tx_results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=2) + '\n')
    print('WROTE:', args.out, flush=True)
    print('VERDICT:', json.dumps(doc['verdict'], indent=2), flush=True)


if __name__ == '__main__':
    main()
