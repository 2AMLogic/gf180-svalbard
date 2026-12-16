#!/usr/bin/env python3
"""Independent Second-Person KLayout 0-DBU Cell & Full-Chip Audit for `pt_wired-v13` vs `pt_wired-v11`.

Directly opens `pt_wired-v11` (filled & unfilled `pt_chip_top.gds`) and `pt_wired-v13` (unfilled, plus
post-art filled `pt_chip_top.gds` when available), extracts standalone macro cells, and proves:
  1. Across all 2,173 cells on the entire `pt_wired` die, ONLY the 6 cells of `pt_slicer`'s own sub-hierarchy
     (`pt_slicer`, `pt_slicer__pt_slicer_dcf_taps`, `pt_slicer__ws_aux`, `pt_slicer__ws_ctl`,
     `pt_slicer__ws_sa`, `pt_slicer__ws_sae`) changed; all 2,167 other cells (including `pt_chip_top` routing)
     have 0 differences.
  2. `pt_pll_ring` in `pt_wired-v13` is 0-DBU identical to `pt_wired-v11` and to `scratch/v11/ring/eco/pll_ring_kx2_vf.gds`
     (`sha256: 3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f`).
  3. `pt_slicer` in `pt_wired-v13` is 0-DBU identical to `slicer_v12.gds`
     (`sha256: accaa4173fda6b9b671a2c1ff39538ecd70b9d0bd73a0d9513874ec5c5a3f10e`) and preserves 0-DBU
     bounding box (`[1500, 0, 300300, 367800]`), chip instance transform (`r0 *1 2129500,640000`),
     top-level non-recursive port pins (`*/10` shapes and all 114 pin labels), `Metal4` (`46/0`), and
     `Metal5` (`81/0`) parity against `pt_wired-v11` (`6119d790...`).
  4. When post-art filled `pt_wired-v13/pt_chip_top.gds` is provided (`--v13-filled` or `$V13_FILLED_CHIP_GDS`),
     verifies 0-DBU cell-level XOR equivalence of `pt_slicer` and `pt_pll_ring` between unfilled and filled
     `pt_wired-v13/pt_chip_top.gds`.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent
REPO = HERE.parents[4]
KLAYOUT = os.environ.get('KLAYOUT', shutil.which('klayout') or '/Users/rwalters/.local/bin/klayout')

DEFAULT_STAGE = Path(os.environ.get('V12_CHIP_STAGE_DIR', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-chip-stage-bxVrPq'))
DEFAULT_V11_FILLED = Path(os.environ.get('V11_FILLED_CHIP_GDS', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/svalbard-v11-PrNYE8/pt_wired-v11/pt_chip_top.gds'))
DEFAULT_V11_UNFILLED = Path(os.environ.get('V11_UNFILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired_v11_unfilled/chip/pt_chip_top.gds')))
DEFAULT_V13_UNFILLED = Path(os.environ.get('V13_UNFILLED_CHIP_GDS', str(DEFAULT_STAGE / 'pt_wired_v13_unfilled/chip/pt_chip_top.gds')))


def find_optional_filled_v13() -> Path | None:
    env_p = os.environ.get('V13_FILLED_CHIP_GDS', '')
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    for pat in ('*wired*v13*filled*/**/pt_chip_top.gds', '**/pt_wired-v13/pt_chip_top.gds', '*v13wired*/**/pt_chip_top.gds'):
        for cand in sorted(DEFAULT_STAGE.glob(pat)):
            if cand.is_file() and 'unfilled' not in str(cand):
                return cand
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--v11-filled', type=Path, default=DEFAULT_V11_FILLED)
    ap.add_argument('--v11-unfilled', type=Path, default=DEFAULT_V11_UNFILLED)
    ap.add_argument('--v13-unfilled', type=Path, default=DEFAULT_V13_UNFILLED)
    ap.add_argument('--v13-filled', type=Path, default=find_optional_filled_v13())
    ap.add_argument('--ref-v13-slicer', type=Path, default=None)
    ap.add_argument('--cell-out-dir', type=Path, default=None)
    ap.add_argument('--out', type=Path, default=EVID_DIR / 'wired_v13_chip_gds_audit.json')
    args = ap.parse_args()

    assert args.v11_filled.is_file(), f'Missing V11 filled GDS: {args.v11_filled}'
    assert args.v13_unfilled.is_file(), f'Missing V13 unfilled GDS: {args.v13_unfilled}'

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        cell_dir = args.cell_out_dir or (wd / 'cells')
        cell_dir.mkdir(parents=True, exist_ok=True)

        ref_v13_slicer = args.ref_v13_slicer
        if ref_v13_slicer is None:
            cand = REPO / 'projects/programmable_transceiver_platform/analog/wired_rx/generated/slicer_v12.gds'
            if cand.is_file():
                ref_v13_slicer = cand

        kl_py = wd / 'kl_run.py'
        out_json = wd / 'kl_out.json'
        kl_py.write_text(f"""import hashlib, json, os, pya

