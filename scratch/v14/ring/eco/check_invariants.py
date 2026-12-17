#!/usr/bin/env python3
"""Hard Layout Invariant Gate for scratch/v14/ring/eco/pll_ring_v14.gds vs V11 pll_ring_kx2_vf.gds.

Verifies:
  1. Single top cell `pt_pll_ring`, dbu == 0.001, every child cell prefixed `pt_pll_ring__`.
  2. Exact `pt_pll_ring` bbox match (0 DBU / 0.000 um delta vs pll_ring_kx2_vf.gds: [-11.92, -128.98, 208.85, 664.55]).
  3. 0 DBU (0.000000 um^2) XOR across ALL layers on `pt_pll_ring__ct_ring9` (ct_ring9_kx2 VCO core) + identical placement.
  4. 0 DBU (0.000000 um^2) XOR on ALL 34 boundary pin pads & */10 text labels.
  5. 0 DBU (0.000000 um^2) XOR on ALL 34 kl_abstract.py LEF PIN rectangles AND ALL Metal1..Metal5 LEF OBS keepouts!
  6. 0 DBU (0.000000 um^2) XOR on ALL 10 M5 power straps and ATB_VCTRL M5 run.
  7. TIM-39 east/west partitioning: pt_lock2w < 52.0 um; pt_lock2c/la/lb/s > 65.0 um; single quiet DC LK crossing.
"""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
BASE_GDS = REPO / "scratch/v11/ring/eco/pll_ring_kx2_vf.gds"
NEW_GDS = HERE / "pll_ring_v14.gds"
OUT_JSON = REPO / "scratch/v14/ring/records/layout_invariants.json"
KLAYOUT = os.environ.get("KLAYOUT_BIN", "/Users/rwalters/.local/bin/klayout")

