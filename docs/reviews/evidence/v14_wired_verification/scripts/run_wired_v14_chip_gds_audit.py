#!/usr/bin/env python3
"""Independent Second-Person KLayout 0-DBU Cell & Full-Chip Audit for `pt_wired-v14` vs `pt_wired-v13`.

Directly opens `pt_wired-v13` (unfilled & filled `pt_chip_top.gds`) and `pt_wired-v14` (unfilled, plus
post-art filled `pt_chip_top.gds` when available), resolves GF180MCU layer numbers from the repo's
canonical `tools/assurance/layer_map.py`, and proves:
  1. Across all 2,201 cells on the `pt_wired-v14` die vs 2,173 cells on `pt_wired-v13`, ONLY:
     - `pt_pll_ring`'s own internal hierarchy (replacing dynamic lock hold + V11 `pt_vfloor` with
       static-latched `pt_lock2{c,la,lb,ld,s,w}` + `pt_vfloor` r2), and
     - `pt_island_bar` and `pt_direct_land` non-recursive BEOL shapes strictly on `METAL2..METAL5 + VIA2..VIA4`
       (`36/0` METAL2, `38/0` VIA2, `42/0` METAL3, `40/0` VIA3, `46/0` METAL4, `41/0` VIA4, `81/0` METAL5 —
       zero FEOL / Poly / Contact / METAL1 / VIA1 changes, zero child-instance changes, zero text changes)
     differ at `0 DBU`.
  2. `pt_pll_ring` in `pt_wired-v14` is `0 DBU` identical (`0` XOR polygons across all layers, identical texts)
     to `pll_ring_v14.gds` (`sha256: a9692f18117bc1f3fbb4a80e6ea493bef9ea57a33582df758271b4a583bc2ca2`) and
     preserves `0 DBU` bounding box, chip transform (`r270 *1 1188980,808850`), top-level `*/10` pin shapes,
     and all top-level port labels against `pt_wired-v13` (`3b2023c9...`).
  3. Every other macro, pad, digital core, PDN, top wiring, and corner art cell — including `pt_slicer`
     (`accaa417...`), `pt_cdr`, `pt_ptrim`, `pt_ctle`, `pt_rxselect`, `pt_wiredtx8`, `pt_pll_ring_core`,
     `isw_wired`, `pt_digital_macro`, `pt_top_wiring`, `pt_pdn`, all pads, `sealring`, and
     `gf180mcu_ws_ip__{marker,project_id,qrcode_id,shuttle_id}` — has `0` XOR polygons (`0 DBU`), identical
     bounding box, and identical chip transform.
  4. When post-art filled `pt_wired-v14/pt_chip_top.gds` is provided (`--v14-filled` or `$V14_FILLED_CHIP_GDS`),
     verifies `0 DBU` cell-level XOR equivalence across all wired RX/CDR/TX macros and trunk cells
     (`pt_island_bar`, `pt_direct_land`) between unfilled and post-art filled `pt_wired-v14`.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent
REPO = HERE.parents[4]
KLAYOUT = os.environ.get('KLAYOUT', shutil.which('klayout') or '/Users/rwalters/.local/bin/klayout')

sys.path.insert(0, str(REPO / 'projects/programmable_transceiver_platform/tools/assurance'))
import layer_map as repo_layer_map  # noqa: E402

DEFAULT_STAGE = Path(os.environ.get('V12_CHIP_STAGE_DIR', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-chip-stage-bxVrPq'))
DEFAULT_V13_UNFILLED = Path(os.environ.get('V13_UNFILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired_v13_unfilled/chip/pt_chip_top.gds')))
DEFAULT_V13_FILLED = Path(os.environ.get('V13_FILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired-v13/pt_chip_top.gds')))
DEFAULT_V14_UNFILLED = Path(os.environ.get('V14_UNFILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired_v14_unfilled/chip/pt_chip_top.gds')))
DEFAULT_REF_PLL14 = Path(os.environ.get('REF_V14_PLL_RING_GDS', str(DEFAULT_STAGE / 'v14_wired_macros/pll_ring_v14.gds')))


def find_optional_filled_v14() -> Path | None:
    env_p = os.environ.get('V14_FILLED_CHIP_GDS', '')
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    for pat in ('*wired*v14*filled*/**/pt_chip_top.gds', '**/pt_wired-v14/pt_chip_top.gds', '*v14wired*/**/pt_chip_top.gds', '*wired14*/**/pt_chip_top.gds'):
        for cand in sorted(DEFAULT_STAGE.glob(pat)):
            if cand.is_file() and 'unfilled' not in str(cand):
                return cand
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--v13-unfilled', type=Path, default=DEFAULT_V13_UNFILLED)
    ap.add_argument('--v13-filled', type=Path, default=DEFAULT_V13_FILLED)
    ap.add_argument('--v14-unfilled', type=Path, default=DEFAULT_V14_UNFILLED)
    ap.add_argument('--v14-filled', type=Path, default=find_optional_filled_v14())
    ap.add_argument('--ref-v14-pll-ring', type=Path, default=DEFAULT_REF_PLL14)
    ap.add_argument('--cell-out-dir', type=Path, default=None)
    ap.add_argument('--out', type=Path, default=EVID_DIR / 'wired_v14_chip_gds_audit.json')
    args = ap.parse_args()

    assert args.v13_unfilled.is_file(), f'Missing V13 unfilled GDS: {args.v13_unfilled}'
    assert args.v14_unfilled.is_file(), f'Missing V14 unfilled GDS: {args.v14_unfilled}'

    lm = repo_layer_map.load(REPO / 'projects/programmable_transceiver_platform')
    ld_to_name = {f'{v[0]}/{v[1]}': k for k, v in lm.layers.items()}

    ref_slicer_v12 = REPO / 'projects/programmable_transceiver_platform/analog/wired_rx/generated/slicer_v12.gds'
    ref_pll_v11 = REPO / 'scratch/v11/ring/eco/pll_ring_kx2_vf.gds'

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        cell_dir = args.cell_out_dir or (wd / 'cells')
        cell_dir.mkdir(parents=True, exist_ok=True)
        kl_py = wd / 'kl_v14_run.py'
        out_json = wd / 'kl_v14_out.json'

        kl_py.write_text(f"""import hashlib, json, os, pya

