#!/usr/bin/env python3
"""V12 Surgical In-Macro GDS ECO for pt_pll_ring -> scratch/v12/ring/eco/pll_ring_v12.gds.

Starting from scratch/v11/ring/eco/pll_ring_kx2_vf.gds (sha256 3b2023c9...):
  1. Replaces pt_pll_ring__pt_vfloor in-place at (40.0, 382.2) with pt_vfloor r2
     (split XPEN + constant-gate XPB + XCFG 4u x 4u MOS decap + XD1/XD2 m=4 + XFL m=2).
  2. Removes V11's broken 9-element ORUD = UP | DN lock detector in Row 17 (preserving XFB, XFB2,
     all 20 existing trunk antenna diodes including D14 on FB and D8 on EN, Row 17 M4 power rails,
     and all 34 boundary pins and M5 power straps).
  3. Inserts pt_lock2 respecting the TIM-39 layout constraint (ATB_VCTRL on vertical M5 at x=60.00 um,
     y=199.14..659.94 um):
     - pt_pll_ring__pt_lock2w at (0.0, 438.0) -> x in [1.50, 34.40] um (strictly west of x=52 um):
       switching UP/DN inverters (XLUI, XLDI) + non-overlap discharge (XLD1/XLD1B, XLD2/XLD2B, XLDE).
       UP crosses x=60 at y=169.64 um (30 um BELOW ATB_VCTRL's bottom y=199.14 um) and rises on a
       private M5 track at x=38.0 um; PEN rises on a private M5 track west of x=52 um from y=84.48 um;
       DN lands on its existing x=52.20 um M5 trunk (with the dead y>456 um upper stub trimmed, cutting
       DN-ATB_VCTRL coupling from 7.68 fF down to ~4.6 fF!).
     - pt_pll_ring__pt_lock2c at (120.0, 396.6) -> x in [121.50, 187.28] um (strictly east of x=65 um):
       XLU (0.75u/4u gated by PENB), 1.12 pF filter cap (XLC 4u x 10u + XLCB 10u x 10u m=2), XLK (ENB).
     - pt_pll_ring__pt_lock2s at (120.0, 284.1) -> x in [121.50, 185.80] um (strictly east of x=65 um):
       CMOS Schmitt trigger (XLSP1/XLSP2/XLSPF + XLSN1/XLSN2/XLSNF) + XLN (pt_t_nor2 -> LOCK).
     - ONLY the single quiet DC integrator wire LK crosses x=60.00 um!
"""
import hashlib, json, os, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
TIMING = REPO / 'projects/programmable_transceiver_platform/analog/timing'
BASE_GDS = REPO / 'scratch/v11/ring/eco/pll_ring_kx2_vf.gds'
OUT_GDS = HERE / 'pll_ring_v12.gds'

PDK_ROOT = Path(os.environ.get('PDK_ROOT', '/Users/rwalters/pdks/pdk-root'))
KLAYOUT = os.environ.get('KLAYOUT_BIN', '/Users/rwalters/.local/bin/klayout')
MAGIC = os.environ.get('MAGIC_BIN', 'magic')

sys.path.insert(0, str(TIMING))
import netlist
import layout_engine as le


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def run_magic_native(work, script, image=None, timeout=3600):
    work = Path(work)
    txt = (work / script).read_text()
    if 'gds write ' in txt and 'cif ostyle gdsii' not in txt:
        txt = txt.replace('gds write ', 'cif ostyle gdsii\ngds write ')
        (work / script).write_text(txt)
    env = dict(os.environ, PDK_ROOT=str(PDK_ROOT), OMP_NUM_THREADS='1')
    cmd = ['/bin/bash', '-c',
           f'ulimit -n 1024; cd "{work}" && "{MAGIC}" -dnull -noconsole '
           f'-rcfile "{PDK_ROOT}/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc" "{work / script}"']
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    (work / (script + '.log')).write_text(r.stdout + r.stderr)
    if r.returncode != 0:
        raise RuntimeError(f'Magic failed on {script}: {(r.stdout + r.stderr)[-800:]}')
    return r


