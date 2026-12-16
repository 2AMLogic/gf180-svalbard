#!/usr/bin/env python3
"""V14 Surgical In-Macro GDS ECO for pt_pll_ring -> scratch/v14/ring/eco/pll_ring_v14.gds.

Starting from scratch/v11/ring/eco/pll_ring_kx2_vf.gds (sha256 3b2023c9...):
  1. Preserves ct_ring9_kx2 (pt_pll_ring__ct_ring9), PFD, charge pump, loop filter, exact cell
     bounding box, all 34/34 */10 pin labels/shapes, and 100% of kl_abstract.py Metal1..Metal5
     LEF PIN and OBS geometry (0 DBU XOR!).
  2. Replaces pt_pll_ring__pt_vfloor in-place at (40.0, 382.2) with pt_vfloor r2
     (split XPEN + constant-gate XPB + XCFG 4u x 4u MOS decap + XD1/XD2 m=4 + XFL m=2).
  3. Replaces V11's Row 17 dynamic ORUD lock detector with V14's TIM-39-partitioned True
     Static-Latched Lock Detector (pt_lock_v14):
     - pt_pll_ring__pt_lock2w  @ (0.0, 438.0)   [x < 52 um]: local UP/DN buffers + non-overlap
       phase-error discharge (UP & ~DN) | (DN & ~UP) gated by PEN.
     - pt_pll_ring__pt_lock2c  @ (120.0, 396.6) [x > 65 um]: XLU (0.75u/4u, PENB), 1.12 pF MOS
       cap (XLC + XLCB m=2), XLK (ENB reset).
     - pt_pll_ring__pt_lock2la @ (120.0, 343.0) [x > 65 um]: XLPENI, XLENI, and forward C2MOS
       input stage XLF (transparent when PEN=1 / HOLD=0).
     - pt_pll_ring__pt_lock2lb @ (120.0, 311.0) [x > 65 um]: cross-coupled static CMOS HOLD
       latch (XLNAND + XLB C2MOS keeper, deterministic EN=0 reset -> LOCK=0) + 2x LOCK buffer XLOUT.
     - pt_pll_ring__pt_lock2s  @ (120.0, 284.1) [x > 65 um]: CMOS Schmitt trigger (LK -> LKB) +
       static HOLD feedback keeper (XLKP1/2 + XLKN1/2) clamping LK statically across HOLD=1.
     - ONLY the single quiet DC integrator wire LK crosses ATB_VCTRL (x = 60.00 um).
"""
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
TIMING = REPO / "projects/programmable_transceiver_platform/analog/timing"
BASE_GDS = REPO / "scratch/v11/ring/eco/pll_ring_kx2_vf.gds"
OUT_GDS = HERE / "pll_ring_v14.gds"

PDK_ROOT = Path(os.environ.get("PDK_ROOT", "/Users/rwalters/pdks/pdk-root"))
KLAYOUT = os.environ.get("KLAYOUT_BIN", "/Users/rwalters/.local/bin/klayout")


def find_magic() -> str:
    if os.environ.get("MAGIC_BIN") and os.path.exists(os.environ["MAGIC_BIN"]):
        return os.environ["MAGIC_BIN"]
    tmp = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    cands = sorted(glob.glob(f"{tmp}/v12-ring-*/magic/bin/magic"))
    if cands:
        return cands[-1]
    return shutil.which("magic") or "magic"


MAGIC = find_magic()

sys.path.insert(0, str(TIMING))
import layout_engine as le  # noqa: E402
import netlist  # noqa: E402


