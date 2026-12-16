#!/usr/bin/env python3
"""Independent Second-Person KLayout `0 DBU` Cell & Chip Audit of `CNV-09`-Only `pt_rf-v12` (`841d0635...`).

Verifies `/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-chip-stage-bxVrPq/pt_rf_v12_cnv09_unfilled/chip/pt_chip_top.gds`
against `pt_rf_v11_unfilled/chip/pt_chip_top.gds` (`d18467c6...`), `pt_rf_v12_unfilled/chip/pt_chip_top.gds` (`e06e3474...`),
and `projects/programmable_transceiver_platform/analog/rf_rx/generated/{bbfilter_i,bbfilter_q}.gds`:
  - `pt_pll_ring`, `pt_rxmix_i`, `pt_rxmix_q`: `0` XOR polygons (`0 DBU`) vs `pt_rf-v11`.
  - `pt_bbfilter_i`, `pt_bbfilter_q`: `0` XOR polygons (`0 DBU`) vs published V12 `bbfilter_{i,q}.gds` AND vs 4-macro
    `pt_rf_v12_unfilled` (proving `0 DBU` equivalence to `chip_extracted_rcx/v12_chip_pt_bbfilter_{i,q}.rc.spice.gz`),
    plus `0 DBU` `Metal4` (`46/0`), `Metal5` (`81/0`), and `*/10` pin parity vs `pt_rf-v11`.
  - `pt_top_wiring` and `pt_pdn`: `0` XOR polygons (`0 DBU`) vs `pt_rf-v11`.

Writes `docs/reviews/evidence/v12_rf_verification/cnv09_only_chip_gds_audit.json`.
"""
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