def generate_subcells(work_root):
    le.docker_magic = run_magic_native
    sub_info = {}

    # 1. pt_vfloor r2 at (40.0, 382.2)
    m5_keep_vf = [(x - 40.0 - 0.8, x - 40.0 + 0.8)
                  for x in (51.0, 52.2, 60.0, 72.6, 93.0, 94.2, 106.2, 107.4, 108.6, 109.8, 111.0, 112.2)]
    w_vf = work_root / 'vfloor'
    w_vf.mkdir(parents=True, exist_ok=True)
    vp, vd = netlist.load(TIMING / 'vfloor.spice', 'pt_vfloor')
    rep_vf = le.generate(
        w_vf, 'pt_vfloor', vp, vd,
        rows=[
            ['GAP:0.55', 'PB', 'PEN', 'D1_0', 'D1_1', 'GAP:1.1', 'D1_2', 'D1_3', 'D2_0', 'D2_1'],
            ['GAP:1.75', 'FL_0', 'FL_1', 'CFG', 'D2_2', 'D2_3'],
        ],
        image='native-magic', em={'m5_keep': m5_keep_vf, ' strap_check': False}
    )
    # Re-run with em={} + m5_keep so report['routes'] is populated with exact track y coordinates!
    rep_vf = le.generate(
        w_vf, 'pt_vfloor', vp, vd,
        rows=[
            ['GAP:0.55', 'PB', 'PEN', 'D1_0', 'D1_1', 'GAP:1.1', 'D1_2', 'D1_3', 'D2_0', 'D2_1'],
            ['GAP:1.75', 'FL_0', 'FL_1', 'CFG', 'D2_2', 'D2_3'],
        ],
        image='native-magic', em={'m5_keep': m5_keep_vf}
    )
    assert le.drc_errors(rep_vf['drc_count_raw']) == 0, rep_vf['drc_count_raw']
    sub_info['vfloor'] = dict(gds=str(w_vf / 'pt_vfloor.gds'), cell='pt_vfloor', inst_cell='pt_pll_ring__pt_vfloor',
                              prefix='pt_pll_ring__vfloor__', ox=40.0, oy=382.2, report=rep_vf)

    # 2. pt_lock2w at (0.0, 438.0) -> x in [1.50, 34.40] < 52.0 um
    m5_keep_lw = [(x - 0.8, x + 0.8) for x in (21.0, 22.2, 23.4, 25.8, 34.2)]
    w_lw = work_root / 'lock2w'
    w_lw.mkdir(parents=True, exist_ok=True)
    sp_lw = w_lw / 'lock2w.spice'
    sp_lw.write_text((TIMING / 'timing_cells.spice').read_text() + """
.subckt pt_lock2w UP DN PEN LK VDD VSS
XLUI UP LUPB VDD VSS pt_t_inv1
XLDI DN LDNB VDD VSS pt_t_inv1
XLD1 LK UP LD1M VSS nfet_03v3 w=1.5u l=1u
XLD1B LD1M LDNB LDS VSS nfet_03v3 w=1.5u l=1u
XLD2 LK DN LD2M VSS nfet_03v3 w=1.5u l=1u
XLD2B LD2M LUPB LDS VSS nfet_03v3 w=1.5u l=1u
XLDE LDS PEN VSS VSS nfet_03v3 w=2u l=0.28u
.ends pt_lock2w
""")
    p_lw, d_lw = netlist.load(sp_lw, 'pt_lock2w')
    rep_lw = le.generate(
        w_lw, 'pt_lock2w', p_lw, d_lw,
        rows=[['LUI_P', 'LUI_N', 'LDI_P', 'LDI_N', 'LDE'], ['LD1', 'LD1B', 'LD2', 'LD2B']],
        image='native-magic', em={'m5_keep': m5_keep_lw}
    )
    assert le.drc_errors(rep_lw['drc_count_raw']) == 0, rep_lw['drc_count_raw']
    sub_info['lock2w'] = dict(gds=str(w_lw / 'pt_lock2w.gds'), cell='pt_lock2w', inst_cell='pt_pll_ring__pt_lock2w',
                              prefix='pt_pll_ring__lock2w__', ox=0.0, oy=438.0, report=rep_lw)

    # 3. pt_lock2c at (120.0, 396.6) -> x in [121.50, 187.28] > 65.0 um
    w_lc = work_root / 'lock2c'
    w_lc.mkdir(parents=True, exist_ok=True)
    sp_lc = w_lc / 'lock2c.spice'
    sp_lc.write_text("""
.subckt pt_lock2c LK PENB ENB VDD VSS
XLU LK PENB VDD VDD pfet_03v3 w=0.75u l=4u
XLC VSS LK VSS VSS nfet_03v3 w=4u l=10u
XLCB VSS LK VSS VSS nfet_03v3 w=10u l=10u m=2
XLK LK ENB VSS VSS nfet_03v3 w=1u l=0.28u
.ends pt_lock2c
""")
    p_lc, d_lc = netlist.load(sp_lc, 'pt_lock2c')
    rep_lc = le.generate(w_lc, 'pt_lock2c', p_lc, d_lc, max_row_width=100.0, image='native-magic', em={})
    assert le.drc_errors(rep_lc['drc_count_raw']) == 0, rep_lc['drc_count_raw']
    sub_info['lock2c'] = dict(gds=str(w_lc / 'pt_lock2c.gds'), cell='pt_lock2c', inst_cell='pt_pll_ring__pt_lock2c',
                              prefix='pt_pll_ring__lock2c__', ox=120.0, oy=396.6, report=rep_lc)

    # 4. pt_lock2s at (120.0, 284.1) -> x in [121.50, 185.80] > 65.0 um
    w_ls = work_root / 'lock2s'
    w_ls.mkdir(parents=True, exist_ok=True)
    sp_ls = w_ls / 'lock2s.spice'
    sp_ls.write_text((TIMING / 'timing_cells.spice').read_text() + """
.subckt pt_lock2s LK ENB LOCK VDD VSS
XLSP1 LSP LK VDD VDD pfet_03v3 w=2u l=0.28u
XLSP2 LKB LK LSP VDD pfet_03v3 w=2u l=0.28u
XLSPF VSS LKB LSP VDD pfet_03v3 w=2u l=0.28u
XLSN1 LSN LK VSS VSS nfet_03v3 w=2u l=0.28u
XLSN2 LKB LK LSN VSS nfet_03v3 w=2u l=0.28u
XLSNF VDD LKB LSN VSS nfet_03v3 w=2u l=0.28u
XLN LKB ENB LOCK VDD VSS pt_t_nor2
XLKP LK LKB VDD VDD pfet_03v3 w=0.42u l=4u
.ends pt_lock2s
""")
    p_ls, d_ls = netlist.load(sp_ls, 'pt_lock2s')
    rep_ls = le.generate(w_ls, 'pt_lock2s', p_ls, d_ls, max_row_width=100.0, image='native-magic', em={})
    assert le.drc_errors(rep_ls['drc_count_raw']) == 0, rep_ls['drc_count_raw']
    sub_info['lock2s'] = dict(gds=str(w_ls / 'pt_lock2s.gds'), cell='pt_lock2s', inst_cell='pt_pll_ring__pt_lock2s',
                              prefix='pt_pll_ring__lock2s__', ox=120.0, oy=284.1, report=rep_ls)

    return sub_info