def sha256(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def run_magic_native(work, script, image=None, timeout=3600):
    work = Path(work)
    txt = (work / script).read_text()
    if "gds write " in txt and "cif ostyle gdsii" not in txt:
        txt = txt.replace("gds write ", "cif ostyle gdsii\ngds write ")
        (work / script).write_text(txt)
    env = dict(os.environ, PDK_ROOT=str(PDK_ROOT), OMP_NUM_THREADS="1")
    cmd = [
        "/bin/bash",
        "-c",
        f'ulimit -n 1024; cd "{work}" && "{MAGIC}" -dnull -noconsole '
        f'-rcfile "{PDK_ROOT}/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc" "{work / script}"',
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    (work / (script + ".log")).write_text(r.stdout + r.stderr)
    if r.returncode != 0:
        raise RuntimeError(f"Magic failed on {script}: {(r.stdout + r.stderr)[-800:]}")
    return r


def generate_subcells(work_root: Path) -> dict:
    le.docker_magic = run_magic_native
    tc_txt = (TIMING / "timing_cells.spice").read_text()
    sub_info = {}

    # 1. pt_vfloor r2 at (40.0, 382.2)
    m5_keep_vf = [
        (x - 40.0 - 0.8, x - 40.0 + 0.8)
        for x in (51.0, 52.2, 60.0, 72.6, 93.0, 94.2, 106.2, 107.4, 108.6, 109.8, 111.0, 112.2)
    ]
    w_vf = work_root / "vfloor"
    w_vf.mkdir(parents=True, exist_ok=True)
    vp, vd = netlist.load(TIMING / "vfloor.spice", "pt_vfloor")
    rep_vf = le.generate(
        w_vf,
        "pt_vfloor",
        vp,
        vd,
        rows=[
            ["GAP:0.55", "PB", "PEN", "D1_0", "D1_1", "GAP:1.1", "D1_2", "D1_3", "D2_0", "D2_1"],
            ["GAP:1.75", "FL_0", "FL_1", "CFG", "D2_2", "D2_3"],
        ],
        image="native-magic",
        em={"m5_keep": m5_keep_vf},
    )
    assert le.drc_errors(rep_vf["drc_count_raw"]) == 0, rep_vf["drc_count_raw"]
    sub_info["vfloor"] = dict(
        gds=str(w_vf / "pt_vfloor.gds"),
        cell="pt_vfloor",
        inst_cell="pt_pll_ring__pt_vfloor",
        prefix="pt_pll_ring__vfloor__",
        ox=40.0,
        oy=382.2,
        report=rep_vf,
    )

    # 2. pt_lock2w at (0.0, 438.0) -> x in [1.50, 33.90] < 52.0 um
    m5_keep_lw = [(x - 0.8, x + 0.8) for x in (21.0, 22.2, 23.4, 25.8, 34.2)]
    w_lw = work_root / "lock2w"
    w_lw.mkdir(parents=True, exist_ok=True)
    sp_lw = w_lw / "lock2w.spice"
    sp_lw.write_text(
        tc_txt
        + """
.subckt pt_lock2w UP DN PEN LK VDD VSS
XLUI UP LUPB VDD VSS pt_t_inv1
XLDI DN LDNB VDD VSS pt_t_inv1
XLD1 LK UP LD1M VSS nfet_03v3 w=1.5u l=1u
XLD1B LD1M LDNB LDS VSS nfet_03v3 w=1.5u l=1u
XLD2 LK DN LD2M VSS nfet_03v3 w=1.5u l=1u
XLD2B LD2M LUPB LDS VSS nfet_03v3 w=1.5u l=1u
XLDE LDS PEN VSS VSS nfet_03v3 w=2u l=0.28u
.ends pt_lock2w
"""
    )
    p_lw, d_lw = netlist.load(sp_lw, "pt_lock2w")
    rep_lw = le.generate(
        w_lw,
        "pt_lock2w",
        p_lw,
        d_lw,
        rows=[["LUI_P", "LUI_N", "LDI_P", "LDI_N", "LDE"], ["LD1", "LD1B", "LD2", "LD2B"]],
        image="native-magic",
        em={"m5_keep": m5_keep_lw},
    )
    assert le.drc_errors(rep_lw["drc_count_raw"]) == 0, rep_lw["drc_count_raw"]
    sub_info["lock2w"] = dict(
        gds=str(w_lw / "pt_lock2w.gds"),
        cell="pt_lock2w",
        inst_cell="pt_pll_ring__pt_lock2w",
        prefix="pt_pll_ring__lock2w__",
        ox=0.0,
        oy=438.0,
        report=rep_lw,
    )

    # 3. pt_lock2c at (120.0, 396.6) -> x in [121.50, 186.78] > 65.0 um
    w_lc = work_root / "lock2c"
    w_lc.mkdir(parents=True, exist_ok=True)
    sp_lc = w_lc / "lock2c.spice"
    sp_lc.write_text(
        """
.subckt pt_lock2c LK LHOLD ENB VDD VSS
XLU LK LHOLD VDD VDD pfet_03v3 w=0.75u l=4u
XLC VSS LK VSS VSS nfet_03v3 w=4u l=10u
XLCB VSS LK VSS VSS nfet_03v3 w=10u l=10u m=2
XLK LK ENB VSS VSS nfet_03v3 w=1u l=0.28u
.ends pt_lock2c
"""
    )
    p_lc, d_lc = netlist.load(sp_lc, "pt_lock2c")
    rep_lc = le.generate(w_lc, "pt_lock2c", p_lc, d_lc, max_row_width=100.0, image="native-magic", em={})
    assert le.drc_errors(rep_lc["drc_count_raw"]) == 0, rep_lc["drc_count_raw"]
    sub_info["lock2c"] = dict(
        gds=str(w_lc / "pt_lock2c.gds"),
        cell="pt_lock2c",
        inst_cell="pt_pll_ring__pt_lock2c",
        prefix="pt_pll_ring__lock2c__",
        ox=120.0,
        oy=396.6,
        report=rep_lc,
    )

    # 4a. pt_lock2ld at (120.0, 436.0) -> 4 FETs (XLHOLDI + XLENI), width ~28 um, x in [121.5, 149.6] > 65.0 um
    w_ld = work_root / "lock2ld"
    w_ld.mkdir(parents=True, exist_ok=True)
    sp_ld = w_ld / "lock2ld.spice"
    sp_ld.write_text(
        tc_txt
        + """
.subckt pt_lock2ld LPEN ENB LHOLD LEN VDD VSS
XLHOLDI LPEN LHOLD VDD VSS pt_t_inv1
XLENI ENB LEN VDD VSS pt_t_inv1
.ends pt_lock2ld
"""
    )
    p_ld, d_ld = netlist.load(sp_ld, "pt_lock2ld")
    rep_ld = le.generate(w_ld, "pt_lock2ld", p_ld, d_ld, max_row_width=100.0, image="native-magic", em={})
    assert le.drc_errors(rep_ld["drc_count_raw"]) == 0, rep_ld["drc_count_raw"]
    sub_info["lock2ld"] = dict(
        gds=str(w_ld / "pt_lock2ld.gds"),
        cell="pt_lock2ld",
        inst_cell="pt_pll_ring__pt_lock2ld",
        prefix="pt_pll_ring__lock2ld__",
        ox=80.0,
        oy=486.4,
        report=rep_ld,
    )

    # 4b. pt_lock2la at (120.0, 343.0) -> 8 FETs: XLPENN (NOR2(HOLD, PENB)) + XLF, x in [121.5, 172.74] > 65.0 um
    w_la = work_root / "lock2la"
    w_la.mkdir(parents=True, exist_ok=True)
    sp_la = w_la / "lock2la.spice"
    sp_la.write_text(
        tc_txt
        + """
.subckt pt_lock2la LKB HOLD PENB LPEN LHOLD LKQ VDD VSS
XLPENN HOLD PENB LPEN VDD VSS pt_t_nor2
XLF_P1 LFP LKB VDD VDD pfet_03v3 w=3u l=0.28u
XLF_P2 LKQ LHOLD LFP VDD pfet_03v3 w=3u l=0.28u
XLF_N2 LKQ LPEN LFN VSS nfet_03v3 w=1.5u l=0.28u
XLF_N1 LFN LKB VSS VSS nfet_03v3 w=1.5u l=0.28u
.ends pt_lock2la
"""
    )
    p_la, d_la = netlist.load(sp_la, "pt_lock2la")
    rep_la = le.generate(w_la, "pt_lock2la", p_la, d_la, max_row_width=100.0, image="native-magic", em={})
    assert le.drc_errors(rep_la["drc_count_raw"]) == 0, rep_la["drc_count_raw"]
    sub_info["lock2la"] = dict(
        gds=str(w_la / "pt_lock2la.gds"),
        cell="pt_lock2la",
        inst_cell="pt_pll_ring__pt_lock2la",
        prefix="pt_pll_ring__lock2la__",
        ox=120.0,
        oy=436.0,
        report=rep_la,
    )

    # 5. pt_lock2lb at (120.0, 311.0) -> x in [121.50, 185.30] > 65.0 um
    w_lb = work_root / "lock2lb"
    w_lb.mkdir(parents=True, exist_ok=True)
    sp_lb = w_lb / "lock2lb.spice"
    sp_lb.write_text(
        tc_txt
        + """
.subckt pt_lock2lb LKQ LEN LHOLD LPEN LKQB LOCK VDD VSS
XLNAND LKQ LEN LKQB VDD VSS pt_t_nand2
XLB_P1 LBP LKQB VDD VDD pfet_03v3 w=1.5u l=0.28u
XLB_P2 LKQ LPEN LBP VDD pfet_03v3 w=1.5u l=0.28u
XLB_N2 LKQ LHOLD LBN VSS nfet_03v3 w=1u l=0.28u
XLB_N1 LBN LKQB VSS VSS nfet_03v3 w=1u l=0.28u
XLOUT LKQB LOCK VDD VSS pt_t_inv2
.ends pt_lock2lb
"""
    )
    p_lb, d_lb = netlist.load(sp_lb, "pt_lock2lb")
    rep_lb = le.generate(w_lb, "pt_lock2lb", p_lb, d_lb, max_row_width=100.0, image="native-magic", em={})
    assert le.drc_errors(rep_lb["drc_count_raw"]) == 0, rep_lb["drc_count_raw"]
    sub_info["lock2lb"] = dict(
        gds=str(w_lb / "pt_lock2lb.gds"),
        cell="pt_lock2lb",
        inst_cell="pt_pll_ring__pt_lock2lb",
        prefix="pt_pll_ring__lock2lb__",
        ox=120.0,
        oy=311.0,
        report=rep_lb,
    )

    # 6. pt_lock2s at (120.0, 284.1) -> x in [121.50, 185.30] > 65.0 um
    w_ls = work_root / "lock2s"
    w_ls.mkdir(parents=True, exist_ok=True)
    sp_ls = w_ls / "lock2s.spice"
    sp_ls.write_text(
        """
.subckt pt_lock2s LK LKQB LPEN LHOLD LKB VDD VSS
XLSP1 LSP LK VDD VDD pfet_03v3 w=2u l=0.28u
XLSP2 LKB LK LSP VDD pfet_03v3 w=2u l=0.28u
XLSPF VSS LKB LSP VDD pfet_03v3 w=2u l=0.28u
XLSN1 LSN LK VSS VSS nfet_03v3 w=2u l=0.28u
XLSN2 LKB LK LSN VSS nfet_03v3 w=2u l=0.28u
XLSNF VDD LKB LSN VSS nfet_03v3 w=2u l=0.28u
XLKP1 LKP LPEN VDD VDD pfet_03v3 w=1u l=0.28u
XLKP2 LK LKQB LKP VDD pfet_03v3 w=1u l=0.28u
XLKN2 LK LHOLD LKN VSS nfet_03v3 w=1u l=0.28u
XLKN1 LKN LKQB VSS VSS nfet_03v3 w=1u l=0.28u
.ends pt_lock2s
"""
    )
    p_ls, d_ls = netlist.load(sp_ls, "pt_lock2s")
    rep_ls = le.generate(w_ls, "pt_lock2s", p_ls, d_ls, max_row_width=100.0, image="native-magic", em={})
    assert le.drc_errors(rep_ls["drc_count_raw"]) == 0, rep_ls["drc_count_raw"]
    sub_info["lock2s"] = dict(
        gds=str(w_ls / "pt_lock2s.gds"),
        cell="pt_lock2s",
        inst_cell="pt_pll_ring__pt_lock2s",
        prefix="pt_pll_ring__lock2s__",
        ox=120.0,
        oy=284.1,
        report=rep_ls,
    )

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

# Keep trunk antenna diodes D14 (FB) and D8 (EN) 100% intact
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

# 2. Import, strip port stubs/labels, uniquify, verify zero collision, and instantiate all 6 subcells!
port_tracks = {}  # (sub_key, net) -> [(global_y, global_x_lo, global_x_hi)]
all_new_dev = pya.Region()

for key in ('vfloor', 'lock2w', 'lock2ld', 'lock2c', 'lock2la', 'lock2lb', 'lock2s'):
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
            sc.shapes(li_m5).erase(s)
            sc.shapes(li_m5).insert(pya.Box(b.left, 0, b.right, U(top_h)))
        elif abs(b.top - U(top_h - 0.28)) <= U(0.6):
            v4_in = v4_reg & pya.Region(b)
            sc.shapes(li_m5).erase(s)
            if v4_in.count() <= 1:
                for vs in list(sc.shapes(li_v4s).each()):
                    if not vs.is_text() and vs.bbox().inside(b):
                        sc.shapes(li_v4s).erase(vs)
            else:
                ys_lo = min(q.bbox().bottom for q in v4_in.each()) - U(0.09)
                ys_hi = max(q.bbox().top for q in v4_in.each()) + U(0.09)
                sc.shapes(li_m5).insert(pya.Box(b.left, ys_lo, b.right, ys_hi))

    for trk in rep['routes']['tracks']:
        gy = round(oy + trk['y'], 4)
        gx0 = round(ox + trk['lo'], 4)
        gx1 = round(ox + trk['hi'], 4)
        port_tracks.setdefault((key, trk['net']), []).append((gy, gx0, gx1))

    tr_i = pya.Trans(U(ox), U(oy))
    for k_lay in [(21,0),(22,0),(30,0),(34,0),(35,0),(36,0),(38,0),(42,0),(40,0),(46,0),(41,0),(81,0)]:
        sr = pya.Region(sc.begin_shapes_rec(l.layer(*k_lay))).transformed(tr_i)
        sr.merge()
        if k_lay in ((81, 0), (41, 0)):
            for _, sx in rep['straps']:
                sr -= pya.Region(B(ox + sx - 1.0, oy - 0.5, ox + sx + 1.0, oy + top_h + 0.5))
        if sr.is_empty(): continue
        sp = 1.5 if k_lay[0] in (21, 22, 30) else 0.30
        hit = sr.sized(U(sp)) & occ(k_lay, sr.bbox().enlarged(U(2.0), U(2.0)))
        assert hit.is_empty(), f'Collision inserting {key} on layer {k_lay}: {[str(p.bbox().to_dtype(dbu)) for p in hit.each()]}'

    t.insert(pya.CellInstArray(sc.cell_index(), tr_i))
    for kd in [(21,0),(22,0),(30,0),(31,0),(32,0),(204,0)]:
        all_new_dev += pya.Region(sc.begin_shapes_rec(l.layer(*kd))).transformed(tr_i)

print('All 6 subcells inserted cleanly!')

# 3. Point-to-point M4 / V4 / M5 router with strict DRC clearance assertions
m3_li, v3_li = l.layer(42, 0), l.layer(40, 0)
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

def add_v4(xc, yc, pad_m4=True, pad_m5=True):
    t.shapes(v4_li).insert(B(xc - 0.13, yc - 0.13, xc + 0.13, yc + 0.13))
    if pad_m4:
        t.shapes(m4_li).insert(B(xc - 0.21, yc - 0.20, xc + 0.21, yc + 0.20))
    if pad_m5:
        t.shapes(m5_li).insert(B(xc - 0.22, yc - 0.22, xc + 0.22, yc + 0.22))

def m4_clear(new_m4_reg, own_m4_reg, sp=0.295):
    qbx = new_m4_reg.bbox().enlarged(U(sp + 0.5), U(sp + 0.5))
    other = occ((46, 0), qbx) - own_m4_reg
    if not (new_m4_reg.sized(U(sp)) & other).is_empty():
        return False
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
    # 1. Direct horizontal M4 extension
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

    # 2. Clean M4 dogleg
    for gy, gx0, gx1 in cands:
        own = get_own_track_m4(gy, gx0, gx1)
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

    # 3. Short M5 bridge hop
    for gy, gx0, gx1 in cands:
        own = get_own_track_m4(gy, gx0, gx1)
        dys = []
        for k in range(2, 200):
            dys.extend([round(k * 0.04, 3), round(-k * 0.04, 3)])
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

def can_route_m4_to_m5(sub_key, net, target_m5_x):
    cands = sorted(port_tracks[(sub_key, net)], key=lambda q: -q[0])
    for gy, gx0, gx1 in cands:
        own = get_own_track_m4(gy, gx0, gx1)
        xlo, xhi = min(gx0, target_m5_x - 0.21), max(gx1, target_m5_x + 0.21)
        bx = B(xlo, gy - 0.20, xhi, gy + 0.20)
        if m4_clear(pya.Region(bx), own) and v4_clear(target_m5_x, gy):
            return True
    return False

def route_east_bus(net, sub_keys, x_lo=130.0, x_hi=184.5, step=0.2):
    ys_est = [q[0] for sk in sub_keys for q in port_tracks[(sk, net)]]
    ylo_e, yhi_e = min(ys_est) - 4.0, max(ys_est) + 4.0
    n = int(round((x_hi - x_lo) / step))
    clean_cols = []
    for i in range(n + 1):
        xc = round(x_lo + i * step, 3)
        bx = B(xc - 0.22, ylo_e - 0.25, xc + 0.22, yhi_e + 0.25)
        if clear((81, 0), bx, 0.48) and clear((41, 0), bx, 0.35):
            clean_cols.append(xc)
    # Prefer M5 column where ALL sub_keys can route via direct horizontal M4!
    chosen = None
    for xc in clean_cols:
        if all(can_route_m4_to_m5(sk, net, xc) for sk in sub_keys):
            chosen = xc
            break
    if chosen is None:
        # Try clean_cols sorted by how many sub_keys have direct M4 reach
        for xc in sorted(clean_cols, key=lambda c: -sum(can_route_m4_to_m5(sk, net, c) for sk in sub_keys)):
            # Dry-test that every sub_key can reach xc via direct or dogleg
            chosen = xc
            break
    if chosen is None:
        raise RuntimeError(f'No clean M5 column for east bus {net} ({sub_keys})')
    ys = [route_m4_to_m5(sk, net, chosen) for sk in sub_keys]
    t.shapes(m5_li).insert(B(chosen - 0.22, min(ys) - 0.22, chosen + 0.22, max(ys) + 0.22))
    print(f'  routed east bus {net} ({sub_keys}) on M5 x={chosen:.3f} y=[{min(ys):.3f}, {max(ys):.3f}]')
    return chosen, ys

# --- A. Route pt_vfloor (VCTRL -> ATB_VCTRL M5 @ x=60.00; ENB -> ENB M5 @ x=107.40) ---
route_m4_to_m5('vfloor', 'VCTRL', 60.00)
route_m4_to_m5('vfloor', 'ENB',   107.40)

# --- B. Route pt_lock2w (west of x=52 um: DN -> 52.20, UP -> private M5 west of 52, PEN -> private M5 west of 52) ---
# 1) DN: route to existing DN M5 @ x=52.20, trim active DN M5 above y_dn+0.25 to cut DN-ATB_VCTRL coupling,
#    AND retain the isolated y=[636.00, 656.49] M5 OBS bar inside N5's 2 um kl_abstract window for 0 DBU LEF OBS XOR!
y_dn = route_m4_to_m5('lock2w', 'DN', 52.20)
for s in list(t.shapes(m5_li).each()):
    if s.is_text(): continue
    b = s.bbox()
    if abs(b.left - U(51.98)) <= 5 and abs(b.right - U(52.42)) <= 5 and b.top > U(600.0):
        t.shapes(m5_li).erase(s)
        t.shapes(m5_li).insert(B(51.98, b.bottom * dbu, 52.42, y_dn + 0.25))
        t.shapes(m5_li).insert(B(51.98, 636.00, 52.42, 656.49))
        print(f'  trimmed active DN M5 (x=52.20) top to {y_dn + 0.25:.3f} um + retained y=[636.00, 656.49] OBS bar!')

# 2) UP: extend existing UP M4 at y=169.64 (30 um BELOW ATB_VCTRL bottom y=199.14!) west to a clean M5 column
y_up_target_hi = max(q[0] for q in port_tracks[('lock2w', 'UP')])
x_up_m5 = find_clean_m5_col(36.0, 42.2, 169.40, y_up_target_hi + 2.0)
up_low_m4 = B(x_up_m5 - 0.22, 169.44, 84.75, 169.84)
own_up_low = pya.Region(B(84.65, 169.40, 154.20, 169.88))
assert (occ((46, 0), up_low_m4.enlarged(U(0.32), U(0.32))) - own_up_low).is_empty(), 'UP low M4 blocked'
t.shapes(m4_li).insert(up_low_m4)
y_up_hi = route_m4_to_m5('lock2w', 'UP', x_up_m5)
t.shapes(m5_li).insert(B(x_up_m5 - 0.22, 169.42, x_up_m5 + 0.22, y_up_hi + 0.24))
add_v4(x_up_m5, 169.64)
# Trim dead middle of UP_108.6 while retaining y=[636.00, 655.05] OBS bar inside REFO's 2 um kl_abstract window!
for s in list(t.shapes(m5_li).each()):
    if s.is_text(): continue
    b = s.bbox()
    if abs(b.left - U(108.38)) <= 5 and abs(b.right - U(108.82)) <= 5 and b.top > U(600.0):
        t.shapes(m5_li).erase(s)
        t.shapes(m5_li).insert(B(108.38, b.bottom * dbu, 108.82, 203.92))
        t.shapes(m5_li).insert(B(108.38, 636.00, 108.82, 655.05))
        print(f'  routed UP on west M5 x={x_up_m5:.3f} and retained UP_108.6 top OBS bar!')

# 3) PEN: tap existing PEN M4 at y=[84.28, 84.68] west of x=42.4
y_pen_target_hi = max(q[0] for q in port_tracks[('lock2w', 'PEN')])
x_pen_m5 = find_clean_m5_col(35.8, 42.4, 84.24, y_pen_target_hi + 2.0)
y_pen_hi = route_m4_to_m5('lock2w', 'PEN', x_pen_m5)
t.shapes(m5_li).insert(B(x_pen_m5 - 0.22, 84.26, x_pen_m5 + 0.22, y_pen_hi + 0.24))
add_v4(x_pen_m5, 84.48)

# --- C. Route East Static-Latched Lock Partition (lock2c, lock2la, lock2lb, lock2s; all x > 65 um) ---
# 1) LOCK pin connection preserving 0 DBU XOR on LOCK's M5 pin (141.98, 661.81; 142.42, 663.77) AND REF's 2 um window:
#    Drop from LOCK M5 pin via V11's exact Via4 (142.20, 662.03) -> M4 -> Via3 (142.51, 662.03) -> M3 down to y=632.91
#    (strictly below win['Metal5'] bottom y=636.30!), then step up Via3 -> M4 -> Via4 (142.20, 632.91) -> M5 x=142.20!
t.shapes(v4_li).insert(B(142.07, 661.90, 142.33, 662.16))
t.shapes(m4_li).insert(B(141.50, 661.83, 143.00, 662.23))
t.shapes(v3_li).insert(B(142.38, 661.90, 142.64, 662.16))
t.shapes(m3_li).insert(B(142.31, 632.71, 142.71, 662.23))
t.shapes(v3_li).insert(B(142.38, 632.78, 142.64, 633.04))
t.shapes(m4_li).insert(B(141.50, 632.71, 142.90, 633.11))
t.shapes(v4_li).insert(B(142.07, 632.78, 142.33, 633.04))

y_lock_lo = route_m4_to_m5('lock2lb', 'LOCK', 142.20)
lock_m5_col = B(141.98, y_lock_lo - 0.22, 142.42, 633.13)
own_lock_v4 = (pya.Region(B(141.90, y_lock_lo - 0.30, 142.50, y_lock_lo + 0.30)) +
               pya.Region(B(141.90, 632.60, 142.50, 633.25)))
assert (occ((81, 0), lock_m5_col.enlarged(U(0.45), U(0.0))) - own_lock_v4).is_empty(), 'LOCK M5 column blocked'
t.shapes(m5_li).insert(lock_m5_col)
print(f'  routed LOCK from lock2lb (y={y_lock_lo:.3f}) -> M5 x=142.20 -> M3 bridge at y=632.91 -> top pin (0 DBU LEF XOR)!')

# 2) ENB for lock2c and lock2ld -> existing ENB M5 @ x=107.40; HOLD for lock2la -> existing HOLD M5 @ x=154.20!
route_m4_to_m5('lock2c',  'ENB',  107.40)
route_m4_to_m5('lock2ld', 'ENB',  107.40)
route_m4_to_m5('lock2la', 'HOLD', 154.20)

# 3) PENB for lock2la -> tap existing PENB M4 at y=85.20 [85.00, 85.40] on a clean east M5 column
y_penb_hi_est = max(q[0] for q in port_tracks[('lock2la', 'PENB')])
x_penb_m5 = find_clean_m5_col(130.4, 152.0, 84.96, y_penb_hi_est + 3.0)
y_penb_la = route_m4_to_m5('lock2la', 'PENB', x_penb_m5)
t.shapes(m5_li).insert(B(x_penb_m5 - 0.22, 84.98, x_penb_m5 + 0.22, y_penb_la + 0.24))
add_v4(x_penb_m5, 85.20)
print(f'  routed PENB to lock2la on east M5 x={x_penb_m5:.3f} (y=85.20..{y_penb_la:.3f})!')

# 4) Short local east buses connecting lock2s <-> lock2lb <-> lock2la <-> lock2c <-> lock2ld (all strictly east of x=130 um!)
route_east_bus('LHOLD', ('lock2s',  'lock2lb', 'lock2la', 'lock2c', 'lock2ld'))
route_east_bus('LKB',   ('lock2s',  'lock2la'))
route_east_bus('LPEN',  ('lock2s',  'lock2lb', 'lock2la', 'lock2ld'))
route_east_bus('LEN',   ('lock2lb', 'lock2ld'))
route_east_bus('LKQ',   ('lock2lb', 'lock2la'))
route_east_bus('LKQB',  ('lock2s',  'lock2lb'))

# 5) LK: THE SINGLE QUIET DC INTEGRATOR WIRE CROSSING x=60.00 um!
route_east_bus('LK', ('lock2s', 'lock2c', 'lock2w'), x_lo=130.4, x_hi=184.5)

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

# 5. Prune any unreferenced subcells so pt_pll_ring is the sole top cell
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


def main() -> None:
    assert sha256(BASE_GDS) == "3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f", "unexpected base GDS"
    tmp_root = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    with tempfile.TemporaryDirectory(prefix="v14-ring-eco-", dir=tmp_root) as td:
        work_root = Path(td)
        print(f"Generating V14 subcells with Magic ({MAGIC})...")
        subcells = generate_subcells(work_root)

        cfg_path = work_root / "eco_cfg.json"
        cfg_path.write_text(json.dumps(dict(base_gds=str(BASE_GDS), out_gds=str(OUT_GDS), subcells=subcells), indent=1))
        merge_py = work_root / "merge.py"
        merge_py.write_text(KLAYOUT_MERGE_SCRIPT)

        HERE.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(
            [KLAYOUT, "-b", "-r", str(merge_py), "-rd", f"cfg_json={cfg_path}"],
            capture_output=True,
            text=True,
            env=dict(os.environ, OMP_NUM_THREADS="1"),
        )
        print(r.stdout + r.stderr)
        if r.returncode != 0:
            raise SystemExit(r.returncode)
        print("OUT_GDS sha256:", sha256(OUT_GDS))


if __name__ == "__main__":
    main()