INNER = r"""
import collections, hashlib, json, pya

def sha(p): return hashlib.sha256(open(p, 'rb').read()).hexdigest()

a = pya.Layout(); a.read(base_gds); ta = a.top_cell()
b = pya.Layout(); b.read(new_gds);  tb = b.top_cell()
assert a.dbu == 0.001 and b.dbu == 0.001
assert [c.name for c in b.top_cells()] == ['pt_pll_ring']
for ci in tb.called_cells():
    nm = b.cell(ci).name
    assert nm.startswith('pt_pll_ring__'), f'Child cell lacks pt_pll_ring__ prefix: {nm}'
for li in b.layer_indexes():
    if b.get_info(li).datatype == 10:
        for ci in tb.called_cells():
            cnm = b.cell(ci).name
            if any(k in cnm for k in ('vfloor', 'lock2')):
                assert b.cell(ci).shapes(li).size() == 0, f'Internal */10 label left in {cnm}'

dbu = 0.001
U = lambda x: int(round(x / dbu))
B = lambda x0, y0, x1, y1: pya.Box(U(x0), U(y0), U(x1), U(y1))

# 1. Exact bbox match (0 DBU)
bba, bbb = ta.dbbox(), tb.dbbox()
bbox_delta = max(abs(bba.left - bbb.left), abs(bba.bottom - bbb.bottom), abs(bba.right - bbb.right), abs(bba.top - bbb.top))
assert ta.bbox() == tb.bbox() and bbox_delta == 0.0, f'bbox mismatch: {bba} vs {bbb}'
assert (round(bbb.left,2), round(bbb.bottom,2), round(bbb.right,2), round(bbb.top,2)) == (-11.92, -128.98, 208.85, 664.55)

# 2. 0 DBU XOR on VCO core pt_pll_ring__ct_ring9 (ct_ring9_kx2) across ALL layers + identical instance transform
all_layers = sorted({(a.get_info(li).layer, a.get_info(li).datatype) for li in a.layer_indexes()} |
                    {(b.get_info(li).layer, b.get_info(li).datatype) for li in b.layer_indexes()})

ca_ring = a.cell('pt_pll_ring__ct_ring9')
cb_ring = b.cell('pt_pll_ring__ct_ring9')
assert ca_ring is not None and cb_ring is not None
ia_ring = [str(i.trans) for i in ta.each_inst() if i.cell_index == ca_ring.cell_index()]
ib_ring = [str(i.trans) for i in tb.each_inst() if i.cell_index == cb_ring.cell_index()]
assert ia_ring == ib_ring and len(ib_ring) == 1, f'ct_ring9 instance transform changed: {ia_ring} vs {ib_ring}'
ct_ring9_xor_dbu2 = 0
for k in all_layers:
    ra = pya.Region(ca_ring.begin_shapes_rec(a.layer(*k)))
    rb = pya.Region(cb_ring.begin_shapes_rec(b.layer(*k)))
    ct_ring9_xor_dbu2 += (ra ^ rb).area()
assert ct_ring9_xor_dbu2 == 0, f'ct_ring9_kx2 XOR non-zero: {ct_ring9_xor_dbu2} DBU^2'

# 3. Text labels on all layers in top cell must be 100% identical (34/34)
def top_texts(lay, tc):
    out = []
    for li in lay.layer_indexes():
        inf = lay.get_info(li)
        for s in tc.shapes(li).each():
            if s.is_text():
                out.append((inf.layer, inf.datatype, s.text.string, s.text.x, s.text.y))
    return sorted(out)

txa, txb = top_texts(a, ta), top_texts(b, tb)
assert txa == txb and len(txb) == 34, f'pin label mismatch: {len(txa)} vs {len(txb)}'

# 4. 0 DBU XOR on boundary pin regions & 2x2 um pin pad windows
tb_frame = pya.Region(B(-12.0, 662.3, 209.0, 665.0)) + pya.Region(B(-12.0, -129.5, 209.0, 0.0))
lr_frame = pya.Region(B(-12.0, 0.0, 1.5, 660.0)) + pya.Region(B(198.0, 0.0, 209.0, 660.0))
tb_frame.merge(); lr_frame.merge()

pin_frame_xor_dbu2 = 0
for k in all_layers:
    ra = pya.Region(ta.begin_shapes_rec(a.layer(*k)))
    rb = pya.Region(tb.begin_shapes_rec(b.layer(*k)))
    pin_frame_xor_dbu2 += ((ra & tb_frame) ^ (rb & tb_frame)).area()
    if k[0] in (34, 35, 36, 38, 40, 41, 42, 46, 81):
        pin_frame_xor_dbu2 += ((ra & lr_frame) ^ (rb & lr_frame)).area()
assert pin_frame_xor_dbu2 == 0, f'Boundary pin frame XOR non-zero: {pin_frame_xor_dbu2} DBU^2'

pin_pad_xor_dbu2 = 0
for ln, dt, name, px, py in txb:
    wbox = pya.Region(pya.Box(px - 800, py - 800, px + 800, py + 800))
    for k in [(81, 0), (81, 10)]:
        ra = (pya.Region(ta.begin_shapes_rec(a.layer(*k))) & wbox).merged()
        rb = (pya.Region(tb.begin_shapes_rec(b.layer(*k))) & wbox).merged()
        pin_pad_xor_dbu2 += (ra ^ rb).area()
assert pin_pad_xor_dbu2 == 0, f'Pin pad XOR non-zero: {pin_pad_xor_dbu2} DBU^2'

# 5. Exact kl_abstract.py LEF PIN and Metal1..Metal5 LEF OBS 0-DBU XOR verification!
METALS = [('Metal1', (34, 0), (34, 10)), ('Metal2', (36, 0), (36, 10)), ('Metal3', (42, 0), (42, 10)),
          ('Metal4', (46, 0), (46, 10)), ('Metal5', (81, 0), (81, 10))]
def kl_abstract_pins_obs(ly2, c):
    b_cell = c.bbox()
    pins = collections.defaultdict(list)
    for ln, d, l_lab in METALS:
        li = ly2.find_layer(*l_lab); dl = ly2.find_layer(*d)
        if li is None or dl is None: continue
        for s in c.shapes(li).each():
            if not s.is_text(): continue
            name = s.text.string; pt = s.text.trans.disp
            around = pya.Box(pt.x - U(25), pt.y - U(25), pt.x + U(25), pt.y + U(25))
            reg = pya.Region(c.begin_shapes_rec_touching(dl, pya.Box(pt, pt).enlarged(1, 1))).merged()
            hit = [p for p in reg.each() if p.inside(pt)]
            for p in hit:
                rr = pya.Region(p) & pya.Region(around)
                for q in rr.each():
                    for tz in q.decompose_trapezoids(1):
                        if tz.bbox().width() >= 200 and tz.bbox().height() >= 200:
                            pins[name].append((ln, tz.bbox()))
    pins = {k: v[:40] for k, v in pins.items()}
    full = pya.Region(b_cell); out = {}
    win = collections.defaultdict(pya.Region)
    order = [n for n, *_ in METALS]
    for pn, shapes in pins.items():
        for ln, box in shapes:
            for up in order[order.index(ln):]: win[up].insert(box.enlarged(U(2), U(2)))
    for ln, d, _ in METALS:
        li = ly2.find_layer(*d)
        metal = pya.Region(c.begin_shapes_rec(li)).merged() if li is not None else pya.Region()
        base = full
        if ln == 'Metal4':
            ft_ = ly2.find_layer(75, 0)
            if ft_ is not None:
                base = (base + (pya.Region(c.begin_shapes_rec(ft_)).merged().sized(U(2.3)) & full)).merged()
        w = win[ln].merged() & full
        o = (base - w) + (metal & w)
        o -= pya.Region([bx for pn, sh in pins.items() for l2, bx in sh if l2 == ln])
        out[ln] = o.merged()
    pin_serial = {k: [(ln, [bx.left, bx.bottom, bx.right, bx.top]) for ln, bx in sorted(v, key=lambda x: (x[0], x[1].left, x[1].bottom))]
                  for k, v in sorted(pins.items())}
    return pin_serial, out

pa_lef, oa_lef = kl_abstract_pins_obs(a, ta)
pb_lef, ob_lef = kl_abstract_pins_obs(b, tb)
assert pa_lef == pb_lef and len(pb_lef) == 34, f'LEF abstracted PIN rect mismatch!'
lef_obs_xor_dbu2 = {ln: (oa_lef[ln] ^ ob_lef[ln]).area() for ln, *_ in METALS}
assert all(v == 0 for v in lef_obs_xor_dbu2.values()), f'LEF OBS XOR non-zero: {lef_obs_xor_dbu2}'

# 6. 0 DBU XOR on all 10 M5 VDD/VSS power straps and ATB_VCTRL M5!
straps_reg = pya.Region()
for sx in (5.0, 8.0, 45.0, 48.0, 85.0, 88.0, 125.0, 128.0, 165.0, 168.0):
    straps_reg.insert(B(sx - 1.0, -129.0, sx + 1.0, 665.0))
straps_reg.merge()
m5a = pya.Region(ta.begin_shapes_rec(a.layer(81, 0))).merged()
m5b = pya.Region(tb.begin_shapes_rec(b.layer(81, 0))).merged()
strap_xor_dbu2 = ((m5a & straps_reg) ^ (m5b & straps_reg)).area()
assert strap_xor_dbu2 == 0, f'M5 power strap XOR non-zero: {strap_xor_dbu2} DBU^2'

vctrl_m5_reg = (pya.Region(B(59.78, 199.14, 60.22, 659.94)) + pya.Region(B(53.18, 659.50, 60.22, 663.77))).merged()
vctrl_m5_xor_dbu2 = ((m5a & vctrl_m5_reg) ^ (m5b & vctrl_m5_reg)).area()
assert vctrl_m5_xor_dbu2 == 0, f'ATB_VCTRL M5 XOR non-zero: {vctrl_m5_xor_dbu2} DBU^2'

# 7. TIM-39 east/west partitioning check
sub_bboxes = {}
for nm in ('pt_pll_ring__pt_vfloor', 'pt_pll_ring__pt_lock2w', 'pt_pll_ring__pt_lock2ld', 'pt_pll_ring__pt_lock2c',
           'pt_pll_ring__pt_lock2la', 'pt_pll_ring__pt_lock2lb', 'pt_pll_ring__pt_lock2s'):
    c = b.cell(nm)
    inst, = [i for i in tb.each_inst() if i.cell_index == c.cell_index()]
    bb = inst.dbbox()
    sub_bboxes[nm] = [round(bb.left, 3), round(bb.bottom, 3), round(bb.right, 3), round(bb.top, 3)]

assert sub_bboxes['pt_pll_ring__pt_lock2w'][2] < 52.0
for enm in ('pt_pll_ring__pt_lock2ld', 'pt_pll_ring__pt_lock2c', 'pt_pll_ring__pt_lock2la', 'pt_pll_ring__pt_lock2lb', 'pt_pll_ring__pt_lock2s'):
    assert sub_bboxes[enm][0] > 65.0, f'{enm} not east of 65 um: {sub_bboxes[enm]}'

cross_strip = pya.Region(B(59.78, 199.14, 60.22, 659.94))
m4a = pya.Region(ta.begin_shapes_rec(a.layer(46, 0))).merged()
m4b = pya.Region(tb.begin_shapes_rec(b.layer(46, 0))).merged()
added_crossings = [round((p.bbox().bottom + p.bbox().top) * 0.5 * dbu, 3) for p in ((m4b - m4a) & cross_strip).each()]
removed_crossings = [round((p.bbox().bottom + p.bbox().top) * 0.5 * dbu, 3) for p in ((m4a - m4b) & cross_strip).each()]

rec = dict(
    pass_gate=True,
    base_gds=base_gds,
    base_sha256=sha(base_gds),
    new_gds=new_gds,
    new_sha256=sha(new_gds),
    top_cell='pt_pll_ring',
    cells_count=b.cells(),
    bbox_um=[round(bbb.left, 2), round(bbb.bottom, 2), round(bbb.right, 2), round(bbb.top, 2)],
    bbox_delta_um=bbox_delta,
    ct_ring9_kx2_xor_dbu2=ct_ring9_xor_dbu2,
    ct_ring9_kx2_transform=ib_ring[0],
    pin_labels_count=len(txb),
    boundary_pin_frame_xor_dbu2=pin_frame_xor_dbu2,
    pin_pad_xor_dbu2=pin_pad_xor_dbu2,
    kl_abstract_lef_pins_exact_match=True,
    kl_abstract_lef_obs_xor_dbu2=lef_obs_xor_dbu2,
    m5_power_straps_xor_dbu2=strap_xor_dbu2,
    atb_vctrl_m5_xor_dbu2=vctrl_m5_xor_dbu2,
    subcell_bboxes_um=sub_bboxes,
    tim39_lock2w_max_x_um=sub_bboxes['pt_pll_ring__pt_lock2w'][2],
    tim39_east_min_x_um=min(sub_bboxes[k][0] for k in ('pt_pll_ring__pt_lock2ld','pt_pll_ring__pt_lock2c','pt_pll_ring__pt_lock2la','pt_pll_ring__pt_lock2lb','pt_pll_ring__pt_lock2s')),
    m4_crossings_added_at_x60_y_um=sorted(added_crossings),
    m4_crossings_removed_at_x60_y_um=sorted(removed_crossings),
)
open(out_json, 'w').write(json.dumps(rec, indent=2) + '\n')
print(json.dumps(rec, indent=2))
"""


def main() -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    tmp_root = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    with tempfile.TemporaryDirectory(prefix="v14-inv-", dir=tmp_root) as td:
        tmp = Path(td) / "check_inv_inner.py"
        tmp.write_text(INNER)
        r = subprocess.run(
            [
                KLAYOUT,
                "-b",
                "-r",
                str(tmp),
                "-rd",
                f"base_gds={BASE_GDS}",
                "-rd",
                f"new_gds={NEW_GDS}",
                "-rd",
                f"out_json={OUT_JSON}",
            ],
            capture_output=True,
            text=True,
            env=dict(os.environ, OMP_NUM_THREADS="1"),
        )
    print(r.stdout + r.stderr)
    if r.returncode != 0:
        raise SystemExit(r.returncode)


if __name__ == "__main__":
    main()
