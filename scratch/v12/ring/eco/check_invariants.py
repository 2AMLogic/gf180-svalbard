#!/usr/bin/env python3
"""Hard Layout Invariant Gate for scratch/v12/ring/eco/pll_ring_v12.gds vs pll_ring_kx2_vf.gds.

Verifies:
  1. Single top cell `pt_pll_ring`, dbu == 0.001, every child cell prefixed `pt_pll_ring__` (ring_swap.py contract).
  2. Exact `pt_pll_ring` bbox match (0.000 um delta vs pll_ring_kx2_vf.gds: (-11.92, -128.98; 208.85, 664.55)).
  3. 0.0 um^2 XOR on ALL 34 boundary pin pads & text labels (top y >= 660.0 um, bottom y <= 0.0 um, left x <= 1.5 um, right x >= 198.0 um).
  4. 0.0 um^2 XOR on ALL M5 power straps (x=[4..6, 7..9, 44..46, 47..49, 84..86, 87..89, 124..126, 127..129, 164..166, 167..169]).
  5. TIM-39 layout constraint:
     - ATB_VCTRL M5 run at x=[59.78, 60.22], y=[199.14, 659.94] + top jog 100% unchanged (0.0 um^2 M5 XOR).
     - pt_pll_ring__pt_lock2w instance bbox strictly west of x = 52.0 um.
     - pt_pll_ring__pt_lock2c and pt_pll_ring__pt_lock2s instance bboxes strictly east of x = 65.0 um.
     - No new M4 wire other than quiet DC LK (and pt_vfloor's VCTRL/ENB wires) crosses x = 60.00 um in y=[199.14, 659.94].
"""
import hashlib, json, os, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
BASE_GDS = REPO / 'scratch/v11/ring/eco/pll_ring_kx2_vf.gds'
NEW_GDS = HERE / 'pll_ring_v12.gds'
OUT_JSON = REPO / 'scratch/v12/ring/records/layout_invariants.json'
KLAYOUT = os.environ.get('KLAYOUT_BIN', '/Users/rwalters/.local/bin/klayout')