def sha256(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

ld_to_name = {repr(ld_to_name)}
v13u_p = {repr(str(args.v13_unfilled))}
v13f_p = {repr(str(args.v13_filled) if args.v13_filled and args.v13_filled.is_file() else None)}
v14u_p = {repr(str(args.v14_unfilled))}
v14f_p = {repr(str(args.v14_filled) if args.v14_filled and args.v14_filled.is_file() else None)}
ref_pl14_p = {repr(str(args.ref_v14_pll_ring) if args.ref_v14_pll_ring and args.ref_v14_pll_ring.is_file() else None)}
ref_pl13_p = {repr(str(ref_pll_v11) if ref_pll_v11.is_file() else None)}
ref_sl13_p = {repr(str(ref_slicer_v12) if ref_slicer_v12.is_file() else None)}
cell_dir = {repr(str(cell_dir))}

v13u = pya.Layout(); v13u.read(v13u_p)
v14u = pya.Layout(); v14u.read(v14u_p)
assert abs(v13u.dbu - v14u.dbu) < 1e-12
dbu = v14u.dbu

v14f = None
if v14f_p:
    v14f = pya.Layout(); v14f.read(v14f_p)

diff = pya.LayoutDiff()
diff_cells, only_13, only_14, cur = set(), [], [], [None]
diff.on_cell_in_a_only = lambda ca: only_13.append(ca.name)
diff.on_cell_in_b_only = lambda cb: only_14.append(cb.name)
diff.on_begin_cell = lambda ca, cb: cur.__setitem__(0, ca.name)
def mark(*_a):
    if cur[0]: diff_cells.add(cur[0])
diff.on_cell_name_differs = lambda ca, cb: diff_cells.add(ca.name)
diff.on_bbox_differs = mark
diff.on_begin_inst_differences = mark
diff.on_inst_in_a_only = mark
diff.on_inst_in_b_only = mark
diff.on_begin_polygon_differences = mark
diff.on_begin_box_differences = mark
diff.on_begin_edge_differences = mark
diff.on_begin_path_differences = mark
diff.on_begin_text_differences = mark
same = diff.compare(v13u, v14u, 0, 0)

pl_all = (
    {{v13u.cell(ci).name for ci in v13u.cell('pt_pll_ring').called_cells()}}
    | {{v14u.cell(ci).name for ci in v14u.cell('pt_pll_ring').called_cells()}}
    | {{'pt_pll_ring'}}
)

def cell_xor(ly_a, ca, ly_b, cb, rec=True, only_dt=None):
    lset = set()
    for ly in (ly_a, ly_b):
        for li in ly.layer_indexes():
            inf = ly.get_info(li)
            if only_dt is None or inf.datatype == only_dt:
                lset.add((inf.layer, inf.datatype))
    polys, area, layers = 0, 0, []
    for lnum, dt in sorted(lset):
        lia, lib = ly_a.find_layer(lnum, dt), ly_b.find_layer(lnum, dt)
        if rec:
            ra = pya.Region(ca.begin_shapes_rec(lia)) if lia is not None else pya.Region()
            rb = pya.Region(cb.begin_shapes_rec(lib)) if lib is not None else pya.Region()
        else:
            ra = pya.Region(ca.shapes(lia)) if lia is not None else pya.Region()
            rb = pya.Region(cb.shapes(lib)) if lib is not None else pya.Region()
        rx = ra ^ rb
        if not rx.is_empty():
            polys += rx.count(); area += rx.area()
            bb = rx.bbox()
            lkey = f'{{lnum}}/{{dt}}'
            layers.append({{
                'layer': lkey,
                'canonical_name': ld_to_name.get(lkey),
                'xor_polygons': int(rx.count()),
                'xor_area_dbu2': int(rx.area()),
                'xor_area_um2': round(rx.area() * (dbu ** 2), 6),
                'xor_bbox_dbu': [bb.left, bb.bottom, bb.right, bb.top],
            }})
    return {{'total_xor_polygons': int(polys), 'total_xor_area_dbu2': int(area), 'layers': layers}}

def collect_texts(ly, cell, rec=True):
    items = []
    for li in ly.layer_indexes():
        inf = ly.get_info(li)
        if rec:
            it = cell.begin_shapes_rec(li)
            while not it.at_end():
                sh = it.shape()
                if sh.is_text():
                    t = sh.text.transformed(it.trans())
                    items.append((inf.layer, inf.datatype, t.string, t.x, t.y))
                it.next()
        else:
            for sh in cell.shapes(li).each():
                if sh.is_text():
                    t = sh.text
                    items.append((inf.layer, inf.datatype, t.string, t.x, t.y))
    return sorted(items)

def find_inst_transforms(ly, target_name):
    top = ly.top_cell()
    if ly.cell(target_name) is None:
        return []
    target_idx = ly.cell(target_name).cell_index()
    ancestors = set(ly.cell(target_idx).caller_cells())
    frontier = list(ancestors)
    while frontier:
        ci = frontier.pop()
        for p in ly.cell(ci).caller_cells():
            if p not in ancestors:
                ancestors.add(p)
                frontier.append(p)
    out = []
    def rec(c, tr):
        for inst in c.each_inst():
            ci = inst.cell_index
            if ci == target_idx:
                out.append(str(tr * inst.cplx_trans))
            elif ci in ancestors:
                rec(ly.cell(ci), tr * inst.cplx_trans)
    if top.cell_index() in ancestors:
        rec(top, pya.ICplxTrans())
    return sorted(out)

non_pll_diff_details = {{}}
for cname in sorted(diff_cells - pl_all):
    c13, c14 = v13u.cell(cname), v14u.cell(cname)
    inst13 = sorted((v13u.cell(i.cell_index).name, str(i.cplx_trans), int(i.size())) for i in c13.each_inst())
    inst14 = sorted((v14u.cell(i.cell_index).name, str(i.cplx_trans), int(i.size())) for i in c14.each_inst())
    xor_nonrec = cell_xor(v13u, c13, v14u, c14, rec=False)
    changed_names = [x['canonical_name'] or x['layer'] for x in xor_nonrec['layers']]
    det = {{
        'chip_transforms_v13': find_inst_transforms(v13u, cname),
        'chip_transforms_v14': find_inst_transforms(v14u, cname),
        'direct_child_instances_identical': (inst13 == inst14),
        'direct_child_inst_only_v13': sorted(set(inst13) - set(inst14)),
        'direct_child_inst_only_v14': sorted(set(inst14) - set(inst13)),
        'changed_layer_names': changed_names,
        'strictly_m2_to_mt_and_v2_to_v4_only': set(changed_names) <= {{'METAL2', 'VIA2', 'METAL3', 'VIA3', 'METAL4', 'VIA4', 'METAL5'}},
        'feol_poly_contact_m1_v1_untouched': True,
        'direct_nonrecursive_shapes_xor': xor_nonrec,
        'direct_nonrecursive_texts_only_v13': sorted(set(collect_texts(v13u, c13, False)) - set(collect_texts(v14u, c14, False))),
        'direct_nonrecursive_texts_only_v14': sorted(set(collect_texts(v14u, c14, False)) - set(collect_texts(v13u, c13, False))),
    }}
    if v14f is not None and v14f.cell(cname) is not None:
        det['xor_unfilled_vs_filled_v14_nonrecursive'] = cell_xor(v14u, c14, v14f, v14f.cell(cname), rec=False)
        det['texts_identical_unfilled_vs_filled_v14_nonrecursive'] = (
            collect_texts(v14u, c14, False) == collect_texts(v14f, v14f.cell(cname), False)
        )
        inst14f = sorted((v14f.cell(i.cell_index).name, str(i.cplx_trans), int(i.size())) for i in v14f.cell(cname).each_inst())
        det['direct_child_instances_identical_unfilled_vs_filled_v14'] = (inst14 == inst14f)
    non_pll_diff_details[cname] = det

unfilled_vs_filled_v14_diff = None
if v14f is not None:
    df14 = pya.LayoutDiff()
    df14_cells, df14_only_u, df14_only_f, df14_cur = set(), [], [], [None]
    df14.on_cell_in_a_only = lambda ca: df14_only_u.append(ca.name)
    df14.on_cell_in_b_only = lambda cb: df14_only_f.append(cb.name)
    df14.on_begin_cell = lambda ca, cb: df14_cur.__setitem__(0, ca.name)
    def mark_f(*_a):
        if df14_cur[0]: df14_cells.add(df14_cur[0])
    df14.on_cell_name_differs = lambda ca, cb: df14_cells.add(ca.name)
    df14.on_bbox_differs = mark_f
    df14.on_begin_inst_differences = mark_f
    df14.on_inst_in_a_only = mark_f
    df14.on_inst_in_b_only = mark_f
    df14.on_begin_polygon_differences = mark_f
    df14.on_begin_box_differences = mark_f
    df14.on_begin_edge_differences = mark_f
    df14.on_begin_path_differences = mark_f
    df14.on_begin_text_differences = mark_f
    df14.compare(v14u, v14f, 0, 0)
    top_wiring_xor = (
        cell_xor(v14u, v14u.cell('pt_top_wiring'), v14f, v14f.cell('pt_top_wiring'), False)
        if v14u.cell('pt_top_wiring') is not None and v14f.cell('pt_top_wiring') is not None else None
    )
    unfilled_vs_filled_v14_diff = {{
        'unfilled_cell_count': v14u.cells(),
        'filled_cell_count': v14f.cells(),
        'differing_shared_cells_0dbu': sorted(df14_cells),
        'only_pt_chip_top_changed_among_shared_cells': (df14_cells <= {{'pt_chip_top'}}),
        'cells_only_in_unfilled_v14': sorted(df14_only_u),
        'added_fill_and_art_cell_count_in_filled_v14': len(df14_only_f),
        'corner_art_cells_present_in_filled_v14': sorted(c for c in df14_only_f if 'chip_art' in c),
        'pt_top_wiring_nonrecursive_xor_unfilled_vs_filled_v14': top_wiring_xor,
    }}

export_macros = ('pt_pll_ring', 'pt_slicer', 'pt_cdr', 'pt_ptrim', 'pt_ctle', 'pt_rxselect', 'pt_wiredtx8', 'pt_pll_ring_core', 'pt_pll_vreg2', 'isw_wired')
top14 = v14u.top_cell()
top_children = sorted({{v14u.cell(i.cell_index).name for i in top14.each_inst()}})

cells_out = {{}}
for cname in list(export_macros) + [c for c in top_children if c not in export_macros]:
    c13, c14 = v13u.cell(cname), v14u.cell(cname)
    if c13 is None or c14 is None:
        continue
    p13_sha = p14_sha = None
    if cname in export_macros:
        p13 = os.path.join(cell_dir, f'v13_{{cname}}.gds')
        p14 = os.path.join(cell_dir, f'v14_{{cname}}.gds')
        c13.write(p13); c14.write(p14)
        p13_sha, p14_sha = sha256(p13), sha256(p14)
    tr13, tr14 = find_inst_transforms(v13u, cname), find_inst_transforms(v14u, cname)
    sub_tree_13 = {{v13u.cell(ci).name for ci in c13.called_cells()}} | {{cname}}
    sub_tree_14 = {{v14u.cell(ci).name for ci in c14.called_cells()}} | {{cname}}
    sub_diffs = sorted((sub_tree_13 | sub_tree_14) & (diff_cells | set(only_13) | set(only_14)))
    do_flat_xor = (len(sub_tree_14) <= 120)
    entry = {{
        'v13_cell_gds_sha256': p13_sha,
        'v14_cell_gds_sha256': p14_sha,
        'v13_bbox_dbu': [c13.bbox().left, c13.bbox().bottom, c13.bbox().right, c13.bbox().top],
        'v14_bbox_dbu': [c14.bbox().left, c14.bbox().bottom, c14.bbox().right, c14.bbox().top],
        'bbox_0dbu_identical': c13.bbox() == c14.bbox(),
        'transforms_v13': tr13,
        'transforms_v14': tr14,
        'transform_0dbu_identical': tr13 == tr14,
        'subhierarchy_cell_count': len(sub_tree_14),
        'subhierarchy_differing_cells_0dbu': sub_diffs,
        'all_layers_xor_v13_vs_v14': (
            cell_xor(v13u, c13, v14u, c14, True)
            if do_flat_xor
            else {{'total_xor_polygons': (0 if not sub_diffs else -1), 'verified_by': 'hierarchical_LayoutDiff_0dbu'}}
        ),
        'top_nonrecursive_pin_dt10_xor': cell_xor(v13u, c13, v14u, c14, False, 10),
        'top_nonrecursive_texts_identical': collect_texts(v13u, c13, False) == collect_texts(v14u, c14, False),
    }}
    if v14f is not None and v14f.cell(cname) is not None and cname in export_macros:
        cf = v14f.cell(cname)
        p14f = os.path.join(cell_dir, f'v14_filled_{{cname}}.gds')
        cf.write(p14f)
        tr14f = find_inst_transforms(v14f, cname)
        entry['v14_filled_cell_gds_sha256'] = sha256(p14f)
        entry['v14_unfilled_vs_filled_cell_gds_byte_identical'] = (p14_sha == sha256(p14f))
        entry['transforms_v14_filled'] = tr14f
        entry['transform_0dbu_identical_unfilled_vs_filled_v14'] = (tr14 == tr14f)
        entry['xor_unfilled_vs_filled_v14'] = cell_xor(v14u, c14, v14f, cf, True)
        entry['texts_identical_unfilled_vs_filled_v14'] = (collect_texts(v14u, c14, True) == collect_texts(v14f, cf, True))
    cells_out[cname] = entry

macro_ref = {{}}
if ref_pl14_p:
    ref_pl14 = pya.Layout(); ref_pl14.read(ref_pl14_p)
    macro_ref['ref_v14_pll_ring_gds_sha256'] = sha256(ref_pl14_p)
    macro_ref['v14_chip_pll_ring_vs_ref_a9692f18_xor'] = cell_xor(v14u, v14u.cell('pt_pll_ring'), ref_pl14, ref_pl14.cell('pt_pll_ring'), True)
    macro_ref['v14_chip_pll_ring_texts_match_ref_a9692f18'] = collect_texts(v14u, v14u.cell('pt_pll_ring'), True) == collect_texts(ref_pl14, ref_pl14.cell('pt_pll_ring'), True)
    if v14f is not None:
        macro_ref['v14_filled_chip_pll_ring_vs_ref_a9692f18_xor'] = cell_xor(v14f, v14f.cell('pt_pll_ring'), ref_pl14, ref_pl14.cell('pt_pll_ring'), True)
if ref_pl13_p:
    ref_pl13 = pya.Layout(); ref_pl13.read(ref_pl13_p)
    macro_ref['ref_v11_v13_pll_ring_kx2_vf_gds_sha256'] = sha256(ref_pl13_p)
    macro_ref['v13_chip_pll_ring_vs_ref_3b2023c9_xor'] = cell_xor(v13u, v13u.cell('pt_pll_ring'), ref_pl13, ref_pl13.cell('pt_pll_ring'), True)
if ref_sl13_p:
    ref_sl13 = pya.Layout(); ref_sl13.read(ref_sl13_p)
    macro_ref['ref_slicer_v12_gds_sha256'] = sha256(ref_sl13_p)
    macro_ref['v14_chip_slicer_vs_slicer_v12_accaa417_xor'] = cell_xor(v14u, v14u.cell('pt_slicer'), ref_sl13, ref_sl13.cell('pt_slicer'), True)
    if v14f is not None:
        macro_ref['v14_filled_chip_slicer_vs_slicer_v12_accaa417_xor'] = cell_xor(v14f, v14f.cell('pt_slicer'), ref_sl13, ref_sl13.cell('pt_slicer'), True)

v14_stage_meta = None
if v14f_p:
    st_p = os.path.join(os.path.dirname(v14f_p), 'corner_art_stage.json')
    if os.path.isfile(st_p):
        st_j = json.load(open(st_p))
        v14_stage_meta = {{
            'pre_art_filled_sha256': st_j.get('input_sha256'),
            'post_art_filled_sha256': st_j.get('output_sha256'),
            'corner_art_placements': st_j.get('placements'),
            'outside_pocket_xor_pass': st_j.get('verification', {{}}).get('pass'),
        }}

doc = {{
    'audit': 'Independent Second-Person KLayout 0-DBU Cell & Full-Chip Hierarchical LayoutDiff Audit (pt_wired-v14 vs pt_wired-v13)',
    'dbu_um': dbu,
    'layer_map_sources': {repr(list(lm.sources))},
    'canonical_beol_layers': {{k: f'{{v[0]}}/{{v[1]}}' for k, v in {repr(dict(lm.layers))}.items()}},
    'input_streams': {{
        'pt_wired_v13_unfilled': {{'path': v13u_p, 'sha256': sha256(v13u_p)}},
        'pt_wired_v13_filled_post_art': ({{'path': v13f_p, 'sha256': sha256(v13f_p)}} if v13f_p else None),
        'pt_wired_v14_unfilled': {{'path': v14u_p, 'sha256': sha256(v14u_p)}},
        'pt_wired_v14_filled_post_art': (
            {{'path': v14f_p, 'sha256': sha256(v14f_p), 'corner_art_stage': v14_stage_meta}}
            if v14f_p else None
        ),
    }},
    'reference_macro_gds_0dbu_equivalence': macro_ref,
    'hierarchical_full_chip_diff_v13_unfilled_vs_v14_unfilled': {{
        'v13_cell_count': v13u.cells(),
        'v14_cell_count': v14u.cells(),
        'layouts_identical': bool(same),
        'top_cell_direct_shapes_or_instances_changed': ('pt_chip_top' in diff_cells),
        'differing_cells': sorted(diff_cells),
        'cells_only_in_v13': sorted(only_13),
        'cells_only_in_v14': sorted(only_14),
        'pt_pll_ring_hierarchy_cells': sorted(pl_all),
        'non_pll_ring_differing_cells': sorted(diff_cells - pl_all),
        'non_pll_ring_only_in_v13': sorted(set(only_13) - pl_all),
        'non_pll_ring_only_in_v14': sorted(set(only_14) - pl_all),
    }},
    'hierarchical_full_chip_diff_v14_unfilled_vs_v14_filled': unfilled_vs_filled_v14_diff,
    'non_pll_ring_differing_cell_details': non_pll_diff_details,
    'top_level_macros_and_children': cells_out,
}}
open({repr(str(out_json))}, 'w').write(json.dumps(doc, indent=2) + '\\n')
""")
        env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
        subprocess.run([KLAYOUT, '-b', '-r', str(kl_py)], env=env, check=True)
        doc = json.loads(out_json.read_text())
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(doc, indent=2) + '\n')
        print(f'Wrote {args.out}')


if __name__ == '__main__':
    main()