STAGE_DIR = Path(os.environ.get('V12_CHIP_STAGE_DIR', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-chip-stage-bxVrPq'))
V11_GDS = STAGE_DIR / 'pt_rf_v11_unfilled/chip/pt_chip_top.gds'
V12_4M_GDS = STAGE_DIR / 'pt_rf_v12_unfilled/chip/pt_chip_top.gds'
V12_CNV09_GDS = STAGE_DIR / 'pt_rf_v12_cnv09_unfilled/chip/pt_chip_top.gds'
GEN_DIR = REPO / 'projects/programmable_transceiver_platform/analog/rf_rx/generated'


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    for p in (V11_GDS, V12_4M_GDS, V12_CNV09_GDS):
        assert p.is_file(), f'Missing GDS: {p}'

    with tempfile.TemporaryDirectory(prefix='v12-cnv09-gdsaudit-') as td:
        wd = Path(td)
        out_tmp = wd / 'audit.json'
        kl_py = wd / 'audit_kl.py'
        kl_py.write_text(f"""import json, pya

v11 = pya.Layout(); v11.read('{V11_GDS}')
v12_4m = pya.Layout(); v12_4m.read('{V12_4M_GDS}')
v12_c = pya.Layout(); v12_c.read('{V12_CNV09_GDS}')
bbf_i_pub = pya.Layout(); bbf_i_pub.read('{GEN_DIR / "bbfilter_i.gds"}')
bbf_q_pub = pya.Layout(); bbf_q_pub.read('{GEN_DIR / "bbfilter_q.gds"}')

assert abs(v11.dbu - v12_c.dbu) < 1e-12
dbu = v12_c.dbu

def cell_xor(ly_a, ca, ly_b, cb, filter_fn=None):
    lset = set()
    for ly in (ly_a, ly_b):
        for li in ly.layer_indexes():
            inf = ly.get_info(li)
            if filter_fn is None or filter_fn(inf.layer, inf.datatype):
                lset.add((inf.layer, inf.datatype))
    polys = 0
    dbu2 = 0
    layers = []
    for lnum, dt in sorted(lset):
        lia = ly_a.find_layer(lnum, dt)
        lib = ly_b.find_layer(lnum, dt)
        ra = pya.Region(ca.begin_shapes_rec(lia)) if lia is not None else pya.Region()
        rb = pya.Region(cb.begin_shapes_rec(lib)) if lib is not None else pya.Region()
        rx = ra ^ rb
        if not rx.is_empty():
            polys += int(rx.count())
            dbu2 += int(rx.area())
            layers.append({{'layer': f'{{lnum}}/{{dt}}', 'xor_polygons': int(rx.count()), 'xor_area_dbu2': int(rx.area()), 'xor_area_um2': round(rx.area() * (dbu ** 2), 6)}})
    return {{'total_xor_polygons': polys, 'total_xor_area_dbu2': dbu2, 'layers': layers}}

res = {{'untouched_v11_cells_in_cnv09_v12': {{}}, 'swapped_v12_cells_in_cnv09_v12': {{}}}}

for cname in ('pt_pll_ring', 'pt_rxmix_i', 'pt_rxmix_q', 'pt_top_wiring', 'pt_pdn', 'pt_lna'):
    x = cell_xor(v11, v11.cell(cname), v12_c, v12_c.cell(cname))
    assert x['total_xor_polygons'] == 0 and x['total_xor_area_dbu2'] == 0, (cname, x)
    res['untouched_v11_cells_in_cnv09_v12'][cname] = x

for cname, pub_ly in [('pt_bbfilter_i', bbf_i_pub), ('pt_bbfilter_q', bbf_q_pub)]:
    x_pub = cell_xor(v12_c, v12_c.cell(cname), pub_ly, pub_ly.cell(cname))
    x_4m = cell_xor(v12_c, v12_c.cell(cname), v12_4m, v12_4m.cell(cname))
    x_pins = cell_xor(v12_c, v12_c.cell(cname), v11, v11.cell(cname), lambda l, dt: dt == 10)
    x_m4m5 = cell_xor(v12_c, v12_c.cell(cname), v11, v11.cell(cname), lambda l, dt: (l, dt) in ((46, 0), (81, 0)))
    x_v11 = cell_xor(v12_c, v12_c.cell(cname), v11, v11.cell(cname))
    assert x_pub['total_xor_polygons'] == 0 and x_4m['total_xor_polygons'] == 0, (cname, x_pub, x_4m)
    assert x_pins['total_xor_polygons'] == 0 and x_m4m5['total_xor_polygons'] == 0, (cname, x_pins, x_m4m5)
    res['swapped_v12_cells_in_cnv09_v12'][cname] = {{
        'xor_vs_published_generated_gds': x_pub,
        'xor_vs_4macro_v12_chip_cell_used_for_magic678_rcx': x_4m,
        'pin_dt10_xor_vs_v11': x_pins,
        'm4_m5_xor_vs_v11': x_m4m5,
        'internal_all_layer_xor_vs_v11': x_v11,
    }}

open('{out_tmp}', 'w').write(json.dumps(res, indent=2) + '\\n')
print('CNV09_CHIP_GDS_AUDIT_PASS')
""")
        pr = subprocess.run([KLAYOUT, '-b', '-r', str(kl_py)], capture_output=True, text=True)
        assert pr.returncode == 0 and 'CNV09_CHIP_GDS_AUDIT_PASS' in pr.stdout, (pr.stdout + pr.stderr)[-600:]
        kl_res = json.loads(out_tmp.read_text())

    report = {
        'audit': 'Independent KLayout 0-DBU Cell & Top-Wiring Verification of Realigned CNV-09-Only pt_rf-v12 Chip GDS',
        'status': 'PASS',
        'gds_sha256': {
            'pt_rf_v11_unfilled_chip_top_gds': sha256_file(V11_GDS),
            'pt_rf_v12_4macro_unfilled_chip_top_gds': sha256_file(V12_4M_GDS),
            'pt_rf_v12_cnv09_only_unfilled_chip_top_gds': sha256_file(V12_CNV09_GDS),
            'published_bbfilter_i_gds': sha256_file(GEN_DIR / 'bbfilter_i.gds'),
            'published_bbfilter_q_gds': sha256_file(GEN_DIR / 'bbfilter_q.gds'),
        },
        **kl_res,
    }
    out_p = EVID_DIR / 'cnv09_only_chip_gds_audit.json'
    out_p.write_text(json.dumps(report, indent=2) + '\n')
    print(f'WROTE {out_p} (sha256={sha256_file(out_p)})')


if __name__ == '__main__':
    main()