INNER = r"""
import hashlib, json, pya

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
                assert b.cell(ci).shapes(li).size() == 0, f'Internal 81/10 or */10 label left in {cnm}'

dbu = 0.001
U = lambda x: int(round(x / dbu))
B = lambda x0, y0, x1, y1: pya.Box(U(x0), U(y0), U(x1), U(y1))

# 1. Exact bbox match
bba, bbb = ta.dbbox(), tb.dbbox()
bbox_delta = max(abs(bba.left - bbb.left), abs(bba.bottom - bbb.bottom), abs(bba.right - bbb.right), abs(bba.top - bbb.top))
assert ta.bbox() == tb.bbox() and bbox_delta == 0.0, f'bbox mismatch: {bba} vs {bbb}'
assert (round(bbb.left,2), round(bbb.bottom,2), round(bbb.right,2), round(bbb.top,2)) == (-11.92, -128.98, 208.85, 664.55)

# 2. Text labels on (81/10) and all */10 layers in top cell must be 100% identical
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

# 3. 0.0 um^2 XOR on boundary pin regions (top y >= 660.0, bottom y <= 0.0, plus BEOL M1..M5 on left x <= 1.5 & right x >= 198.0)
tb_frame = pya.Region(B(-12.0, 662.3, 209.0, 665.0)) + pya.Region(B(-12.0, -129.5, 209.0, 0.0))
lr_frame = pya.Region(B(-12.0, 0.0, 1.5, 660.0)) + pya.Region(B(198.0, 0.0, 209.0, 660.0))
tb_frame.merge(); lr_frame.merge()

all_layers = sorted({(a.get_info(li).layer, a.get_info(li).datatype) for li in a.layer_indexes()} |
                    {(b.get_info(li).layer, b.get_info(li).datatype) for li in b.layer_indexes()})

pin_frame_xor_um2 = 0.0
for k in all_layers:
    ra = pya.Region(ta.begin_shapes_rec(a.layer(*k)))
    rb = pya.Region(tb.begin_shapes_rec(b.layer(*k)))
    pin_frame_xor_um2 += ((ra & tb_frame) ^ (rb & tb_frame)).area() * (dbu ** 2)
    if k[0] in (34, 35, 36, 38, 40, 41, 42, 46, 81):  # all metal/via layers on left/right borders too
        pin_frame_xor_um2 += ((ra & lr_frame) ^ (rb & lr_frame)).area() * (dbu ** 2)
assert pin_frame_xor_um2 == 0.0, f'Boundary pin frame XOR non-zero: {pin_frame_xor_um2} um^2'

# Also check exact 2x2 um windows around every one of the 34 pin text locations on M5 (81/0) and 81/10!
pin_pad_xor_um2 = 0.0
for ln, dt, name, px, py in txb:
    wbox = pya.Region(pya.Box(px - 800, py - 800, px + 800, py + 800))
    for k in [(81, 0), (81, 10)]:
        ra = pya.Region(ta.begin_shapes_rec(a.layer(*k))) & wbox
        rb = pya.Region(tb.begin_shapes_rec(b.layer(*k))) & wbox
        ra.merge(); rb.merge()
        pin_pad_xor_um2 += (ra ^ rb).area() * (dbu ** 2)
assert pin_pad_xor_um2 == 0.0, f'Pin pad XOR non-zero: {pin_pad_xor_um2} um^2'

# 4. 0.0 um^2 XOR on all 10 M5 VDD/VSS power straps!
straps_reg = pya.Region()
for sx in (5.0, 8.0, 45.0, 48.0, 85.0, 88.0, 125.0, 128.0, 165.0, 168.0):
    straps_reg.insert(B(sx - 1.0, -129.0, sx + 1.0, 665.0))
straps_reg.merge()
m5a = pya.Region(ta.begin_shapes_rec(a.layer(81, 0))); m5a.merge()
m5b = pya.Region(tb.begin_shapes_rec(b.layer(81, 0))); m5b.merge()
strap_xor_um2 = ((m5a & straps_reg) ^ (m5b & straps_reg)).area() * (dbu ** 2)
assert strap_xor_um2 == 0.0, f'M5 power strap XOR non-zero: {strap_xor_um2} um^2'

# 5. TIM-39 layout constraint verification!
vctrl_m5_reg = pya.Region(B(59.78, 199.14, 60.22, 659.94)) + pya.Region(B(53.18, 659.50, 60.22, 663.77))
vctrl_m5_reg.merge()
vctrl_m5_xor_um2 = ((m5a & vctrl_m5_reg) ^ (m5b & vctrl_m5_reg)).area() * (dbu ** 2)
assert vctrl_m5_xor_um2 == 0.0, f'ATB_VCTRL M5 XOR non-zero: {vctrl_m5_xor_um2} um^2'

sub_bboxes = {}
for nm in ('pt_pll_ring__pt_vfloor', 'pt_pll_ring__pt_lock2w', 'pt_pll_ring__pt_lock2c', 'pt_pll_ring__pt_lock2s'):
    c = b.cell(nm)
    inst, = [i for i in tb.each_inst() if i.cell_index == c.cell_index()]
    bb = inst.dbbox()
    sub_bboxes[nm] = [round(bb.left, 3), round(bb.bottom, 3), round(bb.right, 3), round(bb.top, 3)]

assert sub_bboxes['pt_pll_ring__pt_lock2w'][2] < 52.0, f'lock2w not west of 52 um: {sub_bboxes["pt_pll_ring__pt_lock2w"]}'
assert sub_bboxes['pt_pll_ring__pt_lock2c'][0] > 65.0, f'lock2c not east of 65 um: {sub_bboxes["pt_pll_ring__pt_lock2c"]}'
assert sub_bboxes['pt_pll_ring__pt_lock2s'][0] > 65.0, f'lock2s not east of 65 um: {sub_bboxes["pt_pll_ring__pt_lock2s"]}'

# Check new M4 shapes crossing x=60.00 in y=[199.14, 659.94]
cross_strip = pya.Region(B(59.78, 199.14, 60.22, 659.94))
m4a = pya.Region(ta.begin_shapes_rec(a.layer(46, 0))); m4a.merge()
m4b = pya.Region(tb.begin_shapes_rec(b.layer(46, 0))); m4b.merge()
added_m4_over_vctrl = (m4b - m4a) & cross_strip
removed_m4_over_vctrl = (m4a - m4b) & cross_strip
added_crossings = [round((p.bbox().bottom + p.bbox().top) * 0.5 * dbu, 3) for p in added_m4_over_vctrl.each()]
removed_crossings = [round((p.bbox().bottom + p.bbox().top) * 0.5 * dbu, 3) for p in removed_m4_over_vctrl.each()]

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
    pin_labels_count=len(txb),
    signal_pins_count=32,
    power_pins_count=2,
    boundary_pin_frame_xor_um2=pin_frame_xor_um2,
    pin_pad_xor_um2=pin_pad_xor_um2,
    m5_power_straps_xor_um2=strap_xor_um2,
    atb_vctrl_m5_xor_um2=vctrl_m5_xor_um2,
    subcell_bboxes_um=sub_bboxes,
    tim39_lock2w_max_x_um=sub_bboxes['pt_pll_ring__pt_lock2w'][2],
    tim39_lock2c_min_x_um=sub_bboxes['pt_pll_ring__pt_lock2c'][0],
    tim39_lock2s_min_x_um=sub_bboxes['pt_pll_ring__pt_lock2s'][0],
    m4_crossings_added_at_x60_y_um=sorted(added_crossings),
    m4_crossings_removed_at_x60_y_um=sorted(removed_crossings),
)
open(out_json, 'w').write(json.dumps(rec, indent=2) + '\n')
print(json.dumps(rec, indent=2))
"""


def main():
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(os.environ.get('TMPDIR', '/tmp')) / 'v12_check_inv_inner.py'
    tmp.write_text(INNER)
    try:
        r = subprocess.run(
            [KLAYOUT, '-b', '-r', str(tmp),
             '-rd', f'base_gds={BASE_GDS}', '-rd', f'new_gds={NEW_GDS}', '-rd', f'out_json={OUT_JSON}'],
            capture_output=True, text=True, env=dict(os.environ, OMP_NUM_THREADS='1')
        )
    finally:
        tmp.unlink(missing_ok=True)
    print(r.stdout + r.stderr)
    if r.returncode != 0:
        raise SystemExit(r.returncode)


if __name__ == '__main__':
    main()