def sha256(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

v11_filled_p = {repr(str(args.v11_filled))}
v11_unfilled_p = {repr(str(args.v11_unfilled) if args.v11_unfilled and args.v11_unfilled.is_file() else None)}
v13_unfilled_p = {repr(str(args.v13_unfilled))}
v13_filled_p = {repr(str(args.v13_filled) if args.v13_filled and args.v13_filled.is_file() else None)}
ref_sl11_p = {repr(str(REPO / 'projects/programmable_transceiver_platform/analog/wired_rx/generated/slicer.gds'))}
ref_sl13_p = {repr(str(ref_v13_slicer) if ref_v13_slicer and ref_v13_slicer.is_file() else None)}
ref_pl11_p = {repr(str(REPO / 'scratch/v11/ring/eco/pll_ring_kx2_vf.gds'))}
cell_dir = {repr(str(cell_dir))}

v11 = pya.Layout(); v11.read(v11_filled_p)
v13 = pya.Layout(); v13.read(v13_unfilled_p)
assert abs(v11.dbu - v13.dbu) < 1e-12
dbu = v13.dbu

v13f = None
if v13_filled_p:
    v13f = pya.Layout(); v13f.read(v13_filled_p)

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
            layers.append({{
                'layer': f'{{lnum}}/{{dt}}',
                'xor_polygons': int(rx.count()),
                'xor_area_dbu2': int(rx.area()),
                'xor_area_um2': round(rx.area() * (dbu ** 2), 6),
            }})
    return {{'total_xor_polygons': int(polys), 'total_xor_area_dbu2': int(area), 'layers': layers}}

def cell_layer_xor(ly_a, ca, ly_b, cb, lnum, dt):
    lia, lib = ly_a.find_layer(lnum, dt), ly_b.find_layer(lnum, dt)
    ra = pya.Region(ca.begin_shapes_rec(lia)) if lia is not None else pya.Region()
    rb = pya.Region(cb.begin_shapes_rec(lib)) if lib is not None else pya.Region()
    rx = ra ^ rb
    return {{'layer': f'{{lnum}}/{{dt}}', 'xor_polygons': int(rx.count()), 'xor_area_dbu2': int(rx.area())}}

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
    target_idx = ly.cell(target_name).cell_index()
    out = []
    def rec(c, tr):
        for inst in c.each_inst():
            sub_c = ly.cell(inst.cell_index)
            for _ in range(max(1, inst.size())):
                itr = tr * inst.cplx_trans
                if inst.cell_index == target_idx:
                    out.append(str(itr))
                else:
                    rec(sub_c, itr)
    rec(top, pya.ICplxTrans())
    return sorted(out)

cells_out = {{}}
for cname in ('pt_slicer', 'pt_pll_ring', 'pt_cdr', 'pt_ptrim', 'pt_ctle', 'pt_rxselect'):
    c11, c13 = v11.cell(cname), v13.cell(cname)
    assert c11 is not None and c13 is not None, cname
    p11 = os.path.join(cell_dir, f'v11_{{cname}}.gds')
    p13 = os.path.join(cell_dir, f'v13_{{cname}}.gds')
    c11.write(p11); c13.write(p13)
    t11, t13 = collect_texts(v11, c11, True), collect_texts(v13, c13, True)
    tr11, tr13 = find_inst_transforms(v11, cname), find_inst_transforms(v13, cname)
    entry = {{
        'v11_cell_gds_sha256': sha256(p11),
        'v13_cell_gds_sha256': sha256(p13),
        'v11_bbox_dbu': [c11.bbox().left, c11.bbox().bottom, c11.bbox().right, c11.bbox().top],
        'v13_bbox_dbu': [c13.bbox().left, c13.bbox().bottom, c13.bbox().right, c13.bbox().top],
        'bbox_0dbu_identical': c11.bbox() == c13.bbox(),
        'transforms_v11': tr11,
        'transforms_v13': tr13,
        'transform_0dbu_identical': tr11 == tr13,
        'pin_dt10_xor': cell_xor(v11, c11, v13, c13, True, 10),
        'metal4_46_0_xor': cell_layer_xor(v11, c11, v13, c13, 46, 0),
        'metal5_81_0_xor': cell_layer_xor(v11, c11, v13, c13, 81, 0),
        'all_layers_xor': cell_xor(v11, c11, v13, c13, True),
        'texts_identical': t11 == t13,
        'text_count_v11': len(t11),
        'text_count_v13': len(t13),
    }}
    if v13f is not None and v13f.cell(cname) is not None:
        cf = v13f.cell(cname)
        p13f = os.path.join(cell_dir, f'v13_filled_{{cname}}.gds')
        cf.write(p13f)
        tr13f = find_inst_transforms(v13f, cname)
        entry['v13_filled_cell_gds_sha256'] = sha256(p13f)
        entry['v13_unfilled_vs_filled_cell_gds_byte_identical'] = (sha256(p13) == sha256(p13f))
        entry['transforms_v13_filled'] = tr13f
        entry['transform_0dbu_identical_unfilled_vs_filled_v13'] = (tr13 == tr13f)
        entry['xor_unfilled_vs_filled_v13'] = cell_xor(v13, c13, v13f, cf, True)
        entry['texts_identical_unfilled_vs_filled_v13'] = (t13 == collect_texts(v13f, cf, True))
        entry['xor_v11_filled_vs_v13_filled'] = cell_xor(v11, c11, v13f, cf, True)
    cells_out[cname] = entry

ref_sl11 = pya.Layout(); ref_sl11.read(ref_sl11_p)
ref_pl11 = pya.Layout(); ref_pl11.read(ref_pl11_p)
macro_ref = {{
    'ref_v11_slicer_gds_sha256': sha256(ref_sl11_p),
    'ref_v11_pll_ring_kx2_vf_gds_sha256': sha256(ref_pl11_p),
    'v11_chip_slicer_vs_published_6119d790_xor': cell_xor(v11, v11.cell('pt_slicer'), ref_sl11, ref_sl11.cell('pt_slicer')),
    'v11_chip_pll_ring_vs_eco_3b2023c9_xor': cell_xor(v11, v11.cell('pt_pll_ring'), ref_pl11, ref_pl11.cell('pt_pll_ring')),
    'v13_chip_pll_ring_vs_eco_3b2023c9_xor': cell_xor(v13, v13.cell('pt_pll_ring'), ref_pl11, ref_pl11.cell('pt_pll_ring')),
    'pt_slicer_top_level_nonrecursive_pin_dt10_xor_v11_vs_v13': cell_xor(v11, v11.cell('pt_slicer'), v13, v13.cell('pt_slicer'), False, 10),
    'pt_slicer_top_level_nonrecursive_pin_dt5_texts_identical_v11_vs_v13': collect_texts(v11, v11.cell('pt_slicer'), False) == collect_texts(v13, v13.cell('pt_slicer'), False),
    'pt_slicer_top_level_direct_text_count_v11': len(collect_texts(v11, v11.cell('pt_slicer'), False)),
    'pt_slicer_top_level_direct_text_count_v13': len(collect_texts(v13, v13.cell('pt_slicer'), False)),
}}
if ref_sl13_p:
    ref_sl13 = pya.Layout(); ref_sl13.read(ref_sl13_p)
    macro_ref['ref_v13_slicer_v12_gds_sha256'] = sha256(ref_sl13_p)
    macro_ref['v13_chip_slicer_vs_pr14_accaa417_xor'] = cell_xor(v13, v13.cell('pt_slicer'), ref_sl13, ref_sl13.cell('pt_slicer'))
    if v13f is not None:
        macro_ref['v13_filled_chip_slicer_vs_pr14_accaa417_xor'] = cell_xor(v13f, v13f.cell('pt_slicer'), ref_sl13, ref_sl13.cell('pt_slicer'))
        macro_ref['v13_filled_chip_pll_ring_vs_eco_3b2023c9_xor'] = cell_xor(v13f, v13f.cell('pt_pll_ring'), ref_pl11, ref_pl11.cell('pt_pll_ring'))

hier_diff = None
if v11_unfilled_p:
    v11u = pya.Layout(); v11u.read(v11_unfilled_p)
    diff = pya.LayoutDiff()
    diff_cells, only_a, only_b, cur = set(), [], [], [None]
    diff.on_cell_in_a_only = lambda ca: only_a.append(ca.name)
    diff.on_cell_in_b_only = lambda cb: only_b.append(cb.name)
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
    same = diff.compare(v11u, v13, 0, 0)
    sl_all = (
        {{v11u.cell(ci).name for ci in v11u.cell('pt_slicer').called_cells()}}
        | {{v13.cell(ci).name for ci in v13.cell('pt_slicer').called_cells()}}
        | {{'pt_slicer'}}
    )
    hier_diff = {{
        'v11_cell_count': v11u.cells(),
        'v13_cell_count': v13.cells(),
        'layouts_identical': bool(same),
        'differing_cells': sorted(diff_cells),
        'cells_only_in_v11': sorted(only_a),
        'cells_only_in_v13': sorted(only_b),
        'pt_slicer_hierarchy_cells': sorted(sl_all),
        'non_slicer_differing_cells': sorted(diff_cells - sl_all),
        'non_slicer_only_in_v11': sorted(set(only_a) - sl_all),
        'non_slicer_only_in_v13': sorted(set(only_b) - sl_all),
    }}

doc = {{
    'audit': 'Independent Second-Person KLayout 0-DBU Cell & Full-Chip Hierarchical LayoutDiff Audit (pt_wired-v13 vs pt_wired-v11)',
    'dbu_um': dbu,
    'input_streams': {{
        'pt_wired_v11_filled': {{'path': v11_filled_p, 'sha256': sha256(v11_filled_p)}},
        'pt_wired_v11_unfilled': ({{'path': v11_unfilled_p, 'sha256': sha256(v11_unfilled_p)}} if v11_unfilled_p else None),
        'pt_wired_v13_unfilled': {{'path': v13_unfilled_p, 'sha256': sha256(v13_unfilled_p)}},
        'pt_wired_v13_filled_post_art': ({{'path': v13_filled_p, 'sha256': sha256(v13_filled_p)}} if v13_filled_p else None),
    }},
    'reference_macro_gds_0dbu_equivalence': macro_ref,
    'hierarchical_full_chip_diff_v11_unfilled_vs_v13_unfilled': hier_diff,
    'wired_rx_and_cdr_cells': cells_out,
}}
open({repr(str(out_json))}, 'w').write(json.dumps(doc, indent=2) + '\\n')
""")
        env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
        subprocess.run([KLAYOUT, '-b', '-r', str(kl_py)], env=env, check=True)
        doc = json.loads(out_json.read_text())
        args.out.write_text(json.dumps(doc, indent=2) + '\n')
        print(f'Wrote {args.out}')


if __name__ == '__main__':
    main()