KLAYOUT_MERGE_SCRIPT = r"""
import json, pya

cfg = json.loads(open(cfg_json).read())
dbu = 0.001
U = lambda x: int(round(x / dbu))
B = lambda x0, y0, x1, y1: pya.Box(U(x0), U(y0), U(x1), U(y1))

l = pya.Layout()
l.read(cfg['base_gds'])
t = l.top_cell()
assert t.name == 'pt_pll_ring'
orig_bbox = t.bbox()

# 1. Remove old V11 pt_pll_ring__pt_vfloor instance + its 5 top-level M4/V4 shapes, AND old Row 17 lock detector
vf_old = l.cell('pt_pll_ring__pt_vfloor')
for inst in list(t.each_inst()):
    bb = inst.dbbox()
    if inst.cell_index == vf_old.cell_index():
        t.erase(inst)
    elif bb.bottom >= 640.0 and bb.left >= 27.0:
        t.erase(inst)

l.delete_cell_rec(vf_old.cell_index())

old_m4 = [B(50.0, 411.98, 60.31, 412.38), B(42.8, 393.62, 43.45, 394.02), B(42.8, 393.62, 107.71, 394.02)]
old_v4 = [B(59.87, 412.05, 60.13, 412.31), B(107.27, 393.69, 107.53, 393.95)]
for li, bxs in [(l.layer(46, 0), old_m4), (l.layer(41, 0), old_v4)]:
    for s in list(t.shapes(li).each()):
        if not s.is_text() and s.bbox() in bxs:
            t.shapes(li).erase(s)

# Tighten diode keep boxes so old M3 risers at x=82.35..82.75 and x=117.19..117.59 are cleanly removed
# while D14 (stack x=81.375..81.975, tap x=82.775..83.375, y=652.37..652.97) and
# D8 (stack x=115.675..116.275, tap x=117.075..117.675, y=659.57..660.17) stay 100% intact!
d14_stack = B(81.35, 652.35, 82.00, 653.00)
d14_tap   = B(82.76, 652.35, 83.40, 653.00)
d8_stack  = B(115.65, 659.55, 116.30, 660.20)
d8_tap    = B(117.05, 659.55, 117.70, 660.20)

for ln in (34, 35, 36, 38, 42, 40):
    li = l.layer(ln, 0)
    for s in list(t.shapes(li).each()):
        if s.is_text(): continue
        b = s.bbox()
        if b.top >= U(640.0) and b.right >= U(27.0):
            # Keep only shapes strictly inside one of the 4 diode/tap boxes!
            if any(b.inside(kbox) for kbox in (d14_stack, d14_tap, d8_stack, d8_tap)):
                continue
            t.shapes(li).erase(s)

li4 = l.layer(46, 0)
for s in list(t.shapes(li4).each()):
    if s.is_text(): continue
    b = s.bbox()
    if b.bottom >= U(653.8) and b.right >= U(27.0):
        if abs(b.bottom - U(659.67)) <= 5:
            t.shapes(li4).erase(s)
            t.shapes(li4).insert(B(115.775, 659.670, 147.200, 660.070))
        else:
            t.shapes(li4).erase(s)

li_v4 = l.layer(41, 0)
for s in list(t.shapes(li_v4).each()):
    if s.is_text(): continue
    b = s.bbox()
    if b.bottom >= U(654.0) and b.right >= U(27.0):
        if abs(b.bottom - U(659.74)) <= 5:
            continue
        t.shapes(li_v4).erase(s)

# Helper to query obstacle region in current layout (excluding dcf_taps)
def occ(k, box):
    r = pya.Region()
    it = t.begin_shapes_rec_touching(l.layer(*k), box)
    while not it.at_end():
        path = [l.cell(e.inst().cell_index).name for e in it.path()]
        if not any('dcf_taps' in p for p in path):
            pg = it.shape().polygon
            if pg is not None: r.insert(pg.transformed(it.trans()))
        it.next()
    return r & pya.Region(box)

def clear(k, box, sp=0.32):
    return occ(k, box.enlarged(U(sp), U(sp))).is_empty()

# 2. Import, strip port stubs/labels, uniquify, verify zero collision, and instantiate all 4 subcells!
port_tracks = {}  # (sub_key, net) -> [(global_y, global_x_lo, global_x_hi)]
all_new_dev = pya.Region()

for key in ('vfloor', 'lock2w', 'lock2c', 'lock2s'):
    info = cfg['subcells'][key]
    ox, oy = info['ox'], info['oy']
    rep = info['report']
    top_h = rep['size_um'][1]

    v = pya.Layout()
    v.read(info['gds'])
    sc = l.create_cell(info['inst_cell'])
    sc.copy_tree(v.cell(info['cell']))
    for inst in sc.each_inst():
        cc = l.cell(inst.cell_index)
        if not cc.name.startswith('pt_pll_ring__'):
            base_nm = cc.name.split('$')[0].replace(info['cell'] + '__', '')
            cc.name = info['prefix'] + base_nm

    # Strip all datatype==10 label shapes (prevents Magic 81/10 pin promotion!)
    for li in l.layer_indexes():
        if l.get_info(li).datatype == 10:
            for s in list(sc.shapes(li).each()):
                sc.shapes(li).erase(s)

    # Strip port M5 stubs at top edge (leaving internal 2-row M5 trunks up to their upper track Via4!)
    li_m5 = l.layer(81, 0)
    li_v4s = l.layer(41, 0)
    v4_reg = pya.Region(sc.shapes(li_v4s))
    for s in list(sc.shapes(li_m5).each()):
        if s.is_text(): continue
        b = s.bbox()
        if b.width() == U(2.0):
            # Trim 2.0 um M5 straps to [0, top_h] so no endcap protrudes past cell
            sc.shapes(li_m5).erase(s)
            sc.shapes(li_m5).insert(pya.Box(b.left, 0, b.right, U(top_h)))
        elif abs(b.top - U(top_h - 0.28)) <= U(0.6):
            v4_in = v4_reg & pya.Region(b)
            sc.shapes(li_m5).erase(s)
            if v4_in.count() <= 1:
                # 1-row port stub: remove its Via4 too!
                for vs in list(sc.shapes(li_v4s).each()):
                    if not vs.is_text() and vs.bbox().inside(b):
                        sc.shapes(li_v4s).erase(vs)
            else:
                # 2-row trunk + port stub: keep M5 only between lowest and highest track Via4!
                ys_lo = min(q.bbox().bottom for q in v4_in.each()) - U(0.09)
                ys_hi = max(q.bbox().top for q in v4_in.each()) + U(0.09)
                sc.shapes(li_m5).insert(pya.Box(b.left, ys_lo, b.right, ys_hi))

    # Record global M4 track coordinates for every track in this subcell
    for trk in rep['routes']['tracks']:
        gy = round(oy + trk['y'], 4)
        gx0 = round(ox + trk['lo'], 4)
        gx1 = round(ox + trk['hi'], 4)
        port_tracks.setdefault((key, trk['net']), []).append((gy, gx0, gx1))

    # Verify zero collision before inserting!
    tr_i = pya.Trans(U(ox), U(oy))
    for k_lay in [(21,0),(22,0),(30,0),(34,0),(35,0),(36,0),(38,0),(42,0),(40,0),(46,0),(41,0),(81,0)]:
        sr = pya.Region(sc.begin_shapes_rec(l.layer(*k_lay))).transformed(tr_i)
        sr.merge()
        if k_lay == (81, 0):
            for _, sx in rep['straps']:
                sr -= pya.Region(B(ox + sx - 1.0, oy - 0.5, ox + sx + 1.0, oy + top_h + 0.5))
        if k_lay == (41, 0):
            for _, sx in rep['straps']:
                sr -= pya.Region(B(ox + sx - 1.0, oy - 0.5, ox + sx + 1.0, oy + top_h + 0.5))
        if sr.is_empty(): continue
        sp = 1.5 if k_lay[0] in (21, 22, 30) else 0.30
        hit = sr.sized(U(sp)) & occ(k_lay, sr.bbox().enlarged(U(2.0), U(2.0)))
        assert hit.is_empty(), f'Collision inserting {key} on layer {k_lay}: {[str(p.bbox().to_dtype(dbu)) for p in hit.each()]}'

    t.insert(pya.CellInstArray(sc.cell_index(), tr_i))
    for kd in [(21,0),(22,0),(30,0),(31,0),(32,0),(204,0)]:
        all_new_dev += pya.Region(sc.begin_shapes_rec(l.layer(*kd))).transformed(tr_i)

print('All 4 subcells inserted cleanly! Port tracks:', json.dumps({f'{k[0]}.{k[1]}': v for k, v in port_tracks.items()}, indent=2))

# 3. Helper functions for clean M4 / V4 / M5 point-to-point routing with DRC clearance assertions!
m4_li, v4_li, m5_li = l.layer(46, 0), l.layer(41, 0), l.layer(81, 0)

def find_clean_m5_col(x_lo, x_hi, y0, y1, step=0.2):
    ylo, yhi = min(y0, y1) - 0.25, max(y0, y1) + 0.25
    n = int(round((x_hi - x_lo) / step))
    for i in range(n + 1):
        xc = round(x_lo + i * step, 3)
        bx = B(xc - 0.22, ylo, xc + 0.22, yhi)
        if clear((81, 0), bx, 0.48) and clear((41, 0), bx, 0.35):
            return xc
    raise RuntimeError(f'No clean M5 column in [{x_lo}, {x_hi}] for y=[{y0}, {y1}]')

def find_clean_m4_y(y_start, y_end, x0, x1, step=0.04, own_m4=None):
    xlo, xhi = min(x0, x1) - 0.22, max(x0, x1) + 0.22
    sgn = 1 if y_end >= y_start else -1
    n = int(round(abs(y_end - y_start) / step))
    for i in range(n + 1):
        yc = round(y_start + sgn * i * step, 3)
        bx = B(xlo, yc - 0.20, xhi, yc + 0.20)
        obs = occ((46, 0), bx.enlarged(U(0.34), U(0.34)))
        if own_m4 is not None:
            obs -= own_m4
        if obs.is_empty() and clear((40, 0), bx, 0.05) and clear((41, 0), bx, 0.32):
            return yc
    raise RuntimeError(f'No clean M4 track in y=[{y_start}, {y_end}] for x=[{x0}, {x1}]')

def add_v4(xc, yc, pad_m4=True, pad_m5=True):
    t.shapes(v4_li).insert(B(xc - 0.13, yc - 0.13, xc + 0.13, yc + 0.13))
    if pad_m4:
        t.shapes(m4_li).insert(B(xc - 0.21, yc - 0.20, xc + 0.21, yc + 0.20))
    if pad_m5:
        t.shapes(m5_li).insert(B(xc - 0.22, yc - 0.22, xc + 0.22, yc + 0.22))

def m4_clear(new_m4_reg, own_m4_reg, sp=0.295):
    qbx = new_m4_reg.bbox().enlarged(U(sp + 0.5), U(sp + 0.5))
    other = occ((46, 0), qbx) - own_m4_reg
    # Check Euclidean/box spacing >= sp (GF180 M4.2a = 0.28 um) and zero Via3 collision
    if not (new_m4_reg.sized(U(sp)) & other).is_empty():
        return False
    # Also ensure new M4 minus own M4 does not overlap any existing Via3 (40/0) or unintended Via4 (41/0)
    added = new_m4_reg - own_m4_reg
    if not added.is_empty():
        abx = added.bbox().enlarged(U(0.5), U(0.5))
        if not (added.sized(U(0.05)) & occ((40, 0), abx)).is_empty():
            return False
        if not (added.sized(U(0.05)) & occ((41, 0), abx)).is_empty():
            return False
    return True

def v4_clear(xc, yc, allow_v4_reg=None, sp=0.28):
    vbx = B(xc - 0.13, yc - 0.13, xc + 0.13, yc + 0.13)
    other = occ((41, 0), vbx.enlarged(U(sp + 0.3), U(sp + 0.3)))
    if allow_v4_reg is not None:
        other -= allow_v4_reg
    return (pya.Region(vbx).sized(U(sp)) & other).is_empty()

def get_own_track_m4(gy, gx0, gx1):
    # Collect the exact connected M4 shapes belonging to this subcell's track at (gy, gx0..gx1)
    seed = pya.Region(B(gx0 - 0.05, gy - 0.15, gx1 + 0.05, gy + 0.15))
    cand = occ((46, 0), B(gx0 - 0.6, gy - 0.30, gx1 + 0.6, gy + 0.30))
    cand.merge()
    own = pya.Region()
    for p in cand.each():
        pr = pya.Region(p)
        if not (pr & seed).is_empty():
            own += pr
    return own

def route_m4_to_m5(sub_key, net, target_m5_x):
    cands = sorted(port_tracks[(sub_key, net)], key=lambda q: -q[0])
    # 1. Try direct horizontal M4 extension on the same track y=gy!
    for gy, gx0, gx1 in cands:
        own = get_own_track_m4(gy, gx0, gx1)
        xlo, xhi = min(gx0, target_m5_x - 0.21), max(gx1, target_m5_x + 0.21)
        bx = B(xlo, gy - 0.20, xhi, gy + 0.20)
        new_reg = pya.Region(bx)
        if m4_clear(new_reg, own) and v4_clear(target_m5_x, gy):
            t.shapes(m4_li).insert(bx)
            add_v4(target_m5_x, gy)
            print(f'  routed {sub_key}.{net} directly at y={gy:.3f} -> M5 x={target_m5_x:.3f}')
            return gy

    # 2. Try L-jog or dogleg on M4 checking FULL M4 clearance on EVERY segment (lead + vertical + horizontal)!
    for gy, gx0, gx1 in cands:
        own = get_own_track_m4(gy, gx0, gx1)
        # Candidate jog X positions: track endpoint first, then step outward away from subcell!
        go_east = target_m5_x > gx1
        jxs = [round((gx1 + k * 0.4) if go_east else (gx0 - k * 0.4), 3) for k in range(0, 25)]
        jxs = [x for x in jxs if (x <= target_m5_x if go_east else x >= target_m5_x)]
        dys = []
        for k in range(1, 180):
            dys.extend([round(k * 0.04, 3), round(-k * 0.04, 3)])
        for jx in jxs:
            lead_bx = B(min(gx0, jx) - 0.20, gy - 0.20, max(gx1, jx) + 0.20, gy + 0.20)
            if not m4_clear(pya.Region(lead_bx), own):
                continue
            for dy in dys:
                yc = round(gy + dy, 3)
                if not v4_clear(target_m5_x, yc):
                    continue
                v_bx = B(jx - 0.20, min(gy, yc) - 0.20, jx + 0.20, max(gy, yc) + 0.20)
                h_bx = B(min(jx, target_m5_x) - 0.21, yc - 0.20, max(jx, target_m5_x) + 0.21, yc + 0.20)
                full_reg = pya.Region(lead_bx) + pya.Region(v_bx) + pya.Region(h_bx)
                full_reg.merge()
                if m4_clear(full_reg, own):
                    t.shapes(m4_li).insert(lead_bx)
                    t.shapes(m4_li).insert(v_bx)
                    t.shapes(m4_li).insert(h_bx)
                    add_v4(target_m5_x, yc)
                    print(f'  routed {sub_key}.{net} via clean M4 dogleg (jx={jx:.2f}, y={gy:.3f}->{yc:.3f}) -> M5 x={target_m5_x:.3f}')
                    return yc

    # 3. Fallback: hop vertically on a short clean M5 bridge column inside/near [gx0, gx1] to a clean M4 row yc!
    for gy, gx0, gx1 in cands:
        own = get_own_track_m4(gy, gx0, gx1)
        dys = []
        for k in range(2, 200):
            dys.extend([round(k * 0.04, 3), round(-k * 0.04, 3)])
        x_lo_b = min(gx0, target_m5_x)
        x_hi_b = max(gx1, target_m5_x)
        for dy in dys:
            yc = round(gy + dy, 3)
            if not v4_clear(target_m5_x, yc):
                continue
            for i in range(int(round((gx1 - gx0) / 0.2)) + 1):
                xb = round(gx0 + i * 0.2, 3)
                m5_bx = B(xb - 0.22, min(gy, yc) - 0.22, xb + 0.22, max(gy, yc) + 0.22)
                if not (clear((81, 0), m5_bx, 0.46) and v4_clear(xb, gy) and v4_clear(xb, yc)):
                    continue
                h_bx = B(min(xb, target_m5_x) - 0.21, yc - 0.20, max(xb, target_m5_x) + 0.21, yc + 0.20)
                pad_gy = B(xb - 0.21, gy - 0.20, xb + 0.21, gy + 0.20)
                if m4_clear(pya.Region(pad_gy), own) and m4_clear(pya.Region(h_bx), pya.Region()):
                    add_v4(xb, gy)
                    t.shapes(m5_li).insert(m5_bx)
                    add_v4(xb, yc)
                    t.shapes(m4_li).insert(h_bx)
                    add_v4(target_m5_x, yc)
                    print(f'  routed {sub_key}.{net} via M5 bridge x={xb:.2f} y={gy:.3f}->{yc:.3f} -> M5 x={target_m5_x:.3f}')
                    return yc

    raise RuntimeError(f'Failed to route {sub_key}.{net} -> M5 x={target_m5_x}')

# --- A. Route pt_vfloor (VCTRL -> ATB_VCTRL M5 @ x=60.00; ENB -> ENB M5 @ x=107.40) ---
route_m4_to_m5('vfloor', 'VCTRL', 60.00)
route_m4_to_m5('vfloor', 'ENB',   107.40)

# --- B. Route pt_lock2w (west of x=52 um: DN -> 52.20, UP -> private M5 west of 52, PEN -> private M5 west of 52) ---
# 1) DN: route to existing DN M5 @ x=52.20, and trim DN M5 above that Via4 (y_dn + 0.25 .. 656.49) to cut DN-ATB_VCTRL coupling!
y_dn = route_m4_to_m5('lock2w', 'DN', 52.20)
for s in list(t.shapes(m5_li).each()):
    if s.is_text(): continue
    b = s.bbox()
    if abs(b.left - U(51.98)) <= 5 and abs(b.right - U(52.42)) <= 5 and b.top > U(600.0):
        t.shapes(m5_li).erase(s)
        t.shapes(m5_li).insert(B(51.98, b.bottom * dbu, 52.42, y_dn + 0.25))
        print(f'  trimmed DN M5 (x=52.20) top from 656.49 -> {y_dn + 0.25:.3f} um!')

# 2) UP: extend existing UP M4 at y=169.64 (30 um BELOW ATB_VCTRL bottom y=199.14!) west to a clean M5 column in [36.0, 42.2]
y_up_target_hi = max(q[0] for q in port_tracks[('lock2w', 'UP')])
x_up_m5 = find_clean_m5_col(36.0, 42.2, 169.40, y_up_target_hi + 2.0)
# Verify M4 y=[169.44, 169.84] from x_up_m5 to 84.69 is clear!
up_low_m4 = B(x_up_m5 - 0.22, 169.44, 84.75, 169.84)
own_up_low = pya.Region(B(84.65, 169.40, 154.20, 169.88))
assert (occ((46, 0), up_low_m4.enlarged(U(0.32), U(0.32))) - own_up_low).is_empty(), 'UP low M4 blocked'
t.shapes(m4_li).insert(up_low_m4)
y_up_hi = route_m4_to_m5('lock2w', 'UP', x_up_m5)
t.shapes(m5_li).insert(B(x_up_m5 - 0.22, 169.42, x_up_m5 + 0.22, y_up_hi + 0.24))
add_v4(x_up_m5, 169.64)
# Trim dead upper tail of UP_108.6 above y=203.90 (its highest CP Via4 is at y=203.55..203.81)!
for s in list(t.shapes(m5_li).each()):
    if s.is_text(): continue
    b = s.bbox()
    if abs(b.left - U(108.38)) <= 5 and abs(b.right - U(108.82)) <= 5 and b.top > U(600.0):
        t.shapes(m5_li).erase(s)
        t.shapes(m5_li).insert(B(108.38, b.bottom * dbu, 108.82, 203.92))
        print(f'  routed UP on west M5 x={x_up_m5:.3f} (y=169.64..{y_up_hi:.3f}) and trimmed UP_108.6 top 655.05 -> 203.92!')

# 3) PEN: existing PEN M4 at y=[84.28, 84.68] already spans x=[6.83, 110.00]! Tap it west of x=42.5 on a clean M5 column!
y_pen_target_hi = max(q[0] for q in port_tracks[('lock2w', 'PEN')])
x_pen_m5 = find_clean_m5_col(35.8, 42.4, 84.24, y_pen_target_hi + 2.0)
y_pen_hi = route_m4_to_m5('lock2w', 'PEN', x_pen_m5)
t.shapes(m5_li).insert(B(x_pen_m5 - 0.22, 84.26, x_pen_m5 + 0.22, y_pen_hi + 0.24))
add_v4(x_pen_m5, 84.48)
print(f'  routed PEN on west M5 x={x_pen_m5:.3f} (y=84.48..{y_pen_hi:.3f})!')

# --- C. Route pt_lock2c & pt_lock2s (east of x=65 um: ENB, PENB, LOCK, and the SINGLE quiet DC LK wire!) ---
# 1) ENB for lock2c and lock2s -> existing ENB M5 @ x=107.40
route_m4_to_m5('lock2c', 'ENB', 107.40)
route_m4_to_m5('lock2s', 'ENB', 107.40)
# Trim dead top stub of ENB_107.4 above y=584.35 (highest remaining Via4 is 583.96..584.22)
for s in list(t.shapes(m5_li).each()):
    if s.is_text(): continue
    b = s.bbox()
    if abs(b.left - U(107.18)) <= 5 and abs(b.right - U(107.62)) <= 5 and b.top > U(600.0):
        t.shapes(m5_li).erase(s)
        t.shapes(m5_li).insert(B(107.18, b.bottom * dbu, 107.62, 584.32))

# 2) PENB for lock2c: existing PENB M4 at y=[85.00, 85.40] spans x=[3.05, 174.80]! Tap on a clean M5 column in [130.5, 150.5]
# (avoiding D8 diode at x=138.86..140.74)!
y_penb_target_hi = max(q[0] for q in port_tracks[('lock2c', 'PENB')])
x_penb_m5 = find_clean_m5_col(130.5, 149.0, 84.96, y_penb_target_hi + 2.0)
y_penb_hi = route_m4_to_m5('lock2c', 'PENB', x_penb_m5)
t.shapes(m5_li).insert(B(x_penb_m5 - 0.22, 84.98, x_penb_m5 + 0.22, y_penb_hi + 0.24))
add_v4(x_penb_m5, 85.20)
print(f'  routed PENB on east M5 x={x_penb_m5:.3f} (y=85.20..{y_penb_hi:.3f})!')

# 3) LOCK for lock2s: extend LOCK's dedicated M5 column x=[141.98, 142.42] downward from y=661.81 to lock2s.LOCK
# (staying strictly below y=661.81 so the boundary pin pad y=[661.81, 663.77] has 0.000 um^2 XOR!)
y_lock_lo = route_m4_to_m5('lock2s', 'LOCK', 142.20)
lock_ext = B(141.98, y_lock_lo - 0.22, 142.42, 661.81)
own_lock_pin = pya.Region(B(141.90, 661.75, 142.50, 663.85))
own_lock_v4  = pya.Region(B(141.90, y_lock_lo - 0.30, 142.50, y_lock_lo + 0.30))
assert (occ((81, 0), lock_ext.enlarged(U(0.45), U(0.0))) - own_lock_pin - own_lock_v4).is_empty(), 'LOCK M5 column blocked'
t.shapes(m5_li).insert(lock_ext)
print(f'  extended LOCK M5 (x=142.20) down from 661.81 -> {y_lock_lo:.3f}!')

# 4) LK: THE ONLY WIRE CROSSING x=60.00 um!
# Find a clean east M5 column x_lk_m5 in [131.0, 149.0] from lock2s (y~298) up to lock2w (y~468),
# connect lock2s.LK, lock2c.LK, and lock2w.LK (one quiet DC horizontal M4 across x=60.00 at y~466!) to x_lk_m5!
y_lk_lo_est = min(q[0] for q in port_tracks[('lock2s', 'LK')]) - 1.0
y_lk_hi_est = max(q[0] for q in port_tracks[('lock2w', 'LK')]) + 4.0
x_lk_m5 = find_clean_m5_col(131.0, 149.0, y_lk_lo_est, y_lk_hi_est)
y_lk_s = route_m4_to_m5('lock2s', 'LK', x_lk_m5)
y_lk_c = route_m4_to_m5('lock2c', 'LK', x_lk_m5)
y_lk_w = route_m4_to_m5('lock2w', 'LK', x_lk_m5)
t.shapes(m5_li).insert(B(x_lk_m5 - 0.22, min(y_lk_s, y_lk_c, y_lk_w) - 0.22, x_lk_m5 + 0.22, max(y_lk_s, y_lk_c, y_lk_w) + 0.22))
print(f'  routed quiet DC LK across x=60.00 at y={y_lk_w:.3f} -> east M5 x={x_lk_m5:.3f} (y={y_lk_s:.3f}..{y_lk_w:.3f})!')

# 4. Remove DCF substrate taps atomically (both 22/0 COMP and 31/0 Pplus by shared center) within 1.6 um of new FEOL devices
keep = all_new_dev.sized(U(1.6))
taps = l.cell('pt_pll_ring__pt_pll_ring_dcf_taps')
tt = [i for i in t.each_inst() if i.cell_index == taps.cell_index()][0].trans
drop_centers = set()
for k in [(22, 0), (31, 0), (32, 0)]:
    li = l.layer(*k)
    for s in list(taps.shapes(li).each()):
        if not (pya.Region(s.polygon.transformed(tt)) & keep).is_empty():
            c = s.bbox().center()
            drop_centers.add((c.x, c.y))
nt = 0
for k in [(22, 0), (31, 0), (32, 0)]:
    li = l.layer(*k)
    for s in list(taps.shapes(li).each()):
        c = s.bbox().center()
        if (c.x, c.y) in drop_centers:
            taps.shapes(li).erase(s)
            nt += 1
assert taps.shapes(l.layer(22, 0)).size() == taps.shapes(l.layer(31, 0)).size(), 'DCF tap COMP/Pplus mismatch!'
print('DCF tap shapes removed:', nt, 'remaining taps:', taps.shapes(l.layer(22, 0)).size())

# 5. Prune any unreferenced subcells (e.g. old p_pfet_03v3_w0p5_l5, p_nfet_03v3_w0p5_l2) so pt_pll_ring is the sole top cell!
called = set(t.called_cells()) | {t.cell_index()}
for ci in list(range(l.cells())):
    if l.is_valid_cell_index(ci) and ci not in called:
        l.delete_cell(ci)

assert [c.name for c in l.top_cells()] == ['pt_pll_ring'], [c.name for c in l.top_cells()]
assert all(l.cell(k).name.startswith('pt_pll_ring__') for k in t.called_cells()), 'unprefixed child cell!'
assert t.bbox() == orig_bbox, f'bbox changed: {t.dbbox()} vs {orig_bbox.to_dtype(dbu)}'

opts = pya.SaveLayoutOptions()
opts.gds2_write_timestamps = False
l.write(cfg['out_gds'], opts)
print('WROTE', cfg['out_gds'], 'top=', t.name, 'bbox=', t.dbbox(), 'cells=', l.cells())
"""


def main():
    assert sha256(BASE_GDS) == '3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f', 'unexpected base GDS'
    import tempfile
    tmp_root = os.environ.get('TMPDIR', '/tmp').rstrip('/')
    with tempfile.TemporaryDirectory(prefix='v12-ring-eco-', dir=tmp_root) as td:
        work_root = Path(td)
        print('Generating subcells with Magic...')
        subcells = generate_subcells(work_root)

        cfg_path = work_root / 'eco_cfg.json'
        cfg_path.write_text(json.dumps(dict(base_gds=str(BASE_GDS), out_gds=str(OUT_GDS), subcells=subcells), indent=1))
        merge_py = work_root / 'merge.py'
        merge_py.write_text(KLAYOUT_MERGE_SCRIPT)

        HERE.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([KLAYOUT, '-b', '-r', str(merge_py), '-rd', f'cfg_json={cfg_path}'],
                           capture_output=True, text=True, env=dict(os.environ, OMP_NUM_THREADS='1'))
        print(r.stdout + r.stderr)
        if r.returncode != 0:
            raise SystemExit(r.returncode)
        print('OUT_GDS sha256:', sha256(OUT_GDS))


if __name__ == '__main__':
    main()
